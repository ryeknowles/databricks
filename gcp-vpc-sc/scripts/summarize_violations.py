#!/usr/bin/env python3
"""Group VPC Service Controls denials so you can see which rules are missing.

    gcloud logging read \\
      'protoPayload.metadata."@type"="type.googleapis.com/google.cloud.audit.VpcServiceControlAuditMetadata"' \\
      --project=PROJECT_IN_THE_PERIMETER --freshness=7d --format=json > denials.json

    python scripts/summarize_violations.py denials.json

Reads a file or standard input. Each group is one perimeter, caller, API,
direction and other side, with the likely cause. It suggests where to look;
whether a caller should have access is still your decision.

Exits 2 if the input is empty or isn't a gcloud export: gcloud prints [] when
it finds nothing, so an empty file means that the export failed, not that the
log is clean. [] isn't proof either, because gcloud can print it, without an
error, when you aren't allowed to read the log, and --fail-if-any passes it.
Run the export as someone who can read the log; docs/deploy.md has a check.

The advice names the Terraform setting, and the render_gcloud.py flag or rule
file for the gcloud route.
"""

import argparse
import collections
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from repo_data import CATALOG, decode, printable, tolerant_output  # noqa: E402

ROLES = {
    "control_plane_projects": "control plane",
    "unity_catalog_projects": "Unity Catalog",
    "asset_projects": "asset project",
    "audit_log_projects": "audit log delivery",
    "system_tables_projects": "system tables",
}


def databricks_projects():
    """Project number -> what Databricks uses it for, and in which regions."""
    found = collections.defaultdict(lambda: collections.defaultdict(set))
    for region, values in CATALOG["regions"].items():
        for field, role in ROLES.items():
            for number in values[field]:
                found[number][role].add(region)
    names = {}
    for number, roles in found.items():
        # Audit log delivery shares some control plane projects. Name the
        # narrower use first, and don't list every region for a global project.
        parts = [f"{role}, {next(iter(regions))}" if len(regions) == 1 else role for role, regions in sorted(roles.items(), key=lambda r: len(r[1]))]
        names[number] = "Databricks " + " / ".join(parts)
    return names


KNOWN = databricks_projects()


def describe(resource):
    number = (resource or "").rpartition("/")[2]
    return f"{resource} ({KNOWN[number]})" if number in KNOWN else resource or "not recorded"


def caller_kind(principal):
    if re.match(r"db-uc-credential-", principal):
        return "storage credential"
    if re.match(r"db-uc-", principal):
        # Such as the system tables service account, db-uc-storage-... in most
        # regions. In me-central2 and southamerica-east1 Databricks publishes it as
        # db-uc-credential-..., so it's labelled a storage credential there.
        return "Databricks Unity Catalog service account"
    if re.match(r"db-\d+@prod-gcp-", principal):
        return "workspace service account"
    if principal.startswith("log-delivery@databricks-prod-master"):
        return "audit log delivery"
    if principal.endswith("gserviceaccount.com"):
        return "service account"
    return "person" if "@" in principal else "unknown caller"


def advice(direction, reason, principal, source, target):
    kind = caller_kind(principal)
    source_number = (source or "").rpartition("/")[2]
    target_number = (target or "").rpartition("/")[2]
    if reason == "SERVICE_NOT_ALLOWED_FROM_VPC":
        return ("The API isn't in vpc_accessible_services. Add it there, not as a rule, through the dry run first: "
                "staged.vpc_accessible_services (gcloud: perimeters dry-run update --add-vpc-allowed-services).")
    if direction == "egress":
        if target_number in KNOWN:
            return ("Classic compute reaching a Databricks project. Check regions and classic_compute.enabled; for system tables, "
                    "set classic_compute.system_tables_egress (gcloud: --region, no --no-classic, and --system-tables-egress).")
        return ("Something inside reached a project outside. If that's intended, add an egress_rules entry for the project "
                "(gcloud: a rule in egress.yaml), or bring it into the perimeter.")
    if kind == "audit log delivery":
        return "Set audit_log_delivery to the project with the bucket (gcloud: --audit-log-project)."
    if source_number in KNOWN:
        return ("A Databricks project. Check that regions lists this workspace's region, and workspace_creation if you're creating one "
                "(gcloud: --region and --workspace-creation).")
    if kind in ("storage credential", "workspace service account", "Databricks Unity Catalog service account") and source:
        return ("Databricks, but not a control plane project, so probably serverless compute. Check serverless: source and service account "
                "(gcloud: --serverless-folder or --serverless-psc-endpoint, and --serverless-identity).")
    if reason == "NO_MATCHING_ACCESS_LEVEL":
        return ("The caller's address matches no access level. Check the address, then access_levels and ingress_rules "
                "(gcloud: the access level, and a rule in ingress.yaml).")
    return ("A caller outside the perimeter. If it should have access, add an ingress_rules entry for this identity and source "
            "(gcloud: a rule in ingress.yaml).")


def short_name(perimeter):
    match = re.fullmatch(r"accessPolicies/([^/]+)/servicePerimeters/([^/]+)", perimeter)
    return f"{match.group(2)} (policy {match.group(1)})" if match else perimeter or "not recorded"


def flatten(entries):
    for entry in entries:
        payload = entry.get("protoPayload", {})
        metadata = payload.get("metadata", {})
        if "VpcServiceControlAuditMetadata" not in metadata.get("@type", ""):
            continue
        common = {
            "principal": payload.get("authenticationInfo", {}).get("principalEmail") or "not recorded",
            "service": payload.get("serviceName", "not recorded"),
            "method": payload.get("methodName", "not recorded"),
            "reason": metadata.get("violationReason", "not recorded"),
            "mode": "dry run" if metadata.get("dryRun") else "ENFORCED",
            "time": entry.get("timestamp", ""),
            "address": payload.get("requestMetadata", {}).get("callerIp", ""),
        }
        violations = [("ingress", v) for v in metadata.get("ingressViolations", [])] + [("egress", v) for v in metadata.get("egressViolations", [])]
        for direction, violation in violations or [("not recorded", {})]:
            perimeter = violation.get("servicePerimeter") or metadata.get("securityPolicyInfo", {}).get("servicePerimeterName", "")
            yield {**common, "perimeter": perimeter, "direction": direction, "source": violation.get("source", ""), "target": violation.get("targetResource", "")}


def count(number, one, many):
    return f"{number} {one if number == 1 else many}"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", nargs="?", help="JSON from gcloud logging read --format=json; standard input if omitted")
    parser.add_argument("--fail-if-any", action="store_true", help="exit 1 if there are denials, to use this as a gate before enforcing. "
                        "An empty list passes, so export as someone who can read the log. The dry run may not log serverless compute, so test that enforced")
    args = parser.parse_args()
    tolerant_output()

    try:
        text = decode(Path(args.file).read_bytes() if args.file else sys.stdin.buffer.read())
    except (OSError, UnicodeDecodeError) as error:
        print(f"Can't read {args.file or 'the input'}: {error}", file=sys.stderr)
        return 2
    if not text.strip():
        print("The input is empty, which isn't a clean result: gcloud prints [] when it finds nothing. Check that the gcloud command worked, then export again.", file=sys.stderr)
        return 2
    try:
        entries = json.loads(text)
    except ValueError as error:
        print(f"The input isn't JSON ({error}). Export it with gcloud logging read ... --format=json.", file=sys.stderr)
        return 2
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        print("The input isn't a list of log entries. Export it with gcloud logging read ... --format=json.", file=sys.stderr)
        return 2

    groups = collections.defaultdict(list)
    for v in flatten(entries):
        groups[(v["mode"], v["perimeter"], v["direction"], v["principal"], v["service"], v["reason"], v["source"], v["target"])].append(v)
    if not groups:
        print(f"No VPC Service Controls denials in {len(entries)} log entries." + ("" if entries else " Check that you can read this log at all (docs/deploy.md, step 3): without permission, gcloud can return an empty list and no error. Check the project and days too."))
        return 0

    print(f"{count(len(groups), 'group', 'groups')} of denials in {count(len(entries), 'log entry', 'log entries')}, largest first.")
    for (mode, perimeter, direction, principal, service, reason, source, target), items in sorted(groups.items(), key=lambda g: -len(g[1])):
        times = sorted(i["time"] for i in items)
        methods = collections.Counter(i["method"] for i in items).most_common(3)
        addresses = sorted({i["address"] for i in items if i["address"]})
        p = printable
        print(f"\n{len(items)}x  {mode}  {direction}  {p(service)}  {p(reason)}")
        print(f"  perimeter: {p(short_name(perimeter))}")
        print(f"  caller:    {p(principal)} ({caller_kind(principal)})")
        print(f"  from:      {p(describe(source)) if source else 'no Google Cloud network recorded' + (', address ' + p(', '.join(addresses[:3])) if addresses else '')}")
        print(f"  to:        {p(describe(target))}")
        print(f"  methods:   {p(', '.join(m for m, _ in methods))}")
        print(f"  seen:      {p(times[0])} to {p(times[-1])}")
        print(f"  look at:   {advice(direction, reason, principal, source, target)}")
    return 1 if args.fail_if_any else 0


if __name__ == "__main__":
    sys.exit(main())
