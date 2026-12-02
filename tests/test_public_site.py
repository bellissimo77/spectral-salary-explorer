import json
import os
import tempfile
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from app import storage
from server import Handler


class PublicSite(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        env = patch.dict(os.environ, SPECTRAL_DB=str(Path(work.name) / "sample.sqlite"))
        env.start()
        self.addCleanup(env.stop)
        storage.init()
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        task = Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        task.start()
        self.addCleanup(server.server_close)
        self.addCleanup(task.join)
        self.addCleanup(server.shutdown)
        self.client = HTTPConnection(*server.server_address, timeout=5)
        self.addCleanup(self.client.close)

    def test_read_only_site_shares_results_and_protects_collection(self):
        headers = {"X-Spectral-Read-Only": "1", "Content-Type": "application/json"}
        self.client.request("GET", "/api/state", headers=headers)
        state = self.client.getresponse()
        self.assertEqual(state.status, 200)
        self.assertTrue(json.load(state)["read_only"])
        with patch("app.recheck.collect", return_value=[]) as collect:
            self.client.request("POST", "/api/collect", body=b"{}", headers=headers)
            denied = self.client.getresponse()
            self.assertEqual(denied.status, 403)
            denied.read()
            collect.assert_not_called()
        self.client.request("GET", "/api/state")
        self.assertFalse(json.load(self.client.getresponse())["read_only"])

    def test_head_matches_get_without_sending_the_page(self):
        self.client.request("HEAD", "/")
        head = self.client.getresponse()
        self.assertEqual((head.status, head.read()), (200, b""))
        self.client.request("GET", "/")
        page = self.client.getresponse()
        self.assertEqual(int(head.getheader("Content-Length")), len(page.read()))
