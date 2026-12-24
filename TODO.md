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
