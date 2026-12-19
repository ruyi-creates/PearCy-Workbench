"""Recover a narrow, explicit GEN video pair after table separators are lost.

Only consume the contiguous attachment block after the declared counts. Roles
must be supported by matching clip stems and an explicit refN filename; URL
order is never a role signal. Other flattened layouts remain an explicit error.
"""
import re
from .model import IntakeError

_TITLES=('任务类型','参考关系标签','视觉标签','听觉标签','输入描述','基调','场景','主体','画面元素','总结','自然指令')
_HEADINGS=re.compile(r'(?<!#)##\s*('+'|'.join(_TITLES)+r')\s*')
_HEADER=re.compile(r'^\s*(GEN-\d{3,})\s*([^<>\t\r\n]{1,80}?)\s*(通用卷)\s*(0\s*/\s*1\s*/\s*0)')
_ATTACHMENT=re.compile(r'https?://internal-api-drive-stream\.feishu\.cn/space/api/box/stream/download/all/[A-Za-z0-9]+/\?[A-Za-z0-9%_./=&+~;-]*?\.(?:mp4|mov|mkv|webm)(?:&[A-Za-z0-9_%=+~.-]+)*(?![A-Za-z0-9_.%-])',re.I)
_CLIP=re.compile(r'^(?P<stem>.+?)_(?:ref(?P<ref>\d+)_)?\d+-\d+_v\d+\.(?:mp4|mov|mkv|webm)$',re.I)
_REVIEWERS=re.compile(r'(?<=[。！？\n])\s*(?:[\u3400-\u9fff·]{2,12}[（(]\d{1,2}[./-]\d{1,2}[）)]\s*){2,}\Z')
_OBJECTIVE=re.compile(r'考察R2V[ \t]*caption[^。！？\n]{1,1000}[。！？]')
_FORMATTING=re.compile(r'[\s\[\]()<>]*')


def recover(text,source_name,mode='normal'):
    if '\t' in text or not re.match(r'^\s*GEN-\d{3,}',text) or '##' not in text:return None
    error='这份纯文本的列分隔已丢失，无法确认素材对应关系。请从原表复制完整行；当前输入已保留。'
    header=_HEADER.match(text)
    if not header:raise IntakeError(error)
    if mode!='normal':raise IntakeError('纯文本无法确认已有 caption 的列边界，请使用保留表格格式的整行复制进行回扫。')
    if len(re.findall(r'^\s*GEN-\d{3,}',text,re.M))!=1:raise IntakeError('这份纯文本含多道题但没有列分隔，请逐题粘贴或从原表整行复制。')
    headings=list(_HEADINGS.finditer(text))
    if tuple(h.group(1) for h in headings)!=_TITLES:raise IntakeError('纯文本机标字段不完整或重复，请重新复制原表整行；当前输入已保留。')

    # Only the material block next to the counts is eligible. A URL in the
    # instruction or manuscript can never become a downloadable attachment.
    prefix=text[header.end():headings[0].start()].replace('\\&','&').replace('&amp;','&')
    urls=[];position=0
    while True:
        position=_FORMATTING.match(prefix,position).end()
        match=_ATTACHMENT.match(prefix,position)
        if not match:break
        if match.group() not in urls:urls.append(match.group())
        position=match.end()
    if len(urls)!=2 or prefix[position:].startswith(('http://','https://')):raise IntakeError(error)
    from .parser import _basename,_build_task,LAYOUT_NO_DURATION
    pairs=[(_CLIP.fullmatch(_basename(url)),url) for url in urls]
    if any(match is None for match,url in pairs):raise IntakeError(error)
    refs=[(match,url) for match,url in pairs if match.group('ref')]
    targets=[(match,url) for match,url in pairs if not match.group('ref')]
    if len(refs)!=1 or len(targets)!=1 or refs[0][0].group('ref')!='1' or refs[0][0].group('stem')!=targets[0][0].group('stem'):raise IntakeError(error)

    clean=_REVIEWERS.sub('',text).rstrip()
    sections=[]
    for i,heading in enumerate(headings):
        end=headings[i+1].start() if i+1<len(headings) else len(clean)
        content=clean[heading.end():end].strip()
        if not content:raise IntakeError('纯文本机标有空白字段，请重新复制原表整行。')
        sections.append('## '+heading.group(1)+'\n'+content)
    # A trailing dated name that cannot be safely separated is not manuscript.
    if re.search(r'[\u3400-\u9fff·]{2,12}[（(]\d{1,2}[./-]\d{1,2}[）)]\s*$',sections[-1]):raise IntakeError('正文和末尾管理字段的边界不清，请复制原表完整行；当前输入已保留。')
    objectives=_OBJECTIVE.findall(prefix[position:])
    instruction=objectives[0] if len(objectives)==1 else ''
    row=[header.group(1),header.group(2).strip(),header.group(3),'0/1/0','','',refs[0][1],targets[0][1],'','','',instruction,'\n\n'.join(sections)]
    task=_build_task(row,0,source_name,LAYOUT_NO_DURATION)
    message='原表分隔丢失，已按 ref1 文件名恢复；请核对参考视频与目标视频。'
    task['layout']='纯文本配对恢复'
    task['intake_note']=message
    task['issues'].append({'code':'PLAIN_TEXT_RECOVERED','severity':'warn','message':message})
    if not instruction:task['issues'].append({'code':'PLAIN_TEXT_INSTRUCTION_MISSING','severity':'warn','message':'原始指令边界不明，未自动填入；机标已保留。'})
    return [task],[message,'机标按明确标题恢复；末尾可识别的管理字段未导入。']
