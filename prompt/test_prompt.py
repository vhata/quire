"""Offline tests. Each test gets a private set of quires and a fresh cache."""

from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
import fcntl
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import refresh

HERE = Path(__file__).resolve().parent


@contextmanager
def worker_clock(**effects):
    """Replace the worker's clock functions and leave the time module alone.

    subprocess polls a child with time.sleep() and time.monotonic() when it
    has a timeout, so patching the module would also run these effects for
    Git calls and the tests' own helper commands.
    """
    # Carry every public name, so the worker can use the rest of the module.
    clock = SimpleNamespace(**{name: getattr(time, name) for name in dir(time)
                               if not name.startswith("_")})
    for name, effect in effects.items():
        setattr(clock, name, Mock(side_effect=effect))
    with patch.object(refresh, "time", clock):
        yield clock


class PromptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="prompt test ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.cache = self.base / ".cache/quire"
        self.cache.mkdir(parents=True)
        self.config = self.base / "quire.toml"
        self.counts = self.cache / "counts"
        self.query = self.enterContext(patch.object(refresh, "query", side_effect=AssertionError))
        self.execv = self.enterContext(patch.object(refresh.os, "execv", side_effect=AssertionError))
        for name in ("infra", "garden", "context"):
            root = self.base / name
            (root / "projects/test").mkdir(parents=True)
            (root / "projects/test/TODO.md").write_text("- [ ] do\n- [x] done\n- waiting\n")
            (root / "inbox.md").write_text("# Inbox\n")

    def configure(self, text):
        self.config.write_text(text)
        return [refresh.Tracker(w) for w in refresh.load(self.config)]

    def test_journal_configs_and_custom_position(self):
        install = HERE / "install"
        for name, label in [("context", "ctx"), ("infra", "inf"), ("garden", "gdn")]:
            quire = self.base / name
            subprocess.run([install, quire, label], check=True, capture_output=True)
            self.assertEqual({f.name for f in quire.iterdir()}, {"quire.toml", "projects", "inbox.md"})
            if name != "context":  # no cache yet
                subprocess.run([sys.executable, "-B", HERE / "refresh.py", quire], check=True)
                self.assertTrue((quire / ".cache/quire/counts").is_file())
        # Reinstallation must not replace the user's config.
        retry = subprocess.run([install, self.base / "garden", "oops"], capture_output=True)
        self.assertNotEqual(retry.returncode, 0)
        self.assertIn("[gdn]", (self.base / "garden/quire.toml").read_text())
        (self.base / "garden").rename(self.base / "my garden")
        script = r"""
            set -eu
            PROMPT_COMMAND=(first second)
            PS1='git '
            PS1+='${QUIRE_PROMPT}'
            PS1+='> '
            source "$1/prompt.sh"
            shift
            for dir in "$@"; do
                [[ -r "$dir/quire.toml" ]] || continue
                quire_prompt_enable "$dir"
            done
            [[ ${PROMPT_COMMAND[*]} == 'first second quire_prompt_update' ]]
            cd /
            PATH=/nonexistent
            quire_prompt_update
            printf '%s' "${PS1@P}"
        """
        for names, expected in [
            (["my garden"], "[gdn 1]"),
            (["infra", "my garden", "infra"], "[inf 1] [gdn 1]"),
            (["context", "my garden", "missing", "infra"], "[gdn 1] [inf 1]"),
        ]:
            with self.subTest(names=names):
                output = subprocess.check_output(
                    ["bash", "--norc", "-c", script, "test", HERE, *names], cwd=self.base, text=True
                )
                self.assertEqual(output, f"git {expected} > ")

    def test_badges_survive_hooks_that_assign_ps1(self):
        self.configure('[inf]\npath="infra"\nvisibility="always"')
        refresh.refresh([refresh.Tracker(w) for w in refresh.load(self.config)], self.cache)
        script = r"""
            set -eu
            source "$1/prompt.sh"
            draw() {
                local hook
                for hook in "${PROMPT_COMMAND[@]}"; do eval "$hook"; done
                printf '%s\n' "${PS1@P}"
            }
            PATH=/nonexistent
            PROMPT_COMMAND='PS1="rebuilt> "'
            quire_prompt_enable "$2"
            draw
            draw
            # The user's own placement wins, with or without braces.
            PROMPT_COMMAND[0]="PS1='left ${3}> '"
            draw
            draw
            # A hook registered later runs after the badge hook.
            PROMPT_COMMAND=('PS1="rebuilt> "' quire_prompt_update 'PS1="late> "')
            draw
            PROMPT_COMMAND[2]='PS1="late \${QUIRE_PROMPT}> "'
            draw
        """
        for placed in ("${QUIRE_PROMPT}", "$QUIRE_PROMPT"):
            with self.subTest(placed=placed):
                output = subprocess.check_output(
                    ["bash", "--norc", "-c", script, "test", HERE, self.base, placed], cwd=self.base, text=True
                )
                self.assertEqual(output.splitlines(), [
                    "[inf 1] rebuilt> ", "[inf 1] rebuilt> ",
                    "left [inf 1] > ", "left [inf 1] > ",
                    "late> ", "late [inf 1] > ",
                ])

    def render(self, directory="."):
        # A prompt must render without access to external commands or trackers.
        script = """
            set -eu
            source "$1/prompt.sh"
            cd -- "$2/$3"
            PS1='> '
            PROMPT_COMMAND='existing_hook'
            PATH=/nonexistent
            quire_prompt_enable "$2"
            quire_prompt_enable "$2"
            [[ ${PROMPT_COMMAND[*]} == 'existing_hook quire_prompt_update' ]]
            quire_prompt_update
            printf '%s' "${PS1@P}"
        """
        return subprocess.check_output(["bash", "--norc", "-c", script, "test", HERE, self.base, directory],
                                       cwd=self.base, text=True)

    def test_prompt_requires_an_explicit_directory(self):
        (self.base / "garden").rename(self.base / "-")
        (self.base / "-/quire.toml").write_text('[gdn]\nvisibility="always"\n')
        script = r"""
            set -eu
            source "$1/prompt.sh"
            OLDPWD=$PWD/-
            for bad in '' -; do
                if quire_prompt_enable "$bad"; then exit 1; else [[ $? == 2 ]]; fi
            done
            quire_prompt_enable ./-
            [[ ${_QUIRE_PROMPT_DIRS[*]} == "$PWD/-" ]]
        """
        subprocess.run(["bash", "--norc", "-c", script, "test", HERE], cwd=self.base,
                       check=True, capture_output=True)

    def test_wrapped_cd_and_pwd_cannot_change_the_badge_path(self):
        (self.base / "infra/quire.toml").write_text('[inf]\nvisibility="always"\n')
        wrappers = {
            "function": """
                cd() { builtin cd "$@" && echo "now in $PWD"; }
                pwd() { echo wrapped; }
            """,
            # Interactive shells expand aliases. Do the same here.
            "alias": """
                shopt -s expand_aliases
                alias cd='echo aliased; cd' pwd='echo aliased; pwd'
            """,
        }
        for kind, wrapper in wrappers.items():
            with self.subTest(kind=kind):
                output = subprocess.check_output(["bash", "--norc", "-c", "set -eu" + wrapper + """
                    source "$1/prompt.sh"
                    [[ $_QUIRE_PROMPT_DIR -ef $1 ]]
                    quire_prompt_enable infra
                    [[ ${_QUIRE_PROMPT_DIRS[*]} == "$PWD/infra" ]]
                """, "test", HERE], cwd=self.base, text=True)
                self.assertEqual(output, "")

    def test_local_uses_logical_shell_path(self):
        (self.base / "shortcut").symlink_to(self.base / "infra")
        trackers = self.configure('[inf]\npath="shortcut"\nvisibility="local"')
        refresh.refresh(trackers, self.cache)
        self.assertEqual(self.render("shortcut/projects"), "[inf 1] > ")
        self.assertEqual(self.render("infra"), "> ")

    def test_symlinked_journal_keeps_its_logical_path(self):
        shortcut = self.base / "my journal"
        shortcut.symlink_to(self.base / "infra")
        (shortcut / "quire.toml").write_text('[inf]\nvisibility="local"\n')
        subprocess.run([sys.executable, "-B", HERE / "refresh.py", shortcut], check=True)
        script = r"""
            set -eu
            source "$1/prompt.sh"
            quire_prompt_enable "my journal"
            quire_prompt_enable infra
            cd "my journal/projects"
            quire_prompt_update
            printf '%s' "$QUIRE_PROMPT"
        """
        output = subprocess.check_output(
            ["bash", "--norc", "-c", script, "test", HERE], cwd=self.base, text=True
        )
        self.assertEqual(output, "[inf 1] ")

    def install_test_python(self):
        """Put a stand-in at ~/.venv/default/bin/python under the test's HOME.

        It runs the real worker on a short cycle. Each launch leaves a marker
        named by EXIT_MARKER when it exits cleanly, including contenders that
        find the journal locked. A worker that reaches its loop writes its
        PID to the `.running` file, which lasts until the process ends.
        Messages go to the `.log` file and to descriptor 2, which is the
        caller's until the worker detaches.
        """
        python = self.base / ".venv/default/bin/python"
        python.parent.mkdir(parents=True)
        python.write_text("""#!/bin/sh
exec "$TEST_PYTHON" -B - "$@" <<'PY'
import atexit, os, signal, sys
from pathlib import Path
signal.alarm(30)
# fork() clears a pending alarm, so set it again in the detached worker.
os.register_at_fork(after_in_child=lambda: signal.alarm(30))
sys.argv.pop(0)
sys.path.insert(0, str(Path(sys.argv[0]).parent))
import refresh
# The expiry written to the cache must stay a whole number by default.
refresh.LOCAL_SECONDS = float(os.environ["TEST_LOCAL_SECONDS"]) if "TEST_LOCAL_SECONDS" in os.environ else 1
refresh.IDLE_SECONDS = float(os.environ.get("TEST_IDLE_SECONDS", refresh.IDLE_SECONDS))
marker = Path(sys.argv[1]) / os.environ["EXIT_MARKER"]
# The worker points descriptor 2 at /dev/null. Keep its messages for the test.
class Messages:
    log = open(marker.with_suffix(".log"), "w", buffering=1)

    def write(self, text):
        self.log.write(text)
        os.write(2, text.encode())

    def flush(self):
        pass

sys.stderr = Messages()
running = marker.with_suffix(".running")
running.touch()
atexit.register(running.unlink)
launcher, watch = os.getpid(), refresh.watch

def detached_watch(*args):
    if "--detach" in sys.argv:
        assert os.getpid() != launcher and os.getsid(0) == os.getpid()
        for fd in (0, 1, 2):
            assert os.path.samestat(os.fstat(fd), os.stat(os.devnull)), fd
    running.write_text(str(os.getpid()))
    watch(*args)

refresh.watch = detached_watch
try:
    refresh.main()
except SystemExit as exc:
    if exc.code != 0:
        raise
marker.touch()
PY
""")
        python.chmod(0o700)

    def wait_for(self, condition, description, seconds=8):
        deadline = time.monotonic() + seconds
        while not condition():
            if time.monotonic() >= deadline:
                self.fail(f"Timed out waiting for {description}")
            time.sleep(0.03)

    def test_multi_journal_watch_loop(self):
        infra, garden = self.base / "infra", self.base / "garden"
        for root in infra, garden:
            (root / "quire.toml").write_text(f'[{root.name}]\nvisibility="always"\n')

        self.install_test_python()

        wait_for = self.wait_for

        def register(marker, *roots):
            # The launcher needs no setsid command. Keep the shell alive
            # until each worker has registered it and written its counts.
            script = r"""
                set -eu
                source "$1/shell.sh"
                shift
                setsid() { echo 'the launcher must not need setsid' >&2; exit 1; }
                for journal in "$@"; do
                    [[ -r "$journal/quire.toml" ]] || continue
                    quire_add "$journal" --watch
                done
                for journal in "$@"; do
                    until [[ -s $journal/.cache/quire/counts ]]; do sleep 0.03; done
                    if [[ $EXIT_MARKER == first ]]; then
                        markers=("$journal/.cache/quire/shell-$BASHPID-"*)
                        [[ -f ${markers[0]} ]]
                    fi
                done
                quire_prompt_update
                printf '%s' "$QUIRE_PROMPT"
            """
            return subprocess.check_output(
                ["bash", "--norc", "-c", script, "test", HERE.parent, *roots],
                cwd=self.base, timeout=8, text=True,
                env=dict(os.environ, HOME=str(self.base), TEST_PYTHON=sys.executable, EXIT_MARKER=marker),
            )

        def stop_workers():
            for root in infra, garden:
                (root / "quire.toml").unlink(missing_ok=True)
            wait_for(lambda: not any(self.base.glob("*/*.running")), "all workers to stop")

        self.addCleanup(stop_workers)
        expected = "[infra 1] [garden 1] "
        self.assertEqual(register("first", infra, garden), expected)
        self.assertEqual(register("second", infra, garden), expected)
        for root in infra, garden:
            wait_for((root / "second").exists, f"duplicate {root.name} worker to exit")
            self.assertIn("already running", (root / "second.log").read_text())
            self.assertTrue((root / "first.running").exists())

        (garden / ".cache/quire/stop").touch()
        wait_for((garden / "first").exists, "garden to stop")
        self.assertEqual((garden / "first.log").read_text(), "")
        for root in infra, garden:
            (root / "inbox.md").write_text("- new\n")
        counts = infra / ".cache/quire/counts"
        wait_for(lambda: "\tinfra\t1\t1\t" in counts.read_text(), "infra to refresh")
        self.assertTrue((infra / "first.running").exists())
        counts = garden / ".cache/quire/counts"
        self.assertIn("\tgarden\t1\t0\t", counts.read_text())
        register("restart", garden)
        wait_for(lambda: "\tgarden\t1\t1\t" in counts.read_text(), "garden to restart")
        self.assertTrue((garden / "restart.running").exists())

    def test_watcher_stops_in_its_own_cache(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        cache = root / ".cache/quire"

        def signal_stop(interval):
            self.assertFalse((cache / "stop").exists())
            self.assertEqual(interval, refresh.LOCAL_SECONDS)
            self.assertTrue((cache / "lock").is_file())
            self.assertIn("\tgdn\t1\t", (cache / "counts").read_text())
            (cache / "stop").touch()

        with patch.object(sys, "argv", ["refresh.py", str(root), "--watch"]), \
                worker_clock(sleep=signal_stop) as clock:
            refresh.main()
        clock.sleep.assert_called_once()
        self.assertFalse(self.counts.exists())

    def watch_cycles(self, root, *steps):
        """Run the watcher in this process, calling one step per sleep."""
        steps = list(steps)

        def step(interval):
            if steps:
                steps.pop(0)()
            else:
                (root / ".cache/quire/stop").touch()

        with patch.object(sys, "argv", ["refresh.py", str(root), "--watch"]), \
                worker_clock(sleep=step):
            refresh.main()
        self.assertFalse(steps)

    def test_watcher_survives_a_failed_cycle_and_logs_it(self):
        self.config.write_text('[inf]\npath="infra"\nvisibility="always"')
        real_row, real_replace = refresh.row, os.replace
        seen = []

        def fail_once(tracker):
            if not seen:
                seen.append("row")
                raise RuntimeError("- [ ] private task text")
            return real_row(tracker)

        def full_disk(source, target):
            if Path(target).name == "counts" and "disk" not in seen:
                seen.append("disk")
                raise OSError(28, "No space left on device", str(target))
            return real_replace(source, target)

        def after_failure():
            self.assertFalse(self.counts.exists())

        def after_full_disk():
            self.assertFalse(self.counts.exists())
            self.assertFalse(list(self.cache.glob("tmp*")))

        def recovered():
            self.assertIn("\tinf\t1\t0\t", self.counts.read_text())

        with patch.object(refresh, "row", side_effect=fail_once), \
                patch.object(refresh.os, "replace", side_effect=full_disk):
            self.watch_cycles(self.base, after_failure, after_full_disk, recovered)
        self.assertEqual(seen, ["row", "disk"])
        log = (self.cache / "log").read_text()
        self.assertIn("refresh: RuntimeError at refresh.py:", log)
        self.assertIn("refresh: OSError at refresh.py:", log)
        self.assertIn("ENOSPC", log)
        self.assertNotIn("task text", log)

    def test_watcher_log_is_bounded_and_skips_repeats(self):
        log = refresh.Log(self.cache)
        with patch.object(refresh, "LOG_BYTES", 200):
            for number in range(50):
                log.write(f"entry {number}")
                log.write(f"entry {number}")
        sizes = [path.stat().st_size for path in self.cache.glob("log*")]
        self.assertEqual(len(sizes), 2)
        self.assertLess(max(sizes), 300)
        self.assertEqual((self.cache / "log").read_text().count("entry 49\n"), 1)

    def test_watcher_exits_propagate_through_the_cycle_guard(self):
        self.config.write_text('[inf]\npath="infra"\nvisibility="always"')
        for exit_type in (KeyboardInterrupt, SystemExit):
            with patch.object(refresh, "row", side_effect=exit_type), \
                    self.assertRaises(exit_type):
                self.watch_cycles(self.base)
        self.assertFalse(list(self.cache.glob("tmp*")))

    def test_watcher_recreates_a_removed_cache(self):
        self.config.write_text('[inf]\npath="infra"\nvisibility="always"')
        marker = refresh.shell_marker(self.cache, os.getpid())
        marker.touch()

        def remove_cache():
            self.assertTrue(self.counts.exists())
            shutil.rmtree(self.base / ".cache")

        def recreated():
            self.assertIn("\tinf\t1\t0\t", self.counts.read_text())
            self.assertTrue(marker.exists())
            self.assertIn("took the locks again", (self.cache / "log").read_text())
            # The worker now holds the lock a new shell would contend for.
            with (self.cache / "lock").open() as lock, self.assertRaises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # A successor that wins the lock is the only worker left.
            shutil.rmtree(self.base / ".cache")
            self.cache.mkdir(parents=True)
            successor = self.enterContext((self.cache / "lock").open("a"))
            fcntl.flock(successor, fcntl.LOCK_EX)

        self.watch_cycles(self.base, remove_cache, recreated)
        self.assertFalse(self.counts.exists())
        self.assertFalse((self.cache / "stop").exists())
        self.assertIn("another process holds the worker lock", (self.cache / "log").read_text())

    def test_cache_removal_leaves_one_detached_worker(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        cache = root / ".cache/quire"
        program = ("import signal, sys; signal.alarm(30); sys.path.insert(0, sys.argv.pop(1)); "
                   "import refresh; refresh.LOCAL_SECONDS = 0.1; refresh.main()")
        workers = []

        def start():
            workers.append(subprocess.Popen(
                [sys.executable, "-B", "-c", program, str(HERE), str(root), "--watch"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

        def wait_for(condition, description):
            deadline = time.monotonic() + 8
            while not condition():
                if time.monotonic() >= deadline:
                    self.fail(f"Timed out waiting for {description}")
                time.sleep(0.03)

        def stop_workers():
            for worker in workers:
                if worker.poll() is None:
                    worker.kill()
                worker.wait(timeout=5)

        self.addCleanup(stop_workers)
        start()
        wait_for((cache / "counts").exists, "the first refresh")
        shutil.rmtree(root / ".cache")
        start()
        wait_for(lambda: sum(worker.poll() is None for worker in workers) == 1, "one worker to exit")
        (root / "inbox.md").write_text("- new\n")
        wait_for(lambda: (cache / "counts").exists() and "\tgdn\t1\t1\t" in (cache / "counts").read_text(),
                 "the remaining worker to refresh")
        time.sleep(0.5)
        self.assertEqual(sum(worker.poll() is None for worker in workers), 1)
        (cache / "stop").touch()
        wait_for(lambda: all(worker.poll() is not None for worker in workers), "the worker to stop")
        self.assertEqual([worker.returncode for worker in workers], [0, 0])

    def test_watch_expires_after_last_shell_leaves(self):
        self.configure('[inf]\nvisibility="always"')
        now = 0

        def tick(interval):
            nonlocal now
            now += interval
            if now == refresh.IDLE_SECONDS:
                # A new terminal registers even while the first worker owns the lock.
                with patch.object(sys, "argv", [*sys.argv, "--shell-pid", str(os.getpid())]), \
                        patch.object(sys, "stderr"), \
                        self.assertRaises(SystemExit) as busy:
                    refresh.main()
                self.assertEqual(busy.exception.code, 0)
            if now == 2 * refresh.IDLE_SECONDS:
                self.assertTrue(refresh.active_shells(self.cache))
                for marker in self.cache.glob("shell-*"):
                    marker.unlink()
            self.assertLessEqual(now, 3 * refresh.IDLE_SECONDS)

        with patch.object(sys, "argv", ["refresh.py", str(self.base), "--watch"]), \
                worker_clock(monotonic=lambda: now, sleep=tick):
            refresh.main()
        self.assertEqual(now, 3 * refresh.IDLE_SECONDS)
        with (self.cache / "lock").open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_one_shot_does_not_wait_for_another_refresh(self):
        self.configure('[inf]\nvisibility="always"')
        with (self.cache / "registration").open("a") as busy:
            fcntl.flock(busy, fcntl.LOCK_EX)
            result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", self.base],
                                    capture_output=True, text=True, timeout=5, check=True)
        self.assertIn("already running", result.stderr)
        self.assertFalse(self.counts.exists())

    def test_watcher_diagnostics_check_config_before_locks_without_refreshing(self):
        python = self.base / ".venv/default/bin/python"
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
        script = r"""
            set -eu
            source "$1/prompt.sh"
            PS1='> '
            PROMPT_COMMAND=existing
            PATH=/nonexistent
            quire_prompt_enable "$2" --diagnose
            [[ $PS1 == '> ' && ${PROMPT_COMMAND[*]} == existing ]]
        """

        def diagnose():
            return subprocess.run(["bash", "--norc", "-c", script, "test", HERE, self.base],
                                  env=dict(os.environ, HOME=str(self.base)), cwd=self.base,
                                  capture_output=True, text=True, timeout=5)

        config = '[inf]\npath="infra"\nvisibility="always"'
        self.configure(config)

        def while_running(interval):
            self.config.write_text("[bad")
            invalid = diagnose()
            self.assertNotEqual(invalid.returncode, 0)
            self.assertIn("cannot load", invalid.stderr)
            self.assertIn("quire.toml", invalid.stderr)
            self.assertNotIn("already running", invalid.stderr)
            self.config.write_text(config)
            busy = diagnose()
            self.assertEqual(busy.returncode, 0, busy.stderr)
            self.assertIn("already running", busy.stderr)
            (self.cache / "stop").touch()

        with patch.object(sys, "argv", ["refresh.py", str(self.base), "--watch"]), \
                worker_clock(sleep=while_running) as clock:
            refresh.main()
        clock.sleep.assert_called_once()
        self.counts.unlink()
        ready = diagnose()
        self.assertEqual(ready.returncode, 0, ready.stderr)
        self.assertIn("No refresh is running", ready.stdout)
        self.assertFalse(self.counts.exists())
        self.assertTrue((self.cache / "stop").exists())
        self.assertFalse(list(self.cache.glob("shell-*")))

    def test_watch_requires_a_journal_config_before_creating_cache(self):
        missing = self.base / "missing"
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", missing, "--watch"],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn("quire.toml", result.stderr)
        self.assertFalse(missing.exists())

    def test_symlinked_or_foreign_cache_is_refused(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        target = self.base / "target"
        target.mkdir()

        def link_cache():
            (root / ".cache").symlink_to(target)

        def link_quire():
            (root / ".cache").mkdir()
            (root / ".cache/quire").symlink_to(target)

        def dangling():
            (root / ".cache").mkdir()
            (root / ".cache/quire").symlink_to(target / "absent")

        def plain_file():
            (root / ".cache").write_text("")

        for arrange in (link_cache, link_quire, dangling, plain_file):
            arrange()
            for mode in ([], ["--watch"], ["--watch", "--detach"], ["--diagnose"]):
                with self.subTest(arrange=arrange.__name__, mode=mode):
                    result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, *mode],
                                            capture_output=True, text=True, timeout=5)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("refusing to use", result.stderr)
                    self.assertIn(".cache", result.stderr)
                    self.assertEqual(list(target.iterdir()), [])
            cache = root / ".cache"
            if cache.is_dir() and not cache.is_symlink():
                shutil.rmtree(cache)
            else:
                cache.unlink()

        # A directory owned by someone else is refused too.
        with patch.object(refresh.os, "geteuid", return_value=os.geteuid() + 1), \
                self.assertRaises(refresh.CacheError):
            refresh.prepare_cache(root)
        # A symlink at a lock path is not followed.
        refresh.prepare_cache(root)
        (root / ".cache/quire/lock").symlink_to(target / "lock")
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot open the cache locks", result.stderr)
        self.assertEqual(list(target.iterdir()), [])

    def test_watcher_exits_when_its_cache_becomes_a_symlink(self):
        self.config.write_text('[inf]\npath="infra"\nvisibility="always"')
        target = self.base / "target"
        target.mkdir()

        def swap():
            shutil.rmtree(self.cache)
            self.cache.symlink_to(target)

        with patch.object(sys, "stderr") as stderr:
            self.watch_cycles(self.base, swap)
        self.assertIn("refusing to use", str(stderr.mock_calls))
        self.assertEqual(list(target.iterdir()), [])

    def test_watch_reloads_config_without_repolling_unchanged_trackers(self):
        initial = '[inf]\nvisibility="always"\ntodoist="home"\n'
        self.config.write_text(initial)
        self.query.side_effect = [[{"id": "1"}], []]
        edits = [
            ([("inf", "t1")], initial + '[gdn]\nvisibility="local"\n'),
            ([("inf", "t1"), ("gdn", "-")], initial.replace("home", "work")),
            ([("inf", "-")], '[inf]\nvisibility="off"\n'),
            ([], None),
        ]

        def edit(interval):
            expected, text = edits.pop(0)
            rows = [line.split("\t") for line in self.counts.read_text().splitlines()]
            self.assertEqual([(row[2], row[5]) for row in rows], expected)
            if text is None:
                self.config.unlink()
            else:
                self.config.write_text(text)

        with patch.object(sys, "argv", ["refresh.py", str(self.base), "--watch"]), \
                worker_clock(sleep=edit):
            refresh.main()
        self.assertFalse(edits)
        self.assertEqual([call.args[3] for call in self.query.call_args_list], ["home", "work"])

    def test_bad_edit_pauses_refresh_until_repaired(self):
        self.config.write_text('[inf]\npath="infra"\nvisibility="always"')
        snapshots = []

        def edit(interval):
            snapshots.append(self.counts.read_bytes())
            if len(snapshots) == 1:
                (self.base / "infra/inbox.md").write_text("- changed\n")
                self.config.write_text('[bad')
            elif len(snapshots) == 2:
                self.config.write_text('[fixed]\npath="infra"\nvisibility="always"')
            else:
                (self.cache / "stop").touch()

        with patch.object(sys, "argv", ["refresh.py", str(self.base), "--watch"]), \
                worker_clock(sleep=edit):
            refresh.main()
        self.assertEqual(snapshots[0], snapshots[1])
        self.assertIn(b"\tfixed\t1\t1\t", snapshots[2])

    def test_upgrade_retries_incomplete_edits_and_failed_exec(self):
        script = self.base / "refresh.py"
        original = b"print('original')"
        digest = refresh.sha256(original).hexdigest()
        with (self.cache / "lock").open("a") as lock:
            for source in (None, original, b"", b"def unfinished("):
                if source is not None:
                    script.write_bytes(source)
                refresh.upgrade(script, digest, self.base, lock, None)
            self.execv.assert_not_called()

            def failed_exec(program, argv):
                self.assertTrue(os.get_inheritable(lock.fileno()))
                self.assertEqual(argv[-4:-1], ["--resume", str(lock.fileno()), "123.5"])
                raise OSError("exec failed")

            self.execv.side_effect = failed_exec
            script.write_text("print('updated')")
            refresh.upgrade(script, digest, self.base, lock, 123.5)
            self.execv.assert_called_once()
            self.assertFalse(os.get_inheritable(lock.fileno()))

    def test_worker_upgrade_keeps_lock_and_honors_pending_stop(self):
        self.config.write_text('[inf]\nvisibility="always"')
        script = self.base / "refresh.py"
        source = (HERE / "refresh.py").read_text()
        script.write_text(source)
        # A one-shot refresh can block registration while Quire is upgraded.
        registration = self.enterContext((self.cache / "registration").open("a"))
        fcntl.flock(registration, fcntl.LOCK_EX)
        with subprocess.Popen([sys.executable, "-B", script, self.base, "--watch"],
                              cwd=self.base) as worker:
            try:
                deadline = time.monotonic() + 5
                while not (self.cache / "lock").exists():
                    self.assertIsNone(worker.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
                # A second edit during startup must trigger a second upgrade.
                updated = self.base / "updated.py"
                updated.write_text("""
from pathlib import Path
Path('latest.py').replace('refresh.py')
""" + source)
                # Probe the lock and request a stop during interpreter startup.
                (self.base / "latest.py").write_text("""
import fcntl, os
from pathlib import Path
with open('.cache/quire/lock') as probe:
    try:
        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        Path('upgraded').write_text(str(os.getpid()))
Path('.cache/quire/stop').touch()
""" + source)
                updated.replace(script)
                fcntl.flock(registration, fcntl.LOCK_UN)
                self.assertEqual(worker.wait(timeout=5), 0)
                self.assertEqual((self.base / "upgraded").read_text(), str(worker.pid))
                self.assertTrue((self.cache / "stop").exists())
            finally:
                if worker.poll() is None:
                    worker.kill()

    def test_shell_identity_and_journal_isolation(self):
        pid = os.getpid()
        own = refresh.shell_marker(self.cache, pid)
        self.assertRegex(own.name, rf"^shell-{pid}-\d+$")
        self.assertEqual(own, refresh.shell_marker(self.cache, str(pid)))
        # A marker left by an earlier process with this PID is not this process.
        stale = self.cache / f"shell-{pid}-0"
        stale.touch()
        self.assertFalse(refresh.active_shells(self.cache))
        self.assertFalse(stale.exists())
        # A PID too large to exist is pruned without an error.
        huge = self.cache / f"shell-{10**20}-1"
        huge.touch()
        self.assertFalse(refresh.active_shells(self.cache))
        self.assertFalse(huge.exists())
        with subprocess.Popen(["sleep", "30"]) as shell:
            try:
                marker = refresh.shell_marker(self.cache, shell.pid)
                self.assertNotEqual(marker.name.split("-")[2], own.name.split("-")[2])
                marker.touch()
                time.sleep(1.1)
                # The identity does not drift while the process lives, and it
                # does not depend on the locale or time zone of the reader.
                try:
                    with patch.dict(os.environ, LC_ALL="fr_FR.UTF-8", TZ="Asia/Tokyo"):
                        time.tzset()
                        self.assertEqual(refresh.active_shells(self.cache), [marker.name])
                finally:
                    time.tzset()
                self.assertFalse(refresh.active_shells(self.base / "garden"))
            finally:
                shell.terminate()
        self.assertFalse(refresh.active_shells(self.cache))
        self.assertFalse(marker.exists())

    def test_zombie_shell_is_not_live(self):
        with subprocess.Popen(["sleep", "30"]) as shell:
            try:
                marker = refresh.shell_marker(self.cache, shell.pid)
                marker.touch()
                self.assertEqual(refresh.active_shells(self.cache), [marker.name])
                shell.kill()
                # Leave the child unreaped. Its PID still exists as a zombie.
                os.waitid(os.P_PID, shell.pid, os.WEXITED | os.WNOWAIT)
                os.kill(shell.pid, 0)
                self.assertIsNone(refresh.shell_marker(self.cache, shell.pid))
                self.assertFalse(refresh.active_shells(self.cache))
                self.assertFalse(marker.exists())
            finally:
                shell.kill()

    def test_two_shells_share_a_worker_until_the_last_one_leaves(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        cache = root / ".cache/quire"
        self.install_test_python()
        script = r"""
            source "$1/prompt.sh"
            PATH=/nonexistent
            quire_prompt_enable "$2" --watch || exit 1
            read -r _ || true
        """
        shells = {}

        def open_shell(name):
            shells[name] = subprocess.Popen(
                ["bash", "--norc", "-c", script, "test", HERE, root], cwd=self.base,
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                env=dict(os.environ, HOME=str(self.base), TEST_PYTHON=sys.executable, EXIT_MARKER=name,
                         TEST_LOCAL_SECONDS="0.1", TEST_IDLE_SECONDS="0.6"))
            self.wait_for(lambda: list(cache.glob(f"shell-{shells[name].pid}-*")), f"shell {name} to register")

        def close_shell(name):
            shell = shells[name]
            if shell.poll() is None:
                shell.stdin.close()
                self.assertEqual(shell.wait(timeout=5), 0)

        def worker_pid():
            try:
                return int((root / "first.running").read_text())
            except (FileNotFoundError, ValueError):
                return None

        def stop():
            pid = worker_pid()
            for shell in shells.values():
                if shell.poll() is None:
                    shell.kill()
                shell.wait(timeout=5)
            if pid:
                (cache / "stop").touch()
            try:
                self.wait_for(lambda: not list(root.glob("*.running")), "the worker to stop")
            except AssertionError:
                # Only a worker that is still the one recorded here is ours to kill.
                if pid and worker_pid() == pid:
                    os.kill(pid, 9)
                raise

        self.addCleanup(stop)
        open_shell("first")
        self.wait_for(worker_pid, "the worker to start")
        worker = worker_pid()
        open_shell("second")
        self.wait_for((root / "second").exists, "the second launch to find the journal locked")
        self.assertIn("already running", (root / "second.log").read_text())
        self.assertEqual(len(list(cache.glob("shell-*"))), 2)

        def alive():
            # The worker belongs to no process here, so it never lingers as a zombie.
            try:
                os.kill(worker, 0)
            except ProcessLookupError:
                return False
            return worker_pid() == worker

        close_shell("first")
        self.wait_for(lambda: len(list(cache.glob("shell-*"))) == 1, "the first shell to be pruned")
        # Well past the idle limit, the remaining shell still holds the worker.
        time.sleep(1.5)
        self.assertTrue(alive())
        self.assertFalse((root / "first").exists())
        (root / "inbox.md").write_text("- new\n")
        self.wait_for(lambda: "\tgdn\t1\t1\t" in (cache / "counts").read_text(), "the worker to refresh")
        close_shell("second")
        self.wait_for((root / "first").exists, "the worker to exit after the last shell")
        self.wait_for(lambda: not alive(), "the worker process to end")
        self.assertEqual((root / "first.log").read_text(), "")
        self.assertFalse(list(cache.glob("shell-*")))
        self.assertFalse((cache / "stop").exists())
        with (cache / "lock").open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def stop_test_worker(self, root):
        """Stop the worker that the stand-in interpreter started for root."""
        try:
            pid = int((root / "first.running").read_text())
        except (FileNotFoundError, ValueError):
            pid = None
        try:
            if pid:
                (root / ".cache/quire/stop").touch()
            self.wait_for(lambda: not list(root.glob("*.running")), "the worker to stop")
        except (OSError, AssertionError):
            # Only a worker that is still the one recorded here is ours to kill.
            if pid and (root / "first.running").exists() and \
                    int((root / "first.running").read_text()) == pid:
                os.kill(pid, 9)
            raise

    def launch(self, script, root):
        return subprocess.run(
            ["bash", "--norc", "-c", script, "test", HERE.parent, root], cwd=self.base,
            capture_output=True, text=True, timeout=8,
            env=dict(os.environ, HOME=str(self.base), TEST_PYTHON=sys.executable, EXIT_MARKER="first",
                     TEST_LOCAL_SECONDS="0.1"))

    def test_launcher_reports_a_watcher_that_cannot_start(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        cache = root / ".cache/quire"
        self.install_test_python()
        target = self.base / "target"
        target.mkdir()

        def symlinked():
            (root / ".cache").symlink_to(target)
            return lambda: (root / ".cache").unlink()

        def read_only():
            # The lock files exist, so nothing is written until the shell registers.
            refresh.prepare_cache(root)
            for name in ("registration", "lock"):
                (cache / name).touch()
            cache.chmod(0o500)
            return lambda: cache.chmod(0o700)

        enable = r"""
            source "$1/prompt/prompt.sh"
            PS1='> '
            PROMPT_COMMAND=existing
            quire_prompt_enable "$2" --watch
            echo "status=$? hooks=${PROMPT_COMMAND[*]} badges=${_QUIRE_PROMPT_DIRS[*]-} PS1=$PS1"
        """
        add = r"""
            source "$1/shell.sh"
            quire_add "$2" --watch
            echo "status=$? command=$(type -t garden)"
        """
        for arrange in (symlinked, read_only):
            if arrange is read_only and os.geteuid() == 0:
                continue  # root can write to any directory
            restore = arrange()
            try:
                with self.subTest(arrange=arrange.__name__):
                    result = self.launch(enable, root)
                    self.assertEqual(result.stdout, "status=1 hooks=existing badges= PS1=> \n")
                    self.assertIn("cannot use the cache", result.stderr)
                    self.assertIn(".cache", result.stderr)
                    result = self.launch(add, root)
                    self.assertEqual(result.stdout, "status=3 command=function\n")
                    self.assertIn("cannot use the cache", result.stderr)
                    self.assertEqual(result.stderr.splitlines()[-1],
                                     "Registered garden without its prompt badge.")
                    # No worker started and no shell was registered.
                    self.assertFalse(list(root.glob("*.running")))
                    self.assertFalse(list(target.iterdir()))
                    self.assertFalse(list(cache.glob("shell-*")) if cache.is_dir() else [])
            finally:
                restore()

    def test_launcher_reports_bad_config_and_the_worker_waits_for_a_repair(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text("[bad\nvisibility=")
        cache = root / ".cache/quire"
        self.install_test_python()
        self.addCleanup(self.stop_test_worker, root)
        script = r"""
            source "$1/prompt/prompt.sh"
            PROMPT_COMMAND=existing
            quire_prompt_enable "$2" --watch
            echo "status=$? hooks=${PROMPT_COMMAND[*]}"
            until [[ -s $2/first.running ]]; do sleep 0.03; done
            markers=("$2/.cache/quire/shell-$BASHPID-"*)
            [[ -f ${markers[0]} ]] && echo registered
        """
        result = self.launch(script, root)
        self.assertEqual(result.stdout, "status=0 hooks=existing quire_prompt_update\nregistered\n")
        self.assertIn("cannot load", result.stderr)
        self.assertIn("quire.toml", result.stderr)
        self.assertIn("until the file is repaired", result.stderr)
        self.assertFalse((cache / "counts").exists())
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        self.wait_for(lambda: (cache / "counts").exists() and "\tgdn\t1\t0\t" in (cache / "counts").read_text(),
                      "the worker to refresh after the repair")
        self.assertIn("config: TOMLDecodeError", (cache / "log").read_text())

    def test_launch_returns_while_another_process_holds_the_locks(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        cache = refresh.prepare_cache(root)
        self.install_test_python()
        self.addCleanup(self.stop_test_worker, root)
        launch = [self.base / ".venv/default/bin/python", HERE / "refresh.py", root,
                  "--watch", "--detach", "--shell-pid", str(os.getpid())]
        env = dict(os.environ, TEST_PYTHON=sys.executable, EXIT_MARKER="first", TEST_LOCAL_SECONDS="0.1")
        with (cache / "registration").open("a") as registration, (cache / "lock").open("a") as lock:
            # A one-time refresh, or a worker in its final idle check, holds both.
            fcntl.flock(registration, fcntl.LOCK_EX)
            fcntl.flock(lock, fcntl.LOCK_EX)
            result = subprocess.run(launch, env=env, capture_output=True, text=True, timeout=5)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
            # The detached child is still waiting to register this process.
            time.sleep(0.3)
            self.assertTrue((root / "first.running").exists())
            self.assertFalse(list(cache.glob("shell-*")))
            self.assertFalse((root / "first").exists())
            fcntl.flock(lock, fcntl.LOCK_UN)
            fcntl.flock(registration, fcntl.LOCK_UN)
        self.wait_for(lambda: (root / "first.running").read_text(), "the worker to take the locks")
        self.assertEqual([marker.name for marker in cache.glob("shell-*")],
                         [refresh.shell_marker(cache, os.getpid()).name])

    def test_start_times_tell_apart_processes_started_in_one_second(self):
        # Three processes started within a fraction of a second cannot all
        # have different start times in whole seconds.
        with ExitStack() as stack:
            starts = []
            for _ in range(3):
                shell = stack.enter_context(subprocess.Popen(["sleep", "30"]))
                stack.callback(shell.kill)
                starts.append(refresh.shell_marker(self.cache, shell.pid).name.split("-")[2])
                time.sleep(0.05)
            self.assertEqual(len(set(starts)), 3, starts)

    def test_diagnostics_say_when_shells_cannot_be_identified(self):
        self.configure('[inf]\npath="infra"\nvisibility="always"')
        for marker, expected in ((None, True), (self.cache / "shell-1-1", False)):
            with patch.object(sys, "argv", ["refresh.py", str(self.base), "--diagnose"]), \
                    patch.object(refresh, "shell_marker", return_value=marker), \
                    patch.object(sys, "stdout") as stdout:
                refresh.main()
            printed = str(stdout.mock_calls)
            self.assertIn("No refresh is running", printed)
            self.assertEqual("exits after five minutes" in printed, expected)

    def test_malformed_or_partial_filter_is_not_zero(self):
        for data in ({"sections": {}}, {"sections": ""}, {"results": [], "next_cursor": "more"}):
            with self.assertRaises(ValueError):
                refresh.todoist_count(data)

    def test_visibility_and_cache_only_rendering(self):
        trackers = self.configure("""
            [ctx]
            path = "context"
            visibility = "local"
            asana = true
            [inf]
            path = "infra"
            visibility = "always"
            todoist = "Overdue infra"
            [gdn]
            path = "garden"
            visibility = "attention"
            issues = "owner/garden"
            [skip]
            path = "absent"
            visibility = "off"
            issues = "owner/skip"
        """)
        self.assertEqual(self.render(), "> ")
        (self.base / "context/.cache").mkdir()
        checked = time.strftime("%Y-%m-%d %H:%M")
        (self.base / "context/.cache/asana").write_text(f"open=11\noverdue=4\nchecked={checked}\n")
        self.query.side_effect = [
            {"sections": [{"results": [{"id": "1"}]}, {"results": [{"id": "1"}, {"id": "2"}]}]},
            {"incomplete_results": False, "total_count": 3},
        ]
        refresh.refresh(trackers, self.cache)
        self.assertEqual(self.query.call_count, 2)
        self.assertEqual(self.render("context/projects"), "[ctx 1 a4] [inf 1 t2] [gdn 1 i3] > ")
        (self.base / "context-other").mkdir()
        self.assertEqual(self.render("context-other"), "[inf 1 t2] [gdn 1 i3] > ")
        (self.base / "infra/projects/test/TODO.md").write_text("")
        self.assertEqual(self.render(), "[inf 1 t2] [gdn 1 i3] > ")
        refresh.refresh(trackers, self.cache)
        self.assertEqual(self.query.call_count, 2)
        self.assertEqual(self.render(), "[inf 0 t2] [gdn 1 i3] > ")

    def counted(self, root):
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        return (root / ".cache/quire/counts").read_text().split("\t")[3:5]

    def test_counts_split_on_newlines_like_the_commands(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        todo = root / "projects/test/TODO.md"
        todo.write_bytes("- [ ] one\f- [ ] two\r- [ ] three\u2028- [ ] four\x1c- [ ] five\n".encode()
                         + b"- [ ] not UTF-8 \xff\n- [ ] last")
        (root / "inbox.md").write_text("# Inbox\n- one\v- two\x85- three\n\n- four")
        self.assertEqual(self.counted(root), ["3", "2"])
        grep = subprocess.run(["grep", "-c", "^- ", root / "inbox.md"], capture_output=True, text=True,
                              env=dict(os.environ, LC_ALL="C"))
        self.assertEqual(grep.stdout, "2\n")
        # The commands follow a symlink to a regular file, so the count does too.
        shared = self.base / "shared.md"
        todo.rename(shared)
        todo.symlink_to(shared)
        self.assertEqual(self.counted(root), ["3", "2"])

    def test_unreadable_journal_files_show_unknown_counts(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        todo = root / "projects/test/TODO.md"
        big = self.base / "big.md"
        with big.open("wb") as file:
            file.write(b"- [ ] one\n")
            file.truncate(refresh.MAX_FILE_BYTES + 1)

        def fifo(path):
            os.mkfifo(path)

        def oversized_link(path):
            path.symlink_to(big)

        def device_link(path):
            path.symlink_to(os.devnull)

        for arrange in (fifo, oversized_link, device_link, Path.mkdir):
            for path in (todo, root / "inbox.md"):
                with self.subTest(arrange=arrange.__name__, path=path.name):
                    saved = path.read_bytes()
                    path.unlink()
                    arrange(path)
                    try:
                        self.assertEqual(self.counted(root), ["?", "?"])
                    finally:
                        if path.is_dir() and not path.is_symlink():
                            path.rmdir()
                        else:
                            path.unlink()
                        path.write_bytes(saved)
        self.assertEqual(self.counted(root), ["1", "0"])
        # A file at the limit is counted. One that grows past it while being read is not.
        big.write_bytes(b"- [ ] one\n" + b"x" * (refresh.MAX_FILE_BYTES - 10))
        self.assertEqual(refresh.count_lines(big, b"- [ ] "), 1)
        big.write_bytes(b"x" * (refresh.MAX_FILE_BYTES + 1))
        empty = self.base / "empty"
        empty.touch()
        with patch.object(refresh.os, "fstat", return_value=empty.stat()), \
                self.assertRaisesRegex(ValueError, "larger than"):
            refresh.count_lines(big, b"- [ ] ")

    def test_config_and_asana_reads_are_bounded(self):
        root = self.base / "garden"
        os.mkfifo(root / "quire.toml")
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn("quire.toml", result.stderr)
        trackers = self.configure('[ctx]\npath="context"\nvisibility="always"\nasana=true')
        (self.base / "context/.cache").mkdir()
        os.mkfifo(self.base / "context/.cache/asana")
        refresh.refresh(trackers, self.cache)
        self.assertIn("\ta?\t", self.counts.read_text())

    def test_attention_and_stale_cache(self):
        trackers = self.configure('[inf]\npath="infra"\nvisibility="attention"')
        refresh.refresh(trackers, self.cache)
        self.assertEqual(self.render(), "> ")
        (self.base / "infra/inbox.md").write_text("# Inbox\n- one\n")
        refresh.refresh(trackers, self.cache)
        self.assertEqual(self.render(), "[inf 1 inbox:1] > ")
        with worker_clock(time=lambda: 1):
            refresh.refresh(trackers, self.cache)
        self.assertEqual(self.render(), "[inf 1 inbox:1 ~] > ")

    def journal_command(self, root, *args, **dates):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_AUTHOR_NAME="Test", GIT_COMMITTER_NAME="Test",
                   GIT_AUTHOR_EMAIL="test@example.org", GIT_COMMITTER_EMAIL="test@example.org", **dates)
        subprocess.run(args, cwd=root, env=env, check=True, capture_output=True)

    def test_git_marks_and_attention(self):
        root = self.base / "infra"
        trackers = self.configure('[inf]\npath="infra"\nvisibility="attention"')
        self.journal_command(root, "git", "init", "-q")
        self.journal_command(root, "git", "add", ".")
        for days in (0, 1, 2, 3):
            timestamp = int(time.time()) - days * 86400
            self.journal_command(root, "git", "commit", "-qm", "Journal update", "--allow-empty",
                                 GIT_COMMITTER_DATE=f"@{timestamp} +0000")
            refresh.refresh(trackers, self.cache)
            self.assertEqual(self.counts.read_text().split()[-2:], [str(timestamp), "0"])
            self.assertEqual(self.render(), f"[inf 1 {days}d] > " if days else "> ")

        (root / "notes.md").write_text("Untracked\n")
        self.journal_command(root, "git", "config", "status.showUntrackedFiles", "no")
        refresh.refresh(trackers, self.cache)
        self.assertEqual(self.render(), "[inf 1 3d!] > ")
        self.journal_command(root, "git", "add", "notes.md")
        self.journal_command(root, HERE.parent / "bin/quire", root, "dump", "New idea")
        refresh.refresh(trackers, self.cache)
        self.assertEqual(self.render(), "[inf 1 ! inbox:1] > ")
        (root / "inbox.md").write_text("# Inbox\n")
        refresh.refresh(trackers, self.cache)
        self.assertEqual(self.render(), "[inf 1 !] > ")
        self.journal_command(root, "git", "commit", "-qam", "Save notes")
        self.assertEqual(self.render(), "[inf 1 !] > ")
        refresh.refresh(trackers, self.cache)
        self.assertEqual(self.render(), "> ")

        with patch.object(refresh, "git_state", side_effect=AssertionError):
            refresh.refresh(self.configure('[inf]\npath="infra"\nvisibility="attention"\ngit=false'), self.cache)
        self.assertEqual(self.render(), "> ")
        with self.assertRaises(ValueError):
            self.configure('[inf]\nvisibility="always"\ngit="false"')

    def test_cache_hides_itself_from_git_status(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        self.journal_command(root, "git", "init", "-q")
        self.journal_command(root, "git", "add", ".")
        self.journal_command(root, "git", "commit", "-qm", "Journal")
        self.assertFalse((root / ".gitignore").exists())
        for _ in range(2):
            subprocess.run([sys.executable, "-B", HERE / "refresh.py", root], check=True, timeout=5)
            self.assertEqual((root / ".cache/quire/counts").read_text().split()[-1], "0")
        self.assertEqual((root / ".cache/quire/.gitignore").read_text(), "*\n")
        self.assertFalse((root / ".gitignore").exists())
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        status = subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=all"], cwd=root, env=env, text=True)
        self.assertEqual(status, "")
        # Other files under .cache stay visible. Only Quire's directory is hidden.
        (root / ".cache/asana").write_text("overdue=1\n")
        status = subprocess.check_output(["git", "status", "--porcelain"], cwd=root, env=env, text=True)
        self.assertEqual(status, "?? .cache/\n")

    def test_git_requires_a_committed_journal_root(self):
        trackers = self.configure('[inf]\npath="infra"\nvisibility="always"')
        self.journal_command(self.base, "git", "init", "-q")
        self.journal_command(self.base, "git", "commit", "--allow-empty", "-qm", "Parent")
        root = self.base / "infra"
        for state in ("nested", "empty", "committed"):
            if state == "empty":
                self.journal_command(root, "git", "init", "-q")
            if state == "committed":
                self.journal_command(root, "git", "add", ".")
                self.journal_command(root, "git", "commit", "-qm", "Journal")
            with patch.dict(os.environ, GIT_DIR=str(self.base / ".git"), GIT_WORK_TREE=str(self.base)):
                refresh.refresh(trackers, self.cache)
            self.assertEqual(self.render(), "[inf 1] > ")
            self.assertEqual(self.counts.read_text().split()[-2] == "-", state != "committed")

    def test_commit_time_outside_reader_range_keeps_the_badge(self):
        root = self.base / "infra"
        trackers = self.configure('[inf]\npath="infra"\nvisibility="always"')
        self.journal_command(root, "git", "init", "-q")
        (root / "notes.md").write_text("Untracked\n")
        now = int(time.time())
        for timestamp, written in [(9999999999999, "-"), (now + 2 * 86400, "-"),
                                   (now + 3600, str(now + 3600)), (0, "0")]:
            with self.subTest(timestamp=timestamp):
                self.journal_command(root, "git", "commit", "-qm", "Journal update", "--allow-empty",
                                     GIT_COMMITTER_DATE=f"@{timestamp} +0000")
                refresh.refresh(trackers, self.cache)
                dirty = "0" if written == "-" else "1"
                self.assertEqual(self.counts.read_text().rstrip("\n").split("\t")[-2:], [written, dirty])
                marks = "" if written == "-" else f" {now // 86400}d!" if timestamp == 0 else " !"
                self.assertEqual(self.render(), f"[inf 1{marks}] > ")

    def test_git_cache_fields(self):
        self.configure('[inf]\nvisibility="always"')
        row = "/\talways\tinf\t1\t1\ta1\t9999999999"
        self.counts.write_text(row + "\n")
        self.assertEqual(self.render(), "[inf 1 a1 inbox:1] > ")
        now = int(time.time())
        self.counts.write_text(f"{row}\t{now - 2 * 86400}\t1\n")
        self.assertEqual(self.render(), "[inf 1 a1 2d! inbox:1] > ")
        # A bad Git field drops the marks and keeps the rest of the badge.
        for fields in ("bad\t1", "1\t2", "1", "1234567890123\t1", "-\t1", "1\t1\t1",
                       "a[$(touch injected)]\t1", "1\t$(touch injected)"):
            with self.subTest(fields=fields):
                self.counts.write_text(f"{row}\t{fields}\n")
                self.assertEqual(self.render(), "[inf 1 a1 inbox:1] > ")
        self.assertFalse(list(self.base.rglob("injected")))

    def test_invalid_cache_data(self):
        self.config.write_text('[inf]\nvisibility="always"\n')
        self.counts.write_text("/\talways\t$(false)\t1\t0\t-\t9999999999\n")
        self.assertEqual(self.render(), "> ")

    def test_reader_bounds_rows_and_line_length(self):
        self.config.write_text('[inf]\nvisibility="always"\n')

        def row(label, root="/"):
            return f"{root}\talways\t{label}\t1\t0\t-\t9999999999\n"

        def labels():
            return self.render().removesuffix("> ").replace("[", "").replace(" 1]", "").split()

        # Only the first 64 lines of a file are read, valid or not.
        self.counts.write_text(row("a") * 64 + row("b") * 200_000)
        self.assertEqual(labels(), ["a"] * 64)
        self.counts.write_text("junk\n" * 63 + row("a") + row("b"))
        self.assertEqual(labels(), ["a"])
        # The fields of a line may hold up to 8183 characters. A longer line
        # ends the file, so its tail is never parsed as a row of its own.
        fixed = len(row("b", "")) - 7
        self.counts.write_text(row("a") + row("b", "/" * (8183 - fixed)) + row("c"))
        self.assertEqual(labels(), ["a", "b", "c"])
        tail = "\t".join(["x" * 8192, "always", "tail", "1", "0", "-", "9999999999"])
        for long in (row("b", "/" * (8184 - fixed)), row("b", "/" * 100_000), tail + "\n"):
            self.counts.write_text(row("a") + long + row("c"))
            self.assertEqual(labels(), ["a"])
        self.counts.write_text("x" * 5_000_000)
        self.assertEqual(labels(), [])
        # A final line without a newline may be cut short, so it is not shown.
        self.counts.write_text(row("a") + row("b").rstrip("\n"))
        self.assertEqual(labels(), ["a"])

    def test_missing_partial_and_failed_trackers(self):
        trackers = self.configure("""
            [ctx]
            path = "context"
            visibility = "always"
            asana = true
            [inf]
            path = "infra"
            visibility = "always"
            todoist = "Overdue"
            [gdn]
            path = "garden"
            visibility = "attention"
            issues = "owner/garden"
        """)
        self.query.side_effect = [
            {"results": [], "nextCursor": "more"}, {"incomplete_results": True, "total_count": 5},
            [{"id": "1"}], {"incomplete_results": False, "total_count": 0},
            FileNotFoundError(), subprocess.TimeoutExpired("gh", 15),
        ]
        for now, display in [(1, "[ctx 1 a?] [inf 1 t?] [gdn 1 i?] > "),
                             (601, "[ctx 1 a?] [inf 1 t1] > "),
                             (1201, "[ctx 1 a?] [inf 1 t1~] [gdn 1 i0~] > ")]:
            with worker_clock(monotonic=lambda now=now: now):
                refresh.refresh(trackers, self.cache)
            self.assertEqual(self.render(), display)


if __name__ == "__main__":
    unittest.main()
