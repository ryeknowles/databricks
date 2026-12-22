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

If your projects are already in a perimeter, export it and add --merge-with:

    gcloud access-context-manager perimeters describe PERIMETER \\
        --policy=POLICY_NUMBER --format=json > perimeter.json
    python scripts/render_gcloud.py ... --merge-with perimeter.json

The files then hold the perimeter's own rules followed by Databricks' rules,
because gcloud's --set-ingress-policies replaces the whole list.

The rules are the same ones the Terraform module builds; tests/ compares the two.
"""

import argparse
import json
import re
import shlex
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


def only_restricted(rules, direction, restricted):
    """Drop operations on services the perimeter doesn't protect, and rules left with none, as the module does."""
    kept = []
    for rule in rules:
        to = rule[f"{direction}To"]
        to["operations"] = [o for o in to["operations"] if o["serviceName"] in restricted]
        if to["operations"]:
            kept.append(rule)
    return kept


def build(args, restricted=SERVICES):
    """Return (ingress, egress) in the perimeter API's format."""
    ingress, egress = build_all(args)
    return only_restricted(ingress, "ingress", restricted), only_restricted(egress, "egress", restricted)


def build_all(args):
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
    """YAML for the rules above, and for rules exported from a perimeter. Every string is quoted."""
    pad = "  " * indent
    lines = []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item:
                lines += [f"{pad}{key}:", *to_yaml(item, indent if isinstance(item, list) else indent + 1)]
            else:
                lines.append(f"{pad}{key}: {json.dumps(item)}")
    else:
        for item in value:
            if isinstance(item, dict) and item:
                first, *rest = to_yaml(item, indent + 1)
                lines += [f"{pad}- {first.strip()}", *rest]
            else:
                lines.append(f"{pad}- {json.dumps(item)}")
    return lines


def shell_path(path):
    """For the printed commands, which are for bash: on Windows it would drop the backslashes."""
    return shlex.quote(path.as_posix())


def rule_flags(prefix, ingress, egress, folder, names=("ingress.yaml", "egress.yaml")):
    """--set-... for each list that has rules, --clear-... for an empty one: gcloud refuses an empty file."""
    flags = []
    for direction, rules, name in (("ingress", ingress, names[0]), ("egress", egress, names[1])):
        flags.append(f"  --{prefix}-{direction}-policies={shell_path(folder / name)}" if rules else f"  --clear-{direction}-policies")
    return flags


CONTINUE = " \\\n"


def commands(args, out, ingress, egress):
    members = ",".join(f"projects/{p}" for p in args.compute_project + args.data_project)
    create = CONTINUE.join([
        f"  --perimeter-restricted-services={','.join(SERVICES)}",
        *[f"  --perimeter-{d}-policies={shell_path(out / (d + '.yaml'))}" for d, rules in (("ingress", ingress), ("egress", egress)) if rules],
    ])
    update = CONTINUE.join(rule_flags("set", ingress, egress, out))
    return f"""
1. Create the perimeter in dry run. Nothing is blocked:

gcloud access-context-manager perimeters dry-run create {args.name} \\
  --policy=POLICY_NUMBER \\
  --perimeter-title={args.name} \\
  --perimeter-type=regular \\
  --perimeter-resources={members} \\
{create}

2. After you change a rule file, update the dry run:

gcloud access-context-manager perimeters dry-run update {args.name} \\
  --policy=POLICY_NUMBER \\
{update}

3. Once the dry-run log is clean, enforce it:

gcloud access-context-manager perimeters dry-run enforce {args.name} --policy=POLICY_NUMBER
"""


def read_json(path):
    # Accepts the byte order marks that PowerShell's > adds.
    raw = Path(path).read_bytes()
    return json.loads(raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"))


def starting_config(perimeter):
    """The configuration gcloud's dry-run update starts from: the dry run if the
    perimeter has its own, otherwise a copy of the enforced configuration."""
    if perimeter.get("useExplicitDryRunSpec"):
        return perimeter.get("spec") or {}, True
    return perimeter.get("status") or {}, False


def merge(existing, ours):
    """The perimeter's rules in their order, then ours. A rule with the same title as one of ours is replaced."""
    titles = {r["title"] for r in ours}
    return [r for r in existing if r.get("title") not in titles] + ours


def merge_warnings(config, ingress, egress):
    members = set(config.get("resources", []))
    targets = unique(p for r in ingress for p in r["ingressTo"]["resources"])
    warnings = []
    folders = sorted(m for m in members if m.startswith("folders/"))
    if missing := [p for p in targets if p not in members]:
        inherited = (f"The perimeter also holds {', '.join(folders)}, which covers every project inside. Check each project with: "
                     "gcloud access-context-manager lookup-configured-perimeter --resource=PROJECT. If one isn't covered, agree" if folders else "Agree")
        warnings.append(f"Not listed in the perimeter's resources: {', '.join(missing)}. {inherited} with the owner to add {'it' if folders else 'them'}, for example with "
                        f"--add-resources={'PROJECT' if folders else ','.join(missing)} on the dry-run update.")
    if "storage.googleapis.com" not in config.get("restrictedServices", []):
        warnings.append("The perimeter doesn't protect storage.googleapis.com, so the Cloud Storage rules were left out. Add the service first.")
    titles = {r["title"] for r in ingress + egress}
    older = [r["title"] for r in config.get("ingressPolicies", []) + config.get("egressPolicies", [])
             if r.get("title", "").startswith("databricks-") and r["title"] not in titles]
    if older:
        warnings.append(f"Kept rules named {', '.join(older)}. If an earlier run of this script wrote them, delete them from the files.")
    return warnings


def merge_commands(perimeter, has_dry_run, out, ingress, egress):
    _, policy, _, name = perimeter["name"].split("/")
    enforced = perimeter.get("status") or {}
    update = rule_flags("set", ingress, egress, out)
    if perimeter.get("etag"):
        update.append(f"  --etag={perimeter['etag']}")
    undo = rule_flags("set", enforced.get("ingressPolicies"), enforced.get("egressPolicies"), out, ("before-ingress.yaml", "before-egress.yaml"))
    etag_note = ("\n   The etag makes the update fail if anything in the access policy changed after\n   your export, in any perimeter. If it fails, export again and rerun this script." if perimeter.get("etag") else "")
    start = ("" if has_dry_run else
             "The perimeter has no separate dry run yet, so gcloud creates one from its\n   enforced configuration plus these files. ")
    return f"""
The files hold the perimeter's own rules followed by Databricks' rules. gcloud's
--set-ingress-policies and --set-egress-policies replace the whole list, so a file
without the existing rules would delete them. Review the files with the
perimeter's owner first.

1. Update the dry run. {start}Nothing is blocked.{etag_note}

gcloud access-context-manager perimeters dry-run update {name} \\
  --policy={policy} \\
{CONTINUE.join(update)}

2. Once the dry-run log is clean, check everything that enforcing would change,
   then enforce. Enforcing copies the whole dry-run configuration, including
   anything else that's staged in it, and undoes changes made to the enforced
   configuration since the dry run was created:

gcloud access-context-manager perimeters dry-run describe {name} --policy={policy}
gcloud access-context-manager perimeters dry-run enforce {name} --policy={policy}

To undo after enforcing, put back the enforced rules from your export, which are
in before-ingress.yaml and before-egress.yaml. This also undoes anything the owner
changed after the export:

gcloud access-context-manager perimeters update {name} \\
  --policy={policy} \\
{CONTINUE.join(undo)}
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
    parser.add_argument("--merge-with", type=Path, metavar="FILE",
                        help="add the rules to an existing perimeter: JSON from gcloud access-context-manager perimeters describe NAME --policy=POLICY --format=json")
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
    for identity in args.serverless_identity:
        if not re.fullmatch(r"(user|group|serviceAccount):[^@\s]+@[^@\s]+|principal(Set)?://\S+", identity):
            parser.error(f"{identity!r} needs a prefix, for example serviceAccount:{identity}")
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
    if args.merge_with:
        perimeter = read_json(args.merge_with)
        if perimeter.get("name", "").count("/") != 3 or "/servicePerimeters/" not in perimeter["name"]:
            sys.exit(f"{args.merge_with} isn't a perimeter. Export one with: gcloud access-context-manager perimeters describe NAME --policy=POLICY --format=json")
        config, has_dry_run = starting_config(perimeter)
        ours = build(args, restricted=set(config.get("restrictedServices", [])))
        warnings = merge_warnings(config, *ours)
        ingress, egress = merge(config.get("ingressPolicies", []), ours[0]), merge(config.get("egressPolicies", []), ours[1])
        enforced = perimeter.get("status") or {}
        files = {"ingress.yaml": ingress, "egress.yaml": egress,
                 "before-ingress.yaml": enforced.get("ingressPolicies", []), "before-egress.yaml": enforced.get("egressPolicies", [])}
    else:
        ingress, egress = build(args)
        files = {"ingress.yaml": ingress, "egress.yaml": egress}
    args.out.mkdir(parents=True, exist_ok=True)
    for name, rules in files.items():
        # gcloud refuses an empty file, so an empty list gets a --clear flag instead.
        body = "\n".join(to_yaml(rules)) if rules else "[]"
        (args.out / name).write_text(body + "\n", encoding="utf-8", newline="\n")
        print(f"Wrote {args.out / name}: {len(rules)} rules")
    if args.merge_with:
        for warning in warnings:
            print(f"Warning: {warning}")
        print(merge_commands(perimeter, has_dry_run, args.out, ingress, egress))
    else:
        print(commands(args, args.out, ingress, egress))
    return 0


if __name__ == "__main__":
    sys.exit(main())
