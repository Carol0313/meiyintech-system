"""
PDF处理工具
包含：面积计算、预览图生成、PDF转纯黑
"""

import os
import io
import logging
import tempfile
import fitz
import cv2
import numpy as np
from PIL import Image
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

logger = logging.getLogger(__name__)


def _normalize_storage_path(file_path):
    """规范化存储路径，去掉 media URL 前缀与多余斜杠。"""
    if not file_path:
        return None
    path = str(file_path).replace('\\', '/').strip()
    media_url = (settings.MEDIA_URL or '/media/').lstrip('/')
    if media_url and path.startswith(media_url):
        path = path[len(media_url):]
    if path.startswith('/media/'):
        path = path[len('/media/'):]
    return path.lstrip('/')


def _get_pdf_local_path(file_path):
    """
    获取 PDF 的本地路径。如果文件在本地不存在，尝试从存储后端（如 OSS）下载到临时文件。
    :param file_path: 文件路径（绝对路径或相对于 MEDIA_ROOT 的路径）
    :return: 本地文件路径，失败返回 None
    """
    if not file_path:
        return None

    raw = str(file_path).replace('\\', '/').strip()
    # 绝对路径（含上传临时文件）必须在规范化之前处理，避免 lstrip('/') 破坏路径
    if os.path.isabs(raw):
        return raw if os.path.exists(raw) else None

    file_path = _normalize_storage_path(raw)
    if not file_path:
        return None

    local_path = os.path.join(settings.MEDIA_ROOT, file_path)
    if os.path.exists(local_path):
        return local_path
    # 尝试从存储后端（OSS）读取到临时文件
    try:
        if not default_storage.exists(file_path):
            logger.warning('[pdf_processor] 存储中不存在文件: %s', file_path)
            return None
        with default_storage.open(file_path, 'rb') as f:
            suffix = os.path.splitext(file_path)[1] or '.pdf'
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                for chunk in f.chunks():
                    tmp.write(chunk)
                return tmp.name
    except Exception:
        logger.exception('从存储后端读取文件失败: %s', file_path)
    return None


def cleanup_temp_pdf_path(local_path, original_path=None):
    """删除从 OSS 下载的临时 PDF 文件。"""
    if not local_path:
        return
    if original_path and local_path == original_path:
        return
    if local_path.startswith(str(settings.MEDIA_ROOT)):
        return
    try:
        os.unlink(local_path)
    except OSError:
        logger.warning('清理临时PDF文件失败: %s', local_path, exc_info=True)


def _get_safe_dpi(rect, max_pixels=4000*4000, base_dpi=300):
    """针对大页面自动降低 DPI，防止渲染时内存和 CPU 激增。"""
    page_w_in = rect.width / 72.0
    page_h_in = rect.height / 72.0
    estimated_pixels = (page_w_in * base_dpi) * (page_h_in * base_dpi)
    if estimated_pixels > max_pixels:
        return max(72, int(base_dpi * (max_pixels / estimated_pixels) ** 0.5))
    return base_dpi


def _save_png_to_storage(image_array, storage_path):
    """将 OpenCV 图像数组编码为 PNG 并保存到默认存储。"""
    success, encoded = cv2.imencode('.png', image_array)
    if not success:
        raise RuntimeError('PNG 编码失败')
    default_storage.save(storage_path, ContentFile(encoded.tobytes()))


def calculate_pdf_area(file_path):
    """
    计算PDF第一页的面积（cm²）
    :param file_path: 文件绝对路径或相对于MEDIA_ROOT的路径
    :return: float 面积(cm²)，失败返回0
    """
    try:
        local_path = _get_pdf_local_path(file_path)
        if not local_path:
            return 0
        doc = fitz.open(local_path)
        page = doc[0]
        rect = page.rect
        # 1 point = 1/72 inch = 25.4/72 mm
        width_mm = rect.width * 25.4 / 72
        height_mm = rect.height * 25.4 / 72
        area_cm2 = (width_mm * height_mm) / 100.0
        doc.close()
        # 清理临时文件
        if local_path != file_path and not local_path.startswith(str(settings.MEDIA_ROOT)):
            try:
                os.unlink(local_path)
            except Exception:
                logger.warning('清理临时PDF文件失败: %s', local_path, exc_info=True)
        return round(area_cm2, 1)
    except Exception as e:
        return 0


def convert_pdf_to_black(input_path, output_path=None, threshold=240):
    """
    将PDF所有内容转为纯黑色（保留页面尺寸，内容二值化为纯黑/白）
    用于制版预览，确保拼版效果清晰可见
    
    :param input_path: 输入PDF路径
    :param output_path: 输出PDF路径，None则覆盖原文件
    :param threshold: 灰度阈值，低于此值转为黑色（0-255）
    :return: 输出路径
    """
    if not os.path.isabs(input_path):
        input_path = os.path.join(settings.MEDIA_ROOT, input_path)
    
    if output_path is None:
        output_path = input_path
    elif not os.path.isabs(output_path):
        output_path = os.path.join(settings.MEDIA_ROOT, output_path)
    
    doc = fitz.open(input_path)
    new_doc = fitz.open()
    
    # 安全限制1：最多处理前 10 页，防止多页大文件拖垮服务器
    max_pages = 10
    page_count = min(len(doc), max_pages)
    
    # 安全限制2：单页最大渲染像素限制（约 16MP，平衡质量与内存）
    MAX_PIXELS = 4000 * 4000  # 1600万像素
    
    for page_idx in range(page_count):
        page = doc[page_idx]
        
        # 根据页面尺寸动态计算安全 DPI，避免内存爆炸
        rect = page.rect
        page_w_in = rect.width / 72.0
        page_h_in = rect.height / 72.0
        estimated_pixels = (page_w_in * 300) * (page_h_in * 300)
        
        if estimated_pixels > MAX_PIXELS:
            # 动态降低 DPI，确保不超过安全像素上限
            safe_dpi = max(72, int(300 * (MAX_PIXELS / estimated_pixels) ** 0.5))
        else:
            safe_dpi = 300
        
        pix = page.get_pixmap(colorspace=fitz.CS_GRAY, dpi=safe_dpi)
        img = Image.frombytes("L", [pix.width, pix.height], pix.samples)
        
        # 二值化：所有非纯白内容转为纯黑，纯白保持白色
        # 使用阈值：低于threshold的转为黑色(0)，高于的转为白色(255)
        img_bw = img.point(lambda x: 0 if x < threshold else 255, '1')
        img_rgb = img_bw.convert("RGB")
        
        # 保存为PNG字节流
        img_bytes = io.BytesIO()
        img_rgb.save(img_bytes, format='PNG')
        img_bytes.seek(0)
        
        # 在新PDF中创建同尺寸页面并插入处理后的图片
        new_page = new_doc.new_page(width=rect.width, height=rect.height)
        new_page.insert_image(rect, stream=img_bytes.read())
    
    new_doc.save(output_path)
    new_doc.close()
    doc.close()
    return output_path


def generate_pdf_preview(pdf_path, output_filename, dpi=150, black_only=False, return_size=False):
    """
    生成PDF第一页的预览图，并保存到Django默认存储后端（本地或OSS）
    :param pdf_path: PDF文件路径
    :param output_filename: 输出文件名（相对于MEDIA_ROOT）
    :param dpi: 分辨率
    :param black_only: 是否转为纯黑预览（用于制版显示）
    :param return_size: 是否同时返回图片尺寸 (width, height)
    :return: 输出文件URL，或 (URL, width, height) 元组，失败返回 None
    """
    try:
        local_pdf_path = _get_pdf_local_path(pdf_path)
        if not local_pdf_path:
            logger.warning("[generate_pdf_preview] PDF 文件不存在: %s", pdf_path)
            return None

        doc = fitz.open(local_pdf_path)
        page = doc[0]
        zoom = dpi / 72
        mat = fitz.Matrix(zoom, zoom)

        safe_dpi = _get_safe_dpi(page.rect, base_dpi=dpi)
        mat = fitz.Matrix(safe_dpi / 72, safe_dpi / 72)

        if black_only:
            try:
                pix = page.get_pixmap(matrix=mat, colorspace=fitz.CS_GRAY)
                img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
                _, img_bw = cv2.threshold(img, 240, 255, cv2.THRESH_BINARY)
                success, buf = cv2.imencode('.png', img_bw)
                if not success:
                    raise RuntimeError('PNG 编码失败')
                png_bytes = buf.tobytes()
            except Exception as e:
                logger.warning("[generate_pdf_preview] 灰度渲染失败，回退到RGB: %s", e)
                pix = page.get_pixmap(matrix=mat)
                png_bytes = pix.tobytes("png")
        else:
            pix = page.get_pixmap(matrix=mat)
            png_bytes = pix.tobytes("png")

        img_width = pix.width
        img_height = pix.height
        doc.close()

        if not default_storage.exists(output_filename):
            default_storage.save(output_filename, ContentFile(png_bytes))

        if local_pdf_path != pdf_path and not local_pdf_path.startswith(str(settings.MEDIA_ROOT)):
            try:
                os.unlink(local_pdf_path)
            except Exception:
                pass

        url = default_storage.url(output_filename)
        if return_size:
            return url, img_width, img_height
        return url

    except Exception as e:
        logger.exception("[generate_pdf_preview] 生成预览图失败: %s", e)
        return None



def generate_pdf_preview2(
    input_path,
    dpi=120,
):
    doc = fitz.open(input_path)

    try:
        pt_to_mm = 25.4 / 72.0
        box_results = []

        for page in doc:
            safe_dpi = _get_safe_dpi(page.rect, base_dpi=dpi)
            mat = fitz.Matrix(safe_dpi / 72, safe_dpi / 72)
            pix = page.get_pixmap(matrix=mat, alpha=False)

            img = np.frombuffer(
                pix.samples,
                dtype=np.uint8
            ).reshape(pix.height, pix.width, pix.n)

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

            mask = cv2.bitwise_or(mask1, mask2)

            kernel = np.ones((5, 5), np.uint8)

            mask = cv2.dilate(mask, kernel, iterations=2)
            mask = cv2.morphologyEx(
                mask,
                cv2.MORPH_CLOSE,
                kernel,
                iterations=2
            )

            contours, _ = cv2.findContours(
                mask,
                cv2.RETR_EXTERNAL,
                cv2.CHAIN_APPROX_SIMPLE
            )

            filled_mask = np.zeros_like(mask)

            cv2.drawContours(
                filled_mask,
                contours,
                -1,
                255,
                thickness=cv2.FILLED
            )

            contours, _ = cv2.findContours(
                filled_mask,
                cv2.RETR_EXTERNAL,
                cv2.CHAIN_APPROX_SIMPLE
            )

            page_boxes = []

            for c in contours:
                x, y, bw, bh = cv2.boundingRect(c)

                if bw * bh < 1500:
                    continue

                pad = 10

                x1 = max(x + pad, 0)
                y1 = max(y + pad, 0)
                x2 = min(x + bw - pad, w)
                y2 = min(y + bh - pad, h)

                if x2 <= x1 or y2 <= y1:
                    continue

                box_width = x2 - x1
                box_height = y2 - y1
                box_area_pixel = box_width * box_height

                # 【修复】用实际渲染的 safe_dpi 换算 mm，而非参数 dpi
                # （大页面会被 _get_safe_dpi 动态降 dpi，用参数 dpi 会算错尺寸）
                box_width_mm = round(box_width / safe_dpi * 25.4, 1)
                box_height_mm = round(box_height / safe_dpi * 25.4, 1)
                box_area_mm2 = round(box_width_mm * box_height_mm, 1)

                page_boxes.append({
                    'x': x1,
                    'y': y1,
                    'width': box_width,
                    'height': box_height,
                    'area_pixel': box_area_pixel,
                    'width_mm': box_width_mm,
                    'height_mm': box_height_mm,
                    'area_mm2': box_area_mm2,
                    'page': page.number,
                })

            page_boxes.sort(key=lambda b: -b['area_pixel'])
            box_results.extend(page_boxes)

        return {
            'boxes': box_results,
            'box_count': len(box_results),
            'page_width': w,
            'page_height': h,
            'dpi': dpi,
        }

    finally:
        doc.close()


def extract_box_images(
    input_path,
    storage_dir,
    dpi=120,
    color_mode="binary",
    box_info=None,
):
    doc = fitz.open(input_path)

    try:
        pt_to_mm = 25.4 / 72.0
        result = []

        for page in doc:
            safe_dpi = _get_safe_dpi(page.rect, base_dpi=dpi)
            mat = fitz.Matrix(safe_dpi / 72, safe_dpi / 72)
            pix = page.get_pixmap(matrix=mat, alpha=False)

            img = np.frombuffer(
                pix.samples,
                dtype=np.uint8
            ).reshape(pix.height, pix.width, pix.n)

            if pix.n == 4:
                img = cv2.cvtColor(img, cv2.COLOR_RGBA2BGR)
            else:
                img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)

            h, w = img.shape[:2]

            # 【修复】pt->px 换算必须用实际渲染的 safe_dpi，
            # 否则大页面被动态降 dpi 后裁剪坐标会整体偏移
            pt_scale = safe_dpi / 72.0

            gray_page = None
            binary_page = None
            if color_mode in ("gray", "binary"):
                gray_page = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            if color_mode == "binary":
                _, binary_page = cv2.threshold(
                    gray_page,
                    0,
                    255,
                    cv2.THRESH_BINARY + cv2.THRESH_OTSU,
                )

            if box_info and box_info.get('boxes'):
                boxes_on_page = [
                    b for b in box_info['boxes']
                    if b.get('page', 0) == page.number
                ]
            else:
                boxes_on_page = None

            if boxes_on_page:
                for idx, box_data in enumerate(boxes_on_page):
                    x_pt = box_data.get('x', 0)
                    y_pt = box_data.get('y', 0)
                    width_pt = box_data.get('width', 0)
                    height_pt = box_data.get('height', 0)

                    x1 = max(int(x_pt * pt_scale) - 10, 0)
                    y1 = max(int(y_pt * pt_scale) - 10, 0)
                    x2 = min(int((x_pt + width_pt) * pt_scale) + 10, w)
                    y2 = min(int((y_pt + height_pt) * pt_scale) + 10, h)

                    if x2 <= x1 or y2 <= y1:
                        continue

                    if color_mode == "color":
                        crop = img[y1:y2, x1:x2]
                    elif color_mode == "gray":
                        crop = gray_page[y1:y2, x1:x2]
                    else:
                        crop = binary_page[y1:y2, x1:x2]

                    box_width = x2 - x1
                    box_height = y2 - y1
                    # 【修复】mm 尺寸按框的 PDF 点坐标精确换算；
                    # 裁剪图保留 ±10px 视觉边距，但边距不计入框尺寸
                    # （此前按含边距的裁剪像素换算，36dpi 下每维度虚增约 14mm，
                    #  是「预览详情面板尺寸偏大」投诉的根因）
                    box_width_mm = round(width_pt * pt_to_mm, 1)
                    box_height_mm = round(height_pt * pt_to_mm, 1)
                    box_area_mm2 = round(box_width_mm * box_height_mm, 1)

                    output_filename = f"box_{page.number}_{idx}.png"
                    storage_path = f"{storage_dir}/{output_filename}"
                    _save_png_to_storage(crop, storage_path)

                    result.append({
                        'index': idx,
                        'page': page.number,
                        'x': x1,
                        'y': y1,
                        'width': box_width,
                        'height': box_height,
                        'width_mm': box_width_mm,
                        'height_mm': box_height_mm,
                        'area_mm2': box_area_mm2,
                        'file_path': storage_path,
                    })
            else:
                hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)

                lower1 = np.array([0, 80, 80])
                upper1 = np.array([15, 255, 255])

                lower2 = np.array([160, 80, 80])
                upper2 = np.array([180, 255, 255])

                mask1 = cv2.inRange(hsv, lower1, upper1)
                mask2 = cv2.inRange(hsv, lower2, upper2)

                mask = cv2.bitwise_or(mask1, mask2)

                kernel = np.ones((5, 5), np.uint8)

                mask = cv2.dilate(mask, kernel, iterations=2)
                mask = cv2.morphologyEx(
                    mask,
                    cv2.MORPH_CLOSE,
                    kernel,
                    iterations=2
                )

                contours, _ = cv2.findContours(
                    mask,
                    cv2.RETR_EXTERNAL,
                    cv2.CHAIN_APPROX_SIMPLE
                )

                filled_mask = np.zeros_like(mask)

                cv2.drawContours(
                    filled_mask,
                    contours,
                    -1,
                    255,
                    thickness=cv2.FILLED
                )

                contours, _ = cv2.findContours(
                    filled_mask,
                    cv2.RETR_EXTERNAL,
                    cv2.CHAIN_APPROX_SIMPLE
                )

                for idx, c in enumerate(contours):
                    x, y, bw, bh = cv2.boundingRect(c)

                    if bw * bh < 1500:
                        continue

                    pad = 10

                    x1 = max(x + pad, 0)
                    y1 = max(y + pad, 0)
                    x2 = min(x + bw - pad, w)
                    y2 = min(y + bh - pad, h)

                    if x2 <= x1 or y2 <= y1:
                        continue

                    crop = img[y1:y2, x1:x2]

                    if color_mode == "gray":
                        crop = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
                    elif color_mode == "binary":
                        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
                        _, crop = cv2.threshold(
                            gray, 0, 255,
                            cv2.THRESH_BINARY + cv2.THRESH_OTSU
                        )

                    box_width = x2 - x1
                    box_height = y2 - y1
                    # 【修复】mm 按检测轮廓原始 bbox(bw/bh) 换算；
                    # ±10px 内缩仅用于裁剪画面，不计入框尺寸，
                    # 避免内缩边距被误算成尺寸偏差
                    box_width_mm = round(bw / safe_dpi * 25.4, 1)
                    box_height_mm = round(bh / safe_dpi * 25.4, 1)
                    box_area_mm2 = round(box_width_mm * box_height_mm, 1)

                    output_filename = f"box_{page.number}_{idx}.png"
                    storage_path = f"{storage_dir}/{output_filename}"
                    _save_png_to_storage(crop, storage_path)

                    result.append({
                        'index': idx,
                        'page': page.number,
                        'x': x1,
                        'y': y1,
                        'width': box_width,
                        'height': box_height,
                        'width_mm': box_width_mm,
                        'height_mm': box_height_mm,
                        'area_mm2': box_area_mm2,
                        'file_path': storage_path,
                    })

        result.sort(key=lambda b: -b['area_mm2'])

        return {
            'boxes': result,
            'box_count': len(result),
            'output_dir': storage_dir,
        }

    finally:
        doc.close()


def generate_red_box_previews(pdf_path, storage_dir, dpi=150):
    """
    根据红框识别数据裁剪PDF，为每个红框生成独立的预览图
    完全参考 generate_pdf_preview2 的处理方式：使用 OpenCV HSV 检测红框、保持原始彩色、不压缩、padding向内收缩
    :param pdf_path: PDF文件路径（绝对路径或相对于MEDIA_ROOT的路径）
    :param storage_dir: 存储目录（相对于MEDIA_ROOT）
    :param dpi: 分辨率
    :return: 预览图信息列表 [{index, file_path, width_mm, height_mm}], 失败返回空列表
    """
    try:
        local_pdf_path = _get_pdf_local_path(pdf_path)
        if not local_pdf_path:
            logger.warning("[generate_red_box_previews] PDF 文件不存在: %s", pdf_path)
            return []

        doc = fitz.open(local_pdf_path)

        try:
            results = []

            for page in doc:
                safe_dpi = _get_safe_dpi(page.rect, base_dpi=dpi)
                mat = fitz.Matrix(safe_dpi / 72, safe_dpi / 72)
                pix = page.get_pixmap(matrix=mat, alpha=False)

                img = np.frombuffer(
                    pix.samples,
                    dtype=np.uint8
                ).reshape(pix.height, pix.width, pix.n)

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

                mask = cv2.bitwise_or(mask1, mask2)

                kernel = np.ones((5, 5), np.uint8)

                mask = cv2.dilate(mask, kernel, iterations=2)
                mask = cv2.morphologyEx(
                    mask,
                    cv2.MORPH_CLOSE,
                    kernel,
                    iterations=2
                )

                contours, _ = cv2.findContours(
                    mask,
                    cv2.RETR_EXTERNAL,
                    cv2.CHAIN_APPROX_SIMPLE
                )

                filled_mask = np.zeros_like(mask)

                cv2.drawContours(
                    filled_mask,
                    contours,
                    -1,
                    255,
                    thickness=cv2.FILLED
                )

                contours, _ = cv2.findContours(
                    filled_mask,
                    cv2.RETR_EXTERNAL,
                    cv2.CHAIN_APPROX_SIMPLE
                )

                for idx, c in enumerate(contours):
                    x, y, bw, bh = cv2.boundingRect(c)

                    if bw * bh < 1500:
                        continue

                    pad = 10

                    x1 = max(x + pad, 0)
                    y1 = max(y + pad, 0)
                    x2 = min(x + bw - pad, w)
                    y2 = min(y + bh - pad, h)

                    if x2 <= x1 or y2 <= y1:
                        continue

                    crop = img[y1:y2, x1:x2]

                    output_filename = f"red_box_{page.number}_{idx}.png"
                    storage_path = f"{storage_dir}/{output_filename}"

                    _save_png_to_storage(crop, storage_path)

                    box_width = x2 - x1
                    box_height = y2 - y1
                    # 【修复】用实际渲染的 safe_dpi 换算 mm，而非参数 dpi
                    box_width_mm = round(box_width / safe_dpi * 25.4, 1)
                    box_height_mm = round(box_height / safe_dpi * 25.4, 1)

                    results.append({
                        'index': idx,
                        'file_path': storage_path,
                        'width_mm': box_width_mm,
                        'height_mm': box_height_mm,
                    })

            results.sort(key=lambda b: -b['width_mm'] * b['height_mm'])
            logger.info(f"[generate_red_box_previews] 生成 {len(results)} 个红框预览图")
            return results

        finally:
            doc.close()
            cleanup_temp_pdf_path(local_pdf_path, pdf_path)

    except Exception as e:
        logger.exception("[generate_red_box_previews] 生成红框预览图失败: %s", e)
        return []


def generate_precise_red_box_previews(pdf_path, storage_dir, boxes, dpi=150):
    """
    按已确认的红框列表（与计费同源）裁剪预览图。
    boxes 需含 PDF 点坐标 x/y/width/height（及可选 page）。
    返回 [{index, file_path, width_mm, height_mm, source:'precise'}, ...]
    """
    if not boxes:
        return []
    usable = []
    for b in boxes:
        if not isinstance(b, dict):
            continue
        try:
            w = float(b.get('width') or 0)
            h = float(b.get('height') or 0)
        except (TypeError, ValueError):
            continue
        if w <= 0 or h <= 0:
            continue
        usable.append(b)
    if not usable:
        logger.warning(
            '[generate_precise_red_box_previews] 无可用坐标，跳过精确裁剪: %s',
            pdf_path,
        )
        return []

    cropped = extract_box_images(
        pdf_path,
        storage_dir,
        dpi=dpi,
        color_mode='color',
        box_info={'boxes': usable},
    )
    results = []
    for i, item in enumerate(cropped or []):
        width_mm = item.get('width_mm')
        height_mm = item.get('height_mm')
        if i < len(usable):
            bl = float(usable[i].get('length_mm') or 0)
            bw = float(usable[i].get('width_mm') or 0)
            if bl > 0 and bw > 0:
                width_mm = round(max(bl, bw), 2)
                height_mm = round(min(bl, bw), 2)
        results.append({
            'index': i,
            'file_path': item.get('file_path', ''),
            'width_mm': width_mm,
            'height_mm': height_mm,
            'source': 'precise',
        })
    logger.info(
        '[generate_precise_red_box_previews] 精确裁剪 %d 个框 -> %s',
        len(results),
        storage_dir,
    )
    return results


def heal_order_item_red_box_previews(item):
    """
    清洗订单明细说明标签框，并按计费同源 red_box_data 重生成 precise 预览。
    返回是否改动了 item。
    """
    import json

    if not item.file:
        return False

    from utils.pdf_red_box import (
        enrich_boxes_inner_text,
        filter_instruction_label_boxes,
    )
    from utils.red_box_merge import serialize_red_boxes

    changed = False
    raw_boxes = []
    if item.red_box_data:
        try:
            parsed = json.loads(item.red_box_data)
            if isinstance(parsed, list):
                raw_boxes = [dict(b) for b in parsed if isinstance(b, dict)]
        except (json.JSONDecodeError, TypeError):
            raw_boxes = []

    billing_boxes = list(raw_boxes)
    if raw_boxes:
        local_pdf = _get_pdf_local_path(item.file.name)
        try:
            if local_pdf:
                enrich_boxes_inner_text(local_pdf, raw_boxes)
        finally:
            if local_pdf:
                cleanup_temp_pdf_path(local_pdf, item.file.name)

        filtered_boxes = filter_instruction_label_boxes(raw_boxes)
        if len(filtered_boxes) != len(raw_boxes):
            item.red_box_data = json.dumps(
                serialize_red_boxes(filtered_boxes),
                ensure_ascii=False,
            )
            changed = True
            try:
                item.sync_pricing_with_red_boxes()
            except Exception:
                logger.exception('heal red box pricing sync failed item=%s', item.pk)
        billing_boxes = filtered_boxes

    previews = item.red_box_previews if isinstance(item.red_box_previews, list) else []
    precise_ok = (
        bool(previews)
        and all(isinstance(p, dict) and p.get('source') == 'precise' for p in previews)
        and (not billing_boxes or len(previews) == len(billing_boxes))
        and (billing_boxes or not previews)
    )
    if not precise_ok:
        storage_dir = f"previews/red_boxes/{item.id}"
        new_previews = []
        if billing_boxes:
            new_previews = generate_precise_red_box_previews(
                item.file.name, storage_dir, billing_boxes, dpi=150,
            )
        item.red_box_previews = new_previews
        changed = True

    if changed:
        update_fields = ['red_box_data', 'red_box_previews']
        if hasattr(item, 'area'):
            update_fields.append('area')
        if hasattr(item, 'total_price'):
            update_fields.append('total_price')
        # save may recompute; prefer broad save after sync
        item.save()
    return changed


def merge_box_images(box_images, storage_path, max_cols=4, max_thumb_width=200):
    if not box_images:
        return None

    images = []
    max_height = 0

    for item in box_images:
        file_path = item.get('full_path') or item.get('file_path')
        if not file_path:
            continue
        try:
            if os.path.exists(file_path):
                img = Image.open(file_path)
            else:
                with default_storage.open(file_path, 'rb') as fh:
                    img = Image.open(fh)
        except Exception:
            continue
        
        width, height = img.size
        if width > max_thumb_width:
            ratio = max_thumb_width / width
            height = int(height * ratio)
            width = max_thumb_width
            img = img.resize((width, height), Image.Resampling.LANCZOS)
        images.append(img)
        if height > max_height:
            max_height = height

    cols = min(len(images), max_cols)
    rows = (len(images) + cols - 1) // cols

    total_width = cols * max_thumb_width
    total_height = rows * max_height

    canvas = Image.new('RGB', (total_width, total_height), (255, 255, 255))

    for i, img in enumerate(images):
        row = i // cols
        col = i % cols
        x = col * max_thumb_width
        y = row * max_height
        img_width, img_height = img.size
        canvas.paste(img, (x, y + (max_height - img_height) // 2))

    buffer = io.BytesIO()
    canvas.save(buffer, "PNG")
    buffer.seek(0)
    default_storage.save(storage_path, buffer)
    return storage_path
