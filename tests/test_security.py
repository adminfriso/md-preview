import http.client
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

from md_preview import core


class Render(unittest.TestCase):
    def test_quote_in_link_target_stays_in_href(self):
        out = core.render('[a](x" onmouseover="alert`1`)')
        self.assertNotIn('" onmouseover', out)

    def test_code_span_in_link_target_stays_in_href(self):
        out = core.render('[a](`x" onmouseover="y`)')
        self.assertNotIn('" onmouseover', out)

    def test_script_schemes_dropped(self):
        for href in ("javascript:alert(1", "JaVa\tScRiPt:x", "data:text/html,x", "vbscript:x"):
            self.assertNotIn("<a ", core.render(f"[a]({href})"), href)

    def test_safe_links_kept(self):
        for href in ("https://x.org/a?b=1&c=2", "other.md", "#top", "mailto:a@b.c"):
            self.assertIn("<a href=", core.render(f"[a]({href})"), href)


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = os.path.realpath(cls.tmp.name)
        for name, body in (("doc.md", "# hi"), ("secret.env", "TOKEN=x")):
            with open(os.path.join(root, name), "w") as fh:
                fh.write(body)
        core.configure(roots=[root], port=0)
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), core.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.tmp.cleanup()

    def get(self, path, host="localhost"):
        c = http.client.HTTPConnection("127.0.0.1", self.port)
        c.request("GET", path, headers={"Host": f"{host}:{self.port}"})
        r = c.getresponse()
        return r.status, r.read().decode()

    def test_md_served(self):
        self.assertEqual(self.get("/doc.md")[0], 200)

    def test_foreign_host_refused(self):
        self.assertEqual(self.get("/doc.md", host="evil.example")[0], 403)

    def test_non_md_not_served(self):
        for path in ("/secret.env", "/view?path=secret.env", "/export?path=secret.env&fmt=md"):
            status, body = self.get(path)
            self.assertEqual(status, 404, path)
            self.assertNotIn("TOKEN", body)
        self.assertIn('"mtime": null', self.get("/mtime?path=secret.env")[1])


if __name__ == "__main__":
    unittest.main()
