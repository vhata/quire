"""Offline tests. Each test gets a private set of quires and a fresh cache."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


class PromptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="prompt test ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        for name in ("infra", "garden", "context"):
            root = self.base / name
            (root / "projects/test").mkdir(parents=True)
            (root / "projects/test/TODO.md").write_text("- [ ] do\n- [x] done\n- waiting\n")
            (root / "inbox.md").write_text("# Inbox\n")

    def test_journal_configs_and_local_counts(self):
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
        fields = (self.base / "infra/.cache/quire/counts").read_text().strip().split("\t")
        self.assertEqual(fields[:-1], [str(self.base / "infra"), "always", "inf", "1", "0", "-"])


if __name__ == "__main__":
    unittest.main()
