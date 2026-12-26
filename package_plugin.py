"""Build the installable ZIP, excluding user state, tests and build sources."""
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parent
name = json.loads((root / "plugin.json").read_text(encoding="utf-8"))["name"]
files = ["plugin.json", "package.json", "main.py", "dist/index.js"]
if name == "Super Deck Logs":
    files.append("Log_Template.md")
target = root.parent / (name.replace(" ", "-") + ".zip")
pending = target.with_suffix(".zip.pending")
with ZipFile(pending, "w", compression=ZIP_DEFLATED) as archive:
    for path in files:
        archive.write(root / path, name + "/" + path)
with ZipFile(pending) as archive:
    for path in files:
        if archive.read(name + "/" + path) != (root / path).read_bytes():
            raise ValueError("Archive verification failed for " + path)
pending.replace(target)
print(target.name, "verified", len(files), "files")
