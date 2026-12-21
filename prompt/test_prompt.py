"""Offline tests. Each test gets a private set of quires and a fresh cache."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import refresh

HERE = Path(__file__).resolve().parent


class PromptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="prompt test ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.cache = self.base / ".cache/quire"
        self.cache.mkdir(parents=True)
        self.config = self.base / "quire.toml"
        self.counts = self.cache / "counts"
        for name in ("infra", "garden", "context"):
            root = self.base / name
            (root / "projects/test").mkdir(parents=True)
            (root / "projects/test/TODO.md").write_text("- [ ] do\n- [x] done\n- waiting\n")
            (root / "inbox.md").write_text("# Inbox\n")

    def configure(self, text):
        self.config.write_text(text)
        return list(refresh.load(self.config))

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

    def render(self, directory="."):
        # A prompt must render without access to external commands or journals.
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

    def test_local_uses_logical_shell_path(self):
        (self.base / "shortcut").symlink_to(self.base / "infra")
        journals = self.configure('[inf]\npath="shortcut"\nvisibility="local"')
        refresh.refresh(journals, self.cache)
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
                patch.object(refresh.time, "sleep", side_effect=signal_stop) as sleep:
            refresh.main()
        sleep.assert_called_once()
        self.assertFalse(self.counts.exists())

    def test_attention_and_stale_cache(self):
        journals = self.configure('[inf]\npath="infra"\nvisibility="attention"')
        refresh.refresh(journals, self.cache)
        self.assertEqual(self.render(), "> ")
        (self.base / "infra/inbox.md").write_text("# Inbox\n- one\n")
        refresh.refresh(journals, self.cache)
        self.assertEqual(self.render(), "[inf 1 inbox:1] > ")
        with patch.object(refresh.time, "time", return_value=1):
            refresh.refresh(journals, self.cache)
        self.assertEqual(self.render(), "[inf 1 inbox:1 ~] > ")

    def test_invalid_cache_data(self):
        self.config.write_text('[inf]\nvisibility="always"\n')
        self.counts.write_text("/\talways\t$(false)\t1\t0\t-\t9999999999\n")
        self.assertEqual(self.render(), "> ")


if __name__ == "__main__":
    unittest.main()
