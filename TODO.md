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
        --asana "$(quire_prompt_cache ~/JOURNAL)/asana" \
        --start-agent --agent claude

Then fill in the row and paste the output under
[Last live result](docs/CHECK-GATE.md#last-live-result). Finished when that
section holds a run in which no check failed and the agent check was not
skipped. Open a new entry for anything that fails.

Blocked by: needs a person with authenticated `td` and `gh` sessions and an
installed agent to run it, because starting a real agent can cost money.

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

### Q48 — A toolkit checkout whose directory name ends in a newline does not load

Low. Found while fixing Q43. [shell.sh](shell.sh) finds the toolkit with
`$(dirname -- "${BASH_SOURCE[0]}")` inside `$(… pwd -P)`, and command
substitution drops every newline at the end of each. In a checkout at
`quire<newline>`, `source shell.sh` then fails with `cd: No such file or
directory` and defines no command. [check](check) and [setup](setup)
change to `$(dirname -- "$0")` the same way and stop there. The helpers in
`bin/` and the journal hooks are not affected, because the directory they
ask for is `bin` or `journal-hooks`.

Keep the newlines with the `printf x` form that `quire_add` uses, or
refuse such a checkout with a message that names the cause. Test sourcing
`shell.sh` from a copy of the toolkit in a directory whose name ends in a
newline.

### Q44 — A badge left out for its path does not change the exit status

Low. Found while fixing Q41. A one-time refresh and `--diagnose` in
[refresh.py](prompt/refresh.py) exit with 3 when a section of `quire.toml`
is invalid, but with 0 when an entry is left out because the cache file
cannot encode its path. In both cases a configured badge is missing, and
a script that checks the status hears of only one. `--diagnose` also
prints the invalid sections on standard error and the unencodable entries
on standard output.

Decide whether an unencodable path should return 3 as well and go to
standard error. If so, change both commands, the tests that expect 0 in
[test_prompt.py](prompt/test_prompt.py) and the two guides.
