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

`shell.sh`, `setup` and `check` take the directory from the script path
in Bash to keep any newlines at the end of the checkout name. When
`shell.sh` reads the toolkit's physical path and `quire_add` reads a
journal's logical path, they append an `x` to the output of `pwd` so
command substitution leaves those newlines in place.

`quire_add DIR --as NAME` stores the logical root and launcher under `NAME`
and defines the command before it enables the prompt. With `--prompt` or
`--watch`, a badge or watcher that cannot start leaves the command in place.
`quire_add` then warns on stderr and returns 3. Status 1 or 2 means nothing
was registered. The resulting command calls `bin/quire DIR ACTION …`. The dispatcher requires
`projects/` and `inbox.md` and changes directory before running a helper.
Before every action except `protect`, in a journal with its own `.git`, it
runs `journal_protection` from [bin/journal-protection.sh](../bin/journal-protection.sh)
and passes its report to standard error. The function asks Git which hooks
directory it will use and compares that with the repository's own. It
puts the two questions in separate calls, because `git rev-parse` ends
each answer with a newline and a path may hold one. It
reports a configured hooks path that names a missing directory, where Git
runs no hooks. In a journal that has `quire.journalHooks`, it also reports
Git reading hooks from another directory, a hooks path that is relative or
unset, an installed hook that is missing, not executable or different from
[bin/journal-hook](../bin/journal-hook), and a recorded toolkit without
journal hooks, where every commit is blocked. The dispatcher's check runs
Git four times and reads the two hook files in the shell. The command then
runs as usual. [dump](../bin/dump) calls the same function before it writes
and refuses to capture when protect has been run in the journal but a
commit would not reach the checks. The notes an agent commits itself under
[JOURNAL.md](../JOURNAL.md) go through plain `git commit`, which Quire's
code never sees.
`morning` and `triage` pass the action name to the agent, which follows the
journal's instructions.

[dump](../bin/dump) takes its line from the arguments, joined by spaces.
With no arguments it reads standard input, unless that is a terminal, where
it prints the usage. Input may end with one newline, which is dropped. Both
forms then pass the same test: some non-blank text, no newline and no
carriage return. Standard input holding a second line, even an empty one,
a NUL byte or a line of more than 16384 characters is refused whole instead
of being cut down. The helper stops reading one character past that limit,
so refusing long input takes no longer than reading a full line. A closed
standard input is refused too. Every refusal exits with status 2 before
the journal is touched. Input that never ends, such as a pipe left open,
keeps the helper waiting, as it would any command that reads to the end.
[JOURNAL.md](../JOURNAL.md) gives agents the standard input form with a
quoted heredoc, because a shell expands `$`, backticks and quotes in an
argument before `dump` sees it.

[todo](../bin/todo) shows the open work in project TODO files, and each
file whole with `--all`. [pick](../bin/pick) samples
lines starting with `- [ ] ` in `projects/*/TODO.md`. The prompt counts the
same checkbox format and counts `- ` lines in `inbox.md`. All three skip
project directories whose names start with a dot. Archived projects live
outside `projects/`.

`todo` and `pick` pass each project file to `sed` and `awk` as `./NAME/TODO.md`,
so a directory name is never read as an option or an awk assignment. Both
print the name without the prefix.

By default `todo` prints `=== NAME ===` for each project and then the lines
of its file, leaving these out:

- a first line that starts with `# `
- blank lines outside fenced code
- a finished item with the lines it owns. An item is a `-`, `*` or `+`
  bullet, or a number followed by `.` or `)`, at any indentation, and it
  is finished when its checkbox is `[x]` or `[X]`. It owns the lines after
  it up to the first line that is not blank and is indented no further
  than its marker.
- a heading of the second level or deeper with nothing left before the
  next remaining heading of its own level or a higher one

No rule leaves out a line that reads as an open item, which is the same
markers with a `[ ]` checkbox. A finished item that owns such a line, even
inside a fence, is kept as its parent. Its own lines stay and the finished
items under it are judged the same way. A plain bullet under a finished
item does not keep it.

A fence is opened by three or more backticks or tildes at any indentation.
A line of backticks with another backtick later on it opens nothing. The
fence is closed by a line holding only a run of the same character at
least as long. It must close before the end of the file and, when it opens
among the lines a finished item owns, before the last of those lines.
A closed fence is printed as written, blank lines included, and nothing
inside it is read as a finished item or a heading. A fence that does not
close in time is no fence: its opening line is text and the lines after
it are judged as usual. So a forgotten closing line never hides the rest
of a file, at the cost of dropping blank lines and finished-looking lines
from the code that follows it.

Tabs count to the next multiple of four columns. Lines are matched as
bytes and printed unchanged, so carriage returns and bytes outside UTF-8
pass through. A NUL byte is the exception: BSD `awk` cuts the line at it,
where `--all` prints the line whole.

A project with nothing left prints nothing, not even its name. One blank
line separates projects, with none before the first or after the last.
With no open work, or no matching project, the command prints nothing and
exits with status 0. `--all` prints a blank line, the name line and the
file without its first-line title for every matching project, which was
the only output before the compact form existed. `--all` is accepted on
either side of the project text. `--` ends the options, and any other
argument starting with `-` followed by more text is refused with the usage
line and status 2, so a project text such as `-old` needs `--` before it.
The whole file is held in `awk` while it is judged. A file that cannot be
read ends the compact form with status 1. `--all` still ends with the
status of `sed`, which is 1 from BSD `sed` and 2 from GNU `sed`. The search
for the line that closes a fence visits only lines that could close one
and does not repeat a search that an earlier failed one covers, so a file
of many fences that never close stays quick.

The worker counts bytes and splits lines on newline only, as `sed`, `awk`
and `grep` do, so a form feed or U+2028 inside a line does not add a count.
It opens `quire.toml`, each `TODO.md`, `inbox.md`, the Asana file and its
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
temporary file. The pre-commit hook scans the proposed
index, including Git's temporary index for a path-limited commit. The
commit-msg hook reads the proposed message. These checks use the bundled
Gitleaks rules and one of Quire's own, and block on a finding or scanner
failure without forwarding scanner or Git output. The toolkit's own [hook](../.githooks/pre-commit) runs
a separate development check.

The protect command copies [bin/journal-hook](../bin/journal-hook) into the
journal as `.git/hooks/pre-commit` and `.git/hooks/commit-msg` and stores
the absolute path of the toolkit's [journal hooks](../journal-hooks) in the
journal's local Git configuration as `quire.journalHooks`. Each copy runs
the toolkit hook of its own name from that path. When the setting is absent
or the toolkit hook is not executable there, the copy blocks the commit and
says to run protect again. The copies live in the journal because Git skips
a missing `core.hooksPath` directory without a message, which is how
earlier versions lost their checks when the checkout moved. The path
dependency remains: after the checkout moves, or an older commit without
`journal-hooks/` is checked out in it, commits are blocked until protect
runs from the checkout's current location. Nothing is added to the
journal's tracked files.

Git reads hooks from `core.hooksPath` when any configuration sets it, so
protect also sets that key in the journal's local configuration to the
absolute, physical path of the journal's own hooks directory. The local
value outranks the user's and the system's, and a hooks path added there
later changes nothing. The path is absolute because Git looks for a
relative one in whatever it takes for the working tree. A commit given
only the Git directory, for example with `GIT_DIR`
set from another directory, or made in a linked working tree, would find no
hooks there. The cost is that a moved or renamed journal still names the
old path, where Git finds no hooks, until protect runs again. Earlier
versions refuse a journal set up this way, because the value is not their
own.

Protect reads every `core.hooksPath` value with its scope and origin before
it changes anything, which needs Git 2.26. It refuses when that read fails
for any reason other than the key being unset. It refuses a value from the
user or system configuration unless the journal already has a local one,
because taking over would turn those hooks off. It refuses a value in a
file that `.git/config` includes, which `git config --local` cannot change,
and a value in a working tree's or the command line's configuration, which
outranks the local one. Each refusal names where the value is set. A local
value is replaced only when it is one protect could have written, or the
relative `.git/hooks`: the journal's own hooks directory, an absolute path
ending in `/.git/hooks` that no longer exists or that holds protect's
`pre-commit`, as after a move or a copy, this toolkit's hooks directory, an absolute path
ending in `/journal-hooks` that no longer exists, or such a path with
`bin/scan` beside it.

Protect refuses a `pre-commit` or `commit-msg` that is a symbolic link or
is not its own copy, recognised by the copy's second line, and leaves hooks
for other events in place. It installs the copies and records the toolkit
before it replaces the hooks path, then fails unless Git resolves the
hooks directory to an absolute path that is the journal's own. It finds that directory with
`git rev-parse --git-common-dir`, because `--git-path hooks` answers with
the configured hooks path. A second run changes nothing and says so. A
changed, missing or non-executable copy, a stale recorded path and a
missing or stale hooks path are rewritten.

Every check pipes its input to `gitleaks stdin`, which runs in the toolkit's
hooks directory. Gitleaks reads `.gitleaksignore` from its working directory,
so it must never run inside the journal. A journal's `.gitleaksignore`,
`.gitleaks.toml` and `gitleaks:allow` comments have no effect. The input
starts with a block of newlines longer than Gitleaks' first read of 100 kB.
Gitleaks discards the whole input when that read looks like an executable,
a document or an archive, and stops looking once it has seen a newline.

Gitleaks scans its input in pieces and reports no match that crosses the
end of one. A piece ends where a read from the pipe happens to end, runs on
to the next blank line, and is cut after 25,000 more bytes when there is
none. Read sizes vary from run to run, so the cuts do too. No single
arrangement of the input keeps every match whole, so `scan` starts two
Gitleaks runs at once from a small Perl program, feeds both as it reads,
and blocks when either reports.

- The first run gets the input unchanged. A stretch of up to 25,000 bytes
  between blank lines stays in one piece, however long the match in it. In
  a longer stretch a cut can fall inside a match, and a match that contains
  a blank line can be split there.
- The second run gets the input in parts that end every piece. A form feed
  goes into every blank line of the content, and the content is sent in
  parts of at most 24,000 bytes, each followed by a blank line. Those are
  then the only blank lines in the stream. Each part repeats at least the
  last 8,000 bytes of the part before it, so a match of up to 8,000 bytes
  is whole in at least one part wherever the boundaries fall. A part ends
  at a line break when one falls in its last 8,000 bytes, and starts at
  the beginning of a line when one begins in the 4,000 bytes before the
  shared 8,000. Longer lines are broken mid-line. The bundled rules read a
  form feed as white space, but a rule that allows only a few white space
  characters between a label and its value can stop matching. The first
  run still applies such a rule to the unchanged input.

Whatever a single run over the unchanged input reports is therefore still
reported, and the second run adds the matches that a cut would have split.
The program works on bytes, so NUL bytes and invalid UTF-8 reach both runs
unchanged. The runs share the processor time of two scans but finish
together, and the second reads about one and a half times the content for
text with short lines. `QUIRE_SCAN_PASS` is `whole` or `parts` in each
run's environment so that tests can tell them apart. A missing or failing
`perl`, a run that fails and a run that stops reading before the end of
its input each count as a scanner failure.

Gitleaks' bundled private key rule matches from the opening line of a key
block to its closing line, so it needs the whole block in one piece. A
block longer than 8,000 bytes can be split in both runs. Measured with
synthetic blocks in text with no blank line, a block of 60,000 bytes after
60 kB of notes and one of 20,000 bytes after 90 kB each passed in six
runs of six. The
[journal configuration](../journal-hooks/gitleaks.toml) therefore adds the
rule `private-key-opening-line`, which matches the line that opens a
private key block and nothing after it. That line is far shorter than what
the parts share, so the second run always reports it, whatever the length
of the block. It covers the same opening lines as the bundled rule: the
bare form and any words before `PRIVATE KEY`, such as RSA, EC, DSA,
OPENSSH, ENCRYPTED and the PGP form ending in `BLOCK`. A short key is
reported by both rules. The exit status is the same for one finding or
several.

The opening line blocks wherever it appears, including a sentence or a
code sample that only quotes it. The checks cannot tell a quoted line from
the start of a key whose body was cut away, a journal has no way to allow
a finding, and the cost of a false block is rewording one line. Gitleaks
also decodes base64, hexadecimal and percent-encoded text before applying
its rules, so an encoded opening line blocks as well. Public keys,
certificates and the closing line of a block pass.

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

### Periodic checks

Each badge can have several [periodic checks](../prompt/README.md#periodic-checks).
The refresh worker and the journal's `checks` command share their configuration,
state and runner. Nothing is scheduled by Bash. A worker with no active
shells eventually stops, so the schedule is opportunistic. No jobs accrue.

`check-` followed by the SHA-256 of `LABEL.NAME` names a private JSON record
in the registering journal's cache. A record holds approval for one digest
of the label and name, resolved working directory, literal argument vector
and interval, paired with the script digest. The display label and level
are outside both the key and the approval. Approvals are local to that
cache. The record also holds the Unix time of the last attempt, an error
summary and the last good count and printable details. The bounded reader
refuses symlinks. Only explicit trust creates approval. A changed definition
cannot inherit the old observation. The worker verifies the local script
before publishing a result. When due it runs verified bytes from a private copy
in the cache. The interpreter and any dependencies the script loads are
part of the user's trust decision. The runner shares process group cleanup
with the commit check and bounds stdout while reading it. It stores no raw
output or stderr.

The watcher holds its worker lock while sleeping. A separate `checks.lock`
serializes the scheduled runs, manual changes and publication of their
counts. Read state under that lock and reserve an attempt atomically
before starting a process. A restart then respects the interval even if
the worker died before saving the result. The next attempt is due one
interval after completion, or on a backwards clock jump past the stored
time. Run older attempts first and stop starting checks after 30 seconds
in a cycle. A manual refresh replaces fields 12 and 13 of a matching row
without moving its expiry or polling trackers. The normal refresh creates
the rows. A listing reads atomic records without waiting on the lock.

### Prompt cache

The cache is outside the journal. Each journal has one directory,
`quire/NAME` in the cache home, which is `XDG_CACHE_HOME`, or
`$HOME/.cache` when that variable is unset, empty or relative. `NAME` is
the SHA-256, in hexadecimal, of the bytes of the journal's path with every
symlink resolved and, on macOS, every name as it is stored on disk.
Nothing a journal holds names the directory or supplies
a file in it, so what a clone commits is never read: not `counts`, not a
stored tracker count, not the Asana file. A refresh writes nothing into
the journal, so its Git status needs no ignore rule. A digest is one safe
directory name for a path of any length and content, and two journals
share a cache only if their paths collide in SHA-256. A symlink and its
target have one cache and one lock, and so one worker. With no absolute
`HOME` either, registration and every mode of the worker fail with a
message.

The worker names the directory in `cache_dir`. The shell names it in
`_quire_prompt_cache`, once, when a journal is registered, where it may
start a command: `sha256sum`, or `shasum` where that is missing, fails
or prints anything but a digest. The hook
only reads the result from `_QUIRE_PROMPT_CACHE`, which shares its indexes
with `_QUIRE_PROMPT_DIRS`. `quire_prompt_cache DIR` prints the directory.

Both sides reach the resolved path in the same two steps. The directory
is first made absolute by name: a relative one is joined to the shell's
`$PWD` and each `..` removes the name before it, as `cd -L` does. The
worker's `logical` does this with the `PWD` it inherits when that still
names its working directory, and otherwise with `getcwd()`.
`_quire_prompt_path` does it in the shell, for registration and for
`quire_prompt_cache` alike. Symlinks are resolved second, by `cd -P` and
by `os.path.realpath`, and neither changes the case of a name that is
not a symlink. The path is hashed as bytes, so a name
that is not valid text in the locale, or that ends in a newline, gets a
cache like any other.

On macOS there is a third step, because a volume there usually ignores
case and `Journal` and `JOURNAL` are then one directory. Both sides ask
the kernel for the path of the resolved directory, which gives every
name as stored. The worker's `resolved` opens the directory for
searching and reads `F_GETPATH`. `_quire_prompt_path -P` runs
`/bin/pwd -P` in it, whose `getcwd` makes the same request. Bash has no
builtin for this, so registration starts that one command and the hook
none. The two spellings then share a cache, a lock and a worker. A path
already spelled as on disk hashes to the name it had before this step
existed, and a volume that tells case apart gives back the path it was
asked for. The kernel also answers `/System/Volumes/Data/x` with `/x`,
on both sides alike. A directory that can be entered but not listed
works on both. One that cannot be opened keeps the spelling it was
given in the worker, and the shell cannot `cd` to it and names nothing.
The step is chosen by `sys.platform` and `$OSTYPE`, so the two sides
switch together. Changing the case of a journal's own directory is a
rename and moves it to another cache.

Other systems stop after the second step. On Linux, two spellings under
a directory with case folding (`chattr +F`) give two caches and can start
two workers. On ext4 with Linux 6.12, both `/bin/pwd -P` and a read of
`/proc/self/fd/N` for an open directory returned the spelling first used
after mounting. Remounting and entering `garden` first made both return
`garden` even when asked for the stored name `Garden`. Using that answer
would let another process's lookup change the cache after a remount.
Finding the stored name by inode would require listing each parent,
which can be slow and requires read access even where search permission
alone lets Quire reach the journal.

The row a refresh writes still starts with the path as it was given. A
refresh started without a usable `PWD`, from a scheduler for example,
falls back to `getcwd()`, which resolves symlinks in the working
directory and can differ in case from the path the shell used.

Each cache directory holds a file `journal` with the bytes that were
hashed and nothing else: no newline, no encoding step. A path that ends
in a newline or is not valid text reads back as it was, and the SHA-256
of the file is the directory's name, which tells a whole record from a
damaged or foreign one. `prepare_cache` writes it in every mode when it
is missing or different, by the same temporary file and rename as
`counts`, mode 0600. A record with the right content that its group or
others can read or write is replaced as well. It never follows a symlink
at that name, and a failed write is ignored because no badge depends on
the record.

`refresh.py --stale-caches` lists the cache directories whose journal is
gone. It takes no journal and goes with no other mode. It holds the
cache home and `quire` to the rules below without creating either. The
checks of the cache home and of what lies above a missing one are
`existing_above`, which `prepare_cache` calls too, so the mode refuses
every value the worker refuses. It opens
`quire` and each entry without following a symlink, and reads `journal`
relative to the open entry, so nothing leads it out of the cache home.
An entry is `stale` when its recorded path is missing, holds no
`quire.toml` or now resolves to another path. A missing path under
`/Volumes`, `/media`, `/mnt` or `/run/media` is `stale` only when some
directory between that parent and the journal is a mount point. With
none, the volume may be detached and the entry is `unknown`. A volume
mounted elsewhere gets no such care. It is `unknown` when it
has no record, when the record does not hash to its name, when it is a
symlink, not a directory, not named by a digest, writable by others or
owned by someone else, and when the journal path cannot be reached for
any reason but absence. Entries in use are counted only. Paths are
printed in escaped form unless they are printable ASCII. The mode writes
and deletes nothing, takes no lock and exits with 0 after a listing,
whatever it found, and when there is no cache home or no `quire` yet. It
exits with 2 when the cache home fails the rules or the arguments are
wrong.

A journal that is moved or renamed starts with an empty cache. Its stored
tracker counts and Asana file stay in the old directory, where nothing
reads them. A shell keeps the directory it named at registration, so a
later change to `XDG_CACHE_HOME`, or to where a symlink points, does not
move what it reads until the journal is registered again there. Shells
with different cache homes each read their own and each start a worker
for the same journal.

Every mode of the worker first checks the cache path. The cache home is
the user's own choice and may be a symlink. It must be a directory the
current user owns, which rules out a shared one such as `/tmp`. When it
is missing, the worker creates it only if the nearest directory that
does exist above it is the current user's, so a root shell that keeps
the user's `HOME` leaves nothing behind that the user's own worker would
then refuse. A symlink on that path whose target does not exist, and a
file where a directory should be, are refused by name. `quire`
and the journal's directory in it must each be a real directory that the
current user owns and that neither its group nor anyone else can write
to. The worker creates what is missing with mode 0700 and refuses a
symlink, another file type, another owner or wider write access with a
message on standard error, before it creates or opens anything inside.
The watcher repeats the check each cycle and exits if it fails, or if
the journal's path now resolves to another directory, which has a cache
of its own. Lock and log files are opened without following symlinks.
The check and the later writes are separate system calls. Between them
only the user's own processes can replace `quire` or what is in it. That
holds while the cache home is writable by the user alone, which the
worker does not check.

The reader shows nothing from a `counts` file unless it is a regular
file in a real directory inside a real `quire` directory, all three
owned by the user the shell runs as and none a symlink. Bash tests
ownership with `-O` and has no builtin that reads a mode.

The worker reads `quire.toml` each cycle. It holds a per-journal lock and
atomically replaces `counts` in the cache directory. A failed write removes its
temporary file. An entry whose `path` holds a tab, newline, carriage
return or NUL is invalid. The reader ends a field at a tab and a row at a
newline, and Bash's `read` drops a NUL, so a row with one of those would
name another directory. A carriage return would pass the reader and
is refused as well. Tools that read text by lines, Python's `splitlines`
among them, end a line there.

Configuration errors come in two kinds, and `load` decides which.

- The file fails whole when it cannot be read as a set of sections: it is
  unreadable, over 1 MiB, not UTF-8, not valid TOML, or holds a top-level
  value that is not a table: a plain setting or an array. The worker then
  polls nothing,
  writes nothing and leaves its last rows to age to `~`. A line that is
  still being typed is rarely valid TOML, so an edit in progress stops
  every tracker call, including one to a tracker the user is removing. A
  plain setting above the first header is what a deleted header leaves
  behind. It belongs to no label, so there is no section to leave out. A
  dotted key or an inline table there (`a.visibility = "always"`) is a
  table like any other and loads as section `a`. TOML
  refuses a label defined twice, so two sections never share a label and
  no rule of Quire's is needed for that.
- Any other error belongs to one section: a label, `visibility`, `path`
  or tracker or periodic check setting that is not accepted, a missing `visibility`, or a
  setting Quire does not know. A false or empty `issues` of any type means
  no tracker and is accepted. That section is invalid. No row is written
  for it and nothing is read or asked on its behalf: no journal file, no
  Git command, no commit check, no periodic check and no tracker. The other sections are
  refreshed as usual. A section with `visibility = "off"` is checked like
  the rest.

`counts` is replaced whole, so the row of a section that becomes invalid
goes at the next refresh and its badge disappears, as for an entry whose
path cannot be encoded, described below. Keeping the old row to age would
show counts under a path and visibility the file no longer states. If
every section is invalid, `counts` is written empty. The worker keeps the
tracker of a section that turns invalid, with its poll deadline. If the
section comes back unchanged it is not polled again early, so a section
that passes through an invalid state while it is edited costs no tracker
call. A changed setting is polled at once, as it always was.

Every invalid section is reported, not only the first. A one-time refresh
and `--diagnose` list them on standard error, one line each with the
reason, and the launcher does the same before the worker detaches. The
watcher writes one line to its log when the set of invalid sections
changes. The log line gives valid labels only, counts the sections whose
label is itself invalid and leaves the reasons out, because a label and a
setting name are text from the file. The terminal shows such text in
ASCII. Every report is bounded: a label or setting name is cut to 40
characters, and the first 20 sections are named and the rest counted. A
label of valid form has no length limit of its own, and a file under
1 MiB can hold many thousands of sections, which the launcher would
otherwise print in every new shell.

A one-time refresh and `--diagnose` exit with 0 when every configured
badge can be written, 3 when at least one is missing and 2 when the file
fails whole, the cache is unusable or the arguments are wrong. A badge is
missing for one of two reasons: its section is invalid, or the cache
file cannot encode the path of its entry, described below. Both return
3, so a script that checks the status hears of every missing badge the
same way, and both are reported on standard error. The message tells
them apart: `invalid sections of FILE show no badge:` heads the list of
invalid sections, and each unencodable entry has a line of its own,
`LABEL: no badge is written, because the path PATH cannot be encoded as
ENCODING.` A file with both prints both. Status 2 comes first. A file
that fails whole ends the command before either report. An unusable
cache is found after both reports are printed, so they still appear and
only the status is 2. Status 1 is left to failures nobody planned for:
Python exits with it after an uncaught exception, such as a `counts`
path that cannot be replaced, so a status of their own keeps missing
badges apart from those. Status 3 from a one-time refresh means the
other rows were written, unless another refresh held the lock. It is
also returned when the lock is held, so a script learns of missing
badges whether or not a watcher is running. The launcher returns 0 even
when it reports invalid sections, unencodable entries or a file that
fails whole.

Each enabled entry produces one tab-separated row with these fields in
order, except an entry whose path cannot be encoded for the cache file.
That happens when a directory name is not valid text in the worker's
locale, usually the registered directory itself, since `quire.toml` can
only hold valid text. Its row is left out so that the other rows are still
written, and its tracker is not polled. `counts` is replaced whole, so a
badge that was showing for such an entry disappears at the next refresh. It
does not age to `~` first, as the rows of a file that stops loading do. If
every entry is left out, `counts` is written empty and no badge shows.
A one-time refresh and `--diagnose` name each such entry on standard
error, with its path in ASCII, whether or not a watcher is running, and
exit with 3. The launcher gives the same warning before it detaches.
The terminal and the watcher log name the first 20 entries and count the
rest, with a label cut to 40 characters, as for invalid sections.
A path longer than 200 characters is shown by its last 200 after `...`: entries of one file
share the registered directory at the start and differ at the end. The
limit is wider than a label's so that a path of ordinary length is shown
whole, including the directory with the unusable name. The watcher
writes the labels to its log when the set changes, without the path,
which is journal data.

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
    or when an eleventh field follows
11. `1` when a plain commit in the journal would run no checks, otherwise
    absent or `0` when a twelfth field follows
12. Optional space-separated periodic check tokens such as `notes:2 invites:0~`.
    Omit fresh zeroes and leave out the field when it would exceed the row
    limit. Bash validates the entire field before displaying any of it.
    An invalid twelfth field leaves the rest of the badge intact.
13. Optional presentation data such as `v1 n:i:2 inv:c:0!`. Each entry
    carries a display label, a level (`i`, `w` or `c`) and the result from
    the same observation as the corresponding entry in field 12. Field
    13 distinguishes a failed run (`!` or `N!`) from a missing result
    (`?`) or an overdue count (`N~`). Fresh zeroes appear in neither.
    The worker drops field 13 first if the line would be too long.

The worker reads Git only for configured worktree roots with `git` enabled.
It writes `-` and `0` when it cannot read both the latest commit and status,
or when the commit time is negative, more than a day ahead of the worker's
clock or longer than 12 digits. Bash validates the pair and uses
`EPOCHSECONDS` to compute whole days since the commit. A row whose Git
fields are absent, as in seven-field caches, or fail validation renders
without Git marks. The reader skips rows with invalid required fields.

The worker resolves the tenth field on every refresh. It leaves the field
out when the path holds a tab, newline or carriage return, cannot be
resolved or encoded for the cache file, or when the line would reach the
reader's length limit, and the row then matches by its
first field alone. The reader accepts a row with no tenth field and skips a
row whose tenth field is not an absolute path. It ignores any fields after
the thirteenth. Tab is whitespace to Bash's `read`, so neighbouring tabs count as
one separator and a field cannot be empty. A value written after an omitted
tenth field would be read as the tenth field, and the row would be skipped
unless that value were an absolute path. A row with an eleventh field
therefore always has a tenth, which repeats the first field's own path when
there is no resolved path to write. Rows without the eleventh field are
written as before. A later field needs both of them in every row that
carries it. A reader from before the tenth field takes it as part of the
dirty flag, so it shows the badge without Git marks.

For each entry with `git` enabled whose path holds `.git`, the worker runs
`journal_protection` from [bin/journal-protection.sh](../bin/journal-protection.sh)
in one Bash process, with the `GIT_` variables, `BASH_ENV` and exported
functions (`BASH_FUNC_`) removed, so nothing in the worker's environment
can stand in for `git` or `source`. Status 1 or 3 writes the eleventh
field: protect has been run and a commit would not reach its checks, or
protect has not been run and the hooks path Git is configured with, at any
level, names a missing directory. Status 2, where the installed hook
blocks every commit, writes nothing.

The check has five seconds of its own, the limit each Git read before it
has. When one of those reads times out, Git hangs in that journal and the
check would wait on it for as long again, so the worker skips the check
for that cycle. Reads that are slow but finish leave the check its full
time. The function starts Git from a process substitution, where it would
outlive a killed Bash, so the check runs in a session of its own and the
worker kills that process group when the time runs out.

A signal sent to the worker's process group does not reach that session.
While a check runs, the worker therefore handles `SIGTERM` and `SIGHUP`:
it kills the check's process group, restores the earlier handler and sends
itself the signal again, so it still dies of the signal. The earlier
handlers are read before the worker's is set, and a signal that was
ignored, such as `SIGHUP` under `nohup`, stays ignored and ends nothing.
The handler is set only for the length of the check and only on the main
thread, and the earlier ones return afterwards. `SIGINT` ends the
check through the same cleanup as a timeout. `SIGKILL` cannot be handled,
so a worker killed that way during a check that hangs leaves that one
Bash and its Git running, as does a `SIGTERM` or `SIGHUP` in the moment
between starting Bash and recording it.

A skipped check, one that cannot start, one that times out and one that
ends with a status other than 0 to 3 all leave the field out. After each
refresh the watcher writes the reason to its log unless it has already
reported that reason since the check last ran steadily. Once the check
has run for ten refreshes in a row, the log says so and the next failure
is reported afresh. A check that fails on alternate cycles, or for
alternating reasons, therefore adds one line for each reason and no more.
A one-time refresh prints the reason on standard error. The reason names
the label and an exception type or status, never a path or output. The
worker also leaves the field out, and the placeholder with it, when the
line would reach the reader's length limit.
The reader shows `unchecked` after the Git marks for a value of `1` and
treats any other value as no mark, so a value added later still renders
the badge. A reader from before the field ignores it. The mark counts
towards `attention` visibility.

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
if it is valid. The worker never writes a line like that. A file from
another source can, and only the user's own processes can put one where
the reader looks.

The reader ignores a final line with no newline. Apart from dropping a
field after the ninth that would not fit, the worker does not enforce these limits
when writing, so rows past them show no badge.

The Asana file is `asana` in the cache directory of the entry's
configured path, which is the journal's own directory unless the entry
sets `path`. The program that writes it creates that directory when it is
missing.

After each successful tracker read the worker stores the count in
`tracker-LABEL` in the journal's cache directory, replaced atomically like `counts`. The file is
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

`QUIRE_PROMPT_COLOR` is read by the hook on every run and belongs to the
shell, not the cache. The hook keeps the three codes in its own arguments and
passes them to the reader as arguments, so a variable of any name in the
calling shell cannot supply one, readonly or not. The reader wraps each badge
in one SGR sequence and a reset, chosen from the fields it has already
validated: counts that cannot be trusted or commits that are not checked
first, then anything to act on, then neither. The codes come only from the variable, after it has been split at two
colons and each part checked to start with a digit and hold only digits and
semicolons, so no cache field and no other character reaches an escape
sequence. Each sequence sits between the bytes 001 and 002, which Readline
takes as marking text of no width. With the variable unset the output is byte
for byte what it was.

With `QUIRE_PROMPT_CHECKS=separate`, the same cache pass collects visible
check tokens before deciding whether an `attention` badge has anything
else to show. The hook validates field 13 as a whole, including the count
and status correspondence with field 12. Absent, unknown or malformed
metadata falls back to the full names and results of field 12 at warning
level. Only duplicate visible labels are qualified with a badge name.
Inline rendering always reads field 12. The two modes share the same
registration, visibility and cache bounds.

The hook measures ASCII tokens before wrapping individual SGR sequences
in Readline markers. `QUIRE_CHECKS_COLOR` uses the same validation as
`QUIRE_PROMPT_COLOR`. The optional `quire_checks_right` hook uses the
caller's prefix width, measured badge widths and `COLUMNS` to pad
`QUIRE_CHECKS_PROMPT` with spaces. It selects whole tokens in descending
urgency and displays them in their original order with a count of those
omitted. No prompt hook invokes another process, expands `PS1` for
measurement or moves the cursor.

Change the Python writer and Bash reader together. Keep task titles and
credentials out of the cache. See the [prompt guide](../prompt/README.md)
for visibility, stale counts and worker lifecycle.

### Listing watchers

`quire_watchers` runs `refresh.py --watchers` without a journal. It shares
the read-only cache walk and journal record checks with `--stale-caches`.
It reads no journal files and ignores entries it cannot verify. It sorts
the rows by resolved path and escapes control characters for the terminal.
One call to `/bin/ps` requests elapsed time, CPU and resident memory for
the listed PIDs. If that fails, the PIDs and journals still appear.

Only the worker that won the election writes `watcher`. It locks a private
temporary file exclusively and publishes its PID by renaming that file
into place. A reader tries a nonblocking shared lock on this record alone.
Only a conflicting lock counts as a live worker. Exit or a crash releases
the lock, so a reused PID cannot bring a stale record back to life.
Probing the worker lock itself could interfere with an election, and a
one-time refresh or diagnostic also takes that lock.

The file descriptor closes on exec. The worker publishes a new record
after a restart or cache replacement. Failure to publish leaves the worker
out of the listing until a later cycle succeeds and never blocks a refresh.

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
hook and unknown to the worker after the repair. For a file that loads,
the launcher lists invalid sections and entries whose paths the cache
cannot encode in the terminal. The worker refreshes the rest. The wait is
one interpreter start for each journal in each new shell, on Linux as well.
Fifteen launches on one Apple silicon laptop with Python 3.15 took 39 to
50 ms each. It then forks. The parent exits 0 at once, without running exit handlers,
and the shell continues. The child calls `os.setsid()`, points standard
input, output and error at `/dev/null` and only then waits for a lock.
Later failures go to the log. A worker that replaces itself after a source
change keeps its session and does not detach again.

Before trying to take the worker lock, each contender records the shell as
an empty file `shell-PID-START` in the cache directory. `START` is fixed for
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
`KeyboardInterrupt` and `SystemExit`. Failures go to `log` in the cache directory,
one line each with the time, the worker PID, the stage, the exception type,
the line in `refresh.py` and, for system errors, the error name and path.
Exception messages are left out because they can quote journal or tracker
data. A failure that repeats on consecutive cycles is written once. At
64 KiB the file is renamed to `log.old`, replacing the previous one.

Each cycle the watcher compares the lock files it holds with the files at
the lock paths. If the cache was removed, for example by emptying
`~/.cache`, it recreates the directory, takes the registration lock and then the worker
lock on the new files, and writes again the shell registrations it saw on
the previous cycle. If another process already holds the new worker lock,
the old worker exits and leaves that process as the only one. While the
cache cannot be prepared the watcher sees no registrations, so the idle
timer runs and it exits after five minutes.

Earlier versions kept the cache in the journal, as `.cache/quire`, and
read `.cache/asana` there. A worker one of them started holds its lock in
that directory. When it restarts into this code, the lock it inherits is
not the one in the new directory, so it writes a line to the new log and
exits, which releases the old lock. The next shell to register with
`--watch` starts a worker in the new directory. Until the old worker
restarts, within one cycle of the checkout changing, a new one can run
beside it. They share no file. Nothing reads, writes or deletes the old
directory or the old Asana file, and `--diagnose` says when either is
still there. A shell that sourced the earlier `prompt.sh` keeps reading
the old `counts`, which now ages to `~`. Once it sources the new file it
shows no badge for a journal until that journal is registered again,
because it has no cache directory recorded for it.

`quire_prompt_enable DIR --diagnose` runs the interpreter in the foreground
and shows its errors in the terminal. It validates the current configuration
before probing both cache locks without blocking. If the locks are free it
checks cache write access. It lists the invalid sections, and the entries
whose path the cache file cannot encode, before the probe, so a running
watcher does not hide them. After the cache is prepared and also before
the probe, it prints the cache directory, the Asana file of each valid
entry that reads one and a note when the journal still holds a cache
from an earlier version. With an invalid section it carries on with
the lock and cache checks, leaves `Configuration valid` out of its last
line and exits with 3. With an unencodable entry it does the same and
exits with 3, but keeps `Configuration valid`, since the file is. It
never registers a shell, polls trackers or replaces counts.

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
- [dump](../bin/dump) captures the line it was given or nothing. Standard
  input that is not exactly one line is refused, never shortened.
- When a commit in a protected journal reaches the installed hooks, they
  run the toolkit's checks or block the commit. Keep that decision in the
  journal's own `.git/hooks`, where a moved or older toolkit cannot switch
  it off, and keep the local `core.hooksPath` holding their absolute path
  so that neither configuration outside the journal nor the directory a
  command runs from can route Git around it. The rough edges below list
  what can still stop Git from reaching the hooks.
- Quire's own commit, the capture, never goes unchecked in a journal where
  protect has been run. [dump](../bin/dump) refuses when the hooks are not
  in effect.
- A capture either lands as a commit or leaves `inbox.md` as it was. The
  helper keeps the committed inbox beside the new one until the commit lands
  and puts it back on any exit where `inbox.md` differs from `HEAD`.
- The worker treats journal files as untrusted input. Read them through
  the bounded readers in `refresh.py`, and keep file contents and exception
  messages out of the cache and the log. Approved periodic checks can
  store validated detail strings in their own private records.
- Sourcing the shell helpers leaves the prompt alone. Rendering uses only
  Bash builtins and local cache reads. Registering a journal's badge may
  start one command to name the cache and, on macOS, one to read the
  directory's name on disk. Starting a watcher requires `--watch`.
- The prompt cache is outside every journal. Derive its directory from
  the journal's resolved path and the cache home alone, the same way in
  `refresh.py` and `prompt.sh`, and read nothing for the prompt from
  inside a journal except the notes that are counted.

## Why it is this way

Keeping helpers in one checkout lets journals share fixes without copying
scripts into each Git history. Plain Markdown keeps notes readable with
ordinary shell tools. The cache lets Bash draw the prompt even while a
tracker request is waiting on the network.

## Known rough edges

- Git can be kept from reaching the installed hooks, and then a plain
  `git commit` runs no checks and prints nothing. This happens when the
  journal is moved or renamed, when the copies are deleted, edited or made
  non-executable, when a working tree's own configuration or a file
  included from `.git/config` after the local value sets `core.hooksPath`,
  and in a journal still set up through `core.hooksPath` by an earlier
  version once that path is missing. The dispatcher reports each of these
  on the next Quire command in that journal, `dump` refuses to commit, and
  protect repairs it or names the setting to remove. A journal with a
  prompt badge also shows `unchecked` there after the next refresh, without
  a Quire command being run in it. A hooks path set for
  one linked working tree is reported only by a command run in that tree.
  A copied journal runs the original's hooks while they exist and is
  reported too. `git -c core.hooksPath=…`, the `GIT_CONFIG_*` variables and
  `--no-verify` skip the hooks for one command and are not detected.
- A capture killed with `SIGKILL` or cut off by a power loss between the
  inbox replacement and the commit leaves the edit and a `.inbox.*.previous`
  file behind. Commit the inbox or run `git checkout -- inbox.md`, then
  delete the leftover file.
- A match longer than 8,000 bytes is only sure to be found when it sits
  in a stretch of at most 25,000 bytes between blank lines. Inside a longer
  stretch, or when it contains a blank line itself, it can fall across two
  pieces in both scanner runs and go unreported. A private key block is
  the exception, because its opening line is reported alone. A line longer than 4,000 bytes can be broken mid-line where a part
  starts or ends, and the cut end can read as a shorter credential and
  block a commit that the whole line would not. The part sizes rely on how
  Gitleaks 8.30.1 reads a pipe. Measure again before changing the supported
  version.
- A shell running as another user, such as a root shell that keeps your
  `HOME`, cannot register with your worker and shows none of your badges,
  because the reader takes only files its own user owns. The worker it
  launches refuses a cache it does not own, creates none under a
  directory it does not own, and says so. On macOS your worker could not read
  that shell's start time either, because `proc_pidinfo()` answers only
  for the caller's own processes.
- A detached worker that fails after it has checked its cache reports
  nothing to the terminal. The [diagnostic check](../prompt/README.md#diagnose-a-missing-or-stale-badge)
  reports current conditions.
- A `tracker-LABEL` file stays in the cache after its label is removed from
  `quire.toml`, while its section is invalid, and while its entry is left
  out because its path cannot be encoded. It is a few bytes and is never read for another label or
  setting. If the entry is written again within a day, the stored count is
  used as after any restart.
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
  planted by a process of the same user. It then stays while
  no worker runs, while an invalid `quire.toml` has paused refreshes and
  while every cycle fails, for example with an unusable cache or a failed
  write. A successful one-time refresh, or deleting the file, clears it.
- A watcher that finds the worker lock busy after the cache was removed
  exits, even when the holder is a one-time refresh. Register with `--watch`
  again to start a worker. A worker that takes over after a removal knows
  only the shells that register with it.
- A cache directory is never removed. One stays behind for each journal
  that is moved, renamed or deleted, and for each cache home a journal was
  refreshed under. Each holds a few small files. `--stale-caches` lists
  the ones under the current cache home and leaves the deleting to the
  user. It cannot judge a directory without a `journal` record: one
  written by an earlier version, or one that only holds an Asana file. A
  journal on a detached volume is listed as gone when the volume was
  mounted outside `/Volumes`, `/media`, `/mnt` and `/run/media`. An earlier
  version's `.cache/quire` and `.cache/asana` stay in the journal in the
  same way.
- A watcher compares the cache name each cycle. If the journal's
  directory cannot be opened for one cycle on macOS, with no file
  descriptor free for example, a journal reached under another case than
  the one on disk resolves to the spelling it was given, and the watcher
  exits as for a journal that moved.
- The reader cannot see who else may write to a cache directory. It shows
  a `counts` file that its user owns in directories that its user owns,
  even where the worker would refuse one of them for its mode. It does
  not look at the cache home.
- A `local` badge matches three spellings of its directory: the path the
  refresh was given, that path with every symlink resolved and, on macOS,
  named as on disk, and the name the shell registered. A shell that arrives through any other symlink, or
  through a path with only some of its symlinks resolved, shows no badge.
  The registered name is resolved once, so register again after pointing
  a symlink somewhere else.
