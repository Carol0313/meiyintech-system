# Express label scan: barcode/QR first, optional OCR fallback.
import logging
import re

logger = logging.getLogger(__name__)

SF_PATTERN = re.compile(r'SF\s*(\d{10,15})', re.I)


def normalize_sf_tracking(raw):
    if not raw:
        return None
    cleaned = re.sub(r'[\s\-]', '', raw.strip().upper())
    m = SF_PATTERN.search(cleaned)
    if m:
        return 'SF' + m.group(1)
    if cleaned.isdigit() and 12 <= len(cleaned) <= 15:
        return 'SF' + cleaned
    m = re.search(r'SF(\d{10,15})', cleaned, re.I)
    if m:
        return 'SF' + m.group(1)
    return None


def _decode_barcodes(img):
    from pyzbar.pyzbar import decode as zbar_decode

    results = []
    for symbol in zbar_decode(img):
        try:
            text = symbol.data.decode('utf-8', errors='ignore').strip()
        except Exception:
            continue
        if text:
            results.append((symbol.type, text))
    return results


def _ocr_text(img):
    import pytesseract
    return pytesseract.image_to_string(img, lang='chi_sim+eng')


def scan_express_label_image(image_file):
    from PIL import Image, ImageOps, ImageEnhance

    try:
        image_file.seek(0)
        img = Image.open(image_file)
        image_file.seek(0)
    except Exception as exc:
        return {
            'ok': False,
            'tracking_number': '',
            'method': '',
            'message': 'cannot read image: %s' % exc,
        }

    if img.mode not in ('RGB', 'L'):
        img = img.convert('RGB')

    candidates = []

    try:
        for angle in (0, 90, 180, 270):
            rotated = img if angle == 0 else img.rotate(angle, expand=True)
            for sym_type, text in _decode_barcodes(rotated):
                num = normalize_sf_tracking(text)
                if num:
                    method = 'qrcode' if sym_type == 'QRCODE' else 'barcode'
                    candidates.append((num, method))
    except ImportError:
        logger.warning('pyzbar not installed')
    except Exception as exc:
        logger.warning('barcode scan failed: %s', exc)

    if not candidates:
        try:
            enhanced = ImageEnhance.Contrast(img).enhance(1.8)
            enhanced = ImageOps.autocontrast(enhanced)
            for sym_type, text in _decode_barcodes(enhanced):
                num = normalize_sf_tracking(text)
                if num:
                    candidates.append((num, 'barcode_enhanced'))
        except Exception:
            pass

    if not candidates:
        try:
            num = normalize_sf_tracking(_ocr_text(img))
            if num:
                candidates.append((num, 'ocr'))
        except ImportError:
            pass
        except Exception as exc:
            logger.debug('ocr failed: %s', exc)

    if candidates:
        tracking, method = candidates[0]
        return {
            'ok': True,
            'tracking_number': tracking,
            'method': method,
            'message': 'ok',
        }

    return {
        'ok': False,
        'tracking_number': '',
        'method': '',
        'message': 'scan_failed',
    }
