"""仅在本机运行的核对工作台；浏览器直接解码媒体，不依赖 ffmpeg。

HTTP线程只读取发布快照，并将操作排队给Tk主线程。媒体使用随机token+登记ID，
不接受任意本地路径；支持Range/HEAD，确保拖动播放进度不重新下载全文件。
"""
import copy
import io
import json
import mimetypes
import os
from pathlib import Path
import queue
import sys
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit
from client_paths import VERSION, data_dir


class ReviewServer:
    def __init__(self, events):
        self.events=events
        self.lock=threading.Lock()
        self.token=secrets.token_urlsafe(24)
        self.snapshot={'tasks':[], 'selected':None, 'revision':0}
        self.files={}
        self.results={}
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
            def log_message(self,*args): pass
            def do_HEAD(self): self.dispatch(head=True)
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
                    html=html.replace('<html lang="zh-CN">','<html lang="zh-CN" data-app-version="%s">'%VERSION)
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
                if route.startswith('thumb/') and not post:
                    with owner.lock:p=owner.files.get(route[6:])
                    if not p or not os.path.isfile(p):return self.reply(404,b'{}',head=head)
                    try:
                        stat=os.stat(p);key=(p,stat.st_mtime_ns,stat.st_size)
                        with owner.lock:body=owner.thumbnail_cache.get(key)
                        if body is None:
                            from PIL import Image,ImageOps
                            with Image.open(p) as im:
                                im=ImageOps.exif_transpose(im);im.thumbnail((160,100))
                                out=io.BytesIO();im.convert('RGBA').save(out,format='PNG');body=out.getvalue()
                            with owner.lock:
                                if len(owner.thumbnail_cache)>=96:owner.thumbnail_cache.pop(next(iter(owner.thumbnail_cache)))
                                owner.thumbnail_cache[key]=body
                        return self.reply(200,body,'image/png',head)
                    except Exception:return self.reply(404,b'{}',head=head)
                if route.startswith('file/') and not post:
                    fid=route[5:]
                    with owner.lock:p=owner.files.get(fid)
                    if not p or not os.path.isfile(p):return self.reply(404,b'{}',head=head)
                    try:return self.media(p,head)
                    except (BrokenPipeError,ConnectionResetError):return
                if route.startswith('result/') and not post:
                    with owner.lock: data=owner.results.get(route[7:],{'pending':True})
                    return self.reply(200,json.dumps(data,ensure_ascii=False).encode(),head=head)
                if route=='action' and post:
                    try:
                        n=int(self.headers.get('Content-Length','0'))
                        if not 0<n<=2_000_000:raise ValueError()
                        data=json.loads(self.rfile.read(n))
                        if not isinstance(data,dict) or data.get('action') not in ('reference_manage','copy_reference_image','select','copy_files','copy_text','locate','save_draft','save_markers','start','stop','ingest','set_row','set_identity','choose_dir','open_batch','refresh','locate_asset','system_open','save_view','export_task','import_task','save_duration','asset_text','retry_asset','skip_asset','skip_task','retry_task','exit_app','settings','task_archive','task_trash','task_restore','task_purge','task_reorder','library_folder','open_asset_link','import_local_asset','replace_local_asset','swap_video_assets','save_quality_document','copy_quality_document','save_sections','copy_sections_tsv','copy_sections_rich','set_tv2_machine','write_tv2_archive','generate_sections','adopt_sections','draft_stats','recovery_checkpoint','recovery_clear','recovery_restore','recovery_pending','flush_saves','rule_list','rule_save','rule_delete','rule_toggle','rule_toggle_batch','rule_export','rule_import','copy_review_material','template_rename','template_list','template_save','template_delete','template_export','template_import','column_preview','ingest_template','t2v_columns','t2v_preview','r2v_preview','r2v_refill','r2v_pack_export','r2v_pack_import','r2v_ingest','r2v_pick','t2v_remap','provenance_detail',
                                   'proofread_check','proofread_preflight','proofread_renumber','proofread_format_preview','proofread_rules','rule_builtin_toggle','rule_defaults'):
                            raise ValueError()
                    except (ValueError,TypeError,UnicodeDecodeError):return self.reply(400,b'{}')
                    cid=secrets.token_hex(12)
                    with owner.lock:
                        if len(owner.results)>300:
                            for key in list(owner.results)[:100]:owner.results.pop(key,None)
                        owner.results[cid]={'pending':True}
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
                self.send_header('Cache-Control','private, max-age=0')
                self.send_header('X-Content-Type-Options','nosniff')
                if partial:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
                self.end_headers()
                if not head:
                    with open(path,'rb') as f:
                        f.seek(start);left=end-start+1
                        while left>0:
                            block=f.read(min(128*1024,left))
                            if not block:break
                            self.wfile.write(block);left-=len(block)
        self.httpd=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.httpd.daemon_threads=True
        self.port=self.httpd.server_port
        self.origin=f'http://127.0.0.1:{self.port}'
        self.url=self.origin+'/'+self.token+'/'
        self.thread=threading.Thread(target=self.httpd.serve_forever,daemon=True,name='r2v-review')
        self.thread.start()

    def publish(self,data,files):
        signature=json.dumps(data,ensure_ascii=False,sort_keys=True)
        with self.lock:
            if signature==self._signature:return
            self._signature=signature
            self.snapshot=copy.deepcopy(data)
            self.snapshot['revision']=time.monotonic_ns()
            self.files=dict(files)

    def finish(self,cid,ok,message=''):
        with self.lock:self.results[cid]={'pending':False,'ok':bool(ok),'message':message}

    def finish_data(self,cid,data):
        """异步动作回传结构化结果；密钥与原文不经此通道。"""
        with self.lock:self.results[cid]={'pending':False,'ok':True,'message':'','data':data}

    def stop(self):
        self.httpd.shutdown();self.httpd.server_close()

    # 偏好白名单：类型 + 取值范围。只用稳定数据目录，不依赖随机端口 origin。
    PREFS={
        'autoGrab':('bool',None), 'listCollapsed':('bool',None),
        'videoHeight':('number',(90,4000)), 'fineOn':('bool',None),
        'refPinned':('bool',None), 'opinionSide':('bool',None),
        'copyTarget':('enum',('sheet','doc')), 'leftWidth':('number',(15,85)),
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


