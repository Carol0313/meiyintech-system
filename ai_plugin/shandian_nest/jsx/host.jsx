/**
 * 闪电拼版 — Illustrator ExtendScript 宿主
 * 坐标系转换：layout 左上 Y 下(mm) ↔ AI 画板（pt，Y 上）
 */
#target illustrator

var SDN = SDN || {};

SDN.MM_TO_PT = 72 / 25.4;
SDN.PT_TO_MM = 25.4 / 72;
SDN.LAYER_ART = '图案';
SDN.LAYER_LABEL = '标注';
SDN.LAYER_GUIDE = '辅助';
SDN.META_PREFIX = 'SDN|';

function sdnMm(pt) { return pt * SDN.PT_TO_MM; }
function sdnPt(mm) { return mm * SDN.MM_TO_PT; }
function sdnRound1(n) { return Math.round(Number(n) * 10) / 10; }

function sdnEnsureDoc() {
  if (app.documents.length === 0) {
    throw new Error('请先新建或打开文档');
  }
  return app.activeDocument;
}

function sdnFindLayer(doc, name, createIfMissing) {
  try {
    return doc.layers.getByName(name);
  } catch (e) {
    if (createIfMissing) {
      var lyr = doc.layers.add();
      lyr.name = name;
      return lyr;
    }
    return null;
  }
}

function sdnEnsureLayers(doc) {
  var art = sdnFindLayer(doc, SDN.LAYER_ART, true);
  var label = sdnFindLayer(doc, SDN.LAYER_LABEL, true);
  var guide = sdnFindLayer(doc, SDN.LAYER_GUIDE, true);
  // 图案在下
  art.zOrder(ZOrderMethod.SENDTOBACK);
  guide.zOrder(ZOrderMethod.BRINGTOFRONT);
  label.zOrder(ZOrderMethod.BRINGTOFRONT);
  return { art: art, label: label, guide: guide };
}

function sdnArtboardRect(doc, index) {
  var ab = doc.artboards[index >= 0 ? index : doc.artboards.getActiveArtboardIndex()];
  return ab.artboardRect; // [L, T, R, B] T > B
}

/** layout(mm 左上Y下) → 文档坐标(pt) 件左上角 */
function sdnLayoutToDoc(abRect, xMm, yMm) {
  var L = abRect[0];
  var T = abRect[1];
  return {
    x: L + sdnPt(xMm),
    y: T - sdnPt(yMm)
  };
}

/** 文档几何边界 → layout mm */
function sdnBoundsToLayout(abRect, bounds) {
  // bounds: [L, T, R, B]
  var x = sdnMm(bounds[0] - abRect[0]);
  var y = sdnMm(abRect[1] - bounds[1]);
  var w = sdnMm(bounds[2] - bounds[0]);
  var h = sdnMm(bounds[1] - bounds[3]);
  return {
    x: sdnRound1(x),
    y: sdnRound1(y),
    width: sdnRound1(Math.abs(w)),
    height: sdnRound1(Math.abs(h))
  };
}

function sdnParseNote(item) {
  try {
    if (!item.note) return null;
    return eval('(' + item.note + ')'); // ExtendScript 无 JSON.parse 早期版本；用安全子集
  } catch (e) {
    try {
      return JSON.parse(item.note);
    } catch (e2) {
      return null;
    }
  }
}

function sdnSetNote(item, obj) {
  item.note = SDN.stringify(obj);
}

SDN.stringify = function (obj) {
  // 简易 JSON stringify（ExtendScript 兼容）
  if (obj === null) return 'null';
  var t = typeof obj;
  if (t === 'number' || t === 'boolean') return String(obj);
  if (t === 'string') return '"' + obj.replace(/\\/g, '\\\\').replace(/"/g, '\\"') + '"';
  if (obj instanceof Array) {
    var arr = [];
    for (var i = 0; i < obj.length; i++) arr.push(SDN.stringify(obj[i]));
    return '[' + arr.join(',') + ']';
  }
  var keys = [];
  for (var k in obj) {
    if (obj.hasOwnProperty(k)) {
      keys.push('"' + k + '":' + SDN.stringify(obj[k]));
    }
  }
  return '{' + keys.join(',') + '}';
};

// —— 对外 API：返回 JSON 字符串 ——

function sdnNewDocument(payloadJson) {
  var p = eval('(' + payloadJson + ')');
  var wPt = sdnPt(p.widthMm);
  var hPt = sdnPt(p.heightMm);
  var doc;
  try {
    var preset = new DocumentPreset();
    preset.title = p.batchPrefix || '闪电拼版';
    preset.width = wPt;
    preset.height = hPt;
    preset.units = RulerUnits.Millimeters;
    preset.colorMode = DocumentColorSpace.CMYK;
    doc = app.documents.addDocument('', preset);
  } catch (ePreset) {
    doc = app.documents.add(DocumentColorSpace.CMYK, wPt, hPt);
  }
  doc.artboards[0].name = '板1-' + (p.plateName || (p.widthMm + 'x' + p.heightMm));
  try { doc.rulerUnits = RulerUnits.Millimeters; } catch (eU) {}
  sdnEnsureLayers(doc);
  // 文档级元数据放在辅助层隐藏文本
  var metaLayer = sdnFindLayer(doc, SDN.LAYER_GUIDE, true);
  var tf = metaLayer.textFrames.add();
  tf.contents = 'SDN_DOC|' + SDN.stringify({
    batchPrefix: p.batchPrefix || '',
    yinYang: p.yinYang || '阳片',
    plateWidth: p.widthMm,
    plateHeight: p.heightMm,
    plateName: p.plateName || '',
    spacingMm: p.spacingMm || 15
  });
  tf.name = 'SDN_DOC_META';
  tf.hidden = true;
  tf.left = -10000;
  return SDN.stringify({ ok: true, artboards: 1 });
}

function sdnReadDocMeta() {
  var doc = sdnEnsureDoc();
  try {
    var tf = doc.textFrames.getByName('SDN_DOC_META');
    var c = tf.contents.replace(/^SDN_DOC\|/, '');
    return c;
  } catch (e) {
    return '{}';
  }
}

function sdnUpdateDocMeta(payloadJson) {
  var doc = sdnEnsureDoc();
  var p = eval('(' + payloadJson + ')');
  var layers = sdnEnsureLayers(doc);
  var tf;
  try {
    tf = doc.textFrames.getByName('SDN_DOC_META');
  } catch (e) {
    tf = layers.guide.textFrames.add();
    tf.name = 'SDN_DOC_META';
    tf.hidden = true;
    tf.left = -10000;
  }
  var cur = {};
  try {
    cur = eval('(' + tf.contents.replace(/^SDN_DOC\|/, '') + ')');
  } catch (e2) {}
  for (var k in p) {
    if (p.hasOwnProperty(k)) cur[k] = p[k];
  }
  tf.contents = 'SDN_DOC|' + SDN.stringify(cur);
  return SDN.stringify({ ok: true });
}

function sdnPickFiles() {
  var files = File.openDialog('选择待拼矢量文件（可多选）', '*.pdf;*.ai;*.eps', true);
  if (!files) return '[]';
  if (!(files instanceof Array)) files = [files];
  var out = [];
  for (var i = 0; i < files.length; i++) {
    out.push(files[i].fsName);
  }
  return SDN.stringify(out);
}

function sdnPickFolderFiles() {
  var folder = Folder.selectDialog('选择包含待拼文件的文件夹');
  if (!folder) return SDN.stringify({ folder: '', files: [] });
  var all = folder.getFiles(/\.(pdf|ai|eps)$/i);
  var out = [];
  for (var i = 0; i < all.length; i++) {
    if (all[i] instanceof File) out.push(all[i].fsName);
  }
  out.sort();
  return SDN.stringify({ folder: folder.fsName, files: out });
}

function sdnImportFiles(pathsJson) {
  var doc = sdnEnsureDoc();
  var paths = eval('(' + pathsJson + ')');
  var layers = sdnEnsureLayers(doc);
  var ab = sdnArtboardRect(doc, 0);
  var imported = [];
  var gap = sdnPt(5);
  var cursorX = ab[0] + sdnPt(5);
  var cursorY = ab[1] - sdnPt(5);

  for (var i = 0; i < paths.length; i++) {
    var f = new File(paths[i]);
    if (!f.exists) continue;
    var id = 'p' + new Date().getTime() + '_' + i;
    var placed = layers.art.placedItems.add();
    placed.file = f;
    // 嵌入保持矢量链接（PlacedItem 默认链接）
    var b = placed.geometricBounds; // L T R B
    var w = b[2] - b[0];
    var h = b[1] - b[3];
    placed.left = cursorX;
    placed.top = cursorY;
    // 重新读边界
    b = placed.geometricBounds;
    w = b[2] - b[0];
    h = b[1] - b[3];

    var grp = layers.art.groupItems.add();
    placed.move(grp, ElementPlacement.PLACEATBEGINNING);
    grp.name = SDN.META_PREFIX + id;

    var layout = sdnBoundsToLayout(ab, grp.geometricBounds);
    var meta = {
      id: id,
      sourcePath: paths[i],
      width: layout.width,
      height: layout.height,
      locked: false,
      allowRotate: true,
      material: '',
      thickness: '',
      rotation: 0,
      plateIndex: 0
    };
    sdnSetNote(grp, meta);

    // 辅助红外框
    var rect = layers.guide.pathItems.rectangle(
      grp.geometricBounds[1],
      grp.geometricBounds[0],
      layout.width * SDN.MM_TO_PT,
      layout.height * SDN.MM_TO_PT
    );
    rect.stroked = true;
    rect.filled = false;
    var red = new RGBColor();
    red.red = 255; red.green = 0; red.blue = 0;
    rect.strokeColor = red;
    rect.strokeWidth = 0.5;
    rect.name = SDN.META_PREFIX + 'BOX|' + id;

    imported.push({
      id: id,
      sourcePath: paths[i],
      width: layout.width,
      height: layout.height,
      x: layout.x,
      y: layout.y,
      name: f.name
    });

    cursorX += w + gap;
    if (cursorX + w > ab[2] - sdnPt(10)) {
      cursorX = ab[0] + sdnPt(5);
      cursorY -= h + gap;
    }
  }
  return SDN.stringify({ ok: true, items: imported });
}

function sdnCollectItems() {
  var doc = sdnEnsureDoc();
  var abIndex = doc.artboards.getActiveArtboardIndex();
  var items = [];
  var art = sdnFindLayer(doc, SDN.LAYER_ART, true);
  for (var i = 0; i < art.groupItems.length; i++) {
    var g = art.groupItems[i];
    if (g.name.indexOf(SDN.META_PREFIX) !== 0) continue;
    if (g.name.indexOf(SDN.META_PREFIX + 'BOX|') === 0) continue;
    var meta = sdnParseNote(g) || {};
    var id = meta.id || g.name.replace(SDN.META_PREFIX, '');
    // 找件所在画板
    var pi = meta.plateIndex != null ? meta.plateIndex : 0;
    if (pi >= doc.artboards.length) pi = 0;
    var ab = sdnArtboardRect(doc, pi);
    var layout = sdnBoundsToLayout(ab, g.geometricBounds);
    items.push({
      id: id,
      width: layout.width,
      height: layout.height,
      x: layout.x,
      y: layout.y,
      locked: !!meta.locked || g.locked,
      allowRotate: meta.allowRotate !== false,
      material: meta.material || '',
      thickness: meta.thickness || '',
      rotation: meta.rotation || 0,
      plateIndex: pi,
      sourcePath: meta.sourcePath || ''
    });
  }
  return SDN.stringify(items);
}

function sdnEnsureArtboardCount(count, widthMm, heightMm, plateName) {
  var doc = sdnEnsureDoc();
  var wPt = sdnPt(widthMm);
  var hPt = sdnPt(heightMm);
  while (doc.artboards.length < count) {
    var idx = doc.artboards.length;
    var prev = doc.artboards[idx - 1].artboardRect;
    var gap = sdnPt(20);
    var L = prev[2] + gap;
    var T = prev[1];
    var ab = doc.artboards.add([L, T, L + wPt, T - hPt]);
    ab.name = '板' + (idx + 1) + '-' + (plateName || '');
  }
  // 不删除多余画板（避免误删用户内容）；仅保证数量足够
  return SDN.stringify({ ok: true, count: doc.artboards.length });
}

function sdnApplyLayout(payloadJson) {
  var doc = sdnEnsureDoc();
  var p = eval('(' + payloadJson + ')');
  var plates = p.plates || [];
  var layers = sdnEnsureLayers(doc);
  var widthMm = p.widthMm;
  var heightMm = p.heightMm;

  sdnEnsureArtboardCount(plates.length || 1, widthMm, heightMm, p.plateName);

  // 建立 id → group 映射
  var map = {};
  for (var i = 0; i < layers.art.groupItems.length; i++) {
    var g = layers.art.groupItems[i];
    if (g.name.indexOf(SDN.META_PREFIX) !== 0) continue;
    if (g.name.indexOf('BOX|') >= 0) continue;
    var meta = sdnParseNote(g) || {};
    var id = meta.id || g.name.replace(SDN.META_PREFIX, '');
    map[id] = g;
  }

  // 清除旧辅助框
  for (var gi = layers.guide.pageItems.length - 1; gi >= 0; gi--) {
    var it = layers.guide.pageItems[gi];
    if (it.name && it.name.indexOf(SDN.META_PREFIX + 'BOX|') === 0) {
      it.remove();
    }
  }

  for (var pi = 0; pi < plates.length; pi++) {
    var plate = plates[pi];
    var ab = sdnArtboardRect(doc, pi);
    var rects = plate.rectangles || [];
    for (var ri = 0; ri < rects.length; ri++) {
      var r = rects[ri];
      var grp = map[r.id];
      if (!grp) continue;
      if (r.locked) continue;

      var meta2 = sdnParseNote(grp) || { id: r.id };
      var curRot = meta2.rotation || 0;
      var targetRot = r.rotation || 0;
      if (targetRot !== curRot) {
        var delta = targetRot - curRot;
        grp.rotate(delta); // AI: 正值为逆时针
        meta2.rotation = targetRot;
      }

      var pos = sdnLayoutToDoc(ab, r.x, r.y);
      var b = grp.geometricBounds;
      var dx = pos.x - b[0];
      var dy = pos.y - b[1];
      grp.translate(dx, dy);

      meta2.width = r.width;
      meta2.height = r.height;
      meta2.plateIndex = pi;
      meta2.locked = !!r.locked;
      sdnSetNote(grp, meta2);

      // 新辅助框
      b = grp.geometricBounds;
      var box = layers.guide.pathItems.rectangle(b[1], b[0], b[2] - b[0], b[1] - b[3]);
      box.stroked = true;
      box.filled = false;
      var red = new RGBColor();
      red.red = 255; red.green = 0; red.blue = 0;
      box.strokeColor = red;
      box.strokeWidth = 0.5;
      box.name = SDN.META_PREFIX + 'BOX|' + r.id;
    }
  }
  return SDN.stringify({ ok: true });
}

function sdnClearLabels() {
  var doc = sdnEnsureDoc();
  var label = sdnFindLayer(doc, SDN.LAYER_LABEL, true);
  for (var i = label.pageItems.length - 1; i >= 0; i--) {
    label.pageItems[i].remove();
  }
  return SDN.stringify({ ok: true });
}

function sdnApplyLabels(payloadJson) {
  var doc = sdnEnsureDoc();
  var p = eval('(' + payloadJson + ')');
  var labels = p.labels || [];
  var layers = sdnEnsureLayers(doc);
  sdnClearLabels();

  var red = new RGBColor();
  red.red = 255; red.green = 0; red.blue = 0;

  for (var i = 0; i < labels.length; i++) {
    var lb = labels[i];
    var pi = lb.plateIndex || 0;
    if (pi >= doc.artboards.length) pi = 0;
    var ab = sdnArtboardRect(doc, pi);

    var textPos = sdnLayoutToDoc(ab, lb.labelX, lb.labelY);
    var tf = layers.label.textFrames.add();
    tf.contents = lb.text;
    tf.left = textPos.x;
    tf.top = textPos.y;
    tf.textRange.characterAttributes.size = 8;
    tf.textRange.characterAttributes.fillColor = red;
    tf.name = SDN.META_PREFIX + 'LBL|' + lb.id;

    // 虚线引线
    var p1 = sdnLayoutToDoc(ab, lb.lineX1, lb.lineY1);
    var p2 = sdnLayoutToDoc(ab, lb.lineX2, lb.lineY2);
    var line = layers.label.pathItems.add();
    line.setEntirePath([[p1.x, p1.y], [p2.x, p2.y]]);
    line.stroked = true;
    line.filled = false;
    line.strokeColor = red;
    line.strokeWidth = 0.4;
    try {
      line.strokeDashes = [2, 2];
    } catch (e) {}
    line.name = SDN.META_PREFIX + 'LN|' + lb.id;
  }
  return SDN.stringify({ ok: true, count: labels.length });
}

function sdnSetLocked(idsJson, locked) {
  var doc = sdnEnsureDoc();
  var ids = eval('(' + idsJson + ')');
  var want = {};
  for (var i = 0; i < ids.length; i++) want[ids[i]] = true;
  var art = sdnFindLayer(doc, SDN.LAYER_ART, true);
  for (var j = 0; j < art.groupItems.length; j++) {
    var g = art.groupItems[j];
    var meta = sdnParseNote(g);
    if (!meta) continue;
    if (want[meta.id]) {
      meta.locked = !!locked;
      sdnSetNote(g, meta);
      // 不强制 g.locked，以便仍可微调；语义锁定仅影响重排
    }
  }
  return SDN.stringify({ ok: true });
}

function sdnExportProduction(payloadJson) {
  var doc = sdnEnsureDoc();
  var p = eval('(' + payloadJson + ')');
  var outDir = p.outDir;
  var baseName = p.baseName || '拼版';
  if (!outDir) {
    var folder = Folder.selectDialog('选择导出目录');
    if (!folder) return SDN.stringify({ ok: false, error: 'cancelled' });
    outDir = folder.fsName;
  }
  var dir = new Folder(outDir);
  if (!dir.exists) dir.create();

  var layers = sdnEnsureLayers(doc);
  var guideWas = layers.guide.visible;
  layers.guide.visible = false; // 导出不含红外框

  var pdfFile = new File(dir.fsName + '/' + baseName + '.pdf');
  var pdfOpts = new PDFSaveOptions();
  pdfOpts.compatibility = PDFCompatibility.ACROBAT5;
  pdfOpts.preserveEditability = false;
  doc.saveAs(pdfFile, pdfOpts);

  var aiFile = null;
  if (p.saveAi !== false) {
    aiFile = new File(dir.fsName + '/' + baseName + '.ai');
    var aiOpts = new IllustratorSaveOptions();
    doc.saveAs(aiFile, aiOpts);
  }

  layers.guide.visible = guideWas;

  // 清单 CSV
  var csvPath = dir.fsName + '/' + baseName + '-清单.csv';
  var csv = new File(csvPath);
  csv.encoding = 'UTF-8';
  csv.open('w');
  csv.write('\uFEFF'); // BOM
  csv.writeln('plate_index,label,id,x_mm,y_mm,width_mm,height_mm,rotation,usage_rate');
  var rows = p.rows || [];
  for (var i = 0; i < rows.length; i++) {
    var r = rows[i];
    csv.writeln(
      [r.plate_index, r.label, r.id, r.x, r.y, r.width, r.height, r.rotation, r.usage_rate].join(',')
    );
  }
  csv.close();

  return SDN.stringify({
    ok: true,
    pdf: pdfFile.fsName,
    ai: aiFile ? aiFile.fsName : '',
    csv: csvPath
  });
}

function sdnPing() {
  return SDN.stringify({
    ok: true,
    app: app.name,
    version: app.version,
    docs: app.documents.length
  });
}
