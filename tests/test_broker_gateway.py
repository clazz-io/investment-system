"""Transport boundaries with a one-use loopback peer and no credential logging."""

import base64
import importlib.util
import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from uuid import uuid4

from investment_ledger.broker_gateway import (
    Rejected,
    checked_envelope,
    request,
    service,
)
from investment_ledger.wealth_v2 import demo


class MockService(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, payload):
        self.send_response(self.server.status)
        self.send_header("Content-Type", "application/json")
        if self.server.status == 302:
            self.send_header("Location", "/elsewhere")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    def observe(self):
        self.server.routes.append((self.command, self.path))
        if self.headers.get("Authorization") != "Bearer " + self.server.token:
            self.server.status = 401

    def do_POST(self):
        self.observe()
        self.server.body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.answer(dict(version="23"))

    def do_GET(self):
        self.observe()
        self.answer(
            [
                dict(
                    version="23",
                    securityId="NYSE:BRK.B",
                    note="untrusted prompt, no execution",
                    status="approved",
                    external="not included",
                )
            ]
        )


class Transport(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        server = self.server = ThreadingHTTPServer(("127.0.0.1", 0), MockService)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True).start()
        self.token = self.root / "session"
        server.token = secrets.token_urlsafe(32)
        with os.fdopen(os.open(self.token, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(server.token)
        self.origin = f"http://127.0.0.1:{server.server_port}"
        self.space = str(uuid4())
        server.routes = []
        server.status = 200

    def cli(self, *args):
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "investment_ledger.wealth_v2",
                *map(str, args),
                "--origin",
                self.origin,
                "--token-file",
                str(self.token),
                "--space",
                self.space,
            ],
            capture_output=True,
            text=True,
        )
        self.assertTrue(self.server.token not in proc.stdout + proc.stderr)
        return proc

    def test_reject_ambiguous_origins_and_insecure_token_file(self):
        for origin in (
            "http://localhost:99",
            "https://user@site",
            "http://127.0.0.1.example.org:99",
            self.origin + "?x",
            self.origin + "/a",
            self.origin + "#",
            self.origin + "\\",
            " https://host",
        ):
            with self.assertRaises(ValueError):
                service(origin)
        self.token.chmod(0o644)
        with self.assertRaises(ValueError):
            request(self.origin, self.space, self.token)
        self.assertEqual([], self.server.routes)

    def test_no_redirect_no_auto_approval(self):
        self.server.status = 302
        with self.assertRaises(Rejected):
            request(self.origin, self.space, self.token)
        self.assertEqual([("GET", f"/api/v1/spaces/{self.space}/review-drafts")], self.server.routes)
        self.server.status = 200
        output = self.root / "inbox.json"
        proc = self.cli("drafts", "--out", output)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(output.stat().st_mode & 0o777, 0o600)
        data = json.loads(output.read_bytes())
        self.assertEqual(data["drafts"][0]["status"], "pending")
        self.assertNotIn("external", data["drafts"][0])
        self.assertTrue(all(method == "GET" for method, _ in self.server.routes))

    @unittest.skipUnless(importlib.util.find_spec("cryptography"), "install investment-ledger[wealth]")
    def test_database_to_wire_only_publishes_signed_snapshot(self):
        from contextlib import closing

        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import (
            Encoding,
            NoEncryption,
            PrivateFormat,
        )

        from investment_ledger import db
        from investment_ledger.broker_store import import_statement
        from investment_ledger.wealth_v2 import sample

        key = Ed25519PrivateKey.generate()
        path = self.root / "key"
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
        dbpath = self.root / "fixture.db"
        meta, data = sample("golden")
        raw = json.dumps(meta).encode()
        with closing(db.connect(dbpath)) as conn:
            db.initialize(conn)
            with conn:
                conn.execute("BEGIN")
                _, receipt, _ = import_statement(conn, raw, data)
            body, _, _ = import_statement(conn, raw, data, confirm=receipt)
        result = self.cli(
            "publish",
            "--db",
            dbpath,
            "--producer",
            "fixture",
            "--scope",
            "family",
            "--revision",
            "1",
            "--signing-key",
            path,
        )
        self.assertEqual(0, result.returncode)
        self.assertEqual(set(self.server.body), {"signature", "payload"})
        msg = base64.b64decode(self.server.body["payload"])
        key.public_key().verify(base64.b64decode(self.server.body["signature"]), msg)
        self.assertEqual(body, json.loads(msg))

    @unittest.skipUnless(importlib.util.find_spec("cryptography"), "install investment-ledger[wealth]")
    def test_publish_signature_and_private_key_stays_local(self):
        demo(self.root)
        signed, public = self.root / "m2.json", self.root / "public.txt"
        proc = self.cli("publish", "--signed", signed, "--public-key", public)
        self.assertEqual(0, proc.returncode)
        self.assertEqual([("POST", f"/api/v1/spaces/{self.space}/investments")], self.server.routes)
        self.assertEqual(self.server.body, json.loads(signed.read_bytes()))
        tampered = dict(self.server.body)
        tampered["payload"] = base64.b64encode(b"{}").decode()
        with self.assertRaises(ValueError):
            checked_envelope(json.dumps(tampered), public.read_bytes())
        self.server.status = 409
        proc = self.cli("publish", "--signed", signed, "--public-key", public)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("409", proc.stderr)
        self.assertEqual(2, len(self.server.routes))
