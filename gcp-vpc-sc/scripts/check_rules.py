#!/usr/bin/env python3
"""Check rule files before they go to a perimeter. Changes nothing in Google Cloud.

    python scripts/check_rules.py out/ingress.yaml out/egress.yaml
    python scripts/check_rules.py out/*.yaml --live

For each file:

1. gcloud's own parser reads it, as --set-ingress-policies or --set-egress-policies
   would, and every field must be one the Access Context Manager API defines. gcloud
   refuses an unknown field at the top of a rule but accepts one inside it, such as a
   misspelled methodSelectors, so this script looks for those too.
2. The same, with every entry that render_gcloud.py --annotate wrote commented out
   switched on, so that switching entries on later gives a file gcloud reads. A file
   with no active rule needs its [] line deleted too, as its note says.
3. No rule is open in a way the Terraform module refuses: ingress for any identity from
   anywhere, or egress to every project. --allow-open TITLE accepts one, such as a rule
   that the perimeter's owner already has.
4. Its project numbers and folder IDs are compared with regions.json, Databricks'
   published numbers. Any that aren't there are listed for you to check: they should
   be yours.
5. No placeholder that --annotate writes or the docs use, such as
   AUDIT_LOG_BUCKET_PROJECT_NUMBER or CREDENTIAL, is left in a line that isn't commented
   out. Your own placeholders aren't checked.

--live also compares regions.json with Databricks' page, as update_regions.py --check does.

Needs the Google Cloud SDK (gcloud). It runs gcloud's parser offline, with gcloud's own
Python, so no sign-in is needed. --no-gcloud skips steps 1 to 3.
"""

import argparse
import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import render_gcloud  # noqa: E402
from repo_data import printable, tolerant_output  # noqa: E402

# Runs inside gcloud's Python. Parses each file with the functions gcloud uses for
# --set-ingress-policies and --set-egress-policies, then walks every message for
# fields the API doesn't define, and looks for rules open to everyone.
PARSER = r"""
import json, sys
sys.path[:0] = json.loads(sys.argv[1])
from apitools.base.protorpclite import messages
from googlecloudsdk.command_lib.accesscontextmanager import perimeters

def unknown(message, path):
    found = [f"{path}.{name}" for name in message.all_unrecognized_fields()]
    for field in message.all_fields():
        value = getattr(message, field.name)
        if isinstance(field, messages.MessageField) and value is not None:
            for i, item in enumerate(value if field.repeated else [value]):
                found += unknown(item, f"{path}.{field.name}" + (f"[{i}]" if field.repeated else ""))
    return found

ANYONE = {"ANY_IDENTITY": "any identity", "ANY_USER_ACCOUNT": "any user account", "ANY_SERVICE_ACCOUNT": "any service account"}

def too_open(policy, direction):
    if direction == "ingress":
        who = policy.ingressFrom and ANYONE.get(str(policy.ingressFrom.identityType))
        if who and any(s.accessLevel == "*" for s in policy.ingressFrom.sources):
            return f"admits {who} from anywhere"
    elif policy.egressTo and "*" in policy.egressTo.resources:
        return "lets requests out to every project"

results = []
for direction, path in json.loads(sys.argv[2]):
    parse = (perimeters.ParseEgressPolicies if direction == "egress" else perimeters.ParseIngressPolicies)("v1")
    try:
        policies = parse(path)
        results.append({"titles": [p.title for p in policies], "unknown": [u for p in policies for u in unknown(p, p.title or "policy")],
                        "open": [[p.title or "", why] for p in policies if (why := too_open(p, direction))]})
    except Exception as error:
        results.append({"error": f"{type(error).__name__}: {error}".splitlines()[0]})
print(json.dumps(results))
"""


# What the parser keeps from the environment: enough for gcloud's modules to import and
# find their configuration, and nothing else.
KEEP = {"PATH", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP", "TMPDIR",
        "LANG", "LC_ALL", "LC_CTYPE", "CLOUDSDK_CONFIG", "CLOUDSDK_PYTHON"}

# Written by --annotate, or used in this folder's docs.
PLACEHOLDERS = {"AUDIT_LOG_BUCKET_PROJECT_NUMBER", "BIGQUERY_CONNECTION_ACCOUNT", "PROJECT_ID", "POLICY_NUMBER", "CREDENTIAL", "WORKSPACE_ID"}


def gcloud_in_current_folder(gcloud):
    """On Windows, which() looks in the current folder first by default, where a file named
    gcloud could sit next to the rule files."""
    return os.name == "nt" and Path(gcloud).resolve().parent == Path.cwd().resolve()


def find_gcloud():
    """The gcloud on the search path, as an absolute path, or None. An empty or relative
    entry in PATH is looked up from the current folder, where a file named gcloud could
    sit next to the rule files, so those entries are skipped."""
    path = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if p and os.path.isabs(p))
    gcloud = shutil.which("gcloud", path=path)
    if not gcloud or gcloud_in_current_folder(gcloud):
        return None
    return gcloud


def minimal_environment():
    # With usage reporting on, gcloud leaves a process running that still uses the temporary
    # folder. Windows then refuses to delete the folder, so its cleanup errors are ignored too.
    return {name: value for name, value in os.environ.items() if name in KEEP} | {
        "CLOUDSDK_CORE_DISABLE_PROMPTS": "1", "CLOUDSDK_CORE_DISABLE_USAGE_REPORTING": "1"}


def gcloud_python():
    """(python, the folders that hold gcloud's modules), or None."""
    gcloud = find_gcloud()
    if not gcloud:
        return None
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as empty:
            info = subprocess.run([gcloud, "info", "--format=json"], capture_output=True, text=True, env=minimal_environment(), cwd=empty)
    except OSError:
        return None
    if info.returncode:
        return None
    try:
        data = json.loads(info.stdout)
    except ValueError:
        return None
    root, python = data.get("installation", {}).get("sdk_root"), data.get("basic", {}).get("python_location")
    if not root or not python:
        return None
    lib = Path(root) / "lib"
    return python, [str(lib), str(lib / "third_party")]


def parse_with_gcloud(runtime, items):
    """items: [(direction, path)]. Returns one result per item."""
    python, paths = runtime
    items = [(kind, str(Path(path).resolve())) for kind, path in items]
    env = minimal_environment()
    # -I leaves the current folder and PYTHON* variables out of the module search, and the
    # parser runs in an empty folder, so a json.py or similar next to the rule files can't
    # run in place of a module. gcloud's own folders go in through argv.
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as empty:
            result = subprocess.run([python, "-I", "-c", PARSER, json.dumps(paths), json.dumps(items)],
                                    capture_output=True, text=True, env=env, cwd=empty)
    except OSError as error:
        raise RuntimeError(f"couldn't start gcloud's Python, {python}: {error}") from error
    if result.returncode:
        raise RuntimeError("couldn't run gcloud's parser: " + (result.stderr.strip().splitlines() or ["no output"])[-1])
    try:
        return json.loads(result.stdout)
    except ValueError as error:
        raise RuntimeError(f"couldn't read what gcloud's parser printed: {error}") from error


def parser_available():
    """True if gcloud is installed and its parser for rule files loads (for tests)."""
    runtime = gcloud_python()
    if not runtime:
        return False
    try:
        return parse_with_gcloud(runtime, []) == []
    except (RuntimeError, ValueError):
        return False


def direction(text):
    """ingress, egress, or None for a file with no rules. Raises ValueError if it can't tell."""
    found = {d for d in ("ingress", "egress") if re.search(rf"^\s*(# )?\s*-?\s*{d}(From|To):", text, re.M)}
    if len(found) > 1:
        raise ValueError("has both ingress and egress rules; keep them in separate files")
    if found:
        return found.pop()
    content = [line for line in text.splitlines() if line.strip() and not re.match(r"^\s*#", line)]
    if content and [line.strip() for line in content] != ["[]"]:
        raise ValueError("has no ingressFrom, ingressTo, egressFrom or egressTo, so it isn't a list of ingress or egress rules")
    return None


def known_numbers():
    projects = set(render_gcloud.INDEX)
    folders = {render_gcloud.CATALOG["all_regions_serverless_folder"], *(r["serverless_folder"] for r in render_gcloud.CATALOG["regions"].values())}
    return projects, folders


def check_numbers(text):
    """Databricks numbers by kind, and the numbers that aren't Databricks'. YAML takes them with
    double quotes, single quotes or none, as gcloud writes them. Comments don't count."""
    projects, folders = known_numbers()
    theirs, other = [], []
    text = re.sub(r"(^|\s)#.*$", "", text, flags=re.M)
    for kind, number in re.findall(r"(?<![\w/])(projects|folders)/([0-9]+)(?![\w/])", text):
        (theirs if number in (projects if kind == "projects" else folders) else other).append(f"{kind}/{number}")
    return sorted(set(theirs)), sorted(set(other))


def check_live():
    import urllib.request
    import update_regions
    with urllib.request.urlopen(update_regions.PAGE + ".md", timeout=30) as response:
        data = update_regions.parse(response.read().decode("utf-8"))
    return update_regions.to_json(data) == update_regions.DATA.read_text(encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", type=Path, help="rule files written by render_gcloud.py, or your own")
    parser.add_argument("--no-gcloud", action="store_true", help="skip gcloud's parser")
    parser.add_argument("--allow-open", action="append", default=[], metavar="TITLE", help="accept the rule with this title although it's open to everyone; repeat for more")
    parser.add_argument("--live", action="store_true", help="also compare regions.json with Databricks' page")
    args = parser.parse_args(argv)
    tolerant_output()
    # PowerShell passes out/*.yaml on as it is.
    args.files = [Path(name) for path in args.files for name in (not path.exists() and sorted(glob.glob(str(path))) or [path])]

    failed = False
    runtime = None
    if not args.no_gcloud:
        if (found := shutil.which("gcloud")) and gcloud_in_current_folder(found):
            print("FAIL  The first gcloud on the search path is in the current folder, next to the files. Run this from another folder.")
            return 1
        runtime = gcloud_python()
        if not runtime:
            print("FAIL  " + ("gcloud didn't answer `gcloud info`, or didn't say where its Python is. Check `gcloud info` works, or add --no-gcloud."
                              if find_gcloud() else "gcloud isn't on the search path. Install the Google Cloud SDK, or add --no-gcloud."))
            return 1

    with tempfile.TemporaryDirectory() as folder:
        jobs, labels = [], []
        for path in args.files:
            try:
                text = path.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError) as error:
                print(f"FAIL  {path}: can't read it: {error}")
                failed = True
                continue
            try:
                kind = direction(text)
            except ValueError as error:
                print(f"FAIL  {path}: {error}")
                failed = True
                continue
            switched = render_gcloud.uncomment(text)
            ours, other = check_numbers(switched)
            print(f"      {path}: {len(ours)} Databricks project numbers and folder IDs, each in regions.json")
            if other:
                print(f"      {path}: not Databricks' numbers, check they're yours: {', '.join(other)}")
            live = "\n".join(line for line in text.splitlines() if not re.match(r"^\s*#", line))
            if left := sorted(set(re.findall(r"[A-Z][A-Z_]{5,}[A-Z]", live)) & PLACEHOLDERS):
                print(f"FAIL  {path}: replace the placeholder {', '.join(left)} before applying it")
                failed = True
            if kind is None:
                print(f"      {path}: no rules; apply it with --clear-...-policies, since gcloud refuses an empty file")
                continue
            if runtime is None:
                continue
            on = Path(folder) / f"{len(jobs)}-{path.name}"
            on.write_text(switched, encoding="utf-8", newline="\n")
            stripped = re.sub(r"^\s*#.*$\n?", "", text, flags=re.M).strip()
            if stripped and stripped != "[]":
                jobs.append((kind, str(path))); labels.append(f"{path}")
            if switched != text:
                jobs.append((kind, str(on))); labels.append(f"{path} with every entry switched on")
        if jobs:
            try:
                results = parse_with_gcloud(runtime, jobs)
            except RuntimeError as error:
                print(f"FAIL  {error}. Add --no-gcloud to skip this check.")
                return 1
            if len(results) != len(labels):
                print(f"FAIL  gcloud's parser returned {len(results)} results for {len(labels)} files. Add --no-gcloud to skip this check.")
                return 1
            reported = set()
            for label, result in zip(labels, results):
                if "error" in result:
                    print(f"FAIL  {label}: gcloud refuses it: {result['error']}")
                    failed = True
                elif result["unknown"]:
                    print(f"FAIL  {label}: fields the API doesn't know: {printable(', '.join(result['unknown']))}")
                    failed = True
                else:
                    count = len(result["titles"])
                    print(f"ok    {label}: gcloud reads {count} rule{'' if count == 1 else 's'}: {printable(', '.join(t or '(no title)' for t in result['titles']))}")
                for title, why in result.get("open", []):
                    if (label.partition(" with every entry")[0], title, why) in reported:
                        continue
                    reported.add((label, title, why))
                    if title and title in args.allow_open:
                        print(f"      {label}: rule {printable(title)} {why}, accepted with --allow-open")
                        continue
                    fix = "Name the callers, or where they come from" if "admits" in why else "Name the projects"
                    accept = f"add --allow-open {shlex.quote(printable(title))}" if title else "give it a title and add --allow-open with it"
                    print(f"FAIL  {label}: rule {printable(title) or '(no title)'} {why}, so the perimeter doesn't stop it. {fix}. "
                          f"If the perimeter's owner accepts the rule as it is, {accept}.")
                    failed = True

    if args.live:
        try:
            current = check_live()
        except (OSError, ValueError) as error:
            print(f"FAIL  couldn't compare regions.json with Databricks' page: {error}")
            failed = True
        else:
            if current:
                print(f"ok    regions.json matches {render_gcloud.CATALOG['source']}")
            else:
                print("FAIL  regions.json differs from Databricks' page. Run python scripts/update_regions.py, then write the files again.")
                failed = True
    if args.no_gcloud:
        print("Skipped with --no-gcloud: whether gcloud can read the files, unknown fields, and rules open to everyone.")
    print("Some checks failed." if failed else "The other checks passed." if args.no_gcloud else "All checks passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
