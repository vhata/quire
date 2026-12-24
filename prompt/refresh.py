"""Refresh a journal's prompt once, or keep its cache fresh with --watch."""

import argparse
from dataclasses import dataclass
from datetime import datetime
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import tomllib

LOCAL_SECONDS = 30
TRACKER_SECONDS = 600
IDLE_SECONDS = 300
CONFIG_ERRORS = (OSError, ValueError, TypeError, AttributeError, RuntimeError)
SCRIPT = Path(__file__).absolute()


@dataclass
class Quire:
    label: str
    root: Path
    visibility: str
    asana: bool = False
    todoist: str = ""
    issues: str = ""
    git: bool = True

    def __post_init__(self):
        if not re.fullmatch("[a-z][a-z0-9]*", self.label):
            raise ValueError("use lowercase letters and digits for prompt labels")
        if self.visibility not in ("always", "local", "attention", "off"):
            raise ValueError(f"{self.label}: invalid visibility")
        if any(c in str(self.root) for c in "\t\n\r"):
            raise ValueError(f"{self.label}: unsupported path")
        if not isinstance(self.git, bool):
            raise ValueError(f"{self.label}: expected git boolean")
        if not isinstance(self.asana, bool) or not isinstance(self.todoist, str):
            raise ValueError(f"{self.label}: expected asana boolean or todoist filter name")
        if self.todoist.startswith("-"):
            raise ValueError(f"{self.label}: use a Todoist filter name or id")
        if self.issues and not re.fullmatch(r"[\w.-]+/[\w.-]+", self.issues):
            raise ValueError(f"{self.label}: use owner/repo for issues")
        if sum(map(bool, (self.asana, self.todoist, self.issues))) > 1:
            raise ValueError(f"{self.label}: choose one tracker")


def load(path):
    with path.open("rb") as file:
        entries = tomllib.load(file)
    for label, settings in entries.items():
        # Match Bash's logical PWD, including a configured symlink.
        root = Path(os.path.abspath(path.parent / Path(settings.pop("path", ".")).expanduser()))
        quire = Quire(label, root, **settings)
        if quire.visibility != "off":
            yield quire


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


def tracker_count(quire):
    if quire.asana:
        text = (quire.root / ".cache/asana").read_text()
        values = dict(line.split("=", 1) for line in text.splitlines())
        checked = datetime.strptime(values["checked"], "%Y-%m-%d %H:%M")
        age = time.time() - checked.timestamp()
        return int(values["overdue"]), not (-60 <= age <= 2 * TRACKER_SECONDS)
    if quire.todoist:
        data = query("td", "filter", "view", quire.todoist, "--all", "--json")
        return todoist_count(data), False
    search = f"repo:{quire.issues} is:issue is:open assignee:@me"
    data = query("gh", "api", "-X", "GET", "search/issues", "-f", f"q={search}", "-f", "per_page=1")
    if data["incomplete_results"] is not False:
        raise ValueError("incomplete issue search")
    return data["total_count"], False


class Tracker:
    def __init__(self, quire):
        self.quire = quire
        self.last_good = None
        self.next_check = 0
        self.badge = "-"

    def read(self):
        w = self.quire
        if not (w.asana or w.todoist or w.issues) or time.monotonic() < self.next_check:
            return self.badge
        prefix = "a" if w.asana else "t" if w.todoist else "i"
        try:
            count, stale = tracker_count(w)
            if type(count) is not int or count < 0:
                raise ValueError("invalid count")
            self.last_good = count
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
    by_label = {tracker.quire.label: tracker for tracker in previous}
    trackers = []
    for quire in load(config):
        old = by_label.get(quire.label)
        trackers.append(old if old and old.quire == quire else Tracker(quire))
    return trackers


def git_state(root):
    # A watcher can inherit another repository's Git environment.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")

    def git(*args):
        return subprocess.check_output(
            ["git", "--no-optional-locks", *args], cwd=root, env=env, timeout=5,
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    try:
        if (root / ".git").exists() and os.path.samefile(root, git("rev-parse", "--show-toplevel").rstrip(b"\n")):
            committed = int(git("log", "-1", "--no-show-signature", "--format=%ct", "HEAD"))
            changes = git("status", "--porcelain", "--untracked-files=normal")
            # The reader takes at most 12 digits. A time more than a day ahead
            # of this clock is a wrong date or a wrong unit, not clock skew.
            if 0 <= committed < min(time.time() + 86400, 10**12):
                return committed, int(bool(changes))
    except (OSError, ValueError, subprocess.SubprocessError):
        # Missing Git, unborn HEAD or a failed status must not hide local counts.
        pass
    return "-", 0


def row(tracker):
    w = tracker.quire
    try:
        projects = w.root / "projects"
        if not projects.is_dir():
            raise FileNotFoundError
        tasks = sum(line.startswith("- [ ] ") for path in projects.glob("[!.]*/TODO.md")
                    for line in path.read_text().splitlines())
        inbox = sum(line.startswith("- ") for line in (w.root / "inbox.md").read_text().splitlines())
    except (OSError, UnicodeError):
        tasks = inbox = "?"
    badge = tracker.read()
    committed, dirty = git_state(w.root) if w.git else ("-", 0)
    expires = int(time.time()) + 3 * LOCAL_SECONDS
    return f"{w.root}\t{w.visibility}\t{w.label}\t{tasks}\t{inbox}\t{badge}\t{expires}\t{committed}\t{dirty}\n"


def refresh(trackers, cache):
    text = "".join(row(tracker) for tracker in trackers)
    with tempfile.NamedTemporaryFile(mode="w", dir=cache, delete=False) as file:
        file.write(text)
    os.replace(file.name, cache / "counts")


def shell_marker(cache, pid):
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
    active = False
    for marker in cache.glob("shell-*-*"):
        match = re.fullmatch(r"shell-(\d+)-\d+", marker.name)
        if match:
            if marker == shell_marker(cache, match[1]):
                active = True
            else:
                marker.unlink(missing_ok=True)
    return active


def worker_lock(path, resume):
    if not resume:
        return path.open("a")
    fd = int(resume[0])
    if not os.path.samefile(fd, path):
        raise ValueError("inherited lock belongs to a different journal")
    os.set_inheritable(fd, False)
    return os.fdopen(fd, "a")


def upgrade(script, original, root, lock, idle_since):
    try:
        source = script.read_bytes()
        digest = sha256(source).hexdigest()
        if digest == original or not source.strip():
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


def watch(root, registration, lock, resume, original):
    config = root / "quire.toml"
    cache = root / ".cache/quire"
    stop = cache / "stop"
    if not resume:
        stop.unlink(missing_ok=True)
    idle_since = float(resume[1]) if resume and resume[1] != "None" else None
    trackers = []
    while config.is_file() and not stop.exists():
        if active_shells(cache):
            idle_since = None
        elif idle_since is None:
            idle_since = time.monotonic()
        elif time.monotonic() - idle_since >= IDLE_SECONDS:
            return
        fcntl.flock(registration, fcntl.LOCK_UN)
        upgrade(SCRIPT, original, root, lock, idle_since)
        try:
            trackers = load_trackers(config, trackers)
        except CONFIG_ERRORS:
            # An edit may be incomplete. Leave the snapshot to age and
            # avoid querying trackers the user may be removing.
            pass
        else:
            refresh(trackers, cache)
        time.sleep(LOCAL_SECONDS)
        fcntl.flock(registration, fcntl.LOCK_EX)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--watch", action="store_true")
    mode.add_argument("--diagnose", action="store_true",
                      help="check configuration and cache locks without refreshing")
    parser.add_argument("--shell-pid", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--resume", nargs=3, help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = Path(os.path.abspath(args.directory.expanduser()))
    config = root / "quire.toml"
    if not config.is_file():
        parser.error(f"cannot find {config}")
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
        try:
            trackers = load_trackers(config)
        except CONFIG_ERRORS as exc:
            parser.error(f"cannot load {config}: {exc}")
    cache = root / ".cache/quire"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Serialize registrations with the final idle check. Release the worker
    # lock first on exit so an arriving shell can always elect a successor.
    with (cache / "registration").open("a") as registration, \
            worker_lock(cache / "lock", args.resume) as lock:
        try:
            flags = fcntl.LOCK_EX if args.watch else fcntl.LOCK_EX | fcntl.LOCK_NB
            fcntl.flock(registration, flags)
            if args.watch and args.shell_pid:
                marker = shell_marker(cache, args.shell_pid)
                if marker:
                    marker.touch()
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(0, "Prompt refresh is already running.\n")
        if args.diagnose:
            # Check write access even if the lock files already existed.
            with tempfile.TemporaryFile(dir=cache):
                print("Configuration valid and cache writable. No refresh is running.")
        elif args.watch:
            watch(root, registration, lock, args.resume, original)
        else:
            refresh(trackers, cache)


if __name__ == "__main__":
    main()
