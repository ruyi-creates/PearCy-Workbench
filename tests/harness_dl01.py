"""DL-01 诊断导出验收驱动：登记一道**真实失败**的下载任务。

页面里 snapshot 带 last_action / start_response / worker 三段真实形状，
用于验证「下载诊断导出」在失败现场能给出可复核的字段，而不是一句"失败了"。
不冒充真实网络下载：只在窗口层给出与后端 _worker_state() 一致的形状。
"""
import json
import os
import queue
import threading

import intake.review as review
from intake import identity

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

ASSETS = [
    {'id': 'a-done', 'fileId': 'a-done', 'role': 'target_video', 'label': '目标视频',
     'ready': True, 'status': '已下载', 'status_code': 'done', 'error': '',
     'skipped': False, 'name': 'ok.mp4', 'source_name': 'ok.mp4',
     'source_site': '内网素材站', 'size': 1024, 'version': 'v1', 'url': ''},
    {'id': 'a-403', 'fileId': 'a-403', 'role': 'reference_video', 'label': '参考视频',
     'ready': False, 'status': 'HTTP 403', 'status_code': '403',
     'error': 'HTTP 403 Forbidden：素材地址需要登录态，直连被拒', 'skipped': False,
     'name': 'ref.mp4', 'source_name': 'ref.mp4',
     'source_site': '内网素材站', 'size': 0, 'version': 'v1', 'url': ''},
    {'id': 'a-timeout', 'fileId': 'a-timeout', 'role': 'reference_image', 'label': '参考图片',
     'ready': False, 'status': '超时', 'status_code': 'timeout',
     'error': 'read timeout=20s（内网代理未响应）', 'skipped': False,
     'name': 'ref.png', 'source_name': 'ref.png',
     'source_site': '内网素材站', 'size': 0, 'version': 'v1', 'url': ''},
]


def main():
    os.chdir(ROOT)
    events = queue.Queue()
    server = review.ReviewServer(events)

    task = {
        'id': identity.make_task_uid(), 'row': '下载失败样本', 'sample': 'DL-FAIL-1',
        'display': '', 'task_status': 'active', 'folder': '',
        'row_sync_note': '', 'row_folder_pending': False, 'intake_note': '',
        'name': '下载失败样本', 'project': 'r2v', 'tv2_meta': None,
        'machine': '## 输入描述\n第1秒 失败样本', 'draft': '', 'caption': '',
        'existing_caption': '', 'sections': None, 'section_runs': None,
        'machine_sections': None, 'mark_c_sections': None,
        'quality_document': None, 'ai_draft': None,
        'view': {'position': 0}, 'markers': [], 'at': 0, 'duration': 3,
        'ready': 1, 'total': 3, 'assets': ASSETS,
    }

    def publish():
        server.publish({
            'ui_protocol': 270, 'tasks': [dict(task)],
            'archived_tasks': [], 'trashed_tasks': [], 'selected': task['id'],
            'download_dir': '/Users/Admin/Downloads/批次-下载失败样本',
            'transferring': False, 'busy': False, 'parsing': False,
            'download_state': 'failed',
            'download_message': '1/3 素材下载失败：HTTP 403 / 超时',
            # DL-01：与后端 _record_action / _worker_state 同形状
            'last_action': {'at': '2026-11-29 02:10:03', 'action': 'start', 'ok': False,
                            'message': '下载器未就绪：缺少登录态，1/3 失败'},
            'start_response': {'at': '2026-11-29 02:10:03', 'action': 'start', 'ok': False,
                               'message': '下载器未就绪：缺少登录态，1/3 失败'},
            'worker': {'created': True, 'thread_name': 'r2v-download',
                       'alive': False, 'done': True, 'downloader': True,
                       'stop_requested': False,
                       'last_error': 'HTTP 403 Forbidden：素材地址需要登录态，直连被拒'},
        }, {})

    def consume():
        while True:
            event = events.get()
            if event is None:
                return
            data, cid = event['data'], event['id']
            try:
                server.finish(cid, True, '诊断验收环境只读：' + data.get('action', ''))
            except Exception as exc:
                server.finish(cid, False, str(exc))

    threading.Thread(target=consume, daemon=True, name='dl01-actions').start()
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
