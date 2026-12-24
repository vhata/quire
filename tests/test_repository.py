"""Check the same files in a checkout or a pre-commit snapshot."""

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "new-quire"
# Agent worktrees are kept here, untracked. ./check, tools/gitleaks.toml and
# .gitignore name the same directory.
WORKTREES = Path(".claude/worktrees")


def whitespace_problems(root):
    problems = []
    for directory, folders, files in root.walk():
        skip = {".git", ".cache", "__pycache__"}
        # Only the directory at the root holds worktrees. One with the same
        # name deeper in the tree is checked like any other.
        if directory == root / WORKTREES.parent:
            skip.add(WORKTREES.name)
        folders[:] = sorted(set(folders) - skip)
        for name in sorted(files):
            path = directory / name
            if name == ".git" or path.is_symlink() or not path.is_file():
                continue
            data = path.read_bytes()
            if not data or b"\0" in data:
                continue
            relative = path.relative_to(root)
            for number, line in enumerate(data.splitlines(), 1):
                if line.endswith((b" ", b"\t")):
                    problems.append(f"{relative}:{number} trailing whitespace")
            if not data.endswith(b"\n") or data.endswith(b"\n\n"):
                problems.append(f"{relative} needs one final newline")
    return problems


def tracked_worktree_files(root):
    env = {name: value for name, value in os.environ.items()
           if not name.startswith("GIT_") or name.startswith("GIT_CONFIG_")}
    # Where the file system ignores case, the index can hold another
    # spelling of the directory for files that are on disk inside it.
    listed = subprocess.run(["git", "ls-files", "-z", "--", f":(icase){WORKTREES}"], cwd=root,
                            env=env, check=True, capture_output=True, text=True, timeout=30)
    return [name for name in listed.stdout.split("\0") if name]


class RepositoryTests(unittest.TestCase):
    def test_checks_run_on_pull_requests_only(self):
        workflow = ROOT / ".github/workflows/check.yml"
        # BaseLoader keeps the unquoted workflow key "on" as a string.
        config = yaml.load(workflow.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(list(config["on"]), ["pull_request"])
        steps = config["jobs"]["check"]["steps"]
        self.assertIn("./check", [step.get("run") for step in steps])

    def test_whitespace(self):
        problems = whitespace_problems(ROOT)
        if problems:
            self.fail("\n".join(problems))

    def test_whitespace_skips_only_the_root_worktree_directory(self):
        temp = tempfile.TemporaryDirectory(prefix="quire repository ")
        self.addCleanup(temp.cleanup)
        # The root being checked may itself be a worktree inside a checkout.
        root = Path(temp.name) / WORKTREES / "inner"
        bad = [root / WORKTREES / "other/bad.md", root / "notes" / WORKTREES / "bad.md",
               root / ".claude/bad.md", root / "worktrees/bad.md", root / "bad.md"]
        for path in bad:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("trailing \n")
        found = whitespace_problems(root)
        self.assertCountEqual(found, [f"{path.relative_to(root)}:1 trailing whitespace"
                                      for path in bad[1:]])

    def test_nothing_is_tracked_in_the_worktree_directory(self):
        # The other checks skip this directory, so a file committed there
        # would never be checked. A snapshot holds tracked files only.
        if not (ROOT / ".git").exists():
            self.assertFalse((ROOT / WORKTREES).exists(), f"{WORKTREES} is in the snapshot")
            return
        self.assertEqual(tracked_worktree_files(ROOT), [], f"Git tracks files under {WORKTREES}")

    def test_tracked_worktree_files_are_found_whatever_their_case(self):
        temp = tempfile.TemporaryDirectory(prefix="quire repository ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

        def git(*args):
            return subprocess.run(["git", *args], cwd=root, env=env, check=True,
                                  capture_output=True, text=True, timeout=30).stdout.strip()

        git("init", "-q")
        (root / "note.md").write_text("note\n")
        blob = git("hash-object", "-w", "note.md")
        # Index entries only, as a case-insensitive file system would show
        # each of these names for a file on disk under .claude/worktrees/.
        names = [".claude/worktrees/t/note.md", ".Claude/Worktrees/t/note.md"]
        for name in [*names, "notes/.claude/worktrees/note.md", ".claude/note.md", "note.md"]:
            git("update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
        self.assertCountEqual(tracked_worktree_files(root), names)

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
