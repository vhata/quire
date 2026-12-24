"""Exercise the installed Git hook and the gate's handling of agent worktrees.

Neither runs the full gate again. The hook tests use a stand-in ./check, and
the gate tests run the real one on a copy whose slow suites are emptied.
"""

import os
import secrets
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

TOOLKIT = Path(__file__).resolve().parents[1]


class HookTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="quire hooks ")
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name) / "test repo"
        self.repo.mkdir()
        self.env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_AUTHOR_NAME="Test", GIT_COMMITTER_NAME="Test",
                        GIT_AUTHOR_EMAIL="test@example.org", GIT_COMMITTER_EMAIL="test@example.org",
                        TMPDIR=temp.name, EXPECTED_TOOLS=str(self.repo / ".cache/check-tools"))
        for key in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "QUIRE_CHECK_TOOLS"):
            self.env.pop(key, None)
        self.run_command("git", "init", "-q")
        shutil.copy(TOOLKIT / "setup", self.repo)
        shutil.copytree(TOOLKIT / ".githooks", self.repo / ".githooks")
        self.check = self.repo / "check"
        self.check.write_text("""#!/usr/bin/env bash
set -eu
[[ ! -v GIT_INDEX_FILE && ! -v GIT_DIR && ! -e .git ]]
[[ $QUIRE_CHECK_TOOLS == "$EXPECTED_TOOLS" ]]
[[ ! -e extra && ! -e intent ]]
[[ $(cat 'file name') == good ]] || { echo 'bad snapshot' >&2; exit 1; }
""")
        self.check.chmod(0o755)
        self.file = self.repo / "file name"
        self.file.write_text("good")
        self.run_command("git", "add", ".")

    def run_command(self, *args, check=True):
        return subprocess.run(args, cwd=self.repo, env=self.env, check=check,
                              capture_output=True, text=True, timeout=10)

    def test_setup_and_staged_snapshot(self):
        self.run_command("./setup")
        self.run_command("./setup")
        self.assertFalse((self.repo / ".githooks/pre-push").exists())
        self.file.write_text("unstaged")
        self.check.write_text("#!/bin/sh\nexit 1\n")
        for name in ("extra", "intent"):
            (self.repo / name).touch()
        self.run_command("git", "add", "-N", "intent")
        self.run_command("git", "commit", "-qm", "Seed")
        self.assertEqual(self.run_command("git", "show", "HEAD:file name").stdout, "good")
        self.assertEqual(self.file.read_text(), "unstaged")

        self.run_command("git", "add", "file name")
        self.file.write_text("good")
        result = self.run_command("git", "commit", "-qm", "Reject", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bad snapshot", result.stderr)
        self.assertEqual(self.run_command("git", "show", ":file name").stdout, "unstaged")
        self.assertEqual(self.file.read_text(), "good")
        self.assertEqual(list(self.repo.parent.iterdir()), [self.repo])

    def test_unstaged_attributes_do_not_change_the_snapshot(self):
        self.run_command("./setup")
        attrs = self.repo / ".gitattributes"
        attrs.write_text('"file name" text eol=lf\n')
        self.file.write_text("good\n")
        self.run_command("git", "add", ".gitattributes", "file name")
        attrs.write_text('"file name" text eol=crlf\n')
        result = self.run_command("git", "commit", "-qm", "Seed", check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("eol=crlf", attrs.read_text())

    def test_path_limited_commit_includes_deletions(self):
        extra = self.repo / "extra"
        extra.touch()
        self.run_command("git", "add", "extra")
        self.run_command("git", "commit", "-qm", "Seed")
        self.run_command("./setup")
        self.file.write_text("unrelated")
        self.run_command("git", "add", "file name")
        extra.unlink()
        self.run_command("git", "commit", "--only", "-qm", "Remove", "--", "extra")
        self.assertFalse(self.run_command("git", "ls-files", "extra").stdout)
        self.assertEqual(self.run_command("git", "show", ":file name").stdout, "unrelated")

    def test_missing_or_nonexecutable_staged_check_blocks_commit(self):
        self.run_command("./setup")
        for args in (("update-index", "--chmod=-x", "check"), ("rm", "-f", "--cached", "check")):
            self.run_command("git", *args)
            result = self.run_command("git", "commit", "-qm", "Reject", check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("executable ./check", result.stderr)

    def test_setup_respects_other_hooks(self):
        hook = self.repo / ".git/hooks/commit-msg"
        hook.parent.mkdir(exist_ok=True)
        hook.touch()
        hook.chmod(0o755)
        self.assertNotEqual(self.run_command("./setup", check=False).returncode, 0)
        self.assertNotEqual(self.run_command("git", "config", "--get", "core.hooksPath",
                                            check=False).returncode, 0)
        self.run_command("git", "config", "core.hooksPath", "custom")
        self.assertNotEqual(self.run_command("./setup", check=False).returncode, 0)
        self.assertEqual(self.run_command("git", "config", "--get", "core.hooksPath").stdout,
                         "custom\n")


class GateTests(unittest.TestCase):
    """Run ./check in a committed copy of the toolkit and in a worktree of it."""

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="quire gate ")
        cls.addClassCleanup(temp.cleanup)
        cls.outer = Path(temp.name) / "checkout"
        cls.inner = cls.outer / ".claude/worktrees/inner"

        def skipped(directory, names):
            skip = {".git", ".cache", "__pycache__"} & set(names)
            if Path(directory) == TOOLKIT:
                skip |= {".claude"} & set(names)
            return skip

        shutil.copytree(TOOLKIT, cls.outer, ignore=skipped, symlinks=True)
        # The gate under test is everything before these suites. Running them
        # here would repeat the whole gate, and this file would call itself.
        for suite in ("tests/test_hooks.py", "tests/test_interactive.py", "test_quire.py",
                      "prompt/test_prompt.py"):
            if not (cls.outer / suite).is_file():
                raise AssertionError(f"{suite} is missing from the copy")
            (cls.outer / suite).write_bytes(b"")
        tools = os.environ.get("QUIRE_CHECK_TOOLS") or str(TOOLKIT / ".cache/check-tools")
        cls.env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                       GIT_AUTHOR_NAME="Test", GIT_COMMITTER_NAME="Test",
                       GIT_AUTHOR_EMAIL="test@example.org", GIT_COMMITTER_EMAIL="test@example.org",
                       QUIRE_CHECK_TOOLS=str(Path(tools).resolve()))
        for key in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE"):
            cls.env.pop(key, None)
        for args in (("init", "-q"), ("add", "-A"), ("commit", "-qm", "Seed"),
                     ("worktree", "add", "-q", "-b", "inner", str(cls.inner))):
            subprocess.run(["git", *args], cwd=cls.outer, env=cls.env, check=True,
                           capture_output=True, timeout=30)
        # Built at run time, so this file holds nothing a scanner would report.
        cls.token = "ghp_" + secrets.token_hex(18)

    def gate(self, root):
        result = subprocess.run(["./check"], cwd=root, env=self.env, capture_output=True,
                                text=True, timeout=120)
        self.assertNotIn(self.token, result.stdout + result.stderr)
        return result

    def plant(self, directory):
        """Write one file for each scanner and return them in the order the gate fails."""
        directory.mkdir(parents=True, exist_ok=True)
        files = {"leaks found": directory / "token.txt", "F401": directory / "unused.py",
                 "trailing whitespace": directory / "space.md"}
        files["leaks found"].write_text(f"key = {self.token}\n")
        files["F401"].write_text("import os\n")
        files["trailing whitespace"].write_text("trailing \n")
        self.addCleanup(lambda: [path.unlink(missing_ok=True) for path in files.values()])
        return files

    def assert_each_file_fails(self, root, files):
        for message, path in files.items():
            with self.subTest(path=path.name):
                result = self.gate(root)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stdout + result.stderr)
                self.assertIn(path.name, result.stdout + result.stderr)
            path.unlink()

    def test_worktrees_at_the_root_are_skipped(self):
        clean = self.gate(self.outer)
        self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
        self.plant(self.inner)
        self.plant(self.outer / ".claude/worktrees")
        result = self.gate(self.outer)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def git(self, *args, check=True):
        result = subprocess.run(["git", *args], cwd=self.outer, env=self.env, check=check,
                                capture_output=True, text=True, timeout=120)
        self.assertNotIn(self.token, result.stdout + result.stderr)
        return result

    def test_a_tracked_file_in_the_skipped_directory_fails(self):
        # Gitleaks and the whitespace walk skip these files, so only the
        # repository checks can refuse them: by the index in a checkout and
        # by presence in a snapshot. Ruff reads .gitignore only inside a
        # repository, so in a snapshot it gets to the unused import first.
        files = self.plant(self.outer / ".claude/worktrees")
        head = self.git("rev-parse", "HEAD").stdout
        for message, path in files.items():
            with self.subTest(path=path.name):
                self.addCleanup(self.git, "rm", "-q", "--cached", "--ignore-unmatch", "--", path)
                self.git("add", "-f", "--", path)
                try:
                    result = self.gate(self.outer)
                    commit = self.git("-c", "core.hooksPath=.githooks", "commit", "-qm", "Reject",
                                      check=False)
                finally:
                    self.git("rm", "-q", "--cached", "--ignore-unmatch", "--", path)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Git tracks files under .claude/worktrees",
                              result.stdout + result.stderr)
                self.assertNotEqual(commit.returncode, 0)
                self.assertIn("F401" if message == "F401" else ".claude/worktrees is in the snapshot",
                              commit.stdout + commit.stderr)
                self.assertEqual(self.git("rev-parse", "HEAD").stdout, head)

    def test_a_worktree_is_checked_in_full_from_inside(self):
        clean = self.gate(self.inner)
        self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
        self.assert_each_file_fails(self.inner, self.plant(self.inner / "notes"))

    def test_the_same_name_deeper_in_the_tree_is_checked(self):
        self.assert_each_file_fails(self.outer, self.plant(self.outer / "notes/.claude/worktrees/x"))

    def test_other_files_beside_the_worktrees_are_checked(self):
        self.assert_each_file_fails(self.outer, self.plant(self.outer / ".claude"))


if __name__ == "__main__":
    unittest.main()
