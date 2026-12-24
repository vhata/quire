"""Scan the long files of the current directory again in overlapping parts.

`gitleaks dir` reads a file 100,000 bytes at a time, runs on to the next
blank line and cuts after 25,000 more bytes without one. A match across a
cut is not reported, so ./check runs this after the directory scan. Each
file longer than one read is copied in parts that Gitleaks takes in one
read each, and the copies are scanned with the same configuration.

A part is kept under its byte offset at the file's own path, as in
40000/notes/long.txt. A rule or allowlist that looks at the end of a path,
or at a directory anywhere in it, sees what it would see for the file. One
anchored at the start of a path does not match, so the walk leaves out the
worktree directory that tools/gitleaks.toml allows.

Gitleaks skips a file whose first read starts like an executable, document
or archive, and a part can start with any bytes. Each copy therefore begins
with one read of newlines, which also ends that read at a blank line. The
part is the second read. A long file is scanned in parts whatever its type.

Findings are printed as the file, the line in that file and the rule, never
the matching text. Exit 1 for a finding and 2 when the scan could not be done.
"""

import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

LIMIT = 100_000  # One read by Gitleaks 8.30.1. A file up to this length is never cut.
PART = 80_000
STEP = 40_000    # Each part repeats the PART - STEP bytes before it.
# Git ignores these directories, as .gitignore says, and the whitespace check
# skips them too. Development tools installed under .cache include large
# executables.
SKIPPED = {".git", ".cache", "__pycache__"}
# Agent worktrees, at the root only. tools/gitleaks.toml names the same directory.
WORKTREES = Path(".claude/worktrees")
FOUND = 42


def long_files(root):
    """Return the regular files under root that Gitleaks reads in pieces."""
    def stop(error):
        raise error

    found = []
    for directory, folders, files in root.walk(on_error=stop):
        skip = set(SKIPPED)
        if directory == root / WORKTREES.parent:
            skip.add(WORKTREES.name)
        folders[:] = sorted(set(folders) - skip)
        for name in sorted(files):
            path = directory / name
            if not path.is_symlink() and path.is_file() and path.stat().st_size > LIMIT:
                found.append(path.relative_to(root))
    return found


def write_part(parts, relative, data):
    """Create a part by a path relative to the open directory, which adds no prefix to it."""
    for parent in reversed(relative.parents[:-1]):
        try:
            os.mkdir(parent, dir_fd=parts)
        except FileExistsError:
            pass
    part = os.open(relative, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parts)
    with open(part, "wb") as file:
        file.write(b"\n" * LIMIT)
        file.write(data)


def write_parts(root, parts, files):
    """Copy the files in parts. Return the lines that come before each part of each file."""
    lines = {}
    directory = os.open(parts, os.O_RDONLY)
    try:
        for relative in files:
            with open(root / relative, "rb") as file:
                data, offset, before = file.read(PART), 0, {0: 0}
                while True:
                    try:
                        write_part(directory, Path(str(offset)) / relative, data)
                    except OSError as error:
                        raise OSError(f"{relative}: part {offset}: {error.strerror}") from None
                    more = file.read(STEP)
                    if not more:
                        break
                    before[offset + STEP] = before[offset] + data.count(b"\n", 0, STEP)
                    data, offset = data[STEP:] + more, offset + STEP
            lines[relative] = before
    finally:
        os.close(directory)
    return lines


def findings(report, lines):
    """Return each finding once as (file, line, rule), from a report on the parts."""
    found = set()
    for finding in json.loads(report.read_text()):
        offset, _, name = finding["File"].partition("/")
        relative = Path(name)
        found.add((name, lines[relative][int(offset)] + finding["StartLine"] - LIMIT,
                   finding["RuleID"]))
    return sorted(found)


def main(config):
    def leave(number, _frame):
        raise SystemExit(128 + number)

    # Leave through the cleanup below. The copies can hold staged content.
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, leave)
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.stderr.reconfigure(errors="backslashreplace")
    config = Path(config).resolve()
    try:
        # List the files first, so that a temporary directory inside this one is not walked.
        files = long_files(Path("."))
        if not files:
            return 0
        with tempfile.TemporaryDirectory(prefix="quire long files ") as temp:
            parts, report = Path(temp, "parts"), Path(temp, "report.json")
            parts.mkdir()
            lines = write_parts(Path("."), parts, files)
            status = subprocess.run(["gitleaks", "dir", "--no-banner", "--redact", "--config", config,
                                     "--report-format", "json", "--report-path", report,
                                     "--exit-code", str(FOUND), "."], cwd=parts).returncode
            try:
                found = findings(report, lines) if status == FOUND else []
            except (ValueError, KeyError, TypeError):
                found = []
    except OSError as error:
        print(f"Cannot scan long files in parts. {error}", file=sys.stderr)
        return 2
    if status == 0:
        return 0
    if not found:
        print(f"Cannot scan long files in parts. Gitleaks ended with status {status}.",
              file=sys.stderr)
        return 2
    for name, line, rule in found:
        print(f"Possible secret in a long file: {name} line {line}, rule {rule}")
    return 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
