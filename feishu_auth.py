"""Use an explicitly supplied local login file only for Feishu attachments."""
from pathlib import Path
import json,os,urllib.request
from urllib.parse import urlsplit
from client_paths import data_dir

def attachment(url):
    parsed=urlsplit(url)
    return parsed.scheme=='https' and parsed.hostname=='internal-api-drive-stream.feishu.cn' and parsed.port in (None,443) and parsed.path.startswith('/space/api/box/stream/download/all/')

def cookie_file():
    override=os.environ.get('R2V_FEISHU_COOKIE_FILE')
    if override:return Path(override)
    try:
        config=json.loads((data_dir()/'feishu-auth.json').read_text(encoding='utf-8'))
        if config.get('cookie_file'):return Path(config['cookie_file'])
    except (OSError,ValueError,TypeError):pass
    for known in (Path.home()/'Desktop/R2V实验包/R2V飞书补取/cookie.txt',Path('C:/MX/R2V飞书补取/cookie.txt')):
        if known.is_file():return known
    return None

def cookie_value(path):
    path=Path(path)
    if path.stat().st_size>65536:raise ValueError('登录态文件过大，请选择补取工具的 cookie.txt')
    lines=[line.strip() for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip() and not line.lstrip().startswith(('#','//'))]
    if len(lines)!=1:raise ValueError('登录态文件为空或格式不正确，请选择保存有效登录态的 cookie.txt')
    value=lines[0]
    if value.lower().startswith('cookie:'):value=value.split(':',1)[1].strip()
    if not value or not value.isascii() or '=' not in value or any(ord(c)<32 or ord(c)==127 for c in value):raise ValueError('登录态文件格式不正确')
    return value

def headers(url):
    if not attachment(url):return {}
    path=cookie_file()
    if not path:return {}
    try:return {'Cookie':cookie_value(path)}
    except (OSError,UnicodeError):raise ValueError('无法读取本机飞书登录态文件，请在“更多 → 连接飞书”重新选择') from None

def configure(path):
    path=Path(path).resolve(strict=True);cookie_value(path)
    destination=data_dir()/'feishu-auth.json';temporary=destination.with_suffix('.tmp')
    temporary.write_text(json.dumps({'cookie_file':str(path)},ensure_ascii=False),encoding='utf-8');os.replace(temporary,destination)

class ScopedRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        redirected=super().redirect_request(req,fp,code,msg,headers,newurl)
        if redirected is not None:
            source=urlsplit(req.full_url);target=urlsplit(newurl)
            if not attachment(newurl) or (source.scheme,source.hostname,source.port or 443)!=(target.scheme,target.hostname,target.port or 443):
                for key in ('Cookie','Authorization','Proxy-Authorization'):redirected.remove_header(key)
        return redirected
