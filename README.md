# Quire

A quire is a Git journal for related projects. Keep one for work, another for personal infrastructure and another for the garden. Each journal owns its notes and history. One Quire checkout supplies the commands and agent instructions.

## Open a journal

In Bash, load Quire once and register a directory. This example assumes a journal at `~/garden`.

```bash
source ~/src/quire/shell.sh
quire_add ~/garden

garden now
garden todo planting
garden pick 1
garden dump 'Check the seed trays'
garden triage
garden morning
```

- `now` shows the current focus. `todo` lists project actions and accepts a partial project name. `pick` samples open actions.
- `dump` commits one thought to the local inbox. The commit subject includes its first 60 characters. Pending inbox edits must be resolved first. Unrelated staged files stay staged.
- `triage` asks the agent to sort the inbox with you. `morning` refreshes project notes. Both run in the selected journal.

The folder name becomes the command. Use `quire_add "$HOME/my trips" --as travel` for a different name or `--agent claude` to change the default launcher from Codex. Quire refuses to shadow an existing command.

Without a shell function, run `~/src/quire/bin/quire ~/garden todo` from any directory. The journal needs `projects/` and `inbox.md`. No scripts or links are needed inside it.

The [journal conventions](JOURNAL.md) cover priorities, project files and automatic local commits. Each journal's agent instructions point there and add rules specific to that journal.

## Cache local counts

The [prompt guide](prompt/README.md) shows how to configure a journal and refresh its task and inbox counts.

## Developing Quire

See the [architecture guide](docs/ARCHITECTURE.md) for how the commands and journals fit together.

Use Bash 5.1+, Git, standard GNU utilities, flock and Python 3.14 in `~/.venv/default`. Run the [offline checks](docs/CHECK-GATE.md) from the repository root before each toolkit commit.

```bash
./check
```
