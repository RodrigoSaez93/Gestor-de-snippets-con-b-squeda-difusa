"""Búsqueda difusa ("fuzzy") implementada a mano, sin dependencias externas.

============================================================================
LA IDEA
============================================================================
Queremos que la consulta ``"gl"`` encuentre ``"git log --oneline"`` y que
``"configuracion"`` encuentre ``"Configuración de red"``. Para ello:

1. **Normalizamos** mayúsculas y acentos. Cada carácter se descompone con
   Unicode (NFD), se le quitan las marcas diacríticas y se pasa a minúsculas.
   Así ``"Á"`` y ``"a"`` son el mismo carácter para buscar, aunque el texto
   original se siga mostrando tal cual.

2. **Dividimos la consulta en tokens** por espacios. Cada token debe poder
   encontrarse en *algún* campo del snippet (comando, etiquetas o
   descripción), pero tokens distintos pueden vivir en campos distintos:
   ``"docker logs"`` puede casar ``docker`` en el comando y ``logs`` en una
   etiqueta. Todos los tokens son obligatorios.

3. **Un token casa con un campo si es una subsecuencia**: los caracteres del
   token aparecen en el mismo orden dentro del campo, no necesariamente
   seguidos. ``"glog"`` casa con ``"git log"`` usando la g de "git" y luego
   "log". Si no es subsecuencia, no hay coincidencia.

4. Entre todas las formas de alinear un token con un campo, elegimos la de
   **mayor puntuación**. La puntuación premia lo que hace legible una
   coincidencia y penaliza lo que la hace dispersa:

   * +10 por cada carácter casado.
   * +12 si el carácter casado empieza una palabra (inicio del texto, después
     de un separador como espacio, ``/``, ``-``, ``_``, ``.``, ``:``, o al
     inicio de una mayúscula intermedia estilo camelCase).
   * +18 adicionales si el carácter casa justo después del carácter anterior
     del token (coincidencia consecutiva). Esto hace que una subcadena
     contigua gane normalmente a letras sueltas repartidas por el texto.
   * -2 por cada carácter del campo que se salta entre dos caracteres del
     token.
   * -1 por cada carácter saltado antes del primer carácter del token; así,
     a igualdad de coincidencia, preferimos las que aparecen antes.

5. La puntuación de cada campo se multiplica por un peso (comando 1.0,
   etiquetas 0.95, descripción 0.8) y, para cada token, nos quedamos con el
   mejor campo. La puntuación final del snippet es la suma de sus tokens.
   Ordenamos de mayor a menor puntuación; a igualdad, se conserva el orden
   original (ordenación estable de Python).

============================================================================
CÓMO SE CALCULA LA MEJOR ALINEACIÓN (PROGRAMACIÓN DINÁMICA)
============================================================================
Un algoritmo voraz ("coge la primera coincidencia") da resultados malos:
para ``"abc"`` en ``"a-b-abc"`` empezaría en la primera ``a`` y se perdería
la palabra ``abc`` del final. Por eso usamos programación dinámica.

Sea ``T`` el token (longitud ``m``) y ``C`` el campo normalizado (longitud
``n``). Definimos::

    dp[k][j] = mejor puntuación de casar T[0..k] de forma que T[k] se case
               exactamente con C[j].

Para ``k = 0``::

    dp[0][j] = base[j] - LEADING_GAP_PENALTY * j      si T[0] == C[j]
               (imposible)                            en otro caso

donde ``base[j] = MATCH_SCORE + BOUNDARY_BONUS`` si ``j`` es inicio de
palabra, o solo ``MATCH_SCORE`` si no.

Para ``k > 0``, si ``T[k] == C[j]``, el carácter anterior ``T[k-1]`` pudo
casarse en una posición ``i < j``:

* Si ``i == j - 1``, los dos caracteres son consecutivos::

      dp[k-1][j-1] + CONSECUTIVE_BONUS

* Si ``i <= j - 2``, entre ambos se saltó ``j - i - 1`` caracteres::

      dp[k-1][i] - GAP_PENALTY * (j - i - 1)
    = (dp[k-1][i] + GAP_PENALTY * i) - GAP_PENALTY * (j - 1)

  El primer término entre paréntesis ya no depende de ``j``. Basta con
  mantener el **máximo prefijo** de ``dp[k-1][i] + GAP_PENALTY * i`` para
  ``i <= j - 2`` mientras recorremos ``j`` de izquierda a derecha. Así cada
  fila de la tabla se calcula en O(n) en vez de O(n²), y el token completo
  cuesta O(m·n) por campo.

La respuesta para el token es ``max_j dp[m-1][j]``. No penalizamos los
caracteres sobrantes del final del campo: que sobre texto detrás de la
coincidencia no la hace peor.

Referencias de la implementación: ``fuzzy_token_score`` (la tabla anterior)
y ``FuzzyIndex.search`` (normalización, tokens, pesos y ordenación).
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Iterable, Sequence

from .store import Snippet

# ---------------------------------------------------------------------------
# Constantes de puntuación. Están juntas y documentadas para poder ajustarlas
# sin tocar la lógica de la programación dinámica.
# ---------------------------------------------------------------------------
MATCH_SCORE = 10.0
CONSECUTIVE_BONUS = 18.0
BOUNDARY_BONUS = 12.0
GAP_PENALTY = 2.0
LEADING_GAP_PENALTY = 1.0

# Pesos por campo: el comando manda, las etiquetas son casi igual de
# importantes para filtrar y la descripción ayuda a encontrar por intención.
COMMAND_WEIGHT = 1.0
TAGS_WEIGHT = 0.95
DESCRIPTION_WEIGHT = 0.8

_NEG_INF = float("-inf")


def fold_char(ch: str) -> str:
    """Normaliza un carácter para buscar: quita acentos y pasa a minúsculas.

    ``"Á"`` -> ``"a"``, ``"ñ"`` -> ``"n"``, ``"Ü"`` -> ``"u"``. Algunos
    caracteres pueden convertirse en varios (``"ß"`` -> ``"ss"``) o en
    ninguno (una marca combinante suelta); quien llama se encarga de ello.
    """
    decomposed = unicodedata.normalize("NFD", ch)
    without_marks = "".join(
        part for part in decomposed if unicodedata.category(part) != "Mn"
    )
    return without_marks.casefold()


def fold_text(text: str) -> str:
    """Aplica ``fold_char`` a todo el texto."""
    return "".join(fold_char(ch) for ch in text)


@dataclass(frozen=True)
class PreparedText:
    """Texto normalizado junto a qué posiciones empiezan una palabra.

    ``chars`` es el texto plegado (minúsculas, sin acentos) y ``boundaries``
    tiene la misma longitud: ``boundaries[j]`` es ``True`` si ``chars[j]``
    es el primer carácter de una palabra en el texto original.
    """

    chars: str
    boundaries: tuple[bool, ...]


def prepare_text(text: str) -> PreparedText:
    """Normaliza ``text`` y calcula sus límites de palabra.

    Los límites se calculan sobre el texto ORIGINAL antes de plegarlo:
    - el primer carácter alfanumérico del texto es límite;
    - un carácter alfanumérico que va después de algo que no es alfanumérico
      (espacio, ``/``, ``-``, ``_``, ``.``, etc.) es límite;
    - una mayúscula precedida de una minúscula también es límite, para que
      ``"getValue"`` se pueda encontrar como ``"gv"``.
    """
    chars: list[str] = []
    boundaries: list[bool] = []
    previous = ""

    for ch in text:
        folded = fold_char(ch)
        if not folded:
            # Marca combinante suelta: no ocupa posición en el texto plegado.
            continue

        is_alnum = ch.isalnum()
        starts_word = (
            not previous
            or (not previous.isalnum() and is_alnum)
            or (ch.isupper() and previous.islower())
        )

        for offset, folded_ch in enumerate(folded):
            chars.append(folded_ch)
            boundaries.append(offset == 0 and is_alnum and starts_word)

        previous = ch

    return PreparedText("".join(chars), tuple(boundaries))


def query_tokens(query: str) -> list[str]:
    """Pliega la consulta y la parte en tokens por espacios."""
    return fold_text(query).split()


def fuzzy_token_score(prepared: PreparedText, token: str) -> float | None:
    """Puntúa la mejor alineación de ``token`` dentro de ``prepared``.

    ``token`` debe venir ya plegado (ver ``query_tokens``). Devuelve ``None``
    si el token no es una subsecuencia del texto. La recurrencia y la
    optimización del máximo prefijo están explicadas en el docstring del
    módulo; aquí simplemente se traducen a listas de puntuaciones.
    """
    if not token:
        return None

    chars = prepared.chars
    boundaries = prepared.boundaries
    n = len(chars)
    m = len(token)
    if m > n:
        return None

    base = [
        MATCH_SCORE + (BOUNDARY_BONUS if at_boundary else 0.0)
        for at_boundary in boundaries
    ]

    # Fila k = 0: casar el primer carácter del token en cada posición j.
    prev = [_NEG_INF] * n
    first = token[0]
    for j, candidate_ch in enumerate(chars):
        if candidate_ch == first:
            prev[j] = base[j] - LEADING_GAP_PENALTY * j

    if max(prev) == _NEG_INF:
        return None

    # Filas k = 1 .. m-1.
    for token_ch in token[1:]:
        cur = [_NEG_INF] * n
        # Mejor valor de (prev[i] + GAP_PENALTY * i) para i <= j - 2.
        prefix_best = _NEG_INF
        reachable = False

        for j in range(n):
            i = j - 2
            if i >= 0 and prev[i] != _NEG_INF:
                candidate = prev[i] + GAP_PENALTY * i
                if candidate > prefix_best:
                    prefix_best = candidate

            if chars[j] != token_ch:
                continue

            best = _NEG_INF

            # Transición consecutiva: el carácter anterior casó en j - 1.
            if j > 0 and prev[j - 1] != _NEG_INF:
                best = prev[j - 1] + CONSECUTIVE_BONUS

            # Transición con hueco: el carácter anterior casó en i <= j - 2.
            if prefix_best != _NEG_INF:
                with_gap = prefix_best - GAP_PENALTY * (j - 1)
                if with_gap > best:
                    best = with_gap

            if best != _NEG_INF:
                cur[j] = best + base[j]
                reachable = True

        if not reachable:
            return None
        prev = cur

    result = max(prev)
    return None if result == _NEG_INF else result


@dataclass(frozen=True)
class SearchResult:
    """Un snippet encontrado y su puntuación difusa."""

    score: float
    snippet: Snippet


@dataclass(frozen=True)
class _PreparedSnippet:
    snippet: Snippet
    fields: tuple[tuple[float, PreparedText], ...]


class FuzzyIndex:
    """Índice de snippets preparado para buscar muchas veces.

    La normalización de cada campo se hace una sola vez al construir el
    índice; cada pulsación de tecla en el selector solo ejecuta las tablas
    de programación dinámica sobre los tokens de la consulta.
    """

    def __init__(self, snippets: Iterable[Snippet]) -> None:
        self._entries: list[_PreparedSnippet] = []
        for snippet in snippets:
            self._entries.append(
                _PreparedSnippet(
                    snippet=snippet,
                    fields=(
                        (COMMAND_WEIGHT, prepare_text(snippet.command)),
                        (TAGS_WEIGHT, prepare_text(" ".join(snippet.tags))),
                        (
                            DESCRIPTION_WEIGHT,
                            prepare_text(snippet.description),
                        ),
                    ),
                )
            )

    def __len__(self) -> int:
        return len(self._entries)

    def search(self, query: str) -> list[SearchResult]:
        """Devuelve los snippets que casan con ``query``, mejor puntuados antes.

        Sin consulta (o solo espacios) se devuelven todos en su orden original.
        """
        tokens = query_tokens(query)

        if not tokens:
            return [SearchResult(0.0, entry.snippet) for entry in self._entries]

        results: list[SearchResult] = []

        for entry in self._entries:
            total = 0.0
            matches_all_tokens = True

            for token in tokens:
                best_for_token: float | None = None

                for weight, prepared in entry.fields:
                    raw_score = fuzzy_token_score(prepared, token)
                    if raw_score is None:
                        continue
                    weighted = raw_score * weight
                    if best_for_token is None or weighted > best_for_token:
                        best_for_token = weighted

                if best_for_token is None:
                    matches_all_tokens = False
                    break

                total += best_for_token

            if matches_all_tokens:
                results.append(SearchResult(total, entry.snippet))

        # Python ordena de forma estable: los empates conservan el orden de
        # inserción en el almacén.
        results.sort(key=lambda result: -result.score)
        return results


def fuzzy_search(snippets: Sequence[Snippet], query: str) -> list[SearchResult]:
    """Atajo de una sola búsqueda para tests o usos puntuales."""
    return FuzzyIndex(snippets).search(query)
