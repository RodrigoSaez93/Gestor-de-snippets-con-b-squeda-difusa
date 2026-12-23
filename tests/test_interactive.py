"""Pruebas de extremo a extremo del selector en una PTY real.

Se usa ``pty.fork`` para tener una terminal controladora de verdad. En el
proceso hijo, stdout y stderr se redirigen a ficheros, de modo que la PTY
solo recibe lo que snip escribe en ``/dev/tty`` (la interfaz). Así podemos
comprobar por separado lo que ve el usuario y lo que sale por stdout para
``eval``.
"""

from __future__ import annotations

import fcntl
import os
import pty
import select
import signal
import struct
import sys
import tempfile
import termios
import time
import unittest
from pathlib import Path

from snip.store import Store

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = ROOT / "snip"


class PtyProcess:
    """Proceso hijo con PTY controladora, stdout y stderr redirigidos a ficheros."""

    def __init__(
        self,
        argv: list[str],
        *,
        env: dict[str, str],
        stdout_path: Path,
        stderr_path: Path,
        columns: int = 80,
        rows: int = 24,
    ) -> None:
        self.stdout_path = stdout_path
        self.stderr_path = stderr_path
        self.output = bytearray()
        self._closed = False

        pid, fd = pty.fork()
        if pid == 0:  # pragma: no cover - se ejecuta en el proceso hijo
            try:
                fcntl.ioctl(
                    0,
                    termios.TIOCSWINSZ,
                    struct.pack("HHHH", rows, columns, 0, 0),
                )
                out_fd = os.open(
                    stdout_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
                )
                err_fd = os.open(
                    stderr_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
                )
                os.dup2(out_fd, 1)
                os.dup2(err_fd, 2)
                if out_fd > 2:
                    os.close(out_fd)
                if err_fd > 2:
                    os.close(err_fd)
                # Sin shell intermedia: las señales del terminal (Ctrl-C)
                # llegan directamente al proceso de snip y su código de
                # salida no se confunde con el de un shell no interactivo.
                os.execvpe(argv[0], argv, env)
            finally:
                os._exit(127)

        self.pid = pid
        self.fd = fd

    def send(self, data: str | bytes) -> None:
        if isinstance(data, str):
            data = data.encode("utf-8")
        os.write(self.fd, data)

    def read_until(
        self, needle: bytes, *, timeout: float = 8.0, start: int | None = None
    ) -> None:
        """Lee de la PTY hasta que ``needle`` aparezca en lo leído desde ``start``."""
        position = len(self.output) if start is None else start
        deadline = time.monotonic() + timeout
        while needle not in self.output[position:]:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                tail = bytes(self.output[position:])[-1500:].decode("utf-8", "replace")
                raise AssertionError(
                    f"No apareció {needle!r} en la salida de la PTY. Último texto:\n{tail}"
                )
            ready, _, _ = select.select([self.fd], [], [], min(remaining, 0.2))
            if not ready:
                continue
            try:
                chunk = os.read(self.fd, 65536)
            except OSError as exc:
                tail = bytes(self.output[position:])[-1500:].decode("utf-8", "replace")
                raise AssertionError(
                    f"La PTY se cerró antes de aparecer {needle!r}. Último texto:\n{tail}"
                ) from exc
            if not chunk:
                raise AssertionError(f"EOF en la PTY antes de aparecer {needle!r}.")
            self.output.extend(chunk)

    def finish(self, timeout: float = 8.0) -> int:
        """Espera a que termine el proceso, drena la salida y devuelve el código."""
        deadline = time.monotonic() + timeout
        status: int | None = None
        eof = False

        while time.monotonic() < deadline:
            if not eof:
                ready, _, _ = select.select([self.fd], [], [], 0.05)
                if ready:
                    try:
                        chunk = os.read(self.fd, 65536)
                    except OSError:
                        eof = True
                    else:
                        if chunk:
                            self.output.extend(chunk)
                        else:
                            eof = True

            if status is None:
                waited_pid, wait_status = os.waitpid(self.pid, os.WNOHANG)
                if waited_pid == self.pid:
                    status = wait_status

            if status is not None and eof:
                break
            if status is not None and not ready:
                # El proceso terminó y no queda salida pendiente.
                eof = True
                break

        self._close()
        if status is None:
            raise TimeoutError("El proceso no terminó a tiempo.")
        return os.waitstatus_to_exitcode(status)

    def terminate(self) -> None:
        if self._closed:
            return
        try:
            os.kill(self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            os.waitpid(self.pid, 0)
        except ChildProcessError:
            pass
        self._close()

    def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            os.close(self.fd)
        except OSError:
            pass

    def text(self) -> str:
        return bytes(self.output).decode("utf-8", "replace")


class InteractiveTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.dir = Path(self._temp.name)
        self.data_file = self.dir / "snippets.json"
        self.store = Store(self.data_file)
        self.stdout_path = self.dir / "stdout.txt"
        self.stderr_path = self.dir / "stderr.txt"
        self.processes: list[PtyProcess] = []

        self.env = os.environ.copy()
        self.env.update(
            {
                "SNIP_FILE": str(self.data_file),
                "TERM": "xterm-256color",
                "LANG": "C.UTF-8",
                "LC_ALL": "C.UTF-8",
            }
        )
        self.env.pop("NO_COLOR", None)
        self.env.pop("SNIP_EDITOR", None)
        self.env.pop("VISUAL", None)
        self.env.pop("EDITOR", None)

    def tearDown(self):
        for process in self.processes:
            process.terminate()

    def start(self, *args, env_extra=None, columns=80, rows=24) -> PtyProcess:
        env = dict(self.env)
        if env_extra:
            env.update(env_extra)
        process = PtyProcess(
            [sys.executable, str(LAUNCHER), *args],
            env=env,
            stdout_path=self.stdout_path,
            stderr_path=self.stderr_path,
            columns=columns,
            rows=rows,
        )
        self.processes.append(process)
        return process

    def stdout(self) -> str:
        return self.stdout_path.read_text(encoding="utf-8")

    def stderr(self) -> str:
        return self.stderr_path.read_text(encoding="utf-8")

    # -- pruebas ---------------------------------------------------------

    def test_fuzzy_filter_placeholder_and_print_for_eval(self):
        self.store.add("git status --short", "Estado corto del repositorio", "git")
        self.store.add(
            "git log --oneline -n {{cantidad:10}}",
            "Ver los últimos commits",
            "git, logs",
        )
        self.store.add(
            "docker compose logs -f {{servicio:web}}",
            "Sigue los logs de un servicio",
            "docker, logs",
        )

        proc = self.start("-p")
        proc.read_until(b"git status --short")

        # Filtramos por "gl": debe quedar primero el comando git log.
        mark = len(proc.output)
        proc.send("gl")
        proc.read_until(b"2 de 3", start=mark)

        mark = len(proc.output)
        proc.send("\r")
        proc.read_until(b"Placeholder 1/1", start=mark)
        proc.read_until(b"{{cantidad}}", start=mark)
        self.assertIn("(por defecto: 10)", proc.text())

        mark = len(proc.output)
        proc.send("\r")  # vacío -> usa el valor por defecto 10
        code = proc.finish()

        self.assertEqual(code, 0, self.stderr())
        self.assertEqual(self.stdout(), "git log --oneline -n 10\n")
        self.assertEqual(self.stderr(), "")
        # La interfaz se dibujó en la terminal y se restauró la pantalla.
        self.assertIn("\x1b[?1049h", proc.text())
        self.assertIn("\x1b[?1049l", proc.text())
        # Lo que va a stdout no se mezcla con la interfaz.
        self.assertNotIn("git log --oneline -n 10\n", proc.text())
        self.assertIn("git log --oneline -n {{cantidad:10}}", proc.text())

    def test_arrow_keys_move_selection(self):
        self.store.add("alpha")
        self.store.add("beta")
        self.store.add("gamma")

        proc = self.start("-p")
        proc.read_until(b"alpha")
        # abajo, abajo, arriba -> beta
        proc.send("\x1b[B\x1b[B\x1b[A\r")
        code = proc.finish()

        self.assertEqual(code, 0, self.stderr())
        self.assertEqual(self.stdout(), "beta\n")
        self.assertEqual(self.stderr(), "")

    def test_editing_query_with_cursor_and_backspace(self):
        self.store.add("alpha")
        self.store.add("beta")
        self.store.add("gamma")

        proc = self.start("-p")
        proc.read_until(b"alpha")

        mark = len(proc.output)
        proc.send("bxta")
        proc.read_until(b"bxta", start=mark)

        # "bxta" -> izquierda, izquierda, retroceso (borra la x), escribir "e"
        mark = len(proc.output)
        proc.send("\x1b[D\x1b[D\x7fe")
        proc.read_until(b"beta", start=mark)

        mark = len(proc.output)
        proc.send("\r")
        code = proc.finish()
        self.assertEqual(code, 0, self.stderr())
        self.assertEqual(self.stdout(), "beta\n")

    def test_escape_cancels_selection(self):
        self.store.add("echo uno")
        proc = self.start("-p")
        proc.read_until(b"echo uno")
        proc.send("\x1b")
        code = proc.finish()
        self.assertEqual(code, 130)
        self.assertEqual(self.stdout(), "")
        self.assertIn("Selección cancelada", self.stderr())

    def test_ctrl_c_cancels_placeholder_prompt(self):
        self.store.add("echo {{valor}}")
        proc = self.start("-p")
        proc.read_until(b"echo {{valor}}")
        mark = len(proc.output)
        proc.send("\r")
        proc.read_until(b"Placeholder 1/1", start=mark)
        proc.send("\x03")
        code = proc.finish()
        self.assertEqual(code, 130)
        self.assertEqual(self.stdout(), "")
        self.assertIn("Cancelado", self.stderr())

    def test_placeholder_values_are_requested_one_by_one(self):
        self.store.add(
            "deploy {{entorno:staging}} --tag {{tag}} --forzar {{entorno}}"
        )
        proc = self.start("-p")
        proc.read_until(b"deploy {{entorno:staging}}")

        mark = len(proc.output)
        proc.send("\r")
        proc.read_until(b"Placeholder 1/2", start=mark)
        proc.read_until(b"{{entorno}}", start=mark)
        proc.send("produccion\r")

        mark = len(proc.output)
        proc.read_until(b"Placeholder 2/2", start=mark)
        proc.read_until(b"{{tag}}", start=mark)
        proc.send("v1.2.3\r")

        code = proc.finish()
        self.assertEqual(code, 0, self.stderr())
        self.assertEqual(
            self.stdout(),
            "deploy produccion --tag v1.2.3 --forzar produccion\n",
        )
        # El placeholder repetido solo se pidió una vez.
        self.assertEqual(proc.text().count("Placeholder 1/2"), 1)
        self.assertEqual(proc.text().count("Placeholder 2/2"), 1)

    def test_default_mode_copies_with_clipboard_tool(self):
        fake_bin = self.dir / "bin"
        fake_bin.mkdir()
        clipboard_file = self.dir / "clipboard.txt"
        xclip = fake_bin / "xclip"
        xclip.write_text(
            '#!/bin/sh\ncat > "$SNIP_TEST_CLIPBOARD"\n',
            encoding="utf-8",
        )
        xclip.chmod(0o755)

        self.store.add("echo copiado", "Prueba de portapapeles", "test")
        proc = self.start(
            env_extra={
                "PATH": str(fake_bin) + os.pathsep + os.environ.get("PATH", ""),
                "SNIP_TEST_CLIPBOARD": str(clipboard_file),
            }
        )
        proc.read_until(b"echo copiado")
        proc.send("\r")
        code = proc.finish()

        self.assertEqual(code, 0, self.stderr())
        self.assertEqual(self.stdout(), "")
        self.assertEqual(clipboard_file.read_text(encoding="utf-8"), "echo copiado")
        self.assertIn(
            "Comando copiado al portapapeles con xclip: echo copiado",
            self.stderr(),
        )

    def test_default_mode_falls_back_to_print_without_clipboard_tools(self):
        empty_bin = self.dir / "empty-bin"
        empty_bin.mkdir()
        self.store.add("echo directo")
        proc = self.start(env_extra={"PATH": str(empty_bin)})
        proc.read_until(b"echo directo")
        proc.send("\r")
        code = proc.finish()

        self.assertEqual(code, 0, self.stderr())
        self.assertEqual(self.stdout(), "echo directo\n")
        self.assertIn("imprimiendo el comando para eval", self.stderr())

    def test_no_color_uses_pointer_instead_of_reverse_video(self):
        self.store.add("echo uno")
        self.store.add("echo dos")
        proc = self.start("-p", env_extra={"NO_COLOR": "1"})
        proc.read_until(b"echo uno")
        proc.send("\r")
        code = proc.finish()
        self.assertEqual(code, 0, self.stderr())
        self.assertEqual(self.stdout(), "echo uno\n")
        self.assertNotIn("\x1b[7m", proc.text())
        self.assertIn("▸ echo uno", proc.text())


if __name__ == "__main__":
    unittest.main()
