"""One isolated network transfer. The supervisor may terminate stalled sockets."""
from pathlib import Path
import json
import os
import socket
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
        reason=getattr(exc,'reason',exc)
        err_text=str(reason)
        err_no=getattr(reason,'errno',None)
        unreachable=(
            isinstance(reason,(socket.gaierror,ConnectionRefusedError))
            or err_no in (51,61,64,65,101,111,113)
            or any(token in err_text.lower() for token in (
                'nodename nor servname','name or service not known',
                'getaddrinfo failed',
                'connection refused','network is unreachable','no route to host')))
        error=('HTTP %s：%s'%(code,exc.reason)) if code else str(exc)
        if feishu and code==401:error='HTTP 401：飞书登录态缺失或已失效。请在“更多 → 连接飞书”选择本机有效的 cookie.txt 后重试。'
        elif feishu and code==403:error='HTTP 403：没有下载权限或链接已失效。请用有权限的飞书账号下载后导入本地文件。'
        elif unreachable:error='无法连接主机（%s，内网或域名不可达）；已自动跳过下载，不影响审稿，可直接拖入本地视频。'%(host or '未知主机')
        elif code in (401,403,404,410):error='HTTP %s（链接无权限或已失效）；不影响审稿，可直接拖入本地视频。'%code
        publish({'complete':True,'ok':False,'error':error,
                 'permanent':code in (400,401,403,404,410) or unreachable,
                 'host_unreachable':unreachable})


if __name__=='__main__':main(sys.argv[1])
