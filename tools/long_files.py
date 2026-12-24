"""Scan the long files of the current directory again in overlapping parts.

`gitleaks dir` reads a file 100,000 bytes at a time, runs on to the next
blank line and cuts after 25,000 more bytes without one. A match across a
cut is not reported, so ./check runs this after the directory scan. Each
file longer than one read is copied in parts that Gitleaks takes in one
read each, and the copies are scanned with the same configuration.

A part is kept at the file's path, then its byte offset, then the file's
name, as in notes/long.txt/40000/long.txt. A rule or allowlist that looks at
the start or the end of a path sees what it would see for the file.

Gitleaks skips a file whose first read starts like an executable, document
or archive, and a part can start with any bytes. Each copy therefore begins
with one read of newlines, which also ends that read at a blank line. The
part is the second read. A long file is scanned in parts whatever its type.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

LIMIT = 100_000  # One read by Gitleaks 8.30.1. A file up to this length is never cut.
PART = 80_000
STEP = 40_000    # Each part repeats the PART - STEP bytes before it.
# Git ignores these, as .gitignore says, and the whitespace check skips them
# too. Development tools installed under .cache include large executables.
SKIPPED = {".git", ".cache", "__pycache__"}


def long_files(root):
    """Yield the regular files under root that Gitleaks reads in pieces."""
    for directory, folders, files in root.walk():
        folders[:] = sorted(set(folders) - SKIPPED)
        for name in sorted(files):
            path = directory / name
            if name in SKIPPED or path.is_symlink() or not path.is_file():
                continue
            if path.stat().st_size > LIMIT:
                yield path


def write_parts(root, parts):
    """Copy every long file under root into parts and return the files copied."""
    copied = []
    for path in long_files(root):
        data = path.read_bytes()
        if len(data) <= LIMIT:
            continue
        relative = path.relative_to(root)
        for offset in range(0, len(data), STEP):
            part = parts / relative / str(offset) / path.name
            part.parent.mkdir(parents=True)
            part.write_bytes(b"\n" * LIMIT + data[offset:offset + PART])
            if offset + PART >= len(data):
                break
        copied.append(relative)
    return copied


def main(config):
    config = Path(config).resolve()
    with tempfile.TemporaryDirectory(prefix="quire long files ") as temp:
        copied = write_parts(Path.cwd(), Path(temp))
        if not copied:
            return 0
        found = subprocess.run(["gitleaks", "dir", "--no-banner", "--redact", "--verbose",
                                "--config", config, "."], cwd=temp).returncode
    if found:
        print(f"That scan read each file over {LIMIT} bytes in parts. A path it reports is the "
              "file, the byte offset\nof the part and the file's name. Its line is counted from "
              f"that offset, after {LIMIT} empty lines.", file=sys.stderr)
    return found


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
