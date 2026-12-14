"""Configure the two optional buttons in the copy built into the container."""
from pathlib import Path
import re

root = Path(__file__).resolve().parents[1] / "app" / "static"
page = root / "index.html"
html = page.read_text(encoding="utf-8")
if not all((root / (n + ".wav")).is_file() for n in ("calendar", "exhibit")):
    reduced, count = re.subn(r'<section class="try-files".*?</section>', "", html, flags=re.S)
    if count != 1:
        raise RuntimeError("Unexpected sample selector")
    page.write_text(reduced, encoding="utf-8")
