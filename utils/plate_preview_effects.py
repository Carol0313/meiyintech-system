"""
拼版效果图 — 版类视觉效果处理器

根据产品类型（浮雕/平烫金/腐蚀/菲林等）对PDF预览图应用不同的视觉效果，
让设计师在拼版效果图中直接看到每种版类的实际制版效果。

核心设计原则：
- 所有效果以白底为基础（模拟纸张/板材），确保拼版图整体干净
- 通过颜色、阴影、光泽来区分版类，而非改变整体背景色
- 效果必须一眼可辨：金色=烫金/平雕烫金，立体阴影=浮雕/击凸，内阴影=压纹
"""

import os
import logging
import fitz
import numpy as np
from scipy import ndimage
from PIL import Image, ImageFilter, ImageEnhance, ImageOps, ImageDraw, ImageChops
from django.conf import settings

logger = logging.getLogger(__name__)


# ========== 版类 → 视觉效果映射 ==========
PLATE_EFFECT_MAP = {
    # 腐蚀版 - 灰度效果
    'etching_gold':      'normal',          # 烫金版 → 灰度效果
    'emboss':            'normal',          # 压纹版 → 灰度效果
    'relief_convex':     'normal',          # 激凸版 → 灰度效果
    'relief_concave':    'normal',          # 激凹版 → 灰度效果
    # 雕刻版
    'carving_flat':      'gold_satin',      # 平雕版 → 金色 satin（烫金/击凸共用）
    'carving_relief':    'relief_gold',     # 浮雕版 → 金色浮雕
    'carving_multi_layer': 'relief_gold_multi',  # 多层次浮雕
    # 树脂版
    'magnesium_concave_resin_convex_exposure': 'normal',
    'magnesium_concave_resin_convex_mold':     'normal',
    # 菲林
    'alignment_film':    'film_transparent',
    'uv_film':           'film_transparent',
}

PRODUCT_TO_PLATE_TYPE = {
    'etching_concave':  'emboss',
    'etching_convex':   'etching_gold',
    'etching_magnesium_concave_resin_convex': 'relief_convex',
    'etching_double_sided_magnesium_bump': 'relief_convex',
    'carving_flat_convex':       'carving_flat',
    'carving_flat_concave':       'carving_flat',
    'carving_relief_bump_gold': 'carving_relief',
    'carving_relief_multi_bump_gold':  'carving_multi_layer',
    'carving_relief_complex':  'carving_multi_layer',
    'resin_mold':  'magnesium_concave_resin_convex_mold',
    'resin_water': 'magnesium_concave_resin_convex_exposure',
    'film_alignment': 'alignment_film',
    'film_uv':        'uv_film',
}


def get_effect_type(product_name, plate_type_key=None):
    if plate_type_key:
        return PLATE_EFFECT_MAP.get(plate_type_key, 'normal')
    from utils.pricing_tiers import resolve_product_code
    product_name = resolve_product_code(product_name)
    pt = PRODUCT_TO_PLATE_TYPE.get(product_name)
    return PLATE_EFFECT_MAP.get(pt, 'normal')


def _ensure_rgb(img):
    if img.mode != 'RGB':
        return img.convert('RGB')
    return img


def _ensure_rgba(img):
    if img.mode != 'RGBA':
        return img.convert('RGBA')
    return img


def _remove_red_box_borders(page, boxes, border_width=3):
    """
    根据识别到的红框/标记框坐标，在 PDF 页面上应用 redaction，
    仅将框的边框线条填为白色，保留框内内容。
    红框仅用于计价，不应出现在效果预览图中。
    """
    for box in boxes:
        if box.get('page', 0) != page.number:
            continue
        x0 = box['x']
        y0 = box['y']
        x1 = x0 + box['width']
        y1 = y0 + box['height']

        # 只去除四周边框，内部内容保留
        # 上边框
        page.add_redact_annot(fitz.Rect(x0, y0, x1, y0 + border_width), fill=(1, 1, 1))
        # 下边框
        page.add_redact_annot(fitz.Rect(x0, y1 - border_width, x1, y1), fill=(1, 1, 1))
        # 左边框（避开上下边框已覆盖的角）
        page.add_redact_annot(fitz.Rect(x0, y0 + border_width, x0 + border_width, y1 - border_width), fill=(1, 1, 1))
        # 右边框
        page.add_redact_annot(fitz.Rect(x1 - border_width, y0 + border_width, x1, y1 - border_width), fill=(1, 1, 1))
    page.apply_redactions()


def remove_red_boxes_from_pdf(doc):
    """
    对 PDF 文档的每一页识别红框边框并去除。返回被去除的框列表。
    支持传入已打开的 fitz.Document 对象。
    """
    from utils.pdf_red_box import find_colored_rectangles
    boxes = find_colored_rectangles(doc)
    for page_num in range(len(doc)):
        page = doc[page_num]
        page_boxes = [b for b in boxes if b.get('page', 0) == page_num]
        if page_boxes:
            _remove_red_box_borders(page, page_boxes)
    return boxes


def _get_content_mask(img_gray):
    """内容掩码：黑色内容=255，白色背景=0"""
    inv = ImageOps.invert(img_gray)
    mask = inv.point(lambda x: 255 if x > 30 else 0, 'L')
    return mask


def _get_content_mask_soft(img_gray):
    """软边缘内容掩码"""
    inv = ImageOps.invert(img_gray)
    enhancer = ImageEnhance.Contrast(inv)
    inv = enhancer.enhance(2.0)
    return inv


def _emboss_metal(img_gray, direction='up', metal_color=None, strength=1.5):
    """
    通用金属浮雕效果生成器 - 基于距离变换 + EMBOSS 滤镜
    
    特点：
    - 使用 scipy 距离变换生成圆润的高度图
    - 使用 PIL EMBOSS 滤镜产生强烈明暗对比
    - 高对比度金属色调映射，效果更接近 demo
    
    direction: 'up' 凸起 / 'down' 凹陷
    metal_color: 金属基础色 (r, g, b)，None=银灰
    strength: 浮雕强度（1.0=轻柔，3.0=强烈）
    """
    import numpy as np
    from scipy import ndimage
    
    w, h = img_gray.size
    
    # 硬内容掩码：黑色内容=255，白色背景=0
    mask = _get_content_mask(img_gray)
    mask_np = np.array(mask)
    
    # 1. 距离变换：内容内部距离边缘越远越高
    distance = ndimage.distance_transform_edt(mask_np)
    if distance.max() > 0:
        distance = distance / distance.max() * 255
    
    # 2. 形状调整：让中心更平、边缘更陡，增强立体感
    # 增强形状调整，让边缘更陡峭
    gamma = 0.4 / max(strength, 0.3)
    distance = np.power(distance / 255.0, gamma) * 255
    
    # 3. 凹陷时反相
    if direction == 'down':
        distance = 255 - distance
    
    height = Image.fromarray(distance.astype(np.uint8), 'L')
    
    # 4. 使用 EMBOSS 滤镜生成浮雕感（这是产生 demo 效果的关键）
    emboss = height.filter(ImageFilter.EMBOSS)
    
    # 5. 强烈增强对比度，让明暗边界更清晰
    # 大幅增强对比度，让凹凸效果更明显
    emboss = ImageEnhance.Contrast(emboss).enhance(3.0 + strength * 2.0)
    
    # 6. 色调映射到金属色（增强映射范围）
    # 增大对比度因子，让明暗差异更明显
    contrast_factor = 3.0 + strength * 0.8
    if metal_color:
        r_base, g_base, b_base = metal_color
        r = emboss.point(lambda x: max(0, min(255, int(r_base + (x - 128) * contrast_factor))))
        g = emboss.point(lambda x: max(0, min(255, int(g_base + (x - 128) * contrast_factor))))
        b = emboss.point(lambda x: max(0, min(255, int(b_base + (x - 128) * contrast_factor))))
        result = Image.merge('RGB', (r, g, b))
    else:
        # 银灰色映射：中性灰150，暗部更暗，亮部更亮
        # 增强明暗对比，让凹凸效果更明显
        r = emboss.point(lambda x: int(150 + (x - 128) * contrast_factor))
        g = emboss.point(lambda x: int(150 + (x - 128) * contrast_factor))
        b = emboss.point(lambda x: int(155 + (x - 128) * (contrast_factor * 0.95)))
        result = Image.merge('RGB', (r, g, b))
    
    # 7. 添加投影/高光边缘，进一步增强立体感
    # 增强边缘效果
    if strength >= 1.0:
        edges = mask.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.GaussianBlur(radius=1))
        edge_mask = edges.point(lambda x: min(255, int(x * (0.4 + strength * 0.15))))
        
        # 方向决定高光/阴影位置
        # 凸起：左上高光（浅色）、右下阴影（深色）
        # 凹陷：左上阴影（深色）、右下高光（浅色）
        dark_color = Image.new('RGB', (w, h), (40, 40, 45))
        light_color = Image.new('RGB', (w, h), (255, 255, 255))
        
        if direction == 'up':
            # 凸起：左上高光，右下阴影
            highlight_layer = ImageChops.offset(light_color, -2, -2)
            shadow_layer = ImageChops.offset(dark_color, 2, 2)
        else:
            # 凹陷：左上阴影，右下高光
            highlight_layer = ImageChops.offset(dark_color, -2, -2)
            shadow_layer = ImageChops.offset(light_color, 2, 2)
        
        result = Image.composite(highlight_layer, result, edge_mask)
        result = Image.composite(shadow_layer, result, edge_mask)
    
    # 8. 添加额外的投影效果，增强立体感
    if strength >= 1.0 and direction == 'up':
        shadow = _drop_shadow(img_gray, offset=(4, 4), blur=4, shadow_color=60)
        result = Image.alpha_composite(result.convert('RGBA'), shadow).convert('RGB')
    
    # 9. 将效果限制在内容区域内（背景白色）
    bg = Image.new('RGB', (w, h), (255, 255, 255))
    result = Image.composite(result, bg, mask)
    
    return result


# ========== 核心视觉效果函数 ==========

def effect_normal(img):
    """普通效果：清晰黑白，白底黑字"""
    img = _ensure_rgb(img)
    gray = img.convert('L')
    # 轻微增强对比度让线条更清晰
    enhancer = ImageEnhance.Contrast(gray)
    gray = enhancer.enhance(1.3)
    return gray.convert('RGB')


def effect_gold_flat(img, direction='up', strength=1.5):
    """
    金色平面效果（烫金版）- 基于EMBOSS的真实金属烫金
    金色底色 + 金属浮雕高光 + 颗粒质感
    """
    img = _ensure_rgba(img)
    gray = img.convert('L')
    w, h = img.size
    
    mask = _get_content_mask(gray)
    
    # 使用金属浮雕生成器，金色基础色
    metal = _emboss_metal(gray, direction=direction, metal_color=(230, 190, 40), strength=strength)
    
    # 添加额外的高光层（模拟镜面反射）
    emboss = gray.filter(ImageFilter.EMBOSS)
    hl_mask = emboss.point(lambda x: 255 if x > 150 else 0).filter(ImageFilter.GaussianBlur(radius=2))
    highlight = Image.new('RGB', (w, h), (255, 250, 200))
    metal = Image.composite(highlight, metal, hl_mask)
    
    # 白底合成
    bg = Image.new('RGB', (w, h), (255, 255, 255))
    result = Image.composite(metal, bg, mask)
    
    return result


def effect_gold_satin(img, direction='up', strength=1.5):
    """
    金色 satin 效果（平雕版-烫金/击凸）- 香槟金金属浮雕
    比 gold_flat 更柔和，偏香槟金
    """
    img = _ensure_rgba(img)
    gray = img.convert('L')
    w, h = img.size
    
    mask = _get_content_mask(gray)
    
    # 香槟金金属浮雕
    metal = _emboss_metal(gray, direction=direction, metal_color=(220, 200, 120), strength=strength)
    
    # 白底合成
    bg = Image.new('RGB', (w, h), (255, 255, 255))
    result = Image.composite(metal, bg, mask)
    
    return result


def _drop_shadow(img_gray, offset=(3, 3), blur=3, shadow_color=80):
    """
    为内容生成投影阴影（用于浮雕凸起效果）
    返回阴影层（RGBA）
    """
    mask = _get_content_mask(img_gray)
    # 阴影层
    shadow_mask = mask.point(lambda x: int(x * shadow_color / 255) if x > 0 else 0)
    shadow_r = Image.new('L', img_gray.size, 0)
    shadow_g = Image.new('L', img_gray.size, 0)
    shadow_b = Image.new('L', img_gray.size, 0)
    shadow = Image.merge('RGBA', (shadow_r, shadow_g, shadow_b, shadow_mask))
    # 模糊
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=blur))
    # 偏移
    shadow = ImageChops.offset(shadow, offset[0], offset[1])
    return shadow


def _bevel_effect(img_gray, direction='up'):
    """
    生成斜面/倒角效果，模拟3D厚度
    direction: 'up' = 凸起, 'down' = 凹陷
    """
    mask = _get_content_mask(img_gray)
    w, h = img_gray.size
    
    # 创建斜面效果
    bevel = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    
    # 使用边缘检测创建斜面
    edges = mask.filter(ImageFilter.FIND_EDGES)
    edges = edges.filter(ImageFilter.GaussianBlur(radius=1))
    
    if direction == 'up':
        # 凸起：左上亮，右下暗
        highlight = edges.point(lambda x: int(x * 0.8) if x > 30 else 0)
        shadow = edges.point(lambda x: int(x * 0.6) if x > 30 else 0)
        
        # 高光层（左上）
        hl = Image.merge('RGBA', (
            Image.new('L', (w, h), 255),
            Image.new('L', (w, h), 255),
            Image.new('L', (w, h), 255),
            highlight
        ))
        hl = ImageChops.offset(hl, -1, -1)
        
        # 阴影层（右下）
        sh = Image.merge('RGBA', (
            Image.new('L', (w, h), 0),
            Image.new('L', (w, h), 0),
            Image.new('L', (w, h), 0),
            shadow
        ))
        sh = ImageChops.offset(sh, 1, 1)
        
        return hl, sh
    else:
        # 凹陷：左上暗，右下亮
        shadow = edges.point(lambda x: int(x * 0.8) if x > 30 else 0)
        highlight = edges.point(lambda x: int(x * 0.6) if x > 30 else 0)
        
        # 阴影层（左上）
        sh = Image.merge('RGBA', (
            Image.new('L', (w, h), 0),
            Image.new('L', (w, h), 0),
            Image.new('L', (w, h), 0),
            shadow
        ))
        sh = ImageChops.offset(sh, -1, -1)
        
        # 高光层（右下）
        hl = Image.merge('RGBA', (
            Image.new('L', (w, h), 255),
            Image.new('L', (w, h), 255),
            Image.new('L', (w, h), 255),
            highlight
        ))
        hl = ImageChops.offset(hl, 1, 1)
        
        return hl, sh


def _emboss_3d(img_gray, depth=3):
    """
    生成3D浮雕效果（使用PIL的EMBOSS滤镜增强）
    """
    # 使用EMBOSS滤镜
    embossed = img_gray.filter(ImageFilter.EMBOSS)
    # 增强对比度
    enhancer = ImageEnhance.Contrast(embossed)
    embossed = enhancer.enhance(1.5)
    return embossed


def _inner_shadow(img_gray, offset=(-2, -2), blur=2, shadow_color=120):
    """
    为内容生成内阴影（用于压纹凹陷效果）
    """
    mask = _get_content_mask(img_gray)
    # 内阴影：内容区内部有阴影
    shadow = Image.new('RGBA', img_gray.size, (0, 0, 0, 0))
    shadow_mask = mask.point(lambda x: int(x * shadow_color / 255) if x > 0 else 0)
    shadow_r = Image.new('L', img_gray.size, 0)
    shadow_g = Image.new('L', img_gray.size, 0)
    shadow_b = Image.new('L', img_gray.size, 0)
    shadow = Image.merge('RGBA', (shadow_r, shadow_g, shadow_b, shadow_mask))
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=blur))
    shadow = ImageChops.offset(shadow, offset[0], offset[1])
    return shadow


def _highlight(img_gray, offset=(-2, -2), blur=2, highlight_color=200):
    """
    为内容生成高光（用于浮雕凸起效果）
    """
    mask = _get_content_mask(img_gray)
    highlight = Image.new('RGBA', img_gray.size, (0, 0, 0, 0))
    highlight_mask = mask.point(lambda x: int(x * highlight_color / 255) if x > 0 else 0)
    h_r = Image.new('L', img_gray.size, 255)
    h_g = Image.new('L', img_gray.size, 255)
    h_b = Image.new('L', img_gray.size, 255)
    highlight = Image.merge('RGBA', (h_r, h_g, h_b, highlight_mask))
    highlight = highlight.filter(ImageFilter.GaussianBlur(radius=blur))
    highlight = ImageChops.offset(highlight, offset[0], offset[1])
    return highlight


def effect_relief_strong(img, direction='up', strength=1.5):
    """
    强浮雕凸起效果（激凸版）- 基于EMBOSS的专业级银灰金属浮雕
    模拟真实金属凸起：EMBOSS滤镜 + 银灰色调 + 高光增强
    """
    img = _ensure_rgb(img)
    gray = img.convert('L')
    w, h = img.size
    
    mask = _get_content_mask(gray)
    
    # 银灰金属浮雕（凸起）
    metal = _emboss_metal(gray, direction=direction, metal_color=None, strength=strength)
    
    # 添加边缘高光增强立体感
    edges = mask.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.GaussianBlur(radius=1))
    edge_hl = Image.new('RGB', (w, h), (255, 255, 255))
    metal = Image.composite(edge_hl, metal, edges.point(lambda x: int(x * 0.2)))
    
    # 白底合成
    bg = Image.new('RGB', (w, h), (255, 255, 255))
    result = Image.composite(metal, bg, mask)
    
    return result


def effect_emboss_deboss(img, direction='down', strength=1.5):
    """
    压纹凹陷效果（压纹版）- 基于EMBOSS的专业级凹陷
    模拟真实压痕：EMBOSS滤镜 + 银灰色调 + 凹陷方向
    """
    img = _ensure_rgb(img)
    gray = img.convert('L')
    w, h = img.size
    
    mask = _get_content_mask(gray)
    
    # 银灰金属浮雕（凹陷）
    metal = _emboss_metal(gray, direction=direction, metal_color=None, strength=strength)
    
    # 白底合成
    bg = Image.new('RGB', (w, h), (255, 255, 255))
    result = Image.composite(metal, bg, mask)
    
    return result


def effect_deboss_strong(img, direction='down', strength=1.5):
    """
    强凹陷效果（激凹版）- 基于EMBOSS的深凹陷
    更强的凹陷感和立体感
    """
    img = _ensure_rgb(img)
    gray = img.convert('L')
    w, h = img.size
    
    mask = _get_content_mask(gray)
    
    # 银灰金属浮雕（强凹陷）
    metal = _emboss_metal(gray, direction=direction, metal_color=None, strength=strength)
    
    # 白底合成
    bg = Image.new('RGB', (w, h), (255, 255, 255))
    result = Image.composite(metal, bg, mask)
    
    return result


def effect_relief_gold(img, direction='up', strength=1.5):
    """
    金色浮雕效果（浮雕版）- 基于EMBOSS的专业级金色浮雕
    模拟真实金属浮雕：EMBOSE滤镜 + 金色调 + 高光增强
    """
    img = _ensure_rgb(img)
    gray = img.convert('L')
    w, h = img.size
    
    mask = _get_content_mask(gray)
    
    # 金色金属浮雕（凸起）
    metal = _emboss_metal(gray, direction=direction, metal_color=(255, 215, 0), strength=strength)
    
    # 添加边缘高光增强立体感
    edges = mask.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.GaussianBlur(radius=1))
    edge_hl = Image.new('RGB', (w, h), (255, 250, 220))
    metal = Image.composite(edge_hl, metal, edges.point(lambda x: int(x * 0.15)))
    
    # 暖白底合成
    bg = Image.new('RGB', (w, h), (250, 245, 230))
    result = Image.composite(metal, bg, mask)
    
    return result


def effect_relief_gold_multi(img, direction='up', strength=1.5):
    """
    多层金色浮雕效果（多层次浮雕版）- 基于EMBOSE的增强金色浮雕
    更强的浮雕感和金色金属光泽
    """
    img = _ensure_rgb(img)
    gray = img.convert('L')
    w, h = img.size
    
    mask = _get_content_mask(gray)
    
    # 强金色金属浮雕（凸起，更高强度）
    metal = _emboss_metal(gray, direction=direction, metal_color=(255, 215, 0), strength=strength)
    
    # 添加强边缘高光
    edges = mask.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.GaussianBlur(radius=1))
    edge_hl = Image.new('RGB', (w, h), (255, 250, 220))
    metal = Image.composite(edge_hl, metal, edges.point(lambda x: int(x * 0.2)))
    
    # 白底合成
    bg = Image.new('RGB', (w, h), (255, 255, 255))
    result = Image.composite(metal, bg, mask)
    
    return result


def effect_film_transparent(img):
    """菲林半透明效果 - 白底 + 半透明淡蓝灰 + 黑字"""
    img = _ensure_rgba(img)
    gray = img.convert('L')
    mask = _get_content_mask(gray)

    # 半透明菲林底色（淡蓝灰，80%不透明度）
    film = Image.new('RGBA', img.size, (210, 218, 235, 200))
    # 黑色内容
    content = Image.new('RGBA', img.size, (10, 10, 15, 255))
    content.putalpha(mask)

    bg = Image.new('RGBA', img.size, (255, 255, 255, 255))
    result = Image.alpha_composite(bg, film)
    result = Image.alpha_composite(result, content)

    return result.convert('RGB')


# ========== 效果分发器 ==========
EFFECT_FUNCTIONS = {
    'normal':            effect_normal,
    'gold_flat':         effect_gold_flat,
    'gold_satin':        effect_gold_satin,
    'emboss_deboss':     effect_emboss_deboss,
    'relief_strong':     effect_relief_strong,
    'deboss_strong':     effect_deboss_strong,
    'relief_gold':       effect_relief_gold,
    'relief_gold_multi': effect_relief_gold_multi,
    'film_transparent':  effect_film_transparent,
}


def apply_plate_effect(img, effect_type, emboss_direction='up', emboss_strength=1.5):
    func = EFFECT_FUNCTIONS.get(effect_type, effect_normal)
    try:
        if effect_type in ('gold_flat', 'gold_satin', 'relief_strong', 'emboss_deboss',
                           'deboss_strong', 'relief_gold', 'relief_gold_multi'):
            return func(img, direction=emboss_direction, strength=emboss_strength)
        return func(img)
    except Exception as e:
        logger.exception('版类效果处理失败: %s', effect_type)
        return effect_normal(img)


def _crop_to_box_area(img, boxes, zoom):
    """
    根据红框区域裁剪图片，只保留红框包围的内容区域，保持原始尺寸和间距。
    参考 demo/main.py 的做法：计算所有红框的最小包围盒，然后裁剪。
    
    :param img: PIL Image 对象（完整页面渲染图）
    :param boxes: 红框列表，每个框包含 {'x', 'y', 'width', 'height'}（PDF点坐标）
    :param zoom: 渲染缩放比例（dpi/72）
    :return: 裁剪后的 PIL Image，如果没有红框则返回原图
    """
    if not boxes:
        return img
    
    min_x = min(b['x'] for b in boxes)
    min_y = min(b['y'] for b in boxes)
    max_x = max(b['x'] + b['width'] for b in boxes)
    max_y = max(b['y'] + b['height'] for b in boxes)
    
    box_width = max_x - min_x
    box_height = max_y - min_y
    pad = min(box_width, box_height) * 0.02
    
    min_x = max(0, min_x - pad)
    min_y = max(0, min_y - pad)
    max_x = max_x + pad
    max_y = max_y + pad
    
    x1 = int(round(min_x * zoom))
    y1 = int(round(min_y * zoom))
    x2 = int(round(max_x * zoom))
    y2 = int(round(max_y * zoom))
    
    x1 = max(0, x1)
    y1 = max(0, y1)
    x2 = min(img.width, x2)
    y2 = min(img.height, y2)
    
    if x2 <= x1 or y2 <= y1:
        return img
    
    return img.crop((x1, y1, x2, y2))


def generate_effect_preview(pdf_path, output_path, product_name, plate_type_key=None,
                            dpi=150, emboss_direction='up', emboss_strength=1.5):
    """从PDF文件生成带版类视觉效果的预览图"""
    try:
        if not os.path.isabs(pdf_path):
            pdf_path = os.path.join(settings.MEDIA_ROOT, pdf_path)
        if not os.path.isabs(output_path):
            output_path = os.path.join(settings.MEDIA_ROOT, output_path)

        if not os.path.exists(pdf_path):
            return None

        doc = fitz.open(pdf_path)
        if len(doc) == 0:
            doc.close()
            return None

        # 去除红框标记线：红框仅用于计价，不应出现在效果预览图中
        # 获取红框列表用于后续裁剪
        boxes = remove_red_boxes_from_pdf(doc)

        page = doc[0]
        zoom = dpi / 72
        mat = fitz.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=mat)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        doc.close()

        # 根据红框区域裁剪图片，只保留红框包围的内容区域
        # 过滤出第0页的框，避免其他页面的框坐标干扰
        page0_boxes = [b for b in boxes if b.get('page', 0) == 0]
        img = _crop_to_box_area(img, page0_boxes, zoom)

        effect_type = get_effect_type(product_name, plate_type_key)
        result = apply_plate_effect(img, effect_type,
                                    emboss_direction=emboss_direction,
                                    emboss_strength=emboss_strength)

        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        result.save(output_path, "PNG")

        return output_path
    except Exception as e:
        logger.exception('生成版类效果图失败')
        return None


def get_effect_name(product_name, plate_type_key=None):
    effect_type = get_effect_type(product_name, plate_type_key)
    names = {
        'normal': '普通',
        'gold_flat': '烫金光泽',
        'gold_satin': '金色平雕',
        'emboss_deboss': '压纹凹陷',
        'relief_strong': '激凸浮雕',
        'deboss_strong': '激凹凹陷',
        'relief_gold': '金色浮雕',
        'relief_gold_multi': '多层金色浮雕',
        'film_transparent': '菲林半透明',
    }
    return names.get(effect_type, '普通')


# ========== 3D 渲染辅助函数 ==========

def generate_displacement_map(img, effect_type='relief', intensity=1.0, emboss_direction='up'):
    """
    生成高度图（Displacement Map）用于 Three.js 3D 渲染
    
    专业浮雕高度图：模拟圆润的浮雕边缘过渡
    - 内容中心最高
    - 边缘逐渐降低（圆润过渡）
    - 背景最低
    
    参数:
        emboss_direction: 'up' 凸起 / 'down' 凹陷
    
    返回: PIL Image (L模式，灰度图)
    """
    img = _ensure_rgb(img)
    gray = img.convert('L')
    
    # 反转：黑色内容=255（高），白色背景=0（低）
    inv = ImageOps.invert(gray)
    
    # 增强对比度
    enhancer = ImageEnhance.Contrast(inv)
    inv = enhancer.enhance(3.0)
    
    # 获取内容掩码
    mask = inv.point(lambda x: 255 if x > 15 else 0, 'L')
    
    # 计算距离变换：内容内部距离边缘的距离
    # 距离边缘越远 = 越高（中心最高）
    mask_np = np.array(mask)
    
    # 距离变换：每个像素到最近背景像素的距离
    distance = ndimage.distance_transform_edt(mask_np)
    
    # 归一化到0-255
    if distance.max() > 0:
        distance = (distance / distance.max()) * 255
    
    # 应用圆滑曲线（让顶部更平，边缘更陡）
    distance = np.power(distance / 255.0, 0.7) * 255
    
    height = Image.fromarray(distance.astype(np.uint8), 'L')
    
    # 根据效果类型调整基础高度
    if effect_type in ('gold_flat', 'gold_satin'):
        height = height.point(lambda x: int(x * 0.3))
    else:
        height = height.point(lambda x: int(x * 0.9))
    
    # 根据凹陷方向反转高度
    # 显式方向优先；若方向未提供，则退回到效果类型默认值
    if emboss_direction == 'down':
        should_invert = True
    elif emboss_direction == 'up':
        should_invert = False
    else:
        should_invert = effect_type in ('emboss_deboss', 'deboss_strong')
    
    if should_invert:
        height = ImageOps.invert(height)
    
    # 轻微平滑（保持圆润边缘）
    height = height.filter(ImageFilter.GaussianBlur(radius=2))
    
    # 应用强度
    if intensity != 1.0:
        height = height.point(lambda x: int(x * intensity))
    
    return height


def generate_normal_map(img, effect_type='relief', strength=3.0, emboss_direction='up'):
    """
    生成法线贴图（Normal Map）用于 Three.js 3D 渲染
    
    法线贴图可以让平面产生凹凸感，配合光照实现逼真3D效果
    增强版：使用Sobel算子计算更精确的法线，增强浮雕立体感
    
    参数:
        emboss_direction: 'up' 凸起 / 'down' 凹陷
    """
    displacement = generate_displacement_map(img, effect_type, intensity=1.0, emboss_direction=emboss_direction)
    
    # 将灰度高度图转换为法线贴图
    w, h = displacement.size
    disp_data = displacement.load()
    
    normal = Image.new('RGB', (w, h))
    normal_data = normal.load()
    
    for y in range(h):
        for x in range(w):
            # Sobel算子采样周围像素计算梯度（更精确）
            # 水平方向
            left2 = disp_data[max(0, x-2), y]
            left1 = disp_data[max(0, x-1), y]
            right1 = disp_data[min(w-1, x+1), y]
            right2 = disp_data[min(w-1, x+2), y]
            
            # 垂直方向
            up2 = disp_data[x, max(0, y-2)]
            up1 = disp_data[x, max(0, y-1)]
            down1 = disp_data[x, min(h-1, y+1)]
            down2 = disp_data[x, min(h-1, y+2)]
            
            # Sobel梯度计算
            dx = (-right2 + left2 - 2*right1 + 2*left1) * strength / 255.0
            dy = (-down2 + up2 - 2*down1 + 2*up1) * strength / 255.0
            dz = 1.0
            
            # 归一化
            length = (dx*dx + dy*dy + dz*dz) ** 0.5
            if length > 0:
                dx, dy, dz = dx/length, dy/length, dz/length
            
            # 转换到RGB [0, 255]
            r = int((dx * 0.5 + 0.5) * 255)
            g = int((dy * 0.5 + 0.5) * 255)
            b = int(dz * 255)
            
            normal_data[x, y] = (r, g, b)
    
    return normal


def generate_3d_preview_maps(file_path, output_dir, product_name, plate_type_key=None,
                             dpi=72, emboss_direction='up', emboss_strength=1.5, is_image=False):
    """
    生成 Three.js 3D 预览所需的贴图：
    - color_map.png: 彩色纹理（带版类效果）
    - displacement_map.png: 高度图
    - normal_map.png: 法线贴图
    
    支持 PDF 文件和图片文件（PNG/JPG 等）
    
    返回: {
        'color_url': '...',
        'displacement_url': '...',
        'normal_url': '...',
        'width': w,
        'height': h,
    }
    """
    try:
        from utils.pdf_processor import _get_pdf_local_path
        
        if not os.path.isabs(output_dir):
            output_dir = os.path.join(settings.MEDIA_ROOT, output_dir)
        
        os.makedirs(output_dir, exist_ok=True)
        
        img = None
        local_file_path = None
        temp_file_to_clean = None
        
        if is_image or file_path.lower().endswith(('.png', '.jpg', '.jpeg', '.bmp', '.gif', '.tiff')):
            local_file_path = _get_pdf_local_path(file_path)
            if not local_file_path:
                logger.error('[3D预览] 图片文件不存在或无法读取: %s', file_path)
                return None
            img = Image.open(local_file_path).convert('RGB')
            if local_file_path != file_path and not local_file_path.startswith(str(settings.MEDIA_ROOT)):
                temp_file_to_clean = local_file_path
        else:
            local_file_path = _get_pdf_local_path(file_path)
            if not local_file_path:
                logger.error('[3D预览] PDF文件不存在或无法读取: %s', file_path)
                return None
            
            # 打开PDF
            doc = fitz.open(local_file_path)
            if len(doc) == 0:
                doc.close()
                return None

            # 去除红框标记线：红框仅用于计价，不应出现在 3D 预览贴图中
            # 获取红框列表用于后续裁剪
            boxes = remove_red_boxes_from_pdf(doc)

            page = doc[0]
            zoom = dpi / 72
            mat = fitz.Matrix(zoom, zoom)
            pix = page.get_pixmap(matrix=mat)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            doc.close()
            
            # 根据红框区域裁剪图片，只保留红框包围的内容区域
            # 过滤出第0页的框，避免其他页面的框坐标干扰
            page0_boxes = [b for b in boxes if b.get('page', 0) == 0]
            img = _crop_to_box_area(img, page0_boxes, zoom)
            
            if local_file_path != file_path and not local_file_path.startswith(str(settings.MEDIA_ROOT)):
                temp_file_to_clean = local_file_path
        
        # 限制尺寸
        max_size = 1200
        if img.width > max_size or img.height > max_size:
            img.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
        
        # 获取效果类型（用于高度图/法线贴图的凹凸方向）
        effect_type = plate_type_key or get_effect_type(product_name)
        
        # 生成彩色效果图（始终使用金色浮雕效果，参考金色部分）
        color_img = effect_relief_gold(img, direction=emboss_direction, strength=emboss_strength)
        
        # 生成高度图和法线贴图（根据effect_type和emboss_direction决定凹凸方向）
        # 降低强度，让浮雕效果更薄更自然
        displacement = generate_displacement_map(img, effect_type,
                                                 intensity=0.3,
                                                 emboss_direction=emboss_direction)
        normal = generate_normal_map(img, effect_type,
                                     emboss_direction=emboss_direction)
        
        # 保存文件
        base_name = os.urandom(8).hex()
        color_path = os.path.join(output_dir, f"{base_name}_color.png")
        disp_path = os.path.join(output_dir, f"{base_name}_disp.png")
        normal_path = os.path.join(output_dir, f"{base_name}_normal.png")
        
        color_img.save(color_path, "PNG")
        displacement.save(disp_path, "PNG")
        normal.save(normal_path, "PNG")
        
        # 清理临时文件
        if temp_file_to_clean:
            try:
                os.unlink(temp_file_to_clean)
            except Exception:
                logger.warning('3D预览清理临时文件失败', exc_info=True)
        
        return {
            'color_url': settings.MEDIA_URL + f"customer_previews/{base_name}_color.png",
            'displacement_url': settings.MEDIA_URL + f"customer_previews/{base_name}_disp.png",
            'normal_url': settings.MEDIA_URL + f"customer_previews/{base_name}_normal.png",
            'width': img.width,
            'height': img.height,
        }
    except Exception:
        # 清理临时文件
        if 'temp_file_to_clean' in locals() and temp_file_to_clean:
            try:
                os.unlink(temp_file_to_clean)
            except Exception:
                logger.warning('3D预览清理临时文件失败', exc_info=True)
        logger.exception('生成3D预览贴图失败')
        return None
