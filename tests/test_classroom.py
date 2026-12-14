"""Shared classroom access, tested entirely against a local ASGI app."""
from hashlib import sha256
from secrets import token_hex
from time import time
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient


class ClassroomTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.secret = token_hex(8).upper()
        cls.origin = "http://127.0.0.1:8821"
        values = dict(OTO_ROOM_ORIGIN=cls.origin,
                      OTO_ROOM_HASH=sha256(cls.secret.encode()).hexdigest(),
                      OTO_ROOM_END=str(int(time()) + 600))
        with patch.dict("os.environ", values):
            from app import classroom
        cls.gate = classroom

    def setUp(self):
        self.gate.sessions.clear()
        self.gate.failures.clear()
        self.client = TestClient(self.gate.gate, base_url=self.origin)
        self.addCleanup(self.client.close)

    def enter(self, value):
        return self.client.post("/room/enter", data={"pin": value},
                                headers={"Origin": self.origin}, follow_redirects=False)

    def test_sign_in_and_out(self):
        self.assertEqual(self.client.get("/recordings").status_code, 401)
        self.assertEqual(self.enter("wrong").status_code, 401)
        response = self.enter(self.secret)
        self.assertEqual(response.status_code, 303)
        self.assertIn("HttpOnly", response.headers["set-cookie"])
        # Unit test of the gate. The model worker runs only during a full ASGI lifespan.
        with patch.object(self.gate.api, "ready", True):
            self.assertEqual(self.client.get("/recordings").status_code, 200)
        self.client.post("/room/exit", headers={"Origin": self.origin})
        self.assertEqual(self.client.get("/recordings").status_code, 401)

    def test_closed_room(self):
        with patch.object(self.gate, "end", int(time()) - 1):
            self.assertEqual(self.client.get("/").status_code, 410)

    def test_reject_mismatched_origin(self):
        self.assertEqual(self.client.post("/room/enter", data={"pin": self.secret},
                                          headers={"Origin": "http://localhost:8822"}).status_code, 403)
