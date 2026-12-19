"""复制实际文件。只在用户主动点击复制时写入系统剪贴板。"""
import os
import json
import sys
import subprocess


def copy_files(root, filenames):
    files=[os.path.abspath(p) for p in filenames if os.path.isfile(p)]
    if not files:
        raise ValueError('没有可复制的本地文件')
    if sys.platform.startswith('win'):
        import ctypes
        from ctypes import wintypes
        # DROPFILES header followed by a double-NUL-terminated UTF-16 file list.
        class DROPFILES(ctypes.Structure):
            _fields_=[('pFiles',wintypes.DWORD),('x',wintypes.LONG),('y',wintypes.LONG),
                      ('fNC',wintypes.BOOL),('fWide',wintypes.BOOL)]
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        user=ctypes.WinDLL('user32',use_last_error=True)
        kernel.GlobalAlloc.argtypes=[wintypes.UINT,ctypes.c_size_t]
        kernel.GlobalAlloc.restype=wintypes.HGLOBAL
        kernel.GlobalLock.argtypes=[wintypes.HGLOBAL]
        kernel.GlobalLock.restype=ctypes.c_void_p
        kernel.GlobalUnlock.argtypes=[wintypes.HGLOBAL]
        kernel.GlobalFree.argtypes=[wintypes.HGLOBAL]
        user.OpenClipboard.argtypes=[wintypes.HWND]
        user.SetClipboardData.argtypes=[wintypes.UINT,wintypes.HANDLE]
        user.SetClipboardData.restype=wintypes.HANDLE
        header=DROPFILES(ctypes.sizeof(DROPFILES),0,0,False,True)
        payload=bytes(header)+('\0'.join(files)+'\0\0').encode('utf-16-le')
        handle=kernel.GlobalAlloc(0x0042,len(payload))
        if not handle: raise OSError('系统无法分配剪贴板内存')
        pointer=kernel.GlobalLock(handle)
        if not pointer:
            kernel.GlobalFree(handle)
            raise OSError('无法锁定剪贴板内存')
        ctypes.memmove(pointer,payload,len(payload))
        kernel.GlobalUnlock(handle)
        handed_off=False
        opened=False
        try:
            opened=bool(user.OpenClipboard(root.winfo_id()))
            if not opened: raise OSError('剪贴板暂时被其他应用占用，请重试')
            if not user.EmptyClipboard(): raise OSError('无法清空剪贴板')
            if not user.SetClipboardData(15,handle): raise OSError('无法写入文件列表')
            handed_off=True  # Windows owns this memory now.
        finally:
            if opened: user.CloseClipboard()
            if not handed_off: kernel.GlobalFree(handle)
    elif sys.platform=='darwin':
        # Use the same file URL pasteboard items expected from Finder copy.
        script = r"""ObjC.import('AppKit');
function run(argv) {
    const files = JSON.parse(argv[0]);
    const urls = $.NSMutableArray.alloc.init;
    for (const path of files) urls.addObject($.NSURL.fileURLWithPath($(path)));
    const board = $.NSPasteboard.generalPasteboard;
    board.clearContents;
    if (!board.writeObjects(urls)) throw Error('无法写入文件URL');
    const items = board.pasteboardItems;
    if (Number(items.count) !== files.length) throw Error('文件数量校验失败');
    for (let i = 0; i < files.length; i++) {
        const actual = items.objectAtIndex(i).stringForType($('public.file-url'));
        const expected = $.NSURL.fileURLWithPath($(files[i])).absoluteString;
        if (!actual || ObjC.unwrap(actual) !== ObjC.unwrap(expected)) {
            throw Error('文件URL校验失败');
        }
    }
    return JSON.stringify({count:files.length,type:'public.file-url'});
}"""
        result=subprocess.run(
            ['osascript','-l','JavaScript','-e',script,json.dumps(files,ensure_ascii=False)],
            capture_output=True,text=True,timeout=10)
        if result.returncode:
            raise OSError(result.stderr.strip() or '系统文件剪贴板写入失败')
        try:
            written=json.loads(result.stdout)
        except (ValueError,TypeError) as exc:
            raise OSError('系统未返回有效的文件复制结果') from exc
        if written.get('count')!=len(files) or written.get('type')!='public.file-url':
            raise OSError('系统文件剪贴板校验失败')

    else:
        raise OSError('当前系统暂不支持文件剪贴板，请复制本地路径')



def copy_image(root,path):
    if sys.platform!='win32':raise OSError('此平台请使用复制原文件')
    import ctypes,io
    from ctypes import wintypes as w
    from PIL import Image
    with Image.open(path) as image:
        buffer=io.BytesIO();image.convert('RGB').save(buffer,format='BMP');payload=buffer.getvalue()[14:]
    kernel=ctypes.WinDLL('kernel32',use_last_error=True);user=ctypes.WinDLL('user32',use_last_error=True)
    kernel.GlobalAlloc.argtypes=[w.UINT,ctypes.c_size_t];kernel.GlobalAlloc.restype=w.HGLOBAL
    kernel.GlobalLock.argtypes=[w.HGLOBAL];kernel.GlobalLock.restype=ctypes.c_void_p
    kernel.GlobalUnlock.argtypes=[w.HGLOBAL];kernel.GlobalFree.argtypes=[w.HGLOBAL]
    user.OpenClipboard.argtypes=[w.HWND];user.SetClipboardData.argtypes=[w.UINT,w.HANDLE];user.SetClipboardData.restype=w.HANDLE
    handle=kernel.GlobalAlloc(0x0042,len(payload));opened=False;owned=False
    if not handle:raise OSError('图片剪贴板内存分配失败')
    try:
        ptr=kernel.GlobalLock(handle)
        if not ptr:raise OSError('图片剪贴板锁定失败')
        ctypes.memmove(ptr,payload,len(payload));kernel.GlobalUnlock(handle)
        opened=bool(user.OpenClipboard(root.winfo_id()))
        if not opened:raise OSError('剪贴板正被占用，请重试')
        if not user.EmptyClipboard() or not user.SetClipboardData(8,handle):raise OSError('图片剪贴板写入失败')
        owned=True
    finally:
        if opened:user.CloseClipboard()
        if not owned:kernel.GlobalFree(handle)
