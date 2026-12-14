"""Rebuild or verify the four Oto holdout clips. No model calls or downloads."""

import argparse
import hashlib
import json
import math
import re
import sys
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVALUATION = HERE.parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(EVALUATION))
from prepare_audio import RATE, check, digest, prepare


def metadata():
    data = json.loads((HERE / "manifest.json").read_text("utf-8"))
    check(data["dataset_version"] == "oto-seoul-holdout-v1", "Unexpected dataset")
    seen = set()
    for path, count in (("manifest.json", 8), ("confirm/manifest.json", 4)):
        old = json.loads((EVALUATION / path).read_text("utf-8"))
        check(data["archives_sha256"] == old["archives_sha256"], "Different corpus archives")
        ids = {row["source"][:3] for row in old["clips"].values()}
        check(len(ids) == len(old["clips"]) == count and ids.isdisjoint(seen),
              f"Unexpected overlap in {path}")
        seen.update(ids)
    clips = data["clips"]
    files = {f"holdout{i:02d}.wav" for i in range(1, 5)}
    check(set(clips) == files, "Expected 4 holdout files")
    new = {row["source"][:3] for row in clips.values()}
    check(len(new) == 4 and new.isdisjoint(seen), "Reused interviewee")

    text = (EVALUATION / "holdout.jsonl").read_text("utf-8")
    check(hashlib.sha256(text.encode("utf-8")).hexdigest() == data["questions_sha256"]["holdout"],
          "Question file changed")
    batches, questions = {}, set()
    for line in text.splitlines():
        row = json.loads(line)
        check(set(row) == {"file", "question", "start", "end", "evidence"}, "Unexpected fields")
        question = row["question"].strip()
        check(question and question not in questions and len(question) <= 300,
              "Invalid or duplicate question")
        questions.add(question)
        batches.setdefault(row["file"], []).append(row)
    check(set(batches) == files, "Bad WAV references")
    for name, clip in clips.items():
        check(re.fullmatch(r"s\d\d[fm][234]\d[fm][1-6]", clip["source"]), "Bad source ID")
        check(math.isfinite(clip["begin"]) and clip["begin"] >= 0 and 120 <= clip["duration"] <= 180,
              f"Invalid clip length in {name}")
        rows = batches[name]
        check(len(rows) == len(clip["intervals"]) == 6, f"Expected 6 questions in {name}")
        check(clip["intervals"].count(None) == 2, f"Expected 2 negatives in {name}")
        previous_end = 0
        for row, pair in zip(rows, clip["intervals"]):
            if pair is None:
                check(row["start"] is row["end"] is None and row["evidence"] == "",
                      f"Negative contains an answer in {name}")
                continue
            check(len(pair) == 2 and all(type(ix) is int for ix in pair) and 1 <= pair[0] <= pair[1],
                  f"Bad TextGrid interval in {name}")
            check(row["evidence"].strip() and previous_end <= row["start"] < row["end"] <= clip["duration"]
                  and row["end"] - row["start"] >= 1, f"Invalid answer in {name}")
            previous_end = row["end"]
    return data, batches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--source", type=Path, help="Directory with label.tgz and sound.tgz")
    mode.add_argument("--verify-only", action="store_true", help="Check existing WAV and references")
    parser.add_argument("--output", required=True, type=Path, help="Directory for local WAV files")
    args = parser.parse_args()
    data, rows = metadata()
    if args.source:
        args.output.mkdir(exist_ok=True, parents=True)
        prepare(args, data, rows)
    for filename, clip in data["clips"].items():
        path = args.output / filename
        check(digest(path) == clip["wav_sha256"], f"SHA-256 mismatch for {filename}")
        with wave.open(str(path), "rb") as wav:
            check((wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getcomptype())
                  == (RATE, 1, 2, "NONE"), f"Bad PCM format in {filename}")
            check(wav.getnframes() == clip["duration"] * RATE and path.stat().st_size < 10_000_000,
                  f"Bad size or duration for {filename}")
        print(f"{filename}  {clip['duration']} s  SHA256 {clip['wav_sha256'][:12]}")
    duration = sum(c["duration"] for c in data["clips"].values())
    print(f"{data['dataset_version']}: {duration} s, 4 WAV, 4 new interviewees, 16 answerable + 8 no-answer.")


if __name__ == "__main__":
    main()
