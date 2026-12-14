"""Build a file installer and an AnkiWeb upload with legacy conflict metadata."""
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

root = Path(__file__).resolve().parent
source = root / "rebuild_filtered_daily"
dist = root / "dist"
dist.mkdir(exist_ok=True)
for web in (False, True):
    target = dist / ("ankiweb-upload.ankiaddon" if web else "rebuild_filtered_daily.ankiaddon")
    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        for name in ("__init__.py", "addon.py", "options.py", "config.json"):
            archive.write(source / name, name)
        if web:
            # The AnkiWeb installer replaces package with its numeric ID.
            # Never make the local package conflict with itself.
            manifest = json.loads((source / "manifest.json").read_text())
            manifest["conflicts"] = [manifest["package"]]
            manifest["package"] += "_web"
            archive.writestr("manifest.json", json.dumps(manifest, indent=2))
        else:
            archive.write(source / "manifest.json", "manifest.json")
    print(target)
