"""What the scripts share: Databricks' published numbers, and reading files that
PowerShell may have written."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGIONS = ROOT / "modules" / "databricks-vpc-sc" / "regions.json"
CATALOG = json.loads(REGIONS.read_text(encoding="utf-8"))


def decode(raw):
    """Text from bytes. Windows PowerShell's > writes UTF-16 with a byte order mark; PowerShell 7 writes UTF-8."""
    return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")


def printable(value):
    """A value from a log or an export, safe to print: characters that don't print,
    such as terminal escape sequences, are shown as \\x.. codes."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in str(value))


def tolerant_output():
    """Print a character the output can't encode as a \\u.. code. On Windows, output sent to a
    file or a pipe can't hold every character that a rule title can, and would stop the script."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
