"""PearCy 工具台 - 主界面（Tkinter，普通可缩放窗口）。

职责分工（01_制作与验收交接.md 第 2 节）：
- 本工具负责：粘贴解析、行号/显示编号/备注绑定、后台下载、按题整理、生成发送文本与清单；
- 用户负责：把实际媒体文件上传到聊天AI、出稿与返修、回填飞书。
界面不承担完整标注工作台，但提供面板内素材预览与文字分页签，便于连续核对。

2026-10-26 返修重点：
- 一次粘一条或多条都能识别；后续粘贴默认追加，不替换、不清空下载记录；
- 粘贴后保留焦点与光标，不在解析后移走焦点或收起输入框；
- 选中任务面板内直接观看：参考图片缩略图+放大、视频播放/暂停/拖动、音频播放；
- 原文/机标/已有caption 独立文字页签，各自滚动、搜索、复制，不默认收起；
- 原表数字行号、显示编号、备注三者分开存储；内部身份固定为 task_uid；
- 修改编号/备注不造成素材串题、历史丢失或重新下载；
- “显示就绪”必须对应磁盘真实文件；恢复/打开时核对真实路径与存在情况；
- 新增回扫模式：带入已有 caption，独立保存与展示，发送时标为「待复核的已有稿」；
- 下载中可继续追加、切换查看、编辑编号与备注；
- 单击任务=查看；勾选=批量操作，二者不混淆；列表只重建结构，进度更新增量刷新。
"""

import hashlib
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

from intake import export, identity, paths, parser as tsv_parser, preview

# Pillow 是可选组件：缺失时只是不能看图/看视频帧，收取与整理必须照常工作。
try:
    from PIL import Image, ImageTk
except ImportError:  # pragma: no cover
    Image = ImageTk = None
from intake.download import BatchDownloader
from intake.model import (MANUAL_NAME_DEFAULT, ROLE_AUDIO, ROLE_CAPTION, ROLE_IMAGE,
                          ROLE_TAGS, ROLE_TARGET, ROLE_VIDEO, SCHEMA_VERSION,
                          ST_DECODED, ST_DOWNLOADED, ST_FAILED, ST_IDENTIFIED,
                          ST_MISSING, ST_PENDING, ST_REUSED)
from intake.state import BatchState, STATE_FILENAME, pick_retry

from client_paths import data_dir
CONFIG_PATH = str(data_dir() / 'settings.json')
OK_STATUSES = (ST_DOWNLOADED, ST_IDENTIFIED, ST_DECODED, ST_REUSED)

STATUS_TEXT = {
    ST_PENDING: '待收取', ST_DOWNLOADED: '已下载', ST_IDENTIFIED: '可识别',
    ST_DECODED: '解码通过', ST_REUSED: '已复用', ST_FAILED: '失败',
    ST_MISSING: '本地缺失',
}
ISSUE_SHORT = {
    'COUNT_MISMATCH': '数量不符', 'TARGET_COUNT': '缺目标视频',
    'NUMBER_GAP': '编号缺口', 'NUMBER_CONFLICT': '编号冲突',
    'E_UNPARSEABLE': '数量列异常', 'SAMPLE_CONFLICT': '样本冲突',
    'DUPLICATE_TASK': '重复任务', 'ASSET_NOTE': '待核',
}
COLOR = {
    'ready': '#2f9e44', 'running': '#1c7ed6', 'failed': '#e03131',
    'waiting': '#868e96', 'warn': '#b8860b', 'muted': '#718098', 'sel': '#e8edff',
}
ROLE_ORDER = [ROLE_IMAGE, ROLE_VIDEO, ROLE_AUDIO, ROLE_TARGET]
ROLE_LABEL = {ROLE_IMAGE: '参考图片', ROLE_VIDEO: '参考视频',
              ROLE_AUDIO: '参考音频', ROLE_TARGET: '目标视频'}


def load_config():
    try:
        with open(CONFIG_PATH, encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(cfg):
    try:
        with open(CONFIG_PATH, 'w', encoding='utf-8') as fh:
            json.dump(cfg, fh, ensure_ascii=False, indent=1)
    except OSError:
        pass


def open_path(path, select=False):
    """用系统默认方式打开文件/目录。select=True 时在文件管理器中定位并选中该文件。"""
    if sys.platform.startswith('win'):
        if select and os.path.isfile(path):
            subprocess.run(['explorer', '/select,%s' % os.path.normpath(path)], check=False)
        else:
            os.startfile(path)  # noqa: 仅Windows
    elif sys.platform == 'darwin':
        if select and os.path.isfile(path):
            subprocess.run(['open', '-R', path], check=False)
        else:
            subprocess.run(['open', path], check=False)
    else:
        subprocess.run(['xdg-open', path], check=False)


def enable_dpi_awareness():
    if not sys.platform.startswith('win'):
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def apply_ui_font(root):
    import tkinter.font as tkfont
    if sys.platform.startswith('win'):
        family, size, mono = 'Microsoft YaHei UI', 9, 'Consolas'
    elif sys.platform == 'darwin':
        family, size, mono = 'PingFang SC', 12, 'SF Mono'
    else:
        family, size, mono = 'Noto Sans CJK SC', 10, 'DejaVu Sans Mono'
    for name in ('TkDefaultFont', 'TkTextFont', 'TkMenuFont', 'TkHeadingFont',
                 'TkCaptionFont', 'TkSmallCaptionFont', 'TkIconFont', 'TkTooltipFont'):
        try:
            tkfont.nametofont(name).configure(family=family, size=size)
        except Exception:
            pass
    try:
        tkfont.nametofont('TkFixedFont').configure(family=mono, size=size)
    except Exception:
        pass


def fatal_dialog(message):
    try:
        if sys.platform.startswith('win'):
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None, message, 'PearCy 工具台 · 启动失败', 0x10)
            return
    except Exception:
        pass
    try:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror('PearCy 工具台 · 启动失败', message)
        root.destroy()
    except Exception:
        print(message)


from intake.ui_interactions import InteractionMixin


class App(InteractionMixin):
    def __init__(self, root):
        self.root = root
        self.config = load_config()
        self.tasks = []
        self.state = None
        self.downloader = None
        self.worker = None
        self.worker_done = True
        self.logger = None
        self.events = queue.Queue()
        self.notes = []
        self.current_batch_dir = None
        self.total_files = 0
        self.done_files = 0
        self._alive = True
        self._poll_job = None
        self._poll_count = 0
        self._last_event_error = None
        self._batch_finalized = False
        self._image_cache = preview.ImageCache(max_entries=48)
        self._video_prep = {}     # task_key#assetuid -> VideoFrames
        self._audio_prep = {}
        self._video_playing = False
        self._video_job = None
        self._batch_selected = set()   # iid 集合（多选批量）
        self._row_editor = None        # 行号就地编辑的 (iid, entry)
        self._scroll_memory = {}        # task_key -> {tab: fract}
        self._current_task_key = None
        self._focus_asset_pair = None   # (task, asset) 当前聚焦的素材
        self._toast_job = None

        apply_ui_font(root)
        import tkinter.font as tkfont
        self.ui_family = tkfont.nametofont('TkDefaultFont').cget('family')
        root.title('PearCy 工具台 后台服务')
        self._setup_geometry()
        self._build_header()
        self._build_statusbar()
        # 纵向分栏：上=输入区（可拖成细条），下=主工作区（素材+文字）
        self._vpaned = ttk.PanedWindow(self.root, orient=tk.VERTICAL)
        self._vpaned.pack(fill=tk.BOTH, expand=True, padx=12, pady=(6, 4))
        self._vpaned.bind('<Configure>', self._on_vpaned_configure)
        self._input_frame = ttk.Frame(self._vpaned)
        self._vpaned.add(self._input_frame, weight=0)
        self._build_input()
        self._body_frame = ttk.Frame(self._vpaned)
        self._vpaned.add(self._body_frame, weight=1)
        self._build_body()
        self._bind_keys()
        self.root.bind('<Destroy>', self._on_destroy)
        self._set_info(['就绪：① 粘贴原表整行 ②（可选）批量绑定行号 ③ 选择输出目录后点「开始收取」。'
                       '后续粘贴默认追加，不会替换已有任务。'])
        self._restore_last_batch()
        self._poll_job = self.root.after(100, self._poll_events)

    # ---------------------------------------------------------------- 布局
    def _setup_geometry(self):
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width = min(1280, int(screen_w * 0.94))
        height = min(860, int(screen_h * 0.92))
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 3)
        self.root.geometry('%dx%d+%d+%d' % (width, height, x, y))
        self.root.minsize(1024, 640)
        try:
            icon = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'app.ico')
            if sys.platform.startswith('win') and os.path.isfile(icon):
                self.root.iconbitmap(default=icon)
        except Exception:
            pass



    def _build_settings_window(self):
        """设置窗：只放次要选项，创建一次后隐藏备用。"""
        self.settings_win = tk.Toplevel(self.root)
        self.settings_win.title('设置')
        self.settings_win.resizable(False, False)
        f = ttk.Frame(self.settings_win, padding=14)
        f.pack(fill=tk.BOTH, expand=True)

        ttk.Label(f, text='列布局', foreground=COLOR['muted']).grid(row=0, column=0, sticky='w')
        self.layout_var = tk.StringVar(value='自动检测（推荐）')
        self.layout_combo = ttk.Combobox(
            f, textvariable=self.layout_var, state='readonly', width=24,
            values=[l for _k, l in tsv_parser.LAYOUT_CHOICES])
        self.layout_combo.grid(row=0, column=1, sticky='w', pady=4)

        self.cap_label = ttk.Label(f, text='caption列（回扫用）', foreground=COLOR['muted'])
        self.cap_label.grid(row=1, column=0, sticky='w')
        self.cap_entry = ttk.Entry(f, width=8)
        self.cap_entry.grid(row=1, column=1, sticky='w', pady=4)
        ttk.Label(f, text='从样本ID列起算为第 1 列；留空则按表头自动识别',
                  foreground=COLOR['muted']).grid(row=1, column=2, sticky='w', padx=8)

        ttk.Button(f, text='从文件导入任务…', width=16,
                   command=self._import_file).grid(row=2, column=0, columnspan=2,
                                                   sticky='w', pady=(10, 4))
        ttk.Label(f, text='（平时直接从飞书复制粘贴即可，不需要这个）',
                  foreground=COLOR['muted']).grid(row=2, column=2, sticky='w', padx=8)

        self.deep_var = tk.BooleanVar(value=bool(self.config.get('deep_check', False)))
        ttk.Checkbutton(f, text='有 ffmpeg 时做完整解码深检（较慢）',
                        variable=self.deep_var,
                        command=lambda: self.config.update(
                            deep_check=self.deep_var.get()) or save_config(self.config)
                        ).grid(row=3, column=0, columnspan=3, sticky='w', pady=(10, 4))

        ttk.Button(f, text='关闭', width=8,
                   command=self.settings_win.withdraw).grid(row=4, column=1, sticky='e',
                                                            pady=(12, 0))
        self.settings_win.protocol('WM_DELETE_WINDOW', self.settings_win.withdraw)
        self.settings_win.withdraw()
        self._set_caption_visible(self.mode_var.get() == '回扫')

    def _open_settings(self):
        self.settings_win.deiconify()
        self.settings_win.lift()
        self.settings_win.focus_set()

    def _clear_paste(self):
        """清空粘贴框，方便粘下一批（内容已识别进列表，不会丢任务）。"""
        self.paste.delete('1.0', tk.END)
        self.paste.focus_set()
        self._set_status('粘贴框已清空，可以粘下一批了。')

    def _auto_ingest(self):
        """粘贴即识别：粘进去自动解析追加，不需要点按钮。"""
        self._ingest(auto=True)


    def _set_caption_visible(self, visible):
        # caption 控件现在住在设置窗里
        if not hasattr(self, 'cap_label'):
            return
        if visible:
            self.cap_label.grid()
            self.cap_entry.grid()
        else:
            self.cap_label.grid_remove()
            self.cap_entry.grid_remove()

    def _on_mode_change(self):
        mode = self.mode_var.get()
        self.config['mode'] = mode
        save_config(self.config)
        self._set_caption_visible(mode == '回扫')
        self._set_info(['当前模式：%s。%s'
                       % (mode,
                          '回扫模式会带入「已有caption」列，发送时标为待复核稿，不替换机标。'
                          if mode == '回扫' else
                          '普通模式只收集参考素材、目标视频、原始指令与机标。')])

    def _build_statusbar(self):
        ttk.Separator(self.root, orient=tk.HORIZONTAL).pack(side=tk.BOTTOM, fill=tk.X,
                                                            padx=12, pady=(8, 0))
        bar = ttk.Frame(self.root, padding=(12, 4, 12, 6))
        bar.pack(side=tk.BOTTOM, fill=tk.X)
        self.status = ttk.Label(bar,text='就绪。',wraplength=620)
        self.root.bind('<Configure>',lambda e:self.status.configure(wraplength=max(300,self.root.winfo_width()-320)) if e.widget is self.root else None,add='+')
        self.status.pack(side=tk.LEFT)
        self.sel_label = ttk.Label(bar, text='', foreground=COLOR['running'])
        self.sel_label.pack(side=tk.LEFT, padx=(12, 0))
        self.progress = ttk.Progressbar(bar, length=200, mode='determinate')
        self.progress.pack(side=tk.RIGHT, padx=(8, 0))
        self.progress_label = ttk.Label(bar, text='', foreground=COLOR['muted'])
        self.progress_label.pack(side=tk.RIGHT)

    def _build_body(self):
        style = ttk.Style()
        style.configure('Primary.TButton', font=(self.ui_family, 10, 'bold'), padding=(10, 5))
        try:
            style.configure('Treeview', rowheight=32)
            style.configure('Treeview.Heading', font=(self.ui_family, 9, 'bold'))
        except Exception:
            pass

        mid = ttk.PanedWindow(self._body_frame, orient=tk.HORIZONTAL)
        mid.pack(fill=tk.BOTH, expand=True)
        self._mid = mid

        # 左侧：可折叠任务目录
        left = ttk.Frame(mid)
        self._left = left
        self._left_collapsed = False
        lt = ttk.Frame(left)
        lt.pack(fill=tk.X)
        ttk.Label(lt, text='任务目录', font=(self.ui_family, 10, 'bold')).pack(side=tk.LEFT)
        ttk.Label(lt, text='双击修改编号', foreground=COLOR['muted']).pack(side=tk.LEFT, padx=6)
        ttk.Label(lt, text='排序', foreground=COLOR['muted']).pack(side=tk.RIGHT, padx=(4, 2))
        self.sort_var = tk.StringVar(value='粘贴顺序')
        self.sort_combo = ttk.Combobox(lt, textvariable=self.sort_var, state='readonly',
                                       width=9, values=['粘贴顺序', '按行号', '按样本ID'])
        self.sort_combo.pack(side=tk.RIGHT)
        self.sort_combo.bind('<<ComboboxSelected>>', lambda e: self._rebuild_list())

        # 行号/显示编号/备注都在列表里双击就地改，不再放编辑条

        cols = ('sel', 'row', 'disp', 'note', 'img', 'vid', 'aud', 'tgt', 'status', 'issue')
        self.tree = ttk.Treeview(left, columns=cols, show='headings', height=14,
                                 displaycolumns=('sel', 'row', 'disp', 'note', 'status'),
                                 selectmode='browse')
        spec = {'sel': ('选', 30), 'row': ('行号', 46), 'disp': ('显示编号', 76),
                'note': ('备注', 70), 'img': ('图', 28), 'vid': ('视频', 32),
                'aud': ('音频', 32), 'tgt': ('目标', 32), 'status': ('状态', 110),
                'issue': ('问题', 120)}
        for c, (title, w) in spec.items():
            self.tree.heading(c, text=title)
            self.tree.column(c, width=w, minwidth=24,
                             anchor=tk.CENTER if c in ('sel', 'row', 'img', 'vid', 'aud', 'tgt')
                             else tk.W, stretch=(c in ('note', 'status', 'issue')))
        self.tree.tag_configure('ready', foreground=COLOR['ready'])
        self.tree.tag_configure('running', foreground=COLOR['running'])
        self.tree.tag_configure('failed', foreground=COLOR['failed'])
        self.tree.tag_configure('waiting', foreground=COLOR['waiting'])
        self.tree.tag_configure('warn', foreground=COLOR['warn'])
        self.tree.tag_configure('selrow', background=COLOR['sel'])
        vs2 = ttk.Scrollbar(left, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs2.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vs2.pack(side=tk.LEFT, fill=tk.Y)
        self.tree.bind('<Button-1>', self._on_tree_click)
        self.tree.bind('<Double-1>', self._on_tree_double_click)
        self.tree.bind('<<TreeviewSelect>>', lambda e: self._on_tree_select())
        mid.add(left, weight=2)

        # 右侧：素材预览 + 文字页签
        right = ttk.PanedWindow(mid, orient=tk.VERTICAL)
        mid.add(right, weight=3)
        self._right = right

        # 素材预览区
        mat = ttk.Frame(right)
        right.add(mat, weight=3)
        self._build_material(mat)

        # 文字页签区
        txt = ttk.Frame(right)
        right.add(txt, weight=2)
        self._build_text_tabs(txt)

        self._sash_done = False
        self._right_sash_done = False
        mid.bind('<Configure>', self._on_mid_configure)
        right.bind('<Configure>', self._on_right_configure)






    def _refresh_tab_visibility(self):
        task = self._selected_task()
        show_caption = bool(task and task.get('mode') == 'rescan'
                            and (task.get('existing_caption') or '').strip())
        # 隐藏/显示 caption 页签
        for i, tab_id in enumerate(self.nb.tabs()):
            if self.nb.tab(tab_id, 'text').startswith('已有caption'):
                if show_caption:
                    if not self.nb.tab(tab_id, 'state') == 'normal':
                        pass
                    try:
                        self.nb.add(self._tabs['caption']['frame'], text='已有caption（待复核）')
                    except Exception:
                        pass
                else:
                    try:
                        self.nb.hide(self._tabs['caption']['frame'])
                    except Exception:
                        pass

    def _on_tab_changed(self):
        pass


    # -------------------------------------------------------------- 小工具
    def _set_info(self, lines):
        self.info.configure(state=tk.NORMAL)
        self.info.delete('1.0', tk.END)
        self.info.insert(tk.END, '\n'.join(lines))
        self.info.configure(state=tk.DISABLED)

    def _set_status(self, text, color=None):
        self.status.configure(text=text, foreground=color or '')

    def _show_toast(self, text, color=COLOR['ready']):
        if hasattr(self, 'sel_label'):
            pass
        try:
            self._toast_label(text, color)
        except Exception:
            pass

    def _toast_label(self, text, color):
        # 复用 sel_label 不易；用 status 临时提示
        self._set_status(text, color)

    def _task_key(self, task):
        return identity.task_key(task)

    def _selected_task(self):
        sel = self.tree.selection()
        if not sel:
            return None
        key = sel[0]
        for task in self.tasks:
            if identity.task_key(task) == key:
                return task
        return None

    def _task_dir(self, task):
        base = self.current_batch_dir or self.out_entry.get().strip() or '.'
        folder = task.get('folder') or identity.folder_name(task)
        return os.path.join(base, folder)

    def _attachment_dir(self, task):
        return os.path.join(self._task_dir(task), '附件')

    def _selected_layout_key(self):
        label = self.layout_var.get()
        for key, text in tsv_parser.LAYOUT_CHOICES:
            if text == label:
                return key
        return 'auto'

    # -------------------------------------------------------------- 解析/追加
    def _apply_paste(self):
        """手动识别的兜底入口（Ctrl+回车）。正常情况下粘贴即自动识别，不需要点按钮。"""
        self._ingest(auto=False)



    def _restore_paste_focus(self):
        """解析后把焦点与光标留在粘贴框，不抢走、不收起。"""
        try:
            self.paste.focus_set()
            self.paste.see(tk.END)
        except Exception:
            pass

    def _apply_batch_rows(self, auto=False):
        """把行号框里的行号一次填给「还没绑行号」的题（按当前显示顺序）。

        - 只填没绑的，绝不覆盖已绑好的题（这就是以前"第二次粘贴行号失效/串题"的根因）；
        - 数量不匹配时明确报错，不静默；
        - 填完会把实际映射列出来，便于核对。
        """
        if not self.tasks:
            return
        rows_text = self.rows_entry.get().strip()
        targets = [t for t in self._display_tasks() if t.get('original_row') is None]
        if not rows_text:
            if not auto:
                if targets:
                    self._set_status('有 %d 题还没绑行号；在上方行号框输入（如 24,25,27,29）'
                                     '再按回车，或直接点列表里的行号格改。' % len(targets),
                                     COLOR['warn'])
                    self.rows_entry.focus_set()
                else:
                    self._set_status('所有题都已绑好行号。要改某一行，点列表里的行号格即可。')
            return
        try:
            rows, _ = identity.parse_row_numbers(rows_text)
        except identity.RowNumberError as exc:
            if auto:
                self._set_status('行号没填进去：%s' % exc, COLOR['warn'])
            else:
                messagebox.showerror('行号格式', str(exc))
            return
        if not targets:
            self._set_status('所有题都已绑好行号了。要改某一行，点列表里的行号格修改。')
            self.rows_entry.delete(0, tk.END)
            return
        if len(rows) != len(targets):
            msg = ('提供了 %d 个行号，但有 %d 题还没绑行号。\n\n'
                   '只会填还没绑的题，已绑好的不会被改动。\n'
                   '请把行号补齐，或直接点列表里的行号格逐题改。\n\n'
                   '还没绑行号的是：%s'
                   % (len(rows), len(targets),
                      '、'.join(t['sample_id'] for t in targets[:12])
                      + (' 等' if len(targets) > 12 else '')))
            if auto:
                self._set_status('行号数量不匹配：给了 %d 个，未绑 %d 题。'
                                 % (len(rows), len(targets)), COLOR['warn'])
                self._set_info([msg.replace('\n\n', '\n')])
            else:
                self._set_status('行号数量不匹配：给了 %d 个，未绑 %d 题。已绑好的没动。'
                                 % (len(rows), len(targets)), COLOR['warn'])
                messagebox.showerror('行号数量不匹配', msg)
            return
        for task, row in zip(targets, rows):
            self._edit_task(task, 'original_row', row)
        self.rows_entry.delete(0, tk.END)
        mapping = '，'.join('%s→%d' % (t['sample_id'], t['original_row']) for t in targets)
        self._set_status('已填入 %d 题行号：%s' % (len(targets), mapping), COLOR['ready'])
        self._rebuild_list()

    def _update_task_from_parsed(self, target, parsed, notes):
        if not parsed:
            return
        src = parsed[0]
        if src.get('sample_id') != target.get('sample_id'):
            self._set_status('样本ID与选中题不同，本次没有覆盖。请先确认选中了正确的题。', COLOR['warn'])
            return
        if self.worker is not None and self.worker.is_alive():
            self._set_status('正在下载时不能替换素材，请先停止收取后再更新。', COLOR['warn'])
            return
        if self.state:
            before = {(a['role'],a['index']):(a.get('url'),a.get('original_filename')) for a in target['assets']}
            records = self.state.asset_records.get(identity.task_key(target),{})
            for a in src['assets']:
                if before.get((a['role'],a['index'])) != (a.get('url'),a.get('original_filename')):
                    records.pop(self.state.asset_uid(a),None)
        # 保留原始粘贴用于追溯
        target.setdefault('edit_history', []).append({
            'raw_paste': target.get('raw_paste'), 'at': time.strftime('%Y-%m-%d %H:%M:%S')})
        target['raw_paste'] = src.get('raw_paste')
        target['mode'] = src.get('mode','normal')
        target['original_instruction'] = src.get('original_instruction')
        target['machine_annotation'] = src.get('machine_annotation')
        target['existing_caption'] = src.get('existing_caption', '')
        target['task_type_raw'] = src.get('task_type_raw')
        target['declared_counts_raw'] = src.get('declared_counts_raw')
        target['declared_duration_raw'] = src.get('declared_duration_raw')
        target['issues'] = src.get('issues', [])
        target['url_notes'] = src.get('url_notes', [])
        target['layout'] = src.get('layout')
        target['source_index'] = src.get('source_index', target.get('source_index'))
        target['assets'] = src.get('assets', [])
        target.pop('version_diff', None)
        if self.state is not None:
            self.state.register_task(target)
            self.state.save()
        self._rebuild_list()
        self._fill_detail(target)
        self._set_status('已用新粘贴更新第%s行 %s；旧原始内容已存入追溯记录。'
                         % (target.get('original_row'), target.get('sample_id')), COLOR['ready'])

    def _import_file(self):
        path = filedialog.askopenfilename(title='选择要导入的文本/TSV',
                                          filetypes=[('文本/TSV', '*.txt *.tsv *.csv'),
                                                     ('所有文件', '*.*')])
        if not path:
            return
        try:
            with open(path, encoding='utf-8-sig') as fh:
                content = fh.read()
        except (OSError, UnicodeDecodeError) as exc:
            messagebox.showerror('读取失败', '无法读取文件：%s' % exc)
            return
        self.paste.delete('1.0', tk.END)
        self.paste.insert(tk.END, content)
        self._ingest(auto=False)
        self.settings_win.withdraw()

    # ------------------------------------------- 显示顺序（只改展示，不改绑定）
    def _display_tasks(self):
        """按当前排序选项返回任务顺序。排序只影响展示顺序，绝不重新绑定行号。"""
        order = getattr(self, 'sort_var', None)
        order = order.get() if order else '粘贴顺序'
        tasks = list(self.tasks)
        if order == '按行号':
            def rowkey(task):
                value=task.get('original_row')
                if value is None:return (2,'',task.get('source_index',0))
                text=str(value)
                return (0,int(text),task.get('source_index',0)) if text.isdecimal() else (1,text,task.get('source_index',0))
            tasks.sort(key=rowkey)
        elif order == '按样本ID':
            tasks.sort(key=lambda t: (t.get('sample_id') or '', t.get('source_index', 0)))
        return tasks

    def _task_by_iid(self, iid):
        for t in self.tasks:
            if identity.task_key(t) == iid:
                return t
        return None

    # ------------------------------------------- 列表里就地编辑行号/编号/备注
    # 列号 -> (字段名, 是否只能填数字, 占位提示)
    EDITABLE_COLS = {
        '#2': ('original_row', True, '原表行号'),
        '#3': ('display_id', False, '显示编号，如 24-返修'),
        '#4': ('note', False, '备注，如 周一回扫'),
    }

    def _on_tree_double_click(self, event):
        """双击行号/显示编号/备注列就地编辑，回车提交并跳到下一行同一列。"""
        col = self.tree.identify_column(event.x)
        iid = self.tree.identify_row(event.y)
        if not iid or col not in self.EDITABLE_COLS:
            return
        self.tree.selection_set(iid)
        self.root.after(1, lambda: self._begin_cell_edit(iid, col))

    def _begin_cell_edit(self, iid, col):
        """在指定格上放输入框就地改；回车/Tab 提交并跳到下一行同一列，可一路填到底。"""
        if getattr(self, '_row_editor', None) is not None:
            self._commit_cell_edit(advance=False)
        field, _numeric, _hint = self.EDITABLE_COLS[col]
        bbox = self.tree.bbox(iid, col)
        if not bbox:
            return
        task = self._task_by_iid(iid)
        if task is None:
            return
        x, y, w, h = bbox
        ent = ttk.Entry(self.tree)
        cur = task.get(field)
        if cur is not None:
            ent.insert(0, str(cur))
        ent.select_range(0, tk.END)
        ent.place(x=x, y=y, width=w, height=h)
        ent.focus_set()
        ent.bind('<Return>', lambda e: self._commit_cell_edit(advance=True))
        ent.bind('<Tab>', lambda e: self._commit_cell_edit(advance=True))
        ent.bind('<FocusOut>', lambda e: self._commit_cell_edit(advance=False))
        ent.bind('<Escape>', lambda e: self._cancel_cell_edit())
        self._row_editor = (iid, ent, col)

    def _commit_cell_edit(self, advance=False):
        if getattr(self, '_row_editor', None) is None:
            return
        iid, ent, col = self._row_editor
        self._row_editor = None
        try:
            val = ent.get().strip()
            ent.destroy()
        except tk.TclError:
            val = ''
        task = self._task_by_iid(iid)
        if task is None:
            return
        field = self.EDITABLE_COLS[col][0]
        if val != ('' if task.get(field) is None else str(task[field])):
            self._edit_task(task, field, val)
        if advance:
            nxt = self.tree.next(iid)
            if nxt:
                self.tree.see(nxt)
                self.root.after(20, lambda: self._begin_cell_edit(nxt, col))

    def _cancel_cell_edit(self):
        if getattr(self, '_row_editor', None) is None:
            return
        _iid, ent, _col = self._row_editor
        self._row_editor = None
        try:
            ent.destroy()
        except tk.TclError:
            pass




    # ------------------------------------------- 选中即看
    def _auto_show_first_asset(self, task):
        """选中一题就自动显示第一个素材，不用再点一次卡片。"""
        if not task or not task.get('assets'):
            return
        pick = None
        for role in ROLE_ORDER:
            group = sorted((a for a in task['assets'] if a['role'] == role),
                           key=lambda a: a['index'])
            if not group:
                continue
            # 优先已就绪的；整组都没就绪也照样显示第一张（会提示未就绪）
            pick = group[0]
            break
        if pick is not None:
            self._focus_asset(task, pick)

    # -------------------------------------------------------------- 列表
    def _rebuild_list(self):
        """结构变化（追加/恢复/删除）时整表重建；进度更新走增量。"""
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        self._row_iid = {}
        for task in self._display_tasks():
            key = identity.task_key(task)
            self._row_iid[key] = key
            counts, status, tag, prog = self._task_status(task)
            disp = task.get('display_id') or ''
            note = task.get('note') or ''
            issue = '，'.join(ISSUE_SHORT.get(i['code'], i['code']) for i in task.get('issues', []))
            sel_mark = '[x]' if key in self._batch_selected else '[ ]'
            # 没绑行号时用样本 ID 当标识，不再显示「—」
            row_disp = (str(task['original_row']) if task.get('original_row') is not None
                        else task.get('sample_id'))
            self.tree.insert('', tk.END, iid=key, tags=(tag,),
                             values=(sel_mark, row_disp,
                                     disp, note, counts['image'], counts['video'],
                                     counts['audio'], counts['target'], status, issue))
        if selected and self.tree.exists(selected[0]):
            self.tree.selection_set(selected[0])
        self._refresh_sel_label()
        self._refresh_buttons()
        task = self._selected_task()
        if task:
            self._fill_detail(task)
            self._fill_cards(task)
            self._refresh_tab_visibility()

    def _task_status(self, task):
        counts = {'image': sum(1 for a in task['assets'] if a['role'] == ROLE_IMAGE),
                  'video': sum(1 for a in task['assets'] if a['role'] == ROLE_VIDEO),
                  'audio': sum(1 for a in task['assets'] if a['role'] == ROLE_AUDIO),
                  'target': sum(1 for a in task['assets'] if a['role'] == ROLE_TARGET)}
        if self.state is not None:
            ok = failed = missing = pending = 0
            total = len(task['assets'])
            for a in task['assets']:
                st = self.state.real_status(task, a)
                if st in OK_STATUSES:
                    ok += 1
                elif st == ST_FAILED:
                    failed += 1
                elif st == ST_MISSING:
                    missing += 1
                else:
                    pending += 1
            if not task['assets']:
                status = '待绑定' if task.get('original_row') is None else '待收取'
                tag = 'waiting'
            elif failed:
                status = '失败%d · 缺失%d · 就绪%d/%d' % (failed, missing, ok, total)
                tag = 'failed'
            elif missing:
                status = '缺失%d · 就绪%d/%d（可补下）' % (missing, ok, total)
                tag = 'warn'
            elif ok == total and total:
                status = '已下载 %d/%d' % (ok, total)
                tag = 'ready' if not task.get('issues') else 'warn'
            else:
                status = '收取中 %d/%d' % (ok, total)
                tag = 'running'
        else:
            total = len(task['assets'])
            status = '待收取（%d素材）' % total
            tag = 'waiting'
        return counts, status, tag, None

    def _incremental_status(self, task_key):
        """进度事件后只更新这一行的状态列，避免整表重建打断输入/阅读。"""
        task = None
        for t in self.tasks:
            if identity.task_key(t) == task_key:
                task = t
                break
        if task is None:
            return
        iid = self._row_iid.get(task_key)
        if not iid or not self.tree.exists(iid):
            return
        counts, status, tag, _ = self._task_status(task)
        cur = list(self.tree.item(iid, 'values'))
        cur[8] = status  # status 列
        self.tree.item(iid, values=tuple(cur), tags=(tag,))

    def _on_tree_click(self, event):
        region = self.tree.identify_region(event.x, event.y)
        col = self.tree.identify_column(event.x)
        if col == '#1':  # 选择列：切换批量选择，不改变查看
            iid = self.tree.identify_row(event.y)
            if iid:
                self._toggle_batch_select(iid)
            return 'break'
        if col == '#2':  # 行号列：就地编辑
            iid = self.tree.identify_row(event.y)
            if iid:
                self.tree.selection_set(iid)
                self.root.after(1, lambda: self._begin_row_edit(iid))
            return 'break'
        # 其余区域：交给默认选择（触发查看）

    def _toggle_batch_select(self, iid):
        if iid in self._batch_selected:
            self._batch_selected.discard(iid)
            self.tree.set(iid, 'sel', '[ ]')
        else:
            self._batch_selected.add(iid)
            self.tree.set(iid, 'sel', '[x]')
        self._refresh_sel_label()
        self._refresh_buttons()

    def _refresh_sel_label(self):
        n = len(self._batch_selected)
        if n:
            self.sel_label.configure(text='已选 %d 题 · 右键批量操作' % n)
        else:
            self.sel_label.configure(text='')

    def _on_tree_select(self):
        self._remember_scroll()
        task = self._selected_task()
        if task is None:
            return
        self._current_task_key = identity.task_key(task)
        self.material_title.configure(text='%s · %s · 点击查看 / 拖动多选 / 右键操作' % (task.get('display_id') or ('第%s行' % task['original_row'] if task.get('original_row') is not None else '未绑行号'), task['sample_id']))
        # 恢复该任务文字滚动位置（不重置之前查看位置）
        self._fill_detail(task)
        self._fill_cards(task)
        self._refresh_tab_visibility()
        self._refresh_buttons()
        # 选中即看：自动显示第一个素材 + 默认机标/caption 页签
        self._auto_show_first_asset(task)
        self._show_default_tab(task)
        self._input_menu.entryconfigure('用粘贴内容更新选中题', state=tk.NORMAL)
    # -------------------------------------------------------------- 素材卡片


    # ------------------------------------------------------ 素材框选（橡皮筋）







    def _copy_selected_paths(self):
        assets = self._selected_assets()
        if not assets:
            return
        task = self._selected_task()
        lines = []
        for a in sorted(assets, key=lambda a: (a['role'], a['index'])):
            rec = self.state.get_asset_record(task, a) if self.state else None
            if rec and rec.get('relative_path'):
                lines.append(os.path.join(self.current_batch_dir or
                                          self.out_entry.get().strip() or '.',
                                          rec['relative_path']))
        if lines:
            self._copy_text('\n'.join(lines))

    def _copy_selected_tags(self):
        assets = self._selected_assets()
        if not assets:
            return
        tags = ['<目标>' if a['role'] == ROLE_TARGET
                else '<%s%d>' % (ROLE_TAGS.get(a['role'], a['role']), a['index'])
                for a in sorted(assets, key=lambda a: (a['role'], a['index']))]
        self._copy_text('、'.join(tags))



    def _copy_text(self, text):
        # macOS: a withdrawn Tk root cannot reliably own the system pasteboard.
        if sys.platform == 'darwin':
            try:
                subprocess.run(['pbcopy'], input=text.encode('utf-8'),
                               check=True, timeout=5)
                self._set_status('已复制：%s' % text[:60], COLOR['ready'])
                return
            except (OSError, subprocess.SubprocessError):
                pass
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._set_status('已复制：%s' % text[:60], COLOR['ready'])

    def _copy_asset_path(self, task, asset):
        rec = self.state.get_asset_record(task, asset)
        if rec and rec.get('relative_path'):
            self._copy_text(os.path.join(self.current_batch_dir or
                                         self.out_entry.get().strip() or '.',
                                         rec['relative_path']))

    def _asset_full_path(self, task, asset):
        rec = self.state.get_asset_record(task, asset)
        if rec and rec.get('relative_path'):
            return os.path.join(self.current_batch_dir or self.out_entry.get().strip() or '.',
                                rec['relative_path'])
        return None

    def _locate_asset(self, task, asset):
        full = self._asset_full_path(task, asset)
        if full and os.path.exists(full):
            open_path(full, select=True)
        else:
            messagebox.showwarning('定位失败', '文件不在预期位置：\n%s' % (full or '未下载'))

    def _system_play_asset(self, task, asset):
        full = self._asset_full_path(task, asset)
        if full and os.path.exists(full):
            open_path(full, select=False)
        else:
            messagebox.showwarning('播放失败', '文件不在预期位置：\n%s' % (full or '未下载'))

    def _enlarge_asset(self, task, asset):
        self._focus_asset(task, asset)
        self._enlarge_current()

    def _redownload_asset(self, task, asset):
        if not self.state:
            self._set_status('请先开始收取，建立批次。')
            return
        if self.worker is not None and self.worker.is_alive():
            self._set_status('本批还在收取，请结束后重试单项。')
            return
        self.state.update_asset_record(task, asset, {
            'download_status': ST_PENDING, 'error': None, 'sha256': None})
        self.state.save()
        one = dict(task, assets=[asset])
        self.total_files, self.done_files = 1, 0
        self.progress.configure(maximum=1, value=0)
        self.downloader = BatchDownloader([one], self.current_batch_dir, self.state,
            concurrency=1, deep=bool(self.config.get('deep_check',False)), progress_cb=self._on_event)
        self.worker_done = False
        self._batch_finalized = False
        if self.logger is None:
            self.logger = export.BatchLogger(self.current_batch_dir, self.state.batch_id)
        self.worker = threading.Thread(target=self._worker_run, daemon=True)
        self.worker.start()
        self._refresh_buttons()

    def _focus_asset(self, task, asset):
        self._focus_asset_pair = (task, asset)
        self._show_asset_preview(task, asset)



    def _video_show_frame(self, idx):
        vid = getattr(self, '_video', None)
        if not vid:
            return
        try:
            upper = int(float(self.seek.cget('to')))
        except Exception:
            upper = len(vid.frame_files) - 1
        idx = max(0, min(len(vid.frame_files) - 1, min(idx, upper)))
        self._video_idx = idx
        self._preview_source = self._image_cache.get_full(vid.frame_files[idx], max_px=1000)
        self._render_preview()
        if vid.duration:
            t = idx / vid.fps if vid.fps else 0
            self.time_label.configure(text='%.1f / %.1f s' % (t, vid.duration))
        # set() 会再次触发 command，用标志避免递归
        if not getattr(self, '_in_seek', False):
            self._in_seek = True
            try:
                self.seek.set(idx)
            except tk.TclError:
                pass
            finally:
                self._in_seek = False

    def _video_toggle(self):
        if getattr(self, '_audio_mode', False):
            self._audio_toggle()
            return
        if getattr(self, '_video_playing', False):
            self._stop_video()
            return
        vid = getattr(self, '_video', None)
        if not vid:
            return
        self._video_playing = True
        self.play_btn.configure(text='⏸ 暂停')

        def advance():
            if not self._video_playing:
                return
            nxt = self._video_idx + 1
            if nxt >= len(vid.frame_files):
                self._stop_video()
                return
            self._video_show_frame(nxt)
            self._video_job = self.root.after(int(1000 / max(1, vid.fps)), advance)

        self._video_job = self.root.after(int(1000 / max(1, vid.fps)), advance)

    def _audio_toggle(self):
        if not getattr(self, '_audio_ready', False):
            return
        if getattr(self, '_audio_playing', False):
            self._stop_video()
            return
        self._audio_playing = True
        self.play_btn.configure(text='⏸ 暂停')
        self._audio.play()
        # 用 after 在时长后自动复位按钮
        dur = int((getattr(self._audio, 'duration', 0) or 0) * 1000)
        if dur > 0:
            self._audio_job = self.root.after(dur, lambda: self._stop_video())

    def _stop_video(self):
        job = getattr(self, '_audio_job', None)
        if job:
            try: self.root.after_cancel(job)
            except tk.TclError: pass
            self._audio_job = None
        self._video_playing = False
        self._audio_playing = False
        if self._video_job:
            try:
                self.root.after_cancel(self._video_job)
            except Exception:
                pass
            self._video_job = None
        try:
            if getattr(self, '_audio', None) is not None:
                self._audio.stop()
        except Exception:
            pass
        try:
            self.play_btn.configure(text='播放 / 核对 ↗')
        except Exception:
            pass

    def _video_seek(self, val):
        if getattr(self, '_in_seek', False):
            return  # 由 _video_show_frame 程序化设置时不再回调
        vid = getattr(self, '_video', None)
        if not vid:
            return
        self._stop_video()
        try:
            idx = int(float(val))
        except (TypeError, ValueError):
            return
        self._video_show_frame(idx)

    def _enlarge_current(self):
        pair = getattr(self, '_focus_asset_pair', None)
        if not pair:
            return
        task, asset = pair
        rec = self.state.get_asset_record(task, asset) if self.state else None
        if not rec or rec.get('download_status') not in OK_STATUSES or not rec.get('relative_path'):
            messagebox.showinfo('尚未就绪', '该素材尚未成功下载，无法放大查看。')
            return
        full = os.path.join(self.current_batch_dir or self.out_entry.get().strip() or '.',
                            rec['relative_path'])
        if asset['role'] != ROLE_IMAGE:
            open_path(full, select=False)
            return
        self._open_zoom_viewer(task, asset, full)


    def _locate_current(self):
        pair = getattr(self, '_focus_asset_pair', None)
        if not pair:
            return
        task, asset = pair
        rec = self.state.get_asset_record(task, asset) if self.state else None
        folder = self._attachment_dir(task)
        if rec and rec.get('relative_path') and os.path.isfile(
                os.path.join(self.current_batch_dir or self.out_entry.get().strip() or '.',
                             rec['relative_path'])):
            full = os.path.join(self.current_batch_dir or self.out_entry.get().strip() or '.',
                                rec['relative_path'])
            try:
                open_path(full, select=True)
            except Exception as exc:
                messagebox.showerror('打开失败', str(exc))
        elif os.path.isdir(folder):
            try:
                open_path(folder)
            except Exception as exc:
                messagebox.showerror('打开失败', str(exc))
        else:
            messagebox.showinfo('尚未生成', '本题附件目录还没有文件，请先收取。')

    def _system_play_current(self):
        pair = getattr(self, '_focus_asset_pair', None)
        if not pair:
            return
        task, asset = pair
        rec = self.state.get_asset_record(task, asset) if self.state else None
        if not rec or rec.get('download_status') not in OK_STATUSES or not rec.get('relative_path'):
            messagebox.showinfo('尚未就绪', '该素材尚未成功下载，无法用系统播放器打开。')
            return
        full = os.path.join(self.current_batch_dir or self.out_entry.get().strip() or '.',
                            rec['relative_path'])
        try:
            open_path(full)
        except Exception as exc:
            messagebox.showerror('打开失败', str(exc))

    def _open_asset_link(self):
        pair = getattr(self, '_focus_asset_pair', None)
        if not pair:
            return
        url = pair[1].get('url')
        if not url:
            messagebox.showinfo('无链接', '该素材没有记录原链接。')
            return
        webbrowser.open(url)

    # -------------------------------------------------------------- 文字页签
    def _fill_detail(self, task):
        # 恢复滚动位置
        mem = self._scroll_memory.get(identity.task_key(task), {})
        for key in ('instruction', 'annotation', 'caption'):
            tb = self._tabs[key]['text']
            tb.configure(state=tk.NORMAL)
            tb.delete('1.0', tk.END)
            content = task.get(self._tab_field(key), '') or ''
            if key == 'instruction' and not content.strip():
                content = '（原表为空，未补写）'
            if key == 'caption' and not content.strip():
                content = '（回扫模式未带入已有caption）'
            tb.insert(tk.END, content)
            tb.configure(state=tk.DISABLED)
            if key in mem:
                tb.yview_moveto(mem[key])
        self._refresh_tab_visibility()

    def _tab_field(self, key):
        return {'instruction': 'original_instruction',
                'annotation': 'machine_annotation',
                'caption': 'existing_caption'}[key]


    def _copy_current_tab(self):
        task = self._selected_task()
        if not task:
            return
        idx = self.nb.index(self.nb.select()) if self.nb.select() else 0
        key = ['instruction', 'annotation', 'caption'][idx]
        text = task.get(self._tab_field(key), '') or ''
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()
        self._set_status('已复制「%s」页签内容（%d 字符）。' % (key, len(text)), COLOR['ready'])

    def _tab_search(self, tb, q):
        tb.tag_remove('hl', '1.0', tk.END)
        if not q:
            return
        start = '1.0'
        first = None
        while True:
            pos = tb.search(q, start, stopindex=tk.END)
            if not pos:
                break
            end = '%s+%dc' % (pos, len(q))
            tb.tag_add('hl', pos, end)
            if first is None:
                first = pos
            start = end
        tb.tag_config('hl', background='#ffe066')
        if first:
            tb.see(first)
            tb.mark_set(tk.INSERT, first)

    def _tab_search_next(self, tb, q):
        self._tab_search(tb, q)

    @staticmethod
    def _is_resume_cache_dir(path):
        if not path:
            return False
        try:
            from pathlib import Path
            p = Path(path).resolve()
            dd = data_dir().resolve()
            return p == (dd / 'resume-batch') or p.parent == (dd / 'resume-batches')
        except OSError:
            return False

    def _carry_over_existing_batch(self, prev_state, prev_batch_dir, new_state, new_batch_dir):
        """切换输出根目录新建批次时，无损继承旧批次已落盘素材记录与全部审稿元数据，绝不把旧题打回未下载。"""
        import shutil
        if not prev_state or not prev_batch_dir or not os.path.isdir(prev_batch_dir):
            return
        try:
            for fname in os.listdir(prev_batch_dir):
                if not (fname.startswith('_r2v') and fname.endswith('.json')) or fname == STATE_FILENAME:
                    continue
                src_meta = os.path.join(prev_batch_dir, fname)
                dst_meta = os.path.join(new_batch_dir, fname)
                if os.path.isfile(src_meta) and not os.path.exists(dst_meta):
                    shutil.copy2(src_meta, dst_meta)
        except OSError:
            pass
        for attr in ('_marker_root', '_view_path', '_draft_root', '_sections_root', '_section_runs_root'):
            if hasattr(self, attr):
                setattr(self, attr, None)
        if self._is_resume_cache_dir(prev_batch_dir):
            return
        for task in self.tasks:
            for asset in task.get('assets', ()):
                old_rec = prev_state.get_asset_record(task, asset)
                if not old_rec or old_rec.get('download_status') not in OK_STATUSES:
                    continue
                rel = old_rec.get('relative_path') or ''
                candidates = []
                if rel:
                    candidates.append(os.path.join(prev_batch_dir, rel))
                    candidates.append(os.path.join(prev_batch_dir, prev_state.task_dirname(task), rel))
                candidates.append(os.path.join(
                    prev_batch_dir, prev_state.task_dirname(task), '附件',
                    prev_state.asset_safe_name(task, asset)))
                src_file = next((p for p in candidates if os.path.isfile(p) and os.path.getsize(p) > 0), None)
                if not src_file:
                    continue
                dst_attach = os.path.join(new_batch_dir, new_state.task_dirname(task), '附件')
                dst_file = os.path.join(dst_attach, os.path.basename(src_file))
                try:
                    os.makedirs(dst_attach, exist_ok=True)
                    if not os.path.isfile(dst_file):
                        try:
                            os.link(src_file, dst_file)
                        except OSError:
                            shutil.copy2(src_file, dst_file)
                    migrated_rec = dict(old_rec)
                    migrated_rec['relative_path'] = os.path.relpath(dst_file, new_batch_dir)
                    new_state.update_asset_record(task, asset, migrated_rec)
                except OSError:
                    continue

    # -------------------------------------------------------------- 收取
    def _start_intake(self, confirm_unbound=True):
        if self.downloader and not self.worker_done:
            messagebox.showinfo('提示', '本批收取正在进行中，新增任务可用「补下/重试」收取。')
            return
        if not self.tasks:
            messagebox.showinfo('空任务', '请先粘贴并解析任务。')
            return
        if self._is_resume_cache_dir(self.current_batch_dir):
            target_batch = getattr(self, '_resume_target_batch', None)
            if target_batch and os.path.isdir(target_batch):
                from intake.resume import reconnect
                reconnect(self, target_batch)
        out_root = self.out_entry.get().strip()
        if not out_root:
            self._choose_dir()
            out_root = self.out_entry.get().strip()
            if not out_root:
                return
        unbinding = [t for t in self.tasks if t.get('original_row') is None]
        if unbinding and confirm_unbound:
            msg = '有 %d 题尚未绑定原表行号（%s）。仍要继续吗？未绑定题的目录将用「待绑定」命名。' % (
                len(unbinding), '、'.join(t['sample_id'] for t in unbinding[:5]))
            if not messagebox.askyesno('行号待绑定', msg):
                return
        # Each task has its own stable identity and download directory.
        try:
            os.makedirs(out_root, exist_ok=True)
        except OSError as exc:
            messagebox.showerror('无法创建输出目录', str(exc))
            return
        has_real_batch = bool(
            self.state and self.current_batch_dir
            and not self._is_resume_cache_dir(self.current_batch_dir)
            and os.path.isdir(self.current_batch_dir)
        )
        reuse = False
        if has_real_batch:
            cur_real = os.path.realpath(self.current_batch_dir)
            out_real = os.path.realpath(out_root)
            explicit_out = getattr(self, '_explicit_out_root', None)
            explicit_switch = bool(
                explicit_out and explicit_out == out_real
                and out_real not in (cur_real, os.path.dirname(cur_real))
            )
            reuse = not explicit_switch
        prev_state = self.state
        prev_batch_dir = self.current_batch_dir
        if reuse:
            batch_dir = self.current_batch_dir
            batch_id = self.state.batch_id
            out_root = os.path.dirname(os.path.abspath(batch_dir))
            self._set_out_path(out_root)
        else:
            batch_id = time.strftime('%Y%m%d_%H%M%S')
            batch_dir = os.path.join(out_root, 'R2V任务_%s' % batch_id)
            os.makedirs(batch_dir, exist_ok=True)
            self.state = BatchState(batch_dir, batch_id=batch_id,
                                    table_name=self.config.get('table_name', ''))
        self._explicit_out_root = None
        self.current_batch_dir = batch_dir
        self.config['output_root'] = os.path.abspath(out_root)
        save_config(self.config)
        for task in self.tasks:
            if identity.task_key(task) not in self.state.tasks:
                self.state.register_task(task)
            else:
                self.state.tasks[identity.task_key(task)] = task
        if not reuse and prev_state is not None and prev_batch_dir:
            self._carry_over_existing_batch(prev_state, prev_batch_dir, self.state, batch_dir)
        self.state.save()
        if self.logger is not None:
            try:
                self.logger.close()
            except Exception:
                pass
        self.logger = export.BatchLogger(batch_dir, batch_id)
        for note in self.notes:
            self.logger.log('备注：%s' % note)
        active_tasks = [t for t in self.tasks if t.get('task_status', 'active') == 'active']
        pending_tasks = pick_retry(self.state, active_tasks)
        if not pending_tasks:
            self._all_assets_already_ready = True
            self.total_files = sum(len(t['assets']) for t in active_tasks)
            self.done_files = self.total_files
            self.progress.configure(maximum=max(1, self.total_files), value=self.done_files)
            self.progress_label.configure(text='%d/%d' % (self.done_files, self.total_files))
            self._rebuild_list()
            self._set_status('全部素材已在本地就绪，无需重复下载。', COLOR['ready'])
            return
        self._all_assets_already_ready = False
        self.total_files = sum(len(t['assets']) for t in pending_tasks)
        self.done_files = 0
        self.progress.configure(maximum=max(1, self.total_files), value=0)
        self.progress_label.configure(text='0/%d' % self.total_files)
        self._rebuild_list()
        self._run_downloader(only_failed=False, tasks_override=pending_tasks)

    def _run_downloader(self, only_failed, tasks_override=None):
        if self.state is None:
            messagebox.showerror('无批次', '请先开始收取以建立批次。')
            return
        if self.logger is None or self.logger._fh.closed:
            self.logger = export.BatchLogger(self.current_batch_dir, self.state.batch_id)
        tasks = self.tasks if tasks_override is None else tasks_override
        tasks = [task for task in tasks if task.get('task_status','active')=='active']
        if only_failed:
            picked = pick_retry(self.state, tasks)
            if not picked:
                messagebox.showinfo('无需重试', '没有失败或缺失的素材。')
                return
            tasks = picked
            self.total_files = sum(len(t['assets']) for t in tasks)
            self.done_files = 0
            self.progress.configure(maximum=max(1, self.total_files), value=0)
            self.progress_label.configure(text='0/%d' % self.total_files)
        self.downloader = BatchDownloader(
            tasks, self.current_batch_dir, self.state,
            concurrency=int(self.config.get('concurrency', 3)),
            deep=bool(self.config.get('deep_check', False)),
            progress_cb=self._on_event)
        self.worker_done = False
        self._batch_finalized = False
        self.worker = threading.Thread(target=self._worker_run, daemon=True)
        self.worker.start()
        self._refresh_buttons()
        self._set_status('收取中：可继续切换题目、复制已就绪内容、追加新任务。', COLOR['running'])

    def _worker_run(self):
        try:
            self.downloader.run()
        except Exception as exc:
            self.events.put({'type': 'batch_error', 'error': str(exc)})
        finally:
            self.events.put({'type': 'worker_exit'})

    def _cancel_intake(self):
        if self.downloader:
            self.downloader.cancel()
            self._set_status('正在停止下载，已完成文件保留，界面可继续操作。', COLOR['warn'])

    # -------------------------------------------------------------- 事件
    def _on_event(self, event):
        self.events.put(event)



    def _handle_core_event(self, ev):
        if ev.get('type')=='resume_media_missing':
            self._startup_notice='已恢复本机稿件；素材目录暂不可用，接回目录后将自动检查，也可通过更多打开原批次。';return
        if ev.get('type')=='resume_initial_ready':
            if self.state is None:
                self.state=BatchState.load(ev['path'])
                if self.state:
                    self.current_batch_dir=ev['path'];self.tasks=self.state.restore_tasks()
                    parent_dir=os.path.dirname(os.path.abspath(ev['path']))
                    self._set_out_path(parent_dir)
                    self.config['output_root']=parent_dir
                    self._startup_notice='已恢复上次批次。';self._rebuild_list()
                    from intake.resume import checkpoint
                    checkpoint(self)
            return
        if ev.get('type')=='resume_media_ready':
            from intake.resume import reconnect
            reconnect(self,ev['path']);return

        etype = ev.get('type')
        if etype == 'review_transfer_done':
            self._transfer_done(ev)
            return
        if etype == 'file_progress':
            got, total = ev.get('bytes'), ev.get('total')
            text = ('%s/%s' % (_fmt_bytes(got), _fmt_bytes(total)) if total
                    else '%s（无总长度）' % _fmt_bytes(got))
            self._set_status('下载中 %s#%s：%s' % (ev.get('role'), ev.get('index'), text),
                             COLOR['running'])
            return
        if etype == 'file_retry':
            self._set_status('第%s次失败（%s），重试中…' % (ev.get('attempt'), ev.get('error')),
                             COLOR['warn'])
            return
        if etype == 'file_done':
            self.done_files += 1
            self.progress.configure(value=min(self.done_files, self.total_files))
            self.progress_label.configure(text='%d/%d' % (min(self.done_files, self.total_files),
                                                         self.total_files))
            if self.logger is not None:
                if ev.get('status') == ST_FAILED:
                    self.logger.log('失败 %s %s#%s：%s' % (ev.get('task_key'), ev.get('role'),
                                       ev.get('index'), ev.get('error')))
                else:
                    self.logger.log('完成 %s %s#%s %s bytes=%s' % (ev.get('task_key'),
                                       ev.get('role'), ev.get('index'), ev.get('status'),
                                       ev.get('bytes')))
            if ev.get('status') != ST_FAILED:
                self._maybe_finalize_task(ev.get('task_key'))
            # 仅增量刷新该行；不整表重建，避免打断输入/阅读
            self._incremental_status(ev.get('task_key'))
            # 若当前正查看该题，刷新素材卡片状态（不重置文字滚动）
            cur = self._selected_task()
            if cur and identity.task_key(cur) == ev.get('task_key'):
                self._fill_cards(cur)
            self._refresh_buttons()
            return
        if etype in ('batch_done', 'batch_error', 'worker_exit', 'task_started', 'file_started'):
            if etype in ('batch_done', 'batch_error', 'worker_exit'):
                self._on_worker_exit(ev)
            self._refresh_buttons()

    def _overall_counts(self):
        """整批真实文件计数：已就绪 / 总数 / 失败 / 本地缺失 / 未完成。"""
        ok = failed = missing = pending = total = 0
        for task in self.tasks:
            for a in task['assets']:
                total += 1
                if self.state is None:
                    pending += 1
                    continue
                st = self.state.real_status(task, a)
                if st in OK_STATUSES:
                    ok += 1
                elif st == ST_FAILED:
                    failed += 1
                elif st == ST_MISSING:
                    missing += 1
                else:
                    pending += 1
        return {'ok': ok, 'total': total, 'failed': failed,
                'missing': missing, 'pending': pending}

    def _counts_text(self):
        c = self._overall_counts()
        return ('已下载 %d/%d · 失败 %d 项 · 本地缺失 %d 项 · 未完成 %d 项'
                % (c['ok'], c['total'], c['failed'], c['missing'], c['pending']))

    def _on_worker_exit(self, ev):
        if getattr(self, '_batch_finalized', False):
            return
        self._batch_finalized = True
        self.worker_done = True
        self._refresh_buttons()
        if not self.state:
            return
        try:
            if ev.get('type') == 'batch_error':
                self._set_status('收取器内部错误：%s（已完成文件保留，可重试失败项）' % ev.get('error'),
                                 COLOR['failed'])
                self.logger.log('内部错误：%s' % ev.get('error'))
            else:
                ok, failed, reused = (ev.get('ok'), ev.get('failed'), ev.get('reused'))
                miss = self.state.verify_files()
                self._set_status('本批结束：%s · 复用 %s · 耗时 %s 秒。'
                                 % (self._counts_text(), reused, ev.get('seconds')),
                                 COLOR['failed'] if (failed or miss.get('missing')) else COLOR['ready'])
                self.logger.log('本批结束 ok=%s failed=%s reused=%s missing=%s seconds=%s'
                                % (ok, failed, reused, miss.get('missing', 0), ev.get('seconds')))
                self.state.finished = True
            export.write_batch_manifest(self.state, self.tasks, self.current_batch_dir)
            export.write_result_report(self.state, self.tasks, self.current_batch_dir,
                                       manual_name=self.config.get('manual_name',
                                                                   MANUAL_NAME_DEFAULT))
            self.state.save()
            self.logger.close()
        except Exception as exc:
            self._set_status('收尾写出失败：%s' % exc, COLOR['failed'])
        finally:
            self._rebuild_list()
            self._refresh_buttons()

    def _maybe_finalize_task(self, task_key):
        for task in self.tasks:
            if identity.task_key(task) != task_key:
                continue
            records = self.state.asset_records.get(task_key, {})
            if not task['assets'] or len(records) < len(task['assets']):
                return
            if not all(r.get('download_status') in OK_STATUSES + (ST_FAILED,)
                       for r in records.values()):
                return
            task_dir = self._task_dir(task)
            try:
                export.write_send_text(task, self.state, task_dir,
                                       manual_name=self.config.get('manual_name',
                                                                   MANUAL_NAME_DEFAULT))
                export.write_task_manifest(task, self.state, task_dir,
                                           manual_name=self.config.get('manual_name',
                                                                       MANUAL_NAME_DEFAULT))
                self.state.save()
            except OSError as exc:
                self._set_status('写出本题文件失败：%s' % exc, COLOR['failed'])
            return

    # -------------------------------------------------------------- 按钮


    def _batch_retry(self):
        self._run_downloader(only_failed=True)

    def _batch_open_folders(self):
        for iid in self._batch_selected:
            for t in self.tasks:
                if identity.task_key(t) == iid:
                    folder = self._attachment_dir(t)
                    if os.path.isdir(folder):
                        try:
                            open_path(folder)
                        except Exception:
                            pass

    def _batch_copy(self):
        parts = []
        for iid in self._batch_selected:
            for t in self.tasks:
                if identity.task_key(t) == iid:
                    txt, _ = export.build_send_text(
                        t, self.state,
                        manual_name=self.config.get('manual_name', MANUAL_NAME_DEFAULT))
                    parts.append('===== 第%s行 %s%s =====\n%s'
                                 % (t.get('original_row'), t['sample_id'],
                                    '（回扫·含待复核已有稿）' if t.get('mode') == 'rescan' else '',
                                    txt))
        if not parts:
            return
        full = '\n\n'.join(parts)
        self.root.clipboard_clear()
        self.root.clipboard_append(full)
        self._set_status('已复制 %d 题发送文本（以分隔线明确分开，未混为正文）。' % len(parts),
                         COLOR['ready'])

    def _batch_clear(self):
        for iid in list(self._batch_selected):
            self._batch_selected.discard(iid)
            if self.tree.exists(iid):
                self.tree.set(iid, 'sel', '[ ]')
        self._refresh_sel_label()
        self._refresh_batch_bar()

    def _copy_send_text(self):
        task = self._selected_task()
        if not task or not self.state:
            return
        try:
            text, _ = export.build_send_text(
                task, self.state,
                manual_name=self.config.get('manual_name', MANUAL_NAME_DEFAULT))
            path = os.path.join(self._task_dir(task), '发给AI.txt')
            if not os.path.isfile(path):
                export.write_send_text(task, self.state, self._task_dir(task),
                                       manual_name=self.config.get('manual_name',
                                                                   MANUAL_NAME_DEFAULT))
        except (OSError, KeyError) as exc:
            messagebox.showerror('写出失败', str(exc))
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._show_toast('已复制 %d 字符' % len(text))
        self._set_status('已复制第%s行 %s 的发送文本。' % (task.get('original_row'), task['sample_id']),
                         COLOR['ready'])

    def _retry_failed(self):
        if not self.state:
            return
        self._run_downloader(only_failed=True)

    def _set_out_path(self, path):
        """写输出目录显示框。Tk 会静默阻止对 readonly entry 的程序化写入，故先切回可写。"""
        self.out_entry.configure(state=tk.NORMAL)
        self.out_entry.delete(0, tk.END)
        self.out_entry.insert(0, path)
        self.out_entry.configure(state='readonly')

    def _choose_dir(self, path=None):
        # Webview 版本从原生目录框拿到 path 后传入，避免在无 Tk root 的进程里弹框。
        path = path or filedialog.askdirectory(title='选择输出目录（建议固定一个）')
        if path:
            if os.path.isfile(os.path.join(path, STATE_FILENAME)):
                path = os.path.dirname(os.path.abspath(path))
            self._set_out_path(path)
            self._explicit_out_root = os.path.realpath(path)
            self.config['output_root'] = path
            save_config(self.config)
            self._startup_notice = ''

    def _open_batch_dir(self):
        if not self.current_batch_dir or not os.path.isdir(self.current_batch_dir):
            messagebox.showinfo('尚无批次', '还没有收取批次目录。')
            return
        try:
            open_path(self.current_batch_dir)
        except Exception as exc:
            messagebox.showerror('打开失败', str(exc))

    def _open_manual(self):
        manual = self.config.get('manual_path')
        if not manual or not os.path.isfile(manual):
            manual = filedialog.askopenfilename(
                title='选择现行标注手册（只需设置一次）',
                filetypes=[('Markdown', '*.md'), ('所有文件', '*.*')])
            if not manual:
                return
            self.config['manual_path'] = manual
            self.config['manual_name'] = os.path.basename(manual)
            save_config(self.config)
        try:
            open_path(manual)
        except Exception as exc:
            messagebox.showerror('打开失败', str(exc))

    # -------------------------------------------------------------- 编辑行号/编号/备注
    def _edit_selected(self, field, value):
        task = self._selected_task()
        if not task:
            return
        self._edit_task(task, field, value)

    def _edit_task(self, task, field, value):
        """改某一道题的行号/显示编号/备注。内部身份 task_uid 不变，所以不串题、不重下。"""
        if field in ('original_row','display_id'):
            from intake.row_identity import set_identity
            try:
                result=set_identity(self,task,str(value).strip() if field=='original_row' else str(task.get('original_row') or ''),str(value).strip() if field=='display_id' else task.get('display_id') or '')
                self._set_status(result)
                return True
            except Exception as exc:
                self._set_status('行号未修改：'+str(exc),COLOR['warn'])
                return False
        if field == 'note':
            task['note'] = value.strip() or None
        if self.state is not None:
            self.state.register_task(task)
            self.state.save()
        self._rebuild_list()
        return True

    # -------------------------------------------------------------- 恢复

    def _refresh_files(self):
        """手动复检磁盘真实文件状态并刷新列表。"""
        if self.state is None:
            return
        summ = self.state.verify_files()
        self._rebuild_list()
        self._set_status('复检完成：就绪 %s，失败 %s，本地缺失 %s，未完成 %s。'
                         % (summ.get('ok'), summ.get('failed'), summ.get('missing'),
                            summ.get('pending')),
                         COLOR['failed'] if summ.get('failed') or summ.get('missing')
                         else COLOR['ready'])

    def _restore_last_batch(self):
        try:
            self._restore_last_batch_available()
        except Exception as exc:
            # 批次数据可能带历史脏字段（非数字行号等）；恢复失败不能拖垮整个客户端。
            import logging
            logging.exception('恢复上次批次失败')
            self._startup_notice = ('恢复上次批次时遇到问题，原文件未改动。可在「更多 → 下载目录」'
                                    '重新选择原目录，再通过「打开已有批次」恢复任务。')
            self._set_info([self._startup_notice, '%s: %s' % (type(exc).__name__, exc)])
            self._set_status(self._startup_notice)

    def _restore_last_batch_available(self):
        out_root = self.config.get('output_root')
        if not out_root or not os.path.isdir(out_root):
            return
        candidates = []
        for name in os.listdir(out_root):
            state_path = os.path.join(out_root, name, STATE_FILENAME)
            if os.path.isfile(state_path):
                candidates.append((os.path.getmtime(state_path), name))
        if not candidates:
            return
        candidates.sort(reverse=True)
        batch_dir = os.path.join(out_root, candidates[0][1])
        state = BatchState.load(batch_dir)
        if not state:
            return
        # 真实文件复检：曾成功但缺失的标为「本地缺失」
        miss = state.verify_files()
        unfinished = miss.get('pending', 0) or miss.get('failed', 0) or miss.get('missing', 0)
        msg = ('发现上次批次 %s（就绪 %s / 失败 %s / 缺失 %s）。\n恢复任务列表并只处理未完成素材？'
               % (state.batch_id, miss.get('ok', 0), miss.get('failed', 0), miss.get('missing', 0)))
        if messagebox.askyesno('恢复上次批次', msg):
            self.current_batch_dir = batch_dir
            self.state = state
            self.tasks = state.restore_tasks()
            self._set_out_path(out_root)
            self.logger = export.BatchLogger(batch_dir, state.batch_id)
            self.total_files = sum(len(t['assets']) for t in self.tasks)
            self.done_files = miss.get('ok', 0)
            self.progress.configure(maximum=max(1, self.total_files), value=min(self.done_files, self.total_files))
            self.progress_label.configure(text='%d/%d' % (self.done_files, self.total_files))
            self._set_info(['已恢复批次 %s：%d 题。' % (state.batch_id, len(self.tasks)),
                            ('有未完成/缺失素材，点「补下/重试」即可只补这些。'
                             if unfinished else '全部素材均已就绪。')])
            self._set_status('已恢复批次 %s（缺失 %s 项已标出）。'
                             % (state.batch_id, miss.get('missing', 0)), COLOR['ready'])
            self._rebuild_list()
        else:
            self._set_info(['上次批次 %s 未恢复，可在输出目录中手动查看。' % state.batch_id])


def _fmt_bytes(n):
    if n is None:
        return '?'
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return '%.1f%s' % (n, unit) if unit != 'B' else '%dB' % n
        n /= 1024


def main():
    enable_dpi_awareness()
    try:
        root = tk.Tk()
        root.withdraw()
    except Exception as exc:
        fatal_dialog('无法创建窗口（tkinter 不可用）：%s' % exc)
        return
    try:
        tool=App(root)
        root.after(300,tool._launch_workspace)
        root.mainloop()
    except Exception as exc:
        import traceback
        detail = traceback.format_exc()
        try:
            log_path = str(data_dir() / '启动错误.log')
            with open(log_path, 'w', encoding='utf-8') as fh:
                fh.write(detail)
        except OSError:
            log_path = '（日志写入失败）'
        fatal_dialog('启动时出错：%s\n\n详细日志：%s\n请把该文件发给制作者。' % (exc, log_path))


if __name__ == '__main__':
    main()
