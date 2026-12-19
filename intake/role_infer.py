import re
from urllib.parse import urlsplit,unquote

URL=re.compile(r'https?://[^\s<>"\]\)]+')
ROLE=re.compile(r'_(target_video|reference_image|reference_video|reference_audio)_(\d+)\.[^.]+$',re.I)

def classify(url):
    path=unquote(urlsplit(url).path).lower();match=ROLE.search(path)
    evidence=[]
    if '/targets/' in path and path.endswith(('.mp4','.mov','.webm','.mkv')):evidence.append('target_video')
    if '/references/' in path:
        if path.endswith(('.png','.jpg','.jpeg','.webp','.gif')):evidence.append('reference_image')
        elif path.endswith(('.mp4','.mov','.webm','.mkv')):evidence.append('reference_video')
        elif path.endswith(('.mp3','.wav','.m4a','.aac','.ogg','.flac')):evidence.append('reference_audio')
    if match:evidence.append(match[1].lower())
    if len(set(evidence))>1:raise ValueError('素材文件名与目录角色冲突，请确认该素材字段')
    if not evidence:return None
    return evidence[0],int(match[2]) if match else 0

def infer(row):
    result={name:[] for name in ('target_video','reference_image','reference_video','reference_audio')}
    seen=set()
    for cell in row:
        if '##' in cell:continue
        for url in URL.findall(cell):
            path=unquote(urlsplit(url).path);role=classify(url)
            if not role:continue
            identity=(urlsplit(url).netloc,path)
            if identity in seen:continue
            seen.add(identity);result[role[0]].append((role[1],url))
    if not any(result.values()):return None
    if len(result['target_video'])!=1:raise ValueError('目标视频不唯一，请确认目标视频字段')
    return {name:[url for _,url in sorted(values)] for name,values in result.items()}


def columns(rows):
    out={}
    for row in rows:
        for i,cell in enumerate(row):
            if '##' in cell:continue
            for url in URL.findall(cell):
                m=classify(url)
                if m:
                    name={'target_video':'target','reference_image':'image','reference_audio':'audio','reference_video':'video'}[m[0]]
                    if name=='target':out[name]=i
                    else:
                        out.setdefault(name,[])
                        if i not in out[name]:out[name].append(i)
    return out
