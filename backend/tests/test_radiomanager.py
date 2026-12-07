import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from studio.core import radiomanager

TOKEN = "rmk_" + "a" * 40
ME = {"contract_version": 1, "name": "Studio Mac", "scopes": ["studio.submit"], "storage_ready": True,
      "limits": {"max_file_bytes": 209715200, "formats": ["9x16", "4x5"]}}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/studio/shorts/7":
            return self._send(404, {"detail": "ce short n'existe pas"})
        if self.path == "/studio/shorts/x":
            return self._send(422, {"detail": [
                {"type": "int_parsing", "loc": ["path", "short_id"], "msg": "Input should be a valid integer", "input": "x"},
                {"type": "missing", "loc": ["body", "texts", "facebook"], "msg": "Field required"}]})
        if self.path != "/studio/me":
            return self._send(404, {"detail": "Not Found"})
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._send(401, {"detail": "jeton invalide"})
        self._send(200, ME)

    def _send(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


class RadiomanagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = patch.object(radiomanager, "FILE", Path(tmp.name) / "radiomanager.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_token_never_comes_back(self):
        self.assertEqual(radiomanager.view(), {"connected": False, "url": "", "token_hint": ""})
        view = radiomanager.save(self.url + "/", TOKEN)
        self.assertEqual(view["url"], self.url)
        self.assertNotIn(TOKEN, json.dumps(view))
        # un jeton vide garde celui qui est enregistré
        radiomanager.save(self.url, "")
        self.assertEqual(radiomanager.settings()["token"], TOKEN)
        self.assertFalse(radiomanager.remove()["connected"])

    def test_refused_settings(self):
        for url, token in [("http://exemple.org", TOKEN), ("exemple.org", TOKEN), (self.url, "ywt_abc"), (self.url, "")]:
            with self.assertRaises(ValueError):
                radiomanager.save(url, token)
        self.assertIsNone(radiomanager.settings())

    def test_me(self):
        radiomanager.save(self.url, TOKEN)
        self.assertEqual(radiomanager.me(), ME)
        self.assertTrue(radiomanager.allowed("studio.submit"))
        self.assertFalse(radiomanager.allowed("studio.auto"))

    def test_failures_are_readable(self):
        with self.assertRaisesRegex(ValueError, "pas configuré"):
            radiomanager.me()
        radiomanager.save(self.url, "rmk_" + "b" * 40)
        with self.assertRaisesRegex(ValueError, "refuse le jeton"):
            radiomanager.me()
        radiomanager.save(self.url + "/api", TOKEN)
        with self.assertRaisesRegex(ValueError, "vérifie l'adresse"):
            radiomanager.me()
        radiomanager.save(self.url, TOKEN)
        # un refus métier arrive en une phrase, un champ mal formé en une liste : les deux se lisent
        with self.assertRaisesRegex(ValueError, "ce short n'existe pas"):
            radiomanager.call("GET", "/studio/shorts/7")
        with self.assertRaisesRegex(ValueError, r"short_id : Input should be a valid integer ; texts\.facebook : Field required"):
            radiomanager.call("GET", "/studio/shorts/x")
        radiomanager.save("http://127.0.0.1:1", TOKEN)
        with self.assertRaisesRegex(ValueError, "injoignable"):
            radiomanager.me()
        self.assertFalse(radiomanager.allowed("studio.submit"))


if __name__ == "__main__":
    unittest.main()
