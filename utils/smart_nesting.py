# -*- coding: utf-8 -*-
"""
智能拼版核心（平台内嵌版）：四种板材对比 + 最优推荐

规则（来自《闪电内部规则-设计》，图案↔图案净距）：
  同材质同厚度：1.5/2.0 → 10mm；3.0 及以上 → 15mm
  不同厚度或不同材质：20mm
输入 PDF 的红框已含 5mm 留边，故换算为「框↔框」间距：
  框间距 = max(0, 图案净距 - 2×框留边)
  即：同厚同材 1.5/2.0 → 0mm；3.0+ → 5mm；混拼 → 10mm

推荐口径（用户拍板）：板数 → 总用料面积 → 尾板利用率
板材规格（2026-08-14 拍板）：610×914 / 762×1016 / 600×1000 / 500×1000
"""

import math
from utils.rectpack import newPacker, SORT_AREA
from utils.rectpack.maxrects import MaxRectsBssf, MaxRectsBaf

BOARDS = [
    {"name": "610×914", "w": 610.0, "h": 914.0},
    {"name": "762×1016", "w": 762.0, "h": 1016.0},
    {"name": "600×1000", "w": 600.0, "h": 1000.0},
    {"name": "500×1000", "w": 500.0, "h": 1000.0},
]

SCALE = 10  # rectpack 用整数，0.1mm 精度


def parse_thickness(v):
    try:
        return float(str(v).replace("mm", "").strip())
    except (TypeError, ValueError):
        return None


def compute_frame_gap_mm(pieces, frame_margin_mm=5.0):
    """
    根据件清单决定统一的「框↔框」间距。
    返回 (gap_mm, 说明文字)
    """
    groups = set()
    for p in pieces:
        groups.add((str(p.get("material") or "").strip(),
                    parse_thickness(p.get("thickness"))))

    if len(groups) > 1:
        pattern_gap = 20.0
        reason = "不同厚度/材质混拼：图案净距 20mm"
    else:
        thk = list(groups)[0][1] if groups else None
        if thk is not None and thk >= 3.0:
            pattern_gap = 15.0
            reason = "同厚同材（%.1fmm ≥ 3.0）：图案净距 15mm" % thk
        else:
            pattern_gap = 10.0
            reason = "同厚同材（%s）：图案净距 10mm" % (
                ("%.1fmm" % thk) if thk else "未填厚度，按 1.5/2.0 档")

    gap = max(0.0, pattern_gap - 2 * frame_margin_mm)
    reason += " → 框间距 %.1fmm" % gap
    return gap, reason


def expand_pieces(pieces):
    """按数量展开成待排矩形列表（group = 聚簇分组键，通常为来源文件名）"""
    rects = []
    for p in pieces:
        qty = int(p.get("qty") or 1)
        for i in range(qty):
            rects.append({
                "rid": "%s#%d" % (p["piece_id"], i + 1),
                "piece_id": p["piece_id"],
                "group": str(p.get("group") or p["piece_id"]),
                "copy": i + 1,
                "w": float(p["w_mm"]),
                "h": float(p["h_mm"]),
            })
    return rects


def _pack_into_bins(rects, bin_w_mm, bin_h_mm, gap_mm, allow_rotate, max_bins,
                    pack_algo=MaxRectsBssf):
    """
    通用排箱：把矩形列表排进若干 bin（bin/矩形均已按 gap 外扩的口径传入）。
    返回 (bins, unplaced_rids)；bins = [[{rid,x,y,w,h,rotated}], ...]
    """
    packer = newPacker(
        sort_algo=SORT_AREA,
        pack_algo=pack_algo,
        rotation=allow_rotate,
    )
    for _ in range(max_bins):
        packer.add_bin(int(round(bin_w_mm * SCALE)), int(round(bin_h_mm * SCALE)))
    for r in rects:
        packer.add_rect(int(round((r["w"] + gap_mm) * SCALE)),
                        int(round((r["h"] + gap_mm) * SCALE)),
                        rid=r["rid"])
    packer.pack()

    srcmap = {r["rid"]: r for r in rects}
    bins, placed_ids = [], set()
    for b in packer:
        if len(b) == 0:
            continue
        items = []
        for rect in b:
            src = srcmap[rect.rid]
            pw = rect.width / SCALE - gap_mm
            ph = rect.height / SCALE - gap_mm
            items.append({
                "rid": rect.rid,
                "x": rect.x / SCALE,
                "y": rect.y / SCALE,
                "w": pw,
                "h": ph,
                "rotated": bool(abs(pw - src["w"]) > 0.15),  # 宽高对调即旋转
            })
            placed_ids.add(rect.rid)
        bins.append(items)
    unplaced = [r["rid"] for r in rects if r["rid"] not in placed_ids]
    return bins, unplaced


def _bins_bbox(bins):
    """每组 bin 的包围盒 [(bw, bh), ...]"""
    out = []
    for items in bins:
        bx0 = min(it["x"] for it in items)
        by0 = min(it["y"] for it in items)
        bw = max(it["x"] + it["w"] for it in items) - bx0
        bh = max(it["y"] + it["h"] for it in items) - by0
        out.append((bw, bh))
    return out


def _compact_score(bins):
    """
    紧凑度评分（越小越好）：包围面积 × 长宽比^0.5。
    纯面积最小会把 5 件排成一长条（面积最小但 5:1 极扁），
    师傅手工拼版的习惯是接近方形的紧凑块——面积主导、
    轻微惩罚过扁/过长的形状，二者兼顾。
    """
    score = 0.0
    for bw, bh in _bins_bbox(bins):
        if bw <= 0 or bh <= 0:
            continue
        aspect = max(bw, bh) / min(bw, bh)
        score += bw * bh * math.sqrt(aspect)
    return score


def _pack_group_compact(grects, eff_w_mm, eff_h_mm, gap_mm, allow_rotate,
                        max_bins=8):
    """
    组内密排（紧凑优先）：搜索多种料宽 × 两种排箱算法，
    按 _compact_score 取最优。直接整板宽排会得到「长条+尾巴」，
    这里用宽度搜索让小组件聚成接近方形的块。
    返回 (bins, unplaced_rids)。
    """
    if not grects:
        return [], []
    # 允许旋转时，件只需要 min(w,h) 的料宽就能放下（转到窄边朝横向）
    if allow_rotate:
        lo = max(min(r["w"], r["h"]) for r in grects)
    else:
        lo = max(r["w"] for r in grects)
    hi = max(eff_w_mm, lo)
    cands = set()
    if lo <= hi + 0.05:
        steps = 24
        for i in range(steps + 1):
            w = round(lo + (hi - lo) * i / steps, 1)
            if w <= eff_w_mm + 0.05:
                cands.add(w)
    # 加入「最宽几件并排」的宽度候选（按宽降序的前缀和）
    ws = sorted((r["w"] for r in grects), reverse=True)
    acc = 0.0
    for k, w in enumerate(ws[:12]):
        acc += w + (gap_mm if k > 0 else 0.0)
        if lo - 0.05 <= acc <= eff_w_mm + 0.05:
            cands.add(round(acc, 1))

    best = None
    for cw in sorted(cands):
        for algo in (MaxRectsBssf, MaxRectsBaf):
            bins, un = _pack_into_bins(grects, cw + gap_mm, eff_h_mm + gap_mm,
                                       gap_mm, allow_rotate, max_bins,
                                       pack_algo=algo)
            if un:
                continue
            score = _compact_score(bins)
            if best is None or score < best[0] - 1e-6:
                best = (score, bins)
    if best is not None:
        return best[1], []
    # 兜底：整板宽原样排（允许放不下 → 有 unplaced）
    return _pack_into_bins(grects, eff_w_mm + gap_mm, eff_h_mm + gap_mm,
                           gap_mm, allow_rotate, max_bins)


def pack_one_board(board, rects, gap_mm, edge_mm, allow_rotate, max_bins=100):
    """
    分组聚簇拼版（两级排箱）：
    1. 同一来源（piece_id）的件先组内密排成紧凑的块；组装不下整块板有效区
       时自动拆成多个子块；
    2. 再把各块排上板材（块间同样保证 ≥ gap）。
    这样同一客户的件在板上聚成一团，确认图按来源画的彩色分组框
    绝不会互相穿插（对齐师傅手工拼版的版面习惯）。
    技巧：矩形四边各外扩 gap/2、板材有效区外扩 gap/2，
    排布结果即保证任意两件净距 ≥ gap。
    """
    eff_w = board["w"] - 2 * edge_mm
    eff_h = board["h"] - 2 * edge_mm
    if eff_w <= 0 or eff_h <= 0:
        return None

    # 按来源分组（保持首次出现顺序；group = 来源文件，保证同文件的件聚成一团）
    groups = {}
    for r in rects:
        groups.setdefault(r.get("group") or r["piece_id"], []).append(r)

    # 第一级：组内密排 → 块（料宽搜索，取最紧凑的块形）
    blocks = []
    unplaced = []
    for pid, grects in groups.items():
        bins, un = _pack_group_compact(grects, eff_w, eff_h,
                                       gap_mm, allow_rotate, max_bins=8)
        unplaced.extend(un)
        for items in bins:
            bx0 = min(it["x"] for it in items)
            by0 = min(it["y"] for it in items)
            bw = max(it["x"] + it["w"] for it in items) - bx0
            bh = max(it["y"] + it["h"] for it in items) - by0
            blocks.append({
                "rid": "block__%d" % len(blocks),
                "piece_id": pid,
                "w": bw,
                "h": bh,
                "items": [{"rid": it["rid"], "dx": it["x"] - bx0,
                           "dy": it["y"] - by0, "w": it["w"], "h": it["h"],
                           "rotated": it["rotated"]} for it in items],
            })

    # 第二级：块上板（块本身不旋转，组内已允许旋转）
    bbins, bun = _pack_into_bins(blocks, eff_w + gap_mm, eff_h + gap_mm,
                                 gap_mm, False, max_bins=max_bins)
    for brid in bun:
        blk = next(b for b in blocks if b["rid"] == brid)
        unplaced.extend(it["rid"] for it in blk["items"])

    # 展开成与原来一致的 layouts 结构
    srcmap = {r["rid"]: r for r in rects}
    bin_layouts = []
    for items in bbins:
        layout = []
        for b in items:
            blk = next(bl for bl in blocks if bl["rid"] == b["rid"])
            for it in blk["items"]:
                src = srcmap[it["rid"]]
                layout.append({
                    "rid": it["rid"],
                    "piece_id": src["piece_id"],
                    "group": src.get("group"),
                    "copy": src["copy"],
                    "x": round(edge_mm + b["x"] + it["dx"], 1),
                    "y": round(edge_mm + b["y"] + it["dy"], 1),
                    "w": round(it["w"], 1),
                    "h": round(it["h"], 1),
                    "rotated": bool(it["rotated"]),
                })
        bin_layouts.append(layout)

    used = len(bin_layouts)
    total_piece_area = 0.0
    for bl in bin_layouts:
        for it in bl:
            total_piece_area += it["w"] * it["h"]

    board_area = board["w"] * board["h"]
    usage = (total_piece_area / (used * board_area) * 100) if used else 0.0
    last_area = sum(it["w"] * it["h"] for it in bin_layouts[-1]) if bin_layouts else 0.0
    last_usage = (last_area / board_area * 100) if bin_layouts else 0.0

    return {
        "spec": board["name"],
        "board_w": board["w"],
        "board_h": board["h"],
        "used_bins": used,
        "usage_rate": round(usage, 1),
        "last_bin_usage": round(last_usage, 1),
        "total_area_mm2": used * board_area,
        "layouts": bin_layouts,
        "unplaced": unplaced,
    }


def recommend(results):
    """板数 → 总用料面积 → 尾板利用率（越高越好）"""
    valid = [r for r in results if r and not r["unplaced"] and r["used_bins"] > 0]
    if not valid:
        return None
    valid.sort(key=lambda r: (r["used_bins"], r["total_area_mm2"], -r["last_bin_usage"]))
    best = valid[0]
    reason_parts = []
    same_bins = [r for r in valid if r["used_bins"] == best["used_bins"]]
    reason_parts.append("%d 张板" % best["used_bins"])
    if len(same_bins) > 1:
        reason_parts.append("总用料面积最小（%.2f ㎡）" % (best["total_area_mm2"] / 1e6))
    return {"spec": best["spec"], "reason": "；".join(reason_parts)}


def nest_all(pieces, edge_mm=5.0, frame_margin_mm=5.0, allow_rotate=True):
    """
    主入口：对 4 种板材各跑一次完整拼版并给出推荐。
    pieces: [{piece_id, w_mm, h_mm, qty, thickness, material}]
    """
    rects = expand_pieces(pieces)
    if not rects:
        return {"error": "没有可排的件"}

    gap, gap_reason = compute_frame_gap_mm(pieces, frame_margin_mm)

    results = []
    for b in BOARDS:
        results.append(pack_one_board(b, rects, gap, edge_mm, allow_rotate))

    rec = recommend(results)
    return {
        "gap_mm": gap,
        "gap_reason": gap_reason,
        "edge_mm": edge_mm,
        "allow_rotate": allow_rotate,
        "piece_count": len(rects),
        "boards": results,
        "recommendation": rec,
    }
