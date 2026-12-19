"""交互与后台任务调度。Tk 控件只由主线程访问。"""
from collections import deque
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
import webbrowser

from . import identity, parser, preview
from .review_ui import ReviewMixin
from .model import (ROLE_IMAGE, ROLE_VIDEO, ROLE_AUDIO, ROLE_TARGET, ROLE_TAGS,
                    ST_PENDING, ST_FAILED, ST_MISSING, ST_DOWNLOADED,
                    ST_IDENTIFIED, ST_DECODED, ST_REUSED)

OK = (ST_DOWNLOADED, ST_IDENTIFIED, ST_DECODED, ST_REUSED)
ORDER = (ROLE_IMAGE, ROLE_VIDEO, ROLE_AUDIO, ROLE_TARGET)
ACCENT = '#445bc4'
LABELS = {ST_PENDING:'待下载', ST_FAILED:'失败', ST_MISSING:'文件缺失',
          ST_DOWNLOADED:'已下载', ST_IDENTIFIED:'已下载', ST_DECODED:'已下载', ST_REUSED:'已下载'}


class InteractionMixin(ReviewMixin):
    def _build_header(self):
        self._parse_queue = deque()
        self._parse_running = False
        self._parse_seen = None
        self._paste_sig = None
        self._paste_watch_job = None
        self._ingest_job = None
        self._media_pending = set()
        self._media_cache = {}
        self._preview_source = None
        self._preview_resize_job = None
        self._gallery_generation = 0
        self._preview_generation = 0
        style = ttk.Style(self.root)
        if 'clam' in style.theme_names():style.theme_use('clam')
        style.configure('.',background='#f3f4f7',foreground='#25324b',font=(self.ui_family,10))
        style.configure('TButton',padding=(11,6),relief='flat',borderwidth=1,background='white',bordercolor='#e0e5ef',focuscolor='#bcc6ef')
        style.map('TButton',background=[('disabled','#f0f2f6'),('pressed','#dce3fc'),('active','#edf0fc')],foreground=[('disabled','#a0a7b7')],bordercolor=[('active','#a7b5eb')])
        style.configure('TMenubutton',padding=(10,6),relief='flat',borderwidth=1,background='white',bordercolor='#e0e5ef')
        style.map('TMenubutton',background=[('active','#edf0fc')])
        style.configure('TEntry',padding=5,fieldbackground='white',bordercolor='#dfe4ed',insertcolor='#25324b')
        style.configure('TCombobox',padding=5,fieldbackground='white',bordercolor='#dfe4ed')
        style.configure('Treeview.Heading',background='#edf0f6',foreground='#66728a',relief='flat',padding=(6,8))
        style.map('Treeview.Heading',background=[('active','#e4e9f6')])
        style.configure('TNotebook',background='#f3f4f7',borderwidth=0)
        style.configure('TNotebook.Tab',padding=(14,7),background='#e9edf5',foreground='#6a7790',borderwidth=0)
        style.map('TNotebook.Tab',background=[('selected','white'),('active','#f4f6fb')],foreground=[('selected','#445bc4')])
        style.configure('Primary.TButton',background=ACCENT,foreground='white',bordercolor=ACCENT,padding=(12,7))
        style.map('Primary.TButton',background=[('disabled','#c4cbea'),('pressed','#3045a3'),('active','#354bb2')],foreground=[('disabled','#f2f4fc')])
        style.configure('Treeview',background='white',fieldbackground='white',rowheight=32,borderwidth=0)
        style.map('Treeview',background=[('selected','#e8edff')],foreground=[('selected','#273b82')])
        style.configure('Horizontal.TProgressbar',background='#445bc4',troughcolor='#e5eaf4',borderwidth=0,thickness=5)
        style.configure('TPanedwindow',background='#e4e8f0',sashwidth=7)
        self.root.configure(background='#f3f4f7')
        head = ttk.Frame(self.root, padding=(12, 8, 12, 5))
        self._header=head
        head.pack(fill=tk.X)
        self.review_btn=ttk.Button(head,text='打开核对工作台 ↗',style='Primary.TButton',command=self._open_review)
        self.review_btn.pack(side=tk.RIGHT,padx=(8,0))
        ttk.Label(head, text='PearCy 工具台', font=(self.ui_family, 15, 'bold')).pack(side=tk.LEFT)
        self.list_toggle = ttk.Button(head, text='目录', width=5, command=self._toggle_list)
        self.list_toggle.pack(side=tk.LEFT, padx=10)
        self.settings_btn = ttk.Button(head, text='设置', width=5, command=self._open_settings)
        self.settings_btn.pack(side=tk.RIGHT)
        self.mode_var = tk.StringVar(value=self.config.get('mode', '普通'))
        self.mode_combo = ttk.Combobox(head, textvariable=self.mode_var, state='readonly',
                                       width=7, values=['普通', '回扫'])
        self.mode_combo.pack(side=tk.RIGHT, padx=8)
        self.mode_combo.bind('<<ComboboxSelected>>', lambda e:self._on_mode_change())

    def _build_input(self):
        wrap = self._input_frame
        self._input_wrap = wrap
        bar = ttk.Frame(wrap)
        bar.pack(fill=tk.X)
        ttk.Label(bar, text='粘贴任务', font=(self.ui_family, 10, 'bold')).pack(side=tk.LEFT)
        self.paste_hint = ttk.Label(bar, text='整行粘贴 · 自动追加 · 已下载内容保留', foreground='#657b7b')
        self.paste_hint.pack(side=tk.LEFT, padx=10)
        self._input_menu = tk.Menu(self.root, tearoff=0)
        self._input_menu.add_command(label='粘贴', command=lambda:self.paste.event_generate('<<Paste>>'))
        self._input_menu.add_command(label='清空输入', command=self._clear_paste)
        self._input_menu.add_command(label='用粘贴内容更新选中题', command=self._update_selected_task,
                                     state=tk.DISABLED)
        self._input_menu.add_separator()
        self._input_menu.add_command(label='从文本文件导入…', command=self._import_file)
        self._input_menu.add_command(label='查看识别详情', command=self._show_input_details)
        ttk.Button(bar,text='清空本次输入',command=self._clear_paste).pack(side=tk.RIGHT)
        box = ttk.Frame(wrap)
        self._paste_box = box
        box.pack(fill=tk.X, pady=(3, 4))
        self.paste = tk.Text(box, height=2, wrap=tk.WORD, undo=True, padx=8, pady=5,
                             relief=tk.SOLID, borderwidth=1, background='white')
        scroll = ttk.Scrollbar(box, command=self.paste.yview)
        self.paste.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.paste.pack(fill=tk.BOTH, expand=True)
        # Modified covers context-menu paste and inserted text. Paste is a fallback,
        # not a platform key override: the standard Tk insert operation still runs.
        self.paste.bind('<<Paste>>', self._queue_ingest)
        self.paste.bind('<<Modified>>', self._on_paste_modified)
        self.paste.bind('<Control-Return>', lambda e:self._apply_paste())
        self._bind_context(self.paste, self._popup_input)
        self.paste.edit_modified(False)
        self._paste_watch_job = self.root.after(650, self._watch_paste)

        opt = ttk.Frame(wrap)
        opt.pack(fill=tk.X)
        ttk.Label(opt, text='行号').pack(side=tk.LEFT)
        self.rows_entry = ttk.Entry(opt, width=12)
        self.rows_entry.pack(side=tk.LEFT, padx=(6, 5))
        self.rows_entry.bind('<Return>', lambda e:self._apply_batch_rows())
        self._rows_hint = ttk.Label(opt, text='回车填入未绑题', foreground='#657b7b')
        self._rows_hint.pack(side=tk.LEFT)
        self.start_btn = ttk.Button(opt, text='开始抓取', width=10,
                                    style='Primary.TButton', command=self._primary_intake)
        self.start_btn.pack(side=tk.RIGHT)
        self._batch_menu = tk.Menu(self.root, tearoff=0)
        self._batch_menu.add_command(label='补下失败或缺失项', command=self._retry_failed)
        self._batch_menu.add_command(label='重新检查本地文件', command=self._refresh_files)
        self._batch_menu.add_command(label='打开本批文件夹', command=self._open_batch_dir)
        self._batch_menu.add_command(label='打开已有批次…', command=self._open_existing_batch)
        self._batch_menu.add_separator()
        self._batch_menu.add_command(label='选择输出目录…', command=self._choose_dir)
        self._batch_more = ttk.Menubutton(opt, text='更多', width=5, menu=self._batch_menu)
        self._batch_more.pack(side=tk.RIGHT, padx=6)
        # A readonly path is also the picker: a second directory button is unnecessary.
        self.out_entry = ttk.Entry(opt, width=1, state='readonly', cursor='hand2')
        self.out_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10, 4))
        self.out_entry.bind('<Button-1>', lambda e:self._choose_dir())
        self._set_out_path(self.config.get('output_root', ''))
        self.info = tk.Text(wrap, height=1, wrap=tk.WORD, relief=tk.FLAT,
                            background='#f3f4f7', borderwidth=0, state=tk.DISABLED)
        # Keep detailed diagnostics available from the input context menu instead
        # of spending a permanent row on parser implementation notes.
        self._build_settings_window()

    def _bind_context(self, widget, callback):
        widget.bind('<Button-3>', callback)
        if sys.platform == 'darwin':
            widget.bind('<Button-2>', callback)
            widget.bind('<Control-Button-1>', callback)

    def _popup_input(self, event):
        self._popup(self._input_menu, event)
        return 'break'

    def _show_input_details(self):
        win=tk.Toplevel(self.root)
        win.title('本次识别详情')
        win.geometry('680x330')
        tb=tk.Text(win,wrap=tk.WORD,padx=12,pady=10)
        tb.pack(fill=tk.BOTH,expand=True)
        tb.insert('1.0',self.info.get('1.0','end-1c') or '尚无识别提示。')
        tb.configure(state=tk.DISABLED)

    def _popup(self, menu, event):
        old = getattr(self, '_open_context_menu', None)
        if old is not None and old is not menu and old is not self._input_menu:
            try: old.destroy()
            except tk.TclError: pass
        self._open_context_menu = menu
        try: menu.tk_popup(event.x_root, event.y_root)
        finally: menu.grab_release()

    def _on_paste_modified(self, _event=None):
        if self.paste.edit_modified():
            self.paste.edit_modified(False)
            self._queue_ingest()

    def _queue_ingest(self, _event=None):
        if not self._alive:
            return
        if self._ingest_job:
            self.root.after_cancel(self._ingest_job)
        self._ingest_job = self.root.after(260, self._run_queued_ingest)

    def _run_queued_ingest(self):
        self._ingest_job = None
        self._auto_ingest()

    def _watch_paste(self):
        self._paste_watch_job = None
        if not self._alive:
            return
        try:
            text = self.paste.get('1.0', 'end-1c')
            sig = (len(text), hash(text)) if text.strip() else None
            if sig != self._paste_sig:
                self._paste_sig = sig
                self._queue_ingest()
            self._paste_watch_job = self.root.after(650, self._watch_paste)
        except tk.TclError:
            pass

    def _ingest(self, auto=False, target_key=None, semantic_columns=None):
        text = self.paste.get('1.0', 'end-1c')
        self._paste_sig = (len(text), hash(text)) if text.strip() else None
        if not text.strip():
            self._parse_seen = None
            if not auto: self._set_status('请先粘贴任务。')
            return
        mode = 'rescan' if self.mode_var.get() == '回扫' else 'normal'
        col = self.cap_entry.get().strip() if mode == 'rescan' else ''
        try:
            caption_col = int(col)-1 if col else None
            if caption_col is not None and caption_col < 0: raise ValueError()
        except ValueError:
            self._set_info(['caption列请填正整数，从样本ID列起算为第1列。'])
            return
        options = (mode, caption_col, self._selected_layout_key(),
                   json.dumps(semantic_columns, sort_keys=True, ensure_ascii=False)
                   if semantic_columns else '')
        key = (text, options, target_key)
        if key == self._parse_seen and auto:
            return
        if any(j['key'] == key for j in self._parse_queue):
            return
        if getattr(self, '_active_parse_key', None) == key:
            return
        self._parse_seen = key
        self._parse_queue.append({'key':key, 'text':text, 'mode':mode,
                                  'caption_col':caption_col, 'layout':options[2],
                                  'semantic_columns':semantic_columns,
                                  'target_key':target_key})
        self._start_parse_job()

    def _start_parse_job(self):
        if self._parse_running or not self._parse_queue or not self._alive:
            return
        job = self._parse_queue.popleft()
        self._parse_running = True
        self._active_parse_key = job['key']
        self._set_status('正在识别任务，可继续粘贴或查看其他题。')
        def work():
            try:
                parsed, notes = parser.parse_table_text(job['text'], source_name='粘贴输入',
                    layout=job['layout'], mode=job['mode'], caption_col=job['caption_col'],
                    semantic_columns=job.get('semantic_columns'))
                event = {'type':'parse_result', 'job':job, 'parsed':parsed, 'notes':notes}
            except Exception as exc:
                event = {'type':'parse_result', 'job':job, 'error':str(exc)}
            if self._alive: self.events.put(event)
        threading.Thread(target=work, daemon=True, name='r2v-parse').start()

    def _complete_ingest(self, event):
        self._parse_running = False
        self._active_parse_key = None
        self._review_ingest_result = None
        job = event['job']
        if event.get('error'):
            self._set_status('未识别，请修改粘贴内容后再试。', '#a2453b')
            self._set_info([event['error']])
        else:
            parsed, notes = event['parsed'], event['notes']
            target = next((t for t in self.tasks if identity.task_key(t)==job['target_key']), None)
            if job['target_key']:
                if target is None:
                    self._set_info(['原选中任务已不存在，本次未覆盖其他题。'])
                elif len(parsed) != 1:
                    self._set_info(['更新单题需要恰好一条任务，本次没有修改。'])
                else:
                    self._update_task_from_parsed(target, parsed, notes)
            else:
                before = len(self.tasks)
                self.tasks, actions = parser.merge_into(self.tasks, parsed, job['mode'])
                if self.state is not None:
                    for t in self.tasks: self.state.register_task(t)
                    restored_keys={a['task_key'] for a in actions if a['action']=='restored'}
                    for t in self.tasks:
                        if identity.task_key(t) not in restored_keys:continue
                        for asset in t['assets']:
                            if (self.state.get_asset_record(t,asset) or {}).get('library_skip'):
                                self.state.update_asset_record(t,asset,{'library_skip':False,'skip_download':False,'error':'已恢复，可重试下载'})
                self._apply_batch_rows(auto=True)
                from .task_library import persist
                persist(self)
                self._rebuild_list()
                self._set_info([a['message'] for a in actions] + notes)
                added=len(self.tasks)-before
                restored=sum(a['action']=='restored' for a in actions)
                reused=sum(a['action']=='duplicate' for a in actions)
                visible=sum(t.get('task_status','active')=='active' for t in self.tasks)
                parts=[]
                if added:parts.append('新增 %d 题'%added)
                if restored:parts.append('恢复 %d 题'%restored)
                if reused:parts.append('已存在 %d 题'%reused)
                parts.append('列表共 %d 题'%visible)
                message='，'.join(parts)+'。'
                if any(t.get('intake_note') for t in parsed):message+='纯文本已恢复，请核对素材对应关系。'
                affected=[a['task_key'] for a in actions if a['action'] in ('added','restored')]
                if not affected:affected=[a['task_key'] for a in actions if a['action']=='duplicate']
                self._review_ingest_result={'added':added,'restored':restored,'reused':reused,'visible':visible,
                                            'task_ids':affected,'message':message}
                self._set_status(message)
            # Do not steal focus back from a row editor/another task after async work.
            if self.root.focus_get() == self.paste:
                self._restore_paste_focus()
        self._start_parse_job()

    def _update_selected_task(self):
        target = self._selected_task()
        if target is None:
            self._set_status('先选择要更新的题，再从输入操作中更新。')
            return
        self._ingest(auto=False, target_key=identity.task_key(target))

    def _on_vpaned_configure(self, _event=None):
        if self._vpaned.winfo_height() < 200:
            return
        # A percentage clipped the input controls at 1024x640. Reserve their
        # measured natural height instead, and preserve the workspace below.
        wanted = self._input_frame.winfo_reqheight() + 4
        current = self._vpaned.sashpos(0)
        if not getattr(self, '_vpaned_sash_done', False) or current < wanted:
            self._vpaned.sashpos(0, wanted)
            self._vpaned_sash_done = True

    def _on_right_configure(self, _event=None):
        height = self._right.winfo_height()
        if height < 200: return
        current = self._right.sashpos(0)
        if not getattr(self, '_right_sash_done', False):
            self._right.sashpos(0, int(height*.52))
            self._right_sash_done = True
        elif current > height-190:
            self._right.sashpos(0, max(140,height-190))

    def _on_mid_configure(self,_event=None):
        width=self._mid.winfo_width()
        if width<500 or self._left_collapsed: return
        if not getattr(self,'_sash_done',False):
            self._mid.sashpos(0,min(350,int(width*.34)))
            self._sash_done=True
        elif width!=getattr(self,'_last_mid_width',width):
            self._mid.sashpos(0,max(320,min(400,self._mid.sashpos(0))))
        self._last_mid_width=width

    def _toggle_list(self):
        if self._left_collapsed:
            self._mid.insert(0, self._left, weight=2)
            self._mid.sashpos(0, min(340, int(self._mid.winfo_width()*.34)))
        else:
            self._mid.forget(self._left)
        self._left_collapsed = not self._left_collapsed
        self.list_toggle.configure(text='显示目录' if self._left_collapsed else '目录')

    def _build_material(self, parent):
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(1, weight=1)
        parent.rowconfigure(3, minsize=82)
        materialbar=ttk.Frame(parent,padding=(0,3,0,6))
        materialbar.grid(row=0,column=0,sticky='ew')
        self.material_title=ttk.Label(materialbar,text='素材 · 点选查看，拖动多选',foreground='#65718a')
        self.material_title.pack(side=tk.LEFT)
        self.material_copy_btn=ttk.Button(materialbar,text='复制本题素材',command=self._copy_current_materials,state=tk.DISABLED)
        self.material_copy_btn.pack(side=tk.RIGHT)
        self.preview = tk.Label(parent, text='选择一道任务查看素材', width=1, height=1,
                               background='#e8ecf3', foreground='#65738c', borderwidth=0)
        self.preview.grid(row=1, column=0, sticky='nsew')
        self.preview.bind('<Configure>', self._queue_preview_resize)
        self.preview.bind('<Double-Button-1>', lambda e:self._enlarge_current())
        self._bind_context(self.preview, self._preview_menu)
        self._ctrl = ttk.Frame(parent)
        self.play_btn = ttk.Button(self._ctrl, text='播放 / 核对 ↗', width=13, command=self._video_toggle,
                                   state=tk.DISABLED)
        self.play_btn.pack(side=tk.LEFT)
        self.seek = ttk.Scale(self._ctrl, from_=0, to=100, orient=tk.HORIZONTAL,
                              command=self._video_seek)
        self.seek.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        self.time_label = ttk.Label(self._ctrl, text='0 / 0s', foreground='#607775')
        self.time_label.pack(side=tk.RIGHT)
        self._ctrl.grid(row=2, column=0, sticky='ew')
        self._ctrl.grid_remove()
        wrap = ttk.Frame(parent)
        wrap.grid(row=3, column=0, sticky='nsew', pady=(3, 0))
        wrap.columnconfigure(0, weight=1)
        self.cards_canvas = tk.Canvas(wrap, height=78, highlightthickness=0,
                                      background='#f3f4f7', borderwidth=0)
        self.cards_canvas.grid(row=0, column=0, sticky='nsew')
        self.cards_scroll_x = ttk.Scrollbar(wrap, orient=tk.HORIZONTAL,
                                            command=self.cards_canvas.xview)
        self.cards_scroll_x.grid(row=1, column=0, sticky='ew')
        self.cards_canvas.configure(xscrollcommand=self.cards_scroll_x.set)
        self._card_widgets = {}
        self._card_boxes = {}
        self._card_assets = {}
        self._card_selected = set()
        self._rubber_rect = None
        self._rubber_origin = None
        self.cards_canvas.bind('<Button-1>', self._rubber_start)
        self.cards_canvas.bind('<B1-Motion>', self._rubber_move)
        self.cards_canvas.bind('<ButtonRelease-1>', self._rubber_end)
        self.cards_canvas.bind('<Double-Button-1>', lambda e:self._enlarge_current())
        self.cards_canvas.bind('<MouseWheel>', self._gallery_wheel)
        self.cards_canvas.bind('<Button-4>', lambda e:self.cards_canvas.xview_scroll(-1,'units'))
        self.cards_canvas.bind('<Button-5>', lambda e:self.cards_canvas.xview_scroll(1,'units'))
        self._bind_context(self.cards_canvas, self._gallery_menu)
        self.cards_canvas.configure(takefocus=True)

    def _tag(self, asset):
        return '<目标视频>' if asset['role']==ROLE_TARGET else '<%s%d>' % (ROLE_TAGS[asset['role']],asset['index'])

    def _fill_cards(self, task):
        self._gallery_generation += 1
        generation = self._gallery_generation
        cv = self.cards_canvas
        old_view = cv.xview()[0]
        cv.delete('all')
        self._card_widgets, self._card_boxes, self._card_assets = {}, {}, {}
        self._card_photos = {}
        self._rubber_origin = self._rubber_rect = None
        if not task:
            self._card_selected.clear()
            self._refresh_material_copy()
            return
        newtask=identity.task_key(task)!=getattr(self,'_gallery_task_id',None)
        self._gallery_task_id=identity.task_key(task)
        ordered = sorted(task['assets'], key=lambda a:(ORDER.index(a['role']), a['index']))
        images = []
        for i, asset in enumerate(ordered):
            key = (asset['role'],asset['index'])
            x = 4+i*100
            box = (x,3,x+94,76)
            rect = cv.create_rectangle(*box, fill='white', outline='#cddbd6', width=1)
            self._card_widgets[key] = rect
            self._card_boxes[key] = box
            self._card_assets[key] = asset
            state = self.state.real_status(task,asset) if self.state else ST_PENDING
            icon = {ROLE_IMAGE:'图片', ROLE_VIDEO:'参考视频', ROLE_AUDIO:'音频', ROLE_TARGET:'目标视频'}[asset['role']]
            cv.create_text(x+47,24,text=icon,fill='#597371',font=(self.ui_family,9),tags=('icon%d'%i,))
            cv.create_text(x+47,50,text=self._tag(asset),fill='#244a43',font=(self.ui_family,8))
            cv.create_text(x+47,65,text=LABELS.get(state,state),fill=ACCENT if state in OK else '#9d6241',font=(self.ui_family,8))
            full = self._asset_full_path(task,asset) if self.state else None
            if asset['role']==ROLE_IMAGE and state in OK and full:
                images.append((key,full,x,'icon%d'%i))
        cv.configure(scrollregion=(0,0,max(1,len(ordered)*100+4),78),xscrollincrement=30)
        cv.xview_moveto(old_view)
        if newtask:self._card_selected=set(self._card_boxes)
        self._card_selected.intersection_update(self._card_boxes)
        self._refresh_card_highlight()
        if images:
            def thumbs():
                for key, full, x, tag in images:
                    if not self._alive or generation != self._gallery_generation: break
                    im = self._image_cache.get_thumb(full,max_px=74)
                    if im is not None:
                        im=im.copy()
                        im.thumbnail((74,32))
                    if self._alive: self.events.put({'type':'thumb_ready','generation':generation,
                        'key':key,'image':im,'x':x,'tag':tag})
            threading.Thread(target=thumbs,daemon=True,name='r2v-thumbnails').start()

    def _gallery_wheel(self,event):
        step = -1 if event.delta>0 else 1
        self.cards_canvas.xview_scroll(step,'units')
        return 'break'

    def _hit_card(self,x,y):
        return next((key for key,(x0,y0,x1,y1) in self._card_boxes.items()
                     if x0<=x<=x1 and y0<=y<=y1),None)

    def _rubber_start(self,event):
        cv = self.cards_canvas
        cv.focus_set()
        x,y = cv.canvasx(event.x), cv.canvasy(event.y)
        self._rubber_origin = (x,y)
        self._rubber_press_key = self._hit_card(x,y)
        self._rubber_dragged = False
        self._rubber_add = bool(event.state & 0x0001)
        self._selection_before_drag = set(self._card_selected) if self._rubber_add else set()

    def _rubber_move(self,event):
        if self._rubber_origin is None: return
        cv = self.cards_canvas
        x0,y0 = self._rubber_origin
        x1,y1 = cv.canvasx(event.x),cv.canvasy(event.y)
        if abs(x1-x0)+abs(y1-y0)<5 and not self._rubber_dragged: return
        self._rubber_dragged = True
        if event.x>cv.winfo_width()-12: cv.xview_scroll(1,'units')
        elif event.x<12: cv.xview_scroll(-1,'units')
        if self._rubber_rect: cv.delete(self._rubber_rect)
        self._rubber_rect = cv.create_rectangle(x0,y0,x1,y1,outline=ACCENT,width=2,dash=(4,2))
        selected = {key for key,(a,b,c,d) in self._card_boxes.items()
                    if c>=min(x0,x1) and a<=max(x0,x1) and d>=min(y0,y1) and b<=max(y0,y1)}
        self._card_selected = self._selection_before_drag | selected
        self._refresh_card_highlight()

    def _rubber_end(self,event):
        cv = self.cards_canvas
        if self._rubber_origin is None: return
        if self._rubber_rect: cv.delete(self._rubber_rect)
        if not self._rubber_dragged:
            key = self._rubber_press_key
            if self._rubber_add and key:
                self._card_selected.symmetric_difference_update({key})
            else:
                self._card_selected = {key} if key else set()
            if key:
                self._focus_asset(self._selected_task(),self._card_assets[key])
        self._rubber_origin = self._rubber_rect = None
        self._refresh_card_highlight()
        if self._rubber_dragged:
            self._set_status('已选 %d 个素材，右键复制或定位。' % len(self._card_selected))

    def _refresh_card_highlight(self):
        for key,rect in self._card_widgets.items():
            self.cards_canvas.itemconfigure(rect,fill='#edf0ff' if key in self._card_selected else 'white',
                outline=ACCENT if key in self._card_selected else '#dce2ef',
                width=2 if key in self._card_selected else 1)

        self._refresh_material_copy()

    def _refresh_material_copy(self):
        if not hasattr(self,'material_copy_btn'):return
        assets=self._selected_assets()
        task=self._selected_task()
        paths=self._existing_paths(task,assets) if task and self.state else []
        self.material_copy_btn.configure(text='复制素材 · %d'%len(assets) if assets else '请选择素材',state=tk.NORMAL if assets and len(paths)==len(assets) else tk.DISABLED)

    def _copy_current_materials(self):
        task=self._selected_task()
        if task:self._copy_asset_files(task,self._selected_assets())

    def _clear_card_selection(self):
        self._card_selected.clear()
        self._refresh_card_highlight()

    def _selected_assets(self):
        return [self._card_assets[k] for k in self._card_assets if k in self._card_selected]

    def _gallery_menu(self,event):
        cv = self.cards_canvas
        key = self._hit_card(cv.canvasx(event.x),cv.canvasy(event.y))
        if key and key not in self._card_selected:
            self._card_selected={key}
            self._refresh_card_highlight()
        task = self._selected_task()
        if not task: return 'break'
        if not self._card_selected:
            self._card_selected=set(self._card_assets)
            self._refresh_card_highlight()
        asset = self._card_assets.get(key) if key else next(iter(self._selected_assets()),None)
        if asset: self._show_asset_menu(event,task,asset)
        return 'break'

    def _build_asset_menu(self,task,asset):
        multi = len(self._card_selected)>1
        selected = self._selected_assets() if multi else [asset]
        menu=tk.Menu(self.root,tearoff=0)
        menu.add_command(label='复制%s素材文件' % ('所选 %d 个'%len(selected) if multi else ''),
                         command=lambda:self._copy_asset_files(task,selected))
        menu.add_command(label='复制本地路径',command=lambda:self._copy_paths_for(task,selected))
        menu.add_command(label='复制素材编号',command=lambda:self._copy_text('、'.join(self._tag(a) for a in selected)))
        menu.add_separator()
        if not multi:
            menu.add_command(label='放大查看' if asset['role']==ROLE_IMAGE else '系统播放',
                              command=lambda:self._enlarge_asset(task,asset))
            menu.add_command(label='在文件夹中定位',command=lambda:self._locate_asset(task,asset))
            if asset.get('url'):
                menu.add_command(label='打开原链接',command=lambda:webbrowser.open(asset['url']))
            menu.add_command(label='重新下载此项',command=lambda:self._redownload_asset(task,asset),
                              state=tk.DISABLED if not self.worker_done else tk.NORMAL)
        else:
            menu.add_command(label='打开本题素材文件夹',command=self._locate_current)
        menu.add_separator()
        menu.add_command(label='全选本题素材',command=self._select_all_cards)
        menu.add_command(label='取消选择',command=self._clear_card_selection)
        return menu

    def _show_asset_menu(self,event,task,asset):
        self._popup(self._build_asset_menu(task,asset),event)

    def _preview_menu(self,event):
        pair = self._focus_asset_pair
        if pair:
            key=(pair[1]['role'],pair[1]['index'])
            self._card_selected={key}
            self._refresh_card_highlight()
            self._show_asset_menu(event,*pair)
        return 'break'

    def _select_all_cards(self):
        self._card_selected=set(self._card_assets)
        self._refresh_card_highlight()

    def _existing_paths(self,task,assets):
        return [p for a in assets for p in [self._asset_full_path(task,a)] if p and os.path.isfile(p)]

    def _copy_paths_for(self,task,assets):
        files=self._existing_paths(task,assets)
        if files: self._copy_text('\n'.join(files))
        else: self._set_status('所选素材尚无本地文件，请先收取。')

    def _copy_asset_files(self,task,assets):
        from .file_clipboard import copy_files
        files=self._existing_paths(task,assets)
        if not files or len(files)!=len(assets):
            self._set_status('未复制：所选素材还有未下载或已缺失项，请完成抓取后重试。','#ae4054')
            return False
        try:
            copy_files(self.root,files)
            self._set_status('已复制 %d 个素材文件，可粘贴到支持文件粘贴的应用。%s' %
                             (len(files),''))
            return True
        except Exception as exc:
            self._set_status('文件复制未完成：%s。可右键定位文件后重试。' % exc,'#a2453b')
            return False

    def _build_text_tabs(self,parent):
        self.copy_send_btn=ttk.Button(self._header,text='复制当前原文',width=12,
                                      command=self._copy_current_tab,state=tk.DISABLED)
        self.copy_send_btn.pack(side=tk.RIGHT,padx=8)
        self.nb=ttk.Notebook(parent)
        self.nb.pack(fill=tk.BOTH,expand=True)
        self._tabs={}
        for key,title in [('instruction','原始指令'),('annotation','机标'),('caption','已有caption（待复核）')]:
            frame=ttk.Frame(self.nb)
            search=ttk.Frame(frame)
            ent=ttk.Entry(search,width=18)
            ent.pack(side=tk.LEFT,fill=tk.X,expand=True,padx=(0,4))
            tb=tk.Text(frame,wrap=tk.WORD,state=tk.DISABLED,relief=tk.FLAT,
                       padx=8,pady=6,background='white',undo=False)
            sb=ttk.Scrollbar(frame,command=tb.yview)
            tb.configure(yscrollcommand=sb.set)
            sb.pack(side=tk.RIGHT,fill=tk.Y)
            tb.pack(side=tk.LEFT,fill=tk.BOTH,expand=True)
            ent.bind('<Return>',lambda e,t=tb,q=ent:self._tab_search_next(t,q.get()))
            ttk.Button(search,text='下一处',command=lambda t=tb,q=ent:self._tab_search_next(t,q.get())).pack(side=tk.LEFT)
            ttk.Button(search,text='关闭',command=search.pack_forget).pack(side=tk.LEFT)
            self._bind_context(tb,lambda e,t=tb,k=key:self._text_menu(e,t,k))
            tb.bind('<Control-f>',lambda e,k=key:self._show_search(k))
            tb.bind('<Command-f>',lambda e,k=key:self._show_search(k))
            self.nb.add(frame,text=title)
            self._tabs[key]={'frame':frame,'text':tb,'search':search,'entry':ent}
        self.nb.hide(self._tabs['instruction']['frame'])
        self.nb.bind('<<NotebookTabChanged>>',lambda e:self._on_tab_changed())
        self._refresh_tab_visibility()

    def _show_search(self,key):
        tab=self._tabs[key]
        tab['search'].pack(side=tk.TOP,fill=tk.X,before=tab['text'])
        tab['entry'].focus_set()
        return 'break'

    def _text_menu(self,event,tb,key):
        menu=tk.Menu(self.root,tearoff=0)
        menu.add_command(label='复制选中文字',command=lambda:tb.event_generate('<<Copy>>'),
                          state=tk.NORMAL if tb.tag_ranges(tk.SEL) else tk.DISABLED)
        menu.add_command(label='复制整页原文',command=self._copy_current_tab)
        menu.add_command(label='复制本题给AI（整理版）',command=self._copy_send_text,
                          state=tk.NORMAL if self.state and self.current_batch_dir else tk.DISABLED)
        menu.add_command(label='查找…',command=lambda:self._show_search(key))
        self._popup(menu,event)
        return 'break'

    def _primary_intake(self):
        if self.worker is not None and self.worker.is_alive():
            self._cancel_intake()
        elif self._parse_running or self._parse_queue:
            self._set_status('任务仍在识别，识别完成后即可收取。')
        else:
            self._start_intake()

    def _open_existing_batch(self,path=None):
        from tkinter import filedialog
        from .state import BatchState
        from . import export
        if not self.worker_done or self._parse_running or self._parse_queue:
            self._set_status('当前正在收取或识别，请结束后切换批次。')
            return
        path=path or filedialog.askdirectory(title='选择已有批次目录（含_r2v_batch_state.json）')
        if not path: return
        state=BatchState.load(path)
        if state is None:
            self._set_status('该文件夹中没有可读取的批次记录。','#a2453b')
            return
        if self.state: self.state.save()
        self._stop_video()
        self.state=state
        self._active_media_key=None
        self.current_batch_dir=state.output_root
        self.tasks=state.restore_tasks()
        self._batch_selected.clear()
        self._current_task_key=None
        self._focus_asset_pair=None
        self._scroll_memory.clear()
        self._clear_card_selection()
        if self.logger: self.logger.close()
        self.logger=export.BatchLogger(state.output_root,state.batch_id)
        counts=state.verify_files()
        self._set_out_path(os.path.dirname(state.output_root))
        self.config['output_root']=os.path.dirname(state.output_root)
        # Use the application's existing persistence entry rather than a second
        # configuration file or machine-specific absolute state path.
        import sys
        save=sys.modules[type(self).__module__].save_config
        save(self.config)
        self.total_files=sum(len(t['assets']) for t in self.tasks)
        self.done_files=counts['ok']
        self.progress.configure(maximum=max(1,self.total_files),value=self.done_files)
        self.progress_label.configure(text='%d/%d'%(self.done_files,self.total_files))
        self._rebuild_list()
        rows=self.tree.get_children()
        if rows: self.tree.selection_set(rows[0])
        else:
            self._fill_cards(None)
            self.preview.configure(image='',text='本批暂无任务')
        self._refresh_buttons()
        self._set_status('已打开 %d 题，已下载 %d 项，缺失 %d 项。'%(len(self.tasks),counts['ok'],counts['missing']))

    def _refresh_buttons(self):
        task=self._selected_task()
        ready=bool(self.state and self.current_batch_dir and task)
        self.copy_send_btn.configure(state=tk.NORMAL if task else tk.DISABLED)
        self._input_menu.entryconfigure('用粘贴内容更新选中题',state=tk.NORMAL if task else tk.DISABLED)
        busy=not self.worker_done
        self.start_btn.configure(text='停止抓取' if busy else ('继续抓取' if self.state else '开始抓取'),
                                 state=tk.NORMAL)
        self._batch_menu.entryconfigure('补下失败或缺失项',state=tk.NORMAL if self.state and not busy else tk.DISABLED)
        self._refresh_batch_bar()

    def _refresh_batch_bar(self):
        # Task actions follow the same context-menu interaction as material cards.
        self._refresh_sel_label()
        if getattr(self,'_batch_bar',None):
            self._batch_bar.destroy()
            self._batch_bar=None

    def _task_menu(self,event):
        iid=self.tree.identify_row(event.y)
        if iid: self.tree.selection_set(iid)
        menu=tk.Menu(self.root,tearoff=0)
        menu.add_command(label='复制本题给AI',command=self._copy_send_text)
        menu.add_command(label='打开本题素材文件夹',command=self._locate_current)
        if self._batch_selected:
            menu.add_separator()
            menu.add_command(label='复制所选 %d 题文本'%len(self._batch_selected),command=self._batch_copy)
            menu.add_command(label='收取所选题未完成素材',command=self._batch_retry)
            menu.add_command(label='取消任务多选',command=self._batch_clear)
        self._popup(menu,event)
        return 'break'

    def _show_asset_preview(self,task,asset):
        self._stop_video()
        self._preview_generation += 1
        generation=self._preview_generation
        self._preview_source=None
        self._active_media_key=None
        self._video=None
        self._audio_mode=False
        self._audio_ready=False
        self._ctrl.grid_remove()
        full=self._asset_full_path(task,asset) if self.state else None
        state=self.state.real_status(task,asset) if self.state else ST_PENDING
        if not full or state not in OK or not os.path.isfile(full):
            self.preview.configure(image='',text='%s · %s\n下载后点击查看' %
                                   (self._tag(asset),LABELS.get(state,state)))
            return
        if asset['role'] in (ROLE_VIDEO, ROLE_TARGET, ROLE_AUDIO):
            self.seek.pack_forget()
            self._ctrl.grid(row=2,column=0,sticky='ew')
            self.play_btn.configure(state=tk.NORMAL,text='播放 / 核对 ↗')
            self.time_label.configure(text='原片含声播放 · 滑杆仅核帧')
        if asset['role'] in (ROLE_VIDEO,ROLE_TARGET,ROLE_AUDIO):
            self._active_native_media=(task,asset)
            self.preview.configure(image='',text='%s · 原文件已就绪\n点击“播放 / 核对”打开大画面工作台\n原声播放、拖动进度、并排参考与稿件定位'%self._tag(asset))
            self.time_label.configure(text='无需 ffmpeg · 在核对工作台播放')
            return
        self.preview.configure(image='',text='正在准备 %s，可继续操作…'%self._tag(asset))
        st=os.stat(full)
        key=(os.path.abspath(full),st.st_mtime_ns,st.st_size)
        self._active_media_key=key
        if key in self._media_cache:
            self._display_media(self._media_cache[key])
            return
        if key in self._media_pending: return
        self._media_pending.add(key)
        def prepare():
            result=None
            try:
                role=asset['role']
                if role==ROLE_IMAGE:
                    result=('image',self._image_cache.get_full(full,1200))
                    if result[1] is None: raise preview.PreviewUnsupported('无法读取图片，请检查图片组件或文件')
                elif role in (ROLE_VIDEO,ROLE_TARGET): result=('video',preview.VideoFrames(full))
                else: result=('audio',preview.AudioClip(full))
                if self._alive: self.events.put({'type':'media_ready','key':key,'result':result})
                elif result and hasattr(result[1],'cleanup'): result[1].cleanup()
            except Exception as exc:
                if self._alive: self.events.put({'type':'media_ready','key':key,'error':str(exc)})
        threading.Thread(target=prepare,daemon=True,name='r2v-media').start()

    def _video_toggle(self):
        self._stop_video()
        pair=getattr(self,'_focus_asset_pair',None)
        if pair:self._open_review(*pair)
        self.play_btn.configure(text='播放 / 核对 ↗')

    def _display_media(self,result):
        kind,value=result
        self._audio_mode=kind=='audio'
        if kind=='image':
            self._preview_source=value
            self._render_preview()
        elif kind=='video':
            self._video=value
            self._video_idx=0
            self.seek.pack(side=tk.LEFT,fill=tk.X,expand=True,padx=6)
            self._ctrl.grid(row=2,column=0,sticky='ew')
            self.seek.configure(to=max(1,len(value.frame_files)-1))
            self._video_show_frame(0)
            self.play_btn.configure(state=tk.NORMAL,text='播放 / 核对 ↗')
        else:
            self._audio=value
            self._audio_ready=True
            self.seek.pack_forget()
            self._ctrl.grid(row=2,column=0,sticky='ew')
            self.play_btn.configure(state=tk.NORMAL,text='播放 / 核对 ↗')
            self.time_label.configure(text='%.1f s'%value.duration)
            self.preview.configure(image='',text='音频已就绪，点击原片播放（系统播放器）')

    def _queue_preview_resize(self,_event=None):
        if self._preview_resize_job: self.root.after_cancel(self._preview_resize_job)
        self._preview_resize_job=self.root.after(90,self._render_preview)

    def _render_preview(self):
        self._preview_resize_job=None
        im=self._preview_source
        if im is None or not self._alive: return
        w,h=max(20,self.preview.winfo_width()-10),max(20,self.preview.winfo_height()-10)
        image=im.copy()
        image.thumbnail((w,h))
        photo=preview.to_photo(image,master=self.root)
        if photo:
            self.preview.configure(image=photo,text='')
            self.preview.image=photo

    def _poll_events(self):
        if not self._alive: return
        # Cancel a scheduled call even when manually invoked (tests/refresh). This
        # keeps exactly one chain instead of multiplying callbacks.
        if self._poll_job:
            try: self.root.after_cancel(self._poll_job)
            except tk.TclError: pass
        self._poll_job=None
        self._poll_count+=1
        try:self._publish_review()
        except Exception as exc:
            self._last_event_error='状态更新失败：%s'%exc
        deadline=time.monotonic()+.012
        try:
            for _ in range(64):
                if time.monotonic()>deadline: break
                try: event=self.events.get_nowait()
                except queue.Empty: break
                try: self._handle_event(event)
                except Exception as exc:
                    self._last_event_error='%s: %s'%(type(exc).__name__,exc)
                    self._set_status('操作未完成：%s'%exc,'#a2453b')
        finally:
            if self._alive:
                self._poll_job=self.root.after(20 if not self.events.empty() else 100,self._poll_events)

    def _handle_event(self,event):
        kind=event.get('type')
        if kind=='review_action': self._review_action(event)
        elif kind=='review_local_media_done':
            from .local_media import finish
            finish(self,event)
        elif kind=='parse_result':
            pending=getattr(self,'_review_ingest_pending',None)
            if pending and len(pending)>2 and pending[1]==event['job']['key'] and not event.get('error'):
                try:
                    import re
                    labels=[]
                    for token in re.split(r'[,，、;；\s]+',pending[2].strip()):
                        if not token:continue
                        match=re.fullmatch(r'(\d+)[~—–-](\d+)',token)
                        if match:
                            a,b=map(int,match.groups())
                            if b<a or b-a>199:raise ValueError('编号范围须递增且不超过200题')
                            labels.extend(str(n) for n in range(a,b+1))
                        else:labels.append(token)
                    parsed=event.get('parsed') or []
                    if not pending[2].strip():labels=[task['sample_id'] for task in parsed]
                    if len(labels)!=len(parsed):raise ValueError('识别到 %d 题，填写了 %d 个编号，请在原处修改。'%(len(parsed),len(labels)))
                    for task,label in zip(parsed,labels):
                        if len(label)>100:raise ValueError('编号请控制在100字内')
                        if label.isascii() and label.isdecimal() and 0<int(label)<=10000000:task['original_row']=int(label);task['display_id']=''
                        else:task['original_row']=None;task['display_id']=label
                    self.rows_entry.delete(0,'end')
                except ValueError as exc:event['error']=str(exc)
            self._complete_ingest(event)
            pending=getattr(self,'_review_ingest_pending',None)
            server=getattr(self,'_review_server',None)
            if pending and server and pending[1]==event['job']['key']:
                self._review_ingest_pending=None
                ok=bool(event.get('parsed')) and not event.get('error')
                self._publish_review(force=True)
                result=getattr(self,'_review_ingest_result',None) or {}
                server.finish(pending[0],ok,result.get('message','已加入列表') if ok else str(event.get('error') or '未识别到有效任务，请修改粘贴内容。'))
        elif kind=='thumb_ready':
            if event['generation']!=self._gallery_generation or event['image'] is None: return
            photo=preview.to_photo(event['image'],master=self.root)
            if photo:
                self._card_photos[event['key']]=photo
                self.cards_canvas.delete(event['tag'])
                self.cards_canvas.create_image(event['x']+47,24,image=photo)
        elif kind=='media_ready':
            self._media_pending.discard(event['key'])
            if event.get('result'):
                self._media_cache[event['key']]=event['result']
                while len(self._media_cache)>6:
                    old=next(k for k in self._media_cache if k!=self._active_media_key)
                    _,value=self._media_cache.pop(old)
                    if hasattr(value,'cleanup'): value.cleanup()
            if event['key']==getattr(self,'_active_media_key',None):
                if event.get('error'):
                    self.preview.configure(image='',text='预览不可用：%s\n右键可用系统打开'%event['error'])
                else: self._display_media(event['result'])
        else: self._handle_core_event(event)

    def _on_destroy(self,event=None):
        if event is not None and event.widget is not self.root: return
        self._alive=False
        for attr in ('_poll_job','_paste_watch_job','_ingest_job','_preview_resize_job','_scroll_restore_job','_audio_job'):
            job=getattr(self,attr,None)
            if job:
                try: self.root.after_cancel(job)
                except tk.TclError: pass
                setattr(self,attr,None)
        self._stop_video()
        server=getattr(self,'_review_server',None)
        if server:threading.Thread(target=server.stop,daemon=True).start()
        if self.downloader and not self.worker_done: self.downloader.cancel()
        for _,value in self._media_cache.values():
            if hasattr(value,'cleanup'): value.cleanup()
        self._media_cache.clear()
        self._parse_queue.clear()

    def _bind_keys(self):
        self.root.bind('<Control-Return>',lambda e:self._apply_paste())
        self.root.bind('<Control-Shift-Return>',lambda e:self._update_selected_task())
        self.root.bind('<F5>',lambda e:self._refresh_files())
        self.root.bind('<Control-l>',lambda e:self._locate_current())
        self.cards_canvas.bind('<Control-c>',lambda e:self._copy_card_selection())
        self.cards_canvas.bind('<Command-c>',lambda e:self._copy_card_selection())
        self.cards_canvas.bind('<Control-a>',lambda e:self._select_all_cards())
        self.cards_canvas.bind('<Command-a>',lambda e:self._select_all_cards())
        self.cards_canvas.bind('<Escape>',lambda e:self._clear_card_selection())
        self._bind_context(self.tree,self._task_menu)

    def _copy_card_selection(self):
        task=self._selected_task()
        if task: self._copy_asset_files(task,self._selected_assets())
        return 'break'

    def _remember_scroll(self):
        # Treeview's selected row has already changed when its virtual event
        # runs. The text still belongs to _current_task_key, not the new row.
        key=self._current_task_key
        if not key: return
        mem=self._scroll_memory.setdefault(key,{})
        selected=str(self.nb.select())
        for name,tab in self._tabs.items():
            mem[name]=tab['text'].yview()[0]
            if str(tab['frame'])==selected: mem['tab']=name

    def _show_default_tab(self,task):
        if task is None: return
        key=identity.task_key(task)
        saved=self._scroll_memory.get(key,{})
        want=saved.get('tab') or ('caption' if task.get('mode')=='rescan' and task.get('existing_caption') else 'annotation')
        if want not in ('annotation','caption'):want='annotation'
        try: self.nb.select(self._tabs[want]['frame'])
        except tk.TclError: self.nb.select(self._tabs['annotation']['frame'])
        job=getattr(self,'_scroll_restore_job',None)
        if job: self.root.after_cancel(job)
        def restore():
            self._scroll_restore_job=None
            if self._current_task_key!=key: return
            for name,tab in self._tabs.items():
                if name in saved: tab['text'].yview_moveto(saved[name])
        self._scroll_restore_job=self.root.after_idle(restore)

    def _open_zoom_viewer(self,task,asset,full):
        assets=sorted([a for a in task['assets'] if a['role']==ROLE_IMAGE],key=lambda a:a['index'])
        window=tk.Toplevel(self.root)
        width=min(1200,int(self.root.winfo_screenwidth()*.90))
        height=min(850,int(self.root.winfo_screenheight()*.85))
        window.geometry('%dx%d'%(width,height))
        window.minsize(400,300)
        hint=ttk.Label(window,text='← → 换图 · 滚轮缩放 · 拖动平移 · 双击适应窗口 · 右键复制',padding=8)
        hint.pack(fill=tk.X)
        canvas=tk.Canvas(window,background='#172135',highlightthickness=0)
        canvas.pack(fill=tk.BOTH,expand=True)
        state={'index':assets.index(asset),'image':None,'zoom':1.0,'path':full}
        def draw():
            im=state['image']
            if im is None: return
            z=min(state['zoom'],4096/max(im.size))
            resized=im.resize((max(1,int(im.width*z)),max(1,int(im.height*z))))
            photo=preview.to_photo(resized,master=self.root)
            canvas.delete('all')
            canvas.create_image(max(canvas.winfo_width()/2,resized.width/2),
                                max(canvas.winfo_height()/2,resized.height/2),image=photo)
            canvas.image=photo
            canvas.configure(scrollregion=(0,0,max(canvas.winfo_width(),resized.width),
                                               max(canvas.winfo_height(),resized.height)))
        def fit(_event=None):
            im=state['image']
            if im is None: return
            state['zoom']=min((canvas.winfo_width()-12)/im.width,(canvas.winfo_height()-12)/im.height,1)
            draw()
            canvas.xview_moveto(0)
            canvas.yview_moveto(0)
        def load(index):
            state['index']=index%len(assets)
            a=assets[state['index']]
            state['path']=self._asset_full_path(task,a)
            state['image']=self._image_cache.get_full(state['path'],2400) if state['path'] else None
            window.title('%s · %s (%d/%d)'%(self._tag(a),a['original_filename'],state['index']+1,len(assets)))
            canvas.delete('all')
            if state['image'] is None:
                canvas.create_text(20,20,anchor='nw',fill='white',text='该图片尚未下载或无法读取。')
            else: fit()
        def wheel(event):
            if state['image'] is None: return
            up=event.delta>0 if hasattr(event,'delta') and event.delta else event.num==4
            state['zoom']=max(.05,min(5,state['zoom']*(1.12 if up else 1/1.12)))
            draw()
            return 'break'
        def menu(event):
            self._card_selected={(assets[state['index']]['role'],assets[state['index']]['index'])}
            self._refresh_card_highlight()
            self._show_asset_menu(event,task,assets[state['index']])
            return 'break'
        canvas.bind('<MouseWheel>',wheel)
        canvas.bind('<Button-4>',wheel)
        canvas.bind('<Button-5>',wheel)
        canvas.bind('<Button-1>',lambda e:canvas.scan_mark(e.x,e.y))
        canvas.bind('<B1-Motion>',lambda e:canvas.scan_dragto(e.x,e.y,gain=1))
        canvas.bind('<Double-Button-1>',fit)
        self._bind_context(canvas,menu)
        window.bind('<Left>',lambda e:load(state['index']-1))
        window.bind('<Right>',lambda e:load(state['index']+1))
        window.update_idletasks()
        load(state['index'])
        window.focus_set()
        self._zoom_window=window
