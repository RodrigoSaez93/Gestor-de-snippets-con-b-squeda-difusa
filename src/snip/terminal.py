"""Acceso a la terminal: modo raw, teclas, pantalla alternativa y estilos.

La interfaz interactiva se dibuja en ``/dev/tty`` (no en stdout) para que
``eval "$(snip -p)"`` pueda capturar únicamente el comando elegido por
stdout mientras el selector y los prompts siguen usando la terminal real.
"""

from __future__ import annotations

import os
import select
import sys
import termios
import time
import tty as tty_module
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator

from .errors import SnipError

ESC_WAIT_SECONDS = 0.045
UTF8_WAIT_SECONDS = 0.10


class TerminalError(SnipError):
    """Problema al usar la terminal interactiva."""


class TerminalUnavailable(TerminalError):
    """No hay una terminal controladora disponible."""


@dataclass(frozen=True)
class Key:
    """Una tecla interpretada.

    ``name`` es ``"char"`` para caracteres imprimibles (con ``char`` relleno)
    o uno de: enter, escape, backspace, delete, up, down, left, right, home,
    end, pageup, pagedown, tab, backtab, ctrl-a, ctrl-c, ctrl-d, ctrl-e,
    ctrl-k, ctrl-n, ctrl-p, ctrl-u, ctrl-w, unknown.
    """

    name: str
    char: str | None = None


class Style:
    """Estilos ANSI que se desactivan con ``NO_COLOR`` o ``TERM=dumb``."""

    _RESET = "\x1b[0m"

    def __init__(self, enabled: bool | None = None) -> None:
        if enabled is None:
            enabled = not os.environ.get("NO_COLOR") and os.environ.get(
                "TERM", ""
            ) != "dumb"
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        if not self.enabled or not text:
            return text
        return f"\x1b[{code}m{text}{self._RESET}"

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)

    def accent(self, text: str) -> str:
        return self._wrap("1;36", text)

    def yellow(self, text: str) -> str:
        return self._wrap("33", text)

    def red(self, text: str) -> str:
        return self._wrap("31", text)

    def green(self, text: str) -> str:
        return self._wrap("32", text)

    def reverse(self, text: str) -> str:
        return self._wrap("7", text)


class TTY:
    """Terminal controladora abierta en lectura/escritura.

    Se usa un único descriptor para leer y escribir. En modo canónico (los
    prompts) el kernel se encarga del eco y de la edición de línea; el
    selector entra en modo raw mediante ``raw_screen``.
    """

    def __init__(self) -> None:
        self._fd: int | None = None
        self._out_fd: int | None = None
        self._owns_fds: tuple[int, ...] = ()
        self._buffer = bytearray()

        try:
            fd = os.open("/dev/tty", os.O_RDWR)
        except OSError:
            # Entornos sin /dev/tty pero con stdin/stderr conectados a una
            # terminal (algunos contenedores). stdout puede estar redirigido.
            try:
                if sys.stdin.isatty() and sys.stderr.isatty():
                    in_fd = os.dup(sys.stdin.fileno())
                    out_fd = os.dup(sys.stderr.fileno())
                    self._fd = in_fd
                    self._out_fd = out_fd
                    self._owns_fds = (in_fd, out_fd) if in_fd != out_fd else (in_fd,)
                else:
                    raise TerminalUnavailable(
                        "Se necesita una terminal interactiva (TTY) para esta operación."
                    )
            except (OSError, ValueError) as exc:
                raise TerminalUnavailable(
                    "Se necesita una terminal interactiva (TTY) para esta operación."
                ) from exc
        else:
            self._fd = fd
            self._out_fd = fd
            self._owns_fds = (fd,)

    # -- ciclo de vida ---------------------------------------------------

    def close(self) -> None:
        if self._fd is None and self._out_fd is None:
            return
        seen: set[int] = set()
        for fd in self._owns_fds:
            if fd not in seen:
                seen.add(fd)
                try:
                    os.close(fd)
                except OSError:
                    pass
        self._fd = None
        self._out_fd = None
        self._owns_fds = ()

    def __enter__(self) -> "TTY":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    @property
    def in_fd(self) -> int:
        if self._fd is None:
            raise TerminalError("La terminal ya está cerrada.")
        return self._fd

    @property
    def out_fd(self) -> int:
        if self._out_fd is None:
            raise TerminalError("La terminal ya está cerrada.")
        return self._out_fd

    # -- escritura y tamaño ---------------------------------------------

    def write(self, text: str) -> None:
        """Escribe texto UTF-8 en la terminal (sin pasar por stdout)."""
        data = text.encode("utf-8", errors="replace")
        self.write_bytes(data)

    def write_bytes(self, data: bytes) -> None:
        fd = self.out_fd
        view = memoryview(data)
        while view:
            try:
                written = os.write(fd, view)
            except InterruptedError:
                continue
            except OSError as exc:
                raise TerminalError(f"No se pudo escribir en la terminal: {exc}") from exc
            if written <= 0:
                raise TerminalError("No se pudo escribir en la terminal.")
            view = view[written:]

    def size(self) -> tuple[int, int]:
        """Devuelve ``(columnas, filas)`` de la terminal."""
        try:
            size = os.get_terminal_size(self.out_fd)
            columns, lines = size.columns, size.lines
        except OSError:
            columns, lines = 80, 24
        # La interfaz necesita un mínimo para que el layout tenga sentido.
        return max(20, columns), max(8, lines)

    # -- modo raw y pantalla alternativa ---------------------------------

    @contextmanager
    def raw_screen(self) -> Iterator[None]:
        """Entra en pantalla alternativa + modo raw y restaura siempre al salir."""
        saved_attributes = termios.tcgetattr(self.in_fd)
        entered_raw = False
        try:
            tty_module.setraw(self.in_fd)
            entered_raw = True
            self._buffer.clear()
            self.write_bytes(b"\x1b[?1049h\x1b[?25l\x1b[2J\x1b[H")
            yield
        finally:
            try:
                self.write_bytes(b"\x1b[0m\x1b[?25h\x1b[?1049l")
            finally:
                if entered_raw:
                    try:
                        # TCSAFLUSH: además de restaurar el modo canónico,
                        # descarta teclas escritas por adelantado durante el
                        # selector para que no acaben como texto literal en el
                        # siguiente prompt (placeholders, confirmaciones...).
                        termios.tcsetattr(
                            self.in_fd, termios.TCSAFLUSH, saved_attributes
                        )
                    except termios.error:
                        pass

    # -- lectura de teclas en modo raw -----------------------------------

    def _fill(self, needed: int, timeout: float | None) -> bool:
        """Espera hasta tener ``needed`` bytes en el buffer de lectura."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while len(self._buffer) < needed:
            if deadline is None:
                wait: float | None = None
            else:
                wait = deadline - time.monotonic()
                if wait <= 0:
                    return False

            try:
                ready, _, _ = select.select([self.in_fd], [], [], wait)
            except InterruptedError:
                continue
            except (OSError, ValueError) as exc:
                raise TerminalError(f"La terminal dejó de estar disponible: {exc}") from exc

            if not ready:
                return False

            try:
                chunk = os.read(self.in_fd, 4096)
            except InterruptedError:
                continue
            except OSError as exc:
                raise TerminalError(f"La terminal dejó de estar disponible: {exc}") from exc

            if not chunk:
                raise TerminalError("La terminal se cerró inesperadamente.")
            self._buffer.extend(chunk)

        return True

    def read_key(self, timeout: float | None = None) -> Key | None:
        """Lee e interpreta una tecla en modo raw.

        Con ``timeout`` devuelve ``None`` si no llega ninguna tecla en ese
        tiempo (útil para redibujar al cambiar el tamaño de la ventana).
        """
        if not self._fill(1, timeout):
            return None

        while True:
            if not self._buffer:
                if not self._fill(1, timeout):
                    return None

            first = self._buffer[0]

            # Secuencias de escape: ESC, CSI (ESC [ ...) y SS3 (ESC O x).
            if first == 0x1B:
                if not self._fill(2, ESC_WAIT_SECONDS):
                    del self._buffer[0]
                    return Key("escape")

                second = self._buffer[1]
                if second == ord("["):
                    return self._read_csi()
                if second == ord("O"):
                    return self._read_ss3()

                # ESC seguido de otra tecla (Alt+tecla): descartamos el ESC y
                # procesamos la tecla siguiente como normal. Si era otro ESC,
                # el bucle lo interpreterá como escape solitario.
                del self._buffer[0]
                continue

            # Enter: CR o LF. Si llega CRLF (pegado), consumimos ambos.
            if first in (0x0D, 0x0A):
                del self._buffer[0]
                if (
                    first == 0x0D
                    and self._buffer
                    and self._buffer[0] == 0x0A
                ):
                    del self._buffer[0]
                return Key("enter")

            if first in (0x7F, 0x08):
                del self._buffer[0]
                return Key("backspace")

            control_keys = {
                0x01: "ctrl-a",
                0x03: "ctrl-c",
                0x04: "ctrl-d",
                0x05: "ctrl-e",
                0x09: "tab",
                0x0B: "ctrl-k",
                0x0E: "ctrl-n",
                0x10: "ctrl-p",
                0x15: "ctrl-u",
                0x17: "ctrl-w",
            }
            if first in control_keys:
                del self._buffer[0]
                return Key(control_keys[first])

            if first < 0x20:
                del self._buffer[0]
                return Key("unknown")

            return self._read_printable()

    def _read_csi(self) -> Key:
        """Lee una secuencia CSI completa (ESC [ parámetros final)."""
        index = 2
        while True:
            if not self._fill(index + 1, ESC_WAIT_SECONDS):
                del self._buffer[:index]
                return Key("unknown")
            byte = self._buffer[index]
            if 0x40 <= byte <= 0x7E:
                parameters = bytes(self._buffer[2:index]).decode("ascii", "ignore")
                final = chr(byte)
                del self._buffer[: index + 1]
                return self._decode_csi(parameters, final)
            index += 1
            if index > 24:
                del self._buffer[:index]
                return Key("unknown")

    @staticmethod
    def _decode_csi(parameters: str, final: str) -> Key:
        if final == "~":
            first_parameter = parameters.split(";")[0]
            mapping = {
                "1": "home",
                "7": "home",
                "4": "end",
                "8": "end",
                "3": "delete",
                "5": "pageup",
                "6": "pagedown",
            }
            return Key(mapping.get(first_parameter, "unknown"))
        mapping = {
            "A": "up",
            "B": "down",
            "C": "right",
            "D": "left",
            "H": "home",
            "F": "end",
            "Z": "backtab",
        }
        return Key(mapping.get(final, "unknown"))

    def _read_ss3(self) -> Key:
        """Lee una secuencia SS3 (ESC O tecla), usada por algunos terminales."""
        if not self._fill(3, ESC_WAIT_SECONDS):
            del self._buffer[:2]
            return Key("unknown")
        final = chr(self._buffer[2])
        del self._buffer[:3]
        mapping = {
            "A": "up",
            "B": "down",
            "C": "right",
            "D": "left",
            "H": "home",
            "F": "end",
        }
        return Key(mapping.get(final, "unknown"))

    def _read_printable(self) -> Key:
        """Decodifica un carácter UTF-8 imprimible del buffer."""
        first = self._buffer[0]
        if first < 0x80:
            length = 1
        elif 0xC2 <= first <= 0xDF:
            length = 2
        elif 0xE0 <= first <= 0xEF:
            length = 3
        elif 0xF0 <= first <= 0xF4:
            length = 4
        else:
            del self._buffer[0]
            return Key("unknown")

        if not self._fill(length, UTF8_WAIT_SECONDS):
            del self._buffer[0]
            return Key("unknown")

        raw = bytes(self._buffer[:length])
        del self._buffer[:length]
        try:
            char = raw.decode("utf-8")
        except UnicodeDecodeError:
            return Key("unknown")

        if not char or not char.isprintable():
            return Key("unknown")
        return Key("char", char)

    # -- lectura de líneas en modo canónico -------------------------------

    def read_line(self, prompt: str = "") -> str | None:
        """Muestra ``prompt`` y lee una línea en modo canónico.

        Devuelve ``None`` si el usuario pulsa Ctrl-D con la línea vacía
        (EOF). Ctrl-C no se captura aquí: el kernel envía SIGINT y Python
        lanza ``KeyboardInterrupt``, que el llamante traduce en cancelación.
        """
        if prompt:
            self.write(prompt)
        # No debería quedar nada del modo raw, pero por si acaso.
        self._buffer.clear()

        data = bytearray()
        while True:
            try:
                chunk = os.read(self.in_fd, 1024)
            except InterruptedError:
                continue
            except OSError as exc:
                raise TerminalError(f"La terminal dejó de estar disponible: {exc}") from exc

            if not chunk:
                if not data:
                    return None
                break
            data.extend(chunk)
            if b"\n" in chunk:
                break

        text = bytes(data).decode("utf-8", errors="replace")
        # En modo canónico la línea termina en \n; puede venir con \r\n si se
        # pegó texto. Quitamos solo los finales de línea.
        return text.rstrip("\r\n")
