import re
import unittest

from snip.fuzzy import FuzzyIndex
from snip.selector import _layout_for, _render_lines, _visible_query
from snip.store import Snippet
from snip.terminal import Style
from snip.util import display_width

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _plain(text):
    return ANSI_RE.sub("", text)


def _snippets(count):
    snippets = []
    for index in range(count):
        command = f"comando-{index} --opcion valor{index}"
        if index % 3 == 0:
            command = f"comando-{index} --opcion " + "{{valor" + f"{index}:defecto" + "}}"
        snippets.append(
            Snippet(
                id=f"{index:06x}",
                command=command,
                description=f"Descripción larga del comando número {index} " + "x" * 40,
                tags=["git", "docker", f"tag{index}"],
            )
        )
    return snippets


class LayoutTests(unittest.TestCase):
    def _render(self, *, rows, columns, query="", cursor=None, selected=0, top=0, count=9):
        snippets = _snippets(count)
        index = FuzzyIndex(snippets)
        matches = index.search(query)
        if cursor is None:
            cursor = len(query)
        style = Style(enabled=False)
        lines, cursor_position, new_top = _render_lines(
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
        return lines, cursor_position, new_top, matches

    def test_layout_partitions_rows_exactly(self):
        for rows in (8, 10, 13, 14, 17, 18, 25, 26, 40):
            layout = _layout_for(rows)
            total = 4 + layout.list_height + layout.preview_block
            self.assertEqual(total, rows, rows)

    def test_all_sizes_fit_and_have_exact_row_count(self):
        for columns in (20, 32, 40, 80, 120):
            for rows in (8, 12, 14, 18, 26, 40):
                with self.subTest(columns=columns, rows=rows):
                    lines, cursor_position, _, _ = self._render(
                        columns=columns, rows=rows, selected=8
                    )
                    self.assertEqual(len(lines), rows)
                    for line in lines:
                        self.assertLessEqual(
                            display_width(_plain(line)),
                            columns,
                            repr(line),
                        )
                    cursor_row, cursor_column = cursor_position
                    self.assertEqual(cursor_row, 2)
                    self.assertGreaterEqual(cursor_column, 1)
                    self.assertLessEqual(cursor_column, columns)

    def test_long_query_scrolls_and_cursor_stays_visible(self):
        query = "abcdefghijklmnopqrstuvwxyz-0123456789-ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        for columns in (20, 40, 80):
            with self.subTest(columns=columns):
                lines, cursor_position, _, _ = self._render(
                    columns=columns, rows=24, query=query, cursor=len(query)
                )
                self.assertLessEqual(
                    display_width(_plain(lines[1])), columns
                )
                self.assertEqual(
                    cursor_position[1], 3 + min(display_width(query), columns - 3)
                )
                _, column_mid = _visible_query(query, 10, columns - 3)
                self.assertLessEqual(column_mid, columns - 3)

    def test_wide_characters_do_not_overflow(self):
        query = "配置命令" * 10
        lines, cursor_position, _, _ = self._render(
            columns=20, rows=24, query=query, cursor=len(query)
        )
        for line in lines:
            self.assertLessEqual(display_width(_plain(line)), 20)
        self.assertLessEqual(cursor_position[1], 20)

    def test_tabs_and_control_sequences_are_sanitized_for_display(self):
        snippet = Snippet(
            id="abc123",
            command="echo\t\x1b[31mrojo\x1b[0m",
            description="desc\tcon\ttabuladores",
            tags=["a\tb"],
        )
        index = FuzzyIndex([snippet])
        lines, _, _ = _render_lines(
            style=Style(enabled=False),
            index=index,
            query="",
            cursor=0,
            matches=index.search(""),
            selected=0,
            top=0,
            columns=30,
            rows=24,
        )
        joined = "\n".join(lines)
        # Los ESC del comando no llegan a la interfaz (solo estarían si el
        # estilo estuviera activo, y aquí está desactivado).
        self.assertNotIn("\x1b", joined)
        self.assertNotIn("\t", joined)
        for line in lines:
            self.assertLessEqual(display_width(line), 30)

    def test_top_scrolls_to_keep_selection_visible(self):
        # rows=24 -> 7 elementos visibles; el 8º (índice 7) exige desplazar.
        lines, _, new_top, _ = self._render(columns=80, rows=24, selected=7, top=0)
        self.assertEqual(new_top, 1)
        self.assertIn("comando-7", "\n".join(lines))

        # Al volver al principio, top vuelve a 0.
        _, _, new_top, _ = self._render(columns=80, rows=24, selected=0, top=5)
        self.assertEqual(new_top, 0)

    def test_no_matches_message(self):
        lines, _, new_top, matches = self._render(
            columns=60, rows=24, query="zzzzzz"
        )
        self.assertEqual(matches, [])
        self.assertEqual(new_top, 0)
        joined = "\n".join(lines)
        self.assertIn("Sin coincidencias.", joined)

    def test_preview_only_when_rows_allow_it(self):
        lines_small, _, _, _ = self._render(columns=60, rows=12)
        lines_large, _, _, _ = self._render(columns=60, rows=24)
        # rows=12 no tiene vista previa; rows=24 sí (separador + contenido).
        self.assertEqual(lines_small[-1], "↑↓ mover · Enter elegir · Esc cancelar")
        self.assertIn("Descripción larga", lines_large[-5])
        self.assertIn("comando-0", lines_large[-6])


if __name__ == "__main__":
    unittest.main()
