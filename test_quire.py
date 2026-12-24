"""Exercise the shared toolkit against journals containing only notes and config."""

from pathlib import Path
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

TOOLKIT = Path(__file__).resolve().parent


class QuireTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="quire tests ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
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

    def shell(self, script):
        return self.command(self.base, "bash", "--norc", "-c", """
            set -eu
            source "$1/shell.sh"
        """ + script, "test", TOOLKIT)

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
        self.assertEqual(self.command(self.second, "git", "config", "--get", "core.hooksPath").strip(),
                         str(TOOLKIT / "journal-hooks"))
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
            quire_add garden --watch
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
            "Watcher startup needs setsid and ~/.venv/default/bin/python",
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
        self.assertEqual(output, "\n=== one ===\n- [ ] Visit garden\n1. [one] Visit garden\n[gdn 1 !] ")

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
                output = self.listing("todo", path)
                self.assertIn("\n=== -old ===\n- [ ] Old task\n", output)
                self.assertIn(f"\n=== {crafted} ===\n- [ ] Crafted task\n", output)
                self.assertIn("\n=== one ===\n- [ ] Visit garden\n", output)
                self.assertNotIn("decoy", output)
                self.assertEqual(list(self.first.rglob("PWNED")), [])
                self.assertEqual(self.listing("todo", path, "-old"),
                                 "\n=== -old ===\n- [ ] Old task\n")
                self.assertEqual(self.listing("todo", path, "-e"),
                                 f"\n=== {crafted} ===\n- [ ] Crafted task\n")
        for label, path in self.tool_variants("awk", "gawk"):
            with self.subTest(awk=label):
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

    def test_separate_prompt_caches(self):
        for root in self.first, self.second:
            self.command(self.base, sys.executable, "-B", TOOLKIT / "prompt/refresh.py", root)
            self.assertTrue((root / ".cache/quire/counts").is_file())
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
