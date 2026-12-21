#!/usr/bin/env python
"""Pack the project into a zip to try it on another PC.

    python scripts/esporta.py

Writes export/coc-advisor-<date>.zip with the code, avvia.bat and the
instructions, under one coc-advisor/ folder. Leaves out what belongs to this
PC: the .venv (it holds absolute paths and is rebuilt by avvia.bat), the
day's tallies and logs in stato/, the captures, and impostazioni.json.
"""
from __future__ import annotations

import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
TOP = "coc-advisor"

FILES = ("avvia.bat", "LEGGIMI.txt", "requirements.txt", "pyproject.toml",
         "HANDOFF.md", "README.md")
FOLDERS = ("src", "scripts")
SKIP_PARTS = {"__pycache__", ".pytest_cache"}
SKIP_SUFFIXES = {".pyc", ".pyo"}


def wanted(path: Path) -> bool:
    return (path.is_file() and not SKIP_PARTS & set(path.parts)
            and path.suffix not in SKIP_SUFFIXES)


def main() -> int:
    out_dir = HERE / "export"
    out_dir.mkdir(exist_ok=True)
    target = out_dir / f"coc-advisor-{time.strftime('%Y-%m-%d')}.zip"
    paths = [HERE / name for name in FILES if (HERE / name).exists()]
    for folder in FOLDERS:
        paths += sorted(p for p in (HERE / folder).rglob("*") if wanted(p))
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in paths:
            zf.write(path, f"{TOP}/{path.relative_to(HERE).as_posix()}")
    size = target.stat().st_size / 1024
    print(f"{len(paths)} file in {target} ({size:.0f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
