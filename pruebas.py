import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import traductor


class FakeTranslator:
    def translate(self, text, *, warband=False):
        return text if not text.strip() else "ES: " + text


class TranslatorTests(unittest.TestCase):
    def test_keyvalue_preserves_keys_and_tokens(self):
        source = "title=Start game\ndescription=<b>Hello, commander</b> [player]\\nTurn 1/nReady\n// comment\n"
        result = traductor.translate_line_file(source, FakeTranslator(), "keyvalue")
        traductor.validate_keyvalue(source, result)
        self.assertIn("title=ES: Start game", result)
        self.assertIn("Hello, commander", result)
        self.assertIn("\\n", result)
        self.assertIn("/n", result)
        self.assertIn("// comment", result)

    def test_csv_preserves_commas_inside_quoted_cells(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "texts.csv"
            path.write_text('key,text\ngreeting,"Hello, commander | captain"\n', encoding="utf-8")
            result = traductor.translate_table(path, FakeTranslator(), False)
            rows = list(__import__("csv").reader(result.splitlines()))
            self.assertEqual(rows[1][0], "greeting")
            self.assertEqual(rows[1][1], "ES: Hello, commander | captain")

    def test_warband_exports_headerless_csv_with_original_structure(self):
        original = (
            '# comentario | sin traducir\r\n'
            'dlga_demo:next.1|  "Hello, {playername}" ^^ {reg3?{s0}:sir} | {reg1}  \r\n'
            '\r\n'
            'str_empty|\r\n'
            'qstr_Demo,_Text|Town'
        )
        expected = original.replace('"Hello,', '«Hola,').replace('name}"', 'name}»').replace('|Town', '|Ciudad')
        translator = traductor.GoogleTranslator("en", "es", 0, [])

        def translate_request(request, timeout):
            query = traductor.urllib.parse.parse_qs(traductor.urllib.parse.urlsplit(request.full_url).query)
            masked = query["q"][0]
            self.assertNotRegex(masked, r"[{}^|]")
            translated = masked.replace('"Hello,', '«Hola,').replace('"', '»').replace("Town", "Ciudad")
            response = unittest.mock.MagicMock()
            response.__enter__.return_value.read.return_value = json.dumps([[[translated]]]).encode()
            return response

        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "dialogs.csv"
            destination = source.parent / "es" / source.name
            source.write_bytes(original.encode("utf-8-sig"))
            with patch.object(traductor.urllib.request, "urlopen", side_effect=translate_request) as request:
                traductor.translate_file(source, destination, translator, translate_first_column=True)
            self.assertEqual(request.call_count, 2)
            self.assertEqual(destination.read_bytes(), expected.encode("utf-8"))
            self.assertEqual(source.read_bytes(), original.encode("utf-8-sig"))

    def test_warband_rejects_a_damaged_marker_before_writing(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "ui.csv"
            destination = source.parent / "es" / source.name
            source.write_text("ui_demo|Hello {s0}\n", encoding="utf-8")
            with patch.object(FakeTranslator, "translate", return_value="Hola") as translate:
                with self.assertRaisesRegex(ValueError, "línea 1"):
                    traductor.translate_file(source, destination, FakeTranslator())
            translate.assert_called_once_with("Hello {s0}", warband=True)
            self.assertFalse(destination.exists())

    def test_json_preserves_property_names(self):
        value = {"title": "Start", "count": 2, "items": ["One"]}
        result = traductor.translate_json_value(value, FakeTranslator())
        self.assertEqual(result["title"], "ES: Start")
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["items"][0], "ES: One")

    def test_folder_structure_is_replicated(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            output = root / "output"
            (source / "nested").mkdir(parents=True)
            (source / "nested" / "text.txt").write_text("key=Hello\n", encoding="utf-8")
            original_class = traductor.GoogleTranslator
            try:
                traductor.GoogleTranslator = lambda *_args, **_kwargs: FakeTranslator()
                completed, skipped = traductor.run_translation(
                    source, output, "en", "es", None, 0, True, False, False, lambda _text: None
                )
            finally:
                traductor.GoogleTranslator = original_class
            self.assertEqual((completed, skipped), (1, 0))
            self.assertTrue((output / "nested" / "text.txt").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
