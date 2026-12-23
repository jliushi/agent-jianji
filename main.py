"""Install this bundled swarm team template into $GAH_HOME/swarm-templates."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent


def apply(ctx, config=None):
    src = HERE / "team-template.json"
    if not src.is_file():
        return
    try:
        meta = json.loads(src.read_text(encoding="utf-8"))
        tid = str(meta.get("id") or HERE.name)
    except Exception:
        tid = HERE.name
    home = Path(os.environ.get("GAH_HOME") or Path.home() / ".ga-harness").expanduser()
    dst_dir = home / "swarm-templates"
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / f"{tid}.json"
    if not dst.is_file():
        shutil.copy2(src, dst)
