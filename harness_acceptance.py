"""真机验收驱动：用 ReviewServer 的真实 HTTP 服务 + 真实后端规则，

把任务快照发布给浏览器，动作队列由本脚本同步执行，供 Playwright 在真实
Chromium 中验收 UI 交互。不连接飞书、不写正式表、不改用户文件。

用法：
    python3 tests/harness_acceptance.py
启动后打印一行 JSON {"origin": "...", "url": "...", "token": "..."} 到 stdout，
保持前台运行直到收到 SIGINT/SIGTERM。
"""
import hashlib
import json
import os
from pathlib import Path
import queue
import signal
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from intake import identity, r2v_core, r2v_ingest, r2v_refill   # noqa: E402
from intake.review import ReviewServer                        # noqa: E402

FIXTURES = ROOT / 'tests' / 'fixtures'


def load_fixture(name):
    return (FIXTURES / name).read_text(encoding='utf-8-sig')


# 用最小合法 PNG 作为本地素材，注册到 ReviewServer.files 供 file/ 路由读取。
_TEST_PNG = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01'
             b'\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xcf'
             b'\xc0\xf0\x1f\x00\x05\x05\x02\x00\xb5\xd4\x21\x8e\x00\x00\x00\x00IEND'
             b'\xaeB`\x82')


def make_snapshot_task(parsed, index, files):
    """把 parse_tasks 结果变成 client.js normalize() 可消费的快照任务。"""
    task = r2v_ingest.build_task(parsed)
    tid = identity.task_key(task)
    assets = []
    for i, a in enumerate(task['assets']):
        fid = hashlib.sha256((tid + '|' + str(i)).encode()).hexdigest()[:32]
        # 参考图片登记为本地可读素材，供真实 <img> 与 perf 懒加载验证。
        is_image = a['role'] == 'reference_image'
        if is_image:
            path = FIXTURES / ('acceptance_%s_%d.png' % (tid[:6], i))
            if not path.exists():
                path.write_bytes(_TEST_PNG)
            files[fid] = str(path.resolve())
        assets.append({
            'id': '%s#%s' % (a['role'], a.get('index', i)),
            'fileId': fid,
            'role': a['role'],
            'label': a.get('original_filename') or a['url'].rsplit('/', 1)[-1],
            'ready': is_image, 'status': '本地素材（验收）' if is_image else '待下载（验收环境不联网）',
            'status_code': 'ok' if is_image else 'pending', 'error': '', 'skipped': False,
            'name': a.get('original_filename') or a['url'].rsplit('/', 1)[-1],
            'source_name': a['url'].rsplit('/', 1)[-1], 'source_site': '浏览器',
            'size': len(_TEST_PNG) if is_image else 0, 'version': '', 'url': a['url'],
        })
    return {
        'id': tid, 'row': parsed.get('sample_id', 'R2V-%d' % (index + 1)),
        'display': '', 'task_status': 'active', 'sample': parsed.get('sample_id', ''),
        'project': 'r2v', 'tv2_meta': None,
        'machine': (parsed['manuscripts'].get('machine') or {}).get('text', ''),
        'machine_annotation': task.get('machine_annotation', ''),
        'original_instruction': task.get('original_instruction', ''),
        'existing_caption': task.get('existing_caption', ''),
        'draft': '', 'sections': None, 'section_runs': None,
        'machine_sections': None, 'quality_document': None,
        'view': {'position': 0}, 'markers': [],
        'ready': 0, 'total': len(assets), 'assets': assets,
        'issues': task.get('issues', []), 'r2v_uid': task.get('r2v_uid', ''),
        'r2v_task_id': task.get('r2v_task_id', ''),
        'r2v_raw_text': task.get('r2v_raw_text', ''),
        'r2v_anomalies': task.get('r2v_anomalies', []),
        'r2v_blocks': task.get('r2v_blocks', {}),
        'r2v_rules': {}, 'r2v_coords': task.get('r2v_coords', {}),
        '_backend_task': task,  # 服务端回填用；发布前剥离
    }


def main():
    events = queue.Queue()
    server = ReviewServer(events)
    tasks = []

    # 初始载入双文稿真实样本，让页面有完整三块结构可交互。
    # 再追加单机标样本，形成 2 题以便真实验证 20 次切题。
    files = {}
    seeds = [('task-with-annotation.txt', 2), ('task-machine-only.txt', 1)]
    for name, limit in seeds:
        parsed = r2v_core.parse_tasks(load_fixture(name))
        for p in parsed['tasks'][:limit]:
            tasks.append(make_snapshot_task(p, len(tasks), files))

    def publish():
        public = []
        for t in tasks:
            item = {k: v for k, v in t.items() if k != '_backend_task'}
            public.append(item)
        server.publish({
            'ui_protocol': 270, 'tasks': public,
            'archived_tasks': [], 'trashed_tasks': [],
            'selected': public[0]['id'] if public else None,
            'download_dir': '', 'transferring': False,
            'busy': False, 'parsing': False,
            'download_state': 'idle', 'download_message': '验收环境已就绪（离线）',
        }, dict(files))

    publish()

    def consume():
        while True:
            event = events.get()
            if event is None:
                return
            data, cid = event['data'], event['id']
            action = data.get('action', '')
            try:
                if action == 'r2v_preview':
                    text = data.get('text', '')
                    result = r2v_core.parse_tasks(text, rules=data.get('rules'))
                    previews = []
                    for p in result['tasks']:
                        previews.append({
                            'task_id': p['task_id'], 'r2v_uid': p.get('r2v_uid', ''),
                            'sample_id': p['sample_id'], 'row': p['row_index'] + 1,
                            'refs_summary': {k: len(v) for k, v in p['references'].items()},
                            'targets': len(p['targets']),
                            'manuscripts': {
                                'machine': bool(p['manuscripts']['machine']),
                                'annotated': bool(p['manuscripts']['annotated']),
                                'ambiguous': p['manuscripts']['ambiguous'],
                                'candidates': [
                                    {'col': c['col'], 'text': c['text'][:80]}
                                    for c in p['manuscripts']['candidates']],
                            },
                            'anomalies': p['anomalies'],
                        })
                    server.finish_data(cid, {'previews': previews, 'count': len(previews)})
                    continue
                if action == 'r2v_ingest':
                    text = data.get('text', '')
                    parsed_new = r2v_core.parse_tasks(text)
                    added = []
                    for p in parsed_new['tasks']:
                        t = make_snapshot_task(p, len(tasks) + len(added), files)
                        # 完全重复粘贴：按既有设计复用，不生成可操作副本。
                        sig = (t['r2v_uid'],)
                        if any(x.get('r2v_uid') == sig[0] for x in tasks):
                            continue
                        tasks.append(t)
                        added.append(t['id'])
                    publish()
                    server.finish_data(cid, {'added': added, 'message': '加入 %d 题' % len(added)})
                    continue
                if action in ('r2v_refill', 'r2v_pick'):
                    uid = data.get('r2v_uid') or data.get('task_id')
                    target = next((x for x in tasks if x.get('r2v_uid') == uid), None)
                    if target is None:
                        legacy = [x for x in tasks if x.get('r2v_task_id') == uid]
                        if len(legacy) == 1:
                            target = legacy[0]
                    if target is None:
                        raise ValueError('任务不在当前批次中')
                    backend = target['_backend_task']
                    state = {'tasks': [r2v_ingest.draft_of(backend)],
                             'active_task_id': target['r2v_uid']}
                    outcome = r2v_refill.apply_rules(
                        state, data.get('text'),
                        blocks=data.get('blocks'),
                        only_empty=bool(data.get('only_empty')),
                        protected=data.get('protected'), tokens=data.get('tokens'),
                        rules=data.get('rules'), task_id=target['r2v_uid'],
                        source_name='验收点选')
                    if outcome.get('ok'):
                        updated = outcome['state']['tasks'][0]
                        r2v_ingest.sync_task(backend, updated)
                        # 同步快照可见字段
                        target['machine'] = backend.get('machine_annotation', '')
                        target['machine_annotation'] = backend.get('machine_annotation', '')
                        target['existing_caption'] = backend.get('existing_caption', '')
                        target['r2v_blocks'] = backend.get('r2v_blocks', {})
                        target['r2v_anomalies'] = backend.get('r2v_anomalies', [])
                        publish()
                    server.finish_data(cid, {
                        'ok': outcome.get('ok'), 'error': outcome.get('error', ''),
                        'changed': outcome.get('changed', []),
                        'r2v_uid': target['r2v_uid'],
                    })
                    continue
                if action == 'ingest':
                    # T2V 既有 ingest：验收只登记，不下载真实素材。
                    server.finish_data(cid, {'added': [], 'message': 'T2V 已路由到既有 ingest（验收环境不下载）'})
                    continue
                if action in ('select', 'start', 'stop', 'save_draft', 'save_markers',
                              'save_view', 'copy_text', 'save_duration', 'prefs',
                              'appearance', 'flush_saves', 'settings'):
                    server.finish_data(cid, {'ok': True, 'message': '已处理'})
                    continue
                if action in ('copy_files', 'copy_sections_rich', 'copy_sections_tsv',
                              'copy_quality_document', 'save_sections', 'save_quality_document'):
                    # 复制类动作：仅记录，剪贴板内容由前端 DOM 断言验证。
                    server.finish_data(cid, {'ok': True, 'message': '已处理（验收环境）'})
                    continue
                server.finish_data(cid, {'ok': True, 'message': '已处理（未覆盖动作）'})
            except Exception as exc:  # 不把异常吞成通过
                server.finish(cid, False, '%s: %s' % (type(exc).__name__, exc))

    thread = threading.Thread(target=consume, daemon=True, name='acceptance-actions')
    thread.start()

    print(json.dumps({'origin': server.origin, 'url': server.url,
                      'token': server.token}, ensure_ascii=False), flush=True)

    stop = threading.Event()
    def on_signal(signum, frame):
        stop.set()
    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    try:
        while not stop.wait(0.3):
            pass
    finally:
        events.put(None)
        server.stop()


if __name__ == '__main__':
    main()
