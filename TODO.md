# Open work

Follow-ups, bugs and deferred pieces found during other work.

Each entry has an id, what it is, a starting point, and what finished looks like.
Entries that cannot be started yet carry a `Blocked by:` line naming what would
unblock them.

**If you are an agent working here:** before you stop to ask a question, check
whether it belongs in this file instead. Write the entry with its `Blocked by:`
line, then pick something from **Ready** and carry on. Move an entry to Ready the
moment nothing blocks it. Delete it when it lands, naming the id in the commit
message.

## Blocked

Nothing blocked.

## Ready

### Q1 — Test the multi-journal Bash loop and watcher lifecycle

Start with the `quire_add --watch` loop in [README.md](README.md) and the
tests in [prompt/test_prompt.py](prompt/test_prompt.py). Use disposable
journals with local counts only. Verify that badges appear once in order,
watchers survive shell exit, and a second shell starts no duplicate workers.
Stop and restart one watcher while the other keeps refreshing. Clean up all
test workers even on failure.

### Q2 — Add regression tests for concurrent captures and failed commits

Extend [test_quire.py](test_quire.py) to exercise [bin/dump](bin/dump) in a
disposable Git journal. Verify that simultaneous captures each produce one
inbox-only commit and leave unrelated staged changes intact. Force a commit
failure and check that the command reports it, preserves the capture on disk
and refuses another capture until the pending edit is resolved.

### Q3 — Make watcher startup failures easier to diagnose

Start with `quire_prompt_enable` in [prompt/prompt.sh](prompt/prompt.sh),
which discards the detached worker's errors. Give users a way to tell why
a watcher failed to start and document it in [prompt/README.md](prompt/README.md).
Test with an invalid `quire.toml` and an already running watcher so users
can distinguish the two cases. Keep prompt rendering cache-only and free
of external commands.

### Q4 — Make hidden project handling consistent

With only `projects/.hidden/TODO.md` containing one open action, the prompt
counts one task while `pick` finds none under default Bash settings. Compare
the globs in [todo](bin/todo), [pick](bin/pick) and [refresh.py](prompt/refresh.py).
Document one rule and test that all three agree for a journal with both
visible and hidden projects.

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

In [test_prompt.py](prompt/test_prompt.py), cover fresh, 1–3 days, each mark
alone and together, clearing on the next refresh, missing or empty repositories,
the opt-out and `attention`. Accept or skip old seven-field rows safely.
Older shells skip extended rows until users re-source `shell.sh`. Document
the upgrade and marks in the [prompt guide](prompt/README.md) and the
cache fields in the [architecture guide](docs/ARCHITECTURE.md).
