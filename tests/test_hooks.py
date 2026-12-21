"""Exercise the installed Git hook without recursively running the full gate."""

import os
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


if __name__ == "__main__":
    unittest.main()
