"""Interfaz de línea de órdenes de ``snip``."""

from __future__ import annotations

import argparse
import sys
from typing import Sequence

from . import __version__
from .clipboard import copy_to_clipboard
from .editor import ParsedSnippet, collect_snippet
from .errors import Cancelled, SnipError
from .placeholders import Placeholder, parse_placeholders, render_template
from .selector import pick
from .store import Snippet, Store
from .terminal import Style, TTY, TerminalUnavailable
from .util import clean_for_display, display_width, pad_text, truncate_text

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CANCELLED = 130


# ---------------------------------------------------------------------------
# Utilidades de salida
# ---------------------------------------------------------------------------


def _eprint(message: str) -> None:
    print(message, file=sys.stderr)


def _first_line(text: str) -> str:
    return clean_for_display(text.split("\n", 1)[0])


def _optional_tty() -> TTY | None:
    """Devuelve una TTY o ``None`` si no hay terminal (para usos no interactivos)."""
    try:
        return TTY()
    except TerminalUnavailable:
        return None


def _emit_command(command: str) -> None:
    """Escribe el comando resuelto en stdout, solo para ser evaluado/capturado."""
    sys.stdout.write(command)
    if not command.endswith("\n"):
        sys.stdout.write("\n")
    sys.stdout.flush()


def _notify_copied(command: str, tool: str) -> None:
    lines = command.splitlines() or [""]
    first_line = clean_for_display(lines[0])
    if len(lines) == 1:
        summary = first_line
    else:
        summary = f"{first_line} … ({len(lines)} líneas)"
    # stderr: stdout queda limpio por si alguien hace eval "$(snip)".
    _eprint(f"Comando copiado al portapapeles con {tool}: {summary}")


# ---------------------------------------------------------------------------
# Placeholders
# ---------------------------------------------------------------------------


def _ask_placeholders(command: str, placeholders: list[Placeholder]) -> str:
    """Pide los placeholders uno a uno por la terminal y devuelve el comando final."""
    try:
        tty = TTY()
    except TerminalUnavailable as exc:
        raise SnipError(
            "El comando tiene placeholders y se necesita una terminal interactiva "
            "para pedir sus valores."
        ) from exc

    style = Style()
    values: dict[str, str] = {}
    total = len(placeholders)

    try:
        for index, placeholder in enumerate(placeholders, start=1):
            while True:
                heading = (
                    style.accent(f"Placeholder {index}/{total}")
                    + style.dim(" · ")
                    + style.bold("{{" + placeholder.name + "}}")
                )
                if placeholder.default is not None:
                    shown_default = placeholder.default if placeholder.default else "vacío"
                    heading += style.dim(f"  (por defecto: {shown_default})")
                tty.write("\n" + heading + "\n")

                try:
                    answer = tty.read_line("  Valor › ")
                except KeyboardInterrupt:
                    tty.write("\n")
                    raise Cancelled() from None

                if answer is None:
                    # Ctrl-D: cancelar sin dejar el comando a medias.
                    tty.write("\n")
                    raise Cancelled()

                value = answer.strip()
                if not value:
                    if placeholder.default is not None:
                        value = placeholder.default
                    else:
                        tty.write(style.red("  El valor no puede estar vacío.") + "\n")
                        continue

                values[placeholder.name] = value
                break

        return render_template(command, values)
    finally:
        tty.close()


# ---------------------------------------------------------------------------
# Subcomandos
# ---------------------------------------------------------------------------


def cmd_pick(args: argparse.Namespace) -> int:
    """``snip`` sin subcomando: selector interactivo y entrega del comando."""
    store = Store()
    snippets = store.all()
    if not snippets:
        _eprint("No hay snippets guardados. Crea el primero con: snip add")
        return EXIT_ERROR

    selected = pick(snippets)
    if selected is None:
        raise Cancelled("Selección cancelada.")

    command = selected.command
    placeholders = parse_placeholders(command)
    if placeholders:
        command = _ask_placeholders(command, placeholders)

    if args.output == "print":
        _emit_command(command)
        return EXIT_OK

    if args.output == "copy":
        tool = copy_to_clipboard(command)
        if tool is None:
            _eprint(
                "No se encontró ninguna herramienta de portapapeles utilizable. "
                'Usa --print (-p) para imprimir el comando: eval "$(snip -p)"'
            )
            return EXIT_ERROR
        _notify_copied(command, tool)
        return EXIT_OK

    # Modo automático: portapapeles si se puede; si no, imprimir para eval.
    tool = copy_to_clipboard(command)
    if tool is not None:
        _notify_copied(command, tool)
        return EXIT_OK

    _eprint(
        "No se encontró una herramienta de portapapeles; "
        "imprimiendo el comando para eval."
    )
    _emit_command(command)
    return EXIT_OK


def cmd_add(args: argparse.Namespace) -> int:
    """``snip add``: abre el editor y guarda el snippet resultante."""
    store = Store()
    tty = _optional_tty()
    try:
        parsed: ParsedSnippet | None = collect_snippet(
            existing=None, tty=tty, err=sys.stderr
        )
    finally:
        if tty is not None:
            tty.close()

    if parsed is None:
        _eprint("No se guardó ningún snippet.")
        return EXIT_OK

    snippet = store.add(parsed.command, parsed.description, parsed.tags)
    print(
        f"Snippet guardado con id {snippet.id}: "
        f"{truncate_text(_first_line(snippet.command), 70)}"
    )
    return EXIT_OK


def cmd_edit(args: argparse.Namespace) -> int:
    """``snip edit [id]``: elige (si hace falta) y edita un snippet."""
    store = Store()
    snippets = store.all()
    if not snippets:
        _eprint("No hay snippets guardados. Crea el primero con: snip add")
        return EXIT_ERROR

    if args.id:
        target = store.get(args.id)
    else:
        target = pick(snippets)
        if target is None:
            raise Cancelled("Edición cancelada.")

    tty = _optional_tty()
    try:
        parsed = collect_snippet(
            existing=target,
            snippet_id=target.id,
            tty=tty,
            err=sys.stderr,
        )
    finally:
        if tty is not None:
            tty.close()

    if parsed is None:
        _eprint("No se guardó ningún cambio.")
        return EXIT_OK

    updated = store.update(target.id, parsed.command, parsed.description, parsed.tags)
    print(
        f"Snippet actualizado ({updated.id}): "
        f"{truncate_text(_first_line(updated.command), 70)}"
    )
    return EXIT_OK


def cmd_remove(args: argparse.Namespace) -> int:
    """``snip remove <id>``: elimina un snippet por id o prefijo único."""
    store = Store()
    removed = store.remove(args.id)
    print(
        f"Snippet eliminado ({removed.id}): "
        f"{truncate_text(_first_line(removed.command), 70)}"
    )
    return EXIT_OK


def _render_table(snippets: Sequence[Snippet]) -> list[str]:
    """Construye una tabla de texto plano para ``snip list``."""
    rows: list[tuple[str, str, str, str]] = [
        ("ID", "COMANDO", "DESCRIPCIÓN", "ETIQUETAS")
    ]

    for snippet in snippets:
        command_lines = snippet.command.split("\n")
        command_cell = truncate_text(
            " ".join(clean_for_display(command_lines[0]).split()), 46
        )
        if len(command_lines) > 1:
            command_cell = truncate_text(command_cell + " …", 46)
        description_cell = truncate_text(
            " ".join(snippet.description.split()), 34
        )
        tags_cell = truncate_text(", ".join(snippet.tags), 28)
        rows.append((snippet.id, command_cell, description_cell, tags_cell))

    widths = [
        max(display_width(row[column]) for row in rows) for column in range(4)
    ]

    lines: list[str] = []
    for row_index, row in enumerate(rows):
        line = "  ".join(
            pad_text(cell, widths[column]) for column, cell in enumerate(row)
        ).rstrip()
        lines.append(line)
        if row_index == 0:
            lines.append("  ".join("─" * width for width in widths))
    return lines


def cmd_list(args: argparse.Namespace) -> int:
    """``snip list``: muestra los snippets guardados y sus ids."""
    snippets = Store().all()
    if not snippets:
        print("No hay snippets guardados. Crea el primero con: snip add")
        return EXIT_OK
    for line in _render_table(snippets):
        print(line)
    return EXIT_OK


# ---------------------------------------------------------------------------
# Parser y punto de entrada
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="snip",
        description=(
            "Gestor de snippets de comandos con búsqueda difusa interactiva."
        ),
        epilog=(
            "Sin subcomando abre el selector. Para ejecutar el comando elegido "
            'en la shell actual: eval "$(snip -p)"'
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    output_group = parser.add_mutually_exclusive_group()
    output_group.add_argument(
        "-p",
        "--print",
        "--eval",
        dest="output",
        action="store_const",
        const="print",
        default="auto",
        help=(
            "imprime el comando en stdout en vez de copiarlo; úsalo con "
            'eval "$(snip -p)"'
        ),
    )
    output_group.add_argument(
        "-c",
        "--copy",
        dest="output",
        action="store_const",
        const="copy",
        help="copia el comando al portapapeles (falla si no hay herramienta)",
    )

    subparsers = parser.add_subparsers(
        dest="command", metavar="{add,list,edit,remove}"
    )

    add_parser = subparsers.add_parser(
        "add", help="crea un snippet abriendo el editor"
    )
    add_parser.set_defaults(handler=cmd_add)

    list_parser = subparsers.add_parser(
        "list", aliases=["ls"], help="lista los snippets guardados"
    )
    list_parser.set_defaults(handler=cmd_list)

    edit_parser = subparsers.add_parser(
        "edit", help="edita un snippet (eligiéndolo si no se pasa id)"
    )
    edit_parser.add_argument(
        "id",
        nargs="?",
        help="id o prefijo único del snippet; si se omite, se elige en el selector",
    )
    edit_parser.set_defaults(handler=cmd_edit)

    remove_parser = subparsers.add_parser(
        "remove", aliases=["rm"], help="elimina un snippet por id o prefijo"
    )
    remove_parser.add_argument("id", help="id o prefijo único del snippet")
    remove_parser.set_defaults(handler=cmd_remove)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        handler = getattr(args, "handler", None)
        if handler is None:
            return cmd_pick(args)
        return handler(args)
    except Cancelled as exc:
        _eprint(str(exc) or "Cancelado.")
        return EXIT_CANCELLED
    except KeyboardInterrupt:
        _eprint("\nCancelado.")
        return EXIT_CANCELLED
    except BrokenPipeError:
        # Por ejemplo: snip list | head -n 3
        try:
            sys.stdout.close()
        except OSError:
            pass
        return EXIT_OK
    except SnipError as exc:
        _eprint(f"Error: {exc}")
        return EXIT_ERROR
