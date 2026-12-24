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

### Q8 — Keep tracker counts across worker restarts

`Tracker.last_good` in [refresh.py](prompt/refresh.py) lives only in worker
memory. After a restart, a tracker that is unreachable shows `t?` although a
count was known minutes earlier. Store the last good count and its time under
`.cache/quire/`, validate it on load, and show it with `~` until a fresh poll
succeeds. Drop it when the tracker settings for that label change.

Cover restart, changed settings and a malformed state file in
[test_prompt.py](prompt/test_prompt.py), and remove the rough edge from the
architecture guide.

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
and [check gate guide](docs/CHECK-GATE.md) are updated.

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

### Q33 — A secret on a Gitleaks read boundary is missed

Security, low. [scan](bin/scan) pipes captures, messages and staged files to
`gitleaks stdin`. Gitleaks 8.30.1 reads its input in pieces and extends each
piece to the next blank line, giving up after 25 kB. In a longer run of text
with no blank line it cuts wherever the piece ends, and a secret that
straddles the cut is not reported. Measured with 20,000 synthetic tokens, one
per line with no blank lines (820 kB): 25 were not reported, spaced about
28.7 kB apart. Notes with paragraphs are unaffected. A pasted export, log or
minified file is exposed, and so is `gitleaks dir` in [check](check).

Scan a second copy of the staged content with a blank line added after every
line and require both passes to be clean, or split long runs at line ends
before they reach the scanner. Either way a single line longer than 25 kB
stays exposed, so say so in the architecture guide. Test with a token at each
offset across one cut in a file with no blank lines.

### Q19 — Journal hooks stop without warning when the checkout moves

Security, low. [protect](bin/protect) stores an absolute `core.hooksPath`. Git
runs no hooks and prints nothing when that directory is missing, so renaming
the Quire checkout, or checking out an older commit in it, turns off the
commit checks in every protected journal. `dump` still scans.

Have `bin/quire` or the refresh worker warn when the configured hooks path is
missing, or install small stub hooks in the journal that fail closed without
the toolkit. Say in the README that the failure is silent.

### Q27 — A truncated `refresh.py` makes the worker exit silently

Bug, low. `upgrade()` re-executes the script when it changes, is non-empty and
compiles. A file cut at a statement boundary by an interrupted write passes,
the new process never reaches `main()` and exits 0.

Require a marker at the end of the file, such as a version constant after the
`main()` call, before the exec. Test with a truncated copy.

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

### Q32 — NUL bytes in a cache file still stall the prompt

Bug, low. The reader in [prompt.sh](prompt/prompt.sh) limits rows and line
length, but Bash's `read` discards NUL bytes without counting them. A `counts`
file holding 300 MB of NUL bytes made one prompt take about 1.4 seconds in one
run. No builtin reports a file's size, so the reader cannot refuse the file.

The worker never writes NUL bytes, so this needs a damaged or hostile cache.
Either accept and document it, or have the worker check and replace an
oversized `counts` file each cycle. Test with a sparse file.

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
