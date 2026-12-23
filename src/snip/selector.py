"""Selector interactivo de snippets en la terminal.

Dibuja una interfaz de pantalla completa (pantalla alternativa) usando
secuencias ANSI y lee las teclas en modo raw. La búsqueda se delega en
``FuzzyIndex``; aquí solo se gestionan la consulta editable, la selección,
el desplazamiento de la lista y el redibujado.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .fuzzy import FuzzyIndex, SearchResult
from .store import Snippet
from .terminal import Style, TTY
from .util import (
    char_width,
    clean_for_display,
    display_width,
    pad_text,
    truncate_text,
)


@dataclass(frozen=True)
class _Layout:
    list_height: int
    preview_height: int
    visible_items: int

    @property
    def preview_block(self) -> int:
        # Una línea de separación + las líneas de contenido de la vista previa.
        return self.preview_height + 1 if self.preview_height else 0


def _layout_for(rows: int) -> _Layout:
    """Reparte las filas disponibles entre cabecera, lista, vista previa y pie.

    Siempre se usan 4 filas fijas: cabecera, consulta, regla superior y pie.
    Cada elemento de la lista ocupa 2 filas (comando + descripción/etiquetas).
    La vista previa solo aparece si hay altura suficiente.
    """
    if rows >= 26:
        preview_height = 7
    elif rows >= 18:
        preview_height = 5
    elif rows >= 14:
        preview_height = 3
    else:
        preview_height = 0

    preview_block = preview_height + 1 if preview_height else 0
    list_height = max(1, rows - 4 - preview_block)
    visible_items = max(1, list_height // 2)
    return _Layout(list_height, preview_height, visible_items)


def _visible_query(query: str, cursor: int, available: int) -> tuple[str, int]:
    """Recorta horizontalmente la consulta para que el cursor siempre se vea.

    Devuelve ``(texto_visible, columnas_antes_del_cursor)``. La consulta
    completa sigue en memoria; solo se desplaza la ventana de visualización.
    """
    available = max(1, available)
    if display_width(query) <= available:
        return query, display_width(query[:cursor])

    # Nos quedamos con tanto texto a la izquierda del cursor como quepa.
    start = cursor
    used = 0
    while start > 0:
        width = char_width(query[start - 1])
        if used + width > available:
            break
        used += width
        start -= 1

    pieces: list[str] = []
    total = 0
    for ch in query[start:]:
        width = char_width(ch)
        if total + width > available:
            break
        pieces.append(ch)
        total += width

    return "".join(pieces), display_width(query[start:cursor])


def _fit_plain(text: str, width: int) -> str:
    """Recorta y rellena texto plano para ocupar exactamente ``width``."""
    return pad_text(truncate_text(text, width), width)


def _preview_lines(
    snippet: Snippet, preview_height: int, columns: int
) -> list[tuple[str, str]]:
    """Construye las líneas de la vista previa: ``(estilo, texto)``."""
    width = max(1, columns - 2)
    description = clean_for_display(" ".join(snippet.description.split()))
    tags_text = clean_for_display("  ".join(f"#{tag}" for tag in snippet.tags))

    extras: list[tuple[str, str]] = []
    if description:
        extras.append(("description", truncate_text(description, width)))
    if tags_text:
        extras.append(("tags", truncate_text(tags_text, width)))

    command_lines = snippet.command.split("\n")
    command_budget = max(1, preview_height - len(extras))
    truncated_command = len(command_lines) > command_budget

    lines: list[tuple[str, str]] = []
    for index, command_line in enumerate(command_lines[:command_budget]):
        shown_line = clean_for_display(command_line)
        text = truncate_text(shown_line, width)
        if truncated_command and index == command_budget - 1:
            text = truncate_text(shown_line + " …", width)
        lines.append(("command", text))

    for kind, text in extras:
        if len(lines) >= preview_height:
            break
        lines.append((kind, text))

    while len(lines) < preview_height:
        lines.append(("muted", ""))
    return lines[:preview_height]


def _apply_style(style: Style, kind: str, text: str) -> str:
    if kind == "command":
        return style.bold(text)
    if kind == "tags":
        return style.dim(text)
    if kind == "muted":
        return style.dim(text)
    return text


def _render_lines(
    *,
    style: Style,
    index: FuzzyIndex,
    query: str,
    cursor: int,
    matches: list[SearchResult],
    selected: int,
    top: int,
    columns: int,
    rows: int,
) -> tuple[list[str], tuple[int, int], int]:
    """Genera las ``rows`` líneas de la pantalla y la posición del cursor.

    Devuelve ``(lineas, (fila_cursor, columna_cursor), top_ajustado)``.
    Las coordenadas del cursor son 1-based, como las espera ANSI.
    """
    layout = _layout_for(rows)
    lines: list[str] = [""] * rows

    total = len(index)
    has_query = bool(query.strip())
    right = f"{len(matches)} de {total}" if has_query else f"{total} snippets"
    full_left = "snip  ·  búsqueda difusa"
    short_left = "snip"

    if columns >= display_width(full_left) + display_width(right) + 2:
        gap = columns - display_width(full_left) - display_width(right)
        lines[0] = (
            style.bold("snip")
            + style.dim("  ·  búsqueda difusa")
            + " " * gap
            + style.dim(right)
        )
    elif columns >= display_width(short_left) + display_width(right) + 1:
        gap = columns - display_width(short_left) - display_width(right)
        lines[0] = style.bold(short_left) + " " * gap + style.dim(right)
    else:
        lines[0] = style.bold(truncate_text(short_left, columns))

    # Línea de consulta. Reservamos una celda para que el cursor quepa.
    query_width = max(1, columns - 3)
    shown_query, cursor_offset = _visible_query(query, cursor, query_width)
    lines[1] = style.accent("> ") + shown_query
    cursor_position = (2, 3 + cursor_offset)

    # Regla superior.
    lines[2] = style.dim("─" * columns)

    list_top = 3
    list_bottom = list_top + layout.list_height

    # Ajustamos el desplazamiento para que el elemento seleccionado se vea.
    if matches:
        selected = max(0, min(selected, len(matches) - 1))
        visible = layout.visible_items
        if selected < top:
            top = selected
        elif selected >= top + visible:
            top = selected - visible + 1
        top = max(0, min(top, max(0, len(matches) - visible)))
    else:
        top = 0

    if not matches:
        if layout.list_height >= 1:
            lines[list_top] = "  Sin coincidencias."
        if layout.list_height >= 2:
            lines[list_top + 1] = style.dim(
                truncate_text(
                    "  Prueba con otras palabras o borra parte de la consulta.",
                    columns,
                )
            )
    else:
        for slot in range(layout.visible_items):
            match_index = top + slot
            if match_index >= len(matches):
                break

            result = matches[match_index]
            snippet = result.snippet
            is_selected = match_index == selected
            row = list_top + slot * 2
            if row + 1 >= list_bottom:
                break

            command_first = clean_for_display(snippet.command.split("\n", 1)[0])
            multiline = "\n" in snippet.command
            command_text = command_first + (" ↵" if multiline else "")

            marker = "▸ " if is_selected else "  "
            first_plain = _fit_plain(marker + command_text, columns)

            meta_parts: list[str] = []
            if snippet.description.strip():
                meta_parts.append(
                    clean_for_display(" ".join(snippet.description.split()))
                )
            if snippet.tags:
                meta_parts.append(
                    clean_for_display("  ".join(f"#{tag}" for tag in snippet.tags))
                )
            meta_text = "  ·  ".join(meta_parts) if meta_parts else "Sin descripción"
            second_plain = _fit_plain("  " + meta_text, columns)

            if is_selected and style.enabled:
                lines[row] = style.reverse(first_plain)
                lines[row + 1] = style.reverse(second_plain)
            elif is_selected:
                # Sin color, el marcador «▸» ya indica la selección.
                lines[row] = first_plain
                lines[row + 1] = second_plain
            else:
                lines[row] = first_plain
                lines[row + 1] = style.dim(second_plain)

    # Vista previa.
    if layout.preview_height:
        separator_row = list_bottom
        lines[separator_row] = style.dim("─" * columns)
        preview_start = separator_row + 1
        preview: list[tuple[str, str]] = []
        if matches and 0 <= selected < len(matches):
            preview = _preview_lines(
                matches[selected].snippet, layout.preview_height, columns
            )
        for offset in range(layout.preview_height):
            kind, text = preview[offset] if offset < len(preview) else ("muted", "")
            lines[preview_start + offset] = (
                "  " + _apply_style(style, kind, truncate_text(text, max(1, columns - 2)))
            )

    # Pie con atajos, adaptado al ancho disponible.
    footer_candidates = (
        "Escribe para filtrar · ↑↓ mover · Enter elegir · Esc cancelar · Ctrl-U borrar",
        "Escribe para filtrar · ↑↓ mover · Enter elegir · Esc cancelar",
        "↑↓ mover · Enter elegir · Esc cancelar",
        "↑↓ · Enter · Esc",
    )
    footer = footer_candidates[-1]
    for candidate in footer_candidates:
        if display_width(candidate) <= columns:
            footer = candidate
            break
    lines[rows - 1] = style.dim(truncate_text(footer, columns))

    return lines, cursor_position, top


def pick(snippets: Sequence[Snippet]) -> Snippet | None:
    """Abre el selector y devuelve el snippet elegido, o ``None`` si se cancela.

    Controles:
      * Escribir: filtra en vivo con ``FuzzyIndex``.
      * ↑/↓, Ctrl-P/Ctrl-N, RePág/AvPág: mover la selección.
      * ←/→, Inicio/Fin, Ctrl-A/Ctrl-E: mover el cursor de la consulta.
      * Retroceso/Supr, Ctrl-U, Ctrl-K, Ctrl-W: editar la consulta.
      * Enter: elegir. Esc o Ctrl-C: cancelar.
    """
    index = FuzzyIndex(snippets)
    query = ""
    cursor = 0
    selected = 0
    top = 0
    matches = index.search(query)

    style = Style()
    tty = TTY()

    def refilter(new_query: str, new_cursor: int) -> None:
        nonlocal query, cursor, matches, selected, top
        query = new_query
        cursor = max(0, min(new_cursor, len(query)))
        matches = index.search(query)
        selected = 0
        top = 0

    try:
        with tty.raw_screen():
            dirty = True
            last_size: tuple[int, int] | None = None

            while True:
                columns, rows = tty.size()
                if dirty or (columns, rows) != last_size:
                    current_layout = _layout_for(rows)
                    lines, cursor_position, top = _render_lines(
                        style=style,
                        index=index,
                        query=query,
                        cursor=cursor,
                        matches=matches,
                        selected=selected,
                        top=top,
                        columns=columns,
                        rows=rows,
                    )
                    output = ["\x1b[?25l", "\x1b[H"]
                    for line_index, line in enumerate(lines):
                        output.append(line)
                        output.append("\x1b[0m\x1b[K")
                        if line_index < rows - 1:
                            output.append("\r\n")
                    cursor_row, cursor_column = cursor_position
                    output.append(f"\x1b[{cursor_row};{cursor_column}H\x1b[?25h")
                    tty.write("".join(output))
                    last_size = (columns, rows)
                    dirty = False
                else:
                    current_layout = _layout_for(rows)

                key = tty.read_key(timeout=0.15)
                if key is None:
                    # Sin teclas: el bucle vuelve a comprobar el tamaño.
                    continue

                name = key.name
                changed = True

                if name in ("escape", "ctrl-c", "ctrl-d"):
                    return None

                if name == "enter":
                    if matches and 0 <= selected < len(matches):
                        return matches[selected].snippet
                    # Sin resultados: un pequeño aviso acústico si se permite.
                    tty.write("\x07")
                    changed = False

                elif name in ("up", "ctrl-p"):
                    if matches:
                        selected = (selected - 1) % len(matches)

                elif name in ("down", "ctrl-n"):
                    if matches:
                        selected = (selected + 1) % len(matches)

                elif name == "pageup":
                    if matches:
                        selected = max(0, selected - current_layout.visible_items)

                elif name == "pagedown":
                    if matches:
                        selected = min(
                            len(matches) - 1,
                            selected + current_layout.visible_items,
                        )

                elif name == "backspace":
                    if cursor > 0:
                        refilter(query[: cursor - 1] + query[cursor:], cursor - 1)
                    else:
                        changed = False

                elif name == "delete":
                    if cursor < len(query):
                        refilter(query[:cursor] + query[cursor + 1 :], cursor)
                    else:
                        changed = False

                elif name == "left":
                    cursor = max(0, cursor - 1)

                elif name == "right":
                    cursor = min(len(query), cursor + 1)

                elif name in ("home", "ctrl-a"):
                    cursor = 0

                elif name in ("end", "ctrl-e"):
                    cursor = len(query)

                elif name == "ctrl-u":
                    if cursor > 0:
                        refilter(query[cursor:], 0)
                    else:
                        changed = False

                elif name == "ctrl-k":
                    if cursor < len(query):
                        refilter(query[:cursor], cursor)
                    else:
                        changed = False

                elif name == "ctrl-w":
                    if cursor > 0:
                        start = cursor
                        while start > 0 and query[start - 1].isspace():
                            start -= 1
                        while start > 0 and not query[start - 1].isspace():
                            start -= 1
                        refilter(query[:start] + query[cursor:], start)
                    else:
                        changed = False

                elif name == "char" and key.char is not None:
                    refilter(
                        query[:cursor] + key.char + query[cursor:],
                        cursor + len(key.char),
                    )

                else:
                    changed = False

                if changed:
                    dirty = True
    finally:
        tty.close()
