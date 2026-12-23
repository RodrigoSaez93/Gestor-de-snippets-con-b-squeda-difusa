import io
import os
import shlex
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from snip.editor import (
    EditorError,
    ParsedSnippet,
    SnippetParseError,
    TEMPLATE,
    collect_snippet,
    parse_snippet_text,
    render_existing_snippet,
    resolve_editor,
    run_editor,
    validate_parsed,
)


VALID_TEXT = textwrap.dedent(
    """\
    # comentario libre antes de la primera cabecera
    # --- comando ---

      git add .
    # esto forma parte del comando
    [ -f archivo ] && echo "existe"

    # --- Descripción ---
    Prepara y comprueba
      el commit

    # --- tags ---
    git, #Commits
    git; consola
    """
)


class ParseTests(unittest.TestCase):
    def test_untouched_template_is_empty(self):
        parsed = parse_snippet_text(TEMPLATE)
        self.assertEqual(parsed, ParsedSnippet("", "", []))
        self.assertFalse(validate_parsed(parsed))

    def test_parse_full_document(self):
        parsed = parse_snippet_text(VALID_TEXT)
        self.assertEqual(
            parsed.command,
            '  git add .\n# esto forma parte del comando\n[ -f archivo ] && echo "existe"',
        )
        self.assertEqual(parsed.description, "Prepara y comprueba el commit")
        self.assertEqual(parsed.tags, ["git", "Commits", "consola"])
        self.assertTrue(validate_parsed(parsed))

    def test_minimal_command_only(self):
        parsed = parse_snippet_text("# --- comando ---\ngit status\n")
        self.assertEqual(parsed, ParsedSnippet("git status", "", []))
        self.assertTrue(validate_parsed(parsed))

    def test_shell_test_brackets_in_command_are_not_headers(self):
        text = "# --- comando ---\n[ -f fichero ]\n# --- fin ---\necho ok\n"
        parsed = parse_snippet_text(text)
        self.assertEqual(parsed.command, "[ -f fichero ]\n# --- fin ---\necho ok")

    def test_text_before_first_header_is_an_error(self):
        with self.assertRaises(SnippetParseError):
            parse_snippet_text("git status\n# --- comando ---\n")

    def test_duplicate_section_is_an_error(self):
        with self.assertRaises(SnippetParseError):
            parse_snippet_text(
                "# --- comando ---\necho uno\n# --- comando ---\necho dos\n"
            )

    def test_description_without_command_is_an_error(self):
        parsed = parse_snippet_text(
            "# --- comando ---\n\n# --- descripción ---\nSolo descripción\n"
        )
        with self.assertRaises(SnippetParseError):
            validate_parsed(parsed)

    def test_unknown_header_inside_section_is_content(self):
        parsed = parse_snippet_text(
            "# --- comando ---\n# --- otra cosa ---\necho hola\n"
        )
        self.assertEqual(parsed.command, "# --- otra cosa ---\necho hola")

    def test_render_existing_snippet_roundtrip(self):
        original = ParsedSnippet(
            command="[ -f fichero ] && echo {{mensaje:hola}}\n# --- no es cabecera ---",
            description="Una descripción",
            tags=["uno", "dos"],
        )
        text = render_existing_snippet(original, "abc123")
        self.assertIn("editar snippet abc123", text)
        self.assertEqual(parse_snippet_text(text), original)

    def test_existing_snippet_with_empty_description_and_tags(self):
        original = ParsedSnippet(command="pwd")
        self.assertEqual(
            parse_snippet_text(render_existing_snippet(original, "x")), original
        )


def _editor_script(directory: Path, body: str) -> str:
    """Crea un editor falso (script Python) y devuelve el spec para usarlo."""
    script = directory / "fake_editor.py"
    script.write_text(
        "import os, sys\n" + textwrap.dedent(body),
        encoding="utf-8",
    )
    return f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"


class FakeTTY:
    def __init__(self, answers):
        self.answers = list(answers)
        self.written = []

    def write(self, text):
        self.written.append(text)

    def read_line(self, prompt=""):
        self.written.append(prompt)
        if not self.answers:
            return None
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


class RunEditorTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.dir = Path(self._temp.name)

    def test_run_editor_reads_modified_file(self):
        spec = _editor_script(
            self.dir,
            """
            path = sys.argv[1]
            with open(path, "a", encoding="utf-8") as handle:
                handle.write("\\n# --- comando ---\\necho desde-editor\\n")
            """,
        )
        result = run_editor("# --- comando ---\necho inicial\n", spec)
        self.assertIn("echo desde-editor", result)
        self.assertIn("echo inicial", result)

    def test_editor_failure_raises(self):
        spec = _editor_script(self.dir, "sys.exit(7)\n")
        with self.assertRaises(EditorError):
            run_editor(TEMPLATE, spec)

    def test_missing_editor_raises(self):
        with self.assertRaises(EditorError):
            run_editor(TEMPLATE, "editor-que-no-existe-xyz --flag")

    def test_resolve_editor_respects_environment_order(self):
        with patch.dict(
            os.environ,
            {
                "SNIP_EDITOR": f"{shlex.quote(sys.executable)} -c pass",
                "VISUAL": "visual-inexistente",
                "EDITOR": "editor-inexistente",
            },
            clear=False,
        ):
            self.assertEqual(resolve_editor()[0], sys.executable)

        with patch.dict(
            os.environ,
            {"SNIP_EDITOR": "", "VISUAL": f"{shlex.quote(sys.executable)} -c pass", "EDITOR": ""},
            clear=False,
        ):
            self.assertEqual(resolve_editor()[0], sys.executable)

    def test_collect_returns_valid_snippet(self):
        spec = _editor_script(
            self.dir,
            """
            with open(sys.argv[1], "w", encoding="utf-8") as handle:
                handle.write("# --- comando ---\\ngit status\\n# --- etiquetas ---\\ngit\\n")
            """,
        )
        with patch.dict(os.environ, {"SNIP_EDITOR": spec}):
            parsed = collect_snippet()
        self.assertEqual(parsed, ParsedSnippet("git status", "", ["git"]))

    def test_collect_reopens_editor_after_invalid_content(self):
        counter = self.dir / "count.txt"
        spec = _editor_script(
            self.dir,
            f"""
            counter = {str(counter)!r}
            count = int(open(counter).read()) if os.path.exists(counter) else 0
            count += 1
            open(counter, "w").write(str(count))
            with open(sys.argv[1], "w", encoding="utf-8") as handle:
                if count == 1:
                    handle.write("# --- descripción ---\\nfalta el comando\\n")
                else:
                    handle.write("# --- comando ---\\necho a la segunda\\n")
            """,
        )
        tty = FakeTTY(["s"])
        err = io.StringIO()
        with patch.dict(os.environ, {"SNIP_EDITOR": spec}):
            parsed = collect_snippet(tty=tty, err=err)
        self.assertEqual(parsed.command, "echo a la segunda")
        self.assertEqual(int(counter.read_text()), 2)
        self.assertIn("está vacía", err.getvalue())
        self.assertIn("¿Volver a abrir el editor?", "".join(tty.written))

    def test_collect_declining_reopen_returns_none(self):
        spec = _editor_script(
            self.dir,
            """
            with open(sys.argv[1], "w", encoding="utf-8") as handle:
                handle.write("# --- descripción ---\\nsin comando\\n")
            """,
        )
        tty = FakeTTY(["n"])
        err = io.StringIO()
        with patch.dict(os.environ, {"SNIP_EDITOR": spec}):
            parsed = collect_snippet(tty=tty, err=err)
        self.assertIsNone(parsed)

    def test_collect_without_tty_propagates_parse_error(self):
        spec = _editor_script(
            self.dir,
            """
            with open(sys.argv[1], "w", encoding="utf-8") as handle:
                handle.write("# --- descripción ---\\nsin comando\\n")
            """,
        )
        with patch.dict(os.environ, {"SNIP_EDITOR": spec}):
            with self.assertRaises(SnippetParseError):
                collect_snippet(err=io.StringIO())


if __name__ == "__main__":
    unittest.main()
