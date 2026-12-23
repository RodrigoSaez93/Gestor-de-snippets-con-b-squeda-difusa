import random
import unittest

from snip.fuzzy import (
    BOUNDARY_BONUS,
    CONSECUTIVE_BONUS,
    GAP_PENALTY,
    LEADING_GAP_PENALTY,
    MATCH_SCORE,
    FuzzyIndex,
    fuzzy_token_score,
    prepare_text,
)
from snip.store import Snippet


def _snippet(command, description="", tags=()):
    return Snippet(
        id="test",
        command=command,
        description=description,
        tags=list(tags),
    )


def _brute_force_token_score(prepared, token):
    """Implementación de referencia O(m*n^2), escrita directamente desde la
    definición de dp[k][j], para comprobar que la versión optimizada con el
    máximo prefijo da exactamente el mismo resultado."""
    chars = prepared.chars
    n = len(chars)
    m = len(token)
    if not token or m > n:
        return None

    base = [
        MATCH_SCORE + (BOUNDARY_BONUS if boundary else 0.0)
        for boundary in prepared.boundaries
    ]
    neg_inf = float("-inf")
    dp = [[neg_inf] * n for _ in range(m)]

    for j in range(n):
        if chars[j] == token[0]:
            dp[0][j] = base[j] - LEADING_GAP_PENALTY * j

    for k in range(1, m):
        for j in range(n):
            if chars[j] != token[k]:
                continue
            best = neg_inf
            for i in range(j):
                if dp[k - 1][i] == neg_inf:
                    continue
                if i == j - 1:
                    candidate = dp[k - 1][i] + CONSECUTIVE_BONUS
                else:
                    skipped = j - i - 1
                    candidate = dp[k - 1][i] - GAP_PENALTY * skipped
                if candidate > best:
                    best = candidate
            if best != neg_inf:
                dp[k][j] = best + base[j]

    result = max(dp[m - 1])
    return None if result == neg_inf else result


class FuzzySearchTests(unittest.TestCase):
    def _commands(self, query, snippets):
        index = FuzzyIndex(snippets)
        return [result.snippet.command for result in index.search(query)]

    def test_empty_query_returns_all_in_original_order(self):
        snippets = [
            _snippet("uno"),
            _snippet("dos"),
            _snippet("tres"),
        ]
        results = FuzzyIndex(snippets).search("   ")
        self.assertEqual([r.snippet.command for r in results], ["uno", "dos", "tres"])
        self.assertTrue(all(r.score == 0.0 for r in results))

    def test_subsequence_and_ranking_by_quality(self):
        snippets = [
            _snippet("blog"),
            _snippet("docker logs -f web"),
            _snippet("git log --oneline"),
            _snippet("log"),
        ]
        index = FuzzyIndex(snippets)
        results = index.search("log")
        self.assertEqual(
            [r.snippet.command for r in results],
            ["log", "git log --oneline", "docker logs -f web", "blog"],
        )
        scores = [r.score for r in results]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_badly_ordered_query_does_not_match(self):
        # La búsqueda difusa es de subsecuencia, no corrige el orden.
        self.assertEqual(FuzzyIndex([_snippet("git status")]).search("gti"), [])

    def test_gaps_are_penalized_against_contiguous_matches(self):
        index = FuzzyIndex([_snippet("a-b-c"), _snippet("foo abc"), _snippet("xcabc")])
        results = index.search("abc")
        self.assertEqual(results[0].snippet.command, "foo abc")
        self.assertEqual(results[-1].snippet.command, "a-b-c")

    def test_boundary_and_consecutive_bonuses(self):
        index = FuzzyIndex([_snippet("google"), _snippet("git log")])
        results = index.search("gl")
        self.assertEqual(results[0].snippet.command, "git log")

    def test_camel_case_boundary(self):
        prepared = prepare_text("getValue")
        # g y V son inicios de palabra; la consulta "gv" los encuentra juntos.
        self.assertTrue(prepared.boundaries[0])
        self.assertTrue(prepared.boundaries[3])
        self.assertIsNotNone(fuzzy_token_score(prepared, "gv"))
        # "gv" (dos límites de palabra) puntúa mejor que "ga" (la "a" está en
        # medio de "Value" y además hay más hueco).
        self.assertGreater(
            fuzzy_token_score(prepared, "gv"),
            fuzzy_token_score(prepared, "ga"),
        )

    def test_accent_and_case_folding(self):
        snippets = [
            _snippet("echo Configuración de red"),
            _snippet("echo configuracion de red"),
            _snippet("echo otra cosa"),
        ]
        commands = self._commands("CONFIGURACION", snippets)
        self.assertEqual(
            sorted(commands),
            ["echo Configuración de red", "echo configuracion de red"],
        )
        index = FuzzyIndex([_snippet("ping Ramón")])
        self.assertEqual(index.search("ramon")[0].snippet.command, "ping Ramón")

    def test_tokens_can_match_different_fields_and_all_are_required(self):
        target = _snippet(
            "docker compose logs -f web",
            description="Sigue los logs de un servicio",
            tags=["docker", "logs"],
        )
        other = _snippet("git status", description="Estado del repo", tags=["git"])
        index = FuzzyIndex([target, other])

        self.assertEqual(
            [r.snippet for r in index.search("docker logs")], [target]
        )
        # El orden de los tokens no importa.
        self.assertEqual(
            [r.snippet for r in index.search("logs docker")], [target]
        )
        # Un token puede ir en la descripción y otro en el comando.
        self.assertEqual(
            [r.snippet for r in index.search("compose servicio")], [target]
        )
        # Si un token no casa en ningún campo, el snippet no aparece.
        self.assertEqual(index.search("docker kubernetes"), [])

    def test_search_in_description_and_tags(self):
        by_tag = _snippet("echo hola", tags=["saludo"])
        by_description = _snippet("printf hola", description="Muestra un saludo")
        index = FuzzyIndex([_snippet("ls -la"), by_tag, by_description])
        results = index.search("saludo")
        self.assertEqual(
            {r.snippet.command for r in results},
            {"echo hola", "printf hola"},
        )

    def test_field_weights_rank_command_over_tags_over_description(self):
        command_match = _snippet("git status")
        tag_match = _snippet("echo hola", tags=["git"])
        description_match = _snippet("echo adios", description="usa git")
        index = FuzzyIndex([description_match, tag_match, command_match])
        results = index.search("git")
        self.assertEqual(
            [r.snippet for r in results],
            [command_match, tag_match, description_match],
        )

    def test_ties_keep_original_order(self):
        first = _snippet("git status")
        second = _snippet("git status")
        results = FuzzyIndex([first, second]).search("git")
        self.assertEqual([r.snippet for r in results], [first, second])
        self.assertEqual(results[0].score, results[1].score)

    def test_multiline_command_can_match_across_lines(self):
        snippet = _snippet("git add .\ngit commit -m {{mensaje:update}}")
        results = FuzzyIndex([snippet]).search("commit mensaje")
        self.assertEqual([r.snippet for r in results], [snippet])

    def test_empty_candidate_and_too_long_token(self):
        prepared = prepare_text("")
        self.assertIsNone(fuzzy_token_score(prepared, "a"))
        self.assertIsNone(fuzzy_token_score(prepare_text("abc"), "abcd"))

    def test_optimized_dp_matches_brute_force_on_random_inputs(self):
        rng = random.Random(20261223)
        alphabet = "abcde -_/x"
        for _ in range(400):
            candidate = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 12)))
            token = "".join(rng.choice("abcdex") for _ in range(rng.randint(1, 4)))
            prepared = prepare_text(candidate)
            optimized = fuzzy_token_score(prepared, token)
            reference = _brute_force_token_score(prepared, token)
            if reference is None:
                self.assertIsNone(optimized, (candidate, token))
            else:
                self.assertIsNotNone(optimized, (candidate, token))
                self.assertAlmostEqual(optimized, reference, places=9, msg=(candidate, token))


if __name__ == "__main__":
    unittest.main()
