"""Fetch pinned public models, or check a local cache before building an image."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def prepare(target, source=None, offline=False):
    lock = json.loads((ROOT / "models.lock.json").read_text(encoding="utf-8"))
    assert hashlib.sha256(json.dumps(lock["models"], sort_keys=True).encode()).hexdigest() == lock["fingerprint"]
    for model in lock["models"]:
        for name, expected in model["sha256"].items():
            p = target / model["folder"] / name
            if p.exists() and digest(p) == expected:
                continue
            print("Checking", model["repo"], name, flush=True)
            if offline and not source:
                raise RuntimeError(f"Missing or unexpected file {p}")
            p.parent.mkdir(exist_ok=True, parents=True)
            tmp = p.with_suffix(p.suffix + ".partial")
            if source:
                shutil.copyfile(source / model["folder"] / name, tmp)
            else:
                url = "https://huggingface.co/{}/resolve/{}/{}".format(model["repo"], model["revision"], name)
                for attempt in range(3):
                    try:
                        with urllib.request.urlopen(url, timeout=180) as response, tmp.open("wb") as f:
                            shutil.copyfileobj(response, f)
                        break
                    except OSError:
                        if attempt == 2:
                            raise
                        time.sleep(2 ** attempt)
            if digest(tmp) != expected:
                raise RuntimeError(f"Checksum mismatch for {p}")
            os.replace(tmp, p)
    print("Verified", len(lock["models"]), "checkpoints", lock["fingerprint"][:12])


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--target", type=Path, default=ROOT / "models")
    cli.add_argument("--source", type=Path)
    cli.add_argument("--offline", action="store_true")
    prepare(**vars(cli.parse_args()))
