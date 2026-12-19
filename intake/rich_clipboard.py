"""系统剪贴板：按飞书自己的格式写入纯文本 + 两种 HTML 表示。

macOS 上 Lark/Chromium 复制带色文字时声明的类型是：
    public.html / Apple HTML pasteboard type / public.utf8-plain-text /
    NSStringPboardType
两个 HTML 类型写同一份内容、两种纯文本类型写同一份原文，与飞书复制出的
剪贴板结构 1:1 对齐。

HTML 形态由调用方按粘贴目标选择，二者不能混用（public.html 只能有一份）：
* 飞书文档 -> 扁平片段，``<meta charset>`` 开头，无 <table>；
* 飞书表格 -> 完整 <table>，td 带 data-sheet-value 与逐段带色 span。

不写 public.rtf：飞书不读它，而 AppKit 会把 RTF 色表当 calibrated RGB 再换算
一次，反而可能让颜色与 HTML 通道不一致。浏览器原生 ⌘C 会自行生成一条偏色
RTF（#1F2329 被写成 #181A1F），所以页面内的 copy 事件也必须被前端接管，
只写出精确色值的 HTML。
"""
import sys

APPLE_HTML_TYPE = 'Apple HTML pasteboard type'
NSStringPboardType = 'NSStringPboardType'


def copy_rich_table(text, html):
    """Publish clean plain text plus a colored HTML fragment/table.

    Args:
        text: Plain-text fallback (raw field text or TSV row).
        html: Feishu-shaped HTML fragment, or a table document for Sheets.

    Returns:
        A dict naming the pasteboard types that were written.

    Raises:
        ValueError: If text/html are not strings.
        OSError: If the platform is unsupported or the pasteboard write fails.
    """
    if not isinstance(text, str) or not isinstance(html, str):
        raise ValueError('富文本剪贴板内容格式无效')
    if sys.platform == 'win32':
        return _copy_windows(text, html)
    if sys.platform != 'darwin':
        raise OSError('此系统不支持带字色复制')
    return _copy_mac(text, html)


def _copy_mac(text, html):
    """Write exactly the four flavors Lark itself puts on the pasteboard."""
    from AppKit import (NSPasteboard, NSPasteboardTypeString,
                        NSPasteboardTypeHTML)
    from Foundation import NSString, NSUTF8StringEncoding

    board = NSPasteboard.generalPasteboard()
    types = [NSPasteboardTypeString, NSStringPboardType,
             NSPasteboardTypeHTML, APPLE_HTML_TYPE]
    board.declareTypes_owner_(types, None)

    plain_ok = (board.setString_forType_(text, NSPasteboardTypeString) and
                board.setString_forType_(text, NSStringPboardType))
    html_data = NSString.stringWithString_(html).dataUsingEncoding_(NSUTF8StringEncoding)
    html_ok = (board.setData_forType_(html_data, NSPasteboardTypeHTML) and
               board.setData_forType_(html_data, APPLE_HTML_TYPE))
    if not plain_ok or not html_ok:
        raise OSError('系统未能写入富文本剪贴板，请重试')

    # 立即回读两种 HTML 类型与纯文本，避免只复制了纯文本却提示带颜色复制成功。
    if board.stringForType_(NSPasteboardTypeString) != text:
        raise OSError('系统纯文本剪贴板回读校验失败')
    for flavor in (NSPasteboardTypeHTML, APPLE_HTML_TYPE):
        readback = board.dataForType_(flavor)
        decoded = (NSString.alloc().initWithData_encoding_(readback, NSUTF8StringEncoding)
                   if readback is not None else None)
        if decoded is None or str(decoded) != html:
            raise OSError('系统富文本剪贴板回读校验失败')
    return {'plain_type': str(NSPasteboardTypeString),
            'legacy_plain_type': NSStringPboardType,
            'html_type': str(NSPasteboardTypeHTML),
            'apple_html_type': APPLE_HTML_TYPE}


def _cf_html(html):
    """Wrap HTML in CF_HTML fragment markers, for full docs and bare fragments."""
    start = b'<!--StartFragment-->'
    end = b'<!--EndFragment-->'
    raw = html.encode('utf-8')
    if b'<body>' in raw and b'</body>' in raw:
        body = raw.replace(b'<body>', b'<body>' + start, 1).replace(
            b'</body>', end + b'</body>', 1)
    else:
        body = b'<html><body>' + start + raw + end + b'</body></html>'
    header = 'Version:1.0\r\nStartHTML:%010d\r\nEndHTML:%010d\r\nStartFragment:%010d\r\nEndFragment:%010d\r\n'
    offset = len(header % (0, 0, 0, 0))
    return (header % (offset, offset+len(body), offset+body.index(start)+len(start),
                      offset+body.index(end))).encode('ascii') + body + b'\0'


def _copy_windows(text, html):
    import ctypes as c
    from ctypes import wintypes as w
    user = c.WinDLL('user32', use_last_error=True)
    kernel = c.WinDLL('kernel32', use_last_error=True)
    user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                                    c.c_int, c.c_int, c.c_int, c.c_int,
                                    w.HWND, w.HMENU, w.HINSTANCE, c.c_void_p]
    user.CreateWindowExW.restype = w.HWND
    user.DestroyWindow.argtypes = [w.HWND]
    user.OpenClipboard.argtypes = [w.HWND]
    user.RegisterClipboardFormatW.argtypes = [w.LPCWSTR]
    user.SetClipboardData.argtypes = [w.UINT, w.HANDLE]
    user.SetClipboardData.restype = w.HANDLE
    kernel.GlobalAlloc.argtypes = [w.UINT, c.c_size_t]
    kernel.GlobalAlloc.restype = w.HGLOBAL
    kernel.GlobalLock.argtypes = [w.HGLOBAL]
    kernel.GlobalLock.restype = c.c_void_p
    kernel.GlobalUnlock.argtypes = [w.HGLOBAL]
    kernel.GlobalFree.argtypes = [w.HGLOBAL]
    window = user.CreateWindowExW(0, 'STATIC', None, 0, 0, 0, 0, 0, None, None, None, None)
    if not window:
        raise OSError('系统剪贴板窗口创建失败')
    opened = False
    handles = []
    try:
        rich_type = user.RegisterClipboardFormatW('HTML Format')
        if not rich_type:
            raise OSError('系统富文本剪贴板格式不可用')
        for fmt, payload in [(13, (text+'\0').encode('utf-16-le')),
                             (rich_type, _cf_html(html))]:
            handle = kernel.GlobalAlloc(0x0042, len(payload))
            if not handle:
                raise OSError('系统剪贴板内存不足')
            handles.append((fmt, handle))
            address = kernel.GlobalLock(handle)
            if not address:
                raise OSError('系统剪贴板内存锁定失败')
            c.memmove(address, payload, len(payload))
            kernel.GlobalUnlock(handle)
        opened = bool(user.OpenClipboard(window))
        if not opened:
            raise OSError('剪贴板暂时被占用，请重试')
        if not user.EmptyClipboard():
            raise OSError('无法清空剪贴板')
        while handles:
            fmt, handle = handles[0]
            if not user.SetClipboardData(fmt, handle):
                raise OSError('无法写入系统剪贴板')
            handles.pop(0)
    finally:
        if opened:
            user.CloseClipboard()
        for _, handle in handles:
            kernel.GlobalFree(handle)
        user.DestroyWindow(window)
    return {'plain_type': 'CF_UNICODETEXT', 'html_type': 'HTML Format'}


def read_clipboard():
    """Read plain text and optional HTML fragment from the OS clipboard."""
    if sys.platform == 'darwin':
        return _read_mac()
    if sys.platform == 'win32':
        return _read_windows()
    return {'text': '', 'html': ''}


def _read_mac():
    import subprocess
    import threading
    if threading.current_thread() is threading.main_thread():
        try:
            from AppKit import NSPasteboard, NSPasteboardTypeString, NSPasteboardTypeHTML
            from Foundation import NSString, NSUTF8StringEncoding
            board = NSPasteboard.generalPasteboard()
            text = board.stringForType_(NSPasteboardTypeString) or ''
            html = ''
            for flavor in (NSPasteboardTypeHTML, APPLE_HTML_TYPE):
                raw = board.dataForType_(flavor)
                if raw is not None:
                    decoded = NSString.alloc().initWithData_encoding_(raw, NSUTF8StringEncoding)
                    if decoded:
                        html = str(decoded)
                        break
            return {'text': str(text), 'html': html}
        except Exception:
            pass
    # Background HTTP threads must not touch AppKit directly (can deadlock with Tk's main loop).
    text, html = '', ''
    try:
        res = subprocess.run(['pbpaste'], capture_output=True, text=True, timeout=1.0, check=False)
        if res.returncode == 0:
            text = res.stdout or ''
    except Exception:
        pass
    try:
        res_h = subprocess.run(
            ['osascript', '-e', 'the clipboard as «class HTML»'],
            capture_output=True, text=True, timeout=2.5, check=False)
        out = (res_h.stdout or '').strip()
        if res_h.returncode == 0 and out.startswith('«data HTML') and out.endswith('»'):
            hex_part = out[len('«data HTML'):-1].strip()
            html = bytes.fromhex(hex_part).decode('utf-8', errors='replace')
    except Exception:
        pass
    return {'text': text, 'html': html}


def _read_windows():
    try:
        import ctypes as c
        from ctypes import wintypes as w
        user = c.WinDLL('user32', use_last_error=True)
        kernel = c.WinDLL('kernel32', use_last_error=True)
        user.OpenClipboard.argtypes = [w.HWND]
        user.GetClipboardData.argtypes = [w.UINT]
        user.GetClipboardData.restype = w.HANDLE
        user.RegisterClipboardFormatW.argtypes = [w.LPCWSTR]
        kernel.GlobalLock.argtypes = [w.HGLOBAL]
        kernel.GlobalLock.restype = c.c_void_p
        kernel.GlobalUnlock.argtypes = [w.HGLOBAL]
        kernel.GlobalSize.argtypes = [w.HGLOBAL]
        kernel.GlobalSize.restype = c.c_size_t
        if not user.OpenClipboard(None):
            return {'text': '', 'html': ''}
        text, html = '', ''
        try:
            h_txt = user.GetClipboardData(13)
            if h_txt:
                ptr = kernel.GlobalLock(h_txt)
                if ptr:
                    try:
                        text = c.wstring_at(ptr)
                    finally:
                        kernel.GlobalUnlock(h_txt)
            fmt_html = user.RegisterClipboardFormatW('HTML Format')
            h_html = user.GetClipboardData(fmt_html) if fmt_html else None
            if h_html:
                ptr = kernel.GlobalLock(h_html)
                if ptr:
                    try:
                        size = kernel.GlobalSize(h_html)
                        raw = c.string_at(ptr, size).split(b'\x00', 1)[0].decode('utf-8', errors='replace')
                        marker = '<!--StartFragment-->'
                        end_marker = '<!--EndFragment-->'
                        if marker in raw and end_marker in raw:
                            html = raw.split(marker, 1)[1].split(end_marker, 1)[0]
                        elif '<html' in raw.lower():
                            html = raw[raw.lower().index('<html'):]
                        else:
                            html = raw
                    finally:
                        kernel.GlobalUnlock(h_html)
        finally:
            user.CloseClipboard()
        return {'text': text, 'html': html}
    except Exception:
        return {'text': '', 'html': ''}
