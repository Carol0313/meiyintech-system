/**
 * 板材与间距规则（对齐现网 plate_type_rules）
 */
(function (global) {
  'use strict';

  var PLATE_SPECS = [
    { id: '610x914', name: '610×914mm', width: 610, height: 914 },
    { id: '762x1016', name: '762×1016mm', width: 762, height: 1016 },
    { id: '600x1000', name: '600×1000mm', width: 600, height: 1000 }
  ];

  var SPACING_RULES = {
    '1.5': 10,
    '2.0': 10,
    '3.0': 15,
    '4.0': 15,
    '6.0': 15,
    '6.35': 15,
    different_thickness: 20,
    different_material: 20,
    default: 15
  };

  function round1(n) {
    return Math.round(Number(n) * 10) / 10;
  }

  function getSpacingMm(thicknessA, thicknessB, materialA, materialB) {
    var ma = String(materialA || '');
    var mb = String(materialB || '');
    if (ma && mb && ma !== mb) {
      return SPACING_RULES.different_material;
    }
    var ta = String(thicknessA == null ? '' : thicknessA);
    var tb = String(thicknessB == null ? '' : thicknessB);
    if (ta && tb && ta !== tb) {
      return SPACING_RULES.different_thickness;
    }
    var key = ta || tb;
    if (key && SPACING_RULES[key] != null) {
      return SPACING_RULES[key];
    }
    return SPACING_RULES.default;
  }

  /** 同批默认间距：按件厚度取表，无厚度则 15 */
  function defaultSpacingForItems(items) {
    if (!items || !items.length) return SPACING_RULES.default;
    var t = String(items[0].thickness || '');
    return SPACING_RULES[t] != null ? SPACING_RULES[t] : SPACING_RULES.default;
  }

  function checkMixable(items) {
    var warnings = [];
    if (!items || items.length < 2) return warnings;
    var t0 = String(items[0].thickness || '');
    var m0 = String(items[0].material || '');
    for (var i = 1; i < items.length; i++) {
      var t = String(items[i].thickness || '');
      var m = String(items[i].material || '');
      if (t0 && t && t !== t0) {
        warnings.push('存在不同厚度，默认不宜同板混拼');
        break;
      }
      if (m0 && m && m !== m0) {
        warnings.push('存在不同材质，默认不宜同板混拼');
        break;
      }
    }
    return warnings;
  }

  /** 从文件夹名解析批次前缀，去掉 -阳片/-阴片 等后缀 */
  function parseBatchPrefix(folderOrName) {
    var name = String(folderOrName || '').replace(/\\/g, '/').split('/').pop() || '';
    name = name.replace(/\.(pdf|ai|eps)$/i, '');
    name = name.replace(/-(阳片|阴片)(-挂网\d+)?$/i, '');
    return name.trim();
  }

  function detectYinYang(folderOrName) {
    var s = String(folderOrName || '');
    if (/阴片/.test(s)) return '阴片';
    if (/阳片/.test(s)) return '阳片';
    return '阳片';
  }

  global.ShandianRules = {
    PLATE_SPECS: PLATE_SPECS,
    SPACING_RULES: SPACING_RULES,
    round1: round1,
    getSpacingMm: getSpacingMm,
    defaultSpacingForItems: defaultSpacingForItems,
    checkMixable: checkMixable,
    parseBatchPrefix: parseBatchPrefix,
    detectYinYang: detectYinYang
  };
})(typeof window !== 'undefined' ? window : this);
