"""Offline tests. Each test gets a private set of quires and a fresh cache."""

from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
import fcntl
import hashlib
import io
import itertools
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import refresh

HERE = Path(__file__).resolve().parent

# Badge colours are the caller's own choice for their prompt. Drop it so the
# expected prompts below hold whatever the shell running the tests has set.
os.environ.pop("QUIRE_PROMPT_COLOR", None)
os.environ.pop("QUIRE_PROMPT_CHECKS", None)
os.environ.pop("QUIRE_CHECKS_COLOR", None)
# Each test names a cache home of its own. Nothing can be created under this
# one, so a test that reached it would fail before touching the real cache.
os.environ["XDG_CACHE_HOME"] = os.devnull + "/quire tests"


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
        # The worker and every shell started here keep their caches in this
        # directory, outside the journals.
        caches = tempfile.TemporaryDirectory(prefix="prompt caches ")
        self.addCleanup(caches.cleanup)
        self.cache_home = Path(caches.name)
        self.enterContext(patch.dict(os.environ, XDG_CACHE_HOME=caches.name))
        self.cache = self.cache_of(self.base)
        self.cache.mkdir(mode=0o700, parents=True)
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
        quires, invalid = refresh.load(self.config)
        if invalid:
            raise ValueError(invalid)
        return [refresh.Tracker(w) for w in quires]

    def digest_only_path(self):
        """Make a PATH that holds the command that names a cache and nothing else."""
        tools = self.base / "digest tools"
        tools.mkdir(exist_ok=True)
        for name in ("sha256sum", "shasum"):
            found = shutil.which(name)
            if found and not (tools / name).exists():
                (tools / name).symlink_to(found)
        return str(tools)

    def cache_of(self, root):
        """Name the cache directory of the journal at root, from the documented layout."""
        digest = hashlib.sha256(os.fsencode(os.path.realpath(root))).hexdigest()
        return self.cache_home / "quire" / digest

    def asana_file(self, name):
        """Name the Asana file of the journal `name` and make its directory."""
        cache = self.cache_of(self.base / name)
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        return cache / "asana"

    def test_journal_configs_and_custom_position(self):
        install = HERE / "install"
        for name, label in [("context", "ctx"), ("infra", "inf"), ("garden", "gdn")]:
            quire = self.base / name
            subprocess.run([install, quire, label], check=True, capture_output=True)
            self.assertEqual({f.name for f in quire.iterdir()}, {"quire.toml", "projects", "inbox.md"})
            if name != "context":  # no cache yet
                subprocess.run([sys.executable, "-B", HERE / "refresh.py", quire], check=True)
                self.assertTrue((self.cache_of(quire) / "counts").is_file())
                # A refresh writes nothing into the journal.
                self.assertEqual({f.name for f in quire.iterdir()}, {"quire.toml", "projects", "inbox.md"})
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
        # The cache is named after the path, so a renamed journal starts
        # with none and shows no badge until its next refresh.
        output = subprocess.check_output(
            ["bash", "--norc", "-c", script, "test", HERE, "my garden"], cwd=self.base, text=True)
        self.assertEqual(output, "git > ")
        subprocess.run([sys.executable, "-B", HERE / "refresh.py", self.base / "my garden"], check=True)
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
        refresh.refresh([refresh.Tracker(w) for w in refresh.load(self.config)[0]], self.cache)
        script = r"""
            set -eu
            source "$1/prompt.sh"
            draw() {
                local hook
                for hook in "${PROMPT_COMMAND[@]}"; do eval "$hook"; done
                printf '%s\n' "${PS1@P}"
            }
            PROMPT_COMMAND='PS1="rebuilt> "'
            quire_prompt_enable "$2"
            PATH=/nonexistent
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

    def render(self, directory=".", colour=None):
        # A prompt must render without access to external commands or trackers.
        env = dict(os.environ)
        if colour is not None:
            env["QUIRE_PROMPT_COLOR"] = colour
        script = """
            set -eu
            source "$1/prompt.sh"
            cd -- "$2/$3"
            PS1='> '
            PROMPT_COMMAND='existing_hook'
            quire_prompt_enable "$2"
            quire_prompt_enable "$2"
            [[ ${PROMPT_COMMAND[*]} == 'existing_hook quire_prompt_update' ]]
            PATH=/nonexistent
            quire_prompt_update
            printf '%s' "${PS1@P}"
        """
        return subprocess.check_output(["bash", "--norc", "-c", script, "test", HERE, self.base, directory],
                                       cwd=self.base, text=True, env=env)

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
        # The row also carries the resolved path, so the target matches too.
        self.assertEqual(self.render("infra"), "[inf 1] > ")
        self.assertEqual(self.render("infra/projects/test"), "[inf 1] > ")
        (self.base / "infra-other").mkdir()
        self.assertEqual(self.render("infra-other"), "> ")
        self.assertEqual(self.render(), "> ")

    def local_badge(self, register, navigate):
        script = r"""
            set -eu
            source "$1/prompt.sh"
            quire_prompt_enable "$2"
            PATH=/nonexistent
            cd -- "$3"
            quire_prompt_update
            printf '%s' "$QUIRE_PROMPT"
        """
        return subprocess.check_output(["bash", "--norc", "-c", script, "test", HERE, register, navigate],
                                       cwd=self.base, text=True)

    def test_local_matches_a_symlink_and_its_target(self):
        # The temporary directory may itself sit behind a symlink, as /tmp
        # and /var do on macOS. Start from the physical path so that `real`
        # has no symlink in it and `link` has exactly one.
        base = Path(os.path.realpath(self.base))
        real, link, other = base / "infra", base / "shortcut", base / "second"
        link.symlink_to(real)
        other.symlink_to(real)
        (real / "quire.toml").write_text('[inf]\nvisibility="local"\n')
        counts = self.cache_of(real) / "counts"
        forms = {"link": link, "real": real}
        for refreshed, registered, entered in itertools.product(forms, repeat=3):
            with self.subTest(refresh=refreshed, register=registered, enter=entered):
                counts.unlink(missing_ok=True)
                subprocess.run([sys.executable, "-B", HERE / "refresh.py", forms[refreshed]], check=True)
                fields = counts.read_text().rstrip("\n").split("\t")
                # The resolved path is written only where it adds a name.
                expected = [str(link), "local", "inf", "1", "0", "-", fields[6], "-", "0", str(real)]
                self.assertEqual(fields, expected if refreshed == "link" else [str(real), *expected[1:9]])
                # Only a shell that enters through a symlink which neither the
                # refresh nor its own registration named has nothing to match.
                unknown = (refreshed, registered, entered) == ("real", "real", "link")
                shown = "" if unknown else "[inf 1] "
                for inside in ("", "projects", "projects/test"):
                    self.assertEqual(self.local_badge(forms[registered], forms[entered] / inside), shown)
                # A symlink that nothing was told about never matches.
                self.assertEqual(self.local_badge(forms[registered], other / "projects"), "")
                self.assertEqual(self.local_badge(forms[registered], base), "")

    def test_local_matches_a_configured_subdirectory_under_the_registered_name(self):
        base = Path(os.path.realpath(self.base))
        real, link = base / "infra", base / "shortcut"
        link.symlink_to(real)
        (real / "quire.toml").write_text('[inf]\npath="projects"\nvisibility="local"\n')
        subprocess.run([sys.executable, "-B", HERE / "refresh.py", real], check=True)
        # The configured directory holds no journal files, so the counts are unknown.
        shown = "[inf ? inbox:?] "
        self.assertEqual(self.local_badge(link, link / "projects/test"), shown)
        self.assertEqual(self.local_badge(link, real / "projects"), shown)
        self.assertEqual(self.local_badge(real, link / "projects"), "")
        self.assertEqual(self.local_badge(link, link), "")
        (real / "projects-other").mkdir()
        self.assertEqual(self.local_badge(link, link / "projects-other"), "")

    def test_registered_name_needs_a_whole_directory_prefix(self):
        # The row's directory is beside the registered one and shares the
        # start of its name. Swapping the prefix must not give "shortcut-other".
        base = Path(os.path.realpath(self.base))
        real, link, beside = base / "infra", base / "shortcut", base / "infra-other"
        link.symlink_to(real)
        beside.mkdir()
        (base / "shortcut-other").mkdir()
        (real / "quire.toml").write_text('[inf]\npath="../infra-other"\nvisibility="local"\n')
        subprocess.run([sys.executable, "-B", HERE / "refresh.py", real], check=True)
        self.assertEqual(self.local_badge(link, beside), "[inf ? inbox:?] ")
        self.assertEqual(self.local_badge(link, base / "shortcut-other"), "")
        self.assertEqual(self.local_badge(link, link), "")

    def test_registered_directory_with_pattern_characters_is_plain_text(self):
        base = Path(os.path.realpath(self.base))
        for name in ("jour[n]al", "jour*", "jour?al"):
            real, link = base / name, base / f"link to {name}"
            shutil.copytree(base / "infra", real)
            link.symlink_to(real)
            # A directory the name would match if it were read as a pattern.
            (base / "journal").mkdir(exist_ok=True)
            with self.subTest(name=name):
                for path, shown in ((".", "[inf 1] "), ("projects", "[inf ? inbox:?] ")):
                    (real / "quire.toml").write_text(f'[inf]\npath="{path}"\nvisibility="local"\n')
                    subprocess.run([sys.executable, "-B", HERE / "refresh.py", real], check=True)
                    self.assertEqual(self.local_badge(link, link / "projects/test"), shown)
                    self.assertEqual(self.local_badge(link, real / "projects"), shown)
                    self.assertEqual(self.local_badge(link, base / "journal"), "")

    def test_each_registered_journal_keeps_its_own_resolved_path(self):
        base = Path(os.path.realpath(self.base))
        for name in ("infra", "garden", "context"):
            (base / f"to {name}").symlink_to(base / name)
            (base / name / "quire.toml").write_text(f'[{name[:3]}]\nvisibility="local"\n')
            subprocess.run([sys.executable, "-B", HERE / "refresh.py", base / name], check=True)
        # The first and last are registered through symlinks, the middle one
        # by its own path. Each refresh used the target.
        script = r"""
            set -eu
            source "$1/prompt.sh"
            quire_prompt_enable "to infra"
            quire_prompt_enable garden
            quire_prompt_enable "to context"
            PATH=/nonexistent
            for directory in "to infra" "to garden" "to context" infra garden context .; do
                builtin cd -- "$2/$directory/projects" 2>/dev/null || builtin cd -- "$2"
                quire_prompt_update
                printf '%s=%s\n' "$directory" "$QUIRE_PROMPT"
            done
        """
        output = subprocess.check_output(["bash", "--norc", "-c", script, "test", HERE, base],
                                         cwd=base, text=True)
        self.assertEqual(output.splitlines(), [
            "to infra=[inf 1] ", "to garden=", "to context=[con 1] ",
            "infra=[inf 1] ", "garden=[gar 1] ", "context=[con 1] ", ".=",
        ])

    def test_resolved_path_is_left_out_when_the_reader_could_not_use_it(self):
        target = self.base / "tab\there"
        target.mkdir()
        (self.base / "shortcut").symlink_to(target)
        (self.base / "plain").symlink_to(self.base / "infra")
        trackers = self.configure('''
            [tab]
            path = "shortcut"
            visibility = "local"
            [inf]
            path = "plain"
            visibility = "local"
        ''')
        refresh.refresh(trackers, self.cache)
        rows = [line.split("\t") for line in self.counts.read_text().splitlines()]
        self.assertEqual([len(row) for row in rows], [9, 10])
        self.assertEqual(rows[1][9], os.path.realpath(self.base / "infra"))
        # A row the reader would refuse for its length keeps the nine fields.
        nine = len("\t".join(rows[1][:9]).encode())
        for length, count in ((8190 - nine, 10), (8191 - nine, 9)):
            with patch.object(refresh.os.path, "realpath", return_value="/" * length):
                line = refresh.row(trackers[1])
            self.assertEqual(len(line.rstrip("\n").split("\t")), count)
            self.assertEqual(len(line), 8192 if count == 10 else nine + 1)
            self.counts.write_text(line + line)
            self.assertEqual(self.render("plain"), "[inf 1] [inf 1] > ")
        # The limit is counted in bytes, which Bash may also be counting.
        # This path has fewer characters than the limit and more bytes.
        wide = "/" + "\u00e9" * ((8190 - nine) // 2)
        self.assertLess(nine + 1 + len(wide), 8192)
        self.assertGreaterEqual(nine + 1 + len(wide.encode()), 8192)
        with patch.object(refresh.os.path, "realpath", return_value=wide):
            line = refresh.row(trackers[1])
        self.assertEqual(len(line.rstrip("\n").split("\t")), 9)
        with patch.object(refresh.os.path, "realpath", return_value=wide[:-1]):
            line = refresh.row(trackers[1])
        self.assertEqual(line.rstrip("\n").split("\t")[9], wide[:-1])

    def test_resolved_path_that_cannot_be_encoded_is_left_out(self):
        # A symlink target whose name is not valid UTF-8 resolves to a string
        # the cache file cannot hold. macOS refuses to create such a name, so
        # stand in for the resolved path.
        (self.base / "plain").symlink_to(self.base / "infra")
        trackers = self.configure('[inf]\npath="plain"\nvisibility="local"')
        with patch.object(refresh.os.path, "realpath", return_value="/real\udcff"):
            refresh.refresh(trackers, self.cache)
        fields = self.counts.read_text().rstrip("\n").split("\t")
        self.assertEqual(fields[:6], [str(self.base / "plain"), "local", "inf", "1", "0", "-"])
        self.assertEqual(len(fields), 9)
        self.assertEqual(self.render("plain"), "[inf 1] > ")
        # A name outside ASCII that can be encoded is still written.
        with patch.object(refresh.os.path, "realpath", return_value="/r\u00e9al"):
            refresh.refresh(trackers, self.cache)
        self.assertEqual(self.counts.read_text().rstrip("\n").split("\t")[9], "/r\u00e9al")

    def test_configured_path_with_a_nul_is_refused(self):
        # Bash's read drops a NUL, so a row for "a\0b" would show its badge
        # inside "ab". The entry is refused like one with a tab or a newline,
        # and the other section keeps its badge.
        root = self.base / "infra"
        (root / "quire.toml").write_text(
            '[good]\nvisibility="always"\n[bad]\npath="a\\u0000b"\nvisibility="local"\n')
        for mode in ((), ("--diagnose",)):
            result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, *mode],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 3, mode)
            self.assertNotIn("cannot load", result.stderr)
            self.assertIn("bad: unsupported path", result.stderr)
            self.assertNotIn("Configuration valid", result.stdout)
            rows = [line.split("\t") for line in (self.cache_of(root) / "counts").read_text().splitlines()]
            self.assertEqual([row[2:5] for row in rows], [["good", "1", "0"]])
        # A running worker keeps refreshing the other row after the edit.
        self.config.write_text('[inf]\npath="infra"\nvisibility="always"')
        snapshots = []

        def edit(interval):
            snapshots.append(self.counts.read_text())
            (self.base / "infra/inbox.md").write_text("- changed\n")
            self.config.write_text('[inf]\npath="infra"\nvisibility="always"\n'
                                   '[bad]\npath="a\\u0000b"\nvisibility="always"\n')
            if len(snapshots) == 2:
                (self.cache / "stop").touch()

        with patch.object(sys, "argv", ["refresh.py", str(self.base), "--watch"]), \
                worker_clock(sleep=edit):
            refresh.main()
        self.assertIn("\tinf\t1\t0\t", snapshots[0])
        self.assertIn("\tinf\t1\t1\t", snapshots[1])
        self.assertEqual(len(snapshots[1].splitlines()), 1)
        self.assertNotIn(b"\0", self.counts.read_bytes())
        lines = [line.split(" ", 3)[3] for line in (self.cache / "log").read_text().splitlines()]
        self.assertEqual(lines, ["config: left out bad: invalid settings, which --diagnose names"])

    def test_invalid_sections_are_all_named_and_the_rest_refresh(self):
        root = self.base / "infra"
        bad = {
            "vis": ('visibility="sometimes"', "vis: invalid visibility"),
            "typo": ('visiblity="always"', "typo: unknown setting 'visiblity'"),
            "none": ('git=false', "none: missing visibility"),
            "two": ('visibility="always"\ntodoist="home"\nissues="o/r"', "two: choose one tracker"),
            "repo": ('visibility="always"\nissues=5', "repo: use owner/repo for issues"),
            "place": ('visibility="always"\npath=5', "place: expected path string"),
            "nested": ('visibility="always"\n[nested.more]\nx=1', "nested: unknown setting 'more'"),
            '"Not A Label"': ('visibility="always"',
                              "'Not A Label': use lowercase letters and digits for prompt labels"),
            # A section that is switched off is still checked.
            "hidden": ('visibility="off"\ngit="no"', "hidden: expected git boolean"),
        }
        text = '[good]\nvisibility="always"\n' + "".join(
            f"[{label}]\n{settings}\n" for label, (settings, _) in bad.items())
        (root / "quire.toml").write_text(text)
        counts = self.cache_of(root) / "counts"

        def run(*mode):
            return subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, *mode],
                                  capture_output=True, text=True, timeout=10)

        def named(result):
            self.assertIn("show no badge", result.stderr)
            for _, line in bad.values():
                self.assertIn(f"  {line}\n", result.stderr)
            self.assertNotIn("good:", result.stderr)
            self.assertNotIn("cannot load", result.stderr)

        # A one-time refresh writes the valid row and returns 3.
        result = run()
        self.assertEqual(result.returncode, 3, result.stderr)
        named(result)
        rows = [line.split("\t") for line in counts.read_text().splitlines()]
        self.assertEqual([row[2:5] for row in rows], [["good", "1", "0"]])
        # The diagnostic check names them, goes on to check the cache and
        # returns 3 without refreshing.
        counts.unlink()
        result = run("--diagnose")
        self.assertEqual(result.returncode, 3, result.stderr)
        named(result)
        self.assertNotIn("Configuration valid", result.stdout)
        self.assertIn("Cache writable. No refresh is running.", result.stdout)
        self.assertFalse(counts.exists())
        # A held lock hides neither the sections nor the status.
        with open(self.cache_of(root) / "registration", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            for mode in ((), ("--diagnose",)):
                result = run(*mode)
                self.assertEqual(result.returncode, 3, result.stderr)
                named(result)
                self.assertIn("already running", result.stderr)
        self.assertFalse(counts.exists())
        # With every section invalid the file is written empty.
        counts.write_text("planted\n")
        (root / "quire.toml").write_text('[a]\nvisibility="never"\n[b]\nasana="yes"\nvisibility="always"\n')
        result = run()
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("  a: invalid visibility\n", result.stderr)
        self.assertIn("  b: expected asana boolean or todoist filter name\n", result.stderr)
        self.assertEqual(counts.read_text(), "")
        # A valid file still returns 0 and says so.
        (root / "quire.toml").write_text('[good]\nvisibility="always"\n')
        result = run("--diagnose")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertIn("Configuration valid and cache writable.", result.stdout)
        self.assertEqual((run().returncode, counts.read_text().split("\t")[2]), (0, "good"))
        # A false or empty value where a tracker goes means no tracker.
        for value in ("false", "0", "0.0", "[]", "{}", '""'):
            (root / "quire.toml").write_text(f'[good]\nvisibility="always"\nissues={value}\n')
            result = run()
            self.assertEqual((result.returncode, result.stderr), (0, ""), value)
            self.assertEqual(counts.read_text().split("\t")[2:6], ["good", "1", "0", "-"], value)
        # A failure that is not about a section has another status.
        counts.unlink()
        counts.mkdir()
        result = run()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertNotIn("show no badge", result.stderr)

    def test_errors_outside_one_section_fail_the_whole_file(self):
        root = self.base / "infra"
        counts = self.cache_of(root) / "counts"
        good = '[good]\nvisibility="always"\n'
        files = {
            # Not TOML, as a half-typed line is.
            good + '[bad]\nvisibility="alw': "cannot load",
            # TOML refuses a label defined twice, so no rule is needed here.
            good + '[good]\nvisibility="local"\n': "cannot load",
            # A setting above the first header belongs to no section.
            'visibility="always"\n' + good: "'visibility': expected a section",
            'good2 = [1]\n' + good: "'good2': expected a section",
            good + '[[more]]\nvisibility="always"\n': "'more': expected a section",
        }
        # A dotted key or an inline table above the first header is a section.
        for text in ('a.visibility="always"\n', 'a = {visibility="always"}\n'):
            (root / "quire.toml").write_text(text + good)
            result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual((result.returncode, result.stderr), (0, ""), text)
            self.assertEqual([line.split("\t")[2] for line in counts.read_text().splitlines()], ["a", "good"])
            counts.unlink()
        for text, message in files.items():
            (root / "quire.toml").write_text(text)
            for mode in ((), ("--diagnose",)):
                result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, *mode],
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 2, text)
                self.assertIn("cannot load", result.stderr)
                self.assertIn(message, result.stderr)
                self.assertNotIn("show no badge", result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertFalse(counts.exists())

    def test_invalid_label_is_reported_in_ascii_and_kept_out_of_the_log(self):
        self.config.write_text('[inf]\npath="infra"\nvisibility="always"\n'
                               '["caf\u00e9 \\u001b[31m' + "x" * 80 + '"]\nvisibility="always"\n'
                               '[bad]\nvisibility="x"\n')
        quires, invalid = refresh.load(self.config)
        self.assertEqual([quire.label for quire in quires], ["inf"])
        lines = refresh.invalid_lines(invalid)
        self.assertTrue(all(line.isascii() and line.isprintable() and len(line) < 120 for line in lines), lines)
        self.assertTrue(lines[0].startswith(r"'caf\xe9 \x1b[31mxxx"), lines)
        self.assertEqual(lines[1], "bad: invalid visibility")
        self.watch_cycles(self.base, lambda: None)
        lines = [line.split(" ", 3)[3] for line in (self.cache / "log").read_text().splitlines()]
        self.assertEqual(lines, ["config: left out bad and 1 section with an invalid label: "
                                 "invalid settings, which --diagnose names"])

    def test_reports_of_invalid_sections_are_bounded(self):
        # A label of valid form can be as long as the file allows, and a
        # file under 1 MiB can hold many thousands of sections.
        long = "a" * 3000
        many = "".join(f'[s{number}]\nvisibility="x"\n' for number in range(50))
        self.config.write_text(f'[inf]\npath="infra"\nvisibility="always"\n[{long}]\nvisibility="x"\n'
                               f'["Not one"]\nvisibility="x"\n["Nor this"]\nvisibility="x"\n' + many)
        quires, invalid = refresh.load(self.config)
        self.assertEqual(([quire.label for quire in quires], len(invalid)), (["inf"], 53))
        lines = refresh.invalid_lines(invalid)
        self.assertEqual(len(lines), refresh.INVALID_SHOWN + 1)
        self.assertEqual(lines[0], "a" * 40 + "...: invalid visibility")
        self.assertEqual(lines[-1], f"and {53 - refresh.INVALID_SHOWN} more")
        self.assertTrue(all(len(line) < 120 for line in lines), lines)
        summary = refresh.invalid_summary(invalid)
        self.assertTrue(summary.startswith("a" * 40 + "... s0 s1 "), summary)
        self.assertTrue(summary.endswith(f"and {51 - refresh.INVALID_SHOWN} more "
                                         "and 2 sections with an invalid label"), summary)
        self.assertLess(len(summary), 300)
        # The same bounds through the commands and the log.
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", self.base, "--diagnose"],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(len(result.stderr.splitlines()), refresh.INVALID_SHOWN + 2)
        self.assertLess(len(result.stderr), 2000)
        self.watch_cycles(self.base, lambda: None)
        log = (self.cache / "log").read_text()
        self.assertEqual(len(log.splitlines()), 1)
        self.assertLess(len(log), 500)

    def test_journal_path_that_cannot_be_encoded_keeps_the_other_badges(self):
        # A directory whose name is not valid UTF-8 reaches the worker as a
        # string the cache file cannot hold. macOS refuses to create such a
        # name, so build the entry directly.
        bad = refresh.Tracker(refresh.Quire("bad", Path("/gone\udcff/journal"), "always", issues="o/r"))
        trackers = [bad, *self.configure('[inf]\npath="infra"\nvisibility="always"')]
        refresh.refresh(trackers, self.cache)
        # No row is written, so its tracker is not asked either.
        self.query.assert_not_called()
        rows = [line.split("\t") for line in self.counts.read_text().splitlines()]
        self.assertEqual([row[2:5] for row in rows], [["inf", "1", "0"]])
        self.assertEqual(self.render(), "[inf 1] > ")
        # Both commands name the entry on standard error, in ASCII whatever
        # the terminal, and exit with 3 because a configured badge is missing.
        for mode in ((), ("--diagnose",)):
            output, errors = io.StringIO(), io.StringIO()
            with patch.object(sys, "argv", ["refresh.py", str(self.base), *mode]), \
                    patch.object(refresh, "load_trackers", return_value=(trackers, [])), \
                    redirect_stdout(output), redirect_stderr(errors), \
                    self.assertRaises(SystemExit) as stopped:
                refresh.main()
            self.assertEqual(stopped.exception.code, 3, mode)
            self.assertIn(": bad: no badge is written", errors.getvalue())
            self.assertIn(r"'/gone\udcff/journal'", errors.getvalue())
            self.assertNotIn("inf: ", errors.getvalue())
            self.assertNotIn("invalid sections", errors.getvalue())
            self.assertTrue(errors.getvalue().isascii())
            self.assertNotIn("bad: ", output.getvalue())
            # The file itself is valid, and the check says so.
            self.assertEqual("Configuration valid" in output.getvalue(), bool(mode))
        rows = [line.split("\t") for line in self.counts.read_text().splitlines()]
        self.assertEqual([row[2:5] for row in rows], [["inf", "1", "0"]])
        # The report is bounded like the one for invalid sections.
        # So is each line: a label is cut at its end and a path at its start.
        long = Path("/gone\udcff", "d" * 3000, "journal\u00e9")
        many = [refresh.Tracker(refresh.Quire("b" * 3000, long, "always")),
                *(refresh.Tracker(refresh.Quire(f"b{number}", Path("/gone\udcff"), "always"))
                  for number in range(1, refresh.INVALID_SHOWN + 5))]
        errors = io.StringIO()
        with patch.object(sys, "argv", ["refresh.py", str(self.base)]), \
                patch.object(refresh, "load_trackers", return_value=(many, [])), \
                redirect_stderr(errors), self.assertRaises(SystemExit) as stopped:
            refresh.main()
        self.assertEqual(stopped.exception.code, 3)
        lines = errors.getvalue().splitlines()
        self.assertEqual(len(lines), refresh.INVALID_SHOWN + 1)
        self.assertTrue(lines[-1].endswith("and 5 more whose path cannot be encoded."), lines[-1])
        self.assertTrue(lines[0].startswith("refresh.py: " + "b" * 40 + "...: no badge is written, "
                                            "because the path '..." + "d" * 191 + r"/journal\xe9' cannot"),
                        lines[0])
        self.assertTrue(all(len(line) < 400 for line in lines), lines)
        self.assertTrue(errors.getvalue().isascii())
        self.assertEqual(self.counts.read_text(), "")
        # A running worker notes the entry once and again when the set changes.
        self.config.write_text("")
        loaded = [trackers, trackers, trackers, trackers[1:], trackers]
        with patch.object(refresh, "load_trackers", side_effect=lambda *args: (loaded.pop(0), [])):
            self.watch_cycles(self.base, *[lambda: None] * 4)
        self.assertFalse(loaded)
        log = (self.cache / "log").read_text()
        self.assertEqual(log.count("refresh: left out bad: the cache file cannot encode the path\n"), 2)
        self.assertEqual(len(log.splitlines()), 2)
        self.assertNotIn("gone", log)
        self.query.assert_not_called()

    def test_resolving_error_costs_only_the_resolved_path(self):
        (self.base / "plain").symlink_to(self.base / "infra")
        trackers = self.configure('[inf]\npath="plain"\nvisibility="local"')
        for error in (OSError(63, "File name too long"), ValueError("embedded null byte")):
            with patch.object(refresh.os.path, "realpath", side_effect=error):
                refresh.refresh(trackers, self.cache)
            fields = self.counts.read_text().rstrip("\n").split("\t")
            self.assertEqual(fields[:6], [str(self.base / "plain"), "local", "inf", "1", "0", "-"])
            self.assertEqual(len(fields), 9)
            self.counts.unlink()

    def test_journal_path_outside_the_locale_encoding_keeps_the_other_badges(self):
        # A real run of the same failure on any system: with an ASCII locale
        # the cache file cannot hold a name that is valid UTF-8 either.
        root = self.base / "caf\u00e9"
        root.mkdir()
        (root / "quire.toml").write_text(
            f"[bad]\nvisibility='always'\n[inf]\npath='{self.base / 'infra'}'\nvisibility='always'\n")
        env = dict(os.environ, LC_ALL="C", PYTHONUTF8="0", PYTHONCOERCECLOCALE="0")
        left_out = b"refresh.py: bad: no badge is written, because the path "
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root],
                                env=env, capture_output=True)
        # A configured badge is missing, so the status is 3, as for an
        # invalid section. The message tells the two apart.
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr.count(left_out), 1, result.stderr)
        self.assertNotIn(b"invalid sections", result.stderr)
        self.assertNotIn(b"inf: ", result.stderr)
        self.assertTrue(result.stderr.isascii())
        rows = [line.split(b"\t") for line in (self.cache_of(root) / "counts").read_bytes().splitlines()]
        self.assertEqual([row[2:5] for row in rows], [[b"inf", b"1", b"0"]])
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, "--diagnose"],
                                env=env, capture_output=True)
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(result.stderr.count(left_out), 1, result.stderr)
        self.assertNotIn(b"inf: ", result.stderr)
        self.assertTrue(result.stderr.isascii())
        self.assertNotIn(b"bad: ", result.stdout)
        # The file is valid, so the last line still says so.
        self.assertIn(b"Configuration valid and cache writable.", result.stdout)
        # A watcher holding the lock must not hide the entry or the status.
        for mode in ((), ("--diagnose",)):
            with open(self.cache_of(root) / "registration", "a") as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, *mode],
                                        env=env, capture_output=True)
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertIn(b"already running", result.stderr)
            self.assertNotIn(b"Configuration valid", result.stdout)
            self.assertEqual(result.stderr.count(left_out), 1, result.stderr)

    def test_invalid_section_and_unencodable_path_are_both_reported(self):
        # One status for a missing badge of either kind, and both messages.
        root = self.base / "caf\u00e9"
        root.mkdir()
        (root / "quire.toml").write_text(
            f"[bad]\nvisibility='always'\n[worse]\nvisibility='x'\n"
            f"[inf]\npath='{self.base / 'infra'}'\nvisibility='always'\n")
        env = dict(os.environ, LC_ALL="C", PYTHONUTF8="0", PYTHONCOERCECLOCALE="0")
        for mode in ((), ("--diagnose",)):
            result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, *mode],
                                    env=env, capture_output=True)
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertIn(b"invalid sections of ", result.stderr)
            self.assertIn(b"  worse: invalid visibility\n", result.stderr)
            self.assertIn(b"refresh.py: bad: no badge is written, because the path ", result.stderr)
            self.assertTrue(result.stderr.isascii())
            self.assertNotIn(b"bad: ", result.stdout)
            self.assertNotIn(b"worse", result.stdout)
            if mode:
                self.assertIn(b"Cache writable. No refresh is running.", result.stdout)
                self.assertNotIn(b"Configuration valid", result.stdout)
            else:
                self.assertEqual(result.stdout, b"")
        rows = [line.split(b"\t") for line in (self.cache_of(root) / "counts").read_bytes().splitlines()]
        self.assertEqual([row[2:5] for row in rows], [[b"inf", b"1", b"0"]])
        # An unusable cache is found after both reports, and exits with 2.
        blocked = self.base / "not a directory"
        blocked.write_text("")
        for mode in ((), ("--diagnose",)):
            result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, *mode],
                                    env=dict(env, XDG_CACHE_HOME=str(blocked)), capture_output=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(b"cannot use the cache", result.stderr)
            self.assertIn(b"invalid sections of ", result.stderr)
            self.assertIn(b"refresh.py: bad: no badge is written, because the path ", result.stderr)
        # A file that fails whole still exits with 2, before either report.
        (root / "quire.toml").write_text("[bad\n")
        for mode in ((), ("--diagnose",)):
            result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, *mode],
                                    env=env, capture_output=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertNotIn(b"no badge is written", result.stderr)

    def test_journal_directory_named_in_bytes_keeps_the_other_badges(self):
        # The same case with a real directory, where the file system allows
        # one. The registered directory holds the unusable name, so its own
        # badge is left out and a badge for a directory elsewhere is written.
        root = os.fsencode(self.base) + b"/caf\xe9"
        try:
            os.mkdir(root)
        except OSError:
            self.skipTest("this file system refuses a name that is not UTF-8")
        os.mkdir(root + b"/projects")
        with open(root + b"/inbox.md", "w") as inbox:
            inbox.write("- thought\n")
        with open(root + b"/quire.toml", "w") as config:
            config.write(f"[bad]\nvisibility='always'\n[inf]\npath='{self.base / 'infra'}'\nvisibility='always'\n")
        # Fix the encoding of the cache file, whatever locale runs the tests.
        env = dict(os.environ, PYTHONUTF8="1")
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root],
                                env=env, capture_output=True)
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn(rb"caf\udce9", result.stderr)
        with open(self.cache_of(os.fsdecode(root)) / "counts", "rb") as counts:
            rows = [line.split(b"\t") for line in counts.read().splitlines()]
        self.assertEqual([row[2:5] for row in rows], [[b"inf", b"1", b"0"]])
        self.assertEqual(rows[0][0], os.fsencode(self.base / "infra"))
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, "--diagnose"],
                                env=env, capture_output=True)
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn(b"bad: ", result.stderr)
        self.assertIn(rb"caf\udce9", result.stderr)
        self.assertNotIn(b"inf: ", result.stderr)
        self.assertNotIn(b"bad: ", result.stdout)

    def test_relative_refresh_names_the_cache_the_shell_names(self):
        # `refresh.py .` must spell the directory as the shell does. The
        # name on disk resolves a symlink and, where the file system
        # ignores case, can differ in case from the one that was typed.
        base = Path(os.path.realpath(self.base))
        real = base / "Journal"
        shutil.copytree(base / "infra", real)
        (real / "quire.toml").write_text('[inf]\nvisibility="always"\n')
        (base / "shortcut").symlink_to(real)
        spellings = ["Journal", "shortcut"]
        if (base / "JOURNAL").exists():
            spellings.append("JOURNAL")
        script = r"""
            source "$1"
            cd -- "$2" || exit
            "$3" -B "${1%/*}/refresh.py" . || exit
            quire_prompt_enable .
            printf '%s' "$QUIRE_PROMPT"
        """
        for spelling in spellings:
            with self.subTest(spelling=spelling):
                self.assertEqual(self.bash(script, base / spelling, sys.executable), (0, "[inf 1] ", ""))
                # Every spelling reaches the cache named for the directory on disk.
                counts = self.cache_of(real) / "counts"
                self.assertEqual(counts.read_text().split("\t")[0], str(base / spelling))
                counts.unlink()
        # A PWD that does not name the working directory is not used.
        for pwd in (str(base / "garden"), "Journal", "", str(base / "absent")):
            with patch.dict(os.environ, PWD=pwd), patch.object(refresh.os, "getcwd", return_value="/somewhere"):
                self.assertEqual(refresh.logical("a/../b"), Path("/somewhere/b"))
        with patch.dict(os.environ, PWD=str(base / "absent")):
            self.assertEqual(refresh.logical("/x/y/../z"), Path("/x/z"))
        if len(spellings) < 3:
            self.skipTest("this file system tells names apart by case")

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
                    cache=$(quire_prompt_cache "$journal")
                    until [[ -s $cache/counts ]]; do sleep 0.03; done
                    if [[ $EXIT_MARKER == first ]]; then
                        markers=("$cache/shell-$BASHPID-"*)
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
            self.assertEqual(refresh.read_record(self.cache_of(root) / "watcher", locked=True),
                             (root / "first.running").read_bytes())

        (self.cache_of(garden) / "stop").touch()
        wait_for((garden / "first").exists, "garden to stop")
        self.assertEqual((garden / "first.log").read_text(), "")
        for root in infra, garden:
            (root / "inbox.md").write_text("- new\n")
        counts = self.cache_of(infra) / "counts"
        wait_for(lambda: "\tinfra\t1\t1\t" in counts.read_text(), "infra to refresh")
        self.assertTrue((infra / "first.running").exists())
        counts = self.cache_of(garden) / "counts"
        self.assertIn("\tgarden\t1\t0\t", counts.read_text())
        register("restart", garden)
        wait_for(lambda: "\tgarden\t1\t1\t" in counts.read_text(), "garden to restart")
        self.assertTrue((garden / "restart.running").exists())

    def test_quire_watchers_from_an_unregistered_shell(self):
        python = self.base / ".venv/default/bin/python"
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
        env = dict(os.environ, HOME=str(self.base))
        script = 'source "${1%/*}/../shell.sh" && cd / && quire_watchers'
        empty = (0, "No Quire watchers running in this cache home.\n", "")
        absent = self.base / "missing"
        self.assertEqual(self.bash(script, env=dict(env, XDG_CACHE_HOME=str(absent))), empty)
        self.assertFalse(absent.exists())
        self.assertEqual(self.bash(script + " extra", env=env), (2, "", "usage: quire_watchers\n"))
        self.assertEqual(self.bash(script, env=dict(env, HOME=str(absent)))[0], 1)
        for extra in ([self.base], ["--watch"], ["--stale-caches"], ["--detach"]):
            result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", "--watchers", *extra],
                                    env=env, capture_output=True, timeout=5)
            self.assertEqual((result.returncode, result.stdout), (2, b""))

        roots = [self.base / "two words", self.base / "one\nline"]
        workers = []
        for root in roots:
            shutil.copytree(self.base / "garden", root)
            (root / "quire.toml").write_text('[gdn]\nvisibility="always"\ngit=false\n')
            worker = subprocess.Popen([sys.executable, "-B", HERE / "refresh.py", root, "--watch"],
                                      env=env, stdin=subprocess.DEVNULL)
            self.addCleanup(worker.wait, timeout=5)
            self.addCleanup(worker.kill)
            workers.append(worker)
            self.wait_for((self.cache_of(root) / "counts").exists, "the first refresh")
        # A second registration for the same physical journal cannot replace the owner.
        link = self.base / "link"
        link.symlink_to(roots[0])
        other = subprocess.run([sys.executable, "-B", HERE / "refresh.py", link, "--watch"],
                               env=env, capture_output=True, timeout=5, check=True)
        self.assertIn(b"already running", other.stderr)
        self.assertEqual(self.bash(script, env=dict(env, XDG_CACHE_HOME=str(absent))), empty)
        status, output, errors = self.bash(script, env=env)
        self.assertEqual((status, errors), (0, ""))
        header, *rows = output.splitlines()
        self.assertEqual(header.split(), ["PID", "ELAPSED", "CPU%", "RSS", "MiB", "JOURNAL"])
        self.assertEqual([(row.split()[0], row.split(maxsplit=4)[4]) for row in rows],
                         [(str(workers[i].pid), refresh.printable(refresh.resolved(roots[i]))) for i in (1, 0)])
        for worker in workers:
            worker.kill()
            worker.wait(timeout=5)
        # Even a busy one-time lock and the dead watcher's PID file are insufficient.
        with (self.cache_of(roots[0]) / "lock").open() as busy:
            fcntl.flock(busy, fcntl.LOCK_EX)
            self.assertEqual(self.bash(script, env=env), empty)

    def test_watcher_listing_is_read_only_and_survives_missing_stats(self):
        cache = refresh.prepare_cache(self.base)
        record = refresh.WatcherRecord()
        self.addCleanup(record.close)
        record.publish(cache)
        path = cache / "watcher"
        before = path.stat()
        with patch.object(refresh.subprocess, "check_output", return_value=b"  23  01:23   2.1  25600\n"):
            self.assertEqual(refresh.watcher_stats(["23"]), {"23": ("01:23", "2.1", "25.0")})
        out = io.StringIO()
        with patch.object(refresh.subprocess, "check_output", side_effect=OSError), redirect_stdout(out):
            refresh.list_watchers()
        self.assertEqual(out.getvalue().splitlines()[1].split(maxsplit=4),
                         [str(os.getpid()), "-", "-", "-", refresh.printable(refresh.resolved(self.base))])
        self.assertEqual(path.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(sorted(p.name for p in cache.iterdir()), ["journal", "watcher"])
        # A symlink to a locked record and a FIFO are both ignored.
        path.rename(cache / "elsewhere")
        path.symlink_to(cache / "elsewhere")
        for kind in ("symlink", "fifo"):
            if kind == "fifo":
                path.unlink()
                os.mkfifo(path)
            out = io.StringIO()
            with redirect_stdout(out):
                refresh.list_watchers()
            self.assertEqual(out.getvalue(), "No Quire watchers running in this cache home.\n")

    def test_watcher_record_cleans_up_after_a_failed_flush(self):
        # Limit only the child. Both flushing and closing its buffered
        # file fail, and every attempt must still clean up the file.
        script = """
import resource, signal, sys
from pathlib import Path
import refresh

signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
record = refresh.WatcherRecord()
for _ in range(2):
    record.publish(Path(sys.argv[1]))
record.close()
"""
        subprocess.run([sys.executable, "-B", "-c", script, self.cache], cwd=HERE, check=True, timeout=5)
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_watcher_stops_in_its_own_cache(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        cache = self.cache_of(root)
        # An unwritable record does not prevent a refresh. Retry without
        # waiting for the worker to restart.
        record = cache / "watcher"
        record.mkdir(parents=True, mode=0o700)

        def repair_record():
            self.assertIn("\tgdn\t1\t", (cache / "counts").read_text())
            self.assertFalse(list(cache.glob("tmp*")))
            record.rmdir()

        def published():
            self.assertEqual(refresh.read_record(record, locked=True), str(os.getpid()).encode())

        self.watch_cycles(root, repair_record, published)
        self.assertIsNone(refresh.read_record(record, locked=True))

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
                (self.cache_of(root) / "stop").touch()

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
            shutil.rmtree(self.cache)

        def recreated():
            self.assertIn("\tinf\t1\t0\t", self.counts.read_text())
            self.assertEqual(refresh.read_record(self.cache / "watcher", locked=True), str(os.getpid()).encode())
            self.assertTrue(marker.exists())
            self.assertIn("took the locks again", (self.cache / "log").read_text())
            # The worker now holds the lock a new shell would contend for.
            with (self.cache / "lock").open() as lock, self.assertRaises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # A successor that wins the lock is the only worker left.
            shutil.rmtree(self.cache)
            self.cache.mkdir(mode=0o700)
            successor = self.enterContext((self.cache / "lock").open("a"))
            fcntl.flock(successor, fcntl.LOCK_EX)

        self.watch_cycles(self.base, remove_cache, recreated)
        self.assertFalse(self.counts.exists())
        self.assertFalse((self.cache / "stop").exists())
        self.assertIn("another process holds the worker lock", (self.cache / "log").read_text())

    def test_cache_removal_leaves_one_detached_worker(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        cache = self.cache_of(root)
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
        shutil.rmtree(cache)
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
        cache, quire = self.cache_of(root), self.cache_home / "quire"
        aside, home_aside = self.cache_home / "aside", self.base / "caches aside"

        def link_cache():
            cache.symlink_to(target)
            return cache.unlink

        def link_quire():
            quire.rename(aside)
            quire.symlink_to(target)

            def restore():
                quire.unlink()
                aside.rename(quire)
            return restore

        def dangling():
            cache.symlink_to(target / "absent")
            return cache.unlink

        def plain_file():
            cache.write_text("")
            return cache.unlink

        def group_writable():
            cache.mkdir(mode=0o700)
            cache.chmod(0o770)
            return cache.rmdir

        def world_writable_quire():
            quire.chmod(0o707)
            return lambda: quire.chmod(0o700)

        def cache_home_is_a_file():
            self.cache_home.rename(home_aside)
            self.cache_home.write_text("")

            def restore():
                self.cache_home.unlink()
                home_aside.rename(self.cache_home)
            return restore

        def cache_home_dangles():
            self.cache_home.rename(home_aside)
            self.cache_home.symlink_to(target / "absent")

            def restore():
                self.cache_home.unlink()
                home_aside.rename(self.cache_home)
            return restore

        for arrange in (link_cache, link_quire, dangling, plain_file, group_writable, world_writable_quire,
                        cache_home_is_a_file, cache_home_dangles):
            restore = arrange()
            try:
                for mode in ([], ["--watch"], ["--watch", "--detach"], ["--diagnose"]):
                    with self.subTest(arrange=arrange.__name__, mode=mode):
                        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, *mode],
                                                capture_output=True, text=True, timeout=5)
                        self.assertEqual(result.returncode, 2)
                        self.assertIn("cannot use the cache", result.stderr)
                        self.assertIn("refusing to use", result.stderr)
                        self.assertIn(str(self.cache_home), result.stderr)
                        # The reason is given in words, not as a system error.
                        self.assertNotIn("Errno", result.stderr)
                        if arrange is cache_home_dangles:
                            self.assertIn(f"{self.cache_home} is a symlink whose target does not exist",
                                          result.stderr)
                        self.assertEqual(list(target.iterdir()), [])
                        self.assertNotIn("Cache directory", result.stdout)
            finally:
                restore()

        # A symlink to nothing, or a file, above the cache home is named too.
        (self.base / "dangles").symlink_to(target / "absent")
        (self.base / "a file").write_text("")
        for above, reason in ((self.base / "dangles", "is a symlink whose target does not exist"),
                              (self.base / "a file", "it must be a directory you own")):
            with patch.dict(os.environ, XDG_CACHE_HOME=str(above / "deeper")), \
                    self.assertRaises(refresh.CacheError) as refused:
                refresh.prepare_cache(root)
            self.assertIn(f"refusing to use {above / 'deeper'}:", str(refused.exception))
            self.assertIn(reason, str(refused.exception))
        self.assertEqual(list(target.iterdir()), [])
        # A directory owned by someone else is refused too, at each level:
        # the cache home, a shared one such as /tmp included, Quire's
        # directory in it and the journal's own.
        with patch.object(refresh.os, "geteuid", return_value=os.geteuid() + 1), \
                self.assertRaises(refresh.CacheError) as refused:
            refresh.prepare_cache(root)
        self.assertIn(f"refusing to use {self.cache_home}:", str(refused.exception))
        real_stat, real_lstat = os.stat, os.lstat

        def foreign(path):
            status = list(real_lstat(path))
            status[stat.ST_UID] += 1
            return os.stat_result(status)

        for path in (quire, cache):
            with patch.object(refresh.os, "lstat", side_effect=lambda p: foreign(p) if p == path else real_lstat(p)), \
                    self.assertRaises(refresh.CacheError) as refused:
                refresh.prepare_cache(root)
            self.assertIn(f"refusing to use {path}:", str(refused.exception))
        self.assertIs(os.stat, real_stat)
        # The cache home itself may be a symlink, to another disk for example.
        linked = self.base / "linked caches"
        linked.symlink_to(self.cache_home)
        with patch.dict(os.environ, XDG_CACHE_HOME=str(linked)):
            self.assertEqual(refresh.prepare_cache(root), linked / "quire" / cache.name)
        # What the worker creates is for this user alone.
        self.assertEqual([path.stat().st_mode & 0o777 for path in (quire, cache)], [0o700, 0o700])
        fresh = self.base / "fresh caches"
        with patch.dict(os.environ, XDG_CACHE_HOME=str(fresh / "deeper")):
            made = refresh.prepare_cache(root)
        self.assertEqual([path.stat().st_mode & 0o777 for path in (made, made.parent, made.parent.parent)],
                         [0o700] * 3)
        # Nothing is created under a directory that belongs to someone else,
        # as a root shell that keeps the user's HOME would otherwise do.
        absent = self.base / "absent caches"
        with patch.dict(os.environ, XDG_CACHE_HOME=str(absent / "deeper")), \
                patch.object(refresh.os, "geteuid", return_value=os.geteuid() + 1), \
                self.assertRaises(refresh.CacheError) as refused:
            refresh.prepare_cache(root)
        self.assertIn(f"{self.base} is not a directory you own", str(refused.exception))
        self.assertFalse(absent.exists())
        # A program that makes the directory first, for the Asana file, has
        # to keep the group out of the ones above it. The guide's command
        # does, whatever the umask, and plain `mkdir -p -m 700` does not.
        for recipe, accepted in (('(umask 077; mkdir -p "$1")', True), ('mkdir -p -m 700 "$1"', False)):
            home = self.base / f"made first {accepted}"
            made = home / "quire" / cache.name
            subprocess.run(["bash", "--norc", "-c", "umask 002; " + recipe, "test", made], check=True)
            result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root], capture_output=True,
                                    text=True, timeout=5, env=dict(os.environ, XDG_CACHE_HOME=str(home)))
            self.assertEqual(result.returncode, 0 if accepted else 2, result.stderr)
            self.assertEqual((made / "counts").exists(), accepted)
            self.assertEqual(f"refusing to use {home / 'quire'}:" in result.stderr, not accepted)
        # A symlink at a lock path is not followed.
        (cache / "lock").symlink_to(target / "lock")
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot open the cache locks", result.stderr)
        self.assertEqual(list(target.iterdir()), [])

    def bash(self, script, *args, env=None):
        """Run a script with prompt.sh as $1 and return its status, output and messages."""
        result = subprocess.run(["bash", "--norc", "-c", script, "test", HERE / "prompt.sh", *args],
                                cwd=self.base, env=env, capture_output=True, timeout=8)
        return result.returncode, result.stdout.decode(errors="surrogateescape"), result.stderr.decode()

    def test_cache_inside_the_journal_is_never_read_or_written(self):
        # A cloned journal can commit what an earlier version kept in it,
        # and a journal watched by that version still holds its files.
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\nasana=true\ntodoist="home"\n'
                                         .replace('todoist="home"\n', ""))
        old = root / ".cache/quire"
        old.mkdir(parents=True)
        (old / "counts").write_text(f"{root}\talways\tfake\t99\t9\tt9\t9999999999\n")
        (old / "stop").touch()
        (old / "tracker-gdn").write_text(f"1\t{refresh.tracker_key(refresh.load(root / 'quire.toml')[0][0])}"
                                         f"\t8\t{int(time.time())}\n")
        (root / ".cache/asana").write_text(f"overdue=7\nchecked={int(time.time())}\n")

        def journal():
            return {str(path.relative_to(root)): path.read_bytes() if path.is_file() else None
                    for path in root.rglob("*")}

        before = journal()
        show = r"""
            source "$1"
            quire_prompt_enable "$2" || exit
            PATH=/nonexistent
            quire_prompt_update
            printf '%s' "$QUIRE_PROMPT"
        """
        self.assertEqual(self.bash(show, root), (0, "", ""))
        subprocess.run([sys.executable, "-B", HERE / "refresh.py", root], check=True, timeout=5)
        # Neither the committed Asana file nor the stored count is used.
        self.assertEqual(self.bash(show, root), (0, "[gdn 1 a?] ", ""))
        # The stop file of the old location does not stop a worker.
        cycles = []
        self.watch_cycles(root, lambda: cycles.append((self.cache_of(root) / "counts").read_text()))
        self.assertIn("\tgdn\t1\t0\ta?\t", cycles[0])
        self.assertEqual(journal(), before)
        # A shell that an earlier prompt.sh registered knows no cache for
        # the journal. It shows nothing until the journal is registered again.
        status, output, errors = self.bash(r"""
            source "$1"
            _QUIRE_PROMPT_DIRS=("$2")
            _QUIRE_PROMPT_REAL=("$2")
            PROMPT_COMMAND=(quire_prompt_update)
            quire_prompt_update
            printf '%s|' "$QUIRE_PROMPT"
            quire_prompt_enable "$2"
            printf '%s|%s|%s' "$QUIRE_PROMPT" "${#_QUIRE_PROMPT_DIRS[@]}" "${PROMPT_COMMAND[*]}"
        """, root)
        self.assertEqual((status, output, errors), (0, "|[gdn 1 a?] |1|quire_prompt_update", ""))
        # The diagnostic check says where the cache is and what is left over.
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, "--diagnose"],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Cache directory: {self.cache_of(root)}\n", result.stdout)
        self.assertIn(f"gdn: the Asana count is read from {self.cache_of(root) / 'asana'}\n", result.stdout)
        self.assertIn("left from an earlier version", result.stdout)
        with (self.cache_of(root) / "registration").open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            busy = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, "--diagnose"],
                                  capture_output=True, text=True, timeout=5)
        self.assertIn("already running", busy.stderr)
        self.assertIn(f"Cache directory: {self.cache_of(root)}\n", busy.stdout)
        shutil.rmtree(root / ".cache")
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, "--diagnose"],
                                capture_output=True, text=True, timeout=5)
        self.assertNotIn("earlier version", result.stdout)
        self.assertEqual(journal(), {name: data for name, data in before.items() if not name.startswith(".cache")})

    def test_worker_from_the_old_cache_ends_when_it_restarts(self):
        # A worker started by an earlier version restarts into this code
        # with the lock it holds in the journal's own .cache/quire.
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        old = root / ".cache/quire"
        old.mkdir(parents=True)
        for name in ("registration", "lock", "counts", f"shell-{os.getpid()}-1"):
            (old / name).write_text("old\n" if name == "counts" else "")
        cache = self.cache_of(root)
        with (old / "lock").open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            result = subprocess.run(
                [sys.executable, "-B", HERE / "refresh.py", root, "--watch", "--resume",
                 str(held.fileno()), "None", "digest"],
                pass_fds=[held.fileno()], capture_output=True, text=True, timeout=5)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertIn("exit: this worker held the lock of another cache directory", (cache / "log").read_text())
        self.assertFalse((cache / "counts").exists())
        self.assertFalse(list(cache.glob("shell-*")))
        # Nothing holds the new lock, so the next shell to register starts a worker.
        with (cache / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.assertEqual(sorted(path.name for path in old.iterdir()),
                         ["counts", "lock", "registration", f"shell-{os.getpid()}-1"])
        self.assertEqual((old / "counts").read_text(), "old\n")

    def test_bash_and_the_worker_name_the_same_cache(self):
        base = Path(os.path.realpath(self.base))
        names = ["plain", "two words", "-rf", "--", "new\nline", "tab\there", "star*", "jour[n]al",
                 "quo'te\"s", "$(touch injected)", "`touch injected`", "caf\u00e9", "x" * 200,
                 "/".join(["d" * 100] * 6)]
        roots = [base / name for name in names]
        for root in roots:
            root.mkdir(parents=True)
        try:
            os.mkdir(os.fsencode(base) + b"/caf\xe9")
            roots.append(Path(os.fsdecode(os.fsencode(base) + b"/caf\xe9")))
        except OSError:
            pass  # this file system refuses a name that is not UTF-8
        (base / "link").symlink_to(base / "two words")
        script = r"""
            source "$1"
            shift
            PATH=$DIGEST_PATH
            for directory in "$@"; do
                quire_prompt_cache "$directory" || exit
                builtin printf '\0'
            done
        """
        for locale_name in ("C", "en_US.UTF-8"):
            env = dict(os.environ, LC_ALL=locale_name, DIGEST_PATH=self.digest_only_path())
            status, output, errors = self.bash(script, *map(os.fsencode, roots), env=env)
            self.assertEqual((status, errors), (0, ""))
            named = output.split("\n\0")[:-1]
            self.assertEqual(named, [str(self.cache_of(root)) for root in roots])
            self.assertEqual(named, [str(refresh.cache_dir(root)) for root in roots])
        # One directory name each, whatever the path holds, and no two alike.
        self.assertEqual(len(set(named)), len(roots))
        for name in named:
            self.assertRegex(name, rf"\A{self.cache_home}/quire/[0-9a-f]{{64}}\Z")
        self.assertFalse(list(base.rglob("injected")))
        # Either command alone gives the same names. The second is used
        # only where the first is missing.
        for tool in ("sha256sum", "shasum"):
            found = shutil.which(tool)
            if found:
                only = self.base / f"only {tool}"
                only.mkdir()
                (only / tool).symlink_to(found)
                with self.subTest(tool=tool):
                    status, output, errors = self.bash(script, *map(os.fsencode, roots),
                                                       env=dict(env, DIGEST_PATH=str(only)))
                    self.assertEqual((status, errors, output.split("\n\0")[:-1]), (0, "", named))
        # A symlink, a trailing slash and a relative name reach the same cache.
        for spelling in (base / "link", f"{base}/two words/", "two words", "./two words/../link", "link/."):
            with self.subTest(spelling=spelling):
                self.assertEqual(self.bash(script, spelling, env=env)[1], named[1] + "\n\0")
                self.assertEqual(str(refresh.cache_dir(self.base / spelling)), named[1])
        # `..` comes off the name before symlinks are resolved, as it does
        # for the worker and at registration, so all three name one cache.
        (base / "outer/inner").mkdir(parents=True)
        (base / "into").symlink_to(base / "outer/inner")
        self.assertEqual(self.bash(script, "into/..", env=env)[1], str(self.cache_of(base)) + "\n\0")
        self.assertNotEqual(self.cache_of(base), self.cache_of(base / "outer"))
        (base / "quire.toml").write_text('[inf]\npath="infra"\nvisibility="always"\n')
        subprocess.run([sys.executable, "-B", HERE / "refresh.py", "into/.."], cwd=base, check=True, timeout=5)
        status, output, errors = self.bash(r"""
            source "$1"
            quire_prompt_enable into/..
            printf '%s|%s|%s' "$QUIRE_PROMPT" "${_QUIRE_PROMPT_DIRS[0]}" "${_QUIRE_PROMPT_CACHE[0]}"
        """, env=dict(env, PWD=str(base)))
        self.assertEqual((status, output, errors), (0, f"[inf 1] |{base}|{self.cache_of(base)}", ""))
        self.assertTrue((self.cache_of(base) / "counts").is_file())
        # A newline that ends a name is part of it.
        (base / "ends\n").mkdir()
        self.assertEqual(self.bash(script, base / "ends\n", env=env)[1],
                         str(self.cache_of(base / "ends\n")) + "\n\0")
        self.assertNotEqual(self.cache_of(base / "ends\n"), self.cache_of(base / "ends"))
        # A sha256sum that fails, or prints something that is no digest,
        # leaves the name to shasum. Functions named like the builtins and
        # the commands change nothing.
        if shutil.which("shasum"):
            for number, stub in enumerate(("exit 1", "echo 'usage: sha256sum'", "shasum -a 256 | tr a-f A-F")):
                tools = self.base / f"stub {number}"
                tools.mkdir()
                (tools / "sha256sum").write_text(f"#!/bin/sh\n{stub}\n")
                (tools / "sha256sum").chmod(0o700)
                with self.subTest(stub=stub):
                    path = f"{tools}{os.pathsep}{os.environ['PATH']}"
                    self.assertEqual(self.bash(script, base / "plain", env=dict(env, DIGEST_PATH=path)),
                                     (0, named[0] + "\n\0", ""))
        wrapped = r"""
            printf() { echo wrapped; }
            sha256sum() { echo wrapped; }
            shasum() { echo wrapped; }
            function /bin/pwd { echo /wrapped; }
        """ + script
        self.assertEqual(self.bash(wrapped, base / "plain", env=env), (0, named[0] + "\n\0", ""))
        # The name is taken from the bytes of the path, valid text or not.
        raw = b"/caf\xe9/\xff\n-x "
        status, output, errors = self.bash(r"""source "$1"; _quire_prompt_cache "$2" """, raw)
        self.assertEqual((status, output, errors),
                         (0, f"{self.cache_home}/quire/{hashlib.sha256(raw).hexdigest()}\n", ""))
        with patch.object(refresh.os.path, "realpath", return_value=os.fsdecode(raw)):
            self.assertEqual(refresh.cache_dir("/any").name, hashlib.sha256(raw).hexdigest())
        # A shell with neither command registers nothing and starts no worker.
        self.install_test_python()
        (base / "plain/quire.toml").write_text('[inf]\nvisibility="always"\n')
        status, output, errors = self.bash(r"""
            source "$1"
            unset PROMPT_COMMAND
            PATH=/nonexistent
            quire_prompt_cache "$2"; echo "cache=$?"
            for mode in '' --watch; do
                quire_prompt_enable "$2" $mode; echo "enable=$? hooks=${PROMPT_COMMAND[*]-} badges=${_QUIRE_PROMPT_DIRS[*]-}"
            done
        """, base / "plain", env=dict(os.environ, HOME=str(self.base)))
        self.assertEqual(output, "cache=1\nenable=1 hooks= badges=\nenable=1 hooks= badges=\n")
        self.assertEqual(errors, "Naming the prompt cache needs sha256sum or shasum.\n" * 3)
        self.assertFalse(list((base / "plain").glob("*.running")))
        for bad in ("", "-"):
            self.assertEqual(self.bash('source "$1"; quire_prompt_cache "$2"', bad)[0], 2)
        self.assertEqual(self.bash('source "$1"; quire_prompt_cache "$2" extra', base)[0], 2)
        self.assertEqual(self.bash('source "$1"; quire_prompt_cache "$2" 2>/dev/null', base / "absent")[0], 1)

    def test_two_spellings_of_a_journal_share_one_cache(self):
        # Where the file system ignores case, the cache is named for the
        # directory as it is stored, whichever spelling reaches it.
        base = Path(os.path.realpath(self.base))
        real = base / "Journal"
        shutil.copytree(base / "infra", real)
        # Off macOS, and on a volume that tells case apart, a path is named as given.
        with patch.object(refresh.sys, "platform", "linux"):
            self.assertEqual(refresh.resolved(base / "JOURNAL"), str(base / "JOURNAL"))
        self.assertEqual(refresh.resolved(base / "absent/Journal"), str(base / "absent/Journal"))
        if not (base / "JOURNAL").exists():
            self.skipTest("this file system tells names apart by case")
        (real / "quire.toml").write_text('[inf]\nvisibility="local"\n')
        (base / "Shortcut").symlink_to(base / "jOURNAL")
        spellings = ["Journal", "JOURNAL", "journal", "Shortcut", "SHORTCUT", "journal/../JOURNAL/."]
        # A path already spelled as on disk keeps the name it had before.
        cache = self.cache_of(real)
        self.assertEqual({refresh.cache_dir(base / spelling) for spelling in spellings}, {cache})
        named = r"""
            source "$1"
            shift
            PATH=$DIGEST_PATH
            for directory in "$@"; do
                quire_prompt_cache "$directory" || exit
            done
        """
        for locale_name in ("C", "en_US.UTF-8"):
            env = dict(os.environ, LC_ALL=locale_name, DIGEST_PATH=self.digest_only_path())
            self.assertEqual(self.bash(named, *(base / spelling for spelling in spellings), env=env),
                             (0, f"{cache}\n" * len(spellings), ""))
        # The shell and the worker change rule together. Told that this is
        # not macOS, each names the cache by the spelling it was given.
        with patch.object(refresh.sys, "platform", "linux"):
            spelled = [str(refresh.cache_dir(base / spelling)) for spelling in ("Journal", "JOURNAL")]
        self.assertEqual(len(set(spelled)), 2)
        self.assertEqual(self.bash("OSTYPE=linux-gnu\n" + named, base / "Journal", base / "JOURNAL", env=env),
                         (0, "".join(f"{name}\n" for name in spelled), ""))
        # A refresh under one spelling shows in a shell that registered
        # another, and a `local` badge matches the name that shell uses.
        show = r"""
            source "$1"
            quire_prompt_enable "$2" || exit
            cd -- "$2/projects" || exit
            PATH=/nonexistent
            quire_prompt_update
            printf '%s' "$QUIRE_PROMPT"
        """
        for refreshed, registered in itertools.permutations(("Journal", "JOURNAL", "journal", "SHORTCUT"), 2):
            with self.subTest(refreshed=refreshed, registered=registered):
                subprocess.run([sys.executable, "-B", HERE / "refresh.py", base / refreshed], check=True, timeout=5)
                fields = (cache / "counts").read_text().rstrip("\n").split("\t")
                self.assertEqual(fields[0], str(base / refreshed))
                # The row carries the name on disk when the given one differs.
                self.assertEqual(fields[9:], [] if refreshed == "Journal" else [str(real)])
                self.assertEqual(self.bash(show, base / registered), (0, "[inf 1] ", ""))
        self.assertEqual(sorted(path.name for path in (self.cache_home / "quire").iterdir()),
                         sorted([self.cache.name, cache.name]))
        self.assertEqual((cache / "journal").read_bytes(), os.fsencode(real))
        # A function named like the command that reads the name on disk changes nothing.
        self.assertEqual(self.bash("function /bin/pwd { echo /wrapped; }\n" + named, base / "JOURNAL", env=env),
                         (0, f"{cache}\n", ""))
        # One cache has one lock, so the spellings cannot have a worker each.
        with (cache / "registration").open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            busy = subprocess.run([sys.executable, "-B", HERE / "refresh.py", base / "JOURNAL", "--diagnose"],
                                  capture_output=True, text=True, timeout=5)
        self.assertIn("already running", busy.stderr)
        self.assertIn(f"Cache directory: {cache}\n", busy.stdout)
        # A directory that can be entered but not listed is named the same way by both.
        if os.geteuid():
            (base / "Locked").mkdir()
            (base / "Locked").chmod(0o100)
            self.addCleanup((base / "Locked").chmod, 0o700)
            self.assertEqual(refresh.cache_dir(base / "locked"), self.cache_of(base / "Locked"))
            self.assertEqual(self.bash(named, base / "locked", env=env),
                             (0, f"{self.cache_of(base / 'Locked')}\n", ""))

    def test_journal_path_is_recorded_in_its_cache(self):
        base = Path(os.path.realpath(self.base))
        roots = [base / name for name in ("plain", "new\nline", "ends\n", " spaced ", "caf\u00e9", "tab\there")]
        for root in roots:
            root.mkdir()
        try:
            os.mkdir(os.fsencode(base) + b"/caf\xe9")
            roots.append(Path(os.fsdecode(os.fsencode(base) + b"/caf\xe9")))
        except OSError:
            pass  # this file system refuses a name that is not UTF-8
        for root in roots:
            with self.subTest(root=root):
                cache = refresh.prepare_cache(root)
                record = cache / "journal"
                # The bytes of the path and nothing more, so it reads back as it was.
                self.assertEqual(record.read_bytes(), os.fsencode(root))
                self.assertEqual(hashlib.sha256(record.read_bytes()).hexdigest(), cache.name)
                self.assertEqual(refresh.read_record(record), os.fsencode(root))
                self.assertEqual(stat.S_IMODE(record.lstat().st_mode), 0o600)
                # An unchanged record is left alone.
                before = record.lstat()
                refresh.prepare_cache(root)
                self.assertEqual((record.lstat().st_ino, record.lstat().st_mtime_ns),
                                 (before.st_ino, before.st_mtime_ns))
        # A record that others could read is made private again.
        record = self.cache_of(roots[0]) / "journal"
        record.chmod(0o644)
        refresh.prepare_cache(roots[0])
        self.assertEqual((stat.S_IMODE(record.lstat().st_mode), record.read_bytes()),
                         (0o600, os.fsencode(roots[0])))
        # Every mode of the worker writes it, whatever the locale.
        # The last name is the one that is not UTF-8, where there is one.
        for root, mode in ((roots[4], []), (roots[-1], ["--diagnose"])):
            (root / "quire.toml").write_text('[inf]\nvisibility="off"\n')
            record = self.cache_of(root) / "journal"
            record.unlink()
            result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", os.fsencode(root), *mode],
                                    capture_output=True, timeout=5, env=dict(os.environ, LC_ALL="C"))
            self.assertNotIn(b"Traceback", result.stderr)
            self.assertEqual(record.read_bytes(), os.fsencode(root))
        # A damaged record is replaced, and so is anything else at its name.
        # A symlink there is neither read nor written through.
        root, record = roots[0], self.cache_of(roots[0]) / "journal"
        outside = base / "outside"
        outside.write_bytes(os.fsencode(root))
        for damage in (lambda: record.write_bytes(b"/elsewhere"), lambda: record.write_bytes(b""),
                       lambda: record.symlink_to(outside), lambda: record.symlink_to(base / "absent"),
                       lambda: os.mkfifo(record)):
            record.unlink()
            damage()
            self.assertNotEqual(refresh.read_record(record), os.fsencode(root))
            refresh.prepare_cache(root)
            self.assertFalse(record.is_symlink())
            self.assertEqual(record.read_bytes(), os.fsencode(root))
        self.assertEqual(outside.read_bytes(), os.fsencode(root))
        self.assertFalse((base / "absent").exists())
        # A record that cannot be written costs no badge.
        record.unlink()
        record.mkdir()
        self.assertEqual(refresh.prepare_cache(root), self.cache_of(root))
        self.assertEqual(sorted(path.name for path in self.cache_of(root).iterdir()), ["journal"])

    def stale_caches(self, *args, **env):
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", "--stale-caches", *args],
                                cwd=self.base, env=dict(os.environ, **env), capture_output=True, text=True,
                                timeout=5)
        return result.returncode, result.stdout, result.stderr

    def test_stale_caches_are_listed_and_nothing_is_changed(self):
        base = Path(os.path.realpath(self.base))
        quire = self.cache_home / "quire"
        outside = base / "outside the cache home"
        outside.mkdir()

        def journal(name):
            root = base / name
            root.mkdir(parents=True)
            (root / "quire.toml").write_text('[inf]\nvisibility="always"\n')
            return root, refresh.prepare_cache(root).name

        expected = {"stale": {}, "unknown": {}}
        live, live_cache = journal("live")
        # A journal that was deleted, one that was renamed and one whose
        # configuration was removed can never be refreshed into their caches.
        root, name = journal("deleted")
        shutil.rmtree(root)
        expected["stale"][name] = f"journal {root} is gone"
        root, name = journal("moved\nonce")
        root.rename(base / "moved twice")
        expected["stale"][name] = f"journal {str(root)!a} is gone"
        root, name = journal("emptied")
        (root / "quire.toml").unlink()
        expected["stale"][name] = f"journal {root} holds no quire.toml"
        # A path that now leads to another directory uses that one's cache.
        root, name = journal("relinked")
        root.rename(base / "relinked target")
        root.symlink_to(base / "relinked target")
        expected["stale"][name] = (f"journal {root} now resolves to {base / 'relinked target'}, "
                                   "which has a cache of its own")
        # A path under something that is no longer a directory is gone too.
        root, name = journal("under/inner")
        shutil.rmtree(base / "under")
        (base / "under").write_text("")
        expected["stale"][name] = f"journal {root} is gone"
        # A directory from before the record existed, and one that only
        # holds an Asana file, name no journal.
        unrecorded = "no journal path is recorded in it"
        expected["unknown"][self.cache.name] = unrecorded
        asana = self.asana_file("garden")
        asana.write_text("overdue=1\nchecked=1\n")
        expected["unknown"][asana.parent.name] = unrecorded
        # A record that does not give the directory's name is not believed.
        root, name = journal("copied")
        shutil.rmtree(root)
        other = quire / hashlib.sha256(b"another").hexdigest()
        (quire / name).rename(other)
        expected["unknown"][other.name] = "the journal path recorded in it does not give its name"
        # A record behind a symlink is not read.
        root, name = journal("linked record")
        shutil.rmtree(root)
        (quire / name / "journal").rename(outside / "record")
        (quire / name / "journal").symlink_to(outside / "record")
        expected["unknown"][name] = unrecorded
        # A symlinked entry is not followed out of the cache home, though
        # what it leads to looks like the cache of a journal that is gone.
        root, name = journal("linked cache")
        shutil.rmtree(root)
        (quire / name).rename(outside / "cache")
        (quire / name).symlink_to(outside / "cache")
        expected["unknown"][name] = "a symlink, which is not followed"
        (quire / ("0" * 64)).symlink_to(outside / "absent")
        expected["unknown"]["0" * 64] = "a symlink, which is not followed"
        # Nor is one that others could have written to read.
        root, name = journal("shared")
        shutil.rmtree(root)
        (quire / name).chmod(0o770)
        expected["unknown"][name] = "not yours alone to write to, so nothing in it is read"
        (quire / ("1" * 64)).write_text("")
        expected["unknown"]["1" * 64] = "not a directory"
        for other in ("notes", ".DS_Store", "A" * 64):
            (quire / other).mkdir() if other == "notes" else (quire / other).write_text("")
            expected["unknown"][other] = "not named by a digest, so Quire did not make it"
        if os.geteuid():
            # A journal that cannot be reached is not called gone.
            root, name = journal("sealed/inner")
            (base / "sealed").chmod(0)
            self.addCleanup((base / "sealed").chmod, 0o700)
            expected["unknown"][name] = f"journal {root} cannot be checked (EACCES)"

        def snapshot(top):
            found = {}
            for path in sorted(top.rglob("*")):
                status = path.lstat()
                content = (os.readlink(path) if path.is_symlink() else
                           path.read_bytes() if path.is_file() else None)
                found[str(path.relative_to(top))] = (status.st_mode, status.st_mtime_ns, status.st_ino, content)
            return found

        before = snapshot(self.cache_home), snapshot(outside), snapshot(live)
        lines = [f"{verdict}: {quire / name}\n    {reason}\n"
                 for verdict in ("stale", "unknown") for name, reason in sorted(expected[verdict].items())]
        entries = 1 + len(expected["stale"]) + len(expected["unknown"])
        lines.append(f"{entries} entries in {quire}: 1 in use, {len(expected['stale'])} stale, "
                     f"{len(expected['unknown'])} that cannot be judged.\n")
        for locale_name in ("C", "en_US.UTF-8"):
            with self.subTest(locale=locale_name):
                self.assertEqual(self.stale_caches(LC_ALL=locale_name), (0, "".join(lines), ""))
        # It deletes nothing and writes nothing.
        self.assertEqual((snapshot(self.cache_home), snapshot(outside), snapshot(live)), before)
        self.assertEqual(len(list(quire.iterdir())), entries)
        self.assertIn(live_cache, [path.name for path in quire.iterdir()])
        # The cache home may be a symlink, as for the worker.
        linked = base / "linked caches"
        linked.symlink_to(self.cache_home)
        status, output, errors = self.stale_caches(XDG_CACHE_HOME=str(linked))
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual(output, "".join(lines).replace(str(quire), str(linked / "quire")))

    def test_journal_on_a_volume_that_may_be_unmounted_is_not_called_gone(self):
        base = Path(os.path.realpath(self.base))
        volumes, disk = base / "Volumes", base / "Volumes/Disk"
        roots = [disk / "journal", disk / "deep/er/journal", base / "elsewhere/journal"]
        names = []
        for root in roots:
            root.mkdir(parents=True)
            (root / "quire.toml").write_text('[inf]\nvisibility="always"\n')
            names.append(refresh.prepare_cache(root).name)
        self.cache.rmdir()

        def listed(mounted=()):
            output = io.StringIO()
            with patch.object(refresh, "MOUNT_PARENTS", (str(volumes), "/absent")), \
                    patch.object(refresh.os.path, "ismount", side_effect=lambda path: Path(path) in mounted), \
                    redirect_stdout(output):
                refresh.stale_caches()
            lines = output.getvalue().splitlines()
            verdicts = {line.split("/")[-1]: line.split(":")[0] for line in lines[:-1:2]}
            return [verdicts.get(name, "used") for name in names], lines[1:-1:2]

        self.assertEqual(listed()[0], ["used"] * 3)
        # The volume is detached: its directory under the mount parent is gone.
        shutil.rmtree(disk)
        shutil.rmtree(base / "elsewhere")
        verdicts, reasons = listed()
        self.assertEqual(verdicts, ["unknown", "unknown", "stale"])
        self.assertEqual(sorted(reasons), sorted(
            [f"    journal {root} is not there, and may be on a volume that is not mounted" for root in roots[:2]]
            + [f"    journal {roots[2]} is gone"]))
        # An empty directory left where the volume was mounted says no more.
        disk.mkdir()
        self.assertEqual(listed()[0], ["unknown", "unknown", "stale"])
        # With a volume mounted above where the journal was, it is gone.
        self.assertEqual(listed(mounted=[disk])[0], ["stale"] * 3)
        (disk / "deep").mkdir()
        self.assertEqual(listed(mounted=[disk / "deep"])[0], ["unknown", "stale", "stale"])
        # A mount point at or above the parent itself does not count.
        self.assertEqual(listed(mounted=[volumes, base])[0], ["unknown", "unknown", "stale"])
        # A journal that is there without its configuration is judged as anywhere.
        roots[0].mkdir()
        self.assertEqual(listed()[0], ["stale", "unknown", "stale"])

    def test_stale_caches_needs_a_cache_home_it_can_trust(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        quire = self.cache_home / "quire"
        # With no caches there is nothing to list, and nothing is created.
        for absent in (self.base / "absent", self.base / "absent/deeper"):
            self.assertEqual(self.stale_caches(XDG_CACHE_HOME=str(absent)),
                             (0, f"No cache directories: {absent / 'quire'} does not exist.\n", ""))
        empty = self.base / "empty caches"
        empty.mkdir()
        self.assertEqual(self.stale_caches(XDG_CACHE_HOME=str(empty))[:2],
                         (0, f"No cache directories: {empty / 'quire'} does not exist.\n"))
        self.assertEqual(list(empty.iterdir()), [])
        self.assertFalse((self.base / "absent").exists())
        (empty / "quire").mkdir(mode=0o700)
        self.assertEqual(self.stale_caches(XDG_CACHE_HOME=str(empty)),
                         (0, f"0 entries in {empty / 'quire'}: 0 in use, 0 stale, 0 that cannot be judged.\n", ""))
        # The mode takes no journal and goes with no other mode.
        for extra in ([root], ["--watch"], ["--diagnose"], ["--detach"], ["--shell-pid", "1"]):
            status, output, errors = self.stale_caches(*extra)
            self.assertEqual((status, output), (2, ""), extra)
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py"], capture_output=True, text=True,
                                timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn("required: directory", result.stderr)
        # The cache home is held to the worker's rules before anything in it is read.
        target, aside = self.base / "target", self.cache_home / "aside"
        target.mkdir()
        (target / hashlib.sha256(b"/gone").hexdigest()).mkdir()
        (target / hashlib.sha256(b"/gone").hexdigest() / "journal").write_bytes(b"/gone")

        def link_quire():
            quire.rename(aside)
            quire.symlink_to(target)

            def restore():
                quire.unlink()
                aside.rename(quire)
            return restore

        def quire_is_a_file():
            quire.rename(aside)
            quire.write_text("")

            def restore():
                quire.unlink()
                aside.rename(quire)
            return restore

        def world_writable_quire():
            quire.chmod(0o707)
            return lambda: quire.chmod(0o700)

        for arrange in (link_quire, quire_is_a_file, world_writable_quire):
            restore = arrange()
            try:
                with self.subTest(arrange=arrange.__name__):
                    status, output, errors = self.stale_caches()
                    self.assertEqual((status, output), (2, ""))
                    self.assertIn(f"cannot use the cache: refusing to use {quire}:", errors)
                    self.assertNotIn("Errno", errors)
            finally:
                restore()
        # So is everything above it, as for the worker, which would have to
        # create the cache home there.
        (self.base / "a file").write_text("")
        (self.base / "dangles").symlink_to(self.base / "nowhere")
        for home, reason in ((self.base / "a file", "it must be a directory you own"),
                             (self.base / "a file/sub/caches", "it must be a directory you own"),
                             (self.base / "dangles", "is a symlink whose target does not exist"),
                             (self.base / "dangles/sub/caches", "is a symlink whose target does not exist")):
            worker = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root], capture_output=True,
                                    text=True, timeout=5, env=dict(os.environ, XDG_CACHE_HOME=str(home)))
            self.assertEqual(worker.returncode, 2)
            self.assertIn(f"cannot use the cache: refusing to use {home}:", worker.stderr)
            self.assertIn(reason, worker.stderr)
            status, output, errors = self.stale_caches(XDG_CACHE_HOME=str(home))
            self.assertEqual((status, output), (2, ""))
            self.assertIn(f"cannot use the cache: refusing to use {home}:", errors)
            self.assertIn(reason, errors)
        with patch.object(refresh.os, "geteuid", return_value=os.geteuid() + 1), \
                self.assertRaises(refresh.CacheError) as refused:
            refresh.stale_caches()
        self.assertIn(f"refusing to use {self.cache_home}:", str(refused.exception))
        with patch.dict(os.environ, XDG_CACHE_HOME=str(self.base / "absent/deeper")), \
                patch.object(refresh.os, "geteuid", return_value=os.geteuid() + 1), \
                self.assertRaises(refresh.CacheError) as refused:
            refresh.stale_caches()
        self.assertIn(f"{self.base} is not a directory you own", str(refused.exception))
        bare = {key: value for key, value in os.environ.items() if key not in ("XDG_CACHE_HOME", "HOME")}
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", "--stale-caches"], env=bare,
                                capture_output=True, text=True, timeout=5)
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertIn("set HOME or XDG_CACHE_HOME to an absolute path", result.stderr)
        self.assertFalse((self.base / "nowhere").exists())

    def test_journals_refreshed_together_keep_separate_caches(self):
        base = Path(os.path.realpath(self.base))
        roots = [base / name for name in ("infra", "garden", "context")]
        # One journal's name is the start of another's, and one sits inside another.
        roots += [base / "infra2", base / "infra/projects"]
        for root in roots[3:]:
            shutil.copytree(base / "garden", root, dirs_exist_ok=True)
        for number, root in enumerate(roots):
            (root / "quire.toml").write_text(f'[j{number}]\nvisibility="always"\n')
            subprocess.run([sys.executable, "-B", HERE / "refresh.py", root], check=True, timeout=5)
        caches = [self.cache_of(root) for root in roots]
        self.assertEqual(len(set(caches)), len(roots))
        for number, (root, cache) in enumerate(zip(roots, caches)):
            self.assertEqual((cache / "counts").read_text().split("\t")[:3], [str(root), "always", f"j{number}"])
        self.assertEqual(sorted(path.name for path in (self.cache_home / "quire").iterdir()),
                         sorted(cache.name for cache in [self.cache, *caches]))

    def test_cache_home_follows_xdg_then_home(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        home, other = self.base / "home dir", self.base / "other caches"
        home.mkdir()
        name = self.cache_of(root).name
        show = r"""
            source "$1"
            quire_prompt_cache "$2"
            quire_prompt_enable "$2" || exit
            printf '%s' "$QUIRE_PROMPT"
        """
        bare = {key: value for key, value in os.environ.items() if key not in ("XDG_CACHE_HOME", "HOME")}
        for setting, expected in [
            ({"XDG_CACHE_HOME": str(other)}, other),
            ({"XDG_CACHE_HOME": f"{other}/"}, other),
            ({}, home / ".cache"),
            ({"XDG_CACHE_HOME": ""}, home / ".cache"),
            # A relative value is not a cache home, as the XDG specification has it.
            ({"XDG_CACHE_HOME": "relative caches"}, home / ".cache"),
            ({"XDG_CACHE_HOME": "~/caches"}, home / ".cache"),
            ({"XDG_CACHE_HOME": "./caches"}, home / ".cache"),
        ]:
            with self.subTest(setting=setting):
                env = dict(bare, HOME=str(home), **setting)
                cache = expected / "quire" / name
                result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root], cwd=self.base, env=env,
                                        capture_output=True, text=True, timeout=5)
                self.assertEqual((result.returncode, result.stderr), (0, ""))
                self.assertTrue((cache / "counts").is_file())
                status, output, errors = self.bash(show, root, env=env)
                self.assertEqual((status, errors), (0, ""))
                self.assertEqual(output.replace("//", "/"), f"{cache}\n[gdn 1] ")
                (cache / "counts").unlink()
        self.assertEqual(sorted(path.name for path in self.base.iterdir() if "caches" in path.name), ["other caches"])
        self.assertFalse((home / "caches").exists())
        # With no absolute HOME either there is nowhere to keep a cache.
        for setting in ({}, {"HOME": ""}, {"HOME": "home dir"}, {"HOME": "home dir", "XDG_CACHE_HOME": "caches"}):
            with self.subTest(setting=setting):
                env = dict(bare, **setting)
                for mode in ([], ["--watch"], ["--diagnose"]):
                    result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", root, *mode], cwd=self.base,
                                            env=env, capture_output=True, text=True, timeout=5)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("cannot use the cache", result.stderr)
                    self.assertIn("set HOME or XDG_CACHE_HOME to an absolute path", result.stderr)
                status, output, errors = self.bash(r"""
                    source "$1"
                    unset PROMPT_COMMAND
                    quire_prompt_cache "$2"; echo "cache=$?"
                    quire_prompt_enable "$2"
                    echo "enable=$? hooks=${PROMPT_COMMAND[*]-} badges=${_QUIRE_PROMPT_DIRS[*]-}"
                """, root, env=env)
                self.assertEqual(output, "cache=1\nenable=1 hooks= badges=\n")
                self.assertEqual(errors.count("set HOME or XDG_CACHE_HOME to an absolute path"), 2)
        self.assertFalse((self.base / "home dir/.cache/quire" / name / "counts").exists())
        self.assertFalse((self.base / "caches").exists())

    def test_shell_reads_the_cache_home_it_registered_with(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        other = self.base / "other caches"
        subprocess.run([sys.executable, "-B", HERE / "refresh.py", root], check=True, timeout=5)
        script = r"""
            source "$1"
            quire_prompt_enable "$2"
            printf '%s|' "$QUIRE_PROMPT"
            # The directory was named at registration. The hook does not name it again.
            XDG_CACHE_HOME=$3
            quire_prompt_update
            printf '%s|' "$QUIRE_PROMPT"
            quire_prompt_enable "$2"
            printf '%s' "$QUIRE_PROMPT"
        """
        # A refresh under another cache home writes where this shell does not look.
        self.assertEqual(self.bash(script, root, other)[1], "[gdn 1] |[gdn 1] |")
        env = dict(os.environ, XDG_CACHE_HOME=str(other))
        subprocess.run([sys.executable, "-B", HERE / "refresh.py", root], check=True, timeout=5, env=env)
        (root / "inbox.md").write_text("- new\n")
        subprocess.run([sys.executable, "-B", HERE / "refresh.py", root], check=True, timeout=5)
        self.assertEqual(self.bash(script, root, other)[1], "[gdn 1 inbox:1] |[gdn 1 inbox:1] |[gdn 1] ")

    def test_reader_ignores_a_cache_behind_a_symlink(self):
        self.config.write_text('[inf]\nvisibility="always"\n')
        self.counts.write_text("/\talways\tinf\t1\t0\t-\t9999999999\n")
        self.assertEqual(self.render(), "[inf 1] > ")
        # A file the worker replaced is a regular file in a real directory.
        elsewhere = self.cache_home / "quire/elsewhere"
        self.counts.rename(self.cache / "kept")
        self.counts.symlink_to(self.cache / "kept")
        self.assertEqual(self.render(), "> ")
        self.counts.unlink()
        (self.cache / "kept").rename(self.counts)
        self.cache.rename(elsewhere)
        self.cache.symlink_to(elsewhere)
        self.assertEqual(self.render(), "> ")
        self.cache.unlink()
        elsewhere.rename(self.cache)
        self.assertEqual(self.render(), "[inf 1] > ")
        # Nor is Quire's own directory above it, which the worker refuses too.
        quire, moved = self.cache_home / "quire", self.cache_home / "moved"
        quire.rename(moved)
        quire.symlink_to(moved)
        self.assertEqual(self.render(), "> ")
        quire.unlink()
        moved.rename(quire)
        self.assertEqual(self.render(), "[inf 1] > ")
        self.counts.chmod(0)
        if os.geteuid():
            self.assertEqual(self.render(), "> ")

    def test_watcher_exits_when_its_journal_resolves_elsewhere(self):
        link = self.base / "link"
        for name in ("infra", "garden"):
            (self.base / name / "quire.toml").write_text(f'[{name}]\nvisibility="always"\n')
        link.symlink_to(self.base / "infra")

        def repoint():
            link.unlink()
            link.symlink_to(self.base / "garden")

        self.watch_cycles(link, repoint)
        infra, garden = self.cache_of(self.base / "infra"), self.cache_of(self.base / "garden")
        self.assertIn("\tinfra\t", (infra / "counts").read_text())
        self.assertIn("exit: the journal's resolved path changed", (infra / "log").read_text())
        self.assertFalse((infra / "stop").exists())
        # The other journal's cache is left to a worker of its own, and is
        # not even created.
        self.assertFalse(garden.exists())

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

    def periodic(self):
        root = self.base / "work"
        (root / "projects").mkdir(parents=True)
        (root / "inbox.md").write_text("")
        self.config.write_text(
            '[work]\npath="work"\nvisibility="attention"\ngit=false\n'
            '[work.checks.notes]\ncommand=["./check", "a b", "$(touch injected)"]\ninterval="1d"\n'
            '[work.checks.invites]\ncommand=["./check", "invites"]\ninterval="1w"\n')
        script = root / "check"
        script.write_text('#!/bin/sh\nprintf "%s|%s\\n" "$1" "$2" >> runs\ncat result\n')
        script.chmod(0o700)
        (root / "result").write_text('{"count":2,"items":["missing Tuesday notes"]}')
        return root

    def checks_cli(self, *args, status=0):
        result = subprocess.run([sys.executable, "-B", HERE / "refresh.py", self.base, "--checks", *args],
                                text=True, capture_output=True, timeout=8)
        self.assertEqual(result.returncode, status, result.stderr)
        return result.stdout

    def test_periodic_label_and_level_validation(self):
        self.periodic()
        original = self.config.read_text()
        for setting in ('label="notes"', 'label="inbox"', 'label="Bad"', 'label="é"', 'label=""',
                        'label="a:b"', 'label="' + 'a' * 33 + '"', 'label=false', 'level="urgent"',
                        'level=1', 'colour="31"'):
            with self.subTest(setting=setting):
                self.config.write_text(original + setting + '\n[other]\nvisibility="always"\n')
                valid, invalid = refresh.load(self.config)
                self.assertEqual([w.label for w in valid], ["other"])
                self.assertEqual([label for label, _ in invalid], ["work"])
        self.config.write_text(original + 'label="' + 'a' * 32 + '"\nlevel="warning"\n')
        self.assertFalse(refresh.load(self.config)[1])

    def test_periodic_presentation_edits_and_manual_refresh(self):
        root = self.periodic()
        original = self.config.read_text().replace('git=false', 'git=false\ntodoist="Work"')
        self.config.write_text(original)
        self.query.side_effect = [[{"id": "T"}]]
        self.checks_cli("--trust", "notes")

        def fields():
            return self.counts.read_text().rstrip("\n").split("\t")[11:]

        def edit():
            self.assertEqual(fields(), ["notes:2 invites:?", "v1 notes:w:2 invites:w:?"])
            self.config.write_text(original.replace('[work.checks.notes]', '[work.checks.notes]\n'
                                                    'label="n"\nlevel="info"') +
                                   'label="inv"\nlevel="critical"\n')

        def inspect():
            self.assertEqual(fields(), ["notes:2 invites:?", "v1 n:i:2 inv:c:?"])
            self.assertEqual(self.render(), "[work 0 t1 notes:2 invites:?] > ")
            self.assertEqual(len((root / "runs").read_text().splitlines()), 1)
            self.assertIn("work.notes (every 1d) [prompt: n]", self.checks_cli())
            self.checks_cli("--refresh", "n", status=2)
            self.checks_cli("--trust", "invites")
            (root / "result").write_text("invalid output")
            self.checks_cli("--refresh", "work.notes", status=1)
            self.checks_cli("--refresh", "invites", status=1)
            self.assertEqual(fields(), ["notes:2~ invites:?", "v1 n:i:2! inv:c:!"])

        self.watch_cycles(self.base, edit, inspect)
        self.query.assert_called_once()
        self.assertEqual(fields(), ["notes:2~ invites:?", "v1 n:i:2! inv:c:!"])
        (root / "result").write_text('{"count":0}')
        self.checks_cli("--refresh", "notes")
        self.assertEqual(fields(), ["invites:?", "v1 inv:c:!"])
        self.checks_cli("--refresh", "invites")
        self.assertEqual(fields(), [])

    def test_periodic_tokens_share_observation_and_fit_reader_limit(self):
        self.periodic()
        quire = refresh.load(self.config)[0][0]
        check = refresh.Periodic(self.cache, quire, quire.checks[0])
        check.trust()
        check.state.attempted = 1
        check.state.count = 0
        row = "/é\talways\twork\t0\t0\t-\t100\t-\t0\t/é\t1"
        inline = row + "\tnotes:0~"
        extended = inline + "\tv1 notes:w:0~"
        with patch.object(check, "verified_script", wraps=check.verified_script) as verify:
            self.assertEqual(refresh.with_tokens(row, [check]), extended + "\n")
            verify.assert_called_once()
        for limit, expected in ((len(os.fsencode(extended)), inline), (len(os.fsencode(inline)), row)):
            with patch.object(refresh, "READER_LINE", limit):
                self.assertEqual(refresh.with_tokens(extended, [check]), expected + "\n")
        check.state.error = "timed out"
        self.assertEqual(refresh.with_tokens(row, [check]), inline + "\tv1 notes:w:0!\n")
        check.state.error = ""
        check.state.count = 3
        self.assertEqual(refresh.with_tokens(row, [check]), row + "\tnotes:3~\tv1 notes:w:3~\n")

    def test_periodic_intervals_survive_restart_and_failures(self):
        root = self.periodic()
        self.checks_cli("--trust", "notes")
        self.checks_cli("--trust", "invites")
        start = int(time.time())

        def cycle(after, expected):
            with worker_clock(time=lambda: start + after):
                refresh.refresh(refresh.load_trackers(self.config)[0], self.cache)
            self.assertEqual((root / "runs").read_text().splitlines(), expected)

        notes = "a b|$(touch injected)"
        both = [notes, "invites|"]
        cycle(0, both)
        self.assertFalse((root / "injected").exists())
        self.assertEqual(self.render(), "[work 0 notes:2 invites:2] > ")
        self.assertNotIn("Tuesday", self.counts.read_text())
        self.assertIn("missing Tuesday notes", self.checks_cli())
        (root / "result").write_text('{"count":true}')
        cycle(86399, both)
        cycle(86400, both + [notes])
        self.assertEqual(self.render(), "[work 0 notes:2~ invites:2] > ")
        self.assertIn("invalid output", self.checks_cli())
        self.assertIn("missing Tuesday notes", self.checks_cli())
        cycle(86430, both + [notes])
        (root / "result").write_text('{"count":0}')
        cycle(8 * 86400, both + [notes, "invites|", notes])
        self.assertEqual(self.render(), "> ")
        self.assertNotIn("Tuesday", self.checks_cli())

    def test_periodic_approval_binds_command_script_and_directory(self):
        root = self.periodic()
        self.watch_cycles(self.base)
        self.assertEqual(self.render(), "[work 0 notes:? invites:?] > ")
        self.assertIn("untrusted", self.checks_cli("--refresh", "notes", status=1))
        self.checks_cli("--trust", "work.notes")
        subprocess.run([sys.executable, "-B", HERE / "refresh.py", self.base, "--diagnose"],
                       check=True, capture_output=True)
        self.assertFalse((root / "runs").exists())
        original = self.config.read_text()
        for changed in (original.replace("a b", "x"), original.replace("1d", "1m"),
                        original.replace('path="work"', 'path="garden"')):
            self.config.write_text(changed)
            (self.base / "garden/check").write_bytes((root / "check").read_bytes())
            (self.base / "garden/check").chmod(0o700)
            self.assertIn("needs trust", self.checks_cli("--refresh", "notes", status=1))
        self.config.write_text(original)
        self.checks_cli("--refresh", "notes")
        (root / "runs").unlink()
        with (root / "check").open("a") as script:
            script.write("touch bad\n")
        self.assertIn("needs trust", self.checks_cli())
        self.checks_cli("--refresh", "notes", status=1)
        self.watch_cycles(self.base)
        self.assertEqual(self.render(), "[work 0 notes:? invites:?] > ")
        self.assertFalse((root / "bad").exists())
        self.checks_cli("--trust", "notes")
        self.config.write_text(original.replace("attention", "off"))
        self.checks_cli("--revoke", "work.notes")
        self.config.write_text(original)
        self.watch_cycles(self.base)
        self.assertFalse((root / "runs").exists())
        self.checks_cli("--trust", "notes")
        self.checks_cli("--revoke", "notes")
        self.assertIn("untrusted", self.checks_cli("--refresh", "notes", status=1))

    def test_manual_refresh_while_watched_updates_only_requested_check(self):
        root = self.periodic()
        self.config.write_text(self.config.read_text().replace('git=false', 'git=false\ntodoist="Work"'))
        self.query.side_effect = [[{"id": "T"}]]
        self.checks_cli("--trust", "notes")
        self.checks_cli("--trust", "invites")

        def refresh_one():
            self.assertEqual(self.render(), "[work 0 t1 notes:2 invites:2] > ")
            (root / "result").write_text('{"count":0}')
            self.checks_cli("--refresh", "notes")
            self.assertEqual(self.render(), "[work 0 t1 invites:2] > ")
            with refresh.open_lock(self.cache / "checks.lock") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.checks_cli("--refresh", "notes", status=2)

            self.config.write_text(self.config.read_text().replace("1d", "2d"))

        self.watch_cycles(self.base, refresh_one)
        self.assertEqual(self.render(), "[work 0 t1 notes:? invites:2] > ")
        self.assertEqual(len((root / "runs").read_text().splitlines()), 3)
        self.query.assert_called_once()

    def test_periodic_bad_results_and_timeout_are_isolated(self):
        root = self.periodic()
        self.checks_cli("--trust", "notes")
        for data in ('[]', '{"count":-1}', '{"count":1000000000}', '{"count":0.1}',
                     '{"count":2,"items":"bad"}', '{"count":1,"items":["\\u001b[31m"]}',
                     '{"count":1}' + ' ' * refresh.CHECK_BYTES):
            (root / "result").write_text(data)
            self.assertIn("invalid output", self.checks_cli("--refresh", "notes", status=1))
        (root / "check").write_text("#!/bin/sh\necho private >&2\nexit 7\n")
        self.checks_cli("--trust", "notes")
        self.assertIn("exit 7", self.checks_cli("--refresh", "notes", status=1))
        (root / "check").write_text("#!/bin/sh\nsleep 20\n")
        self.checks_cli("--trust", "notes")
        with patch.object(refresh, "CHECK_SECONDS", 0.1):
            self.watch_cycles(self.base)
        self.assertIn("timed out", self.checks_cli())
        self.assertEqual(self.render(), "[work 0 notes:? invites:?] > ")

    def test_periodic_config_and_cli(self):
        root = self.periodic()
        original = self.config.read_text()
        for before, after in (("1d", "0d"), ("1d", "1s"), ("notes", "Bad"), ("notes", "inbox"),
                              ("./check", "check"), ("command=", "unknown="), ('"a b"', 'false')):
            self.config.write_text(original.replace(before, after) + '[ok]\nvisibility="always"\n')
            valid, invalid = refresh.load(self.config)
            self.assertEqual([w.label for w in valid], ["ok"])
            self.assertEqual([label for label, _ in invalid], ["work"])
        self.config.write_text(original + original.replace("work", "home"))
        self.checks_cli("--trust", "notes", status=2)
        self.checks_cli("--trust", "unknown", status=2)
        (root / "quire.toml").write_text(original.replace('path="work"', 'path="."'))
        home = self.cache_home / "home"
        (home / ".venv/default/bin").mkdir(parents=True)
        (home / ".venv/default/bin/python").symlink_to(sys.executable)
        command = 'source "$1/shell.sh" && quire_add "$2" --as work && work checks --trust notes && work checks'
        output = subprocess.check_output(["bash", "--norc", "-c", command, "test", HERE.parent, root],
                                         cwd=self.base, env=dict(os.environ, HOME=str(home)), text=True)
        self.assertIn("trusted, never run", output)
        self.assertIn("work.invites", output)
        self.assertFalse((root / "runs").exists())
        self.config.unlink()
        self.assertIn("No periodic checks", self.checks_cli())
        self.assertIn("--refresh", self.checks_cli("--help"))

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

    def test_half_typed_section_is_not_polled_while_the_rest_refresh(self):
        inf = '[inf]\npath="infra"\nvisibility="always"\ntodoist="home"\n'
        gdn = '[gdn]\npath="garden"\nvisibility="always"\n'
        self.query.side_effect = lambda *args: [
            {"id": str(number)} for number in range({"home": 1, "work": 2, "next": 3}[args[3]])]
        seen = []

        def cycle(expected, polled, text, inbox=None):
            def step():
                rows = [line.split("\t") for line in self.counts.read_text().splitlines()]
                seen.append([(row[2], row[4], row[5]) for row in rows])
                self.assertEqual(seen[-1], expected)
                self.assertEqual([call.args[3] for call in self.query.call_args_list], polled)
                if inbox:
                    (self.base / "infra/inbox.md").write_text(inbox)
                self.config.write_text(text)
            return step

        whole = inf + gdn + 'todoist="work"\n'
        self.config.write_text(whole)
        self.watch_cycles(
            self.base,
            # The user starts to swap the tracker of one section for another.
            cycle([("inf", "0", "t1"), ("gdn", "0", "t2")], ["home", "work"],
                  whole + 'issues="o/r"\n', "- one\n"),
            # Its row has gone, nothing was asked for it and the other row is
            # fresh. A line that is not TOML then pauses the whole file.
            cycle([("inf", "1", "t1")], ["home", "work"], whole + 'issues="o/\n', "- one\n- two\n"),
            cycle([("inf", "1", "t1")], ["home", "work"], inf + gdn + 'todoist="-work"\n'),
            cycle([("inf", "2", "t1")], ["home", "work"], whole),
            # Back as it was: the row returns without a second call. A new
            # tracker beside the old one is not asked either.
            cycle([("inf", "2", "t1"), ("gdn", "0", "t2")], ["home", "work"],
                  inf + gdn + 'todoist="next"\nasana=true\n'),
            cycle([("inf", "2", "t1")], ["home", "work"], inf + gdn + 'todoist="next"\n'),
            # A changed setting that is valid is asked once.
            cycle([("inf", "2", "t1"), ("gdn", "0", "t3")], ["home", "work", "next"], inf),
        )
        self.assertEqual(len(seen), 7)
        lines = [line.split(" ", 3)[3] for line in (self.cache / "log").read_text().splitlines()]
        left_out = "config: left out gdn: invalid settings, which --diagnose names"
        self.assertEqual([line.split(" at ")[0] for line in lines],
                         [left_out, "config: TOMLDecodeError", left_out])

    def test_removed_or_hidden_section_is_asked_again_when_it_returns(self):
        # Only an invalid section keeps its tracker. One that is taken out
        # of the file or switched off is forgotten, as it always was.
        inf = '[inf]\npath="infra"\nvisibility="always"\ntodoist="home"\n'
        gdn = '[gdn]\npath="garden"\nvisibility="always"\n'
        self.query.side_effect = lambda *args: [{"id": "1"}]
        self.config.write_text(inf + gdn)

        def cycle(labels, calls, text):
            def step():
                rows = [line.split("\t") for line in self.counts.read_text().splitlines()]
                self.assertEqual([row[2] for row in rows], labels)
                self.assertEqual(self.query.call_count, calls)
                self.config.write_text(text)
            return step

        self.watch_cycles(
            self.base,
            cycle(["inf", "gdn"], 1, gdn),
            cycle(["gdn"], 1, inf + gdn),
            cycle(["inf", "gdn"], 2, inf.replace("always", "off") + gdn),
            cycle(["gdn"], 2, inf + gdn),
            cycle(["inf", "gdn"], 3, inf + gdn),
            cycle(["inf", "gdn"], 3, inf + gdn),
        )
        self.assertFalse((self.cache / "log").exists())

    def test_upgrade_retries_incomplete_edits_and_failed_exec(self):
        script = self.base / "refresh.py"
        original = b"print('original')"
        digest = refresh.sha256(original).hexdigest()
        with (self.cache / "lock").open("a") as lock:
            end = b"\n" + refresh.END_MARKER + b"\n"
            for source in (None, original, b"", b"def unfinished(", b"def unfinished(" + end,
                           b"print('no marker')\n"):
                if source is not None:
                    script.write_bytes(source)
                refresh.upgrade(script, digest, self.base, lock, None)
            self.execv.assert_not_called()

            def failed_exec(program, argv):
                self.assertTrue(os.get_inheritable(lock.fileno()))
                self.assertEqual(argv[-4:-1], ["--resume", str(lock.fileno()), "123.5"])
                raise OSError("exec failed")

            self.execv.side_effect = failed_exec
            script.write_bytes(b"print('updated')" + end)
            refresh.upgrade(script, digest, self.base, lock, 123.5)
            self.execv.assert_called_once()
            self.assertFalse(os.get_inheritable(lock.fileno()))

    def test_upgrade_refuses_a_truncated_copy(self):
        script = self.base / "refresh.py"
        source = (HERE / "refresh.py").read_bytes()
        lines = source.splitlines(keepends=True)
        self.assertEqual(lines[-1], refresh.END_MARKER + b"\n")
        self.assertEqual(source.count(refresh.END_MARKER), 2)

        def cut_before(text):
            (index,) = [number for number, line in enumerate(lines) if line.startswith(text)]
            return b"".join(lines[:index])

        # These copies end at a statement boundary and compile, so only the
        # missing last line tells them from a complete file.
        decorators = [b"".join(lines[:i]) for i, line in enumerate(lines) if line.startswith(b"@dataclass")]
        self.assertTrue(decorators)
        boundaries = [*decorators, cut_before(b"def main("), cut_before(b'if __name__ == "__main__":'),
                      b"".join(lines[:-1]).rstrip() + b"\n"]
        for copy in boundaries:
            compile(copy, str(script), "exec")
        self.assertTrue(boundaries[-1].endswith(b"\n    main()\n"))
        cuts = boundaries + [b"".join(lines[:number]) for number in range(len(lines))]
        # A cut inside the last line, and inside the line that defines the marker.
        cuts += [source[:-2], source[:-40], source[:source.index(refresh.END_MARKER) + len(refresh.END_MARKER)]]
        # The marker must be the whole last line, not only the end of it.
        cuts += [b"pass  " + refresh.END_MARKER + b"\n", b"pass\n " + refresh.END_MARKER + b"\n"]
        for copy in cuts[-2:]:
            compile(copy, str(script), "exec")
        with (self.cache / "lock").open("a") as lock:
            for copy in cuts:
                script.write_bytes(copy)
                refresh.upgrade(script, "other", self.base, lock, None)
                self.assertFalse(self.execv.called, f"ran a copy cut at byte {len(copy)}")
            self.execv.side_effect = OSError("exec failed")
            for complete in (source, source.rstrip(b"\n"), source + b"\n"):
                self.execv.reset_mock()
                script.write_bytes(complete)
                refresh.upgrade(script, "other", self.base, lock, None)
                self.execv.assert_called_once()

    def test_refused_replacement_is_logged_once_per_file(self):
        self.config.write_text('[inf]\npath="infra"\nvisibility="always"')
        script = self.base / "refresh.py"
        source = (HERE / "refresh.py").read_bytes()
        script.write_bytes(source)
        self.enterContext(patch.object(refresh, "SCRIPT", script))
        log = self.cache / "log"

        def refusals():
            lines = log.read_text().splitlines() if log.exists() else []
            self.assertFalse([line for line in lines if "upgrade: ignored" not in line])
            return [line.split("sha256 ")[1] for line in lines]

        def install(copy):
            def step():
                script.write_bytes(copy)
            return step

        def unchanged():
            self.assertEqual(refusals(), [])

        def first_seen():
            self.assertEqual(len(refusals()), 1)

        def second_seen():
            self.assertEqual(len(set(refusals())), 2)

        cut = source[:source.index(b'if __name__ == "__main__":')]
        # The copy stays for several cycles and then a different one arrives.
        self.watch_cycles(self.base, unchanged, install(cut), first_seen, first_seen,
                          install(cut + b"pass\n"), second_seen, install(source))
        self.assertEqual(len(refusals()), 2)
        self.assertIn("ignored a refresh.py that does not end with its closing line", log.read_text())
        self.execv.assert_not_called()

    def test_truncated_script_leaves_the_worker_running(self):
        self.config.write_text('[inf]\npath="infra"\nvisibility="always"')
        script = self.base / "refresh.py"
        source = (HERE / "refresh.py").read_text()
        self.assertEqual(source.count("\nLOCAL_SECONDS = 30\n"), 1)
        source = source.replace("\nLOCAL_SECONDS = 30\n", "\nLOCAL_SECONDS = 0.1\n")
        script.write_text(source)

        def install(text):
            pending = self.base / "pending.py"
            pending.write_text(text)
            pending.replace(script)

        def wait_for(condition, description):
            deadline = time.monotonic() + 8
            while not condition():
                self.assertIsNone(worker.poll(), f"The worker exited while waiting for {description}")
                if time.monotonic() >= deadline:
                    self.fail(f"Timed out waiting for {description}")
                time.sleep(0.03)

        def inbox_count(expected):
            return self.counts.exists() and f"\tinf\t1\t{expected}\t" in self.counts.read_text()

        with subprocess.Popen([sys.executable, "-B", script, self.base, "--watch"], cwd=self.base,
                              stdin=subprocess.DEVNULL) as worker:
            try:
                wait_for(lambda: inbox_count(0), "the first refresh")
                # An interrupted write left everything up to the call of main().
                install(source[:source.index('if __name__ == "__main__":')])
                (self.base / "infra/inbox.md").write_text("- new\n")
                wait_for(lambda: inbox_count(1), "a refresh after the truncated copy")
                # The complete file arrives later and is picked up.
                install("""
import os
from pathlib import Path
Path('upgraded').write_text(str(os.getpid()))
Path(%r).touch()
""" % str(self.cache / "stop") + source)
                self.assertEqual(worker.wait(timeout=8), 0)
                self.assertEqual((self.base / "upgraded").read_text(), str(worker.pid))
            finally:
                if worker.poll() is None:
                    worker.kill()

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
with open(%r) as probe:
    try:
        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        Path('upgraded').write_text(str(os.getpid()))
Path(%r).touch()
""" % (str(self.cache / "lock"), str(self.cache / "stop")) + source)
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
                self.assertFalse(refresh.active_shells(self.cache_of(self.base / "garden")))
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
        cache = self.cache_of(root)
        self.install_test_python()
        script = r"""
            source "$1/prompt.sh"
            PATH=$DIGEST_PATH
            quire_prompt_enable "$2" --watch || exit 1
            read -r _ || true
        """
        shells = {}

        def open_shell(name):
            shells[name] = subprocess.Popen(
                ["bash", "--norc", "-c", script, "test", HERE, root], cwd=self.base,
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                env=dict(os.environ, HOME=str(self.base), TEST_PYTHON=sys.executable, EXIT_MARKER=name,
                         TEST_LOCAL_SECONDS="0.1", TEST_IDLE_SECONDS="0.6", DIGEST_PATH=self.digest_only_path()))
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
                (self.cache_of(root) / "stop").touch()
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
        cache = self.cache_of(root)
        self.install_test_python()
        target = self.base / "target"
        target.mkdir()

        def symlinked():
            cache.symlink_to(target)
            return cache.unlink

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
                    self.assertIn(str(cache), result.stderr)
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
        cache = self.cache_of(root)
        self.install_test_python()
        self.addCleanup(self.stop_test_worker, root)
        script = r"""
            source "$1/prompt/prompt.sh"
            PROMPT_COMMAND=existing
            quire_prompt_enable "$2" --watch
            echo "status=$? hooks=${PROMPT_COMMAND[*]}"
            until [[ -s $2/first.running ]]; do sleep 0.03; done
            markers=("$(quire_prompt_cache "$2")/shell-$BASHPID-"*)
            [[ -f ${markers[0]} ]] && echo registered
        """
        result = self.launch(script, root)
        self.assertEqual(result.stdout, "status=0 hooks=existing quire_prompt_update\nregistered\n")
        self.assertIn("cannot load", result.stderr)
        self.assertIn("quire.toml", result.stderr)
        self.assertIn("until the file is repaired", result.stderr)
        self.assertFalse((cache / "counts").exists())
        # Repair the file only after a worker cycle has read the bad one. A
        # repair that lands before the first cycle leaves nothing in the log.
        log = cache / "log"
        self.wait_for(lambda: log.exists() and "config: TOMLDecodeError" in log.read_text(),
                      "the worker to record the bad configuration")
        self.assertFalse((cache / "counts").exists())
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        self.wait_for(lambda: (cache / "counts").exists() and "\tgdn\t1\t0\t" in (cache / "counts").read_text(),
                      "the worker to refresh after the repair")

    def test_launcher_names_invalid_sections_and_the_worker_refreshes_the_rest(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n[one]\nvisibility="x"\n'
                                         '[two]\nvisibility="always"\ncolour="red"\n')
        cache = self.cache_of(root)
        self.install_test_python()
        self.addCleanup(self.stop_test_worker, root)
        script = r"""
            source "$1/prompt/prompt.sh"
            quire_prompt_enable "$2" --watch
            echo "status=$?"
            until [[ -s $2/first.running ]]; do sleep 0.03; done
        """
        result = self.launch(script, root)
        self.assertEqual(result.stdout, "status=0\n")
        self.assertIn("show no badge", result.stderr)
        self.assertIn("  one: invalid visibility\n", result.stderr)
        self.assertIn("  two: unknown setting 'colour'\n", result.stderr)
        self.assertNotIn("cannot load", result.stderr)
        self.wait_for(lambda: (cache / "counts").exists(), "the worker to refresh the valid section")
        rows = [line.split("\t") for line in (cache / "counts").read_text().splitlines()]
        self.assertEqual([row[2:5] for row in rows], [["gdn", "1", "0"]])
        self.wait_for(lambda: (cache / "log").exists(), "the worker to log the sections")
        self.assertIn("config: left out one two: invalid settings", (cache / "log").read_text())

    def test_launcher_and_watcher_bound_reports_of_paths_the_cache_cannot_encode(self):
        root = self.base / "garden"
        labels = ["b" * 3000, *(f"b{number}" for number in range(1, 25))]
        (root / "quire.toml").write_text(
            '[gdn]\nvisibility="always"\n[bad]\nvisibility="x"\n' +
            "".join(f'[{label}]\npath="caf\u00e9"\nvisibility="always"\n' for label in labels),
            encoding="utf-8")
        cache = self.cache_of(root)
        self.install_test_python()
        self.addCleanup(self.stop_test_worker, root)
        script = r"""
            source "$1/prompt/prompt.sh"
            export LC_ALL=C PYTHONUTF8=0 PYTHONCOERCECLOCALE=0
            quire_prompt_enable "$2" --watch
            echo "status=$?"
            until [[ -s $2/first.running ]]; do sleep 0.03; done
        """
        result = self.launch(script, root)
        self.assertEqual(result.stdout, "status=0\n")
        self.wait_for(lambda: (cache / "counts").exists(), "the worker to refresh the valid section")
        rows = [line.split("\t") for line in (cache / "counts").read_text().splitlines()]
        self.assertEqual([row[2:5] for row in rows], [["gdn", "1", "0"]])
        first = "b" * 40 + "..."
        names = " ".join([first, *labels[1:20]])
        with self.subTest(report="log"):
            lines = [line.split(" ", 3)[3] for line in (cache / "log").read_text().splitlines()]
            self.assertEqual(lines, ["config: left out bad: invalid settings, which --diagnose names",
                                     f"refresh: left out {names} and 5 more: the cache file cannot encode the path"])
        with self.subTest(report="terminal"):
            self.assertIn("  bad: invalid visibility\n", result.stderr)
            self.assertEqual(result.stderr.count("no badge is written"), 20)
            self.assertIn(f": {first}: no badge is written", result.stderr)
            self.assertIn(r"caf\xe9", result.stderr)
            self.assertIn("and 5 more whose path cannot be encoded.", result.stderr)
            self.assertTrue(result.stderr.isascii())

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

    def restart(self, expected, **clock):
        """Poll once with fresh trackers, as a new worker would."""
        with worker_clock(**clock):
            trackers, _ = refresh.load_trackers(self.config)
            refresh.refresh(trackers, self.cache)
        rows = [line.split("\t") for line in self.counts.read_text().splitlines()]
        self.assertEqual([row[5] for row in rows], expected)
        return trackers

    def test_tracker_counts_survive_a_restart(self):
        todoist = '[inf]\npath="infra"\nvisibility="always"\ntodoist="home"\n'
        self.config.write_text(todoist)
        down = FileNotFoundError()
        # Nothing is stored before the first successful poll.
        self.query.side_effect = [down]
        self.restart(["t?"])
        self.assertFalse(list(self.cache.glob("tracker-*")))
        self.query.side_effect = [[{"id": "1"}, {"id": "2"}]]
        self.restart(["t2"])
        state = self.cache / "tracker-inf"
        stored = state.read_text()
        self.assertRegex(stored, r"\A1\t[0-9a-f]{64}\t2\t[0-9]+\n\Z")
        self.assertNotIn("home", stored)
        self.assertEqual(state.stat().st_mode & 0o777, 0o600)

        # A new worker that cannot reach the tracker shows the stored count
        # as stale, then the fresh count once a poll succeeds.
        self.query.side_effect = [down, [{"id": "1"}, {"id": "2"}, {"id": "3"}]]
        trackers = self.restart(["t2~"])
        self.assertEqual(state.read_text(), stored)
        for tracker in trackers:
            tracker.next_check = 0
        refresh.refresh(trackers, self.cache)
        self.assertIn("\tt3\t", self.counts.read_text())
        self.assertRegex(state.read_text(), r"\A1\t[0-9a-f]{64}\t3\t")

        # The limit is a day, with a minute of clock skew allowed.
        now = time.time()
        for offset, expected in [(refresh.STATE_SECONDS - 60, "t3~"), (refresh.STATE_SECONDS + 60, "t?"),
                                 (-30, "t3~"), (-120, "t?")]:
            with self.subTest(offset=offset):
                self.query.side_effect = [down]
                self.restart([expected], time=lambda: now + offset)

        # A setting that does not change what is counted keeps the count.
        self.query.side_effect = [down]
        self.config.write_text(todoist.replace("always", "attention") + "git=false\n")
        self.restart(["t3~"])
        # A zero is kept too. Fresh zeros are hidden and a stale one is shown.
        self.query.side_effect = [[], down]
        self.restart(["-"])
        self.restart(["t0~"])

    def test_changed_tracker_settings_discard_the_stored_count(self):
        todoist = '[inf]\npath="infra"\nvisibility="always"\ntodoist="home"\n'
        asana = f"overdue=4\nchecked={int(time.time())}\n"
        self.asana_file("infra").write_text(asana)
        down = FileNotFoundError()
        for first, changed, unknown in [
            (todoist, todoist.replace("home", "work"), "t?"),
            # The same value under another tracker type.
            (todoist.replace("home", "owner/home"), todoist.replace('todoist="home"', 'issues="owner/home"'), "i?"),
            (todoist.replace('todoist="home"', "asana=true"), todoist.replace("infra", "garden")
             .replace('todoist="home"', "asana=true"), "a?"),
        ]:
            with self.subTest(changed=changed):
                self.config.write_text(first)
                self.query.side_effect = [[{"id": "1"}], down, down, down]
                badge = self.restart(["a4" if "asana" in first else "t1"])[0].badge
                self.config.write_text(changed)
                self.restart([unknown])
                # The stored count still belongs to the first setting.
                self.config.write_text(first)
                self.asana_file("infra").unlink()
                self.restart([badge + "~"])
                self.asana_file("infra").write_text(asana)
                (self.cache / "tracker-inf").unlink()

        # A running worker drops the count as well when the setting changes.
        self.config.write_text(todoist)
        self.query.side_effect = [[{"id": "1"}], down]
        trackers = self.restart(["t1"])
        self.config.write_text(todoist.replace("home", "work"))
        refresh.refresh(refresh.load_trackers(self.config, trackers)[0], self.cache)
        self.assertIn("\tt?\t", self.counts.read_text())

    def test_tracker_state_is_written_sparingly_and_read_late(self):
        self.config.write_text('[ctx]\npath="context"\nvisibility="always"\nasana=true\n')
        asana = self.asana_file("context")
        state = self.cache / "tracker-ctx"
        start = 1_800_000_000
        now = start

        def poll(trackers, expected):
            with worker_clock(time=lambda: now):
                refresh.refresh(trackers, self.cache)
            self.assertEqual(self.counts.read_text().split("\t")[5], expected)

        def stored():
            return state.read_text().rstrip("\n").split("\t")[2:]

        # The state is read on the first poll and never again, so nothing in
        # the cache is opened before the worker has checked the directory.
        with patch.object(refresh, "load_state", wraps=refresh.load_state) as load_state:
            trackers, _ = refresh.load_trackers(self.config)
            load_state.assert_not_called()
            # A count from a file that is already stale is not stored.
            asana.write_text(f"overdue=4\nchecked={start - 3600}\n")
            poll(trackers, "a4~")
            load_state.assert_called_once()
            self.assertFalse(state.exists())
            asana.write_text(f"overdue=4\nchecked={start}\n")
            poll(trackers, "a4")
            load_state.assert_called_once()
        self.assertEqual(stored(), ["4", str(start)])

        # An unchanged count is written again once per tracker interval, so
        # a count that stays the same does not age past the limit.
        for elapsed, written in [(30, start), (refresh.TRACKER_SECONDS - 1, start),
                                 (refresh.TRACKER_SECONDS, start + refresh.TRACKER_SECONDS),
                                 (refresh.TRACKER_SECONDS + 30, start + refresh.TRACKER_SECONDS)]:
            with self.subTest(elapsed=elapsed):
                now = start + elapsed
                asana.write_text(f"overdue=4\nchecked={now}\n")
                poll(trackers, "a4")
                self.assertEqual(stored(), ["4", str(written)])
        # A changed count is written at once.
        now += 30
        asana.write_text(f"overdue=5\nchecked={now}\n")
        poll(trackers, "a5")
        self.assertEqual(stored(), ["5", str(now)])
        # A stale file does not refresh the stored time either.
        now += 2 * refresh.TRACKER_SECONDS + 1
        poll(trackers, "a5~")
        self.assertEqual(stored(), ["5", str(now - 2 * refresh.TRACKER_SECONDS - 1)])

        # A count the loader would refuse is shown and not written.
        before = state.read_bytes()
        asana.write_text(f"overdue={10**9}\nchecked={now}\n")
        poll(trackers, f"a{10**9}")
        self.assertEqual(state.read_bytes(), before)
        asana.write_text(f"overdue={10**9 - 1}\nchecked={now}\n")
        poll(trackers, f"a{10**9 - 1}")
        self.assertEqual(stored(), [str(10**9 - 1), str(now)])

    def test_malformed_tracker_state_is_ignored(self):
        self.config.write_text('[inf]\npath="infra"\nvisibility="always"\ntodoist="home"\n')
        self.query.side_effect = [[{"id": "1"}, {"id": "2"}]]
        self.restart(["t2"])
        state = self.cache / "tracker-inf"
        good = state.read_bytes()
        version, key, count, read = good.rstrip(b"\n").split(b"\t")
        down = FileNotFoundError()
        self.query.side_effect = [down]
        self.restart(["t2~"])

        def line(*fields):
            return b"\t".join(fields) + b"\n"

        big = self.base / "big"
        with big.open("wb") as file:
            file.write(good)
            file.truncate(refresh.MAX_FILE_BYTES + 1)
        contents = [
            b"", b"\0" * 4096, good.rstrip(b"\n"), good + good, good + b"\n", b" " + good, good.replace(b"\t", b" "),
            line(b"2", key, count, read), line(version, key.upper(), count, read),
            line(version, key[:-1], count, read), line(version, b"0" * 64, count, read),
            line(version, key, b"-2", read), line(version, key, b"2~", read),
            line(version, key, b"1" * 10, read), line(version, key, "\u0662".encode(), read),
            line(version, key, b"2\t$(touch injected)", read), line(version, key, b"$(touch injected)", read),
            line(version, key, count, b"1" * 13), line(version, key, count, read + b".5"),
            line(version, key, count, b"0"), line(version, key, count, read, b"extra"),
            line(version, key, count), b"\xff\xfe" + good, b'{"count": 2}\n',
        ]

        def fifo():
            os.mkfifo(state)

        def oversized_link():
            state.symlink_to(big)

        def device_link():
            state.symlink_to("/dev/zero")

        def dangling_link():
            state.symlink_to(self.base / "absent")

        for arrange in [*contents, fifo, oversized_link, device_link, dangling_link, state.mkdir]:
            with self.subTest(arrange=arrange):
                if isinstance(arrange, bytes):
                    state.write_bytes(arrange)
                else:
                    arrange()
                try:
                    self.query.side_effect = [down]
                    self.restart(["t?"])
                    self.assertFalse(list(self.base.rglob("injected")))
                    # A poll that succeeds still gives a badge, and replaces
                    # anything but a directory with a valid file.
                    self.query.side_effect = [[{"id": "1"}], down]
                    self.restart(["t1"])
                    if not state.is_dir() or state.is_symlink():
                        self.assertFalse(state.is_symlink())
                        self.restart(["t1~"])
                    self.assertFalse(list(self.cache.glob("tmp*")))
                finally:
                    if state.is_dir() and not state.is_symlink():
                        state.rmdir()
                    else:
                        state.unlink(missing_ok=True)
        self.assertFalse((self.base / "absent").exists())
        self.assertEqual(big.stat().st_size, refresh.MAX_FILE_BYTES + 1)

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
        checked = time.strftime("%Y-%m-%d %H:%M")
        self.asana_file("context").write_text(f"open=11\noverdue=4\nchecked={checked}\n")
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
        return (self.cache_of(root) / "counts").read_text().split("\t")[3:5]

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
        os.mkfifo(self.asana_file("context"))
        refresh.refresh(trackers, self.cache)
        self.assertIn("\ta?\t", self.counts.read_text())

    def test_asana_freshness_when_clocks_go_back(self):
        self.addCleanup(time.tzset)
        self.enterContext(patch.dict(os.environ, TZ="America/New_York"))
        time.tzset()
        # 01:30 happens twice on 2026-11-01, an hour apart.
        first, second = 1793511000, 1793514600
        for moment in first, second:
            if time.localtime(moment)[:5] != (2026, 11, 1, 1, 30):
                self.skipTest("no zone data for America/New_York")
        self.config.write_text('[ctx]\npath="context"\nvisibility="always"\nasana=true')
        ((quire,), _) = refresh.load(self.config)

        def badge(checked, now):
            self.asana_file("context").write_text(f"overdue=4\nchecked={checked}\n")
            with worker_clock(time=lambda: now):
                return refresh.Tracker(quire).read()

        for now, offset, other in [(first, "-04:00", "-05:00"), (second, "-05:00", "-04:00")]:
            utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
            for checked in (now, f"2026-11-01 01:30{offset}", f"2026-11-01T01:30:00{offset}",
                            f"2026-11-01T01:30:00{offset.replace(':', '')}", utc,
                            time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now - 1200))):
                with self.subTest(now=now, checked=checked):
                    self.assertEqual(badge(checked, now), "a4")
            # The same wall time in the other occurrence is an hour away.
            for checked in (now - 1260, now + 120, f"2026-11-01 01:30{other}", f"2026-11-01 01:09{offset}"):
                with self.subTest(now=now, checked=checked):
                    self.assertEqual(badge(checked, now), "a4~")
        # Without an offset the time is read as the first occurrence.
        self.assertEqual(badge("2026-11-01 01:30", first), "a4")
        self.assertEqual(badge("2026-11-01 01:30", second), "a4~")
        for checked in ("2026-11-01T01:30:00", "2026-11-01", "soon", "", "-5", "1e9", "1" * 13,
                        "\u0661\u0667\u0669\u0663\u0665\u0661\u0661\u0660\u0660\u0660"):
            with self.subTest(checked=checked):
                self.assertEqual(badge(checked, first), "a?")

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
            self.assertEqual(self.counts.read_text().rstrip("\n").split("\t")[7:9], [str(timestamp), "0"])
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

    def test_git_marks_of_a_journal_whose_directory_name_ends_in_a_newline(self):
        # The configuration refuses a path with a newline, so the badge
        # reaches such a journal through a symlink only.
        root = self.base / "infra\n\n"
        (self.base / "infra").rename(root)
        (self.base / "link").symlink_to(root)
        trackers = self.configure('[inf]\npath="link"\nvisibility="attention"')
        timestamp = int(time.time()) - 2 * 86400
        self.journal_command(root, "git", "init", "-q")
        self.journal_command(root, "git", "add", ".")
        self.journal_command(root, "git", "commit", "-qm", "Journal", GIT_COMMITTER_DATE=f"@{timestamp} +0000")
        for path in root, self.base / "link":
            self.assertEqual(refresh.git_state(path), (timestamp, 0, False))
        refresh.refresh(trackers, self.cache)
        self.assertEqual(self.counts.read_text().rstrip("\n").split("\t")[7:9], [str(timestamp), "0"])
        self.assertEqual(self.render("link"), "[inf 1 2d] > ")
        (root / "notes.md").write_text("Untracked\n")
        refresh.refresh(trackers, self.cache)
        self.assertEqual(self.render("link"), "[inf 1 2d!] > ")
        # The directory beside it without the newlines is not this journal.
        (self.base / "infra/.git").mkdir(parents=True)
        self.assertEqual(refresh.git_state(self.base / "infra"), ("-", 0, False))

    def test_refresh_leaves_the_journal_as_git_has_it(self):
        root = self.base / "garden"
        (root / "quire.toml").write_text('[gdn]\nvisibility="always"\n')
        self.journal_command(root, "git", "init", "-q")
        self.journal_command(root, "git", "add", ".")
        self.journal_command(root, "git", "commit", "-qm", "Journal")
        before = sorted(path.name for path in root.iterdir())
        for _ in range(2):
            subprocess.run([sys.executable, "-B", HERE / "refresh.py", root], check=True, timeout=5)
            self.assertEqual((self.cache_of(root) / "counts").read_text().rstrip("\n").split("\t")[8], "0")
        # The cache is outside the journal, so there is nothing to ignore.
        self.assertEqual(sorted(path.name for path in root.iterdir()), before)
        self.assertEqual(sorted(path.name for path in self.cache_of(root).iterdir()),
                         ["counts", "journal", "lock", "registration"])
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        status = subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=all", "--ignored"], cwd=root, env=env, text=True)
        self.assertEqual(status, "")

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
            self.assertEqual(self.counts.read_text().split("\t")[7] == "-", state != "committed")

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
                self.assertEqual(self.counts.read_text().rstrip("\n").split("\t")[7:9], [written, dirty])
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
        for fields in ("bad\t1", "1\t2", "1", "1234567890123\t1", "-\t1",
                       "a[$(touch injected)]\t1", "1\t$(touch injected)"):
            with self.subTest(fields=fields):
                self.counts.write_text(f"{row}\t{fields}\n")
                self.assertEqual(self.render(), "[inf 1 a1 inbox:1] > ")
        self.assertFalse(list(self.base.rglob("injected")))

    def protected(self, name, visibility="attention"):
        """Make a committed journal, run protect in it and return its real path."""
        root = Path(os.path.realpath(self.base)) / name
        self.journal_command(root, "git", "init", "-q")
        self.journal_command(root, "git", "add", ".")
        self.journal_command(root, "git", "commit", "-qm", "Journal")
        try:
            self.journal_command(root, HERE.parent / "bin/quire", root, "protect")
        except subprocess.CalledProcessError as failed:
            # protect needs Gitleaks. Show its own words instead of a bare status.
            self.fail(f"protect failed with status {failed.returncode}: {failed.stderr.decode(errors='replace')}")
        self.trackers = self.configure(f'[inf]\npath="{root}"\nvisibility="{visibility}"')
        self.assertEqual(self.checks(root)[0], [])
        return root

    def own_git_settings(self):
        # The worker drops GIT_ variables, so keep the Git settings of whoever
        # runs the tests away with an empty home directory instead.
        home = self.base / "home"
        home.mkdir(exist_ok=True)
        return patch.dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home))

    def checks(self, root, **worker):
        """Refresh, then return the row's fields after the ninth and the prompt.

        Keyword arguments are environment variables for the refresh alone.
        """
        with self.own_git_settings(), patch.dict(os.environ, worker):
            refresh.refresh(self.trackers, self.cache)
        fields = self.counts.read_text().rstrip("\n").split("\t")
        self.assertEqual(fields[0], str(root))
        return fields[9:], self.render()

    def assert_unchecked(self, root):
        # A journal path with no symlink stands in for the resolved path.
        self.assertEqual(self.checks(root), ([str(root), "1"], "[inf 1 unchecked] > "))

    def test_moved_journal_is_marked_unchecked(self):
        old = self.protected("infra")
        root = old.with_name("renamed")
        old.rename(root)
        self.trackers = self.configure(f'[inf]\npath="{root}"\nvisibility="attention"')
        self.assert_unchecked(root)
        # protect repairs the path and the next refresh drops the mark.
        self.journal_command(root, HERE.parent / "bin/quire", root, "protect")
        self.assertEqual(self.checks(root), ([], "> "))

    def test_deleted_edited_or_unrunnable_hook_is_marked_unchecked(self):
        root = self.protected("infra")
        for hook in ("pre-commit", "commit-msg"):
            installed = root / ".git/hooks" / hook
            original = installed.read_bytes()
            for change in ("deleted", "edited", "not executable"):
                with self.subTest(hook=hook, change=change):
                    if change == "deleted":
                        installed.unlink()
                    elif change == "edited":
                        installed.write_bytes(original + b"exit 0\n")
                    else:
                        installed.chmod(0o644)
                    self.assert_unchecked(root)
                    installed.write_bytes(original)
                    installed.chmod(0o755)
                    self.assertEqual(self.checks(root), ([], "> "))

    def test_hooks_path_in_worktree_configuration_is_marked_unchecked(self):
        root = self.protected("infra")
        (self.base / "other hooks").mkdir()
        self.journal_command(root, "git", "config", "extensions.worktreeConfig", "true")
        self.journal_command(root, "git", "config", "--worktree", "core.hooksPath", self.base / "other hooks")
        self.assert_unchecked(root)
        self.journal_command(root, "git", "config", "--worktree", "--unset", "core.hooksPath")
        self.assertEqual(self.checks(root), ([], "> "))

    def test_hooks_path_in_an_included_file_is_marked_unchecked(self):
        root = self.protected("infra")
        (self.base / "other hooks").mkdir()
        (root / ".git/extra").write_text(f"[core]\n\thooksPath = {self.base}/other hooks\n")
        self.journal_command(root, "git", "config", "include.path", "extra")
        self.assert_unchecked(root)
        self.journal_command(root, "git", "config", "--unset", "include.path")
        self.assertEqual(self.checks(root), ([], "> "))

    def test_lost_hooks_directory_of_an_earlier_version_is_marked_unchecked(self):
        # Earlier versions pointed core.hooksPath at the toolkit and recorded
        # nothing else, so protect has not been run here in today's sense.
        root = Path(os.path.realpath(self.base)) / "infra"
        self.trackers = self.configure(f'[inf]\npath="{root}"\nvisibility="attention"')
        self.journal_command(root, "git", "init", "-q")
        self.journal_command(root, "git", "add", ".")
        self.journal_command(root, "git", "commit", "-qm", "Journal")
        self.assertEqual(self.checks(root), ([], "> "))
        (self.base / "toolkit/journal-hooks").mkdir(parents=True)
        self.journal_command(root, "git", "config", "core.hooksPath", self.base / "toolkit/journal-hooks")
        self.assertEqual(self.checks(root), ([], "> "))
        (self.base / "toolkit").rename(self.base / "moved toolkit")
        self.assert_unchecked(root)

    def test_unchecked_mark_is_left_off_where_it_does_not_apply(self):
        root = self.protected("infra", "always")
        # Commits that the journal's hook blocks are checked in effect, and
        # Git says so itself.
        self.journal_command(root, "git", "config", "quire.journalHooks", self.base / "gone/journal-hooks")
        self.assertEqual(self.checks(root), ([], "[inf 1] > "))
        # That answer is one the worker knows, so it has nothing to report.
        self.assertIsNone(self.trackers[0].check_failure)
        self.assertEqual(list(refresh.check_reports(self.trackers)), [])
        self.journal_command(root, HERE.parent / "bin/quire", root, "protect")
        (root / ".git/hooks/pre-commit").unlink()
        self.assert_unchecked(root)
        # The mark needs the journal's root, not a directory inside it.
        self.trackers = self.configure(f'[inf]\npath="{root}/projects"\nvisibility="always"')
        self.assertEqual(self.checks(root / "projects"), ([], "[inf ? inbox:?] > "))
        # git = false turns the check off with the other Git reads.
        self.trackers = self.configure(f'[inf]\npath="{root}"\nvisibility="always"\ngit=false')
        with patch.object(refresh, "checks_off", side_effect=AssertionError):
            self.assertEqual(self.checks(root), ([], "[inf 1] > "))

    def test_commit_check_ignores_the_callers_git_and_bash_settings(self):
        root = self.protected("infra")
        (root / ".git/hooks/pre-commit").unlink()
        other = self.base / "garden"
        self.journal_command(other, "git", "init", "-q")
        startup = self.base / "startup.sh"
        startup.write_text("git() { return 1; }\n")
        # Each of these would answer for another repository or for no Git at
        # all, and the journal would lose its mark.
        for name, value in (("GIT_DIR", str(other / ".git")), ("BASH_ENV", str(startup)),
                            ("BASH_FUNC_git%%", "() { return 1; }"),
                            ("BASH_FUNC_source%%", "() { return 1; }")):
            with self.subTest(name=name):
                self.assertEqual(self.checks(root, **{name: value}), ([str(root), "1"], "[inf 1 unchecked] > "))
                self.assertIsNone(self.trackers[0].check_failure)

    def test_commit_check_that_cannot_run_is_reported_once(self):
        root = self.protected("infra", "always")
        (root / ".git/hooks/pre-commit").unlink()
        tracker, = self.trackers
        self.assert_unchecked(root)
        self.assertEqual(list(refresh.check_reports(self.trackers)), [])

        def reports(**worker):
            self.assertEqual(self.checks(root, **worker), ([], "[inf 1] > "))
            return list(refresh.check_reports(self.trackers))

        def working():
            self.assert_unchecked(root)
            return list(refresh.check_reports(self.trackers))

        unseen = "so the badge cannot show unchecked commits"
        self.enterContext(patch.object(refresh, "CHECK_STEADY", 3))
        for broken, reason in (
            (patch.object(refresh, "PROTECTION", self.base / "absent.sh"), "cannot find absent.sh"),
            ({"PATH": str(self.base / "absent")}, "cannot run Bash: FileNotFoundError"),
            (patch.object(refresh, "git_state", return_value=("-", 0, True)), "a Git read timed out"),
            ({"PATH": self.stand_in("bash", "exit 7")}, "unexpected status 7"),
        ):
            with self.subTest(reason=reason):
                worker, broken = (broken, ExitStack()) if isinstance(broken, dict) else ({}, broken)
                with broken:
                    self.assertEqual(reports(**worker), [f"commit check for inf: {reason}, {unseen}"])
                    # The same failure on later cycles adds nothing.
                    self.assertEqual(reports(**worker), [])
                    # Nor does a check that works on every other cycle.
                    for _ in range(4):
                        with ExitStack() as fixed:
                            fixed.enter_context(patch.object(refresh, "PROTECTION", HERE.parent / "bin/journal-protection.sh"))
                            fixed.enter_context(patch.object(refresh, "git_state", return_value=("-", 0, False)))
                            self.assertEqual(working(), [])
                            self.assertEqual(working(), [])
                        self.assertEqual(reports(**worker), [])
                # It is said to run again once it has for three cycles in a row.
                self.assertEqual([working(), working(), working(), working()],
                                 [[], [], ["commit check for inf: running again"], []])
        self.assertIsNone(tracker.check_failure)
        # Two reasons taking turns are reported once each.
        with patch.object(refresh, "PROTECTION", self.base / "absent.sh"):
            first = reports()
        self.assertEqual(len(first), 1)
        seen = []
        for _ in range(3):
            seen += reports(PATH=str(self.base / "absent"))
            with patch.object(refresh, "PROTECTION", self.base / "absent.sh"):
                seen += reports()
        self.assertEqual(seen, [f"commit check for inf: cannot run Bash: FileNotFoundError, {unseen}"])

        # A one-time refresh has no log and says so in the terminal.
        (root / "quire.toml").write_text('[inf]\nvisibility="always"\n')
        with self.own_git_settings():
            result = subprocess.run(
                [sys.executable, "-B", HERE / "refresh.py", root], capture_output=True, text=True, timeout=30,
                env={**os.environ, "PATH": self.stand_in("bash", "exit 7")})
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertEqual(result.stderr, f"refresh.py: commit check for inf: unexpected status 7, {unseen}\n")

    def test_watcher_logs_a_commit_check_that_cannot_run_once(self):
        root = self.protected("infra", "always")
        (root / ".git/hooks/pre-commit").unlink()
        path = os.environ["PATH"]

        def no_bash():
            self.assertEqual(self.counts.read_text().rstrip("\n").split("\t")[9:], [str(root), "1"])
            os.environ["PATH"] = str(self.base / "absent")

        def failed():
            self.assertEqual(self.counts.read_text().rstrip("\n").split("\t")[9:], [])

        try:
            with self.own_git_settings():
                self.watch_cycles(self.base, no_bash, failed, failed)
        finally:
            os.environ["PATH"] = path
        lines = [line.split(" ", 3)[3] for line in (self.cache / "log").read_text().splitlines()]
        self.assertEqual(lines, ["commit check for inf: cannot run Bash: FileNotFoundError, "
                                 "so the badge cannot show unchecked commits"])

    def stand_in(self, name, body):
        """Put a script in place of a command and return the PATH that finds it first."""
        directory = self.base / f"stand-in {name}"
        directory.mkdir(exist_ok=True)
        (directory / name).write_text(f"#!/bin/sh\n{body}\n")
        (directory / name).chmod(0o755)
        return f"{directory}{os.pathsep}{os.environ['PATH']}"

    def hanging_git(self, when='*'):
        """Stand in a Git that never answers commands matching a pattern.

        Return the PATH that finds it and the file that lists its process IDs.
        """
        pids = self.base / "pids"
        real = shutil.which("git")
        path = self.stand_in("git", f'case "$*" in {when}) echo $$ >> "{pids}"; exec sleep 30 ;; esac\n'
                                    f'exec "{real}" "$@"')
        return path, pids

    def assert_gone(self, pids, count):
        hung = [int(pid) for pid in pids.read_text().split()]
        self.assertEqual(len(hung), count)
        deadline = time.monotonic() + 10
        while hung and time.monotonic() < deadline:
            try:
                os.kill(hung[0], 0)
            except ProcessLookupError:
                hung.pop(0)
            else:
                time.sleep(0.05)
        self.assertFalse(hung, "a Git process was left running")

    def test_commit_check_that_runs_out_of_time_leaves_no_process(self):
        root = self.protected("infra", "always")
        (root / ".git/hooks/pre-commit").unlink()
        # Only the check's own question hangs, started by Bash the way the
        # check starts it. The Git marks are read as usual.
        path, pids = self.hanging_git("*--git-path*")
        started = time.monotonic()
        with patch.object(refresh, "GIT_SECONDS", 1):
            fields, prompt = self.checks(root, PATH=path)
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual((fields, prompt), ([], "[inf 1] > "))
        self.assertNotEqual(self.counts.read_text().split("\t")[7], "-")
        self.assertEqual(self.trackers[0].check_failure, "timed out")
        self.assert_gone(pids, 1)

    def test_hung_git_costs_a_journal_one_time_limit(self):
        root = self.protected("infra", "always")
        (root / ".git/hooks/pre-commit").unlink()
        # Every Git command hangs, as with a FIFO included from .git/config.
        # The first read times out and the check is not started after it.
        path, pids = self.hanging_git()
        started = time.monotonic()
        with patch.object(refresh, "GIT_SECONDS", 3), patch.object(refresh, "checks_off", side_effect=AssertionError):
            self.assertEqual(self.checks(root, PATH=path), ([], "[inf 1] > "))
        # Two limits would be six seconds.
        self.assertLess(time.monotonic() - started, 5.5)
        self.assertEqual(self.trackers[0].check_failure, "a Git read timed out")
        self.assert_gone(pids, 1)

    def test_slow_git_reads_leave_the_commit_check_its_own_time(self):
        root = self.protected("infra", "always")
        (root / ".git/hooks/pre-commit").unlink()
        real = refresh.git_state

        def slow(path):
            time.sleep(3.2)
            return real(path)

        # Reads that take longer than one limit between them, and a check
        # that then needs some of a limit itself.
        delayed = self.stand_in("bash", f'sleep 0.5\nexec "{shutil.which("bash")}" "$@"')
        with patch.object(refresh, "GIT_SECONDS", 3), patch.object(refresh, "git_state", side_effect=slow):
            self.assertEqual(self.checks(root, PATH=delayed), ([str(root), "1"], "[inf 1 unchecked] > "))
        self.assertIsNone(self.trackers[0].check_failure)

    def test_terminated_worker_ends_its_commit_check(self):
        root = self.protected("infra", "always")
        (root / "quire.toml").write_text('[inf]\nvisibility="always"\n')
        path, pids = self.hanging_git("*--git-path*")
        for number, signum in enumerate((signal.SIGTERM, signal.SIGHUP), 1):
            with self.subTest(signum=signum), self.own_git_settings():
                worker = subprocess.Popen([sys.executable, "-B", HERE / "refresh.py", root],
                                          env={**os.environ, "PATH": path}, stderr=subprocess.PIPE)
                self.addCleanup(worker.stderr.close)
                self.addCleanup(worker.kill)
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline and not (pids.exists() and len(pids.read_text().split()) == number):
                    time.sleep(0.05)
                worker.send_signal(signum)
                # The worker still dies of the signal, as it did without a handler.
                self.assertEqual(worker.wait(20), -signum)
                self.assertEqual(worker.stderr.read(), b"")
                self.assert_gone(pids, number)

    def test_commit_check_gives_signals_back_to_their_handlers(self):
        root = self.protected("infra", "always")
        (root / ".git/hooks/pre-commit").unlink()
        received = []

        def mine(signum, _frame):
            received.append(signum)

        for signum, handler in ((signal.SIGTERM, mine), (signal.SIGHUP, signal.SIG_IGN)):
            self.addCleanup(signal.signal, signum, signal.signal(signum, handler))
        real_popen, real_signal = subprocess.Popen, signal.signal
        during = []

        def started(*args, **options):
            during.append((signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP)))
            return real_popen(*args, **options)

        # While the check runs its handler is in place for a signal that
        # was handled, and an ignored signal stays ignored. Afterwards
        # both are as they were.
        with self.own_git_settings(), patch.object(refresh.subprocess, "Popen", side_effect=started):
            self.assertEqual(refresh.checks_off(root, "inf"), (True, None))
        self.assertEqual(len(during), 1)
        self.assertNotIn(during[0][0], (mine, signal.SIG_DFL, signal.SIG_IGN))
        self.assertIs(during[0][1], signal.SIG_IGN)
        self.assertEqual((signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP)), (mine, signal.SIG_IGN))
        self.assertEqual(received, [])

        # A signal that arrives the moment the handler is set goes on to
        # the earlier handler, once, and leaves that handler in place.
        def deliver(signum, handler):
            earlier = real_signal(signum, handler)
            if signum == signal.SIGTERM and handler is not mine and not received:
                received.append("sent")
                os.kill(os.getpid(), signum)
            return earlier

        with self.own_git_settings(), patch.object(refresh.signal, "signal", side_effect=deliver):
            answer = refresh.checks_off(root, "inf")
        self.assertEqual(received, ["sent", signal.SIGTERM])
        self.assertIs(signal.getsignal(signal.SIGTERM), mine)
        # The check was not yet running, so nothing was killed.
        self.assertEqual(answer, (True, None))

        # A thread other than the main one cannot set handlers and runs
        # the check without them.
        answers = []
        with self.own_git_settings():
            thread = threading.Thread(target=lambda: answers.append(refresh.checks_off(root, "inf")))
            thread.start()
            thread.join(30)
        self.assertEqual(answers, [(True, None)])

    def test_unchecked_field_follows_the_resolved_path_and_must_fit(self):
        root = self.protected("infra", "local")
        (root / ".git/hooks/commit-msg").unlink()
        link = self.base / "link"
        link.symlink_to(root)
        self.trackers = self.configure('[inf]\npath="link"\nvisibility="local"')
        with self.own_git_settings():
            refresh.refresh(self.trackers, self.cache)
            line = self.counts.read_text()
            self.assertEqual(line.rstrip("\n").split("\t")[9:], [str(root), "1"])
            for directory, shown in (("link", "[inf 1 unchecked] > "), ("infra/projects", "[inf 1 unchecked] > "),
                                     ("garden", "> ")):
                self.assertEqual(self.render(directory), shown)
            # The reader stops at a line of READER_LINE characters, so a mark
            # that would take the line there is left out. The resolved path
            # goes first when both are too much.
            for limit, kept in ((len(line), [str(root), "1"]), (len(line) - 1, [str(root)]),
                                (len(line) - 2, [str(root)]), (len(line) - 3, [])):
                with self.subTest(limit=limit), patch.object(refresh, "READER_LINE", limit):
                    refresh.refresh(self.trackers, self.cache)
                    self.assertEqual(self.counts.read_text().rstrip("\n").split("\t")[9:], kept)

    def test_protected_journal_with_a_newline_in_its_path_is_not_marked_unchecked(self):
        # The configuration refuses a path with a newline, so the badge
        # reaches such a journal through a symlink only.
        root = self.protected("infra", "always").with_name("in\nfra")
        (self.base / "infra").rename(root)
        self.journal_command(root, HERE.parent / "bin/quire", root, "protect")
        link = self.base / "link"
        link.symlink_to(root)
        self.trackers = self.configure('[inf]\npath="link"\nvisibility="always"')
        self.assertEqual(self.checks(link), ([], "[inf 1] > "))
        self.assertEqual(self.render("link"), "[inf 1] > ")
        (root / ".git/hooks/pre-commit").unlink()
        self.assertEqual(self.checks(link)[0][-1], "1")
        self.assertEqual(self.render("link"), "[inf 1 unchecked] > ")

    def test_unchecked_cache_field(self):
        self.config.write_text('[inf]\nvisibility="always"\n')
        now = int(time.time())
        nine = f"/\tattention\tinf\t1\t0\t-\t9999999999\t{now}\t0"
        for fields, shown in (
            # Rows from before the field, with and without a resolved path.
            ("", "> "),
            ("\t/", "> "),
            ("\t/\t1", "[inf 1 unchecked] > "),
            # Malformed periodic counts and later fields are ignored.
            ("\t/\t1\tlater\t$(touch injected)", "[inf 1 unchecked] > "),
            # Only `1` is a mark. Anything else keeps the row and shows none.
            ("\t/\t0", "> "),
            ("\t/\t11", "> "),
            ("\t/\tunchecked", "> "),
            ("\t/\t$(touch injected)", "> "),
            ("\t/\ta[$(touch injected)]", "> "),
            # Without a tenth field the value is read as one, and is no path.
            ("\t1", "> "),
        ):
            with self.subTest(fields=fields):
                self.counts.write_text(nine + fields + "\n")
                self.assertEqual(self.render(), shown)
                always = nine.replace("attention", "always")
                self.counts.write_text(always + fields + "\n")
                marked = shown != "> "
                self.assertEqual(self.render(), "> " if fields == "\t1" else shown if marked else "[inf 1] > ")
        self.assertFalse(list(self.base.rglob("injected")))
        # The mark sits between the Git marks and the inbox, before a stale `~`.
        self.counts.write_text(f"/\talways\tinf\t1\t2\tt3\t1\t{now - 86400}\t1\t/\t1\n")
        self.assertEqual(self.render(), "[inf 1 t3 1d! unchecked inbox:2 ~] > ")
        # Rows without Git fields cannot carry it.
        self.counts.write_text("/\talways\tinf\t1\t0\t-\t9999999999\t/\t1\n")
        self.assertEqual(self.render(), "[inf 1] > ")

    def split_prompt(self, rows, *, columns=None, prefix="0", colours="", badge_colours=""):
        self.config.write_text('[work]\nvisibility="always"\n')
        self.counts.write_text(rows)
        script = r"""
            set -eu
            unset PROMPT_COMMAND
            source "$1"
            PS1='${QUIRE_PROMPT}${QUIRE_CHECKS_PROMPT}'
            QUIRE_PROMPT_CHECKS=separate
            QUIRE_CHECKS_COLOR=$4
            QUIRE_PROMPT_COLOR=$5
            quire_prompt_enable "$2"
            shopt -s nocasematch
            PATH=/nonexistent
            quire_prompt_update
            if [[ $3 ]]; then
                COLUMNS=$3
                quire_checks_right "$6"
                quire_checks_right "$6"
            fi
            printf '%s|%s' "$QUIRE_PROMPT" "$QUIRE_CHECKS_PROMPT"
        """
        status, rendered, errors = self.bash(script, self.base, columns or "", colours, badge_colours, prefix)
        self.assertEqual((status, errors), (0, ""))
        return rendered

    def test_separate_check_colours_and_states(self):
        row = "/\talways\twork\t3\t0\t-\t9999999999\t-\t0\t/\t0"
        checks = ("\tnotes:3 calls:2 due:0~ mail:4~ test:2~ src:? rev:?\t"
                  "v1 n:i:3 c:c:2 d:i:0~ m:c:4~ t:i:2! s:c:? r:w:!\n")
        self.assertEqual(self.split_prompt(row + checks), "[work 3] |n:3 c:2 d:0~ m:4~ t:2! s:? r:!")
        self.assertEqual(self.render(), "[work 3 notes:3 calls:2 due:0~ mail:4~ test:2~ src:? rev:?] > ")

        def colour(code, text):
            return f"\001\033[{code}m\002{text}\001\033[0m\002"

        for palette, (info, warn, critical) in (("1", ("36", "33", "1;31")),
                                                ("32:1;35:91", ("32", "1;35", "91"))):
            expected = " ".join(colour(code, text) for code, text in (
                (info, "n:3"), (critical, "c:2"), (warn, "d:0~"), (critical, "m:4~"),
                (critical, "t:2!"), (warn, "s:?"), (critical, "r:!")))
            self.assertEqual(self.split_prompt(row + checks, colours=palette, badge_colours="1"),
                             colour("2", "[work 3]") + " |" + expected)
        expired = row.replace("9999999999", "1")
        self.assertEqual(self.split_prompt(expired + "\ta:2\tv1 n:i:2\n"), "[work 3 ~] |n:2~")
        self.assertEqual(self.split_prompt(row + "\n", columns="80", colours="1"), "[work 3] |")

    def test_separate_metadata_fallback(self):
        row = "/\tattention\tw\t1\t0\t-\t9999999999\t-\t0\t/\t0\tnotes:2 mail:0~"
        for field in ("", "v2 n:i:2 m:w:0~", "v1 N:i:2 m:w:0~", "v1 a:w:2", "v1 n:i:3 m:w:0~",
                      "v1 n:c:2 m:x:0!", "v1 n:w:2 m:i:0", "v1 n:w:2  m:i:0!", "v1 a:w:2 b:c:0~ ",
                      "v1 $(touch injected):i:2 m:w:0~", "v1 a:w:2 m:c:0!\033[2J"):
            with self.subTest(field=field):
                self.assertEqual(self.split_prompt(row + "\t" + field + "\n"), "|notes:2 mail:0~")
        good = row + "\tv1 n:i:2 m:w:0!\t$(touch injected)\n"
        for colour in ("1:2:3:4", "31::2", "1:2:$(touch injected)", "1:2:3m\033[2J", "1:2:" + "3" * 17):
            self.assertEqual(self.split_prompt(good, colours=colour), "|n:2 m:0!")
        self.assertFalse(list(self.base.rglob("injected")))

    def test_separate_visibility_and_registration_order(self):
        # Only checks that would be visible here can cause a name collision.
        self.config.write_text('[a]\nvisibility="always"\n')
        garden = self.base / "garden"
        (garden / "quire.toml").write_text('[b]\nvisibility="always"\n')
        cache = self.cache_of(garden)
        cache.mkdir(mode=0o700)
        row = "\t0\t0\t-\t9999999999\t-\t0\t/\t0\n"
        self.counts.write_text("/\tattention\twork" + row[:-1] + "\tmeeting:2 mail:?\tv1 meet:w:2 m:w:?\n")
        (cache / "counts").write_text(
            f"{garden}\tlocal\tgdn" + row[:-1].replace("\t/\t", f"\t{garden}\t") + "\tm:4\n" +
            "/\toff\tx" + row[:-1] + "\tmeet:1\n" +
            "/\tattention\tprj" + row.replace("\t0\t0\t-", "\t0\t2\t-"))
        script = r"""
            set -eu
            unset PROMPT_COMMAND
            source "$1"
            QUIRE_PROMPT_CHECKS=separate
            PS1='${QUIRE_PROMPT}${QUIRE_CHECKS_PROMPT}'
            quire_prompt_enable "$2"
            quire_prompt_enable "$3"
            quire_prompt_enable "$2"
            PATH=/nonexistent
            for dir in "$2" "$3" "$2"; do
                cd "$dir"
                quire_prompt_update
                printf '%s|%s\n' "$QUIRE_PROMPT" "$QUIRE_CHECKS_PROMPT"
            done
        """
        self.assertEqual(self.bash(script, self.base, garden),
                         (0, "[prj 0 inbox:2] |meet:2 m:?\n"
                             "[gdn 0] [prj 0 inbox:2] |meet:2 work.m:? gdn.m:4\n"
                             "[prj 0 inbox:2] |meet:2 m:?\n", ""))

    def test_separate_right_alignment(self):
        row = ("/\talways\ta\t2\t0\t-\t9999999999\t-\t0\t/\t0\tx:3 y:1 z:2\t"
               "v1 brew:i:3 os:w:1 svc:c:2\n")
        # Prefix takes four columns and the badge takes six, including its space.
        for columns, expected in ((80, "brew:3 os:1 svc:2"), (30, "brew:3 os:1 svc:2"),
                                  (29, "os:1 svc:2 +1"), (26, "os:1 svc:2 +1"),
                                  (25, "svc:2 +2"), (21, "svc:2 +2"), (17, "+3"), (15, "+3"), (14, "")):
            with self.subTest(columns=columns):
                right = expected.rjust(columns - 11) if expected else ""
                self.assertEqual(self.split_prompt(row, columns=str(columns), prefix="4"), "[a 2] |" + right)
        for columns, prefix in (("12", "150"), ("0", "0"), ("100000", "0"), ("40", "x[$(touch injected)]"),
                                ("-1", "4"), ("40", "-3"), ("40", "")):
            self.assertEqual(self.split_prompt(row, columns=columns, prefix=prefix), "[a 2] |")
        self.assertEqual(self.split_prompt(row, colours="1", badge_colours="1", columns="15", prefix="4"),
                         "\001\033[2m\002[a 2]\001\033[0m\002 |  \001\033[1;31m\002+3\001\033[0m\002")
        self.assertFalse(list(self.base.rglob("injected")))

    def test_periodic_check_badges(self):
        self.config.write_text('[work]\nvisibility="attention"\n')
        row = "/\tattention\twork\t3\t0\t-\t9999999999\t-\t0\t/\t0"
        for field, code in (
            ("notes:2 invites:1", "33"),
            ("one_on_one-1:0~ invites:1", "31"),
            ("notes:1 invites:? reviews:3", "31"),
            ("notes:42~", "31"),
            ("a" * 32 + ":999999999", "33"),
        ):
            with self.subTest(field=field):
                # A legacy row has no checks. Unknown future fields are skipped.
                self.counts.write_text(f"{row}\n{row}\t{field}\t$(touch injected)\n")
                self.assertEqual(self.render(), f"[work 3 {field}] > ")
                self.assertEqual(self.render(colour="1"),
                                 f"\001\033[{code}m\002[work 3 {field}]\001\033[0m\002 > ")
        self.assertFalse(list(self.base.rglob("injected")))
        self.counts.write_text("/\talways\twork\t3\t2\tt4\t1\t-\t0\t/\t1\tnotes:3\n")
        self.assertEqual(self.render(), "[work 3 t4 notes:3 unchecked inbox:2 ~] > ")

    def test_invalid_periodic_check_badges(self):
        self.config.write_text('[work]\nvisibility="always"\n')
        row = "/\talways\twork\t3\t0\t-\t9999999999\t-\t0\t/\t0"
        invalid = (
            "notes:0", "a:01", "a:1234567890", "a:1  b:2", "a:?~", "a:~", "a:-1", " a:1", "a:1 ",
            "a" * 33 + ":1", "A:1", "_:1", "1:2", "å:1", "a:٢", "a:1\033[2J", "a:1\r",
            "$(touch injected):1", "a:1 b[$(touch injected)]:1", "a:`touch injected`",
        )
        self.counts.write_text("".join(f"{row}\t{field}\n" for field in invalid))
        self.assertEqual(self.render(), "[work 3] " * len(invalid) + "> ")
        self.assertFalse(list(self.base.rglob("injected")))

    def test_badge_colours(self):
        self.config.write_text('[inf]\nvisibility="always"\n')
        now = int(time.time())
        fresh, old = now + 900, now - 5

        def coloured(code, text):
            # Readline skips what lies between \001 and \002 when it measures the line.
            return f"\001\033[{code}m\002{text}\001\033[0m\002 "

        rows = [  # cache fields after the path and mode, the plain badge, its state
            (f"inf\t3\t0\t-\t{fresh}\t{now}\t0", "[inf 3]", "quiet"),
            (f"inf\t0\t0\t-\t{fresh}", "[inf 0]", "quiet"),
            (f"inf\t3\t2\t-\t{fresh}\t{now}\t0", "[inf 3 inbox:2]", "attention"),
            (f"inf\t3\t0\tt2\t{fresh}\t{now}\t0", "[inf 3 t2]", "attention"),
            (f"inf\t3\t0\t-\t{fresh}\t{now}\t1", "[inf 3 !]", "attention"),
            (f"inf\t3\t0\t-\t{fresh}\t{now - 3 * 86400}\t0", "[inf 3 3d]", "attention"),
            (f"inf\t3\t0\tt2~\t{fresh}\t{now}\t0", "[inf 3 t2~]", "problem"),
            (f"inf\t3\t0\ta?\t{fresh}\t{now}\t0", "[inf 3 a?]", "problem"),
            (f"inf\t?\t0\t-\t{fresh}\t{now}\t0", "[inf ?]", "problem"),
            (f"inf\t3\t?\t-\t{fresh}\t{now}\t0", "[inf 3 inbox:?]", "problem"),
            (f"inf\t3\t0\t-\t{old}\t{now}\t0", "[inf 3 ~]", "problem"),
            # Counts that cannot be trusted outrank something to act on.
            (f"inf\t3\t2\t-\t{old}\t{now}\t1", "[inf 3 ! inbox:2 ~]", "problem"),
            # So do commits that are not checked, alone or with other marks.
            (f"inf\t3\t0\t-\t{fresh}\t{now}\t0\t/\t1", "[inf 3 unchecked]", "problem"),
            (f"inf\t3\t2\t-\t{fresh}\t{now}\t1\t/\t1", "[inf 3 ! unchecked inbox:2]", "problem"),
            (f"inf\t3\t0\t-\t{fresh}\t{now}\t0\t/\t0", "[inf 3]", "quiet"),
        ]
        defaults = {"quiet": "2", "attention": "33", "problem": "31"}
        chosen = {"quiet": "90", "attention": "1;33", "problem": "38;5;196"}
        for fields, badge, state in rows:
            with self.subTest(badge=badge):
                self.counts.write_text(f"/\talways\t{fields}\n")
                self.assertEqual(self.render(), f"{badge} > ")
                self.assertEqual(self.render(colour="1"), coloured(defaults[state], badge) + "> ")
                self.assertEqual(self.render(colour="90:1;33:38;5;196"), coloured(chosen[state], badge) + "> ")

        # Each badge carries its own colour and its own reset.
        self.counts.write_text("".join(f"/\talways\t{fields}\n" for fields, _, _ in rows[:3]))
        self.assertEqual(self.render(colour="1"),
                         coloured("2", "[inf 3]") + coloured("2", "[inf 0]") + coloured("33", "[inf 3 inbox:2]") + "> ")

        # Any other value leaves the badges plain. Nothing but digits and
        # semicolons may reach the escape sequence.
        self.counts.write_text(f"/\talways\t{rows[2][0]}\n")
        for value in ("", "0", "yes", "2", "1:2", "1:2:3:4", "x:1:2", ":1:2", ";1:2:3", "1:2:3 ", "1:2:3\n",
                      "1:2:3m", "1:2a:3", "1a:2:3", "1:2:3\\", "1\\;2:3:4", "1:2:3m\033[2J",
                      "1:2:$(touch injected)", "1:2:a[$(touch injected)]", "1:;2:3", "1:2:;3",
                      "9" * 17 + ":1:2", "1:" + "9" * 17 + ":2", "1:2:" + "9" * 17):
            with self.subTest(value=value):
                self.assertEqual(self.render(colour=value), "[inf 3 inbox:2] > ")
        self.assertFalse(list(self.base.rglob("injected")))

        # A code may be 16 characters long.
        self.assertEqual(self.render(colour=":".join("9" + c * 15 for c in "123")),
                         coloured("9" + "2" * 15, "[inf 3 inbox:2]") + "> ")

        # The codes travel as arguments only. Variables in the calling shell
        # add no colour, whether the reader is called without codes or the
        # hook runs with colour off, even with arguments of its own, and readonly ones do not stop the hook
        # or change what it draws with colour on.
        self.counts.write_text("".join(f"/\talways\t{fields}\n" for fields in (rows[0][0], rows[2][0], rows[10][0])))
        plain = "[inf 3] [inf 3 inbox:2] [inf 3 ~] "
        names = "_quire_sgr_quiet _quire_sgr_attention _quire_sgr_problem quiet attention problem codes sgr"
        script = """
            source "$1/prompt.sh"
            _QUIRE_PROMPT_DIRS=("$2")
            _QUIRE_PROMPT_CACHE=("$5")
            PS1='${QUIRE_PROMPT}'
            for name in $4; do
                case $3 in
                    plain) printf -v "$name" '%s' $'9m\\e]0;x\\a' ;;
                    readonly) readonly "$name"=$'9m\\e]0;x\\a' ;;
                    integer) declare -i "$name"=9 ;;
                esac
            done
            QUIRE_PROMPT=
            _quire_prompt_read "$5/counts" ""
            printf '%s|' "$QUIRE_PROMPT"
            quire_prompt_update 31 32 33
            printf '%s|' "$QUIRE_PROMPT"
            QUIRE_PROMPT_COLOR=1
            quire_prompt_update
            printf '%s' "$QUIRE_PROMPT"
        """
        expected = (coloured("2", "[inf 3]") + coloured("33", "[inf 3 inbox:2]") + coloured("31", "[inf 3 ~]"))
        for kind in ("plain", "readonly", "integer"):
            with self.subTest(kind=kind):
                result = subprocess.run(["bash", "--norc", "-c", script, "test", HERE, self.base, kind, names,
                                         self.cache], capture_output=True, text=True, check=True)
                self.assertEqual((result.stdout, result.stderr), (f"{plain}|{plain}|{expected}", ""))

    def test_invalid_cache_data(self):
        self.config.write_text('[inf]\nvisibility="always"\n')
        self.counts.write_text("/\talways\t$(false)\t1\t0\t-\t9999999999\n")
        self.assertEqual(self.render(), "> ")

    def test_resolved_path_field(self):
        self.configure('[inf]\nvisibility="always"')
        now = int(time.time())
        nine = f"/absent\tlocal\tinf\t1\t0\t-\t9999999999\t{now - 86400}\t1"
        home = f"{self.base}/infra"
        for fields, shown in (
            (f"\t{home}", "[inf 1 1d!] > "),
            # Fields after the tenth are ignored, so a later one costs nothing.
            (f"\t{home}\tlater\t$(touch injected)", "[inf 1 1d!] > "),
            # Without the field only the first path can match.
            ("", "> "),
            (f"\t{home}-other", "> "),
            (f"\t{self.base}/inf", "> "),
            # Patterns in a path are compared as text.
            ("\t/*", "> "),
            (f"\t{self.base}/[a-z]*", "> "),
            # A tenth field that is not an absolute path skips the row.
            ("\t1", "> "),
            ("\tinfra", "> "),
            ("\t$(touch injected)", "> "),
            ("\ta[$(touch injected)]", "> "),
        ):
            with self.subTest(fields=fields):
                self.counts.write_text(nine + fields + "\n")
                self.assertEqual(self.render("infra"), shown)
        for path in ("/$(touch injected)", "/a[$(touch injected)]", "/`touch injected`", "/-n", "/ -ef /"):
            with self.subTest(path=path):
                self.counts.write_text(f"{nine}\t{path}\n" + nine.replace("/absent", path) + "\n")
                self.assertEqual(self.render("infra"), "> ")
        self.assertFalse(list(self.base.rglob("injected")))
        # In another mode the field is checked and otherwise unused.
        always = nine.replace("local", "always")
        self.counts.write_text(f"{always}\t{home}\n{always}\tinfra\n")
        self.assertEqual(self.render(), "[inf 1 1d!] > ")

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
        # From nine fields up the limit is the same line length. The rows
        # above have seven, and stop two characters sooner.
        for extra in ("\t-\t0", "\t-\t0\t/x", "\t-\t0\t/x\ty", "\t-\t0\t/x\ty\tz\tz"):
            def wide(length):
                return row("b", "/" * (length - len(row("b", "")) - len(extra) + 1)).rstrip("\n") + extra + "\n"
            with self.subTest(extra=extra):
                self.assertEqual(len(wide(8191)), 8192)
                self.counts.write_text(row("a") + wide(8191) + row("c"))
                self.assertEqual(labels(), ["a", "b", "c"])
                self.counts.write_text(row("a") + wide(8192) + row("c"))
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
