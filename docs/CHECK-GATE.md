# The check gate

Run [`./check`](../check) from the repository root. It must pass before
every Quire toolkit commit. The checks and hook require Git 2.41 or later.

## Development tools

On Linux x86-64, run [`./tools/install-checks`](../tools/install-checks)
with curl, tar, sha256sum and a Python 3.14 environment with pip at
`~/.venv/default`. It downloads pinned tools, verifies their checksums and
installs them under `.cache/check-tools/` in this checkout. Rerun it when
the pins change. It leaves the virtualenv and shell startup files alone.

Alternatively, provide ShellCheck, Ruff and Gitleaks on `PATH` and make
PyYAML importable in the same interpreter. See [the pins](../tools/checks.txt)
and the installer for tested versions. The toolkit itself needs none of
these development dependencies.

## Enable the pre-commit hook

After installing the tools, run [`./setup`](../setup) once in a trusted
clone. It sets `core.hooksPath` to `.githooks` in this repository's local
Git configuration. It refuses to replace another hook path or disable
existing executable hooks. To undo that setting, run
`git config --local --unset core.hooksPath`.

Linked worktrees share the setting. Each uses its own checked-out hook
and tools. Install the tools in each worktree or point `QUIRE_CHECK_TOOLS`
at an existing installation directory. Quire installs no pre-push hook.

The [hook](../.githooks/pre-commit) exports the tree Git proposes to commit,
then runs its `./check` in a temporary directory. Unstaged edits and
untracked files stay out of the snapshot. A failure leaves your index
and working files alone. Stage the fix before retrying the commit.

## Running the checks

`./check` works offline and stops on the first failure.

1. Run Gitleaks before linters can echo source lines. It redacts matching
   values and reports the file and line. Local scans cover the current
   files, and [long files](#long-files) are scanned a second time in parts.
   Pull requests also get a history scan.
2. Check Bash syntax, run ShellCheck on the commands, journal hooks and shell helpers,
   and run Ruff on Python files.
3. Run [repository checks](../tests/test_repository.py) for whitespace,
   skill metadata, links and templates.
4. Run the [hook and gate tests](../tests/test_hooks.py) in disposable Git
   repositories.
5. Start an [interactive shell](../tests/test_interactive.py) on a
   pseudo-terminal.
6. Run the command and prompt suites below. To investigate failures, use
   `~/.venv/default/bin/python -B test_quire.py -v` or
   `~/.venv/default/bin/python -B prompt/test_prompt.py -v`.

### Worktrees inside the checkout

Worktrees kept under `.claude/worktrees/` at the repository root are
untracked there, and the gate leaves them out. [`.gitignore`](../.gitignore)
lists the directory, which is also how Ruff skips it in a Git checkout.
Ruff reads `.gitignore` only inside a repository, so a copy of the checkout
without `.git` gets its worktrees linted.
[`tools/gitleaks.toml`](../tools/gitleaks.toml) allows that path in the
Gitleaks scan, and the whitespace check does not walk into it. ShellCheck
only reads the scripts named in `./check`.

The skip is relative to the directory being checked. A directory called
`.claude/worktrees/` deeper in the tree is checked like any other, and so
are other files under `.claude/`. `./check` run inside a worktree, or by the
hook on a snapshot, checks all of that tree whatever its own path is. The
repository checks fail when Git tracks a file under `.claude/worktrees/`
in any letter case, or when a snapshot contains the directory, because
nothing else would look at it.

`./check` passes `tools/gitleaks.toml` to Gitleaks by name, so a
`.gitleaks.toml` at the repository root and `GITLEAKS_CONFIG` in the
environment have no effect on the gate. The history scan on pull requests
takes no `--config` and would still read either. It is left that way so
that the path skipped here stays scanned in history, where a file under
`.claude/worktrees/` can only be one that was committed. Keep the
repository free of a root `.gitleaks.toml`, or the two scans will apply
different rules.

### Long files

`gitleaks dir` reads a file 100,000 bytes at a time, runs on to the next
blank line and cuts after 25,000 more bytes without one. It reports no
match that crosses a cut. With 20,000 synthetic tokens on a line each in
one file of 940,000 bytes, Gitleaks 8.30.1 left out 25. A value cut after
enough characters can still be reported as a shorter one by a general rule.

After the directory scan, [`tools/long_files.py`](../tools/long_files.py)
copies every file over 100,000 bytes to a temporary directory in parts of
80,000 bytes that start 40,000 bytes apart, and scans the copies with the
same configuration. A match of up to 40,000 bytes is whole in one of them.
Each copy starts with 100,000 newlines, so Gitleaks reads the part whole in
its second read and never judges the type of the file by the first bytes
of a part. A long file is scanned in parts even where the directory scan
skips it as an executable, document or archive. The copies take about four
and a half times the space of the files. They are removed when the script
ends, including on an interrupt, a hangup or a termination signal.

The script walks the directory being checked, so it reads untracked files
in a checkout and everything in a snapshot. It leaves out symlinks,
directories called `.git`, `.cache` and `__pycache__`, and
`.claude/worktrees/` at the root, as the whitespace check does. It lists
the files before it makes its temporary directory, so a `TMPDIR` inside
the checkout is not copied.

A directory or a long file the script cannot read stops the gate with
status 2, although the directory scan passes over it.

A part of `notes/long.txt` is stored as `40000/notes/long.txt`: the byte
offset of the part, then the file's path. An allowlist that matches the
end of a path or a directory anywhere in it therefore applies to the
parts, as the image paths in Gitleaks' default configuration do. One
anchored at the start of a path does not, which is why the script names
the worktree directory itself. A `.gitleaksignore` entry for the file
does not cover its parts.

For each finding the script prints the file, the line in that file and the
rule, once, and none of the text. It exits 1 for findings and 2 when the
scan could not run, with the reason. A part's path is a few characters
longer than the file's. A file whose own path is within those few
characters of the system's limit fails the gate by name.

## Pull requests

The [GitHub Actions workflow](../.github/workflows/check.yml) runs only
on `pull_request`. It installs the pinned tools, scans the commits between
the base and head with Gitleaks and runs `./check` on the proposed merge.
The history scan can catch a secret added in one commit and removed later.
It reads each commit's changes from Git and not the files, and it reported
all 20,000 tokens of the 940,000 byte file [above](#long-files) when one
commit added that file. It has not been measured with other kinds of change.

Updating an open pull request starts a new run on GitHub and cancels any
superseded run. Local pushes never wait for these checks.

## What the tests cover

- [Hook tests](../tests/test_hooks.py) use disposable repositories to check
  installation, partial staging, checkout attributes, deletions and failures.
  The gate tests in the same file commit a copy of the toolkit, add a
  worktree under `.claude/worktrees/` and run the real `./check` in both,
  with the hook, interactive, live check, command and prompt suites emptied in
  the copy. From outside a clone whose name ends in two newlines, the
  tests source `shell.sh`, register and run a journal command, and call
  `setup` and `check` by their full paths.
  A synthetic token, an unused import and trailing whitespace pass when they
  sit in the worktree directory of the tree being checked. Each one fails
  the gate from inside the worktree, in a directory of the same name deeper
  in the tree and elsewhere under `.claude/`. Each of them added to the
  index under the skipped directory fails a hand-run gate, and a commit
  through the real hook is refused. The [repository checks](../tests/test_repository.py)
  also find an index entry that spells the directory in another case.
  A file with no blank line holds a token across byte 125,000, where the
  directory scan cuts. That scan alone must pass it. The gate must fail on
  it in the copy, in the worktree and in a directory named like the skipped
  one, pass it in the skipped directory, and refuse it through the real hook.
  Without the gate, the parts of a file of 20,000 tokens must report every
  one where the directory scan does not. One full part scanned alone must
  report every token in it, which fails if Gitleaks cuts the part. Parts
  that begin with the first bytes of an executable, a PDF and a ZIP archive
  must still report a token that only they hold whole. The parts of random
  files are compared with the files for length, overlap, cover and the
  lines counted before each. A walk checks which directories and links are
  left out and that files named like a skipped directory are kept. The
  script itself must print the file, real line and rule of each finding
  once, pass with no long file, and exit 2 without naming a finding for a
  missing configuration and a scanner that dies. It must scan a file at a
  path of 803 characters, fail by name for one at the longest path the
  system takes, ignore its own temporary directory inside the tree, and
  leave no copies after `SIGTERM`, `SIGHUP` and `SIGINT`.
- The [interactive test](../tests/test_interactive.py) starts Bash on a
  pseudo-terminal with an empty home directory and a disposable `--rcfile`.
  The file sets a `PROMPT_COMMAND`, sources `shell.sh` and registers two Git
  journals with `--prompt` after a refresh has written their caches under
  that home directory, which has no `XDG_CACHE_HOME`. The
  test types commands at four prompts. Each prompt must follow a run of the
  earlier hook and show both badges in registration order, and each journal
  command must print its own journal's `NOW.md`. One journal gains a task
  and a fresh cache between two prompts, and the later prompts must show
  the new count. Every read has a deadline. If the shell is still running
  when the test ends, the test kills it and the command it is waiting for.
  A second session uses an xterm-style terminal and a coloured two-line
  prompt. It verifies first-line spacing, colour resets and the submitted
  text after recalling a wrapped command, resizing from 80 to 48 columns
  and editing it. A fresh zero leaves no padding. The gate checks the PTY
  byte stream and command results. It does not emulate screen reflow.
- [Command tests](../test_quire.py) create temporary Git journals and check
  command names, journal isolation, agent dispatch, inbox edits, unrelated
  staged files and separate prompt caches outside the journals. Two simultaneous captures meet
  at the journal lock. A rejecting Git hook and a signal during the commit
  both leave the inbox as it was and the next capture working. Captures are
  refused on a detached HEAD, during a merge, rebase, cherry-pick or revert,
  and for a symlinked or read-only inbox. The tests also check the inbox
  file mode, today's heading below a later date and CRLF inboxes.
  Captures on standard input keep shell syntax literal and are refused
  when empty, blank, longer than one line or holding a carriage return or
  NUL byte. A line at the length limit is captured, and longer input,
  including 3 MB with no newline, is refused within the test's timeout. A
  closed standard input gets a usage refusal. A pseudo-terminal checks the
  usage message. One test runs the
  capture command from `JOURNAL.md` as written, with a thought full of
  shell syntax.
  Synthetic tokens exercise capture rejection, partial commits, staged
  changes and commit messages. The tests also check hook conflicts,
  inherited Git paths and scanner failures. A copy of the toolkit is
  protected with, then renamed and later stripped of its hooks. Commits
  must be blocked each time, the dispatcher must warn and still run, and
  protect from the new location must restore the checks. Journals set up
  through `core.hooksPath` are taken over from this toolkit, another
  checkout and a missing one. Hook paths that are not Quire's, or are set
  outside the journal, are refused, as are a symlinked hook, a value from
  an included configuration file and a stand-in Git that rejects
  `--show-scope`. A repeated protect must change no file. After protect, a
  hooks path and a toolkit path in the user's configuration must leave
  commits blocked. So must Git run with only `GIT_DIR` from another
  directory, with another work tree, from inside `.git`, from a
  subdirectory and in a linked working tree. A moved journal, a copied
  one, a relative or unset hooks path, a working tree's own hooks path, a
  later `include`, and edited, non-executable or deleted copies must each
  be reported by the dispatcher and refused by a capture, then repaired or
  refused by protect. A stand-in Git that hides a setting checks that
  protect fails when Git still uses other hooks. `journal_protection` is
  run in an ordinary journal, in one with a newline inside its directory
  name and in one whose name ends with a newline. Each must give the same
  status at every step, under the first `bash` on `PATH` and under
  `/bin/bash` where that exists, which is Bash 3.2 on macOS. A hooks path
  whose value ends in one or two newlines, beside a directory of the same
  name without them, must be reported as missing with the value printed
  whole. With `set -u` and a `read` that never runs, and with a stand-in
  Git that answers `rev-parse` with nothing, the function must report
  nothing and return 0. No test takes away the file descriptors that
  the two reads need. A protected
  journal with a newline in its name must draw no warning, block a commit
  that holds a token and take a capture, and must be reported once a hook
  is deleted. In a journal whose directory name ends in two newlines,
  `protect` must enable the checks and store the full hooks path, a commit
  that holds a token must be blocked and a capture must be committed. A
  directory of the same name without the newlines, and one inside that
  journal, must each be refused by `protect` and `dump` as not a journal
  root. So must a stand-in Git that leaves the final newline off its
  answer to `--show-toplevel`, or that prints a whole line and then
  fails. `protect` must stop the same way for `--git-common-dir`, changing
  nothing, and for `--git-path hooks` must not report the checks as
  enabled. In a linked working tree of a bare
  repository whose name ends in two newlines, `protect` must install the
  hooks in that repository and store their full path, with no directory
  made beside it, and a commit that holds a token must be blocked and a
  capture committed. A hooks directory that links to a directory whose
  name ends in a newline must be stored by the path of its target. A
  command that `quire_add` registers for a journal whose name ends in two
  newlines must run `now`, `todo`, `dump` and `protect` there. With
  `--prompt` the worker refuses that path, so no badge shows until a
  worker has been started through a symlink to the journal, after which
  the badge must show in the link and in the directory. These scenarios
  run under the first `bash` on `PATH` only. A plain
  folder inside a
  journal must not be checked as that journal. They try to switch the checks
  off with a journal's `.gitleaksignore`, `.gitleaks.toml` and
  `gitleaks:allow` comments, and to hide a token behind a binary file
  signature, colour settings, `-diff` and `binary` attributes, NUL bytes
  and paths on Gitleaks' default allowlist. They place tokens in file names
  and symlink targets, and cover a first commit, deletions, renames, files
  with an older match, several hundred staged files, neighbouring files and
  a staged object that cannot be read.
  A stand-in scanner on `PATH` runs the real Gitleaks and also writes each
  run's findings to a file. With it the tests fill a staged file, a one-line
  file, a NUL-separated file, a commit message and a capture with tokens,
  about 100 kB each with no blank line, and expect the run that reads parts
  to report every token. Wherever the scanner ends a piece in such a run,
  it ends inside a token. Another file holds 80 key blocks with a blank
  line after the headers and expects every key whole. Twelve key blocks of
  10 to 20 kB between paragraphs, and a label with blank lines before its
  value, must block through the run that reads the input unchanged.
  Key blocks of 60,000 bytes after 60 kB of text and 20,000 bytes after
  90 kB, with no blank line in the file, must block as a staged file and
  as a commit message, with the opening line reported by both runs. Each
  form of opening line must block alone, inside a sentence, in the
  one-line form of a JSON key file and in lower and mixed case, while
  public keys, certificates and a closing line pass. A short key must still be reported whole by both
  runs.
  A scanner that only records its input checks the two streams without
  Gitleaks, for random bytes, notes in paragraphs and one long line. The
  first must equal the input. In the second no stretch may go 25,000 bytes
  without a blank line, each part must repeat the last 8,000 bytes before
  it, the parts must cover the input, and parts of short lines must start
  and end at line breaks. Stand-in scanners that report, fail, die or stop
  reading in one run only check that either run can block and that both
  must finish. A `perl` that fails must block captures and commits with a
  message that names Perl.
  Registration tests cover taken and unsafe names, a `--watch` with no
  interpreter under `HOME` and `cd` and `pwd` wrapped by functions or
  aliases. Where `/bin/bash` is older than 5.1, as on macOS, one test
  sources both shell helpers with it and expects a refusal that defines
  nothing. It skips elsewhere. Another runs each file's version check
  against stand-in version numbers on any Bash.
  Project directories named like options, awk assignments and backslash
  escapes must list and pick under their own names without running
  anything. That test repeats with `gsed` and `gawk` where the default
  tools are not GNU, and reports a skip when it finds no GNU sed.
  The `todo` tests cover each rule of the compact output, `--all` against
  the whole files, the argument forms, carriage returns, bytes outside
  UTF-8, project names with a dash, a space and a newline, fences that
  are never closed, 20,000 of them in one file within a time limit, and
  a file that cannot be read. One test builds 300
  small files from a fixed seed and checks that every open item is
  printed and that the output is lines of the file in order.
- [Prompt tests](../prompt/test_prompt.py) exercise configuration installation,
  badge order and visibility, logical paths, wrapped `cd`, existing prompt hooks, rendering
  without external commands, malformed data and stale tracker counts.
  Hooks that assign `PS1` before and after the badge hook check that the
  prefix returns once and that the user's own placement is kept. Oversized
  caches check the row and line limits and an unterminated last line.
  Badge colours are checked for each state, for the default and chosen
  codes and for values that must leave the badges plain. Separate check
  tests cover invalid metadata, label collisions, local visibility, stale
  and failed results, colours, alignment and priority when space is short.
  Editing presentation must preserve approvals, results and poll deadlines.
  Both scheduled and manual refreshes must publish compatible cache fields.
  Disposable journal scripts exercise periodic check approval, revocation,
  literal arguments, daily and weekly deadlines across restarts, catch-up,
  malformed and oversized results, timeouts and manual refresh during a
  watch. The tests check visibility, colour, invalid tokens and preservation
  of unrelated tracker results. No actual external services are used.
  The `unchecked` mark is tested in journals set up by the real `protect`,
  which needs Gitleaks: a renamed journal, each installed hook deleted,
  edited and made non-executable, a hooks path in a working tree's own
  configuration and in an included file, and a journal from an earlier
  version whose hooks directory has gone. Each repair must clear the mark
  on the next refresh. Blocked commits, a path inside the journal and
  `git = false` must leave the badge unmarked. So must a protected
  journal with a newline in its directory name, configured through a
  symlink, until one of its hooks is deleted. A journal whose directory
  name ends in two newlines, configured through a symlink, must show its
  commit age and its dirty mark, and a directory of the same name without
  the newlines must get no Git state. A `GIT_DIR`, a `BASH_ENV`
  file and exported `git` and `source` functions in the worker's
  environment must not remove the mark. A missing helper, a missing Bash,
  an unknown status and a Git read that timed out must each be reported
  once, also when the check works on alternate cycles or two reasons take
  turns, with recovery reported after three working cycles in a row. An
  in-process watcher must write the reason to its log once in three
  cycles, and a one-time refresh must print it. A stand-in Git that
  answers nothing must cost one time limit, start no check and be gone
  afterwards. One that hangs only on the check's question must be gone
  after the check times out, and after `SIGTERM` and `SIGHUP` to a
  one-time refresh, which must still die of the signal. In the test
  process, a handler set before the check must be back after it, an
  ignored `SIGHUP` must stay ignored during it, a `SIGTERM` delivered as
  the handler is set must reach the earlier handler once, and the check
  must run from a second thread. Git reads slower than one limit
  must leave the mark in place. A failing `protect`, as without Gitleaks,
  fails these tests with its own message. These tests wait on real time
  limits of one to two seconds, and none covers `SIGKILL`.
  The cache field is checked behind a resolved path, behind the
  placeholder and at the length limit, and the reader against other
  values and rows from before the field. The mark is not tested through a
  detached worker or from a linked working tree.
  Two Bash shells register the same journals with `--watch`. Detached
  workers refresh local counts every second during the test. It checks
  badge order, duplicate launches, shell exit and independent stop and
  restart. Each worker must lead its own session with `/dev/null` on its
  standard streams, and the launcher runs with a `setsid` that fails.
  A shell without registrations runs `quire_watchers` from `/` against
  two workers and a duplicate launch through a symlink. Paths with spaces
  and newlines must each take one row. A different cache home stays empty.
  Killing the workers must remove both rows even with a busy refresh lock.
  A symlink and a FIFO in place of the watcher record are ignored.
  Simulated `ps` output checks the memory conversion and a missing
  `ps` must leave the PID and journal visible. A worker that recreates
  its cache must publish a locked record again. A failed write with
  the file size limit set to zero must leave no temporary files.
  A second test keeps two shells open on a worker with a short idle
  limit. The worker must outlast the first shell and exit after the
  second. The identity tests use real processes on Linux and macOS: a
  marker with another start time, a PID too large to exist, a zombie, a
  reader with another locale and time zone, and three processes started
  within a fraction of a second. Through the real launcher, a symlinked
  cache and a read-only cache that already holds its lock files must
  each print the reason, return 1 from `quire_prompt_enable` and 3 from
  `quire_add`, and start nothing. The read-only case is left out when the
  suite runs as root. A `quire.toml` that does not load must be named in
  the terminal while the worker starts and refreshes after a repair. A
  file with two invalid sections must have both listed in the terminal
  and in the detached worker's log while the valid section is refreshed. A
  launch must return while another process holds both cache locks.
  Diagnostics distinguish malformed configuration from an active watcher
  and a free cache. Disposable Git journals exercise commit ages, dirty
  marks, attention mode, capture resets and the per-badge opt-out. Tests
  cover seven-field caches, invalid Git fields that drop only the marks,
  and commit times outside the range the worker writes.
  A `local` badge is refreshed, registered and entered through a symlink
  and through its target in all eight combinations, and through a second
  symlink that must not match. Further tests cover a configured
  subdirectory under the registered name, a directory beside the
  registered one that shares the start of its name, registered directories
  named with `*`, `?` and `[`, and three journals registered together with
  two behind symlinks. The worker must leave out a resolved path with a
  tab, one the cache file cannot encode and one that would reach the line
  limit counted in bytes. A configured path with a NUL must make its
  section invalid: named by a one-time refresh and by `--diagnose`, which
  return 3, logged once by a running worker and never written, while the
  other row is refreshed. Nine kinds of invalid section in one file must
  each be listed with its reason by a one-time refresh and by
  `--diagnose`, with and without the lock held, with status 3 and only
  the valid row written. A file whose sections are all invalid must be
  written empty. A line that is not TOML, a label defined twice, and a
  setting or an array outside a section must each fail the whole file
  with status 2 and write nothing, while a dotted key and an inline table
  above the first header must load as sections. A false or empty `issues`
  of six types must load with no tracker, and a `counts` path that is a
  directory must give status 1, not 3. A file with 53 invalid sections,
  one under a 3,000-character label, must be reported in 21 short lines
  and one short log line. An in-process watcher with a mocked
  Todoist follows one section through an edit: a second tracker beside
  the first, a line that is not TOML, an invalid filter name, the
  original text and a changed filter. The section must lose its row and
  cause no call while invalid, the other row must stay fresh, the
  unfinished line must pause both, the original text must bring the row
  back without a call, and the changed filter must be asked once. In
  a second watcher, a section removed from the file or switched off, and
  then put back, must be asked again. The
  log must hold one line for each change. A label that is not valid is
  shown in ASCII, cut short, and counted in the log instead of named. No
  test covers a `~user` path for a user that does not exist. An entry
  whose own path cannot be
  encoded must be left out, not have its tracker polled, be named on
  standard error by a one-time refresh and by `--diagnose`, with and
  without the lock held and with status 3, be logged by a watcher once
  for each change, and leave the other rows written. Twenty-five such
  entries must be reported in 21 lines, with a 3,000-character label cut
  to 40 and a path of over 3,000 characters cut to its last 200. With
  25 such entries, an invalid section and a usable one, the launcher
  must print both warnings and return 0. The detached worker must log
  the first 20 labels cut to 40 characters and the number left over on
  one line without paths, and refresh the usable section. A file
  with an invalid section and an unencodable entry must give both
  messages and status 3, both messages and status 2 when the cache is
  unusable, and status 2 alone once it does not load. A resolving call
  that raises must cost only the tenth field. One test builds the entry in Python and one runs the
  worker in an ASCII locale on a directory with an accented name. A third
  makes a directory with a name that is not UTF-8 and is skipped where the
  file system refuses it, as on macOS, so only Linux runs it. Reader
  tests cover rows with a malformed tenth field or fields after it, paths
  that look like patterns or commands, and the line limit from nine fields
  up.
  The suite simulates idle expiry, configuration edits and recovery.
  A disposable worker replaces its own process to test source upgrades,
  lock continuity and a stop request during startup. Copies of `refresh.py`
  cut at every line, and inside its last line, must not be run, nor a file
  whose last line only ends with the closing marker. A refused copy is
  logged once per distinct file. A detached
  worker given a copy that stops before the call of `main()` keeps
  refreshing and later restarts into the complete file.
  Stored tracker counts are checked across a restart, at both ends of the
  age limit, for when they are written and first read, after a changed filter, tracker type or Asana path, and against
  malformed, oversized and non-regular state files. Asana times are read as
  Unix seconds, with a UTC offset and in local time at both occurrences of
  01:30 on 2026-11-01 in `America/New_York`. That test skips when the host
  has no data for the zone.
  A watcher meets a failing row and a failed cache write, then recovers,
  and the log is checked for the exception type without its message.
  Removing the cache is tested in one process, where the watcher recreates
  it and later yields to a lock holder, and with two detached workers, of
  which one must remain. A cache directory that is a symlink, a file or
  writable by its group, a `quire` directory that is a symlink or writable
  by others, a cache home that is a file and one that is a symlink to
  nothing are refused in every mode with a reason in words. A
  foreign owner is simulated at each of the three levels, and what the
  worker creates must have mode 0700. A FIFO, a device and an oversized file each
  give `?` within a timeout, and form feeds, carriage returns and U+2028 do
  not split lines. A committed Git journal gains no file from a refresh
  and stays clean, ignored files included.
  Every test gets a cache home of its own through `XDG_CACHE_HOME`, and
  the suite starts with that variable naming a path under `/dev/null`, so
  a test that forgot would fail before it reached the real `~/.cache`.
  The tests find cache directories with a helper that hashes the resolved
  path itself. Bash and the worker must name the same directory for paths
  with spaces, a leading dash, a newline, a tab, pattern and command
  characters, an accent, a 200-character name and a path over 600
  characters, in a C and a UTF-8 locale, with `sha256sum` alone and with
  `shasum` alone where each is installed, and for a raw string that is not
  UTF-8. A symlink, a trailing slash and relative spellings must reach
  the target's cache, and five journals, one inside another, must each
  write their own. A journal that holds an earlier version's
  `.cache/quire`, with a `counts` file, a stop file and a stored tracker
  count, and a `.cache/asana`, must show no badge before a refresh, none
  of that data after one, and be left byte for byte as it was by a
  refresh, a watcher and `--diagnose`, which must name the cache and
  mention the leftovers. A shell holding only the arrays an earlier
  `prompt.sh` filled must show nothing until it registers again. A worker
  resumed with a lock in the journal's old directory must exit 0, log
  why and leave the new lock free. `XDG_CACHE_HOME` is tried absolute,
  with a trailing slash, unset, empty and in three relative forms, and a
  missing, empty or relative `HOME` must stop registration and every
  worker mode. A shell must keep reading the cache home it registered
  with. The reader must ignore a `counts` that is a symlink, a cache
  directory that is one and an unreadable file. A watcher whose journal
  symlink is pointed elsewhere must exit without writing to the other
  journal's cache. Tests that render with an empty `PATH` empty it
  after registration, and the launcher test keeps a `PATH` that holds the
  digest command alone.
  `quire_prompt_cache`, registration and the worker must name one cache
  for a path that leaves a symlink through `..`, and a name ending in a
  newline must keep it. A `sha256sum` that fails, prints a usage line or
  prints capitals must leave the name to `shasum`, and functions called
  `printf`, `sha256sum` and `shasum` must change nothing. `refresh.py .`
  followed by registering `.` must show the badge from a directory
  entered by its own name, through a symlink and, where the file system
  ignores case, under another case. There, six spellings of one journal
  must name one cache in Bash and in the worker, the one its on-disk
  path named before; a refresh under each of four must show a `local`
  badge in a shell registered under each other; and a directory that can
  be entered but not listed must be named alike by both. Both sides must
  go back to the given spelling when told the system is not macOS. Those
  parts are skipped elsewhere, so the pull request run on Linux does not
  reach them. They were also run once on a case-sensitive APFS volume,
  where they skip and the rest of the suite passes. The reader must
  also ignore a `quire` directory that is a symlink. With a simulated
  other owner the worker must create no cache home, and a cache directory
  made first under `umask 002` must be accepted when made as the guide
  says and refused when made with `mkdir -p -m 700`.
  The `journal` record must hold the exact bytes of the path for names
  with a newline inside and at the end, spaces, a tab, an accent and,
  where the file system allows, bytes that are not UTF-8, hash to the
  directory's name, have mode 0600, stay untouched when unchanged and be
  replaced when damaged, empty, a FIFO, a symlink or readable by others,
  without writing through the link. `--stale-caches` is run in two locales over a cache
  home that holds one journal in use, five stale ones and each kind of
  entry it cannot judge, among them a symlink to a directory that would
  be stale if followed. Its output must match line for line, and the
  cache home, the symlink's target and the live journal must be
  unchanged afterwards, modification times and inode numbers included.
  It must create nothing under a missing cache home, exit with 2 for a
  `quire` that is a symlink, a file or writable by others, for a cache
  home that is or lies under a file or a dangling symlink, where the
  worker must refuse the same value, for a missing `HOME` and when given
  a directory or another mode. With a temporary directory standing in
  for `/Volumes` and mount points simulated, a missing journal must be
  `unknown` unless a volume is mounted between that directory and the
  journal. No test detaches a real volume. A function named `/bin/pwd`
  must not change the cache Bash names, which only the macOS run
  exercises.

## What the gate cannot see

The suites use a stub agent and simulated tracker data. They cannot confirm
live authentication, tracker permissions or an interactive agent's behavior.
The watcher test shortens the refresh interval and uses local counts only.
The interactive test reads a startup file written for it, with `TERM=dumb`
and `--prompt`. It does not read your own startup files or anything they
load, such as a prompt theme, and it does not start a watcher. A Bash
built to read a system-wide file such as `/etc/bash.bashrc` reads it before
the test's file. No test has an agent read `JOURNAL.md` and choose the
capture command itself. The suite runs with the installed Git only, so the
Git 2.26 requirement of protect is tested with a stand-in and not with an
older Git. Each system runs only its own way of reading a process start
time, so the pull request run on Linux never reaches the macOS code and a
local run on macOS never reaches `/proc`. No test puts a `counts` file
owned by another user where the prompt reads, which needs a second
account, or on Linux reaches a directory with case folding. The tests
of two spellings need a file system that ignores case, which the default
macOS volume is and the pull request run is not. Only the worker's
side of a foreign owner is simulated. On Linux no test
runs the shell helpers under a real Bash older than 5.1. The secret tests
use one token format and the installed Gitleaks. The long-run tests cannot
choose where the scanner's reads end. They rely on tokens filling the run.
The stream test checks the parts against the 25,000 byte limit measured for
Gitleaks 8.30.1 and cannot tell whether another version cuts elsewhere. No
test covers a match longer than 8,000 bytes inside a long run without blank
lines, which either run can miss, for any rule but the one for the opening
line of a private key block. The gate's own scan uses the bundled rules
only, so a tracked file gets no such rule.

In the gate, the scan of long files in parts depends on Gitleaks reading
100,000 bytes at a time, as the pinned 8.30.1 does. The test that scans
one part alone fails when the part is cut, which it was with half the
newlines before it. It has not been run against a Gitleaks that reads
another length. A match longer than 40,000 bytes in a file over 100,000
bytes can cross both a cut and the end of every part. A long file in a
directory called `.cache` or `__pycache__` is only scanned whole, which
includes one forced into the index there. The history scan was measured by
hand for one added file and has no test.

Use disposable journals for additional checks. For example, after changing
watcher startup, try the [registration loop](../README.md#choose-which-badges-to-show)
with local counts only, then [stop the workers](../prompt/README.md#refresh-and-stop).

## The live check

[`tools/live_check.py`](../tools/live_check.py) runs the real `td`, `gh`
and agent once against a disposable journal and prints what each
returned. `./check` never runs it. Run it by hand, from any directory,
after a change to the tracker reads, the prompt or the agent commands,
and record the result [below](#last-live-result).

    ~/.venv/default/bin/python -B tools/live_check.py \
        --todoist 'A saved filter' --issues owner/repo \
        --asana "$(quire_prompt_cache ~/garden)/asana" \
        --start-agent --agent claude

Every option can be left out.

| Option | What it selects | Without it |
| --- | --- | --- |
| `--todoist FILTER` | A saved Todoist filter, as in `quire.toml`. | Lists the inbox with `td inbox --all --json`, which proves the session and the parsing. The badge check is skipped, because the worker's read needs a filter name. |
| `--issues OWNER/REPO` | A GitHub repository, as in `quire.toml`. | Searches the public `cli/cli` for open issues assigned to you, which is usually none. |
| `--asana FILE` | The file another program keeps for a journal: `asana` in the directory that `quire_prompt_cache DIRECTORY` prints. | Both Asana checks are skipped. Quire sends nothing to Asana. |
| `--start-agent` | Starts the agent. A real agent can cost money. | The agent is looked up on `PATH` and not started. |
| `--agent PROGRAM` | The agent to start. | `$QUIRE_AGENT`, or `codex`. |
| `--action triage` or `morning` | The command the agent is started through. | `triage`. |
| `--agent-seconds N` | How long to wait for the agent's first output. | 30. |
| `--exit-seconds N` | How long the agent has to exit after `SIGTERM` before `SIGKILL`. | 10. |

### What it runs

The check is read-only against the trackers. It holds the worker's two
reads, `td filter view NAME --all --json` and
`gh api -X GET search/issues -f q=... -f per_page=1`, and starts a
tracker command in one place, which refuses any other form. Each tool is
also asked for its version. No task, issue or comment is created,
changed or closed.

The [worker](../prompt/refresh.py) runs once as its own process for the
badge checks. It finds `td` and `gh` through two guard scripts the check
puts first on its `PATH`. Each passes on the exact command the check has
just run itself and answers anything else with status 97, so a worker
changed to ask for something else reaches no tracker and its badge shows
`?`. Each tracker is therefore asked twice, once by the check and once
by the worker, and both times it is the same read.

The check also loads the worker's code into its own process, to count
an answer and to read the Asana file. While that code is loaded and
called, `PATH` names no directory, so a program it starts by name is not
found, whichever way it is started. Its query function and its
`subprocess` module refuse outright, and the check then fails. A program
started by its full path is not stopped, there or in the worker's run.

A check whose directory would hold a colon or a newline, as under such a
`TMPDIR`, exits 2 before it runs anything, because `PATH` cannot name
the guard directory.

- `todoist read` and `github read` run the read with the worker's time
  limit of 15 seconds and count the answer with the worker's own code.
- `asana file` copies the file you name into the disposable journal and
  reads it as the worker does. The original is only read.
- The three `badge` checks write a `quire.toml` with one entry for each
  read that passed, run the worker once, load `shell.sh` in a new Bash,
  register the journal with `--prompt` and compare each badge in
  `QUIRE_PROMPT` with the count from the read. A count of zero shows no
  tracker badge, so name a filter or repository with something in it to
  see a count rendered.
- `agent start` runs `bin/quire JOURNAL triage` on a pseudo-terminal from
  another directory. `QUIRE_AGENT` names a small Bash script the check
  writes, which records its arguments, its directory and the directory
  Quire came from, prints a line to mark where the agent's output begins
  and then replaces itself with the agent, given the same arguments. The
  check waits for the agent's first output, lets it run two more seconds
  and sends `SIGTERM` to its process group. If the agent is still
  running ten seconds later, `SIGKILL` follows and the check fails. It
  passes when the agent got the one argument, started in the journal
  that Quire changed into, wrote to the terminal and exited. The
  journal's `AGENTS.md` and `CLAUDE.md` tell the agent to answer `ready`
  and do nothing else.

An interrupted check ends the agent too. On `SIGINT`, `SIGTERM` or
`SIGHUP` it sends `SIGTERM` and, a second later, `SIGKILL` to the
agent's process group, prints the summary with the checks it did not
reach and exits with 128 plus the signal number.

It prints statuses, counts, exit codes, versions, sizes and timings. It
never prints a title, the filter or repository you named, or any other
output of the tools. An answer that does not parse is described by its
length, its line count and the kind of JSON value it holds. Of the error
codes `td` prints, only the three for a missing session and the one for
a missing filter are named. The output is meant to be pasted into this
guide as it is.

Everything is written under one new directory in `TMPDIR`, which the
summary names and which the check leaves in place: the journal, a home
directory for Git and the prompt, the tools' cache and state
directories, the guard scripts and the agent's recording script. Some of
those files hold what the output withholds. `quire.toml` and the guard
scripts name the filter and repository, the copy of the Asana file is
your file, and the worker's stored counts carry a hash of each setting.
The check removes all of them as soon as the badges are compared, before
an agent starts in the journal, and again when it ends or is
interrupted. The summary says so, or lists any it could not remove. What
stays is the sample journal, the worker's cache with its counts, the
empty guard directory and what the tools wrote for themselves.

The worker, the Bash that draws the prompt and the worker's code in the
check's process all get the same `XDG_CACHE_HOME`, `xdg/cache` in the
new directory. Quire's cache for the journal is therefore
`xdg/cache/quire/NAME` there, named by the worker's own rule, beside the
caches `td` and `gh` keep, and nothing is read from or written to your
own cache home. The Asana copy goes into that directory, which the check
makes for you alone, as the worker requires.

`td` and `gh` keep your own `HOME`. On macOS both keep their token in
the Keychain, which is found through `HOME`: with another `HOME`, `td`
8.0.2 reported that no default keychain could be found and `gh` 2.108.0
got HTTP 422 for the search. They get `XDG_CACHE_HOME` and
`XDG_STATE_HOME` inside the new directory, where those two versions each
left one file under the state directory. The agent runs in your own
environment unchanged and keeps its session records wherever it usually
does.

### Reading the result

Each check ends as `passed`, `failed` with a reason, or `skipped` with
what to do about it. A tool that is not on `PATH` or not signed in is
skipped, and the other checks still run. The exit status is 0 when
nothing failed and 1 when a check failed, so a run with skips can exit
0. The summary then says `Not a full pass` and lists what was skipped.
Status 2 means the journal could not be made, in which case the message
names the directory already made, or the check stopped on an error of
its own, which the summary names by kind and place. A full
pass ends like this, with all seven checks passed:

    Result: 7 passed, 0 failed, 0 skipped.
    A full pass: every check ran and passed.

A full pass needs `--todoist`, `--asana` and `--start-agent`.

### What it does not cover

- Anything after the agent starts. It is ended two seconds after its
  first output, which can be before it has sent a request and, in a
  folder it has not seen, while it is still asking whether to trust the
  folder. Whether it reads `JOURNAL.md`, proposes homes for inbox items,
  waits for agreement or commits is not checked.
- The agent started directly by `bin/quire`. The recording script sits
  between the two and starts the agent with the same arguments, directory
  and environment.
- A process the agent moves into a session of its own. The signals go to
  the agent's process group and to nothing else, so that the check can
  never end a process it did not start. Such a process outlives the
  check.
- A worker that reaches a tracker without looking up `td` or `gh` on
  `PATH`, for example through a full path or a library. The guards only
  stand in front of those two names, and the empty `PATH` in the check's
  own process only stops programs started by name.
- A watcher. The worker runs once, in the foreground, so the ten-minute
  polling, the stored count after a restart and a tracker that fails
  after it has answered are left to the suites.
- The program that writes the Asana file, and any request to Asana.
- Write access to a tracker, which Quire never uses.
- Linux. The check has been run on macOS only, where the tools keep
  their tokens in the Keychain.
- Other versions of the tools. A signed-out session is recognised by the
  messages of `td` 8.0.2 and `gh` 2.108.0. Another wording is reported as
  `failed` with the exit status.

### Tests of the check

The [live check tests](../tests/test_live_check.py) run in the gate.
They run the script with stand-ins for `td`, `gh` and the agent as the
only tools on `PATH` besides Bash, Git, `dirname` and `sha256sum` or
`shasum`, and with an empty home directory. The tests that call the script's functions in their own
process replace `PATH` for that process too, so no test can reach an
installed `td` or `gh`.

Titles planted in the stand-ins' answers and error messages, the filter
and repository names, an error code `td` is not known to print and the
home directory must never appear in the output, and no run may print a
traceback. The home directory, the test directory and the toolkit's
`tools/` and `prompt/` must hold nothing new after a run, and `TMPDIR`
exactly one directory, in which no file holds the filter, the repository
or the contents of the Asana file. The stand-ins' logs must hold only
the version request and the worker's read, twice. A filter name with an
emoji, quotes, a backslash and a tab must reach the worker unchanged.

Missing and signed-out tools must be skipped with the command to run.
Answers that are not JSON, are incomplete, lack a task id, are nested
200,000 levels deep or give a count that is not a whole number from zero
up must fail with a description of their shape. A refused request, a
slow tool, a prompt that disagrees with the read and an unreadable Asana
file must fail. Without Git the script must exit 2 and name its
directory.

The commands the script holds must equal what the worker's code hands to
its query function, and other commands must be refused where commands
are started. Worker code that asks its query function or `subprocess`
module for a program must be refused in the script's process, and code
that starts `td` through `os.system`, `os.spawnvp` or a function taken
from `subprocess` beforehand must not reach the stand-in. A `TMPDIR`
with a colon in its name must stop the script with status 2 and leave
nothing. The guard must pass on the
approved command, with a name full of shell syntax, and answer 97 to a
longer, shorter or different one. A copy of the toolkit whose worker
would add a task must fail the badge check with no such call in the
stand-in's log.

The agent must not be started without the flag. With it, a stand-in
that waits must receive the action in the journal, with Quire having
changed into it from the check's directory, and be gone afterwards. One
that exits with status 3 must fail, one that writes nothing must fail
although Quire's own warning reached the terminal before it, one that
exits with status 0 must pass, and one that ignores `SIGTERM` must be
killed and reported with signal 9. A check sent `SIGTERM`, `SIGHUP` or
`SIGINT` while an agent that ignores `SIGHUP` is running must leave no
agent, print the summary and the directory, name the check it did not
reach and exit with 128 plus the signal. A `SIGINT` during a tracker
read must do the same, and a `SIGTERM` during the worker's run must
also leave no `td` that the worker started. An error raised inside the script must leave the
summary, with the kind of error and none of its text.

No test covers a `SIGKILL` of the check itself, which leaves the agent
running, or a second signal while the first is being handled.

### Last live result

Fill in one row for each run and paste the output of the latest run
below the table. Leave the filter, repository and file names out.

| Date | Toolkit commit | System | Options used | Passed | Failed | Skipped | Run by |
| --- | --- | --- | --- | --- | --- | --- | --- |
|  |  |  |  |  |  |  |  |

Output of the latest run:

    (not yet run)
