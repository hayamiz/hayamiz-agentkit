import json
import os
import socket
import tempfile
import unittest
from pathlib import Path

from support import free_port, http, start_server, stop_server

from local_page.inject import CLIENT_TAG
from local_page.server import make_server
from local_page.store import Store


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.pages = self.dir / "pages"
        (self.pages / "img").mkdir(parents=True)
        self.page = self.pages / "a.html"
        self.page.write_text("<html><head><title>Review A</title></head><body>x</body></html>", encoding="utf-8")
        (self.pages / "img" / "a.png").write_bytes(b"\x89PNG")
        (self.pages / ".secret.png").write_bytes(b"s")
        (self.pages / "img" / ".x.png").write_bytes(b"s")
        (self.pages / "notes.py").write_text("x = 1")
        (self.dir / "outside.png").write_bytes(b"o")
        os.symlink(str(self.dir / "outside.png"), str(self.pages / "link-out.png"))
        self.server, self.base = start_server(self.dir / "state")
        self.port = self.server.port

    def tearDown(self):
        stop_server(self.server)
        self.tmp.cleanup()

    def register(self, path, **kw):
        st, _, body = http("POST", self.base + "/_lp/api/pages", dict({"path": str(path)}, **kw))
        self.assertEqual(st, 200, body)
        return json.loads(body)

    def test_page_injected(self):
        reg = self.register(self.page)
        self.assertTrue(reg["url"].startswith("http://localhost:%d/p/%s/" % (self.port, reg["id"])))
        self.assertEqual(reg["tabs"], 0)
        st, h, body = http("GET", reg["url"])
        self.assertEqual(st, 200)
        self.assertEqual(h["content-type"], "text/html; charset=utf-8")
        self.assertIn("<head>" + CLIENT_TAG + "<title>", body.decode("utf-8"))

    def test_serves_non_ascii_name(self):
        p = self.pages / "判断 シート.html"
        p.write_text("<p>判断</p>", encoding="utf-8")
        reg = self.register(p)
        self.assertNotIn(" ", reg["url"])
        st, _, body = http("GET", reg["url"])
        self.assertEqual(st, 200)
        self.assertIn("判断", body.decode("utf-8"))

    def test_assets_and_refusals(self):
        reg = self.register(self.page)
        base = self.base + "/p/%s/" % reg["id"]
        self.assertEqual(http("GET", base + "img/a.png")[0], 200)
        for bad in (".secret.png", "img/.x.png", "../outside.png", "link-out.png", "notes.py"):
            self.assertEqual(http("GET", base + bad)[0], 404, bad)

    def test_missing_page_file_404(self):
        reg = self.register(self.page)
        self.page.unlink()
        st, _, body = http("GET", reg["url"])
        self.assertEqual(st, 404)
        self.assertIn(str(self.page.resolve()), body.decode("utf-8"))

    def test_host_check(self):
        self.assertEqual(http("GET", self.base + "/", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(http("GET", self.base + "/", headers={"Host": "localhost:3001"})[0], 200)
        self.assertEqual(http("GET", self.base + "/", headers={"Host": "127.0.0.1:3001"})[0], 200)

    def test_origin_check(self):
        reg = self.register(self.page)
        db_url = self.base + "/_lp/api/pages/%s/db/decisions" % reg["id"]

        def put(h):
            return http("PUT", db_url + "/D1", {"v": 1}, h)[0]
        self.assertEqual(put({"Origin": "http://evil.example"}), 403)
        self.assertEqual(put({"Origin": "http://localhost:%d" % self.port}), 204)
        self.assertEqual(put({}), 204)

    def test_db_api(self):
        reg = self.register(self.page)
        db_url = self.base + "/_lp/api/pages/%s/db/decisions" % reg["id"]
        self.assertEqual(http("PUT", db_url + "/D1", {"v": 1})[0], 204)
        st, _, body = http("GET", db_url)
        self.assertEqual((st, json.loads(body)), (200, {"docs": {"D1": {"v": 1}}}))
        self.assertEqual(http("DELETE", db_url + "/D1")[0], 204)
        self.assertEqual(json.loads(http("GET", db_url)[2]), {"docs": {}})
        bad_coll = self.base + "/_lp/api/pages/%s/db/a/b/D1" % reg["id"]
        self.assertEqual(http("PUT", bad_coll, {"v": 1})[0], 400)
        self.assertEqual(http("PUT", db_url + "/bad%20id", {"v": 1})[0], 400)
        self.assertEqual(http("PUT", db_url + "/D2", [1, 2])[0], 400)

    def test_register_unknown_file_400(self):
        st, _, _ = http("POST", self.base + "/_lp/api/pages", {"path": str(self.dir / "nope.html")})
        self.assertEqual(st, 400)

    def test_index_lists_pages(self):
        reg = self.register(self.page)
        st, _, body = http("GET", self.base + "/")
        self.assertEqual(st, 200)
        text = body.decode("utf-8")
        self.assertIn("Review A", text)
        self.assertIn("/p/%s/a.html" % reg["id"], text)

    def test_binds_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_no_free_port_raises(self):
        port = free_port()
        with socket.socket() as s:
            s.bind(("127.0.0.1", port))
            s.listen()
            with self.assertRaises(OSError):
                make_server(Store(self.dir / "state2"), [port])


if __name__ == "__main__":
    unittest.main()
