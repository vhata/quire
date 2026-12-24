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

### Q50 — Two spellings still get two caches in a Linux case-folding directory

Found while fixing Q47. On macOS the cache is now named by the path as
stored on disk, which the shell reads with `/bin/pwd -P` and the worker
with `F_GETPATH`. Linux keeps the spelling it is given. In a directory
with case folding switched on (ext4 or F2FS with `chattr +F`), `Garden`
and `garden` are one journal with two caches and, under `--watch`, two
workers. This was not reproduced: no Linux machine was at hand.

The candidates are `/bin/pwd -P` in the shell and `readlink` of
`/proc/self/fd/N` in the worker. Both report the kernel's cached name
for the directory, and whether that is the stored name or the one first
looked up was not established. Start by testing that on a case-folding
directory. If neither is reliable, the fix is a scan of each parent
directory for the entry with the same inode, on both sides, or a note in
the guide that stays as it is. `resolved` in
[refresh.py](prompt/refresh.py) and `_quire_prompt_path` in
[prompt.sh](prompt/prompt.sh) are the two places, chosen by
`sys.platform` and `$OSTYPE`.

### Q46 — New journals still ignore `.cache/` for a cache that has moved

Found while fixing Q34. The by-hand recipe in [README.md](README.md) and
step 1 of the [creation skill](new-quire/SKILL.md) put `.cache/` in a new
journal's `.gitignore`. Quire no longer writes anything there. The rule is
harmless and still covers an earlier version's leftovers and other tools.

Decide whether new journals should start without it. If so, change the
recipe and the skill together.

## Bugs and security

### Q43 — A journal whose directory name ends in a newline is refused

Low. [bin/journal-git.sh](bin/journal-git.sh) compares
`$(git rev-parse --show-toplevel)` with the working directory, and command
substitution drops every newline at the end of the answer. In a journal at
`notes<newline>`, `protect` and `dump` then stop with `Initialize Git in
the journal root first.` The worker's `git_state` in
[prompt/refresh.py](prompt/refresh.py) strips the answer the same way, so
a badge that reaches the journal through a symlink shows no Git marks.
`journal_protection` reads its two paths whole and is not affected.

Read each path whole and drop only the one newline Git adds. Test a
journal whose directory name ends in a newline: `protect` enables the
checks, `dump` captures, and the badge shows its Git marks.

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
