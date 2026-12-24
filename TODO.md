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

### Q12 — Run the live check and record its result

The suites use a stub agent and simulated tracker data, so they cannot confirm
live authentication, tracker permissions or a real agent starting.
[tools/live_check.py](tools/live_check.py) checks those against a disposable
journal, read-only, and the [check gate guide](docs/CHECK-GATE.md#the-live-check)
says how to run it and what it leaves out. Nobody has yet run it with an agent
started.

What remains: run it once with a saved Todoist filter, the Asana file of a
journal that has one, and `--start-agent` for each agent in use, for example

    ~/.venv/default/bin/python -B tools/live_check.py --todoist 'FILTER' \
        --asana ~/JOURNAL/.cache/asana --start-agent --agent claude

Then fill in the row and paste the output under
[Last live result](docs/CHECK-GATE.md#last-live-result). Finished when that
section holds a run in which no check failed and the agent check was not
skipped. Open a new entry for anything that fails.

Blocked by: needs a person with authenticated `td` and `gh` sessions and an
installed agent to run it, because starting a real agent can cost money.

## Ready

## Bugs and security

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

### Q41 — One invalid section of quire.toml stops every badge refreshing

Low. Found while fixing Q38. `load` in [refresh.py](prompt/refresh.py)
raises on the first invalid entry, so a bad `path`, label or tracker
setting in one section leaves every row in `counts` to go stale until the
file is repaired. The launcher and `--diagnose` name only that first entry.

Decide whether the valid sections should keep refreshing. If so, collect
the errors for each section, write rows for the rest, and report every
invalid entry from the launcher, the log and `--diagnose`. A file that is
not valid TOML still fails whole. Test that a half-typed edit to one
section does not start polling a tracker the user is removing, which is
why the worker pauses today.

### Q42 — A journal whose path holds a newline is reported as unchecked

Low. `journal_protection` in [bin/journal-protection.sh](bin/journal-protection.sh)
reads the two answers of `git rev-parse --git-path hooks --git-common-dir`
one line each. With a newline in the journal's real path, the second read
takes the tail of the first answer, so the two directories never match. In
a protected journal at `a<newline>b`, every Quire command then warns that
`core.hooksPath` names a missing directory, [dump](bin/dump) refuses to
capture, although commits there are checked. The prompt badge shows
`unchecked` too, but only when `quire.toml` reaches the journal through a
symlink, because the configuration refuses a path that holds a newline.

Read the two answers apart, for example with two calls or with NUL
separators where Git offers them, and test a protected journal whose
directory name holds a newline: no warning, a working `dump` and, with the
badge configured through a symlink to it, no mark.
