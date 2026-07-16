# -*- coding: utf-8 -*-
"""???/?/??/???????????"""

import json
import logging
import urllib.request
from functools import lru_cache
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

OTHER_CODE = '__OTHER__'
OTHER_NAME = '????????'

DATA_DIR = Path(settings.BASE_DIR) / 'static' / 'data'
REMOTE_BASE = (
    'https://raw.githubusercontent.com/modood/Administrative-divisions-of-China/master/dist/'
)


def _download_file(filename: str) -> bool:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    target = DATA_DIR / filename
    url = REMOTE_BASE + filename
    try:
        urllib.request.urlretrieve(url, target)
        logger.info('???????: %s', filename)
        return True
    except Exception:
        logger.exception('????????: %s', filename)
        return False


def _load_json(filename: str):
    path = DATA_DIR / filename
    if not path.exists():
        _download_file(filename)
    if not path.exists():
        return None
    with open(path, encoding='utf-8') as f:
        return json.load(f)


@lru_cache(maxsize=1)
def get_provinces():
    data = _load_json('provinces.json')
    return data or []


@lru_cache(maxsize=1)
def get_cities():
    data = _load_json('cities.json')
    return data or []


@lru_cache(maxsize=1)
def get_areas():
    data = _load_json('areas.json')
    return data or []


@lru_cache(maxsize=1)
def get_streets():
    data = _load_json('streets.json')
    return data or []


def _with_other(items):
    result = [{'code': i.get('code', ''), 'name': i.get('name', '')} for i in items]
    result.append({'code': OTHER_CODE, 'name': OTHER_NAME})
    return result


def list_provinces():
    return _with_other(get_provinces())


def list_cities(province_code: str):
    items = [c for c in get_cities() if c.get('provinceCode') == province_code]
    return _with_other(items)


def list_areas(city_code: str):
    items = [a for a in get_areas() if a.get('cityCode') == city_code]
    return _with_other(items)


def list_streets(area_code: str):
    items = [s.get('name', '') for s in get_streets() if s.get('areaCode') == area_code]
    items = [{'code': name, 'name': name} for name in items if name]
    return _with_other(items)
