"""Refresh a journal's prompt once, or keep its cache fresh with --watch."""

import argparse
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
import errno
import fcntl
from hashlib import sha256
import json
import locale
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import traceback

LOCAL_SECONDS = 30
TRACKER_SECONDS = 600
IDLE_SECONDS = 300
# A stored tracker count older than this is not shown after a restart.
STATE_SECONDS = 86400
# upgrade() requires this as the last line of a replacement, so a copy cut
# short by an interrupted write is never run. Keep it out of every other line.
END_MARKER = b"# End of refresh.py. The worker restarts only into a copy that ends with this line."
# A journal file larger than this shows "?" instead of a count.
MAX_FILE_BYTES = 1 << 20
LOG_BYTES = 1 << 16
# The prompt reader stops at a line of this many characters or more.
READER_LINE = 8192
CONFIG_ERRORS = (OSError, ValueError, TypeError, AttributeError, RuntimeError)
SCRIPT = Path(__file__).absolute()
# Defines journal_protection, which the journal commands also call.
PROTECTION = SCRIPT.parent.parent / "bin/journal-protection.sh"
# Each Git read may take this long, and so may the commit check.
GIT_SECONDS = 5
# The log says a commit check runs again after this many cycles without a
# failure, so a check that fails every other cycle is not reported each time.
CHECK_STEADY = 10
LABEL = "[a-z][a-z0-9]*"
SETTINGS = ("path", "visibility", "asana", "todoist", "issues", "git", "checks")
# A report of missing badges names this many per cause and counts the rest.
INVALID_SHOWN = 20
# A report of an entry whose path cannot be encoded shows this many
# characters of the path, from its end.
PATH_SHOWN = 200
# A one-time refresh and --diagnose exit with this when a configured badge
# is missing: a section is invalid, or the cache file cannot encode the path
# of an entry. An uncaught error exits with 1 and argparse with 2.
INVALID_STATUS = 3
# The file in a cache directory that holds its journal's resolved path.
RECORD = "journal"
# No path is longer than this, so a larger file is not a record.
RECORD_BYTES = 1 << 16
# Where removable and network volumes are usually mounted. --stale-caches
# does not call a journal under one of these gone unless a volume is
# mounted above where it was.
MOUNT_PARENTS = ("/Volumes", "/media", "/mnt", "/run/media")


CHECK_SECONDS = 20
CHECK_BYTES = 32768
CHECK_NAME = r"[a-z][a-z0-9_-]{0,31}"


@dataclass(frozen=True)
class Check:
    name: str
    command: tuple[str, ...]
    interval: str
    seconds: int
    label: str
    level: str


def parse_checks(settings):
    if not isinstance(settings, dict) or len(settings) > 16:
        raise ValueError("expected a table of at most 16 checks")
    checks = []
    labels = set()
    for name, spec in settings.items():
        if not re.fullmatch(CHECK_NAME, name) or name == "inbox":
            raise ValueError(f"invalid check name {quoted(name)}")
        if not isinstance(spec, dict) or not {"command", "interval"} <= spec.keys() <= {
                "command", "interval", "label", "level"}:
            raise ValueError(f"{name}: expected command and interval, with optional label and level")
        label = spec.get("label", name)
        if not isinstance(label, str) or not re.fullmatch(CHECK_NAME, label) or label == "inbox":
            raise ValueError(f"{name}: invalid check label")
        if label in labels:
            raise ValueError(f"{name}: duplicate check label {label}")
        labels.add(label)
        level = spec.get("level", "warning")
        if level not in ("info", "warning", "critical"):
            raise ValueError(f"{name}: expected info, warning or critical for level")
        command = spec["command"]
        if (not isinstance(command, list) or not command
                or not all(isinstance(arg, str) and "\0" not in arg for arg in command)
                or not command[0].startswith(("./", "/"))):
            raise ValueError(f"{name}: expected an argument array starting with ./script or /path/to/script")
        interval = spec["interval"]
        match = isinstance(interval, str) and re.fullmatch(r"([1-9][0-9]{0,5})([mhdw])", interval)
        if not match:
            raise ValueError(f"{name}: expected a positive interval such as 30m, 2h, 1d or 1w")
        seconds = int(match[1]) * {"m": 60, "h": 3600, "d": 86400, "w": 604800}[match[2]]
        checks.append(Check(name, tuple(command), interval, seconds, label, level))
    return tuple(checks)


@dataclass
class Quire:
    label: str
    root: Path
    visibility: str
    asana: bool = False
    todoist: str = ""
    issues: str = ""
    git: bool = True
    checks: tuple[Check, ...] = ()

    def __post_init__(self):
        # The caller names the section, so these messages do not.
        if not re.fullmatch(LABEL, self.label):
            raise ValueError("use lowercase letters and digits for prompt labels")
        if self.visibility not in ("always", "local", "attention", "off"):
            raise ValueError("invalid visibility")
        # Bash's read drops a NUL, so the row would match another directory.
        if any(c in str(self.root) for c in "\t\n\r\0"):
            raise ValueError("unsupported path")
        if not isinstance(self.git, bool):
            raise ValueError("expected git boolean")
        if not isinstance(self.asana, bool) or not isinstance(self.todoist, str):
            raise ValueError("expected asana boolean or todoist filter name")
        if self.todoist.startswith("-"):
            raise ValueError("use a Todoist filter name or id")
        # A false or empty value of any type means no tracker, as for asana.
        if self.issues and not (isinstance(self.issues, str) and re.fullmatch(r"[\w.-]+/[\w.-]+", self.issues)):
            raise ValueError("use owner/repo for issues")
        if sum(map(bool, (self.asana, self.todoist, self.issues))) > 1:
            raise ValueError("choose one tracker")


class CacheError(Exception):
    """The cache path is not a directory this user owns."""


def cache_home():
    """Name the directory that holds Quire's caches.

    It is XDG_CACHE_HOME, or HOME/.cache when that is unset, empty or
    relative. _quire_prompt_cache in prompt.sh reads the same two variables.
    """
    base = os.environ.get("XDG_CACHE_HOME", "")
    if not base.startswith("/"):
        base = os.environ.get("HOME", "")
        if not base.startswith("/"):
            raise CacheError("no place for the cache: set HOME or XDG_CACHE_HOME to an absolute path")
        base += "/.cache"
    return Path(base)


def resolved(root):
    """Return the path of a directory with symlinks resolved, as named on disk.

    realpath() keeps each name as the caller spelled it. A macOS volume
    usually ignores case, so `Garden` and `garden` are one directory there,
    and one cache needs one name for it. F_GETPATH gives the path the
    kernel holds for an open directory, with every name as it is stored.
    It also folds /System/Volumes/Data/x into /x. A directory that cannot
    be opened keeps the spelling it was given. On a volume that tells case
    apart the two answers are the same. Other systems are left with
    realpath(): Linux has no call that is known to give the stored name.

    _quire_prompt_path in prompt.sh gets the same answer from `/bin/pwd -P`,
    which asks the kernel in the same way. Change the two together.
    """
    real = os.path.realpath(root)
    if sys.platform != "darwin":
        return real
    try:
        # Searching needs no read permission, as `cd` needs none.
        fd = os.open(real, getattr(os, "O_SEARCH", os.O_RDONLY) | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            stored = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0]
        finally:
            os.close(fd)
    except (OSError, ValueError):
        return real
    return os.fsdecode(stored) if stored.startswith(b"/") else real


def cache_dir(root):
    """Name the cache directory of the journal at root.

    It sits in the cache home, in a directory named by the SHA-256 of the
    journal's resolved path. Nothing in a journal can then supply the files
    the prompt reads, a path of any length or content gives one safe name,
    and a symlink shares the cache of its target, as does another spelling
    of a name on a volume that ignores case. _quire_prompt_cache in
    prompt.sh names the same directory. Change the two together.
    """
    return cache_home() / "quire" / sha256(os.fsencode(resolved(root))).hexdigest()


def logical(directory):
    """Make a directory name absolute as Bash's `cd -L` does.

    A relative name is joined to PWD when that still names the working
    directory, so the path is spelled as the shell that runs this spells
    it, and a `local` badge matches that shell's PWD. getcwd() gives the
    name on disk, which resolves symlinks and, on a file system that
    ignores case, can differ in case from what the shell shows.
    """
    here = os.environ.get("PWD", "")
    try:
        if not here.startswith("/") or not os.path.samefile(here, "."):
            here = os.getcwd()
    except OSError:
        here = os.getcwd()
    return Path(os.path.normpath(os.path.join(here, directory)))


def open_regular(path):
    # A journal can hold a FIFO, or a symlink to a device or a huge file.
    # Opening without blocking and checking the open descriptor leaves no
    # gap between the check and the read. Symlinks to regular files stay
    # allowed because todo, pick and dump follow them too.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC)
    try:
        status = os.fstat(fd)
        if not stat.S_ISREG(status.st_mode):
            raise ValueError(f"{path} is not a regular file")
        if status.st_size > MAX_FILE_BYTES:
            raise ValueError(f"{path} is larger than {MAX_FILE_BYTES} bytes")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def read_small(path):
    with open_regular(path) as file:
        data = file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValueError(f"{path} is larger than {MAX_FILE_BYTES} bytes")
    return data


def count_lines(path, prefix):
    # Split on newlines only, as sed, awk and grep do. The file may grow
    # after the size check, so the budget also applies while reading.
    count, budget = 0, MAX_FILE_BYTES
    with open_regular(path) as file:
        while line := file.readline(budget + 1):
            budget -= len(line)
            if budget < 0:
                raise ValueError(f"{path} is larger than {MAX_FILE_BYTES} bytes")
            count += line.startswith(prefix)
    return count


def cut(text):
    return text if len(text) <= 40 else text[:40] + "..."


def quoted(text):
    # Bounded ASCII, because the text comes from the file and goes to a terminal.
    return ascii(cut(text))


def load(path):
    """Return the enabled entries and a (label, reason) pair for each invalid section.

    A file that cannot be read as a set of sections raises instead, and the
    caller then polls nothing. A half-typed line is rarely valid TOML, so
    an edit in progress pauses the worker. A setting outside every section
    is what a deleted header leaves behind and belongs to no label. An
    invalid section is not returned, so nothing is read or asked for it.
    """
    entries = tomllib.loads(read_small(path).decode())
    for label, settings in entries.items():
        if not isinstance(settings, dict):
            raise ValueError(f"{quoted(label)}: expected a section, not a setting outside one")
    quires, invalid = [], []
    for label, settings in entries.items():
        try:
            unknown = [name for name in settings if name not in SETTINGS]
            if unknown:
                raise ValueError(f"unknown setting {quoted(unknown[0])}")
            if "visibility" not in settings:
                raise ValueError("missing visibility")
            if not isinstance(settings.get("path", "."), str):
                raise ValueError("expected path string")
            # Match Bash's logical PWD, including a configured symlink.
            root = Path(os.path.abspath(path.parent / Path(settings.pop("path", ".")).expanduser()))
            checks = parse_checks(settings.pop("checks", {}))
            quire = Quire(label, root, checks=checks, **settings)
        except CONFIG_ERRORS as exc:
            invalid.append((label, str(exc)))
            continue
        if quire.visibility != "off":
            quires.append(quire)
    return quires, invalid


def invalid_lines(invalid):
    """Return a line for each invalid section, for a terminal.

    A label of valid form has no length limit and a file can hold many
    thousands of sections, so both the lines and their number are bounded.
    """
    lines = [f"{cut(label) if re.fullmatch(LABEL, label) else quoted(label)}: {reason}"
             for label, reason in invalid[:INVALID_SHOWN]]
    if len(invalid) > INVALID_SHOWN:
        lines.append(f"and {len(invalid) - INVALID_SHOWN} more")
    return lines


def label_summary(labels):
    """Name the first few valid labels for the log and count the rest."""
    names = [cut(label) for label in labels[:INVALID_SHOWN]]
    if len(labels) > INVALID_SHOWN:
        names.append(f"and {len(labels) - INVALID_SHOWN} more")
    return " ".join(names)


def invalid_summary(invalid):
    """Name the invalid sections for the log, or return an empty string.

    A valid label is written as it is, like those of other entries, up to
    the bounds of invalid_lines(). Any other label is counted and the
    reasons are left out, because both can quote the file.
    """
    labels = [label for label, _ in invalid if re.fullmatch(LABEL, label)]
    summary = label_summary(labels)
    unnamed = len(invalid) - len(labels)
    if unnamed:
        if summary:
            summary += " and "
        summary += f"{unnamed} section{'s' * (unnamed > 1)} with an invalid label"
    return summary


def query(*args):
    result = subprocess.run(
        args, timeout=15, check=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={**os.environ, "GH_PROMPT_DISABLED": "1"},
    )
    return json.loads(result.stdout)


def todoist_count(data):
    # Saved filters may have overlapping sections. Count each task once.
    if isinstance(data, list):
        data = {"results": data}
    ids = set()
    sections = data.get("sections", [data])
    if not isinstance(sections, list) or data.get("nextCursor") or data.get("next_cursor"):
        raise ValueError("incomplete Todoist response")
    for section in sections:
        if section.get("nextCursor") or section.get("next_cursor") or not isinstance(section["results"], list):
            raise ValueError("incomplete Todoist response")
        for task in section["results"]:
            if not task["id"]:
                raise ValueError("missing task id")
            ids.add(task["id"])
    return len(ids)


def asana_checked(text):
    # Epoch seconds and a timestamp with a UTC offset each name one instant.
    # The local form without an offset is read as the first of the two times
    # it can mean in the hour that repeats when clocks go back.
    if re.fullmatch("[0-9]{1,12}", text):
        return int(text)
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()
    except ValueError:
        checked = datetime.fromisoformat(text)
        if checked.tzinfo is None:
            raise ValueError("expected a UTC offset") from None
        return checked.timestamp()


def tracker_count(quire):
    if quire.asana:
        text = read_small(cache_dir(quire.root) / "asana").decode()
        values = dict(line.split("=", 1) for line in text.splitlines())
        age = time.time() - asana_checked(values["checked"])
        return int(values["overdue"]), not (-60 <= age <= 2 * TRACKER_SECONDS)
    if quire.todoist:
        data = query("td", "filter", "view", quire.todoist, "--all", "--json")
        return todoist_count(data), False
    search = f"repo:{quire.issues} is:issue is:open assignee:@me"
    data = query("gh", "api", "-X", "GET", "search/issues", "-f", f"q={search}", "-f", "per_page=1")
    if data["incomplete_results"] is not False:
        raise ValueError("incomplete issue search")
    return data["total_count"], False


STATE = re.compile(rb"1\t([0-9a-f]{64})\t([0-9]{1,9})\t([0-9]{1,12})\n")


def tracker_key(quire):
    # Name what is counted, so a stored count is never shown for another
    # filter, repository or Asana file under the same label.
    if quire.asana:
        setting = ["asana", str(quire.root)]
    elif quire.todoist:
        setting = ["todoist", quire.todoist]
    else:
        setting = ["issues", quire.issues]
    return sha256(json.dumps(setting).encode()).hexdigest()


def load_state(path, key):
    """Return the stored (count, time read) for this tracker setting, or None.

    Only a whole match of the one-line format, the expected key and a
    recent time are accepted.
    """
    try:
        match = STATE.fullmatch(read_small(path))
    except (OSError, ValueError):
        return None
    if not match or match[1].decode() != key:
        return None
    count, read = int(match[2]), int(match[3])
    # Allow the same clock skew as the Asana file.
    if not -60 <= time.time() - read <= STATE_SECONDS:
        return None
    return count, read


class Tracker:
    def __init__(self, quire, cache=None):
        self.quire = quire
        self.last_good = None
        self.next_check = 0
        self.badge = "-"
        # Without a cache directory the last count lives in memory only.
        self.state = cache / f"tracker-{quire.label}" if cache else None
        self.stored = None
        self.loaded = False
        # Why the last commit check could not run, the reasons reported
        # since it last ran steadily, and the cycles it has run since.
        self.check_failure = None
        self.check_logged = set()
        self.check_steady = 0

    def restore(self):
        # Read here, on the first poll, so the cache has been checked first.
        self.loaded = True
        if self.state:
            self.stored = load_state(self.state, tracker_key(self.quire))
            if self.stored:
                self.last_good = self.stored[0]

    def store(self, count):
        # The Asana file is read every cycle. Write when the count changes
        # and otherwise once per tracker interval.
        now = int(time.time())
        if not self.state or count >= 10**9:
            return
        if self.stored and self.stored[0] == count and 0 <= now - self.stored[1] < TRACKER_SECONDS:
            return
        try:
            replace_file(self.state, f"1\t{tracker_key(self.quire)}\t{count}\t{now}\n")
            self.stored = count, now
        except OSError:
            # The badge does not depend on the stored copy.
            pass

    def read(self):
        w = self.quire
        if not (w.asana or w.todoist or w.issues) or time.monotonic() < self.next_check:
            return self.badge
        if not self.loaded:
            self.restore()
        prefix = "a" if w.asana else "t" if w.todoist else "i"
        try:
            count, stale = tracker_count(w)
            if type(count) is not int or count < 0:
                raise ValueError("invalid count")
            self.last_good = count
            if not stale:
                self.store(count)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
            stale = True
        if self.last_good is None:
            self.badge = prefix + "?"
        elif stale:
            self.badge = f"{prefix}{self.last_good}~"
        else:
            self.badge = f"{prefix}{self.last_good}" if self.last_good else "-"
        if not w.asana:
            self.next_check = time.monotonic() + TRACKER_SECONDS
        return self.badge


def load_trackers(config, previous=()):
    # Preserve poll deadlines and last-good counts only for unchanged entries.
    # A new or changed entry starts from the count stored in the cache.
    # Return the invalid sections as well, as load() does.
    by_label = {tracker.quire.label: tracker for tracker in previous}
    try:
        cache = cache_dir(config.parent)
    except CacheError:
        # prepare_cache reports this. Until then the counts live in memory.
        cache = None
    trackers = []
    quires, invalid = load(config)
    for quire in quires:
        old = by_label.get(quire.label)
        # Editing periodic checks must not make a remote tracker due.
        if old and replace(old.quire, checks=quire.checks) == quire:
            old.quire = quire
            trackers.append(old)
        else:
            trackers.append(Tracker(quire, cache))
    return trackers, invalid


def git_state(root):
    # A watcher can inherit another repository's Git environment.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")

    def git(*args):
        return subprocess.check_output(
            ["git", "--no-optional-locks", *args], cwd=root, env=env, timeout=GIT_SECONDS,
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    try:
        # Git ends its answer with one newline. Any before it belong to the path.
        if (root / ".git").exists() and os.path.samefile(root, git("rev-parse", "--show-toplevel").removesuffix(b"\n")):
            committed = int(git("log", "-1", "--no-show-signature", "--format=%ct", "HEAD"))
            changes = git("status", "--porcelain", "--untracked-files=normal")
            # The reader takes at most 12 digits. A time more than a day ahead
            # of this clock is a wrong date or a wrong unit, not clock skew.
            if 0 <= committed < min(time.time() + 86400, 10**12):
                return committed, int(bool(changes)), False
    except subprocess.TimeoutExpired:
        # The third value tells row() that Git hangs in this journal.
        return "-", 0, True
    except (OSError, ValueError, subprocess.SubprocessError):
        # Missing Git, unborn HEAD or a failed status must not hide local counts.
        pass
    return "-", 0, False


@contextmanager
def check_process(command, root, env, stdout):
    # Descendants can outlive a script. A session of its own lets a check
    # that runs out of time be ended whole. A signal sent to the
    # worker's process group no longer reaches that session, so SIGTERM
    # and SIGHUP end the check before they end the worker. Python only
    # lets its main thread set a handler. A signal that is ignored, or
    # handled outside Python, is left as it is.
    running = []

    def end_check():
        for process in running:
            if process.returncode is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except OSError:
                    pass

    def terminated(signum, _frame):
        # Hand the signal back to whatever handled it before. Nothing
        # here may raise, or the worker would outlive the signal.
        end_check()
        try:
            signal.signal(signum, previous.get(signum, signal.SIG_DFL))
            os.kill(os.getpid(), signum)
        except (OSError, ValueError, TypeError):
            pass

    # Read the earlier handlers before any of ours can run.
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for signum in (signal.SIGTERM, signal.SIGHUP):
            earlier = signal.getsignal(signum)
            if earlier is signal.SIG_DFL or callable(earlier):
                previous[signum] = earlier
    try:
        for signum in previous:
            signal.signal(signum, terminated)
        running.append(subprocess.Popen(
            command, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.DEVNULL,
            start_new_session=True,
        ))
        yield running[0]
    finally:
        end_check()
        for process in running:
            process.wait()
        for signum, earlier in previous.items():
            signal.signal(signum, earlier)


def checks_off(root, label):
    """Say whether a plain `git commit` in this journal would run no checks.

    Return that answer and, when the question could not be put, a short
    reason for the log, otherwise None. The answer comes from the function
    that bin/quire and dump call, so the badge and those commands cannot
    disagree. It returns 1 when protect has been run but Git no longer
    reaches its hooks, and 3 when protect has not been run and the hooks
    path Git is configured with, in the journal or for the user, names a
    missing directory. Status 2 means commits are blocked, which Git
    reports itself. The reason names no path and quotes no output.
    """
    # Bash would run a file named by BASH_ENV and define the functions the
    # caller exported, either of which could stand in for git or source.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GIT_", "BASH_FUNC_")) and k != "BASH_ENV"}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
    script = 'source "$1/journal-protection.sh" || exit 0; journal_protection "$1" "$2"'
    try:
        if not (root / ".git").exists():
            return False, None
        if not PROTECTION.is_file():
            return False, f"cannot find {PROTECTION.name}"
        command = ["bash", "-c", script, "bash", str(PROTECTION.parent), label]
        with check_process(command, root, env, subprocess.DEVNULL) as process:
            status = process.wait(GIT_SECONDS)
    except subprocess.TimeoutExpired:
        return False, "timed out"
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return False, f"cannot run Bash: {type(exc).__name__}"
    if status in (1, 3):
        return True, None
    return False, None if status in (0, 2) else f"unexpected status {status}"


def row(tracker):
    w = tracker.quire
    try:
        projects = w.root / "projects"
        if not projects.is_dir():
            raise FileNotFoundError
        tasks = sum(count_lines(path, b"- [ ] ") for path in projects.glob("[!.]*/TODO.md"))
        inbox = count_lines(w.root / "inbox.md", b"- ")
    except (OSError, ValueError):
        tasks = inbox = "?"
    badge = tracker.read()
    committed, dirty, hung = git_state(w.root) if w.git else ("-", 0, False)
    unchecked, tracker.check_failure = False, None
    if hung:
        # The check would wait on the same Git for as long again.
        tracker.check_failure = "a Git read timed out"
    elif w.git:
        unchecked, tracker.check_failure = checks_off(w.root, w.label)
    expires = int(time.time()) + 3 * LOCAL_SECONDS
    line = f"{w.root}\t{w.visibility}\t{w.label}\t{tasks}\t{inbox}\t{badge}\t{expires}\t{committed}\t{dirty}"
    # Bash cannot resolve its working directory while drawing a prompt, so
    # give it the resolved path to compare as well. Leave the field out when
    # it names nothing new, holds a character the row format cannot carry,
    # or would make the line too long to read. Bytes are never fewer than
    # the characters Bash counts.
    # A target whose name is not valid text resolves to a string the cache
    # file cannot encode, which is a ValueError. Resolving does not raise
    # for any path that loads today, but an error there must cost one field
    # and not the other badges their refresh.
    try:
        physical = resolved(w.root)
        physical.encode(locale.getpreferredencoding(False))
    except (OSError, ValueError):
        physical = str(w.root)
    if (physical != str(w.root) and not any(c in physical for c in "\t\n\r")
            and len(os.fsencode(f"{line}\t{physical}")) < READER_LINE):
        line += f"\t{physical}"
    if unchecked:
        # The eleventh field marks a journal whose commits are not checked.
        # The reader takes whatever follows the ninth field as the tenth, so
        # a row without a resolved path repeats its own path there. No other
        # field holds a tab. The mark is left out when it would make the
        # line too long to read.
        marked = line + (f"\t{w.root}" if line.count("\t") == 8 else "") + "\t1"
        if len(os.fsencode(marked)) < READER_LINE:
            line = marked
    return line + "\n"


def replace_file(path, text):
    # mkstemp gives the file to this user alone, mode 0600.
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb" if isinstance(text, bytes) else "w") as file:
            file.write(text)
        os.replace(temporary, path)
    except BaseException:
        # A full disk must not leave one temporary file per cycle.
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def read_record(name, dir_fd=None, *, locked=False):
    """Read a small record in a cache directory, or return None.

    The record is a regular file of this user's that holds the bytes of
    the path and nothing else. A symlink at its name is not followed.
    """
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC | os.O_NOFOLLOW
    try:
        fd = os.open(name, flags, dir_fd=dir_fd)
    except OSError:
        return None
    try:
        status = os.fstat(fd)
        if (not stat.S_ISREG(status.st_mode) or status.st_uid != os.geteuid()
                or not 0 < status.st_size <= RECORD_BYTES):
            return None
        if locked:
            # Probe only the dedicated watcher record. Taking even a shared
            # lock on "lock" could make a new worker lose its election.
            if status.st_nlink != 1 or status.st_mode & 0o077:
                return None
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                return None
        data = os.read(fd, RECORD_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    return data if len(data) == status.st_size else None


def record_journal(cache, journal):
    """Keep the journal's resolved path in its cache directory.

    The directory's name is a digest, which cannot be turned back into the
    path, so --stale-caches reads the path from here. The file holds the
    bytes that were hashed, with no newline added and no encoding applied.
    A path may end in a newline or hold bytes that are not text, and it
    reads back as it was. The digest of the file is the directory's name,
    which tells a whole record from a damaged or foreign one. It is
    written when missing or different and replaced whole, like `counts`.
    A record that others could read or write is replaced too, so the file
    is always this user's alone.
    """
    path = cache / RECORD
    try:
        private = stat.S_IMODE(os.lstat(path).st_mode) & 0o077 == 0
    except OSError:
        private = False
    if private and read_record(path) == journal:
        return
    try:
        replace_file(path, journal)
    except OSError:
        # No badge depends on the record. A full disk fails `counts` too,
        # and that failure is the one reported.
        pass


def existing_above(base):
    """Return the cache home, or the nearest path above it that exists.

    Raise CacheError when a cache home could not be made there. Every mode
    calls this first, also the one that creates nothing, so they all
    refuse the same values.
    """
    parent = base
    while not os.path.exists(parent):
        # makedirs would report a symlink to nothing as a file that exists.
        if os.path.islink(parent):
            raise CacheError(f"refusing to use {base}: {parent} is a symlink whose target does not exist")
        parent = parent.parent
    # Create nothing in a directory that belongs to someone else. A root
    # shell that keeps the user's HOME would leave them a cache home that
    # their own worker then refuses.
    if os.stat(parent).st_uid != os.geteuid():
        raise CacheError(f"refusing to use {base}: {parent} is not a directory you own")
    if parent != base and not os.path.isdir(parent):
        # A file stands where a directory above the cache home should be.
        raise CacheError(f"refusing to use {base}: it must be a directory you own")
    return parent


def prepare_cache(root):
    journal = os.fsencode(resolved(root))
    cache = cache_home() / "quire" / sha256(journal).hexdigest()
    # The user chooses the directory that holds the caches, which may be a
    # symlink to another disk. It only has to be theirs, so a shared
    # directory such as /tmp is refused.
    base = cache.parent.parent
    existing_above(base)
    try:
        os.makedirs(base, 0o700, exist_ok=True)
    except (FileExistsError, NotADirectoryError):
        # A file stands where the cache home or a directory above it should be.
        raise CacheError(f"refusing to use {base}: it must be a directory you own") from None
    status = os.stat(base)
    if not stat.S_ISDIR(status.st_mode) or status.st_uid != os.geteuid():
        raise CacheError(f"refusing to use {base}: it must be a directory you own")
    # The two below it are Quire's own. No one else may write to them, so
    # only this user's processes can put a file where the prompt reads one
    # or swap a directory between this check and a later write.
    for path in (cache.parent, cache):
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
        status = os.lstat(path)
        if not stat.S_ISDIR(status.st_mode) or status.st_uid != os.geteuid() or status.st_mode & 0o022:
            raise CacheError(f"refusing to use {path}: it must be a directory you own "
                             "that no one else can write to, not a symlink")
    record_journal(cache, journal)
    return cache


def printable(text):
    # ASCII without control characters as it is, anything else escaped,
    # because a recorded path is data and goes to a terminal.
    return text if text.isascii() and text.isprintable() else ascii(text)


def perhaps_unmounted(journal):
    """Say whether a missing journal may be on a volume that is not mounted.

    That is so when its path is under one of MOUNT_PARENTS and no
    directory between the two is a mount point. With a volume mounted
    above where the journal was, its absence is a fact about that volume.
    """
    for parent in MOUNT_PARENTS:
        if journal.startswith(parent + "/"):
            above = os.path.dirname(journal)
            while above != parent:
                if os.path.ismount(above):
                    return False
                above = os.path.dirname(above)
            return True
    return False


@contextmanager
def cache_entry(name, quire_fd):
    """Open a private cache directory and check the journal record against its name."""
    if not re.fullmatch("[0-9a-f]{64}", name):
        raise CacheError("not named by a digest, so Quire did not make it")
    try:
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                     dir_fd=quire_fd)
    except OSError as exc:
        try:
            link = stat.S_ISLNK(os.lstat(name, dir_fd=quire_fd).st_mode)
        except OSError:
            link = False
        if link:
            raise CacheError("a symlink, which is not followed")
        if exc.errno == errno.ENOTDIR:
            raise CacheError("not a directory")
        raise CacheError(f"cannot be opened ({errno.errorcode.get(exc.errno, exc.errno)})")
    try:
        status = os.fstat(fd)
        if status.st_uid != os.geteuid() or status.st_mode & 0o022:
            raise CacheError("not yours alone to write to, so nothing in it is read")
        record = read_record(RECORD, dir_fd=fd)
        if record is None:
            raise CacheError("no journal path is recorded in it")
        if sha256(record).hexdigest() != name:
            raise CacheError("the journal path recorded in it does not give its name")
        yield fd, os.fsdecode(record)
    finally:
        os.close(fd)


def judge_cache(name, quire_fd):
    try:
        with cache_entry(name, quire_fd) as (_, journal):
            return judge_journal(journal)
    except CacheError as exc:
        return "unknown", str(exc)


def judge_journal(journal):
    shown = f"journal {printable(journal)}"
    # A journal is a directory that holds quire.toml and still resolves to
    # the recorded path. Any other answer than "not there" is not judged:
    # a directory that cannot be searched may hold the journal still.
    for path, missing in ((journal, "is gone"), (os.path.join(journal, "quire.toml"), "holds no quire.toml")):
        try:
            os.stat(path)
        except (FileNotFoundError, NotADirectoryError):
            if path == journal and perhaps_unmounted(journal):
                return "unknown", f"{shown} is not there, and may be on a volume that is not mounted"
            return "stale", f"{shown} {missing}"
        except (OSError, ValueError) as exc:
            code = errno.errorcode.get(exc.errno, exc.errno) if isinstance(exc, OSError) else type(exc).__name__
            return "unknown", f"{shown} cannot be checked ({code})"
        if path == journal:
            now = resolved(journal)
            if now != journal:
                return "stale", f"{shown} now resolves to {printable(now)}, which has a cache of its own"
    return "used", None


@contextmanager
def cache_root(quire):
    """Open the cache tree for inspection without creating it."""
    base = quire.parent
    if existing_above(base) != base:
        yield None
        return
    try:
        status = os.stat(base)
        if not stat.S_ISDIR(status.st_mode) or status.st_uid != os.geteuid():
            raise CacheError(f"refusing to use {base}: it must be a directory you own")
        os.lstat(quire)
    except FileNotFoundError:
        yield None
        return
    except NotADirectoryError:
        raise CacheError(f"refusing to use {base}: it must be a directory you own") from None
    refused = CacheError(f"refusing to use {quire}: it must be a directory you own "
                         "that no one else can write to, not a symlink")
    try:
        quire_fd = os.open(quire, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):
            raise refused from None
        raise
    try:
        # The open directory is the one checked, whatever its name leads to later.
        status = os.fstat(quire_fd)
        if status.st_uid != os.geteuid() or status.st_mode & 0o022:
            raise refused
        yield quire_fd
    finally:
        os.close(quire_fd)


def stale_caches():
    """List the cache directories whose journal no longer exists.

    A cache directory is never removed by Quire, so one stays behind for
    each journal that is moved, renamed or deleted. This prints those, and
    separately the ones that cannot be judged. It creates, changes and
    deletes nothing. The cache home is held to the rules of prepare_cache,
    and raises CacheError when it does not meet them.
    """
    quire = cache_home() / "quire"
    with cache_root(quire) as quire_fd:
        if quire_fd is None:
            print(f"No cache directories: {printable(str(quire))} does not exist.")
            return
        names = sorted(os.listdir(quire_fd))
        found = {"used": [], "stale": [], "unknown": []}
        for name in names:
            verdict, reason = judge_cache(name, quire_fd)
            found[verdict].append((name, reason))
    for verdict in ("stale", "unknown"):
        for name, reason in found[verdict]:
            print(f"{verdict}: {printable(str(quire / name))}\n    {reason}")
    print(f"{len(names)} entries in {printable(str(quire))}: {len(found['used'])} in use, "
          f"{len(found['stale'])} stale, {len(found['unknown'])} that cannot be judged.")


def watcher_stats(pids):
    """Ask ps for numbers only. The listing still works without ps."""
    try:
        output = subprocess.check_output(
            ["/bin/ps", "-p", ",".join(pids), "-o", "pid=,etime=,pcpu=,rss="],
            env={"LC_ALL": "C"}, stderr=subprocess.DEVNULL, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return {}
    stats = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) == 4 and all(re.fullmatch(rb"[0-9.:-]{1,32}", f) for f in fields):
            pid, elapsed, cpu, rss = (f.decode("ascii") for f in fields)
            if rss.isdigit():
                stats[pid] = elapsed, cpu, f"{int(rss) / 1024:.1f}"
    return stats


def list_watchers():
    rows = []
    with cache_root(cache_home() / "quire") as quire_fd:
        if quire_fd is not None:
            for name in os.listdir(quire_fd):
                try:
                    with cache_entry(name, quire_fd) as (fd, journal):
                        pid = read_record("watcher", fd, locked=True)
                        if pid and re.fullmatch(rb"[1-9][0-9]{0,9}", pid) and int(pid) < 1 << 31:
                            rows.append((journal, pid.decode("ascii")))
                except CacheError:
                    continue
    if not rows:
        print("No Quire watchers running in this cache home.")
        return
    stats = watcher_stats([pid for _, pid in rows])
    print(f"{'PID':>7}  {'ELAPSED':>12}  {'CPU%':>5}  {'RSS MiB':>7}  JOURNAL")
    for journal, pid in sorted(rows):
        elapsed, cpu, rss = stats.get(pid, ("-", "-", "-"))
        print(f"{pid:>7}  {elapsed:>12}  {cpu:>5}  {rss:>7}  {printable(journal)}")


def open_lock(path):
    # Never follow a symlink planted at a lock path.
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
    return os.fdopen(os.open(path, flags, 0o600), "a")


class Log:
    """Append worker failures to a small file in the cache.

    Entries name a stage, an exception type, a source line and for system
    errors a path. Exception messages are left out because they can quote
    journal or tracker data.
    """

    def __init__(self, cache):
        self.path = cache / "log"
        self.last = None
        # Digest of the last replacement script that upgrade() declined.
        self.refused = None
        # Labels of the entries last reported as left out of the cache.
        self.skipped = []
        # The invalid sections last reported, as invalid_summary() names them.
        self.invalid = ""

    def write(self, message):
        # A failure that repeats every cycle is recorded once.
        if message == self.last:
            return
        self.last = message
        try:
            try:
                if os.lstat(self.path).st_size >= LOG_BYTES:
                    os.replace(self.path, self.path.with_name("log.old"))
            except FileNotFoundError:
                pass
            with open_lock(self.path) as file:
                file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {os.getpid()} {message}\n")
        except OSError:
            pass

    def error(self, stage, exc):
        message = f"{stage}: {type(exc).__name__}"
        # Name the last line of this file on the way to the failure.
        lines = [frame.lineno for frame in traceback.extract_tb(exc.__traceback__)
                 if frame.filename == __file__]
        if lines:
            message += f" at {SCRIPT.name}:{lines[-1]}"
        if isinstance(exc, OSError):
            message += f" {errno.errorcode.get(exc.errno, exc.errno)}"
            if exc.filename is not None:
                message += f" {os.fsdecode(exc.filename)!r}"
        self.write(message)


def unwritable(trackers):
    """Return the entries whose path the cache file cannot encode.

    A directory name that is not valid text reaches Python as a string with
    lone surrogates. Writing one would fail the whole file, so these rows
    are left out and the other badges keep refreshing.
    """
    encoding = locale.getpreferredencoding(False)
    skipped = []
    for tracker in trackers:
        try:
            str(tracker.quire.root).encode(encoding)
        except ValueError:
            skipped.append(tracker)
    return skipped


def check_output(process):
    """Bound both time and bytes, including a descendant holding stdout open."""
    deadline = time.monotonic() + CHECK_SECONDS
    data = bytearray()
    with process.stdout, selectors.DefaultSelector() as reader:
        reader.register(process.stdout, selectors.EVENT_READ)
        while len(data) <= CHECK_BYTES:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not reader.select(remaining):
                raise subprocess.TimeoutExpired(process.args, CHECK_SECONDS)
            chunk = os.read(process.stdout.fileno(), CHECK_BYTES + 1 - len(data))
            if not chunk:
                status = process.wait(timeout=max(0, deadline - time.monotonic()))
                if status:
                    raise subprocess.CalledProcessError(status, process.args)
                return json.loads(data.decode("utf-8"))
            data.extend(chunk)
    raise ValueError("output too large")


def valid_result(count, items):
    return (type(count) is int and 0 <= count < 10**9 and isinstance(items, list)
            and all(isinstance(item, str) and item.isprintable() for item in items))


def run_check(cache, root, script, command):
    # Run the very bytes we approved, even if a pull replaces the script
    # while the worker is starting it. Relative data paths use the journal.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GIT_", "BASH_FUNC_")) and k not in ("BASH_ENV", "ENV", "CDPATH")}
    env.update(PWD=root, GIT_TERMINAL_PROMPT="0")
    with tempfile.TemporaryDirectory(dir=cache) as directory:
        copy = Path(directory) / "check"
        copy.write_bytes(script)
        copy.chmod(0o700)
        with check_process([copy, *command[1:]], root, env, subprocess.PIPE) as process:
            result = check_output(process)
    if not isinstance(result, dict) or not valid_result(result.get("count"), result.get("items", [])):
        raise ValueError("invalid check result")
    return result["count"], result.get("items", [])


@dataclass
class CheckState:
    approval: str = ""
    attempted: int = 0
    count: int | None = None
    items: list[str] = field(default_factory=list)
    error: str = ""


def check_path(cache, name):
    return cache / ("check-" + sha256(name.encode()).hexdigest())


class Periodic:
    """One approval and its latest observation, scoped to this configuration."""

    def __init__(self, cache, quire, check):
        self.check = check
        self.label = quire.label
        self.name = f"{quire.label}.{check.name}"
        self.root = resolved(quire.root)
        self.cache = cache
        self.path = check_path(cache, self.name)
        identity = [self.name, self.root, self.check.command, self.check.interval]
        self.key = sha256(json.dumps(identity).encode()).hexdigest()
        self.state = CheckState()
        data = read_record(self.path)
        if data:
            try:
                state = CheckState(**json.loads(data))
                if (isinstance(state.approval, str) and type(state.attempted) is int and 0 <= state.attempted < 10**12
                        and (state.count is None and state.items == [] or valid_result(state.count, state.items))
                        and isinstance(state.error, str) and state.error.isprintable()):
                    self.state = state
            except (ValueError, TypeError, RecursionError):
                pass
        self.problem = "untrusted"
        if self.state.approval:
            self.problem = "changed, needs trust"
            if self.state.approval.startswith(self.key) and re.fullmatch("[0-9a-f]{128}", self.state.approval):
                self.problem = ""

    def source(self):
        path = Path(self.root) / self.check.command[0]
        script = read_small(path)
        if not script.startswith(b"#!") or not os.access(path, os.X_OK):
            raise ValueError("expected an executable script with a shebang")
        return script, self.key + sha256(script).hexdigest()

    def verified_script(self):
        if not self.problem:
            try:
                script, approval = self.source()
                if approval == self.state.approval:
                    return script
                self.problem = "changed, needs trust"
            except (OSError, ValueError):
                self.problem = "script unavailable"
        return None

    def save(self):
        replace_file(self.path, json.dumps(asdict(self.state), ensure_ascii=False).encode())

    def trust(self):
        _, approval = self.source()
        self.problem = ""
        if self.state.approval != approval:
            self.state = CheckState(approval)
            self.save()

    def due(self, now):
        return not self.state.attempted or not 0 <= now - self.state.attempted < self.check.seconds

    def run(self, force=False):
        now = int(time.time())
        if self.problem or (not force and not self.due(now)):
            return
        script = self.verified_script()
        if script is None:
            return
        # Reserve this interval before starting. Even an interrupted worker
        # or a failed second write cannot cause a burst of repeated calls.
        self.state.attempted = now
        self.state.error = "interrupted"
        self.save()
        try:
            count, items = run_check(self.cache, self.root, script, self.check.command)
        except subprocess.TimeoutExpired:
            self.state.error = "timed out"
        except subprocess.CalledProcessError as exc:
            self.state.error = f"exit {exc.returncode}"
        except (ValueError, RecursionError):
            self.state.error = "invalid output"
        except (OSError, subprocess.SubprocessError):
            self.state.error = "could not run"
        else:
            self.state.count, self.state.items, self.state.error = count, items, ""
        self.state.attempted = int(time.time())
        self.save()

    def tokens(self):
        """Return inline and separate tokens from one observation, or None for a fresh zero."""
        # A script may change between deadlines, even for a sibling of
        # a manually refreshed check. Never republish its old count as fresh.
        self.verified_script()
        count = self.state.count
        if self.problem:
            inline = separate = "?"
        elif self.state.error:
            # Field 12 predates the distinction between failed and overdue.
            inline = "?" if count is None else f"{count}~"
            separate = "!" if count is None else f"{count}!"
        elif count is None:
            inline = separate = "?"
        elif self.due(int(time.time())):
            inline = separate = f"{count}~"
        elif not count:
            return None
        else:
            inline = separate = str(count)
        return f"{self.check.name}:{inline}", f"{self.check.label}:{self.check.level[0]}:{separate}"

    def show(self):
        prefix = f"{self.name} (every {self.check.interval})"
        if self.check.label != self.check.name:
            prefix += f" [prompt: {self.check.label}]"
        if self.problem:
            print(f"{prefix}  {self.problem}  {ascii(list(self.check.command))}")
        elif not self.state.attempted:
            print(f"{prefix}  trusted, never run")
        else:
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.state.attempted))
            count = self.state.count if self.state.count is not None else "?"
            status = f"  {self.state.error}" if self.state.error else ""
            if status and self.state.count is not None:
                status += ", showing last known result"
            print(f"{prefix}  {count}  {when}{status}")
            for item in self.state.items:
                print(f"  - {item}")


def with_tokens(line, checks):
    """Replace the two check fields, preferring the inline one if space is short."""
    fields = line.rstrip("\n").split("\t")[:11]
    tokens = [pair for check in checks if (pair := check.tokens())]
    if tokens and len(fields) >= 9:
        extra = fields.copy()
        if len(extra) == 9:
            extra.append(fields[0])
        if len(extra) == 10:
            extra.append("0")
        inline, separate = zip(*tokens)
        candidate = "\t".join([*extra, " ".join(inline)])
        extended = candidate + "\tv1 " + " ".join(separate)
        if len(os.fsencode(extended)) < READER_LINE:
            return extended + "\n"
        if len(os.fsencode(candidate)) < READER_LINE:
            return candidate + "\n"
    return "\t".join(fields) + "\n"


def check_arguments(arguments):
    parser = argparse.ArgumentParser(prog=f"{os.getenv('QUIRE_COMMAND', 'quire')} checks",
                                     description="Show cached periodic checks. Use LABEL.NAME for duplicate names.",
                                     allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--trust", metavar="NAME", help="approve a reviewed script and settings for automatic runs")
    mode.add_argument("--revoke", metavar="NAME", help="forget approval and results")
    mode.add_argument("--refresh", metavar="NAME", help="run one trusted check now")
    return parser, parser.parse_args(arguments)


def checks_cli(trackers, cache, parser, args):
    name = next((n for n in (args.trust, args.revoke, args.refresh) if n is not None), None)
    with ExitStack() as stack:
        if name is not None:
            lock = stack.enter_context(open_lock(cache / "checks.lock"))
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                parser.error("a check is running, try again shortly")
        checks = [Periodic(cache, t.quire, c) for t in trackers for c in t.quire.checks]
        if name is None:
            if not checks:
                print("No periodic checks configured.")
            for check in checks:
                check.verified_script()
                check.show()
            return
        matches = [c for c in checks if name in (c.name, c.check.name)]
        if not matches and args.revoke and re.fullmatch(rf"{LABEL}\.{CHECK_NAME}", name):
            # A disabled or removed entry can still have an approval on disk.
            try:
                check_path(cache, name).unlink()
            except FileNotFoundError:
                parser.error("unknown check")
            print(f"{name}  revoked")
            return
        if len(matches) != 1:
            parser.error("unknown check" if not matches else "ambiguous check, use LABEL.NAME")
        check = matches[0]
        if args.trust:
            try:
                check.trust()
            except (OSError, ValueError):
                parser.error("cannot approve, expected a readable executable script with a shebang (at most 1 MiB)")
        elif args.revoke:
            check.path.unlink(missing_ok=True)
            check.problem = "untrusted"
        else:
            check.run(force=True)
        # Publish only this badge's checks, without advancing the expiry
        # or polling trackers. Only the normal refresh creates new rows.
        try:
            lines = read_small(cache / "counts").decode().split("\n")
        except FileNotFoundError:
            lines = []
        for index, line in enumerate(lines):
            fields = line.split("\t")
            if len(fields) >= 9 and fields[2] == check.label and resolved(fields[0]) == check.root:
                lines[index] = with_tokens(line, [c for c in checks if c.label == check.label]).rstrip("\n")
                replace_file(cache / "counts", "\n".join(lines))
                break
        check.show()
        if args.refresh and (check.problem or check.state.error):
            parser.exit(1)


def refresh(trackers, cache):
    skipped = unwritable(trackers)
    active = [tracker for tracker in trackers if tracker not in skipped]
    rows = [row(tracker) for tracker in active]
    if not any(t.quire.checks for t in active):
        replace_file(cache / "counts", "".join(rows))
        return
    with open_lock(cache / "checks.lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        groups = [[Periodic(cache, t.quire, c) for c in t.quire.checks] for t in active]
        # Give the oldest attempts priority. A batch of slow checks must
        # leave time to publish the other badges and service registrations.
        until = time.monotonic() + LOCAL_SECONDS
        for check in sorted((c for group in groups for c in group), key=lambda c: c.state.attempted):
            if time.monotonic() >= until:
                break
            check.run()
        for index, group in enumerate(groups):
            if group:
                rows[index] = with_tokens(rows[index], group)
        replace_file(cache / "counts", "".join(rows))


def check_reports(trackers):
    """Yield a line for each badge whose commit check stopped or resumed.

    Call once after each refresh. A reason is reported once until the check
    has run for CHECK_STEADY refreshes in a row, which is reported too.
    """
    for tracker in trackers:
        label, failure = tracker.quire.label, tracker.check_failure
        if failure:
            tracker.check_steady = 0
            if failure not in tracker.check_logged:
                tracker.check_logged.add(failure)
                yield f"commit check for {label}: {failure}, so the badge cannot show unchecked commits"
        elif tracker.check_logged:
            tracker.check_steady += 1
            if tracker.check_steady >= CHECK_STEADY:
                tracker.check_logged.clear()
                yield f"commit check for {label}: running again"


def darwin_start(pid):
    """Return the start time of a live process in microseconds, or None.

    proc_pidinfo() fills struct proc_bsdinfo from <sys/proc_info.h>. The
    structure is 136 bytes: pbi_status at offset 4, pbi_pid at 12 and the
    start time as 64-bit seconds and microseconds at 120 and 128. The call
    fails for a missing process, a zombie and another user's process, so a
    shell running as another user never counts as live.
    """
    if not 0 < pid < 1 << 31:
        return None
    try:
        import ctypes
        proc_pidinfo = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
        proc_pidinfo.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64,
                                 ctypes.c_void_p, ctypes.c_int)
        proc_pidinfo.restype = ctypes.c_int
        info = ctypes.create_string_buffer(136)
        if proc_pidinfo(pid, 3, 0, info, 136) != 136:  # PROC_PIDTBSDINFO
            return None
    except (ImportError, OSError, AttributeError):
        return None
    seconds, microseconds = struct.unpack_from("QQ", info, 120)
    # The kernel refuses this call for a zombie today. Check the state as
    # well, so a zombie stays dead if a later release starts answering.
    if struct.unpack_from("I", info, 4)[0] == 5:  # SZOMB
        return None
    return seconds * 1_000_000 + microseconds


def shell_marker(cache, pid):
    """Name the registration file for a live process, or return None.

    The name holds the PID and the process start time, so a later process
    that reuses the PID gets a different name. A zombie is not live.
    """
    if sys.platform == "darwin":
        start = darwin_start(int(pid))
        return None if start is None else cache / f"shell-{int(pid)}-{start}"
    # Linux stat field 22 distinguishes a shell from a reused PID. The
    # process name in parentheses may itself contain spaces and ')'.
    try:
        fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()
    except (FileNotFoundError, ProcessLookupError):
        return None
    if fields[0] == b"Z":
        return None
    return cache / f"shell-{pid}-{int(fields[19])}"


def active_shells(cache):
    active = []
    for marker in cache.glob("shell-*-*"):
        match = re.fullmatch(r"shell-(\d+)-\d+", marker.name)
        if match:
            if marker == shell_marker(cache, match[1]):
                active.append(marker.name)
            else:
                marker.unlink(missing_ok=True)
    return active


def detach():
    """Carry on in a child that leads a new session with no terminal.

    The parent exits at once so the shell that launched it gets its prompt
    back. It skips exit handlers and buffers, which now belong to the child.
    """
    sys.stdout.flush()
    sys.stderr.flush()
    if os.fork():
        os._exit(0)
    os.setsid()
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    if null > 2:
        os.close(null)


def worker_lock(path, resume):
    if not resume:
        return open_lock(path)
    fd = int(resume[0])
    # A worker from before the cache left the journal restarts into this
    # code holding the lock in the journal's own .cache/quire.
    if not os.path.lexists(path) or not os.path.samefile(fd, path):
        raise ValueError("inherited lock belongs to a different cache")
    os.set_inheritable(fd, False)
    return os.fdopen(fd, "a")


def upgrade(script, original, root, lock, idle_since, log=None):
    try:
        source = script.read_bytes()
        digest = sha256(source).hexdigest()
        if digest == original:
            return
        # An empty file or a prefix of the file does not end with the marker.
        if source.rstrip().rsplit(b"\n", 1)[-1] != END_MARKER:
            # Say so once for each such file, not on every cycle.
            if log and log.refused != digest:
                log.refused = digest
                log.write(f"upgrade: ignored a {script.name} that does not end with its closing line "
                          f"(sha256 {digest[:12]})")
            return
        compile(source, str(script), "exec")
        # Keep the same open file description across exec. A new terminal
        # cannot win the lock while the replacement interpreter starts.
        fd = lock.fileno()
        os.set_inheritable(fd, True)
        try:
            os.execv(sys.executable, [sys.executable, str(script), str(root), "--watch",
                                     "--resume", str(fd), str(idle_since), digest])
        finally:
            os.set_inheritable(fd, False)
    except (OSError, SyntaxError, ValueError):
        # A checkout or editor may still be replacing the file. Retry later.
        return


def holds(file, path):
    try:
        return os.path.samestat(os.fstat(file.fileno()), os.lstat(path))
    except FileNotFoundError:
        return False


def reattach(cache, registration, lock, shells):
    """Move the held locks to the files now at the cache paths.

    Removing the cache directory leaves this worker holding unlinked lock
    files that no other process can see. Return False when another process
    holds the visible worker lock.
    """
    for file, name, flags in ((registration, "registration", fcntl.LOCK_EX),
                              (lock, "lock", fcntl.LOCK_EX | fcntl.LOCK_NB)):
        if holds(file, cache / name):
            continue
        with open_lock(cache / name) as current:
            try:
                fcntl.flock(current, flags)
            except BlockingIOError:
                return False
            # The lock belongs to the open file, so it survives closing
            # `current`. The existing file object keeps its descriptor number.
            os.dup2(current.fileno(), file.fileno(), inheritable=False)
    # The shell registrations went with the old directory.
    for name in shells:
        (cache / name).touch()
    return True


class WatcherRecord:
    """Only the elected worker publishes a PID. Its lock dies with it."""

    file = None

    def close(self):
        if self.file is not None:
            self.file.close()
            self.file = None

    def publish(self, cache):
        path = cache / "watcher"
        try:
            if self.file is not None and holds(self.file, path):
                return
            self.close()
            # Lock a fresh inode before publishing it. A reader that finds
            # an old PID can never delay the next watcher or keep it out.
            file = tempfile.NamedTemporaryFile(dir=cache, delete=False)
            try:
                file.write(str(os.getpid()).encode("ascii"))
                file.flush()
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                os.replace(file.name, path)
            except BaseException:
                # Closing can retry a failed flush. Even if that fails too,
                # don't leave a new temporary file on every cycle.
                try:
                    file.close()
                finally:
                    os.unlink(file.name)
                raise
            self.file = file
        except OSError:
            # A failed listing record must not stop refreshes. Retry next cycle.
            pass


def watch(root, registration, lock, resume, original, record):
    config = root / "quire.toml"
    cache = cache_dir(root)
    stop = cache / "stop"
    log = Log(cache)
    if not resume:
        stop.unlink(missing_ok=True)
    idle_since = float(resume[1]) if resume and resume[1] != "None" else None
    trackers = []
    # Trackers of sections that are invalid for now. A section that comes
    # back unchanged keeps its poll deadline, so an edit that passes through
    # an invalid state does not ask its tracker again.
    parked = []
    shells = []
    while True:
        fcntl.flock(registration, fcntl.LOCK_EX)
        if not config.is_file() or stop.exists():
            return
        # Catch Exception only, here and below. KeyboardInterrupt and
        # SystemExit still end the worker.
        try:
            if cache_dir(root) != cache:
                # The directory now resolves to another place, which has a
                # cache and perhaps a worker of its own. Leave that alone.
                log.write("exit: the journal's resolved path changed")
                return
            prepare_cache(root)
            if not (holds(registration, cache / "registration") and holds(lock, cache / "lock")):
                if not reattach(cache, registration, lock, shells):
                    log.write("exit: another process holds the worker lock")
                    return
                log.write("cache files were replaced; took the locks again")
            record.publish(cache)
            shells = active_shells(cache)
            usable, live = True, bool(shells)
        except CacheError as exc:
            print(exc, file=sys.stderr)
            return
        except Exception as exc:
            # Without a cache no registration is visible, so the idle
            # timer runs and an unusable cache cannot keep a worker forever.
            log.error("cache", exc)
            usable = live = False
        if live:
            idle_since = None
        elif idle_since is None:
            idle_since = time.monotonic()
        elif time.monotonic() - idle_since >= IDLE_SECONDS:
            return
        fcntl.flock(registration, fcntl.LOCK_UN)
        try:
            upgrade(SCRIPT, original, root, lock, idle_since, log)
            if usable:
                try:
                    loaded, invalid = load_trackers(config, trackers + parked)
                except CONFIG_ERRORS as exc:
                    # An edit may be incomplete. Leave the snapshot to age and
                    # avoid querying trackers the user may be removing.
                    log.error("config", exc)
                else:
                    labels = {label for label, _ in invalid}
                    parked = [tracker for tracker in trackers + parked if tracker.quire.label in labels]
                    trackers = loaded
                    # An invalid section gets no row and is not polled. Say
                    # which ones when that changes, as for the rows below.
                    summary = invalid_summary(invalid)
                    if summary != log.invalid:
                        log.invalid = summary
                        if summary:
                            log.write(f"config: left out {summary}: invalid settings, which --diagnose names")
                    # Say which rows are left out when that changes, not on
                    # every cycle. Labels only: the path is journal data.
                    skipped = [tracker.quire.label for tracker in unwritable(trackers)]
                    if skipped != log.skipped:
                        log.skipped = skipped
                        if skipped:
                            log.write(f"refresh: left out {label_summary(skipped)}: "
                                      "the cache file cannot encode the path")
                    refresh(trackers, cache)
                    for report in check_reports(trackers):
                        log.write(report)
                    log.last = None
        except Exception as exc:
            log.error("refresh", exc)
        time.sleep(LOCAL_SECONDS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?",
                        help="the journal to refresh, watch or diagnose")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--checks", nargs=argparse.REMAINDER, help="inspect or manage periodic checks")
    mode.add_argument("--watch", action="store_true")
    mode.add_argument("--diagnose", action="store_true",
                      help="check configuration and cache locks without refreshing")
    mode.add_argument("--watchers", action="store_true",
                      help="list running watchers in this cache home")
    mode.add_argument("--stale-caches", action="store_true",
                      help="list the cache directories whose journal is gone, and delete nothing")
    parser.add_argument("--detach", action="store_true",
                        help="with --watch, check the cache, then keep running in a new session")
    parser.add_argument("--shell-pid", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--resume", nargs=3, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.stale_caches or args.watchers:
        option = "--watchers" if args.watchers else "--stale-caches"
        if args.directory is not None or args.detach or args.shell_pid is not None or args.resume:
            parser.error(f"{option} takes no directory and no other option")
        try:
            if args.watchers:
                list_watchers()
            else:
                stale_caches()
        except (CacheError, OSError) as exc:
            parser.error(f"cannot use the cache: {exc}")
        return
    if args.directory is None:
        parser.error("the following arguments are required: directory")
    root = logical(args.directory.expanduser())
    config = root / "quire.toml"
    if args.checks is not None:
        command, options = check_arguments(args.checks)
        if not config.exists():
            if not args.checks:
                print("No periodic checks configured. Add checks to quire.toml.")
                return
            if options.revoke:
                try:
                    checks_cli([], prepare_cache(root), command, options)
                except (CacheError, OSError) as exc:
                    command.error(f"cannot use the cache: {exc}")
                return
    if not config.is_file():
        parser.error(f"cannot find {config}")
    # Set by a one-time refresh and by --diagnose, which return INVALID_STATUS
    # for either: a configured badge is missing. The message says which.
    invalid, skipped = [], []

    def load_and_report():
        try:
            trackers, sections = load_trackers(config)
        except CONFIG_ERRORS as exc:
            if not args.watch:
                parser.error(f"cannot load {config}: {exc}")
            # Register the shell and wait for a repair, as an existing
            # watcher does when an edit goes wrong.
            print(f"{parser.prog}: cannot load {config}: {exc}\n"
                  "The watcher shows no new counts until the file is repaired.", file=sys.stderr)
            return
        if sections:
            print(f"{parser.prog}: invalid sections of {config} show no badge:", file=sys.stderr)
            for line in invalid_lines(sections):
                print(f"  {line}", file=sys.stderr)
        skipped = unwritable(trackers)
        for tracker in skipped[:INVALID_SHOWN]:
            # A path in the file can be nearly 1 MiB. Keep its end: entries
            # of one file share the registered directory at the start and
            # differ in what follows, and a path this long is rare.
            path = str(tracker.quire.root)
            if len(path) > PATH_SHOWN:
                path = "..." + path[-PATH_SHOWN:]
            # ASCII, because the terminal may not encode the name either.
            print(f"{parser.prog}: {cut(tracker.quire.label)}: no badge is written, because the path "
                  f"{path!a} cannot be encoded as "
                  f"{locale.getpreferredencoding(False)}.", file=sys.stderr)
        if len(skipped) > INVALID_SHOWN:
            print(f"{parser.prog}: and {len(skipped) - INVALID_SHOWN} more whose path cannot be encoded.",
                  file=sys.stderr)
        sys.stderr.flush()
        return trackers, sections, skipped

    if args.watch and args.resume:
        # Compare against the validated replacement, even if another edit
        # landed while this interpreter was starting.
        original = args.resume[2]
    elif args.watch:
        # The file may change while we wait for a foreground refresh.
        try:
            original = sha256(SCRIPT.read_bytes()).hexdigest()
        except OSError:
            original = None
    else:
        # Before the lock probe, so a running watcher does not hide either report.
        trackers, invalid, skipped = load_and_report()
    try:
        cache = prepare_cache(root)
    except (CacheError, OSError) as exc:
        parser.error(f"cannot use the cache: {exc}")
    if args.checks is not None:
        try:
            checks_cli([t for t in trackers if t not in skipped], cache, command, options)
        except (OSError, ValueError) as exc:
            parser.error(f"cannot use check cache: {type(exc).__name__}")
        if invalid or skipped:
            parser.exit(INVALID_STATUS)
        return
    if args.diagnose:
        # Before the lock probe too. The directory's name is a digest, and
        # it holds the log and the stop file of a watcher that is running.
        # ASCII when the terminal may not encode the name, as above.
        def shown(path):
            return str(path) if str(path).isascii() else ascii(str(path))

        print(f"Cache directory: {shown(cache)}", flush=True)
        for tracker in trackers:
            if tracker.quire.asana:
                print(f"{tracker.quire.label}: the Asana count is read from "
                      f"{shown(cache_dir(tracker.quire.root) / 'asana')}", flush=True)
        if os.path.lexists(root / ".cache/quire") or os.path.lexists(root / ".cache/asana"):
            print("The journal's own .cache/quire or .cache/asana is left from an earlier "
                  "version. Nothing reads it now and it can be deleted.", flush=True)
    # Serialize registrations with the final idle check. Release the worker
    # lock first on exit so an arriving shell can always elect a successor.
    with ExitStack() as stack:
        try:
            registration = stack.enter_context(open_lock(cache / "registration"))
            lock = stack.enter_context(worker_lock(cache / "lock", args.resume))
        except OSError as exc:
            parser.error(f"cannot open the cache locks: {exc}")
        except ValueError:
            # Shells that register from now on start a worker in the new
            # cache, so this one ends and none is left writing the old one.
            Log(cache).write("exit: this worker held the lock of another cache directory. "
                             "Register again with --watch.")
            return
        if args.detach and args.watch and not args.resume:
            # Errors up to here reach the launching terminal. Opening the
            # locks writes nothing when they exist, so prove that the shell
            # registration can be written before nobody is left to tell.
            try:
                with tempfile.TemporaryFile(dir=cache):
                    pass
            except OSError as exc:
                parser.error(f"cannot use the cache: {exc}")
            # Name missing badges as for a one-time refresh, but let the
            # worker start and refresh the rest.
            load_and_report()
            # Detach before waiting for a lock, which another shell may
            # hold for a while.
            try:
                detach()
            except OSError as exc:
                parser.error(f"cannot detach the worker: {exc}")
        try:
            flags = fcntl.LOCK_EX if args.watch else fcntl.LOCK_EX | fcntl.LOCK_NB
            fcntl.flock(registration, flags)
            if args.watch and args.shell_pid:
                marker = shell_marker(cache, args.shell_pid)
                if marker:
                    marker.touch()
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(INVALID_STATUS if invalid or skipped else 0, "Prompt refresh is already running.\n")
        if args.diagnose:
            # Check write access even if the lock files already existed.
            with tempfile.TemporaryFile(dir=cache):
                print("Cache writable. No refresh is running." if invalid else
                      "Configuration valid and cache writable. No refresh is running.")
            if shell_marker(cache, os.getpid()) is None:
                print("This system does not show when a process started, so a watcher "
                      "cannot see its shells and exits after five minutes.")
        elif args.watch:
            record = WatcherRecord()
            stack.callback(record.close)
            watch(root, registration, lock, args.resume, original, record)
        else:
            refresh(trackers, cache)
            for line in check_reports(trackers):
                print(f"{parser.prog}: {line}", file=sys.stderr)
        if invalid or skipped:
            parser.exit(INVALID_STATUS)


if __name__ == "__main__":
    main()

# End of refresh.py. The worker restarts only into a copy that ends with this line.
