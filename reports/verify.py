"""Recalculate the published metrics from the saved, non-audio records."""
from hashlib import sha256
import json
from pathlib import Path

root = Path(__file__).resolve().parents[1]


def require(condition, where):
    if not condition:
        raise ValueError(where)


def verify():
    data = json.loads((root / "reports/holdout.json").read_text("utf-8"))
    raw = (root / "evaluation/holdout.jsonl").read_bytes()
    require(sha256(raw).hexdigest() == data["label_sha256"], "question set")
    labels = [json.loads(line) for line in raw.decode().splitlines()]
    require(len(labels) == len(data["records"]) == 24, "number of records")
    totals = dict(positive=0, negative=0, hit_at_1=0, hit_at_3=0, rejected=0, hit_seek_le_3s=0)
    seen = set()
    for item in data["records"]:
        n = item["number"]
        require(1 <= n <= len(labels) and n not in seen, "question number")
        seen.add(n)
        label = labels[n - 1]
        hits = item["candidates"]
        require(item["file"] == label["file"] and len(hits) <= 3, "input and candidates")
        if label["start"] is None:
            totals["negative"] += 1
            totals["rejected"] += int(not hits)
            continue
        totals["positive"] += 1
        for rank, hit in enumerate(hits, 1):
            overlap = min(label["end"], hit["end"]) - max(label["start"], hit["start"])
            if overlap < 1:
                continue
            totals["hit_at_1"] += int(rank == 1)
            totals["hit_at_3"] += 1
            totals["hit_seek_le_3s"] += int(abs(label["start"] - hit["playback_start"]) <= 3)
            break
    for k, v in totals.items():
        require(data["summary"][k] == v, k)
    cloud = json.loads((root / "reports/aws.json").read_text("utf-8"))
    require(cloud["model_version"] == data["model_version"], "model version")
    require([e["status"] for e in cloud["events"]] == [202, 200, 200, 422], "HTTP statuses")
    require(cloud["time_to_ready_ms"] >= cloud["processing_ms"], "timing")
    print("Top 1: {hit_at_1}/{positive}, top 3: {hit_at_3}/{positive}, "
          "no answer: {rejected}/{negative}, seek within 3 s: {hit_seek_le_3s}/{hit_at_3}".format(**totals))
    print("AWS recorded time to ready: %.3f s" % (cloud["time_to_ready_ms"] / 1000))


if __name__ == "__main__":
    verify()
