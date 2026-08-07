/**
 * 多板排料编排：间距膨胀 → MaxRects → 最少张数
 */
(function (global) {
  'use strict';

  function round1(n) {
    return Math.round(Number(n) * 10) / 10;
  }

  /**
   * @param {Array} items [{id,width,height,allowRotate,locked,x,y,rotation,thickness,material}]
   *        width/height 为净尺寸 mm；locked 件保留 x,y,rotation,plateIndex
   * @param {{width,height,name}} plateSpec
   * @param {number} spacingMm
   */
  function packItems(items, plateSpec, spacingMm) {
    var spacing = Number(spacingMm) || 15;
    var plateW = plateSpec.width;
    var plateH = plateSpec.height;

    var locked = [];
    var free = [];
    (items || []).forEach(function (it) {
      if (it.locked) locked.push(it);
      else free.push(it);
    });

    // 按面积从大到小
    free.sort(function (a, b) {
      return b.width * b.height - a.width * a.height;
    });

    var plates = [];
    var unplaced = [];

    function ensurePlate(idx) {
      while (plates.length <= idx) {
        plates.push({
          plateIndex: plates.length,
          packer: new global.MaxRectsPacker(plateW, plateH),
          items: []
        });
      }
      return plates[idx];
    }

    // 先占住锁定件所在板的空间（用膨胀尺寸）
    locked.forEach(function (it) {
      var pi = it.plateIndex != null ? it.plateIndex : 0;
      var plate = ensurePlate(pi);
      var rot = Number(it.rotation) || 0;
      var pw = rot === 90 ? it.height : it.width;
      var ph = rot === 90 ? it.width : it.height;
      var expW = pw + spacing;
      var expH = ph + spacing;
      var x = Number(it.x) || 0;
      var y = Number(it.y) || 0;
      // 从 free 列表中切掉该矩形区域
      plate.packer._splitFree({ x: x, y: y, w: expW, h: expH });
      plate.packer.placed.push({
        id: it.id,
        x: x,
        y: y,
        width: expW,
        height: expH,
        rotation: rot,
        locked: true
      });
      plate.items.push({
        id: it.id,
        x: round1(x),
        y: round1(y),
        width: round1(pw),
        height: round1(ph),
        rotation: rot,
        locked: true,
        plateIndex: pi
      });
    });

    free.forEach(function (it) {
      var exp = {
        id: it.id,
        width: it.width + spacing,
        height: it.height + spacing,
        allowRotate: !!it.allowRotate
      };
      var placed = null;
      var plateIndex = -1;

      for (var i = 0; i < plates.length; i++) {
        placed = plates[i].packer.insert(exp);
        if (placed) {
          plateIndex = i;
          break;
        }
      }
      if (!placed) {
        var neu = ensurePlate(plates.length);
        // 新板是空的，重新 insert
        placed = neu.packer.insert(exp);
        plateIndex = neu.plateIndex;
      }
      if (!placed) {
        unplaced.push(it.id);
        return;
      }

      var netW = placed.rotation === 90 ? it.height : it.width;
      var netH = placed.rotation === 90 ? it.width : it.height;
      // placed 坐标是膨胀矩形左上；净矩形与膨胀同起点（间距在右/下）
      var record = {
        id: it.id,
        x: round1(placed.x),
        y: round1(placed.y),
        width: round1(netW),
        height: round1(netH),
        rotation: placed.rotation,
        locked: false,
        plateIndex: plateIndex
      };
      plates[plateIndex].items.push(record);
    });

    // 去掉空板
    plates = plates.filter(function (p) {
      return p.items.length > 0;
    });

    var results = plates.map(function (p) {
      var used = 0;
      p.items.forEach(function (r) {
        used += r.width * r.height;
      });
      var total = plateW * plateH;
      return {
        plateIndex: p.plateIndex,
        plate_width: plateW,
        plate_height: plateH,
        plate_spec_name: plateSpec.name || plateW + '×' + plateH + 'mm',
        placed_count: p.items.length,
        usage_rate: total > 0 ? round1((used / total) * 100) : 0,
        algorithm: 'maxrects',
        spacing_mm: spacing,
        rectangles: p.items
      };
    });

    return {
      plates: results,
      unplaced: unplaced,
      plate_count: results.length
    };
  }

  /**
   * 冲突检测（坐标：左上原点 Y 下；尺寸为净尺寸）
   */
  function detectConflicts(rectangles, plateW, plateH, spacingMm) {
    var issues = [];
    var spacing = Number(spacingMm) || 0;
    var rects = rectangles || [];

    rects.forEach(function (r, i) {
      if (r.x < -0.05 || r.y < -0.05 || r.x + r.width > plateW + 0.05 || r.y + r.height > plateH + 0.05) {
        issues.push({ type: 'out_of_bounds', id: r.id, message: '件越界: ' + r.id });
      }
      for (var j = i + 1; j < rects.length; j++) {
        var a = r;
        var b = rects[j];
        var gapX = Math.max(a.x, b.x) - Math.min(a.x + a.width, b.x + b.width);
        var gapY = Math.max(a.y, b.y) - Math.min(a.y + a.height, b.y + b.height);
        var overlap = gapX < -0.05 && gapY < -0.05;
        if (overlap) {
          issues.push({
            type: 'overlap',
            id: a.id,
            otherId: b.id,
            message: '重叠: ' + a.id + ' / ' + b.id
          });
        } else if (gapX < 0 && gapY < 0) {
          // 投影重叠方向上的净距
        } else {
          var clear = Math.max(gapX, gapY);
          // 仅当在正交相邻时检查间距：一轴分离、另一轴投影重叠
          var projOverlapX = gapX < 0;
          var projOverlapY = gapY < 0;
          if ((projOverlapX && gapY >= 0 && gapY < spacing - 0.05) ||
              (projOverlapY && gapX >= 0 && gapX < spacing - 0.05)) {
            issues.push({
              type: 'spacing',
              id: a.id,
              otherId: b.id,
              message: '间距不足(' + round1(Math.max(gapX, gapY)) + '<' + spacing + '): ' + a.id
            });
          }
        }
      }
    });
    return issues;
  }

  /** 位置序编号：上→下，左→右 */
  function sortByReadingOrder(rects) {
    return (rects || []).slice().sort(function (a, b) {
      var ay = a.y + a.height / 2;
      var by = b.y + b.height / 2;
      if (Math.abs(ay - by) > 1) return ay - by;
      return a.x + a.width / 2 - (b.x + b.width / 2);
    });
  }

  /**
   * 方案 A：标签放在件右侧空隙，引线指到外框右边缘中点；放不下则试上方
   */
  function buildLabels(rects, plateW, plateH, batchPrefix) {
    var ordered = sortByReadingOrder(rects);
    var labels = [];
    ordered.forEach(function (r, idx) {
      var seq = idx + 1;
      var text = (batchPrefix || 'BATCH') + '-' + seq;
      var labelW = Math.min(80, Math.max(36, text.length * 3.2));
      var labelH = 6;
      var lx = r.x + r.width + 2;
      var ly = r.y + r.height / 2 - labelH / 2;
      // 右侧放不下则放到上方
      if (lx + labelW > plateW - 1) {
        lx = Math.min(r.x, plateW - labelW - 1);
        ly = Math.max(0, r.y - labelH - 2);
      }
      lx = Math.max(0, Math.min(lx, plateW - labelW));
      ly = Math.max(0, Math.min(ly, plateH - labelH));

      // 引线：字框中心 → 件外框最近边
      var labelCx = lx + labelW / 2;
      var labelCy = ly + labelH / 2;
      var edge = nearestEdgePoint(r, labelCx, labelCy);

      labels.push({
        id: r.id,
        seq: seq,
        text: text,
        labelX: round1(lx),
        labelY: round1(ly),
        labelW: round1(labelW),
        labelH: round1(labelH),
        lineX1: round1(labelCx),
        lineY1: round1(labelCy),
        lineX2: round1(edge.x),
        lineY2: round1(edge.y),
        pieceX: r.x,
        pieceY: r.y,
        pieceW: r.width,
        pieceH: r.height,
        plateIndex: r.plateIndex || 0
      });
    });
    return labels;
  }

  function nearestEdgePoint(r, px, py) {
    var left = r.x;
    var right = r.x + r.width;
    var top = r.y;
    var bottom = r.y + r.height;
    var cx = Math.max(left, Math.min(px, right));
    var cy = Math.max(top, Math.min(py, bottom));
    // 若点在矩形外，投影到边；若在内部（不应发生），推到最近边
    if (px >= left && px <= right && py >= top && py <= bottom) {
      var dl = px - left;
      var dr = right - px;
      var dt = py - top;
      var db = bottom - py;
      var m = Math.min(dl, dr, dt, db);
      if (m === dl) return { x: left, y: py };
      if (m === dr) return { x: right, y: py };
      if (m === dt) return { x: px, y: top };
      return { x: px, y: bottom };
    }
    // 在外部：clamp 后若落在角上则用角，否则在边上
    if (cx === left || cx === right || cy === top || cy === bottom) {
      return { x: cx, y: cy };
    }
    return { x: cx, y: cy };
  }

  global.ShandianPacker = {
    packItems: packItems,
    detectConflicts: detectConflicts,
    sortByReadingOrder: sortByReadingOrder,
    buildLabels: buildLabels
  };
})(typeof window !== 'undefined' ? window : this);
