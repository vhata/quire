# Developing Quire

This checkout supplies the commands, prompt and creation skill used by live
journals. Use a separate worktree to try other branches. The automatic commit
rules in [JOURNAL.md](JOURNAL.md) apply only to journal notes.

Read [README.md](README.md) for the public interface and the
[architecture guide](docs/ARCHITECTURE.md) for contracts and known rough
edges. Follow [TODO.md](TODO.md) for ready and blocked work. When an item
lands, remove it and include its ID in the commit message.

## Keep journals independent

- Keep shared code here. Journals own their notes, Git history, local
  instructions and optional `quire.toml`. Keep [the creation skill](new-quire/SKILL.md)
  in sync with changes to the journal layout.
- Commands registered by `quire_add` must work from any directory. Keep
  captures and commits in the selected journal and preserve unrelated edits.
- Render [prompt badges](prompt/README.md) from local caches using Bash
  builtins only. Keep directory scans and tracker calls in the refresh worker.

## Before committing

Run `./check` from the repository root before every toolkit commit. It must
pass. Install missing tools with `./tools/install-checks`. The optional
pre-commit hook checks the staged snapshot. Keep pushes free of local
checks. Use disposable Git journals and mock external trackers. Read the
[check gate](docs/CHECK-GATE.md) for coverage gaps and run any additional
checks your change needs.

On macOS, run the gate with `TMPDIR=/private/tmp`. Git resolves the
`/var` symlink in temporary worktree paths, so the hook tests need a
physical path to compare the tools directory with Git's working directory.

`./tools/install-checks` only supports Linux x86-64, and `~/.venv/default`
may have no `pip`. On macOS, install ShellCheck and Gitleaks with Homebrew,
then put the pinned Python tools where `./check` looks for them:

    uv pip install --python ~/.venv/default/bin/python \
        --target .cache/check-tools PyYAML==6.0.3 ruff==0.17.8

An older `ruff` elsewhere on `PATH` fails with an invalid `py314` target.

The scripts must run with the BSD tools on macOS as well as GNU ones. BSD
`sed` takes no `--` before its file. `git rev-parse --git-path hooks`
answers with the configured `core.hooksPath`, so use `--git-common-dir`
for a repository's own hooks directory. To test for a closed standard
input use `[[ -e /dev/fd/0 ]]`. The probe `{ : <&0; } 2> /dev/null`
succeeds on a closed descriptor (Bash 5.3 on macOS).

On a macOS volume that ignores case, Bash's `pwd -P` and Python's
`os.path.realpath` keep the case that was typed, also in POSIX mode.
`/bin/pwd -P` and `fcntl` `F_GETPATH` give the names stored on disk and
agree with each other. To test on a volume that tells case apart, make
one with `hdiutil create -size 20m -fs "Case-sensitive APFS"`, attach it
with `-nobrowse -mountpoint DIR`, point `TMPDIR` at it and detach it
afterwards.

To check Linux case folding, use a disposable ext4 image with the
`casefold` feature in a Linux guest. Set `chattr +F` on an empty directory
before creating the journal inside it. Unmount and remount the image
between trials, then enter the journal with a different spelling first.
Creating it warms the kernel's name cache and can hide the dependence
of `/bin/pwd -P` and `/proc/self/fd/N` on that first lookup.

`bash --norc -c` in a test still inherits an exported `PROMPT_COMMAND`
from the shell that runs the suite, so unset it in a script that prints
the hooks. The prompt suites must never reach the real `~/.cache`: give
every shell and worker a temporary `XDG_CACHE_HOME`, and an explicit
`HOME` where the variable is left out.

When testing a multi-line prompt on a pseudo-terminal, a resize can make
Readline redraw just the input row. Wait for both rows of a fresh prompt
and check the actual command output after editing recalled text. Bash
and tmux can leave old fragments on screen after resizing a wrapped line
even with a plain two-line prompt.

## Before a pull request is ready

- Work on one branch in its own worktree and open changes as draft pull
  requests. The description follows
  [the template](.github/pull_request_template.md): why, what changed,
  validation.
- Get a review from an agent or person who did not write the change. A
  coordinator's own commits need one too, including changes it makes to
  another author's branch.
- Record the review in a pull request comment headed `## Review`. Keep it
  out of the description, which becomes the commit message.
- Mark the pull request ready once the review is recorded and its findings
  are fixed or answered. Merging stays with the maintainer.
- Documentation and notes about how the project is run need no pull request
  and no review. A commit that changes only this file, `README.md`,
  `prompt/README.md`, anything under `docs/` or `TODO.md` may go straight to
  `main` after `./check` passes. An entry whose work is being done leaves
  `TODO.md` in the change that does the work. `JOURNAL.md` and `new-quire/`
  are instructions that agents carry out, so they count as code.
- Prefer independent branches to stacked pull requests. Branches open at
  the same time can still conflict in `TODO.md` and the guides as each one
  merges.

The [review guide](docs/REVIEW.md) has the reviewer brief, the comment
format, and the rules for parallel work and audits.

## Keeping this current

When you learn something that cost you more than a few minutes to work out — a
workaround, a platform quirk, an assumption that turned out wrong — write it into
this file before you finish, under the heading it belongs to. The next session
starts where you stopped, not where you started.

Keep the architecture guide current when contracts change. Update the check
gate guide when you change the checks or their coverage.
