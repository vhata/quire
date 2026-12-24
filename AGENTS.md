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

## Keeping this current

When you learn something that cost you more than a few minutes to work out — a
workaround, a platform quirk, an assumption that turned out wrong — write it into
this file before you finish, under the heading it belongs to. The next session
starts where you stopped, not where you started.

Keep the architecture guide current when contracts change. Update the check
gate guide when you change the checks or their coverage.
