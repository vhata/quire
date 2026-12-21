# The check gate

Run [`./check`](../check) from the repository root. It must pass before
every Quire toolkit commit. Run it manually. Quire installs no Git hook.

The script uses Bash and the Python 3.14 environment at `~/.venv/default`.
It runs the following steps in order and exits nonzero at the first failure.

1. Check Bash syntax with `bash -n` for the gate, shell helpers, commands
   and prompt installer.
2. Run `~/.venv/default/bin/python -B test_quire.py`.
3. Run `~/.venv/default/bin/python -B prompt/test_prompt.py`.

To investigate a failure, append `-v` to the relevant Python command.
Rerun the full gate after fixing it.

## What the tests cover

- [Command tests](../test_quire.py) create temporary Git journals and check
  command names, journal isolation, agent dispatch, inbox edits, unrelated
  staged files and separate prompt caches.
- [Prompt tests](../prompt/test_prompt.py) exercise configuration installation,
  badge order and visibility, logical paths, existing prompt hooks, rendering
  without external commands, malformed data and stale tracker counts.
  They check shell identity and simulate registration, idle expiry,
  configuration edits, malformed settings, recovery and explicit stops.
  A disposable worker replaces its own process to test source upgrades,
  lock continuity and a stop request during startup.

## What the gate cannot see

The suites use a stub agent and simulated tracker data. They cannot confirm
live authentication, tracker permissions or an interactive agent's behavior.
They also leave real detached watcher startup and shutdown, concurrent
captures and recovery from failed commits to separate checks.

Use disposable journals for additional checks. For example, after changing
watcher startup, try the [registration loop](../README.md#choose-which-badges-to-show)
with local counts only, then [stop the workers](../prompt/README.md#refresh-and-stop).
