# Journal badges in Bash

`[gdn 1 inbox:1]` before your Bash prompt means the garden journal has one open project task and one inbox item awaiting triage. The short label `gdn` leaves the command `garden todo` unchanged.

## Show your first badge

Start with an [existing journal](../README.md) at `~/garden`, interactive Bash 5.1 or later and Python 3.14 in `~/.venv/default`. Quire keeps the counts in a [cache outside the journal](#where-the-cache-is), so a badge adds nothing for Git to ignore.

The installer creates `~/garden/quire.toml` with local counts only. Skip this step if the file exists. The installer refuses to replace it.

```bash
~/src/quire/prompt/install ~/garden gdn
```

Review any existing [tracker settings](#settings) before refreshing. A refresh can contact Todoist or GitHub and run [approved periodic checks](#periodic-checks). Run one refresh to write the counts, then display them in this shell.

```bash
~/.venv/default/bin/python ~/src/quire/prompt/refresh.py ~/garden
source ~/src/quire/shell.sh
quire_prompt_enable ~/garden
```

A clean, freshly committed journal with no tasks shows `[gdn 0]`. Quire counts lines starting with `- [ ] ` in `projects/*/TODO.md` and `- ` in `inbox.md`. The prompt, `todo` and `pick` skip project directories whose names start with a dot. A `?` in place of a count means a file could not be read as a regular file of at most 1 MiB. The prompt reads only cached counts, so no badge appears before the first refresh. A trailing `~` appears after 90 seconds.

Repeat the refresh command after edits, or use `quire_prompt_enable ~/garden --watch` for automatic updates on Linux or macOS. To keep the badge in new terminals, put the `source` and `quire_prompt_enable` lines after your usual prompt setup in `~/.bashrc`.

`quire_prompt_enable` leaves your journal command and agent choice alone. To register both the command and badge in one step, use `quire_add ~/garden --agent claude --prompt` for Claude Code or `quire_add ~/garden --prompt` for Codex. Replace `--prompt` with `--watch` for automatic updates.

## Choose the prompt order

For several journals with optional trackers, the prompt might show `[ctx 23 a4] [inf 6 t2] [gdn 3 i3]`. To display badges in this order, use this loop after your normal prompt setup. Include only trusted journal paths and review their tracker settings before enabling refreshes.

```bash
source ~/src/quire/shell.sh
for journal in ~/context ~/infra ~/garden; do
    [[ -r "$journal/quire.toml" ]] || continue
    quire_prompt_enable "$journal" --watch
done
```

Omit `--watch` for a cache-only display. To register journal commands too, use the [registration loop](../README.md#choose-which-badges-to-show) with the appropriate agent for each journal.

One hook renders the badges in loop order. Repeating a directory registers it once. Existing `PROMPT_COMMAND` entries stay in place. By default badges appear before your existing prompt. To position them yourself, use `PS1+='${QUIRE_PROMPT}'` while building `PS1` before the loop. Single quotes defer expansion until each prompt.

### Prompts rebuilt on every draw

Some prompt tools assign `PS1` from a `PROMPT_COMMAND` hook each time. Quire's hook is added after the hooks that exist when you register, so it runs after them and puts `${QUIRE_PROMPT}` back at the front whenever `PS1` lacks it. A `PS1` that already contains `${QUIRE_PROMPT}` or `$QUIRE_PROMPT` is left as it is.

A hook added to `PROMPT_COMMAND` after registration runs after Quire's and can replace `PS1` again. Register journals after that tool's setup. If that is not possible, write `${QUIRE_PROMPT}` into the template that hook assigns, in single quotes or escaped as `\${QUIRE_PROMPT}` inside double quotes. The variable is set by then because Quire's hook has already run.

### Colour the badges

Badges are plain text unless you set `QUIRE_PROMPT_COLOR` in the shell. Set it before or after registering; each prompt reads it again.

```bash
QUIRE_PROMPT_COLOR=1
```

Each badge then takes one of three colours, from what it shows.

| Badge | Colour with `1` | Example |
| --- | --- | --- |
| Nothing to act on | faint | `[gdn 3]` |
| Something to act on: inbox items, a tracker or periodic check count or a Git mark | yellow | `[gdn 3 ! inbox:2]` |
| Something wrong: a `~` or a `?` anywhere in the badge, for counts you cannot rely on, or [`unchecked`](#unchecked-commits) | red | `[gdn 3 ~]`, `[gdn 3 t2~]`, `[gdn ?]`, `[gdn 3 unchecked]` |

A badge with both kinds of mark is red. To choose your own colours, give three [SGR codes](https://en.wikipedia.org/wiki/ANSI_escape_code#Select_Graphic_Rendition_parameters) separated by colons, in the same order. Each starts with a digit and holds only digits and semicolons, at most 16 characters. If any of the three does not fit, all badges stay plain.

```bash
QUIRE_PROMPT_COLOR='90:1;33:1;31'    # grey, bold yellow, bold red
```

Any other value, including `0` and an empty one, leaves the badges plain. Every badge ends by resetting colour and weight, so text that follows `${QUIRE_PROMPT}` in `PS1` needs its own colour codes. The codes are wrapped in two marker bytes so that Readline does not count them towards the width of the line. A shell started without line editing (`bash --noediting`) prints those bytes as they are.

### Show checks separately

By default [periodic checks](#periodic-checks) appear inside the journal badge. Set `QUIRE_PROMPT_CHECKS=separate` in Bash to move them into `QUIRE_CHECKS_PROMPT`. Put that variable in your prompt wherever you want the checks to appear. The usual journal badges remain in `QUIRE_PROMPT`. Both are filled by the same hook.

For example, with a journal called `work`, you could see two missing meeting notes and one outstanding invitation.

```text
~/src/garden [work 4]                                      notes:2 inv:1
(ins) $
```

When both checks return zero, the first line ends after the badge. No spaces are reserved for checks. An `attention` badge with only a check to report disappears from the left. The check still appears on the right. A `local` badge and its checks appear only in the journal and its subdirectories. An `off` badge shows neither.

In the journal's `quire.toml`, give each check an optional short `label` and a `level`.

```toml
[work]
visibility = "always"

[work.checks.missing-meeting-notes]
command = ["./checks/missing-notes"]
interval = "1d"
label = "notes"
level = "info"

[work.checks.outstanding-invitations]
command = ["./checks/missing-invites"]
interval = "2h"
label = "inv"
level = "critical"
```

The default label is the check name. Labels follow the same rules as names and must be unique within a badge, including defaults. Use the full name for commands such as `work checks --refresh missing-meeting-notes`. Changing the label or level keeps approval, results and deadlines. Inline prompts continue to use full names.

Choose colours in the shell. `QUIRE_CHECKS_COLOR=1` gives `info` cyan, `warning` yellow and `critical` bold red. The default level is `warning`. To pick your own [SGR codes](#colour-the-badges), set them in that order, for example `QUIRE_CHECKS_COLOR='36:33:1;31'`. With the variable unset the checks are plain. `QUIRE_PROMPT_COLOR` continues to control the badges independently.

| Separate indicator | Meaning | Colour when enabled |
| --- | --- | --- |
| `notes:2` | Two items at the latest successful check | Configured level |
| `notes:2~` | Last known count, now overdue or the prompt cache has expired | At least warning |
| `notes:2!` | Latest run failed after a good count of two | Critical |
| `notes:!` | Run failed without a previous result | Critical |
| `notes:?` | No trusted result yet | Warning |

A fresh zero is hidden. A previous zero can appear as `notes:0!` or `notes:0~`. The journal's own `~` still warns when the entire cache expires. Run `work checks` to see details.

Checks follow journal registration order and then configuration order. When two visible checks share a label, both get their badge label, for example `work.inv:1 garden.inv:3`. Choose distinct badge labels across journals to keep them distinguishable.

### Align checks on the first line

Here is a complete two-line example for a journal with a [populated cache](#show-your-first-badge). It uses a shell-quoted ASCII directory prefix. In an existing prompt, keep your usual first-line builder and pass its visible width to the alignment helper.

```bash
source ~/src/quire/shell.sh
QUIRE_PROMPT_CHECKS=separate
QUIRE_CHECKS_COLOR=1

my_prompt_left() {
    LC_ALL=C builtin printf -v my_left '%q ' "$PWD"
}
my_prompt_checks() {
    quire_checks_right "${#my_left}"
}

PS1='${my_left}${QUIRE_PROMPT}${QUIRE_CHECKS_PROMPT}\n(ins) \$ '
PROMPT_COMMAND+=(my_prompt_left)
quire_add ~/work --prompt
PROMPT_COMMAND+=(my_prompt_checks)
```

Register all journals between the two hooks. Use `--watch` to run approved checks automatically. Keep the variable references literal in `PS1` so Bash expands them after the hooks. To place checks directly after the badges without alignment, omit the last hook.

`quire_checks_right` takes the number of visible columns **before** `QUIRE_PROMPT`, including any spaces. It counts the badges and indicators itself. Pass the width of the plain prefix without ANSI sequences. For wide or combining characters use the cell width supplied by your prompt builder. Bash string length is reliable here only for text that occupies one column per character. Quire never evaluates your prompt to measure it.

The helper pads with spaces, leaving a gap of at least two columns and the final terminal column unused. When space runs short it keeps whole indicators in order, preferring higher levels, and shows the number omitted as `+3` in the most urgent omitted colour. It hides the group if even that will not fit or the width is unavailable. It never shortens the directory or adds a line.

The helper reads `COLUMNS` on each fresh prompt. Resizing during an edit leaves redraw to Readline and the terminal. Previously drawn lines can reflow, especially during a wrapped edit. The next prompt uses the new width. The helper installs no signal handler and emits no cursor movement.

## List running watchers

After sourcing `shell.sh`, run `quire_watchers` from any directory. You can do this in a fresh shell without registering any journals.

```text
$ quire_watchers
    PID       ELAPSED   CPU%  RSS MiB  JOURNAL
  21560      01:12:04    0.0     26.3  /home/lee/garden
  21572         08:20    0.0     25.8  /home/lee/notes
```

Each row is one running worker in your [current cache home](#where-the-cache-is), even when several terminals share it. The journal path has symlinks resolved. A worker waiting for its last five idle minutes to pass still appears. A one-time refresh never does. Listing starts no watchers, changes no files and contacts no trackers.

`ELAPSED`, `CPU%` and `RSS MiB` come from `ps` for the worker process alone. RSS includes shared resident memory. Short-lived Git and Bash processes are separate, so 0.0% can be normal between refreshes. A dash means the statistic was unavailable. If a worker has just started or its cache was removed, allow one refresh cycle for it to appear.

Without the shell functions, run `~/.venv/default/bin/python ~/src/quire/prompt/refresh.py --watchers`.

## Refresh and stop

- `--watch` starts a worker with `~/.venv/default/bin/python` and needs no other command. The worker checks that it can write to its cache directory. If it cannot, it says so in your terminal and `--watch` returns 1. It also names a `quire.toml` that does not load, then starts anyway and waits for you to repair the file. It reports [invalid sections](#invalid-sections) and entries whose paths the cache cannot encode before it starts, then refreshes the rest. Your shell waits for these checks, which costs one Python start for each watched journal in each new terminal, about 40 ms each on the laptop where this was measured. The worker then moves to a session of its own with no terminal and carries on in the background. All terminals watching the same journal share one worker.
- Each cycle the worker checks that the shells registered with it are still running. It knows a shell by its process ID and start time, which it reads from `/proc` on Linux and from the kernel through `libproc` on macOS, so a later process that reuses the ID does not count. On other systems the worker cannot see its shells and exits after five minutes. A quiet terminal still counts, even during a long command. Five minutes after the worker notices the last watching shell has closed, it exits. Registering with `--watch` again during that time keeps it alive. Cache-only prompts never keep a worker running.
- The watcher reads `quire.toml` each cycle. Changes, including new tracker settings, take effect automatically. Only watch journals whose edits you trust. A file that is not valid TOML, which a half-typed line usually is not, pauses polling and leaves the last cache to go stale. Correct the file to resume. A file that parses but has [an invalid section](#invalid-sections) loses that section's badge only. Removing the file stops the watcher.
- Changes to the installed `prompt/refresh.py` take effect on the next cycle. The worker restarts in place and polls its trackers afresh. It retries unreadable files, syntax errors and incomplete copies on later cycles. A copy counts as complete when it ends with the comment line that closes `refresh.py`, so a worker ignores an older version of the file that lacks that line and notes it once in its [log](#where-the-cache-is). Stop the worker and register again to run such a version. If an incompatible update crashes at runtime, fix it and run `--watch` registration again. Updates to Bash functions still need a new shell or a fresh `source ~/src/quire/shell.sh`.
- The watcher keeps running after a failed cycle and records the failure in its log. If the cache directory is removed, for example when `~/.cache` is emptied, the watcher recreates it on its next cycle. If a new watcher has already started there, the old one exits.
- The worker refuses to run when its cache directory, or `quire` above it, is a symlink, is not a directory you own or can be written to by anyone else. It also refuses a cache home you do not own, such as `/tmp`, and one that is a symlink to a directory that does not exist.
- To stop early, remove the journal from the loop and run `touch "$(quire_prompt_cache ~/garden)/stop"`. The watcher exits after the current refresh and sleep. Other journals continue refreshing.
- For a one-time refresh, run `~/.venv/default/bin/python ~/src/quire/prompt/refresh.py ~/garden`. It exits with 0 after writing every badge and 3 when a configured badge is missing: it wrote the others and named, on standard error, each [invalid section](#invalid-sections) and each entry whose path the cache file cannot encode. The two causes share the status and differ in the message, `invalid sections of` for the first and `no badge is written, because the path` for the second. It exits with 2 when it wrote nothing because `quire.toml` does not load or the cache is unusable. Status 1 is an unexpected failure, which prints a Python traceback.

When upgrading from a version without automatic reload, stop the old worker once, wait for it to exit, then reload `shell.sh` and register each journal again with `--watch`.

### Where the cache is

Each journal's counts, watcher log and stop file are in a directory of their own under `~/.cache/quire/`, or under `$XDG_CACHE_HOME/quire/` when that variable holds an absolute path. The directory is named by the SHA-256 of the journal's path with symlinks resolved, so the journal itself holds none of it and a `counts` file committed to a cloned journal is never shown. On macOS each name in that path is taken as it is stored on disk, whatever case you type. After `source ~/src/quire/shell.sh`, print the directory with:

```bash
quire_prompt_cache ~/garden
```

`--diagnose` prints it too. A script without the shell functions can build the name itself.

```bash
printf %s "$(cd ~/garden && pwd -P)" | sha256sum            # Linux
printf %s "$(cd ~/garden && /bin/pwd -P)" | shasum -a 256   # macOS
```

The file `journal` in the directory holds that path, byte for byte with no newline added, so `cat` shows which journal a directory belongs to.

- `~/notes` and the directory it links to share one cache and one watcher.
- A journal that you move or rename starts with an empty cache and shows no badge until its next refresh. The old directory stays behind until you [find and delete it](#find-the-caches-of-journals-that-are-gone). Any directory under `~/.cache/quire/` can be deleted, because a refresh writes it again.
- A shell works out the directory when it registers a journal, which runs `sha256sum` once, or `shasum` where that is missing or fails. On the laptop where this was measured, registering one journal without `--watch` took about 2.5 ms before the cache moved, about 8 ms with `sha256sum` and 15 to 22 ms with `shasum` alone. On macOS registration also runs `/bin/pwd` once, to read the name on disk. In a later measurement on the same laptop that took one registration with `sha256sum` from about 7 ms to about 10 ms. Treat these as rough figures for one machine.
- On macOS, where a disk ignores case by default, `~/Garden` and `~/garden` are one journal with one cache and one watcher, because both the shell and the worker take the name stored on disk. Changing the case of the journal's directory itself renames it, so it starts an empty cache like any renamed journal.
- On Linux, use the same spelling for every part of the path in shell registration and one-time refreshes. A symlink with a fixed target works too. With case folding enabled (`chattr +F`), `~/Garden` and `~/garden` can reach the same journal but start separate watchers that both poll your trackers. If `[[ ~/Garden -ef ~/garden ]]` confirms they are the same directory, compare `quire_prompt_cache ~/Garden` and `quire_prompt_cache ~/garden`. If the caches differ, pick one spelling, [stop the watcher](#refresh-and-stop) for the other and register the chosen spelling in each shell.
- Change `XDG_CACHE_HOME` before registering, and use the same value in every shell and for one-time refreshes. Shells with different values each start a watcher of their own. With neither `XDG_CACHE_HOME` nor `HOME` set to an absolute path, registration and the worker stop with a message.
- A shell running as another user, such as `sudo -s` with your `HOME`, shows no badges. The prompt only reads a cache that its own user owns, and a worker started there refuses to create one in your home.

### Find the caches of journals that are gone

Quire never deletes a cache directory. One stays behind for each journal that is moved, renamed or deleted, a few small files each. This lists them, for every journal at once, so it takes no directory:

```bash
~/.venv/default/bin/python ~/src/quire/prompt/refresh.py --stale-caches
```

```text
stale: /home/you/.cache/quire/5f0c...
    journal /home/you/old-garden is gone
unknown: /home/you/.cache/quire/91ab...
    no journal path is recorded in it
4 entries in /home/you/.cache/quire: 2 in use, 1 stale, 1 that cannot be judged.
```

The names are shortened here. The command prints all 64 characters.

- `stale` means the recorded journal path no longer holds a journal: the directory is gone, it holds no `quire.toml`, or the path now leads to another directory, which has a cache of its own. A journal whose path is under `/Volumes`, `/media`, `/mnt` or `/run/media` is listed as `stale` only when a volume is mounted somewhere above where the journal was. Otherwise the disk may only be detached, and the entry is `unknown`. A disk mounted anywhere else and then detached still makes its journals look gone, so check the path before deleting.
- `unknown` means Quire cannot tell. The directory has no `journal` file, which is the case for one written before this command existed and for one that only holds an [Asana file](#optional-trackers). A refresh or `--watch` of its journal writes the file. Other reasons are a journal that may be on a detached disk, an entry that is a symlink, which is not followed, one that is not a directory, one with a name Quire did not give it, one that others can write to, and a journal path that cannot be reached. Open the directory and look at its `counts` and `log` to decide.
- A directory in use is counted and not listed.

The command reads only. It creates, changes and deletes nothing. A path that holds anything but printable ASCII is printed in Python's escaped form, in quotes. To remove a stale directory, delete the path it printed, for example `rm -r ~/.cache/quire/5f0c...` with the full name. Nothing else refers to it, and a refresh of a journal that is still there makes its directory again.

The command exits with 0 when it has listed the directory, whatever it found, and when there is no cache yet. It exits with 2 when the cache home cannot be used, for the reasons the worker gives, or when it is given a directory or another mode.

### Upgrading from a cache inside the journal

Earlier versions kept the cache in each journal as `.cache/quire/` and read the Asana count from `.cache/asana` there. After updating the checkout:

1. Open a new terminal, or in each open one run `source ~/src/quire/shell.sh` and register your journals again, as your `~/.bashrc` does. Until then an open terminal keeps reading the old cache, and its badges gain a `~` after about 90 seconds because nothing refreshes that cache any more. A terminal that has sourced the new file shows no badge for a journal until it registers it again.
2. A watcher from the earlier version restarts into the new code within a cycle and exits. Registering with `--watch` starts a new one. A count kept for a tracker that cannot be reached starts again at `t?`.
3. If you use `asana = true`, point the program that writes the count at the [new file](#optional-trackers). The old one is no longer read, so the badge shows `a?` until then.
4. To stop a watcher, use the stop file in the new directory. One touched in the journal does nothing.
5. Delete `.cache/quire` and `.cache/asana` from each journal when you like. Quire leaves them alone, and `--diagnose` mentions them while they are there. New journals no longer start with a `.cache/` rule in `.gitignore`. In an existing journal the rule hides those leftovers from Git until you delete them. After that it is harmless, and you can keep it or remove it.

A later version began naming the cache on macOS by the path as stored on disk. A journal registered there under another case, `~/garden` for a directory named `Garden`, moved to a new cache directory once. Its watcher exits within a cycle and registering with `--watch` starts one in the new directory. The old directory has no `journal` file, so `--stale-caches` lists it as `unknown`.

## Diagnose a missing or stale badge

If `--watch` returned quietly and the badge stays missing or stale, run this in Bash.

```bash
source ~/src/quire/shell.sh
quire_prompt_enable ~/garden --diagnose
```

The check runs the worker's interpreter in the foreground, validates `quire.toml` and checks the cache locks. It prints errors in this terminal without starting a watcher, polling trackers or changing your prompt.

- If it reports `cannot load`, correct the indicated configuration error. An existing watcher resumes polling after the fix. The check exits with 2.
- If it lists [invalid sections](#invalid-sections), correct each one. The other badges keep refreshing meanwhile. The check goes on to the cache and the locks, then exits with 3. This list appears even while a watcher is running.
- If it says that no badge is written for a label because its path cannot be encoded, a directory in that path has a name that is not valid text in your locale. Rename the directory. The other badges are unaffected. The check prints this on standard error, as it does the invalid sections, and it appears even while a watcher is running. A one-time refresh and `--watch` registration give the same warning. The watcher logs the labels without the paths when the list changes. Each report names the first 20 such entries, shows up to 40 characters of each label and counts the rest. The terminal shows the last 200 characters of a longer path. The check goes on to the cache and the locks, then exits with 3. When no watcher is running and no section is invalid, its last line still begins `Configuration valid`, because the file is.
- It prints the journal's [cache directory](#where-the-cache-is), also while a watcher is running, and the file each `asana = true` badge reads.
- If it reports `cannot use the cache`, replace the symlink or file at the named path with a directory you own, or remove it and let the worker create one. A cache home that is a symlink to a missing directory is refused too: create the directory it points to or remove the link. For a directory that others can write to, run `chmod go-w` on it. That happens to `quire` when another program makes the directories first under a umask that leaves group write on. If it asks for `HOME` or `XDG_CACHE_HOME`, set one to an absolute path.
- If it says that `.cache/quire` or `.cache/asana` is left from an earlier version, see [the upgrade steps](#upgrading-from-a-cache-inside-the-journal).
- Read `log` in the cache directory for failures the watcher met while detached. Each line gives the time, the worker PID and the stage. A failure adds the exception type and, for file errors, the path. A badge left out adds its label. A line starting `config: left out` names the invalid sections without the reasons, which `--diagnose` gives.
- `Prompt refresh is already running` means another process holds a refresh lock. A watcher or a one-time refresh may be using it.
- If no refresh is running, start one with `quire_prompt_enable ~/garden --watch`.
- If it adds that this system does not show when a process started, a watcher there stops after five minutes. Use one-time refreshes instead.

## Settings

Each section of [`quire.toml`](quire.toml.example) defines one badge and requires a `visibility` mode. Labels start with a lowercase letter and can contain lowercase letters and digits. The default `path = "."` reads the journal containing the file. For multiple badges, use a different `path` in each section. Relative paths use the configuration directory. You can also use `~/` or an absolute path. A path cannot hold a tab, newline, carriage return or NUL. Keep credentials out of this file.

| Mode | When it appears |
| --- | --- |
| `always` | Every prompt, including zero open actions |
| `local` | In this quire or its descendants, under a [name Quire knows](#journals-behind-symlinks) |
| `attention` | Inbox items, a positive tracker or periodic check count, Git marks, unchecked commits, missing data or stale counts |
| `off` | Hidden and skipped by the worker |

### Invalid sections

A section with a label, `visibility`, `path` or tracker or periodic check setting that Quire does not accept, with no `visibility`, or with a setting it does not know, is invalid. Its badge disappears at the next refresh and nothing is read or polled for it, including its tracker. The other sections keep refreshing. `--diagnose`, a one-time refresh and `--watch` registration each list the invalid sections with the reason, and the watcher notes their labels in its log when the list changes. A list names the first 20 and counts the rest, and shows the first 40 characters of a longer label. A false or empty value for `issues` means no tracker, as `asana = false` does. A section restored exactly as it was reuses its last tracker count until the next poll is due.

The whole file fails, and every badge goes stale until it is repaired, when it is not valid TOML or holds a plain setting or an array that is in no section, such as `visibility = "always"` above the first header. A dotted key or inline table there, such as `gdn.visibility = "always"`, is TOML's other spelling of a section and counts as one. TOML does not allow two sections with the same label, so that fails the whole file as well.

### Journals behind symlinks

Bash keeps the path you typed in `$PWD`, and the prompt compares that text without resolving it. A `local` badge appears when `$PWD` is at or under one of three spellings of the configured directory.

- The path the refresh used. This is the directory given to `refresh.py` or `--watch`, joined with the section's `path`. A relative directory such as `.` is taken from the shell's `$PWD`, symlinks included.
- That path with every symlink resolved. On macOS each name is also the one stored on disk, so a badge refreshed as `~/GARDEN` shows in a shell that registered `~/garden` and is working there.
- The name this shell passed to `quire_prompt_enable` or `quire_add`, followed by the same subdirectory.

With `~/notes` a symlink to `~/Sync/notes`, a shell that registered either name shows the badge in both when the refresh went through `~/notes`. When the refresh went through `~/Sync/notes`, the badge shows there in every shell, and under `~/notes` only in shells that registered `~/notes`.

A second symlink that neither the refresh nor this shell's registration named shows no badge. Nor does a path that resolves some of its symlinks and keeps others. Use one name throughout if you are unsure. A shell remembers the first name it registered for a journal and resolves it at that moment. After pointing a symlink at another directory, run `quire_prompt_enable` again in open shells.

### Git marks

In `[ctx 38 a1 2d! inbox:1]`, `2d` means the last commit was two whole days ago. The age appears after 24 hours. A `!` marks staged, unstaged or untracked changes. A new commit, including `dump`, resets the age on the next refresh. The `!` stays if other changes remain.

These marks appear only when the configured path is a Git worktree root with a commit. Set `git = false` in a badge's section to disable both marks and skip Git checks for that journal. A commit dated before 1970 or more than a day ahead of the clock shows no marks. The rest of the badge still appears.

After upgrading, run `source ~/src/quire/shell.sh` in open terminals. Older shells skip rows with Git fields until you reload them, and show a journal configured through a symlink without its Git marks. Sourcing alone keeps the journals a shell already registered and does not resolve their names, so a `local` badge matches the [registered name](#journals-behind-symlinks) only after `quire_prompt_enable` or `quire_add` runs again in that shell. New shells can display earlier caches while waiting for a refresh.

### Unchecked commits

`[gdn 3 unchecked]` means a plain `git commit` in that journal would run no secret checks and print nothing about it. The mark appears in a journal where [`protect`](../README.md#keep-credentials-out-of-notes) has been run and Git no longer reaches the hooks it installed. It also appears where `protect` has not been run and Git's hooks path names a directory that does not exist, whether the journal's own configuration sets that path or yours does: a journal protected by an earlier version of Quire after the checkout moved, or any journal while a `core.hooksPath` in `~/.gitconfig` points at a missing directory. The usual causes are a moved or renamed journal, installed hooks that were deleted, edited or made non-executable, and a hooks path set for one working tree or in a file the journal's Git configuration includes. Run `garden protect` in the journal. It repairs the setting or names the one to remove, and the mark goes with the next refresh.

The worker asks the same question as the `garden` commands, which print the reason, so the badge and the warning agree. That includes a copied journal still running the hooks of the directory it was copied from, which is marked although its commits are checked while the original exists. A journal where `protect` has never been run and no hooks path is set, or where the path names a directory that exists, shows no mark. Nor does one whose commits are blocked because the Quire checkout moved, since `git commit` reports that itself. The mark needs the configured path to be the journal's root and is switched off with the other Git reads by `git = false`. Each refresh starts one Bash process and runs Git three times for it.

A badge without the mark is not proof that commits are checked. The worker needs `bash` on its `PATH` and the Quire checkout's `bin/journal-protection.sh`, and gives the check five seconds. It skips the check for a cycle in which one of the journal's other Git reads timed out. When the check cannot run, or ends with a status it does not know, the badge stays unmarked and the worker writes the reason to its [log](#where-the-cache-is) once. It notes there when the check has worked for ten refreshes in a row, about five minutes, and reports a later failure again. A reason in the log with no `running again` line after it means the check may still be failing, since a failure that returns sooner than that adds no new line. A watcher stopped with `kill -9` while a check hangs leaves that check's Bash and Git running; a plain `kill` ends them. A one-time refresh prints the reason instead. Settings given to a single command, such as `git -c core.hooksPath=…` or `--no-verify`, are never seen.

With [colour](#colour-the-badges) the badge is red, and an `attention` badge appears for this mark alone. The mark sits after the Git marks, as in `[gdn 3 2d! unchecked inbox:1]`. Shells that sourced `shell.sh` before this mark existed show the badge without it until you source the file again.

### Periodic checks

A journal can report conditions that clear on their own. For example, a script can compare this week's 1:1 meetings with the notes in Notion. When you write the missing notes, the next check clears the count. Quire never creates a TODO for it.

For a journal registered as `work`, add checks under the existing badge label in `~/work/quire.toml`. Here the label also happens to be `work`.

```toml
[work]
visibility = "attention"

[work.checks.notes]
command = ["./checks/missing-notes"]
interval = "1d"

[work.checks.invites]
command = ["./checks/missing-invites", "next week"]
interval = "1w"
```

The journal supplies the scripts. They decide what to look for, which services to contact and how to authenticate. To try the first check offline, create an executable file at `~/work/checks/missing-notes` with this content and leave out the invites section.

```sh
#!/bin/sh
printf '%s\n' '{"count":2,"items":["Tuesday 1:1","Thursday 1:1"]}'
```

Run `chmod +x ~/work/checks/missing-notes`. Read the script and its arguments before approving it. Approval allows it to run automatically with your account's permissions. Only approve scripts whose interpreter, dependencies, environment and working directory you trust.

```bash
source ~/src/quire/shell.sh
quire_add ~/work --watch
work checks
work checks --trust notes
work checks --refresh notes
work checks
```

After a refresh the prompt shows `[work 0 notes:2]` for a clean journal with no tasks or other marks. Only `work checks` shows the two items. To test clearing the badge, change the script to print `{"count":0}`, review and approve it again, then run `work checks --refresh notes`.

- `work checks` lists the active checks, intervals and cached results without running them. Use `LABEL.NAME` when the same name occurs under two labels.
- `--trust NAME` approves the current script, argument list, interval and directory for this badge in this cache. The next refresh can run it. Changes to the script, command, directory or interval require approval. The worker checks local script contents before publishing counts and before each run. Listing also checks for edits. A changed script cannot run under the old approval.
- `--refresh NAME` runs a trusted check immediately, updates an existing badge and restarts its interval. It leaves other checks and trackers alone. It exits with 1 if the check fails or lacks approval. If another check holds the lock, try again when it finishes.
- `--revoke NAME` removes the local approval and cached details. To forget a disabled or removed check, use its full name, for example `work checks --revoke work.notes`. Restoring an identical configuration can reuse its approval until you revoke it. Deleting the journal's cache also clears all approvals.
- The watcher runs due checks while it is running. A one-time prompt refresh also runs due checks. With no watcher or refresh, nothing runs. After sleep or a restart, the next refresh catches up once. An interval is elapsed time since the last attempt, including a failure. `1d` means 24 hours. Use a positive whole number of up to six digits followed by `m`, `h`, `d` or `w`.
- A fresh zero is hidden. `notes:?` means a result is unavailable, including before approval. `notes:2~` means two at the last success and a failed or overdue check. Both marks trigger `attention`. Read `work checks` for the last attempt time and errors. In an existing shell, source `shell.sh` again to display the new field.

Use up to 16 checks per badge alongside any optional tracker. Each name starts with a lowercase ASCII letter and contains up to 32 lowercase ASCII letters, digits, hyphens or underscores. The name `inbox` is reserved. Each check requires `command` and `interval`. The optional [label and level](#show-checks-separately) control presentation.

The command is an array of strings starting with an executable script path beginning with `./` or `/`. Use a shebang and keep the file within 1 MiB. Quire runs a private temporary copy of the verified bytes, with the badge's configured directory as the working directory. Use that directory for relative paths. Arguments are literal. The script gets no terminal input and has 20 seconds to finish. Standard error is discarded.

Exit successfully and print one UTF-8 JSON object of at most 32 KiB. Supply an integer `count` from 0 through 999999999 and optionally an `items` array of printable, single-line strings. Use a nonzero exit for a failed query so the last good count and items survive. Keep credentials out of arguments and output. The private cache stores the count and items in plain text outside the journal. Only validated names, labels, levels and result tokens go into the prompt cache row.

### Optional trackers

Choose at most one optional tracker per quire. All active entries refresh regardless of the current directory. Fresh zero tracker counts are hidden.

- `asana = true` shows `a4` for four overdue tasks. Quire reads the file `asana` in the [cache directory](#where-the-cache-is) of the configured journal path, `"$(quire_prompt_cache ~/garden)/asana"`, and never a file inside the journal. `--diagnose` prints the full name. Supply a separate program to keep this file current, creating the directory with `(umask 077; mkdir -p "$(quire_prompt_cache ~/garden)")` if it is missing, with two lines, `overdue=4` and `checked=` followed by the time of the check. Write the time as Unix seconds (`checked=1793511000`, from `date +%s`) or as an ISO 8601 timestamp with a UTC offset, for example `checked=2026-11-01T01:30:00-04:00` from `date -Iseconds`, or `checked=2026-11-01T05:30:00Z`. Other ISO 8601 spellings that Python's `datetime.fromisoformat` reads are accepted when they carry an offset. The older form `checked=YYYY-MM-DD HH:MM` in local time still works, but it is ambiguous in the hour that repeats when clocks go back, and a fresh file then shows `~` for that hour.
- `todoist = "Overdue infrastructure"` shows `t2` for two distinct tasks matching that saved Todoist filter. Use an existing filter restricted to the project and overdue tasks. Requires an authenticated `td`.
- `issues = "owner/repo"` shows `i3` for three open issues assigned to you in that repository. Requires an authenticated `gh`.

The watcher checks local files about every 30 seconds and polls remote trackers every ten minutes. The prompt reads only the atomically replaced `counts` in the cache directory using Bash builtins. It never starts a CLI or waits for a refresh.

To keep each prompt quick, the reader stops after 64 lines of each `counts` file and at any line of 8192 characters or more. That covers 64 badges per `quire.toml` and any path Linux or macOS accepts. A journal behind a symlink has two paths on its line. If both would not fit, the worker leaves the resolved one out and the badge matches the configured path only. Later sections show no badge, so split a larger configuration across journals. A last line without a newline is ignored.

`inbox:2` means two items await triage. `t?` means no usable Todoist count yet. `t2~` means the last successful count was two and the latest check failed. The worker keeps the last successful count in the cache directory, so a restarted worker that cannot reach the tracker shows `t2~` instead of `t?`. It drops a stored count that is more than a day old or that belongs to a different filter, repository or journal path. Asana data older than 20 minutes also gets a tilde. A separate `~` marks a quire whose prompt cache is over 90 seconds old.

Run `~/.venv/default/bin/python -B prompt/test_prompt.py` from `~/src/quire` for offline checks.
