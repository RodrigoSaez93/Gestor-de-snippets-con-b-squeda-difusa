"""Placeholders de los comandos: ``{{nombre}}`` y ``{{nombre:defecto}}``.

El valor se sustituye de forma literal (no se escapa para la shell): si el
comando es ``echo "{{mensaje}}"``, el usuario escribe el valor sin comillas;
si es ``echo {{mensaje}}``, el valor se inserta tal cual y quien escribe el
snippet decide si necesita comillas alrededor del placeholder.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping

# Nombre: letra o guion bajo inicial, luego letras/dígitos/guión/guión_bajo.
# Valor por defecto: cualquier cosa (no vacía de control) hasta el primer }}.
PLACEHOLDER_RE = re.compile(
    r"\{\{\s*([A-Za-z_][A-Za-z0-9_-]*)\s*(?::(.*?))?\s*\}\}"
)


@dataclass(frozen=True)
class Placeholder:
    """Un placeholder único encontrado en un comando."""

    name: str
    default: str | None = None


def parse_placeholders(template: str) -> list[Placeholder]:
    """Devuelve los placeholders únicos en orden de primera aparición.

    Si un mismo nombre aparece varias veces, se pide una sola vez. El valor
    por defecto que cuenta es el de la primera aparición.
    """
    placeholders: list[Placeholder] = []
    seen: set[str] = set()

    for match in PLACEHOLDER_RE.finditer(template):
        name = match.group(1)
        if name in seen:
            continue
        seen.add(name)
        default = match.group(2)
        if default is not None:
            # Espacios alrededor del valor por defecto son separadores, no
            # parte del valor: {{ puerto : 8080 }} -> "8080".
            default = default.strip()
        placeholders.append(Placeholder(name=name, default=default))

    return placeholders


def render_template(template: str, values: Mapping[str, str]) -> str:
    """Sustituye los placeholders presentes en ``values``.

    Los que no estén en ``values`` se dejan tal cual (útil para tests o para
    renderizados parciales).
    """

    def replace_match(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in values:
            return values[name]
        return match.group(0)

    return PLACEHOLDER_RE.sub(replace_match, template)
