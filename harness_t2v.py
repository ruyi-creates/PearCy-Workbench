"""T2V 工作模式界面验收驱动：真实语义表样本 → 真实 review.html。

两题：
  1) 只有 4 个 v1（v2 全空）→ 应默认进「标注工作稿」
  2) 4 个 v1 + 6 个 v2 + 质检意见 → 应默认进「质检工作稿」
用于 Playwright 截图标注态 / 质检态 / 人工切换态。
"""
import csv
import hashlib
import io
import json
import os
import queue
import threading
import time
from pathlib import Path

import intake.review as review
from intake import identity, parser
from intake.parser import split_tv2_sections
from intake.review_ui import ReviewMixin, store_t2v_opinion

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SAMPLE = HERE / 'fixtures' / 't2v-含人标.txt'

HEADER = ['raw_id', '数据ID', '视频地址', '风格特点v1', '内容总结v1', '动态描述v1', '静态描述v1',
          '基调v2', '场景v2', '主体v2', '画面元素v2', '总结v2', '自然指令v2',
          '标注人', '', '标注状态', '返修状态', '质检', '质检状态', '质检意见', '', '', '', '']


def tsv(rows):
    buf = io.StringIO(newline='')
    writer = csv.writer(buf, delimiter='\t', lineterminator='\n')
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()


def snapshot_from(text, label, semantic_columns=None):
    if semantic_columns:
        tasks, _notes = parser.parse_table_text(text, semantic_columns=semantic_columns)
    else:
        tasks, _notes = parser.parse_table_text(text)
    parsed = tasks[0]
    assets = []
    for i, a in enumerate(parsed['assets']):
        assets.append({
            'id': '%s#%s' % (a['role'], i), 'fileId': 'nofile-%d' % i,
            'role': a['role'], 'label': a.get('original_filename') or '素材%d' % (i + 1),
            'ready': False, 'status': '待下载（验收环境离线）', 'status_code': 'pending',
            'error': '', 'skipped': False,
            'name': a.get('original_filename') or '素材%d' % (i + 1),
            'source_name': '素材%d' % (i + 1), 'source_site': '浏览器',
            'size': 0, 'version': '', 'url': a['url'],
        })
    return {
        'id': identity.make_task_uid(), 'row': label, 'sample': parsed['sample_id'],
        'display': '', 'task_status': 'active', 'folder': '',
        'row_sync_note': '', 'row_folder_pending': False, 'intake_note': '',
        'name': label, 'project': 't2v', 'tv2_meta': parsed.get('tv2_meta'),
        'machine': parsed.get('machine_annotation') or '',
        'draft': '', 'caption': '', 'existing_caption': parsed.get('existing_caption') or '',
        'sections': None, 'section_runs': None,
        'machine_sections': (split_tv2_sections(parsed.get('machine_annotation') or '')['sections']
                             if parsed.get('machine_annotation') else None),
        'sections_saved': False, 'alternate_saved': False,
        'mark_c_sections': parsed.get('mark_c_sections'),
        'quality_document': None, 'ai_draft': None,
        't2v_v1_fields': parsed.get('t2v_v1_fields'),
        't2v_v2_fields': parsed.get('t2v_v2_fields'),
        't2v_quality_opinion': parsed.get('t2v_quality_opinion') or '',
        't2v_work_mode': parsed.get('t2v_work_mode'),
        'view': {'position': 0}, 'markers': [], 'at': 0, 'duration': 3,
        'ready': 0, 'total': len(assets), 'assets': assets,
    }


def main():
    os.chdir(str(ROOT))
    row = list(csv.reader(io.StringIO(SAMPLE.read_text(encoding='utf-8-sig')), delimiter='\t'))[0]
    machine_only = list(row)
    for i in list(range(7, 13)) + list(range(13, 24)):
        machine_only[i] = ''

    first = snapshot_from(tsv([HEADER, machine_only]), '仅机标 · 语义表')
    second = snapshot_from(tsv([HEADER, row]), '机标+人标 · 质检态')

    # 六章型机标：T2V 的「标注员在机标稿上修改」只在这种任务上成立——
    # 语义表的机标是 v1 四列，六栏本来就该由人填，不能拿 v1 去填 v2。
    chapter_machine = '\n'.join([
        '## 基调', '体育赛事转播，氛围热血紧张',
        '## 场景', '室内摔角擂台，灯光集中',
        '## 主体', '多位女子职业摔角选手',
        '## 画面元素', '擂台地面、围绳、冠军腰带',
        '## 总结', '激烈对抗与精彩瞬间',
        '## 自然指令', '突出动作节奏与力量感',
    ])
    third = snapshot_from(tsv([HEADER, machine_only]), '六章型 · 仅机标')
    third['id'] = identity.make_task_uid()
    third['machine'] = chapter_machine
    third['machine_sections'] = split_tv2_sections(chapter_machine)['sections']
    third['t2v_v1_fields'] = None
    third['mark_c_sections'] = None

    # 第二题预置一份已有质检稿：用来验证「已有工作稿绝不被初始化逻辑覆盖」。
    second['alternate_sections'] = {'基调': '既有质检稿·基调', '场景': '既有质检稿·场景',
                                    '主体': '', '画面元素': '', '总结': '', '自然指令': ''}
    second['alternate_saved'] = True

    events = queue.Queue()
    server = review.ReviewServer(events)

    tasks = [first, second, third]
    log_path = Path(os.environ.get('R2V_LEDGER') or (HERE / 't2v-actions.json'))
    entries = []

    def log(entry):
        entries.append(entry)
        log_path.write_text(json.dumps(entries, ensure_ascii=False, indent=1), 'utf-8')

    def find(task_id):
        return next((t for t in tasks if t['id'] == task_id), None)

    def handle(action, data):
        """窗口层模拟 + 真实核心：保存/质检意见/列确认/解析都走生产代码。

        只记录动作不写生产目录 —— 真实落盘路径由 tests/test_doc_mode_mapping.py
        直接调用 _save_review_sections 写真实文件覆盖。
        """
        entry = {'action': action, 'at': time.time()}
        if action == 'save_sections':
            owner = find(data.get('task'))
            sections = data.get('sections') or {}
            entry.update({'task': data.get('task'), 'alternate': data.get('alternate') is True,
                          'keys': sorted(sections) if isinstance(sections, dict) else [],
                          'digest': hashlib.sha1(
                              json.dumps(sections, sort_keys=True, ensure_ascii=False
                                         ).encode('utf-8')).hexdigest()[:12],
                          'task_found': owner is not None})
            if owner is None:
                raise ValueError('未知任务：%s' % data.get('task'))
            # 与生产一致：主稿/备用稿分键保存，供界面回读比对。
            alternate = data.get('alternate') is True
            slot = '_accept_alternate' if alternate else '_accept_sections'
            owner[slot] = sections
            # 与生产一致：落盘后该稿即「已初始化」，重载不应再被底稿回灌。
            if alternate:
                owner['alternate_sections'] = sections
                owner['alternate_saved'] = True
            else:
                owner['sections'] = sections
                owner['sections_saved'] = True
            log(entry)
            return '已保存工作稿（验收环境记录）'
        if action == 'save_quality_document':
            owner = find(data.get('task'))
            if owner is None:
                raise ValueError('未知任务：%s' % data.get('task'))
            opinion = (data.get('document') or {}).get('opinion')
            store_t2v_opinion(owner, opinion)
            entry.update({'task': data.get('task'), 'opinion_len': len(opinion or '')})
            log(entry)
            return '已保存质检意见（写入任务字段）'
        if action == 't2v_columns':
            payload = ReviewMixin._t2v_columns(None, data.get('text') or '')
            info = json.loads(payload)
            entry.update({'kind': info.get('kind'), 'columns': len(info.get('columns') or []),
                          'fields': len(info.get('fields') or [])})
            log(entry)
            return payload
        if action == 'ingest':
            text = data.get('text') or ''
            columns = data.get('semantic_columns')
            try:
                created = snapshot_from(text, '确认导入 · 第%d题' % (len(tasks) + 1),
                                        semantic_columns=columns)
            except Exception as exc:
                entry.update({'ok': False, 'error': str(exc)[:200]})
                log(entry)
                raise
            tasks.append(created)
            entry.update({'ok': True, 'sample': created['sample'],
                          'columns': sorted(columns) if columns else None,
                          'v1': len([v for v in (created['t2v_v1_fields'] or {}).values() if v]),
                          'v2': len([v for v in (created['t2v_v2_fields'] or {}).values() if v]),
                          'mode': created['t2v_work_mode']})
            log(entry)
            publish()
            return json.dumps({'message': '已解析 1 题（验收环境）',
                               'ingest_result': {'added': 1, 'restored': 0, 'reused': 0,
                                                 'task_ids': [created['id']]}},
                              ensure_ascii=False)
        log(entry)
        return '验收环境忽略：' + action

    def publish():
        server.publish({
            'ui_protocol': 270, 'tasks': [dict(t) for t in tasks],
            'archived_tasks': [], 'trashed_tasks': [], 'selected': tasks[0]['id'],
            'download_dir': '', 'transferring': False,
            'busy': False, 'parsing': False,
            'download_state': 'idle', 'download_message': 'T2V 工作模式验收环境已就绪（离线）',
        }, {})

    def consume():
        while True:
            event = events.get()
            if event is None:
                return
            data, cid = event['data'], event['id']
            action = data.get('action', '')
            try:
                server.finish(cid, True, handle(action, data))
            except Exception as exc:
                server.finish(cid, False, str(exc))

    threading.Thread(target=consume, daemon=True, name='t2v-actions').start()
    publish()
    print(json.dumps({
        'url': server.origin + '/' + server.token + '/',
        'cases': [
            {'id': first['id'], 'label': first['row'], 'mode': first['t2v_work_mode'],
             'v1': len(first['t2v_v1_fields'] or {}), 'v2': len([v for v in (first['t2v_v2_fields'] or {}).values() if v])},
            {'id': second['id'], 'label': second['row'], 'mode': second['t2v_work_mode'],
             'v1': len(second['t2v_v1_fields'] or {}), 'v2': len([v for v in (second['t2v_v2_fields'] or {}).values() if v]),
             'opinion_len': len(second['t2v_quality_opinion'])},
        ],
        'sample_id': first['sample'],
    }, ensure_ascii=False), flush=True)
    try:
        server.thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        server.httpd.shutdown()


if __name__ == '__main__':
    main()
