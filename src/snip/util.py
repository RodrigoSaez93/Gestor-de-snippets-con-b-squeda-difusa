"""Utilidades de texto y anchura en celdas de terminal.

No usamos ``len()`` para alinear cosas en pantalla porque un carácter chino
ocupa dos celdas y un acento combinante ocupa cero. Estas funciones hacen
una aproximación suficiente con datos Unicode de la biblioteca estándar.
"""

from __future__ import annotations

import unicodedata


def char_width(ch: str) -> int:
    """Devuelve la anchura aproximada de un carácter en celdas de terminal."""
    if not ch:
        return 0
    code = ord(ch)
    if code < 32 or code == 127:
        return 0
    category = unicodedata.category(ch)
    if category in ("Mn", "Me", "Cf"):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def display_width(text: str) -> int:
    """Anchura visible de ``text`` (sin contar secuencias ANSI)."""
    return sum(char_width(ch) for ch in text)


def truncate_text(text: str, max_width: int, ellipsis: str = "…") -> str:
    """Recorta ``text`` para que ocupe como mucho ``max_width`` celdas."""
    if max_width <= 0:
        return ""
    if display_width(text) <= max_width:
        return text

    ellipsis_width = display_width(ellipsis)
    if ellipsis_width > max_width:
        ellipsis = ""
        ellipsis_width = 0

    budget = max_width - ellipsis_width
    pieces: list[str] = []
    used = 0
    for ch in text:
        width = char_width(ch)
        if used + width > budget:
            break
        pieces.append(ch)
        used += width
    return "".join(pieces) + ellipsis


def pad_text(text: str, width: int) -> str:
    """Rellena ``text`` con espacios a la derecha hasta ``width`` celdas."""
    return text + " " * max(0, width - display_width(text))


def collapse_whitespace(text: str) -> str:
    """Convierte cualquier secuencia de espacios/saltos en un solo espacio."""
    return " ".join(text.split())


def clean_for_display(text: str) -> str:
    """Hace seguro un texto de usuario para dibujarlo en una sola línea.

    Los tabuladores se expanden a espacios (si no, descuadran las columnas),
    los saltos de línea se sustituyen por espacios y cualquier carácter de
    control (por ejemplo un ESC) se reemplaza para que no pueda alterar la
    interfaz.
    """
    pieces: list[str] = []
    for ch in text:
        if ch == "\t":
            pieces.append("    ")
        elif ch in "\r\n":
            pieces.append(" ")
        elif ch.isprintable():
            pieces.append(ch)
        else:
            pieces.append(" ")
    return "".join(pieces)
