"""Exercise the shared toolkit against journals containing only notes and config."""

from pathlib import Path
import hashlib
import json
import os
import random
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

# Badge colours are the caller's own choice for their prompt. Drop it so the
# expected prompts below hold whatever the shell running the tests has set.
os.environ.pop("QUIRE_PROMPT_COLOR", None)

TOOLKIT = Path(__file__).resolve().parent


class QuireTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="quire tests ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        # Prompt caches go beside the journals and never into the real ~/.cache.
        self.env = dict(os.environ, XDG_CACHE_HOME=str(self.base / "caches"),
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_AUTHOR_NAME="Test", GIT_COMMITTER_NAME="Test",
                        GIT_AUTHOR_EMAIL="test@example.org", GIT_COMMITTER_EMAIL="test@example.org")
        for key in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE"):
            self.env.pop(key, None)
        self.first = self.create("garden", "gdn")
        self.second = self.create("my trips", "trv")

    def command(self, root, *args):
        return subprocess.run(args, cwd=root, env=self.env, text=True, capture_output=True,
                              check=True).stdout

    def create(self, name, label):
        root = self.base / name
        (root / "projects/one").mkdir(parents=True)
        (root / "projects/one/TODO.md").write_text(f"- [ ] Visit {name}\n")
        (root / "NOW.md").write_text(name + "\n")
        (root / "inbox.md").write_text("# Inbox\n")
        (root / "quire.toml").write_text(f'[{label}]\nvisibility="always"\n')
        self.command(root, "git", "init", "-q")
        self.command(root, "git", "add", "inbox.md")
        self.command(root, "git", "commit", "-qm", "Seed inbox")
        return root

    def shell(self, script, *arguments):
        return self.command(self.base, "bash", "--norc", "-c", """
            set -eu
            source "$1/shell.sh"
        """ + script, "test", TOOLKIT, *arguments)

    def test_commands_and_capture_scope(self):
        self.command(self.first, "git", "add", "NOW.md")
        output = self.shell("""
            PS1='> '
            PROMPT_COMMAND=existing_hook
            quire_add garden
            quire_add "my trips" --as travel
            [[ $PS1 == '> ' && $PROMPT_COMMAND == existing_hook ]]
            cd /
            travel now
            garden now
            garden todo one
            travel pick 1
            garden dump first
            travel dump second
        """)
        self.assertTrue(output.startswith("my trips\ngarden\n"))
        self.assertIn("Visit garden", output)
        self.assertIn("Visit my trips", output)
        for root, own, other in [(self.first, "first", "second"), (self.second, "second", "first")]:
            inbox = self.command(root, "git", "show", "HEAD:inbox.md")
            self.assertIn("- " + own, inbox)
            self.assertNotIn("- " + other, inbox)
            self.assertEqual(self.command(root, "git", "log", "-1", "--format=", "--name-only"),
                             "inbox.md\n")
        self.assertEqual(self.command(self.first, "git", "diff", "--cached", "--name-only"), "NOW.md\n")

    def committed_thoughts(self, rev):
        inbox = self.command(self.first, "git", "show", f"{rev}:inbox.md")
        return [line[2:] for line in inbox.splitlines() if line.startswith("- ")]

    def test_concurrent_captures_commit_each_thought_separately(self):
        root = self.first
        self.command(root, "git", "add", "NOW.md")
        (root / "NOW.md").write_text("unstaged changes\n")

        # Rendezvous at the real directory lock so both dumps are in flight
        # even when the scheduler gives the first process a head start.
        self.shell("""
            quire_add garden
            flock() {
                touch ".git/$own"
                until [[ -e .git/$other ]]; do
                    (( SECONDS < 10 )) || return 1
                    sleep 0.01
                done
                command flock "$@"
            }
            export -f flock
            own=first other=second garden dump first &
            first=$!
            own=second other=first garden dump second &
            second=$!
            status=0
            wait "$first" || status=1
            wait "$second" || status=1
            [[ -f garden/.git/first && -f garden/.git/second && $status == 0 ]]
        """)
        self.assertEqual(self.command(root, "git", "rev-list", "--count", "HEAD"), "3\n")
        thoughts = []
        for rev in ("HEAD~1", "HEAD"):
            self.assertEqual(self.command(root, "git", "show", "--format=", "--name-only", rev),
                             "inbox.md\n")
            subject = self.command(root, "git", "show", "-s", "--format=%s", rev).strip()
            thoughts.insert(0, subject.removeprefix("Inbox: "))
            self.assertEqual(self.committed_thoughts(rev), thoughts)
        self.assertCountEqual(thoughts, ["first", "second"])
        self.assertEqual(self.command(root, "git", "status", "--porcelain", "--", "inbox.md"), "")
        self.assertEqual(self.command(root, "git", "diff", "--cached", "--name-only"), "NOW.md\n")
        self.assertEqual(self.command(root, "git", "show", ":NOW.md"), "garden\n")
        self.assertEqual((root / "NOW.md").read_text(), "unstaged changes\n")

    def dump(self, root, text):
        return subprocess.run([TOOLKIT / "bin/quire", root, "dump", text], cwd=self.base, env=self.env,
                              text=True, capture_output=True, start_new_session=True)

    def reject_commits(self, root, script="exit 1"):
        hook = root / ".git/hooks/pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\n{script}\n")
        hook.chmod(0o700)
        return hook

    def assert_untouched(self, root, head, content="# Inbox\n"):
        self.assertEqual((root / "inbox.md").read_bytes(), content.encode())
        self.assertEqual(self.command(root, "git", "rev-parse", "HEAD"), head)
        self.assertEqual(self.command(root, "git", "status", "--porcelain", "--", "inbox.md"), "")
        self.assertEqual([path.name for path in root.glob(".inbox*")], [])

    def test_failed_commit_restores_the_inbox(self):
        root = self.first
        head = self.command(root, "git", "rev-parse", "HEAD")
        self.command(root, "git", "add", "NOW.md")
        hook = self.reject_commits(root)
        for _ in range(2):
            failed = self.dump(root, "keep this")
            self.assertEqual(failed.returncode, 1)
            self.assertIn("Nothing captured. The commit failed", failed.stderr)
            self.assertIn("  keep this\n", failed.stderr)
            self.assert_untouched(root, head)
        self.assertEqual(self.command(root, "git", "diff", "--cached", "--name-only"), "NOW.md\n")

        hook.unlink()
        self.assertEqual(self.dump(root, "try later").returncode, 0)
        self.assertEqual(self.committed_thoughts("HEAD"), ["try later"])

    def test_interrupted_capture_restores_the_inbox(self):
        # Signal the whole process group while the hook holds the commit
        # open, as closing the terminal would.
        root = self.first
        head = self.command(root, "git", "rev-parse", "HEAD")
        hook = self.reject_commits(root, "touch .git/reached; sleep 30")
        capture = subprocess.Popen([TOOLKIT / "bin/quire", root, "dump", "interrupted"], cwd=self.base,
                                   env=self.env, stderr=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(capture.kill)
        deadline = time.monotonic() + 10
        while not (root / ".git/reached").exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        self.assertIn("- interrupted\n", (root / "inbox.md").read_text())
        os.killpg(capture.pid, signal.SIGTERM)
        self.assertEqual(capture.wait(10), 143)
        self.assert_untouched(root, head)
        hook.unlink()
        self.assertEqual(self.dump(root, "afterwards").returncode, 0)
        self.assertEqual(self.committed_thoughts("HEAD"), ["afterwards"])

    def test_capture_requires_a_branch_and_no_operation_in_progress(self):
        states = {
            "detached": (["checkout", "-q", "--detach"], "HEAD is detached"),
            "merge": (["merge", "-q", "side"], "A merge is in progress"),
            "rebase": (["rebase", "-q", "side"], "A rebase is in progress"),
            "cherry-pick": (["cherry-pick", "side"], "A cherry-pick is in progress"),
            "revert": (["revert", "--no-edit", "HEAD~1"], "A revert is in progress"),
        }
        for name, (operation, reason) in states.items():
            with self.subTest(name):
                # Two branches change the same file so each operation stops.
                root = self.create(name, name[:3])
                branch = self.command(root, "git", "symbolic-ref", "--short", "HEAD").strip()
                for target, text in (("side", "theirs\n"), (branch, "ours\n"), (branch, "later\n")):
                    self.command(root, "git", "checkout", "-q", "-B", target, "HEAD" if target == "side" else target)
                    (root / "NOW.md").write_text(text)
                    self.command(root, "git", "add", "NOW.md")
                    self.command(root, "git", "commit", "-qm", text.strip())
                subprocess.run(["git", *operation], cwd=root, env=self.env, capture_output=True)
                head = self.command(root, "git", "rev-parse", "HEAD")
                refused = self.dump(root, "not now")
                self.assertEqual(refused.returncode, 1)
                self.assertIn("Nothing captured. " + reason, refused.stderr)
                self.assert_untouched(root, head)

    def test_capture_refuses_a_symlinked_inbox_and_keeps_the_file_mode(self):
        root = self.first
        inbox = root / "inbox.md"
        inbox.chmod(0o640)
        self.assertEqual(self.dump(root, "kept mode").returncode, 0)
        self.assertEqual(inbox.stat().st_mode & 0o777, 0o640)

        if os.geteuid():  # root can write to a read-only file
            inbox.chmod(0o440)
            head = self.command(root, "git", "rev-parse", "HEAD")
            content = inbox.read_text()
            readonly = self.dump(root, "read-only")
            self.assertIn("Nothing captured. inbox.md is read-only", readonly.stderr)
            self.assert_untouched(root, head, content)
            self.assertEqual(inbox.stat().st_mode & 0o777, 0o440)

        root = self.second
        self.command(root, "git", "mv", "inbox.md", "real.md")
        (root / "inbox.md").symlink_to("real.md")
        self.command(root, "git", "add", "inbox.md")
        self.command(root, "git", "commit", "-qm", "Link the inbox")
        head = self.command(root, "git", "rev-parse", "HEAD")
        linked = self.dump(root, "through a link")
        self.assertEqual(linked.returncode, 1)
        self.assertIn("Nothing captured. inbox.md is a symbolic link", linked.stderr)
        self.assertTrue((root / "inbox.md").is_symlink())
        self.assert_untouched(root, head)

    def test_capture_uses_todays_heading_wherever_it_is(self):
        today = self.command(self.base, "date", "+%F").strip()
        cases = {
            "below a later date": (
                f"# Inbox\n\n## 2999-01-01\n\n- future\n\n## {today}\n\n- earlier\n\n## 2000-01-01\n\n- old\n",
                f"# Inbox\n\n## 2999-01-01\n\n- future\n\n## {today}\n\n- new\n- earlier\n\n## 2000-01-01\n\n- old\n"),
            "above an older date": (
                "# Inbox\n\n## 2000-01-01\n\n- old\n",
                f"# Inbox\n\n## {today}\n\n- new\n\n## 2000-01-01\n\n- old\n"),
            "CRLF heading": (
                f"# Inbox\r\n\r\n## {today}\r\n\r\n- earlier\r\n",
                f"# Inbox\r\n\r\n## {today}\r\n\r\n- new\r\n- earlier\r\n"),
            "CRLF without dates": (
                "# Inbox\r\n",
                f"# Inbox\r\n\r\n## {today}\r\n\r\n- new\r\n"),
        }
        root = self.first
        for name, (before, after) in cases.items():
            with self.subTest(name):
                (root / "inbox.md").write_bytes(before.encode())
                self.command(root, "git", "commit", "-qm", name, "--only", "--", "inbox.md")
                done = self.dump(root, "new")
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual((root / "inbox.md").read_bytes(), after.encode())
                self.assertEqual(self.command(root, "git", "status", "--porcelain", "--", "inbox.md"), "")

    def test_cli_and_existing_inbox_edits(self):
        cli = TOOLKIT / "bin/quire"
        (self.first / "quire.toml").unlink()
        self.assertEqual(self.command(self.base, cli, self.first, "now"), "garden\n")
        inbox = self.first / "inbox.md"
        inbox.write_text("# Inbox\n- in progress\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self.command(self.base, cli, self.first, "dump", "new thought")
        self.assertEqual(inbox.read_text(), "# Inbox\n- in progress\n")

    def dump_stdin(self, root, data, *args):
        return subprocess.run([TOOLKIT / "bin/quire", root, "dump", *args], cwd=self.base, env=self.env,
                              input=data, capture_output=True, timeout=30)

    def test_capture_reads_one_literal_line_from_standard_input(self):
        root = self.first
        hostile = "$(touch PWNED) `touch PWNED` 'single' \"double\" $HOME \\n ; touch PWNED #"
        for data in (hostile + "\n").encode(), b"  no final newline", "caf\u00e9 tab\there\n".encode():
            with self.subTest(data=data):
                done = self.dump_stdin(root, data)
                self.assertEqual(done.returncode, 0, done.stderr)
                line = data.decode().removesuffix("\n")
                self.assertEqual(self.committed_thoughts("HEAD")[0], line)
                self.assertEqual(self.command(root, "git", "status", "--porcelain", "--", "inbox.md"), "")
        self.assertEqual(list(self.base.rglob("PWNED")), [])
        self.assertEqual(self.command(root, "git", "rev-list", "--count", "HEAD"), "4\n")

        # Arguments win, and standard input is then left unread.
        self.assertEqual(self.dump_stdin(root, b"from standard input\n", "from", "arguments").returncode, 0)
        self.assertEqual(self.committed_thoughts("HEAD")[0], "from arguments")

        head = self.command(root, "git", "rev-parse", "HEAD")
        content = (root / "inbox.md").read_text()
        refused = {
            b"": "usage: dump", b"\n": "usage: dump", b" \t \n": "usage: dump",
            b"one\ntwo\n": "exactly one line", b"one\ntwo": "exactly one line",
            b"one\n\n": "exactly one line", b"\none\n": "exactly one line",
            b"one\r\n": "usage: dump", b"one\rtwo\n": "usage: dump",
            b"one\0two\n": "NUL byte", b"one\n\0": "NUL byte",
        }
        for data, reason in refused.items():
            with self.subTest(data=data):
                result = self.dump_stdin(root, data)
                self.assertEqual(result.returncode, 2)
                self.assertIn(reason, result.stderr.decode())
                self.assertIn("usage: dump", result.stderr.decode())
                self.assert_untouched(root, head, content)
        for args in [""], [" ", "\t"], ["one\ntwo"], ["one\r"]:
            with self.subTest(args=args):
                result = self.dump_stdin(root, b"a valid line\n", *args)
                self.assertEqual(result.returncode, 2)
                self.assert_untouched(root, head, content)

        # The longest line passes with or without its newline. Longer input is
        # refused without being read to its end.
        longest = b"x" * 16384
        for data in longest, longest + b"\n":
            self.assertEqual(self.dump_stdin(root, data).returncode, 0)
            self.assertEqual(self.committed_thoughts("HEAD")[0], longest.decode())
        head = self.command(root, "git", "rev-parse", "HEAD")
        content = (root / "inbox.md").read_text()
        for data in longest + b"x", longest + b"x\n", longest + b"\n\n", b"x" * 3_000_000:
            with self.subTest(length=len(data)):
                result = self.dump_stdin(root, data)
                self.assertEqual(result.returncode, 2)
                self.assertIn("longer than 16384 characters", result.stderr.decode())
                self.assert_untouched(root, head, content)

        closed = subprocess.run(["bash", "--norc", "-c", '"$1/bin/quire" "$2" dump <&-', "test",
                                 TOOLKIT, root], cwd=self.base, env=self.env, text=True,
                                capture_output=True, timeout=30)
        self.assertEqual(closed.returncode, 2)
        self.assertEqual(closed.stderr.splitlines()[0], "Nothing captured. Standard input is closed.")
        self.assertEqual(len(closed.stderr.splitlines()), 3, closed.stderr)
        self.assert_untouched(root, head, content)

        token = "ghp_" + secrets.token_hex(18)
        blocked = self.dump_stdin(root, f"note {token}\n".encode())
        self.assertEqual(blocked.returncode, 1)
        self.assertIn(b"Blocked capture", blocked.stderr)
        self.assertNotIn(token.encode(), blocked.stdout + blocked.stderr)
        self.assert_untouched(root, head, content)

    def test_capture_without_arguments_on_a_terminal_prints_usage(self):
        import pty
        parent, child = pty.openpty()
        self.addCleanup(os.close, parent)
        try:
            result = subprocess.run([TOOLKIT / "bin/quire", self.first, "dump"], cwd=self.base,
                                    env=self.env, stdin=child, capture_output=True, text=True,
                                    timeout=30)
        finally:
            os.close(child)
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.startswith("usage: dump <one line of text>\n"), result.stderr)
        self.assertEqual((self.first / "inbox.md").read_text(), "# Inbox\n")

    def test_the_documented_capture_command_keeps_the_shell_out_of_the_thought(self):
        # Agents run the command in JOURNAL.md as written, with the thought in the middle.
        block = re.search(r"```bash\n(.*?dump.*?)\n *```", (TOOLKIT / "JOURNAL.md").read_text(), re.S)
        lines = [line.removeprefix("  ") for line in block.group(1).splitlines()]
        self.assertEqual(len(lines), 3, lines)
        self.assertTrue(lines[0].startswith("~/src/quire/bin/quire . dump <<'"), lines[0])
        lines[0] = lines[0].replace("~/src/quire/bin/quire", '"$1/bin/quire"')
        thoughts = ["$(touch PWNED) `touch PWNED` $HOME ${PATH} 'it''s' \"q\" \\ \\$ ; touch PWNED &",
                    "plain words"]
        for thought in thoughts:
            script = "\n".join([lines[0], thought, lines[2]]) + "\n"
            self.command(self.first, "bash", "--norc", "-c", script, "test", TOOLKIT)
            self.assertEqual(self.committed_thoughts("HEAD")[0], thought)
        self.assertEqual(list(self.base.rglob("PWNED")), [])

    def test_capture_scans_the_full_line_before_writing_without_hooks(self):
        token = "ghp_" + secrets.token_hex(18)
        with self.assertRaises(subprocess.CalledProcessError) as blocked:
            self.command(self.base, TOOLKIT / "bin/quire", self.first, "dump", "note " * 15 + token)
        self.assertIn("Blocked capture", blocked.exception.stderr)
        self.assertNotIn(token, blocked.exception.stdout + blocked.exception.stderr)
        self.assertEqual((self.first / "inbox.md").read_text(), "# Inbox\n")
        self.assertEqual(self.command(self.first, "git", "rev-list", "--count", "HEAD"), "1\n")

    def test_journal_hooks_scan_the_proposed_index_and_message(self):
        root = self.second
        token = "ghp_" + secrets.token_hex(18)
        self.shell('quire_add "my trips" --as travel; cd /; travel protect; travel protect')
        note = root / "NOW.md"
        note.write_text(token + "\n")
        self.command(root, "git", "add", "NOW.md")
        note.write_text("clean working copy\n")
        with self.assertRaises(subprocess.CalledProcessError) as staged:
            self.command(root, "git", "commit", "-qm", "Add a note")
        self.assertIn("Blocked staged changes", staged.exception.stderr)
        self.assertNotIn(token, staged.exception.stdout + staged.exception.stderr)

        # An inbox-only commit excludes the unrelated staged file.
        self.command(self.base, TOOLKIT / "bin/quire", root, "dump", "Rotate the API key")
        self.assertEqual(self.command(root, "git", "show", ":NOW.md"), token + "\n")
        self.command(root, "git", "add", "NOW.md")
        with self.assertRaises(subprocess.CalledProcessError) as message:
            self.command(root, "git", "commit", "-qm", "Add a note", "-m", token)
        self.assertIn("Blocked commit message", message.exception.stderr)
        self.assertNotIn(token, message.exception.stdout + message.exception.stderr)
        self.assertEqual(self.command(root, "git", "log", "--format=%s"),
                         "Inbox: Rotate the API key\nSeed inbox\n")
        self.command(root, "git", "commit", "-qm", "Add a note")

    def protect(self, root):
        self.command(self.base, TOOLKIT / "bin/quire", root, "protect")

    def stage(self, root, path, content="clean\n"):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode() if isinstance(content, str) else content)
        self.command(root, "git", "add", "--", path)

    def assert_blocked(self, source, token, root, *args):
        with self.assertRaises(subprocess.CalledProcessError) as blocked:
            self.command(root, *args)
        self.assertIn("Blocked " + source, blocked.exception.stderr)
        self.assertNotIn(token, blocked.exception.stdout + blocked.exception.stderr)

    def assert_commit_blocked(self, root, token):
        before = self.command(root, "git", "rev-list", "--all")
        self.assert_blocked("staged changes", token, root, "git", "commit", "-qm", "Add a note")
        self.assertEqual(self.command(root, "git", "rev-list", "--all"), before)

    def test_journal_files_cannot_switch_the_checks_off(self):
        root = self.first
        token = "ghp_" + secrets.token_hex(18)
        dump = (TOOLKIT / "bin/quire", root, "dump")
        self.protect(root)
        # Gitleaks reads both names from the directory it runs in.
        (root / ".gitleaksignore").write_text(":github-pat:1\nNOW.md:github-pat:1\n")
        (root / ".gitleaks.toml").write_text('title = "no rules"\n')
        self.assert_blocked("capture", token, self.base, *dump, token)
        self.assert_blocked("capture", token, self.base, *dump, token + " gitleaks:allow")
        self.assertEqual((root / "inbox.md").read_text(), "# Inbox\n")
        self.stage(root, "NOW.md", token + " # gitleaks:allow\n")
        self.assert_commit_blocked(root, token)
        self.command(root, "git", "reset", "-q")
        self.assert_blocked("commit message", token, root,
                            "git", "commit", "--allow-empty", "-qm", token)
        self.assertEqual(self.command(root, "git", "log", "--format=%s"), "Seed inbox\n")

    def test_binary_file_signatures_do_not_skip_the_checks(self):
        root = self.first
        token = "ghp_" + secrets.token_hex(18)
        self.protect(root)
        # Gitleaks skips input that starts like an executable, a PDF or an archive.
        for start in "MZ ", "%PDF-1.7 ", "PK\x03\x04 ", "a" * 257 + "ustar ":
            with self.subTest(start=start):
                self.assert_blocked("capture", token, self.base,
                                    TOOLKIT / "bin/quire", root, "dump", start + token)
                self.assert_blocked("commit message", token, root,
                                    "git", "commit", "--allow-empty", "-qm", start + token)
                self.stage(root, "NOW.md", start + token + "\n")
                self.assert_commit_blocked(root, token)
                self.command(root, "git", "reset", "-q")
        self.assertEqual((root / "inbox.md").read_text(), "# Inbox\n")

    def test_staged_scan_ignores_git_diff_settings_and_attributes(self):
        root = self.first
        token = "ghp_" + secrets.token_hex(18)
        self.protect(root)
        for setting in "color.ui", "color.diff":
            with self.subTest(setting=setting):
                self.command(root, "git", "config", setting, "always")
                self.stage(root, "NOW.md", token + "\n")
                self.assert_commit_blocked(root, token)
                self.command(root, "git", "reset", "-q")
                self.command(root, "git", "config", "--unset", setting)

        self.stage(root, ".gitattributes", "*.dat -diff\n")
        self.command(root, "git", "commit", "-qm", "Mark data files")
        self.stage(root, "export.dat", token + "\n")
        self.assert_commit_blocked(root, token)
        self.command(root, "git", "reset", "-q")

        # The attribute and the file it hides arrive in one commit.
        self.stage(root, ".gitattributes", "*.dat -diff\nNOW.md binary\n")
        self.stage(root, "NOW.md", token + "\n")
        self.assert_commit_blocked(root, token)

    def test_staged_scan_reads_binary_content_and_every_path(self):
        root = self.first
        token = "ghp_" + secrets.token_hex(18)
        self.protect(root)
        self.stage(root, "NOW.md", b"\0\0" + token.encode() + b"\0\n")
        self.assert_commit_blocked(root, token)
        self.command(root, "git", "reset", "-q")

        # Gitleaks' bundled rules allow these paths when it scans files.
        for path in ("node_modules/pkg/index.js", "go.sum", "package-lock.json",
                     "projects/one/plan.png", "sketch.svg", "paper.pdf"):
            with self.subTest(path=path):
                self.stage(root, path, token + "\n")
                self.assert_commit_blocked(root, token)
                self.command(root, "git", "reset", "-q")

        for path in token + ".md", f"projects/{token}/TODO.md":
            with self.subTest(path="name"):
                self.stage(root, path)
                self.assert_commit_blocked(root, token)
                self.command(root, "git", "reset", "-q")

    def test_staged_scan_covers_the_first_commit_symlinks_and_large_sets(self):
        token = "ghp_" + secrets.token_hex(18)
        root = self.base / "fresh"
        (root / "projects").mkdir(parents=True)
        (root / "inbox.md").write_text("# Inbox\n")
        self.command(root, "git", "init", "-q")
        self.protect(root)
        self.stage(root, "inbox.md", "# Inbox\n- " + token + "\n")
        self.assert_blocked("staged changes", token, root, "git", "commit", "-qm", "Seed inbox")
        self.stage(root, "inbox.md", "# Inbox\n")
        self.command(root, "git", "commit", "-qm", "Seed inbox")

        (root / "link").symlink_to("notes/" + token)
        (root / "NOW.md").symlink_to("inbox.md")
        self.command(root, "git", "add", "NOW.md")
        self.command(root, "git", "commit", "-qm", "Link the current note")
        self.command(root, "git", "add", "link")
        self.assert_commit_blocked(root, token)
        self.command(root, "git", "reset", "-q")

        # One blank-line-free file longer than a scanner read, among many small ones.
        for number in range(600):
            (root / f"projects/note {number}.md").write_text(f"- [ ] Task {number}\n")
        long = "".join(f"line {number} of a long export\n" for number in range(12000))
        (root / "projects/export.csv").write_text(long + token + "\n" + long)
        self.command(root, "git", "add", "projects")
        self.assert_commit_blocked(root, token)
        (root / "projects/export.csv").write_text(long + long)
        self.command(root, "git", "add", "projects")
        self.command(root, "git", "commit", "-qm", "Add many notes")
        self.assertEqual(self.command(root, "git", "status", "--porcelain", "--", "projects"), "")

    def reported(self):
        """Put a scanner on PATH that also writes each run's findings, unredacted, to a file."""
        real = shutil.which("gitleaks", path=self.env["PATH"])
        report = self.base / "findings"
        scanner = self.base / "gitleaks"
        scanner.write_text(f"""#!/bin/sh
for arg do
    shift
    [ "$arg" = --redact ] || set -- "$@" "$arg"
done
exec '{real}' "$@" --report-format json --report-path '{report}'."$QUIRE_SCAN_PASS"
""")
        scanner.chmod(0o700)
        self.env["PATH"] = f"{self.base}:{self.env['PATH']}"


        def found(*runs):
            return {finding["Secret"] for run in runs or ("whole", "parts")
                    for finding in json.loads(Path(f"{report}.{run}").read_text())}
        return found

    def scan_bytes(self, source, content):
        return subprocess.run([TOOLKIT / "bin/scan", source], cwd=self.base, env=self.env,
                              input=content, capture_output=True)

    def test_scan_passes_the_input_whole_and_in_overlapping_parts(self):
        scanner = self.base / "gitleaks"
        scanner.write_text(f"#!/bin/sh\nexec cat > '{self.base}'/stream.\"$QUIRE_SCAN_PASS\"\n")
        scanner.chmod(0o700)
        self.env["PATH"] = f"{self.base}:{self.env['PATH']}"
        lead = b"\n" * 131072
        blank = re.compile(rb"\n[ \t\r]*\n")
        # Every byte value in short lines, notes in paragraphs, and one long line.
        noise = secrets.token_bytes(300000)
        notes = "".join(f"- [ ] Task {secrets.token_hex(8)} in a note\n" + "\n" * (number % 7 == 0)
                        for number in range(6000)).encode()
        line = secrets.token_bytes(200000).replace(b"\n", b" ") + b"\n"
        for name, content in ("noise", noise), ("notes", notes), ("line", line), ("short", b"a thought\n"):
            with self.subTest(content=name):
                self.assertEqual(self.scan_bytes("message", content).returncode, 0)
                # The first run reads what a single run would have read.
                self.assertEqual((self.base / "stream.whole").read_bytes(), lead + content)
                stream = (self.base / "stream.parts").read_bytes()
                self.assertTrue(stream.startswith(lead) and stream.endswith(b"\n\n"))
                # Gitleaks cuts a piece that goes 25,000 bytes without a blank line.
                ends = [match.end() for match in blank.finditer(stream, len(lead) - 2)]
                self.assertLessEqual(max(b - a for a, b in zip(ends, ends[1:])), 25000)
                hidden = re.sub(rb"\n(?=[ \t\r]*\n)", b"\n\f", content)
                parts, at = [], len(lead)
                while at < len(stream):
                    end = stream.index(b"\n\n", at)
                    end += stream[end:end + 3] == b"\n\n\n"
                    parts.append(stream[at:end])
                    at = end + 2
                # Each part repeats the last 8,000 bytes before it, and they cover the input.
                self.assertTrue(hidden.startswith(parts[0]))
                start, end = 0, len(parts[0])
                for part in parts[1:]:
                    self.assertIsNone(blank.search(part))
                    start = hidden.rfind(part, start + 1, end - 8000 + len(part))
                    self.assertGreater(start, 0)
                    if name != "line":
                        self.assertEqual(hidden[start - 1:start] + hidden[end - 1:end], b"\n\n")
                    end = start + len(part)
                self.assertEqual(end, len(hidden))
                self.assertEqual(len(parts) > 1, name != "short")

    def test_scan_blocks_what_only_the_whole_input_shows(self):
        root = self.first
        self.protect(root)
        found = self.reported()
        # A key block longer than neighbouring parts share, between paragraphs.
        rule = "-" * 5
        note = "Some ordinary words in a note line that is fairly short.\n" * 6 + "\n"
        bodies = [[secrets.token_hex(32) for _ in range(size)] for size in (150, 200, 250, 300) * 3]
        for number, body in enumerate(bodies):
            self.stage(root, f"projects/keys {number}.md", note * (40 + 37 * number)
                       + f"{rule}BEGIN PGP PRIVATE {'KEY'} BLOCK{rule}\n" + "\n".join(body)
                       + f"\n{rule}END PGP PRIVATE {'KEY'} BLOCK{rule}\n\n" + note * 100)
        self.assert_commit_blocked(root, bodies[0][0])
        findings = found()
        for body in bodies:
            self.assertTrue(any(body[0] in finding and body[-1] in finding for finding in findings))
        self.command(root, "git", "reset", "-q")

        # Blank lines between a label and its value, which the parts fill with form feeds.
        # Digits between rare letters, so no word the rule allows can appear in the value.
        value = "".join(secrets.choice("0123456789") + secrets.choice("qxzjvwkQXZJVWK") for _ in range(20))
        for text in "api_secret_key =\n\n\n\n" + value, "api_secret_key\n\n\n= " + value:
            with self.subTest(text=text[:20]):
                self.stage(root, "NOW.md", text + "\n")
                self.assert_commit_blocked(root, value)
                self.assertIn(value, found("whole"))
                self.command(root, "git", "reset", "-q")
                self.assert_blocked("commit message", value, root,
                                    "git", "commit", "--allow-empty", "-qm", "Note\n\n" + text)

    def test_scan_finds_every_token_in_long_runs_without_blank_lines(self):
        root = self.first
        self.protect(root)
        found = self.reported()
        # Tokens fill each run, so a scanner piece that ends anywhere inside
        # it ends inside a token. Unshaped, each run spans several pieces.
        tokens = ["ghp_" + secrets.token_hex(18) for _ in range(7500)]
        lines, long, message = tokens[:2500], tokens[2500:5000], tokens[5000:]

        self.stage(root, "export.csv", "".join(token + "\n" for token in lines))
        self.stage(root, "minified.js", " ".join(long) + "\n")
        self.stage(root, "packed.bin", b"\0".join(token.encode() for token in long) + b"\xff")
        self.assert_commit_blocked(root, tokens[0])
        self.assertEqual(found("parts"), set(lines + long))
        self.command(root, "git", "reset", "-q")

        (self.base / "message").write_text("".join(token + "\n" for token in message))
        self.assert_blocked("commit message", message[0], root,
                            "git", "commit", "--allow-empty", "-qF", self.base / "message")
        self.assertEqual(found("parts"), set(message))

        self.assert_blocked("capture", long[0], self.base,
                            TOOLKIT / "bin/quire", root, "dump", " ".join(long))
        self.assertEqual(found("parts"), set(long))
        self.assertEqual((root / "inbox.md").read_text(), "# Inbox\n")

    def test_scan_finds_keys_that_contain_blank_lines(self):
        root = self.first
        self.protect(root)
        found = self.reported()
        # A scanner piece may end at a blank line, such as the one after the
        # headers of an encrypted key. Unshaped, most pieces would end at one.
        rule = "-" * 5
        bodies = [[secrets.token_hex(32) for _ in range(24)] for _ in range(80)]
        self.stage(root, "keys.md", "".join(
            f"{rule}BEGIN RSA PRIVATE {'KEY'}{rule}\nProc-Type: 4,ENCRYPTED\n\n"
            + "\n".join(body) + f"\n{rule}END RSA PRIVATE {'KEY'}{rule}\nNotes on this key\n"
            for body in bodies))
        self.assert_commit_blocked(root, bodies[0][0])
        findings = found("parts")
        for body in bodies:
            self.assertTrue(any(body[0] in finding and body[-1] in finding for finding in findings))

    def key_block(self, size, kind="RSA PRIVATE"):
        """Return the opening line of a synthetic key block of about size bytes, and the block."""
        # Assembled here so that no tracked file holds the text of a key.
        rule = "-" * 5
        opening = f"{rule}BEGIN {kind} {'KEY'}{rule}"
        lines = [opening] + [secrets.token_urlsafe(48) for _ in range(max(size // 65, 2))]
        return opening, "\n".join(lines) + f"\n{rule}END {kind} {'KEY'}{rule}\n"

    def test_scan_blocks_a_long_key_block_by_its_opening_line(self):
        root = self.first
        self.protect(root)
        found = self.reported()
        # Neither run holds such a block in one piece, so the bundled rule,
        # which needs both ends of it, reports nothing. No blank line anywhere.
        note = "Some ordinary words in a note line that is fairly short.\n"
        for before, size in (60000, 60000), (90000, 20000):
            with self.subTest(before=before, size=size):
                opening, block = self.key_block(size)
                content = note * (before // len(note)) + block + note * 500
                self.stage(root, "export.md", content)
                self.assert_commit_blocked(root, opening)
                self.assertIn(opening, found("parts"))
                self.assertIn(opening, found("whole"))
                self.command(root, "git", "reset", "-q")
                blocked = self.scan_bytes("message", content.encode())
                self.assertEqual(blocked.returncode, 1)
                self.assertEqual(blocked.stdout, b"")
                self.assertTrue(blocked.stderr.startswith(b"Blocked commit message."), blocked.stderr)

    def test_scan_blocks_every_form_of_key_opening_line(self):
        rule = "-" * 5
        for kind in ("RSA PRIVATE", "EC PRIVATE", "DSA PRIVATE", "OPENSSH PRIVATE", "ENCRYPTED PRIVATE",
                     "PRIVATE", "PGP PRIVATE KEY BLOCK"):
            with self.subTest(kind=kind):
                opening = f"{rule}BEGIN {kind.removesuffix(' KEY BLOCK')} {'KEY'}"
                opening += " BLOCK" * kind.endswith("BLOCK") + rule
                # Alone, in a sentence, and in the one-line form of a JSON key file.
                # The bundled rule ignores case, so lower and mixed case block as well.
                for text in (opening, f"The file starts with `{opening}` and", f'"key": "{opening}\\nMIIE',
                             opening.lower(), opening.title()):
                    blocked = self.scan_bytes("capture", text.encode() + b"\n")
                    self.assertEqual(blocked.returncode, 1)
                    self.assertEqual(blocked.stdout, b"")
                    self.assertTrue(blocked.stderr.startswith(b"Blocked capture."), blocked.stderr)
        # Public material and plain words pass.
        for text in (f"{rule}BEGIN PUBLIC {'KEY'}{rule}", f"{rule}BEGIN CERTIFICATE{rule}",
                     f"{rule}BEGIN PGP PUBLIC {'KEY'} BLOCK{rule}", f"{rule}END RSA PRIVATE {'KEY'}{rule}",
                     "It should begin RSA PRIVATE " + "KEY and then the body"):
            with self.subTest(text=text):
                self.assertEqual(self.scan_bytes("capture", text.encode() + b"\n").returncode, 0)

    def test_scan_still_reports_a_short_key_whole(self):
        root = self.first
        self.protect(root)
        found = self.reported()
        opening, block = self.key_block(1600, "OPENSSH PRIVATE")
        body = block.splitlines()[1:-1]
        self.stage(root, "NOW.md", "A note.\n\n" + block + "\nMore of the note.\n")
        self.assert_commit_blocked(root, body[0])
        for run in "whole", "parts":
            findings = found(run)
            self.assertIn(opening, findings)
            self.assertTrue(any(body[0] in finding and body[-1] in finding for finding in findings))

    def test_staged_scan_checks_what_a_commit_adds_or_changes(self):
        root = self.first
        token = "ghp_" + secrets.token_hex(18)
        # History from before the checks were enabled.
        self.stage(root, "old.md", "- " + token + "\n")
        self.stage(root, token + ".txt")
        self.stage(root, "NOW.md", "garden\n")
        self.command(root, "git", "commit", "-qm", "Add old notes")
        self.protect(root)

        self.command(root, "git", "mv", "NOW.md", "projects/one/NOW.md")
        self.command(root, "git", "commit", "-qm", "Move the current note")
        self.stage(root, "projects/one/NOW.md", "garden\n- [ ] Rotate the API key\n")
        self.command(root, "git", "commit", "-qm", "Plan a rotation")

        # A changed or renamed file is read whole, so an old match still blocks.
        self.stage(root, "old.md", "- " + token + "\n- another line\n")
        self.assert_commit_blocked(root, token)
        self.command(root, "git", "reset", "-q", "--hard")
        self.command(root, "git", "mv", "old.md", "older.md")
        self.assert_commit_blocked(root, token)
        self.command(root, "git", "reset", "-q", "--hard")

        self.command(root, "git", "rm", "-q", "old.md", token + ".txt")
        self.command(root, "git", "commit", "-qm", "Remove old notes")
        self.assertEqual(self.command(root, "git", "status", "--porcelain", "-uno"), "")

    def test_staged_scan_keeps_neighbouring_files_apart(self):
        root = self.first
        self.protect(root)
        # Read together, a label and the name or file after it would look like a credential.
        self.stage(root, "API key:")
        self.stage(root, "f" + secrets.token_hex(20))
        self.stage(root, "x.md", "api token:\n")
        self.stage(root, "y.md", secrets.token_hex(20) + "\n")
        self.command(root, "git", "commit", "-qm", "Add labels and digests")
        self.assertEqual(self.command(root, "git", "status", "--porcelain", "-uno"), "")

    def test_protect_and_dump_ignore_another_repository_in_the_environment(self):
        self.shell("""
            quire_add "my trips" --as travel
            export GIT_DIR="$PWD/garden/.git"
            travel protect
            export GIT_INDEX_FILE="$GIT_DIR/index"
            travel dump trip
        """)
        self.assertEqual(self.command(self.first, "git", "rev-parse", "--git-path", "hooks"), ".git/hooks\n")
        self.assertEqual(self.command(self.first, "git", "log", "--format=%s"), "Seed inbox\n")
        self.assertEqual(self.command(self.second, "git", "config", "--get", "quire.journalHooks").strip(),
                         str(TOOLKIT / "journal-hooks"))
        self.assertTrue((self.second / ".git/hooks/pre-commit").is_file())
        self.assertFalse((self.first / ".git/hooks/pre-commit").exists())
        self.assertNotIn("quire.journalhooks", self.command(self.first, "git", "config", "--list"))
        self.assertEqual(self.command(self.second, "git", "log", "--format=%s"), "Inbox: trip\nSeed inbox\n")

    def test_protect_preserves_existing_hooks_and_refuses_parent_repositories(self):
        root = self.first
        hook = root / ".git/hooks/pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o700)
        with self.assertRaises(subprocess.CalledProcessError) as conflict:
            self.shell("quire_add garden; garden protect")
        self.assertIn("existing Git hooks", conflict.exception.stderr)
        self.assertEqual(hook.read_text(), "#!/bin/sh\nexit 1\n")
        self.assertEqual(self.command(root, "git", "rev-parse", "--git-path", "hooks"), ".git/hooks\n")
        self.command(root, "git", "config", "core.hooksPath", "custom")
        with self.assertRaises(subprocess.CalledProcessError):
            self.shell("quire_add garden; garden protect")
        nested = root / "nested"
        (nested / "projects").mkdir(parents=True)
        (nested / "inbox.md").touch()
        with self.assertRaises(subprocess.CalledProcessError) as parent:
            self.shell("quire_add garden/nested; nested protect")
        self.assertIn("journal root", parent.exception.stderr)
        self.assertEqual(self.command(root, "git", "config", "core.hooksPath"), "custom\n")

        # A hooks path set outside the journal would bypass hooks installed in it.
        root = self.second
        settings = self.base / "gitconfig"
        settings.write_text(f"[core]\n\thooksPath = {TOOLKIT / 'journal-hooks'}\n")
        self.env["GIT_CONFIG_GLOBAL"] = str(settings)
        with self.assertRaises(subprocess.CalledProcessError) as outside:
            self.protect(root)
        self.assertIn("configured Git hooks path", outside.exception.stderr)
        self.assertFalse((root / ".git/hooks/pre-commit").exists())
        self.env["GIT_CONFIG_GLOBAL"] = os.devnull

        # A hook file without the execute bit is still someone's file.
        other = root / ".git/hooks/commit-msg"
        other.parent.mkdir(exist_ok=True)
        other.write_text("# Quire journal hook, or so it says\n")
        with self.assertRaises(subprocess.CalledProcessError) as conflict:
            self.protect(root)
        self.assertIn("existing Git hooks", conflict.exception.stderr)
        self.assertFalse((root / ".git/hooks/pre-commit").exists())
        other.unlink()

        # So is a link, even to a copy of the hook protect installs.
        other.symlink_to(TOOLKIT / "bin/journal-hook")
        with self.assertRaises(subprocess.CalledProcessError) as conflict:
            self.protect(root)
        self.assertIn("existing Git hooks", conflict.exception.stderr)
        self.assertTrue(other.is_symlink())
        self.assertFalse((root / ".git/hooks/pre-commit").exists())
        other.unlink()

        # A value in a file that .git/config includes cannot be replaced.
        (root / ".git/extra").write_text(f"[core]\n\thooksPath = {self.base}/gone/journal-hooks\n")
        self.command(root, "git", "config", "include.path", "extra")
        included = self.run_quire(TOOLKIT, root, "protect")
        self.assertEqual(included.returncode, 1)
        self.assertIn("configured Git hooks path. It is set in .git/extra, which", included.stderr)
        self.assertFalse((root / ".git/hooks/pre-commit").exists())
        self.assertNotIn("quire.journalhooks", self.command(root, "git", "config", "--list"))
        self.command(root, "git", "config", "--unset", "include.path")

        # A Git that cannot report where a value comes from is not read as "unset".
        real = shutil.which("git", path=self.env["PATH"])
        wrapper = self.base / "old git"
        wrapper.mkdir()
        (wrapper / "git").write_text(f"""#!/bin/sh
for argument; do
    if [ "$argument" = --show-scope ]; then echo "error: unknown option" >&2; exit 129; fi
done
exec '{real}' "$@"
""")
        (wrapper / "git").chmod(0o700)
        (root / "custom hooks").mkdir()
        self.command(root, "git", "config", "core.hooksPath", "custom hooks")
        path = self.env["PATH"]
        self.env["PATH"] = f"{wrapper}{os.pathsep}{path}"
        old = self.run_quire(TOOLKIT, root, "protect")
        self.env["PATH"] = path
        self.assertEqual((old.returncode, old.stdout), (1, ""))
        self.assertIn("protect needs Git 2.26 or later", old.stderr)
        self.assertEqual(self.command(root, "git", "config", "core.hooksPath"), "custom hooks\n")
        self.assertFalse((root / ".git/hooks/pre-commit").exists())
        self.command(root, "git", "config", "--unset", "core.hooksPath")

        # Hooks for other events keep running beside the checks.
        later = root / ".git/hooks/post-commit"
        later.write_text("#!/bin/sh\ntouch .git/ran\n")
        later.chmod(0o700)
        self.protect(root)
        self.stage(root, "NOW.md")
        self.command(root, "git", "commit", "-qm", "Add a note")
        self.assertTrue((root / ".git/ran").exists())

    def toolkit_copy(self, name):
        copy = self.base / name
        for part in "bin", "journal-hooks":
            shutil.copytree(TOOLKIT / part, copy / part)
        return copy

    def run_quire(self, toolkit, root, *args):
        return subprocess.run([toolkit / "bin/quire", root, *args], cwd=self.base, env=self.env,
                              text=True, capture_output=True, stdin=subprocess.DEVNULL)

    def test_commits_are_blocked_when_the_toolkit_moves_until_protect_runs_again(self):
        root = self.first
        token = "ghp_" + secrets.token_hex(18)
        toolkit = self.toolkit_copy("quire one")
        self.assertIn("Enabled secret checks", self.run_quire(toolkit, root, "protect").stdout)
        self.assertEqual(self.run_quire(toolkit, root, "now").stderr, "")
        self.stage(root, "note.md", token + "\n")
        self.assert_commit_blocked(root, token)

        moved = toolkit.rename(self.base / "quire two")
        head = self.command(root, "git", "rev-list", "--all")
        for args in ["-qm", "Add a note"], ["--allow-empty", "--only", "-qm", "Empty"]:
            failed = subprocess.run(["git", "commit", *args], cwd=root, env=self.env, text=True,
                                    capture_output=True)
            self.assertEqual(failed.returncode, 1)
            self.assertIn("Blocked commit. Cannot run the Quire secret checks from "
                          f"{toolkit}/journal-hooks", failed.stderr)
            self.assertIn("protect", failed.stderr)
        self.assertEqual(self.command(root, "git", "rev-list", "--all"), head)

        # Every toolkit's dispatcher reports it and still runs the command.
        for dispatcher in moved, TOOLKIT:
            shown = self.run_quire(dispatcher, root, "now")
            self.assertEqual((shown.returncode, shown.stdout), (0, "garden\n"))
            self.assertIn(f"The Quire hooks are not at {toolkit}/journal-hooks", shown.stderr)
            self.assertIn('Run "garden protect"', shown.stderr)
        capture = self.run_quire(moved, root, "dump", "while broken")
        self.assertEqual(capture.returncode, 1)
        self.assertIn("Nothing captured. The commit failed", capture.stderr)
        self.assertEqual(self.command(root, "git", "rev-list", "--all"), head)

        repaired = self.run_quire(moved, root, "protect")
        self.assertEqual((repaired.returncode, repaired.stderr), (0, ""))
        self.assertIn("Enabled secret checks", repaired.stdout)
        self.assertEqual(self.run_quire(moved, root, "now").stderr, "")
        self.assert_commit_blocked(root, token)
        self.stage(root, "note.md")
        self.command(root, "git", "commit", "-qm", "Add a note")

        # An older checkout without the hooks blocks commits as a missing one does.
        shutil.rmtree(moved / "journal-hooks")
        self.stage(root, "note.md", "changed\n")
        with self.assertRaises(subprocess.CalledProcessError) as failed:
            self.command(root, "git", "commit", "-qm", "Change a note")
        self.assertIn("Blocked commit.", failed.exception.stderr)

        # Without the recorded checkout the installed hook still blocks.
        self.command(root, "git", "config", "--unset", "quire.journalHooks")
        with self.assertRaises(subprocess.CalledProcessError) as failed:
            self.command(root, "git", "commit", "-qm", "Change a note")
        self.assertIn("Blocked commit.", failed.exception.stderr)

    def test_a_hooks_path_set_later_outside_the_journal_keeps_the_checks(self):
        root = self.first
        token = "ghp_" + secrets.token_hex(18)
        self.protect(root)
        hooks = (root / ".git/hooks").resolve()
        self.assertEqual(self.command(root, "git", "config", "--get-all", "core.hooksPath"), f"{hooks}\n")
        (self.base / "shared hooks").mkdir()
        settings = self.base / "gitconfig"
        settings.write_text(f'[core]\n\thooksPath = "{self.base}/shared hooks"\n'
                            f'[quire]\n\tjournalHooks = "{TOOLKIT}/journal-hooks"\n')
        self.env["GIT_CONFIG_GLOBAL"] = str(settings)
        self.stage(root, "note.md", token + "\n")
        self.assert_commit_blocked(root, token)
        self.assertEqual(self.run_quire(TOOLKIT, root, "now").stderr, "")
        again = self.run_quire(TOOLKIT, root, "protect")
        self.assertEqual((again.returncode, again.stdout), (0, "Quire journal hooks are already enabled.\n"))

        # Only the journal's own record of the toolkit counts.
        self.command(root, "git", "config", "--local", "--unset", "quire.journalHooks")
        self.assertEqual(self.command(root, "git", "config", "quire.journalHooks").strip(),
                         f"{TOOLKIT}/journal-hooks")
        with self.assertRaises(subprocess.CalledProcessError) as failed:
            self.command(root, "git", "commit", "-qm", "Add a note")
        self.assertIn("Blocked commit. Cannot run the Quire secret checks", failed.exception.stderr)
        self.protect(root)
        self.env["GIT_CONFIG_GLOBAL"] = os.devnull

        # A working tree's own setting outranks the journal's. Report it and refuse.
        self.command(root, "git", "config", "extensions.worktreeConfig", "true")
        self.command(root, "git", "config", "--worktree", "core.hooksPath", str(self.base / "shared hooks"))
        self.assert_unprotected(root, "the Quire hooks in this journal do not run", f"{self.base}/shared hooks")
        refused = self.run_quire(TOOLKIT, root, "protect")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("worktree configuration", refused.stderr)
        self.command(root, "git", "config", "--worktree", "--unset", "core.hooksPath")
        self.assertEqual(self.run_quire(TOOLKIT, root, "now").stderr, "")
        self.assert_commit_blocked(root, token)

        # So does a file that .git/config comes to include after its own value.
        (root / ".git/extra").write_text(f'[core]\n\thooksPath = "{self.base}/shared hooks"\n')
        self.command(root, "git", "config", "include.path", "extra")
        self.assert_unprotected(root, "the Quire hooks in this journal do not run", f"{self.base}/shared hooks")
        refused = self.run_quire(TOOLKIT, root, "protect")
        self.assertEqual(refused.returncode, 1)
        self.assertIn(".git/extra, which", refused.stderr)

    def assert_unprotected(self, root, *warnings):
        """A Quire command reports the journal and a capture refuses to commit into it."""
        shown = self.run_quire(TOOLKIT, root, "todo")
        self.assertEqual(shown.returncode, 0)
        self.assertIn("- [ ] Visit ", shown.stdout)
        for warning in (*warnings, f'Run "{root.name} protect"'):
            self.assertIn(warning, shown.stderr)
        head = self.command(root, "git", "rev-parse", "HEAD")
        content = self.command(root, "git", "show", "HEAD:inbox.md")
        refused = self.run_quire(TOOLKIT, root, "dump", "not unchecked")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("Nothing captured. The secret checks set up for this journal would not run",
                      refused.stderr)
        self.assert_untouched(root, head, content)

    def test_commits_are_checked_wherever_git_takes_the_working_tree_to_be(self):
        root = self.first
        token = "ghp_" + secrets.token_hex(18)
        self.protect(root)
        self.stage(root, "note.md", token + "\n")
        before = self.command(root, "git", "rev-list", "--all")
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        git = root / ".git"
        forms = {
            "GIT_DIR alone": (elsewhere, {"GIT_DIR": str(git)}, []),
            "another work tree": (elsewhere, {}, [f"--git-dir={git}", f"--work-tree={elsewhere}"]),
            "inside .git": (git, {"GIT_DIR": "."}, []),
            "both variables": (elsewhere, {"GIT_DIR": str(git), "GIT_WORK_TREE": str(root)}, []),
            "a subdirectory": (root / "projects/one", {}, []),
        }
        for name, (directory, variables, options) in forms.items():
            with self.subTest(name):
                result = subprocess.run(["git", *options, "commit", "-qm", "Add a note"], cwd=directory,
                                        env=dict(self.env, **variables), text=True, capture_output=True)
                self.assertEqual(result.returncode, 1)
                self.assertIn("Blocked staged changes", result.stderr)
                self.assertNotIn(token, result.stdout + result.stderr)
                self.assertEqual(self.command(root, "git", "rev-list", "--all"), before)

    def test_linked_working_trees_run_the_checks(self):
        root = self.second
        token = "ghp_" + secrets.token_hex(18)
        self.protect(root)
        linked = self.base / "linked trips"
        self.command(root, "git", "worktree", "add", "-q", "-b", "side", linked)
        (linked / "projects/one").mkdir(parents=True)
        (linked / "projects/one/TODO.md").write_text("- [ ] Visit linked\n")
        self.assertFalse((linked / ".git").is_dir())
        for tree in linked, root:
            with self.subTest(tree=tree.name):
                self.assertEqual(self.run_quire(TOOLKIT, tree, "todo").stderr, "")
                self.assertIn("already enabled", self.run_quire(TOOLKIT, tree, "protect").stdout)
                self.stage(tree, "note.md", token + "\n")
                self.assert_commit_blocked(tree, token)
                self.command(tree, "git", "reset", "-q", "--hard")
                self.assertEqual(self.run_quire(TOOLKIT, tree, "dump", "from " + tree.name).returncode, 0)

    def test_a_moved_journal_is_reported_until_protect_runs_again(self):
        token = "ghp_" + secrets.token_hex(18)
        self.protect(self.first)
        old = (self.first / ".git/hooks").resolve()
        root = self.first.rename(self.base / "allotment")
        # Git finds no hooks at the old path and commits without a word.
        self.assert_unprotected(root, "Warning: Git runs no hooks in this journal", str(old))
        repaired = self.run_quire(TOOLKIT, root, "protect")
        self.assertEqual((repaired.returncode, repaired.stderr), (0, ""))
        self.assertIn("Enabled secret checks", repaired.stdout)
        self.assertEqual(self.command(root, "git", "config", "--get-all", "core.hooksPath"),
                         f"{(root / '.git/hooks').resolve()}\n")
        self.assertEqual(self.run_quire(TOOLKIT, root, "todo").stderr, "")
        self.stage(root, "note.md", token + "\n")
        self.assert_commit_blocked(root, token)
        self.command(root, "git", "reset", "-q", "--hard")
        self.assertEqual(self.run_quire(TOOLKIT, root, "dump", "after the move").returncode, 0)

        # A copy still names the original's hooks, which run while they exist.
        copy = self.base / "copy"
        shutil.copytree(root, copy)
        self.assert_unprotected(copy, "this journal borrows the Quire hooks of another directory",
                                f"Git reads hooks from {(root / '.git/hooks').resolve()}",
                                'to give this journal its own')
        self.assertNotIn("do not run", self.run_quire(TOOLKIT, copy, "todo").stderr)
        self.stage(copy, "note.md", token + "\n")
        self.assert_commit_blocked(copy, token)
        self.command(copy, "git", "reset", "-q", "--hard")
        self.assertIn("Enabled secret checks", self.run_quire(TOOLKIT, copy, "protect").stdout)
        self.assertEqual(self.run_quire(TOOLKIT, copy, "todo").stderr, "")
        # Another repository's hooks directory without Quire's hooks is left alone.
        (self.second / ".git/hooks").mkdir(exist_ok=True)
        self.command(copy, "git", "config", "core.hooksPath", str(self.second / ".git/hooks"))
        self.assertEqual(self.run_quire(TOOLKIT, copy, "protect").returncode, 1)

    def test_protect_replaces_a_relative_or_missing_hooks_path(self):
        token = "ghp_" + secrets.token_hex(18)
        root = self.first
        hooks = (root / ".git/hooks").resolve()
        settings = {
            "relative": ["config", "core.hooksPath", ".git/hooks"],
            "unset": ["config", "--unset", "core.hooksPath"],
        }
        self.protect(root)
        for name, setting in settings.items():
            with self.subTest(name):
                self.command(root, "git", *setting)
                # Git still finds the hooks when it runs in the journal root.
                self.stage(root, "note.md", token + "\n")
                self.assert_commit_blocked(root, token)
                self.command(root, "git", "reset", "-q", "--hard")
                self.assert_unprotected(root, "the Quire hooks in this journal can be bypassed")
                self.assertIn("Enabled secret checks", self.run_quire(TOOLKIT, root, "protect").stdout)
                self.assertEqual(self.command(root, "git", "config", "--get-all", "core.hooksPath"),
                                 f"{hooks}\n")
                self.assertEqual(self.run_quire(TOOLKIT, root, "todo").stderr, "")

    def test_protect_reports_failure_when_git_still_uses_other_hooks(self):
        # A stand-in Git hides a working tree's setting from the first read.
        root = self.first
        (self.base / "shared hooks").mkdir()
        self.command(root, "git", "config", "extensions.worktreeConfig", "true")
        self.command(root, "git", "config", "--worktree", "core.hooksPath", str(self.base / "shared hooks"))
        real = shutil.which("git", path=self.env["PATH"])
        wrapper = self.base / "odd git"
        wrapper.mkdir()
        (wrapper / "git").write_text(f"""#!/bin/sh
for argument; do
    if [ "$argument" = --show-scope ]; then exit 1; fi
done
exec '{real}' "$@"
""")
        (wrapper / "git").chmod(0o700)
        self.env["PATH"] = f"{wrapper}{os.pathsep}{self.env['PATH']}"
        failed = self.run_quire(TOOLKIT, root, "protect")
        self.assertEqual((failed.returncode, failed.stdout), (1, ""))
        self.assertIn(f"Git still reads hooks from {self.base}/shared hooks", failed.stderr)

        # A relative path to the right directory is not enough either.
        self.command(root, "git", "config", "--worktree", "core.hooksPath", ".git/hooks")
        failed = self.run_quire(TOOLKIT, root, "protect")
        self.assertEqual((failed.returncode, failed.stdout), (1, ""))
        self.assertIn("Git still reads hooks from .git/hooks,", failed.stderr)

    def protection(self, shell, root, first=""):
        """Run journal_protection in a journal and return its status and report."""
        script = first + 'source "$1/journal-protection.sh"; journal_protection "$1" "$2"'
        result = subprocess.run([shell, "--norc", "-c", script, "test", TOOLKIT / "bin", "journal"], cwd=root,
                                env=self.env, text=True, capture_output=True, stdin=subprocess.DEVNULL)
        self.assertEqual(result.stderr, "")
        return result.returncode, result.stdout

    def test_journal_protection_status_is_the_same_with_a_newline_in_the_path(self):
        # macOS keeps Bash 3.2 at /bin/bash, whatever comes first on PATH.
        shells = {shutil.which("bash", path=self.env["PATH"]), *filter(os.path.exists, ["/bin/bash"])}
        for root in self.first, self.create("new\nline", "nl"), self.create("ends in\n", "end"):
            def status(root=root):
                answers = {self.protection(shell, root) for shell in shells}
                self.assertEqual(len(answers), 1, answers)
                return answers.pop()

            def git(*args, root=root):
                self.command(root, "git", *args)

            hooks = str((root / ".git/hooks").resolve())
            with self.subTest(root=root.name):
                self.assertEqual(status(), (0, ""))
                git("config", "core.hooksPath", str(self.base / "missing hooks"))
                code, report = status()
                self.assertEqual(code, 3)
                self.assertIn(f"core.hooksPath names a missing directory: {self.base}/missing hooks\n", report)
                git("config", "--unset", "core.hooksPath")
                # What protect sets up, without its own reading of the path.
                (root / ".git/hooks").mkdir(exist_ok=True)
                for hook in "pre-commit", "commit-msg":
                    shutil.copy(TOOLKIT / "bin/journal-hook", root / ".git/hooks" / hook)
                git("config", "core.hooksPath", hooks)
                git("config", "quire.journalHooks", str(TOOLKIT / "journal-hooks"))
                self.assertEqual(status(), (0, ""))
                git("config", "core.hooksPath", ".git/hooks")
                self.assertEqual(status()[0], 1)
                git("config", "core.hooksPath", str(self.base / "missing hooks"))
                self.assertEqual(status()[0], 1)
                (self.base / "missing hooks").mkdir()
                code, report = status()
                self.assertEqual(code, 1)
                self.assertIn(f"Git reads hooks from {self.base}/missing hooks\n", report)
                (self.base / "missing hooks").rmdir()
                git("config", "core.hooksPath", hooks)
                (root / ".git/hooks/commit-msg").chmod(0o644)
                self.assertEqual(status()[0], 1)
                (root / ".git/hooks/commit-msg").chmod(0o755)
                git("config", "quire.journalHooks", str(self.base / "gone/journal-hooks"))
                self.assertEqual(status()[0], 2)
                git("config", "quire.journalHooks", str(TOOLKIT / "journal-hooks"))
                self.assertEqual(status(), (0, ""))

    def test_journal_protection_keeps_a_final_newline_and_reports_nothing_without_an_answer(self):
        root = self.first
        shells = {shutil.which("bash", path=self.env["PATH"]), *filter(os.path.exists, ["/bin/bash"])}

        def status(first=""):
            answers = {self.protection(shell, root, first) for shell in shells}
            self.assertEqual(len(answers), 1, answers)
            return answers.pop()

        # Git ends its answer with one newline. Any before it belong to the
        # path: this one names a missing directory beside one that exists.
        (self.base / "other hooks").mkdir()
        for value in f"{self.base}/other hooks\n", f"{self.base}/other hooks\n\n", ".git/hooks\n":
            with self.subTest(value=value):
                self.command(root, "git", "config", "core.hooksPath", value)
                self.assertEqual(status(), (3, "Warning: Git runs no hooks in this journal, so commits are not "
                                            "checked for secrets.\ncore.hooksPath names a missing directory: "
                                            f'{value}\nCorrect or unset it, then run "journal protect".\n'))
        self.command(root, "git", "config", "core.hooksPath", f"{self.base}/other hooks")
        self.assertEqual(status(), (0, ""))

        # With no answer to read there is nothing to report, also where an
        # unset variable ends the shell.
        self.command(root, "git", "config", "core.hooksPath", str(self.base / "missing hooks"))
        self.assertEqual(status()[0], 3)
        self.assertEqual(status("set -u; read() { return 1; }; "), (0, ""))
        real = shutil.which("git", path=self.env["PATH"])
        wrapper = self.base / "silent git"
        wrapper.mkdir()
        (wrapper / "git").write_text(f"""#!/bin/sh
if [ "$1" = rev-parse ]; then exit 1; fi
exec '{real}' "$@"
""")
        (wrapper / "git").chmod(0o700)
        self.env["PATH"] = f"{wrapper}{os.pathsep}{self.env['PATH']}"
        self.assertEqual(status(), (0, ""))
        self.command(root, "git", "config", "quire.journalHooks", str(TOOLKIT / "journal-hooks"))
        self.assertEqual(status(), (0, ""))

    def test_a_journal_with_a_newline_in_its_path_is_checked_without_a_warning(self):
        token = "ghp_" + secrets.token_hex(18)
        root = self.create("new\nline", "nl")
        self.protect(root)
        shown = self.run_quire(TOOLKIT, root, "todo")
        self.assertEqual((shown.returncode, shown.stderr), (0, ""))
        self.assertIn("- [ ] Visit ", shown.stdout)
        self.stage(root, "note.md", token + "\n")
        self.assert_commit_blocked(root, token)
        self.command(root, "git", "reset", "-q", "--hard")
        captured = self.run_quire(TOOLKIT, root, "dump", "kept")
        self.assertEqual((captured.returncode, captured.stderr), (0, ""))
        self.assertIn("- kept\n", self.command(root, "git", "show", "HEAD:inbox.md"))
        # A journal that has lost a hook is still reported and refused.
        (root / ".git/hooks/pre-commit").unlink()
        self.assert_unprotected(root, "the Quire pre-commit hook in this journal is missing or changed")

    def test_a_journal_whose_directory_name_ends_in_a_newline_is_protected_and_captures(self):
        # Git ends the path of the working tree with one newline, and the
        # two before it here are part of the name.
        token = "ghp_" + secrets.token_hex(18)
        root = self.create("ends in\n\n", "end")
        enabled = self.run_quire(TOOLKIT, root, "protect")
        self.assertEqual((enabled.returncode, enabled.stdout, enabled.stderr),
                         (0, "Enabled secret checks for staged changes and commit messages.\n", ""))
        self.assertEqual(self.command(root, "git", "config", "--local", "-z", "core.hooksPath"),
                         f"{(root / '.git/hooks').resolve()}\0")
        self.stage(root, "note.md", token + "\n")
        self.assert_commit_blocked(root, token)
        self.command(root, "git", "reset", "-q", "--hard")
        captured = self.run_quire(TOOLKIT, root, "dump", "kept")
        self.assertEqual((captured.returncode, captured.stderr), (0, ""))
        self.assertIn("- kept\n", self.command(root, "git", "show", "HEAD:inbox.md"))
        # The directory beside it without the newlines is another one, and
        # a directory inside a journal is still not its root.
        for other in self.base / "ends in", root / "projects":
            other.mkdir(exist_ok=True)
            (other / ".git").mkdir()
            (other / "projects").mkdir(exist_ok=True)
            (other / "inbox.md").write_text("# Inbox\n")
            for action in ("protect",), ("dump", "lost"):
                with self.subTest(other=other.name, action=action[0]):
                    refused = self.run_quire(TOOLKIT, other, *action)
                    self.assertEqual(refused.returncode, 1)
                    self.assertIn("Initialize Git in the journal root first.\n", refused.stderr)
                    self.assertEqual((other / "inbox.md").read_text(), "# Inbox\n")

    def test_a_registered_command_works_in_a_journal_whose_directory_name_ends_in_a_newline(self):
        root = self.create("ends in\n\n", "end")
        (self.base / "link").symlink_to(root)
        script = """
            quire_add "$2" --as ends --prompt
            printf '%s\\0' "${_QUIRE_ROOTS[ends]}" "${_QUIRE_PROMPT_DIRS[0]}"
            cd "$2"
            quire_prompt_update
            printf '%s\\0' "$QUIRE_PROMPT"
            cd /
        """
        # The cache file cannot hold this path, so the worker leaves the
        # journal's own section out and there is no badge to show.
        worker = [sys.executable, "-B", TOOLKIT / "prompt/refresh.py"]
        refused = subprocess.run([*worker, root], cwd=self.base, env=self.env, text=True, capture_output=True)
        self.assertEqual((refused.returncode, refused.stdout), (3, ""))
        self.assertIn("  end: unsupported path\n", refused.stderr)
        output = self.shell(script + """
            ends now
            printf '\\0'
            ends todo
            printf '\\0'
            ends dump kept
            printf '\\0'
            ends protect
        """, root).split("\0")
        # todo is compared without its blank lines, which are its layout
        # and the newlines of the task that create() names after the journal.
        listed = [line for line in output.pop(4).split("\n") if line]
        self.assertEqual(listed, ["=== one ===", "- [ ] Visit ends in"])
        self.assertEqual(output, [
            str(root), str(root), "", "ends in\n\n\n",
            "Committed inbox.md locally (1 waiting for triage)\n",
            "Enabled secret checks for staged changes and commit messages.\n"])
        self.assertIn("- kept\n", self.command(root, "git", "show", "HEAD:inbox.md"))
        self.assertFalse((self.base / "ends in").exists())
        # A worker started through a symlink writes the row. The badge then
        # shows under both registrations, in the link and in the directory.
        self.command(self.base, *worker, self.base / "link")
        self.assertEqual(self.shell(script, root).split("\0")[2:], ["[end 1 ! inbox:1] ", ""])
        self.assertEqual(self.shell(script + "ends now", self.base / "link").split("\0"),
                         [str(self.base / "link")] * 2 + ["[end 1 ! inbox:1] ", "ends in\n\n\n"])

    def test_protect_keeps_the_newlines_that_end_the_path_of_a_shared_repository(self):
        # A linked working tree has its hooks in the repository it belongs to.
        token = "ghp_" + secrets.token_hex(18)
        store = self.base / "bare\n\n"
        root = self.base / "tree"
        self.command(self.base, "git", "init", "-q", "--bare", store)
        self.command(store, "git", "worktree", "add", "-q", "--orphan", "-b", "main", root)
        (root / "projects").mkdir()
        (root / "inbox.md").write_text("# Inbox\n")
        self.command(root, "git", "add", "inbox.md")
        self.command(root, "git", "commit", "-qm", "Seed inbox")
        enabled = self.run_quire(TOOLKIT, root, "protect")
        self.assertEqual((enabled.returncode, enabled.stdout, enabled.stderr),
                         (0, "Enabled secret checks for staged changes and commit messages.\n", ""))
        self.assertEqual(self.command(root, "git", "config", "--local", "-z", "core.hooksPath"),
                         f"{store.resolve()}/hooks\0")
        self.assertTrue((store / "hooks/pre-commit").is_file())
        self.assertFalse((self.base / "bare").exists())
        self.stage(root, "note.md", token + "\n")
        self.assert_commit_blocked(root, token)
        self.command(root, "git", "reset", "-q", "--hard")
        captured = self.run_quire(TOOLKIT, root, "dump", "kept")
        self.assertEqual((captured.returncode, captured.stderr), (0, ""))
        self.assertIn("- kept\n", self.command(root, "git", "show", "HEAD:inbox.md"))

        # A hooks directory that is a link to such a directory is stored
        # by the full path of its target.
        root = self.first
        shared = self.base / "shared hooks\n"
        shutil.rmtree(root / ".git/hooks", ignore_errors=True)
        shared.mkdir()
        (root / ".git/hooks").symlink_to(shared)
        enabled = self.run_quire(TOOLKIT, root, "protect")
        self.assertEqual((enabled.returncode, enabled.stdout, enabled.stderr),
                         (0, "Enabled secret checks for staged changes and commit messages.\n", ""))
        self.assertEqual(self.command(root, "git", "config", "--local", "-z", "core.hooksPath"),
                         f"{shared.resolve()}\0")
        shown = self.run_quire(TOOLKIT, root, "todo")
        self.assertEqual((shown.returncode, shown.stderr), (0, ""))
        self.stage(root, "note.md", token + "\n")
        self.assert_commit_blocked(root, token)

    def test_a_git_answer_without_its_final_newline_or_from_a_failed_git_is_no_answer(self):
        root = self.first
        real = shutil.which("git", path=self.env["PATH"])
        wrapper = self.base / "odd git"
        wrapper.mkdir()
        # The first leaves the newline off a true answer. The others fail
        # after printing a whole line, the true answer or another path.
        (wrapper / "git").write_text(f"""#!/bin/sh
if [ "$1 $2" = "rev-parse $QUESTION" ]; then
    case $FAULT in
        short) '{real}' "$@" | tr -d '\\n'; exit ;;
        failed) '{real}' "$@"; exit 128 ;;
        other) echo partial; exit 128 ;;
    esac
fi
exec '{real}' "$@"
""")
        (wrapper / "git").chmod(0o700)
        self.env["PATH"] = f"{wrapper}{os.pathsep}{self.env['PATH']}"
        config = (root / ".git/config").read_bytes()
        for question, actions, message in (
                ("--show-toplevel", (("protect",), ("dump", "lost")), "Initialize Git in the journal root first.\n"),
                ("--git-common-dir", (("protect",),), "Cannot read the Git directory of this journal.\n")):
            for fault in "short", "failed", "other":
                for action in actions:
                    with self.subTest(question=question, fault=fault, action=action[0]):
                        self.env.update(QUESTION=question, FAULT=fault)
                        refused = self.run_quire(TOOLKIT, root, *action)
                        self.assertEqual((refused.returncode, refused.stdout), (1, ""))
                        self.assertTrue(refused.stderr.endswith(message), refused.stderr)
                        self.assertEqual((root / "inbox.md").read_text(), "# Inbox\n")
                        self.assertEqual((root / ".git/config").read_bytes(), config)
                        self.assertFalse((root / ".git/hooks/pre-commit").exists())
                        self.assertFalse((root / "partial").exists())
        # The last question comes after the hooks are installed. Without an
        # answer protect does not say that the checks are enabled.
        for fault in "short", "failed", "other":
            with self.subTest(question="--git-path", fault=fault):
                self.env.update(QUESTION="--git-path", FAULT=fault)
                refused = self.run_quire(TOOLKIT, root, "protect")
                self.assertEqual((refused.returncode, refused.stdout), (1, ""))
                self.assertTrue(refused.stderr.endswith("Git still reads hooks from , so the checks are not enabled.\n"),
                                refused.stderr)
        self.env["QUESTION"] = "nothing"
        self.assertEqual(self.run_quire(TOOLKIT, root, "protect").returncode, 0)

    def test_protect_is_idempotent_and_repairs_its_own_hooks(self):
        root = self.first
        hooks = root / ".git/hooks"
        self.protect(root)
        installed = {name: (hooks / name).read_bytes() for name in ("pre-commit", "commit-msg")}
        self.assertEqual(set(installed.values()), {(TOOLKIT / "bin/journal-hook").read_bytes()})
        times = [(hooks / name).stat().st_mtime_ns for name in installed]
        config = (root / ".git/config").read_bytes()
        again = self.run_quire(TOOLKIT, root, "protect")
        self.assertEqual((again.returncode, again.stdout, again.stderr),
                         (0, "Quire journal hooks are already enabled.\n", ""))
        self.assertEqual([(hooks / name).stat().st_mtime_ns for name in installed], times)
        self.assertEqual((root / ".git/config").read_bytes(), config)
        self.assertEqual(self.command(root, "git", "status", "--porcelain", "-uno"), "")

        # An edited copy, a lost execute bit and a missing copy are each put right.
        # The dispatcher reports each kind of damage first.
        damage = {
            "edited": lambda: (hooks / "pre-commit").write_bytes(installed["pre-commit"] + b"exit 0\n"),
            "not executable": lambda: (hooks / "commit-msg").chmod(0o600),
            "missing": lambda: (hooks / "commit-msg").unlink(),
            "both missing": lambda: [(hooks / name).unlink() for name in installed],
            "no hooks directory": lambda: shutil.rmtree(hooks),
            "pin removed": lambda: self.command(root, "git", "config", "--unset", "core.hooksPath"),
        }
        for kind, apply in damage.items():
            with self.subTest(kind):
                apply()
                self.assert_unprotected(root, {
                    "no hooks directory": "Warning: Git runs no hooks in this journal",
                    "pin removed": "the Quire hooks in this journal can be bypassed",
                }.get(kind, "hook in this journal is missing or changed"))
                repaired = self.run_quire(TOOLKIT, root, "protect")
                self.assertEqual((repaired.returncode, repaired.stderr), (0, ""))
                self.assertIn("Enabled secret checks", repaired.stdout)
                for name, content in installed.items():
                    self.assertEqual((hooks / name).read_bytes(), content)
                    self.assertTrue(os.access(hooks / name, os.X_OK), name)
                self.assertEqual((root / ".git/config").read_bytes(), config)
                self.assertEqual(self.run_quire(TOOLKIT, root, "now").stderr, "")
                self.assertIn("already enabled", self.run_quire(TOOLKIT, root, "protect").stdout)
        self.assertEqual([path.name for path in hooks.glob(".quire-hook*")], [])
        token = "ghp_" + secrets.token_hex(18)
        self.stage(root, "NOW.md", token + "\n")
        self.assert_commit_blocked(root, token)

    def test_protect_takes_over_a_hooks_path_from_an_earlier_version(self):
        token = "ghp_" + secrets.token_hex(18)
        gone = self.base / "old quire/journal-hooks"
        cases = {
            "this toolkit": (self.first, TOOLKIT / "journal-hooks"),
            "another checkout": (self.second, self.toolkit_copy("quire one") / "journal-hooks"),
            "a missing checkout": (self.create("moved", "mvd"), gone),
        }
        for name, (root, path) in cases.items():
            with self.subTest(name):
                self.command(root, "git", "config", "core.hooksPath", str(path))
                shown = self.run_quire(TOOLKIT, root, "now")
                self.assertEqual(shown.returncode, 0)
                if path == gone:
                    # Git runs no hooks here, which is the failure being repaired.
                    self.assertIn("Warning: Git runs no hooks in this journal", shown.stderr)
                    self.assertIn(str(gone), shown.stderr)
                    self.assertIn('Run "moved protect"', shown.stderr)
                    self.command(root, "git", "commit", "--allow-empty", "-qm", token)
                else:
                    self.assertEqual(shown.stderr, "")
                self.assertIn("Enabled secret checks", self.run_quire(TOOLKIT, root, "protect").stdout)
                self.assertEqual(self.command(root, "git", "config", "--get-all", "quire.journalHooks"),
                                 f"{TOOLKIT / 'journal-hooks'}\n")
                self.assertEqual(self.command(root, "git", "config", "--get-all", "core.hooksPath"),
                                 f"{(root / '.git/hooks').resolve()}\n")
                self.assertEqual(self.run_quire(TOOLKIT, root, "now").stderr, "")
                # The hooks go into the journal, never into the old hooks path.
                self.assertTrue((root / ".git/hooks/pre-commit").is_file())
                self.assertFalse(gone.exists())
                if path != gone:
                    self.assertEqual(sorted(entry.name for entry in path.iterdir()),
                                     ["commit-msg", "gitleaks.toml", "pre-commit"])
                self.stage(root, "NOW.md", token + "\n")
                self.assert_commit_blocked(root, token)
                self.assert_blocked("commit message", token, root,
                                    "git", "commit", "--allow-empty", "--only", "-qm", token)

        # A missing directory that was never Quire's is reported and left alone.
        root = self.create("custom", "cst")
        self.command(root, "git", "config", "core.hooksPath", str(self.base / "no such hooks"))
        shown = self.run_quire(TOOLKIT, root, "todo")
        self.assertEqual(shown.returncode, 0)
        self.assertIn("Visit custom", shown.stdout)
        self.assertIn("Correct or unset it", shown.stderr)
        # protect has not been run here, so a capture still scans its line and commits.
        captured = self.run_quire(TOOLKIT, root, "dump", "still captured")
        self.assertEqual(captured.returncode, 0, captured.stderr)
        self.assertIn("Correct or unset it", captured.stderr)
        self.assertEqual(self.command(root, "git", "log", "-1", "--format=%s"), "Inbox: still captured\n")
        refused = self.run_quire(TOOLKIT, root, "protect")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("configured Git hooks path", refused.stderr)
        # So is a directory named like Quire's that holds something else.
        other = self.base / "elsewhere/journal-hooks"
        other.mkdir(parents=True)
        self.command(root, "git", "config", "core.hooksPath", str(other))
        self.assertEqual(self.run_quire(TOOLKIT, root, "now").stderr, "")
        self.assertEqual(self.run_quire(TOOLKIT, root, "protect").returncode, 1)
        self.assertEqual(self.command(root, "git", "config", "core.hooksPath"), f"{other}\n")
        self.assertFalse((root / ".git/hooks/pre-commit").exists())

    def test_dispatcher_check_ignores_plain_folders_and_inherited_git_paths(self):
        plain = self.base / "plain"
        (plain / "projects").mkdir(parents=True)
        (plain / "inbox.md").write_text("# Inbox\n")
        (plain / "NOW.md").write_text("plain\n")
        self.command(self.first, "git", "config", "core.hooksPath", str(self.base / "gone/journal-hooks"))
        self.env["GIT_DIR"] = str(self.first / ".git")
        for root, name in (plain, "plain"), (self.second, "my trips"):
            shown = self.run_quire(TOOLKIT, root, "now")
            self.assertEqual((shown.returncode, shown.stdout, shown.stderr), (0, name + "\n", ""))

        # A plain folder inside a journal is not checked as if it were that journal.
        del self.env["GIT_DIR"]
        self.assertIn("Git runs no hooks", self.run_quire(TOOLKIT, self.first, "now").stderr)
        nested = shutil.copytree(plain, self.first / "nested")
        shown = self.run_quire(TOOLKIT, nested, "now")
        self.assertEqual((shown.returncode, shown.stdout, shown.stderr), (0, "plain\n", ""))

    def test_scanner_errors_block_captures_and_commits_without_echoing_input(self):
        self.shell("quire_add garden; garden protect")
        scanner = self.base / "gitleaks"
        scanner.write_text("#!/bin/sh\necho private-diagnostic >&2\nexit 2\n")
        scanner.chmod(0o700)
        self.env["PATH"] = f"{self.base}:{self.env['PATH']}"
        for args in [(TOOLKIT / "bin/quire", ".", "dump", "a thought"),
                     ("git", "commit", "--allow-empty", "-qm", "A message")]:
            with self.assertRaises(subprocess.CalledProcessError) as failed:
                self.command(self.first, *args)
            self.assertIn("Cannot check", failed.exception.stderr)
            self.assertNotIn("private-diagnostic", failed.exception.stdout + failed.exception.stderr)
        self.assertEqual((self.first / "inbox.md").read_text(), "# Inbox\n")

    def test_a_failing_stream_filter_blocks_captures_and_commits(self):
        self.shell("quire_add garden; garden protect")
        (self.base / "perl").write_text("#!/bin/sh\ncat\nexit 1\n")
        (self.base / "perl").chmod(0o700)
        self.env["PATH"] = f"{self.base}:{self.env['PATH']}"
        for args in [(TOOLKIT / "bin/quire", ".", "dump", "a thought"),
                     ("git", "commit", "--allow-empty", "-qm", "A message")]:
            with self.assertRaises(subprocess.CalledProcessError) as failed:
                self.command(self.first, *args)
            self.assertIn("Cannot check", failed.exception.stderr)
            self.assertIn("Perl", failed.exception.stderr)
        self.assertEqual((self.first / "inbox.md").read_text(), "# Inbox\n")

    def test_either_scanner_run_can_block_and_both_must_finish(self):
        scanner = self.base / "gitleaks"
        self.env["PATH"] = f"{self.base}:{self.env['PATH']}"
        scanner.touch(0o700)
        for run in "whole", "parts":
            for ending, message in (("cat > /dev/null; exit 42", "Blocked capture"),
                                    ("cat > /dev/null; exit 3", "Cannot check capture"),
                                    ("cat > /dev/null; kill -9 $$", "Cannot check capture"),
                                    ("exit 0", "Cannot check capture")):
                with self.subTest(run=run, ending=ending):
                    scanner.write_text(f'#!/bin/sh\n[ "$QUIRE_SCAN_PASS" = {run} ] || exec cat > /dev/null\n'
                                       + ending + "\n")
                    result = self.scan_bytes("capture", b"a thought\n")
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(message, result.stderr.decode())
        scanner.write_text("#!/bin/sh\nexec cat > /dev/null\n")
        self.assertEqual(self.scan_bytes("capture", b"a thought\n").returncode, 0)

    def test_unreadable_staged_content_blocks_the_commit(self):
        root = self.first
        self.protect(root)
        self.command(root, "git", "update-index", "--add", "--cacheinfo",
                     "100644," + secrets.token_hex(20) + ",ghost.md")
        with self.assertRaises(subprocess.CalledProcessError) as failed:
            self.command(root, "git", "commit", "-qm", "Add a note")
        self.assertIn("Cannot check staged changes", failed.exception.stderr)

    def test_existing_commands_and_unsafe_names(self):
        output = self.shell("""
            quire_add garden
            if quire_add garden --as 'bad; false'; then exit 1; fi
            if quire_add garden --as cat; then exit 1; fi
            if quire_add "my trips" --as garden; then exit 1; fi
            quire_add garden
            garden now
        """)
        self.assertEqual(output, "garden\n")

    def version_guard(self, script):
        # The guard is everything up to the first `fi`. Only comments may precede it.
        lines = (TOOLKIT / script).read_text().splitlines()
        end = lines.index("fi")
        start = next(i for i, line in enumerate(lines) if not line.startswith("#"))
        self.assertTrue(lines[start].startswith("if "), lines[start])
        guard = "\n".join(lines[start:end + 1])
        self.assertIn("BASH_VERSINFO", guard)
        return guard

    def test_old_bash_is_refused_before_anything_is_defined(self):
        old = "/bin/bash"
        probe = 'echo "${BASH_VERSINFO[0]} ${BASH_VERSINFO[1]}"'
        try:
            version = tuple(map(int, self.command(self.base, old, "-c", probe).split()))
        except (OSError, subprocess.CalledProcessError, ValueError):
            self.skipTest(f"cannot run {old}")
        if version >= (5, 1):
            self.skipTest(f"{old} is Bash {version[0]}.{version[1]}, which Quire supports")
        for script in ("shell.sh", "prompt/prompt.sh"):
            with self.subTest(script=script):
                result = subprocess.run([old, "--norc", "-c", """
                    source "$1/$2"
                    echo "status=$?"
                    for name in $(compgen -v) $(compgen -A function); do
                        case $name in _QUIRE*|QUIRE_PROMPT|_quire*|quire*) echo "$name" ;; esac
                    done
                """, "test", TOOLKIT, script], cwd=self.base, env=self.env, text=True,
                    capture_output=True)
                self.assertEqual(result.stdout, "status=1\n")
                self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
                self.assertIn("Bash 5.1 or later", result.stderr)
                self.assertIn(f"{version[0]}.{version[1]}", result.stderr)

    def test_version_guard_accepts_only_bash_5_1_or_later(self):
        # BASH_VERSINFO is read-only, so run each file's guard against a stand-in array.
        for script in ("shell.sh", "prompt/prompt.sh"):
            guard = self.version_guard(script).replace("BASH_VERSINFO", "fake")
            output = subprocess.run(["bash", "--norc", "-c", """
                check() {
                    local fake=("$@")
                    """ + guard + """
                    echo "accepted $*"
                }
                for version in '' '3 2' '4 2' '4 4' '5 0' '5 1' '5 3' '6 0' '10 0'; do
                    # shellcheck disable=SC2086
                    if check $version; then :; else echo "refused $version status=$?"; fi
                done
            """], cwd=self.base, env=self.env, text=True, capture_output=True)
            with self.subTest(script=script):
                self.assertEqual(output.stdout.splitlines(), [
                    "refused  status=1", "refused 3 2 status=1", "refused 4 2 status=1",
                    "refused 4 4 status=1", "refused 5 0 status=1", "accepted 5 1",
                    "accepted 5 3", "accepted 6 0", "accepted 10 0"])
                self.assertEqual(output.stderr.count("Bash 5.1 or later"), 5, output.stderr)

    def test_failed_prompt_setup_still_registers_the_command(self):
        (self.second / "quire.toml").unlink()
        result = subprocess.run(["bash", "--norc", "-c", """
            source "$1/shell.sh"
            PS1='> '
            PROMPT_COMMAND=existing_hook
            path=$PATH
            PATH=$PWD/no-such-directory
            HOME=$PWD/no-such-home quire_add garden --watch
            echo "watch=$?"
            quire_add "my trips" --as travel --prompt
            echo "prompt=$?"
            PATH=$path
            echo "badges=${_QUIRE_PROMPT_DIRS[*]-} hooks=${PROMPT_COMMAND[*]} PS1=$PS1"
            cd /
            garden now
            travel now
        """, "test", TOOLKIT], cwd=self.base, env=self.env, text=True, capture_output=True)
        self.assertEqual(result.stdout, "watch=3\nprompt=3\nbadges= hooks=existing_hook PS1=> \ngarden\nmy trips\n")
        self.assertEqual(result.stderr.splitlines(), [
            "Watcher startup needs ~/.venv/default/bin/python",
            "Registered garden without its prompt badge.",
            f"Cannot read {self.second}/quire.toml",
            "Registered travel without its prompt badge.",
        ])

    def test_wrapped_cd_and_pwd_cannot_change_registered_paths(self):
        wrappers = {
            "function": """
                cd() { builtin cd "$@" && echo "now in $PWD"; }
                pwd() { echo wrapped; }
            """,
            # Interactive shells expand aliases. Do the same here.
            "alias": """
                shopt -s expand_aliases
                alias cd='echo aliased; cd' pwd='echo aliased; pwd'
            """,
        }
        for kind, wrapper in wrappers.items():
            with self.subTest(kind=kind):
                output = self.command(self.base, "bash", "--norc", "-c", "set -eu" + wrapper + """
                    source "$1/shell.sh"
                    [[ $_QUIRE_HOME -ef $1 && $_QUIRE_PROMPT_DIR -ef $1/prompt ]]
                    quire_add garden --prompt
                    quire_add "my trips" --as travel
                    [[ ${_QUIRE_ROOTS[garden]} == "$PWD/garden" ]]
                    [[ ${_QUIRE_ROOTS[travel]} == "$PWD/my trips" ]]
                    [[ ${_QUIRE_PROMPT_DIRS[*]} == "$PWD/garden" ]]
                    garden now
                    travel now
                """, "test", TOOLKIT)
                self.assertEqual(output, "garden\nmy trips\n")

    def test_dash_cannot_redirect_a_capture_to_previous_directory(self):
        self.create("-", "dash")
        with self.assertRaises(subprocess.CalledProcessError):
            self.shell("""
                export OLDPWD=$PWD/garden
                "$1/bin/quire" - dump misdirected
            """)
        self.assertEqual((self.first / "inbox.md").read_text(), "# Inbox\n")
        self.assertEqual(self.shell("""
            export OLDPWD=$PWD/garden
            if quire_add - --as quire_test_dash; then exit 1; fi
            quire_add ./- --as quire_test_dash
            quire_test_dash now
        """), "-\n")

    def test_launch_agent_in_selected_journal(self):
        stub = self.base / "stub agent"
        stub.write_text('#!/bin/sh\npwd\necho "$1"\n')
        stub.chmod(0o700)
        output = self.shell("""
            quire_add garden --agent "$PWD/stub agent"
            cd /
            garden triage
            garden morning
        """)
        self.assertEqual(output, f"{self.first}\ntriage\n{self.first}\nmorning\n")

    def test_hidden_projects_are_excluded_from_lists_picks_and_badges(self):
        hidden = self.first / "projects/.hidden"
        hidden.mkdir()
        (hidden / "TODO.md").write_text("- [ ] Hidden task\n")
        self.command(self.base, sys.executable, "-B", TOOLKIT / "prompt/refresh.py", self.first)
        output = self.shell("""
            shopt -s dotglob
            export BASHOPTS
            quire_add garden --prompt
            garden todo
            garden pick
            printf '%s' "$QUIRE_PROMPT"
        """)
        self.assertEqual(output, "=== one ===\n- [ ] Visit garden\n1. [one] Visit garden\n[gdn 1 !] ")

    def tool_variants(self, name, gnu_name):
        """Yield PATH values using the default tool, then the GNU one where it differs."""
        yield "default " + name, self.env["PATH"]
        version = subprocess.run([name, "--version"], env=self.env, text=True, capture_output=True,
                                 stdin=subprocess.DEVNULL)
        gnu = shutil.which(gnu_name, path=self.env["PATH"])
        if "GNU" in version.stdout or not gnu:
            return
        shim = self.base / ("shim " + gnu_name)
        shim.mkdir()
        (shim / name).symlink_to(gnu)
        yield gnu_name, f"{shim}{os.pathsep}{self.env['PATH']}"

    def listing(self, command, path, *args):
        return subprocess.run([TOOLKIT / "bin" / command, *args], cwd=self.first, text=True,
                              env=dict(self.env, PATH=path), capture_output=True, check=True,
                              stdin=subprocess.DEVNULL).stdout

    def test_project_names_are_never_read_as_options(self):
        projects = self.first / "projects"
        crafted = "-e1e touch PWNED #"
        for name, text in [("-old", "# Old\n- [ ] Old task\n"), (crafted, "- [ ] Crafted task\n"),
                           ("a=b", "- [ ] Assigned task\n"), ("back\\tslash", "- [ ] Escaped task\n")]:
            (projects / name).mkdir()
            (projects / name / "TODO.md").write_text(text)
        # GNU sed would read the crafted name as a script that edits this file.
        (projects / "1{" / "^# ").mkdir(parents=True)
        (projects / "1{" / "^# " / "d;}").write_text("decoy\n")
        saw_gnu_sed = False
        for label, path in self.tool_variants("sed", "gsed"):
            with self.subTest(sed=label):
                saw_gnu_sed = saw_gnu_sed or "GNU" in subprocess.run(
                    ["sed", "--version"], env=dict(self.env, PATH=path), text=True,
                    capture_output=True, stdin=subprocess.DEVNULL).stdout
                output = self.listing("todo", path, "--all")
                self.assertIn("\n=== -old ===\n- [ ] Old task\n", output)
                self.assertIn(f"\n=== {crafted} ===\n- [ ] Crafted task\n", output)
                self.assertIn("\n=== one ===\n- [ ] Visit garden\n", output)
                self.assertNotIn("decoy", output)
                self.assertEqual(list(self.first.rglob("PWNED")), [])
                self.assertEqual(self.listing("todo", path, "--all", "--", "-old"),
                                 "\n=== -old ===\n- [ ] Old task\n")
                self.assertEqual(self.listing("todo", path, "--all", "--", "-e"),
                                 f"\n=== {crafted} ===\n- [ ] Crafted task\n")
        for label, path in self.tool_variants("awk", "gawk"):
            with self.subTest(awk=label):
                # The order of the projects follows the locale.
                self.assertEqual(sorted(self.listing("todo", path).split("\n\n")), [
                    f"=== {crafted} ===\n- [ ] Crafted task", "=== -old ===\n- [ ] Old task",
                    "=== a=b ===\n- [ ] Assigned task", "=== back\\tslash ===\n- [ ] Escaped task",
                    "=== one ===\n- [ ] Visit garden\n"])
                self.assertEqual(self.listing("todo", path, "--", "-old"), "=== -old ===\n- [ ] Old task\n")
                self.assertEqual(self.listing("todo", path, "a=b"), "=== a=b ===\n- [ ] Assigned task\n")
                picked = [line.split(". ", 1)[1] for line in self.listing("pick", path, "9").splitlines()]
                self.assertEqual(sorted(picked), [
                    "[-e1e touch PWNED #] Crafted task", "[-old] Old task", "[a=b] Assigned task",
                    "[back\\tslash] Escaped task", "[one] Visit garden"])
                self.assertEqual(self.listing("pick", path, "9", "-old"), "1. [-old] Old task\n")
                self.assertEqual(self.listing("pick", path, "-old"), "1. [-old] Old task\n")
                self.assertEqual(self.listing("pick", path, "1", "a=b"), "1. [a=b] Assigned task\n")
                self.assertEqual(list(self.first.rglob("PWNED")), [])
        if not saw_gnu_sed:
            self.skipTest("no GNU sed to exercise option parsing")

    def todo(self, *args, status=0):
        """Run todo in the first journal and return its output, or its errors when it fails."""
        # Bash lists the projects in the order of the locale, so fix one.
        result = subprocess.run([TOOLKIT / "bin/todo", *args], cwd=self.first, env=dict(self.env, LC_ALL="C"),
                                capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(result.returncode, status, result.stderr)
        if status:
            self.assertEqual(result.stdout, b"")
            return result.stderr.decode()
        self.assertEqual(result.stderr, b"")
        return result.stdout.decode()

    def project(self, name, text):
        directory = self.first / "projects" / name
        directory.mkdir(exist_ok=True)
        (directory / "TODO.md").write_bytes(text.encode())

    def test_todo_leaves_out_blank_lines_and_the_title(self):
        self.project("one", "# One\n\n## Now\n\n- [ ] Dig\n \t\n\n- [ ] Sow\n\n## Waiting on\n\n- Ana, seeds\n")
        self.assertEqual(self.todo(), "=== one ===\n## Now\n- [ ] Dig\n- [ ] Sow\n## Waiting on\n- Ana, seeds\n")
        # Only a first line is a title. A later first-level heading stays, even with nothing under it.
        self.project("one", "Intro\n# One\n\n- [ ] Dig\n# Last\n")
        self.assertEqual(self.todo(), "=== one ===\nIntro\n# One\n- [ ] Dig\n# Last\n")
        # A last line with no newline is finished with one.
        self.project("one", "- [ ] Dig")
        self.assertEqual(self.todo(), "=== one ===\n- [ ] Dig\n")

    def test_todo_leaves_out_finished_items_with_what_is_under_them(self):
        self.project("one", (
            "- [x] Dash\n"
            "* [X] Star\n"
            "+ [x] Plus\n"
            "  continued\n"
            "\n"
            "  after a blank line\n"
            "  - plain child\n"
            "    - [x] finished grandchild\n"
            "-   [x]\n"
            "- [ ] Open\n"
            "  continued\n"
            "  - [x] finished child\n"
            "    its note\n"
            "\t- [x] finished child after a tab\n"
            "  - [ ] open child\n"
            "- [x]not a checkbox\n"
            "- [x ] nor this\n"
            "1. [x] Numbered\n"
            "   its note\n"
            "2) [X] Numbered with a bracket\n"
            "1.[x] nor this\n"
            "-[x] nor this\n"
            "- [x] Last\n"
            "back at the margin\n"))
        self.assertEqual(self.todo(), (
            "=== one ===\n"
            "- [ ] Open\n"
            "  continued\n"
            "  - [ ] open child\n"
            "- [x]not a checkbox\n"
            "- [x ] nor this\n"
            "1.[x] nor this\n"
            "-[x] nor this\n"
            "back at the margin\n"))

    def test_todo_keeps_a_finished_item_above_an_open_one(self):
        self.project("one", (
            "- [x] Parent\n"
            "  its note\n"
            "  - [x] finished child\n"
            "    gone\n"
            "  - [x] finished child with open work\n"
            "    - [ ] open grandchild\n"
            "  - plain child\n"
            "- [x] Parent of a numbered item\n"
            "  1. [ ] numbered open child\n"
            "  2) [ ] another\n"
            "  3. [x] finished\n"
            "- [x] Parent of plain items only\n"
            "  - plain child\n"
            "- [x] Parent of a fence\n"
            "  ```\n"
            "  - [ ] in a fence, and still shown\n"
            "  ```\n"
            "  - [x] finished child\n"
            "- [x] Parent of another fence\n"
            "  ```\n"
            "  - [x] finished\n"
            "  ```\n"))
        self.assertEqual(self.todo(), (
            "=== one ===\n"
            "- [x] Parent\n"
            "  its note\n"
            "  - [x] finished child with open work\n"
            "    - [ ] open grandchild\n"
            "  - plain child\n"
            "- [x] Parent of a numbered item\n"
            "  1. [ ] numbered open child\n"
            "  2) [ ] another\n"
            "- [x] Parent of a fence\n"
            "  ```\n"
            "  - [ ] in a fence, and still shown\n"
            "  ```\n"))

    def test_todo_leaves_out_headings_with_nothing_left(self):
        self.project("one", (
            "# One\n"
            "## Now\n"
            "\n"
            "- [x] Done\n"
            "## Later\n"
            "### Soon\n"
            "- [x] Done\n"
            "### Someday\n"
            "- [ ] Prune\n"
            "#### Notes\n"
            "## Waiting on\n"
            "### Nobody\n"
            "\n"
            "## Watching\n"
            "- Frost\n"
            "##Not a heading\n"
            "### Empty at the end\n"
            "## \n"))
        self.assertEqual(self.todo(), (
            "=== one ===\n"
            "## Later\n"
            "### Someday\n"
            "- [ ] Prune\n"
            "## Watching\n"
            "- Frost\n"
            "##Not a heading\n"))
        # A first-level heading ends the section above it and is itself kept.
        self.project("one", "## Now\n# Part two\n- [ ] Dig\n")
        self.assertEqual(self.todo(), "=== one ===\n# Part two\n- [ ] Dig\n")

    def test_todo_keeps_fenced_code_as_it_is(self):
        fence = (
            "```sh\n"
            "- [x] not an item\n"
            "\n"
            "## not a heading\n"
            "~~~\n"
            "``\n"
            "````  \n")
        tilde = (
            "~~~~\n"
            "```\n"
            "\n"
            "~~~\n"
            "~~~~~\n")
        self.project("one", "## Now\n\n" + fence + "\n## Later\n" + tilde + "\n## Watching\n- [x] Done\n  ```\n\n  gone\n  ```\n"
                     "- [ ] Open\n  ```\n\n  kept\n  ```\n")
        self.assertEqual(self.todo(), (
            "=== one ===\n## Now\n" + fence + "## Later\n" + tilde + "## Watching\n"
            "- [ ] Open\n  ```\n\n  kept\n  ```\n"))

    def test_todo_never_hides_work_after_a_fence_that_is_not_closed(self):
        tick, tilde = "```", "~~~"
        for fence in (tick, tilde):
            for pad in ("  ", "\t"):
                with self.subTest(fence=fence, pad=pad):
                    # A fence left open under a finished item goes with that item and no further.
                    self.project("one", f"## Work\n- [x] Done with notes\n{pad}{fence}\n{pad}some output\n\n"
                                        "- [ ] Open after an unclosed fence\n")
                    self.assertEqual(self.todo(), "=== one ===\n## Work\n- [ ] Open after an unclosed fence\n")
                    # A closing fence shorter than its opener closes nothing.
                    self.project("one", f"## Work\n- [x] Done\n{pad}{fence}{fence[0]}\n{pad}out\n{pad}{fence}\n"
                                        "- [ ] Open\n## Later\n- [ ] Another\n")
                    self.assertEqual(self.todo(), "=== one ===\n## Work\n- [ ] Open\n## Later\n- [ ] Another\n")
                    # Nor does a line that only starts like a fence open one.
                    self.project("one", f"## Work\n- [x] Fixed the parser\n{pad}{fence}tick{fence} was the culprit\n"
                                        "- [ ] Still to do\n## Later\n- [ ] Another\n")
                    self.assertEqual(self.todo(),
                                     "=== one ===\n## Work\n- [ ] Still to do\n## Later\n- [ ] Another\n")
                    # A fence under a finished item ends with the item, even when it closes further on.
                    self.project("one", f"- [x] Done\n{pad}{fence}\n- [ ] Open\n\n{pad}{fence}\n## Later\n- [x] Done\n")
                    self.assertEqual(self.todo(), f"=== one ===\n- [ ] Open\n{pad}{fence}\n")
                    # Under an open item or at the margin, a fence left open is text, and so is what follows.
                    self.project("one", f"## Now\n- [ ] Open\n{pad}{fence}\n{pad}out\n\n- [x] Done\n## Empty\n"
                                        f"## Later\n{fence}sh\n\n- [x] Done\n- [ ] Last\n")
                    self.assertEqual(self.todo(), f"=== one ===\n## Now\n- [ ] Open\n{pad}{fence}\n{pad}out\n"
                                                  f"## Later\n{fence}sh\n- [ ] Last\n")
        # A backtick after the opening run means the line opens nothing, so the blank line goes.
        self.project("one", "``` a`b\n\n```\n")
        self.assertEqual(self.todo(), "=== one ===\n``` a`b\n```\n")
        self.project("one", "~~~ a~b\n\n~~~\n")
        self.assertEqual(self.todo(), "=== one ===\n~~~ a~b\n\n~~~\n")
        # A fence left open at the end of one project does not reach into the next.
        self.project("a", "- [ ] First\n```\n")
        self.project("b", "\n- [x] Done\n\n- [ ] Second\n## Empty\n")
        self.project("one", "- [x] Done\n")
        self.assertEqual(self.todo(), "=== a ===\n- [ ] First\n```\n\n=== b ===\n- [ ] Second\n")

    def test_todo_is_quick_on_many_fences_that_never_close(self):
        # Searching the rest of the file for each closing line took minutes on files this size.
        # The helper stops a run after two minutes, far above what a loaded machine needs.
        count = 20000
        self.project("one", "```sh\n- [ ] x\n" * count)
        self.assertEqual(self.todo(), "=== one ===\n" + "```sh\n- [ ] x\n" * count)
        # Closing lines that are all too short for the openers above them.
        self.project("one", "````x\n" * count + "```\n- [ ] x\n" * count + "```\n\n```\n")
        self.assertEqual(self.todo(), "=== one ===\n" + "````x\n" * count + "```\n- [ ] x\n" * count + "```\n\n```\n")
        self.project("one", "~~~~\n" + "- [x] Done\n  ~~~ sh\n  ~~~~~~ sh\n" * count + "~~~\n\n~~~~\n")
        self.assertEqual(self.todo(), "=== one ===\n~~~~\n" + "- [x] Done\n  ~~~ sh\n  ~~~~~~ sh\n" * count
                         + "~~~\n\n~~~~\n")

    def test_todo_keeps_a_heading_above_what_is_left_after_a_dropped_heading(self):
        self.project("one", "## A\n- [x] done\n  ## inner\n- [ ] open\n## B\n- [x] done\n ## C\n- kept\n")
        self.assertEqual(self.todo(), "=== one ===\n## A\n- [ ] open\n## B\n- kept\n")

    @unittest.skipIf(os.geteuid() == 0, "root can read any file")
    def test_todo_fails_on_a_file_it_cannot_read(self):
        self.project("two", "- [ ] Second\n")
        (self.first / "projects/one/TODO.md").chmod(0)
        self.addCleanup((self.first / "projects/one/TODO.md").chmod, 0o644)
        for args in ((), ("--all",)):
            with self.subTest(args=args):
                failed = subprocess.run([TOOLKIT / "bin/todo", *args], cwd=self.first, env=self.env, text=True,
                                        capture_output=True, stdin=subprocess.DEVNULL)
                # --all ends with the status of sed, as it always has: 1 from BSD sed and 2 from GNU sed.
                self.assertIn(failed.returncode, (1, 2) if args else (1,))
                self.assertNotEqual(failed.stderr, "")
        self.assertEqual(self.todo("two"), "=== two ===\n- [ ] Second\n")

    def test_todo_shows_every_open_item_of_generated_files(self):
        pieces = ["- [ ] open", "- [x] done", "* [X] done", "1. [ ] numbered", "2) [x] numbered done", "- plain",
                  "text", "", "", "```", "```", "````", "```sh", "``` a`b", "~~~", "~~~~", "## Now", "### Sub",
                  "# Top", "  ## inner", "\\"]
        pads = ["", "", "", " ", "  ", "    ", "\t", "      "]
        choose = random.Random(20261224)
        shutil.rmtree(self.first / "projects/one")
        files = {}
        for number in range(300):
            lines = [choose.choice(pads) + choose.choice(pieces) + choose.choice(["", "", "\r"])
                     for _ in range(choose.randrange(1, 14))]
            files[f"p{number:03}"] = lines
            self.project(f"p{number:03}", "".join(line + "\n" for line in lines))
        shown = {}
        for block in self.todo().split("\n=== "):
            name, _, rest = block.removeprefix("=== ").partition(" ===\n")
            shown[name] = rest.split("\n")
        opened = re.compile(r"[ \t]*([-*+]|[0-9]+[.)])[ \t]+\[ \]")
        for name, lines in files.items():
            with self.subTest(lines=lines):
                rest = iter(lines)
                printed = [line for line in shown.get(name, []) if line]
                # What is printed is lines of the file, in the file's order.
                self.assertTrue(all(line in rest for line in printed), printed)
                self.assertEqual([line for line in lines if opened.match(line)],
                                 [line for line in printed if opened.match(line)])

    def test_todo_prints_nothing_for_a_project_with_no_open_work(self):
        self.project("one", "# One\n\n## Now\n\n- [x] Done\n\n## Later\n")
        self.assertEqual(self.todo(), "")
        self.assertEqual(self.todo("one"), "")
        self.assertEqual(self.todo("no such project"), "")
        self.assertEqual(self.todo("--all", "no such project"), "")
        # Emptied, empty and title-only projects leave no gap between the others.
        self.project("a", "- [ ] First\n")
        self.project("b", "")
        self.project("c", "# Title\n")
        self.project("d", "- [x] Done\n")
        self.project("e", "\n- [ ] Last\n\n")
        (self.first / "projects/f").mkdir()
        self.assertEqual(self.todo(), "=== a ===\n- [ ] First\n\n=== e ===\n- [ ] Last\n")
        shutil.rmtree(self.first / "projects")
        (self.first / "projects").mkdir()
        self.assertEqual(self.todo(), "")
        self.assertEqual(self.todo("--all"), "")

    def test_todo_reads_carriage_returns_and_odd_bytes_and_names(self):
        self.project("one", "# One\r\n\r\n## Now\r\n- [x] Done\r\n  note\r\n- [ ] Open\r\n## Later\r\n\r\n```\r\n\r\n```\r\n")
        self.assertEqual(self.todo().encode(), b"=== one ===\n## Now\r\n- [ ] Open\r\n## Later\r\n```\r\n\r\n```\r\n")
        (self.first / "projects/one/TODO.md").write_bytes(b"- [ ] caf\xe9\n- [x] \xff\n")
        shown = subprocess.run([TOOLKIT / "bin/todo"], cwd=self.first, env=self.env, capture_output=True,
                               stdin=subprocess.DEVNULL, check=True)
        self.assertEqual((shown.stdout, shown.stderr), (b"=== one ===\n- [ ] caf\xe9\n", b""))
        shutil.rmtree(self.first / "projects/one")
        for name in ("-n", "two words", "new\nline", "a=b", "--all"):
            self.project(name, f"# Title\n\n- [ ] In {name}\n- [x] Done\n")
        self.assertEqual(self.todo(), (
            "=== --all ===\n- [ ] In --all\n\n=== -n ===\n- [ ] In -n\n\n=== a=b ===\n- [ ] In a=b\n\n"
            "=== new\nline ===\n- [ ] In new\nline\n\n=== two words ===\n- [ ] In two words\n"))
        self.assertEqual(self.todo("o w"), "=== two words ===\n- [ ] In two words\n")
        self.assertEqual(self.todo("w\nl"), "=== new\nline ===\n- [ ] In new\nline\n")
        self.assertEqual(self.todo("--", "--all"), "=== --all ===\n- [ ] In --all\n")

    def test_todo_all_prints_each_file_whole(self):
        files = {
            "-dash": "# Dash\n\n## Now\n\n- [x] Done\n  note\n\n- [ ] Open\n\n## Later\n",
            "empty": "",
            "one": "Not a title\n# One\n\n```\n\n```\n- [X] Done\r\n",
            "title": "# Title\n",
            "two words": "\n# Two\n- [x] Done\n",
        }
        for name, text in files.items():
            self.project(name, text)
        (self.first / "projects/no file").mkdir()

        def whole(*names):
            # What todo printed before it had a compact form.
            return "".join(f"\n=== {name} ===\n" + (files[name].split("\n", 1)[1] if files[name].startswith("# ")
                                                    else files[name]) for name in names)

        self.assertEqual(self.todo("--all").encode(), whole(*files).encode())
        self.assertEqual(self.todo("--all", "--all"), whole(*files))
        for args in (("--all", "o"), ("o", "--all"), ("--all", "--", "o")):
            with self.subTest(args=args):
                self.assertEqual(self.todo(*args), whole("one", "two words"))
        # After -- a second --all is one text too many.
        self.assertIn("usage: todo", self.todo("--", "o", "--all", status=2))
        self.assertEqual(self.todo("--all", "--", "-dash"), whole("-dash"))
        self.assertEqual(self.todo("--", "-dash"), "=== -dash ===\n## Now\n- [ ] Open\n")
        self.assertEqual(self.todo("--", "o"),
                         "=== one ===\nNot a title\n# One\n```\n\n```\n\n=== two words ===\n# Two\n")
        through_quire = self.run_quire(TOOLKIT, self.first, "todo", "one", "--all")
        self.assertEqual((through_quire.returncode, through_quire.stdout), (0, whole("one").replace("\r\n", "\n")))

    def test_todo_refuses_arguments_it_does_not_know(self):
        for args in (("one", "two"), ("--all", "one", "two"), ("-a",), ("--al",), ("--all=yes",), ("--help",),
                     ("-old",), ("--", "one", "two"), ("--", "--", "one"), ("one", "")):
            with self.subTest(args=args):
                self.assertEqual(self.todo(*args, status=2), "usage: todo [--all] [--] [project]\n")
        # A single dash and an empty text are project texts, and -- may stand alone.
        self.project("-", "- [ ] In a dash\n")
        self.assertEqual(self.todo("-"), "=== - ===\n- [ ] In a dash\n")
        self.assertEqual(self.todo(""), self.todo())
        self.assertEqual(self.todo("--"), self.todo())
        self.assertEqual(self.todo("--", ""), self.todo())
        helped = self.run_quire(TOOLKIT, self.first, "help")
        self.assertIn("garden todo [--all] [--] [name]  List open work", helped.stdout)

    def test_separate_prompt_caches(self):
        for root in self.first, self.second:
            self.command(self.base, sys.executable, "-B", TOOLKIT / "prompt/refresh.py", root)
            self.assertFalse((root / ".cache").exists())
        # One directory for each journal, named by the digest of its path.
        caches = self.base / "caches/quire"
        self.assertEqual(sorted(path.name for path in caches.iterdir()), sorted(
            hashlib.sha256(os.fsencode(os.path.realpath(root))).hexdigest() for root in (self.first, self.second)))
        for cache in caches.iterdir():
            self.assertTrue((cache / "counts").is_file())
        output = self.shell("""
            quire_add garden --prompt
            quire_add "my trips" --as travel --prompt
            source "$1/shell.sh"
            quire_add garden --prompt
            cd /
            travel now
            printf '%s' "$QUIRE_PROMPT"
        """)
        self.assertEqual(output, "my trips\n[gdn 1 !] [trv 1 !] ")


if __name__ == "__main__":
    unittest.main()
