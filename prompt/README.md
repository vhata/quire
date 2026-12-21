# One prompt for several quires

`[ctx 23 a4] [inf 6 t2] [gdn 3 i3]` is an example. Each number after a quire label counts open Markdown actions. The letters show separate tracker counts. Labels leave commands like `infra todo` alone.

## Configure a journal

Give each journal a short label in `quire.toml` at its root. To start with local counts only, run the following from `~/src/quire` for an existing journal.

```bash
./prompt/install ~/garden gdn
```

The installer creates only [the configuration](quire.toml.example) and refuses to replace an existing file. Ignore `.cache/` in the journal's Git settings. All prompt code stays in Quire.

## Choose the prompt order

In interactive Bash 5.1 or later, put this loop after your normal prompt setup. Include only trusted journal paths and review their tracker settings before enabling refreshes.

```bash
source ~/src/quire/shell.sh
for journal in ~/context ~/infra ~/garden; do
    [[ -r "$journal/quire.toml" ]] || continue
    quire_prompt_enable "$journal" --watch
done
```

Use `quire_add "$journal" --watch` in place of `quire_prompt_enable` to register a journal command too. Omit `--watch` on `quire_prompt_enable` for a cache-only display.

One hook renders the badges in loop order. Repeating a directory registers it once. Existing `PROMPT_COMMAND` entries stay in place. By default badges appear before your existing prompt. To position them yourself, use `PS1+='${QUIRE_PROMPT}'` while building `PS1` before the loop. Single quotes defer expansion until each prompt.

## Refresh and stop

- `--watch` uses `setsid` and `~/.venv/default/bin/python` to start a detached worker. All terminals watching the same journal share one worker.
- On Linux, the worker checks registered shells through `/proc` each cycle. A quiet terminal still counts, even during a long command. Five minutes after the worker notices the last watching shell has closed, it exits. Registering with `--watch` again during that time keeps it alive. Cache-only prompts never keep a worker running.
- The watcher reads `quire.toml` each cycle. Changes, including new tracker settings, take effect automatically. Only watch journals whose edits you trust. An invalid file pauses polling and leaves the last cache to go stale. Correct the file to resume. Removing it stops the watcher.
- Changes to the installed `prompt/refresh.py` take effect on the next cycle. The worker restarts in place and polls its trackers afresh. It retries unreadable files and syntax errors on later cycles. If an incompatible update crashes at runtime, fix it and run `--watch` registration again. Updates to Bash functions still need a new shell or a fresh `source ~/src/quire/shell.sh`.
- To stop early, remove the journal from the loop and run `touch ~/garden/.cache/quire/stop`. The watcher exits after the current refresh and sleep. Other journals continue refreshing.
- For a one-time refresh or to diagnose configuration errors, run `~/.venv/default/bin/python ~/src/quire/prompt/refresh.py ~/garden`. It checks configuration even if a watcher already owns the cache.

When upgrading from a version without automatic reload, stop the old worker once, wait for it to exit, then reload `shell.sh` and register each journal again with `--watch`.

## Settings

Each section of `quire.toml` defines one badge. Labels start with a lowercase letter and can contain lowercase letters and digits. The default `path = "."` reads the journal containing the file. For multiple badges, use a different `path` in each section. Relative paths use the configuration directory. You can also use `~/` or an absolute path. Use the same logical path for registration and refresh if you enter the journal through a symlink. Keep credentials out of this file.

| Mode | When it appears |
| --- | --- |
| `always` | Every prompt, including zero open actions |
| `local` | In this quire or its descendants, matching Bash's logical path including any configured symlink |
| `attention` | Inbox items, a positive tracker count, missing data or stale counts |
| `off` | Hidden and skipped by the worker |

Choose at most one optional tracker per quire. All active entries refresh regardless of the current directory. Fresh zero tracker counts are hidden.

- `asana = true` shows `a4` for four overdue tasks from the work context's existing `.cache/asana`. Its own Asana refresher must keep that file current.
- `todoist = "Overdue infrastructure"` shows `t2` for two distinct tasks matching that saved Todoist filter. Use an existing filter restricted to the project and overdue tasks. Requires an authenticated `td`.
- `issues = "owner/repo"` shows `i3` for three open issues assigned to you in that repository. Requires an authenticated `gh`.

The watcher checks local files about every 30 seconds and polls remote trackers every ten minutes. The prompt reads only the atomically replaced `.cache/quire/counts` using Bash builtins. It never starts a CLI or waits for a refresh.

`inbox:2` means two items await triage. `t?` means no usable Todoist count yet. `t2~` means the last successful count was two and the latest check failed. Asana data older than 20 minutes also gets a tilde. A separate `~` marks a quire whose prompt cache is over 90 seconds old.

Run `~/.venv/default/bin/python -B prompt/test_prompt.py` from `~/src/quire` for offline checks.
