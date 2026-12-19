import tempfile
import unittest
from intake import r2v_quality as q


class Integrity(unittest.TestCase):
    def test_mixed_edits_and_conflicts(self):
        with tempfile.TemporaryDirectory() as batch:
            previous = None
            for i in range(12):
                runs = [dict(text='正文\n', color='black'),
                        dict(text=f'第{i}次', color='red'),
                        dict(text='。', color='blue')]
                doc = dict(text=''.join(r['text'] for r in runs),
                           runs=runs, opinion=f'意见{i}')
                q.save(batch, 'a', doc, expected=previous)
                q.save(batch, 'b', dict(text='', runs=[]))
                with self.assertRaises(ValueError):
                    q.save(batch, 'a', dict(doc, opinion='旧稿'), expected=previous)
                self.assertEqual(q.load(batch)['a'], doc)
                for target in ('sheet', 'doc'):
                    plain, html = q.clipboard(q.load(batch)['a'], target)
                    self.assertEqual(plain, doc['text'])
                    for color in ('#D83931', '#245BDB'):
                        self.assertIn(color, html.upper())
                previous = doc
            changed = dict(doc, runs=[dict(text=doc['text'], color='black')])
            q.save(batch, 'a', changed, expected=doc)
            with self.assertRaises(ValueError):
                q.save(batch, 'a', doc, expected=doc)
            q.save(batch, 'a', doc, expected=changed, restore=True)
            self.assertEqual(q.versions(batch, 'a')[0]['document'], changed)
            self.assertEqual(q.load(batch)['a'], doc)


class DownloaderPoolTests(unittest.TestCase):
    def test_keepalive_streaming_sha256_redirect_and_fastlane(self):
        import hashlib
        import http.server
        import os
        import socketserver
        import threading
        import time
        from pathlib import Path
        from unittest import mock
        from intake.download import BatchDownloader

        img_bytes = b'\x89PNG\r\n\x1a\n' + (b'I' * 4096)
        vid_bytes = b'\x00\x00\x00\x18ftypmp42' + (b'V' * 8192)
        conn_count = 0
        auth_seen = {}
        finish_order = []
        lock = threading.Lock()
        release_video = threading.Event()
        video_started = threading.Event()

        class TrackingServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

            def get_request(self):
                nonlocal conn_count
                req = super().get_request()
                with lock:
                    conn_count += 1
                return req

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *args):
                pass

            def do_GET(self):
                with lock:
                    auth_seen[self.path] = self.headers.get('Authorization', '')
                if self.path == '/redir.png':
                    self.send_response(302)
                    self.send_header('Location', '/img_final.png')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                if self.path.startswith('/slow'):
                    video_started.set()
                    release_video.wait(timeout=3.0)
                    body = vid_bytes
                    ctype = 'video/mp4'
                else:
                    body = img_bytes
                    ctype = 'image/png'
                self.send_response(200)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Connection', 'keep-alive')
                self.end_headers()
                self.wfile.write(body)
                with lock:
                    finish_order.append(self.path)
                if self.path == '/fast_check.png':
                    release_video.set()

        server = TrackingServer(('127.0.0.1', 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                from intake import state as state_mod
                root = Path(tmp)
                st = state_mod.BatchState(root)
                base = f'http://127.0.0.1:{port}'
                tasks = [{
                    'sample_id': 'S1',
                    'task_uid': 'u1',
                    'project': 'r2v',
                    'assets': [
                        {'id': 'v1', 'index': 1, 'role': 'target_video', 'original_filename': 'v1.mp4', 'filename': 'v1.mp4', 'url': f'{base}/slow1.mp4'},
                        {'id': 'v2', 'index': 1, 'role': 'reference_video', 'original_filename': 'v2.mp4', 'filename': 'v2.mp4', 'url': f'{base}/slow2.mp4'},
                        {'id': 'v3', 'index': 2, 'role': 'reference_video', 'original_filename': 'v3.mp4', 'filename': 'v3.mp4', 'url': f'{base}/slow3.mp4'},
                        {'id': 'i1', 'index': 1, 'role': 'reference_image', 'original_filename': 'i1.png', 'filename': 'i1.png', 'url': f'{base}/redir.png'},
                        {'id': 'i2', 'index': 2, 'role': 'reference_image', 'original_filename': 'i2.png', 'filename': 'i2.png', 'url': f'{base}/fast_check.png'},
                        {'id': 'i3', 'index': 3, 'role': 'reference_image', 'original_filename': 'i3.png', 'filename': 'i3.png', 'url': f'{base}/small3.png'},
                    ],
                }]
                st.register_task(tasks[0])

                def fake_headers(url):
                    return {'Authorization': 'Bearer ' + url.rsplit('/', 1)[-1]}

                with mock.patch('intake.feishu_auth.headers', side_effect=fake_headers):
                    dl = BatchDownloader(tasks, root, st, concurrency=4, max_attempts=1, timeout=5)
                    dl.run()

                # fast_check.png 必须在释放慢视频之前完成（fast-lane 不被 3 个重视频阻塞）
                self.assertIn('/fast_check.png', finish_order)
                self.assertLess(finish_order.index('/fast_check.png'), finish_order.index('/slow1.mp4'))
                # 重定向前后各自按目标 URL 重算鉴权头
                self.assertEqual(auth_seen.get('/redir.png'), 'Bearer redir.png')
                self.assertEqual(auth_seen.get('/img_final.png'), 'Bearer img_final.png')
                # 6 个文件 7 次请求（含重定向），Keep-Alive 复用应使连接数 <= 5
                self.assertLessEqual(conn_count, 5, f'conn_count={conn_count} 过高，未复用连接')
                # 落盘文件与流式 SHA-256 精确一致
                i1_asset = tasks[0]['assets'][3]
                rec = st.get_asset_record(tasks[0], i1_asset) or {}
                self.assertEqual(rec.get('sha256'), hashlib.sha256(img_bytes).hexdigest())
        finally:
            release_video.set()
            server.shutdown()
            server.server_close()
