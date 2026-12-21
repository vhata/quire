"""Exercise the shared toolkit against journals containing only notes."""

from pathlib import Path
import os
import subprocess
import tempfile
import unittest

TOOLKIT = Path(__file__).resolve().parent


class QuireTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="quire tests ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_AUTHOR_NAME="Test", GIT_COMMITTER_NAME="Test",
                        GIT_AUTHOR_EMAIL="test@example.org", GIT_COMMITTER_EMAIL="test@example.org")
        for key in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE"):
            self.env.pop(key, None)
        self.first = self.create("garden")
        self.second = self.create("my trips")

    def command(self, root, *args):
        return subprocess.run(args, cwd=root, env=self.env, text=True, capture_output=True,
                              check=True).stdout

    def create(self, name):
        root = self.base / name
        (root / "projects/one").mkdir(parents=True)
        (root / "projects/one/TODO.md").write_text(f"- [ ] Visit {name}\n")
        (root / "NOW.md").write_text(name + "\n")
        (root / "inbox.md").write_text("# Inbox\n")
        self.command(root, "git", "init", "-q")
        self.command(root, "git", "add", "inbox.md")
        self.command(root, "git", "commit", "-qm", "Seed inbox")
        return root

    def shell(self, script):
        return self.command(self.base, "bash", "--norc", "-c", """
            set -eu
            source "$1/shell.sh"
        """ + script, "test", TOOLKIT)

    def test_commands(self):
        output = self.shell("""
            PS1='> '
            PROMPT_COMMAND=existing_hook
            quire_add garden
            quire_add "my trips" --as travel
            [[ $PS1 == '> ' && $PROMPT_COMMAND == existing_hook ]]
            cd /
            travel now
            garden now
            garden todo one
            travel pick 1
        """)
        self.assertTrue(output.startswith("my trips\ngarden\n"))
        self.assertIn("Visit garden", output)
        self.assertIn("Visit my trips", output)

    def test_existing_commands_and_unsafe_names(self):
        output = self.shell("""
            quire_add garden
            if quire_add garden --as 'bad; false'; then exit 1; fi
            if quire_add garden --as cat; then exit 1; fi
            if quire_add "my trips" --as garden; then exit 1; fi
            quire_add garden
            garden now
        """)
        self.assertEqual(output, "garden\n")


if __name__ == "__main__":
    unittest.main()
