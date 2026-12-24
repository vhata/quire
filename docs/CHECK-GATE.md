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
   files. Pull requests also get a history scan.
2. Check Bash syntax, run ShellCheck on the commands, journal hooks and shell helpers,
   and run Ruff on Python files.
3. Run [repository checks](../tests/test_repository.py) for whitespace,
   skill metadata, links and templates.
4. Run the [hook tests](../tests/test_hooks.py) in disposable Git repositories.
5. Run the command and prompt suites below. To investigate failures, use
   `~/.venv/default/bin/python -B test_quire.py -v` or
   `~/.venv/default/bin/python -B prompt/test_prompt.py -v`.

## Pull requests

The [GitHub Actions workflow](../.github/workflows/check.yml) runs only
on `pull_request`. It installs the pinned tools, scans the commits between
the base and head with Gitleaks and runs `./check` on the proposed merge.
The history scan can catch a secret added in one commit and removed later.

Updating an open pull request starts a new run on GitHub and cancels any
superseded run. Local pushes never wait for these checks.

## What the tests cover

- [Hook tests](../tests/test_hooks.py) use disposable repositories to check
  installation, partial staging, checkout attributes, deletions and failures.
- [Command tests](../test_quire.py) create temporary Git journals and check
  command names, journal isolation, agent dispatch, inbox edits, unrelated
  staged files and separate prompt caches. Two simultaneous captures meet
  at the journal lock. A rejecting Git hook and a signal during the commit
  both leave the inbox as it was and the next capture working. Captures are
  refused on a detached HEAD, during a merge, rebase, cherry-pick or revert,
  and for a symlinked or read-only inbox. The tests also check the inbox
  file mode, today's heading below a later date and CRLF inboxes.
  Synthetic tokens exercise capture rejection, partial commits, staged
  changes and commit messages. The tests also check hook conflicts,
  inherited Git paths and scanner failures. They try to switch the checks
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
  A scanner that only records its input checks the two streams without
  Gitleaks, for random bytes, notes in paragraphs and one long line. The
  first must equal the input. In the second no stretch may go 25,000 bytes
  without a blank line, each part must repeat the last 8,000 bytes before
  it, the parts must cover the input, and parts of short lines must start
  and end at line breaks. Stand-in scanners that report, fail, die or stop
  reading in one run only check that either run can block and that both
  must finish. A `perl` that fails must block captures and commits with a
  message that names Perl.
  Registration tests cover taken and unsafe names, a `--watch` with
  `setsid` missing from `PATH` and `cd` and `pwd` wrapped by functions or
  aliases. Where `/bin/bash` is older than 5.1, as on macOS, one test
  sources both shell helpers with it and expects a refusal that defines
  nothing. It skips elsewhere. Another runs each file's version check
  against stand-in version numbers on any Bash.
  Project directories named like options, awk assignments and backslash
  escapes must list and pick under their own names without running
  anything. That test repeats with `gsed` and `gawk` where the default
  tools are not GNU, and reports a skip when it finds no GNU sed.
- [Prompt tests](../prompt/test_prompt.py) exercise configuration installation,
  badge order and visibility, logical paths, wrapped `cd`, existing prompt hooks, rendering
  without external commands, malformed data and stale tracker counts.
  Hooks that assign `PS1` before and after the badge hook check that the
  prefix returns once and that the user's own placement is kept. Oversized
  caches check the row and line limits and an unterminated last line.
  Two Bash shells register the same journals with `--watch`. Detached
  workers refresh local counts every second during the test. It checks
  badge order, duplicate launches, shell exit and independent stop and
  restart. Linux checks real shell identities through `/proc` and launches
  with `setsid -f`. On other systems the test detaches workers with
  Python's `os.setsid()` and skips the Linux process identity test.
  Diagnostics distinguish malformed configuration from an active watcher
  and a free cache. Disposable Git journals exercise commit ages, dirty
  marks, attention mode, capture resets and the per-badge opt-out. Tests
  cover seven-field caches, invalid Git fields that drop only the marks,
  and commit times outside the range the worker writes.
  The suite simulates idle expiry, configuration edits and recovery.
  A disposable worker replaces its own process to test source upgrades,
  lock continuity and a stop request during startup.
  A watcher meets a failing row and a failed cache write, then recovers,
  and the log is checked for the exception type without its message.
  Removing the cache is tested in one process, where the watcher recreates
  it and later yields to a lock holder, and with two detached workers, of
  which one must remain. Symlinked, foreign and non-directory cache paths
  are refused in every mode. A FIFO, a device and an oversized file each
  give `?` within a timeout, and form feeds, carriage returns and U+2028 do
  not split lines. A committed Git journal with no `.gitignore` stays clean
  from the first refresh.

## What the gate cannot see

The suites use a stub agent and simulated tracker data. They cannot confirm
live authentication, tracker permissions or an interactive agent's behavior.
The watcher test shortens the refresh interval and uses local counts only.
It does not exercise a live terminal's startup files. On Linux no test
runs the shell helpers under a real Bash older than 5.1. The secret tests
use one token format and the installed Gitleaks. The long-run tests cannot
choose where the scanner's reads end. They rely on tokens filling the run.
The stream test checks the parts against the 25,000 byte limit measured for
Gitleaks 8.30.1 and cannot tell whether another version cuts elsewhere. No
test covers a match longer than 8,000 bytes inside a long run without blank
lines, which either run can miss. `gitleaks dir` in the gate itself reads
files in pieces too, and no test covers a tracked file long enough to be
cut.

Use disposable journals for additional checks. For example, after changing
watcher startup, try the [registration loop](../README.md#choose-which-badges-to-show)
with local counts only, then [stop the workers](../prompt/README.md#refresh-and-stop).
