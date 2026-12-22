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

For files that a security team reviews, add --annotate: every Databricks project,
folder and account, and each project you pass or --label, gets a comment saying what it is, and entries for later, such as APIs the
perimeter doesn't restrict yet, are written commented out with a note saying when to
switch them on. --restricted-service names what an existing perimeter restricts, if
you don't export it. Then check the files with scripts/check_rules.py.

The rules are the same ones the Terraform module builds; tests/ compares the two.
"""

import argparse
import json
import re
import shlex
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from repo_data import CATALOG, decode, printable, tolerant_output  # noqa: E402

CREATION_REGION = CATALOG["workspace_creation_region"]

# Printed before every set of commands.
SHELL_NOTE = "The commands below are for bash. In PowerShell, end each continued line with a backtick (`) instead of a backslash."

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
LOG_DELIVERY = CATALOG["audit_log_delivery_identity"]

# For --annotate: what each kind of Databricks project is, and what each rule is for.
FIELD_NAMES = {
    "control_plane_projects": "control plane VPC host project",
    "unity_catalog_projects": "Unity Catalog project",
    "asset_projects": "control plane asset project",
    "audit_log_projects": "audit log delivery project",
    "system_tables_projects": "system tables project",
}
PREFER = {
    "databricks-control-plane": ["control_plane_projects", "unity_catalog_projects"],
    "databricks-control-plane-data": ["control_plane_projects", "unity_catalog_projects"],
    "databricks-audit-log-delivery": ["audit_log_projects"],
    "databricks-managed-resources": ["asset_projects", "control_plane_projects"],
    "databricks-system-tables": ["system_tables_projects"],
}
RULE_NOTES = {
    "databricks-control-plane-data": [
        "Unity Catalog in Databricks' control plane reaching your data projects, for example to validate external",
        "locations and upload files to volumes."],
    "databricks-serverless-folder": [
        "Serverless compute reading and writing your data. Serverless folders contain projects that Databricks shares",
        "across customers, so the folder alone doesn't limit this rule to your workspaces. Naming your storage credential",
        "accounts can limit it to the workloads that use them, as Databricks documents."],
    "databricks-serverless-psc-endpoint": ["Serverless compute reaching your data through your dedicated private endpoint for Google APIs."],
    "databricks-audit-log-delivery": ["Databricks delivering audit logs to your bucket."],
    "databricks-managed-resources": [
        "Classic compute reaching Databricks-managed storage in Databricks' projects. Keep it limited to these",
        "projects, never all projects."],
    "databricks-system-tables": ["Classic compute reaching the system tables project."],
}
HEADER = [
    "## VPC Service Controls rules for Databricks, written by scripts/render_gcloud.py --annotate.",
    '## Lines that start with "# " are entries you can switch on: delete the "# " after the indent on each of their lines.',
    '## Lines that start with "## " explain what follows. Inline comments say what each Databricks project, folder and',
    "## account is, and each project you passed or labelled with --label.",
]
PLACEHOLDER_PROJECT = "AUDIT_LOG_BUCKET_PROJECT_NUMBER"
PLACEHOLDER_CONNECTION = "serviceAccount:BIGQUERY_CONNECTION_ACCOUNT@PROJECT_ID.iam.gserviceaccount.com"


def catalog_index():
    """Project number -> {field: [regions that list it]}, from regions.json."""
    index = {}
    for region, data in CATALOG["regions"].items():
        for field in FIELD_NAMES:
            for number in data[field]:
                index.setdefault(number, {}).setdefault(field, []).append(region)
    return index


INDEX = catalog_index()


def unique(items):
    return list(dict.fromkeys(items))


def operations(services):
    return [{"serviceName": s, "methodSelectors": [{"method": m} for m in methods]} for s, methods in sorted(services.items())]


def members(args, kind):
    """The perimeter's compute or data members, as the API names them: projects/N and folders/N."""
    return [f"projects/{n}" for n in getattr(args, f"{kind}_project")] + [f"folders/{n}" for n in getattr(args, f"{kind}_folder")]


def ingress_rule(title, sources, resources, services, identities=None):
    who = {"identities": list(identities)} if identities else {"identityType": "ANY_IDENTITY"}
    return {
        "title": title,
        "ingressFrom": {**who, "sources": sources},
        "ingressTo": {"resources": list(resources), "operations": operations(services)},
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
    creation = CATALOG["regions"][CREATION_REGION]["control_plane_projects"] if args.workspace_creation else []
    compute, data = members(args, "compute"), members(args, "data")
    data_services = {"storage.googleapis.com": ["*"]}
    if args.bigquery_federation:
        data_services["bigquery.googleapis.com"] = ["*"]
    control_services = {s: ["*"] for s in SERVICES if args.classic or s != "compute.googleapis.com"}

    ingress = []
    if args.audit_log_project:
        ingress.append(ingress_rule("databricks-audit-log-delivery", projects(numbers("audit_log_projects")),
                                    [f"projects/{n}" for n in args.audit_log_project], {"storage.googleapis.com": ["*"]}, [LOG_DELIVERY]))
    if compute:
        ingress.append(ingress_rule("databricks-control-plane", projects(control_plane + creation), compute, control_services))
    if data:
        ingress.append(ingress_rule("databricks-control-plane-data", projects(control_plane), data, data_services))
    if args.serverless_folder:
        folders = [CATALOG["all_regions_serverless_folder"]] if args.serverless_folder == "all" else unique(r["serverless_folder"] for r in regions)
        ingress.append(ingress_rule("databricks-serverless-folder", [{"resource": f"folders/{f}"} for f in folders],
                                    compute + data, data_services, args.serverless_identity))
    if args.serverless_psc_endpoint:
        endpoints = [{"pscEndpoint": {"forwardingRule": f"//compute.googleapis.com/{e[e.index('projects/'):]}"}} for e in args.serverless_psc_endpoint]
        ingress.append(ingress_rule("databricks-serverless-psc-endpoint", endpoints, compute + data, data_services, args.serverless_identity))

    egress = []
    if compute and args.classic:
        targets = unique(numbers("asset_projects") + numbers("control_plane_projects"))
        egress.append({
            "title": "databricks-managed-resources",
            "egressFrom": {"identityType": "ANY_IDENTITY"},
            "egressTo": {
                "resources": [f"projects/{p}" for p in targets],
                "operations": operations({"compute.googleapis.com": ["InstancesService.BulkInsert"], "storage.googleapis.com": ["*"]}),
            },
        })
    tables = numbers("system_tables_projects")
    if compute and args.classic and args.system_tables_egress and tables:
        egress.append({
            "title": "databricks-system-tables",
            "egressFrom": {"identityType": "ANY_IDENTITY"},
            "egressTo": {"resources": [f"projects/{p}" for p in tables], "operations": operations({"storage.googleapis.com": ["*"]})},
        })
    return ingress, egress


class SwitchOn:
    """A list item that --annotate writes commented out, under a note that says when to switch it on."""

    def __init__(self, value, note=None):
        self.value, self.note = value, note


def active(value):
    """The rules as written to the files: switch-on items left out."""
    if isinstance(value, dict):
        return {k: active(v) for k, v in value.items()}
    if isinstance(value, list):
        return [active(v) for v in value if not isinstance(v, SwitchOn)]
    return value


def enabled(value):
    """The rules with every switch-on item switched on."""
    if isinstance(value, SwitchOn):
        return enabled(value.value)
    if isinstance(value, dict):
        return {k: enabled(v) for k, v in value.items()}
    if isinstance(value, list):
        return [enabled(v) for v in value]
    return value


def without_switch_ons(value, keep=()):
    """The value with switch-on items left out, except operations on the services in keep, which are switched on."""
    if isinstance(value, SwitchOn):
        return without_switch_ons(value.value, keep)
    if isinstance(value, dict):
        return {k: without_switch_ons(v, keep) for k, v in value.items()}
    if isinstance(value, list):
        return [without_switch_ons(v, keep) for v in value
                if not isinstance(v, SwitchOn) or (isinstance(v.value, dict) and v.value.get("serviceName") in keep)]
    return value


def operation(service, methods=("*",)):
    return {"serviceName": service, "methodSelectors": [{"method": m} for m in methods]}


def build_annotated(args, restricted):
    """The rules of build(), plus switch-on items: operations on services the perimeter doesn't restrict yet,
    and entries Databricks documents for cases the flags didn't choose. active() of the result is build()."""
    ingress, egress = build_all(args)
    regions = [CATALOG["regions"][r] for r in args.region]

    def switch_unrestricted(rule, direction):
        to = rule[f"{direction}To"]
        built = sorted({o["serviceName"] for o in to["operations"] if not isinstance(o, SwitchOn)})
        to["operations"] = [o if isinstance(o, SwitchOn) or o["serviceName"] in restricted else
                            SwitchOn(o, f"Switch on in the same change that restricts {o['serviceName']}.") for o in to["operations"]]
        if not active(to["operations"]):
            # Only the rule as the module builds it: entries that are conditional on something else stay out.
            services = [s for s in built if s not in restricted]
            return SwitchOn(without_switch_ons(rule, keep=built),
                            f"Switch on in the same change that restricts any of {', '.join(services)}. Rerun the script then for the optional entries.")
        return rule

    titled = {r["title"]: r for r in ingress + egress}
    if (rule := titled.get("databricks-control-plane")) is not None:
        sources = rule["ingressFrom"]["sources"]
        creation = [f"projects/{n}" for n in CATALOG["regions"][CREATION_REGION]["control_plane_projects"]]
        missing = [p for p in creation if {"resource": p} not in sources]
        for i, project in enumerate(missing):
            sources.append(SwitchOn({"resource": project}, None if i else
                                    "Switch on these us-central1 control plane projects while you create a workspace (or use "
                                    "--workspace-creation). Databricks' example rule lists them as only required for workspace creation."))
        if "container.googleapis.com" in restricted:
            rule["ingressTo"]["operations"].append(SwitchOn(operation("container.googleapis.com"),
                "Databricks' inbound Private Service Connect page lists container.googleapis.com in its example rule; the classic "
                "Private Service Connect page doesn't. GKE is Databricks' legacy deployment model: switch on only if the violation "
                "log shows a Databricks source calling it."))
    if not args.bigquery_federation and "bigquery.googleapis.com" in restricted:
        for title in ("databricks-control-plane-data", "databricks-serverless-folder", "databricks-serverless-psc-endpoint"):
            if (rule := titled.get(title)) is not None:
                rule["ingressTo"]["operations"].append(SwitchOn(operation("bigquery.googleapis.com"),
                    "Switch on for Lakehouse Federation to BigQuery, as --bigquery-federation does, and add the BigQuery projects to "
                    "resources. Databricks' federation page also lists bigquerystorage.googleapis.com. Google protects it along "
                    "with BigQuery, so it needs no restricted-services entry. A rule names services one by one, so a request from "
                    "outside is refused unless a rule names it, and Databricks says federated queries need it. If a federated "
                    "query fails, look for it in the violation log and add it (untested)."))
                if title != "databricks-control-plane-data" and "identities" in rule["ingressFrom"]:
                    rule["ingressFrom"]["identities"].append(SwitchOn(PLACEHOLDER_CONNECTION,
                        "With BigQuery switched on: Databricks' federation page says the connector gets its tokens from the "
                        "compute plane, with the connection's service account key. If the violation log shows that account, "
                        "name it here (untested)."))
    if (rule := titled.get("databricks-managed-resources")) is not None:
        rule["egressTo"]["operations"].append(SwitchOn(operation("artifactregistry.googleapis.com", ["artifactregistry.googleapis.com/DockerRead"]),
            "Databricks' inbound Private Service Connect page lists this entry in its example egress rule; the classic page "
            "doesn't. Switch it on when artifactregistry.googleapis.com is restricted."))

    ingress = [switch_unrestricted(r, "ingress") for r in ingress]
    egress = [switch_unrestricted(r, "egress") for r in egress]
    if not args.audit_log_project:
        ingress.append(SwitchOn(ingress_rule("databricks-audit-log-delivery", [{"resource": f"projects/{n}"} for n in unique(n for r in regions for n in r["audit_log_projects"])],
                                             [f"projects/{PLACEHOLDER_PROJECT}"], {"storage.googleapis.com": ["*"]}, [LOG_DELIVERY]),
                                "Switch on only if Databricks delivers audit logs to a bucket in the perimeter, and replace the project. "
                                "--audit-log-project writes this rule for you."))
    tables = unique(n for r in regions for n in r["system_tables_projects"])
    if members(args, "compute") and args.classic and tables and not args.system_tables_egress:
        egress.append(SwitchOn({"title": "databricks-system-tables", "egressFrom": {"identityType": "ANY_IDENTITY"},
                                "egressTo": {"resources": [f"projects/{n}" for n in tables], "operations": [operation("storage.googleapis.com")]}},
                               "Switch on only if the violation log shows classic compute calling this project. "
                               "--system-tables-egress writes this rule for you."))
    return ingress, egress


def to_lines(value, indent=0):
    """(text, comment column or None, note or None) per line. A switch-on item is commented out at its own column."""
    pad = "  " * indent
    lines = []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item:
                lines += [(f"{pad}{key}:", None, None), *to_lines(item, indent if isinstance(item, list) else indent + 1)]
            else:
                lines.append((f"{pad}{key}: {json.dumps(item)}", None, None))
    else:
        for item in value:
            switch = isinstance(item, SwitchOn)
            item_value = enabled(item.value) if switch else item
            if isinstance(item_value, dict) and item_value:
                (first, column, note), *rest = to_lines(item_value, indent + 1)
                block = [(f"{pad}- {first.strip()}", column, note), *rest]
            else:
                block = [(f"{pad}- {json.dumps(item_value)}", None, None)]
            if switch:
                block = [(text, len(pad), item.note if i == 0 else None) for i, (text, _, _) in enumerate(block)]
            lines += block
    return lines


def to_yaml(value, indent=0):
    """YAML for the rules above, and for rules exported from a perimeter. Every string is quoted."""
    return [text for text, _, _ in to_lines(value, indent)]


def article(noun):
    return "an" if noun[0] in "aeiou" else "a"


def where(regions, args):
    listed = [r for r in regions if r in args.region] or regions
    return ", ".join(listed) if len(listed) <= 3 else f"listed for {len(listed)} regions"


def describe(value, title, args):
    """The inline comment for a project, folder, account or endpoint in the rule called title."""
    if value in args.labels:
        args.used_labels.add(value)
        return args.labels[value]
    if match := re.fullmatch(r"projects/(\w+)", value):
        number = match.group(1)
        if number in args.labels:
            args.used_labels.add(number)
            return args.labels[number]
        if number in args.compute_project:
            return "your project where Databricks runs (--compute-project)"
        if number in args.data_project:
            return "your data project (--data-project)"
        if number == PLACEHOLDER_PROJECT:
            return "replace: the project with the audit log bucket"
        fields = INDEX.get(number)
        if not fields:
            return None
        order = PREFER.get(title, []) + [f for f in FIELD_NAMES if f not in PREFER.get(title, [])]
        first, *others = [f for f in order if f in fields]
        text = f"Databricks {FIELD_NAMES[first]}, {where(fields[first], args)}"
        return text + "".join(f"; also {article(FIELD_NAMES[f])} {FIELD_NAMES[f]}, {where(fields[f], args)}" for f in others)
    if match := re.fullmatch(r"folders/(\d+)", value):
        folder = match.group(1)
        if folder in args.labels:
            args.used_labels.add(folder)
            return args.labels[folder]
        if folder in args.compute_folder:
            return "your folder of projects where Databricks runs (--compute-folder)"
        if folder in args.data_folder:
            return "your folder of data projects (--data-folder)"
        if folder == CATALOG["all_regions_serverless_folder"]:
            return "Databricks serverless compute, all regions (the parent folder Databricks recommends)"
        return next((f"Databricks serverless compute, {r}" for r, d in CATALOG["regions"].items() if d["serverless_folder"] == folder), None)
    if value == LOG_DELIVERY:
        return "Databricks audit log delivery service account"
    if value == PLACEHOLDER_CONNECTION:
        return "replace: the service account whose key is in the BigQuery connection"
    if match := re.fullmatch(r"serviceAccount:db-(\d{16})@prod-gcp-[a-z0-9-]+\.iam\.gserviceaccount\.com", value):
        return f"workspace service account of workspace {match.group(1)}"
    if re.fullmatch(r"serviceAccount:db-uc-credential-[^@]+@uc-[a-z0-9]+\.iam\.gserviceaccount\.com", value):
        return "Databricks-generated Unity Catalog account, usually a storage credential's; see Catalog > Connect > Credentials"
    if value.startswith("//compute.googleapis.com/"):
        return "your dedicated private endpoint for Google APIs (serverless)"
    return None


def rule_notes(rule):
    """The note above a rule, worded for what the rule holds."""
    title = rule.get("title")
    services = {o.get("serviceName") for o in rule.get("ingressTo", {}).get("operations", [])}
    if title == "databricks-control-plane":
        work = "managing cluster VMs and the workspace bucket" if "compute.googleapis.com" in services else "managing the workspace bucket"
        lines = [f"Databricks' control plane {work} in your projects. Databricks documents Any identity for this rule;",
                 "its sources, Databricks' control plane and Unity Catalog projects for the region, which are the same for every",
                 "customer there, limit it, together with IAM on your resources."]
        if "bigquery.googleapis.com" in services:
            lines.append("BigQuery is in it for Lakehouse Federation, as in the example rule on Databricks' classic Private Service Connect page.")
        return lines
    if title == "databricks-serverless-folder" and "identityType" in rule.get("ingressFrom", {}):
        return ["Serverless compute reading and writing your data. Serverless folders contain projects that Databricks shares",
                "across customers, and this rule admits any identity from them, so IAM permissions on your resources are",
                "what limit it. Name your storage credential and workspace accounts instead to narrow it."]
    return RULE_NOTES.get(title, [])


def annotated_yaml(rules, args, titles=None):
    """The rules as commented YAML. titles: the rules to annotate (default: all), so a merged owner's rules stay as exported."""
    lines = list(HEADER)
    if not active(rules):
        lines.append("## No rule is active, so apply this list with --clear-...-policies (gcloud refuses an empty file).")
        if count_switch_ons(rules):
            lines.append("## To switch a rule on, delete the [] line too.")
        lines.append("[]")
    notes = {r.get("title"): rule_notes(r) for r in (enabled(r) for r in rules) if isinstance(r, dict)}
    title = None
    for text, column, note in to_lines(rules):
        if text.startswith("- "):
            title = None
        if match := re.match(r'^- title: (".*")$', text):
            title = json.loads(match.group(1))
            lines.append("")
            if titles is None or title in titles:
                lines += textwrap.wrap(" ".join(notes.get(title, [])), width=110, initial_indent="## ", subsequent_indent="## ")
        if note:
            lines += textwrap.wrap(note, width=110, initial_indent=" " * column + "## ", subsequent_indent=" " * column + "## ")
        if titles is None or title in titles:
            value = re.search(r'"((?:projects|folders)/\w+|(?:serviceAccount|user|group):[^"]+|principal(?:Set)?://[^"]+|//compute\.googleapis\.com/[^"]+)"', text)
            if value and (comment := describe(value.group(1), title, args)):
                text = f"{text}  # {comment}"
        lines.append(text if column is None else " " * column + "# " + text[column:])
    return "\n".join(lines) + "\n"


def uncomment(text):
    """What a reader gets by switching on every entry: '# ' removed from commented entries, '## ' notes kept.
    An entry is a list item right under a '## ' note, as --annotate writes them, so a comment
    that someone adds beside their own rules stays a comment."""
    lines, after_note, column, switched = [], False, None, False
    for line in text.splitlines():
        note = re.match(r"^\s*##", line)
        commented = re.match(r"^(\s*)# (- |  )", line)
        if commented and after_note and commented.group(2) == "- ":
            column = commented.group(1)
        elif not commented or commented.group(1) != column:
            column = None  # the entry's lines all have their # in the same column
        if column is not None:
            line, switched = column + line[len(column) + 2:], True
        after_note = bool(note)
        lines.append(line)
    if switched:
        lines = [line for line in lines if line.strip() != "[]"]
    return "\n".join(lines) + "\n"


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


def commands(args, out, ingress, egress, restricted=None):
    resources = ",".join(members(args, "compute") + members(args, "data"))
    create = CONTINUE.join([
        f"  --perimeter-restricted-services={','.join(SERVICES if restricted is None else sorted(restricted))}",
        *[f"  --perimeter-{d}-policies={shell_path(out / (d + '.yaml'))}" for d, rules in (("ingress", ingress), ("egress", egress)) if rules],
    ])
    update = CONTINUE.join(rule_flags("set", ingress, egress, out))
    if restricted is not None and "storage.googleapis.com" not in restricted:
        enforce = ("3. Don't enforce it yet. The perimeter doesn't restrict storage.googleapis.com, so it\n"
                   "   doesn't protect the buckets in its projects. Restrict it, with the Cloud Storage rules,\n"
                   "   in the dry run first, and generate the files again.")
    else:
        enforce = ("3. Once the dry-run log is clean, enforce it:\n\n"
                   f"gcloud access-context-manager perimeters dry-run enforce {args.name} --policy=POLICY_NUMBER")
    return f"""
{SHELL_NOTE}

1. Create the perimeter in dry run. Nothing is blocked:

gcloud access-context-manager perimeters dry-run create {args.name} \\
  --policy=POLICY_NUMBER \\
  --perimeter-title={args.name} \\
  --perimeter-type=regular \\
  --perimeter-resources={resources} \\
{create}

2. After you change a rule file, update the dry run:

gcloud access-context-manager perimeters dry-run update {args.name} \\
  --policy=POLICY_NUMBER \\
{update}

{enforce}
"""


def read_json(path):
    """An export from gcloud ... --format=json, or exit with a message saying what's wrong."""
    try:
        return json.loads(decode(Path(path).read_bytes()))
    except OSError as error:
        sys.exit(f"Can't read {path}: {error}")
    except ValueError as error:
        sys.exit(f"{path} isn't JSON ({error}). Export the perimeter with: "
                 "gcloud access-context-manager perimeters describe NAME --policy=POLICY --format=json")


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


def storage_warning(restricted, annotated=False, merged=False):
    """The warning for a perimeter that doesn't restrict Cloud Storage, or None. The module refuses one."""
    if "storage.googleapis.com" in restricted:
        return None
    if annotated:
        then = "Switch them on in the same change that restricts it, in the dry run first."
    elif merged:
        then = ("Restrict it in the same change as the Cloud Storage rules, in the dry run first: "
                "have the owner add it to the perimeter's dry run, export the perimeter again and rerun with --merge-with.")
    else:
        then = ("Restrict it in the same change as the Cloud Storage rules, in the dry run first: "
                "rerun with --restricted-service storage.googleapis.com added.")
    return ("The perimeter doesn't protect storage.googleapis.com, so the Cloud Storage rules were "
            + ("written as entries to switch on later." if annotated else "left out.")
            + " Without it, the perimeter doesn't protect the Cloud Storage buckets in its projects, such as the workspace bucket"
            " and Unity Catalog data stored there. " + then)


def merge_warnings(config, ingress, egress, annotated=False):
    listed = set(config.get("resources", []))
    targets = unique(p for r in ingress for p in r["ingressTo"]["resources"])
    warnings = []
    folders = sorted(m for m in listed if m.startswith("folders/"))
    if missing := [p for p in targets if p not in listed]:
        inherited = (f"The perimeter also holds {', '.join(folders)}, which covers every project inside. Check each of them with: "
                     "gcloud access-context-manager lookup-configured-perimeter --resource=NAME. If one isn't covered, agree" if folders else "Agree")
        warnings.append(f"Not listed in the perimeter's resources: {', '.join(missing)}. {inherited} with the owner to add {'it' if folders else 'them'}, for example with "
                        f"--add-resources={'NAME' if folders else ','.join(missing)} on the dry-run update.")
    if warning := storage_warning(config.get("restrictedServices", []), annotated, merged=True):
        warnings.append(warning)
    titles = {r["title"] for r in ingress + egress}
    older = [r["title"] for r in config.get("ingressPolicies", []) + config.get("egressPolicies", [])
             if r.get("title", "").startswith("databricks-") and r["title"] not in titles]
    if older:
        warnings.append(f"Kept rules named {', '.join(older)}. If an earlier run of this script wrote them, delete them from the files.")
    return warnings


def restore_flags(enforced):
    """Flags that put back the enforced projects, restricted services and access levels.
    dry-run enforce copies these from the dry run too, so undoing only the rules isn't enough."""
    flags = []
    for field, flag in (("resources", "resources"), ("restrictedServices", "restricted-services"), ("accessLevels", "access-levels")):
        values = enforced.get(field) or []
        flags.append(f"  --set-{flag}={shlex.quote(','.join(values))}" if values else f"  --clear-{flag}")
    return flags


def vpc_text(config):
    limit = config.get("vpcAccessibleServices") or {}
    if not limit.get("enableRestriction"):
        return "no limit"
    return ", ".join(limit.get("allowedServices") or []) or "no API at all"


def enforce_changes(enforced, config, ingress, egress):
    """What dry-run enforce would change in the enforced configuration, a line for each kind of
    change. What the perimeter would lose comes first."""
    lost, gained = [], []

    def compare(before, after, losing, gaining):
        if gone := [v for v in before if v not in after]:
            lost.append(f"{losing}: {', '.join(gone)}")
        if new := [v for v in after if v not in before]:
            gained.append(f"{gaining}: {', '.join(new)}")

    compare(enforced.get("resources") or [], config.get("resources") or [], "take out of the perimeter", "put into the perimeter")
    compare(enforced.get("restrictedServices") or [], config.get("restrictedServices") or [], "stop protecting", "start protecting")
    if vpc_text(enforced) != vpc_text(config):
        lost.append(f"change VPC accessible services from {vpc_text(enforced)} to {vpc_text(config)}")
    compare(enforced.get("accessLevels") or [], config.get("accessLevels") or [], "remove access levels", "add access levels")
    for direction, before, after in (("ingress", enforced.get("ingressPolicies") or [], ingress), ("egress", enforced.get("egressPolicies") or [], egress)):
        gone = unique(r.get("title") or "(no title)" for r in before if r not in after)
        new = unique(r.get("title") or "(no title)" for r in after if r not in before)
        if changed := [t for t in gone if t in new and t != "(no title)"]:
            lost.append(f"change {direction} rules: {', '.join(changed)}")
        compare([t for t in gone if t not in changed], [t for t in new if t not in changed], f"remove {direction} rules", f"add {direction} rules")
    return [printable(line) for line in lost + gained]


def merge_commands(perimeter, has_dry_run, out, ingress, egress, config=None):
    _, policy, _, name = perimeter["name"].split("/")
    enforced = perimeter.get("status") or {}
    config = enforced if config is None else config
    update = rule_flags("set", ingress, egress, out)
    if perimeter.get("etag"):
        update.append(f"  --etag={shlex.quote(str(perimeter['etag']))}")
    undo = rule_flags("set", enforced.get("ingressPolicies"), enforced.get("egressPolicies"), out, ("before-ingress.yaml", "before-egress.yaml"))
    undo += restore_flags(enforced)
    vpc_note = ("\n\nThe dry run's VPC accessible services differ from the enforced ones, and this command\n"
                "doesn't put those back: note the enforced setting from your export first, and put it\n"
                "back with --set-vpc-accessible-services."
                if (config.get("vpcAccessibleServices") or {}) != (enforced.get("vpcAccessibleServices") or {}) else "")
    if others := [r for r in enforced.get("resources") or [] if not r.startswith("projects/")]:
        vpc_note += ("\n\nThe enforced configuration also holds " + ", ".join(others) + ". gcloud's help for --set-resources\n"
                     "describes projects; if it refuses these, leave out --set-resources and put the projects\n"
                     "back with --add-resources and --remove-resources.")
    etag_note = ("\n   The etag makes the update fail if anything in the access policy changed after\n   your export, in any perimeter. If it fails, export again and rerun this script." if perimeter.get("etag") else "")
    changes = "\n".join(textwrap.fill(line, width=88, initial_indent="   - ", subsequent_indent="     ", break_long_words=False, break_on_hyphens=False)
                        for line in enforce_changes(enforced, config, ingress, egress)) or "   - change nothing"
    start = ("" if has_dry_run else
             "The perimeter has no separate dry run yet, so gcloud creates one from its\n   enforced configuration plus these files. ")
    return f"""
{SHELL_NOTE}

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
   configuration since the dry run was created. With these files and the export
   you gave, it would:

{changes}

   The export can be out of date by then, so read the live difference first:

gcloud access-context-manager perimeters dry-run describe {name} --policy={policy}
gcloud access-context-manager perimeters dry-run enforce {name} --policy={policy}

To undo after enforcing, put back the enforced configuration from your export: the
rules in before-ingress.yaml and before-egress.yaml, and its projects, restricted
services and access levels. This also undoes anything the owner changed after the
export:

gcloud access-context-manager perimeters update {name} \\
  --policy={policy} \\
{CONTINUE.join(undo)}{vpc_note}
"""


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--region", action="append", required=True, choices=sorted(CATALOG["regions"]), metavar="REGION", help="workspace region; repeat for more")
    parser.add_argument("--compute-project", action="append", default=[], metavar="NUMBER", help="project Databricks runs in; repeat for more")
    parser.add_argument("--data-project", action="append", default=[], metavar="NUMBER", help="other project with data; repeat for more")
    parser.add_argument("--compute-folder", action="append", default=[], metavar="NUMBER",
                        help="folder whose projects Databricks runs in, now and later; repeat for more. Read docs/use-cases.md#whole-folders first")
    parser.add_argument("--data-folder", action="append", default=[], metavar="NUMBER", help="folder whose projects hold data; repeat for more")
    parser.add_argument("--no-classic", dest="classic", action="store_false", help="serverless only, no clusters in your VPC")
    parser.add_argument("--workspace-creation", action="store_true", help="also admit the us-central1 control plane, needed while you create workspaces")
    parser.add_argument("--serverless-folder", choices=["all", "regional"], help="admit the Databricks serverless folder")
    parser.add_argument("--serverless-psc-endpoint", action="append", default=[], metavar="URI", help="admit a dedicated endpoint; repeat for more")
    parser.add_argument("--serverless-identity", action="append", default=[], metavar="IDENTITY", help="for example serviceAccount:NAME@PROJECT.iam.gserviceaccount.com; repeat for more")
    parser.add_argument("--any-serverless-identity", action="store_true", help="don't limit serverless access to named identities")
    parser.add_argument("--bigquery-federation", action="store_true", help="also admit the control plane to BigQuery in your data projects, and serverless compute to BigQuery "
                             "(the control-plane rule for your compute projects has BigQuery already)")
    parser.add_argument("--audit-log-project", action="append", default=[], metavar="NUMBER", help="perimeter project with the audit log bucket")
    parser.add_argument("--system-tables-egress", action="store_true",
                        help="let classic compute reach Databricks' system tables project; only if the dry-run log shows it's needed")
    parser.add_argument("--annotate", action="store_true",
                        help="comment the files: what each project, folder and account is, and entries to switch on later")
    parser.add_argument("--restricted-service", action="append", default=[], metavar="SERVICE",
                        help="a service the perimeter restricts today, for a perimeter you don't export with --merge-with; repeat for more. "
                             "Rules for other services are left out, or with --annotate written as entries to switch on later")
    parser.add_argument("--label", action="append", default=[], metavar="VALUE=TEXT",
                        help="with --annotate, the comment for one of your projects, folders or accounts, for example 111111111111=prod workspace project")
    parser.add_argument("--name", default="databricks", help="perimeter name: a letter, then letters, digits and underscores (default: databricks)")
    parser.add_argument("--merge-with", type=Path, metavar="FILE",
                        help="add the rules to an existing perimeter: JSON from gcloud access-context-manager perimeters describe NAME --policy=POLICY --format=json")
    parser.add_argument("--out", type=Path, default=Path("out"), help="output folder (default: out)")
    args = parser.parse_args(argv)

    for value in args.compute_project + args.data_project + args.audit_log_project:
        if not re.fullmatch(r"[0-9]+", value):
            parser.error(f"{value!r} is not a project number. Find it with: gcloud projects describe PROJECT_ID --format='value(projectNumber)'")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,49}", args.name):
        parser.error(f"{args.name!r} isn't a perimeter name: start with a letter, then up to 49 letters, digits and underscores")
    for value in args.compute_folder + args.data_folder:
        if not re.fullmatch(r"[0-9]+", value):
            parser.error(f"{value!r} is not a folder number. Find it with: gcloud resource-manager folders list --organization=ORG_ID")
    if not members(args, "compute") + members(args, "data"):
        parser.error("give at least one --compute-project, --data-project, --compute-folder or --data-folder")
    if set(args.compute_project) & set(args.data_project):
        parser.error("list each project once, as --compute-project or --data-project")
    if set(args.compute_folder) & set(args.data_folder):
        parser.error("list each folder once, as --compute-folder or --data-folder")
    # A folder can hold the project, and only Google Cloud knows whether it does.
    if not set(args.audit_log_project) <= set(args.compute_project + args.data_project) and not args.compute_folder + args.data_folder:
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
    for service in args.restricted_service:
        if not re.fullmatch(r"[a-z0-9.-]+\.googleapis\.com", service):
            parser.error(f"{service!r} isn't a service name, for example storage.googleapis.com")
    if args.restricted_service and args.merge_with:
        parser.error("--merge-with reads the restricted services from the export; leave out --restricted-service")
    if args.system_tables_egress and not (args.classic and members(args, "compute")):
        parser.error("--system-tables-egress is for classic compute: it needs a --compute-project or --compute-folder, without --no-classic")
    if args.label and not args.annotate:
        parser.error("--label needs --annotate")
    args.labels, args.used_labels = {}, set()
    for label in args.label:
        value, sep, text = label.partition("=")
        # isprintable() is False for every line break PyYAML and splitlines() know, so a
        # label can't end its comment and start a line of its own.
        if not sep or not value or not text.strip() or '"' in text or not label.isprintable():
            parser.error(f"{label!r} should be VALUE=TEXT on one line, with no double quotes or characters that don't print")
        if value in args.labels:
            parser.error(f"--label {value} is given twice; give it once")
        args.labels[value] = text.strip()
    return args


def merge_annotated(existing, ours):
    """merge() for annotated rules: a switch-on rule never displaces one of the owner's rules."""
    replaced = {r["title"] for r in ours if not isinstance(r, SwitchOn)}
    kept = [r for r in existing if r.get("title") not in replaced]
    titles = {r.get("title") for r in kept}
    return kept + [r for r in ours if not (isinstance(r, SwitchOn) and r.value["title"] in titles)]


def count_switch_ons(value):
    if isinstance(value, SwitchOn):
        return 1
    if isinstance(value, dict):
        return sum(count_switch_ons(v) for v in value.values())
    if isinstance(value, list):
        return sum(count_switch_ons(v) for v in value)
    return 0


EXISTING_NOTE = """
These files hold only Databricks' rules. If the perimeter already exists with rules of
its own, don't apply them as they are: gcloud's --set-ingress-policies and
--set-egress-policies replace the whole list. Add these entries to an export of the
perimeter's lists, or rerun with --merge-with and the export
(gcloud access-context-manager perimeters describe NAME --policy=POLICY --format=json).
For a new perimeter that restricts only the services you named, the commands follow.
"""


def main():
    args = parse_args()
    tolerant_output()
    restricted = set(SERVICES)
    if args.merge_with:
        perimeter = read_json(args.merge_with)
        if not isinstance(perimeter, dict) or not re.fullmatch(r"accessPolicies/[0-9]+/servicePerimeters/[A-Za-z][A-Za-z0-9_]*", str(perimeter.get("name"))):
            sys.exit(f"{args.merge_with} isn't a perimeter. Export one with: gcloud access-context-manager perimeters describe NAME --policy=POLICY --format=json")
        config, has_dry_run = starting_config(perimeter)
        restricted = set(config.get("restrictedServices", []))
    elif args.restricted_service:
        restricted = set(args.restricted_service)
    ours = build(args, restricted=restricted)
    annotated = build_annotated(args, restricted) if args.annotate else None
    texts = {}
    if args.merge_with:
        warnings = merge_warnings(config, *ours, annotated=bool(annotated))
        ingress, egress = merge(config.get("ingressPolicies", []), ours[0]), merge(config.get("egressPolicies", []), ours[1])
        enforced = perimeter.get("status") or {}
        files = {"ingress.yaml": ingress, "egress.yaml": egress,
                 "before-ingress.yaml": enforced.get("ingressPolicies", []), "before-egress.yaml": enforced.get("egressPolicies", [])}
        if annotated:
            mine = {r["title"] for r in ours[0] + ours[1]} | {r.value["title"] for r in annotated[0] + annotated[1] if isinstance(r, SwitchOn)}
            for name, existing, rules in (("ingress.yaml", config.get("ingressPolicies", []), annotated[0]),
                                          ("egress.yaml", config.get("egressPolicies", []), annotated[1])):
                texts[name] = annotated_yaml(merge_annotated(existing, rules), args, mine)
    else:
        ingress, egress = ours
        files = {"ingress.yaml": ingress, "egress.yaml": egress}
        if annotated:
            texts = {"ingress.yaml": annotated_yaml(annotated[0], args), "egress.yaml": annotated_yaml(annotated[1], args)}
    args.out.mkdir(parents=True, exist_ok=True)
    for name, rules in files.items():
        # gcloud refuses an empty file, so an empty list gets a --clear flag instead.
        body = texts[name].rstrip("\n") if name in texts else ("\n".join(to_yaml(rules)) if rules else "[]")
        (args.out / name).write_text(body + "\n", encoding="utf-8", newline="\n")
        extra = ""
        if annotated and name in texts:
            extra = f", {count_switch_ons(annotated[0] if name == 'ingress.yaml' else annotated[1])} entries to switch on later"
        print(f"Wrote {args.out / name}: {len(rules)} rules{extra}")
    for value in args.serverless_identity + args.serverless_psc_endpoint:
        if left := re.findall(r"[A-Z][A-Z0-9_]{3,}", value):
            print(f"Warning: {value} holds {', '.join(left)}, which looks like a placeholder. Replace it with your own value and run the script again.")
    if args.any_serverless_identity and args.serverless_folder:
        print("Warning: --any-serverless-identity admits any identity from the serverless folder, whose projects Databricks shares "
              "across customers: the rule limits where calls come from, not who makes them, and IAM on your resources decides who can read. "
              "Name your storage credential and workspace service "
              "accounts with --serverless-identity instead, unless you have a reason not to.")
    for value in args.labels:
        if value not in args.used_labels:
            print(f"Warning: --label {value} matches nothing in Databricks' rules, so it wasn't used. Give a project or folder number, "
                  "or an account with its prefix as it appears in the files, such as serviceAccount:NAME@PROJECT.iam.gserviceaccount.com.")
    print(f"\nCheck the files before you apply them: python scripts/check_rules.py {shell_path(args.out / 'ingress.yaml')} {shell_path(args.out / 'egress.yaml')}")
    if args.merge_with:
        for warning in warnings:
            print(f"Warning: {warning}")
        print(merge_commands(perimeter, has_dry_run, args.out, ingress, egress, config))
    elif args.restricted_service:
        if warning := storage_warning(restricted, bool(annotated)):
            print(f"Warning: {warning}")
        print(EXISTING_NOTE)
        print(commands(args, args.out, ingress, egress, restricted))
    else:
        print(commands(args, args.out, ingress, egress))
    return 0


if __name__ == "__main__":
    sys.exit(main())
