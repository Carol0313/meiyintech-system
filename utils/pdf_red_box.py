"""
PDF框识别工具
从客户上传的PDF中提取任意颜色的矩形框（制版内容区域）
支持红色、黑色、蓝色等各种颜色的框，排除白色/透明框

2025-06-02 修复记录：
1. 放宽文字区域过滤阈值（75%→90%），避免误删含文字的有效红框
2. 放宽绘图路径 items 限制（15→25），避免漏识别复杂路径组成的矩形
3. 扩大数量文字搜索范围（框四周各80pt），提高数量识别率
4. 修复 CMYK/灰度白色判断的浮点数精度问题
5. 增加红色框优先权重，优先识别红色标记框
6. 增加日志输出，便于排查识别问题

2025-06-04 修复记录：
1. 【关键修复】排除纯填充（fill-only）的小图形，避免转曲文字/装饰被误认为框
   - 真正的制版框是空心描边（stroke有颜色，fill=None）
   - 文字转曲后是实心填充（stroke=None，fill有颜色）
2. 【增强】数量语义理解：支持"烫板 3块"等带制版上下文的数量识别（默认每个框）

2025-06-06 性能优化：
1. 【延迟文字提取】先对drawings做基础过滤，过滤后再提取文字块，避免无效计算
2. 【减少嵌套循环】文字区域过滤改用提前break和批量检测
3. 【避免重复打开文件】smart_extract_boxes复用find_colored_rectangles已解析的文档
4. 【提前退出】只处理前3页，每页最多处理200个drawings，防止超大文件卡死
5. 【减少重复计算】缓存rect_area，避免多次乘法
"""

import fitz
import logging
import time

logger = logging.getLogger(__name__)

# 性能参数
MAX_PAGES = 3           # 最多处理3页
MAX_DRAWINGS_PER_PAGE = 200  # 每页最多处理200个绘图元素
MAX_CANDIDATES = 50     # 最多保留50个候选框进入文字过滤阶段
MAX_RESULT_BOXES = 30   # 最终返回的最大框数量（原5个上限导致多框PDF漏识别）

# 容器大框剔除：外包框完全包含 ≥2 个明显更小的内框时丢弃外包
CONTAINER_MIN_INNER_COUNT = 2
CONTAINER_INNER_MAX_AREA_RATIO = 0.55

# 红框后处理过滤参数
PT_TO_MM = 25.4 / 72.0
MIN_BOX_AREA_MM2 = 250          # 绝对最小面积（mm²），低于此值且远小于主框的视为噪声
MIN_BOX_RELATIVE_AREA = 0.08    # 相对最大框面积比例阈值
NESTED_SMALL_RATIO = 0.30       # 嵌套在大框内部且面积小于 outer*0.3 的视为内容/噪声

# 颜色判定参数（可配置）
COLOR_WHITE_RGB_THRESHOLD = 0.97      # RGB 白色阈值，高于此值视为白色/近白色
COLOR_WHITE_CMYK_THRESHOLD = 0.03     # CMYK 白色阈值，低于此值视为白色
COLOR_WHITE_GRAY_THRESHOLD = 0.97     # 灰度白色阈值
RED_RGB_R_THRESHOLD = 0.70            # 红色 R 通道最小值
RED_RGB_GAP = 0.20                    # 红色 R 通道需比 G/B 高多少
RED_CMYK_M_THRESHOLD = 0.30           # 红色 CMYK M 阈值
RED_CMYK_Y_THRESHOLD = 0.30           # 红色 CMYK Y 阈值
RED_CMYK_C_MAX = 0.30                 # 红色 CMYK C 最大值
RED_CMYK_K_MAX = 0.50                 # 红色 CMYK K 最大值
TEXT_OVERLAP_THRESHOLD = 0.85         # 框与文字块重叠面积超过此比例视为文字区域


def _get_page_drawings(page):
    """
    提取页面绘图元素，优先使用高性能 C 实现 get_cdrawings（PyMuPDF>=1.24），
    与 get_drawings 结果一致但解析速度提升约2~4倍（超大内容流文件尤其明显）。
    老版本 PyMuPDF 或无该接口时自动回退 get_drawings。
    统一规整返回值：rect 转为 fitz.Rect、补齐 color/width 缺省键，
    使下游代码无需感知两种接口的差异。
    """
    get_cdrawings = getattr(page, 'get_cdrawings', None)
    if get_cdrawings is None:
        return page.get_drawings()
    drawings = get_cdrawings()
    for d in drawings:
        r = d.get('rect')
        if r is not None and not isinstance(r, fitz.Rect):
            d['rect'] = fitz.Rect(r)
        if 'color' not in d:
            d['color'] = None
        if 'fill' not in d:
            d['fill'] = None
        if 'width' not in d:
            d['width'] = 0
    return drawings


def find_colored_rectangles(file_path_or_doc, pages=None):
    """
    识别PDF页面中的有效制版框（排除文字笔画、装饰元素、内嵌描边等干扰）
    返回 [{x, y, width, height, area}, ...] 列表，按面积从大到小排序
    
    支持传入文件路径(str)或已打开的fitz.Document对象，避免重复打开文件
    pages: 可选，指定只解析哪些页（0基页号列表）。不传时保持原行为（前 MAX_PAGES 页）。
           矢量法校准场景下只解析"图像法找到框的页"，避免对大文件全页解析拖慢识别。

    过滤策略：
    1. 最小尺寸放宽到 15x10pt（约5.3x3.5mm），保留小制版框
    2. 排除页面边框/裁切框（与页面边界重合或面积超过页面90%）
    3. 排除极端细长条（宽高比>20）和路径过于复杂的图形（>25个items）
    4. 排除嵌套在内的大面积内边框（面积>外层60%的内嵌框）
    5. 排除与文字块高度重叠的区域（阈值从75%放宽到90%，避免误删含文字的有效框）
    6. 排除纯填充（fill-only）的图形（文字转曲/小图标/装饰）
    7. 基于面积相对关系和嵌套关系二次过滤，剔除文字/小图形误识别
    8. 最多返回 MAX_RESULT_BOXES 个框；剔除仅作容器的大外包框
    """
    start_time = time.time()
    
    # 支持传入已打开的文档对象或文件路径
    if isinstance(file_path_or_doc, str):
        doc = fitz.open(file_path_or_doc)
        should_close = True
    else:
        doc = file_path_or_doc
        should_close = False
    
    colored_rects = []
    if pages is None:
        page_numbers = range(min(len(doc), MAX_PAGES))
    else:
        # 只解析指定页（仍受 MAX_PAGES 上限约束，保持一致的处理范围）
        page_numbers = sorted({p for p in pages if 0 <= p < min(len(doc), MAX_PAGES)})

    for page_num in page_numbers:
        page = doc[page_num]
        page_rect = page.rect
        page_area = page_rect.width * page_rect.height

        # 【优化】延迟提取文字块：先过滤drawings，有候选框后再提取文字
        text_rects = None

        # 方法1: 通过绘图路径识别（优先高速 get_cdrawings，老版本自动回退）
        drawings = _get_page_drawings(page)
        
        # 【优化】限制每页处理的drawings数量，防止超大文件卡死
        if len(drawings) > MAX_DRAWINGS_PER_PAGE:
            logger.info(f"[红框识别] 第{page_num+1}页绘图元素过多({len(drawings)}个)，只处理前{MAX_DRAWINGS_PER_PAGE}个")
            drawings = drawings[:MAX_DRAWINGS_PER_PAGE]
        
        for d in drawings:
            color = d.get('color')
            fill = d.get('fill')
            # 检测任意有颜色的框（排除白色/透明）
            is_colored_stroke = _is_colored_box(color)
            is_colored_fill = _is_colored_box(fill)
            # 红色框给予更高优先级（标记为红色专用框）
            is_red_stroke = _is_red_box(color)
            is_red_fill = _is_red_box(fill)

            if is_colored_stroke or is_colored_fill:
                rect = d.get('rect')
                items = d.get('items', [])
                
                if not rect:
                    continue
                
                # 过滤1：基本尺寸（放宽到 15x10pt，约 5.3x3.5mm）
                if rect.width < 15 or rect.height < 10:
                    continue
                
                rect_area = rect.width * rect.height
                
                # 过滤2：面积不能太小（排除零散细线）
                if rect_area < 200:
                    continue
                
                # 过滤3：排除极端细长条（宽高比 > 20）
                if rect.width / rect.height > 20 or rect.height / rect.width > 20:
                    continue
                
                # 过滤4：排除路径过于复杂的图形（文字轮廓/复杂装饰通常 items 很多）
                # 简单矩形框通常 items <= 10；收紧到 25 以过滤短文字轮廓
                if len(items) > 25:
                    continue
                
                # 过滤5：排除页面边框
                if rect_area > page_area * 0.9:
                    continue
                # 排除与页面边界几乎重合的矩形（裁切框/出血框）
                if (abs(rect.x0 - page_rect.x0) < 5 and 
                    abs(rect.y0 - page_rect.y0) < 5 and
                    abs(rect.x1 - page_rect.x1) < 5 and
                    abs(rect.y1 - page_rect.y1) < 5):
                    continue
                
                # 过滤6：排除纯填充（fill-only）的图形（文字转曲/小图标/装饰元素）
                # 真正的制版框是空心描边（stroke有颜色，fill=None）
                # 文字转曲后是实心填充（stroke=None，fill有颜色）
                has_stroke = _is_colored_box(color)
                has_fill = _is_colored_box(fill)
                if not has_stroke and has_fill:
                    continue
                
                colored_rects.append({
                    'page': page_num,
                    'x': round(rect.x0, 2),
                    'y': round(rect.y0, 2),
                    'width': round(rect.width, 2),
                    'height': round(rect.height, 2),
                    'length_mm': round(rect.width * PT_TO_MM, 1),
                    'width_mm': round(rect.height * PT_TO_MM, 1),
                    'area': round(rect_area, 1),
                    'is_red': is_red_stroke or is_red_fill,
                })

        # 【优化】如果候选框太多，先裁剪到合理数量再提取文字做过滤
        if len(colored_rects) > MAX_CANDIDATES:
            # 按红色优先、面积从大到小排序，保留前MAX_CANDIDATES个
            colored_rects.sort(key=lambda r: (not r.get('is_red', False), -r['area']))
            colored_rects = colored_rects[:MAX_CANDIDATES]
        
        # 【优化】有候选框且需要文字过滤时，才提取文字块
        if colored_rects:
            text_blocks = page.get_text("blocks")
            text_rects = [fitz.Rect(b[:4]) for b in text_blocks]
            
            # 过滤7：排除与文字块高度重叠的区域（客户备注/文字注释）
            # 【修复】阈值从 75% 放宽到 90%，避免误删含文字的有效制版框
            # 同时增加面积判断：大于 3000pt²（约10cm×10cm）的框即使含文字也保留
            filtered_rects = []
            for r in colored_rects:
                if r['page'] != page_num:
                    filtered_rects.append(r)
                    continue
                    
                if r['area'] >= 3000:  # 大于3000pt²的框直接保留
                    filtered_rects.append(r)
                    continue
                
                # 【优化】批量检测文字重叠，提前break
                is_text_area = False
                r_fitz = fitz.Rect(r['x'], r['y'], r['x'] + r['width'], r['y'] + r['height'])
                for tr in text_rects:
                    intersect = r_fitz & tr
                    if intersect and intersect.get_area() > r['area'] * TEXT_OVERLAP_THRESHOLD:
                        is_text_area = True
                        break
                if not is_text_area:
                    filtered_rects.append(r)
            
            colored_rects = filtered_rects

        # 方法2: 通过注释(Annotation)识别
        for annot in page.annots():
            if annot.type[0] in (2, 8, 22):  # Square, Highlight, Stamp 等
                color = annot.colors.get('stroke') or annot.colors.get('fill')
                is_colored = _is_colored_box(color)
                is_red = _is_red_box(color)
                if is_colored:
                    rect = annot.rect
                    if rect.width >= 15 and rect.height >= 10:
                        rect_area = rect.width * rect.height
                        if rect_area < 200:
                            continue
                        # 排除极端细长条
                        if rect.width / rect.height > 20 or rect.height / rect.width > 20:
                            continue
                        # 同样排除页面边框
                        if rect_area > page_area * 0.9:
                            continue
                        if (abs(rect.x0 - page_rect.x0) < 5 and 
                            abs(rect.y0 - page_rect.y0) < 5 and
                            abs(rect.x1 - page_rect.x1) < 5 and
                            abs(rect.y1 - page_rect.y1) < 5):
                            continue
                        colored_rects.append({
                            'page': page_num,
                            'x': round(rect.x0, 2),
                            'y': round(rect.y0, 2),
                            'width': round(rect.width, 2),
                            'height': round(rect.height, 2),
                            'length_mm': round(rect.width * PT_TO_MM, 1),
                            'width_mm': round(rect.height * PT_TO_MM, 1),
                            'area': round(rect_area, 1),
                            'is_red': is_red,
                        })

    if should_close:
        doc.close()

    # 去重：合并坐标相近的矩形
    colored_rects = _dedup_rects(colored_rects)

    # 新增：基于面积相对关系和嵌套关系二次过滤，剔除文字/小图形误识别
    colored_rects = _filter_noise_boxes(colored_rects)

    # 【修复】优先按红色框排序，然后按面积排序
    # 红色框通常是客户明确标记的制版区域，应优先
    colored_rects.sort(key=lambda r: (not r.get('is_red', False), -r['area']))

    # 过滤嵌套内边框：如果一个框完全包含在另一个框内，且面积 > 外层框的 60%，
    # 则认为是内边框/描边副本，予以排除
    # 【修复】扩展到全部候选框，避免前20个之后的描边副本被误保留
    filtered = []
    check_count = len(colored_rects)
    for i in range(check_count):
        r = colored_rects[i]
        is_inner_border = False
        for j in range(check_count):
            if i == j:
                continue
            outer = colored_rects[j]
            # 检查 r 是否几乎完全在 outer 内部
            if _rect_inside(r, outer):
                # 面积接近外层框，认为是内边框/描边副本
                if r['area'] > outer['area'] * 0.6:
                    is_inner_border = True
                    break
        if not is_inner_border:
            filtered.append(r)
    colored_rects = filtered

    # 剔除容器大框（大框套多小框场景保留内部制版框）
    colored_rects = _filter_container_boxes(colored_rects)

    colored_rects = _apply_red_color_filter(colored_rects)

    result = colored_rects[:MAX_RESULT_BOXES]
    
    elapsed = time.time() - start_time
    if result:
        logger.info(f"[红框识别] 识别到 {len(result)} 个框，耗时 {elapsed:.2f}s: {result}")
    else:
        logger.info(f"[红框识别] 未识别到有效框，耗时 {elapsed:.2f}s")
    
    return result


# 保留旧函数名作为别名，兼容现有调用
find_red_rectangles = find_colored_rectangles


def _is_colored_box(color):
    """判断颜色是否为有颜色的框（排除白色/近白色/透明/无色）"""
    if not color:
        return False
    if len(color) >= 3:
        r, g, b = color[0], color[1], color[2]
        # 排除白色和近白色（所有通道都接近1）
        if r > COLOR_WHITE_RGB_THRESHOLD and g > COLOR_WHITE_RGB_THRESHOLD and b > COLOR_WHITE_RGB_THRESHOLD:
            return False
        # 排除透明/无色
        if r == 0 and g == 0 and b == 0 and len(color) == 4 and color[3] == 0:
            return False
        # 其他所有颜色（红、黑、蓝、绿、黄等）都认为是有效框
        return True
    elif len(color) == 4:
        # CMYK
        c, m, y, k = color[0], color[1], color[2], color[3]
        # 【修复】排除白色（C=M=Y≈0, K≈0），使用容差避免浮点精度问题
        if abs(c) < COLOR_WHITE_CMYK_THRESHOLD and abs(m) < COLOR_WHITE_CMYK_THRESHOLD and abs(y) < COLOR_WHITE_CMYK_THRESHOLD and abs(k) < COLOR_WHITE_CMYK_THRESHOLD:
            return False
        return True
    elif len(color) == 1:
        # 灰度，排除白色
        return color[0] < COLOR_WHITE_GRAY_THRESHOLD
    return False


def _is_red_box(color):
    """判断是否为明显的红色框（R高，G/B低）"""
    if not color:
        return False
    if len(color) >= 3:
        r, g, b = color[0], color[1], color[2]
        # 红色：R通道明显高于G和B（收紧阈值，减少橙/褐/暗洋红误判）
        if r > RED_RGB_R_THRESHOLD and r > g + RED_RGB_GAP and r > b + RED_RGB_GAP:
            return True
    elif len(color) == 4:
        # CMYK红色：M和Y较高，C和K较低
        c, m, y, k = color[0], color[1], color[2], color[3]
        if m > RED_CMYK_M_THRESHOLD and y > RED_CMYK_Y_THRESHOLD and c < RED_CMYK_C_MAX and k < RED_CMYK_K_MAX:
            return True
    return False


# 保留旧函数名作为别名
_is_red = _is_colored_box


def _rect_inside(inner, outer, tolerance=2.0):
    """判断 inner 是否几乎完全位于 outer 内部。"""
    return (inner['x'] >= outer['x'] - tolerance and
            inner['y'] >= outer['y'] - tolerance and
            inner['x'] + inner['width'] <= outer['x'] + outer['width'] + tolerance and
            inner['y'] + inner['height'] <= outer['y'] + outer['height'] + tolerance)


def _filter_container_boxes(rects):
    """
    剔除外包装容器大框。
    若一个大框完全包含 ≥2 个明显更小的有效制版框，视为容器并丢弃，保留内部制版框。
    单框/双框 PDF 不受影响。
    """
    if len(rects) < 3:
        return rects

    to_remove = []
    for i, outer in enumerate(rects):
        inner_count = 0
        for j, inner in enumerate(rects):
            if i == j:
                continue
            if (_rect_inside(inner, outer) and
                    inner['area'] < outer['area'] * CONTAINER_INNER_MAX_AREA_RATIO):
                inner_count += 1
        if inner_count >= CONTAINER_MIN_INNER_COUNT:
            to_remove.append(i)
            logger.info(
                f"[红框识别] 过滤容器大框：{outer['area']:.0f} pt² "
                f"包含 {inner_count} 个内部制版框"
            )

    if not to_remove:
        return rects
    return [r for idx, r in enumerate(rects) if idx not in to_remove]


def _apply_red_color_filter(rects):
    """
    有红色框时优先，但保留位于红色框内部的非红制版框（红外包+黑内框）。
    丢弃红色框外部的非红装饰线条。
    """
    red_rects = [r for r in rects if r.get('is_red', False)]
    if not red_rects:
        logger.info(f"[红框识别] 未检测到红色标记框，保留 {len(rects)} 个其他颜色框")
        return rects

    non_red = [r for r in rects if not r.get('is_red', False)]
    if not non_red:
        logger.info(f"[红框识别] 检测到 {len(red_rects)} 个红色标记框")
        return red_rects

    kept_non_red = [
        r for r in non_red
        if any(_rect_inside(r, red) for red in red_rects)
    ]
    logger.info(
        f"[红框识别] 红色框 {len(red_rects)} 个 + 框内非红 {len(kept_non_red)} 个"
    )
    return red_rects + kept_non_red


def _filter_nested_small_boxes(rects):
    """
    剔除完全嵌套在大框内部且面积极小的小框。
    这些小框通常是框内文字、图标或装饰，不是独立的制版区域。
    """
    if len(rects) < 2:
        return rects

    # 按面积从大到小排序，确保外层一定先出现
    sorted_by_area = sorted(rects, key=lambda r: -r['area'])
    filtered = []

    for i, r in enumerate(sorted_by_area):
        is_nested_noise = False
        for j in range(i):
            outer = sorted_by_area[j]
            # 判断 r 是否几乎完全在 outer 内部
            if _rect_inside(r, outer):
                # 面积明显小于外层，则视为框内内容/噪声
                if r['area'] < outer['area'] * NESTED_SMALL_RATIO:
                    is_nested_noise = True
                    logger.info(
                        f"[红框识别] 过滤嵌套小框：{r['area']:.0f} pt² "
                        f"在 {outer['area']:.0f} pt² 内部"
                    )
                    break
        if not is_nested_noise:
            filtered.append(r)

    return filtered


def _filter_noise_boxes(rects):
    """
    后处理：基于面积相对关系剔除文字/小图标/装饰等噪声框。
    规则：
      1. 若某框面积既小于绝对阈值，又远小于最大框，视为噪声；
      2. 若某框完全位于另一个更大框内部且面积极小，视为框内内容。
    当所有框都比较小时（没有大框做参照），相对条件不会误杀。
    """
    if len(rects) < 2:
        return rects

    sorted_rects = sorted(rects, key=lambda r: -r['area'])
    max_area_mm2 = sorted_rects[0]['area'] * PT_TO_MM * PT_TO_MM

    filtered = []
    for r in sorted_rects:
        area_mm2 = r['area'] * PT_TO_MM * PT_TO_MM
        # 面积同时满足“绝对很小”和“相对最大框很小”才过滤
        if (area_mm2 < MIN_BOX_AREA_MM2 and
                area_mm2 < max_area_mm2 * MIN_BOX_RELATIVE_AREA):
            logger.info(
                f"[红框识别] 过滤噪声框：面积 {area_mm2:.0f} mm² "
                f"远小于主框"
            )
            continue
        filtered.append(r)

    return _filter_nested_small_boxes(filtered)


def _dedup_rects(rects, tolerance=2.0):
    """去重：坐标相差不超过tolerance的矩形视为同一个"""
    if not rects:
        return rects
    unique = []
    for r in rects:
        is_dup = False
        for u in unique:
            if (abs(r['x'] - u['x']) < tolerance and
                abs(r['y'] - u['y']) < tolerance and
                abs(r['width'] - u['width']) < tolerance and
                abs(r['height'] - u['height']) < tolerance):
                is_dup = True
                break
        if not is_dup:
            unique.append(r)
    return unique


def extract_red_box_area_mm(file_path, rect_index=0):
    """
    提取指定红框区域的尺寸（mm）
    返回 (length_mm, width_mm) 或 None
    """
    rects = find_red_rectangles(file_path)
    if not rects or rect_index >= len(rects):
        return None
    r = rects[rect_index]
    # 点转mm: 1点 = 1/72英寸 = 25.4/72 mm
    pt_to_mm = 25.4 / 72.0
    length_mm = round(r['width'] * pt_to_mm, 1)
    width_mm = round(r['height'] * pt_to_mm, 1)
    return length_mm, width_mm


import re


def extract_quantity_from_text(text):
    """从文字中提取数量，如'3块'、'x3'、'数量3'、'Qty 3'等"""
    if not text:
        return 1
    patterns = [
        r'(\d+)\s*块',      # "3块"
        r'(\d+)\s*PCS',     # "3PCS"
        r'(\d+)\s*pc',      # "3pc"
        r'[Qq][Tt][Yy]\s*[:：]?\s*(\d+)',  # "Qty:3", "qty 3"
        r'[×xX]\s*(\d+)',   # "x3", "×3"
        r'数量\s*[:：]?\s*(\d+)',  # "数量:3"
        r'(\d+)\s*个',      # "3个"
        r'(\d+)\s*只',      # "3只"
        r'(\d+)\s*片',      # "3片"
        r'(\d+)\s*张',      # "3张"
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return int(match.group(1))
    return 1


def extract_global_quantity_semantic(text):
    """
    从全局文字中提取数量语义
    返回: (quantity, mode)
      mode='each'  -> "各3块"，每个框都是3个
      mode='total' -> "共3块"，总共3个（需要分配）
      None         -> 没有找到全局数量语义
    """
    if not text:
        return None, None
    
    # "各3块"、"各 3 块"、"各3个"等
    match = re.search(r'各\s*(\d+)\s*[块个只片张]', text)
    if match:
        return int(match.group(1)), 'each'
    
    # "共3块"、"总共3块"等
    match = re.search(r'共\s*(\d+)\s*[块个只片张]', text)
    if match:
        return int(match.group(1)), 'total'
    
    # 【新增】"做3块"/"要3个"/"×3"等口语化/符号表达
    match = re.search(r'[做要订做]\s*(\d+)\s*[块个只片张]', text)
    if match:
        return int(match.group(1)), 'each'

    match = re.search(r'(\d+)\s*[块个只片张]', text)
    if match:
        plate_keywords = ['烫板', '烫金版', '腐蚀版', '雕刻版', '版', '板']
        has_plate_context = any(kw in text for kw in plate_keywords)
        if has_plate_context:
            number = int(match.group(1))
            if number <= 50:
                return number, 'each'
    
    return None, None


# 说明性标签条：如「烫金版2块2.0」（粉字规格说明，非制版图案）
_INSTRUCTION_LABEL_RE = re.compile(
    r'(?:烫金版|腐蚀版|雕刻版|压纹版|凸版|凹版|菲林).{0,16}\d+\s*块'
    r'|\d+\s*块\s*\d+(?:\.\d+)?'
    r'|烫金版\d+块',
)


def _box_mm_sides(box):
    """返回 (长边mm, 短边mm)。"""
    length = float(box.get('length_mm') or 0)
    width = float(box.get('width_mm') or 0)
    if length <= 0 or width <= 0:
        pt_to_mm = 25.4 / 72.0
        length = float(box.get('width') or 0) * pt_to_mm
        width = float(box.get('height') or 0) * pt_to_mm
    if length <= 0 or width <= 0:
        return 0.0, 0.0
    return max(length, width), min(length, width)


def is_instruction_label_box(box):
    """判断是否为说明性文字红框（规格标签条），应不计入计费与预览。"""
    if not isinstance(box, dict):
        return False
    text = (
        box.get('inner_text')
        or box.get('nearby_text')
        or box.get('label')
        or ''
    )
    text = re.sub(r'\s+', '', str(text))
    long_mm, short_mm = _box_mm_sides(box)
    aspect = (long_mm / short_mm) if short_mm > 0 else 0.0
    looks_like_label_bar = short_mm > 0 and short_mm <= 12.0 and aspect >= 4.0
    text_is_instruction = bool(_INSTRUCTION_LABEL_RE.search(text)) if text else False

    if text_is_instruction and (looks_like_label_bar or short_mm <= 15.0):
        return True
    if text_is_instruction and len(text) <= 48 and looks_like_label_bar:
        return True
    if not text and looks_like_label_bar and short_mm <= 8.0 and aspect >= 6.0:
        return True
    return False


def filter_instruction_label_boxes(boxes):
    """从红框列表中剔除说明性标签框。"""
    if not boxes:
        return []
    kept = []
    for box in boxes:
        if is_instruction_label_box(box):
            long_mm, short_mm = _box_mm_sides(box)
            logger.info(
                '[红框识别] 过滤说明标签框：%.1f×%.1fmm text=%r',
                long_mm,
                short_mm,
                (box.get('inner_text') or box.get('nearby_text') or '')[:40],
            )
            continue
        kept.append(box)
    return kept


def enrich_boxes_inner_text(file_path, boxes):
    """为缺少文字的已存红框补读框内文本（用于旧单清洗）。"""
    if not boxes or not file_path:
        return boxes
    need = [
        b for b in boxes
        if isinstance(b, dict)
        and not (b.get('inner_text') or b.get('nearby_text'))
        and b.get('width') is not None
        and b.get('height') is not None
    ]
    if not need:
        return boxes
    try:
        doc = fitz.open(file_path)
    except Exception:
        logger.exception('[红框识别] 打开 PDF 补读说明文字失败')
        return boxes
    try:
        for box in need:
            page_num = int(box.get('page') or 0)
            if page_num < 0 or page_num >= len(doc):
                continue
            page = doc[page_num]
            rect = fitz.Rect(
                float(box.get('x') or 0),
                float(box.get('y') or 0),
                float(box.get('x') or 0) + float(box.get('width') or 0),
                float(box.get('y') or 0) + float(box.get('height') or 0),
            )
            rect = rect & page.rect
            if rect.is_empty:
                continue
            text = page.get_textbox(rect).strip().replace('\n', ' ')
            if text:
                box['inner_text'] = text[:200]
    finally:
        doc.close()
    return boxes


def _match_vector_box(image_box, vector_boxes, min_overlap=0.5):
    """
    在矢量框列表中寻找与图像框位置重合的框，用于精确尺寸校准。
    匹配准则：同页，且交集面积占较小框面积的比例 >= min_overlap。
    返回最匹配的矢量框（dict），无匹配返回 None。
    """
    ix = image_box.get('x', 0)
    iy = image_box.get('y', 0)
    iw = image_box.get('width', 0)
    ih = image_box.get('height', 0)
    if iw <= 0 or ih <= 0:
        return None
    i_rect = fitz.Rect(ix, iy, ix + iw, iy + ih)
    i_area = i_rect.get_area()
    if i_area <= 0:
        return None

    best = None
    best_score = 0.0
    for vb in vector_boxes:
        if vb.get('page', 0) != image_box.get('page', 0):
            continue
        v_rect = fitz.Rect(
            vb.get('x', 0), vb.get('y', 0),
            vb.get('x', 0) + vb.get('width', 0),
            vb.get('y', 0) + vb.get('height', 0),
        )
        v_area = v_rect.get_area()
        if v_area <= 0:
            continue
        inter = i_rect & v_rect
        if inter.is_empty:
            continue
        # 占较小框的比例，避免“大噪声框吞小框”的误配
        score = inter.get_area() / min(i_area, v_area)
        if score > best_score:
            best_score = score
            best = vb

    if best is not None and best_score >= min_overlap:
        return best
    return None


def smart_extract_boxes(file_path):
    """
    智能识别PDF中所有框及其对应的数量
    支持全局数量语义理解（如"各3块"）
    对尺寸相同的框去重（认为是同一内容的重复）
    返回: [{'length_mm': ..., 'width_mm': ..., 'quantity': ..., 'nearby_text': ...}, ...]

    【2026-08-07 修复】图像法与矢量法两路并行、分工融合：
    - 图像法（find_red_boxes_by_image）负责"定位"：能找到矢量法遗漏的栅格红框；
    - 矢量法（find_colored_rectangles）负责"定尺寸"：PDF 内部矢量坐标是精确的，
      凡图像框能在矢量层找到位置重合的矩形，一律采用矢量坐标报价，
      消除像素渲染/膨胀/收缩带来的毫米级系统偏差；
    - 矢量层找不到对应矩形的图像框（如扫描件），保留图像法像素坐标兜底；
    - 图像法完全无结果时，整体回退矢量法。
    """
    start_time = time.time()

    # 【优化】只打开一次文件，复用文档对象
    doc = fitz.open(file_path)

    # 两路并行：图像法定位 + 矢量法精确定尺寸
    img_rects = find_red_boxes_by_image(doc)

    if img_rects:
        # 【性能】矢量校准只解析"图像法找到框的页"：
        # 校准匹配要求同页，其余页的矢量解析纯属浪费（大文件全页解析可多耗数秒）
        vec_rects = find_colored_rectangles(doc, pages={ib['page'] for ib in img_rects})
        calibrated = []
        used_vec_ids = set()  # 用对象 id 记录已匹配的矢量框，避免一框多配
        for ib in img_rects:
            candidates = [v for v in vec_rects if id(v) not in used_vec_ids]
            match = _match_vector_box(ib, candidates)
            if match is not None:
                used_vec_ids.add(id(match))
                # 采用矢量的精确 pt 坐标；红色标记以图像法为准（它只认红/品红）
                merged = dict(match)
                merged['is_red'] = bool(ib.get('is_red', True))
                calibrated.append(merged)
                logger.info(
                    f"[红框识别] 矢量校准: 图像 ({ib['width']:.1f}x{ib['height']:.1f}pt) "
                    f"-> 矢量 ({match['width']:.2f}x{match['height']:.2f}pt)"
                )
            else:
                # 矢量层无对应矩形（扫描件/栅格红框），保留像素坐标兜底
                calibrated.append(ib)
        rects = calibrated
    else:
        # 图像法完全无结果时才全页跑矢量法兜底（原行为不变）
        logger.info(f"[红框识别] 图像法未识别到框，回退矢量绘图检测")
        rects = find_colored_rectangles(doc)

    if not rects:
        logger.info(f"[红框识别] {file_path} 未识别到框")
        doc.close()
        return []

    pt_to_mm = 25.4 / 72.0
    results = []

    # 【优化】只提取有框的页面的文字，而非所有页面
    pages_with_rects = set(r['page'] for r in rects)
    full_page_text = ""
    for page_num in pages_with_rects:
        if page_num < len(doc):
            full_page_text += doc[page_num].get_text()
    
    global_qty, global_mode = extract_global_quantity_semantic(full_page_text)
    if global_qty:
        logger.info(f"[红框识别] 检测到全局数量语义: {global_mode} {global_qty} 块")

    for r in rects:
        length_mm = round(r['width'] * pt_to_mm, 1)
        width_mm = round(r['height'] * pt_to_mm, 1)

        page = doc[r['page']]
        box_rect = fitz.Rect(
            r['x'], r['y'],
            r['x'] + r['width'], r['y'] + r['height'],
        )
        box_rect = box_rect & page.rect
        inner_text = page.get_textbox(box_rect) if not box_rect.is_empty else ''

        # 【修复】扩大数量文字搜索范围：框四周各扩展80pt，避免遗漏
        expanded_rect = fitz.Rect(
            r['x'] - 80, r['y'] - 80,
            r['x'] + r['width'] + 80, r['y'] + r['height'] + 80
        )
        # 确保在页面范围内
        expanded_rect = expanded_rect & page.rect
        nearby_text = page.get_textbox(expanded_rect)

        # 【改进】优先使用全局数量语义（如"各3块"）
        if global_qty and global_mode == 'each':
            quantity = global_qty
        else:
            quantity = extract_quantity_from_text(nearby_text or inner_text)

        results.append({
            'x': r['x'],
            'y': r['y'],
            'width': r['width'],
            'height': r['height'],
            'page': r['page'],
            'length_mm': length_mm,
            'width_mm': width_mm,
            'quantity': quantity,
            'inner_text': inner_text.strip().replace('\n', ' ')[:200],
            'nearby_text': nearby_text.strip().replace('\n', ' ')[:200],
        })

    doc.close()

    # 去重：坐标和尺寸都相近（误差±1mm/±2pt）的框视为同一内容，保留第一个
    unique = []
    for item in results:
        is_dup = False
        for u in unique:
            if (abs(item['length_mm'] - u['length_mm']) <= 1.0 and
                abs(item['width_mm'] - u['width_mm']) <= 1.0 and
                abs(item.get('x', 0) - u.get('x', 0)) <= 2.0 and
                abs(item.get('y', 0) - u.get('y', 0)) <= 2.0):
                is_dup = True
                break
        if not is_dup:
            unique.append(item)

    before_filter = len(unique)
    unique = filter_instruction_label_boxes(unique)

    elapsed = time.time() - start_time
    logger.info(
        f"[红框识别] {file_path} 去重后 {before_filter} 个框，"
        f"过滤说明后 {len(unique)} 个，总耗时 {elapsed:.2f}s"
    )
    return unique


def smart_extract_boxes_for_order(file_path):
    """
    为下单流程提取框信息
    【修复】total_area_cm2 也加入 5mm 版边，与前端和订单模型保持一致
    返回: {
        'boxes': [...],           # 所有唯一框列表
        'box_count': N,           # 框数量
        'first_length': ...,      # 第一个框的长
        'first_width': ...,       # 第一个框的宽
        'first_quantity': ...,    # 第一个框识别的数量
        'total_area_cm2': ...,    # 所有框的总面积(cm²)，含5mm版边
    }
    """
    boxes = smart_extract_boxes(file_path)
    if not boxes:
        logger.info(f"[红框识别] {file_path} 无框数据")
        return None

    # 【修复】计算总面积时加入 5mm 版边，与前端和 OrderItem.save() 保持一致
    total_area = sum(
        ((b['length_mm'] + 5.0) * (b['width_mm'] + 5.0) / 100.0) * b['quantity']
        for b in boxes
    )

    result = {
        'boxes': boxes,
        'box_count': len(boxes),
        'first_length': boxes[0]['length_mm'],
        'first_width': boxes[0]['width_mm'],
        'first_quantity': boxes[0]['quantity'],
        'total_area_cm2': round(total_area, 1),
    }
    logger.info(f"[红框识别] {file_path} 订单框信息: {result}")
    return result


def _safe_render_dpi(page_rect, base_dpi=150, max_pixels=4000 * 4000):
    """
    大页面自动降低渲染 DPI，防止位图及 HSV 中间数组占用内存过大。
    【背景】2026-08-07 生产事故：超大画板 PDF（浮雕版）按固定 150dpi 渲染，
    单 worker 内存飙至 6.7GB 被 OOM Kill，nginx 502。
    pdf_processor._get_safe_dpi 有同款保护，本函数此前遗漏。
    """
    page_w_in = page_rect.width / 72.0
    page_h_in = page_rect.height / 72.0
    estimated_pixels = (page_w_in * base_dpi) * (page_h_in * base_dpi)
    if estimated_pixels > max_pixels:
        return max(36, int(base_dpi * (max_pixels / estimated_pixels) ** 0.5))
    return base_dpi


def find_red_boxes_by_image(file_path_or_doc, dpi=150):
    """
    使用基于图像的OpenCV HSV检测方法识别红框
    参考 generate_pdf_preview2 / generate_red_box_previews 的实现方式
    返回 [{x, y, width, height, area, page, is_red, length_mm, width_mm}, ...] 列表

    该方法通过渲染PDF页面为图像，检测红色像素区域，能够正确识别完整的红框
    不受PDF内部矢量结构影响，适合处理复杂PDF文件。
    超大页面自动降低渲染 DPI（_safe_render_dpi），防止内存溢出。
    """
    import numpy as np
    import cv2

    start_time = time.time()

    if isinstance(file_path_or_doc, str):
        doc = fitz.open(file_path_or_doc)
        should_close = True
    else:
        doc = file_path_or_doc
        should_close = False

    try:
        pt_to_mm = 25.4 / 72.0

        boxes = []
        pages_to_process = min(len(doc), MAX_PAGES)

        for page_num in range(pages_to_process):
            page = doc[page_num]
            page_rect = page.rect
            page_pt_width = page_rect.width
            page_pt_height = page_rect.height

            # 【修复】按页面尺寸动态降 DPI，单页渲染不超过 ~1600 万像素
            page_dpi = _safe_render_dpi(page_rect, base_dpi=dpi)
            if page_dpi != dpi:
                logger.info(
                    f"[红框识别-图像法] 第{page_num+1}页过大，渲染DPI {dpi} -> {page_dpi}"
                )
            mat = fitz.Matrix(page_dpi / 72, page_dpi / 72)

            pix = page.get_pixmap(matrix=mat, alpha=False)
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            
            if pix.n == 4:
                img = cv2.cvtColor(img, cv2.COLOR_RGBA2BGR)
            else:
                img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
            
            h, w = img.shape[:2]
            
            hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
            
            lower1 = np.array([0, 80, 80])
            upper1 = np.array([15, 255, 255])
            lower2 = np.array([160, 80, 80])
            upper2 = np.array([180, 255, 255])
            
            mask1 = cv2.inRange(hsv, lower1, upper1)
            mask2 = cv2.inRange(hsv, lower2, upper2)
            # 保留膨胀前的原始红色像素掩码，用于精确测量框边界
            raw_mask = cv2.bitwise_or(mask1, mask2)

            kernel = np.ones((5, 5), np.uint8)
            mask = cv2.dilate(raw_mask, kernel, iterations=2)
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
            
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            
            filled_mask = np.zeros_like(mask)
            cv2.drawContours(filled_mask, contours, -1, 255, thickness=cv2.FILLED)
            
            contours, _ = cv2.findContours(filled_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            
            for c in contours:
                x, y, bw, bh = cv2.boundingRect(c)

                if bw * bh < 1500:
                    continue

                # 【修复】不再用固定 pad=10 向内收缩（会导致尺寸系统性偏小约1.2-1.7mm/边）。
                # 改为在填充轮廓区域内取【膨胀前】的原始红色像素，用其边界作为框边界，
                # 既保留膨胀/闭运算对断线的连接能力，又避免膨胀外扩与 pad 内缩的双重误差。
                region_mask = np.zeros_like(mask)
                cv2.drawContours(region_mask, [c], -1, 255, thickness=cv2.FILLED)
                frame_pixels = cv2.bitwise_and(raw_mask, region_mask)
                ys, xs = np.nonzero(frame_pixels)
                if xs.size == 0:
                    continue

                x1, x2 = int(xs.min()), int(xs.max()) + 1
                y1, y2 = int(ys.min()), int(ys.max()) + 1

                box_width = x2 - x1
                box_height = y2 - y1

                if box_width * box_height < 1500:
                    continue
                
                scale_x = page_pt_width / w
                scale_y = page_pt_height / h
                
                pt_x = round(x1 * scale_x, 2)
                pt_y = round(y1 * scale_y, 2)
                pt_width = round(box_width * scale_x, 2)
                pt_height = round(box_height * scale_y, 2)
                pt_area = round(pt_width * pt_height, 2)
                
                boxes.append({
                    'page': page_num,
                    'x': pt_x,
                    'y': pt_y,
                    'width': pt_width,
                    'height': pt_height,
                    'area': pt_area,
                    'is_red': True,
                    'length_mm': round(pt_width * pt_to_mm, 1),
                    'width_mm': round(pt_height * pt_to_mm, 1),
                })
        
        boxes = _dedup_rects(boxes)
        boxes.sort(key=lambda r: -r['area'])
        
        elapsed = time.time() - start_time
        logger.info(f"[红框识别-图像法] 识别到 {len(boxes)} 个框，耗时 {elapsed:.2f}s")
        
        return boxes
    
    finally:
        if should_close:
            doc.close()
