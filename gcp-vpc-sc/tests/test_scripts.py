"""Tests for the scripts that don't need Terraform or a network."""

import contextlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import check_rules  # noqa: E402
import render_gcloud  # noqa: E402
import summarize_violations  # noqa: E402
import update_regions  # noqa: E402

try:
    import yaml
except ImportError:
    yaml = None

# check.sh sets this under GitHub Actions, so that a test whose tool is missing fails there instead of skipping unseen.
STRICT = os.environ.get("VPC_SC_STRICT_TESTS") == "1"


def needs(available, reason):
    """Skip when a tool is missing, or fail under VPC_SC_STRICT_TESTS=1."""
    if available:
        return
    if STRICT:
        raise AssertionError(f"{reason}, and VPC_SC_STRICT_TESTS=1 doesn't allow skipping")
    raise unittest.SkipTest(reason)


def denial(direction, principal, source="", target="projects/222222222222", service="storage.googleapis.com",
           reason="NETWORK_NOT_IN_SAME_SERVICE_PERIMETER", dry_run=True, method="google.storage.objects.get", perimeter="databricks"):
    metadata = {
        "@type": "type.googleapis.com/google.cloud.audit.VpcServiceControlAuditMetadata",
        "violationReason": reason,
        f"{direction}Violations": [{"servicePerimeter": f"accessPolicies/42/servicePerimeters/{perimeter}", "source": source, "targetResource": target}],
    }
    if dry_run:
        metadata["dryRun"] = True
    return {
        "timestamp": "2026-01-01T00:00:00Z",
        "protoPayload": {
            "authenticationInfo": {"principalEmail": principal},
            "requestMetadata": {"callerIp": "203.0.113.9"},
            "serviceName": service,
            "methodName": method,
            "metadata": metadata,
        },
    }


def summarize(entries, *flags, encoding="utf-8"):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "summarize_violations.py"), *flags],
        input=json.dumps(entries).encode(encoding), capture_output=True,
    )


def summarize_raw(body, *flags):
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "summarize_violations.py"), *flags], input=body, capture_output=True)


class SummarizeViolations(unittest.TestCase):
    CASES = [
        (denial("ingress", "db-uc-credential-x@uc-uscentral1.iam.gserviceaccount.com", "projects/900000000001"), "probably serverless compute"),
        (denial("ingress", "db-1234567890123456@prod-gcp-us-east4.iam.gserviceaccount.com", "projects/121886670913"), "Check that regions lists"),
        (denial("ingress", "log-delivery@databricks-prod-master.iam.gserviceaccount.com", "projects/68422481410"), "Set audit_log_delivery"),
        (denial("ingress", "ana@example.com", reason="NO_MATCHING_ACCESS_LEVEL"), "matches no access level"),
        (denial("egress", "svc@p.iam.gserviceaccount.com", "projects/222222222222", "projects/555555555555", "cloudkms.googleapis.com"), "add an egress_rules entry"),
        (denial("egress", "svc@p.iam.gserviceaccount.com", "projects/222222222222", "projects/68598579867"), "system_tables_egress"),
        (denial("egress", "svc@p.iam.gserviceaccount.com", reason="SERVICE_NOT_ALLOWED_FROM_VPC"), "vpc_accessible_services"),
    ]

    def test_advice_for_each_kind_of_denial(self):
        for entry, expected in self.CASES:
            with self.subTest(expected):
                self.assertIn(expected, summarize([entry]).stdout.decode())

    def test_advice_names_the_gcloud_route_too(self):
        out = summarize([denial("ingress", "log-delivery@databricks-prod-master.iam.gserviceaccount.com", "projects/68422481410")]).stdout.decode()
        self.assertIn("--audit-log-project", out)

    def test_values_from_the_log_are_printed_safely(self):
        out = summarize([denial("ingress", "ana\x1b[2J@example.com")]).stdout.decode()
        self.assertNotIn("\x1b", out)
        self.assertIn("ana\\x1b[2J@example.com", out)

    def test_input_that_isnt_an_export(self):
        for body in (b"not json", b'{"a": 1}', b"[1]"):
            result = summarize_raw(body)
            self.assertEqual(result.returncode, 2, body)
            self.assertNotIn(b"Traceback", result.stderr, body)
        missing = subprocess.run([sys.executable, str(ROOT / "scripts" / "summarize_violations.py"), "no-such-file.json"], capture_output=True)
        self.assertEqual(missing.returncode, 2)
        self.assertIn(b"Can't read", missing.stderr)

    def test_groups_and_orders_by_count(self):
        entries = [self.CASES[0][0]] * 3 + [self.CASES[3][0]]
        text = summarize(entries).stdout.decode()
        self.assertIn("2 groups of denials in 4 log entries", text)
        self.assertLess(text.index("3x  dry run"), text.index("1x  dry run"))

    def test_keeps_perimeters_apart(self):
        # The log bucket collects denials from every perimeter in the organization.
        text = summarize([denial("ingress", "ana@example.com"), denial("ingress", "ana@example.com", perimeter="other_team")]).stdout.decode()
        self.assertIn("2 groups of denials", text)
        self.assertIn("databricks (policy 42)", text)
        self.assertIn("other_team (policy 42)", text)

    def test_empty_list_isnt_proof(self):
        # gcloud can print [] when you aren't allowed to read the log.
        result = summarize([], "--fail-if-any")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Check that you can read this log at all", result.stdout.decode())

    def test_ignores_perimeter_changes(self):
        # The log bucket holds these too.
        change = {"timestamp": "2026-01-01T00:00:00Z", "protoPayload": {
            "serviceName": "accesscontextmanager.googleapis.com",
            "methodName": "google.identity.accesscontextmanager.v1.AccessContextManager.UpdateServicePerimeter",
            "authenticationInfo": {"principalEmail": "ana@example.com"}}}
        self.assertIn("No VPC Service Controls denials", summarize([change], "--fail-if-any").stdout.decode())
        self.assertEqual(summarize([change], "--fail-if-any").returncode, 0)

    def test_perimeter_from_the_policy_info(self):
        entry = denial("egress", "ana@example.com")
        metadata = entry["protoPayload"]["metadata"]
        del metadata["egressViolations"][0]["servicePerimeter"]
        self.assertIn("perimeter: not recorded", summarize([entry]).stdout.decode())
        metadata["securityPolicyInfo"] = {"servicePerimeterName": "accessPolicies/42/servicePerimeters/databricks"}
        self.assertIn("databricks (policy 42)", summarize([entry]).stdout.decode())

    def test_system_tables_account_isnt_a_storage_credential(self):
        text = summarize([denial("ingress", "db-uc-storage-abc-def@uc-uscentral1.iam.gserviceaccount.com", "projects/900000000001")]).stdout.decode()
        self.assertIn("(Databricks Unity Catalog service account)", text)
        self.assertNotIn("(storage credential)", text)

    def test_names_databricks_projects(self):
        self.assertIn("Databricks control plane, us-east4", summarize([self.CASES[1][0]]).stdout.decode())

    def test_gate(self):
        self.assertEqual(summarize([], "--fail-if-any").returncode, 0)
        self.assertEqual(summarize([self.CASES[0][0]], "--fail-if-any").returncode, 1)
        self.assertEqual(summarize([self.CASES[0][0]]).returncode, 0)

    def test_failed_export_isnt_a_clean_log(self):
        for flags in ([], ["--fail-if-any"]):
            with self.subTest(flags):
                result = subprocess.run([sys.executable, str(ROOT / "scripts" / "summarize_violations.py"), *flags], input=b"\n", capture_output=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn("isn't a clean result", result.stderr.decode())

    def test_enforced_is_marked(self):
        self.assertIn("ENFORCED", summarize([denial("ingress", "ana@example.com", dry_run=False)]).stdout.decode())

    def test_files_saved_by_powershell(self):
        for encoding in ("utf-16", "utf-8-sig"):
            with self.subTest(encoding):
                self.assertIn("1 group of denials in 1 log entry", summarize([self.CASES[0][0]], encoding=encoding).stdout.decode())


class RenderGcloud(unittest.TestCase):
    def rejected(self, flags):
        with contextlib.redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
            render_gcloud.parse_args(flags.split())
        return error.getvalue()

    def test_rejects_mistakes(self):
        base = "--region us-central1 "
        self.assertIn("not a project number", self.rejected(base + "--compute-project my-project"))
        self.assertIn("at least one", self.rejected(base))
        self.assertIn("either --serverless-identity", self.rejected(base + "--compute-project 1 --serverless-folder all"))
        self.assertIn("each project once", self.rejected(base + "--compute-project 1 --data-project 1"))
        self.assertIn("where serverless compute connects from", self.rejected(base + "--compute-project 1 --any-serverless-identity"))
        self.assertIn("needs a prefix", self.rejected(base + "--compute-project 1 --serverless-folder all --serverless-identity a@example.com"))
        self.assertIn("not a folder number", self.rejected(base + "--data-folder folders/7"))
        self.assertIn("each folder once", self.rejected(base + "--compute-folder 7 --data-folder 7"))
        self.assertIn("one of the perimeter's projects", self.rejected(base + "--compute-project 1 --audit-log-project 5"))

    def test_folders_are_members(self):
        args = render_gcloud.parse_args("--region us-central1 --compute-folder 7 --data-project 3 --data-folder 8 --audit-log-project 5".split())
        ingress, egress = render_gcloud.build(args)
        targets = {r["title"]: r["ingressTo"]["resources"] for r in ingress}
        self.assertEqual(targets["databricks-control-plane"], ["folders/7"])
        self.assertEqual(targets["databricks-control-plane-data"], ["projects/3", "folders/8"])
        self.assertEqual(targets["databricks-audit-log-delivery"], ["projects/5"])
        self.assertEqual([r["title"] for r in egress], ["databricks-managed-resources"])
        self.assertIn("--perimeter-resources=folders/7,projects/3,folders/8", render_gcloud.commands(args, Path("out"), ingress, egress))

    def test_printed_paths_work_in_bash(self):
        args = render_gcloud.parse_args("--region us-central1 --compute-project 1".split())
        ingress, egress = render_gcloud.build(args)
        text = render_gcloud.commands(args, PureWindowsPath("my rules") / "out", ingress, egress)
        self.assertIn("--perimeter-ingress-policies='my rules/out/ingress.yaml'", text)
        self.assertIn("--set-egress-policies='my rules/out/egress.yaml'", text)

    def test_new_perimeter_skips_empty_files(self):
        args = render_gcloud.parse_args("--region us-central1 --data-project 3 --no-classic --serverless-folder all --any-serverless-identity".split())
        ingress, egress = render_gcloud.build(args)
        self.assertEqual(egress, [])
        text = render_gcloud.commands(args, Path("out"), ingress, egress)
        self.assertNotIn("--perimeter-egress-policies", text)
        self.assertIn("--clear-egress-policies", text)
        self.assertIn("--perimeter-ingress-policies", text)

    def test_yaml_reads_back_unchanged(self):
        needs(yaml, "PyYAML isn't installed")
        flags = ("--region us-central1 --compute-project 1 --data-project 3 --serverless-folder all --serverless-identity user:a@example.com "
                 "--serverless-psc-endpoint projects/p/global/forwardingRules/r --audit-log-project 3")
        for rules in render_gcloud.build(render_gcloud.parse_args(flags.split())):
            self.assertEqual(yaml.safe_load("\n".join(render_gcloud.to_yaml(rules))), rules)


class MergeWithExistingPerimeter(unittest.TestCase):
    OWNER_RULE = {
        "title": "security-scanner",
        "ingressFrom": {"identities": ["serviceAccount:scanner@sec.iam.gserviceaccount.com"], "sources": [{"accessLevel": "*"}]},
        "ingressTo": {"resources": ["*"], "roles": ["roles/storage.objectViewer"]},
    }
    FLAGS = "--region us-east4 --compute-project 1 --data-project 3 --serverless-folder all --serverless-identity serviceAccount:c@uc-useast4.iam.gserviceaccount.com"

    def perimeter(self, explicit=True, services=("storage.googleapis.com",), resources=("projects/1", "projects/3"), extra=()):
        config = {"resources": list(resources), "restrictedServices": list(services), "ingressPolicies": [self.OWNER_RULE, *extra]}
        perimeter = {"name": "accessPolicies/42/servicePerimeters/shared", "etag": "abc", "status": {**config, "ingressPolicies": [self.OWNER_RULE]}}
        if explicit:
            perimeter.update(useExplicitDryRunSpec=True, spec=config)
        return perimeter

    def render(self, perimeter, flags=FLAGS):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "perimeter.json").write_text(json.dumps(perimeter), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "render_gcloud.py"), *flags.split(), "--merge-with", f"{folder}/perimeter.json", "--out", folder],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            files = {name: Path(folder, name).read_text(encoding="utf-8") for name in ("ingress.yaml", "egress.yaml", "before-ingress.yaml", "before-egress.yaml")}
        return result.stdout, files

    def test_keeps_the_owners_rules_first(self):
        _, files = self.render(self.perimeter())
        self.assertLess(files["ingress.yaml"].index("security-scanner"), files["ingress.yaml"].index("databricks-control-plane"))
        self.assertIn("roles/storage.objectViewer", files["ingress.yaml"])

    def test_replaces_a_rule_with_the_same_title(self):
        stale = {"title": "databricks-serverless-folder", "ingressFrom": {"identityType": "ANY_IDENTITY", "sources": [{"resource": "projects/9"}]},
                 "ingressTo": {"resources": ["*"], "operations": [{"serviceName": "*"}]}}
        _, files = self.render(self.perimeter(extra=[stale]))
        self.assertEqual(files["ingress.yaml"].count('"databricks-serverless-folder"'), 1)
        self.assertNotIn("projects/9", files["ingress.yaml"])

    def test_only_services_the_perimeter_protects(self):
        _, files = self.render(self.perimeter())
        self.assertNotIn("compute.googleapis.com", files["ingress.yaml"])
        self.assertIn("compute.googleapis.com", self.render(self.perimeter(services=render_gcloud.SERVICES))[1]["ingress.yaml"])

    def test_starts_from_the_enforced_rules_without_a_dry_run(self):
        perimeter = self.perimeter(explicit=False)
        perimeter["status"]["ingressPolicies"].append({**self.OWNER_RULE, "title": "only-enforced"})
        out, files = self.render(perimeter)
        self.assertIn("only-enforced", files["ingress.yaml"])
        self.assertIn("no separate dry run yet", out)

    def test_commands_and_warnings(self):
        out, _ = self.render(self.perimeter(resources=["projects/1"], extra=[{**self.OWNER_RULE, "title": "databricks-old"}]))
        self.assertIn("perimeters dry-run update shared", out)
        self.assertIn("--policy=42", out)
        self.assertIn("--etag=abc", out)
        self.assertNotIn("dry-run create", out)
        self.assertIn("Not listed in the perimeter's resources: projects/3", out)
        self.assertIn("--add-resources=projects/3", out)
        self.assertIn("Kept rules named databricks-old", out)

    def test_project_may_be_covered_by_a_folder(self):
        out, _ = self.render(self.perimeter(resources=["projects/1", "folders/7"]))
        self.assertIn("The perimeter also holds folders/7", out)
        self.assertIn("lookup-configured-perimeter", out)
        self.assertNotIn("--add-resources=projects/3", out)

    def test_folder_that_the_perimeter_lacks(self):
        out, _ = self.render(self.perimeter(resources=["projects/1", "projects/3"]), self.FLAGS + " --data-folder 8")
        self.assertIn("Not listed in the perimeter's resources: folders/8. Agree with the owner", out)
        self.assertIn("--add-resources=folders/8", out)

    def test_empty_list_is_cleared_not_set(self):
        # gcloud refuses an empty rule file.
        out, files = self.render(self.perimeter(), self.FLAGS + " --no-classic")
        self.assertEqual(files["egress.yaml"].strip(), "[]")
        self.assertIn("--clear-egress-policies", out)
        self.assertNotIn("--set-egress-policies=", out)

    def test_undo_restores_the_exported_enforced_rules(self):
        perimeter = self.perimeter()
        perimeter["status"]["ingressPolicies"].append({**self.OWNER_RULE, "title": "only-enforced"})
        out, _ = self.render(perimeter)
        self.assertIn("perimeters update shared", out)
        self.assertIn("before-ingress.yaml", out)

    def test_undo_restores_projects_services_and_access_levels(self):
        # dry-run enforce copies them from the dry run too.
        perimeter = self.perimeter(resources=["projects/1", "projects/3", "projects/5"])
        perimeter["status"].update(resources=["projects/1", "projects/3"], accessLevels=["accessPolicies/42/accessLevels/office"])
        undo = self.render(perimeter)[0].split("To undo after enforcing")[1]
        self.assertIn("--set-resources=projects/1,projects/3", undo)
        self.assertIn("--set-restricted-services=storage.googleapis.com", undo)
        self.assertIn("--set-access-levels=accessPolicies/42/accessLevels/office", undo)
        self.assertNotIn("VPC accessible services differ", undo)
        perimeter["spec"]["vpcAccessibleServices"] = {"enableRestriction": True, "allowedServices": ["RESTRICTED-SERVICES"]}
        del perimeter["status"]["accessLevels"]
        undo = self.render(perimeter)[0].split("To undo after enforcing")[1]
        self.assertIn("--clear-access-levels", undo)
        self.assertIn("VPC accessible services differ", undo)
        self.assertNotIn("also holds", undo)
        perimeter["status"]["resources"].append("folders/7")
        self.assertIn("The enforced configuration also holds folders/7", self.render(perimeter)[0])

    def changes(self, perimeter, flags=FLAGS):
        out = self.render(perimeter, flags)[0]
        return " ".join(out.split("you gave, it would:")[1].split("The export can be")[0].split())

    def test_lists_what_enforcing_would_change(self):
        rule = {**self.OWNER_RULE, "title": "backup"}
        perimeter = self.perimeter(resources=["projects/1", "projects/3"], services=["bigquery.googleapis.com", "storage.googleapis.com"],
                                   extra=[{**rule, "ingressTo": {"resources": ["projects/1"]}}])
        perimeter["status"].update(resources=["projects/1", "projects/7", "folders/9"], restrictedServices=["storage.googleapis.com", "compute.googleapis.com"],
                                   accessLevels=["accessPolicies/42/accessLevels/office"], vpcAccessibleServices={"enableRestriction": True, "allowedServices": ["RESTRICTED-SERVICES"]},
                                   ingressPolicies=[self.OWNER_RULE, rule, {**rule, "title": "old\x1b[2J"}])
        changes = self.changes(perimeter)
        for line in ("- take out of the perimeter: projects/7, folders/9 -", "- put into the perimeter: projects/3 -", "- stop protecting: compute.googleapis.com -",
                     "- start protecting: bigquery.googleapis.com -", "- change VPC accessible services from RESTRICTED-SERVICES to no limit -",
                     "- remove access levels: accessPolicies/42/accessLevels/office -", "- change ingress rules: backup -", "- remove ingress rules: old\\x1b[2J -",
                     "- add ingress rules: databricks-control-plane, databricks-control-plane-data, databricks-serverless-folder -"):
            self.assertIn(line, changes)
        self.assertLess(changes.index("remove ingress rules"), changes.index("put into the perimeter"), "losses come first")
        self.assertNotIn("security-scanner", changes)

    def test_nothing_to_enforce_is_said(self):
        perimeter = self.perimeter()
        _, files = self.render(perimeter)
        needs(yaml, "PyYAML isn't installed")
        for config in ("status", "spec"):
            perimeter[config].update(ingressPolicies=yaml.safe_load(files["ingress.yaml"]), egressPolicies=yaml.safe_load(files["egress.yaml"]))
        self.assertEqual(self.changes(perimeter), "- change nothing")

    def test_output_that_cant_hold_a_title(self):
        # Windows output sent to a file or a pipe often can't hold every character.
        perimeter = self.perimeter()
        perimeter["status"]["ingressPolicies"] = [{**self.OWNER_RULE, "title": "finance \u2192 partner"}]
        with mock.patch.dict(os.environ, {"PYTHONIOENCODING": "cp1252"}):
            self.assertIn("finance \\u2192 partner", self.changes(perimeter))

    def test_storage_advice_fits_the_merge_path(self):
        out, _ = self.render(self.perimeter(services=("bigquery.googleapis.com",)))
        self.assertIn("doesn't protect storage.googleapis.com", out)
        self.assertIn("rerun with --merge-with", out)
        self.assertNotIn("--restricted-service storage.googleapis.com added", out)

    def test_a_broken_export_is_explained(self):
        with tempfile.TemporaryDirectory() as folder:
            for body, message in (("[1, 2]", "isn't a perimeter"), ('{"name": null}', "isn't a perimeter"),
                                  ("not json", "isn't JSON"), ('{"name": "accessPolicies/1/servicePerimeters/x;y"}', "isn't a perimeter")):
                Path(folder, "perimeter.json").write_text(body, encoding="utf-8")
                result = subprocess.run([sys.executable, str(ROOT / "scripts" / "render_gcloud.py"), *self.FLAGS.split(),
                                         "--merge-with", f"{folder}/perimeter.json", "--out", folder], capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0, body)
                self.assertIn(message, result.stderr, body)
                self.assertNotIn("Traceback", result.stderr, body)

    def test_an_untitled_owner_rule_gets_no_databricks_comments(self):
        untitled = {"ingressFrom": {"identityType": "ANY_IDENTITY", "sources": [{"resource": "projects/1"}]},
                    "ingressTo": {"resources": ["projects/3"], "operations": [{"serviceName": "storage.googleapis.com", "methodSelectors": [{"method": "*"}]}]}}
        perimeter = self.perimeter(extra=[untitled])
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "perimeter.json").write_text(json.dumps(perimeter), encoding="utf-8")
            subprocess.run([sys.executable, str(ROOT / "scripts" / "render_gcloud.py"), *self.FLAGS.split(), "--annotate",
                            "--merge-with", f"{folder}/perimeter.json", "--out", folder], capture_output=True, text=True, check=True)
            text = Path(folder, "ingress.yaml").read_text(encoding="utf-8")
        block = text[text.index("- ingressFrom:"):]
        block = block[:block.index("\n- ", 1)] if "\n- " in block[1:] else block
        self.assertNotIn("  # ", block, "the owner's untitled rule should stay as exported")

    def test_merged_yaml_reads_back_unchanged(self):
        needs(yaml, "PyYAML isn't installed")
        perimeter = self.perimeter(extra=[{"title": "flags", "ingressFrom": {"identityType": "ANY_IDENTITY", "sources": []}, "ingressTo": {"resources": ["*"], "operations": [{"serviceName": "*"}], "x": {}}}])
        _, files = self.render(perimeter)
        rules = yaml.safe_load(files["ingress.yaml"])
        self.assertEqual(rules[:2], perimeter["spec"]["ingressPolicies"])


class RegionData(unittest.TestCase):
    PAGE = """
## <a id="gcp-serverless-folder-ids" />Serverless folder IDs

| All regions | `1` |
| `us-test1`  | `2` |

## <a id="psc" />Project numbers

* `us-test1`
  * Control plane VPC host project #: `10` and `11`, `12`
  * Control plane asset project #: `20`
  * Control plane Unity Catalog project #: `30`
  * Audit log delivery project #: `40`
  * SCC relay: `projects/example/regions/us-test1/serviceAttachments/relay`
"""

    def test_exit_codes_tell_a_change_from_a_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            broken = Path(folder, "page.md")
            broken.write_text(self.PAGE.replace('id="psc"', 'id="x"'), encoding="utf-8")
            result = subprocess.run([sys.executable, str(ROOT / "scripts" / "update_regions.py"), "--check", "--from-file", str(broken)],
                                    capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Couldn't read", result.stderr)
        with mock.patch.object(update_regions.urllib.request, "urlopen", side_effect=OSError("no network")), \
             mock.patch.object(update_regions.time, "sleep"), mock.patch.object(sys, "argv", ["update_regions.py", "--check"]), \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(update_regions.main(), 3)

    def test_refuses_a_folder_listed_twice_and_odd_digits(self):
        with self.assertRaisesRegex(ValueError, "listed twice"):
            update_regions.parse(self.PAGE.replace("| `us-test1`  | `2` |", "| `us-test1`  | `2` |\n| `us-test1`  | `3` |"))
        with self.assertRaisesRegex(ValueError, "no value for asset_projects"):
            update_regions.parse(self.PAGE.replace("`20`", "`\u0662\u0660`"))

    def test_parses_the_page(self):
        data = update_regions.parse(self.PAGE)
        self.assertEqual(data["all_regions_serverless_folder"], "1")
        self.assertEqual(data["regions"]["us-test1"]["control_plane_projects"], ["10", "11", "12"])
        self.assertEqual(data["regions"]["us-test1"]["system_tables_projects"], [])
        self.assertEqual(data["regions"]["us-test1"]["serverless_folder"], "2")

    def test_fails_loudly_when_the_page_changes(self):
        new_entry = self.PAGE + "  * Serverless maintenance project #: `50`\n"
        with self.assertRaisesRegex(ValueError, "Serverless maintenance project #"):
            update_regions.parse(new_entry)
        for broken in (self.PAGE.replace("asset project #", "assets"), self.PAGE.replace("All regions", "Global"), self.PAGE.replace('id="psc"', 'id="x"')):
            with self.assertRaises(ValueError):
                update_regions.parse(broken)

    def test_committed_files_agree(self):
        data = json.loads(update_regions.DATA.read_text(encoding="utf-8"))
        self.assertEqual(update_regions.TABLE.read_text(encoding="utf-8"), update_regions.to_table(data))


def without_comments(text):
    """The YAML a reader of an annotated file applies: no blank lines, notes, commented entries or inline comments."""
    lines = [line for line in text.splitlines() if line.strip() and not re.match(r"^\s*#", line)]
    return "\n".join(re.sub(r'  # [^"]*$', "", line) for line in lines)


class AnnotatedRules(unittest.TestCase):
    CREDENTIAL = "serviceAccount:db-uc-credential-x@uc-asias1.iam.gserviceaccount.com"
    WORKSPACE = "serviceAccount:db-1234567890123456@prod-gcp-asia-south1.iam.gserviceaccount.com"
    CASES = {
        "existing_perimeter": (f"--region asia-south1 --compute-project 111 --compute-project 222 --serverless-folder all "
                               f"--serverless-identity {CREDENTIAL} --serverless-identity {WORKSPACE} --restricted-service storage.googleapis.com "
                               "--restricted-service bigquery.googleapis.com --restricted-service container.googleapis.com"),
        "new_perimeter": ("--region us-central1 --region europe-west3 --compute-project 111 --data-project 333 --serverless-folder regional "
                          "--serverless-identity user:a@example.com --serverless-psc-endpoint projects/p/global/forwardingRules/r "
                          "--audit-log-project 333 --workspace-creation --bigquery-federation"),
        "serverless_only": "--region us-west4 --compute-project 111 --no-classic --serverless-folder all --any-serverless-identity",
        "folders": "--region us-central1 --compute-folder 777 --data-folder 888 --label 888=finance",
        "nothing_restricted": "--region us-east4 --compute-project 111 --restricted-service pubsub.googleapis.com",
    }

    def render(self, flags):
        args = render_gcloud.parse_args((flags + " --annotate").split())
        restricted = set(args.restricted_service) or set(render_gcloud.SERVICES)
        plain = render_gcloud.build(args, restricted)
        annotated = render_gcloud.build_annotated(args, restricted)
        texts = [render_gcloud.annotated_yaml(rules, args) for rules in annotated]
        return args, plain, annotated, texts

    def test_your_folders_are_named(self):
        args = render_gcloud.parse_args(["--region", "us-central1", "--compute-folder", "777", "--data-folder", "888", "--data-folder", "889", "--annotate", "--label", "888=finance"])
        text = render_gcloud.annotated_yaml(render_gcloud.build_annotated(args, set(render_gcloud.SERVICES))[0], args)
        self.assertIn('"folders/777"  # your folder of projects where Databricks runs (--compute-folder)', text)
        self.assertIn('"folders/888"  # finance', text)
        self.assertIn('"folders/889"  # your folder of data projects (--data-folder)', text)
        self.assertEqual(args.used_labels, {"888"})

    def test_comments_dont_change_the_rules(self):
        # The annotated files apply exactly the rules build() returns, which the Terraform test checks.
        for name, flags in self.CASES.items():
            _, plain, annotated, texts = self.render(flags)
            for rules, switchable, text in zip(plain, annotated, texts):
                with self.subTest(name):
                    self.assertEqual(render_gcloud.active(switchable), rules)
                    self.assertEqual(without_comments(text), "\n".join(render_gcloud.to_yaml(rules)) if rules else "[]")

    def test_switching_everything_on(self):
        for name, flags in self.CASES.items():
            _, _, annotated, texts = self.render(flags)
            for switchable, text in zip(annotated, texts):
                with self.subTest(name):
                    switched_on = render_gcloud.enabled(switchable)
                    self.assertEqual(without_comments(render_gcloud.uncomment(text)), "\n".join(render_gcloud.to_yaml(switched_on)) if switched_on else "[]")

    def test_every_databricks_number_is_explained(self):
        projects, folders = check_rules.known_numbers()
        for name, flags in self.CASES.items():
            for text in self.render(flags)[3]:
                for line in text.splitlines():
                    for kind, number in re.findall(r'"(projects|folders)/(\d+)"', line):
                        if number in (projects if kind == "projects" else folders):
                            with self.subTest(name, line=line):
                                self.assertIn("  # Databricks ", line)

    def test_names_each_kind_of_project(self):
        ingress, egress = self.render(self.CASES["existing_perimeter"])[3]
        line = lambda text, needle: next(l for l in text.splitlines() if needle in l)
        self.assertIn("Unity Catalog project, asia-south1", line(ingress, "570609266169"))
        self.assertIn("control plane VPC host project, asia-south1", line(ingress, "330071231143"))
        self.assertIn("asset project", line(egress, "323146983994"))
        self.assertIn("all regions (the parent folder Databricks recommends)", line(ingress, "507406462483"))
        self.assertIn("workspace service account of workspace 1234567890123456", line(ingress, self.WORKSPACE))
        creation = line(ingress, "68422481410")
        self.assertTrue(creation.lstrip().startswith("# - "), "us-central1 creation projects are switch-ons")
        self.assertIn("us-central1; also an audit log delivery project, asia-south1", creation)

    def test_services_the_perimeter_doesnt_restrict_are_switch_ons(self):
        ingress, egress = self.render(self.CASES["existing_perimeter"])[3]
        compute = [l for l in (ingress + egress).splitlines() if "compute.googleapis.com" in l and "serviceName" in l]
        self.assertTrue(compute and all(l.lstrip().startswith("# ") for l in compute))
        self.assertIn('# - serviceName: "container.googleapis.com"', ingress)
        self.assertIn("artifactregistry.googleapis.com/DockerRead", egress)
        new_ingress, _ = self.render(self.CASES["new_perimeter"])[3]
        self.assertNotIn("container.googleapis.com", new_ingress)
        self.assertIn('    - serviceName: "compute.googleapis.com"', new_ingress)

    def test_a_list_with_nothing_active(self):
        args, plain, _, texts = self.render(self.CASES["nothing_restricted"])
        self.assertEqual(plain, ([], []))
        for text in texts:
            self.assertIn("\n[]\n", text)
            self.assertIn("--clear-", text)
            self.assertIn("delete the [] line", text)
            self.assertNotIn("\n[]\n", render_gcloud.uncomment(text))

    def test_a_rule_switched_on_whole_has_no_hidden_extras(self):
        # Nothing is restricted, so each rule is one switch-on. Switching it on must give the rule the module builds,
        # not the creation projects, BigQuery placeholder or DockerRead entry that have their own conditions.
        args, _, annotated, texts = self.render(self.CASES["nothing_restricted"] + " --serverless-folder all --serverless-identity " + self.CREDENTIAL)
        switched_on = render_gcloud.uncomment("".join(texts))
        for absent in ("52212564371", "BIGQUERY_CONNECTION_ACCOUNT", "DockerRead", "container.googleapis.com"):
            self.assertNotIn(absent, switched_on)
        full_args = render_gcloud.parse_args("--region us-east4 --compute-project 111 --serverless-folder all --serverless-identity".split() + [self.CREDENTIAL])
        built = render_gcloud.build(full_args)
        for switchable, rules in zip(annotated, built):
            self.assertEqual([r for r in render_gcloud.enabled(switchable) if r["title"] in {x["title"] for x in rules}], rules)

    def test_any_identity_serverless_note(self):
        ingress = self.render(self.CASES["serverless_only"])[3][0]
        self.assertIn("admits any identity", ingress)
        self.assertNotIn("named identities do", ingress)

    def test_printed_commands_restrict_what_was_named(self):
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, str(ROOT / "scripts" / "render_gcloud.py"), *self.CASES["existing_perimeter"].split(), "--out", folder],
                                    capture_output=True, text=True)
        self.assertIn("If the perimeter already exists", result.stdout)
        self.assertIn("--perimeter-restricted-services=bigquery.googleapis.com,container.googleapis.com,storage.googleapis.com", result.stdout)

    def test_labels(self):
        args = render_gcloud.parse_args((self.CASES["serverless_only"] + " --annotate --label 111=prod workspace project").split(" --label ")[0].split()
                                        + ["--label", "111=prod workspace project"])
        ingress, _ = render_gcloud.build_annotated(args, set(render_gcloud.SERVICES))
        self.assertIn('"projects/111"  # prod workspace project', render_gcloud.annotated_yaml(ingress, args))

    def test_rejects_mistakes(self):
        def rejected(flags):
            with contextlib.redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
                render_gcloud.parse_args(flags.split())
            return error.getvalue()
        base = "--region us-central1 --compute-project 1 "
        self.assertIn("needs --annotate", rejected(base + "--label 1=x"))
        self.assertIn("isn't a service name", rejected(base + "--restricted-service storage"))
        self.assertIn("VALUE=TEXT", rejected(base + "--annotate --label 1"))
        for broken in ("1=a\u2028- title: injected", "1=a\rb", "1=a\x85b"):
            with contextlib.redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
                render_gcloud.parse_args(base.split() + ["--annotate", "--label", broken])
            self.assertIn("on one line", error.getvalue())
        with contextlib.redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
            render_gcloud.parse_args(base.split() + ["--annotate", "--label", "1=a", "--label", "1=b"])
        self.assertIn("given twice", error.getvalue())
        self.assertIn("leave out --restricted-service", rejected(base + "--merge-with p.json --restricted-service storage.googleapis.com"))

    def test_warns_when_storage_isnt_restricted(self):
        for extra in ([], ["--annotate"]):
            with tempfile.TemporaryDirectory() as folder, self.subTest(extra):
                result = subprocess.run([sys.executable, str(ROOT / "scripts" / "render_gcloud.py"), *self.CASES["nothing_restricted"].split(),
                                         *extra, "--out", folder], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Warning: The perimeter doesn't protect storage.googleapis.com", result.stdout)
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, str(ROOT / "scripts" / "render_gcloud.py"), *self.CASES["existing_perimeter"].split(),
                                     "--out", folder], capture_output=True, text=True)
        self.assertNotIn("doesn't protect storage.googleapis.com", result.stdout)

    def test_principal_identities_take_labels(self):
        principal = "principal://iam.googleapis.com/locations/global/workforcePools/pool/subject/ana"
        args = render_gcloud.parse_args(["--region", "us-east4", "--compute-project", "111", "--serverless-folder", "all",
                                         "--serverless-identity", principal, "--annotate", "--label", f"{principal}=workforce user"])
        ingress, _ = render_gcloud.build_annotated(args, set(render_gcloud.SERVICES))
        self.assertIn(f'"{principal}"  # workforce user', render_gcloud.annotated_yaml(ingress, args))
        self.assertEqual(args.used_labels, {principal})

    def test_a_label_that_matches_nothing_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, str(ROOT / "scripts" / "render_gcloud.py"), *self.CASES["serverless_only"].split(), "--annotate",
                                     "--label", "111=prod", "--label", "999=typo", "--label", "db-1@prod-gcp-us-west4.iam.gserviceaccount.com=no prefix",
                                     "--out", folder], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--label 999 matches nothing", result.stdout)
        self.assertIn("--label db-1@prod-gcp-us-west4.iam.gserviceaccount.com matches nothing", result.stdout)
        self.assertNotIn("--label 111 matches nothing", result.stdout)

    def test_merge_leaves_the_owners_rules_as_exported(self):
        owner = MergeWithExistingPerimeter.OWNER_RULE
        audit = {**owner, "title": "databricks-audit-log-delivery"}
        perimeter = {"name": "accessPolicies/42/servicePerimeters/shared", "status": {
            "resources": ["projects/1", "projects/3"], "restrictedServices": ["storage.googleapis.com"], "ingressPolicies": [owner, audit]}}
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "perimeter.json").write_text(json.dumps(perimeter), encoding="utf-8")
            result = subprocess.run([sys.executable, str(ROOT / "scripts" / "render_gcloud.py"), *MergeWithExistingPerimeter.FLAGS.split(), "--annotate",
                                     "--merge-with", f"{folder}/perimeter.json", "--out", folder], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            text = Path(folder, "ingress.yaml").read_text(encoding="utf-8")
        plain = "\n".join(render_gcloud.to_yaml([owner]))
        self.assertIn(plain, text)
        self.assertEqual(text.count('"databricks-audit-log-delivery"'), 1, "a switch-on never displaces the owner's rule")
        self.assertIn("## Databricks' control plane", text)


class RenderWarnings(unittest.TestCase):
    def run_render(self, flags):
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, str(ROOT / "scripts" / "render_gcloud.py"), *flags.split(), "--out", folder],
                                    capture_output=True, text=True)
            egress = Path(folder, "egress.yaml").read_text(encoding="utf-8") if result.returncode == 0 else ""
        return result, egress

    def test_rejects_a_bad_perimeter_name_and_odd_digits(self):
        for flags, message in (("--name x;touch", "isn't a perimeter name"), ("--name 1abc", "isn't a perimeter name"),
                               ("--compute-project \u00b2\u00b3", "is not a project number")):
            result, _ = self.run_render(f"--region us-central1 --data-project 3 {flags}")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)

    def test_bash_note_and_no_enforce_without_storage(self):
        result, _ = self.run_render("--region us-east4 --compute-project 1 --restricted-service pubsub.googleapis.com")
        self.assertIn("In PowerShell, end each continued line with a backtick", result.stdout)
        self.assertIn("Don't enforce it yet", result.stdout)
        self.assertNotIn("dry-run enforce", result.stdout)
        plain, _ = self.run_render("--region us-east4 --compute-project 1")
        self.assertIn("dry-run enforce databricks", plain.stdout)

    def test_placeholders_and_the_check_step(self):
        result, _ = self.run_render("--region us-central1 --compute-project 1 --serverless-folder all "
                                    "--serverless-identity serviceAccount:CREDENTIAL@uc-uscentral1.iam.gserviceaccount.com")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("holds CREDENTIAL, which looks like a placeholder", result.stdout)
        self.assertIn("python scripts/check_rules.py", result.stdout)
        clean, _ = self.run_render("--region us-central1 --compute-project 1 --serverless-folder all "
                                   "--serverless-identity serviceAccount:db-uc-credential-x@uc-uscentral1.iam.gserviceaccount.com")
        self.assertNotIn("placeholder", clean.stdout)

    def test_any_identity_from_the_folder_warns(self):
        result, _ = self.run_render("--region us-west4 --compute-project 1 --no-classic --serverless-folder all --any-serverless-identity")
        self.assertIn("admits any identity from the serverless folder", result.stdout)
        endpoint, _ = self.run_render("--region us-west4 --compute-project 1 --no-classic --any-serverless-identity "
                                      "--serverless-psc-endpoint projects/p/global/forwardingRules/r")
        self.assertNotIn("admits any identity", endpoint.stdout)

    def test_system_tables_egress(self):
        result, egress = self.run_render("--region us-central1 --compute-project 1 --system-tables-egress")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"databricks-system-tables"', egress)
        plain, egress = self.run_render("--region us-central1 --compute-project 1")
        self.assertNotIn("databricks-system-tables", egress)
        refused, _ = self.run_render("--region us-central1 --compute-project 1 --no-classic --system-tables-egress")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("--system-tables-egress is for classic compute", refused.stderr)
        _, annotated = self.run_render("--region us-central1 --compute-project 1 --system-tables-egress --annotate")
        self.assertEqual(annotated.count('"databricks-system-tables"'), 1, "an active rule, with no switch-on copy")


class CheckRules(unittest.TestCase):
    def test_uncomment_keeps_notes(self):
        text = "## note\n- a: 1\n## when to switch on\n# - b: 2\n#   c: 3  # inline\n"
        self.assertEqual(render_gcloud.uncomment(text), "## note\n- a: 1\n## when to switch on\n- b: 2\n  c: 3  # inline\n")

    def test_uncomment_leaves_a_readers_own_comments(self):
        entry = "## when to switch on\n    # - b: 2\n    #   c: 3\n"
        for own in ("# Our admins: from the office\n- a: 1\n", "# - title: \"retired\"\n- a: 1\n", "## note\n# Our admins: from the office\n- a: 1\n"):
            with self.subTest(own):
                self.assertEqual(render_gcloud.uncomment(own), own)
                self.assertEqual(render_gcloud.uncomment(entry + own), "## when to switch on\n    - b: 2\n      c: 3\n" + own)

    def test_finds_numbers_however_they_are_quoted(self):
        ours, other = check_rules.check_numbers("- resource: projects/570609266169\n- projects/111\n- 'projects/222'\n- \"projects/333\"  # was projects/444\n"
                                                "# projects/555\n- //compute.googleapis.com/projects/666/global/networks/n\n")
        self.assertEqual(ours, ["projects/570609266169"])
        self.assertEqual(other, ["projects/111", "projects/222", "projects/333"])

    def test_without_gcloud_it_says_what_it_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "egress.yaml").write_text("[]\n", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(check_rules.main([str(Path(folder, "*.yaml")), "--no-gcloud"]), 0)
        self.assertIn("rules open to everyone", out.getvalue())
        self.assertNotIn("All checks passed", out.getvalue())

    def test_lists_numbers_that_arent_databricks(self):
        ours, other = check_rules.check_numbers('- resource: "projects/570609266169"\n- "projects/111"\n- resource: "folders/507406462483"')
        self.assertEqual(ours, ["folders/507406462483", "projects/570609266169"])
        self.assertEqual(other, ["projects/111"])

    def test_a_file_that_isnt_rules_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "ingress.yaml")
            path.write_text('- title: "x"\n  ingresFrom:\n    identityType: "ANY_IDENTITY"\n', encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(check_rules.main([str(path), "--no-gcloud"]), 1)
        self.assertIn("isn't a list of ingress or egress rules", out.getvalue())

    @unittest.skipIf(os.name == "nt", "a planted gcloud here is a shell script")
    def test_a_gcloud_in_the_current_folder_doesnt_run(self):
        # An empty entry in PATH means the current folder, where the rule files are.
        with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
            marker = Path(folder, "ran")
            planted = Path(folder, "gcloud")
            planted.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n", encoding="utf-8")
            planted.chmod(0o755)
            stack.callback(os.chdir, os.getcwd())
            os.chdir(folder)
            stack.enter_context(mock.patch.dict(os.environ, {"PATH": os.pathsep + "." + os.pathsep + os.environ.get("PATH", "")}))
            found = check_rules.find_gcloud()
            check_rules.gcloud_python()
            self.assertFalse(marker.exists(), "the planted gcloud ran")
            self.assertNotEqual(found and Path(found).resolve().parent, Path(folder).resolve())

    def test_a_file_it_cant_read_fails_and_the_rest_are_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            binary, good = Path(folder, "binary.yaml"), Path(folder, "egress.yaml")
            binary.write_bytes(b"\xff\xfe\x00bad")
            good.write_text("[]\n", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(check_rules.main([str(Path(folder, "missing.yaml")), str(binary), str(good), "--no-gcloud"]), 1)
        self.assertIn("missing.yaml: can't read it", out.getvalue())
        self.assertIn("binary.yaml: can't read it", out.getvalue())
        self.assertIn("egress.yaml: no rules", out.getvalue())

    def test_placeholders_fail_without_gcloud(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "ingress.yaml")
            path.write_text('- title: "x"\n  ingressFrom:\n    identityType: "ANY_IDENTITY"\n    sources:\n    - resource: "projects/1"\n'
                            '  ingressTo:\n    resources:\n    - "projects/AUDIT_LOG_BUCKET_PROJECT_NUMBER"\n', encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(check_rules.main([str(path), "--no-gcloud"]), 1)
        self.assertIn("replace the placeholder AUDIT_LOG_BUCKET_PROJECT_NUMBER", out.getvalue())


class CheckRulesWithGcloud(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        needs(check_rules.parser_available(), "the Google Cloud SDK isn't installed, or its parser didn't load")

    def check(self, files):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = check_rules.main([str(f) for f in files])
        return code, out.getvalue()

    def test_annotated_files_parse_as_written_and_switched_on(self):
        for name, flags in AnnotatedRules.CASES.items():
            with tempfile.TemporaryDirectory() as folder, self.subTest(name):
                result = subprocess.run([sys.executable, str(ROOT / "scripts" / "render_gcloud.py"), *flags.split(), "--annotate", "--out", folder],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                code, out = self.check([Path(folder, "ingress.yaml"), Path(folder, "egress.yaml")])
                self.assertEqual(code, 0, out)
                self.assertIn("with every entry switched on: gcloud reads", out)

    def test_a_module_next_to_the_files_doesnt_run(self):
        # A json.py in the current folder would replace the standard module if the
        # parser's Python looked there.
        with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
            marker = Path(folder, "ran")
            Path(folder, "json.py").write_text(f"open({str(marker)!r}, 'w').close()\nfrom importlib import import_module\n", encoding="utf-8")
            rule = render_gcloud.build(render_gcloud.parse_args("--region us-central1 --compute-project 1".split()))[0]
            Path(folder, "ingress.yaml").write_text("\n".join(render_gcloud.to_yaml(rule)) + "\n", encoding="utf-8")
            stack.callback(os.chdir, os.getcwd())
            os.chdir(folder)
            code, out = self.check([Path("ingress.yaml")])
            self.assertEqual(code, 0, out)
            self.assertFalse(marker.exists(), "the planted json.py ran")

    def rules(self, direction, identity, sources=(), resources=("projects/1",)):
        origin = {**identity, **({"sources": list(sources)} if sources else {})}
        return [{"title": "partner access", f"{direction}From": origin,
                 f"{direction}To": {"resources": list(resources), "operations": [{"serviceName": "storage.googleapis.com", "methodSelectors": [{"method": "*"}]}]}}]

    def test_rules_open_to_everyone_fail_unless_accepted(self):
        anywhere, office = [{"accessLevel": "*"}], [{"accessLevel": "accessPolicies/1/accessLevels/office"}]
        anyone, named = {"identityType": "ANY_IDENTITY"}, {"identities": ["user:ana@example.com"]}
        for direction, rules, problem in (
            ("ingress", self.rules("ingress", anyone, anywhere), "admits any identity from anywhere"),
            ("ingress", self.rules("ingress", {"identityType": "ANY_USER_ACCOUNT"}, office + anywhere), "admits any user account from anywhere"),
            ("egress", self.rules("egress", named, resources=["*"]), "lets requests out to every project"),
            ("ingress", self.rules("ingress", named, anywhere), None),
            ("ingress", self.rules("ingress", anyone, office, ["*"]), None),
            ("egress", self.rules("egress", anyone), None),
        ):
            with tempfile.TemporaryDirectory() as folder, self.subTest(problem=problem, rules=rules):
                path = Path(folder, f"{direction}.yaml")
                path.write_text("# Agreed with: the partner team\n" + "\n".join(render_gcloud.to_yaml(rules)) + "\n", encoding="utf-8")
                code, out = self.check([path])
                self.assertEqual(code, 1 if problem else 0, out)
                if problem:
                    self.assertEqual(out.count(problem), 1, out)
                    self.assertIn("--allow-open 'partner access'", out)
                    code, out = self.check([path, "--allow-open", "partner access"])
                    self.assertEqual(code, 0, out)
                    self.assertIn(f"{problem}, accepted", out)

    def test_unknown_fields_fail(self):
        rule = render_gcloud.build(render_gcloud.parse_args("--region us-central1 --compute-project 1".split()))[0][0]
        nested = json.loads(json.dumps(rule).replace('"methodSelectors"', '"methodSelector"'))
        for broken, field in (({**rule, "ingressFrm": {"identityType": "ANY_IDENTITY"}}, "ingressFrm"), (nested, "methodSelector")):
            with tempfile.TemporaryDirectory() as folder, self.subTest(field):
                path = Path(folder, "ingress.yaml")
                path.write_text("\n".join(render_gcloud.to_yaml([broken])) + "\n", encoding="utf-8")
                code, out = self.check([path])
                self.assertEqual(code, 1)
                self.assertIn(field, out)


class Samples(unittest.TestCase):
    def test_samples_match_the_generator(self):
        readme = (ROOT / "gcloud" / "README.md").read_text(encoding="utf-8")
        commands = [c for c in re.findall(r"```bash\n(.*?)```", readme, re.S) if "render_gcloud.py" in c]
        self.assertTrue(commands)
        for command in commands:
            flags = shlex.split(command.replace("\\\n", " "))[2:]
            prefix = "sample-annotated-" if "--annotate" in flags else "sample-"
            with tempfile.TemporaryDirectory() as folder, self.subTest(prefix):
                result = subprocess.run([sys.executable, str(ROOT / "scripts" / "render_gcloud.py"), *flags, "--out", folder], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                for direction in ("ingress", "egress"):
                    self.assertEqual(Path(folder, f"{direction}.yaml").read_text(encoding="utf-8"),
                                     (ROOT / "gcloud" / f"{prefix}{direction}.yaml").read_text(encoding="utf-8"), f"regenerate {prefix}{direction}.yaml")


if __name__ == "__main__":
    unittest.main()
