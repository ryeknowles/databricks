"""Links between the documents, and the settings they name, must exist."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = sorted(p for p in ROOT.rglob("*.md") if ".terraform" not in p.parts)


def without_code(text):
    return re.sub(r"^```.*?^```", "", text, flags=re.M | re.S)


def anchors(path):
    found = set()
    for heading in re.findall(r"^#+ (.+)$", without_code(path.read_text(encoding="utf-8")), re.M):
        heading = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)
        found.add(re.sub(r"[^\w\- ]", "", heading.lower()).strip().replace(" ", "-"))
    return found


class Docs(unittest.TestCase):
    def test_relative_links(self):
        for page in PAGES:
            for link in re.findall(r"\]\(([^)\s]+)\)", without_code(page.read_text(encoding="utf-8"))):
                if re.match(r"[a-z]+:", link):
                    continue
                file, _, anchor = link.partition("#")
                target = (page.parent / file).resolve() if file else page
                with self.subTest(page=page.relative_to(ROOT).as_posix(), link=link):
                    self.assertTrue(target.exists(), "no such file")
                    if anchor:
                        self.assertIn(anchor, anchors(target))

    def test_links_from_code_comments(self):
        for file in [*ROOT.rglob("*.tf"), *ROOT.rglob("*.tfvars"), *ROOT.rglob("*.tfvars.example")]:
            if ".terraform" in file.parts:
                continue
            for name, anchor in re.findall(r"(docs/[\w-]+\.md)(?:#([\w-]+))?", file.read_text(encoding="utf-8")):
                with self.subTest(file=file.relative_to(ROOT).as_posix(), link=name):
                    self.assertTrue((ROOT / name).exists(), "no such file")
                    if anchor:
                        self.assertIn(anchor, anchors(ROOT / name))

    def test_every_use_case_file_is_documented(self):
        text = (ROOT / "docs" / "use-cases.md").read_text(encoding="utf-8")
        for file in (ROOT / "template" / "use-cases").glob("*.tfvars"):
            with self.subTest(file.name):
                self.assertIn(f"use-cases/{file.name}", text)

    def test_template_passes_through_every_module_default(self):
        """The template repeats the module's variables, so their defaults must match."""
        def default(path, name):
            block = re.search(r'variable "%s" \{\n(.*?)^\}' % name, path.read_text(encoding="utf-8"), re.M | re.S).group(1)
            return re.search(r"^  default +=(.*?)(?=^  validation|\Z)", block, re.M | re.S).group(1).split()

        for name in ("restricted_services", "classic_compute", "serverless", "staged", "enforce"):
            with self.subTest(name):
                self.assertEqual(default(ROOT / "template" / "variables.tf", name), default(ROOT / "modules" / "databricks-vpc-sc" / "variables.tf", name))


if __name__ == "__main__":
    unittest.main()
