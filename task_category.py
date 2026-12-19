"""用户确认的四类任务规则；供正式客户端接入。参考列为空仍属合法题，按 base 分类。"""
from decimal import Decimal, InvalidOperation
import re

ROLE_MAP = {"reference_image":"image", "reference_video":"video", "reference_audio":"audio", "target_video":"target", "image":"image", "video":"video", "audio":"audio", "target":"target"}

def classify_task(duration, assets):
    if isinstance(duration, bool) or not isinstance(duration, (str,int,float,Decimal)):
        return None
    if isinstance(duration,str) and (len(duration.strip())>128 or not re.fullmatch(r"\+?(?:\d+(?:\.\d*)?|\.\d+)",duration.strip())):
        return None
    try:
        value=Decimal(str(duration).strip())
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or value<=0:
        return None
    if value>=Decimal("15"):
        return "gold"
    if not isinstance(assets,list):
        return None
    refs=[ROLE_MAP.get(a.get("role")) if isinstance(a,dict) else None for a in assets]
    refs=[r for r in refs if r!="target"]
    if "video" in refs:
        return "scan"
    if None in refs:
        return None
    if "audio" in refs:
        return "ear"
    if not refs or all(r=="image" for r in refs):
        return "base"
    return None
