"""Check live trackers and a real agent against a disposable journal.

Run by hand, never by ./check:

    ~/.venv/default/bin/python -B tools/live_check.py [options]

The suites replace `td`, `gh` and the agent with stand-ins. This script
runs the real ones once, the way Quire does, and prints what each returned
so the result can be recorded in docs/CHECK-GATE.md.

It is read-only against the trackers. No task, issue or comment is created,
changed or closed. The tracker commands it runs are the ones the refresh
worker runs, taken from prompt/refresh.py at run time and refused unless
they have the form of one of its two reads:

    td filter view NAME --all --json
    gh api -X GET search/issues -f q=... -f per_page=1

With no --todoist filter it runs `td inbox --all --json` instead, another
listing, because the worker's read needs the name of a saved filter. Each
tool is also asked for its version. Quire sends nothing to Asana: it reads
a file that another program keeps, so --asana takes a copy of that file.

It prints statuses, counts, exit codes, versions, sizes and timings. It
never prints a task or issue title, a filter or repository name given on
the command line, a token or any other output of the tools. Output that
does not parse is described by its size and shape.

Everything it writes goes under one new temporary directory, which it
names and leaves in place. `td` and `gh` keep the caller's HOME, because
that is where the macOS Keychain and their configuration are found, and
get XDG_CACHE_HOME and XDG_STATE_HOME inside the temporary directory. Git
and the prompt run with a HOME inside it.

The agent is started only with --start-agent, because a real agent can
cost money. It then runs in the caller's own environment, as `morning`
and `triage` start it, and keeps its own records wherever it usually does.
The check ends it two seconds after its first output.

Exit status: 0 when no check failed, 1 when one did, 2 when the check
could not be set up. Skipped checks are listed and do not count as a full
pass.
"""

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import pty
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import time

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "prompt"))
import refresh  # noqa: E402

# The worker gives each tracker command this long.
TRACKER_SECONDS = 15
LOCAL_SECONDS = 30
# The agent runs this long after its first output, then is ended.
SETTLE_SECONDS = 2
# After SIGTERM the agent has this long to exit.
EXIT_SECONDS = 10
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
#!/bin/sh
# Written by Quire's live check. Records what Quire passed and where, then
# becomes the agent with the same arguments.
{
    printf 'count=%s\\n' "$#"
    printf 'first=%s\\n' "${1-}"
    printf 'directory=%s\\n' "$(pwd -P)"
} > "$QUIRE_LIVE_CHECK_RECORD"
# What reaches the terminal after this line is the agent's.
printf '\\n%s\\n' "$QUIRE_LIVE_CHECK_MARK"
exec "$QUIRE_LIVE_CHECK_AGENT" "$@"
"""


class Recorded(Exception):
    pass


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


def tracker_env(base):
    """The caller's environment with the tools' caches and state moved."""
    env = dict(os.environ, GH_PROMPT_DISABLED="1")
    env["XDG_CACHE_HOME"] = str(base / "xdg/cache")
    env["XDG_STATE_HOME"] = str(base / "xdg/state")
    return env


def local_env(base):
    """For Git and the prompt, which need nothing of the caller's."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env.update(HOME=str(base / "home"), XDG_CACHE_HOME=str(base / "xdg/cache"),
               XDG_STATE_HOME=str(base / "xdg/state"), XDG_CONFIG_HOME=str(base / "xdg/config"),
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    return env


def with_query(replacement, call):
    original = refresh.query
    refresh.query = replacement
    try:
        return call()
    finally:
        refresh.query = original


def worker_argv(journal, **setting):
    """The command the refresh worker runs for one tracker setting."""
    seen = []

    def record(*args):
        seen.append([str(arg) for arg in args])
        raise Recorded

    quire = refresh.Quire("lc", journal, "always", **setting)
    try:
        with_query(record, lambda: refresh.tracker_count(quire))
    except Recorded:
        pass
    return seen[0] if seen else []


def worker_count(journal, data, **setting):
    """The count the refresh worker takes from one parsed answer."""
    quire = refresh.Quire("lc", journal, "always", **setting)
    count = with_query(lambda *args: data, lambda: refresh.tracker_count(quire))[0]
    if type(count) is not int or count < 0:
        raise ValueError("invalid count")
    return count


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
    start = time.monotonic()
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
    if isinstance(value, dict):
        return text + f", a JSON object with {len(value)} keys"
    if isinstance(value, list):
        return text + f", a JSON list of {len(value)}"
    return text + f", a JSON {type(value).__name__}"


def td_error(read):
    """The error code td prints, which is a fixed word and not user data."""
    for stream in (read.stderr, read.stdout):
        try:
            code = json.loads(stream)["error"]["code"]
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(code, str) and re.fullmatch("[A-Z_]{1,40}", code):
            return code
    return ""


def refusal(tool, read):
    """Return (signed out, reason class) for a command that exited non-zero."""
    text = read.stderr.decode(errors="replace")
    if tool == "td":
        code = td_error(read)
        signed_out = code in ("NO_TOKEN", "AUTH_ERROR", "AUTH_STORE_READ_FAILED") or "HTTP 401" in text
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
    if not read_only(argv):
        report.add(name, "failed", "reason: the worker's command is not one of its two reads, so it was not run",
                   f"{described}; {what}")
        return None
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
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        report.add(name, "failed", f"reason: the answer did not parse ({type(exc).__name__})", ran,
                   f"standard output: {shape(read.stdout)}")
        return None
    report.add(name, "passed", ran, f"{shape(read.stdout)}; {number} {noun}")
    return number


def asana_file(report, source, journal):
    """Copy the caller's Asana file and read it as the worker does."""
    name = "asana file"
    if source is None:
        report.add(name, "skipped", "Quire sends nothing to Asana. It reads a file another program keeps.",
                   "Pass --asana FILE with that file, usually .cache/asana in a journal, to check it.")
        return None
    try:
        with open(source, "rb") as file:
            data = file.read(MAX_ASANA_BYTES + 1)
        if len(data) > MAX_ASANA_BYTES:
            raise ValueError("too large")
        (journal / ".cache").mkdir(exist_ok=True)
        (journal / ".cache/asana").write_bytes(data)
    except (OSError, ValueError) as exc:
        report.add(name, "failed", f"reason: the file could not be copied ({type(exc).__name__})")
        return None
    lines = data.splitlines()
    described = (f"{len(data)} bytes in {len(lines)} lines; "
                 f"overdue line: {'yes' if any(line.startswith(b'overdue=') for line in lines) else 'no'}; "
                 f"checked line: {'yes' if any(line.startswith(b'checked=') for line in lines) else 'no'}")
    try:
        count, stale = refresh.tracker_count(refresh.Quire("lc", journal, "always", asana=True))
        if type(count) is not int or count < 0:
            raise ValueError("invalid count")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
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


def refresh_once(journal, base):
    """Run the worker once, draw the prompt and return (problem, badges shown)."""
    try:
        worker = subprocess.run([sys.executable, "-B", str(ROOT / "prompt/refresh.py"), str(journal)],
                                timeout=4 * TRACKER_SECONDS, stdin=subprocess.DEVNULL, capture_output=True,
                                env=tracker_env(base))
    except subprocess.TimeoutExpired:
        return f"the refresh worker did not finish in {4 * TRACKER_SECONDS} s", {}
    except OSError as exc:
        return f"the refresh worker could not run ({type(exc).__name__})", {}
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
        return f"the prompt could not be drawn (status {drawn.returncode})", {}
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
        for kind, (setting, _expected) in entries.items():
            value = "true" if setting is True else json.dumps(setting)
            config += f'[{LABELS[kind]}]\npath = "."\nvisibility = "always"\ngit = false\n{kind} = {value}\n\n'
        (journal / "quire.toml").write_text(config)
        start = time.monotonic()
        problem, shown = refresh_once(journal, base)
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


def agent_start(report, journal, base, agent, action, limit, start):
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
    first, status = None, None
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
    ended = "exited by itself"
    if status is None:
        ended = "ended by the check with SIGTERM"
        stopped = time.monotonic()
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            pass
        while status is None and time.monotonic() - stopped < EXIT_SECONDS:
            terminal.drain()
            time.sleep(0.05)
            status = reaped(pid)
        if status is None:
            ended = f"killed, because it was still running {EXIT_SECONDS} s after SIGTERM"
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass
            os.waitpid(pid, 0)
    terminal.drain()
    received = terminal.received
    os.close(master)
    seconds = time.monotonic() - began
    try:
        values = dict(line.split("=", 1) for line in record.read_text().splitlines())
    except (OSError, ValueError):
        values = {}
    passed_on = values.get("count") == "1" and values.get("first") == action
    in_journal = values.get("directory") == os.path.realpath(journal)
    exit_text = "still running" if status is None else f"signal {-status}" if status < 0 else f"status {status}"
    details = [
        f"{shown} through `{journal.name} {action}`; {ended} after {seconds:.1f} s; exit: {exit_text}",
        f"{received} bytes on the terminal" + (f", the first after {first - began:.1f} s" if first is not None else ""),
        f"received the one argument `{action}`: {'yes' if passed_on else 'no'}; "
        f"started in the journal: {'yes' if in_journal else 'no'}",
    ]
    if not values:
        reason = "Quire did not start the agent command"
    elif not passed_on or not in_journal:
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
    return journal


def commit(env):
    try:
        done = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, env=env, check=True,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=LOCAL_SECONDS)
        return done.stdout.decode().strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def main():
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
    args = parser.parse_args()
    if args.agent_seconds < 1:
        parser.error("--agent-seconds must be at least 1")
    repository = args.issues or PUBLIC_REPOSITORY
    try:
        # The same rules as a quire.toml entry.
        refresh.Quire("lc", ROOT, "always", todoist=args.todoist)
        refresh.Quire("lc", ROOT, "always", issues=repository)
    except ValueError as exc:
        parser.error(str(exc).removeprefix("lc: "))

    try:
        base = Path(os.path.realpath(tempfile.mkdtemp(prefix="quire-live-check.")))
        journal = build_journal(base)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"Could not make the disposable journal: {type(exc).__name__}", file=sys.stderr)
        return 2
    env = tracker_env(base)
    found = bash_version(local_env(base))
    print(f"Quire live check on {datetime.now(timezone.utc):%Y-%m-%d} (UTC), toolkit commit {commit(local_env(base))}")
    print(f"{platform.system()} {platform.machine()}, Python {platform.python_version()}, "
          f"Bash {'%d.%d' % found if found else 'not found'}")
    print("Read-only against the trackers. Everything written is under the directory named at the end.")
    print()
    report = Report()
    wanted = {}

    if args.todoist:
        argv = worker_argv(journal, todoist=args.todoist)
        tasks = tracker_read(report, "todoist read", "td", argv, env,
                             lambda data: worker_count(journal, data, todoist=args.todoist),
                             "the filter given with --todoist", "tasks", "td auth login")
        wanted["todoist"] = ("The Todoist read did not pass." if tasks is None
                             else (args.todoist, expected_badge("t", tasks)))
    else:
        tracker_read(report, "todoist read", "td", ["td", "inbox", "--all", "--json"], env,
                     refresh.todoist_count, "the inbox, as no filter was given", "tasks", "td auth login")
        wanted["todoist"] = ("The badge reads a saved filter. Pass --todoist FILTER with the name of one "
                             "to run that read and compare the prompt.")

    argv = worker_argv(journal, issues=repository)
    where = "the repository given with --issues" if args.issues else f"the public repository {PUBLIC_REPOSITORY}"
    issues = tracker_read(report, "github read", "gh", argv, env,
                          lambda data: worker_count(journal, data, issues=repository),
                          f"open issues assigned to this account in {where}", "issues", "gh auth login")
    wanted["issues"] = ("The GitHub read did not pass." if issues is None
                        else (repository, expected_badge("i", issues)))

    asana = asana_file(report, args.asana, journal)
    wanted["asana"] = ("No Asana file was read." if asana is None
                       else (True, expected_badge("a", *asana)))

    badges(report, journal, base, wanted)
    agent_start(report, journal, base, args.agent, args.action, args.agent_seconds, args.start_agent)

    counts = {status: [r.name for r in report.results if r.status == status]
              for status in ("passed", "failed", "skipped")}
    print()
    print(f"Result: {len(counts['passed'])} passed, {len(counts['failed'])} failed, "
          f"{len(counts['skipped'])} skipped.")
    if counts["failed"]:
        print(f"Failed: {', '.join(counts['failed'])}.")
    if counts["skipped"]:
        print(f"Not a full pass. Skipped: {', '.join(counts['skipped'])}.")
    elif not counts["failed"]:
        print("A full pass: every check ran and passed.")
    print(f"The journal is at {journal}. Nothing was removed. Delete {base} when you are done.")
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
