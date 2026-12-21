<img src="docs/artwork/quire.png" width="96" align="right" alt="">

# Quire

A quire is a Git journal for related projects. Keep one for work, another for personal infrastructure and another for the garden. Each journal owns its notes and history. One Quire checkout supplies the commands, prompt and agent instructions.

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

## Choose which badges to show

Add `--prompt` to read cached counts or `--watch` to start background refreshes. These options use [quire.toml](prompt/quire.toml.example) at the journal root. Register journals in the order you want to see them.

```bash
source ~/src/quire/shell.sh
for journal in ~/context ~/infra ~/garden; do
    [[ -r "$journal/quire.toml" ]] || continue
    quire_add "$journal" --watch
done
```

The [prompt guide](prompt/README.md) explains visibility, trackers, placement and how to stop a watcher. Review each journal's configuration before enabling its watcher. Loading `shell.sh` alone leaves your prompt alone.

## Start a journal

Link the [creation skill](new-quire/SKILL.md) once if it isn't installed.

```bash
mkdir -p ~/.agents/skills
ln -sT ~/src/quire/new-quire ~/.agents/skills/new-quire
```

> Use $new-quire to create ~/garden for garden planning. Start with irrigation and planting. My first priority is to measure the beds. Include the gdn prompt.

The [journal conventions](JOURNAL.md) cover priorities, project files and automatic local commits. Each journal's agent instructions point there and add rules specific to that journal.

## Developing Quire

See the [architecture guide](docs/ARCHITECTURE.md) for how the commands, journals and prompt fit together.

Use Bash 5.1+, Git 2.41+, standard GNU utilities, flock and Python 3.14 in `~/.venv/default`. On Linux x86-64, install the development tools once per checkout. Run the [offline checks](docs/CHECK-GATE.md) before each toolkit commit.

```bash
./tools/install-checks
./check
```

Run `./setup` to enable the pre-commit hook in this clone. It checks the staged files in a temporary directory. [GitHub Actions](.github/workflows/check.yml) runs the same checks on pull requests. Quire adds no pre-push hook or push workflow.
