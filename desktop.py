"""Desktop shell. Tk backend and WebView UI run in separate processes.

Windows uses an Edge WebView2 frameless window with a native frame helper;
macOS uses the Cocoa WKWebView backend with the system title bar.
"""
from pathlib import Path
import ctypes
import json
import logging
import os
import secrets
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone

from client_paths import VERSION, data_dir

IS_WIN = sys.platform == 'win32'
IS_MAC = sys.platform == 'darwin'


def backend(endpoint):
    import app
    def launch_workspace(tool):
        server = tool._ensure_review()
        destination = Path(endpoint)
        temporary = destination.with_suffix('.tmp')
        temporary.write_text(json.dumps({'url':server.url}), encoding='utf-8')
        os.replace(temporary, destination)
    app.App._launch_workspace = launch_workspace
    from intake.resume import restore
    app.App._restore_last_batch = restore
    app.main()
    # Tk and HTTP teardown can leave platform-owned threads alive after its
    # main loop returns. All normal exits are already gated on finished saves
    # and an idle worker. End this dedicated backend process deterministically.
    os._exit(0)


class ClientApi:
    def __init__(self):
        self._window = None
        self._allow_close = False
        self._maximized = False
        self._feedback_lock = threading.Lock()
        self._frame = None

    def minimize(self):
        self._window.minimize()

    def maximize(self):
        if self._frame and self._frame.state()['maximized']:self._window.restore()
        elif not self._frame and self._maximized:self._window.restore()
        else:self._window.maximize()

    def start_window_drag(self):
        return self._frame.start() if self._frame else False

    def start_window_resize(self, edge):
        return self._frame.start(edge) if self._frame else False

    def window_state(self):
        return self._frame.state() if self._frame else {'maximized':self._maximized}

    def tile_window(self, side):
        if not self._frame:
            if IS_MAC:
                if side == 'restore':
                    self._window.restore()
                    return {'maximized':False}
                raise RuntimeError('macOS 请用系统窗口菜单分屏，或点「还原窗口」')
            raise RuntimeError('窗口正在初始化，请稍后重试')
        return self._frame.tile(side)

    def _install_native_frame(self):
        if IS_WIN:
            from native_frame import NativeFrame
            self._frame = NativeFrame(self._window)
            self._frame.install()

    def finish_close(self):
        self._allow_close = True
        self._window.destroy()

    def save_feedback(self, text, category='界面建议'):
        if not isinstance(text,str) or not text.strip() or len(text)>5000:
            raise ValueError('请填写 1–5000 字的反馈')
        if category not in ('界面建议','功能问题','启动或性能','其他'):
            raise ValueError('请选择反馈类型')
        entry={'version':VERSION,'time':datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds'), 'category':category,'text':text.strip()}
        with self._feedback_lock:
            with (data_dir()/'feedback.jsonl').open('a',encoding='utf-8') as stream:
                stream.write(json.dumps(entry,ensure_ascii=False)+'\n')
        return {'saved':True,'message':'反馈已保存在本机。可导出后发到本次对话，继续迭代。'}

    def pick_media_file(self):
        import webview
        if '--acceptance-plan' in sys.argv:webview.settings['REMOTE_DEBUGGING_PORT']=58190
        selected=self._window.create_file_dialog(webview.FileDialog.OPEN,allow_multiple=False,file_types=('媒体文件 (*.mp4;*.mov;*.mkv;*.webm;*.png;*.jpg;*.jpeg;*.webp;*.gif;*.bmp;*.wav;*.mp3;*.flac;*.ogg)','所有文件 (*.*)'))
        return (selected[0] if isinstance(selected,(list,tuple)) else selected) if selected else None

    def pick_directory(self):
        """选择目录。Webview 进程没有 Tk root，必须用 WebView 原生对话框。"""
        import webview
        if '--acceptance-plan' in sys.argv:
            webview.settings['REMOTE_DEBUGGING_PORT']=58190
            # 隔离验收下用预设目录代替原生对话框；生产路径仍走真实选择框。
            preset=os.environ.get('R2V_ACCEPTANCE_PICK_DIR') or ''
            if preset:
                return preset if os.path.isdir(preset) else None
        selected=self._window.create_file_dialog(webview.FileDialog.FOLDER,allow_multiple=False)
        return (selected[0] if isinstance(selected,(list,tuple)) else selected) if selected else None

    def pick_zip_file(self):
        import webview
        if '--acceptance-plan' in sys.argv:webview.settings['REMOTE_DEBUGGING_PORT']=58190
        selected=self._window.create_file_dialog(webview.FileDialog.OPEN,allow_multiple=False,file_types=('扩展包 (*.zip)','所有文件 (*.*)'))
        return (selected[0] if isinstance(selected,(list,tuple)) else selected) if selected else None

    def export_feedback(self):
        import webview
        if '--acceptance-plan' in sys.argv:webview.settings['REMOTE_DEBUGGING_PORT']=58190
        source=data_dir()/'feedback.jsonl'
        with self._feedback_lock:
            lines=source.read_text(encoding='utf-8').splitlines() if source.is_file() else []
        if not lines:return {'saved':False,'message':'请先保存一条反馈'}
        filename='PearCy反馈_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'.md'
        selected=self._window.create_file_dialog(webview.FileDialog.SAVE,save_filename=filename,file_types=('Markdown (*.md)',))
        if not selected:return {'saved':False,'message':'已取消导出'}
        destination=Path(selected[0] if isinstance(selected,(tuple,list)) else selected)
        parts=['# PearCy 工具台反馈\n']
        for line in lines:
            try:entry=json.loads(line)
            except ValueError:continue
            parts.append('## '+entry['time']+' · '+entry['category']+'\n\n版本：'+entry['version']+'\n\n'+entry['text']+'\n')
        destination.write_text('\n'.join(parts),encoding='utf-8-sig')
        return {'saved':True,'message':'已导出反馈文件，发到本次对话即可继续修改'}

    def pick_media_files(self):
        import webview
        if '--acceptance-plan' in sys.argv:webview.settings['REMOTE_DEBUGGING_PORT']=58190
        selected=self._window.create_file_dialog(webview.FileDialog.OPEN,allow_multiple=True,file_types=('媒体文件 (*.mp4;*.mov;*.mkv;*.webm;*.png;*.jpg;*.jpeg;*.webp;*.gif;*.bmp;*.wav;*.mp3;*.flac;*.ogg)','所有文件 (*.*)'))
        if not selected:return []
        return list(selected) if isinstance(selected,(list,tuple)) else [selected]

    def connect_feishu(self):
        import webview
        if '--acceptance-plan' in sys.argv:webview.settings['REMOTE_DEBUGGING_PORT']=58190
        from intake.feishu_auth import configure
        selected=self._window.create_file_dialog(webview.FileDialog.OPEN,allow_multiple=False,file_types=('本机登录态文件 (*.txt)','所有文件 (*.*)'))
        if not selected:return {'configured':False,'message':'已取消选择'}
        path=selected[0] if isinstance(selected,(list,tuple)) else selected
        configure(path)
        return {'configured':True,'message':'已连接本机飞书登录态文件，正在重试缺失素材。有效性以实际下载结果为准。'}

    def _bind_drop_events(self):
        if self._frame:self._frame.enable_drag_regions()
        from webview.dom import DOMEventHandler
        def dropped(event):
            files=event.get('dataTransfer',{}).get('files',[])
            paths=[file['pywebviewFullPath'] for file in files if file.get('pywebviewFullPath')]
            self._window.run_js('window.R2VImport && window.R2VImport.receiveDrop('+json.dumps({'stamp':event.get('timeStamp'),'paths':paths})+')')
        self._drop_handler=DOMEventHandler(dropped,prevent_default=True)
        self._window.dom.document.events.drop+=self._drop_handler


def main():
    if len(sys.argv)>2 and sys.argv[1]=='--download-worker':
        from intake.download_worker import main as transfer
        transfer(sys.argv[2]);return
    if len(sys.argv)>2 and sys.argv[1]=='--backend':
        backend(sys.argv[2]);return
    folder=data_dir()
    logging.basicConfig(filename=folder/'client.log',level=logging.INFO,encoding='utf-8',format='%(asctime)s %(levelname)s %(message)s')
    endpoint=folder/('session-'+secrets.token_hex(12)+'.json')
    if getattr(sys,'frozen',False):command=[sys.executable,'--backend',str(endpoint)]
    else:command=[sys.executable,str(Path(__file__).resolve()),'--backend',str(endpoint)]
    child=subprocess.Popen(command,creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
    try:
        # 启动时可能弹出「恢复上次批次」的确认框，用户思考的时间不能算作启动失败。
        # 只要后台进程还活着就继续等（上限 5 分钟）；后台真的退出才报错。
        deadline=time.monotonic()+300
        while not endpoint.is_file():
            if child.poll() is not None:raise RuntimeError('后台未能启动，请查看启动错误记录')
            if time.monotonic()>deadline:raise RuntimeError('后台启动超时（等待 5 分钟仍未就绪）')
            time.sleep(.1)
        url=json.loads(endpoint.read_text(encoding='utf-8'))['url']
        import webview
        if '--acceptance-plan' in sys.argv:webview.settings['REMOTE_DEBUGGING_PORT']=58190
        if IS_WIN:
            from native_frame import configure_webview_drag
            configure_webview_drag()
        bridge=ClientApi()
        window=webview.create_window('PearCy 工具台 '+VERSION,url,js_api=bridge,
            width=1440,height=950,min_size=(480,420),resizable=True,
            frameless=IS_WIN,easy_drag=False,shadow=IS_WIN,text_select=True,
            background_color='#f3f5f8')
        bridge._window=window
        window.events.shown+=bridge._install_native_frame
        window.events.loaded+=bridge._bind_drop_events
        def closing():
            if bridge._allow_close:return True
            def ask_to_close():
                try:window.run_js('if(window.R2VClient){window.R2VClient.requestClose()}else{window.pywebview.api.finish_close()}')
                except Exception:logging.exception('Close bridge failed')
            # The native closing event runs on the UI thread. Script completion
            # also needs that thread; dispatch first, then immediately cancel
            # this close. The JS save flow re-enters with _allow_close=True.
            threading.Thread(target=ask_to_close,daemon=True).start()
            return False
        def maximized():bridge._maximized=True
        def restored():bridge._maximized=False
        window.events.closing+=closing
        window.events.maximized+=maximized
        window.events.restored+=restored
        def watch_backend():
            child.wait()
            bridge._allow_close=True
            try:window.destroy()
            except Exception:pass
        threading.Thread(target=watch_backend,daemon=True).start()
        start_options={'private_mode':False,'storage_path':str(folder/'webview')}
        if IS_WIN:
            start_options.update(gui='edgechromium',icon=str(Path(__file__).with_name('app.ico')))
        elif IS_MAC:
            mac_icon=Path(__file__).with_name('app.icns')
            if mac_icon.is_file():start_options['icon']=str(mac_icon)
        if '--acceptance-plan' in sys.argv:
            plan_path=Path(sys.argv[sys.argv.index('--acceptance-plan')+1])
            def acceptance():
                results=[]
                window.set_title('PearCy 工具台 ' + VERSION + ' · 隔离验收')
                try:
                    time.sleep(3)
                    for step in json.loads(plan_path.read_text(encoding='utf-8')):
                        if step.get('size'):window.resize(*step['size']);time.sleep(.4)
                        script="window.__acceptance=null;(async()=>{"+step['js']+"})().then(v=>window.__acceptance={ok:true,value:v},e=>window.__acceptance={ok:false,error:String(e.stack)})"
                        window.evaluate_js(script)
                        value=None
                        for _ in range(300):
                            value=window.evaluate_js('window.__acceptance')
                            if value is not None:break
                            time.sleep(.1)
                        results.append({'name':step['name'],'result':value})
                        Path(str(plan_path)+'.results').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
                        if step.get('pause'):
                            signal=Path(str(plan_path)+'.continue')
                            for _ in range(600):
                                if signal.exists():signal.unlink();break
                                time.sleep(.2)
                        if not value or not value.get('ok'):break
                except Exception:
                    results.append({'error':traceback.format_exc()})
                    Path(str(plan_path)+'.results').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
                finally:
                    bridge._allow_close=True;window.destroy()
            start_options['func']=acceptance
        webview.start(**start_options)
    finally:
        if child.poll() is None:
            child.terminate()
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:child.kill()
        endpoint.unlink(missing_ok=True)


if __name__=='__main__':
    try:main()
    except Exception:
        detail=traceback.format_exc()
        try:
            log_path=data_dir()/'启动错误.log'
            log_path.write_text(detail,encoding='utf-8')
            message='启动未完成。错误记录：\n'+str(log_path)+'\n\n'+str(sys.exc_info()[1])
        except Exception:message=detail[-1500:]
        if IS_WIN:
            try:ctypes.windll.user32.MessageBoxW(None,message,'PearCy 工具台',0x10)
            except Exception:pass
        else:
            print(message,file=sys.stderr)
            if IS_MAC:
                one_line=' '.join(message.split())[:600]
                subprocess.run(['osascript','-e','display alert "PearCy 工具台" message '+json.dumps(one_line)],check=False)
