# The check gate

Run [`./check`](../check) from the repository root. It must pass before
every Quire toolkit commit. Run it manually. Quire installs no Git hook.

The script uses Bash and the Python 3.14 environment at `~/.venv/default`.
It runs the following steps in order and exits nonzero at the first failure.

1. Check Bash syntax with `bash -n` for the gate, shell helpers and commands.
2. Run `~/.venv/default/bin/python -B test_quire.py`.

To investigate a failure, append `-v` to the Python command.
Rerun the full gate after fixing it.

## What the tests cover

- [Command tests](../test_quire.py) create temporary Git journals and check
  command names, journal isolation, inbox edits and unrelated staged files.

## What the gate cannot see

The tests use fresh Bash processes. Check compatibility with your existing
shell functions in a disposable shell when changing registration. Concurrent
captures and failed commits need separate checks.
