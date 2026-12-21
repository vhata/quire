"""Refresh a journal's prompt once, or keep its cache fresh with --watch."""

import argparse
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import re
import tempfile
import time
import tomllib

LOCAL_SECONDS = 30


@dataclass
class Quire:
    label: str
    root: Path
    visibility: str

    def __post_init__(self):
        if not re.fullmatch("[a-z][a-z0-9]*", self.label):
            raise ValueError("use lowercase letters and digits for prompt labels")
        if self.visibility not in ("always", "local", "attention", "off"):
            raise ValueError(f"{self.label}: invalid visibility")
        if any(c in str(self.root) for c in "\t\n\r"):
            raise ValueError(f"{self.label}: unsupported path")


def load(path):
    with path.open("rb") as file:
        entries = tomllib.load(file)
    for label, settings in entries.items():
        # Match Bash's logical PWD, including a configured symlink.
        root = Path(os.path.abspath(path.parent / Path(settings.pop("path", ".")).expanduser()))
        quire = Quire(label, root, **settings)
        if quire.visibility != "off":
            yield quire


def row(w):
    try:
        projects = w.root / "projects"
        if not projects.is_dir():
            raise FileNotFoundError
        tasks = sum(line.startswith("- [ ] ") for path in projects.glob("*/TODO.md")
                    for line in path.read_text().splitlines())
        inbox = sum(line.startswith("- ") for line in (w.root / "inbox.md").read_text().splitlines())
    except (OSError, UnicodeError):
        tasks = inbox = "?"
    expires = int(time.time()) + 3 * LOCAL_SECONDS
    return f"{w.root}\t{w.visibility}\t{w.label}\t{tasks}\t{inbox}\t-\t{expires}\n"


def refresh(journals, cache):
    text = "".join(row(w) for w in journals)
    with tempfile.NamedTemporaryFile(mode="w", dir=cache, delete=False) as file:
        file.write(text)
    os.replace(file.name, cache / "counts")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    root = Path(os.path.abspath(args.directory.expanduser()))
    try:
        journals = list(load(root / "quire.toml"))
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        parser.error(f"cannot load {root / 'quire.toml'}: {exc}")
    cache = root / ".cache/quire"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (cache / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(0, "Prompt refresh is already running.\n")
        stop = cache / "stop"
        if args.watch:
            stop.unlink(missing_ok=True)
        while True:
            refresh(journals, cache)
            if not args.watch:
                break
            time.sleep(LOCAL_SECONDS)
            if not (root / "quire.toml").is_file() or stop.exists():
                break


if __name__ == "__main__":
    main()
