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

Items are listed in priority order. Independent items can start in parallel.

- **Capture and watcher reliability** — Q2, Q1, Q3. Protect inbox writes
  first. Q3 can reuse Q1's tests for detached workers.
- **Consistent behaviour** — Q4, Q6, Q7, Q8. Q4 stands alone. Coordinate
  the launcher examples in Q6 and Q7. Q8 only affects contributors.
- **New capabilities** — Q9, Q5, Q52. Use the creation conventions from Q7
  when checking upgrades. Keep the prompt cache change in Q5 separate
  from watcher diagnostics. Q52 can start independently.

### Q2 — Add regression tests for concurrent captures and failed commits

Extend [test_quire.py](test_quire.py) to exercise [bin/dump](bin/dump) in a
disposable Git journal. Start two concurrent captures with distinct text. Verify
one inbox-only commit per thought in either order, with no lost or duplicate
lines. Force a commit failure with a rejecting hook. Check that `dump`
reports the failure, preserves the capture on disk, leaves `HEAD` unchanged
and refuses another capture. Commit the pending edit and verify that the
next capture succeeds. Unrelated staged changes must survive throughout.

### Q1 — Test the multi-journal Bash loop and watcher lifecycle

Start with the `quire_add --watch` loop in [README.md](README.md) and the
tests in [prompt/test_prompt.py](prompt/test_prompt.py). Use disposable
journals with local counts only. Register from two real Bash shells.
Check badge order, one badge per journal and one continuing worker per
journal after both shells register. Close one shell and verify that both
journals still refresh. Stop and restart one watcher while the other keeps
refreshing. After the last shell closes, check the grace period and idle
exit. Shorten the five-minute timeout in a disposable copy if needed.
Use bounded waits and clean up all workers even on failure.

### Q3 — Make watcher startup failures easier to diagnose

Start with `quire_prompt_enable` in [prompt/prompt.sh](prompt/prompt.sh),
which discards the detached worker's errors. Give users a way to tell why
a watcher failed to start and document it in [prompt/README.md](prompt/README.md).
Distinguish a failed launch from normal reuse of a running worker and
from a worker paused by invalid `quire.toml`. Test all three and verify that
fixing the configuration resumes polling. Keep prompt rendering cache-only
and free of external commands.

### Q4 — Make hidden project handling consistent

With only `projects/.hidden/TODO.md` containing one open action, the prompt
counts one task while `pick` finds none under default Bash settings. Compare
the globs in [todo](bin/todo), [pick](bin/pick) and [refresh.py](prompt/refresh.py).
Document one rule and test that all three agree for hidden-only and mixed
journals, including when Bash inherits `dotglob`.

### Q6 — Respect QUIRE_AGENT when registering a journal

Make `quire_add` in [shell.sh](shell.sh) use an explicit `--agent PROGRAM`
first, then a nonempty `QUIRE_AGENT`, then `codex`. Match the fallback in
[bin/quire](bin/quire). Document when the choice is made and how to override
it for one journal. In [test_quire.py](test_quire.py), use stub launchers
to check both entry points, unset and empty defaults, and two journals
with different agents in the same shell. Use explicit `--agent codex` or
`--agent claude` wherever the [README](README.md) or [prompt guide](prompt/README.md)
promises that particular agent.

### Q7 — Default new journals to the agent creating them

Update the [creation skill](new-quire/SKILL.md) so a request that names no
launcher uses Claude Code when run in Claude Code and Codex when run in
Codex. Honour an explicit user choice first. Carry the choice through to
the journal instructions, README and badge examples. Verify both defaults
and an explicit override in disposable journals. Check the generated
registration with `help` even when `QUIRE_AGENT` names the other agent.
Update the [setup examples](README.md) to show the defaults.

### Q8 — Share contributor instructions with Claude Code

Add a root `CLAUDE.md` containing `@AGENTS.md` so Claude Code sessions that
look for that file use the same [contributor instructions](AGENTS.md).
Keep the rules in one place. In [the repository tests](tests/test_repository.py),
check that the import resolves to the toolkit's instructions. Leave individual
journals' instructions alone.

### Q9 — Add a skill to upgrade an existing journal

Start with a read-only comparison of the selected journal against the
[creation skill](new-quire/SKILL.md) and [journal conventions](JOURNAL.md)
in the updated local checkout. Explain which updates already apply through
shared files. Preview any proposed edits to the journal's layout, agent
instructions or `quire.toml` and wait for approval.

Recognise an existing `@AGENTS.md` import or `CLAUDE.md` symlink to
`AGENTS.md`. Avoid duplicating instructions or writing through the link.
Preserve the existing agent choice, notes, custom instructions, settings
and unrelated edits. Commit only approved changes locally.

Document the upgrade in [README.md](README.md) for Claude Code and Codex.
Test both ways of sharing instructions in disposable journals. Verify that
an approved upgrade preserves custom settings and unrelated staged work.
Declining the upgrade or rerunning it after success must leave the files,
Git index and `HEAD` unchanged.

### Q5 — Flag quiet journals and uncommitted changes in the prompt

After 24 hours, show the age of the last commit in whole days. Show `!`
for uncommitted changes, including untracked files. Either mark should
trigger `attention`. Start with plain text, as in `[ctx 38 a1 2d! inbox:1]`.
Enable both by default with a per-journal opt-out in `quire.toml`. Any
commit, including `dump`, resets the age. Keep `!` if unrelated changes remain.

Have `row()` in [refresh.py](prompt/refresh.py) cache the commit timestamp
and dirty flag each cycle. Show neither mark unless the configured path
is a Git root with a commit. In [prompt.sh](prompt/prompt.sh), validate
both fields and compute age with `EPOCHSECONDS`. Keep Git in the worker
and rendering limited to Bash builtins and the local cache.

In [test_prompt.py](prompt/test_prompt.py), cover fresh commits, the 24-hour
boundary, 1–3 days, each mark alone and together, clearing on the next
refresh, missing or empty repositories, the opt-out and `attention`. If Git
fails, preserve the task and inbox counts. Accept or skip old seven-field
rows safely.

Older shells skip extended rows until users re-source `shell.sh`. Document
the upgrade and marks in the [prompt guide](prompt/README.md) and the
cache fields in the [architecture guide](docs/ARCHITECTURE.md).

### Q52 — Return journal priorities as JSON with `now --json`

Tools that display a journal's priorities currently have to parse
`NOW.md` and track changes to its layout. Let Quire handle that parsing.

Add a read-only `now --json` option to [bin/quire](bin/quire). Document
the JSON format in [README.md](README.md) with a `version`, the `focus`
text and an ordered `next` array of Up next actions. Omit unrelated
sections and project notes. Keep plain `now` output unchanged.

Test direct invocation and a registered command in disposable journals.
Preserve action order and multiline text. Valid empty sections should
produce an empty string and an empty array. For missing or malformed
input, exit nonzero with no partial JSON or private text in diagnostics.
