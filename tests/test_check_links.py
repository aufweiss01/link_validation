"""
test_check_links.py - unit tests for check_links.py.

Standard library only (unittest, unittest.mock, http.server). No request
leaves this computer: network answers are either mocked or come from a
small HTTP server on 127.0.0.1 started by the tests (redirects, GET
instead of HEAD). Real external servers are checked once by hand with
tests/manual_livetest/sample_links.dita (see README.md).

Run from the root folder of link_validation:
  python -m unittest discover -s tests -v
"""

import contextlib
import http.server
import io
import os
import socket
import ssl
import sys
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent / ".github" / "actions" / "validate")
)
import check_links  # noqa: E402

TOPIC = ('<?xml version="1.0" encoding="UTF-8"?>\n'
         '<topic id="t1"><title>T</title><body>{}</body></topic>\n')
MAP = '<?xml version="1.0" encoding="UTF-8"?>\n<map><title>M</title>{}</map>\n'


def http_error(code):
    return urllib.error.HTTPError("https://example.com", code, "x", {}, None)


def write(folder, name, content):
    p = Path(folder) / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def run_quiet(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = check_links.main(argv)
    return code, out.getvalue()


class ExtractLinksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_xref_keydef_and_mailto_are_found(self):
        f = write(self.tmp.name, "m.ditamap", MAP.format(
            '<keydef keys="a.web" href="https://example.com" scope="external"/>'
            '<keydef keys="a.mail" href="mailto:info@example.com" scope="external"/>'))
        links, err = check_links.extract_links(f)
        self.assertIsNone(err)
        self.assertEqual(links, [("https://example.com", ("a.web",)),
                                 ("mailto:info@example.com", ("a.mail",))])

    def test_internal_and_other_schemes_are_ignored(self):
        f = write(self.tmp.name, "t.dita", TOPIC.format(
            '<p><xref href="c.001.other.dita"/><xref href="ftp://x.org/f"/></p>'))
        self.assertEqual(check_links.extract_links(f), ([], None))

    def test_duplicates_in_one_file_are_listed_once(self):
        f = write(self.tmp.name, "t.dita", TOPIC.format(
            '<p><xref href="https://example.com"/><xref href="https://example.com"/></p>'))
        self.assertEqual(len(check_links.extract_links(f)[0]), 1)

    def test_malformed_xml_returns_error(self):
        f = write(self.tmp.name, "t.dita", "<topic><title>Broken</title>")
        links, err = check_links.extract_links(f)
        self.assertEqual(links, [])
        self.assertIsNotNone(err)


class StaticProblemTest(unittest.TestCase):
    def assertBlocked(self, url):
        self.assertIsNotNone(check_links.static_problem(url), url)

    def assertAccepted(self, url):
        self.assertIsNone(check_links.static_problem(url), url)

    def test_reserved_domains_are_blocked(self):
        for url in ("https://www.example.invalid", "https://x.test/", "http://a.example/p",
                    "https://site.localhost", "http://localhost:8080/", "https://X.INVALID"):
            self.assertBlocked(url)

    def test_address_without_host_or_with_bad_host_or_port_is_blocked(self):
        for url in ("https://", "https:///path", "https://exa mple.com/",
                    "https://exa_mple.com/", "https://example.com:99999/", "https://a..b.com/"):
            self.assertBlocked(url)

    def test_normal_addresses_are_accepted(self):
        for url in ("https://www.example.com/a/b?c=d#e", "http://10.255.255.1/",
                    "https://[2001:db8::1]/", "https://münchen.de/", "https://example.com."):
            self.assertAccepted(url)

    def test_mail_addresses(self):
        for url in ("mailto:info@example.com", "mailto:a.b+c@sub.example.org?subject=Hi",
                    "mailto:a@example.com,b@example.org"):
            self.assertAccepted(url)
        for url in ("mailto:", "mailto:info.example.com", "mailto:a@b@example.com",
                    "mailto:@example.com", "mailto:info@", "mailto:info@intranet",
                    "mailto:info@example.invalid", "mailto:a@example.com,b@x.test",
                    "mailto:in fo@example.com"):
            self.assertBlocked(url)


class CheckLinkTest(unittest.TestCase):
    def check(self, mock_urlopen, side_effect=None, status=200):
        if side_effect is not None:
            mock_urlopen.side_effect = side_effect
        else:
            response = MagicMock()
            response.status = status
            mock_urlopen.return_value.__enter__.return_value = response
        return check_links.check_link("https://example.com", timeout=5)

    @patch("check_links.urllib.request.urlopen")
    def test_get_is_used(self, mock_urlopen):
        self.check(mock_urlopen)
        self.assertEqual(mock_urlopen.call_args[0][0].get_method(), "GET")

    @patch("check_links.urllib.request.urlopen")
    def test_ok_statuses(self, mock_urlopen):
        self.assertEqual(self.check(mock_urlopen, status=200)[0], check_links.OK)
        for code in (401, 403):
            self.assertEqual(self.check(mock_urlopen, http_error(code))[0], check_links.OK)

    @patch("check_links.urllib.request.urlopen")
    def test_404_and_410_block(self, mock_urlopen):
        for code in (404, 410):
            status, reason = self.check(mock_urlopen, http_error(code))
            self.assertEqual(status, check_links.ERROR)
            self.assertIn(str(code), reason)

    @patch("check_links.urllib.request.urlopen")
    def test_other_statuses_warn(self, mock_urlopen):
        for code in (400, 405, 429, 500, 502, 503):
            self.assertEqual(self.check(mock_urlopen, http_error(code))[0],
                             check_links.WARNING, code)

    @patch("check_links.urllib.request.urlopen")
    def test_unknown_domain_blocks_temporary_dns_failure_warns(self, mock_urlopen):
        nx = urllib.error.URLError(socket.gaierror(socket.EAI_NONAME, "Name or service not known"))
        status, reason = self.check(mock_urlopen, nx)
        self.assertEqual(status, check_links.ERROR)
        self.assertIn("does not exist", reason)
        again = urllib.error.URLError(socket.gaierror(socket.EAI_AGAIN, "Temporary failure"))
        self.assertEqual(self.check(mock_urlopen, again)[0], check_links.WARNING)

    @patch("check_links.urllib.request.urlopen")
    def test_network_problems_warn(self, mock_urlopen):
        for exc in (TimeoutError(), urllib.error.URLError(TimeoutError()),
                    urllib.error.URLError(ConnectionRefusedError()),
                    urllib.error.URLError(ssl.SSLCertVerificationError("expired")),
                    ssl.SSLError("x"), ConnectionResetError()):
            self.assertEqual(self.check(mock_urlopen, exc)[0], check_links.WARNING, exc)

    def test_request_url_encodes_idn_host_and_spaces_and_drops_fragment(self):
        self.assertEqual(check_links.request_url("https://münchen.de/a b?x=1 2#top"),
                         "https://xn--mnchen-3ya.de/a%20b?x=1%202")


class LocalServerTest(unittest.TestCase):
    """Real urllib requests against a server on 127.0.0.1 (no internet)."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self):  # a server that answers HEAD wrongly
            self.send_response(404)
            self.end_headers()

        def do_GET(self):
            routes = {"/ok": (200, None), "/missing": (404, None), "/gone": (410, None),
                      "/to-missing": (301, "/missing"), "/to-ok": (302, "/ok"),
                      "/error": (503, None)}
            code, target = routes.get(self.path, (404, None))
            self.send_response(code)
            if target:
                self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), cls.Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.env = patch.dict(os.environ, {"no_proxy": "*", "NO_PROXY": "*"})
        cls.env.start()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def status(self, route):
        return check_links.check_link(self.base + route, timeout=5)[0]

    def test_get_succeeds_where_head_would_fail(self):
        self.assertEqual(self.status("/ok"), check_links.OK)

    def test_redirects_are_judged_by_their_target(self):
        self.assertEqual(self.status("/to-ok"), check_links.OK)
        self.assertEqual(self.status("/to-missing"), check_links.ERROR)

    def test_real_status_codes(self):
        self.assertEqual(self.status("/missing"), check_links.ERROR)
        self.assertEqual(self.status("/gone"), check_links.ERROR)
        self.assertEqual(self.status("/error"), check_links.WARNING)


class RunTest(unittest.TestCase):
    """Whole runs: exit codes, A wins, files mode, output safety."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cwd = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self.cwd)
        self.calls = []

        def fake_check(url, timeout):
            self.calls.append(url)
            if "missing" in url:
                return check_links.ERROR, "HTTP 404 (page not found)"
            if "slow" in url:
                return check_links.WARNING, "timeout"
            return check_links.OK, "HTTP 200"

        patcher = patch("check_links.check_link", side_effect=fake_check)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_exit_codes(self):
        write(self.root, "contents/a.dita", TOPIC.format('<xref href="https://ok.example.com"/>'))
        self.assertEqual(run_quiet(["--path", "."])[0], 0)
        write(self.root, "contents/b.dita", TOPIC.format('<xref href="https://slow.example.com"/>'))
        self.assertEqual(run_quiet(["--path", "."])[0], 0)
        write(self.root, "contents/c.dita", TOPIC.format('<xref href="https://missing.example.com"/>'))
        code, out = run_quiet(["--path", ".", "--summary"])
        self.assertEqual(code, 1)
        self.assertIn("[ERROR] contents/c.dita: https://missing.example.com", out)
        self.assertIn("[WARNING] contents/b.dita: https://slow.example.com", out)

    def test_static_errors_block_without_network(self):
        write(self.root, "contents/a.dita", TOPIC.format(
            '<xref href="https://www.example.invalid"/><xref href="mailto:info@example.invalid"/>'
            '<xref href="mailto:info@example.com"/>'))
        code, out = run_quiet(["--path", "."])
        self.assertEqual(code, 1)
        self.assertEqual(out.count("[ERROR]"), 3)  # two links + final line
        self.assertEqual(self.calls, [])

    def test_same_url_in_several_files_is_requested_once(self):
        for name in ("a", "b", "c"):
            write(self.root, f"contents/{name}.dita",
                  TOPIC.format('<xref href="https://missing.example.com"/>'))
        code, out = run_quiet(["--path", "."])
        self.assertEqual(self.calls, ["https://missing.example.com"])
        self.assertEqual(out.count("[ERROR] contents/"), 3)

    def test_keys_of_b_defined_again_in_a_are_not_checked(self):
        write(self.root, "contents/maps/links.external.ditamap", MAP.format(
            '<keydef keys="manufacturer.website" href="https://ok.example.com" scope="external"/>'))
        write(self.root, "contents/shared/contents/maps/sh.links.external.ditamap", MAP.format(
            '<keydef keys="manufacturer.website" href="https://missing.example.com/old" scope="external"/>'
            '<keydef keys="manufacturer.email.service" href="https://missing.example.com/x" scope="external"/>'
            '<keydef keys="manufacturer.website manufacturer.web2" href="https://missing.example.com/y" scope="external"/>'))
        code, out = run_quiet(["--path", ".", "--shared-path", "contents/shared"])
        self.assertEqual(code, 1)
        self.assertIn("[NOTE]", out)
        self.assertNotIn("missing.example.com/old", self.calls)
        self.assertIn("https://missing.example.com/x", self.calls)  # not defined in A
        self.assertIn("https://missing.example.com/y", self.calls)  # only one of two keys in A

    def test_without_shared_path_b_links_are_checked_too(self):
        write(self.root, "contents/maps/links.external.ditamap", MAP.format(
            '<keydef keys="k" href="https://ok.example.com" scope="external"/>'))
        write(self.root, "contents/shared/contents/maps/sh.links.external.ditamap", MAP.format(
            '<keydef keys="k" href="https://missing.example.com/old" scope="external"/>'))
        self.assertEqual(run_quiet(["--path", "."])[0], 1)

    def test_keys_in_b_maps_do_not_count_as_keys_of_a(self):
        write(self.root, "contents/shared/contents/maps/sh.names.ditamap", MAP.format(
            '<keydef keys="k"><topicmeta><linktext>x</linktext></topicmeta></keydef>'))
        write(self.root, "contents/shared/contents/maps/sh.links.external.ditamap", MAP.format(
            '<keydef keys="k" href="https://missing.example.com/b" scope="external"/>'))
        self.assertEqual(run_quiet(["--path", ".", "--shared-path", "contents/shared"])[0], 1)

    def test_files_mode_with_file_folder_and_missing_entry(self):
        write(self.root, "contents/a.dita", TOPIC.format('<xref href="https://ok.example.com/a"/>'))
        write(self.root, "contents/other.dita", TOPIC.format('<xref href="https://missing.example.com"/>'))
        write(self.root, "contents/shared/contents/to.concept/c.sh.001.x.dita",
              TOPIC.format('<xref href="https://ok.example.com/b"/>'))
        code, out = run_quiet(["--path", ".", "--files", "contents/a.dita", "contents/shared",
                               "contents/deleted.dita"])
        self.assertEqual(code, 0)
        self.assertEqual(sorted(self.calls), ["https://ok.example.com/a", "https://ok.example.com/b"])
        self.assertIn("[WARNING] File not found, not checked: contents/deleted.dita", out)

    def test_git_folder_is_skipped(self):
        write(self.root, ".git/x.dita", TOPIC.format('<xref href="https://missing.example.com"/>'))
        self.assertEqual(run_quiet(["--path", "."])[0], 0)

    def test_xml_error_is_a_warning(self):
        write(self.root, "contents/bad.dita", "<topic>")
        code, out = run_quiet(["--path", "."])
        self.assertEqual(code, 0)
        self.assertIn("[WARNING] contents/bad.dita: XML error", out)

    def test_call_errors_and_crash_return_2(self):
        self.assertEqual(run_quiet(["--path", "does/not/exist"])[0], 2)
        with patch("check_links.collect_files", side_effect=RuntimeError("boom")):
            code, out = run_quiet(["--path", "."])
        self.assertEqual(code, 2)
        self.assertIn("::error::check_links.py aborted", out)

    def test_missing_shared_path_is_only_a_note(self):
        write(self.root, "contents/a.dita", TOPIC.format('<xref href="https://ok.example.com"/>'))
        code, out = run_quiet(["--path", ".", "--shared-path", "contents/shared"])
        self.assertEqual(code, 0)
        self.assertIn("[NOTE] Shared path not found", out)

    def test_no_workflow_command_from_file_content(self):
        write(self.root, "contents/a.dita", TOPIC.format(
            '<xref href="https://missing.example.com/&#10;::error::injected"/>'))
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            code, out = run_quiet(["--path", "."])
        self.assertEqual(code, 1)
        commands = [line for line in out.splitlines() if line.startswith("::")]
        self.assertEqual(len(commands), 1)
        self.assertTrue(commands[0].startswith("::error file=contents/a.dita::Broken link"))
        self.assertIn("%0A::error::injected", commands[0])


if __name__ == "__main__":
    unittest.main()
