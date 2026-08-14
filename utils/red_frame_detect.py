# -*- coding: utf-8 -*-
"""
智能拼版红框识别（平台内嵌版）

与 utils/pdf_red_box.py 的关系：
- 本模块是「智能拼版」专用入口，先走「矢量红框直检通道」——只认矢量层的
  红色描边矩形（画框工具的产物）。通用识别链的「容器过滤/矢量校准」会把
  大红框错配到框内彩色小图形（龙城案例：5 个真红框里 3 个被错配成挂网
  格子），所以先走直检；一页都找不到才回退 utils/pdf_red_box.smart_extract_boxes
  （扫描件/栅格红框），并叠加像素校验过滤非红框图形。
- 另提供「按图案实际边缘收紧红框」：渲染框内区域找可见墨点，收紧到
  墨点 bbox + 5mm 留边（只缩不扩，墨点像素扫描兜底，绝不裁掉内容）。
"""

import fitz

from utils.pdf_red_box import (
    smart_extract_boxes,
    extract_quantity_from_text,
    extract_global_quantity_semantic,
    filter_instruction_label_boxes,
)

MIN_FRAME_PT = 22.7  # 红框最小边长 8mm
PT_TO_MM = 25.4 / 72.0


def _box_has_real_red_frame(doc, b):
    """渲染框边缘窄带，确认边线上真的有红色像素（纯红/品红，茶色橙色不算）"""
    page = doc[b.get("page", 0)]
    r = fitz.Rect(b["x"], b["y"], b["x"] + b["width"], b["y"] + b["height"])
    clip = fitz.Rect(r.x0 - 4, r.y0 - 4, r.x1 + 4, r.y1 + 4) & page.rect
    if clip.is_empty:
        return False
    # 72dpi 起步（1pt 框线≈1px），超大框压到 1200px 以内
    zoom = min(1.0, 1200.0 / max(b["width"], b["height"], 1))
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, alpha=False)
    samples, n_ch = pix.samples, pix.n
    red = 0
    for i in range(0, pix.width * pix.height * n_ch, n_ch):
        rr, gg, bb = samples[i], samples[i + 1], samples[i + 2]
        # 抗锯齿会把 1pt 细线冲淡成粉色，用比值法认红；茶色(240,168,120) 比值不够被排除
        if rr > 150 and rr > gg * 1.6 and rr > bb * 1.6 and rr - gg > 60:
            red += 1
    # 真红框：红像素至少要覆盖框线周长的 10%
    perimeter_px = 2 * (b["width"] + b["height"]) * zoom
    return red >= max(15, perimeter_px * 0.10)


def find_red_frames_direct(fpath, progress_cb=None):
    """拼版专用直检：只认矢量层「红色描边矩形」（画框工具的产物）。
    一页都没找到才返回 None，由调用方回退通用识别（扫描件/栅格红框）。
    """
    doc = fitz.open(fpath)
    try:
        cands = []
        for pno in range(len(doc)):
            if progress_cb:
                progress_cb("矢量扫描", 60.0 * pno / max(len(doc), 1))
            for dr in doc[pno].get_drawings():
                c = dr.get("color")
                if not (c and len(c) >= 3 and c[0] > 0.7 and c[1] < 0.35 and c[2] < 0.35):
                    continue
                if dr.get("fill") is not None:
                    continue
                types = [it[0] for it in dr["items"]]
                if types != ["re"] and not (len(types) == 4 and set(types) == {"l"}):
                    continue  # 矩形或四线框
                r = fitz.Rect(dr["rect"])
                if r.width < MIN_FRAME_PT or r.height < MIN_FRAME_PT:
                    continue
                cands.append({"page": pno, "x": round(r.x0, 2), "y": round(r.y0, 2),
                              "width": round(r.width, 2), "height": round(r.height, 2)})
        # 去重（双线描边/重复对象）
        uniq = []
        for c in cands:
            if any(abs(c["x"] - u["x"]) < 2 and abs(c["y"] - u["y"]) < 2 and
                   abs(c["width"] - u["width"]) < 2 and abs(c["height"] - u["height"]) < 2
                   for u in uniq):
                continue
            uniq.append(c)
        # 像素校验兜底（茶色/橙色图形混进来也拦得住）
        frames = [b for b in uniq if _box_has_real_red_frame(doc, b)]
        if not frames:
            return None
        # 数量与备注文字（口径与通用链一致）
        pages = sorted({b["page"] for b in frames})
        full_text = "".join(doc[p].get_text() for p in pages if p < len(doc))
        gqty, gmode = extract_global_quantity_semantic(full_text)
        results = []
        for b in frames:
            page = doc[b["page"]]
            box = fitz.Rect(b["x"], b["y"],
                            b["x"] + b["width"], b["y"] + b["height"]) & page.rect
            inner = page.get_textbox(box) if not box.is_empty else ""
            exp = fitz.Rect(b["x"] - 80, b["y"] - 80,
                            b["x"] + b["width"] + 80, b["y"] + b["height"] + 80) & page.rect
            nearby = page.get_textbox(exp) if not exp.is_empty else ""
            qty = gqty if (gqty and gmode == "each") else extract_quantity_from_text(nearby or inner)
            results.append({
                "x": b["x"], "y": b["y"], "width": b["width"], "height": b["height"],
                "page": b["page"],
                "length_mm": round(b["width"] * PT_TO_MM, 1),
                "width_mm": round(b["height"] * PT_TO_MM, 1),
                "quantity": qty,
                "inner_text": inner.strip().replace("\n", " ")[:200],
                "nearby_text": nearby.strip().replace("\n", " ")[:200],
            })
        return filter_instruction_label_boxes(results) or None
    finally:
        doc.close()


def tighten_box_to_ink(doc, b, margin_mm=5.0):
    """
    「按图案实际边缘收紧红框」：渲染框内区域，找所有非白纸、非红框的
    可见墨点（阈值放到最灵敏：任一通道 < 253 即算墨点，0.4% 的浅灰也
    跑不掉），收紧到 墨点bbox + margin_mm 留边。只缩不扩（绝不超出原框），
    框内没有任何墨点或收紧量不足 1mm 时返回 None。
    生产 PDF 裁切窗口也跟着收紧——墨点全部由像素扫描兜底，不会裁掉内容。
    """
    import numpy as np
    page = doc[b.get("page", 0)]
    fr = fitz.Rect(b["x"], b["y"], b["x"] + b["width"], b["y"] + b["height"])
    # 渲染分辨率：封顶 2400px 单边；最低 1.2x（≈86dpi，细线仍可见）
    z = min(2400.0 / max(fr.width, fr.height), 3.0)
    z = max(z, 1.2)
    pix = page.get_pixmap(matrix=fitz.Matrix(z, z), clip=fr, alpha=False)
    a = np.frombuffer(pix.samples, dtype=np.uint8)
    a = a.reshape(pix.height, pix.width, pix.n)[:, :, :3].astype(np.int16)
    r, g, bl = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    # 红框本体 + 抗锯齿粉边都算红框。粉边如 252,229,230（r-g≈23），
    # 低阈值档只认「近白的浅粉」（三通道都亮），浅米色内容（如 240,220,200）
    # 不会被误排除——内容安全优先。
    red = ((r > 150) & (r - g > 40) & (r - bl > 40)) | \
          ((r > 220) & (g > 190) & (bl > 190) & (r - g > 12) & (r - bl > 12))
    ink = ((r + g + bl) < 759) & ~red                   # 任一通道 <253 即非白纸
    if not ink.any():
        return None
    ys, xs = np.nonzero(ink)
    m = margin_mm * 72.0 / 25.4
    nr = fitz.Rect(
        max(fr.x0, xs.min() / z + fr.x0 - m),
        max(fr.y0, ys.min() / z + fr.y0 - m),
        min(fr.x1, (xs.max() + 1) / z + fr.x0 + m),
        min(fr.y1, (ys.max() + 1) / z + fr.y0 + m),
    )
    # 收紧不足 1mm 就不折腾（正常文件框本来就是 图案+5mm）
    if (fr.width - nr.width) < 2.835 and (fr.height - nr.height) < 2.835:
        return None
    return nr


def detect_frames(fpath, progress_cb=None, tighten=True, tighten_margin_mm=5.0):
    """
    拼版红框识别总入口。返回 (boxes, logs)：
    - boxes: [{x,y,width,height,page,length_mm,width_mm,quantity,
               inner_text,nearby_text, 可选 tx,ty,twidth,theight,t_length_mm,t_width_mm}]
    - 直检通道优先；找不到红框时回退通用识别 + 像素校验（拦茶色/橙色图形）。
    - tighten=True 时顺带计算收紧框（结果挂在 tx/tw 等键上，是否采用由前端开关决定）。
    """
    logs = []
    boxes = find_red_frames_direct(fpath, progress_cb=progress_cb)
    if boxes is None:
        # 矢量层没有红色矩形框：回退通用识别（扫描件/栅格红框）
        # 注：平台版 smart_extract_boxes 不支持进度回调
        if progress_cb:
            progress_cb("图像识别", 70.0)
        boxes = smart_extract_boxes(fpath)
        # 严格校验：框的四周边线上必须真的有红色像素。
        # 通用链找不到红框时会回退「任意彩色图形」，茶色/橙色 logo
        # （如贵牛祥印章）也会通过宽松红色判定——误当框裁切内容就碎了。
        if boxes:
            vdoc = fitz.open(fpath)
            try:
                valid = [b for b in boxes if _box_has_real_red_frame(vdoc, b)]
            finally:
                vdoc.close()
            dropped = len(boxes) - len(valid)
            boxes = valid
            if dropped:
                logs.append("· 已忽略 %d 个非红框图形（拼版只识别红框）" % dropped)

    if boxes and tighten:
        tdoc = fitz.open(fpath)
        try:
            for b in boxes:
                try:
                    nr = tighten_box_to_ink(tdoc, b, margin_mm=tighten_margin_mm)
                except Exception:
                    nr = None
                if nr is None:
                    continue
                b["tx"], b["ty"] = round(nr.x0, 2), round(nr.y0, 2)
                b["twidth"], b["theight"] = round(nr.width, 2), round(nr.height, 2)
                b["t_length_mm"] = round(nr.width * PT_TO_MM, 1)
                b["t_width_mm"] = round(nr.height * PT_TO_MM, 1)
        finally:
            tdoc.close()
    return boxes or [], logs
