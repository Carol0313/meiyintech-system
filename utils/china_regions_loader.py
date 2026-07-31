# -*- coding: utf-8 -*-
"""中国省 / 市 / 区县 / 街道 区划数据加载。

优先读 static/data/*.json；缺失或为空时使用内置兜底，避免依赖 GitHub 下载，
并避免把空结果写入缓存导致进程内一直无省份。
"""

import json
import logging
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

OTHER_CODE = '__OTHER__'
OTHER_NAME = '其他（手动填写）'

DATA_DIR = Path(settings.BASE_DIR) / 'static' / 'data'

# 与 static/data/provinces.json 对齐（含港澳台便于手动地址）
FALLBACK_PROVINCES = [
    {'code': '11', 'name': '北京市'},
    {'code': '12', 'name': '天津市'},
    {'code': '13', 'name': '河北省'},
    {'code': '14', 'name': '山西省'},
    {'code': '15', 'name': '内蒙古自治区'},
    {'code': '21', 'name': '辽宁省'},
    {'code': '22', 'name': '吉林省'},
    {'code': '23', 'name': '黑龙江省'},
    {'code': '31', 'name': '上海市'},
    {'code': '32', 'name': '江苏省'},
    {'code': '33', 'name': '浙江省'},
    {'code': '34', 'name': '安徽省'},
    {'code': '35', 'name': '福建省'},
    {'code': '36', 'name': '江西省'},
    {'code': '37', 'name': '山东省'},
    {'code': '41', 'name': '河南省'},
    {'code': '42', 'name': '湖北省'},
    {'code': '43', 'name': '湖南省'},
    {'code': '44', 'name': '广东省'},
    {'code': '45', 'name': '广西壮族自治区'},
    {'code': '46', 'name': '海南省'},
    {'code': '50', 'name': '重庆市'},
    {'code': '51', 'name': '四川省'},
    {'code': '52', 'name': '贵州省'},
    {'code': '53', 'name': '云南省'},
    {'code': '54', 'name': '西藏自治区'},
    {'code': '61', 'name': '陕西省'},
    {'code': '62', 'name': '甘肃省'},
    {'code': '63', 'name': '青海省'},
    {'code': '64', 'name': '宁夏回族自治区'},
    {'code': '65', 'name': '新疆维吾尔自治区'},
    {'code': '81', 'name': '香港特别行政区'},
    {'code': '82', 'name': '澳门特别行政区'},
    {'code': '71', 'name': '台湾省'},
]

# 短名 → 省代码（对齐 static/js/china_regions.js）
_PROVINCE_SHORT_TO_CODE = {
    '北京': '11', '天津': '12', '河北': '13', '山西': '14', '内蒙古': '15',
    '辽宁': '21', '吉林': '22', '黑龙江': '23', '上海': '31', '江苏': '32',
    '浙江': '33', '安徽': '34', '福建': '35', '江西': '36', '山东': '37',
    '河南': '41', '湖北': '42', '湖南': '43', '广东': '44', '广西': '45',
    '海南': '46', '重庆': '50', '四川': '51', '贵州': '52', '云南': '53',
    '西藏': '54', '陕西': '61', '甘肃': '62', '青海': '63', '宁夏': '64',
    '新疆': '65', '香港': '81', '澳门': '82', '台湾': '71',
}

# 主要城市兜底（与 china_regions.js 一致）
_FALLBACK_CITIES_BY_SHORT = {
    '北京': ['北京市'], '天津': ['天津市'], '上海': ['上海市'], '重庆': ['重庆市'],
    '河北': ['石家庄', '唐山', '秦皇岛', '邯郸', '邢台', '保定', '张家口', '承德', '沧州', '廊坊', '衡水'],
    '山西': ['太原', '大同', '阳泉', '长治', '晋城', '朔州', '晋中', '运城', '忻州', '临汾', '吕梁'],
    '内蒙古': ['呼和浩特', '包头', '乌海', '赤峰', '通辽', '鄂尔多斯', '呼伦贝尔', '巴彦淖尔', '乌兰察布', '兴安盟', '锡林郭勒', '阿拉善盟'],
    '辽宁': ['沈阳', '大连', '鞍山', '抚顺', '本溪', '丹东', '锦州', '营口', '阜新', '辽阳', '盘锦', '铁岭', '朝阳', '葫芦岛'],
    '吉林': ['长春', '吉林', '四平', '辽源', '通化', '白山', '松原', '白城', '延边'],
    '黑龙江': ['哈尔滨', '齐齐哈尔', '鸡西', '鹤岗', '双鸭山', '大庆', '伊春', '佳木斯', '七台河', '牡丹江', '黑河', '绥化', '大兴安岭'],
    '江苏': ['南京', '苏州', '无锡', '常州', '镇江', '南通', '泰州', '扬州', '盐城', '淮安', '宿迁', '徐州', '连云港'],
    '浙江': ['杭州', '宁波', '温州', '嘉兴', '湖州', '绍兴', '金华', '衢州', '舟山', '台州', '丽水'],
    '安徽': ['合肥', '芜湖', '蚌埠', '淮南', '马鞍山', '淮北', '铜陵', '安庆', '黄山', '滁州', '阜阳', '宿州', '六安', '亳州', '池州', '宣城'],
    '福建': ['福州', '厦门', '莆田', '三明', '泉州', '漳州', '南平', '龙岩', '宁德'],
    '江西': ['南昌', '景德镇', '萍乡', '九江', '新余', '鹰潭', '赣州', '吉安', '宜春', '抚州', '上饶'],
    '山东': ['济南', '青岛', '淄博', '枣庄', '东营', '烟台', '潍坊', '济宁', '泰安', '威海', '日照', '莱芜', '临沂', '德州', '聊城', '滨州', '菏泽'],
    '河南': ['郑州', '开封', '洛阳', '平顶山', '安阳', '鹤壁', '新乡', '焦作', '濮阳', '许昌', '漯河', '三门峡', '南阳', '商丘', '信阳', '周口', '驻马店', '济源'],
    '湖北': ['武汉', '黄石', '十堰', '宜昌', '襄阳', '鄂州', '荆门', '孝感', '荆州', '黄冈', '咸宁', '随州', '恩施', '仙桃', '潜江', '天门', '神农架'],
    '湖南': ['长沙', '株洲', '湘潭', '衡阳', '邵阳', '岳阳', '常德', '张家界', '益阳', '郴州', '永州', '怀化', '娄底', '湘西'],
    '广东': ['广州', '深圳', '珠海', '汕头', '韶关', '佛山', '江门', '湛江', '茂名', '肇庆', '惠州', '梅州', '汕尾', '河源', '阳江', '清远', '东莞', '中山', '潮州', '揭阳', '云浮'],
    '广西': ['南宁', '柳州', '桂林', '梧州', '北海', '防城港', '钦州', '贵港', '玉林', '百色', '贺州', '河池', '来宾', '崇左'],
    '海南': ['海口', '三亚', '三沙', '儋州', '五指山', '琼海', '文昌', '万宁', '东方', '定安', '屯昌', '澄迈', '临高', '白沙', '昌江', '乐东', '陵水', '保亭', '琼中'],
    '四川': ['成都', '自贡', '攀枝花', '泸州', '德阳', '绵阳', '广元', '遂宁', '内江', '乐山', '南充', '眉山', '宜宾', '广安', '达州', '雅安', '巴中', '资阳', '阿坝', '甘孜', '凉山'],
    '贵州': ['贵阳', '六盘水', '遵义', '安顺', '毕节', '铜仁', '黔西南', '黔东南', '黔南'],
    '云南': ['昆明', '曲靖', '玉溪', '保山', '昭通', '丽江', '普洱', '临沧', '楚雄', '红河', '文山', '西双版纳', '大理', '德宏', '怒江', '迪庆'],
    '西藏': ['拉萨', '日喀则', '昌都', '林芝', '山南', '那曲', '阿里'],
    '陕西': ['西安', '铜川', '宝鸡', '咸阳', '渭南', '延安', '汉中', '榆林', '安康', '商洛'],
    '甘肃': ['兰州', '嘉峪关', '金昌', '白银', '天水', '武威', '张掖', '平凉', '酒泉', '庆阳', '定西', '陇南', '临夏', '甘南'],
    '青海': ['西宁', '海东', '海北', '黄南', '海南州', '果洛', '玉树', '海西'],
    '宁夏': ['银川', '石嘴山', '吴忠', '固原', '中卫'],
    '新疆': ['乌鲁木齐', '克拉玛依', '吐鲁番', '哈密', '昌吉', '博尔塔拉', '巴音郭楞', '阿克苏', '克孜勒苏', '喀什', '和田', '伊犁', '塔城', '阿勒泰', '石河子', '阿拉尔', '图木舒克', '五家渠'],
    '香港': ['香港特别行政区'], '澳门': ['澳门特别行政区'],
    '台湾': ['台北', '高雄', '台中', '台南', '基隆', '新竹', '嘉义'],
}

# 仅缓存非空有效数据
_cache = {}


def _build_fallback_cities():
    items = []
    for short, pcode in _PROVINCE_SHORT_TO_CODE.items():
        for idx, name in enumerate(_FALLBACK_CITIES_BY_SHORT.get(short, []), start=1):
            items.append({
                'code': f'{pcode}{idx:02d}',
                'name': name,
                'provinceCode': pcode,
            })
    return items


def _load_json(filename: str):
    """只读本地文件，不依赖外网下载。"""
    path = DATA_DIR / filename
    if not path.exists():
        logger.warning('区划数据文件不存在: %s', path)
        return None
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        if not data:
            logger.warning('区划数据文件为空: %s', path)
            return None
        return data
    except Exception:
        logger.exception('读取区划数据失败: %s', path)
        return None


def get_provinces():
    if 'provinces' in _cache:
        return _cache['provinces']
    data = _load_json('provinces.json')
    if not data:
        logger.warning('使用内置省级兜底列表')
        data = list(FALLBACK_PROVINCES)
    _cache['provinces'] = data
    return data


def get_cities():
    if 'cities' in _cache:
        return _cache['cities']
    data = _load_json('cities.json')
    if not data:
        logger.warning('使用内置城市兜底列表')
        data = _build_fallback_cities()
    _cache['cities'] = data
    return data


def get_areas():
    if 'areas' in _cache:
        return _cache['areas']
    data = _load_json('areas.json')
    if not data:
        # 区县无内置全量数据；返回空列表并缓存，前端可选手动填写
        logger.warning('areas.json 不可用，区县需手动填写')
        data = []
        _cache['areas'] = data
        return data
    _cache['areas'] = data
    return data


def get_streets():
    if 'streets' in _cache:
        return _cache['streets']
    data = _load_json('streets.json')
    if not data:
        data = []
        _cache['streets'] = data
        return data
    _cache['streets'] = data
    return data


def clear_region_cache():
    """测试或热更新时可清空缓存。"""
    _cache.clear()


def _with_other(items):
    result = [{'code': i.get('code', ''), 'name': i.get('name', '')} for i in items]
    # 避免重复追加
    if not any(r.get('code') == OTHER_CODE for r in result):
        result.append({'code': OTHER_CODE, 'name': OTHER_NAME})
    return result


def list_provinces():
    return _with_other(get_provinces())


def list_cities(province_code: str):
    items = [c for c in get_cities() if c.get('provinceCode') == province_code]
    if not items and province_code:
        # JSON 有但过滤为空时，再试兜底
        for c in _build_fallback_cities():
            if c.get('provinceCode') == province_code:
                items.append(c)
    return _with_other(items)


def list_areas(city_code: str):
    items = [a for a in get_areas() if a.get('cityCode') == city_code]
    return _with_other(items)


def list_streets(area_code: str):
    items = [s.get('name', '') for s in get_streets() if s.get('areaCode') == area_code]
    items = [{'code': name, 'name': name} for name in items if name]
    return _with_other(items)
