"""Almacén local de snippets en JSON.

Por defecto se guarda en ``$XDG_DATA_HOME/snip/snippets.json`` (o
``~/.local/share/snip/snippets.json``). Se puede cambiar con ``SNIP_FILE``
o ``SNIP_DATA_DIR``. Las escrituras son atómicas para no dejar el fichero a
medias si el proceso se interrumpe.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import tempfile
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .errors import SnipError

SCHEMA_VERSION = 1


class StoreError(SnipError):
    """No se pudo leer o escribir el almacén."""


class SnippetNotFound(StoreError):
    """No hay ningún snippet cuyo id (o prefijo) coincida."""

    def __init__(self, prefix: str) -> None:
        self.prefix = prefix
        super().__init__(f"No existe ningún snippet con id «{prefix}».")


class AmbiguousSnippet(StoreError):
    """El prefijo dado coincide con más de un snippet."""

    def __init__(self, prefix: str, matches: list["Snippet"]) -> None:
        self.prefix = prefix
        self.matches = matches
        ids = ", ".join(snippet.id for snippet in matches)
        super().__init__(
            f"El id «{prefix}» es ambiguo: coincide con {ids}. Escribe más caracteres."
        )


def default_store_path() -> Path:
    """Calcula la ruta del fichero de datos según el entorno."""
    explicit = os.environ.get("SNIP_FILE")
    if explicit:
        return Path(explicit).expanduser()

    data_dir = os.environ.get("SNIP_DATA_DIR")
    if data_dir:
        base = Path(data_dir).expanduser()
    else:
        xdg_data_home = os.environ.get("XDG_DATA_HOME")
        base = (
            Path(xdg_data_home).expanduser()
            if xdg_data_home
            else Path.home() / ".local" / "share"
        )
        base = base / "snip"
    return base / "snippets.json"


def now_iso() -> str:
    """Instante actual en UTC, en formato ISO 8601."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_command(command: str) -> str:
    """Normaliza saltos de línea y quita líneas vacías al principio y al final.

    No toca la indentación ni los espacios internos: el comando se guarda
    literalmente tal como lo escribió la persona.
    """
    text = command.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def normalize_tags(raw: str | Iterable[str]) -> list[str]:
    """Limpia y deduplica etiquetas.

    Acepta un texto con etiquetas separadas por comas (o saltos de línea) o
    una colección de textos. Se eliminan espacios sobrantes y un ``#`` inicial,
    y se comparan sin distinguir mayúsculas para deduplicar, conservando la
    primera forma escrita.
    """
    if isinstance(raw, str):
        pieces = re.split(r"[,;\n]", raw)
    else:
        pieces = []
        for item in raw:
            pieces.extend(re.split(r"[,;\n]", str(item)))

    tags: list[str] = []
    seen: set[str] = set()
    for piece in pieces:
        tag = " ".join(piece.split()).lstrip("#").strip()
        if not tag:
            continue
        key = tag.casefold()
        if key in seen:
            continue
        seen.add(key)
        tags.append(tag)
    return tags


@dataclass
class Snippet:
    """Un snippet de comando."""

    id: str
    command: str
    description: str = ""
    tags: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)


class Store:
    """Lectura y escritura del fichero JSON de snippets."""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = Path(path) if path is not None else default_store_path()

    # -- lectura ---------------------------------------------------------

    def all(self) -> list[Snippet]:
        """Devuelve todos los snippets; si el fichero no existe, lista vacía."""
        if not self.path.exists():
            return []

        try:
            raw_text = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise StoreError(f"No se pudo leer «{self.path}»: {exc}") from exc

        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise StoreError(
                f"El fichero «{self.path}» no contiene JSON válido "
                f"(línea {exc.lineno}, columna {exc.colno})."
            ) from exc

        if not isinstance(payload, dict):
            raise StoreError(f"El fichero «{self.path}» tiene un formato inesperado.")

        version = payload.get("version")
        if version not in (None, SCHEMA_VERSION):
            raise StoreError(
                f"La versión {version!r} de «{self.path}» no está soportada."
            )

        raw_snippets = payload.get("snippets")
        if not isinstance(raw_snippets, list):
            raise StoreError(
                f"El fichero «{self.path}» no contiene una lista «snippets»."
            )

        snippets: list[Snippet] = []
        seen_ids: set[str] = set()
        for index, raw in enumerate(raw_snippets, start=1):
            snippet = self._parse_snippet(raw, index)
            if snippet.id in seen_ids:
                raise StoreError(
                    f"El id «{snippet.id}» aparece repetido en «{self.path}»."
                )
            seen_ids.add(snippet.id)
            snippets.append(snippet)

        return snippets

    def _parse_snippet(self, raw: object, index: int) -> Snippet:
        where = f"el snippet #{index} de «{self.path}»"

        if not isinstance(raw, dict):
            raise StoreError(f"Se esperaba un objeto en {where}.")

        snippet_id = raw.get("id")
        command = raw.get("command")
        description = raw.get("description", "")
        tags = raw.get("tags", [])
        created_at = raw.get("created_at")
        updated_at = raw.get("updated_at")

        if not isinstance(snippet_id, str) or not snippet_id:
            raise StoreError(f"Falta un id válido en {where}.")
        if not isinstance(command, str):
            raise StoreError(f"Falta un comando válido en {where}.")
        if not isinstance(description, str):
            raise StoreError(f"La descripción de {where} no es texto.")
        if not isinstance(tags, list) or not all(
            isinstance(tag, str) for tag in tags
        ):
            raise StoreError(f"Las etiquetas de {where} deben ser una lista de textos.")

        return Snippet(
            id=snippet_id,
            command=command,
            description=description,
            tags=list(tags),
            created_at=created_at if isinstance(created_at, str) else now_iso(),
            updated_at=updated_at if isinstance(updated_at, str) else now_iso(),
        )

    # -- escritura -------------------------------------------------------

    def _save(self, snippets: list[Snippet]) -> None:
        payload = {
            "version": SCHEMA_VERSION,
            "snippets": [asdict(snippet) for snippet in snippets],
        }
        parent = self.path.parent
        temp_path: str | None = None

        try:
            parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, temp_path = tempfile.mkstemp(
                prefix=".snippets-", suffix=".tmp", dir=str(parent)
            )
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            # mkstemp ya crea con 0600, pero lo dejamos explícito por claridad:
            # los snippets pueden contener tokens o rutas privadas.
            os.chmod(temp_path, 0o600)
            os.replace(temp_path, self.path)
            temp_path = None
        except OSError as exc:
            raise StoreError(f"No se pudo guardar «{self.path}»: {exc}") from exc
        finally:
            if temp_path is not None:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass

    def _resolve(self, snippets: list[Snippet], prefix: str) -> Snippet:
        needle = prefix.strip().casefold()
        if not needle:
            raise SnippetNotFound(prefix)

        matches = [
            snippet for snippet in snippets if snippet.id.casefold().startswith(needle)
        ]
        if not matches:
            raise SnippetNotFound(prefix)
        if len(matches) > 1:
            raise AmbiguousSnippet(prefix, matches)
        return matches[0]

    def _new_id(self, existing: list[Snippet]) -> str:
        used = {snippet.id for snippet in existing}
        for _ in range(100):
            candidate = secrets.token_hex(3)
            if candidate not in used:
                return candidate
        # En la práctica es imposible, pero no dejamos un bucle infinito.
        raise StoreError("No se pudo generar un id único para el snippet.")

    def add(
        self,
        command: str,
        description: str = "",
        tags: str | Iterable[str] | None = None,
    ) -> Snippet:
        """Crea y guarda un snippet nuevo."""
        clean_command = normalize_command(command)
        if not clean_command.strip():
            raise StoreError("El comando no puede estar vacío.")

        snippets = self.all()
        timestamp = now_iso()
        snippet = Snippet(
            id=self._new_id(snippets),
            command=clean_command,
            description=" ".join(description.split()),
            tags=normalize_tags(tags or []),
            created_at=timestamp,
            updated_at=timestamp,
        )
        snippets.append(snippet)
        self._save(snippets)
        return snippet

    def get(self, snippet_id: str) -> Snippet:
        """Busca un snippet por id completo o por prefijo único."""
        return self._resolve(self.all(), snippet_id)

    def update(
        self,
        snippet_id: str,
        command: str,
        description: str = "",
        tags: str | Iterable[str] | None = None,
    ) -> Snippet:
        """Actualiza un snippet existente, identificado por id o prefijo único."""
        clean_command = normalize_command(command)
        if not clean_command.strip():
            raise StoreError("El comando no puede estar vacío.")

        snippets = self.all()
        current = self._resolve(snippets, snippet_id)
        updated = replace(
            current,
            command=clean_command,
            description=" ".join(description.split()),
            tags=normalize_tags(tags or []),
            updated_at=now_iso(),
        )
        snippets[snippets.index(current)] = updated
        self._save(snippets)
        return updated

    def remove(self, snippet_id: str) -> Snippet:
        """Elimina un snippet identificado por id o prefijo único."""
        snippets = self.all()
        current = self._resolve(snippets, snippet_id)
        snippets.remove(current)
        self._save(snippets)
        return current
