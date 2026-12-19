"""无表头 T2V 逐列确认流程验收驱动（复核 T2V-01D）。

页面为空列表：把无表头的一行原表粘进去 → 后端只说事实（列内容/填写数/链接数）
→ 前端弹出逐列确认 → 用户确认后才 ingest 建任务。

解析与列信息都走生产代码（parser.parse_table_text / ReviewMixin._t2v_columns），
验收环境只替代窗口层。动作台账写入 R2V_LEDGER 指定的 JSON，供测试断言"后端真的收到了什么"。

质检第二轮要求：`save_sections` / `t2v_remap` 必须走**生产 `ReviewMixin._review_action`
落盘链**（真实写 _r2v_review_sections.json / _r2v_review_section_runs.json、真实 persist、
真实 edit_history），而不是直接调内存版 t2v_remap.plan/apply——只有走生产链才能验到
「两份工作稿、局部颜色、磁盘失败回滚」这些阻断项。
"""
import csv
import hashlib
import io
import json
import os
import queue
import tempfile
import threading
import time
from pathlib import Path

import intake.review as review
from intake import identity, parser
from intake.review_ui import ReviewMixin, _provenance_brief

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SAMPLE = HERE / 'fixtures' / 't2v-含人标.txt'
TINY_MEDIA = HERE / 'fixtures' / 'tiny.mp4'


def add_task(parsed, label):
    """按生产任务格式构造：完整 provenance / source_cells / assets / edit_history。

    `id` 必须等于 `identity.task_key(task)`——前端发的 `task` 参数就是快照里的
    `id`，生产 `_review_action` 用 `identity.task_key(t) == data['task']` 匹配，
    不一致就会「原任务不存在」。
    """
    assets = []
    for i, a in enumerate(parsed['assets']):
        # 目标素材给一份「已就绪」状态：就地修正若顺手换掉素材对象，
        # ready / fileId / size 会一起丢，页面侧才看得出来。
        ready = a['role'] == 'target_video'
        assets.append({
            'id': '%s#%s' % (a['role'], i), 'index': a.get('index', i),
            'fileId': ('file-%d' % i) if ready else 'nofile-%d' % i,
            'role': a['role'], 'label': a.get('original_filename') or '素材%d' % (i + 1),
            'ready': ready, 'status': '已下载' if ready else '待下载（验收环境离线）',
            'status_code': 'downloaded' if ready else 'pending',
            'error': '', 'skipped': False,
            'name': a.get('original_filename') or '素材%d' % (i + 1),
            'source_name': '素材%d' % (i + 1), 'source_site': '浏览器',
            'size': 123456 if ready else 0, 'version': 'v1' if ready else '',
            'url': a['url'],
        })
    task = {
        # 生产字段（t2v_remap._row_from_cells / apply 需要这些）
        'task_uid': parsed.get('task_uid') or identity.make_task_uid(),
        'source_cells': parsed.get('source_cells'),
        'source_name': parsed.get('source_name') or '就地修正',
        'original_row': parsed.get('original_row'),
        'provenance': parsed.get('provenance'),
        'source_pool_raw': parsed.get('source_pool_raw'),
        'edit_history': list(parsed.get('edit_history') or []),
        'remap_columns': None,
        'assets': assets,
        # 前端展示字段
        'row': label, 'sample': parsed['sample_id'],
        'display': '', 'task_status': 'active', 'folder': '',
        'row_sync_note': '', 'row_folder_pending': False, 'intake_note': '',
        'name': label, 'project': 't2v', 'tv2_meta': parsed.get('tv2_meta'),
        'tv2_sections': parsed.get('tv2_sections'),
        'machine': parsed.get('machine_annotation') or '',
        'draft': '', 'caption': '', 'existing_caption': parsed.get('existing_caption') or '',
        'sections': None, 'section_runs': None, 'machine_sections': None,
        'mark_c_sections': parsed.get('mark_c_sections'),
        'quality_document': None, 'ai_draft': None,
        't2v_v1_fields': parsed.get('t2v_v1_fields'),
        't2v_v2_fields': parsed.get('t2v_v2_fields'),
        't2v_quality_opinion': parsed.get('t2v_quality_opinion') or '',
        't2v_work_mode': parsed.get('t2v_work_mode'),
        'provenance_brief': _provenance_brief(parsed.get('provenance')),
        'view': {'position': 0}, 'markers': [], 'at': 0, 'duration': 3,
        'edit_history_len': len(parsed.get('edit_history') or []),
        'ready': 0, 'total': len(assets),
    }
    # 前端 owner.id 必须是 task_key：生产 _review_action 匹配、快照 id 都以此为准。
    task['id'] = identity.task_key(task)
    return task


class FakeState:
    """生产 `persist` 需要的 state 桩：register/save 空转，素材记录可观测。"""

    def __init__(self):
        self.asset_records = []

    def register_task(self, task):
        pass

    def save(self):
        pass

    def update_asset_record(self, task, asset, fields):
        # 让「目标换 URL 后重置下载记录」在验收里可观测：直接把字段写回素材对象。
        for a in task.get('assets') or []:
            if a.get('role') == asset.get('role') and a.get('index') == asset.get('index'):
                a.update({k: v for k, v in fields.items()})
        self.asset_records.append({'asset': asset.get('id'), 'fields': dict(fields)})


def main():
    os.chdir(str(ROOT))
    tasks = []
    events = queue.Queue()
    server = review.ReviewServer(events)

    # 生产宿主：让 save_sections / t2v_remap 走真实 _review_action 落盘链。
    # 临时批目录承载 _r2v_review_sections.json / _r2v_review_section_runs.json。
    batch_dir = tempfile.mkdtemp(prefix='r2v-harness-batch-')
    host = ReviewMixin.__new__(ReviewMixin)
    host.tasks = tasks
    host.current_batch_dir = batch_dir
    host.state = FakeState()
    host._review_server = server
    host._review_sections = {}
    host._review_sections_root = None
    host._review_section_runs = {}
    host._review_section_runs_root = None
    host._action_log = []
    # 生产 _review_action 成功收尾：_publish_review(force=True) → server.finish。
    # 让 stub 的 _publish_review 调 harness 自己的 publish()：这样 server.snapshot
    # 在 finish 发出 HTTP 响应之前就已更新，前端 reload 才能读到最新快照。
    host._publish_review = lambda force=False: publish()

    # persist 会写 data_dir()/pending-tasks.json：隔离到临时目录，不碰用户数据。
    from intake import task_library
    task_library.data_dir = lambda: Path(batch_dir)

    log_path = Path(os.environ.get('R2V_LEDGER') or (HERE / 't2v-confirm-actions.json'))
    entries = []

    def log(entry):
        entries.append(entry)
        log_path.write_text(json.dumps(entries, ensure_ascii=False, indent=1), 'utf-8')

    def sync_assets(target, holder):
        """素材以「角色+序号」对齐；URL 变了才丢状态，跟生产端记录的口径一致。"""
        by_key = {(a.get('role'), a.get('index')): a for a in target['assets']}
        synced = []
        for a in holder.get('assets') or []:
            old = by_key.get((a.get('role'), a.get('index')))
            item = dict(old) if old else {}
            item.update({'url': a['url'], 'role': a['role'], 'index': a.get('index')})
            if old and old.get('url') != a['url']:
                item.update({'ready': False, 'size': 0, 'fileId': 'nofile', 'version': ''})
            synced.append(item)
        target['assets'] = synced
        target['total'] = len(synced)
        target['ready'] = sum(1 for a in synced if a.get('ready'))

    def publish():
        """快照从生产落盘链读：sections / alternate / runs / saved 标志真实来自磁盘。

        `sections` 用 markc.shared_sections(mark_c, saved)：有人标时优先取已保存稿，
        没保存过回落到标C 原文——与生产 _publish_review 同口径。直接读
        _review_sections[tid] 会让有人标任务的「主槽」看起来是空的。
        """
        from intake import markc
        host._load_review_sections()
        host._load_review_section_runs()
        payload_tasks = []
        for t in tasks:
            item = dict(t)
            tid = identity.task_key(t)
            item['id'] = tid
            saved_main = host._review_sections.get(tid)
            item['sections'] = markc.shared_sections(t.get('mark_c_sections'), saved_main)
            item['sections_saved'] = tid in host._review_sections
            item['alternate_sections'] = host._review_sections.get(tid + ':alternate')
            item['alternate_saved'] = (tid + ':alternate') in host._review_sections
            item['section_runs'] = host._published_section_runs(t, item['sections'])
            item['alternate_runs'] = host._published_section_runs(t, item['alternate_sections'], True)
            # 与生产同口径：优先 tv2_sections，没有时从 machine_annotation 拆
            from intake.parser import split_tv2_sections
            if t.get('tv2_sections') is not None:
                item['machine_sections'] = t['tv2_sections']
            else:
                item['machine_sections'] = (split_tv2_sections(t.get('machine_annotation') or '')['sections']
                                            if t.get('project') == 't2v' else None)
            # 与生产 _publish_review 同口径：来源坐标只发摘要（raw_preview），
            # 整篇原值走 provenance_detail 按需取。直接发完整 provenance 会让
            # 前端读到 raw_preview=undefined，来源追溯看起来是「空的」。
            item['provenance'] = _provenance_brief(t.get('provenance'))
            item['edit_history_len'] = len(t.get('edit_history') or [])
            payload_tasks.append(item)
        files = {a['fileId']: str(TINY_MEDIA)
                 for t in payload_tasks for a in t['assets']
                 if a.get('ready') and a.get('fileId') and TINY_MEDIA.is_file()}
        server.publish({
            'ui_protocol': 270, 'tasks': payload_tasks,
            'archived_tasks': [], 'trashed_tasks': [],
            'selected': tasks[0]['id'] if tasks else '',
            'download_dir': '', 'transferring': False,
            'busy': False, 'parsing': False,
            'download_state': 'idle', 'download_message': '逐列确认验收环境已就绪（离线）',
        }, files)

    fail_once = os.environ.get('R2V_FAIL_INGEST_ONCE') == '1'
    failed = {'done': False}

    # 走生产链的动作不返回 message：生产 _review_action 已 server.finish，
    # consume 必须跳过二次 finish，否则会把失败结果覆盖成成功。
    def handle(action, data, cid):
        entry = {'action': action, 'at': time.time()}
        if action in ('t2v_columns', 't2v_preview'):
            payload = ReviewMixin._t2v_columns(None, data.get('text') or '')
            info = json.loads(payload)
            entry.update({'kind': info.get('kind'),
                          'columns': len(info.get('columns') or []),
                          'fields': len(info.get('fields') or [])})
            log(entry)
            return payload
        if action == 'save_sections':
            # 走生产 _review_action：真实校验、真实写 sections+runs、真实 recovery。
            # cid 必须用 HTTP 层分配的真实 id：生产 server.finish 写的就是它，
            # 前端 requestAction 也在等它——用自造 cid 会让前端永远等到超时。
            host._review_action({'id': cid, 'data': data})
            res = server.results.get(cid) or {}
            tid = data.get('task') or ''
            key = tid + (':alternate' if data.get('alternate') else '')
            entry.update({'kind': 'save_sections', 'alternate': bool(data.get('alternate')),
                          'ok': bool(res.get('ok')),
                          'chars': sum(len(v) for v in (host._review_sections.get(key) or {}).values())})
            log(entry)
            publish()
            return None
        if action == 't2v_remap':
            # 走生产 _review_action 落盘链：这是质检第二轮的核心要求。
            host._review_action({'id': cid, 'data': data})
            res = server.results.get(cid) or {}
            plan_raw = res.get('message', '')
            try:
                plan = json.loads(plan_raw) if plan_raw else {}
            except (ValueError, TypeError):
                plan = {}
            target = next((t for t in tasks if t['id'] == data.get('task')), None)
            entry.update({
                'dry_run': bool(data.get('dry_run')),
                'ok': bool(res.get('ok')),
                'error': '' if res.get('ok') else str(plan_raw)[:200],
                'blocks_sent': (data.get('blocks') if 'blocks' in data
                                else '<未发送：按变化推导>'),
                'only_empty': bool(data.get('only_empty')),
                'wrote': bool(plan.get('wrote')),
                'blocks_used': plan.get('blocks'),
                'mapping_changed': plan.get('mapping_changed'),
                'target_changed': plan.get('target_changed'),
                'slot': plan.get('slot'),
                'history': len((target or {}).get('edit_history') or []),
                'changed': [c['field'] for c in plan.get('changes', []) if c.get('write')],
                'task_count': len(tasks),
            })
            log(entry)
            publish()
            return None
        if action == 'ingest':
            text = data.get('text') or ''
            columns = data.get('semantic_columns')
            entry.update({'columns': columns,
                          'digest': hashlib.sha1(json.dumps(columns, sort_keys=True).encode()).hexdigest()[:12]
                          if columns else None})
            if fail_once and not failed['done']:
                failed['done'] = True
                entry.update({'ok': False, 'error': '模拟后端校验失败'})
                log(entry)
                raise ValueError('第9列「场景」没有内容，请确认列对应关系后重试。')
            try:
                parsed_list, _notes = parser.parse_table_text(text, semantic_columns=columns)
            except Exception as exc:
                entry.update({'ok': False, 'error': str(exc)[:300]})
                log(entry)
                raise
            created_list = []
            for parsed in parsed_list:
                created = add_task(parsed, '确认导入 · 第%d题' % (len(tasks) + 1))
                tasks.append(created)
                created_list.append(created)
            created = created_list[-1]
            entry.update({'ok': True, 'count': len(created_list),
                          'samples': [c['sample'] for c in created_list],
                          'sample': created['sample'], 'mode': created['t2v_work_mode'],
                          'v1': len([v for v in (created['t2v_v1_fields'] or {}).values() if v]),
                          'v2': len([v for v in (created['t2v_v2_fields'] or {}).values() if v]),
                          'opinion_len': len(created['t2v_quality_opinion'] or '')})
            log(entry)
            publish()
            return json.dumps({'message': '已解析 %d 题（验收环境）' % len(created_list),
                               'ingest_result': {'added': len(created_list), 'restored': 0,
                                                 'reused': 0,
                                                 'task_ids': [c['id'] for c in created_list]}},
                              ensure_ascii=False)
        log(entry)
        return '验收环境忽略：' + action

    def consume():
        while True:
            event = events.get()
            if event is None:
                return
            data, cid = event['data'], event['id']
            try:
                message = handle(data.get('action', ''), data, cid)
                if message is not None:
                    # None 表示生产链已自己 finish（save_sections / t2v_remap），
                    # 二次 finish 会把失败结果覆盖成成功。
                    server.finish(cid, True, message)
            except Exception as exc:
                try:
                    server.finish(cid, False, str(exc))
                except Exception:
                    pass

    threading.Thread(target=consume, daemon=True, name='t2v-confirm-actions').start()
    publish()
    row = list(csv.reader(io.StringIO(SAMPLE.read_text(encoding='utf-8-sig')), delimiter='\t'))[0]
    buf = io.StringIO(newline='')
    csv.writer(buf, delimiter='\t', lineterminator='\n').writerow(row)
    print(json.dumps({'url': server.origin + '/' + server.token + '/',
                      'headerless': buf.getvalue(), 'length': len(row)},
                     ensure_ascii=False), flush=True)
    try:
        server.thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        server.httpd.shutdown()


if __name__ == '__main__':
    main()
