"""Score an immutable question set against a running Oto. Standard library only."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import statistics as stats
import time
from client import Client

ROOT = Path(__file__).resolve().parents[1]


def score(q, matches):
    rows = [{"segment_id": m["segment_id"], "start": m["start"], "end": m["end"],
             "playback_start": m["playback_start"], "score": m["score"]} for m in matches]
    if q["start"] is None:
        return {"absent": True, "rejected": not matches, "candidates": rows}
    first = None
    for rank, m in enumerate(rows, 1):
        overlap = min(m["end"], q["end"]) - max(m["start"], q["start"])
        m["overlap"] = round(max(0, overlap), 3)
        if first is None and m["overlap"] >= 1:
            first = rank
    delta = round(abs(rows[first-1]["playback_start"] - q["start"]), 3) if first else None
    return {"absent": False, "first_hit": first, "delta_s": delta, "candidates": rows}


def summarize(records):
    related = [r for r in records if not r["absent"]]
    unrelated = [r for r in records if r["absent"]]
    deltas = [r["delta_s"] for r in related if r["first_hit"]]
    return {"positive": len(related), "hit_at_1": sum(r["first_hit"] == 1 for r in related),
            "hit_at_3": len(deltas), "negative": len(unrelated),
            "rejected": sum(r["rejected"] for r in unrelated),
            "hit_seek_le_3s": sum(x <= 3 for x in deltas),
            "hit_median_seek_error_s": round(stats.median(deltas), 3) if deltas else None,
            "hit_max_seek_error_s": max(deltas, default=None)}


def evaluate(url, dataset, audio, out, allow_reuse, environment):
    if out.exists():
        raise FileExistsError(out)
    c = Client(url)
    health = c.call("GET", "/health")[1]
    if not health["ready"] or health["storage"] != "local":
        raise RuntimeError("Corpus evaluation requires local storage. No recordings were sent.")
    path = ROOT / "evaluation" / (dataset + ".jsonl")
    by_file = defaultdict(list)
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        q = json.loads(line)
        by_file[q["file"]].append((i, q))
    report = dict(dataset=dataset, label_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                  model_version=health["model_version"], environment=environment, storage=health["storage"],
                  started_at=datetime.now(timezone.utc).isoformat(), files=[], records=[])
    for file, queries in sorted(by_file.items()):
        p = audio / file
        start = time.monotonic()
        status, rsp = c.upload(p)
        if rsp["reused"] and not allow_reuse:
            raise RuntimeError("Already indexed. Use a dedicated empty test volume or --allow-reuse.")
        rid = rsp["recording"]["id"]
        detail = c.wait(rid)
        wall = round((time.monotonic() - start) * 1000)
        item = detail["recording"]
        entry = {k: item[k] for k in ("duration_seconds", "asr_ms", "index_ms", "processing_ms", "attempts")}
        report["files"].append(dict(file=file, audio_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
                                    upload_status=status, reused=rsp["reused"], wall_ms=wall,
                                    segments=len(detail["segments"]), **entry))
        print(file, wall, "ms", flush=True)
        for i, q in queries:
            result = c.search(rid, q["question"])
            assert report["model_version"] == result["model_version"]
            rec = score(q, result["matches"])
            report["records"].append(dict(number=i, file=file, search_ms=result["search_ms"], **rec))
    report["summary"] = summarize(report["records"])
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf8", newline="\n") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(report["summary"])


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://127.0.0.1:8876")
    p.add_argument("--dataset", choices=["holdout"], required=True)
    p.add_argument("--audio", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--allow-reuse", action="store_true")
    p.add_argument("--environment", default="local Docker")
    evaluate(**vars(p.parse_args()))
