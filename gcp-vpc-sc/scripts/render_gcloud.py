#!/usr/bin/env python3
"""Write the perimeter's rules as YAML for gcloud, for teams that don't use Terraform.

    python scripts/render_gcloud.py --region us-central1 \\
        --compute-project 111111111111 --compute-project 222222222222 \\
        --data-project 333333333333 \\
        --serverless-folder all \\
        --serverless-identity serviceAccount:CREDENTIAL@uc-uscentral1.iam.gserviceaccount.com \\
        --out out

Writes ingress.yaml and egress.yaml to the output folder, and prints the gcloud
commands that use them. It changes nothing in Google Cloud.

The rules are the same ones the Terraform module builds; tests/ compares the two.
"""

import argparse
import json
import sys
from pathlib import Path

CATALOG = json.loads((Path(__file__).resolve().parent.parent / "modules" / "databricks-vpc-sc" / "regions.json").read_text(encoding="utf-8"))

SERVICES = [
    "bigquery.googleapis.com",
    "cloudkms.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "compute.googleapis.com",
    "iam.googleapis.com",
    "logging.googleapis.com",
    "serviceusage.googleapis.com",
    "storage.googleapis.com",
]
LOG_DELIVERY = "serviceAccount:log-delivery@databricks-prod-master.iam.gserviceaccount.com"


def unique(items):
    return list(dict.fromkeys(items))


def operations(services):
    return [{"serviceName": s, "methodSelectors": [{"method": m} for m in methods]} for s, methods in sorted(services.items())]


def ingress_rule(title, sources, projects, services, identities=None):
    who = {"identities": identities} if identities else {"identityType": "ANY_IDENTITY"}
    return {
        "title": title,
        "ingressFrom": {**who, "sources": sources},
        "ingressTo": {"resources": [f"projects/{p}" for p in projects], "operations": operations(services)},
    }


def build(args):
    """Return (ingress, egress) in the perimeter API's format."""
    regions = [CATALOG["regions"][r] for r in args.region]

    def numbers(field):
        return unique(n for r in regions for n in r[field])

    def projects(values):
        return [{"resource": f"projects/{n}"} for n in unique(values)]

    control_plane = numbers("control_plane_projects") + numbers("unity_catalog_projects")
    creation = CATALOG["regions"]["us-central1"]["control_plane_projects"] if args.workspace_creation else []
    everything = args.compute_project + args.data_project
    data_services = {"storage.googleapis.com": ["*"]}
    if args.bigquery_federation:
        data_services["bigquery.googleapis.com"] = ["*"]
    control_services = {s: ["*"] for s in SERVICES if args.classic or s != "compute.googleapis.com"}

    ingress = []
    if args.audit_log_project:
        ingress.append(ingress_rule("databricks-audit-log-delivery", projects(numbers("audit_log_projects")),
                                    args.audit_log_project, {"storage.googleapis.com": ["*"]}, [LOG_DELIVERY]))
    if args.compute_project:
        ingress.append(ingress_rule("databricks-control-plane", projects(control_plane + creation), args.compute_project, control_services))
    if args.data_project:
        ingress.append(ingress_rule("databricks-control-plane-data", projects(control_plane), args.data_project, data_services))
    if args.serverless_folder:
        folders = [CATALOG["all_regions_serverless_folder"]] if args.serverless_folder == "all" else unique(r["serverless_folder"] for r in regions)
        ingress.append(ingress_rule("databricks-serverless-folder", [{"resource": f"folders/{f}"} for f in folders],
                                    everything, data_services, args.serverless_identity))
    if args.serverless_psc_endpoint:
        endpoints = [{"pscEndpoint": {"forwardingRule": f"//compute.googleapis.com/{e[e.index('projects/'):]}"}} for e in args.serverless_psc_endpoint]
        ingress.append(ingress_rule("databricks-serverless-psc-endpoint", endpoints, everything, data_services, args.serverless_identity))

    egress = []
    if args.compute_project and args.classic:
        targets = unique(numbers("asset_projects") + numbers("control_plane_projects"))
        egress.append({
            "title": "databricks-managed-resources",
            "egressFrom": {"identityType": "ANY_IDENTITY"},
            "egressTo": {
                "resources": [f"projects/{p}" for p in targets],
                "operations": operations({"compute.googleapis.com": ["InstancesService.BulkInsert"], "storage.googleapis.com": ["*"]}),
            },
        })
    return ingress, egress


def to_yaml(value, indent=0):
    """YAML for the dicts, lists and strings above. Every string is quoted."""
    pad = "  " * indent
    lines = []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)):
                lines += [f"{pad}{key}:", *to_yaml(item, indent if isinstance(item, list) else indent + 1)]
            else:
                lines.append(f"{pad}{key}: {json.dumps(item)}")
    else:
        for item in value:
            if isinstance(item, dict):
                first, *rest = to_yaml(item, indent + 1)
                lines += [f"{pad}- {first.strip()}", *rest]
            else:
                lines.append(f"{pad}- {json.dumps(item)}")
    return lines


def commands(args, out):
    members = ",".join(f"projects/{p}" for p in args.compute_project + args.data_project)
    files = " \\\n".join([
        f"  --perimeter-ingress-policies={out / 'ingress.yaml'}",
        f"  --perimeter-egress-policies={out / 'egress.yaml'}",
    ])
    return f"""
1. Create the perimeter in dry run. Nothing is blocked:

gcloud access-context-manager perimeters dry-run create {args.name} \\
  --policy=POLICY_NUMBER \\
  --perimeter-title={args.name} \\
  --perimeter-type=regular \\
  --perimeter-resources={members} \\
  --perimeter-restricted-services={','.join(SERVICES)} \\
{files}

2. After you change a rule file, update the dry run:

gcloud access-context-manager perimeters dry-run update {args.name} \\
  --policy=POLICY_NUMBER \\
  --set-ingress-policies={out / 'ingress.yaml'} \\
  --set-egress-policies={out / 'egress.yaml'}

3. Once the dry-run log is clean, enforce it:

gcloud access-context-manager perimeters dry-run enforce {args.name} --policy=POLICY_NUMBER
"""


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--region", action="append", required=True, choices=sorted(CATALOG["regions"]), metavar="REGION", help="workspace region; repeat for more")
    parser.add_argument("--compute-project", action="append", default=[], metavar="NUMBER", help="project Databricks runs in; repeat for more")
    parser.add_argument("--data-project", action="append", default=[], metavar="NUMBER", help="other project with data; repeat for more")
    parser.add_argument("--no-classic", dest="classic", action="store_false", help="serverless only, no clusters in your VPC")
    parser.add_argument("--workspace-creation", action="store_true", help="also admit the us-central1 control plane, needed while you create workspaces")
    parser.add_argument("--serverless-folder", choices=["all", "regional"], help="admit the Databricks serverless folder")
    parser.add_argument("--serverless-psc-endpoint", action="append", default=[], metavar="URI", help="admit a dedicated endpoint; repeat for more")
    parser.add_argument("--serverless-identity", action="append", default=[], metavar="IDENTITY", help="for example serviceAccount:NAME@PROJECT.iam.gserviceaccount.com; repeat for more")
    parser.add_argument("--any-serverless-identity", action="store_true", help="don't limit serverless access to named identities")
    parser.add_argument("--bigquery-federation", action="store_true", help="also admit the control plane and serverless compute to BigQuery")
    parser.add_argument("--audit-log-project", action="append", default=[], metavar="NUMBER", help="perimeter project with the audit log bucket")
    parser.add_argument("--name", default="databricks", help="perimeter name (default: databricks)")
    parser.add_argument("--out", type=Path, default=Path("out"), help="output folder (default: out)")
    args = parser.parse_args(argv)

    for value in args.compute_project + args.data_project + args.audit_log_project:
        if not value.isdigit():
            parser.error(f"{value!r} is not a project number. Find it with: gcloud projects describe PROJECT_ID --format='value(projectNumber)'")
    if not args.compute_project + args.data_project:
        parser.error("give at least one --compute-project or --data-project")
    if set(args.compute_project) & set(args.data_project):
        parser.error("list each project once, as --compute-project or --data-project")
    if not set(args.audit_log_project) <= set(args.compute_project + args.data_project):
        parser.error("--audit-log-project must be one of the perimeter's projects")
    if args.serverless_folder or args.serverless_psc_endpoint:
        if bool(args.serverless_identity) == args.any_serverless_identity:
            parser.error("serverless access needs either --serverless-identity or --any-serverless-identity")
        for endpoint in args.serverless_psc_endpoint:
            if "projects/" not in endpoint or "/global/forwardingRules/" not in endpoint:
                parser.error(f"{endpoint!r} doesn't end in projects/PROJECT/global/forwardingRules/NAME")
    elif args.serverless_identity or args.any_serverless_identity:
        parser.error("add --serverless-folder or --serverless-psc-endpoint to say where serverless compute connects from")
    return args


def main():
    args = parse_args()
    ingress, egress = build(args)
    args.out.mkdir(parents=True, exist_ok=True)
    for name, rules in {"ingress.yaml": ingress, "egress.yaml": egress}.items():
        body = "\n".join(to_yaml(rules)) if rules else "[]"
        (args.out / name).write_text(body + "\n", encoding="utf-8", newline="\n")
        print(f"Wrote {args.out / name}: {len(rules)} rules")
    print(commands(args, args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
