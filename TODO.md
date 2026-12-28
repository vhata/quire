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

### Q49 — The watcher's log line for unencodable entries is unbounded

Low. Found while fixing Q44, by reading the code, not by running it. When
entries are left out because the cache file cannot encode their path, the
watcher in [refresh.py](prompt/refresh.py) writes every label on one log
line, uncut. A label of valid form has no length limit and a file under
1 MiB can hold many thousands of sections, all of which are left out
when the registered directory is the one with the unusable name. The
line for invalid sections, the terminal report of invalid sections and
the terminal report of unencodable entries all name the first 20 and
cut a label to 40 characters.

Bound the log line the same way, and decide whether the launcher should
name unencodable entries before it detaches, as it does invalid
sections. It prints nothing about them today.
