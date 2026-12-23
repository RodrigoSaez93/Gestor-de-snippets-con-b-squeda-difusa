import contextlib
import io
import os
import shlex
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from snip.cli import EXIT_ERROR, EXIT_OK, main
from snip.store import Store


class CliNonInteractiveTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.dir = Path(self._temp.name)
        self.data_file = self.dir / "snippets.json"
        self.editor = self.dir / "fake_editor.py"
        self.editor.write_text(
            textwrap.dedent(
                """\
                import os
                import sys

                path = sys.argv[1]
                counter_path = os.environ.get("SNIP_FAKE_COUNTER")
                if counter_path:
                    count = int(open(counter_path).read()) if os.path.exists(counter_path) else 0
                    open(counter_path, "w").write(str(count + 1))

                content = os.environ.get("SNIP_FAKE_CONTENT")
                if content is None:
                    # Simula cerrar el editor sin tocar el fichero.
                    sys.exit(0)

                if content == "__UNTOCUCHED__":
                    sys.exit(0)

                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(content)
                """
            ),
            encoding="utf-8",
        )
        self.editor_spec = f"{shlex.quote(sys.executable)} {shlex.quote(str(self.editor))}"
        self.env = {
            "SNIP_FILE": str(self.data_file),
            "SNIP_EDITOR": self.editor_spec,
        }

    def run_cli(self, argv, extra_env=None):
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch.dict(os.environ, env, clear=False):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                try:
                    code = main(argv)
                except SystemExit as exc:
                    code = exc.code if isinstance(exc.code, int) else 1
        return code, stdout.getvalue(), stderr.getvalue()

    def test_add_list_edit_remove_flow(self):
        content = textwrap.dedent(
            """\
            # --- comando ---
            git log --oneline -n {{cantidad:10}}
            # --- descripción ---
            Ver los últimos commits
            # --- etiquetas ---
            git, logs
            """
        )
        code, out, err = self.run_cli(["add"], {"SNIP_FAKE_CONTENT": content})
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("Snippet guardado con id", out)
        self.assertEqual(err, "")

        snippets = Store(self.data_file).all()
        self.assertEqual(len(snippets), 1)
        snippet = snippets[0]
        self.assertEqual(snippet.command, "git log --oneline -n {{cantidad:10}}")
        self.assertEqual(snippet.description, "Ver los últimos commits")
        self.assertEqual(snippet.tags, ["git", "logs"])

        code, out, err = self.run_cli(["list"])
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(err, "")
        self.assertIn(snippet.id, out)
        self.assertIn("git log --oneline -n {{cantidad:10}}", out)
        self.assertIn("Ver los últimos commits", out)
        self.assertIn("git, logs", out)

        edited = "# --- comando ---\ngit log --oneline -n 20\n# --- etiquetas ---\ngit\n"
        code, out, err = self.run_cli(
            ["edit", snippet.id[:4]], {"SNIP_FAKE_CONTENT": edited}
        )
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("Snippet actualizado", out)
        updated = Store(self.data_file).get(snippet.id)
        self.assertEqual(updated.command, "git log --oneline -n 20")
        self.assertEqual(updated.description, "")
        self.assertEqual(updated.tags, ["git"])

        # El alias "ls" funciona.
        code, out, _ = self.run_cli(["ls"])
        self.assertEqual(code, EXIT_OK)
        self.assertIn("git log --oneline -n 20", out)

        code, out, err = self.run_cli(["remove", snippet.id[:4]])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("Snippet eliminado", out)
        self.assertEqual(Store(self.data_file).all(), [])

        code, out, err = self.run_cli(["list"])
        self.assertEqual(code, EXIT_OK)
        self.assertIn("No hay snippets guardados", out)

    def test_add_cancelled_when_editor_leaves_template_untouched(self):
        code, out, err = self.run_cli(["add"], {"SNIP_FAKE_CONTENT": "__UNTOCUCHED__"})
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(out, "")
        self.assertIn("No se guardó ningún snippet", err)
        self.assertFalse(self.data_file.exists())

    def test_add_invalid_content_without_tty_fails(self):
        content = "# --- descripción ---\nFalta el comando\n"
        with patch("snip.cli._optional_tty", return_value=None):
            code, out, err = self.run_cli(["add"], {"SNIP_FAKE_CONTENT": content})
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(out, "")
        self.assertEqual(err.count("está vacía"), 1, err)
        self.assertFalse(self.data_file.exists())

    def test_add_reopens_editor_if_tty_confirms(self):
        class Tty:
            def read_line(self, prompt=""):
                self.prompt = prompt
                return "s"

            def write(self, text):
                pass

            def close(self):
                pass

        counter = self.dir / "counter.txt"
        # Primero escribe contenido inválido; el segundo uso del editor debe
        # escribir contenido válido, así que usamos un script que cambie.
        script = self.dir / "sequence_editor.py"
        script.write_text(
            textwrap.dedent(
                """\
                import os, sys
                counter = os.environ["SNIP_FAKE_COUNTER"]
                count = int(open(counter).read()) if os.path.exists(counter) else 0
                count += 1
                open(counter, "w").write(str(count))
                content = "# --- descripción ---\\nsin comando\\n" if count == 1 else (
                    "# --- comando ---\\necho segundo intento\\n"
                )
                open(sys.argv[1], "w", encoding="utf-8").write(content)
                """
            ),
            encoding="utf-8",
        )
        editor_spec = f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"
        tty = Tty()
        with patch("snip.cli._optional_tty", return_value=tty):
            code, out, err = self.run_cli(
                ["add"],
                {"SNIP_EDITOR": editor_spec, "SNIP_FAKE_COUNTER": str(counter)},
            )
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("Snippet guardado", out)
        self.assertIn("está vacía", err)
        self.assertEqual(tty.prompt, "¿Volver a abrir el editor? [S/n] ")
        self.assertEqual(Store(self.data_file).all()[0].command, "echo segundo intento")

    def test_edit_with_picker_cancel_returns_130(self):
        Store(self.data_file).add("echo uno")
        with patch("snip.cli.pick", return_value=None):
            code, out, err = self.run_cli(["edit"])
        self.assertEqual(code, 130)
        self.assertEqual(out, "")
        self.assertIn("Edición cancelada", err)

    def test_remove_unknown_id(self):
        code, out, err = self.run_cli(["remove", "abcdef"])
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(out, "")
        self.assertIn("No existe ningún snippet", err)

    def test_pick_without_snippets(self):
        code, out, err = self.run_cli([])
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(out, "")
        self.assertIn("No hay snippets guardados", err)

    def test_help_and_version(self):
        code, out, _ = self.run_cli(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("búsqueda difusa interactiva", out)
        self.assertIn('eval "$(snip -p)"', out)
        code, out, _ = self.run_cli(["--version"])
        self.assertEqual(code, 0)
        self.assertIn("snip 0.1.0", out)

    def test_options_are_mutually_exclusive(self):
        code, _, err = self.run_cli(["-p", "-c"])
        self.assertEqual(code, 2)
        self.assertIn("not allowed with argument", err)


class DeliveryTests(unittest.TestCase):
    """Prueba la entrega final (portapapeles/impresión/placeholders) sin UI."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.dir = Path(self._temp.name)
        self.data_file = self.dir / "snippets.json"
        self.store = Store(self.data_file)
        self.snippet = self.store.add(
            "deploy {{entorno:staging}} --tag {{tag}} --reintentos {{entorno}}",
            "Despliega una versión",
            "deploy",
        )

    def run_pick(
        self, argv, *, selected="__DEFAULT__", copy_return=None, placeholder_values=None
    ):
        stdout = io.StringIO()
        stderr = io.StringIO()
        env = {"SNIP_FILE": str(self.data_file), "NO_COLOR": "1"}

        class FakeTTY:
            def __init__(self):
                self.prompts = []
                self.values = list(placeholder_values or [])
                self.written = []

            def write(self, text):
                self.written.append(text)

            def read_line(self, prompt=""):
                self.prompts.append(prompt)
                if not self.values:
                    return None
                return self.values.pop(0)

            def close(self):
                pass

        fake_tty = FakeTTY()
        if selected == "__DEFAULT__":
            selected = self.snippet
        with patch.dict(os.environ, env, clear=False):
            with patch("snip.cli.pick", return_value=selected), patch(
                "snip.cli.copy_to_clipboard", return_value=copy_return
            ), patch("snip.cli.TTY", return_value=fake_tty):
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    code = main(argv)
        return code, stdout.getvalue(), stderr.getvalue(), fake_tty

    def test_print_resolves_placeholders_one_by_one(self):
        code, out, err, tty = self.run_pick(
            ["--print"],
            placeholder_values=["produccion", "v1.2.3"],
        )
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(
            out,
            "deploy produccion --tag v1.2.3 --reintentos produccion\n",
        )
        self.assertEqual(tty.prompts, ["  Valor › ", "  Valor › "])
        headings = "".join(tty.written)
        self.assertIn("Placeholder 1/2", headings)
        self.assertIn("{{entorno}}", headings)
        self.assertIn("(por defecto: staging)", headings)
        self.assertIn("Placeholder 2/2", headings)
        self.assertIn("{{tag}}", headings)
        # Los prompts van a la terminal, no a stdout/stderr.
        self.assertEqual(err, "")

    def test_default_is_used_on_empty_answer_and_empty_required_reprompts(self):
        code, out, err, tty = self.run_pick(
            ["-p"],
            placeholder_values=["", "", "valor"],
        )
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(
            out,
            "deploy staging --tag valor --reintentos staging\n",
        )
        # 1) entorno vacío -> default staging
        # 2) tag vacío sin default -> repregunta
        # 3) tag con "valor"; entorno ya no se vuelve a pedir
        self.assertEqual(len(tty.prompts), 3)
        self.assertIn("El valor no puede estar vacío.", "".join(tty.written))

    def test_placeholder_cancel_prints_nothing(self):
        code, out, err, _ = self.run_pick(["-p"], placeholder_values=[])
        self.assertEqual(code, 130)
        self.assertEqual(out, "")
        self.assertIn("Cancelado", err)

    def test_auto_copies_when_clipboard_available(self):
        code, out, err, _ = self.run_pick(
            [],
            copy_return="xclip",
            placeholder_values=["prod", "v9"],
        )
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(out, "")
        self.assertIn("Comando copiado al portapapeles con xclip", err)
        self.assertIn("deploy prod --tag v9 --reintentos prod", err)

    def test_auto_falls_back_to_print_without_clipboard(self):
        code, out, err, _ = self.run_pick(
            [],
            copy_return=None,
            placeholder_values=["prod", "v9"],
        )
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(out, "deploy prod --tag v9 --reintentos prod\n")
        self.assertIn("imprimiendo el comando para eval", err)

    def test_explicit_copy_fails_without_clipboard(self):
        code, out, err, _ = self.run_pick(
            ["--copy"],
            copy_return=None,
            placeholder_values=["prod", "v9"],
        )
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(out, "")
        self.assertIn("portapapeles", err)
        self.assertIn("--print", err)

    def test_picker_cancel(self):
        code, out, err, _ = self.run_pick(["-p"], selected=None)
        self.assertEqual(code, 130)
        self.assertEqual(out, "")
        self.assertIn("Selección cancelada", err)


if __name__ == "__main__":
    unittest.main()
