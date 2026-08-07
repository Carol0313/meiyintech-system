/**
 * 闪电拼版面板逻辑
 */
(function () {
  'use strict';

  var cs = new CSInterface();
  var state = {
    plateSpec: ShandianRules.PLATE_SPECS[0],
    batchPrefix: '',
    yinYang: '阳片',
    spacingMm: 15,
    allowRotate: true,
    lastPack: null,
    items: []
  };

  function $(id) {
    return document.getElementById(id);
  }

  function setStatus(msg, isErr) {
    var el = $('status');
    el.textContent = msg || '';
    el.className = 'status' + (isErr ? ' err' : '');
  }

  function setStats(html) {
    $('stats').innerHTML = html || '';
  }

  function escapeJsString(s) {
    return String(s)
      .replace(/\\/g, '\\\\')
      .replace(/"/g, '\\"')
      .replace(/\r/g, '\\r')
      .replace(/\n/g, '\\n');
  }

  function evalHost(fnName, argObj) {
    return new Promise(function (resolve, reject) {
      var arg = argObj === undefined ? '' : '"' + escapeJsString(JSON.stringify(argObj)) + '"';
      var script = fnName + '(' + arg + ')';
      cs.evalScript(script, function (result) {
        if (!result || result === 'EvalScript error.') {
          reject(new Error(result || 'EvalScript error'));
          return;
        }
        try {
          resolve(JSON.parse(result));
        } catch (e) {
          // 可能已是对象字符串以外的纯文本
          try {
            resolve(JSON.parse(result.replace(/^\uFEFF/, '')));
          } catch (e2) {
            reject(new Error('解析宿主返回失败: ' + result));
          }
        }
      });
    });
  }

  function evalHostRaw(script) {
    return new Promise(function (resolve, reject) {
      cs.evalScript(script, function (result) {
        if (!result || result === 'EvalScript error.') {
          reject(new Error(result || 'EvalScript error'));
          return;
        }
        try {
          resolve(JSON.parse(result));
        } catch (e) {
          resolve(result);
        }
      });
    });
  }

  function fillPlateSelect() {
    var sel = $('plateSpec');
    sel.innerHTML = '';
    ShandianRules.PLATE_SPECS.forEach(function (sp, idx) {
      var opt = document.createElement('option');
      opt.value = idx;
      opt.textContent = sp.name;
      sel.appendChild(opt);
    });
  }

  function readForm() {
    var idx = parseInt($('plateSpec').value, 10) || 0;
    state.plateSpec = ShandianRules.PLATE_SPECS[idx];
    state.batchPrefix = ($('batchPrefix').value || '').trim();
    state.yinYang = $('yinYang').value || '阳片';
    state.allowRotate = $('allowRotate').checked;
    var th = $('thickness').value;
    state.spacingMm = ShandianRules.SPACING_RULES[th] != null
      ? ShandianRules.SPACING_RULES[th]
      : 15;
  }

  function refreshItemList(items) {
    state.items = items || [];
    var box = $('itemList');
    if (!items.length) {
      box.innerHTML = '<div class="muted">尚未导入件</div>';
      return;
    }
    box.innerHTML = items
      .map(function (it) {
        return (
          '<div class="item-row" data-id="' +
          it.id +
          '">' +
          '<label><input type="checkbox" class="lock-cb"' +
          (it.locked ? ' checked' : '') +
          '/>锁</label> ' +
          '<span class="mono">' +
          it.id +
          '</span> ' +
          ShandianRules.round1(it.width) +
          '×' +
          ShandianRules.round1(it.height) +
          'mm' +
          (it.locked ? ' <em>已锁</em>' : '') +
          '</div>'
        );
      })
      .join('');
  }

  async function onNewDoc() {
    try {
      readForm();
      if (!state.batchPrefix) {
        state.batchPrefix = '批次';
        $('batchPrefix').value = state.batchPrefix;
      }
      setStatus('正在新建拼版文档…');
      await evalHost('sdnNewDocument', {
        widthMm: state.plateSpec.width,
        heightMm: state.plateSpec.height,
        plateName: state.plateSpec.name,
        batchPrefix: state.batchPrefix,
        yinYang: state.yinYang,
        spacingMm: state.spacingMm
      });
      setStatus('已新建画板 ' + state.plateSpec.name);
      setStats('');
      refreshItemList([]);
    } catch (e) {
      setStatus(e.message, true);
    }
  }

  async function onImportFolder() {
    try {
      readForm();
      setStatus('选择文件夹…');
      var picked = await evalHostRaw('sdnPickFolderFiles()');
      if (!picked || !picked.files || !picked.files.length) {
        setStatus('未选择文件');
        return;
      }
      if (picked.folder && !state.batchPrefix) {
        var prefix = ShandianRules.parseBatchPrefix(picked.folder);
        var yy = ShandianRules.detectYinYang(picked.folder);
        $('batchPrefix').value = prefix;
        $('yinYang').value = yy;
        state.batchPrefix = prefix;
        state.yinYang = yy;
        await evalHost('sdnUpdateDocMeta', {
          batchPrefix: prefix,
          yinYang: yy
        });
      }
      setStatus('导入 ' + picked.files.length + ' 个文件…');
      var result = await evalHost('sdnImportFiles', picked.files);
      var items = await evalHostRaw('sdnCollectItems()');
      // 统一厚度到表单值
      var th = $('thickness').value;
      items.forEach(function (it) {
        it.thickness = th;
        it.allowRotate = state.allowRotate;
      });
      refreshItemList(items);
      var warns = ShandianRules.checkMixable(items);
      setStatus(
        '已导入 ' + (result.items ? result.items.length : items.length) + ' 件' +
          (warns.length ? '；注意：' + warns.join('；') : '')
      );
    } catch (e) {
      setStatus(e.message, true);
    }
  }

  async function onImportFiles() {
    try {
      readForm();
      var paths = await evalHostRaw('sdnPickFiles()');
      if (!paths || !paths.length) {
        setStatus('未选择文件');
        return;
      }
      setStatus('导入 ' + paths.length + ' 个文件…');
      await evalHost('sdnImportFiles', paths);
      var items = await evalHostRaw('sdnCollectItems()');
      refreshItemList(items);
      setStatus('已导入 ' + items.length + ' 件');
    } catch (e) {
      setStatus(e.message, true);
    }
  }

  /** ExtendScript 第二参数（布尔） */
  function evalHost2(fnName, argObj, second) {
    return new Promise(function (resolve, reject) {
      var a1 = '"' + escapeJsString(JSON.stringify(argObj)) + '"';
      var script = fnName + '(' + a1 + ', ' + (second ? 'true' : 'false') + ')';
      cs.evalScript(script, function (result) {
        if (!result || result === 'EvalScript error.') {
          reject(new Error(result || 'EvalScript error'));
          return;
        }
        try {
          resolve(JSON.parse(result));
        } catch (e) {
          reject(e);
        }
      });
    });
  }

  async function applyUiLocks() {
    var lockedIds = [];
    var unlockedIds = [];
    document.querySelectorAll('.item-row').forEach(function (row) {
      var id = row.getAttribute('data-id');
      var cb = row.querySelector('.lock-cb');
      if (cb && cb.checked) lockedIds.push(id);
      else unlockedIds.push(id);
    });
    if (lockedIds.length) await evalHost2('sdnSetLocked', lockedIds, true);
    if (unlockedIds.length) await evalHost2('sdnSetLocked', unlockedIds, false);
  }

  async function onPack() {
    try {
      readForm();
      await applyUiLocks();
      setStatus('采集件信息并排料…');
      var items = await evalHostRaw('sdnCollectItems()');
      var th = $('thickness').value;
      items.forEach(function (it) {
        it.thickness = it.thickness || th;
        it.allowRotate = state.allowRotate && it.allowRotate !== false;
      });
      refreshItemList(items);

      var warns = ShandianRules.checkMixable(items);
      if (warns.length && !confirm(warns.join('\n') + '\n\n仍要继续排料？')) {
        setStatus('已取消排料');
        return;
      }

      var t0 = Date.now();
      var pack = ShandianPacker.packItems(items, state.plateSpec, state.spacingMm);
      var ms = Date.now() - t0;
      state.lastPack = pack;

      await evalHost('sdnApplyLayout', {
        widthMm: state.plateSpec.width,
        heightMm: state.plateSpec.height,
        plateName: state.plateSpec.name,
        plates: pack.plates
      });

      var usageText = pack.plates
        .map(function (p, i) {
          return '板' + (i + 1) + '：' + p.placed_count + '件，利用率 ' + p.usage_rate + '%';
        })
        .join('<br/>');
      setStats(usageText + '<br/><span class="muted">耗时 ' + ms + ' ms</span>');
      var msg =
        '排料完成：' +
        pack.plate_count +
        ' 张板，放置 ' +
        pack.plates.reduce(function (s, p) {
          return s + p.placed_count;
        }, 0) +
        ' 件';
      if (pack.unplaced.length) msg += '；未放置 ' + pack.unplaced.length + ' 件';
      setStatus(msg);
    } catch (e) {
      setStatus(e.message, true);
    }
  }

  async function onLabels() {
    try {
      readForm();
      if (!state.batchPrefix) {
        setStatus('请填写批次前缀', true);
        return;
      }
      var items = await evalHostRaw('sdnCollectItems()');
      // 按画板分组
      var byPlate = {};
      items.forEach(function (it) {
        var pi = it.plateIndex || 0;
        if (!byPlate[pi]) byPlate[pi] = [];
        byPlate[pi].push(it);
      });
      var allLabels = [];
      Object.keys(byPlate).forEach(function (k) {
        var pi = parseInt(k, 10);
        var rects = byPlate[k].map(function (it) {
          return {
            id: it.id,
            x: it.x,
            y: it.y,
            width: it.width,
            height: it.height,
            plateIndex: pi
          };
        });
        var labels = ShandianPacker.buildLabels(
          rects,
          state.plateSpec.width,
          state.plateSpec.height,
          state.batchPrefix
        );
        labels.forEach(function (lb) {
          lb.plateIndex = pi;
        });
        allLabels = allLabels.concat(labels);
      });
      await evalHost('sdnApplyLabels', { labels: allLabels });
      setStatus('已生成标注 ' + allLabels.length + ' 条（可再点一次刷新）');
      state._lastLabels = allLabels;
    } catch (e) {
      setStatus(e.message, true);
    }
  }

  async function onCheck() {
    try {
      readForm();
      var items = await evalHostRaw('sdnCollectItems()');
      var byPlate = {};
      items.forEach(function (it) {
        var pi = it.plateIndex || 0;
        if (!byPlate[pi]) byPlate[pi] = [];
        byPlate[pi].push(it);
      });
      var all = [];
      Object.keys(byPlate).forEach(function (k) {
        var issues = ShandianPacker.detectConflicts(
          byPlate[k],
          state.plateSpec.width,
          state.plateSpec.height,
          state.spacingMm
        );
        all = all.concat(issues);
      });
      if (!all.length) {
        setStatus('冲突检测通过：无重叠/出界/间距不足');
        $('conflicts').innerHTML = '';
      } else {
        setStatus('发现 ' + all.length + ' 个问题', true);
        $('conflicts').innerHTML = all
          .map(function (x) {
            return '<div>• ' + x.message + '</div>';
          })
          .join('');
      }
      return all;
    } catch (e) {
      setStatus(e.message, true);
      return null;
    }
  }

  async function onExport() {
    try {
      readForm();
      var issues = await onCheck();
      if (issues && issues.length) {
        if (!confirm('仍存在 ' + issues.length + ' 个冲突，确定仍要导出？')) {
          return;
        }
      }
      var items = await evalHostRaw('sdnCollectItems()');
      var labels = state._lastLabels || [];
      var labelMap = {};
      labels.forEach(function (lb) {
        labelMap[lb.id] = lb.text;
      });

      // 利用率：按板粗算
      var byPlate = {};
      items.forEach(function (it) {
        var pi = it.plateIndex || 0;
        if (!byPlate[pi]) byPlate[pi] = [];
        byPlate[pi].push(it);
      });
      var usageMap = {};
      Object.keys(byPlate).forEach(function (k) {
        var used = 0;
        byPlate[k].forEach(function (it) {
          used += it.width * it.height;
        });
        var total = state.plateSpec.width * state.plateSpec.height;
        usageMap[k] = total ? ShandianRules.round1((used / total) * 100) : 0;
      });

      var rows = items.map(function (it) {
        return {
          plate_index: (it.plateIndex || 0) + 1,
          label: labelMap[it.id] || '',
          id: it.id,
          x: it.x,
          y: it.y,
          width: it.width,
          height: it.height,
          rotation: it.rotation || 0,
          usage_rate: usageMap[it.plateIndex || 0] || ''
        };
      });

      var baseName = state.batchPrefix + '-' + state.yinYang;
      setStatus('导出中…');
      var result = await evalHost('sdnExportProduction', {
        baseName: baseName,
        saveAi: true,
        rows: rows
      });
      if (result.ok) {
        setStatus('已导出：' + result.pdf);
      } else {
        setStatus(result.error || '导出取消', true);
      }
    } catch (e) {
      setStatus(e.message, true);
    }
  }

  async function onPing() {
    try {
      var r = await evalHostRaw('sdnPing()');
      setStatus('已连接 ' + r.app + ' ' + r.version + '（文档数 ' + r.docs + '）');
    } catch (e) {
      setStatus('未连接到 Illustrator：' + e.message, true);
    }
  }

  function loadHostJsx() {
    return new Promise(function (resolve) {
      var root = cs.getSystemPath(SystemPath.EXTENSION);
      // Windows 路径转 ExtendScript 可用形式
      var jsx = (root + '/jsx/host.jsx').replace(/\\/g, '/');
      cs.evalScript('$.evalFile("' + jsx + '")', function () {
        resolve();
      });
    });
  }

  function bind() {
    fillPlateSelect();
    $('btnNew').addEventListener('click', onNewDoc);
    $('btnImportFolder').addEventListener('click', onImportFolder);
    $('btnImportFiles').addEventListener('click', onImportFiles);
    $('btnPack').addEventListener('click', onPack);
    $('btnLabels').addEventListener('click', onLabels);
    $('btnCheck').addEventListener('click', onCheck);
    $('btnExport').addEventListener('click', onExport);
    $('btnPing').addEventListener('click', onPing);
    loadHostJsx().then(onPing);
  }

  document.addEventListener('DOMContentLoaded', bind);
})();
