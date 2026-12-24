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

### Q7 — Recover from a failed inbox commit

When the commit in [dump](bin/dump) fails, the capture stays in `inbox.md`
uncommitted and every later capture is refused until someone commits it by
hand. Either restore the previous inbox when the commit fails and report
"Nothing captured", or let the next `dump` finish a pending capture it can
recognise as its own.

Finished when a rejecting hook leaves the journal able to capture again
without manual Git work, a test in [test_quire.py](test_quire.py) covers it,
and the rough edge is removed from the [architecture guide](docs/ARCHITECTURE.md).
Q17 removes two of the avoidable causes.

### Q8 — Keep tracker counts across worker restarts

`Tracker.last_good` in [refresh.py](prompt/refresh.py) lives only in worker
memory. After a restart, a tracker that is unreachable shows `t?` although a
count was known minutes earlier. Store the last good count and its time under
`.cache/quire/`, validate it on load, and show it with `~` until a fresh poll
succeeds. Drop it when the tracker settings for that label change.

Cover restart, changed settings and a malformed state file in
[test_prompt.py](prompt/test_prompt.py), and remove the rough edge from the
architecture guide.

### Q9 — Match `local` visibility through symlinks

`local` badges compare the logical `$PWD` with the configured path as text in
[prompt.sh](prompt/prompt.sh), so a journal reached through a symlink and
through its target can match differently. Have the worker write the physical
path as well, or compare both forms, without adding external commands to the
renderer. Test registration, refresh and navigation through a symlink and
through its target.

### Q10 — Run the watcher on macOS

`--watch` needs the `setsid` command and Linux `/proc`. On macOS it refuses to
start, and a worker started by hand exits after five minutes because
`shell_marker()` in [refresh.py](prompt/refresh.py) finds no shell to track.
Detach in Python instead of with `setsid -f`, and identify a shell without
`/proc`, for example by its start time from `ps`. BusyBox `setsid` has no
`-f`, so the same change helps there.

Finished when two shells on macOS share one worker that exits after the last
shell does, the process identity test in [test_prompt.py](prompt/test_prompt.py)
no longer skips there, and the Linux-only notes in the [prompt guide](prompt/README.md)
and [check gate guide](docs/CHECK-GATE.md) are updated. Do Q21 first or with it.

### Q11 — Test a real interactive shell startup

No test starts an interactive Bash that reads a startup file. Run one under a
pseudo-terminal with a disposable `--rcfile` that sources `shell.sh`,
registers two journals and prints a prompt. Check that the badges render, the
commands exist and an existing `PROMPT_COMMAND` still runs. Update "What the
gate cannot see" in the check gate guide.

### Q35 — Keep agent worktrees out of the check gate

Worktrees created inside the checkout, such as `.claude/worktrees/`, are
untracked there, so `./check` in the main checkout scans them. A file with
trailing whitespace in a worktree fails `test_whitespace` in
[test_repository.py](tests/test_repository.py) for the main checkout, and
Gitleaks and Ruff read every worktree's copy of the code as well.

Choose one ignored directory for worktrees, add it to `.gitignore`, skip it
in the whitespace walk and the Gitleaks scan, and name it in the
[review guide](docs/REVIEW.md) and the [check gate guide](docs/CHECK-GATE.md).
Test that a bad file there does not fail the gate.

## Bugs and security

### Q13 — A `.gitleaksignore` in the journal turns the secret checks off

Security, high. [scan](bin/scan) passes `--gitleaks-ignore-path` for the
toolkit, but Gitleaks also reads `.gitleaksignore` from the directory it
scans, which is the journal. The file need not be tracked. A line of the form
`:RULE:1` disables that rule for every capture, and `FILE:RULE:LINE` lets a
staged secret through the hook. A cloned journal, an agent or a stray file can
do this.

Run Gitleaks where no journal-controlled ignore file is in scope, for example
from an empty directory with the content on stdin. Test both the capture and
the staged path with an ignore file present. This shares `bin/scan` with Q14.

### Q14 — The staged scan depends on how Git renders the diff

Security, high. `gitleaks git --pre-commit --staged` parses Git's diff output,
so anything that changes or hides that output lets a staged secret through
with no message:

- `color.ui=always` or `color.diff=always` in any Git config;
- a `-diff` or `binary` attribute, including one staged in the same commit;
- a file containing a NUL byte;
- paths on Gitleaks' default allowlist, such as `node_modules/`, `go.sum`,
  `package-lock.json`, `*.png`, `*.svg` and `*.pdf`;
- a secret used as a file name.

Read the staged blobs and names directly, with `git diff --cached --name-only -z`
and `git cat-file`, and feed them to the scanner, so user configuration and
attributes cannot change what is checked. Decide whether to keep the default
path allowlist and record the choice in the architecture guide. Test each case
above in [test_quire.py](test_quire.py).

### Q15 — Project directory names reach `sed` as options

Security, medium. [todo](bin/todo) globs `[!.]*/TODO.md` and passes each path
to `sed` without `--` or a `./` prefix. With GNU sed, which the README asks
for, a project named `-old` stops the listing with a usage error, and a
crafted directory name is read as `-e SCRIPT` and runs a command when someone
lists a hostile journal's tasks.

Glob as `./[!.]*/TODO.md` and strip the prefix for display, or pass `--`. Do
the same for the awk call in [pick](bin/pick). Test a project whose name
starts with `-` under GNU sed.

### Q16 — Old Bash sends every command to the last journal

Bug, medium. Under Bash older than 4.2, such as `/bin/bash` 3.2 on macOS,
`declare -gA` in [shell.sh](shell.sh) fails but sourcing carries on and
returns 0. `_QUIRE_ROOTS` becomes an indexed array in which every name is
index 0, so after `quire_add garden; quire_add work`, `garden dump` commits
into `work`. Between 4.2 and 5.0 the prompt hook never runs when
`PROMPT_COMMAND` is already set (reasoned from the code, not reproduced), and
without `EPOCHSECONDS` the age and stale marks never appear.

Check `BASH_VERSINFO` at the top of `shell.sh` and [prompt.sh](prompt/prompt.sh)
and return 1 with a message below 5.1. Test with `/bin/bash` where it is older.

### Q17 — `dump` commits onto a detached HEAD and writes before a doomed commit

Bug, medium. With an old commit checked out or a rebase stopped, [dump](bin/dump)
commits the capture onto the detached HEAD and reports success. Switching back
to the branch drops it from `inbox.md`, leaving it only in the reflog. With a
merge in progress the partial commit cannot succeed, yet the inbox is written
first.

Before writing, require a branch (`git symbolic-ref -q HEAD`) and no merge,
rebase or cherry-pick in progress. Refuse with "Nothing captured" and say why.
Test each state.

### Q18 — `dump` replaces a symlinked inbox and resets its permissions

Bug, medium. `mv` replaces the directory entry, so a tracked symlink
`inbox.md` becomes a regular file committed as a type change and its target
never receives the capture. The temporary file from `mktemp` is mode 600, so a
644 inbox becomes 600 after the first capture.

Refuse a symlinked inbox, or write beside its target. Copy the original mode
onto the temporary file before the move. Test both.

### Q20 — The watcher dies without a trace, and a second one can start

Bug, medium. Any unexpected exception ends the worker, and its output goes to
`/dev/null`. Removing the journal's `.cache` while it runs (`git clean -fdx`
does this), a full disk or a permission error all do it. Open shells then show
`~` until some shell registers again. Separately, the worker lock is a file in
that cache, so after the directory is removed a new worker takes a new lock
while the old one still holds the unlinked file, and both write counts and
poll trackers.

In [refresh.py](prompt/refresh.py), catch failures around each cycle, recreate
the cache directory, remove the temporary file when a write fails and log to a
file in the cache. Each cycle, exit if the held lock is no longer the file at
the lock path. Test cache removal with one and with two workers.

### Q21 — A failed `--watch` leaves the journal without its command

Bug, medium. [quire_add](shell.sh) enables the prompt before it defines the
function and returns on failure. On macOS, where the watcher cannot start, the
loop in the README prints the watcher message and no `garden` command exists.

Define the command first and report a watcher failure as a warning. Say in the
README loop that `--watch` needs Linux until Q10 lands. Test registration with
`setsid` missing from `PATH`.

### Q22 — The worker reads journal files without limits

Security, low; bug, medium. `row()` in [refresh.py](prompt/refresh.py) calls
`read_text()` on every `projects/*/TODO.md` and on `inbox.md`, following
symlinks, with no type or size check. A FIFO blocks the worker for good while
it holds the lock, so the stop file and idle exit are never seen. A symlink to
a large file fills memory: a 300 MB sparse file gave a 651 MB peak. A cloned
journal can ship either. `splitlines()` also splits on form feed and U+2028,
so the count can differ from what `todo` and `pick` see.

Require regular files, cap the size, read line by line and split on newlines
only. Test a FIFO, an oversized file and a line containing a form feed.

### Q19 — Journal hooks stop without warning when the checkout moves

Security, low. [protect](bin/protect) stores an absolute `core.hooksPath`. Git
runs no hooks and prints nothing when that directory is missing, so renaming
the Quire checkout, or checking out an older commit in it, turns off the
commit checks in every protected journal. `dump` still scans.

Have `bin/quire` or the refresh worker warn when the configured hooks path is
missing, or install small stub hooks in the journal that fail closed without
the toolkit. Say in the README that the failure is silent.

### Q23 — A symlinked `.cache/quire` sends worker writes elsewhere

Security, low. A cloned journal can commit `.cache/quire` as a symlink. The
worker then creates `lock` and `registration`, replaces `counts` and unlinks
`stop` and shell markers in the target directory. A committed
`.cache/quire/counts` also renders badges, validated but invented, without any
refresh.

Refuse a cache path that is a symlink or is not owned by the user. Consider
keeping the cache outside the journal, keyed by its path. Test the symlink.

### Q24 — One bad cache value hides the badge, and a large cache stalls the prompt

Bug, low. The worker writes any commit time, but [prompt.sh](prompt/prompt.sh)
accepts at most 12 digits and otherwise skips the whole row, so a far-future
or millisecond committer date makes the badge disappear. The reader also has
no limit: a 200,000-row `counts` file made each prompt take about nine seconds
in one run.

Have the worker write `-` and `0` for an out-of-range time and have the reader
drop only the marks. Stop reading after a small row and byte budget. Test both
in [test_prompt.py](prompt/test_prompt.py).

### Q25 — The badge vanishes when `PROMPT_COMMAND` rebuilds `PS1`

Bug, low. `quire_prompt_enable` adds `${QUIRE_PROMPT}` to `PS1` once. Prompt
tools that assign `PS1` on every prompt remove it at the first prompt, and the
advice to register after the usual prompt setup does not help.

Have `quire_prompt_update` add the prefix back when it is missing, or document
manual placement for dynamic prompts in the [prompt guide](prompt/README.md).
Test with a `PROMPT_COMMAND` that assigns `PS1`.

### Q26 — The cache marks its own journal as changed

Bug, low. When a journal's `.gitignore` lacks `.cache/`, the worker's cache
shows up as untracked, the badge carries `!` permanently and an agent
following the commit rules could commit cache files. [install](prompt/install)
does not check.

Have the worker write `.cache/quire/.gitignore` containing `*`, or have
`install` add or verify the ignore. Test a journal with no `.gitignore`.

### Q28 — `dump` duplicates date headings

Bug, low. When the first dated heading in `inbox.md` is later than today, as
after travelling west or a clock change, [dump](bin/dump) adds a second
heading for today above it even though one exists further down. An inbox with
CRLF line endings gets a duplicate heading on every capture, and LF lines are
written into it.

Find today's heading wherever it is and ignore a trailing carriage return, or
refuse a CRLF inbox. Test both.

### Q27 — A truncated `refresh.py` makes the worker exit silently

Bug, low. `upgrade()` re-executes the script when it changes, is non-empty and
compiles. A file cut at a statement boundary by an interrupted write passes,
the new process never reaches `main()` and exits 0.

Require a marker at the end of the file, such as a version constant after the
`main()` call, before the exec. Test with a truncated copy.

### Q29 — `shell.sh` fails when `cd` is wrapped

Bug, low. `_QUIRE_HOME` and the journal root capture the output of
`cd ... && pwd`. A `cd` function or alias that prints anything pollutes both,
so sourcing fails and `quire_add` is never defined.

Use `builtin cd` with output discarded and `builtin pwd` in [shell.sh](shell.sh)
and [prompt.sh](prompt/prompt.sh). Test with a `cd` function that echoes.

### Q30 — Asana freshness is wrong for an hour when clocks go back

Bug, low. `checked` in `.cache/asana` is naive local time, so during the
repeated hour a fresh file reads as an hour old and the badge shows `~`.

Accept an epoch or an offset timestamp as well, and document it in the prompt
guide. Test with `TZ=America/New_York` at 2026-11-01 01:30.

### Q31 — Agents are told to pass captured text as a shell argument

Security, low. Reasoned from the text, not reproduced. [JOURNAL.md](JOURNAL.md)
tells agents to run `quire . dump` with the user's words and says nothing
about quoting. A thought containing `$(...)`, backticks or quotes can be
expanded by the agent's shell.

Let `dump` read the line from stdin when it has no arguments and point the
conventions at that form, or add explicit single-quoting guidance.
