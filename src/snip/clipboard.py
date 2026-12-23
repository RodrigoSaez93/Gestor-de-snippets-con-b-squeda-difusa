"""Copia al portapapeles usando la herramienta disponible del sistema.

No hay una API de portapapeles en la biblioteca estándar de Python, así que
probamos en orden las utilidades habituales:

* macOS: ``pbcopy``.
* Linux/WSL: ``wl-copy`` (Wayland), ``xclip`` y ``xsel`` (X11),
  ``termux-clipboard-set`` (Termux) y ``clip.exe`` (WSL).
* Windows nativo: ``clip``.

Si ninguna funciona, se devuelve ``None`` y la CLI puede imprimir el comando
para ``eval``.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess


def _candidates() -> list[tuple[str, list[str]]]:
    """Lista ordenada de ``(nombre, argumentos)`` a probar en este sistema."""
    system = platform.system()

    if system == "Darwin":
        return [("pbcopy", ["pbcopy"])]

    if system == "Windows":
        return [("clip", ["clip"])]

    # Linux, WSL, BSD, etc.
    candidates: list[tuple[str, list[str]]] = []
    if os.environ.get("WAYLAND_DISPLAY"):
        candidates.append(("wl-copy", ["wl-copy"]))
    candidates.extend(
        [
            ("xclip", ["xclip", "-selection", "clipboard"]),
            ("xsel", ["xsel", "--clipboard", "--input"]),
            ("wl-copy", ["wl-copy"]),
            ("termux-clipboard-set", ["termux-clipboard-set"]),
            ("clip.exe", ["clip.exe"]),
        ]
    )

    unique: list[tuple[str, list[str]]] = []
    seen: set[str] = set()
    for name, command in candidates:
        if name not in seen:
            seen.add(name)
            unique.append((name, command))
    return unique


def copy_to_clipboard(text: str) -> str | None:
    """Intenta copiar ``text`` al portapapeles.

    Devuelve el nombre de la herramienta que lo consiguió, o ``None`` si no
    hay ninguna disponible o todas fallan. Los errores y tiempos de espera se
    ignoran para poder pasar a la siguiente alternativa.
    """
    for name, command in _candidates():
        if shutil.which(command[0]) is None:
            continue

        # clip.exe espera UTF-16LE; el resto de herramientas, UTF-8.
        payload = (
            text.encode("utf-16-le")
            if name in ("clip.exe", "clip")
            else text.encode("utf-8")
        )

        try:
            result = subprocess.run(
                command,
                input=payload,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue

        if result.returncode == 0:
            return name

    return None
