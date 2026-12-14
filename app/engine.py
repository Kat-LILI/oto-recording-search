"""Time-aligned indexing. All indices and seeks refer to the untrimmed original."""
from pathlib import Path
import hashlib
import io
import wave
import json
import os
import re
import threading
import time

import av
import numpy as np

from .retrieval import RULES, neighbours, rank
from .schedule import intent, timeline, add_context

ROOT = Path(__file__).resolve().parents[1]
MODELS = Path(os.getenv("OTO_MODELS", ROOT / "models"))
LOCK = json.loads((ROOT / "models.lock.json").read_text("utf-8"))
RATE = 16000
MAX_BYTES = 100 * 1024 * 1024
MAX_SECONDS = 3600
ASR_BLOCK = 25
PAUSE = .60
UTTERANCE = 8
INDEX_VERSION = "v3.1-" + LOCK["fingerprint"][:12]
_policy = Path(__file__).with_name("retrieval.py").read_text("utf-8") + json.dumps(RULES, sort_keys=True)
_policy += Path(__file__).with_name("schedule.py").read_text("utf-8")
VERSION = "v3.5-" + LOCK["fingerprint"][:12] + "-" + hashlib.sha256(_policy.encode()).hexdigest()[:8]


class Problem(Exception):
    def __init__(self, status, code, message):
        self.status, self.code, self.message = status, code, message
        super().__init__(message)

    def detail(self):
        return {"code": self.code, "message": self.message}


FORMATS = {"m4a": "audio/mp4", "mp3": "audio/mpeg", "wav": "audio/wav",
           "aac": "audio/aac", "flac": "audio/flac", "ogg": "audio/ogg"}
PREVIEW = {"m4a", "aac", "ogg", "flac"}


def container(blob):
    if blob[:4] in (b"RIFF", b"RF64", b"RIFX") and blob[8:12] == b"WAVE":
        return "wav"
    if blob[:4] == b"fLaC":
        return "flac"
    if blob[:4] == b"OggS":
        return "ogg"
    if blob[4:8] == b"ftyp":
        return "m4a"
    off = 0
    if blob[:3] == b"ID3" and len(blob) >= 10:
        for v in blob[6:10]:
            off = off * 128 + (v & 127)
        off += 10
    if len(blob) > off+1 and blob[off] == 255 and blob[off+1] & 0xF6 == 0xF0:
        return "aac"
    if off or (len(blob) > 1 and blob[0] == 255 and blob[1] & 224 == 224):
        return "mp3"
    raise ValueError("header")


def pcm16(blob):
    """Limit actual decoded samples regardless of the extension or claimed duration."""
    if not blob:
        raise Problem(422, "EMPTY", "파일이 비어 있습니다. 다른 녹음을 선택해 주세요.")
    if len(blob) > MAX_BYTES:
        raise Problem(413, "TOO_LARGE", "100 MiB 이하의 녹음을 선택해 주세요.")
    try:
        fmt = container(blob)
        raw = bytearray()
        demux = "mov" if fmt == "m4a" else fmt
        with av.open(io.BytesIO(blob), format=demux, options={"protocol_whitelist": "file"}) as src:
            if len(src.streams.audio) != 1 or any(
                    not (v.disposition & av.stream.Disposition.attached_pic) for v in src.streams.video):
                raise Problem(415, "BAD_TYPE", "영상이 없는 단일 오디오 녹음을 선택해 주세요.")
            stream = src.streams.audio[0]
            codec = stream.codec_context.name
            allowed = {"m4a": {"aac", "alac"}, "ogg": {"vorbis", "opus", "flac"},
                       "aac": {"aac"}, "flac": {"flac"}, "mp3": {"mp3", "mp3float"}}
            if fmt in allowed and codec not in allowed[fmt]:
                raise Problem(415, "BAD_TYPE", "지원되지 않는 오디오 코덱입니다.")
            rs = av.AudioResampler(format="s16", layout="mono", rate=RATE)
            # AAC encoders may pad the final frame. Respect a shorter MP4 edit duration.
            limit = RATE * MAX_SECONDS
            padding = int(.15 * RATE) if codec == "aac" else 0
            def collect(frame):
                for block in rs.resample(frame):
                    if len(raw)//2 + block.samples > limit + padding:
                        raise Problem(422, "TOO_LONG", "60분 이내의 녹음을 선택해 주세요.")
                    raw.extend(memoryview(block.planes[0])[:2*block.samples])
            for frame in src.decode(audio=0):
                collect(frame)
            collect(None)
            if fmt == "m4a" and codec == "aac" and stream.duration and stream.time_base:
                advertised = round(stream.duration * stream.time_base * RATE)
                if 0 < len(raw)//2 - advertised <= padding:
                    del raw[2*advertised:]
            # Some recorders include encoder priming in the MP4 timeline.
            # Retain the last syllable. The 150 ms allowance is AAC-only.
        if len(raw) < RATE * 2 // 5:
            raise ValueError("short")
        return raw, fmt
    except Problem:
        raise
    except Exception as exc:
        raise Problem(422, "DECODE_FAILED", "녹음을 읽지 못했습니다. 파일이 손상되지 않았는지 확인해 주세요.") from exc


def wav_preview(raw):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, RATE, 0, "NONE", ""))
        w.writeframes(raw)
    return out.getvalue()


def decode(blob):
    raw, fmt = pcm16(blob)
    pcm = np.frombuffer(raw, dtype="<i2").astype("float32")
    pcm /= 32768.0
    return pcm, fmt


def sample_features(pcm):
    # Percentiles keep one loud click from flattening the complete display.
    bins = 256
    # Same zero padding and percentiles as before, without copying an entire hour.
    width = (len(pcm) + bins - 1) // bins
    peaks = np.zeros(bins)
    for i in range(bins):
        part = np.abs(pcm[i*width:(i+1)*width])
        if len(part):
            if len(part) < width:
                part = np.pad(part, (0, width - len(part)))
            peaks[i] = np.percentile(part, 96)
    return np.round(np.minimum(1, np.sqrt(peaks / max(.0005, np.percentile(peaks, 98)))), 3).tolist()


def blocks(pcm):
    width = RATE // 50
    n = len(pcm)
    frames = pcm[:n // width * width].reshape(-1, width)
    batches = np.array_split(frames, max(1, len(frames)//3000))
    rms = np.sqrt(np.concatenate([np.mean(batch * batch, axis=1) for batch in batches]))
    quiet = rms < max(.001, .08 * np.quantile(rms, .90))
    edges = np.flatnonzero(np.diff(np.r_[0, quiet, 0]))
    pauses = [(l+r)//2 * width for l, r in edges.reshape(-1, 2) if r-l >= 16]
    begin = 0
    while begin < n:
        end = min(n, begin + ASR_BLOCK * RATE)
        if end < n:
            # Preserve all samples, even if there is no long pause.
            valid = [i for i in pauses if begin + 10*RATE <= i <= end]
            if valid:
                end = valid[-1]
            else:
                i = end // width
                end = (i - 80 + int(np.argmin(rms[i-80:i]))) * width
        yield begin, end
        begin = end


def utterances(words):
    """A short seekable unit is different from its neighbouring search context."""
    result, group = [], []

    def emit():
        if not group:
            return
        s = re.sub(r"\s+", " ", "".join(w[2] for w in group)).strip()
        if s and re.search(r"[가-힣A-Za-z0-9]", s):
            result.append(dict(id=len(result), start=round(group[0][0], 3),
                               end=round(group[-1][1], 3), text=s))
        group.clear()

    for start, end, token, boundary in words:
        if end <= start or not token.strip():
            continue
        if group and (start - group[-1][1] >= PAUSE or
                      end - group[0][0] > UTTERANCE or
                      (group[-1][3] and start-group[0][0] >= 1.6) or
                      re.search(r"[.!?。…][”’]?$", group[-1][2].strip())):
            emit()
        group.append((start, end, token, boundary))
    emit()
    return result


def texts(rows):
    for i, row in enumerate(rows):
        left, right = neighbours(rows, i)
        yield " ".join(v for v in (left, row["text"], right) if v)


def elapsed(t):
    return round((time.perf_counter() - t) * 1000)


class Engine:
    def __init__(self):
        self.progress = None
        self.asr_lock = threading.Lock()
        self.text_lock = threading.Lock()

    def load(self):
        from faster_whisper import WhisperModel
        import torch
        from transformers import AutoTokenizer, AutoModel
        self.torch = torch
        threads = int(os.getenv("OTO_CPU_THREADS", "2"))
        torch.set_num_threads(threads)
        self.asr = WhisperModel(str(MODELS / "whisper-base"), device="cpu", compute_type="int8",
                                cpu_threads=threads, num_workers=1, local_files_only=True)
        self.tokenizer = AutoTokenizer.from_pretrained(str(MODELS / "e5-small"), local_files_only=True)
        self.model = AutoModel.from_pretrained(str(MODELS / "e5-small"), local_files_only=True,
                                              use_safetensors=True).eval()
        self.encode(["준비 확인"], "query")

    def encode(self, strings, kind):
        vectors = []
        with self.text_lock, self.torch.inference_mode():
            for i in range(0, len(strings), 24):
                encoded = self.tokenizer([kind + ": " + s for s in strings[i:i+24]],
                                         truncation=True, max_length=256, padding=True, return_tensors="pt")
                hidden = self.model(**encoded).last_hidden_state
                mask = encoded["attention_mask"].unsqueeze(-1)
                avg = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1)
                vectors.append(self.torch.nn.functional.normalize(avg, dim=1).cpu().numpy())
        return np.concatenate(vectors)

    def transcribe(self, pcm):
        words = []
        with self.asr_lock:
            for a, b in blocks(pcm):
                if self.progress:
                    self.progress(2 + int(91*a/len(pcm)))
                if float(np.max(np.abs(pcm[a:b]))) < .002:
                    continue
                spans, _ = self.asr.transcribe(pcm[a:b], language="ko", beam_size=5,
                                               word_timestamps=True, temperature=0,
                                               condition_on_previous_text=False, vad_filter=False)
                for span in spans:
                    items = span.words or [span]
                    for j, w in enumerate(items):
                        fragment = getattr(w, "word", None) or span.text
                        if j == 0 and not fragment.startswith(" "):
                            fragment = " " + fragment
                        words.append((a/RATE+max(0, w.start), min(b/RATE, a/RATE+w.end),
                                      fragment, j == len(items)-1))
        rows = utterances(words)
        if not rows:
            raise Problem(422, "NO_SPEECH", "인식할 수 있는 발언이 없습니다. 목소리가 담긴 파일을 선택해 주세요.")
        return rows

    def index(self, blob):
        t = time.perf_counter()
        pcm, _ = decode(blob)
        a = time.perf_counter()
        rows = self.transcribe(pcm)
        if self.progress:
            self.progress(94)
        asr_ms = elapsed(a)
        e = time.perf_counter()
        enc = self.encode([r["text"] for r in rows]+list(texts(rows)), "passage")
        if self.progress:
            self.progress(98)
        return dict(segments=rows, peaks=sample_features(pcm), vectors=np.round(enc, 6).astype(float).round(6).tolist(),
                    asr_ms=asr_ms, index_ms=elapsed(e), processing_ms=elapsed(t))

    def query_vector(self, question):
        return self.encode([question], "query")[0]

    def search(self, index, question, *, vector=None):
        mode = intent(question)
        if mode:
            return timeline(index["segments"], mode)
        if vector is None:
            vector = self.query_vector(question)
        scores = np.asarray(index["vectors"], dtype=np.float32) @ vector
        return add_context(index["segments"], rank(index["segments"], question, scores))
