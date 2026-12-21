---
name: new-quire
description: Create a local Git journal for Markdown project notes, priorities, TODOs and inbox captures. Use for a new quire with its own Bash command and automatic local note commits, or to configure a quire prompt badge.
---

# New quire

A journal holds the user's notes, local instructions and optional prompt configuration. Shared commands and conventions stay in Quire. Resolve this skill's directory through symlinks to find its parent checkout (normally `~/src/quire`). Adjust the example paths below and in the instructions template if it lives elsewhere.

## Choose the scope

- Inspect the destination and its instructions first. Preserve existing files, history and unrelated work. For a prompt-only request, go straight to the prompt section.
- Use the requested path, purpose, projects and priorities. Ask only for essentials you can't infer. Leave unknown tasks and facts empty. Keep other journals' data, credentials and permissions out.
- Default the shell command to the directory name. If it isn't a free Bash identifier, use `--as NAME` with a unique name. Only select a different agent launcher with `--agent PROGRAM` if requested.

## Create the journal

1. Initialize a separate Git repository for a new journal. Never commit into a parent checkout. Ignore `.cache/` and any private inputs or generated files.
2. Read [the journal conventions](../JOURNAL.md). Copy `assets/NOW.md` and `assets/inbox.md` into the journal root. Fill Focus and Up next from the user's priorities.
3. Create `projects/<slug>/README.md`, `TODO.md` and `notes.md` per project. Track empty `projects/` and `archive/` directories with `.gitkeep`.
4. Use `assets/instructions.md` for the journal's `AGENTS.md` or `CLAUDE.md`. Keep the reference to the shared conventions and add the user's domain-specific instructions. For both agents, point them to a single set of instructions.
5. Write a concise README with the purpose, project links and command examples. Use `source ~/src/quire/shell.sh` followed by `quire_add ~/garden` for a journal called garden. Document now, todo, pick, dump, morning and triage. Leave the user's shell startup files unchanged.
6. Include the optional prompt only when requested. Keep all scripts, helper links and prompt workers out of the journal. Review and commit just the setup files locally, including `inbox.md`, before using dump. Don't add a remote or push.

## Optional prompt

- Pick a unique label such as `gdn`. Run `~/src/quire/prompt/install ~/garden gdn` with the actual directory and label. This creates only `quire.toml` at the journal root. Preserve existing settings and ensure `.cache/` is ignored.
- Follow the [prompt guide](../prompt/README.md) for visibility and tracker settings. Default to local counts. Keep external access and watcher startup opt-in.
- Document `quire_add ~/garden --prompt` for cached badges and `--watch` for automatic refreshes. For badges alone, use `quire_prompt_enable ~/garden`. A loop can register multiple directories in display order.

## Verify

- Check links and priority text. From another directory in a temporary Bash session, register the journal and run now, todo, a project filter and pick. An empty journal should show no tasks.
- In a disposable Git copy with a tracked inbox, stage another file, capture two thoughts and verify two inbox-only commits, newest first under one date, with the other file still staged.
- For a prompt with local counts, run `~/.venv/default/bin/python ~/src/quire/prompt/refresh.py ~/garden` with the chosen directory. Confirm the label and count in a disposable shell with `--prompt`. Repeated registration should show each badge once.
- Check final status and report the path, command, setup commit and any missing dependencies or unverified behavior.
