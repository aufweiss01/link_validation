"""
test_check_links.py - Automatisierte Tests fuer check_links.py.

Nutzt ausschliesslich die Standardbibliothek (unittest, unittest.mock) -
keine externe Abhaengigkeit (z.B. "responses"), analog zur Entscheidung
bei Modul C, keine externen Python-Pakete zu verwenden. HTTP-Aufrufe
werden gemockt: deterministisch, kein Netzwerkzugriff.

Reale Netzwerk-Mechanik (Timeout-Verhalten, SSL, Redirects) wird bewusst
NICHT hier automatisiert getestet, sondern einmalig manuell waehrend der
Entwicklung gegen echte URLs geprueft (siehe tests/manueller_livetest/
und modul_d_struktur.md).

Ausfuehren (aus dem Repo-Wurzelverzeichnis von link_validation):
  python -m unittest tests/test_check_links.py -v
"""

import socket
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(
    0,
    str(Path(__file__).resolve().parent.parent / ".github" / "actions" / "validate")
)
import check_links  # noqa: E402


class ExtractExternalLinksTest(unittest.TestCase):
    def _write(self, content):
        tmp = tempfile.NamedTemporaryFile(
            mode="w", suffix=".dita", delete=False, encoding="utf-8"
        )
        tmp.write(content)
        tmp.close()
        return Path(tmp.name)

    def test_xref_with_http_href_is_found(self):
        pfad = self._write(
            '<topic id="t1"><title>T</title><body>'
            '<p><xref href="https://example.com" scope="external"/></p>'
            "</body></topic>"
        )
        self.assertEqual(
            check_links.extract_external_links(pfad), ["https://example.com"]
        )

    def test_keydef_in_ditamap_is_found(self):
        # Deckt den in Punkt 1 geklaerten Fall ab: keydef-Elemente in
        # .ditamap-Dateien (z.B. external_links.ditamap) werden erfasst,
        # nicht nur xref/link in .dita-Topics.
        pfad = self._write(
            '<map><title>M</title>'
            '<keydef keys="ext-test" href="https://example.com" '
            'scope="external"/></map>'
        )
        self.assertEqual(
            check_links.extract_external_links(pfad), ["https://example.com"]
        )

    def test_internal_href_is_ignored(self):
        pfad = self._write(
            '<topic id="t1"><title>T</title><body>'
            '<p><xref href="c_other.dita"/></p>'
            "</body></topic>"
        )
        self.assertEqual(check_links.extract_external_links(pfad), [])

    def test_duplicate_links_deduplicated(self):
        pfad = self._write(
            '<topic id="t1"><title>T</title><body>'
            '<p><xref href="https://example.com"/></p>'
            '<p><xref href="https://example.com"/></p>'
            "</body></topic>"
        )
        self.assertEqual(
            check_links.extract_external_links(pfad), ["https://example.com"]
        )

    def test_malformed_xml_returns_empty_list_with_warning(self):
        pfad = self._write("<topic><title>Kaputt</title>")
        self.assertEqual(check_links.extract_external_links(pfad), [])


class CheckLinkTest(unittest.TestCase):
    @patch("check_links.urllib.request.urlopen")
    def test_200_is_ok(self, mock_urlopen):
        mock_response = MagicMock()
        mock_response.status = 200
        mock_urlopen.return_value.__enter__.return_value = mock_response
        ok, info = check_links.check_link("https://example.com", timeout=5)
        self.assertTrue(ok)
        self.assertEqual(info, "200")

    @patch("check_links.urllib.request.urlopen")
    def test_403_is_treated_as_ok(self, mock_urlopen):
        mock_urlopen.side_effect = urllib.error.HTTPError(
            "https://example.com", 403, "Forbidden", {}, None
        )
        ok, info = check_links.check_link("https://example.com", timeout=5)
        self.assertTrue(ok)
        self.assertIn("403", info)

    @patch("check_links.urllib.request.urlopen")
    def test_404_is_broken(self, mock_urlopen):
        mock_urlopen.side_effect = urllib.error.HTTPError(
            "https://example.com", 404, "Not Found", {}, None
        )
        ok, info = check_links.check_link("https://example.com", timeout=5)
        self.assertFalse(ok)
        self.assertIn("404", info)

    @patch("check_links.urllib.request.urlopen")
    def test_timeout_is_broken(self, mock_urlopen):
        mock_urlopen.side_effect = socket.timeout()
        ok, info = check_links.check_link("https://example.com", timeout=5)
        self.assertFalse(ok)
        self.assertIn("Timeout", info)


class FindLinkFilesTest(unittest.TestCase):
    def test_finds_dita_and_ditamap_recursively(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            wurzel = Path(tmpdir)
            (wurzel / "sub").mkdir()
            (wurzel / "a.dita").write_text("<topic/>", encoding="utf-8")
            (wurzel / "sub" / "b.ditamap").write_text("<map/>", encoding="utf-8")
            (wurzel / "c.txt").write_text("kein DITA", encoding="utf-8")
            gefunden = check_links.find_link_files([str(wurzel)])
            namen = sorted(p.name for p in gefunden)
            self.assertEqual(namen, ["a.dita", "b.ditamap"])

    def test_nonexistent_path_raises(self):
        with self.assertRaises(FileNotFoundError):
            check_links.find_link_files(["/pfad/existiert/nicht/xyz"])


if __name__ == "__main__":
    unittest.main()
