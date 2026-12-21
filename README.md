<img src="docs/artwork/quire.png" width="96" align="right" alt="">

# Quire

Quire helps you pick up where you left off across several projects. Capture a thought from any directory, see what needs doing and keep a short list of priorities for the day.

A journal is a folder of Markdown files with its own Git history. Edit the files yourself or ask a coding agent to help organise your notes.

Each journal gets a Bash command named after its folder. You might use `work` for your job and `garden` for projects at home.

```console
$ garden pick 1
1. [planting] Measure the beds
$ garden dump 'Check the seed trays'
Committed inbox.md locally (1 waiting for triage)
```

The new thought stays in the inbox until you decide what to do with it. [A day with Quire](docs/A-DAY-WITH-QUIRE.md) follows it from capture to completion.

## Get Quire

For the local commands, use Bash 5.1+, Git, standard GNU utilities (including `shuf`), `awk` and `flock`. Make sure Git has a name and email for local commits. Python is only needed for refreshing prompt badges and for development.

```bash
git clone https://github.com/vhata/quire.git ~/src/quire
```

Keep this checkout in place. It supplies the commands for all your journals. The examples use a separate directory, `~/garden`, for your notes.

## Create your first journal

Choose one of the following methods. If you already have a journal, [open it in Bash](#open-a-journal).

### By hand

This creates a small journal and makes its first local commit. It stops if `~/garden` already exists.

```bash
(
    set -e
    mkdir ~/garden
    cd ~/garden
    git init
    mkdir -p projects/planting
    echo '.cache/' > .gitignore
    cp ~/src/quire/new-quire/assets/inbox.md .
    printf '# Now\n\n## Focus\n\nSpring planting\n\n## Up next\n\n1. Measure the beds\n' > NOW.md
    printf '# Planting\n\nPrepare the beds for spring.\n' > projects/planting/README.md
    printf '# Planting\n\n## Now\n\n- [ ] Measure the beds\n' > projects/planting/TODO.md
    echo '# Notes' > projects/planting/notes.md
    git add .gitignore inbox.md NOW.md projects
    git commit -m 'Start the garden journal'
)
```

### With Codex

The [new-quire skill](new-quire/SKILL.md) gives Codex instructions and templates for creating a journal. Link it once if it isn't installed.

```bash
mkdir -p ~/.agents/skills
ln -sT ~/src/quire/new-quire ~/.agents/skills/new-quire
```

Start a new Codex session and paste this request into Codex.

> Use $new-quire to create ~/garden for spring planting. Start with a planting project. My first priority is to measure the beds.

Codex creates the files, adds journal instructions for the agent and makes a local setup commit. You can also request other projects or a prompt badge.

## Open a journal

In Bash, register the folder as a command for the current shell. Add these two lines to `~/.bashrc` if you want the command in every interactive Bash session.

```bash
source ~/src/quire/shell.sh
quire_add ~/garden
```

Try a read-only command from any directory. Here's what the handmade journal shows when you search for projects containing `plant` in their names.

```console
$ garden todo plant

=== planting ===

## Now

- [ ] Measure the beds
```

| Command | What it does |
| --- | --- |
| `garden now` | Prints `NOW.md`, your handpicked priorities. |
| `garden todo [project]` | Shows project TODO files. Filter by any part of a project directory name. |
| `garden pick [n] [project]` | Samples up to five open actions at random by default. |
| `garden dump 'Check the seed trays'` | Adds one line to `inbox.md` and commits it locally. The first 60 characters go into the commit subject. |

Registration checks for `projects/` and `inbox.md`. For `dump`, the journal must be its own Git repository with a committed inbox. Resolve pending inbox edits first. Unrelated staged files stay staged.

The folder name becomes the command. If it's already taken or isn't a valid Bash name, use `quire_add "$HOME/my trips" --as travel`. To skip shell registration entirely, run `~/src/quire/bin/quire ~/garden todo`.

## Work with an agent

Two optional commands launch a coding agent in the journal. They require the `codex` command by default. For Claude Code, use `quire_add ~/garden --agent claude`. Each registration selects the launcher again, so keep `--agent claude` when adding options such as `--prompt` or `--watch`.

If you created the journal by hand, first copy the [instructions template](new-quire/assets/instructions.md) to `~/garden/AGENTS.md` for Codex or `~/garden/CLAUDE.md` for Claude. It points the agent to the [journal conventions](JOURNAL.md).

- `garden triage` asks the agent to propose a home for each inbox item and wait for your agreement before moving or removing it.
- `garden morning` asks it to check local sources, run relevant read-only diagnostics and update project notes and priorities.

The conventions authorise the agent to commit approved triage changes and morning updates locally without a separate confirmation. They tell it never to push automatically.

## Choose which badges to show

An optional badge like `[gdn 1 inbox:1]` in your Bash prompt means the garden has one open action and one thought to sort. [Show your first badge](prompt/README.md#show-your-first-badge) to set up local counts for one journal.

For several configured journals, use this loop after your normal prompt setup. It registers commands and starts background refreshes in display order. Review each journal's `quire.toml` first, especially any tracker settings.

```bash
source ~/src/quire/shell.sh
for journal in ~/context ~/infra ~/garden; do
    [[ -r "$journal/quire.toml" ]] || continue
    quire_add "$journal" --watch
done
```

Use `--prompt` instead of `--watch` to read existing caches without starting workers. The [prompt guide](prompt/README.md) covers placement, visibility, trackers and stopping a watcher.

## Developing Quire

Use a separate worktree to try changes. Live journals use this checkout and running watchers reload edits to the refresh worker. See [AGENTS.md](AGENTS.md) and the [architecture guide](docs/ARCHITECTURE.md).

The development checks require Git 2.41+ and Python 3.14 in `~/.venv/default`. On Linux x86-64, install the development tools once per checkout. Run the [offline checks](docs/CHECK-GATE.md) before each toolkit commit.

```bash
./tools/install-checks
./check
```

Run `./setup` to enable the pre-commit hook in this clone. It checks the staged files in a temporary directory. [GitHub Actions](.github/workflows/check.yml) runs the same checks on pull requests. Quire adds no pre-push hook or push workflow.
