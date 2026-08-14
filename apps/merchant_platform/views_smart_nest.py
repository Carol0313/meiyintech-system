# -*- coding: utf-8 -*-
"""
智能拼版在线版 API 视图

接口（均挂在 merchant_platform urls 的 tools/layout/api/ 下）：
  POST upload/    multipart 上传（file 字段，Django 临时文件流式落盘）→ 后台线程识别红框，返回 job_id
  GET  job/<id>/  轮询识别进度（job 状态落盘为 JSON，多进程部署也能读）
  POST nest/      {pieces:[...], settings:{...}}  → 四板对比 + 推荐
  POST export/    {board, options}                → 生产 PDF + 师傅确认图（逐件像素校验）
  GET  download/  ?f=<output 下相对路径>          → 下载导出文件

与本地工具版（智能拼版工具/app.py）的差异：
  - 任务状态与件元数据落盘（media/smart_nest/jobs/），不依赖单进程内存；
  - piece_id 以 job_id 为前缀（<job_id>__p<页>_f<序号>），导出时按前缀直接定位 meta。
"""

import json
import logging
import os
import threading
import uuid

from django.conf import settings as dj_settings
from django.http import FileResponse, JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from utils.red_frame_detect import detect_frames
from utils import smart_nesting, smart_nest_export

logger = logging.getLogger(__name__)

PT_TO_MM = 25.4 / 72.0


# ---------------- 存储路径 ----------------

def _sn_root(*parts):
    root = os.path.join(str(dj_settings.MEDIA_ROOT), 'smart_nest')
    path = os.path.join(root, *parts)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def _sn_dir(*parts):
    path = os.path.join(str(dj_settings.MEDIA_ROOT), 'smart_nest', *parts)
    os.makedirs(path, exist_ok=True)
    return path


def _job_path(job_id):
    return _sn_root('jobs', '%s.json' % job_id)


def _meta_path(job_id):
    return _sn_root('jobs', '%s.meta.json' % job_id)


def _write_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


def _read_json(path, default=None):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


# ---------------- 识别后台任务 ----------------

def _run_recognize(job_id, name, fpath, size_bytes):
    job_file = _job_path(job_id)

    def cb(stage, pct):
        job = _read_json(job_file) or {}
        job.update({'stage': stage, 'pct': round(float(pct), 1)})
        _write_json(job_file, job)

    logs = ['已接收 %s（%.1f MB），开始识别红框…' % (name, size_bytes / 1048576.0)]
    try:
        boxes, dlogs = detect_frames(fpath, progress_cb=cb, tighten=True)
        logs.extend(dlogs)
    except Exception as e:
        logger.exception('smart-nest recognize failed: %s', name)
        logs.append('❌ %s：识别出错 %s' % (name, e))
        boxes = []

    pieces, meta, order = [], {}, []
    if not boxes:
        logs.append('⚠ %s：没有识别到红框，已跳过（请确认文件已用画框工具加框）' % name)
    n_tight = 0
    for i, b in enumerate(boxes):
        piece_id = '%s__p%d_f%d' % (job_id, b.get('page', 0) + 1, i + 1)
        m = {
            'file': fpath,
            'page': b.get('page', 0),
            'fx': b['x'], 'fy': b['y'], 'fw': b['width'], 'fh': b['height'],
            'name': name, 'seq': i + 1,
        }
        piece = {
            'piece_id': piece_id,
            'name': name,
            'page': b.get('page', 0) + 1,
            'w_mm': b['length_mm'],
            'h_mm': b['width_mm'],
            'qty': b.get('quantity') or 1,
            'thickness': '2.0',
            'material': '镁',
            'note': (b.get('nearby_text') or '')[:40],
        }
        if 'tx' in b:
            m['tfx'], m['tfy'] = b['tx'], b['ty']
            m['tfw'], m['tfh'] = b['twidth'], b['theight']
            piece['tw_mm'] = b.get('t_length_mm')
            piece['th_mm'] = b.get('t_width_mm')
            if b.get('t_length_mm') != b['length_mm'] or b.get('t_width_mm') != b['width_mm']:
                n_tight += 1
                logs.append('· 框收紧：%.1f×%.1f → %.1f×%.1f mm（图案边缘+5mm 留边）'
                            % (b['length_mm'], b['width_mm'],
                               b.get('t_length_mm', 0), b.get('t_width_mm', 0)))
        meta[piece_id] = m
        order.append(piece_id)
        pieces.append(piece)
    if n_tight:
        logs.append('· 共 %d 个红框比图案大，可收紧（清单上方开关默认开）' % n_tight)
    if boxes:
        logs.append('✅ %s：识别到 %d 个红框' % (name, len(boxes)))

    _write_json(_meta_path(job_id), {
        'name': name, 'created': uuid.uuid1().time, 'order': order, 'meta': meta,
    })
    _write_json(job_file, {
        'stage': '完成', 'pct': 100, 'done': True,
        'pieces': pieces, 'logs': logs, 'name': name,
    })


# ---------------- API 视图 ----------------
# 注：URLs 装配时统一套 login_required + merchant_required（见 urls.py）。

@require_POST
def api_sn_upload(request):
    f = request.FILES.get('file')
    if not f:
        return JsonResponse({'error': '缺少文件', 'logs': ['❌ 没有收到文件']}, status=400)
    name = os.path.basename(f.name or '未命名.pdf')
    if not name.lower().endswith('.pdf'):
        return JsonResponse({'error': '仅支持 PDF', 'logs': ['❌ %s：仅支持 PDF 文件' % name]}, status=400)

    job_id = uuid.uuid4().hex[:12]
    fpath = _sn_root('uploads', job_id, name)
    tmp = fpath + '.part'
    try:
        with open(tmp, 'wb') as fp:
            for chunk in f.chunks(chunk_size=1 << 20):
                fp.write(chunk)
        os.replace(tmp, fpath)
    except Exception as e:
        logger.exception('smart-nest upload save failed: %s', name)
        try:
            os.remove(tmp)
        except OSError:
            pass
        return JsonResponse({'error': '保存失败：%s' % e,
                             'logs': ['❌ %s：服务器保存失败' % name]}, status=500)

    _write_json(_job_path(job_id), {
        'stage': '排队中', 'pct': 0, 'done': False, 'pieces': [], 'logs': [], 'name': name,
    })
    threading.Thread(
        target=_run_recognize,
        args=(job_id, name, fpath, f.size),
        daemon=True,
    ).start()
    return JsonResponse({
        'job_id': job_id, 'name': name,
        'logs': ['已接收 %s（%.1f MB），识别进行中…' % (name, f.size / 1048576.0)],
    })


@require_GET
def api_sn_job(request, job_id):
    if not all(c in '0123456789abcdef' for c in job_id):
        return JsonResponse({'error': '任务不存在'}, status=404)
    job = _read_json(_job_path(job_id))
    if job is None:
        return JsonResponse({'error': '任务不存在'}, status=404)
    return JsonResponse(job)


@require_POST
def api_sn_nest(request):
    try:
        d = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': '请求格式错误'}, status=400)
    s = d.get('settings', {})
    try:
        r = smart_nesting.nest_all(
            d.get('pieces', []),
            edge_mm=float(s.get('edge_mm', 5.0)),
            frame_margin_mm=float(s.get('frame_margin_mm', 5.0)),
            allow_rotate=bool(s.get('allow_rotate', True)),
        )
    except Exception as e:
        logger.exception('smart-nest nest failed')
        return JsonResponse({'error': str(e)}, status=500)
    if r.get('error'):
        return JsonResponse(r)
    r['logs'] = [
        '拼版完成：%s；板边留边 %.1fmm；%s' % (
            r.get('gap_reason', ''), r.get('edge_mm', 0),
            '允许 90° 旋转' if r.get('allow_rotate') else '禁止旋转')
    ]
    return JsonResponse(r)


def _load_pieces_meta(piece_ids):
    """按 piece_id 的 job 前缀加载 meta（件可能来自多个上传任务）"""
    job_ids = {pid.split('__')[0] for pid in piece_ids}
    out = {}
    for jid in job_ids:
        data = _read_json(_meta_path(jid)) or {}
        for pid, m in (data.get('meta') or {}).items():
            if pid in piece_ids:
                out[pid] = m
    return out


@require_POST
def api_sn_export(request):
    try:
        d = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': '请求格式错误'}, status=400)
    board = d.get('board')
    if not board:
        return JsonResponse({'error': '缺少拼版结果'}, status=400)

    used_ids = {it['piece_id'] for lay in board.get('layouts', []) for it in lay}
    meta = _load_pieces_meta(used_ids)
    missing = used_ids - set(meta)
    if missing:
        return JsonResponse({
            'error': '有 %d 件的源文件信息已丢失（可能服务重启或任务过期），请重新上传识别' % len(missing),
        }, status=410)

    options = d.get('options') or {}
    # 「按图案边缘收紧红框」：导出裁切窗口换成收紧框（与拼版口径一致）
    if options.get('tighten'):
        for pid in list(meta):
            m = dict(meta[pid])
            if 'tfx' in m:
                m['fx'], m['fy'] = m['tfx'], m['tfy']
                m['fw'], m['fh'] = m['tfw'], m['tfh']
            meta[pid] = m
    # 前端附带的件信息（厚度/备注）合并进 meta
    for pinfo in options.get('pieces') or []:
        pid = pinfo.get('piece_id')
        if pid in meta:
            meta[pid] = dict(meta[pid])
            meta[pid]['thickness'] = pinfo.get('thickness', '')
    notes = {p.get('piece_id'): p.get('note', '')
             for p in options.get('pieces') or [] if p.get('note')}
    options = dict(options)
    options['notes'] = notes

    out_root = _sn_dir('output')
    try:
        r = smart_nest_export.export_all(board, meta, out_root, options)
    except Exception as e:
        logger.exception('smart-nest export failed')
        return JsonResponse({'error': str(e)}, status=500)

    rel = os.path.relpath(r['dir'], out_root)
    files = [os.path.join(rel, p['name']) for p in r['pdfs']]
    files += [os.path.join(rel, c['name']) for c in r['confirms']]
    skipped = sum(p.get('labels_skipped', 0) for p in r['pdfs'])
    out_logs = ['✅ 导出完成：%s' % r['dir']]
    out_logs += ['  · %s（%d 件，页面 %.0f×%.0f mm）' % (
        p['name'], p['pieces'], p.get('page_w_mm', 0), p.get('page_h_mm', 0))
        for p in r['pdfs']]
    out_logs += ['  · %s（师傅确认图）' % c['name'] for c in r['confirms']]
    if skipped:
        out_logs.append('  ⚠ %d 件因周围无空隙未写红字标注' % skipped)
    out_logs += r.get('verify_logs', [])

    # 落库：每个板页一个拼版批次（确认图/生产 PDF 入库，按文件名自动关联订单/工厂）。
    # 落库失败不阻断导出（文件已生成，可正常下载），仅在日志中提示。
    batches = []
    try:
        from utils.merchant_context import resolve_merchant_for_user
        from utils.smart_nest_batch import create_batches_from_export
        merchant = resolve_merchant_for_user(request.user)
        if merchant is not None:
            batches = create_batches_from_export(
                merchant, request.user, board, meta, r,
                piece_infos=options.get('pieces') or [],
            )
            for b in batches:
                n_orders = b.items.exclude(order__isnull=True).values('order').distinct().count()
                out_logs.append('  📦 已生成拼版批次 %s（%s，关联订单 %d 个）'
                                % (b.id.hex[:8], b.plate_spec_name, n_orders))
    except Exception as e:
        logger.exception('smart-nest batch persist failed')
        out_logs.append('  ⚠ 拼版批次落库失败（文件已正常导出）：%s' % e)

    batch_list = [{
        'id': str(b.id),
        'spec': b.plate_spec_name,
        'url': reverse('plate_batch_detail', args=[b.id]),
    } for b in batches]
    return JsonResponse({'logs': out_logs, 'dir': r['dir'], 'files': files,
                         'batches': batch_list})


@require_GET
def api_sn_download(request):
    rel = request.GET.get('f', '')
    out_root = os.path.normpath(_sn_dir('output'))
    full = os.path.normpath(os.path.join(out_root, rel))
    if not full.startswith(out_root + os.sep) or not os.path.isfile(full):
        return JsonResponse({'error': '文件不存在'}, status=404)
    from urllib.parse import quote
    resp = FileResponse(open(full, 'rb'), content_type='application/octet-stream')
    resp['Content-Disposition'] = "attachment; filename*=UTF-8''%s" % quote(os.path.basename(full))
    return resp
