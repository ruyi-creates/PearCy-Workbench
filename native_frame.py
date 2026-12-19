"""Windows sizing/snap support behind the application's single custom toolbar."""
import ctypes
from ctypes import wintypes as w
import logging


def configure_webview_drag():
    """WebView requires non-client regions enabled BEFORE the first navigation."""
    from webview.platforms.edgechromium import EdgeChrome
    if getattr(EdgeChrome, '_r2v_drag_configured', False):return
    original = EdgeChrome.on_webview_ready
    def ready(browser, sender, args):
        if args.IsSuccess:
            try:
                sender.CoreWebView2.Settings.IsNonClientRegionSupportEnabled = True
                browser.pywebview_window._r2v_system_drag = True
            except Exception:
                logging.exception('Native drag regions unavailable; using move bridge')
        return original(browser, sender, args)
    EdgeChrome.on_webview_ready = ready
    EdgeChrome._r2v_drag_configured = True


class MINMAXINFO(ctypes.Structure):
    _fields_ = [(name, w.POINT) for name in
                ('reserved', 'max_size', 'max_position', 'min_track', 'max_track')]


class MONITORINFO(ctypes.Structure):
    _fields_ = [('size', w.DWORD), ('monitor', w.RECT), ('work', w.RECT), ('flags', w.DWORD)]


class NativeFrame:
    """Install and retain a subclass on the owning WinForms UI thread."""
    def __init__(self, window):
        self.window = window
        self.hwnd = None
        self._callback = None
        self._tile_restore = None
        self._system_drag = False
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.common = ctypes.WinDLL('comctl32', use_last_error=True)
        ptr = ctypes.c_ssize_t
        self._proc_type = ctypes.WINFUNCTYPE(ptr, w.HWND, w.UINT, w.WPARAM, w.LPARAM,
                                            ctypes.c_size_t, ctypes.c_size_t)
        for name, result, args in (
            ('GetWindowLongPtrW', ptr, [w.HWND, ctypes.c_int]),
            ('SetWindowLongPtrW', ptr, [w.HWND, ctypes.c_int, ptr]),
            ('GetWindowRect', w.BOOL, [w.HWND, ctypes.POINTER(w.RECT)]),
            ('SetWindowPos', w.BOOL, [w.HWND, w.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, w.UINT]),
            ('IsZoomed', w.BOOL, [w.HWND]),
            ('GetDpiForWindow', w.UINT, [w.HWND]),
            ('MonitorFromWindow', w.HMONITOR, [w.HWND, w.DWORD]),
            ('GetMonitorInfoW', w.BOOL, [w.HMONITOR, ctypes.POINTER(MONITORINFO)]),
            ('PostMessageW', w.BOOL, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
            ('SendMessageW', ptr, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
            ('ReleaseCapture', w.BOOL, []),
            ('GetAsyncKeyState', ctypes.c_short, [ctypes.c_int]),
            ('GetCursorPos', w.BOOL, [ctypes.POINTER(w.POINT)]),
        ):
            fn = getattr(self.user, name); fn.restype = result; fn.argtypes = args
        self.common.SetWindowSubclass.argtypes = [w.HWND, self._proc_type,
                                                 ctypes.c_size_t, ctypes.c_size_t]
        self.common.SetWindowSubclass.restype = w.BOOL
        self.common.RemoveWindowSubclass.argtypes = [w.HWND, self._proc_type, ctypes.c_size_t]
        self.common.DefSubclassProc.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        self.common.DefSubclassProc.restype = ptr

    def _ui(self, action):
        from System import Action
        form = self.window.native
        if form.InvokeRequired:
            form.Invoke(Action(action))
        else:
            action()

    def install(self):
        def attach():
            self.hwnd = int(self.window.native.Handle.ToInt64())
            self._callback = self._proc_type(self._message)
            if not self.common.SetWindowSubclass(self.hwnd, self._callback, 0x523256, 0):
                raise ctypes.WinError(ctypes.get_last_error())
            # Keep real sizing, system-menu and maximize styles for shell snap.
            # WM_NCCALCSIZE removes their drawing, leaving our existing toolbar.
            style = self.user.GetWindowLongPtrW(self.hwnd, -16)
            self.user.SetWindowLongPtrW(self.hwnd, -16, style | 0x00CF0000)
            self.user.SetWindowPos(self.hwnd, None, 0, 0, 0, 0, 0x0037)
        self._ui(attach)
        self.enable_drag_regions()

    def enable_drag_regions(self):
        def enable():
            try:
                core = self.window.native.browser.webview.CoreWebView2
                if core:
                    core.Settings.IsNonClientRegionSupportEnabled = True
                    self._system_drag = True
            except (AttributeError, NotImplementedError):
                logging.info('WebView native drag regions unavailable; use move bridge')
        self._ui(enable)

    def monitor(self):
        info = MONITORINFO(); info.size = ctypes.sizeof(info)
        if not self.user.GetMonitorInfoW(self.user.MonitorFromWindow(self.hwnd, 2),
                                         ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        return info

    def _message(self, hwnd, msg, wp, lp, subclass_id, data):
        try:
            if msg == 0x0083 and wp:  # WM_NCCALCSIZE: custom client frame
                if self.user.IsZoomed(hwnd):
                    rect = w.RECT.from_address(lp)
                    work = self.monitor().work
                    rect.left, rect.top, rect.right, rect.bottom = (
                        work.left, work.top, work.right, work.bottom)
                return 0
            if msg == 0x0024:  # WM_GETMINMAXINFO: respect taskbar & per-monitor DPI
                result = self.common.DefSubclassProc(hwnd, msg, wp, lp)
                mm = MINMAXINFO.from_address(lp); info = self.monitor()
                mm.max_position.x = info.work.left - info.monitor.left
                mm.max_position.y = info.work.top - info.monitor.top
                mm.max_size.x = info.work.right - info.work.left
                mm.max_size.y = info.work.bottom - info.work.top
                dpi = self.user.GetDpiForWindow(hwnd) or 96
                mm.min_track.x = round(480 * dpi / 96)
                mm.min_track.y = round(420 * dpi / 96)
                return result
            if msg == 0x0084 and not self.user.IsZoomed(hwnd):  # WM_NCHITTEST
                rect = w.RECT(); self.user.GetWindowRect(hwnd, ctypes.byref(rect))
                x = ctypes.c_short(lp & 0xffff).value
                y = ctypes.c_short((lp >> 16) & 0xffff).value
                edge = max(6, round(6 * (self.user.GetDpiForWindow(hwnd) or 96) / 96))
                left, right = x < rect.left + edge, x >= rect.right - edge
                top, bottom = y < rect.top + edge, y >= rect.bottom - edge
                if top and left: return 13
                if top and right: return 14
                if bottom and left: return 16
                if bottom and right: return 17
                if left: return 10
                if right: return 11
                if top: return 12
                if bottom: return 15
            if msg == 0x0082:  # WM_NCDESTROY
                self.common.RemoveWindowSubclass(hwnd, self._callback, subclass_id)
        except Exception:
            logging.exception('Native frame message failed: %s', msg)
        return self.common.DefSubclassProc(hwnd, msg, wp, lp)

    def state(self):
        return {'maximized': bool(self.hwnd and self.user.IsZoomed(self.hwnd)),
                'systemDrag':self._system_drag}

    def start(self, edge=None):
        hits = {'left':10, 'right':11, 'top':12, 'top-left':13, 'top-right':14,
                'bottom':15, 'bottom-left':16, 'bottom-right':17}
        if edge is not None and edge not in hits:
            raise ValueError('未知窗口边缘')
        def begin():
            # Ignore delayed bridge calls after release; never start a sticky move.
            if not self.user.GetAsyncKeyState(1) & 0x8000:
                return
            if edge is not None and self.user.IsZoomed(self.hwnd):
                return
            self._tile_restore = None
            point = w.POINT(); self.user.GetCursorPos(ctypes.byref(point))
            position = (point.x & 0xffff) | ((point.y & 0xffff) << 16)
            self.user.ReleaseCapture()
            self.user.PostMessageW(self.hwnd, 0x00A1, hits.get(edge, 2), position)
        self._ui(begin)
        return True

    def tile(self, side):
        if side not in ('left', 'right', 'restore'):
            raise ValueError('请选择左半屏、右半屏或还原')
        def place():
            if side == 'restore':
                if self._tile_restore:
                    x, y, width, height = self._tile_restore
                    self._tile_restore = None
                    self.user.SetWindowPos(self.hwnd, None, x, y, width, height, 0x0014)
                elif self.user.IsZoomed(self.hwnd):
                    self.user.SendMessageW(self.hwnd, 0x0112, 0xF120, 0)
                return
            if self.user.IsZoomed(self.hwnd):
                self.user.SendMessageW(self.hwnd, 0x0112, 0xF120, 0)
            rect = w.RECT(); self.user.GetWindowRect(self.hwnd, ctypes.byref(rect))
            if self._tile_restore is None:
                self._tile_restore = (rect.left, rect.top, rect.right-rect.left, rect.bottom-rect.top)
            work = self.monitor().work; middle = work.left + (work.right-work.left)//2
            left, right = (work.left, middle) if side == 'left' else (middle, work.right)
            self.user.SetWindowPos(self.hwnd, None, left, work.top, right-left,
                                   work.bottom-work.top, 0x0014)
        self._ui(place)
        return self.state()
