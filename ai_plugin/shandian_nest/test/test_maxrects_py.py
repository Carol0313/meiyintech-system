"""冒烟：Python 版 MaxRects BSSF（与 js/maxrects.js 同口径）+ 规则解析。"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field


@dataclass
class FreeRect:
    x: float
    y: float
    w: float
    h: float


@dataclass
class MaxRectsPacker:
    bin_w: float
    bin_h: float
    free: list = field(default_factory=list)
    placed: list = field(default_factory=list)

    def __post_init__(self):
        if not self.free:
            self.free = [FreeRect(0, 0, self.bin_w, self.bin_h)]

    def _score(self, fr: FreeRect, w: float, h: float):
        leftover_h = abs(fr.h - h)
        leftover_w = abs(fr.w - w)
        return min(leftover_h, leftover_w), max(leftover_h, leftover_w)

    def _find(self, w: float, h: float, allow_rotate: bool):
        best = None
        cands = [(w, h, 0)]
        if allow_rotate and w != h:
            cands.append((h, w, 90))
        for fr in self.free:
            for cw, ch, rot in cands:
                if cw <= fr.w + 1e-9 and ch <= fr.h + 1e-9:
                    short, long = self._score(fr, cw, ch)
                    if best is None or short < best[0] - 1e-9 or (
                        abs(short - best[0]) < 1e-9 and long < best[1]
                    ):
                        best = (short, long, fr.x, fr.y, cw, ch, rot)
        return best

    def _prune(self, rects):
        out = []
        for i, a in enumerate(rects):
            if a.w <= 1e-9 or a.h <= 1e-9:
                continue
            contained = False
            for j, b in enumerate(rects):
                if i == j:
                    continue
                if (
                    a.x >= b.x - 1e-9
                    and a.y >= b.y - 1e-9
                    and a.x + a.w <= b.x + b.w + 1e-9
                    and a.y + a.h <= b.y + b.h + 1e-9
                ):
                    contained = True
                    break
            if not contained:
                out.append(a)
        return out

    def _split(self, used: FreeRect):
        nxt = []
        for fr in self.free:
            if (
                used.x >= fr.x + fr.w
                or used.x + used.w <= fr.x
                or used.y >= fr.y + fr.h
                or used.y + used.h <= fr.y
            ):
                nxt.append(fr)
                continue
            if used.x > fr.x + 1e-9:
                nxt.append(FreeRect(fr.x, fr.y, used.x - fr.x, fr.h))
            if used.x + used.w < fr.x + fr.w - 1e-9:
                nxt.append(FreeRect(used.x + used.w, fr.y, fr.x + fr.w - (used.x + used.w), fr.h))
            if used.y > fr.y + 1e-9:
                nxt.append(FreeRect(fr.x, fr.y, fr.w, used.y - fr.y))
            if used.y + used.h < fr.y + fr.h - 1e-9:
                nxt.append(FreeRect(fr.x, used.y + used.h, fr.w, fr.y + fr.h - (used.y + used.h)))
        self.free = self._prune(nxt)

    def insert(self, item_id, w, h, allow_rotate=True):
        found = self._find(w, h, allow_rotate)
        if not found:
            return None
        _, _, x, y, pw, ph, rot = found
        placed = {"id": item_id, "x": x, "y": y, "width": pw, "height": ph, "rotation": rot}
        self.placed.append(placed)
        self._split(FreeRect(x, y, pw, ph))
        return placed


def parse_batch_prefix(folder_or_name: str) -> str:
    name = str(folder_or_name or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r"\.(pdf|ai|eps)$", "", name, flags=re.I)
    name = re.sub(r"-(阳片|阴片)(-挂网\d+)?$", "", name, flags=re.I)
    return name.strip()


def main():
    assert parse_batch_prefix(r"D:\job\广州-0807002-阳片") == "广州-0807002"
    packer = MaxRectsPacker(610, 914)
    spacing = 15
    items = []
    for i in range(12):
        items.append((f"p{i}", 80 + (i % 5) * 10 + spacing, 50 + (i % 3) * 15 + spacing))
    items.sort(key=lambda t: t[1] * t[2], reverse=True)
    for iid, w, h in items:
        assert packer.insert(iid, w, h, True), iid
    assert len(packer.placed) == 12
    print("placed", len(packer.placed), "free_rects", len(packer.free))
    print("OK")


if __name__ == "__main__":
    main()
