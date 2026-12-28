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

For the local commands, use Bash 5.1+, Git, standard GNU utilities (including `shuf`), `awk`, `flock` and Perl 5. Make sure Git has a name and email for local commits. Python is only needed for prompt refreshes, periodic checks and development.

Install [Gitleaks](https://github.com/gitleaks/gitleaks#installing) on your `PATH` for captures and journal commits. Quire tests with version 8.30.1. On macOS, use `brew install gitleaks`.

```bash
git clone https://github.com/vhata/quire.git ~/src/quire
```

Keep this checkout in place. It supplies the commands for all your journals. The examples use a separate directory, `~/garden`, for your notes.

## Create your first journal

Create the journal [by hand](#by-hand), [with Claude Code](#with-claude-code) or [with Codex](#with-codex). Both agents use the same [new-quire skill](new-quire/SKILL.md), a set of instructions and templates for creating the files and making a local setup commit. If you already have a journal, [open it in Bash](#open-a-journal).

### By hand

This creates a small journal and makes its first local commit. It stops if `~/garden` already exists.

```bash
(
    set -e
    mkdir ~/garden
    cd ~/garden
    git init
    mkdir -p projects/planting
    cp ~/src/quire/new-quire/assets/inbox.md .
    printf '# Now\n\n## Focus\n\nSpring planting\n\n## Up next\n\n1. Measure the beds\n' > NOW.md
    printf '# Planting\n\nPrepare the beds for spring.\n' > projects/planting/README.md
    printf '# Planting\n\n## Now\n\n- [ ] Measure the beds\n' > projects/planting/TODO.md
    echo '# Notes' > projects/planting/notes.md
    ~/src/quire/bin/quire . protect
    git add inbox.md NOW.md projects
    git commit -m 'Start the garden journal'
)
```

### With Claude Code

Link the skill once in [Claude Code's personal skills directory](https://code.claude.com/docs/en/skills).

```bash
mkdir -p ~/.claude/skills
ln -s ~/src/quire/new-quire ~/.claude/skills/
```

Start a new session with `claude` and enter this request at the Claude Code prompt.

> /new-quire Create ~/garden for spring planting. Start with a planting project. My first priority is to measure the beds. Use Claude Code for this journal.

### With Codex

Link the skill once in the Codex skills directory.

```bash
mkdir -p ~/.agents/skills
ln -s ~/src/quire/new-quire ~/.agents/skills/
```

Start a new session with `codex` and enter this request at the Codex prompt.

> Use $new-quire to create ~/garden for spring planting. Start with a planting project. My first priority is to measure the beds.

## Open a journal

In Bash, load Quire once.

```bash
source ~/src/quire/shell.sh
```

Run **one** of these commands to register `garden` in the current shell. The local commands work without either agent installed.

| How you'll use Quire | Bash registration | Journal instructions |
| --- | --- | --- |
| Local commands only | `quire_add ~/garden` | None needed |
| Claude Code | `quire_add ~/garden --agent claude` | `~/garden/CLAUDE.md` |
| Codex (default agent) | `quire_add ~/garden` | `~/garden/AGENTS.md` |

Put the `source` line and your chosen registration in `~/.bashrc` to keep them in new terminals.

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
| `garden todo [--all] [project]` | Shows the open work in project TODO files. Filter by any part of a project directory name. |
| `garden checks` | Shows cached [periodic checks](prompt/README.md#periodic-checks) and what needs attention. |
| `garden pick [n] [project]` | Samples up to five open actions at random by default. |
| `garden dump 'Check the seed trays'` | Adds one line to `inbox.md` and commits it locally. The first 60 characters go into the commit subject. |
| `garden protect` | Enables secret checks for local Git commits in this journal. |

`todo` leaves out blank lines, finished `[x]` items with the lines indented under them, and `##` or deeper headings with nothing left below. Bulleted and numbered items count alike, so `1. [x]` is finished and `1. [ ]` is open. No open item is ever left out: a finished item stays when a line that reads as an open `[ ]` item is indented under it. A project with nothing left isn't listed, so the command prints nothing when no work is open. A fenced code block that is closed is printed as written. A fence that is never closed, or not closed before the end of the finished item it sits under, is treated as ordinary text. `garden todo --all` prints each file whole apart from its title. Put `--` before a project text that starts with a dash, as in `garden todo -- -old`.

Registration checks for `projects/` and `inbox.md`. For `dump`, the journal must be its own Git repository with a committed inbox, on a branch with no merge or rebase in progress. `inbox.md` must be a regular, writable file. Resolve pending inbox edits first. Unrelated staged files stay staged. If the commit fails, `dump` puts the inbox back, reports that nothing was captured and prints your line so you can retry.

Called with no text, `dump` reads the line from standard input, as in `garden dump < thought.txt`. A script or agent can pass text this way without a shell expanding it. The input must be one line of at most 16384 characters, with or without a final newline. `dump` refuses empty input, a second line, a carriage return, a NUL byte or a longer line, and captures nothing. It waits for the input to end, so a pipe that is never closed keeps it waiting. In a terminal, `garden dump` on its own prints the usage.

The folder name becomes the command. If it's already taken or isn't a valid Bash name, use `quire_add "$HOME/my trips" --as travel`. To skip shell registration entirely, run `~/src/quire/bin/quire ~/garden todo`.

## Keep credentials out of notes

Write “Rotate the API key” or the name of a password manager entry. Never paste the value into a command or chat. Shell history and chat logs can retain it even if Quire blocks the capture.

`dump` checks the full line locally with Gitleaks before writing to the inbox. New journals also check staged changes and commit messages with Git hooks. For an existing journal or a fresh clone, run `garden protect` once after registration. It installs two small hooks in the journal's `.git/hooks`, `pre-commit` and `commit-msg`, which run Quire's [journal hooks](journal-hooks) from this checkout. It records the checkout's location in the journal's Git configuration as `quire.journalHooks`, and sets the journal's own `core.hooksPath` to the full path of that `.git/hooks` so that a hooks path in your user or system Git configuration cannot turn the checks off. `protect` needs Git 2.26 or later.

`protect` refuses to replace a `pre-commit` or `commit-msg` hook it did not install. It also refuses when a hooks path is already set somewhere it will not override: your user or system configuration, a file the journal's configuration includes, or a working tree's own configuration. The message names the place. Hooks for other events in `.git/hooks` keep running.

Keep the Quire checkout in place. If it moves, or an older commit without the journal hooks is checked out in it, every commit in a protected journal is blocked with a message until you run `protect` again from the checkout's current location, for example `~/src/quire/bin/quire ~/garden protect`. Running `protect` again is safe at any time.

A few changes can still turn the checks off without a message from `git commit`. A `garden` command prints a warning when it finds one, `garden dump` refuses to commit until it is repaired, and `garden protect` repairs it or names the setting to remove. A journal with a prompt badge also shows [`unchecked`](prompt/README.md#unchecked-commits) in it after the next refresh, whether or not you run a `garden` command, as long as the refresh worker can run the check.

- You moved or renamed the journal. The stored hooks path still names the old location, where Git finds no hooks. Run `garden protect` again after every move.
- The installed hooks were deleted, edited or made non-executable.
- A hooks path was set for one working tree, or in a file the journal's Git configuration includes.
- The journal was protected by an earlier version of Quire, which pointed `core.hooksPath` into the checkout. Git runs no hooks when that directory is missing. Run `garden protect` once in each such journal to switch it to the installed hooks.

The commit check reads every file a commit adds or changes in full, along with its path. File type, location and Git settings make no difference, and a `.gitleaksignore`, `.gitleaks.toml` or `gitleaks:allow` comment in the journal has no effect. A file that already holds a flagged value blocks further edits to it until you replace the value.

If a check flags a possible secret, replace the value with a reference and retry. If the scanner fails, check `gitleaks version`, `perl -v` and your `PATH`. A rejected commit leaves your edits in place and Git may retain the proposed message in `.git/COMMIT_EDITMSG`. The opening line of a private key block is flagged on its own, so quoting that line in a note is blocked too, as is the line in base64, hexadecimal or percent-encoded form. Describe it in words. These checks can miss passwords in prose, unfamiliar formats and a credential other than a key block that runs over 8,000 bytes in a long file without blank lines. They don't scan existing history or prevent bypassing Git hooks.

## Work with an agent

Two optional commands start an interactive session in the journal. Run `garden help` to check which program they will launch. The agent must be installed and available on your `PATH`.

If you created the journal by hand, copy the [instructions template](new-quire/assets/instructions.md) to the [file for your agent](#open-a-journal). It points to the [journal conventions](JOURNAL.md). To use both agents, keep the shared rules in `AGENTS.md` and [import them](https://code.claude.com/docs/en/memory) with a line containing `@AGENTS.md` in `CLAUDE.md`.

- `garden triage` asks the agent to propose a home for each inbox item and wait for your agreement before moving or removing it.
- `garden morning` asks it to check local sources, run relevant read-only diagnostics and update project notes and priorities.

The conventions authorise the agent to commit approved triage changes and morning updates locally without a separate confirmation. They tell it never to push automatically.

Once both agents have journal instructions, switch between them by running the other registration command. To use Claude Code once without changing your registration, run `QUIRE_AGENT=claude ~/src/quire/bin/quire ~/garden triage`.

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

`--watch` needs Linux or macOS and Python at `~/.venv/default/bin/python`. Where the watcher or badge cannot start, `quire_add` prints a warning, returns status 3 and still registers the journal's command.

Run [`quire_watchers`](prompt/README.md#list-running-watchers) from any directory to see the journals being watched across your shells, with each worker's PID, elapsed time, CPU usage and memory.

Each `quire_add` selects the agent again. For Claude Code, use `quire_add "$journal" --agent claude --watch` in the loop. Use `--prompt` instead of `--watch` to read existing caches without starting workers. The [prompt guide](prompt/README.md) covers placement, visibility, trackers and stopping a watcher.

For reminders that clear when the underlying condition changes, add [periodic checks](prompt/README.md#periodic-checks). A journal can check for missing meeting notes daily or outstanding invitations weekly. Its scripts supply the counts. Use `work checks` to see the details and `work checks --refresh notes` to check again. You can [show checks separately](prompt/README.md#show-checks-separately) and [align them on the right](prompt/README.md#align-checks-on-the-first-line) of a two-line Bash prompt.

## Developing Quire

Use a separate worktree to try changes. Live journals use this checkout and running watchers reload edits to the refresh worker. See [AGENTS.md](AGENTS.md) and the [architecture guide](docs/ARCHITECTURE.md).

The development checks require Git 2.41+ and Python 3.14 in `~/.venv/default`. On Linux x86-64, install the development tools once per checkout. Run the [offline checks](docs/CHECK-GATE.md) before each toolkit commit.

```bash
./tools/install-checks
./check
```

Run `./setup` to enable the pre-commit hook in this clone. It checks the staged files in a temporary directory. [GitHub Actions](.github/workflows/check.yml) runs the same checks on pull requests. Quire adds no pre-push hook or push workflow.
