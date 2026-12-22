"""The gcloud renderer and the Terraform module must produce the same rules.

Plans the module with the real Google provider. A plan that only creates
resources makes no API calls, so a made-up token is enough and nothing is
created.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import render_gcloud  # noqa: E402

CREDENTIAL = "db-uc-credential-example@uc-uscentral1.iam.gserviceaccount.com"
WORKSPACE = "db-1234567890123456@prod-gcp-us-central1.iam.gserviceaccount.com"
ENDPOINT = "projects/example/global/forwardingRules/one"

CASES = {
    "classic": (
        {"regions": ["us-east4"], "compute_project_numbers": ["111"], "data_project_numbers": ["333"]},
        "--region us-east4 --compute-project 111 --data-project 333",
    ),
    "everything": (
        {
            "regions": ["us-central1", "europe-west3"],
            "compute_project_numbers": ["111", "222"],
            "data_project_numbers": ["333"],
            "classic_compute": {"workspace_creation": True, "system_tables_egress": True},
            "serverless": {
                "folder_scope": "regional",
                "psc_endpoints": [ENDPOINT],
                "storage_credential_service_accounts": [CREDENTIAL],
                "workspace_service_accounts": [WORKSPACE],
            },
            "bigquery_federation": True,
            "audit_log_delivery": {"project_numbers": ["333"]},
        },
        "--region us-central1 --region europe-west3 --compute-project 111 --compute-project 222 --data-project 333 "
        f"--workspace-creation --system-tables-egress --serverless-folder regional --serverless-psc-endpoint {ENDPOINT} "
        f"--serverless-identity serviceAccount:{CREDENTIAL} --serverless-identity serviceAccount:{WORKSPACE} "
        "--bigquery-federation --audit-log-project 333",
    ),
    "serverless_only": (
        {
            "regions": ["us-west4"],
            "compute_project_numbers": ["111"],
            "classic_compute": {"enabled": False},
            "serverless": {"folder_scope": "all", "allow_any_identity": True},
        },
        "--region us-west4 --compute-project 111 --no-classic --serverless-folder all --any-serverless-identity",
    ),
    "folders": (
        {
            "regions": ["us-central1"],
            "compute_project_numbers": ["111"],
            "compute_folder_numbers": ["777"],
            "data_folder_numbers": ["888", "889"],
            "serverless": {"folder_scope": "all", "storage_credential_service_accounts": [CREDENTIAL]},
            "audit_log_delivery": {"project_numbers": ["444"]},
        },
        "--region us-central1 --compute-project 111 --compute-folder 777 --data-folder 888 --data-folder 889 "
        f"--serverless-folder all --serverless-identity serviceAccount:{CREDENTIAL} --audit-log-project 444",
    ),
    "data_only": (
        {"regions": ["me-central2"], "data_project_numbers": ["333"]},
        "--region me-central2 --data-project 333",
    ),
}


def normalized(rules):
    return sorted(rules, key=lambda r: r["title"])


class GcloudMatchesTerraform(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """One plan with every case in it, so the provider starts once."""
        if not shutil.which("terraform"):
            # check.sh sets VPC_SC_STRICT_TESTS under GitHub Actions, where a skip would hide the check.
            if os.environ.get("VPC_SC_STRICT_TESTS") == "1":
                raise AssertionError("terraform isn't installed, and VPC_SC_STRICT_TESTS=1 doesn't allow skipping")
            raise unittest.SkipTest("terraform isn't installed")
        modules = {}
        for name, (variables, _) in CASES.items():
            modules[name] = {"source": (ROOT / "modules" / "databricks-vpc-sc").as_posix(), "access_policy_id": "1", "name": name, **variables}
        outputs = {name: {"value": {"ingress": f"${{module.{name}.ingress_policies}}", "egress": f"${{module.{name}.egress_policies}}"}} for name in CASES}

        env = {**os.environ, "GOOGLE_OAUTH_ACCESS_TOKEN": "not-a-token"}
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "main.tf.json").write_text(json.dumps({"module": modules, "output": outputs}), encoding="utf-8")

            # Without a lock file, init reinstalls the provider into the shared
            # cache while check.sh's other tests are running it.
            lock = ROOT / "modules" / "databricks-vpc-sc" / ".terraform.lock.hcl"
            if lock.exists():
                shutil.copy(lock, folder)

            def terraform(*arguments):
                result = subprocess.run(["terraform", *arguments], cwd=folder, env=env, capture_output=True, text=True, encoding="utf-8")
                if result.returncode:
                    raise AssertionError(result.stdout + result.stderr)
                return result.stdout

            terraform("init", "-input=false", "-no-color")
            terraform("plan", "-input=false", "-no-color", "-out=plan")
            cls.planned = json.loads(terraform("show", "-json", "plan"))["planned_values"]["outputs"]

    def test_same_rules(self):
        for name, (_, flags) in CASES.items():
            with self.subTest(name):
                ingress, egress = render_gcloud.build(render_gcloud.parse_args(flags.split()))
                planned = self.planned[name]["value"]
                self.assertEqual(normalized(ingress), normalized(planned["ingress"]))
                self.assertEqual(normalized(egress), normalized(planned["egress"]))


if __name__ == "__main__":
    unittest.main()
