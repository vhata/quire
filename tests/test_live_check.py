"""Run the live check against stand-ins for td, gh and the agent.

Nothing here reaches a tracker or starts a real agent. The stand-ins sit
alone on PATH with Bash, Git, dirname and a SHA-256 tool, so a tool that is installed on
this machine cannot be found by mistake.
"""

import contextlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

TOOLKIT = Path(__file__).resolve().parents[1]
SCRIPT = TOOLKIT / "tools/live_check.py"
sys.dont_write_bytecode = True
sys.path.insert(0, str(TOOLKIT / "tools"))
import live_check  # noqa: E402

# Built at run time, and never expected in the output.
PLANT = "Planted private title " + "7f3a"
FILTER = "Private filter " + "91c"
REPOSITORY = "private-owner/private-repo"
CODE = "ZQ_PRIVATE_" + "PROJECT_NAME"
FAKE = r"""#!/bin/sh
# Stands in for td and gh. Its answers are the files beside its log.
name=${0##*/}
dir=${0%/*}/../fake
printf '%s\n' "$*" >> "$dir/$name.log"
printf '%s\n' "HOME=$HOME" "XDG_CACHE_HOME=${XDG_CACHE_HOME-}" "XDG_STATE_HOME=${XDG_STATE_HOME-}" > "$dir/$name.env"
if [ "$1" = --version ]; then
    /bin/cat "$dir/$name.version"
    exit 0
fi
# Leave something behind, as the real tools do.
for home in "${XDG_CACHE_HOME-}" "${XDG_STATE_HOME-}"; do
    if [ -n "$home" ]; then /bin/mkdir -p "$home/$name" && : > "$home/$name/touched"; fi
done
calls=0
if [ -f "$dir/$name.calls" ]; then read -r calls < "$dir/$name.calls"; fi
calls=$((calls + 1))
echo "$calls" > "$dir/$name.calls"
if [ -f "$dir/$name.sleep" ] || [ -f "$dir/$name.sleep.$calls" ]; then
    echo "$$" > "$dir/$name.pid"
    exec /bin/sleep 5
fi
out=$dir/$name.out
if [ -f "$out.$calls" ]; then out=$out.$calls; fi
if [ -f "$dir/$name.err" ]; then /bin/cat "$dir/$name.err" >&2; fi
if [ -f "$out" ]; then /bin/cat "$out"; fi
status=0
if [ -f "$dir/$name.exit" ]; then read -r status < "$dir/$name.exit"; fi
exit "$status"
"""
AGENT = r"""#!/bin/sh
# Stands in for an agent: records how it was started, then follows its mode.
dir=${0%/*}/../fake
printf '%s\n' "$#" "${1-}" "$(pwd -P)" "$$" > "$dir/agent.started"
mode=wait
if [ -f "$dir/agent.mode" ]; then read -r mode < "$dir/agent.mode"; fi
if [ "$mode" != silent ] && [ "$mode" != deaf ]; then /bin/cat "$dir/agent.says"; fi
case $mode in
    wait|silent) exec /bin/sleep 60 ;;
    deaf) trap '' HUP; exec /bin/sleep 60 ;;
    stubborn) trap '' TERM HUP; while :; do /bin/sleep 1; done ;;
    *) exit "$mode" ;;
esac
"""


def tasks(count):
    return json.dumps({"results": [{"id": str(n), "content": PLANT} for n in range(count)],
                       "nextCursor": None}, indent=1)


def held(directory, text):
    """The files under a directory that hold some text."""
    return [str(path) for path in directory.rglob("*")
            if path.is_file() and not path.is_symlink() and text.encode() in path.read_bytes()]


def issues(count, incomplete=False):
    return json.dumps({"total_count": count, "incomplete_results": incomplete,
                       "items": [{"title": PLANT}]})


class LiveCheckTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="quire live ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.bin, self.fake, self.home, self.tmp = (self.base / name for name in ("bin", "fake", "home", "tmp"))
        for directory in (self.bin, self.fake, self.home, self.tmp):
            directory.mkdir()
        for tool in ("bash", "git", "dirname"):
            (self.bin / tool).symlink_to(shutil.which(tool))
        # The prompt names its cache with whichever of these there is.
        digest = next(tool for tool in ("sha256sum", "shasum") if shutil.which(tool))
        (self.bin / digest).symlink_to(shutil.which(digest))
        for tool in ("td", "gh"):
            (self.bin / tool).write_text(FAKE)
            (self.bin / tool).chmod(0o700)
        (self.bin / "agent").write_text(AGENT)
        (self.bin / "agent").chmod(0o700)
        self.answer("td.version", "8.0.2\n")
        self.answer("gh.version", "gh version 2.108.0 (2026-12-16)\n")
        self.answer("td.out", tasks(2))
        self.answer("gh.out", issues(3))
        self.answer("agent.says", PLANT + "\n")
        self.asana = self.base / "asana"
        self.asana.write_text(f"overdue=4\nchecked={int(time.time())}\n")
        self.env = {"HOME": str(self.home), "PATH": str(self.bin), "TMPDIR": str(self.tmp), "LC_ALL": "C"}
        self.source = self.listing(TOOLKIT / "tools") + self.listing(TOOLKIT / "prompt")

    def answer(self, name, text):
        (self.fake / name).write_text(text)

    def listing(self, directory):
        return sorted(str(path) for path in directory.rglob("*"))

    def check(self, *args, status=0):
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), *args], env=self.env, cwd=self.base,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        output = result.stdout + result.stderr
        # Nothing of the trackers' or the caller's reaches the output.
        for private in (PLANT, FILTER, REPOSITORY, CODE, str(self.home)):
            self.assertNotIn(private, output)
        self.assertNotIn("Traceback", output)
        self.assertEqual(result.returncode, status, output)
        # One new directory under TMPDIR, and nothing else anywhere.
        made = list(self.tmp.iterdir())
        self.assertEqual(len(made), 1, made)
        self.assertTrue(made[0].name.startswith("quire-live-check."))
        self.assertIn(f"The journal is at {made[0] / 'livecheck'}.", output)
        self.assertTrue((made[0] / "livecheck/inbox.md").is_file())
        self.assertIn("Result: ", output)
        # What is left behind names no filter or repository and holds no
        # copy of the Asana file.
        for private in (PLANT, FILTER, REPOSITORY, self.asana.read_text()):
            self.assertEqual(held(made[0], private), [])
        for removed in ("livecheck/quire.toml", "guard/td", "guard/gh"):
            self.assertFalse((made[0] / removed).exists(), removed)
        # The worker's cache is in the check's directory and not the journal.
        self.assertEqual(list(made[0].rglob("asana")) + list(made[0].rglob("tracker-*")), [])
        self.assertFalse((made[0] / "livecheck/.cache").exists())
        self.assertIn("were removed. Everything else was left.", output)
        self.assertEqual(self.listing(self.home), [])
        self.assertEqual(sorted(path.name for path in self.base.iterdir()), ["asana", "bin", "fake", "home", "tmp"])
        self.assertEqual(self.listing(TOOLKIT / "tools") + self.listing(TOOLKIT / "prompt"), self.source)
        self.made = made[0]
        return output

    def statuses(self, output):
        return dict(line.split(": ") for line in output.splitlines()
                    if line.endswith((": passed", ": failed", ": skipped")))

    def log(self, tool):
        path = self.fake / f"{tool}.log"
        return path.read_text().splitlines() if path.exists() else []

    def test_full_pass_prints_counts_and_runs_only_the_reads(self):
        output = self.check("--todoist", FILTER, "--issues", REPOSITORY, "--asana", str(self.asana),
                            "--start-agent", "--agent", "agent")
        self.assertEqual(self.statuses(output), dict.fromkeys(
            ("todoist read", "github read", "asana file", "todoist badge", "github badge", "asana badge",
             "agent start"), "passed"))
        self.assertIn("Result: 7 passed, 0 failed, 0 skipped.", output)
        self.assertIn("A full pass", output)
        self.assertNotIn("Not a full pass", output)
        for expected in ("td 8.0.2", "gh 2.108.0", "2 tasks", "3 issues", "4 overdue; fresh",
                         "the prompt shows `t2`", "the prompt shows `i3`", "the prompt shows `a4`"):
            self.assertIn(expected, output)
        # The probe and the worker each ran the worker's read, and nothing else.
        read = f"filter view {FILTER} --all --json"
        self.assertEqual(sorted(set(self.log("td"))), sorted({"--version", read}))
        self.assertEqual(self.log("td").count(read), 2)
        search = f"api -X GET search/issues -f q=repo:{REPOSITORY} is:issue is:open assignee:@me -f per_page=1"
        self.assertEqual(sorted(set(self.log("gh"))), sorted({"--version", search}))
        self.assertEqual(self.log("gh").count(search), 2)
        # The tools kept the caller's home and wrote under the new directory.
        for tool in ("td", "gh"):
            env = dict(line.split("=", 1) for line in (self.fake / f"{tool}.env").read_text().splitlines())
            self.assertEqual(env["HOME"], str(self.home))
            self.assertEqual(env["XDG_CACHE_HOME"], str(self.made / "xdg/cache"))
            self.assertEqual(env["XDG_STATE_HOME"], str(self.made / "xdg/state"))
            self.assertTrue((self.made / "xdg/cache" / tool / "touched").is_file())

    def test_defaults_name_no_filter_and_a_public_repository(self):
        output = self.check()
        self.assertEqual(self.statuses(output), {
            "todoist read": "passed", "github read": "passed", "asana file": "skipped",
            "todoist badge": "skipped", "github badge": "passed", "asana badge": "skipped",
            "agent start": "skipped"})
        self.assertIn("Result: 3 passed, 0 failed, 4 skipped.", output)
        self.assertIn("Not a full pass. Skipped: asana file, todoist badge, asana badge, agent start.", output)
        self.assertNotIn("A full pass", output)
        self.assertEqual(sorted(set(self.log("td"))), ["--version", "inbox --all --json"])
        self.assertIn("-f q=repo:cli/cli is:issue is:open assignee:@me -f per_page=1", self.log("gh")[-1])

    def test_missing_tools_are_skipped_and_the_rest_runs(self):
        (self.bin / "td").unlink()
        output = self.check("--todoist", FILTER, "--asana", str(self.asana))
        statuses = self.statuses(output)
        self.assertEqual(statuses["todoist read"], "skipped")
        self.assertEqual(statuses["todoist badge"], "skipped")
        self.assertEqual((statuses["github read"], statuses["github badge"], statuses["asana badge"]),
                         ("passed",) * 3)
        self.assertIn("td is not on PATH. Install it, run `td auth login`", output)
        self.assertIn("Not a full pass. Skipped: todoist read, todoist badge, agent start.", output)
        (self.bin / "gh").unlink()
        shutil.rmtree(self.made)
        output = self.check("--agent", "no-such-agent", "--start-agent")
        self.assertEqual(set(self.statuses(output).values()), {"skipped"})
        self.assertIn("gh is not on PATH. Install it, run `gh auth login`", output)
        self.assertIn("no-such-agent is not on PATH", output)
        self.assertIn("Result: 0 passed, 0 failed, 7 skipped.", output)

    def test_signed_out_tools_are_skipped_with_the_command_to_run(self):
        self.answer("td.exit", "1\n")
        self.answer("td.err", json.dumps({"error": {"code": "NO_TOKEN", "message": PLANT}}) + "\n")
        self.answer("gh.exit", "4\n")
        self.answer("gh.err", f"To get started with GitHub CLI, please run:  gh auth login\n{PLANT}\n")
        output = self.check("--todoist", FILTER)
        statuses = self.statuses(output)
        self.assertEqual({statuses[name] for name in ("todoist read", "todoist badge", "github read",
                                                      "github badge")}, {"skipped"})
        self.assertIn("td is not signed in (td error NO_TOKEN). Run `td auth login`", output)
        self.assertIn("gh is not signed in (exit status 4). Run `gh auth login`", output)
        self.assertIn("Not a full pass", output)
        shutil.rmtree(self.made)
        self.answer("gh.exit", "1\n")
        self.answer("gh.err", f"gh: Bad credentials (HTTP 401)\n{PLANT}\n")
        self.assertIn("gh is not signed in (HTTP 401).", self.check())

    def test_answers_that_do_not_parse_fail_and_are_described_by_shape(self):
        self.answer("td.out", f"{PLANT}\nnot JSON\n")
        self.answer("gh.out", issues(3, incomplete=True))
        output = self.check("--todoist", FILTER, status=1)
        statuses = self.statuses(output)
        self.assertEqual((statuses["todoist read"], statuses["github read"]), ("failed", "failed"))
        self.assertEqual((statuses["todoist badge"], statuses["github badge"]), ("skipped", "skipped"))
        self.assertIn("reason: the answer did not parse (JSONDecodeError)", output)
        self.assertIn("standard output: 36 bytes in 2 lines, not JSON", output)
        self.assertIn("reason: the answer did not parse (ValueError)", output)
        self.assertIn("a JSON object with 3 keys", output)
        self.assertIn("Failed: todoist read, github read.", output)
        # The worker was not asked to count what the probe could not read.
        self.assertEqual(self.log("td").count(f"filter view {FILTER} --all --json"), 1)
        for answer in (json.dumps({"results": [{"id": "1", "content": PLANT}], "nextCursor": "more"}),
                       json.dumps({"results": [{"content": PLANT}]}), json.dumps([PLANT]), ""):
            with self.subTest(answer=len(answer)):
                shutil.rmtree(self.made)
                self.answer("td.out", answer)
                self.answer("gh.out", issues(0))
                output = self.check(status=1)
                self.assertEqual(self.statuses(output)["todoist read"], "failed")
                self.assertEqual(self.statuses(output)["github badge"], "passed")
                self.assertIn("the prompt shows no tracker count", output)

    def test_refused_requests_fail_with_a_reason_class(self):
        self.answer("td.exit", "1\n")
        self.answer("td.err", json.dumps({"error": {"code": "FILTER_NOT_FOUND", "message": PLANT}}) + "\n")
        self.answer("gh.exit", "1\n")
        self.answer("gh.out", json.dumps({"message": PLANT}))
        self.answer("gh.err", f"gh: {PLANT} (HTTP 422)\n")
        output = self.check("--todoist", FILTER, status=1)
        self.assertIn("reason: td error FILTER_NOT_FOUND", output)
        self.assertIn("reason: HTTP 422", output)
        self.assertEqual(self.statuses(output)["github read"], "failed")
        shutil.rmtree(self.made)
        # An error that names no code is reported by its exit status alone.
        self.answer("td.err", PLANT + "\n")
        self.answer("td.exit", "7\n")
        self.assertIn("reason: exit status 7", self.check(status=1))

    def test_prompt_that_disagrees_with_the_read_fails(self):
        # The second call is the worker's.
        self.answer("td.out.2", tasks(5))
        output = self.check("--todoist", FILTER, status=1)
        self.assertEqual(self.statuses(output)["todoist read"], "passed")
        self.assertEqual(self.statuses(output)["todoist badge"], "failed")
        self.assertIn("reason: the prompt shows `t5` where the read gave `t2`", output)
        shutil.rmtree(self.made)
        # A worker that cannot count shows a question mark.
        self.answer("td.out.2", "")
        self.answer("td.calls", "0\n")
        self.assertIn("reason: the prompt shows `t?` where the read gave `t2`",
                      self.check("--todoist", FILTER, status=1))

    def test_asana_file_is_copied_and_read_as_the_worker_reads_it(self):
        self.asana.write_text(f"overdue=2\nchecked={int(time.time()) - 7200}\n")
        output = self.check("--asana", str(self.asana))
        self.assertIn("2 overdue; older than 20 minutes", output)
        self.assertIn("the prompt shows `a2~`", output)
        for text in (f"{PLANT}\n", f"overdue={PLANT}\nchecked=1\n"):
            shutil.rmtree(self.made)
            self.asana.write_text(text)
            output = self.check("--asana", str(self.asana), status=1)
            self.assertEqual(self.statuses(output)["asana file"], "failed")
            self.assertEqual(self.statuses(output)["asana badge"], "skipped")
        shutil.rmtree(self.made)
        output = self.check("--asana", str(self.base / "absent"), status=1)
        self.assertIn("reason: the file could not be copied (FileNotFoundError)", output)

    def test_agent_is_not_started_without_the_flag(self):
        output = self.check("--agent", "agent")
        self.assertEqual(self.statuses(output)["agent start"], "skipped")
        self.assertIn("agent is on PATH and was not started, because a real agent can cost money.", output)
        self.assertIn("Pass --start-agent", output)
        self.assertFalse((self.fake / "agent.started").exists())
        self.assertFalse((self.made / "agent-record").exists())

    def test_agent_starts_in_the_journal_with_the_action_and_is_ended(self):
        output = self.check("--start-agent", "--agent", "agent")
        self.assertEqual(self.statuses(output)["agent start"], "passed")
        self.assertIn("agent through `livecheck triage`; ended by the check with SIGTERM", output)
        self.assertIn("exit: signal 15", output)
        self.assertIn("received the one argument `triage`: yes; started in the journal: yes; "
                      "Quire changed into it from another directory: yes", output)
        count, first, directory, pid = (self.fake / "agent.started").read_text().splitlines()
        self.assertEqual((count, first, directory), ("1", "triage", str(self.made / "livecheck")))
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid), 0)

    def test_agent_that_exits_fails_or_is_silent_is_reported(self):
        self.answer("agent.mode", "0\n")
        output = self.check("--start-agent", "--agent", "agent", "--action", "morning")
        self.assertEqual(self.statuses(output)["agent start"], "passed")
        self.assertIn("agent through `livecheck morning`; exited by itself", output)
        self.assertEqual((self.fake / "agent.started").read_text().splitlines()[1], "morning")
        shutil.rmtree(self.made)
        self.answer("agent.mode", "3\n")
        output = self.check("--start-agent", "--agent", "agent", status=1)
        self.assertIn("reason: the agent exited with status 3.", output)
        self.assertIn("Failed: agent start.", output)
        shutil.rmtree(self.made)
        self.answer("agent.mode", "silent\n")
        # Quire's own warning reaches the terminal first and is not the agent's.
        self.answer("gitconfig", f"[core]\n\thooksPath = {self.base / 'absent hooks'}\n")
        self.env["GIT_CONFIG_GLOBAL"] = str(self.fake / "gitconfig")
        output = self.check("--start-agent", "--agent", "agent", "--agent-seconds", "1", status=1)
        self.assertIn("reason: the agent wrote nothing to the terminal in 1 s", output)
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.fake / "agent.started").read_text().splitlines()[3]), 0)

    def test_filter_name_with_any_characters_reaches_the_worker(self):
        name = 'Private filter 91c \U0001f5c2 "quoted" back\\slash\ttab $HOME `x` \'single\''
        output = self.check("--todoist", name)
        self.assertEqual(self.statuses(output)["todoist badge"], "passed")
        self.assertIn("the prompt shows `t2`", output)
        self.assertEqual(self.log("td").count(f"filter view {name} --all --json"), 2)

    def test_error_codes_and_counts_of_the_wrong_kind_are_not_printed(self):
        self.answer("td.exit", "1\n")
        for code in (CODE, "no_token", ["NO_TOKEN"], PLANT):
            with self.subTest(code=code):
                self.answer("td.err", json.dumps({"error": {"code": code, "message": PLANT}}) + "\n")
                output = self.check(status=1)
                self.assertIn("todoist read: failed\n    reason: exit status 1\n", output)
                shutil.rmtree(self.made)
        (self.fake / "td.exit").unlink()
        (self.fake / "td.err").unlink()
        for total in (PLANT, "3", -1, True, 2.0, None, [3]):
            with self.subTest(total=total):
                self.answer("gh.out", json.dumps({"total_count": total, "incomplete_results": False}))
                output = self.check(status=1)
                self.assertIn("github read: failed\n    reason: the answer did not parse (ValueError)", output)
                self.assertEqual(self.statuses(output)["github badge"], "skipped")
                shutil.rmtree(self.made)

    def test_deeply_nested_answer_fails_with_a_summary(self):
        self.answer("td.out", "[" * 200000)
        self.answer("gh.err", "[" * 200000)
        self.answer("gh.exit", "1\n")
        output = self.check("--todoist", FILTER, status=1)
        self.assertIn("todoist read: failed\n    reason: the answer did not parse (RecursionError)", output)
        self.assertIn("200000 bytes in 1 lines, JSON nested too deeply to read", output)
        self.assertIn("github read: failed\n    reason: exit status 1", output)
        self.assertIn("Result: 0 passed, 2 failed, 5 skipped.", output)

    def test_missing_git_names_the_directory_already_made(self):
        (self.bin / "git").unlink()
        result = subprocess.run([sys.executable, "-B", str(SCRIPT)], env=self.env, capture_output=True,
                                text=True, timeout=60)
        self.assertEqual(result.returncode, 2, result.stderr)
        made = list(self.tmp.iterdir())
        self.assertEqual(len(made), 1)
        self.assertIn(f"No check ran. What was made is in {made[0]}.", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.log("td") + self.log("gh"), [])

    def test_interrupted_check_ends_the_agent_and_prints_the_summary(self):
        # The agent ignores the hangup it gets when its terminal closes.
        self.answer("agent.mode", "deaf\n")
        for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(signal=signum.name):
                started = self.fake / "agent.started"
                started.unlink(missing_ok=True)
                check = subprocess.Popen(
                    [sys.executable, "-B", str(SCRIPT), "--todoist", FILTER, "--asana", str(self.asana),
                     "--start-agent", "--agent", "agent", "--agent-seconds", "60"],
                    env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True)
                self.addCleanup(check.kill)
                limit = time.monotonic() + 60
                while not (started.exists() and len(started.read_text().splitlines()) == 4):
                    self.assertLess(time.monotonic(), limit)
                    self.assertIsNone(check.poll())
                    time.sleep(0.05)
                pid = int(started.read_text().splitlines()[3])
                time.sleep(0.3)
                os.kill(pid, 0)
                check.send_signal(signum)
                output = check.communicate(timeout=30)[0]
                self.assertEqual(check.returncode, 128 + signum, output)
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)
                self.assertNotIn("Traceback", output)
                self.assertNotIn("agent start:", output)
                self.assertIn("Result: 6 passed, 0 failed, 0 skipped.", output)
                self.assertIn(f"Not a full pass. The check stopped early: interrupted by {signum.name}. "
                              "Not reached: agent start.", output)
                self.assertNotIn("A full pass", output)
                made = list(self.tmp.iterdir())
                self.assertEqual(len(made), 1)
                self.assertIn(f"The journal is at {made[0] / 'livecheck'}.", output)
                for private in (FILTER, self.asana.read_text()):
                    self.assertEqual(held(made[0], private), [])
                    self.assertNotIn(private, output)
                shutil.rmtree(made[0])

    def test_interrupted_read_stops_with_a_summary(self):
        self.answer("td.sleep", "")
        check = subprocess.Popen([sys.executable, "-B", str(SCRIPT)], env=self.env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(check.kill)
        limit = time.monotonic() + 60
        while not (self.fake / "td.calls").exists():
            self.assertLess(time.monotonic(), limit)
            time.sleep(0.05)
        check.send_signal(signal.SIGINT)
        output = check.communicate(timeout=30)[0]
        self.assertEqual(check.returncode, 128 + signal.SIGINT, output)
        self.assertNotIn("Traceback", output)
        self.assertIn("Result: 0 passed, 0 failed, 0 skipped.", output)
        self.assertIn("interrupted by SIGINT. Not reached: todoist read, github read, asana file, todoist badge, "
                      "github badge, asana badge, agent start.", output)
        self.assertEqual(self.log("gh"), [])

    def test_interrupted_worker_leaves_no_tool_running(self):
        # The second call is the worker's, through the guard.
        self.answer("td.sleep.2", "")
        check = subprocess.Popen([sys.executable, "-B", str(SCRIPT), "--todoist", FILTER], env=self.env,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(check.kill)
        limit = time.monotonic() + 60
        while not ((self.fake / "td.pid").exists() and (self.fake / "td.pid").read_text().strip()):
            self.assertLess(time.monotonic(), limit)
            self.assertIsNone(check.poll())
            time.sleep(0.05)
        pid = int((self.fake / "td.pid").read_text())
        os.kill(pid, 0)
        check.send_signal(signal.SIGTERM)
        output = check.communicate(timeout=30)[0]
        self.assertEqual(check.returncode, 128 + signal.SIGTERM, output)
        limit = time.monotonic() + 2
        while True:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            self.assertLess(time.monotonic(), limit, "the tool outlived the check")
            time.sleep(0.05)
        self.assertIn("interrupted by SIGTERM. Not reached: todoist badge, github badge, asana badge, agent start.",
                      output)
        self.assertEqual(held(next(self.tmp.iterdir()), FILTER), [])

    def test_directory_that_path_cannot_name_stops_the_check(self):
        (self.tmp / "a:b").mkdir()
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "--todoist", FILTER],
                                env=dict(self.env, TMPDIR=str(self.tmp / "a:b")), capture_output=True, text=True,
                                timeout=60)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("so the guard scripts could not go on PATH. No check ran and nothing was left.",
                      result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(list((self.tmp / "a:b").iterdir()), [])
        self.assertEqual(self.log("td") + self.log("gh"), [])

    def test_agent_that_ignores_sigterm_is_killed_and_reported(self):
        self.answer("agent.mode", "stubborn\n")
        output = self.check("--start-agent", "--agent", "agent", "--exit-seconds", "1", status=1)
        self.assertIn("agent start: failed\n    reason: the agent did not exit when asked", output)
        self.assertIn("killed, because it was still running 1 s after SIGTERM", output)
        self.assertIn("exit: signal 9", output)
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.fake / "agent.started").read_text().splitlines()[3]), 0)

    def test_unexpected_error_keeps_the_summary_and_quotes_nothing(self):
        def fail(*_args):
            raise RuntimeError(PLANT)

        self.addCleanup(setattr, tempfile, "tempdir", tempfile.tempdir)
        handlers = {signum: signal.getsignal(signum) for signum in live_check.SIGNALS}
        with (mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(tempfile, "tempdir", None),
              mock.patch.object(live_check, "agent_start", fail),
              contextlib.redirect_stdout(io.StringIO()) as printed):
            status = live_check.main(["--todoist", FILTER, "--asana", str(self.asana)])
        output = printed.getvalue()
        self.assertEqual(status, 2)
        self.assertNotIn(PLANT, output)
        self.assertIn("Result: 6 passed, 0 failed, 0 skipped.", output)
        self.assertRegex(output, r"The check stopped early: an unexpected RuntimeError in fail "
                                 r"\(test_live_check.py line [0-9]+\)\. Not reached: agent start\.")
        made = list(self.tmp.iterdir())
        self.assertIn(f"The journal is at {made[0] / 'livecheck'}.", output)
        self.assertEqual(held(made[0], FILTER), [])
        self.assertEqual(handlers, {signum: signal.getsignal(signum) for signum in live_check.SIGNALS})

    def test_worker_that_asks_for_another_command_reaches_no_tracker(self):
        # A copy of the toolkit whose worker would add a task.
        copy = self.base / "toolkit"
        for name in ("bin", "prompt", "tools"):
            shutil.copytree(TOOLKIT / name, copy / name, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(TOOLKIT / "shell.sh", copy)
        worker = copy / "prompt/refresh.py"
        source = worker.read_text()
        read = '"td", "filter", "view", quire.todoist, "--all", "--json"'
        self.assertEqual(source.count(read), 1)
        worker.write_text(source.replace(read, '"td", "task", "add", quire.todoist'))
        result = subprocess.run([sys.executable, "-B", str(copy / "tools/live_check.py"), "--todoist", FILTER],
                                env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 1, output)
        # The check ran the read it holds, and the worker's command got no
        # further than the guard, so the prompt shows no count.
        self.assertIn("todoist read: passed", output)
        self.assertIn("todoist badge: failed\n    reason: the prompt shows `t?` where the read gave `t2`", output)
        self.assertEqual(self.log("td"), ["--version", f"filter view {FILTER} --all --json"])
        self.assertNotIn(FILTER, output)
        shutil.rmtree(copy)
        shutil.rmtree(next(self.tmp.iterdir()))

    def test_arguments_follow_the_rules_of_quire_toml(self):
        for args, message in ((("--todoist=-x",), "use a Todoist filter name or id"),
                              (("--issues", "no-slash"), "use owner/repo for issues"),
                              (("--agent-seconds", "0"), "must be at least 1"),
                              (("--exit-seconds", "0"), "must be at least 1"),
                              (("--action", "dump"), "invalid choice")):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, "-B", str(SCRIPT), *args], env=self.env,
                                        capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(list(self.tmp.iterdir()), [])
                self.assertEqual(self.log("td") + self.log("gh"), [])


class CommandTests(unittest.TestCase):
    """Only the worker's two reads can be started, and only on the stand-ins."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="quire live ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        (self.base / "bin").mkdir()
        (self.base / "fake").mkdir()
        for tool in ("td", "gh"):
            (self.base / "bin" / tool).write_text(FAKE)
            (self.base / "bin" / tool).chmod(0o700)
            (self.base / "fake" / f"{tool}.version").write_text("1.2.3\n")
        self.env = {"HOME": str(self.base), "PATH": str(self.base / "bin")}
        # Whatever a test does, a td or gh installed on this machine is out
        # of reach of this process and the ones it starts.
        patched = mock.patch.dict(os.environ, self.env, clear=True)
        patched.start()
        self.addCleanup(patched.stop)

    def read(self, tool, argv, count=live_check.inbox_count):
        report = live_check.Report()
        with contextlib.redirect_stdout(io.StringIO()) as output:
            number = live_check.tracker_read(report, "read", tool, argv, self.env, count, "a test", "tasks",
                                             "sign in")
        return number, report.results[0], output.getvalue()

    def log(self, tool):
        path = self.base / "fake" / f"{tool}.log"
        return path.read_text().splitlines() if path.exists() else []

    def worker_asks(self, **setting):
        """What the worker's code hands to its query function."""
        seen = []

        def record(*args):
            seen.append(list(args))
            raise live_check.Refused

        with self.assertRaises(live_check.Refused), live_check.worker_code(record):
            live_check.refresh.tracker_count(live_check.refresh.Quire("lc", self.base, "always", **setting))
        return seen

    def test_commands_are_the_ones_the_worker_runs(self):
        self.assertEqual(self.worker_asks(todoist="Some filter"), [live_check.todoist_argv("Some filter")])
        self.assertEqual(self.worker_asks(issues="owner/repo"), [live_check.github_argv("owner/repo")])
        self.assertEqual(live_check.todoist_argv("Some filter"),
                         ["td", "filter", "view", "Some filter", "--all", "--json"])
        self.assertEqual(live_check.github_argv("owner/repo"),
                         ["gh", "api", "-X", "GET", "search/issues", "-f",
                          "q=repo:owner/repo is:issue is:open assignee:@me", "-f", "per_page=1"])
        for argv in (live_check.todoist_argv("Some filter"), live_check.github_argv("owner/repo"),
                     ["td", "inbox", "--all", "--json"]):
            self.assertTrue(live_check.read_only(argv), argv)
        # The worker's own functions are back in place, and nothing ran.
        self.assertEqual(live_check.refresh.query.__name__, "query")
        self.assertIs(live_check.refresh.subprocess, subprocess)
        self.assertEqual(self.log("td") + self.log("gh"), [])

    def test_other_commands_are_not_run(self):
        for argv in (["td", "task", "add", "x"], ["td", "filter", "delete", "x", "--all", "--json"],
                     ["td", "filter", "view", "--yes", "--all", "--json"], ["td", "inbox", "--all"],
                     ["gh", "api", "-X", "POST", "search/issues", "-f", "q=x", "-f", "per_page=1"],
                     ["gh", "api", "-X", "GET", "repos/o/r/issues", "-f", "q=x", "-f", "per_page=1"],
                     ["gh", "issue", "close", "1"], ["td"], []):
            with self.subTest(argv=argv):
                self.assertFalse(live_check.read_only(argv))
                self.assertIn("so it was not run", live_check.run_read(argv, self.env).problem)
        number, result, output = self.read("td", ["td", "task", "add", PLANT])
        self.assertIsNone(number)
        self.assertEqual(result.status, "failed")
        self.assertIn("is not one of the worker's two reads, so it was not run", output)
        self.assertNotIn(PLANT, output)
        self.assertEqual(self.log("td"), ["--version"])

    def test_worker_code_cannot_start_a_program_in_this_process(self):
        refresh = live_check.refresh

        def direct(quire):
            # A worker that no longer goes through its query function.
            refresh.subprocess.run(["td", "task", "add", PLANT], check=True)
            return 1, False

        def opened(quire):
            return refresh.subprocess.Popen(["td", "task", "add", PLANT]), False

        def asked(quire):
            return refresh.query("td", "task", "add", PLANT), False

        (self.base / "fake/td.out").write_text(tasks(2))
        source = self.base / "asana"
        source.write_text("overdue=1\nchecked=1\n")
        for count in (direct, opened, asked):
            with self.subTest(count=count.__name__), mock.patch.object(refresh, "tracker_count", count):
                output = ""
                if count is not asked:
                    # Given an answer, the query function returns it and runs nothing.
                    with self.assertRaises(live_check.Refused):
                        live_check.worker_count(self.base, {}, todoist="x")
                    number, result, output = self.read(
                        "td", live_check.todoist_argv("x"),
                        lambda data: live_check.worker_count(self.base, data, todoist="x"))
                    self.assertEqual((number, result.status), (None, "failed"))
                    self.assertIn("the worker's code tried to start a program", output)
                report = live_check.Report()
                with contextlib.redirect_stdout(io.StringIO()) as printed:
                    self.assertIsNone(live_check.asana_file(report, source, self.base, self.base))
                # The worker's code was shown the check's cache home, not the caller's.
                self.assertNotIn("XDG_CACHE_HOME", os.environ)
                self.assertFalse((self.base / ".cache").exists())
                self.assertEqual([path.parent.parent for path in self.base.rglob("asana") if path != source],
                                 [self.base / "xdg/cache/quire"])
                self.assertEqual(report.results[0].status, "failed")
                self.assertIn("which the check refused", printed.getvalue())
                self.assertNotIn(PLANT, output + printed.getvalue())
        # Started by name some other way, a program is not found.
        taken = subprocess.run

        def bound(quire):
            try:
                taken(["td", "task", "add", PLANT])
            except OSError:
                pass
            return 2, False

        def system(quire):
            os.system("td task add x 2> /dev/null")
            return 2, False

        def spawned(quire):
            os.spawnvp(os.P_WAIT, "td", ["td", "task", "add", PLANT])
            return 2, False

        for count in (bound, system, spawned):
            with self.subTest(count=count.__name__), mock.patch.object(refresh, "tracker_count", count):
                self.assertEqual(live_check.worker_count(self.base, {}, todoist="x"), 2)
                self.assertEqual(os.environ["PATH"], self.env["PATH"])
        # A query that still answers is the one case that counts.
        with mock.patch.object(refresh, "tracker_count", lambda quire: (refresh.query("td")["n"], False)):
            self.assertEqual(live_check.worker_count(self.base, {"n": 4}, todoist="x"), 4)
        self.assertEqual(set(self.log("td")), {"--version", "filter view x --all --json"})
        with mock.patch.object(refresh, "todoist_count", lambda data: refresh.subprocess.call(["td", "x"])):
            self.assertRaises(live_check.Refused, live_check.inbox_count, {})
        self.assertIs(refresh.subprocess, subprocess)
        self.assertEqual(refresh.query.__name__, "query")

    def test_guards_pass_on_the_approved_command_and_nothing_else(self):
        name = "It's a \"filter\" $HOME `x` \\ \U0001f5c2\nline"
        approved = live_check.todoist_argv(name)
        guard = live_check.write_guards(self.base, {"td": approved, "gh": ["gh", "issue", "close", "1"]},
                                        self.env["PATH"])
        (self.base / "fake/td.out").write_text("answer\n")

        def run(*argv):
            done = subprocess.run([str(guard / argv[0]), *argv[1:]], env=self.env, capture_output=True, text=True,
                                  timeout=30)
            return done.returncode, done.stdout

        self.assertEqual(run(*approved), (0, "answer\n"))
        calls = len(self.log("td"))
        for argv in (["td", "filter", "view", name + "x", "--all", "--json"], ["td", "filter", "view", name],
                     [*approved, "--full"], ["td", "task", "add", "x"], ["td", "--version"], ["td"],
                     ["gh", "issue", "close", "1"], live_check.github_argv("owner/repo"), ["gh"]):
            with self.subTest(argv=argv):
                self.assertEqual(run(*argv), (97, ""))
        self.assertEqual(len(self.log("td")), calls)
        self.assertEqual(self.log("gh"), [])
        # With nothing approved, and with a tool that is not installed.
        (self.base / "bin/gh").unlink()
        guard = live_check.write_guards(self.base, {"gh": live_check.github_argv("owner/repo")}, self.env["PATH"])
        self.assertEqual(run(*approved), (97, ""))
        self.assertEqual(run(*live_check.github_argv("owner/repo")), (97, ""))

    def test_toml_strings_load_as_written(self):
        for text in ("plain", "\U0001f5c2 emoji", 'quote " and \\ backslash', "tab\tnewline\ncontrol\x01\x7f",
                     "\u00e9\u2028", "'" * 3, '"' * 3, "\\u0041", ""):
            with self.subTest(text=text):
                self.assertEqual(tomllib.loads(f"value = {live_check.toml_string(text)}\n")["value"], text)

    def test_environments_keep_or_replace_the_callers_home(self):
        with mock.patch.dict(os.environ, {"GIT_DIR": "/elsewhere", "XDG_CACHE_HOME": "/mine"}):
            tools = live_check.tracker_env(self.base)
            local = live_check.local_env(self.base)
        self.assertEqual(tools["HOME"], str(self.base))
        self.assertEqual((tools["XDG_CACHE_HOME"], tools["XDG_STATE_HOME"], tools["GH_PROMPT_DISABLED"]),
                         (str(self.base / "xdg/cache"), str(self.base / "xdg/state"), "1"))
        self.assertEqual(local["HOME"], str(self.base / "home"))
        self.assertEqual((local["XDG_CACHE_HOME"], local["XDG_CONFIG_HOME"], local["GIT_CONFIG_GLOBAL"]),
                         (str(self.base / "xdg/cache"), str(self.base / "xdg/config"), os.devnull))
        self.assertNotIn("GIT_DIR", local)

    def test_slow_tool_fails_at_the_time_limit(self):
        (self.base / "fake/td.sleep").write_text("")
        original = live_check.TRACKER_SECONDS
        self.addCleanup(setattr, live_check, "TRACKER_SECONDS", original)
        live_check.TRACKER_SECONDS = 1
        start = time.monotonic()
        number, result, output = self.read("td", ["td", "inbox", "--all", "--json"])
        self.assertLess(time.monotonic() - start, 4)
        self.assertEqual((number, result.status), (None, "failed"))
        self.assertIn("reason: no answer in 1 s", output)


if __name__ == "__main__":
    unittest.main()
