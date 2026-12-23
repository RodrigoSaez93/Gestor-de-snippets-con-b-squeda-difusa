"""Edición de snippets en el editor externo del usuario.

Formato del fichero temporal (pensado para ser cómodo de editar a mano)::

    # --- comando ---
    git log --oneline -n {{cantidad:10}}

    # --- descripción ---
    Ver los últimos commits

    # --- etiquetas ---
    git, logs

Las cabeceras son líneas ``# --- nombre ---`` (sin distinguir mayúsculas ni
acentos y con alias en inglés). Todo lo que hay dentro de ``comando`` se
guarda tal cual, incluidas las líneas que empiezan por ``#``; por eso las
cabeceras llevan el formato ``# --- ... ---`` y no corchetes, que podrían
confundirse con un comando como ``[ -f fichero ]``. Las líneas comentadas
antes de la primera cabecera son instrucciones y se ignoran.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, field
from typing import Protocol, TextIO

from .errors import SnipError
from .store import normalize_command, normalize_tags


class EditorError(SnipError):
    """No se pudo abrir o leer el editor."""


class SnippetParseError(SnipError):
    """El contenido editado no tiene el formato esperado."""


@dataclass
class ParsedSnippet:
    """Resultado de interpretar el fichero del editor o de un test."""

    command: str
    description: str = ""
    tags: list[str] = field(default_factory=list)


class _SnippetLike(Protocol):
    command: str
    description: str
    tags: list[str]


TEMPLATE = """# snip · nuevo snippet
#
# Rellena las secciones de abajo. La sección «comando» es obligatoria;
# «descripción» y «etiquetas» son opcionales.
#
# El comando puede ocupar varias líneas y se guarda tal cual (incluidas las
# líneas que empiezan por #). Los placeholders se escriben como {{nombre}}
# o {{nombre:valor_por_defecto}}. Las etiquetas van separadas por comas.
#
# Guarda y cierra el editor para terminar. Si dejas el comando vacío no se
# guardará nada.

# --- comando ---

# --- descripción ---

# --- etiquetas ---
"""

_HEADER_RE = re.compile(r"^\s*#\s*---\s*(.*?)\s*---\s*$")
_HEADING_ALIASES = {
    "comando": "command",
    "command": "command",
    "descripcion": "description",
    "description": "description",
    "etiquetas": "tags",
    "tags": "tags",
}


def _heading_key(raw: str) -> str:
    """Pasa una cabecera a minúsculas y sin acentos para compararla."""
    decomposed = unicodedata.normalize("NFD", raw)
    without_marks = "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    )
    return " ".join(without_marks.casefold().split())


def _trim_blank_lines(lines: list[str]) -> list[str]:
    start = 0
    end = len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]


def parse_snippet_text(text: str) -> ParsedSnippet:
    """Interpreta el texto editado y devuelve comando, descripción y etiquetas.

    Lanza ``SnippetParseError`` si hay texto suelto antes de la primera
    cabecera o si una sección conocida aparece dos veces. Un fichero con solo
    comentarios y secciones vacías es válido y devuelve un snippet vacío; el
    llamante decide si eso significa "cancelar".
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    sections: dict[str, list[str]] = {}
    current: str | None = None

    for line_number, line in enumerate(normalized.split("\n"), start=1):
        header = _HEADER_RE.match(line)
        if header is not None:
            key = _HEADING_ALIASES.get(_heading_key(header.group(1)))
            if key is not None:
                if key in sections:
                    raise SnippetParseError(
                        f"La sección «{key}» aparece más de una vez "
                        f"(línea {line_number})."
                    )
                sections[key] = []
                current = key
                continue

        if current is None:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            raise SnippetParseError(
                "Hay texto antes de la primera cabecera «# --- comando ---» "
                f"(línea {line_number})."
            )

        sections[current].append(line)

    command_lines = _trim_blank_lines(sections.get("command", []))
    command = normalize_command("\n".join(command_lines))

    description = " ".join(
        line.strip() for line in sections.get("description", []) if line.strip()
    )

    tag_lines = [line for line in sections.get("tags", []) if line.strip()]
    tags = normalize_tags(tag_lines)

    return ParsedSnippet(command=command, description=description, tags=tags)


def validate_parsed(parsed: ParsedSnippet) -> bool:
    """Valida el snippet parseado.

    Devuelve ``True`` si tiene comando (y se puede guardar), ``False`` si
    está completamente vacío (el usuario cerró el editor sin escribir nada) y
    lanza ``SnippetParseError`` si hay descripción o etiquetas pero falta el
    comando.
    """
    if parsed.command.strip():
        return True
    if parsed.description or parsed.tags:
        raise SnippetParseError(
            "La sección «# --- comando ---» está vacía; escribe un comando "
            "o deja también vacías la descripción y las etiquetas."
        )
    return False


def render_existing_snippet(existing: _SnippetLike, snippet_id: str = "") -> str:
    """Genera el texto inicial del editor para editar un snippet existente."""
    title = "# snip · editar snippet" + (f" {snippet_id}" if snippet_id else "")
    lines = [
        title,
        "#",
        "# Modifica lo que quieras y guarda. Las líneas que empiezan por #",
        "# dentro de «comando» forman parte del comando.",
        "# Placeholders: {{nombre}} o {{nombre:valor_por_defecto}}.",
        "",
        "# --- comando ---",
        existing.command,
        "",
        "# --- descripción ---",
        existing.description,
        "",
        "# --- etiquetas ---",
        ", ".join(existing.tags),
        "",
    ]
    return "\n".join(lines)


def resolve_editor(editor_spec: str | None = None) -> list[str]:
    """Determina el comando del editor según entorno o alternativas usuales."""
    spec = (
        editor_spec
        or os.environ.get("SNIP_EDITOR")
        or os.environ.get("VISUAL")
        or os.environ.get("EDITOR")
    )

    if spec:
        try:
            parts = shlex.split(spec)
        except ValueError as exc:
            raise EditorError(f"No se pudo interpretar el editor «{spec}»: {exc}") from exc
        if not parts:
            raise EditorError("La variable del editor está vacía.")
    else:
        parts = []
        for candidate in ("nano", "vim", "nvim", "vi"):
            if shutil.which(candidate):
                parts = [candidate]
                break
        if not parts:
            raise EditorError(
                "No se encontró ningún editor. Define SNIP_EDITOR, VISUAL o EDITOR."
            )

    if shutil.which(parts[0]) is None:
        raise EditorError(
            f"No se encontró el editor «{parts[0]}». "
            "Define SNIP_EDITOR, VISUAL o EDITOR con un comando válido."
        )
    return parts


def run_editor(initial_text: str, editor_spec: str | None = None) -> str:
    """Abre el editor con ``initial_text`` y devuelve el texto resultante.

    El fichero temporal vive en un directorio privado y se borra siempre al
    terminar. Si el editor sale con error, no se devuelve nada.
    """
    editor_command = resolve_editor(editor_spec)

    with tempfile.TemporaryDirectory(prefix="snip-edit-") as temp_dir:
        file_path = os.path.join(temp_dir, "snippet.snip")
        descriptor = os.open(file_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(initial_text)

        try:
            result = subprocess.run([*editor_command, file_path], check=False)
        except FileNotFoundError as exc:
            raise EditorError(f"No se encontró el editor «{editor_command[0]}».") from exc
        except OSError as exc:
            raise EditorError(f"No se pudo abrir el editor: {exc}") from exc

        if result.returncode != 0:
            raise EditorError(
                f"El editor terminó con código {result.returncode}; "
                "no se guardaron cambios."
            )

        try:
            with open(file_path, "r", encoding="utf-8") as handle:
                return handle.read()
        except UnicodeDecodeError as exc:
            raise EditorError("El fichero editado no está codificado en UTF-8.") from exc
        except OSError as exc:
            raise EditorError(f"No se pudo leer el fichero editado: {exc}") from exc


def collect_snippet(
    existing: _SnippetLike | None = None,
    *,
    snippet_id: str = "",
    tty: object | None = None,
    err: TextIO | None = None,
) -> ParsedSnippet | None:
    """Abre el editor en bucle hasta obtener un snippet válido o cancelar.

    ``tty`` es un objeto ``TTY`` (o ``None`` si no hay terminal). Si el
    contenido no es válido, se ofrece reabrir el editor cuando hay terminal;
    sin terminal se propaga el error de parseo.
    """
    err_stream = err if err is not None else sys.stderr

    while True:
        initial = (
            TEMPLATE if existing is None else render_existing_snippet(existing, snippet_id)
        )
        edited_text = run_editor(initial)

        try:
            parsed = parse_snippet_text(edited_text)
            if not validate_parsed(parsed):
                return None
            return parsed
        except SnippetParseError as exc:
            if tty is None:
                # Sin terminal no hay a quién ofrecer reabrir; main() mostrará
                # el error una sola vez.
                raise

            err_stream.write(f"Error: {exc}\n")
            err_stream.flush()

            # Duck typing para no importar TTY aquí y evitar ciclos.
            read_line = getattr(tty, "read_line")
            write = getattr(tty, "write")
            try:
                answer = read_line("¿Volver a abrir el editor? [S/n] ")
            except KeyboardInterrupt:
                write("\n")
                return None
            if answer is None:
                write("\n")
                return None
            if answer.strip().casefold() in ("", "s", "si", "sí", "y", "yes"):
                continue
            return None
