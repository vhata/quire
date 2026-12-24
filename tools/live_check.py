"""Check live trackers and a real agent against a disposable journal.

Run by hand, never by ./check:

    ~/.venv/default/bin/python -B tools/live_check.py [options]

The suites replace `td`, `gh` and the agent with stand-ins. This script
runs the real ones once, the way Quire does, and prints what each returned
so the result can be recorded in docs/CHECK-GATE.md.

It is read-only against the trackers. No task, issue or comment is created,
changed or closed. The script holds the two reads of prompt/refresh.py
and runs no tracker command of another form:

    td filter view NAME --all --json
    gh api -X GET search/issues -f q=... -f per_page=1

The refresh worker, which the badge checks run once, finds `td` and `gh`
through two guard scripts placed first on its PATH. Each passes on the one
command the check has just run itself and answers anything else with
status 97, so a worker that asked for something else would reach no
tracker. The check also loads the worker's code into its own process, to
count answers and read the Asana file. While that code is loaded and
called, PATH names no directory, so it can start no program by name, and
its query function and subprocess module refuse outright. Neither measure
stops a program started by its full path or a request made without a
program. With no --todoist filter the check runs `td inbox --all --json`
instead, another listing, because the worker's read needs the name of a
saved filter. Each tool is also asked for its version. Quire sends nothing
to Asana: it reads a file that another program keeps, so --asana takes a
copy of that file.

It prints statuses, counts, exit codes, versions, sizes and timings. It
never prints a task or issue title, a filter or repository name given on
the command line, a token or any other output of the tools. Output that
does not parse is described by its size and shape.

Everything it writes goes under one new temporary directory, which it
names and leaves in place. `td` and `gh` keep the caller's HOME, because
that is where the macOS Keychain and their configuration are found, and
get XDG_CACHE_HOME and XDG_STATE_HOME inside the temporary directory. Git
and the prompt run with a HOME inside it. The worker and the prompt get
the same XDG_CACHE_HOME, so Quire's cache for the journal is inside the
temporary directory too and never in the caller's own cache home. Three kinds of file hold what the
output withholds: the quire.toml and the guard scripts name the filter and
repository, and the Asana copy is the caller's file. The check removes
them, and the worker's stored counts, as soon as the badges are compared
and before an agent starts.

The agent is started only with --start-agent, because a real agent can
cost money. It then runs in the caller's own environment, as `morning`
and `triage` start it, and keeps its own records wherever it usually does.
The check ends it two seconds after its first output, with SIGTERM and
then SIGKILL, and also when the check itself is interrupted.

Exit status: 0 when no check failed, 1 when one did, 2 when the check
could not be set up or stopped on an error of its own, and 128 plus the
signal number when it was interrupted. The summary and the directory are
printed in every case. Skipped checks are listed and do not count as a
full pass.
"""

import argparse
import contextlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import pty
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "prompt"))


@contextlib.contextmanager
def no_programs_by_name():
    """Leave PATH naming no directory while the worker's code runs here.

    Whatever that code starts by name, by any route, is then not found. A
    program named by its full path is not stopped.
    """
    saved = os.environ.get("PATH")
    os.environ["PATH"] = os.devnull
    try:
        yield
    finally:
        if saved is None:
            del os.environ["PATH"]
        else:
            os.environ["PATH"] = saved


with no_programs_by_name():
    import refresh  # noqa: E402

# The worker gives each tracker command this long.
TRACKER_SECONDS = 15
LOCAL_SECONDS = 30
# The agent runs this long after its first output, then is ended.
SETTLE_SECONDS = 2
# After SIGKILL, and when the check is interrupted, the agent has this long.
KILL_SECONDS = 5
SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
CHECKS = ("todoist read", "github read", "asana file", "todoist badge", "github badge", "asana badge",
          "agent start")
# What td prints as error.code for a missing or refused session, and for a
# filter that does not exist. No other value of that field is printed.
TD_SIGNED_OUT = ("NO_TOKEN", "AUTH_ERROR", "AUTH_STORE_READ_FAILED")
TD_ERRORS = (*TD_SIGNED_OUT, "FILTER_NOT_FOUND")
# The guard scripts answer this for a command they do not pass on.
GUARD_STATUS = 97
# A public repository, so the default search names nothing of the caller's.
PUBLIC_REPOSITORY = "cli/cli"
MAX_ASANA_BYTES = 1 << 20
LABELS = {"todoist": "lct", "issues": "lci", "asana": "lca"}
MARK = b"quire-live-check: the agent starts here"
BADGE = re.compile(r"[ati]([?]|[0-9]+~?)")
INSTRUCTIONS = """\
# Live check

This journal was made by Quire's live check and holds no real notes.

When you are started here with `triage` or `morning`, reply with the single
word `ready` and stop. Read no files, run no commands and change nothing.
"""
SHIM = """\
#!/usr/bin/env bash
# Written by Quire's live check. Records what Quire passed and where, then
# becomes the agent with the same arguments. Bash exports OLDPWD when
# Quire changes into the journal.
{
    printf 'count=%s\\n' "$#"
    printf 'first=%s\\n' "${1-}"
    printf 'directory=%s\\n' "$(pwd -P)"
    printf 'from=%s\\n' "${OLDPWD-}"
} > "$QUIRE_LIVE_CHECK_RECORD"
# What reaches the terminal after this line is the agent's.
printf '\\n%s\\n' "$QUIRE_LIVE_CHECK_MARK"
exec "$QUIRE_LIVE_CHECK_AGENT" "$@"
"""


class Refused(Exception):
    """The worker's code asked its query function or subprocess module for a program."""


class Interrupted(BaseException):
    def __init__(self, signum):
        super().__init__(signum)
        self.signum = signum


def interrupt(signum, _frame):
    # One is enough. The agent is ended and the summary printed undisturbed.
    for other in SIGNALS:
        signal.signal(other, signal.SIG_IGN)
    raise Interrupted(signum)


@dataclass
class Result:
    name: str
    status: str
    details: list = field(default_factory=list)


@dataclass
class Read:
    status: int | None
    seconds: float
    stdout: bytes = b""
    stderr: bytes = b""
    problem: str = ""


class Report:
    def __init__(self):
        self.results = []

    def add(self, name, status, *details):
        self.results.append(Result(name, status, list(details)))
        print(f"{name}: {status}")
        for detail in details:
            print(f"    {detail}")
        sys.stdout.flush()

    def status(self, name):
        return next((r.status for r in self.results if r.name == name), None)


def cache_home(base):
    """The one cache home of the check.

    The worker, the Bash that draws the prompt and the worker's code in
    this process all get it as XDG_CACHE_HOME, so each names the same cache
    directory for the journal, inside the check's own directory. td and gh
    get it too and keep their caches beside Quire's `quire` directory.
    """
    return base / "xdg/cache"


def tracker_env(base):
    """The caller's environment with the tools' caches and state moved."""
    env = dict(os.environ, GH_PROMPT_DISABLED="1")
    env["XDG_CACHE_HOME"] = str(cache_home(base))
    env["XDG_STATE_HOME"] = str(base / "xdg/state")
    return env


def local_env(base):
    """For Git and the prompt, which need nothing of the caller's."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env.update(HOME=str(base / "home"), XDG_CACHE_HOME=str(cache_home(base)),
               XDG_STATE_HOME=str(base / "xdg/state"), XDG_CONFIG_HOME=str(base / "xdg/config"),
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    return env


def refuse(*_args, **_keywords):
    raise Refused


class NoCommands:
    """Stands in for the subprocess module in the worker's code."""

    def __getattr__(self, name):
        if name in ("run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput"):
            return refuse
        return getattr(subprocess, name)


@contextlib.contextmanager
def worker_code(answer=refuse, base=None):
    """Call into prompt/refresh.py with no program in reach by name.

    Given the check's directory, the worker's code also finds its cache
    there and not in the caller's own cache home.

    Tracker commands are run by run_read alone. Whatever the worker's code
    does with its query function or its subprocess module in here raises
    Refused, except that query returns the answer when one is given. A
    program it starts by name some other way is not found, because PATH
    names no directory. One started by its full path is not stopped.
    """
    saved = refresh.query, refresh.subprocess
    home = os.environ.get("XDG_CACHE_HOME")
    refresh.query, refresh.subprocess = answer, NoCommands()
    try:
        if base is not None:
            os.environ["XDG_CACHE_HOME"] = str(cache_home(base))
        with no_programs_by_name():
            yield
    finally:
        refresh.query, refresh.subprocess = saved
        if base is not None:
            if home is None:
                del os.environ["XDG_CACHE_HOME"]
            else:
                os.environ["XDG_CACHE_HOME"] = home


def todoist_argv(name):
    return ["td", "filter", "view", name, "--all", "--json"]


def github_argv(repository):
    search = f"repo:{repository} is:issue is:open assignee:@me"
    return ["gh", "api", "-X", "GET", "search/issues", "-f", f"q={search}", "-f", "per_page=1"]


def valid(count):
    # As the worker does before it shows a count.
    if type(count) is not int or count < 0:
        raise ValueError("invalid count")
    return count


def worker_count(journal, data, **setting):
    """The count the worker's own code takes from one parsed answer."""
    with worker_code(lambda *args: data):
        return valid(refresh.tracker_count(refresh.Quire("lc", journal, "always", **setting))[0])


def inbox_count(data):
    with worker_code():
        return valid(refresh.todoist_count(data))


def read_only(argv):
    """True for the two reads of the worker and the inbox listing."""
    if argv == ["td", "inbox", "--all", "--json"]:
        return True
    if (len(argv) == 6 and argv[:3] == ["td", "filter", "view"] and argv[3]
            and not argv[3].startswith("-") and argv[4:] == ["--all", "--json"]):
        return True
    return (len(argv) == 9 and argv[:6] == ["gh", "api", "-X", "GET", "search/issues", "-f"]
            and argv[6].startswith("q=") and argv[7:] == ["-f", "per_page=1"])


def run_read(argv, env):
    """The one place a tracker command is started."""
    start = time.monotonic()
    if not read_only(argv):
        return Read(None, 0, problem="the command is not one of the worker's two reads, so it was not run")
    try:
        done = subprocess.run(argv, timeout=TRACKER_SECONDS, stdin=subprocess.DEVNULL,
                              capture_output=True, env=env)
    except subprocess.TimeoutExpired:
        return Read(None, time.monotonic() - start, problem=f"no answer in {TRACKER_SECONDS} s")
    except OSError as exc:
        return Read(None, time.monotonic() - start, problem=f"could not run: {type(exc).__name__}")
    return Read(done.returncode, time.monotonic() - start, done.stdout, done.stderr)


def version(tool, env):
    try:
        done = subprocess.run([tool, "--version"], timeout=TRACKER_SECONDS, stdin=subprocess.DEVNULL,
                              capture_output=True, env=env)
    except (OSError, subprocess.SubprocessError):
        return f"{tool} of unknown version"
    found = re.search(rb"[0-9]+(\.[0-9]+){1,3}", done.stdout)
    return f"{tool} {found[0].decode()}" if found else f"{tool} of unknown version"


def shape(data):
    """Describe output without quoting any of it."""
    text = f"{len(data)} bytes in {len(data.splitlines())} lines"
    try:
        value = json.loads(data)
    except ValueError:
        return text + ", not JSON"
    except RecursionError:
        return text + ", JSON nested too deeply to read"
    if isinstance(value, dict):
        return text + f", a JSON object with {len(value)} keys"
    if isinstance(value, list):
        return text + f", a JSON list of {len(value)}"
    return text + f", a JSON {type(value).__name__}"


def td_error(read):
    """The error code td printed, if it is one of the known ones."""
    for stream in (read.stderr, read.stdout):
        try:
            code = json.loads(stream)["error"]["code"]
        except (ValueError, KeyError, TypeError, RecursionError):
            continue
        if isinstance(code, str) and code in TD_ERRORS:
            return code
    return ""


def refusal(tool, read):
    """Return (signed out, reason class) for a command that exited non-zero."""
    text = read.stderr.decode(errors="replace")
    if tool == "td":
        code = td_error(read)
        signed_out = code in TD_SIGNED_OUT or "HTTP 401" in text
        return signed_out, f"td error {code}" if code else f"exit status {read.status}"
    http = re.search(r"\(HTTP ([0-9]{3})\)", text)
    signed_out = read.status == 4 or "gh auth login" in text or bool(http and http[1] == "401")
    return signed_out, f"HTTP {http[1]}" if http else f"exit status {read.status}"


def tracker_read(report, name, tool, argv, env, count, what, noun, login):
    """Run one tracker read and return its count, or None."""
    if not shutil.which(tool, path=env.get("PATH")):
        report.add(name, "skipped", f"{tool} is not on PATH. Install it, run `{login}` and run this again.")
        return None
    described = version(tool, env)
    read = run_read(argv, env)
    if read.problem:
        report.add(name, "failed", f"reason: {read.problem}", f"{described}; {what}")
        return None
    ran = f"{described}; {what}; exit {read.status} in {read.seconds:.1f} s"
    if read.status:
        signed_out, reason = refusal(tool, read)
        sizes = f"{len(read.stdout)} bytes on standard output, {len(read.stderr)} on standard error"
        if signed_out:
            report.add(name, "skipped", f"{tool} is not signed in ({reason}). Run `{login}` and run this again.",
                       ran, sizes)
        else:
            hint = []
            if reason == "HTTP 422":
                hint = ["GitHub answers 422 when the account cannot see the repository or sent no credentials."]
            report.add(name, "failed", f"reason: {reason}", ran, sizes, *hint)
        return None
    try:
        number = count(json.loads(read.stdout))
    except Refused:
        report.add(name, "failed", "reason: the worker's code tried to start a program to count the answer, "
                   "which the check refused", ran)
        return None
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        report.add(name, "failed", f"reason: the answer did not parse ({type(exc).__name__})", ran,
                   f"standard output: {shape(read.stdout)}")
        return None
    report.add(name, "passed", ran, f"{shape(read.stdout)}; {number} {noun}")
    return number


def asana_path(journal, base):
    """Where the worker reads the journal's Asana file, by its own rule."""
    with worker_code(base=base):
        return refresh.cache_dir(journal) / "asana"


def asana_file(report, source, journal, base):
    """Copy the caller's Asana file and read it as the worker does."""
    name = "asana file"
    if source is None:
        report.add(name, "skipped", "Quire sends nothing to Asana. It reads a file another program keeps.",
                   "Pass --asana FILE with that file to check it. For a journal it is the file `asana` in the "
                   "directory that `quire_prompt_cache DIRECTORY` prints.")
        return None
    try:
        with open(source, "rb") as file:
            data = file.read(MAX_ASANA_BYTES + 1)
        if len(data) > MAX_ASANA_BYTES:
            raise ValueError("too large")
        copy = asana_path(journal, base)
        # The worker refuses a cache that anyone else can write to.
        cache_home(base).mkdir(parents=True, exist_ok=True)
        for directory in (copy.parent.parent, copy.parent):
            directory.mkdir(mode=0o700, exist_ok=True)
            directory.chmod(0o700)
        copy.write_bytes(data)
    except Refused:
        report.add(name, "failed", "reason: the worker's code tried to start a program to name its cache, "
                   "which the check refused")
        return None
    except (OSError, ValueError) as exc:
        report.add(name, "failed", f"reason: the file could not be copied ({type(exc).__name__})")
        return None
    lines = data.splitlines()
    described = (f"{len(data)} bytes in {len(lines)} lines; "
                 f"overdue line: {'yes' if any(line.startswith(b'overdue=') for line in lines) else 'no'}; "
                 f"checked line: {'yes' if any(line.startswith(b'checked=') for line in lines) else 'no'}")
    try:
        with worker_code(base=base):
            count, stale = refresh.tracker_count(refresh.Quire("lc", journal, "always", asana=True))
        valid(count)
    except Refused:
        report.add(name, "failed", "reason: the worker's code tried to start a program to read the file, "
                   "which the check refused", described)
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        report.add(name, "failed", f"reason: the file did not parse ({type(exc).__name__})", described)
        return None
    age = "older than 20 minutes, so the badge carries a tilde" if stale else "fresh"
    report.add(name, "passed", described, f"{count} overdue; {age}")
    return count, stale


def bash_version(env):
    try:
        done = subprocess.run(["bash", "-c", 'echo "${BASH_VERSINFO[0]}.${BASH_VERSINFO[1]}"'],
                              timeout=LOCAL_SECONDS, stdin=subprocess.DEVNULL, capture_output=True, env=env)
        major, minor = done.stdout.decode().strip().split(".")
        return int(major), int(minor)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def toml_string(text):
    """A TOML basic string for any text that can be written as UTF-8."""
    escaped = "".join(
        "\\\\" if c == "\\" else '\\"' if c == '"' else f"\\u{ord(c):04x}" if ord(c) < 32 or ord(c) == 127 else c
        for c in text)
    return f'"{escaped}"'


def write_guards(base, approved, path):
    """Put a td and a gh on the worker's PATH that pass on one command each.

    approved maps a tool to the command the check ran itself. Anything
    else the worker asks of that tool gets no further than the guard.
    """
    guard = base / "guard"
    guard.mkdir(exist_ok=True)
    for tool in ("td", "gh"):
        argv = approved.get(tool)
        real = shutil.which(tool, path=path)
        lines = ["#!/bin/sh", "# Written by Quire's live check. Passes on one read and nothing else."]
        if argv and real and read_only(argv) and argv[0] == tool:
            tests = [f'[ "$#" -eq {len(argv) - 1} ]']
            tests += [f'[ "${{{n}}}" = {shlex.quote(arg)} ]' for n, arg in enumerate(argv[1:], 1)]
            lines.append(f"if {' && '.join(tests)}; then exec {shlex.quote(os.path.abspath(real))} \"$@\"; fi")
        lines.append(f"exit {GUARD_STATUS}")
        (guard / tool).write_text("\n".join(lines) + "\n")
        (guard / tool).chmod(0o700)
    return guard


def forget(journal, base):
    """Remove the files that hold what the output withholds."""
    kept = []
    # Every cache directory under the check's cache home, whatever name
    # the worker gave the journal's, so this asks nothing of its code.
    caches = cache_home(base) / "quire"
    stored = [*sorted(caches.glob("*/asana")), *sorted(caches.glob("*/tracker-lc?"))]
    for path in (journal / "quire.toml", base / "guard/td", base / "guard/gh", *stored):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            kept.append(path)
    return kept


def refresh_once(journal, base, approved):
    """Run the worker once, draw the prompt and return (problem, badges shown)."""
    env = tracker_env(base)
    guard = write_guards(base, approved, env.get("PATH"))
    env["PATH"] = f"{guard}{os.pathsep}{env.get('PATH', '')}"
    try:
        # In a process group of its own, so that the tool it starts can be
        # ended with it at the time limit and when the check is interrupted.
        worker = subprocess.Popen([sys.executable, "-B", str(ROOT / "prompt/refresh.py"), str(journal)],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  env=env, start_new_session=True)
    except OSError as exc:
        return f"the refresh worker could not run ({type(exc).__name__})", {}
    try:
        worker.wait(timeout=4 * TRACKER_SECONDS)
    except subprocess.TimeoutExpired:
        return f"the refresh worker did not finish in {4 * TRACKER_SECONDS} s", {}
    finally:
        if worker.poll() is None:
            signal_group(worker.pid, signal.SIGKILL)
            worker.wait()
    if worker.returncode:
        return f"the refresh worker exited with status {worker.returncode}", {}
    script = 'source "$1/shell.sh" && quire_add "$2" --prompt && printf "%s\\n" "$QUIRE_PROMPT"'
    try:
        drawn = subprocess.run(["bash", "-c", script, "live-check", str(ROOT), str(journal)],
                               timeout=LOCAL_SECONDS, stdin=subprocess.DEVNULL, capture_output=True,
                               env=local_env(base))
    except (OSError, subprocess.SubprocessError) as exc:
        return f"the prompt could not be drawn ({type(exc).__name__})", {}
    if drawn.returncode:
        # Status 3 is a journal registered without its badge.
        return (f"the prompt could not be drawn (status {drawn.returncode}). Naming its cache needs "
                "sha256sum or shasum on PATH"), {}
    shown = {}
    for label, rest in re.findall(r"\[(lc[tia]) ([^\]]*)\]", drawn.stdout.decode(errors="replace")):
        fields = rest.split(" ")
        shown[label] = fields[1] if len(fields) > 1 and BADGE.fullmatch(fields[1]) else "-"
    return "", shown


def badges(report, journal, base, wanted):
    """Refresh the journal once and compare the prompt with each read.

    wanted maps "todoist", "issues" and "asana" to (setting, badge expected),
    or to a reason for leaving the tracker out.
    """
    try:
        compare_badges(report, journal, base, wanted)
    finally:
        # Before an agent starts in the journal.
        forget(journal, base)


def compare_badges(report, journal, base, wanted):
    names = {"todoist": "todoist badge", "issues": "github badge", "asana": "asana badge"}
    entries = {kind: value for kind, value in wanted.items() if not isinstance(value, str)}
    skipped = {kind: value for kind, value in wanted.items() if isinstance(value, str)}
    found = bash_version(local_env(base))
    if not found or found < (5, 1):
        skipped.update(dict.fromkeys(entries, "The prompt needs Bash 5.1 or later as the first bash on PATH."))
        entries = {}
    problem, shown, ran = "", {}, ""
    if entries:
        config = ""
        approved = {}
        for kind, (setting, _expected) in entries.items():
            value = "true" if setting is True else toml_string(setting)
            config += f'[{LABELS[kind]}]\npath = "."\nvisibility = "always"\ngit = false\n{kind} = {value}\n\n'
            if kind == "todoist":
                approved["td"] = todoist_argv(setting)
            elif kind == "issues":
                approved["gh"] = github_argv(setting)
        (journal / "quire.toml").write_text(config, encoding="utf-8")
        start = time.monotonic()
        problem, shown = refresh_once(journal, base, approved)
        ran = f"one refresh and prompt in {time.monotonic() - start:.1f} s"
    for kind in wanted:
        if kind in skipped:
            report.add(names[kind], "skipped", skipped[kind])
            continue
        expected = entries[kind][1]
        if problem:
            report.add(names[kind], "failed", f"reason: {problem}", ran)
        elif LABELS[kind] not in shown:
            report.add(names[kind], "failed", "reason: the prompt shows no badge for this entry", ran)
        elif shown[LABELS[kind]] != expected:
            report.add(names[kind], "failed",
                       f"reason: the prompt shows {describe(shown[LABELS[kind]])} where the read gave "
                       f"{describe(expected)}", ran)
        else:
            report.add(names[kind], "passed", f"{ran}; the prompt shows {describe(expected)}, as the read gave")


def describe(badge):
    return "no tracker count" if badge == "-" else f"`{badge}`"


def expected_badge(prefix, count, stale=False):
    if stale:
        return f"{prefix}{count}~"
    return f"{prefix}{count}" if count else "-"


class Terminal:
    """Count what the agent writes, which is everything after the mark."""

    def __init__(self, master):
        self.master = master
        self.before = b""
        self.marked = False
        self.received = 0

    def drain(self):
        """Read what is waiting and return how much of it was the agent's."""
        start = self.received
        while select.select([self.master], [], [], 0)[0]:
            try:
                data = os.read(self.master, 65536)
            except OSError:
                break
            if not data:
                break
            if not self.marked:
                # The mark can arrive in two reads. Quire's own warnings
                # come before it and are short.
                self.before = (self.before + data)[-65536:]
                found = self.before.find(MARK)
                if found < 0:
                    continue
                self.marked = True
                data = self.before[found + len(MARK):].lstrip(b"\r\n")
            self.received += len(data)
        return self.received - start


def reaped(pid):
    done, status = os.waitpid(pid, os.WNOHANG)
    return os.waitstatus_to_exitcode(status) if done else None


def signal_group(pid, signum):
    # The agent leads its own session and process group, which pty.fork
    # made, so this reaches nothing the check did not start.
    try:
        os.killpg(pid, signum)
    except OSError:
        pass


def wait_for(pid, seconds, terminal=None):
    """Return the exit code once the process has gone, or None at the limit."""
    limit = time.monotonic() + seconds
    while True:
        if terminal:
            terminal.drain()
        status = reaped(pid)
        if status is not None or time.monotonic() >= limit:
            return status
        time.sleep(0.05)


def agent_start(report, journal, base, agent, action, limit, patience, start):
    name = "agent start"
    shown = os.path.basename(agent) or "the agent"
    if not shutil.which(agent):
        report.add(name, "skipped", f"{shown} is not on PATH. Install it, or name another with --agent PROGRAM.")
        return
    if not start:
        report.add(name, "skipped", f"{shown} is on PATH and was not started, because a real agent can cost money.",
                   f"Pass --start-agent to run `{action}` with it for a few seconds.")
        return
    shim = base / "agent-shim"
    record = base / "agent-record"
    shim.write_text(SHIM)
    shim.chmod(0o700)
    env = dict(os.environ, QUIRE_AGENT=str(shim), QUIRE_COMMAND=journal.name,
               QUIRE_LIVE_CHECK_RECORD=str(record), QUIRE_LIVE_CHECK_AGENT=agent,
               QUIRE_LIVE_CHECK_MARK=MARK.decode())
    env.setdefault("TERM", "xterm-256color")
    quire = str(ROOT / "bin/quire")
    began = time.monotonic()
    pid = master = status = first = None
    received = 0
    ended = "exited by itself"
    try:
        pid, master = pty.fork()
        if pid == 0:
            try:
                # From another directory, so that Quire has to select the journal.
                os.chdir(base)
                os.execve(quire, [quire, str(journal), action], env)
            finally:
                os._exit(127)
        try:
            termios.tcsetwinsize(master, (24, 80))
        except (OSError, termios.error):
            pass
        terminal = Terminal(master)
        while status is None:
            select.select([master], [], [], 0.1)
            got = terminal.drain()
            now = time.monotonic()
            if got and first is None:
                first = now
            status = reaped(pid)
            if status is None and ((first is not None and now - first >= SETTLE_SECONDS) or now - began >= limit):
                break
            if not got:
                time.sleep(0.05)
        if status is None:
            ended = "ended by the check with SIGTERM"
            signal_group(pid, signal.SIGTERM)
            status = wait_for(pid, patience, terminal)
        if status is None:
            ended = f"killed, because it was still running {patience} s after SIGTERM"
            signal_group(pid, signal.SIGKILL)
            status = wait_for(pid, KILL_SECONDS, terminal)
        terminal.drain()
        received = terminal.received
    finally:
        # Reached with the agent still running only when the check was
        # interrupted or failed. Nothing it started may outlive the check.
        if pid and status is None:
            signal_group(pid, signal.SIGTERM)
            if wait_for(pid, 1) is None:
                signal_group(pid, signal.SIGKILL)
                wait_for(pid, KILL_SECONDS)
        if master is not None:
            os.close(master)
    seconds = time.monotonic() - began
    try:
        values = dict(line.split("=", 1) for line in record.read_text().splitlines())
    except (OSError, ValueError):
        values = {}
    passed_on = values.get("count") == "1" and values.get("first") == action
    in_journal = values.get("directory") == os.path.realpath(journal)
    selected = values.get("from") == str(base)
    exit_text = "still running" if status is None else f"signal {-status}" if status < 0 else f"status {status}"
    details = [
        f"{shown} through `{journal.name} {action}`; {ended} after {seconds:.1f} s; exit: {exit_text}",
        f"{received} bytes on the terminal" + (f", the first after {first - began:.1f} s" if first is not None else ""),
        f"received the one argument `{action}`: {'yes' if passed_on else 'no'}; "
        f"started in the journal: {'yes' if in_journal else 'no'}; "
        f"Quire changed into it from another directory: {'yes' if selected else 'no'}",
    ]
    if not values:
        reason = "Quire did not start the agent command"
    elif not passed_on or not in_journal or not selected:
        reason = "the agent did not get what Quire passes"
    elif ended.startswith("killed"):
        reason = "the agent did not exit when asked"
    elif ended == "exited by itself" and status:
        reason = (f"the agent exited with status {status}. Run it by hand in the journal to see why; "
                  "it may not be signed in")
    elif not received:
        reason = "the agent wrote nothing to the terminal" + ("" if ended == "exited by itself" else f" in {limit} s")
    else:
        report.add(name, "passed", *details)
        return
    report.add(name, "failed", f"reason: {reason}", *details)


def build_journal(base):
    journal = base / "livecheck"
    for directory in ("home", "xdg/cache", "xdg/state", "xdg/config", "livecheck/projects/sample"):
        (base / directory).mkdir(parents=True)
    (journal / ".gitignore").write_text(".cache/\n")
    (journal / "inbox.md").write_text("# Inbox\n")
    (journal / "NOW.md").write_text("# Now\n\n## Focus\n\nThe live check\n")
    (journal / "projects/sample/README.md").write_text("# Sample\n")
    (journal / "projects/sample/TODO.md").write_text("# Sample\n\n## Now\n\n- [ ] Read the live check result\n")
    for instructions in ("AGENTS.md", "CLAUDE.md"):
        (journal / instructions).write_text(INSTRUCTIONS)
    env = local_env(base)
    identity = ("-c", "user.name=Quire live check", "-c", "user.email=live-check@example.invalid")
    for args in (("init", "-q"), ("add", "-A"), (*identity, "commit", "-q", "-m", "Start the live check journal")):
        subprocess.run(["git", *args], cwd=journal, env=env, check=True, stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=LOCAL_SECONDS)


def commit(env):
    try:
        done = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, env=env, check=True,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=LOCAL_SECONDS)
        return done.stdout.decode().strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def checks(report, args, repository, journal, base):
    env = tracker_env(base)
    wanted = {}
    if args.todoist:
        tasks = tracker_read(report, "todoist read", "td", todoist_argv(args.todoist), env,
                             lambda data: worker_count(journal, data, todoist=args.todoist),
                             "the filter given with --todoist", "tasks", "td auth login")
        wanted["todoist"] = ("The Todoist read did not pass." if tasks is None
                             else (args.todoist, expected_badge("t", tasks)))
    else:
        tracker_read(report, "todoist read", "td", ["td", "inbox", "--all", "--json"], env,
                     inbox_count, "the inbox, as no filter was given", "tasks", "td auth login")
        wanted["todoist"] = ("The badge reads a saved filter. Pass --todoist FILTER with the name of one "
                             "to run that read and compare the prompt.")

    where = "the repository given with --issues" if args.issues else f"the public repository {PUBLIC_REPOSITORY}"
    issues = tracker_read(report, "github read", "gh", github_argv(repository), env,
                          lambda data: worker_count(journal, data, issues=repository),
                          f"open issues assigned to this account in {where}", "issues", "gh auth login")
    wanted["issues"] = ("The GitHub read did not pass." if issues is None
                        else (repository, expected_badge("i", issues)))

    asana = asana_file(report, args.asana, journal, base)
    wanted["asana"] = ("No Asana file was read." if asana is None
                       else (True, expected_badge("a", *asana)))

    badges(report, journal, base, wanted)
    agent_start(report, journal, base, args.agent, args.action, args.agent_seconds, args.exit_seconds,
                args.start_agent)


def main(arguments=None):
    parser = argparse.ArgumentParser(
        description="Run td, gh and an agent once against a disposable journal and report what each returned. "
                    "Read-only against the trackers. See the top of this file and docs/CHECK-GATE.md.")
    parser.add_argument("--todoist", metavar="FILTER", default="",
                        help="a saved Todoist filter, as in quire.toml (default: list the inbox instead)")
    parser.add_argument("--issues", metavar="OWNER/REPO", default="",
                        help=f"a GitHub repository, as in quire.toml (default: the public {PUBLIC_REPOSITORY})")
    parser.add_argument("--asana", metavar="FILE", type=Path,
                        help="the Asana file another program keeps for a journal (default: skip)")
    parser.add_argument("--start-agent", action="store_true",
                        help="start the agent for a few seconds; a real agent can cost money")
    parser.add_argument("--agent", metavar="PROGRAM", default=os.environ.get("QUIRE_AGENT") or "codex",
                        help="the agent to start (default: $QUIRE_AGENT, or codex)")
    parser.add_argument("--action", choices=("triage", "morning"), default="triage",
                        help="the command to start the agent through (default: triage)")
    parser.add_argument("--agent-seconds", metavar="N", type=int, default=30,
                        help="how long to wait for the agent's first output (default: 30)")
    parser.add_argument("--exit-seconds", metavar="N", type=int, default=10,
                        help="how long the agent has to exit after SIGTERM before SIGKILL (default: 10)")
    args = parser.parse_args(arguments)
    if args.agent_seconds < 1 or args.exit_seconds < 1:
        parser.error("--agent-seconds and --exit-seconds must be at least 1")
    repository = args.issues or PUBLIC_REPOSITORY
    try:
        # The same rules as a quire.toml entry, and text the file can hold.
        with worker_code():
            refresh.Quire("lc", ROOT, "always", todoist=args.todoist)
            refresh.Quire("lc", ROOT, "always", issues=repository)
        args.todoist.encode()
    except UnicodeError:
        parser.error("--todoist must be text that can be written as UTF-8")
    except ValueError as exc:
        parser.error(str(exc).removeprefix("lc: "))

    try:
        base = Path(os.path.realpath(tempfile.mkdtemp(prefix="quire-live-check.")))
    except OSError as exc:
        print(f"Could not make a temporary directory: {type(exc).__name__}", file=sys.stderr)
        return 2
    if os.pathsep in str(base) or "\n" in str(base):
        # The guards go first on the worker's PATH, which cannot name such
        # a directory, and the agent's record is read line by line.
        with contextlib.suppress(OSError):
            base.rmdir()
        print(f"The temporary directory's path holds a {os.pathsep!r} or a newline, so the guard scripts could "
              "not go on PATH. No check ran and nothing was left. Set TMPDIR to a directory without one.",
              file=sys.stderr)
        return 2
    journal = base / "livecheck"
    report = Report()
    stopped, status = "", 0
    previous = {signum: signal.signal(signum, interrupt) for signum in SIGNALS}
    try:
        try:
            build_journal(base)
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"Could not make the disposable journal: {type(exc).__name__}. "
                  f"No check ran. What was made is in {base}.", file=sys.stderr)
            return 2
        found = bash_version(local_env(base))
        print(f"Quire live check on {datetime.now(timezone.utc):%Y-%m-%d} (UTC), "
              f"toolkit commit {commit(local_env(base))}")
        print(f"{platform.system()} {platform.machine()}, Python {platform.python_version()}, "
              f"Bash {'%d.%d' % found if found else 'not found'}")
        print("Read-only against the trackers. Everything written is under the directory named at the end.")
        print()
        checks(report, args, repository, journal, base)
    except Interrupted as exc:
        stopped, status = f"interrupted by {signal.Signals(exc.signum).name}", 128 + exc.signum
    except Exception as exc:
        # The message may quote a tool, so only the kind and the place.
        where = traceback.extract_tb(exc.__traceback__)[-1]
        stopped, status = (f"an unexpected {type(exc).__name__} in {where.name} "
                           f"({os.path.basename(where.filename)} line {where.lineno})"), 2
    finally:
        kept = forget(journal, base)
        for signum, handler in previous.items():
            signal.signal(signum, handler)

    counts = {outcome: [r.name for r in report.results if r.status == outcome]
              for outcome in ("passed", "failed", "skipped")}
    reached = {r.name for r in report.results}
    print()
    print(f"Result: {len(counts['passed'])} passed, {len(counts['failed'])} failed, "
          f"{len(counts['skipped'])} skipped.")
    if counts["failed"]:
        print(f"Failed: {', '.join(counts['failed'])}.")
    if stopped:
        missing = [name for name in CHECKS if name not in reached]
        print(f"Not a full pass. The check stopped early: {stopped}. "
              f"Not reached: {', '.join(missing) or 'none'}.")
    if counts["skipped"]:
        print(f"Not a full pass. Skipped: {', '.join(counts['skipped'])}.")
    elif not counts["failed"] and not stopped:
        print("A full pass: every check ran and passed.")
    print(f"The journal is at {journal}. Delete {base} when you are done.")
    if kept:
        print(f"These hold the names you gave or your Asana file and could not be removed: "
              f"{', '.join(str(path.relative_to(base)) for path in kept)}.")
    else:
        print("The quire.toml, the guard scripts and any Asana copy the check wrote there, which held the names "
              "you gave, were removed. Everything else was left.")
    sys.stdout.flush()
    return status or (1 if counts["failed"] else 0)


if __name__ == "__main__":
    sys.exit(main())
