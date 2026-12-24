"""Exercise the installed Git hook and the gate's handling of agent worktrees
and long files.

Neither runs the full gate again. The hook tests use a stand-in ./check, and
the gate tests run the real one on a copy whose slow suites are emptied.
"""

import importlib.util
import json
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

    def long_file(self, path):
        """Write a file with no blank line and the token across byte 125,000.

        Six characters of the token come before that byte. A longer start
        can be reported on its own, as a value that ends where the piece does.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        line = b"x" * 79 + b"\n"
        data = line * 1562 + b"x" * 27 + f"\nkey = {self.token}\n".encode() + line * 250
        self.assertEqual(data.index(self.token.encode()), 125_000 - 6)
        self.assertNotIn(b"\n\n", data)
        path.write_bytes(data)
        self.addCleanup(path.unlink, missing_ok=True)
        return path

    def test_a_token_across_a_cut_in_a_long_file_fails(self):
        # Gitleaks reads a file 100,000 bytes at a time and cuts 25,000 bytes
        # later when no blank line comes first. The directory scan alone
        # passes this file. If it starts to report it, the cut has moved and
        # this file no longer tests the scan in parts.
        alone = self.long_file(self.outer.parent / "alone/long.txt")
        scan = subprocess.run(["gitleaks", "dir", "--no-banner", "--redact", "."], cwd=alone.parent,
                              env=dict(self.env, PATH=f"{self.env['QUIRE_CHECK_TOOLS']}/bin:{self.env['PATH']}"),
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(scan.returncode, 0, scan.stdout + scan.stderr)

        skipped = self.long_file(self.outer / ".claude/worktrees/long.txt")
        result = self.gate(self.outer)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        skipped.unlink()

        for root, path in ((self.outer, self.outer / "notes/long.txt"),
                           (self.outer, self.outer / "notes/.claude/worktrees/long.txt"),
                           (self.inner, self.inner / "long.txt")):
            with self.subTest(path=path):
                self.long_file(path)
                result = self.gate(root)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("leaks found", result.stdout + result.stderr)
                self.assertIn(f"{path.relative_to(root)}/", result.stdout + result.stderr)
                path.unlink()

    def test_a_long_file_is_scanned_in_parts_in_a_snapshot(self):
        path = self.long_file(self.outer / "notes/long.txt")
        head = self.git("rev-parse", "HEAD").stdout
        self.addCleanup(self.git, "rm", "-q", "--cached", "--ignore-unmatch", "--", path)
        self.git("add", "--", path)
        commit = self.git("-c", "core.hooksPath=.githooks", "commit", "-qm", "Reject", check=False)
        self.assertNotEqual(commit.returncode, 0)
        self.assertIn("leaks found", commit.stdout + commit.stderr)
        self.assertIn("notes/long.txt/", commit.stdout + commit.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD").stdout, head)


class PartsTests(unittest.TestCase):
    """Check the parts that tools/long_files.py gives Gitleaks without running the gate."""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("long_files", TOOLKIT / "tools/long_files.py")
        cls.tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.tool)
        tools = os.environ.get("QUIRE_CHECK_TOOLS") or str(TOOLKIT / ".cache/check-tools")
        cls.env = dict(os.environ, PATH=f"{Path(tools).resolve()}/bin:{os.environ['PATH']}")

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="quire parts ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "root"
        self.parts = Path(temp.name) / "parts"
        self.root.mkdir()

    def reported(self, directory):
        """Scan a directory the way the gate does and return the values found."""
        report = directory.parent / "report.json"
        subprocess.run(["gitleaks", "dir", "--no-banner", "--report-path", report, "--config",
                        TOOLKIT / "tools/gitleaks.toml", "."], cwd=directory, env=self.env,
                       capture_output=True, timeout=120)
        return {finding["Secret"] for finding in json.loads(report.read_text())}

    def test_every_token_in_a_long_file_is_whole_in_a_part(self):
        # Built at run time, so this file holds nothing a scanner would report.
        tokens = ["ghp_" + secrets.token_hex(18) for _ in range(20_000)]
        (self.root / "many.txt").write_text("".join(f"key = {token}\n" for token in tokens))
        # The scan this repeats loses some, or the file is too short to test with.
        self.assertLess(len(self.reported(self.root) & set(tokens)), len(tokens))
        self.assertEqual(self.tool.write_parts(self.root, self.parts), [Path("many.txt")])
        self.assertEqual(set(tokens) - self.reported(self.parts), set())

    def test_a_part_that_starts_like_an_executable_is_still_scanned(self):
        # Gitleaks skips a file whose first bytes are the signature of an
        # executable, document or archive. Parts start anywhere in a file.
        tool = self.tool
        token = "ghp_" + secrets.token_hex(18)
        line = b"x" * 79 + b"\n"
        for signature in (b"MZ", b"%PDF-1.7\n", b"\x7fELF", b"PK\x03\x04"):
            with self.subTest(signature=signature):
                # Only the part that starts with the signature holds the token whole.
                data = bytearray(line * (3 * tool.LIMIT // len(line)))
                data[tool.STEP:tool.STEP + len(signature)] = signature
                middle = tool.STEP + tool.PART // 2
                data[middle - 26:middle + 21] = f"\nkey = {token}\n".encode()
                (self.root / "notes.txt").write_bytes(data)
                parts = self.parts / signature.hex() / "parts"
                tool.write_parts(self.root, parts)
                self.assertIn(token, self.reported(parts))

    def test_parts_overlap_and_fit_in_one_read(self):
        tool = self.tool
        self.assertLessEqual(tool.PART, tool.LIMIT)
        self.assertLess(tool.STEP, tool.PART)
        sizes = {"short": tool.LIMIT, "long": tool.LIMIT + 1, "even": 3 * tool.STEP + tool.PART,
                 "odd": 3 * tool.STEP + tool.PART + 1, "notes/deep/big.bin": 1_000_003}
        for name, size in sizes.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(secrets.token_bytes(size))
        copied = tool.write_parts(self.root, self.parts)
        self.assertCountEqual(copied, [Path(name) for name in sizes if name != "short"])
        self.assertFalse((self.parts / "short").exists())
        for relative in copied:
            data = (self.root / relative).read_bytes()
            offsets = sorted(int(path.name) for path in (self.parts / relative).iterdir())
            self.assertEqual(offsets, list(range(0, offsets[-1] + 1, tool.STEP)))
            for offset in offsets:
                folder = self.parts / relative / str(offset)
                self.assertEqual([path.name for path in folder.iterdir()], [relative.name])
                part = (folder / relative.name).read_bytes()
                # Gitleaks takes the newlines in its first read and the part in its second.
                self.assertEqual(part[:tool.LIMIT], b"\n" * tool.LIMIT)
                part = part[tool.LIMIT:]
                self.assertEqual(part, data[offset:offset + tool.PART])
                self.assertTrue(len(part) == tool.PART or offset == offsets[-1])
            # The last part reaches the end, and no part before it does.
            self.assertGreaterEqual(offsets[-1] + tool.PART, len(data))
            self.assertTrue(len(offsets) == 1 or offsets[-2] + tool.PART < len(data))

    def test_only_files_the_gate_checks_are_copied(self):
        big = b"x" * (self.tool.LIMIT + 1)
        names = ["big.txt", ".claude/worktrees/inner/big.txt", "notes/.cache.txt", ".git/big",
                 ".cache/tool", "notes/.cache/tool", "notes/__pycache__/big.pyc"]
        for name in names:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(big)
        (self.root / "link.txt").symlink_to("big.txt")
        # The Gitleaks configuration leaves the worktree parts out of the scan.
        self.assertCountEqual(self.tool.write_parts(self.root, self.parts),
                              [Path(name) for name in names[:3]])


if __name__ == "__main__":
    unittest.main()
