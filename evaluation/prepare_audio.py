"""Rebuild the eight Oto excerpts from Seoul Corpus originals. See README.md."""

import argparse
import hashlib
import json
import math
import re
import shutil
import tarfile
import tempfile
import wave
import zipfile
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

HERE = Path(__file__).resolve().parent
RATE = 16000


def digest(file):
    with Path(file).open("rb") as src:
        h = hashlib.sha256()
        for block in iter(lambda: src.read(2**20), b""):
            h.update(block)
        return h.hexdigest()


def convert(src, target, begin, duration):
    """Extract on the native sample grid, then resample before PCM conversion."""
    with sf.SoundFile(src) as stream:
        rate = stream.samplerate
        if stream.channels != 1 or stream.format != "FLAC":
            raise ValueError("Expected original mono FLAC")
        stream.seek(round(begin * rate))
        length = round(duration * rate)
        samples = stream.read(length, dtype="float64")
        if len(samples) != length:
            raise ValueError("Excerpt exceeds source duration")
    factor = math.gcd(rate, RATE)
    pcm = resample_poly(samples, RATE // factor, rate // factor)
    pcm = np.rint(pcm[:round(duration * RATE)] * 32768).clip(-32768, 32767).astype("<i2")
    if len(pcm) != round(duration * RATE) or not pcm.any():
        raise ValueError("Invalid audio")
    with wave.open(str(target), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        out.writeframes(pcm.tobytes())


def check(ok, why):
    if not ok:
        raise ValueError(why)


def load_metadata():
    data = json.loads((HERE / "manifest.json").read_text("utf-8"))
    samples = data["clips"]
    required = {f"{split}{i:02d}.wav" for split in ("dev", "test") for i in range(1, 5)}
    check(len(samples) == 8 and set(samples) == required, "Expected 8 WAV records")
    ids = {item["source"][:3] for item in samples.values()}
    check(len(ids) == 8, "Reused interviewee")
    table = {}
    for split in ("dev", "test"):
        path = HERE / (split + ".jsonl")
        # Accept CRLF conversion of the repository on Windows.
        content = path.read_text("utf-8")
        check(hashlib.sha256(content.encode()).hexdigest() == data["questions_sha256"][split],
              f"Reference questions changed in {split}")
        for line in content.splitlines():
            row = json.loads(line)
            check(row["file"].startswith(split), "Wrong split")
            table.setdefault(row["file"], []).append(row)
    check(set(table) == required, "References missing")
    for name, item in samples.items():
        check(re.fullmatch(r"s\d\d[fm][234]\d[fm][1-6]", item["source"]), "Bad ID")
        check(120 <= item["duration"] <= 180, "Invalid clip length")
        rows = table[name]
        check(len(rows) == len(item["intervals"]) == 5, f"Expected 5 questions in {name}")
        check(sum(row["start"] is None for row in rows) == 1, f"Expected 1 negative in {name}")
        for row, bounds in zip(rows, item["intervals"]):
            if bounds is None:
                check(row["start"] is row["end"] is None and not row["evidence"],
                      "Negative row contains answer")
            else:
                check(row["evidence"] and 0 <= row["start"] < row["end"] <= item["duration"],
                      "Bad answer interval")
    return data, table


def check_textgrid(src, item, rows):
    """Check each chosen utterance boundary using the original orthographic tier."""
    tier = src.decode("utf-16").split("item [7]:")[-1]
    check('name = "utt.ortho."' in tier, "Missing orthographic tier")
    entries = re.findall(r"intervals \[(\d+)\]:\s+xmin = (\S+)\s+xmax = (\S+)", tier)
    times = {int(i): (float(start), float(end)) for i, start, end in entries}
    for row, bounds in zip(rows, item["intervals"]):
        if bounds is not None:
            i, j = bounds
            start = round(times[i][0] - item["begin"], 3)
            end = round(times[j][1] - item["begin"], 3)
            check((start, end) == (row["start"], row["end"]), f"Mismatch {item['source']} {bounds}")


def prepare(args, data, rows):
    with tempfile.TemporaryDirectory(dir=args.output) as temp_dir:
        scratch = Path(temp_dir)
        for name, archive in [("label.tgz", "label-TextGrid.zip"), ("sound.tgz", "sound-flac.zip")]:
            source = args.source / name
            check(digest(source) == data["archives_sha256"][name], f"Unexpected SHA-256 for {name}")
            with tarfile.open(source, "r:gz") as tar:
                member = tar.next()
                check(member and member.name == archive and member.isfile(), f"Invalid {name}")
                with tar.extractfile(member) as src, (scratch / archive).open("wb") as out:
                    shutil.copyfileobj(src, out, length=2**20)
            with zipfile.ZipFile(scratch / archive) as files:
                for wav, item in data["clips"].items():
                    if name == "label.tgz":
                        grid = files.read(item["source"] + ".TextGrid")
                        check_textgrid(grid, item, rows[wav])
                        continue
                    flac = scratch / (item["source"] + ".flac")
                    flac.write_bytes(files.read(flac.name))
                    check(digest(flac) == item["flac_sha256"], f"Changed original {flac.name}")
                    convert(flac, scratch / wav, item["begin"], item["duration"])
                    check(digest(scratch / wav) == item["wav_sha256"], f"PCM mismatch for {wav}")
                    if (args.output / wav).exists():
                        check(digest(args.output / wav) == item["wav_sha256"],
                              f"Unexpected existing file {wav}. Choose a different output folder.")
        for name in data["clips"]:
            if not (args.output / name).exists():
                with (args.output / name).open("xb") as out, (scratch / name).open("rb") as src:
                    shutil.copyfileobj(src, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--source", type=Path, help="Folder with label.tgz and sound.tgz")
    mode.add_argument("--verify-only", action="store_true", help="Verify WAV and question files")
    parser.add_argument("--output", required=True, type=Path, help="Local WAV folder")
    args = parser.parse_args()
    data, rows = load_metadata()
    if args.source:
        args.output.mkdir(exist_ok=True, parents=True)
        prepare(args, data, rows)
    for name, clip in data["clips"].items():
        file = args.output / name
        check(digest(file) == clip["wav_sha256"], f"Unexpected SHA-256 for {name}")
        with wave.open(str(file), "rb") as wav:
            check((wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (RATE, 1, 2), name)
            check(wav.getnframes() == clip["duration"] * RATE and file.stat().st_size < 10_000_000, name)
        print(f"{name}  {clip['duration']} s  SHA256 {clip['wav_sha256'][:12]}")
    print(f"{data['dataset_version']}: 8 WAV, 8 interviewees, 32 answerable + 8 no-answer questions.")


if __name__ == "__main__":
    main()
