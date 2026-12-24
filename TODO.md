# Open work

Follow-ups, bugs and deferred pieces found during other work.

Each entry has an id, what it is, a starting point, and what finished looks like.
Entries that cannot be started yet carry a `Blocked by:` line naming what would
unblock them.

**Ready** holds features and follow-ups. **Bugs and security** holds defects
from the audit of 2026-12-23 at commit `df71b51`, most severe first. Each was
reproduced in a disposable journal unless its entry says otherwise, and all
of them are ready to start. Ids run in one sequence across the sections.

**If you are an agent working here:** before you stop to ask a question, check
whether it belongs in this file instead. Write the entry with its `Blocked by:`
line, then pick something from **Ready** or **Bugs and security** and carry on.
Move an entry to Ready the moment nothing blocks it. Delete it when it lands,
naming the id in the commit message.

## Blocked

### Q12 — Check live trackers and a real agent end to end

The suites use a stub agent and simulated tracker data, so they cannot confirm
live authentication, tracker permissions or an interactive agent's behaviour.
Write a short manual checklist, or an opt-in script kept out of `./check`, that
runs `td`, `gh` and the configured agent against a disposable journal and
reports what each returned. Record it in the [check gate guide](docs/CHECK-GATE.md).

Blocked by: needs a person with authenticated `td` and `gh` sessions and an
installed agent to run it and confirm the results.

## Ready

### Q36 — Show a mark on the prompt badge when a journal's commit checks are off

Left over from Q19. [protect](bin/protect) installs hooks in the journal
that block commits when the Quire checkout is gone, and sets the journal's
`core.hooksPath` to their absolute path. Some changes still keep Git from
reaching those hooks, and a plain `git commit` then runs no checks and
prints nothing:

- the journal is moved or renamed, so the hooks path names the old place;
- the installed copies are deleted, edited or made non-executable;
- a working tree's own configuration sets `core.hooksPath`;
- a file included from `.git/config` after the local value sets it;
- a journal set up through `core.hooksPath` by an earlier version has lost
  the directory it names.

[bin/quire](bin/quire) warns about each on the next Quire command in that
journal and [dump](bin/dump) refuses to commit, but a journal nobody opens
with a Quire command shows nothing.

Have the refresh worker call or mirror `journal_protection` in
[bin/journal-protection.sh](bin/journal-protection.sh) and write a flag the
badge can render, without adding external commands to the renderer. Test
each case above and document the mark in the prompt guide.

## Bugs and security

### Q37 — The repository gate can miss a secret in a file over 125 kB

Security, low. `gitleaks dir` in [check](check) reads each file 100,000
bytes at a time, runs on to the next blank line and cuts after 25,000 more
bytes without one. Measured with 20,000 synthetic tokens, one per line, in
one file: the token across byte 125,000 was not reported, then one about
every 28.7 kB. A file of 98,400 bytes lost none. No tracked text file is
over 50 kB today, so nothing is exposed yet. The history scan on pull
requests has not been measured.

The stream filter in [scan](bin/scan) does not apply, because Gitleaks reads
the files itself. Fail the gate when a tracked file that Gitleaks scans is
longer than 100,000 bytes, or pipe such files through `gitleaks stdin` in
parts the way `scan` does. Test with a token across byte 125,000.


### Q34 — A committed cache renders invented badges

Security, low. Left over from Q23. The worker now refuses a symlinked or
foreign `.cache/quire`, but [prompt.sh](prompt/prompt.sh) still renders any
valid `counts` file it finds there, so a cloned journal that commits
`.cache/quire/counts` shows badges nobody computed until the first refresh.
The worker's check and its writes are also separate system calls.

Keep the cache outside the journal, keyed by the journal path, for example
under `${XDG_CACHE_HOME:-~/.cache}/quire/`. Change the writer, the reader,
the stop file path in the guides and the Asana file location together. Test
that a committed `counts` file is ignored.

### Q38 — A configured path with a NUL is written to the cache

Low. `Quire.__post_init__` in [refresh.py](prompt/refresh.py) rejects a tab,
newline or carriage return in `path` and accepts a NUL. The worker writes
the NUL into `counts` with `?` for both counts, and `--diagnose` reports
the configuration valid. Bash's `read` drops the byte, so
`path = "a\u0000b"` with `visibility = "local"` shows its badge inside the
journal's `ab` directory.

Reject NUL with the other characters so that `--diagnose` names the entry.
That makes the whole file fail to load, as any other invalid entry does, so
decide whether one bad section should stop the other badges refreshing.
Test the diagnostic message and that no NUL reaches the cache.

### Q39 — A journal directory with a name that is not UTF-8 stops the cache write

Low. Reported in the review of the symlink change (Q9) and not reproduced
since: macOS refuses such names, so it needs Linux. The worker in
[refresh.py](prompt/refresh.py) checks that a symlink's resolved path can be
encoded before it writes the tenth cache field, but the registered directory
itself goes into the first field unchecked. A directory whose own name holds
bytes that are not valid UTF-8 raises `UnicodeEncodeError` when `counts` is
written, and that journal's badges never refresh.

Reproduce it on Linux first. Then skip or report the entry the way an
unencodable resolved path is handled, and name it in `--diagnose`. Test that
the other journals in the same worker still refresh.

### Q40 — A long private key block with no blank line can pass the secret scan

Security, low. Reported in the review of the two-run scan (Q33) and not
reproduced since. [scan](bin/scan) feeds Gitleaks the whole input and then
overlapping parts of at most 24,000 bytes. Gitleaks' own private key rule
needs the header and the end of the block in one piece, and it cuts its
input about 25,000 bytes after the last blank line. A key block longer than
that with no blank line inside it can therefore fit neither run. Ordinary
RSA and Ed25519 keys are far shorter, so this needs an unusual or padded
file.

Add a rule to [the journal Gitleaks configuration](journal-hooks/gitleaks.toml) that matches
the `BEGIN ... PRIVATE KEY` header alone, so the length of the block stops
mattering. Test with a block of 60,000 bytes and check that the header in
documentation examples is allowlisted or reworded.
