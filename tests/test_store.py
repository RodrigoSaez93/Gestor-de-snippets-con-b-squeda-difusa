import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from snip.store import (
    AmbiguousSnippet,
    SnippetNotFound,
    Store,
    StoreError,
    default_store_path,
    normalize_command,
    normalize_tags,
)


class NormalizationTests(unittest.TestCase):
    def test_normalize_command_keeps_content_but_trims_blank_edges(self):
        raw = "\r\n\r\n  git add .\r\n\r\ngit commit -m 'hola'\r\n\r\n"
        self.assertEqual(
            normalize_command(raw),
            "  git add .\n\ngit commit -m 'hola'",
        )

    def test_normalize_tags(self):
        self.assertEqual(
            normalize_tags(" #Git, logs ; git ,, Docker  logs, #git "),
            ["Git", "logs", "Docker logs"],
        )
        self.assertEqual(normalize_tags(["uno, dos", "#dos", "tres"]), ["uno", "dos", "tres"])
        self.assertEqual(normalize_tags(""), [])


class StoreTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.path = Path(self._temp.name) / "datos" / "snippets.json"
        self.store = Store(self.path)

    def test_missing_file_is_empty_store(self):
        self.assertEqual(self.store.all(), [])
        self.assertFalse(self.path.exists())

    def test_add_and_reload(self):
        snippet = self.store.add(
            "\n\n  git status --short\n\n",
            "  Ver el estado   del repositorio ",
            "#git, estado, GIT",
        )
        self.assertRegex(snippet.id, r"^[0-9a-f]{6}$")
        self.assertEqual(snippet.command, "  git status --short")
        self.assertEqual(snippet.description, "Ver el estado del repositorio")
        self.assertEqual(snippet.tags, ["git", "estado"])

        self.assertTrue(self.path.exists())
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], 1)
        self.assertEqual(len(payload["snippets"]), 1)
        self.assertEqual(Store(self.path).all(), [snippet])

        # No quedan ficheros temporales de la escritura atómica.
        leftovers = list(self.path.parent.glob(".snippets-*"))
        self.assertEqual(leftovers, [])

    def test_add_rejects_empty_command(self):
        with self.assertRaises(StoreError):
            self.store.add("  \n\t ")
        self.assertFalse(self.path.exists())

    def test_get_update_remove_by_unique_prefix(self):
        first = self.store.add("echo uno", "primero", "uno")
        second = self.store.add("echo dos", "segundo", "dos")
        self.assertEqual(Store(self.path).get(second.id[:4]), second)

        updated = self.store.update(first.id[:4], "echo UNO\n", "actualizado", "nuevo, uno")
        self.assertEqual(updated.id, first.id)
        self.assertEqual(updated.created_at, first.created_at)
        self.assertEqual(updated.command, "echo UNO")
        self.assertEqual(updated.description, "actualizado")
        self.assertEqual(updated.tags, ["nuevo", "uno"])
        self.assertEqual(Store(self.path).all(), [updated, second])

        removed = self.store.remove(first.id)
        self.assertEqual(removed, updated)
        self.assertEqual(Store(self.path).all(), [second])

    def test_ambiguous_prefix(self):
        with patch("snip.store.secrets.token_hex", side_effect=["a1b2c3", "a1b2d4"]):
            first = self.store.add("echo uno")
            second = self.store.add("echo dos")

        with self.assertRaises(AmbiguousSnippet) as context:
            self.store.get("a1b2")
        self.assertEqual(context.exception.matches, [first, second])
        self.assertEqual(self.store.get("a1b2c").id, first.id)
        self.assertEqual(self.store.get("a1b2d").id, second.id)

    def test_not_found(self):
        self.store.add("echo uno")
        with self.assertRaises(SnippetNotFound):
            self.store.get("zzzz")
        with self.assertRaises(SnippetNotFound):
            self.store.remove("")

    def test_corrupt_or_invalid_json_does_not_get_overwritten(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{ esto no es json", encoding="utf-8")
        with self.assertRaises(StoreError):
            self.store.all()
        with self.assertRaises(StoreError):
            self.store.add("echo uno")
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{ esto no es json")

        self.path.write_text(
            json.dumps({"version": 1, "snippets": [{"id": "abc", "description": "x"}]}),
            encoding="utf-8",
        )
        with self.assertRaises(StoreError):
            self.store.all()

    def test_default_store_path_respects_environment(self):
        with patch.dict(
            os.environ,
            {"SNIP_FILE": "/tmp/ejemplo-snip.json"},
            clear=False,
        ):
            self.assertEqual(default_store_path(), Path("/tmp/ejemplo-snip.json"))

        env = {"SNIP_DATA_DIR": "/tmp/datos-snip"}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(
                default_store_path(), Path("/tmp/datos-snip/snippets.json")
            )

        with patch.dict(os.environ, {"XDG_DATA_HOME": "/tmp/xdg"}, clear=True):
            self.assertEqual(
                default_store_path(), Path("/tmp/xdg/snip/snippets.json")
            )


if __name__ == "__main__":
    unittest.main()
