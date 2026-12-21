# One prompt for several quires

`[ctx 23] [inf 6] [gdn 3]` is an example. Each number after a quire label counts open Markdown actions.

## Configure a journal

Give each journal a short label in `quire.toml` at its root. To start with local counts only, run the following from `~/src/quire` for an existing journal.

```bash
./prompt/install ~/garden gdn
```

The installer creates only [the configuration](quire.toml.example) and refuses to replace an existing file. Ignore `.cache/` in the journal's Git settings. All prompt code stays in Quire.

## Choose the prompt order

In interactive Bash 5.1 or later, put this loop after your normal prompt setup. Include only trusted journal paths.

```bash
source ~/src/quire/shell.sh
for journal in ~/context ~/infra ~/garden; do
    [[ -r "$journal/quire.toml" ]] || continue
    quire_prompt_enable "$journal"
done
```

Use `quire_add "$journal" --prompt` in place of `quire_prompt_enable` to register a journal command too.

One hook renders the badges in loop order. Repeating a directory registers it once. Existing `PROMPT_COMMAND` entries stay in place. By default badges appear before your existing prompt. To position them yourself, use `PS1+='${QUIRE_PROMPT}'` while building `PS1` before the loop. Single quotes defer expansion until each prompt.

## Refresh counts

Run `~/.venv/default/bin/python ~/src/quire/prompt/refresh.py ~/garden` to update `.cache/quire/counts`.

## Settings

Each section of `quire.toml` defines one badge. Labels start with a lowercase letter and can contain lowercase letters and digits. The default `path = "."` reads the journal containing the file. For multiple badges, use a different `path` in each section. Relative paths use the configuration directory. You can also use `~/` or an absolute path. Use the same logical path for registration and refresh if you enter the journal through a symlink. Keep credentials out of this file.

| Mode | When it appears |
| --- | --- |
| `always` | Every prompt, including zero open actions |
| `local` | In this quire or its descendants, matching Bash's logical path including any configured symlink |
| `attention` | Inbox items, missing data or stale counts |
| `off` | Hidden and skipped by the worker |

`inbox:2` means two items await triage. A separate `~` marks a quire whose prompt cache is over 90 seconds old.

Run `~/.venv/default/bin/python -B prompt/test_prompt.py` from `~/src/quire` for offline checks.
