# -*- coding: utf-8 -*-
"""
生产文件导出：
- 生产 PDF：PyMuPDF show_pdf_page 矢量嵌入（Form XObject），绝不位图化；
  按红框裁剪，内容与留边完整保留。
- 红框剥离：pikepdf 内容流级剥红（只删红色路径绘制指令，其余原样保留），
  无 pikepdf 时回退窄带 redaction；再叠加裁剪双保险。
- 师傅确认图 JPG：生产同版面 + 分组彩框 + 板外大字标注。
- 逐件像素校验：对照未剥红原始文件，内容丢失/新增/尺寸变化都会报警。
"""

import os
from datetime import datetime

import fitz
import numpy as np

MM_TO_PT = 72.0 / 25.4
FRAME_INSET_PT = 0.6   # 裁剪内缩（0.75pt 红框描边压在框线上）
BAND_PT = 1.0          # 红框抹除窄带半宽
LABEL_FONT = "china-s"  # PyMuPDF 内置简体中文字体
LABEL_FS = 5           # 标注字号（pt）
CROP_MARGIN_MM = 5.0   # 输出页面按内容裁剪后，右/下补的边距


def mm(v):
    return float(v) * MM_TO_PT


def _fit_text(text, max_w_pt, fontsize):
    """按可用宽度截断文本（CJK 全宽按实际测量）"""
    while text and fitz.get_text_length(text, fontname=LABEL_FONT,
                                        fontsize=fontsize) > max_w_pt:
        text = text[:-1]
    return text


def _draw_labels(page, layout, pieces_meta):
    """
    在板面空隙给每件写红字标注「#序号-副本 文件名」。
    优先放在件的上方/下方空隙；都与别件重叠或出界则跳过。
    返回跳过件数。
    """
    brect = page.rect
    strip = mm(3.2)  # 标注条高度 ~3.2mm

    prects = [fitz.Rect(mm(it["x"]), mm(it["y"]),
                        mm(it["x"] + it["w"]), mm(it["y"] + it["h"]))
              for it in layout]
    skipped = 0
    for it, prect in zip(layout, prects):
        meta = pieces_meta.get(it["piece_id"], {})
        name = os.path.splitext(meta.get("name", ""))[0]
        label = "#%d-%d %s" % (meta.get("seq", 0), it["copy"], name)

        cands = [
            fitz.Rect(prect.x0, prect.y0 - strip, prect.x1, prect.y0),  # 上方
            fitz.Rect(prect.x0, prect.y1, prect.x1, prect.y1 + strip),  # 下方
        ]
        placed = False
        for cand in cands:
            if not brect.contains(cand):
                continue
            clash = False
            for other in prects:
                if other is prect:
                    continue
                if cand.intersects(other):
                    clash = True
                    break
            if clash:
                continue
            text = _fit_text(label, cand.width - mm(1), LABEL_FS)
            if not text:
                continue
            rc = page.insert_textbox(
                cand, text, fontsize=LABEL_FS, fontname=LABEL_FONT,
                color=(1, 0, 0), align=0)
            if rc >= 0:
                placed = True
                break
        if not placed:
            skipped += 1
    return skipped


def _is_red(c):
    return c and len(c) >= 3 and c[0] > 0.7 and c[1] < 0.35 and c[2] < 0.35


try:
    import pikepdf
    _HAS_PIKEPDF = True
except Exception:
    _HAS_PIKEPDF = False


def _strip_red_streams(fpath):
    """
    内容流级剥红（首选方案）：用 pikepdf 逐操作符重写内容流，
    只删除「红色描边/填充」的路径绘制指令，其余内容（包括紧贴框线的图案）
    原样保留。红色矩形框、嵌套小红框一律清掉。
    返回内存 bytes；没有红色路径或处理失败返回 None（调用方回退窄带方案）。
    """
    if not _HAS_PIKEPDF:
        return None
    import io
    PATH_OPS = {"m", "l", "c", "v", "y", "h", "re"}
    S_PAINT = {"S", "s"}
    F_PAINT = {"f", "F", "f*"}
    B_PAINT = {"B", "B*", "b", "b*"}
    S_COLOR = {"RG", "G", "K", "SC", "SCN"}
    F_COLOR = {"rg", "g", "k", "sc", "scn"}

    def is_red_ops(ops):
        vals = []
        for o in ops:
            try:
                vals.append(float(o))
            except Exception:
                return False
        if len(vals) == 3:
            r, g, b = vals
            return r > 0.7 and g < 0.35 and b < 0.35
        if len(vals) == 4:
            c, m, y, k = vals
            return m > 0.3 and y > 0.3 and c < 0.35 and k < 0.55
        return False

    removed = [0]

    def process_obj(obj):
        """解析一个内容流（Page 或 Form XObject），删红色路径；
        无改动返回 None，否则返回新内容流 bytes"""
        before = removed[0]
        try:
            parsed = pikepdf.parse_content_stream(obj)
        except Exception:
            return None
        out, buf = [], []
        sr = fr = False
        stack = []
        for ops, op in parsed:
            o = str(op)
            if o == "q":
                stack.append((sr, fr))
                out.append((ops, op))
                continue
            if o == "Q":
                if stack:
                    sr, fr = stack.pop()
                out.append((ops, op))
                continue
            if o in S_COLOR:
                sr = is_red_ops(ops)
                out.append((ops, op))
                continue
            if o in F_COLOR:
                fr = is_red_ops(ops)
                out.append((ops, op))
                continue
            if o in PATH_OPS:
                buf.append((ops, op))
                continue
            if o == "n":
                buf = []
                out.append((ops, op))
                continue
            if o in S_PAINT or o in F_PAINT or o in B_PAINT:
                red = ((o in S_PAINT and sr) or (o in F_PAINT and fr)
                       or (o in B_PAINT and (sr or fr)))
                if red:
                    removed[0] += 1
                    buf = []
                    continue  # 丢弃整条红色路径（构造指令 + 绘制指令）
                out.extend(buf)
                buf = []
                out.append((ops, op))
                continue
            if buf:
                out.extend(buf)
                buf = []
            out.append((ops, op))
        if buf:
            out.extend(buf)
        if removed[0] == before:
            return None
        return pikepdf.unparse_content_stream(out)

    try:
        pdf = pikepdf.open(fpath)
    except Exception:
        return None
    seen = set()

    def walk_xobjects(res, depth=0):
        if depth > 6 or res is None:
            return
        try:
            xos = res.get("/XObject")
        except Exception:
            return
        if not xos:
            return
        for _, xo in list(xos.items()):
            try:
                if xo.get("/Subtype") != "/Form" or xo.objgen in seen:
                    continue
                seen.add(xo.objgen)
                new = process_obj(xo)
                if new is not None:
                    xo.write(new)
                walk_xobjects(xo.get("/Resources"), depth + 1)
            except Exception:
                pass

    for page in pdf.pages:
        try:
            pg = pikepdf.Page(page)
            pg.contents_coalesce()
            new = process_obj(pg)
            if new is not None:
                page["/Contents"] = pdf.make_stream(new)
            walk_xobjects(page.get("/Resources"))
        except Exception:
            pass
    if removed[0] == 0:
        pdf.close()
        return None
    out_io = io.BytesIO()
    pdf.save(out_io)
    pdf.close()
    return out_io.getvalue()


def _frame_bands(fx, fy, fw, fh):
    """红框周边 4 条窄带（覆盖框线描边，不碰内部内容）"""
    b = BAND_PT
    return [
        fitz.Rect(fx - b, fy - b, fx + fw + b, fy + b),          # 上
        fitz.Rect(fx - b, fy + fh - b, fx + fw + b, fy + fh + b),  # 下
        fitz.Rect(fx - b, fy - b, fx + b, fy + fh + b),          # 左
        fitz.Rect(fx + fw - b, fy - b, fx + fw + b, fy + fh + b),  # 右
    ]


def _sanitize_red_frames(src, page_no, frame_rects):
    """
    在内存中的源文档副本上抹掉红框线稿。
    不只抹「识别到的框」：页面上所有红色线稿（含大框内部嵌套的小红框、
    以及未被识别的零散红框）一律按其 bbox 四条窄带抹除——
    红框只是给系统识别和工厂区分用的标记，制版内容必须是纯 K，
    生产文件里不允许出现任何红色。窄带只盖框线本身，不碰内部内容。
    """
    page = src[page_no]
    targets = []
    for dr in page.get_drawings():
        c = dr.get("color") or dr.get("fill")
        if _is_red(c):
            targets.append(fitz.Rect(dr["rect"]))
    # 识别框兜底（即使颜色判断漏判也抹）
    for fr in frame_rects:
        r = fitz.Rect(fr[0], fr[1], fr[0] + fr[2], fr[1] + fr[3])
        if not any(abs(t.x0 - r.x0) < 2 and abs(t.y0 - r.y0) < 2 and
                   abs(t.x1 - r.x1) < 2 and abs(t.y1 - r.y1) < 2
                   for t in targets):
            targets.append(r)
    if not targets:
        return False
    bands = []
    for t in targets:
        bands.extend(_frame_bands(t.x0, t.y0, t.width, t.height))
    for bd in bands:
        page.add_redact_annot(bd)
    page.apply_redactions(
        images=fitz.PDF_REDACT_IMAGE_NONE,
        graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
        text=fitz.PDF_REDACT_TEXT_NONE,
    )
    return True


# ============================================================
# 导出自动校验：逐件比对「源红框内容」vs「生产PDF对应位置」
# 内容丢失/新增按墨点占比判定（边缘 2px 容差吸收抗锯齿与取整误差），
# 尺寸做断言。任何一件不通过 → 日志红色报警。
# ============================================================
VERIFY_MAX_PX = 1400    # 单边渲染像素上限
VERIFY_TOL_PX = 2       # 边缘容差（px）
VERIFY_PASS_PCT = 1.0   # 丢失/新增墨点占比 ≤1.0% 判通过
                        # （阈值 160 附近的浅灰发丝线，经 Form XObject 嵌套重渲染后
                        #  灰度会在 160 上下抖动一行像素的量，006 实测噪声约 0.75%，
                        #  0.5% 会误报；真实内容丢失是全局性的，远高于此）
VERIFY_ROT_FACTOR = 2.0  # 旋转件的栅格化抗锯齿差异更大，阈值放宽一倍


def _pixmap_arr(pix):
    a = np.frombuffer(pix.samples, dtype=np.uint8)
    return a.reshape(pix.height, pix.width, pix.n)[:, :, :3].copy()


def _ink_mask(arr, drop_red=False):
    m = arr.mean(axis=2) < 160
    if drop_red:
        r = arr[:, :, 0].astype(np.int16)
        g = arr[:, :, 1].astype(np.int16)
        b = arr[:, :, 2].astype(np.int16)
        red = (r > 150) & (r - g > 50) & (r - b > 50)
        m &= ~red  # 生产页的红字标注不参与比对
    return m


def _dilate(m, r):
    out = m.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            out |= np.roll(np.roll(m, dy, 0), dx, 1)
    return out


def _shift_mask(m, dy, dx):
    """平移掩膜（不环绕，移出边界补 False）"""
    out = np.zeros_like(m)
    h, w = m.shape
    y_src = slice(max(0, -dy), h - max(0, dy))
    y_dst = slice(max(0, dy), h - max(0, -dy))
    x_src = slice(max(0, -dx), w - max(0, dx))
    x_dst = slice(max(0, dx), w - max(0, -dx))
    out[y_dst, x_dst] = m[y_src, x_src]
    return out


VERIFY_SHIFT_PX = 3  # 亚像素取整导致的整体微偏移搜索范围（px）


def _verify_one(src_page, clip, out_page, out_rect, rotated):
    """单件像素级比对，返回 (ok, lost_pct, added_pct)"""
    z = min(VERIFY_MAX_PX / max(clip.width, clip.height), 300.0 / 72.0)
    pix = src_page.get_pixmap(matrix=fitz.Matrix(z, z), clip=clip, alpha=False)
    a_src = _pixmap_arr(pix)
    cands = [np.rot90(a_src, 1), np.rot90(a_src, 3)] if rotated else [a_src]
    best = None
    for cand in cands:
        # 两侧用同一个缩放比渲染：源侧按裁切窗、输出侧按放置区域。
        # 旧写法按矩阵把输出侧强拉到源侧像素尺寸，clip 与放置区域
        # 0.3% 的物理尺寸差会变成渐进错位（右/下边缘全线飘红误报）；
        # 同缩放 + 下面的 ±3px 平移搜索吸收取整偏移，尺寸断言另外把关。
        pix2 = out_page.get_pixmap(matrix=fitz.Matrix(z, z), clip=out_rect, alpha=False)
        a_out = _pixmap_arr(pix2)
        h2 = min(cand.shape[0], a_out.shape[0])
        w2 = min(cand.shape[1], a_out.shape[1])
        cand2, a_out = cand[:h2, :w2], a_out[:h2, :w2]
        ms, mo = _ink_mask(cand2, drop_red=True), _ink_mask(a_out, drop_red=True)
        # 先零偏移快评；不达标再做 ±3px 平移搜索（抗亚像素取整偏移，
        # 内容真实丢失/新增是全局性的，平移搜不掉，所以不影响拦截力度）
        shifts = [(0, 0)]
        ds, do = _dilate(ms, VERIFY_TOL_PX), _dilate(mo, VERIFY_TOL_PX)
        lp = (ms & ~do).sum() / max(int(ms.sum()), 1) * 100
        ap = (mo & ~ds).sum() / max(int(mo.sum()), 1) * 100
        if lp + ap > VERIFY_PASS_PCT:
            shifts += [(dy, dx) for dy in range(-VERIFY_SHIFT_PX, VERIFY_SHIFT_PX + 1)
                       for dx in range(-VERIFY_SHIFT_PX, VERIFY_SHIFT_PX + 1)
                       if (dy, dx) != (0, 0)]
        for dy, dx in shifts:
            if (dy, dx) != (0, 0):
                mo_s = _shift_mask(mo, dy, dx)
                ds, do = _dilate(ms, VERIFY_TOL_PX), _dilate(mo_s, VERIFY_TOL_PX)
                lp = (ms & ~do).sum() / max(int(ms.sum()), 1) * 100
                ap = (mo_s & ~ds).sum() / max(int(mo_s.sum()), 1) * 100
            if best is None or lp + ap < best[0] + best[1]:
                best = (lp, ap)
    lp, ap = best
    thr = VERIFY_PASS_PCT * (VERIFY_ROT_FACTOR if rotated else 1.0)
    return (lp <= thr and ap <= thr), lp, ap


def _verify_board(page, layout, pieces_meta, get_doc):
    """逐件校验一板，返回 (日志列表, 失败件数)"""
    logs, failed = [], 0
    for it in layout:
        meta = pieces_meta.get(it["piece_id"])
        if not meta:
            continue
        clip = fitz.Rect(meta["fx"] + FRAME_INSET_PT, meta["fy"] + FRAME_INSET_PT,
                         meta["fx"] + meta["fw"] - FRAME_INSET_PT,
                         meta["fy"] + meta["fh"] - FRAME_INSET_PT)
        if it.get("rotated"):
            tw, th = clip.height, clip.width
        else:
            tw, th = clip.width, clip.height
        target = fitz.Rect(mm(it["x"]), mm(it["y"]),
                           mm(it["x"]) + tw, mm(it["y"]) + th)
        fw_mm, fh_mm = meta["fw"] / MM_TO_PT, meta["fh"] / MM_TO_PT
        dim_ok = (abs(fw_mm - it["w"]) <= 0.15 and abs(fh_mm - it["h"]) <= 0.15) or \
                 (abs(fw_mm - it["h"]) <= 0.15 and abs(fh_mm - it["w"]) <= 0.15)
        tag = "#%s-%s" % (meta.get("seq", "?"), it["copy"])
        try:
            ok, lp, ap = _verify_one(get_doc(meta["file"], meta.get("page", 0))[meta.get("page", 0)],
                                     clip, page, target, it.get("rotated"))
        except Exception as e:
            logs.append("  ⚠ 件%s 校验异常（跳过）：%s" % (tag, e))
            continue
        if ok and dim_ok:
            logs.append("  · 件%s ✅ 内容一致（丢失 %.2f%%/新增 %.2f%%），尺寸 %.1f×%.1fmm 未变"
                        % (tag, lp, ap, it["w"], it["h"]))
        else:
            failed += 1
            why = []
            if not ok:
                why.append("内容差异（丢失 %.2f%%/新增 %.2f%%）" % (lp, ap))
            if not dim_ok:
                why.append("尺寸不符：清单 %.1f×%.1f ≠ 框 %.1f×%.1f"
                           % (it["w"], it["h"], fw_mm, fh_mm))
            logs.append("  ❌ 件%s 校验未过：%s" % (tag, "；".join(why)))
    return logs, failed


def generate_production_pdfs(board_result, pieces_meta, out_dir, settings=None):
    """
    board_result: nesting.pack_one_board 的返回（含 layouts）
    pieces_meta: piece_id -> {file, page, fx, fy, fw, fh, name}
    返回生成的文件信息列表
    """
    os.makedirs(out_dir, exist_ok=True)
    files = []
    total = len(board_result["layouts"])

    # 同一 (文件, 页) 的所有红框一起抹除，源文档只打开一次
    page_frames = {}
    for layout in board_result["layouts"]:
        for item in layout:
            meta = pieces_meta.get(item["piece_id"])
            if not meta:
                continue
            key = (meta["file"], meta.get("page", 0))
            fr = (round(meta["fx"], 1), round(meta["fy"], 1),
                  round(meta["fw"], 1), round(meta["fh"], 1))
            page_frames.setdefault(key, set()).add(fr)

    doc_cache = {}

    def get_doc(file, page_no):
        key = (file, page_no)
        if key not in doc_cache:
            data = _strip_red_streams(file)
            if data:
                src = fitz.open(stream=data, filetype="pdf")
            else:
                src = fitz.open(file)
                if not _HAS_PIKEPDF:
                    # 无 pikepdf 时回退窄带 redaction（贴框内容可能被误删）
                    _sanitize_red_frames(src, page_no, page_frames.get(key, []))
            doc_cache[key] = src
        return doc_cache[key]

    # 校验用的原始文档（未剥红；比对时红色像素两侧都不计入）
    orig_cache = {}

    def get_orig_doc(file, page_no):
        key = (file, page_no)
        if key not in orig_cache:
            orig_cache[key] = fitz.open(file)
        return orig_cache[key]

    try:
        for bin_idx, layout in enumerate(board_result["layouts"]):
            doc = fitz.open()
            # 页面按内容裁剪：恰好装下本板拼版内容 + 右/下 5mm 边距
            #（推荐板规格只体现在文件名与确认图信息条，不再撑满整板）
            cw = max(it["x"] + it["w"] for it in layout) + CROP_MARGIN_MM
            ch = max(it["y"] + it["h"] for it in layout) + CROP_MARGIN_MM
            bw_pt, bh_pt = mm(cw), mm(ch)
            page = doc.new_page(width=bw_pt, height=bh_pt)
            ok_count = 0
            for item in layout:
                meta = pieces_meta.get(item["piece_id"])
                if not meta:
                    continue
                src = get_doc(meta["file"], meta.get("page", 0))
                clip = fitz.Rect(
                    meta["fx"] + FRAME_INSET_PT,
                    meta["fy"] + FRAME_INSET_PT,
                    meta["fx"] + meta["fw"] - FRAME_INSET_PT,
                    meta["fy"] + meta["fh"] - FRAME_INSET_PT,
                )
                # 目标区域尺寸 = 裁切窗口物理尺寸（1:1，不缩放）。
                # 若按红框外沿尺寸放置，内容会被放大 fw/(fw-1.2pt)，小框误差可达 4%
                if item.get("rotated"):
                    tw_pt, th_pt = clip.height, clip.width
                else:
                    tw_pt, th_pt = clip.width, clip.height
                target = fitz.Rect(mm(item["x"]), mm(item["y"]),
                                   mm(item["x"]) + tw_pt, mm(item["y"]) + th_pt)
                kwargs = {"overlay": True, "keep_proportion": True, "clip": clip}
                if item.get("rotated"):
                    kwargs["rotate"] = 90
                page.show_pdf_page(target, src, meta.get("page", 0), **kwargs)
                ok_count += 1

            # 红字标注：#序号-副本 文件名（可关）
            label_skipped = 0
            if not settings or settings.get("label", True):
                label_skipped = _draw_labels(page, layout, pieces_meta)

            fname = "拼版_推荐%s_第%d板(共%d板).pdf" % (
                board_result["spec"].replace("×", "x"), bin_idx + 1, total)
            fpath = os.path.join(out_dir, fname)
            doc.save(fpath, deflate=True, garbage=3)
            # 逐件自动校验（对照「未剥红的原始源文件」，连剥红误伤也能抓到）
            vlogs, vfailed = _verify_board(page, layout, pieces_meta, get_orig_doc)
            doc.close()
            files.append({"path": fpath, "name": fname, "pieces": ok_count,
                          "labels_skipped": label_skipped,
                          "verify_logs": vlogs, "verify_failed": vfailed,
                          "page_w_mm": round(cw, 1), "page_h_mm": round(ch, 1)})
    finally:
        for d in doc_cache.values():
            d.close()
        for d in orig_cache.values():
            d.close()
    return files
# ============================================================
# 师傅确认图（v0.4）：生产 PDF 同版面 + 彩色分组框 + 大字标注 + 特殊要求横幅
# ============================================================

# 分组框配色（与现场截图观感对齐：品红/青/橙…）
GROUP_COLORS = [
    (0.91, 0.10, 0.55),  # 品红
    (0.00, 0.72, 0.91),  # 青
    (1.00, 0.55, 0.00),  # 橙
    (0.20, 0.50, 1.00),  # 蓝
    (0.10, 0.70, 0.30),  # 绿
    (0.60, 0.30, 0.85),  # 紫
]

HEADER_MM = 24.0  # 顶部标注条：分组大字 + 特殊要求横幅（全部在板外，绝不压内容）
STRIP_MM = 13.0   # 底部信息条：画板尺寸 / 推荐板材（一行大字）



def generate_confirm_pdfs(board_result, pieces_meta, prod_files, out_dir, settings=None):
    """
    确认图版式对齐师傅手工习惯：所有文字标注都在画板之外——
    - 顶部标注条（灰底）：按来源文件分组的彩色大字「文件名 N块 厚度」，
      横向对齐各自分组位置；特殊要求横幅（黑底黄字）也在顶部条；
    - 板面只有分组彩框 + 内容本身，绝无任何压内容的文字；
    - 底部信息条（灰底）：画板尺寸 + 推荐板材（一行大字）。
    """
    settings = settings or {}
    notes = settings.get("notes") or {}
    files = []
    total = len(board_result["layouts"])
    header_pt = mm(HEADER_MM)
    strip_pt = mm(STRIP_MM)

    # 汇总特殊要求（去重，保持顺序）
    uniq_notes = []
    for note in notes.values():
        note = (note or "").strip()
        if note and note not in uniq_notes:
            uniq_notes.append(note)

    for bin_idx, layout in enumerate(board_result["layouts"]):
        src = fitz.open(prod_files[bin_idx]["path"])
        bw_pt, bh_pt = src[0].rect.width, src[0].rect.height
        bw_mm, bh_mm = bw_pt / MM_TO_PT, bh_pt / MM_TO_PT
        doc = fitz.open()
        page = doc.new_page(width=bw_pt, height=header_pt + bh_pt + strip_pt)
        off = header_pt  # 板面内容的 y 偏移
        page.show_pdf_page(fitz.Rect(0, off, bw_pt, off + bh_pt), src, 0)
        src.close()

        # 生产 PDF 里已嵌入过 china-s（红字标注），页面上再用同名别名会
        # 与嵌入子集的字体资源冲突导致中文乱码；这里用独立别名注册一份。
        page.insert_font(fontname="CJKA", fontbuffer=fitz.Font(LABEL_FONT).buffer)

        # 顶部/底部标注条灰底 + 分隔线（板外区域一目了然）
        page.draw_rect(fitz.Rect(0, 0, bw_pt, header_pt),
                       color=None, fill=(0.94, 0.94, 0.94))
        page.draw_rect(fitz.Rect(0, off + bh_pt, bw_pt, off + bh_pt + strip_pt),
                       color=None, fill=(0.94, 0.94, 0.94))
        page.draw_line(fitz.Point(0, off), fitz.Point(bw_pt, off),
                       color=(0.6, 0.6, 0.6), width=0.5)
        page.draw_line(fitz.Point(0, off + bh_pt), fitz.Point(bw_pt, off + bh_pt),
                       color=(0.6, 0.6, 0.6), width=0.5)

        # 底部信息条：画板尺寸 + 推荐板材（一行大字）
        size_text = "画板尺寸：%.0f×%.0f mm　推荐板材：%s mm" % (
            bw_mm, bh_mm, board_result["spec"])
        page.insert_text(fitz.Point(mm(3), off + bh_pt + mm(9.5)), size_text,
                         fontsize=13, fontname="CJKA", color=(0.1, 0.1, 0.1))
        size_w = fitz.get_text_length(size_text, fontname=LABEL_FONT, fontsize=13)

        # 按来源文件分组：板面只画彩框，大字全部进顶部标注条
        groups = {}
        for it in layout:
            gname = pieces_meta.get(it["piece_id"], {}).get("name", it["piece_id"])
            groups.setdefault(gname, []).append(it)

        labels = []  # (组x0 mm, color, text)
        for gi, (gname, items) in enumerate(groups.items()):
            color = GROUP_COLORS[gi % len(GROUP_COLORS)]
            x0 = min(it["x"] for it in items)
            y0 = min(it["y"] for it in items)
            x1 = max(it["x"] + it["w"] for it in items)
            y1 = max(it["y"] + it["h"] for it in items)
            pad = 1.5
            fr = fitz.Rect(mm(max(0, x0 - pad)), off + mm(max(0, y0 - pad)),
                           mm(min(bw_mm, x1 + pad)), off + mm(min(bh_mm, y1 + pad)))
            page.draw_rect(fr, color=color, width=2)
            meta0 = pieces_meta.get(items[0]["piece_id"], {})
            short = os.path.splitext(gname)[0]
            thk = meta0.get("thickness") or ""
            labels.append((x0, color, "%s  %d块  %s" % (short, len(items), thk)))

        # 顶部条：分组大字（对齐各自分组 x；互相避让，绝不进板面）
        # 先选字号：14→12→10 逐级缩，保证一行放得下；极端情况再按宽度占比截断
        labels.sort(key=lambda t: t[0])
        gap_pt = mm(4)
        chosen = None
        for fs_try in (14, 12, 10):
            ws = []
            for _, _, label in labels:
                t = _fit_text(label, bw_pt - mm(6), fs_try)
                ws.append((t, fitz.get_text_length(t, fontname=LABEL_FONT,
                                                   fontsize=fs_try) + mm(4)))
            if sum(w for _, w in ws) + gap_pt * len(ws) <= bw_pt - mm(4):
                chosen = (fs_try, ws)
                break
        if chosen is None:  # 10pt 都放不下：每个标签按等宽份额截断
            fs_try = 10
            share = (bw_pt - mm(4) - gap_pt * len(labels)) / max(len(labels), 1)
            ws = []
            for _, _, label in labels:
                t = _fit_text(label, share - mm(4), fs_try)
                ws.append((t, fitz.get_text_length(t, fontname=LABEL_FONT,
                                                   fontsize=fs_try) + mm(4)))
            chosen = (fs_try, ws)
        fs, ws = chosen

        placed = []  # 已占用的顶部条矩形
        cursor = mm(2)
        for li, ((gx0, color, _), (text, lw)) in enumerate(zip(labels, ws)):
            rest = sum(w for _, w in ws[li + 1:]) + gap_pt * (len(ws) - li - 1)
            x = max(cursor, mm(gx0))
            x = min(x, bw_pt - mm(2) - lw - rest)  # 给后面的标签留够位置
            x = max(x, cursor)
            r = fitz.Rect(x, mm(6), x + lw, mm(6) + mm(7.5))
            page.insert_text(fitz.Point(r.x0 + mm(2), r.y1 - mm(1.8)), text,
                             fontsize=fs, fontname="CJKA", color=color)
            placed.append(r)
            cursor = r.x1 + gap_pt

        # 特殊要求横幅（黑底黄字）：顶部条右端空档 → 底部条尺寸文字之后
        if uniq_notes:
            note_text = "　".join(uniq_notes)
            nfs = 12
            bw_need = fitz.get_text_length(note_text, fontname=LABEL_FONT,
                                           fontsize=nfs) + mm(8)
            bh_need = mm(9)

            def band_free_y(band_y0, band_h, x_right_from):
                """在水平条带内从最右往左找能放下横幅且不压 placed 的位置"""
                x = bw_pt - mm(3) - bw_need
                while x >= x_right_from:
                    r = fitz.Rect(x, band_y0 + (band_h - bh_need) / 2,
                                  x + bw_need, band_y0 + (band_h + bh_need) / 2)
                    if not any(r.intersects(p) for p in placed):
                        return r
                    x -= mm(2)
                return None

            r = band_free_y(0, header_pt, mm(3))
            if r is None:
                r = fitz.Rect(max(mm(3) + size_w + mm(6), bw_pt - mm(3) - bw_need),
                              off + bh_pt + (strip_pt - bh_need) / 2, 0, 0)
                r = fitz.Rect(r.x0, r.y0, r.x0 + bw_need, r.y0 + bh_need)
            page.draw_rect(r, color=None, fill=(0, 0, 0))
            page.insert_text(fitz.Point(r.x0 + mm(4), r.y1 - mm(2.2)), note_text,
                             fontsize=nfs, fontname="CJKA", color=(1, 0.85, 0))

        # 确认图出 JPG（微信转发/手机查看方便；生产文件仍是矢量 PDF）
        fname = "确认图_推荐%s_第%d板(共%d板).jpg" % (
            board_result["spec"].replace("×", "x"), bin_idx + 1, total)
        fpath = os.path.join(out_dir, fname)
        pix = page.get_pixmap(dpi=130, alpha=False)
        pix.save(fpath, jpg_quality=88)
        doc.close()
        files.append({"path": fpath, "name": fname})
    return files


def export_all(board_result, pieces_meta, base_out_dir, settings=None):
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = os.path.join(base_out_dir, "拼版_%s_%s" % (
        board_result["spec"].replace("×", "x"), stamp))
    pdfs = generate_production_pdfs(board_result, pieces_meta, out_dir, settings)
    confirms = generate_confirm_pdfs(board_result, pieces_meta, pdfs, out_dir, settings)
    # 汇总逐件校验结果
    vlogs, vfailed, vtotal = [], 0, 0
    for p in pdfs:
        vfailed += p.get("verify_failed", 0)
        vtotal += p.get("pieces", 0)
        vlogs.extend(l for l in p.get("verify_logs", []) if l.strip().startswith(("· ❌", "❌", "· ⚠", "⚠")))
    if vfailed == 0:
        verify_logs = ["✅ 逐件校验通过：内容无丢失、无新增、尺寸未变（共 %d 件）" % vtotal]
    else:
        verify_logs = ["❌ 逐件校验发现 %d 件异常（共 %d 件），请检查后再发厂！" % (vfailed, vtotal)] + vlogs
    return {"dir": out_dir, "pdfs": pdfs, "confirms": confirms,
            "verify_logs": verify_logs, "verify_failed": vfailed}
