"""媒体控制验收驱动：复用 ReviewServer，注册本地测试 MP4 为 target + reference video。

真实控制链在 Chromium 中验证；不冒充 WKWebView 解码或真实下载。
"""
import hashlib
import json
import os
import queue
import threading
from pathlib import Path

import intake.review as review
from intake import identity

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
VIDEO = HERE / 'fixtures' / 'acceptance-test.mp4'
# 两题必须用两个不同 MP4：同一文件会让「URL 相同」掩盖旧节点残留（复核 MEDIA-01）。
VIDEO_B = HERE / 'fixtures' / 'acceptance-test-b.mp4'
# 参考素材至少要三份（两个视频 + 一张图），才测得出「上一项/下一项」的首末边界与跨类型切换。
IMAGE_REF = HERE / 'fixtures' / 'acceptance-ref.png'


def main():
    app_dir = str(ROOT)
    os.chdir(app_dir)
    events = queue.Queue()
    server = review.ReviewServer(events)

    def fid(tag):
        return hashlib.sha256(('media|' + tag).encode()).hexdigest()[:32]

    target_id = fid('target')
    reference_id = fid('reference')
    target_b_id = fid('target-b')
    reference_b_id = fid('reference-b')
    ref2_id = fid('reference-2')
    ref3_id = fid('reference-3')
    files = {target_id: str(VIDEO.resolve()), reference_id: str(VIDEO.resolve()),
             target_b_id: str(VIDEO_B.resolve()), reference_b_id: str(VIDEO_B.resolve()),
             ref2_id: str(VIDEO_B.resolve()), ref3_id: str(IMAGE_REF.resolve())}

    def asset(aid, role, label, source=VIDEO):
        return {
            'id': aid, 'fileId': aid, 'role': role, 'label': label,
            'ready': True, 'status': '已下载', 'status_code': 'done',
            'error': '', 'skipped': False, 'name': source.name,
            'source_name': source.name, 'source_site': '本地测试',
            'size': source.stat().st_size, 'version': 'v1',
            'url': '',
        }

    task = {
        'id': identity.make_task_uid(), 'row': '媒体验收', 'sample': 'MEDIA-TEST',
        'display': '', 'task_status': 'active', 'folder': '',
        'row_sync_note': '', 'row_folder_pending': False, 'intake_note': '',
        'name': '媒体控制验收', 'project': 'r2v', 'tv2_meta': None,
        'machine': '## 输入描述\n第1秒 测试', 'draft': '', 'caption': '',
        'existing_caption': '', 'sections': None, 'section_runs': None,
        'machine_sections': None, 'mark_c_sections': None,
        'quality_document': None, 'ai_draft': None,
        'view': {'position': 0}, 'markers': [], 'at': 0, 'duration': 3,
        'ready': 4, 'total': 4,
        'assets': [asset(target_id, 'target_video', '目标视频'),
                   asset(reference_id, 'reference_video', '参考视频一'),
                   asset(ref2_id, 'reference_video', '参考视频二', VIDEO_B),
                   asset(ref3_id, 'image', '参考图片', IMAGE_REF)],
    }

    task2 = json.loads(json.dumps(task, ensure_ascii=False))
    task2['id'] = identity.make_task_uid()
    task2['row'] = '媒体验收二'
    task2['sample'] = 'MEDIA-TEST-2'
    task2['view'] = {'position': 0}
    task2['markers'] = []
    task2['duration'] = 5
    task2['ready'] = 2
    task2['total'] = 2
    task2['assets'] = [asset(target_b_id, 'target_video', '目标视频', VIDEO_B),
                       asset(reference_b_id, 'reference_video', '参考视频', VIDEO_B)]

    def publish():
        server.publish({
            'ui_protocol': 270, 'tasks': [dict(task), dict(task2)],
            'archived_tasks': [], 'trashed_tasks': [], 'selected': task['id'],
            'download_dir': '', 'transferring': False,
            'busy': False, 'parsing': False,
            'download_state': 'idle', 'download_message': '媒体控制验收环境已就绪',
        }, dict(files))

    import tempfile
    from intake import r2v_quality
    batch = tempfile.mkdtemp(prefix="pc-mixed-")

    def consume():
        while True:
            event = events.get()
            if event is None:
                return
            data, cid = event['data'], event['id']
            action = data.get('action', '')
            try:
                if action == 'save_quality_document' and os.getenv('PC_TEST_SAVE') == '1':
                    item = next(t for t in (task, task2) if t['id'] == data['task'])
                    r2v_quality.save(batch, item['id'], data['document'], expected=data.get('expected', ...))
                    item['quality_document'] = r2v_quality.load(batch)[item['id']]
                    publish()
                server.finish(cid, True, '模拟验收：' + action)
            except Exception as exc:
                server.finish(cid, False, str(exc))

    threading.Thread(target=consume, daemon=True, name='media-actions').start()
    publish()
    print(json.dumps({'url': server.origin + '/' + server.token + '/'}, ensure_ascii=False), flush=True)
    try:
        server.thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        server.httpd.shutdown()


if __name__ == '__main__':
    main()
