"""Check the same files in a checkout or a pre-commit snapshot."""

import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "new-quire"


class RepositoryTests(unittest.TestCase):
    def test_checks_run_on_pull_requests_only(self):
        workflow = ROOT / ".github/workflows/check.yml"
        # BaseLoader keeps the unquoted workflow key "on" as a string.
        config = yaml.load(workflow.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(list(config["on"]), ["pull_request"])
        steps = config["jobs"]["check"]["steps"]
        self.assertIn("./check", [step.get("run") for step in steps])

    def test_whitespace(self):
        problems = []
        for directory, folders, files in ROOT.walk():
            folders[:] = sorted(set(folders) - {".git", ".cache", "__pycache__"})
            for name in sorted(files):
                path = directory / name
                if name == ".git" or path.is_symlink() or not path.is_file():
                    continue
                data = path.read_bytes()
                if not data or b"\0" in data:
                    continue
                relative = path.relative_to(ROOT)
                for number, line in enumerate(data.splitlines(), 1):
                    if line.endswith((b" ", b"\t")):
                        problems.append(f"{relative}:{number} trailing whitespace")
                if not data.endswith(b"\n") or data.endswith(b"\n\n"):
                    problems.append(f"{relative} needs one final newline")
        if problems:
            self.fail("\n".join(problems))

    def test_skill(self):
        text = (SKILL / "SKILL.md").read_text()
        self.assertTrue(text.startswith("---\n"))
        header, body = text.removeprefix("---\n").split("\n---\n", 1)
        metadata = yaml.safe_load(header)
        self.assertIsInstance(metadata, dict)
        self.assertLessEqual(set(metadata), {"name", "description", "license", "allowed-tools", "metadata"})
        self.assertEqual(metadata["name"], SKILL.name)
        description = metadata["description"]
        self.assertIsInstance(description, str)
        self.assertTrue(description.strip())
        self.assertLessEqual(len(description), 1024)
        self.assertNotRegex(description, r"[<>]|\[TODO:")
        self.assertTrue(body.strip())
        self.assertNotIn("[TODO:", body)

        interface = yaml.safe_load((SKILL / "agents/openai.yaml").read_text())["interface"]
        for field in ("display_name", "short_description", "default_prompt"):
            self.assertTrue(interface[field].strip(), field)
        self.assertIn(f"${SKILL.name}", interface["default_prompt"])

        for link in re.findall(r"\]\(([^)]+)\)", body):
            if "://" not in link:
                self.assertTrue((SKILL / link.split("#")[0]).is_file(), link)
        for template in ("NOW.md", "inbox.md", "instructions.md"):
            self.assertTrue((SKILL / "assets" / template).read_text().strip(), template)


if __name__ == "__main__":
    unittest.main()
