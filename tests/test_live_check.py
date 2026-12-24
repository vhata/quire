"""Run the live check against stand-ins for td, gh and the agent.

Nothing here reaches a tracker or starts a real agent. The stand-ins sit
alone on PATH with Bash, Git and dirname, so a tool that is installed on
this machine cannot be found by mistake.
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

TOOLKIT = Path(__file__).resolve().parents[1]
SCRIPT = TOOLKIT / "tools/live_check.py"
sys.dont_write_bytecode = True
sys.path.insert(0, str(TOOLKIT / "tools"))
import live_check  # noqa: E402

# Built at run time, and never expected in the output.
PLANT = "Planted private title " + "7f3a"
FILTER = "Private filter " + "91c"
REPOSITORY = "private-owner/private-repo"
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
if [ -f "$dir/$name.sleep" ]; then exec /bin/sleep 5; fi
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
if [ "$mode" != silent ]; then /bin/cat "$dir/agent.says"; fi
case $mode in
    wait|silent) exec /bin/sleep 60 ;;
    *) exit "$mode" ;;
esac
"""


def tasks(count):
    return json.dumps({"results": [{"id": str(n), "content": PLANT} for n in range(count)],
                       "nextCursor": None}, indent=1)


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
        for private in (PLANT, FILTER, REPOSITORY, str(self.home)):
            self.assertNotIn(private, output)
        self.assertEqual(result.returncode, status, output)
        # One new directory under TMPDIR, and nothing else anywhere.
        made = list(self.tmp.iterdir())
        self.assertEqual(len(made), 1, made)
        self.assertTrue(made[0].name.startswith("quire-live-check."))
        self.assertIn(f"The journal is at {made[0] / 'livecheck'}.", output)
        self.assertTrue((made[0] / "livecheck/inbox.md").is_file())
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
        self.assertEqual((self.made / "livecheck/.cache/asana").read_text(), self.asana.read_text())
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
        self.assertIn("received the one argument `triage`: yes; started in the journal: yes", output)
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

    def test_arguments_follow_the_rules_of_quire_toml(self):
        for args in (("--todoist", "-x"), ("--issues", "no-slash"), ("--agent-seconds", "0"), ("--action", "dump")):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, "-B", str(SCRIPT), *args], env=self.env,
                                        capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(list(self.tmp.iterdir()), [])
                self.assertEqual(self.log("td") + self.log("gh"), [])


class CommandTests(unittest.TestCase):
    """The commands come from the worker and are refused unless they are reads."""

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

    def read(self, tool, argv):
        report = live_check.Report()
        with contextlib.redirect_stdout(io.StringIO()) as output:
            count = live_check.tracker_read(report, "read", tool, argv, self.env, live_check.refresh.todoist_count,
                                            "a test", "tasks", "sign in")
        return count, report.results[0], output.getvalue()

    def log(self, tool):
        return (self.base / "fake" / f"{tool}.log").read_text().splitlines()

    def test_commands_are_the_ones_the_worker_runs(self):
        self.assertEqual(live_check.worker_argv(self.base, todoist="Some filter"),
                         ["td", "filter", "view", "Some filter", "--all", "--json"])
        self.assertEqual(live_check.worker_argv(self.base, issues="owner/repo"),
                         ["gh", "api", "-X", "GET", "search/issues", "-f",
                          "q=repo:owner/repo is:issue is:open assignee:@me", "-f", "per_page=1"])
        for argv in (live_check.worker_argv(self.base, todoist="Some filter"),
                     live_check.worker_argv(self.base, issues="owner/repo"), ["td", "inbox", "--all", "--json"]):
            self.assertTrue(live_check.read_only(argv), argv)
        # Taking the command did not leave the worker's function replaced.
        self.assertEqual(live_check.refresh.query.__module__, "refresh")
        self.assertEqual(live_check.refresh.query.__name__, "query")

    def test_other_commands_are_not_run(self):
        for argv in (["td", "task", "add", "x"], ["td", "filter", "delete", "x", "--all", "--json"],
                     ["td", "filter", "view", "--yes", "--all", "--json"], ["td", "inbox", "--all"],
                     ["gh", "api", "-X", "POST", "search/issues", "-f", "q=x", "-f", "per_page=1"],
                     ["gh", "api", "-X", "GET", "repos/o/r/issues", "-f", "q=x", "-f", "per_page=1"],
                     ["gh", "issue", "close", "1"], []):
            with self.subTest(argv=argv):
                self.assertFalse(live_check.read_only(argv))
        count, result, output = self.read("td", ["td", "task", "add", PLANT])
        self.assertIsNone(count)
        self.assertEqual(result.status, "failed")
        self.assertIn("is not one of its two reads, so it was not run", output)
        self.assertNotIn(PLANT, output)
        self.assertEqual(self.log("td"), ["--version"])

    def test_slow_tool_fails_at_the_time_limit(self):
        (self.base / "fake/td.sleep").write_text("")
        original = live_check.TRACKER_SECONDS
        self.addCleanup(setattr, live_check, "TRACKER_SECONDS", original)
        live_check.TRACKER_SECONDS = 1
        start = time.monotonic()
        count, result, output = self.read("td", ["td", "inbox", "--all", "--json"])
        self.assertLess(time.monotonic() - start, 4)
        self.assertEqual((count, result.status), (None, "failed"))
        self.assertIn("reason: no answer in 1 s", output)


if __name__ == "__main__":
    unittest.main()
