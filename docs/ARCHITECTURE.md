# Architecture

## Layout

One checkout serves several independent Git journals. A journal contains
Markdown and local agent instructions.

| Component | Responsibility |
| --- | --- |
| [shell.sh](../shell.sh) | Registers a Bash command per journal. |
| [bin/quire](../bin/quire) | Selects the journal and dispatches commands to shared helpers. |

## Contracts

### Commands

`quire_add DIR --as NAME` stores the logical root under `NAME`.
The resulting command calls `bin/quire DIR ACTION …`. The dispatcher requires
`projects/` and `inbox.md` and changes directory before running a helper.

[todo](../bin/todo) shows project TODO files. [pick](../bin/pick) samples
lines starting with `- [ ] ` in `projects/*/TODO.md`. Archived projects
live outside `projects/`.

## Invariants

- Only a validated Bash identifier enters a generated function definition.
  Pass paths and arguments as data. Clear `CDPATH` when resolving
  roots and reject empty paths and bare `-`. Bash treats `cd -` as a request
  to return to `$OLDPWD`.

## Why it is this way

Keeping helpers in one checkout lets journals share fixes without copying
scripts into each Git history. Plain Markdown keeps notes readable with
ordinary shell tools.
