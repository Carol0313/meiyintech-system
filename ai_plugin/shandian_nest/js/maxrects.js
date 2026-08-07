/**
 * MaxRects BSSF 矩形装箱（纯 JS，可单测）
 * 坐标系：bin 左上原点，X 右，Y 下（与 layout_data 一致）
 */
(function (global) {
  'use strict';

  function FreeRect(x, y, w, h) {
    this.x = x;
    this.y = y;
    this.w = w;
    this.h = h;
  }

  function MaxRectsPacker(binW, binH) {
    this.binW = binW;
    this.binH = binH;
    this.free = [new FreeRect(0, 0, binW, binH)];
    this.placed = [];
  }

  MaxRectsPacker.prototype._score = function (free, w, h) {
    // Best Short Side Fit
    var leftoverH = Math.abs(free.h - h);
    var leftoverW = Math.abs(free.w - w);
    var shortSide = Math.min(leftoverH, leftoverW);
    var longSide = Math.max(leftoverH, leftoverW);
    return { shortSide: shortSide, longSide: longSide };
  };

  MaxRectsPacker.prototype._findPosition = function (w, h, allowRotate) {
    var best = null;
    for (var i = 0; i < this.free.length; i++) {
      var fr = this.free[i];
      var candidates = [{ w: w, h: h, rot: 0 }];
      if (allowRotate && w !== h) {
        candidates.push({ w: h, h: w, rot: 90 });
      }
      for (var c = 0; c < candidates.length; c++) {
        var cand = candidates[c];
        if (cand.w <= fr.w + 1e-9 && cand.h <= fr.h + 1e-9) {
          var sc = this._score(fr, cand.w, cand.h);
          if (
            !best ||
            sc.shortSide < best.shortSide - 1e-9 ||
            (Math.abs(sc.shortSide - best.shortSide) < 1e-9 && sc.longSide < best.longSide)
          ) {
            best = {
              x: fr.x,
              y: fr.y,
              w: cand.w,
              h: cand.h,
              rot: cand.rot,
              shortSide: sc.shortSide,
              longSide: sc.longSide
            };
          }
        }
      }
    }
    return best;
  };

  MaxRectsPacker.prototype._splitFree = function (used) {
    var next = [];
    for (var i = 0; i < this.free.length; i++) {
      var fr = this.free[i];
      if (
        used.x >= fr.x + fr.w ||
        used.x + used.w <= fr.x ||
        used.y >= fr.y + fr.h ||
        used.y + used.h <= fr.y
      ) {
        next.push(fr);
        continue;
      }
      // 左侧
      if (used.x > fr.x + 1e-9) {
        next.push(new FreeRect(fr.x, fr.y, used.x - fr.x, fr.h));
      }
      // 右侧
      if (used.x + used.w < fr.x + fr.w - 1e-9) {
        next.push(
          new FreeRect(used.x + used.w, fr.y, fr.x + fr.w - (used.x + used.w), fr.h)
        );
      }
      // 上侧
      if (used.y > fr.y + 1e-9) {
        next.push(new FreeRect(fr.x, fr.y, fr.w, used.y - fr.y));
      }
      // 下侧
      if (used.y + used.h < fr.y + fr.h - 1e-9) {
        next.push(
          new FreeRect(fr.x, used.y + used.h, fr.w, fr.y + fr.h - (used.y + used.h))
        );
      }
    }
    this.free = this._prune(next);
  };

  MaxRectsPacker.prototype._prune = function (rects) {
    var out = [];
    for (var i = 0; i < rects.length; i++) {
      var a = rects[i];
      if (a.w <= 1e-9 || a.h <= 1e-9) continue;
      var contained = false;
      for (var j = 0; j < rects.length; j++) {
        if (i === j) continue;
        var b = rects[j];
        if (
          a.x >= b.x - 1e-9 &&
          a.y >= b.y - 1e-9 &&
          a.x + a.w <= b.x + b.w + 1e-9 &&
          a.y + a.h <= b.y + b.h + 1e-9
        ) {
          contained = true;
          break;
        }
      }
      if (!contained) out.push(a);
    }
    return out;
  };

  /**
   * @param {{id,width,height,allowRotate}} item  — width/height 已含间距膨胀
   * @returns placed rect or null
   */
  MaxRectsPacker.prototype.insert = function (item) {
    var allow = !!item.allowRotate;
    var pos = this._findPosition(item.width, item.height, allow);
    if (!pos) return null;
    var placed = {
      id: item.id,
      x: pos.x,
      y: pos.y,
      width: pos.w,
      height: pos.h,
      rotation: pos.rot
    };
    this.placed.push(placed);
    this._splitFree({ x: pos.x, y: pos.y, w: pos.w, h: pos.h });
    return placed;
  };

  global.MaxRectsPacker = MaxRectsPacker;
})(typeof window !== 'undefined' ? window : this);
