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

### Q45 — Cache directories of journals that are gone are never removed

Found while fixing Q34. The prompt cache of a journal is a directory under
`~/.cache/quire/` named by the digest of the journal's path. A journal
that is moved, renamed or deleted leaves its directory behind, and nothing
lists or removes them. Each is a few small files, so this costs clutter
and not space.

Decide whether a command should list the directories whose journal no
longer exists, and leave the deleting to the user. Each row of `counts`
starts with the path of one badge, which is the journal only when that
section of `quire.toml` sets no `path`, so the journal itself may need
recording in the directory first. A directory with no `counts`, such as one
that only holds an Asana file, has no path to check.

### Q47 — Two spellings of one journal get two caches and two workers

Found in review of Q34. The cache is named by the journal's path as it is
spelled. On a file system that ignores case, which is the default on
macOS, `~/Garden` and `~/garden` are one directory, and a
shell registered under one spelling shows nothing from a refresh run
under the other. Registering both with `--watch` starts two workers that
poll the same trackers. A refresh run as `refresh.py .` now takes the
shell's spelling from `PWD`, which covers the common case.

Bash has no builtin that gives the name on disk, so a fix has to
canonicalise where a command may run: at registration, and in the worker
with `F_GETPATH` on macOS. Decide whether that is worth a second naming
rule, and test on a case-insensitive volume. Until then the guides tell
users to keep to one spelling.

### Q46 — New journals still ignore `.cache/` for a cache that has moved

Found while fixing Q34. The by-hand recipe in [README.md](README.md) and
step 1 of the [creation skill](new-quire/SKILL.md) put `.cache/` in a new
journal's `.gitignore`. Quire no longer writes anything there. The rule is
harmless and still covers an earlier version's leftovers and other tools.

Decide whether new journals should start without it. If so, change the
recipe and the skill together.

## Bugs and security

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
