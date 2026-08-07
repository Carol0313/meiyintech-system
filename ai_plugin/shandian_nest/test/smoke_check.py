# -*- coding: utf-8 -*-
"""Smoke checks for plugin rules (ASCII-safe header)."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parents[1]))

from utils.plate_type_rules import get_spacing_mm  # noqa: E402


def parse_batch_prefix(folder_or_name: str) -> str:
    name = str(folder_or_name or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r"\.(pdf|ai|eps)$", "", name, flags=re.I)
    name = re.sub(r"-(阳片|阴片)(-挂网\d+)?$", "", name, flags=re.I)
    return name.strip()


def main() -> None:
    assert get_spacing_mm("3.0", "3.0", "镁", "镁") == 15
    assert get_spacing_mm("1.5", "2.0", "镁", "镁") == 20
    assert parse_batch_prefix(r"D:\job\广州-0807002-阳片") == "广州-0807002"

    node = None
    for cand in ("node", r"C:\Program Files\nodejs\node.exe"):
        try:
            subprocess.run([cand, "-v"], check=True, capture_output=True)
            node = cand
            break
        except Exception:
            continue

    if node:
        smoke = ROOT / "test" / "packer_smoke.js"
        subprocess.check_call([node, str(smoke)])
        print("node smoke OK")
    else:
        print("node not found — skipped JS smoke; Python rule checks OK")

    print("OK")


if __name__ == "__main__":
    main()
