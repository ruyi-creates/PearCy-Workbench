"""仅在本机运行的核对工作台；浏览器直接解码媒体，不依赖 ffmpeg。

HTTP线程只读取发布快照，并将操作排队给Tk主线程。媒体使用随机token+登记ID，
不接受任意本地路径；支持Range/HEAD，确保拖动播放进度不重新下载全文件。
"""
import copy
import hashlib
import subprocess
import uuid
from .preview import ffmpeg_path, ffprobe_path
import io
import json
import mimetypes
import os
import platform
from pathlib import Path
import queue
import sys
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit
from client_paths import VERSION, data_dir


class ReviewServer:
    def __init__(self, events):
        self.events=events
        self.lock=threading.Lock()
        self.token=secrets.token_urlsafe(24)
        self.snapshot={'tasks':[], 'selected':None, 'revision':0}
        self.files={}
        self.proxy_lock=threading.Lock()
        self._proxy_queue=[]
        self._proxy_queued=set()
        self._proxy_active=set()
        self._proxy_probe_cache={}
        self._proxy_failures={}
        self._proxy_served=set()
        self._proxy_stats={}
        self._proxy_cv=threading.Condition(self.proxy_lock)
        self._proxy_stop=False
        self._proxy_worker=None
        self.results={}
        self._result_events={}
        self.clipboard_reader=None
        self.thumbnail_cache={}
        self.appearance_path=data_dir()/'appearance.json'
        self.appearance={'ratio':43}
        self.prefs_path=data_dir()/'review_prefs.json'
        self.prefs=self._load_prefs()
        try:
            saved=json.loads(self.appearance_path.read_text(encoding='utf-8'))
            ratio=saved.get('ratio') if isinstance(saved,dict) else None
            if not isinstance(ratio,bool) and isinstance(ratio,(int,float)) and 10<=ratio<=90:
                self.appearance={'ratio':ratio}
        except (OSError,ValueError,TypeError): pass
        self._signature=None
        owner=self
        class Handler(BaseHTTPRequestHandler):
            protocol_version='HTTP/1.1'
            def log_message(self,*args): pass
            def do_HEAD(self): self.dispatch(head=True)
            def handle(self):
                try:
                    super().handle()
                except (BrokenPipeError, ConnectionResetError):
                    self.close_connection = True
            def do_GET(self): self.dispatch()
            def do_POST(self): self.dispatch(post=True)
            def reply(self,status,body=b'',kind='application/json; charset=utf-8',head=False,extra=None):
                self.send_response(status)
                self.send_header('Content-Type',kind)
                self.send_header('Content-Length',str(len(body)))
                self.send_header('Cache-Control','no-store')
                self.send_header('X-Content-Type-Options','nosniff')
                self.send_header('Referrer-Policy','no-referrer')
                csp="default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'; connect-src 'self'"
                # WKWebView injects the pywebview bridge and run_js via eval().
                # macOS needs unsafe-eval or closing/drag-drop silently break.
                if sys.platform=='darwin':
                    csp=csp.replace("script-src 'self' 'unsafe-inline'",
                                    "script-src 'self' 'unsafe-inline' 'unsafe-eval'")
                self.send_header('Content-Security-Policy',csp)
                for k,v in (extra or {}).items(): self.send_header(k,v)
                self.end_headers()
                if not head: self.wfile.write(body)
            def dispatch(self,post=False,head=False):
                if self.headers.get('Host') not in (f'127.0.0.1:{owner.port}',f'localhost:{owner.port}'):
                    return self.reply(403,b'{}',head=head)
                origin=self.headers.get('Origin')
                if origin and origin not in (owner.origin,owner.origin.replace('127.0.0.1','localhost')):
                    return self.reply(403,b'{}',head=head)
                path=urlsplit(self.path).path
                prefix='/'+owner.token+'/'
                if not path.startswith(prefix): return self.reply(404,b'{}',head=head)
                route=unquote(path[len(prefix):])
                if route=='':
                    if post:return self.reply(405,b'{}')
                    html=Path(__file__).with_name('review.html').read_text(encoding='utf-8')
                    html=html.replace('<html lang="zh-CN">','<html lang="zh-CN" data-app-version="%s" data-platform="%s" data-architecture="%s">'%(VERSION,sys.platform,platform.machine()))
                    html=html.replace('__APP_VERSION__',VERSION)
                    return self.reply(200,html.encode('utf-8'),'text/html; charset=utf-8',head)
                if route=='app-icon.png' and not post:
                    return self.reply(200,(Path(__file__).resolve().parent.parent/'app-icon.png').read_bytes(),'image/png',head)
                if route=='timeline.js' and not post:
                    return self.reply(200,Path(__file__).with_name('timeline.js').read_bytes(),'text/javascript; charset=utf-8',head)
                if route=='workflow.js' and not post:
                    return self.reply(200,Path(__file__).with_name('workflow.js').read_bytes(),'text/javascript; charset=utf-8',head)
                if route in ('reference_management.js','selection_count.js','rule_highlight.js','rule_manager.js','studio.css','studio.js','markers.js','client.js','t2v_rich.js','t2v.js','t2v.css','r2v_quality.js','workspace_polish.js','immersive_preview.js','immersive_preview.css','r2v_mainflow.js','r2v_perf.js','timestamp_rules.js','t2v_workmode.js','t2v_confirm.js','proofread.js') and not post:
                    mime='text/css' if route.endswith('.css') else 'text/javascript'
                    return self.reply(200,Path(__file__).with_name(route).read_bytes(),mime+'; charset=utf-8',head)
                if route=='appearance':
                    if post:
                        try:
                            length=int(self.headers.get('Content-Length','0'))
                            if not 0<length<=128: raise ValueError()
                            value=json.loads(self.rfile.read(length))
                            ratio=value.get('ratio') if isinstance(value,dict) else None
                            if isinstance(ratio,bool) or not isinstance(ratio,(int,float)) or not 10<=ratio<=90: raise ValueError()
                            with owner.lock:
                                temporary=owner.appearance_path.with_suffix('.tmp')
                                temporary.write_text(json.dumps({'ratio':round(ratio,4)}),encoding='utf-8')
                                os.replace(temporary,owner.appearance_path)
                                owner.appearance={'ratio':round(ratio,4)}
                        except (ValueError,TypeError,UnicodeDecodeError):
                            return self.reply(400,b'{}',head=head)
                        except OSError:
                            return self.reply(500,b'{}',head=head)
                    with owner.lock: appearance=dict(owner.appearance)
                    return self.reply(200,json.dumps(appearance).encode(),head=head)
                if route=='prefs':
                    if post:
                        try:
                            length=int(self.headers.get('Content-Length','0'))
                            if not 0<length<=4096: raise ValueError()
                            value=json.loads(self.rfile.read(length))
                            if not isinstance(value,dict): raise ValueError()
                            merged=owner.save_prefs(value)
                        except (ValueError,TypeError,UnicodeDecodeError):
                            return self.reply(400,b'{}',head=head)
                        except OSError:
                            return self.reply(500,b'{}',head=head)
                        return self.reply(200,json.dumps(merged).encode(),head=head)
                    return self.reply(200,json.dumps(dict(owner.prefs)).encode(),head=head)
                if route=='state' and not post:
                    with owner.lock: data=copy.deepcopy(owner.snapshot)
                    return self.reply(200,json.dumps(data,ensure_ascii=False).encode(),head=head)
                if route=='clipboard' and not post:
                    if callable(owner.clipboard_reader):
                        try:
                            payload=owner.clipboard_reader()
                            if isinstance(payload,dict):
                                return self.reply(200,json.dumps(payload,ensure_ascii=False).encode(),head=head)
                        except Exception:
                            pass
                    from .rich_clipboard import read_clipboard
                    return self.reply(200,json.dumps(read_clipboard(),ensure_ascii=False).encode(),head=head)
                if route.startswith('thumb/') and not post:
                    with owner.lock:p=owner.files.get(route[6:])
                    if not p or not os.path.isfile(p):return self.reply(404,b'{}',head=head)
                    try:
                        stat=os.stat(p);key=(p,stat.st_mtime_ns,stat.st_size)
                        with owner.lock:cached=owner.thumbnail_cache.get(key)
                        if cached is None:
                            from PIL import Image,ImageOps
                            with Image.open(p) as im:
                                im=ImageOps.exif_transpose(im);im.thumbnail((240,150))
                                out=io.BytesIO()
                                if im.mode in ('RGBA','LA') or (im.mode=='P' and 'transparency' in im.info):
                                    im.convert('RGBA').save(out,format='PNG',optimize=False)
                                    mime='image/png'
                                else:
                                    im.convert('RGB').save(out,format='JPEG',quality=82)
                                    mime='image/jpeg'
                                cached=(out.getvalue(),mime)
                            with owner.lock:
                                if len(owner.thumbnail_cache)>=160:owner.thumbnail_cache.pop(next(iter(owner.thumbnail_cache)))
                                owner.thumbnail_cache[key]=cached
                        body,mime=cached
                        return self.reply(200,body,mime,head,extra={'Cache-Control':'private, max-age=3600'})
                    except Exception:return self.reply(404,b'{}',head=head)
                if route == 'playback-storage':
                    if post:
                        with owner.lock:
                            owner.thumbnail_cache.clear()
                    return self.reply(200, json.dumps(owner.playback_storage(clean=post)).encode(), head=head)
                if route.startswith(('prepare-playback/', 'playback/')) and not post:
                    action, fid = route.split('/', 1)
                    with owner.lock:
                        source = owner.files.get(fid)
                    if not source or not os.path.isfile(source):
                        return self.reply(404, head=head)
                    try:
                        if action == 'prepare-playback':
                            quality = parse_qs(urlsplit(self.path).query).get('q', ['original'])[0]
                            info = owner.request_playback_proxy(source, quality, enqueue=not head)
                            return self.reply(200, json.dumps(info).encode(), head=head)
                        proxy = owner.playback_proxy(source)
                        if proxy:
                            return self.media(proxy, head)
                    except (BrokenPipeError, ConnectionResetError):
                        self.close_connection = True
                        return
                    except (OSError, ValueError, subprocess.SubprocessError):
                        pass
                    return self.reply(404, head=head)
                if route.startswith('file/') and not post:
                    fid=route[5:]
                    with owner.lock:p=owner.files.get(fid)
                    if not p or not os.path.isfile(p):return self.reply(404,b'{}',head=head)
                    try:return self.media(p,head)
                    except (BrokenPipeError,ConnectionResetError):
                        self.close_connection = True
                        return
                if route.startswith('result/') and not post:
                    cid=route[7:]
                    query=urlsplit(self.path).query
                    if 'wait=1' in query:
                        with owner.lock:
                            ev=owner._result_events.get(cid)
                            pending=owner.results.get(cid,{'pending':True}).get('pending')
                        if pending and ev is not None:
                            ev.wait(timeout=1.5)
                    with owner.lock: data=owner.results.get(cid,{'pending':True})
                    return self.reply(200,json.dumps(data,ensure_ascii=False).encode(),head=head)
                if route=='action' and post:
                    try:
                        n=int(self.headers.get('Content-Length','0'))
                        if not 0<n<=2_000_000:raise ValueError()
                        data=json.loads(self.rfile.read(n))
                        if not isinstance(data,dict) or data.get('action') not in ('reference_manage','copy_reference_image','select','copy_files','copy_text','locate','save_draft','save_markers','start','stop','ingest','set_row','set_identity','choose_dir','open_batch','refresh','locate_asset','system_open','save_view','export_task','import_task','save_duration','asset_text','retry_asset','skip_asset','skip_task','retry_task','exit_app','settings','task_archive','task_trash','task_restore','task_purge','task_reorder','library_folder','open_asset_link','import_local_asset','replace_local_asset','swap_video_assets','save_quality_document','copy_quality_document','quality_versions','sections_versions','save_sections','copy_sections_tsv','copy_sections_rich','set_tv2_machine','write_tv2_archive','generate_sections','adopt_sections','draft_stats','recovery_checkpoint','recovery_clear','recovery_restore','recovery_pending','flush_saves','rule_list','rule_save','rule_delete','rule_toggle','rule_toggle_batch','rule_export','rule_import','copy_review_material','template_rename','template_list','template_save','template_delete','template_export','template_import','column_preview','ingest_template','t2v_columns','t2v_preview','r2v_preview','r2v_refill','r2v_pack_export','r2v_pack_import','r2v_ingest','r2v_pick','t2v_remap','provenance_detail',
                                   'proofread_check','proofread_preflight','proofread_renumber','proofread_format_preview','proofread_rules','rule_builtin_toggle','rule_defaults'):
                            raise ValueError()
                    except (ValueError,TypeError,UnicodeDecodeError):return self.reply(400,b'{}')
                    cid=secrets.token_hex(12)
                    with owner.lock:
                        if len(owner.results)>300:
                            for key in list(owner.results)[:100]:
                                owner.results.pop(key,None)
                                owner._result_events.pop(key,None)
                        owner.results[cid]={'pending':True}
                        owner._result_events[cid]=threading.Event()
                    owner.events.put({'type':'review_action','id':cid,'data':data})
                    return self.reply(202,json.dumps({'id':cid}).encode())
                return self.reply(404,b'{}',head=head)
            def media(self,path,head):
                size=os.path.getsize(path);start,end=0,size-1;partial=False
                value=self.headers.get('Range')
                if value:
                    match=re.fullmatch(r'bytes=(\d*)-(\d*)',value)
                    if not match or not any(match.groups()):return self.reply(416,b'',head=head,extra={'Content-Range':f'bytes */{size}'})
                    first,last=match.groups()
                    if first:
                        start=int(first);end=min(int(last),size-1) if last else size-1
                    else:
                        length=int(last);start=max(0,size-length)
                        if length==0:start=size
                    if start>=size or end<start:return self.reply(416,b'',head=head,extra={'Content-Range':f'bytes */{size}'})
                    partial=True
                kind=mimetypes.guess_type(path)[0] or 'application/octet-stream'
                if not kind.startswith(('image/','video/','audio/')):kind='application/octet-stream'
                self.send_response(206 if partial else 200)
                self.send_header('Content-Type',kind)
                self.send_header('Content-Length',str(max(0,end-start+1)))
                self.send_header('Accept-Ranges','bytes')
                self.send_header('Cache-Control','private, max-age=3600')
                self.send_header('X-Content-Type-Options','nosniff')
                if partial:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
                self.end_headers()
                if not head:
                    with open(path,'rb') as f:
                        f.seek(start);left=end-start+1
                        while left>0:
                            block=f.read(min(512*1024,left))
                            if not block:break
                            self.wfile.write(block);left-=len(block)
        self.httpd=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.httpd.daemon_threads=True
        self.port=self.httpd.server_port
        self.origin=f'http://127.0.0.1:{self.port}'
        self.url=self.origin+'/'+self.token+'/'
        self.thread=threading.Thread(target=self.httpd.serve_forever,daemon=True,name='r2v-review')
        self.thread.start()
        threading.Thread(target=self.playback_storage, daemon=True, name='r2v-cache-cleanup').start()

    def publish(self,data,files):
        signature=json.dumps(data,ensure_ascii=False,sort_keys=True)
        with self.lock:
            if signature==self._signature:return
            self._signature=signature
            self.snapshot=copy.deepcopy(data)
            self.snapshot['revision']=time.monotonic_ns()
            self.files=dict(files)

    def finish(self,cid,ok,message=''):
        with self.lock:
            self.results[cid]={'pending':False,'ok':bool(ok),'message':message}
            ev=self._result_events.get(cid)
            if ev is not None:ev.set()

    def finish_data(self,cid,data):
        """异步动作回传结构化结果；密钥与原文不经此通道。"""
        with self.lock:
            self.results[cid]={'pending':False,'ok':True,'message':'','data':data}
            ev=self._result_events.get(cid)
            if ev is not None:ev.set()

    @staticmethod
    def _media_binaries():
        ffmpeg, ffprobe = ffmpeg_path(), ffprobe_path()
        if sys.platform == 'darwin' and (not ffmpeg or not ffprobe):
            for directory in (Path('/usr/local/bin'), Path('/opt/homebrew/bin')):
                if all(os.access(directory / name, os.X_OK) for name in ('ffmpeg', 'ffprobe')):
                    ffmpeg, ffprobe = (str(directory / name) for name in ('ffmpeg', 'ffprobe'))
                    break
        return ffmpeg, ffprobe

    @staticmethod
    def _proxy_path_for(source, stat=None):
        st = stat or os.stat(source)
        fingerprint = hashlib.sha256(repr((str(source), st.st_size, st.st_mtime_ns)).encode()).hexdigest()
        folder = data_dir() / 'playback-cache'
        return folder, folder / (fingerprint + '-720p-intra-v6.mp4'), st

    @staticmethod
    def _target_proxy_dims(width, height):
        if width <= 0 or height <= 0:
            return 1280, 720
        limit_w, limit_h = (1280, 720) if width >= height else (720, 1280)
        scale = min(1.0, limit_w / width, limit_h / height)
        return max(2, round(width * scale / 2) * 2), max(2, round(height * scale / 2) * 2)

    @staticmethod
    def _needs_playback_proxy(stream, quality='original'):
        if not stream:
            return quality == 'compat'
        # H.264 High 10 and non-4:2:0 profiles are unreliable in system WebViews.
        codec = stream.get('codec_name')
        pix_fmt = stream.get('pix_fmt')
        if codec == 'h264' and pix_fmt and pix_fmt not in ('yuv420p', 'yuvj420p'):
            return True
        if quality == 'compat':
            return True
        if quality == '720':
            width, height = stream.get('width', 0), stream.get('height', 0)
            return min(width, height) > 720 or max(width, height) > 1280
        return False

    def _probe_proxy_info(self, source, st, ffprobe):
        key = (str(source), st.st_size, st.st_mtime_ns)
        with self.proxy_lock:
            cached = self._proxy_probe_cache.get(key)
        if cached is not None:
            return cached
        info = (None, 1280, 720)
        try:
            probe = subprocess.run(
                [ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                 'stream=codec_name,width,height,pix_fmt,sample_aspect_ratio,avg_frame_rate,bit_rate:stream_side_data=rotation', '-of', 'json', str(source)],
                check=True, capture_output=True, timeout=10)
            streams = json.loads(probe.stdout).get('streams', [])
            stream = streams[0] if streams else None
            w, h = self._target_proxy_dims(int((stream or {}).get('width') or 0), int((stream or {}).get('height') or 0))
            info = (stream, w, h)
        except (OSError, ValueError, subprocess.SubprocessError):
            info = (None, 1280, 720)
        with self.proxy_lock:
            if len(self._proxy_probe_cache) >= 512:
                self._proxy_probe_cache.pop(next(iter(self._proxy_probe_cache)))
            self._proxy_probe_cache[key] = info
        return info

    def _transcode_proxy(self, source, folder, proxy, st, ffmpeg, ffprobe):
        folder.mkdir(parents=True, exist_ok=True)
        temporary = folder / (uuid.uuid4().hex + '.part.mp4')
        stream, out_w, out_h = self._probe_proxy_info(source, st, ffprobe)
        # Use the displayed orientation after FFmpeg autorotation.
        sw_scale = ("scale=w='if(gte(iw,ih),min(iw,1280),min(iw,720))':"
                    "h='if(gte(iw,ih),min(ih,720),min(ih,1280))':"
                    "force_original_aspect_ratio=decrease:force_divisible_by=2")
        commands = []
        if sys.platform == 'darwin':
            # Zero-copy is safe for ordinary square-pixel, unrotated sources.
            if (stream and stream.get('sample_aspect_ratio') in (None, '1:1')
                    and not any(item.get('rotation') for item in stream.get('side_data_list', []))):
                commands.append([
                    ffmpeg, '-nostdin', '-v', 'error',
                    '-hwaccel', 'videotoolbox', '-hwaccel_output_format', 'videotoolbox_vld',
                    '-i', str(source), '-map', '0:v:0', '-map', '0:a?',
                    '-vf', f'scale_vt=w={out_w}:h={out_h}:format=nv12', '-fps_mode', 'passthrough',
                    '-c:v', 'h264_videotoolbox', '-profile:v', 'main',
                    '-g', '1', '-bf', '0', '-b:v', '9000k', '-maxrate', '13500k', '-bufsize', '18000k',
                    '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', str(temporary),
                ])
            commands.append([
                ffmpeg, '-nostdin', '-v', 'error', '-i', str(source),
                '-map', '0:v:0', '-map', '0:a?', '-vf', sw_scale, '-fps_mode', 'passthrough',
                '-c:v', 'h264_videotoolbox', '-profile:v', 'main',
                '-g', '1', '-bf', '0', '-b:v', '9000k', '-maxrate', '13500k', '-bufsize', '18000k',
                '-pix_fmt', 'yuv420p',
                '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', str(temporary),
            ])
        commands.append([
            ffmpeg, '-nostdin', '-v', 'error', '-threads', '1', '-i', str(source),
            '-map', '0:v:0', '-map', '0:a?', '-vf', sw_scale, '-fps_mode', 'passthrough',
            '-c:v', 'libx264', '-threads', '1', '-preset', 'superfast',
            '-profile:v', 'main', '-crf', '23',
            '-g', '1', '-bf', '0',
            '-pix_fmt', 'yuv420p',
            '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', str(temporary),
        ])
        started = time.monotonic()
        try:
            for cmd in commands:
                temporary.unlink(missing_ok=True)
                try:
                    subprocess.run(cmd, check=True, capture_output=True, timeout=240)
                    current = os.stat(source)
                    if (current.st_size, current.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
                        return None
                    temporary.replace(proxy)
                    with self.proxy_lock:
                        if len(self._proxy_stats) >= 512:
                            self._proxy_stats.pop(next(iter(self._proxy_stats)))
                        self._proxy_stats[proxy] = {'hardware': 'h264_videotoolbox' in cmd,
                                                  'seconds': round(time.monotonic()-started, 2)}
                    return proxy
                except (OSError, subprocess.SubprocessError):
                    continue
            return None
        finally:
            temporary.unlink(missing_ok=True)

    def _ensure_proxy_worker(self):
        if self._proxy_worker is not None and self._proxy_worker.is_alive():
            return
        def loop():
            while True:
                with self._proxy_cv:
                    while not self._proxy_queue and not self._proxy_stop:
                        self._proxy_cv.wait(timeout=1.0)
                    if self._proxy_stop:
                        return
                    job = self._proxy_queue.pop(0)
                    self._proxy_queued.discard(job[1])
                    self._proxy_active.add(job[1])
                source, proxy, st, ffmpeg, ffprobe = job
                result = None
                try:
                    result = self._transcode_proxy(source, proxy.parent, proxy, st, ffmpeg, ffprobe)
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass
                finally:
                    with self._proxy_cv:
                        if result is None:
                            if len(self._proxy_failures) >= 128:
                                self._proxy_failures.pop(next(iter(self._proxy_failures)))
                            self._proxy_failures[proxy] = time.monotonic()
                        self._proxy_active.discard(proxy)
                if result is not None:
                    self.playback_storage()
        self._proxy_worker = threading.Thread(target=loop, daemon=True, name='r2v-playback-proxy')
        self._proxy_worker.start()

    def request_playback_proxy(self, source, quality='original', enqueue=True):
        _, proxy, st = self._proxy_path_for(source)
        ffmpeg, ffprobe = self._media_binaries()
        stream = self._probe_proxy_info(source, st, ffprobe)[0] if ffprobe else None
        media = {key: stream[key] for key in ('codec_name', 'width', 'height', 'avg_frame_rate', 'bit_rate')
                 if stream and key in stream}
        def response(state):
            return {'state': state, 'media': media}
        if ffprobe and not self._needs_playback_proxy(stream, quality):
            return response('original')
        if quality == 'original' and not ffprobe:
            return response('original')
        with self._proxy_cv:
            if proxy.is_file() and proxy.stat().st_size:
                os.utime(proxy, None)
                self._proxy_served.add(proxy)
                return {**response('ready'), 'proxy': self._proxy_stats.get(proxy)}
            if not ffmpeg or not ffprobe:
                return response('unavailable')
            failed = self._proxy_failures.get(proxy)
            if failed is not None and time.monotonic() - failed < 15:
                return response('failed')
            if enqueue and proxy not in self._proxy_active and proxy not in self._proxy_queued:
                self._proxy_queue.insert(0, (source, proxy, st, ffmpeg, ffprobe))
                self._proxy_queued.add(proxy)
                self._ensure_proxy_worker()
                self._proxy_cv.notify()
        return response('pending')

    def playback_proxy(self, source):
        _, proxy, _ = self._proxy_path_for(source)
        with self.proxy_lock:
            if proxy.is_file() and proxy.stat().st_size:
                self._proxy_served.add(proxy)
                return proxy
        return None

    def playback_storage(self, clean=False):
        max_size = 5 * 1024 ** 3
        expired = time.time() - 7 * 86400
        temporary_expired = time.time() - 86400
        folder = data_dir() / 'playback-cache'
        proxy_size = temporary_size = 0
        available = []
        with self.proxy_lock:
            for path in folder.glob('*.mp4'):
                if path.is_symlink():
                    continue
                try:
                    stat = path.stat()
                    if re.fullmatch(r'[0-9a-f]{32}(?:\.part)?\.mp4', path.name):
                        if stat.st_mtime < temporary_expired:
                            path.unlink()
                        else:
                            temporary_size += stat.st_size
                    elif re.fullmatch(r'[0-9a-f]{64}-(?:540|720|1080)p-intra-v[56]\.mp4', path.name):
                        proxy_size += stat.st_size
                        if path not in self._proxy_served and path not in self._proxy_active and path not in self._proxy_queued:
                            available.append((stat.st_mtime, path, stat.st_size))
                except OSError:
                    continue
            for accessed, path, size in sorted(available):
                if clean or accessed < expired or proxy_size > max_size:
                    try:
                        path.unlink()
                    except OSError:
                        continue
                    proxy_size -= size
        with self.lock:
            thumbnail_size = sum(len(body) for body, mime in self.thumbnail_cache.values())
        return {'playback': proxy_size, 'temporary': temporary_size, 'thumbnail': thumbnail_size}

    def stop(self):
        with self._proxy_cv:
            self._proxy_stop = True
            self._proxy_cv.notify_all()
        self.httpd.shutdown();self.httpd.server_close()

    # 偏好白名单：类型 + 取值范围。只用稳定数据目录，不依赖随机端口 origin。
    PREFS={
        'autoGrab':('bool',None), 'skipDownload':('bool',None), 'listCollapsed':('bool',None),
        'videoHeight':('number',(90,4000)), 'fineOn':('bool',None),
        'refPinned':('bool',None), 'opinionSide':('bool',None),
        'copyTarget':('enum',('sheet','doc')), 'leftWidth':('number',(15,85)),
        'targetVolume':('number',(1,100)), 'referenceVolume':('number',(1,100)),
        'targetMuted':('bool',None), 'referenceMuted':('bool',None),
        'templateId':('str',120),
    }

    def _load_prefs(self):
        try:
            data=json.loads(self.prefs_path.read_text(encoding='utf-8'))
        except (OSError,ValueError):
            return {}
        if not isinstance(data,dict):return {}
        out={}
        for key,value in data.items():
            if key in self.PREFS:
                try:out[key]=self._valid_pref(key,value)
                except ValueError:continue
        return out

    def _valid_pref(self,key,value):
        kind,constraint=self.PREFS[key]
        if kind=='bool':
            if not isinstance(value,bool):raise ValueError()
            return value
        if kind=='number':
            if isinstance(value,bool) or not isinstance(value,(int,float)):raise ValueError()
            low,high=constraint
            if not low<=value<=high:raise ValueError()
            return round(float(value),2)
        if kind=='enum':
            if value not in constraint:raise ValueError()
            return value
        if kind=='str':
            if not isinstance(value,str) or len(value)>constraint:raise ValueError()
            return value
        raise ValueError()

    def save_prefs(self,updates):
        with self.lock:
            merged=dict(self.prefs)
            for key,value in (updates or {}).items():
                if key not in self.PREFS:continue
                merged[key]=self._valid_pref(key,value)
            temporary=self.prefs_path.with_suffix('.tmp')
            temporary.write_text(json.dumps(merged,ensure_ascii=False),encoding='utf-8')
            os.replace(temporary,self.prefs_path)
            self.prefs=merged
            return dict(merged)


