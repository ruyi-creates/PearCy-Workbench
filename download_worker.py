"""One isolated network transfer. The supervisor may terminate stalled sockets."""
from pathlib import Path
import json
import os
import sys
import urllib.request
import urllib.error
from urllib.parse import urlsplit


def main(request_path):
    request_path=Path(request_path)
    request=json.loads(request_path.read_text(encoding='utf-8'))
    result_path=Path(str(request_path)+'.result')
    def publish(value):
        destination=result_path if value.get('complete') else Path(str(request_path)+'.headers')
        temporary=Path(str(destination)+'.tmp')
        temporary.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8')
        os.replace(temporary,destination)
    try:
        if not __package__:sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
        from intake.feishu_auth import headers as login_headers,ScopedRedirect
        request_headers={'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64)','Accept':'*/*'}
        request_headers.update(login_headers(request['url']))
        req=urllib.request.Request(request['url'],headers=request_headers)
        opener=urllib.request.build_opener(ScopedRedirect())
        with opener.open(req,timeout=request['timeout']) as response:
            total=response.headers.get('Content-Length')
            total=int(total) if total is not None else None
            kind=response.headers.get('Content-Type','')
            publish({'complete':False,'total':total,'content_type':kind})
            count=0
            with open(request['part'],'wb') as stream:
                read=getattr(response,'read1',response.read)
                while True:
                    block=read(65536)
                    if not block:break
                    stream.write(block)
                    stream.flush()
                    count+=len(block)
        if count==0:raise ValueError('响应为空（0字节）')
        if total is not None and count!=total:raise ValueError('下载不完整：声明%s字节，实际%s字节'%(total,count))
        publish({'complete':True,'ok':True,'bytes':count,'total':total,'content_type':kind})
    except Exception as exc:
        code=exc.code if isinstance(exc,urllib.error.HTTPError) else None
        host=urlsplit(request['url']).hostname or ''
        feishu=host=='feishu.cn' or host.endswith('.feishu.cn')
        error=('HTTP %s：%s'%(code,exc.reason)) if code else str(exc)
        if feishu and code==401:error='HTTP 401：飞书登录态缺失或已失效。请在“更多 → 连接飞书”选择本机有效的 cookie.txt 后重试。'
        elif feishu and code==403:error='HTTP 403：没有下载权限或链接已失效。请用有权限的飞书账号下载后导入本地文件。'
        publish({'complete':True,'ok':False,'error':error,'permanent':code in (400,401,403,404,410)})


if __name__=='__main__':main(sys.argv[1])
