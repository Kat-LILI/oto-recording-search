import io
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import json
import tempfile
import unittest
import wave
from unittest.mock import Mock

import numpy as np

from app.storage import Local
from app.service import Service, results_key, log
from app.engine import Problem, blocks, RATE, utterances, decode, rank, MAX_BYTES


def wav(seconds=1):
    f = io.BytesIO()
    with wave.open(f, "wb") as w:
        w.setparams((1, 2, RATE, 0, "NONE", ""))
        w.writeframes(bytes(RATE * seconds * 2))
    return f.getvalue()


def data():
    return dict(asr_ms=1, index_ms=2, processing_ms=3, segments=[], peaks=[], vectors=[])


class JobTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Local(folder.name)
        self.engine = Mock()
        self.engine.index.return_value = data()
        self.api = Service(self.store, self.engine)
        self.blob = wav()
        original, reused = self.api.create(self.blob, "../회의.wav", "test")
        self.rid = original["id"]
        self.assertEqual(original["filename"], "회의.wav")
        self.assertFalse(reused)

    def test_idempotency(self):
        dup, reused = self.api.create(self.blob, "다른 이름.wav", "next")
        self.assertTrue(reused)
        self.assertEqual(dup["id"], self.rid)
        self.api.process(self.rid)
        self.api.process(self.rid)
        self.assertEqual(self.engine.index.call_count, 1)
        done, reused = self.api.create(self.blob, "바뀐 이름.wav", "third")
        self.assertTrue(reused)
        self.assertEqual(done["status"], "completed")
        self.assertNotIn("vectors", self.api.describe(self.rid))

    def test_delete_during_work_and_recreate(self):
        def interrupt(blob):
            self.api.remove(self.rid)
            self.api.create(blob, "다시.wav", "new")
            return data()
        self.engine.index.side_effect = interrupt
        self.api.process(self.rid)
        self.assertEqual(self.api.job(self.rid)["status"], "queued")
        self.assertIsNone(self.store.get(results_key(self.rid)))

    def test_result_saved_but_status_interrupted(self):
        job = self.api.job(self.rid)
        job.update(status="processing", attempts=1)
        self.api.save(job)
        self.store.write(results_key(self.rid), dict(run=job["run"], **data()))
        self.api.process(self.rid)
        self.assertEqual(self.api.job(self.rid)["status"], "completed")
        self.engine.index.assert_not_called()

    def test_attempt_limit(self):
        job = self.api.job(self.rid)
        job.update(status="processing", attempts=2)
        self.api.save(job)
        self.api.process(self.rid)
        self.assertEqual(self.api.job(self.rid)["error"]["code"], "INTERRUPTED")
        self.engine.index.assert_not_called()

    def test_bad_audio_then_retry(self):
        self.engine.index.side_effect = Problem(422, "NO_SPEECH", "무음")
        self.api.process(self.rid)
        self.assertEqual(self.api.job(self.rid)["status"], "failed")
        job, reused = self.api.create(self.blob, "다시.wav", "test2")
        self.assertFalse(reused)
        self.assertEqual(job["attempts"], 0)

    def test_aged_out(self):
        job = self.api.job(self.rid)
        job.update(created_at="2020-01-01T00:00:00+00:00")
        self.api.save(job)
        self.api.reconcile()
        self.assertEqual(len(self.api.list()), 0)
        self.assertFalse(list((self.store.root / "audio").iterdir()))

    def test_invalid_id(self):
        with self.assertRaises(Problem):
            self.api.job("../foo")
        self.api.process({"arbitrary": "value"})
        self.assertEqual(len(self.api.list()), 1)

    def test_missing_audio(self):
        self.store.remove("audio/" + self.rid + ".wav")
        self.api.process(self.rid)
        self.assertEqual(self.api.job(self.rid)["error"]["code"], "MISSING_AUDIO")


class AudioTests(unittest.TestCase):
    def test_parallel_log_lines(self):
        captured = io.StringIO()
        with redirect_stdout(captured), ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda i: log("test", status=i), range(200)))
        records = [json.loads(line) for line in captured.getvalue().splitlines()]
        self.assertEqual(sorted(item["status"] for item in records), list(range(200)))

    def test_duration_and_validation(self):
        self.assertEqual(len(decode(wav(181))[0]), RATE*181)
        with unittest.mock.patch("app.engine.MAX_SECONDS", 1):
            with self.assertRaises(Problem) as caught:
                decode(wav(2))
            self.assertEqual(caught.exception.code, "TOO_LONG")
        for b, code in [(b"", "EMPTY"), (b"bad", "DECODE_FAILED"),
                        (bytes(MAX_BYTES + 1), "TOO_LARGE")]:
            with self.subTest(code=code), self.assertRaises(Problem) as e:
                decode(b)
            self.assertEqual(e.exception.code, code)

    def test_monotonic_ranges(self):
        for seconds in [1, 24, 25, 26, 180]:
            a = np.ones(RATE*seconds + 7, np.float32)
            a[12*RATE:16*RATE] = 0
            parts = list(blocks(a))
            self.assertEqual(parts[0][0], 0)
            self.assertEqual(parts[-1][1], len(a))
            self.assertTrue(all(end == start for (_, end), (start, _) in zip(parts, parts[1:])))
            self.assertTrue(all(0 < b-a <= RATE*25 for a, b in parts))

    def test_clamp_seek_and_reject(self):
        rows = utterances([(.1, 1.2, "잠시만요.", True), (3, 5, "지금 시작합니다.", True)])
        scores = [.95, .44, .83, .62]
        hits = rank(rows, "잠깐", scores)
        self.assertEqual(hits[0]["playback_start"], 0)
        self.assertEqual(rank(rows, "다른 주제", [.2]*4), [])

    def test_numeric_evidence(self):
        rows = utterances([(0., 3., "버스 타고 이동할 거예요.", True)])
        self.assertFalse(rank(rows, "버스 요금이 얼마예요?", [.96, .92]))
        self.assertFalse(rank(rows, "버스는 몇 시에 출발해요?", [.96, .92]))
        rows[0]["text"] = "버스 요금은 천오백 원이고 오전 9시에 출발합니다."
        self.assertTrue(rank(rows, "버스 요금이 얼마예요?", [.90, .93]))
        self.assertTrue(rank(rows, "몇 시에 출발해요?", [.90, .93]))
        self.assertTrue(rank(rows, "얼마나 오래 있었지?", [.90, .93]))
