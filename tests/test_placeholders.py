import unittest

from snip.placeholders import Placeholder, parse_placeholders, render_template


class PlaceholderTests(unittest.TestCase):
    def test_no_placeholders(self):
        self.assertEqual(parse_placeholders("git status"), [])

    def test_parses_in_order_and_deduplicates(self):
        template = (
            "git checkout {{rama}} && git merge origin/{{ rama }} "
            "&& echo {{mensaje}}"
        )
        self.assertEqual(
            parse_placeholders(template),
            [Placeholder("rama"), Placeholder("mensaje")],
        )

    def test_defaults(self):
        template = "docker logs -f {{servicio:web}} --since {{desde:hace 1 hora}}"
        self.assertEqual(
            parse_placeholders(template),
            [
                Placeholder("servicio", "web"),
                Placeholder("desde", "hace 1 hora"),
            ],
        )

    def test_first_occurrence_defines_default(self):
        placeholders = parse_placeholders("{{x}} {{x:valor}}")
        self.assertEqual(placeholders, [Placeholder("x", None)])

    def test_empty_and_complex_defaults(self):
        placeholders = parse_placeholders(
            "a={{a:}} b={{b:http://localhost:8080}} c={{ c :  con espacios  }}"
        )
        self.assertEqual(
            placeholders,
            [
                Placeholder("a", ""),
                Placeholder("b", "http://localhost:8080"),
                Placeholder("c", "con espacios"),
            ],
        )

    def test_invalid_placeholders_are_left_alone(self):
        template = "{{1malo}} {{con espacio}} {{}} {{sin_cerrar"
        self.assertEqual(parse_placeholders(template), [])

    def test_render_replaces_all_occurrences(self):
        template = "cp {{origen}} {{destino}} && echo {{origen}}"
        result = render_template(template, {"origen": "a.txt", "destino": "b.txt"})
        self.assertEqual(result, "cp a.txt b.txt && echo a.txt")

    def test_render_uses_defaults_only_when_provided_by_caller(self):
        template = "echo {{a}} {{b:defecto}}"
        self.assertEqual(
            render_template(template, {"a": "hola", "b": "defecto"}),
            "echo hola defecto",
        )
        # render_template no inventa valores: lo que no está en values se queda.
        self.assertEqual(
            render_template(template, {"a": "hola"}),
            "echo hola {{b:defecto}}",
        )

    def test_render_does_not_rescan_inserted_values(self):
        template = "echo {{a}}"
        self.assertEqual(
            render_template(template, {"a": "{{b}}", "b": "NO"}),
            "echo {{b}}",
        )

    def test_values_with_shell_characters_are_inserted_literally(self):
        template = 'echo "{{mensaje}}"'
        self.assertEqual(
            render_template(template, {"mensaje": 'hola $USER `id` "mundo"'}),
            'echo "hola $USER `id` "mundo""',
        )


if __name__ == "__main__":
    unittest.main()
