"""Tests for the scripts that don't need Terraform or a network."""

import contextlib
import io
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import render_gcloud  # noqa: E402
import summarize_violations  # noqa: E402
import update_regions  # noqa: E402

try:
    import yaml
except ImportError:
    yaml = None


def denial(direction, principal, source="", target="projects/222222222222", service="storage.googleapis.com",
           reason="NETWORK_NOT_IN_SAME_SERVICE_PERIMETER", dry_run=True, method="google.storage.objects.get"):
    metadata = {
        "@type": "type.googleapis.com/google.cloud.audit.VpcServiceControlAuditMetadata",
        "violationReason": reason,
        f"{direction}Violations": [{"source": source, "targetResource": target}],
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

    def test_groups_and_orders_by_count(self):
        entries = [self.CASES[0][0]] * 3 + [self.CASES[3][0]]
        text = summarize(entries).stdout.decode()
        self.assertIn("2 groups of denials in 4 log entries", text)
        self.assertLess(text.index("3x  dry run"), text.index("1x  dry run"))

    def test_names_databricks_projects(self):
        self.assertIn("Databricks control plane, us-east4", summarize([self.CASES[1][0]]).stdout.decode())

    def test_gate(self):
        self.assertEqual(summarize([], "--fail-if-any").returncode, 0)
        self.assertEqual(summarize([self.CASES[0][0]], "--fail-if-any").returncode, 1)
        self.assertEqual(summarize([self.CASES[0][0]]).returncode, 0)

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

    @unittest.skipUnless(yaml, "PyYAML isn't installed")
    def test_yaml_reads_back_unchanged(self):
        flags = ("--region us-central1 --compute-project 1 --data-project 3 --serverless-folder all --serverless-identity user:a@example.com "
                 "--serverless-psc-endpoint projects/p/global/forwardingRules/r --audit-log-project 3")
        for rules in render_gcloud.build(render_gcloud.parse_args(flags.split())):
            self.assertEqual(yaml.safe_load("\n".join(render_gcloud.to_yaml(rules))), rules)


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
"""

    def test_parses_the_page(self):
        data = update_regions.parse(self.PAGE)
        self.assertEqual(data["all_regions_serverless_folder"], "1")
        self.assertEqual(data["regions"]["us-test1"]["control_plane_projects"], ["10", "11", "12"])
        self.assertEqual(data["regions"]["us-test1"]["system_tables_projects"], [])
        self.assertEqual(data["regions"]["us-test1"]["serverless_folder"], "2")

    def test_fails_loudly_when_the_page_changes(self):
        for broken in (self.PAGE.replace("asset project #", "assets"), self.PAGE.replace("All regions", "Global"), self.PAGE.replace('id="psc"', 'id="x"')):
            with self.assertRaises(ValueError):
                update_regions.parse(broken)

    def test_committed_files_agree(self):
        data = json.loads(update_regions.DATA.read_text(encoding="utf-8"))
        self.assertEqual(update_regions.TABLE.read_text(encoding="utf-8"), update_regions.to_table(data))


if __name__ == "__main__":
    unittest.main()
