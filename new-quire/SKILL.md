---
name: new-quire
description: Create a local Git journal for Markdown project notes, priorities, TODOs and inbox captures. Use for a new quire with its own Bash command and automatic local note commits, or to configure a quire prompt badge.
---

# New quire

A journal holds the user's notes, local instructions and optional prompt configuration. Shared commands and conventions stay in Quire. Resolve this skill's directory through symlinks to find its parent checkout (normally `~/src/quire`). Adjust the example paths below and in the instructions template if it lives elsewhere.

## Choose the scope

- Inspect the destination and its instructions first. Preserve existing files, history and unrelated work. For a prompt-only request, go straight to the prompt section.
- Use the requested path, purpose, projects and priorities. Ask only for essentials you can't infer. Leave unknown tasks and facts empty. Keep other journals' data, credentials and permissions out.
- Default the shell command to the directory name. If it isn't a free Bash identifier, use `--as NAME` with a unique name. Quire launches Codex by default. If the user requests Claude Code for the journal, include `--agent claude` in every `quire_add` example and verification, including those with `--prompt` or `--watch`. Preserve any other requested `--agent PROGRAM`.

## Create the journal

1. Check that Git, Gitleaks and Perl are on `PATH`. Initialize a separate Git repository for a new journal. Never commit into a parent checkout. Nothing Quire writes into a journal needs an ignore rule, so create a `.gitignore` only when the journal will hold private inputs or generated files, and list just those in it. Record only credential references and rotation tasks. Never ask for or repeat secret values.
2. Read [the journal conventions](../JOURNAL.md). Copy `assets/NOW.md` and `assets/inbox.md` into the journal root. Fill Focus and Up next from the user's priorities.
3. Create `projects/<slug>/README.md`, `TODO.md` and `notes.md` per project. Track empty `projects/` and `archive/` directories with `.gitkeep`.
4. Use `assets/instructions.md` for `CLAUDE.md` with Claude Code or `AGENTS.md` with Codex. Keep the reference to the shared conventions and add the user's domain-specific instructions. For both agents, keep shared instructions in `AGENTS.md` and import them with an `@AGENTS.md` line in `CLAUDE.md`.
5. Write a concise README with the purpose, project links and command examples. Show `source ~/src/quire/shell.sh` followed by the chosen registration, such as `quire_add ~/garden --agent claude` for Claude Code or `quire_add ~/garden` for Codex. Document now, todo, pick, dump, morning and triage. Leave the user's shell startup files unchanged.
6. Include the optional prompt only when requested. Keep all scripts, helper links and prompt workers out of the journal. Run `~/src/quire/bin/quire ~/garden protect` with the actual journal path before staging files. It installs `pre-commit` and `commit-msg` hooks in the journal's `.git/hooks` that run the checks from the Quire checkout and block commits when that checkout cannot be found. If setup fails, preserve existing hooks and any configured `core.hooksPath`, and report the blocker without committing. Tell the user to run protect again if the Quire checkout or the journal ever moves. Review and commit just the setup files locally, including `inbox.md`, before using dump. Don't add a remote or push.

## Optional prompt

- Pick a unique label such as `gdn`. Run `~/src/quire/prompt/install ~/garden gdn` with the actual directory and label. This creates only `quire.toml` at the journal root. Preserve existing settings. The badge cache is kept outside the journal.
- Follow the [prompt guide](../prompt/README.md) for visibility and tracker settings. Default to local counts. Keep external access and watcher startup opt-in. For requested [periodic checks](../prompt/README.md#periodic-checks), document the scripts and the journal’s `checks` command. Leave approval of each script to the user.
- Add `--prompt` to the chosen registration for cached badges or `--watch` for automatic refreshes. For badges alone, use `quire_prompt_enable ~/garden`. A loop can register multiple directories in display order.

## Verify

- Check links and priority text. From another directory in a temporary Bash session, register the journal and check that `help` names the chosen launcher. Run now, todo, a project filter and pick. An empty journal should show no tasks, and `todo` prints nothing when no work is open.
- In a disposable Git copy with a tracked inbox, stage another file, capture two thoughts and verify two inbox-only commits, newest first under one date, with the other file still staged. Capture one of them with the heredoc command from the journal conventions, using text that contains `$(date)`, and check that the inbox holds it unchanged.
- For a prompt with local counts, run `~/.venv/default/bin/python ~/src/quire/prompt/refresh.py ~/garden` with the chosen directory. Confirm the label and count in a disposable shell with `--prompt`. Repeated registration should show each badge once.
- Check final status and report the path, command, setup commit and any missing dependencies or unverified behavior.
