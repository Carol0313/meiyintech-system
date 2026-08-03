PRODUCT_HELP_TEXT = {
    'etching_convex': {
        'title': '凸版（烫金版）',
        'usage': '用于烫金工艺，按凸版要求制作。',
        'points': [],
    },
    'etching_concave': {
        'title': '凹版（压纹板）',
        'usage': '用于压纹工艺，按凹版要求制作。',
        'points': [],
    },
    'etching_double_sided_magnesium_bump': {
        'title': '凹凸版（双面镁击凸）',
        'usage': '用于双面镁击凸工艺；如需击凹，请备注在特殊要求里。',
        'points': [],
    },
    'etching_magnesium_concave_resin_convex': {
        'title': '凹凸版（镁配树脂-击凸）',
        'usage': '用于镁版配树脂版击凸工艺；如需击凹，请备注在特殊要求里。',
        'points': [],
    },
    'carving_flat_convex': {
        'title': '凸版（烫金）',
        'usage': '平雕凸版，用于烫金；版面图案凸起。',
        'points': [
            '雕刻内容粗细 >0.12mm，间隙 >0.10mm。',
            '标准留边 1cm；文件按阴片要求。',
        ],
    },
    'carving_flat_concave': {
        'title': '凹版（压纹）',
        'usage': '平雕凹版，用于压纹/击凸；版面图案凹陷。',
        'points': [
            '同平雕版文件要求；刀路为凹面加工。',
            '文件按阳片要求。',
        ],
    },
    'carving_relief_bump_gold': {
        'title': '凹凸版（烫金击凸一体）',
        'usage': '浮雕类，请上传文件后联系客服确认报价（暂不自动报价）。',
        'points': [
            '雕刻粗细 >0.3mm；边界角度约 20°～30°。',
            '需曲面建模。',
        ],
    },
    'carving_relief_multi_bump_gold': {
        'title': '凹凸版（浮雕击凸）',
        'usage': '浮雕类，请上传文件后联系客服确认报价（暂不自动报价）。',
        'points': [
            '各层次须用不同颜色区分、独立等距排布。',
            '粗细 >0.3mm。',
        ],
    },
    'carving_relief_complex': {
        'title': '凹凸版（浮雕击凹）',
        'usage': '浮雕类，请上传文件后联系客服确认报价（暂不自动报价）。',
        'points': [
            '同浮雕文件规范；边界角度 >35°。',
        ],
    },
    'resin_mold': {
        'title': '树脂版-倒模树脂版',
        'usage': '配合镁凹版使用的倒模树脂凸版。',
        'points': [
            '出阳片；只拼凹版、不反相、不扩缩。',
            '按黑色图案净尺寸统计。',
        ],
    },
    'resin_water': {
        'title': '树脂版-水洗树脂版',
        'usage': '水洗树脂工艺用凸版，与镁凹版配套。',
        'points': [
            '出阴片；曲面深度可与镁版等同或略加深 0.01～0.03mm。',
        ],
    },
    'film_alignment': {
        'title': '菲林-对位菲林',
        'usage': '用于印刷对位的菲林片。',
        'points': [
            '出阳片；须加日式裁切角线。',
            '刀版线与主要内容须 100% K。',
        ],
    },
    'film_uv': {
        'title': '菲林-UV菲林',
        'usage': '用于 UV 印刷工艺的菲林。',
        'points': [
            '出阳片；不需要刀版线（须全部删除）。',
            '按图案范围加角线。',
        ],
    },
}


def get_product_help_text_json():
    import json
    return json.dumps(PRODUCT_HELP_TEXT, ensure_ascii=False)
