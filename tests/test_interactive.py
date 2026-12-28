"""Start an interactive Bash on a pseudo-terminal that reads a startup file."""

import hashlib
import os
import pty
import re
import select
import signal
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from pathlib import Path

TOOLKIT = Path(__file__).resolve().parents[1]
PROMPT = "ready> "
SECONDS = 30


class InteractiveShellTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="quire interactive ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        # Nothing of the user's is passed on: no startup files, Readline
        # settings, Git configuration or prompt variables. Readline stays on,
        # as in a live shell, without the escape codes of bracketed paste.
        inputrc = self.base / "inputrc"
        inputrc.write_text("set enable-bracketed-paste off\n")
        self.env = {"HOME": str(self.home), "PATH": os.environ["PATH"], "TERM": "dumb",
                    "LC_ALL": "C", "TMPDIR": str(self.base), "INPUTRC": str(inputrc),
                    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_AUTHOR_NAME": "Test", "GIT_COMMITTER_NAME": "Test",
                    "GIT_AUTHOR_EMAIL": "test@example.org",
                    "GIT_COMMITTER_EMAIL": "test@example.org"}
        self.transcript = b""

    def create(self, name, label):
        root = self.base / name
        (root / "projects/one").mkdir(parents=True)
        (root / "projects/one/TODO.md").write_text("- [ ] Visit\n")
        (root / "NOW.md").write_text(f"focus of {label}\n")
        (root / "inbox.md").write_text("# Inbox\n")
        (root / "quire.toml").write_text(f'[{label}]\nvisibility="always"\n')
        self.run_in(root, "git", "init", "-q")
        self.run_in(root, "git", "add", ".")
        self.refresh(root)
        # The cache is under the test's HOME, which has no XDG_CACHE_HOME.
        name = hashlib.sha256(os.fsencode(os.path.realpath(root))).hexdigest()
        self.assertTrue((self.home / ".cache/quire" / name / "counts").is_file())
        self.assertFalse((root / ".cache").exists())
        return root

    def run_in(self, root, *args):
        subprocess.run(args, cwd=root, env=self.env, check=True, capture_output=True, timeout=SECONDS)

    def refresh(self, root):
        """Commit the tracked notes, so no dirty mark appears, and write the cache."""
        self.run_in(root, "git", "commit", "-qam", "Notes")
        self.run_in(root, sys.executable, "-B", TOOLKIT / "prompt/refresh.py", root)

    def start(self, rcfile, columns=None):
        pid, fd = pty.fork()
        if pid == 0:
            try:
                if columns:
                    termios.tcsetwinsize(0, (24, columns))
                os.chdir(self.home)
                os.execvpe("bash", ["bash", "--noprofile", "--rcfile", str(rcfile), "-i"], self.env)
            finally:
                os._exit(127)
        self.pid, self.fd, self.reaped = pid, fd, False
        self.addCleanup(self.stop)
        self.deadline = time.monotonic() + SECONDS

    def stop(self):
        """End the shell on every path. A reaped process id may belong to another process."""
        if not self.reaped:
            # The shell leads its own session and process group. A command
            # it is waiting for has the terminal's foreground group instead.
            groups = {self.pid}
            try:
                groups.add(os.tcgetpgrp(self.fd))
            except OSError:
                pass
            for group in groups - {0, os.getpgrp()}:
                try:
                    os.killpg(group, signal.SIGKILL)
                except OSError:
                    pass
        # Close the terminal before waiting. On macOS a session leader does
        # not finish exiting while its terminal still holds unread output.
        os.close(self.fd)
        if not self.reaped:
            os.waitpid(self.pid, 0)

    def text(self):
        return self.transcript.decode(errors="replace").replace("\r", "")

    def read(self):
        """Add the next output to the transcript. False means the shell closed the terminal."""
        remaining = self.deadline - time.monotonic()
        if remaining <= 0 or not select.select([self.fd], [], [], remaining)[0]:
            self.fail("Timed out. The terminal showed:\n" + self.text())
        try:
            data = os.read(self.fd, 4096)
        except OSError:  # Linux reports the closed terminal as an error
            return False
        self.transcript += data
        return bool(data)

    def wait_for_prompts(self, count):
        while self.text().count(PROMPT) < count:
            if not self.read():
                self.fail("The shell exited early. The terminal showed:\n" + self.text())

    def exit_status(self):
        while self.read():
            pass
        while time.monotonic() < self.deadline:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                self.reaped = True
                return os.waitstatus_to_exitcode(status)
            time.sleep(0.01)
        self.fail("The shell did not exit. The terminal showed:\n" + self.text())

    def test_coloured_checks_on_first_line_during_history_and_resize(self):
        root = self.create("garden", "gdn")
        counts, = (self.home / ".cache/quire").glob("*/counts")
        row = f"{root}\talways\tgdn\t1\t0\t-\t9999999999\t-\t0\t{root}\t0"
        counts.write_text(row + "\thomebrew:3 services:2\tv1 brew:i:3 svc:c:2\n")

        self.env["TERM"] = "xterm-256color"
        rcfile = self.base / "bashrc"
        rcfile.write_text(f"""
set -o emacs
shopt -s checkwinsize
unset PROMPT_COMMAND
left='(main) ~/src/garden '
PS1='${{left}}${{QUIRE_PROMPT}}${{QUIRE_CHECKS_PROMPT}}\\n(ins) $ '
QUIRE_PROMPT_CHECKS=separate
QUIRE_CHECKS_COLOR=1
source '{TOOLKIT}/shell.sh'
quire_add '{root}' --prompt
align_checks() {{ quire_checks_right "${{#left}}"; }}
PROMPT_COMMAND+=(align_checks)
""")
        self.start(rcfile, columns=80)

        def receive(marker):
            while marker not in self.transcript:
                if not self.read():
                    self.fail("Shell exited early. The terminal showed:\n" + self.text())
            output, self.transcript = self.transcript, b""
            return output.decode()

        def draw(columns, healthy=False):
            # Match the physical rows. SGR takes no columns. A misplaced
            # Readline marker, extra wrapping or cursor movement fails here.
            left = "(main) ~/src/garden [gdn 1] "
            colour = "\x1b[36mbrew:3\x1b[0m \x1b[1;31msvc:2\x1b[0m"
            pad = columns - 1 - len(left) - len("brew:3 svc:2")
            top = left if healthy else left + " " * pad + colour
            output = receive(b"\n(ins) $ ")
            self.assertRegex(output, r"(?:^|\n)" + re.escape(top) + r"\r*\n\(ins\) \$ $")
            return output.replace("\r", "")

        draw(80)
        # Recall a command that wrapped. Wait until the end is on screen
        # before resizing. SIGWINCH can redraw the input prompt on its own.
        value = "a" * 92 + "Z"
        os.write(self.fd, f"printf '<%s>\\n' {value}\r".encode())
        self.assertIn(f"\n<{value}>\n", draw(80))
        os.write(self.fd, b"\x1b[A")
        receive(b"Z")
        termios.tcsetwinsize(self.fd, (24, 48))
        os.write(self.fd, b"\x1b[DB\r")
        self.assertIn(f"\n<{value[:-1]}BZ>\n", draw(48))

        counts.write_text(row + "\n")
        os.write(self.fd, b"\r")
        draw(48, healthy=True)
        os.write(self.fd, b"exit\r")
        self.assertEqual(self.exit_status(), 0)

    def test_startup_file_registers_journals_and_badges(self):
        garden = self.create("garden", "gdn")
        trips = self.create("my trips", "trv")
        rcfile = self.base / "bashrc"
        # Bash may also read a system-wide startup file first. This one sets
        # everything the assertions depend on.
        rcfile.write_text(f"""
PS1='{PROMPT}'
existing_hook() {{ printf 'hook %s\\n' "$((++hook_runs))"; }}
PROMPT_COMMAND='existing_hook'
source '{TOOLKIT}/shell.sh'
quire_add '{trips}' --as travel --prompt
quire_add '{garden}' --prompt
""")
        self.start(rcfile)
        self.wait_for_prompts(1)
        commands = ["garden now", "travel now", "type -t garden travel"]
        for number, command in enumerate(commands, 2):
            os.write(self.fd, command.encode() + b"\n")
            self.wait_for_prompts(number)
            if number == 2:
                # Only Quire's hook rereads the caches. Without it the next
                # prompts would repeat the badges drawn at registration.
                (garden / "projects/one/TODO.md").write_text("- [ ] Visit\n- [ ] Return\n")
                self.refresh(garden)
        os.write(self.fd, b"exit\n")
        status = self.exit_status()
        text = self.text()
        self.assertEqual(status, 0, text)

        # Each prompt follows a run of the earlier hook and shows the badges
        # in registration order, which here differs from alphabetical order.
        # The second task appears in the prompts drawn after the refresh.
        badges = ["[trv 1] [gdn 1] "] * 2 + ["[trv 1] [gdn 2] "] * 2
        drawn = re.findall(r"^(.*)" + re.escape(PROMPT), text, re.MULTILINE)
        self.assertEqual(drawn, badges, text)
        for run, shown in enumerate(badges, 1):
            self.assertIn(f"hook {run}\n{shown}{PROMPT}", text)
        self.assertNotIn("hook 5", text)
        # The terminal can echo typed text twice when it arrives before
        # Readline is ready, so only what each command printed is compared.
        outputs = re.split(r"hook \d+\n.*" + re.escape(PROMPT), text)[1:]
        self.assertEqual(len(outputs), 4, text)
        for output, printed in zip(outputs, ["focus of gdn\n", "focus of trv\n",
                                             "function\nfunction\n", "exit\n"]):
            self.assertTrue(output.endswith("\n" + printed), text)
        self.assertEqual(text.count("focus of"), 2, text)


if __name__ == "__main__":
    unittest.main()
