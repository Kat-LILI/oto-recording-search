"""Test per-source grounding and safeguards without network or model downloads."""
import io
import json
from contextlib import redirect_stdout
from unittest import TestCase
from unittest.mock import Mock, patch
from hashlib import sha256

from fastapi.testclient import TestClient
from app import main
from app.engine import Problem
from app.retrieval import has_fact, rank, requested_fact, cue


class EvidenceTest(TestCase):
    def test_separate_common_units(self):
        cases = [
            ("몇 명이 왔지?", "people", "총 열두 명이요.", "열두 번 갔어요."),
            ("몇 분 간격이야?", "minutes", "보통 15분 정도.", "15미터 떨어져요."),
            ("몇 시로 잡았어?", "clock", "오전 9시 반입니다.", "2시간을 썼죠."),
            ("총 몇 시간 걸려?", "hours", "두 시간쯤요.", "오전 두 시요."),
            ("몇 번 배포해?", "times", "한두 번입니다.", "첫 번째는 패스."),
            ("자료 몇 장이야?", "pages", "스무 장입니다.", "회의 장소 변경."),
            ("몇 층이었지?", "floor", "건물 4층이래요.", "그걸 처음 봐요."),
            ("사업비는 얼마였어?", "money", "삼십만 원을 썼어요.", "한 달 동안요."),
        ]
        for question, unit, correct, mixed in cases:
            with self.subTest(unit=unit):
                self.assertEqual(requested_fact(question), unit)
                self.assertTrue(has_fact(correct, unit))
                self.assertFalse(has_fact(mixed, unit))
                self.assertIn(cue(correct, unit), correct)

    def test_without_unrequested_constraints(self):
        for q in ("경비 처리는 누가 해?", "출발은 언제였어요?", "얼마나 오래 걸려?", "몇 번째 시도였을까?"):
            self.assertIsNone(requested_fact(q))
        self.assertEqual(cue("마감은 금요일 밤까지예요.", None), "금요일 밤")

    def test_anchor_on_answer_not_question(self):
        rows = [dict(id=0, text="등록한 사람이 몇 명이야?", start=2, end=4),
                dict(id=1, text="셋이 아니라 네 명.", start=4.5, end=6)]
        found = rank(rows, "총 몇 명이야?", [.93, .79, .9, .86])
        self.assertEqual([h["segment_id"] for h in found], [1])
        self.assertEqual(found[0]["playback_start"], 4.2)
        self.assertEqual(found[0]["cue"], "네 명")

    def test_wrong_unit_and_weak_match(self):
        row = [dict(id=0, text="보통 10분 정도예요.", start=0, end=3)]
        self.assertEqual(rank(row, "몇 명이야?", [.97, .98]), [])
        self.assertEqual(rank(row, "쉬는 시간은 몇 분?", [.71, .79]), [])


class CompareTest(TestCase):
    def setUp(self):
        self.ids = ["a"*32, "b"*32]
        self.output = io.StringIO()
        self.api = Mock()
        self.api.ready = True
        self.api.store.remote = False
        self.api.job.side_effect = lambda rid: {"id": rid, "filename": rid[0]+".wav"}
        self.api.index.side_effect = lambda job: job["id"]
        self.api.engine.query_vector.return_value = object()
        self.api.engine.search.side_effect = lambda rid, q, vector: [{"text": rid[0]+"증거"}, {"text": "차순위"}]
        self.enterContext(patch.object(main, "api", self.api))
        self.enterContext(redirect_stdout(self.output))
        self.client = TestClient(main.app, base_url="http://127.0.0.1:9876")
        self.addCleanup(self.client.close)

    def send(self, ids, question="인원은 몇 명?", **kwargs):
        r = self.client.post("/compare", json=dict(question=question, recording_ids=ids, **kwargs))
        self.assertEqual(r.headers["X-Request-ID"], r.json()["request_id"])
        return r

    def test_one_embedding_explicit_order_and_sanitized_log(self):
        r = self.send(self.ids[::-1])
        self.assertEqual(r.status_code, 200)
        self.api.engine.query_vector.assert_called_once()
        self.assertEqual(self.api.engine.search.call_count, 2)
        groups = r.json()["groups"]
        self.assertEqual([g["recording_id"] for g in groups], self.ids[::-1])
        self.assertEqual([g["matches"] for g in groups], [[{"text":"b증거"}], [{"text":"a증거"}]])
        self.assertEqual(r.json()["expected_unit"], "인원")
        raw = self.output.getvalue().splitlines()[-1]
        data = json.loads(raw)
        self.assertEqual(data["recording_count"], 2)
        self.assertEqual(data["hit_count"], 2)
        self.assertNotIn("증거", str(data))
        self.assertNotIn("인원", str(data))
        self.assertNotIn(".wav", raw)
        self.assertNotIn(self.ids[0], raw)

    def test_unavailable_and_empty_distinguished(self):
        self.api.job.side_effect = [Problem(404,"NOT_FOUND",""), {"id": self.ids[1], "filename":"b.wav"}]
        self.api.engine.search.side_effect = lambda *args, **kw: []
        groups = self.send(self.ids).json()["groups"]
        self.assertEqual([g["status"] for g in groups], ["unavailable", "no_match"])
        self.assertNotIn("filename", groups[0])
        self.api.engine.search.assert_called_once()

    def test_warming_returns_retryable_error_before_encoding(self):
        self.api.ready = False
        r = self.send(self.ids)
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["error"]["code"], "WARMING")
        self.api.engine.query_vector.assert_not_called()
        self.api.job.assert_not_called()

    def test_reject_invalid_and_extra_fields_before_read(self):
        for ids in [[], self.ids[:1], ["x","y"], self.ids * 2, [str(i)*32 for i in range(6)]]:
            self.assertEqual(self.send(ids).status_code, 422)
        for q in [" ", "가" * 301]:
            self.assertEqual(self.send(self.ids,q).status_code,422)
        self.assertEqual(self.send(self.ids, filename="unsafe").status_code,422)
        self.api.job.assert_not_called()
        self.api.engine.query_vector.assert_not_called()

    def test_local_and_cloud_storage_proof(self):
        self.assertNotIn("bucket_sha256", self.client.get("/health").json())
        self.api.store.remote = True
        self.api.store.bucket = "example-bucket"
        r = self.client.get("/health")
        self.assertEqual(r.json()["bucket_sha256"], sha256(b"example-bucket").hexdigest())
        self.assertNotIn("example-bucket", r.text)
