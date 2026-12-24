# Architecture

## Layout

One checkout serves several independent Git journals. A journal contains
Markdown, local agent instructions and an optional `quire.toml`.

| Component | Responsibility |
| --- | --- |
| [Creation skill](../new-quire/SKILL.md) | Creates journals from templates and points their agents to [JOURNAL.md](../JOURNAL.md). |
| [shell.sh](../shell.sh) | Registers a Bash command per journal and optionally enables its prompt badges. |
| [bin/quire](../bin/quire) | Selects the journal and dispatches commands to shared helpers or the chosen agent. |
| [prompt/refresh.py](../prompt/refresh.py) | Reads configuration, counts local actions and inbox items, polls optional trackers and writes the cache. |
| [prompt/prompt.sh](../prompt/prompt.sh) | Registers one Bash hook and renders cached badges in registration order. |

## Contracts

### Commands

`shell.sh` and `prompt/prompt.sh` each start with a version check written
for Bash 3.2. Below Bash 5.1 they print one message, return 1 and define
nothing. Without it an old shell fails `declare -gA`, carries on and files
every journal under the same array index.

`quire_add DIR --as NAME` stores the logical root and launcher under `NAME`
and defines the command before it enables the prompt. With `--prompt` or
`--watch`, a badge or watcher that cannot start leaves the command in place.
`quire_add` then warns on stderr and returns 3. Status 1 or 2 means nothing
was registered. The resulting command calls `bin/quire DIR ACTION …`. The dispatcher requires
`projects/` and `inbox.md` and changes directory before running a helper.
`morning` and `triage` pass the action name to the agent, which follows the
journal's instructions.

[todo](../bin/todo) shows project TODO files. [pick](../bin/pick) samples
lines starting with `- [ ] ` in `projects/*/TODO.md`. The prompt counts the
same checkbox format and counts `- ` lines in `inbox.md`. All three skip
project directories whose names start with a dot. Archived projects live
outside `projects/`.

`todo` and `pick` pass each project file to `sed` and `awk` as `./NAME/TODO.md`,
so a directory name is never read as an option or an awk assignment. Both
print the name without the prefix.

The worker counts bytes and splits lines on newline only, as `sed`, `awk`
and `grep` do, so a form feed or U+2028 inside a line does not add a count.
It opens `quire.toml`, each `TODO.md`, `inbox.md`, `.cache/asana` and its
own stored tracker counts without blocking and reads only regular files of
at most 1 MiB. Anything else, such
as a FIFO, a device or a larger file, gives `?` for both local counts, a
failed tracker read or a configuration error. A symlink to a regular file is
followed, wherever it points, because the commands follow it too and the
only result is a number in the local cache. The type and size checks apply
to the opened target.

### Journal secret checks

[dump](../bin/dump) and [protect](../bin/protect) clear inherited
repository paths and verify the journal root before making changes.
Captures go through [scan](../bin/scan) before the helper creates a
temporary file. The protect command configures the journal's
local Git hooks path to use the toolkit's [journal hooks](../journal-hooks).
It checks for existing hooks first. The pre-commit hook scans the proposed
index, including Git's temporary index for a path-limited commit. The
commit-msg hook reads the proposed message. These checks use the bundled
Gitleaks rules and block on a finding or scanner failure without forwarding
scanner or Git output. The toolkit's own [hook](../.githooks/pre-commit) runs
a separate development check.

Every check pipes its input to `gitleaks stdin`, which runs in the toolkit's
hooks directory. Gitleaks reads `.gitleaksignore` from its working directory,
so it must never run inside the journal. A journal's `.gitleaksignore`,
`.gitleaks.toml` and `gitleaks:allow` comments have no effect. The input
starts with a block of newlines longer than Gitleaks' first read of 100 kB.
Gitleaks discards the whole input when that read looks like an executable,
a document or an archive, and stops looking once it has seen a newline.

The staged check reads the index and never a rendered diff.
`git diff-index --cached` lists the entries the commit adds or changes
against `HEAD`, or against the empty tree for a first commit, and
`git cat-file` supplies each blob. Colour settings, `diff` and `binary`
attributes, filters, NUL bytes and replacement refs cannot change what is
scanned. Each listed file is scanned whole, after its path. A match that
predates the checks therefore blocks later edits and renames of that file,
including captures while it sits in `inbox.md`. Deletions pass unread. A
symlink is scanned as its target path and a submodule entry by name only.
A blob that cannot be read blocks the commit. Blank lines separate the
paths and files so that the end of one and the start of the next cannot
read as a single credential.

Standard input has no path, so the path allowlist in the bundled rules does
not apply. That list skips `node_modules/`, lock files, images, PDFs and
similar paths. Dropping it is deliberate. A journal holds private notes and
a credential can be pasted into any file, whatever its name. The bundled
rules still allow known placeholder values. The toolkit's own tracked files
produce no findings when scanned this way.

### Prompt cache

Every mode of the worker first checks the cache path. `.cache` and
`.cache/quire` must each be a real directory owned by the current user. The
worker creates them when missing and refuses a symlink, another file type or
another owner with a message on standard error, before it creates or opens
anything inside. The watcher repeats the check each cycle and exits if it
fails. Lock and log files are opened without following symlinks. The check
and the later writes are separate system calls, so a process that can
already write to the journal could still swap the directory between them.

The worker writes `.cache/quire/.gitignore` containing `*`. Git then leaves
Quire's cache out of the journal's status even when the journal's own
`.gitignore` does not mention `.cache/`, and the dirty flag is right from
the first refresh. Other files under `.cache/` are not hidden.

The worker reads `quire.toml` each cycle. It holds a per-journal lock and
atomically replaces `.cache/quire/counts`. A failed write removes its
temporary file. Each enabled entry produces one
tab-separated row with these fields in order.

1. Logical absolute path used to match Bash's `$PWD`
2. Visibility mode
3. Badge label
4. Open action count
5. Inbox count
6. Tracker badge or `-`
7. Expiry in Unix seconds
8. HEAD committer timestamp in Unix seconds, or `-` when unavailable or disabled
9. Dirty flag (`1` for staged, unstaged or untracked changes, otherwise `0`)
10. Resolved physical path of the first field, written only when it differs

The worker reads Git only for configured worktree roots with `git` enabled.
It writes `-` and `0` when it cannot read both the latest commit and status,
or when the commit time is negative, more than a day ahead of the worker's
clock or longer than 12 digits. Bash validates the pair and uses
`EPOCHSECONDS` to compute whole days since the commit. A row whose Git
fields are absent, as in seven-field caches, or fail validation renders
without Git marks. Any other invalid field skips the row.

The worker resolves the tenth field on every refresh. It leaves the field
out when the path holds a tab, newline or carriage return, cannot be
resolved or encoded for the cache file, or when the line would reach the
reader's length limit, and the row then matches by its
first field alone. The reader accepts a row with no tenth field and skips a
row whose tenth field is not an absolute path. It ignores any fields after
the tenth. Tab is whitespace to Bash's `read`, so neighbouring tabs count as
one separator and a field cannot be empty. A value written after an omitted
tenth field would be read as the tenth field, and the row would be skipped
unless that value were an absolute path. A change that adds an eleventh
field must therefore write the tenth in every row, with a placeholder such
as the first field's own path when the two are equal. A reader from before
the tenth field takes it as part of the dirty flag, so it shows the badge
without Git marks.

Bash has no builtin that resolves `$PWD` without a subshell or a change of
directory, so the reader compares `$PWD` as text. A `local` row matches when
`$PWD` is at or under the first field, the tenth field, or the same
directory spelled under the name this shell registered.
`quire_prompt_enable` resolves the registered directory once and keeps the
result in `_QUIRE_PROMPT_REAL`, at the same index as the name in
`_QUIRE_PROMPT_DIRS`. When the row's resolved path is at or under that
directory, the reader swaps the resolved prefix for the registered name.
Paths are compared as quoted strings and only their lengths enter
arithmetic.

The reader takes at most 64 lines from each cache file. It reads up to 8192
characters at a time. A read that fills up has stopped inside a line, and
the rest of that line would otherwise be parsed as a row, so the reader
stops at the first line that could have filled a read. It cannot see how
many characters a read took, so it adds up the lengths of the fields and
allows for the separators between them. For a line of nine fields or more
with single tabs, which is what the worker writes, the sum is exact and the
reader stops at a line of 8192 characters or more, not counting the
newline. The nine fields of such a line then hold at most 8183 characters
and the ten fields of a line with a resolved path at most 8182. A line of
fewer fields is charged for eight separators it does not have and stops up
to eight characters sooner. A seven-field line stops at 8190.

The sum falls short when `read` discards tabs the reader did not allow for.
That happens with a leading or doubled tab, and when a read ends on a tab
that follows the ninth field or a later one. Such a line can fill a read
without being noticed, and its remainder is then parsed as a row and shown
if it is valid. The worker never writes a line like that. A cache from
another source can, and the reader already renders any valid cache it
finds.

The reader ignores a final line with no newline. Apart from dropping a
tenth field that would not fit, the worker does not enforce these limits
when writing, so rows past them show no badge.

After each successful tracker read the worker stores the count in
`.cache/quire/tracker-LABEL`, replaced atomically like `counts`. The file is
one line of four tab-separated fields: the format version `1`, a SHA-256
digest of the tracker setting, the count and the Unix time it was read. The
digest covers the tracker type and its filter name or repository, or for
Asana the journal path, so the setting itself is not written to the cache.
The worker rewrites the file when the count changes and otherwise at most
once per tracker interval. An Asana count whose `checked` time is already
stale is not stored.

A tracker created at startup, or after its section of `quire.toml` changed,
reads this file once before its first poll. The count is used only when the
whole file matches that format, the count has at most nine digits, the
digest equals the current setting's and the time is no more than a day old
and no more than a minute ahead of the clock. Anything else, including a
file that is not a regular file, is ignored and the badge starts at `?` as
it would with no file. A restored count is treated as the last successful
one, so it shows with `~` until a poll succeeds. The day limit applies when
the file is loaded. A worker that keeps running shows its last count with
`~` for as long as the tracker fails. A failed write of this file is
ignored, because the badge does not depend on it.

Each run of the hook also prepends `${QUIRE_PROMPT}` to `PS1` when `PS1`
contains neither that text nor `$QUIRE_PROMPT`. This keeps the badges when
an earlier hook assigns `PS1`. A hook that runs later must place the
variable itself.

Change the Python writer and Bash reader together. Keep task titles and
credentials out of the cache. See the [prompt guide](../prompt/README.md)
for visibility, stale counts and worker lifecycle.

### Watcher lifetime

Each Bash `--watch` registration runs `refresh.py --watch --detach` with
its shell PID. The launcher needs only the interpreter and waits for the
foreground part of the worker. That part checks that `quire.toml` exists,
prepares the cache, opens both lock files and creates a temporary file in
the cache, because opening existing lock files writes nothing. Any of
these failures reaches the terminal and the launcher returns 1. It then
loads `quire.toml`. A file that does not load is reported in the terminal
and the worker starts all the same: it registers the shell and waits for
a repair, exactly as a worker that was already running does when an edit
goes wrong. Refusing to start would leave the shell without its badge
hook and unknown to the worker after the repair. The wait is one
interpreter start for each journal in each new shell, on Linux as well.
Fifteen launches on one Apple silicon laptop with Python 3.15 took 39 to
50 ms each. It then forks. The parent exits 0 at once, without running exit handlers,
and the shell continues. The child calls `os.setsid()`, points standard
input, output and error at `/dev/null` and only then waits for a lock.
Later failures go to the log. A worker that replaces itself after a source
change keeps its session and does not detach again.

Before trying to take the worker lock, each contender records the shell as
an empty file `shell-PID-START` under `.cache/quire/`. `START` is fixed for
the life of a process: on Linux the start time in clock ticks from field
22 of `/proc/PID/stat`, on macOS the start time in microseconds from
`proc_pidinfo()` in `libproc`, called through `ctypes`. A registration
counts while the process with that PID still has that start time. A
missing process, a zombie and a process that reused the PID all fail the
comparison and the worker removes the file. This lets the worker
recognize PID reuse and prune dead shells without writes from the prompt.
The value never passes through a formatted date, so the locale and time
zone of the registering shell and of the worker do not matter. On a system
with neither source no shell is recorded and the worker exits when the
idle limit passes. `--diagnose` says so.
It exits after five minutes with no live registrations. A registration lock
keeps a new shell from slipping between the final check and worker exit.

Apply the entire configuration together. Reuse unchanged trackers to keep
their last counts and poll deadlines. A new or changed tracker starts from
its [stored count](#prompt-cache) when the tracker setting is the same. A malformed edit pauses all polling
until the next valid configuration so a removed tracker is never queried
as a fallback.

Each cycle also checks the contents of the installed `refresh.py`. If a
replacement ends with the marker comment that closes the file and compiles,
the worker uses `exec` to run it with the same PID, interpreter and journal
lock. A copy cut short by an interrupted write can compile and still never
call `main()`, so the marker must be the last line and must not appear as a
whole line anywhere else. The marker detects a truncated prefix only. A file
that ends with it and never calls `main()` is still run. The worker keeps
its current code, records the refused file in the log once and checks again
on the next cycle. Pass along the idle timer and the digest of
the checked file so another edit during startup triggers a fresh upgrade.
Only a fresh launch clears the stop file.

A cycle that raises an unexpected exception is recorded and the worker
carries on with the next one. The designed exits stay outside that guard:
the stop file, a removed `quire.toml`, idle expiry, the upgrade `exec`,
`KeyboardInterrupt` and `SystemExit`. Failures go to `.cache/quire/log`,
one line each with the time, the worker PID, the stage, the exception type,
the line in `refresh.py` and, for system errors, the error name and path.
Exception messages are left out because they can quote journal or tracker
data. A failure that repeats on consecutive cycles is written once. At
64 KiB the file is renamed to `log.old`, replacing the previous one.

Each cycle the watcher compares the lock files it holds with the files at
the lock paths. If the cache was removed, for example by `git clean -fdx`,
it recreates the directory, takes the registration lock and then the worker
lock on the new files, and writes again the shell registrations it saw on
the previous cycle. If another process already holds the new worker lock,
the old worker exits and leaves that process as the only one. While the
cache cannot be prepared the watcher sees no registrations, so the idle
timer runs and it exits after five minutes.

`quire_prompt_enable DIR --diagnose` runs the interpreter in the foreground
and shows its errors in the terminal. It validates the current configuration
before probing both cache locks without blocking. If the locks are free it
checks cache write access. It never registers a shell, polls trackers or
replaces counts.

## Invariants

- Only a validated Bash identifier enters a generated function definition.
  Pass paths, launchers and arguments as data. Clear `CDPATH` when resolving
  roots and reject empty paths and bare `-`. Resolve with `builtin cd` and
  `builtin pwd` so a `cd` or `pwd` function or alias cannot add to the path. Bash treats `cd -` as a request
  to return to `$OLDPWD`.
- [dump](../bin/dump) checks the Git root and refuses, before writing, a
  detached HEAD, a merge, rebase, cherry-pick or revert in progress, pending
  inbox edits, and an inbox that is a symbolic link or read-only.
  Hold the directory lock through atomic replacement and the inbox-only commit
  so concurrent captures stay separate and unrelated staged files stay staged.
- A capture either lands as a commit or leaves `inbox.md` as it was. The
  helper keeps the committed inbox beside the new one until the commit lands
  and puts it back on any exit where `inbox.md` differs from `HEAD`.
- The worker treats journal files as untrusted input. Read them through
  the bounded readers in `refresh.py`, and keep file contents and exception
  messages out of the cache and the log.
- Sourcing the shell helpers leaves the prompt alone. Rendering uses only
  Bash builtins and local cache reads. Starting a watcher requires `--watch`.

## Why it is this way

Keeping helpers in one checkout lets journals share fixes without copying
scripts into each Git history. Plain Markdown keeps notes readable with
ordinary shell tools. The cache lets Bash draw the prompt even while a
tracker request is waiting on the network.

## Known rough edges

- A capture killed with `SIGKILL` or cut off by a power loss between the
  inbox replacement and the commit leaves the edit and a `.inbox.*.previous`
  file behind. Commit the inbox or run `git checkout -- inbox.md`, then
  delete the leftover file.
- Gitleaks reads long input in pieces and prefers to end a piece at a blank
  line. In a run of more than 25 kB with no blank line it can cut through
  a secret and miss it. [TODO.md](../TODO.md) tracks this as Q33.
- A shell running as another user, such as a root shell that keeps your
  `HOME`, cannot register with your worker. The worker it launches refuses
  a cache it does not own and says so. On macOS your worker could not read
  that shell's start time either, because `proc_pidinfo()` answers only
  for the caller's own processes.
- A detached worker that fails after it has checked its cache reports
  nothing to the terminal. The [diagnostic check](../prompt/README.md#diagnose-a-missing-or-stale-badge)
  reports current conditions.
- A `tracker-LABEL` file stays in the cache after its label is removed from
  `quire.toml`. It is a few bytes and is never read for another label or
  setting.
- A running worker does not restart into a `refresh.py` without the closing
  marker, such as a checkout of a commit from before the marker existed. It
  keeps running the newer code until it is stopped.
- An Asana `checked` time written in local time without an offset is read
  as the first of its two meanings in the hour that repeats when clocks go
  back. During the second, a fresh file shows `~`. Epoch seconds and
  timestamps with an offset do not have this problem.
- Bash's `read` discards NUL bytes without counting them towards the
  reader's line limit, and no builtin reports a file's size. A `counts` file
  of several hundred megabytes of NUL bytes therefore delays each prompt
  until it is replaced. This is accepted. The worker never writes NUL bytes
  and replaces `counts` on every successful cycle, so the file has to be
  planted by something that can write to the journal. It then stays while
  no worker runs, while an invalid `quire.toml` has paused refreshes and
  while every cycle fails, for example with an unusable cache or a failed
  write. A successful one-time refresh, or deleting the file, clears it.
- A watcher that finds the worker lock busy after the cache was removed
  exits, even when the holder is a one-time refresh. Register with `--watch`
  again to start a worker. A worker that takes over after a removal knows
  only the shells that register with it.
- The prompt renders any valid `.cache/quire/counts`, including one
  committed to a cloned journal, until a refresh replaces it.
- A `local` badge matches three spellings of its directory: the path the
  refresh was given, that path with every symlink resolved, and the name
  the shell registered. A shell that arrives through any other symlink, or
  through a path with only some of its symlinks resolved, shows no badge.
  The registered name is resolved once, so register again after pointing
  a symlink somewhere else.
