#!/usr/bin/env bash
# Runs every test. Needs Terraform 1.9 or later and Python 3.10 or later.
# Uses no credentials and creates nothing.
set -uo pipefail
cd "$(dirname "$0")/.."

# Share one copy of each provider between the folders.
export TF_PLUGIN_CACHE_DIR="${TF_PLUGIN_CACHE_DIR:-$PWD/.terraform-cache}"
mkdir -p "$TF_PLUGIN_CACHE_DIR"
PYTHON="${PYTHON:-$(command -v python3 || command -v python)}"

# Stop early, with a clear message, on a version the checks don't support.
command -v terraform >/dev/null || { echo "Terraform isn't installed: it needs 1.9 or later."; exit 1; }
"$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null || { echo "Python 3.10 or later is needed, not $("$PYTHON" --version 2>&1)."; exit 1; }
terraform version -json | "$PYTHON" -c 'import json, sys; v = tuple(int(n) for n in json.load(sys.stdin)["terraform_version"].split("-")[0].split(".")[:2]); sys.exit(v < (1, 9))' \
  || { echo "Terraform 1.9 or later is needed, not $(terraform version | head -n 1)."; exit 1; }
echo "Using $(terraform version | head -n 1), $("$PYTHON" --version 2>&1), $(gcloud version 2>/dev/null | head -n 1 || echo "no Google Cloud SDK")"
# In CI, a test whose tool is missing (gcloud's parser, PyYAML) fails instead of skipping.
if [ -n "${GITHUB_ACTIONS:-}" ]; then export VPC_SC_STRICT_TESTS="${VPC_SC_STRICT_TESTS:-1}"; fi
logs="$(mktemp -d)"
trap 'rm -rf "$logs"' EXIT

echo "Formatting"
terraform fmt -check -recursive || exit 1

# One folder at a time: the shared plugin cache isn't safe to fill in parallel.
echo "Initializing"
for folder in modules/*/ template examples/*/; do
  terraform -chdir="$folder" init -backend=false -input=false -no-color >"$logs/init" 2>&1 || { cat "$logs/init"; exit 1; }
done

run() { # name, command...
  local name="$1"; shift
  if "$@" >"$logs/$name" 2>&1; then
    # unittest reports skips only in its own output, so show them here.
    echo "  ok    $name$(grep -o 'skipped=[0-9]*' "$logs/$name" | head -n 1 | sed 's/^/ (/; s/$/)/')"
    return
  fi
  echo "  FAIL  $name"
  cat "$logs/$name"
  # Shows the failure on the commit, where no sign-in is needed to read it.
  if [ -n "${GITHUB_ACTIONS:-}" ]; then echo "::error title=$name::$(tail -n 20 "$logs/$name" | sed 's/%/%25/g' | awk '{printf "%s%%0A", $0}')"; fi
  return 1
}
export -f run
export logs PYTHON

echo "Testing"
{
  for folder in modules/*/; do echo "run validate-$(basename "$folder") terraform -chdir=$folder validate -no-color"; done
  echo "run module-rules terraform -chdir=modules/databricks-vpc-sc test -no-color"
  echo "run module-alerts terraform -chdir=modules/violation-alerts test -no-color"
  echo "run module-endpoint terraform -chdir=modules/serverless-psc-endpoint test -no-color"
  echo "run template terraform -chdir=template test -no-color -var-file=terraform.tfvars.example"
  for file in template/use-cases/*.tfvars; do
    name="$(basename "$file")"
    echo "run use-case-${name%.tfvars} terraform -chdir=template test -no-color -var-file=terraform.tfvars.example -var-file=use-cases/$name"
  done
  for folder in examples/*/; do echo "run example-$(basename "$folder") terraform -chdir=$folder test -no-color -var-file=terraform.tfvars.example"; done
  for file in tests/test_*.py; do echo "run $(basename "$file" .py) $PYTHON -I $file"; done
} | xargs -P 4 -I{} bash -c '{}' || { echo "Some checks failed."; exit 1; }
echo "All checks passed."
