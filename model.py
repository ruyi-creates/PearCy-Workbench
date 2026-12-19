"""R2V 收取工具 - 数据模型与常量。

只存放跨模块共享的角色定义、标签与状态常量。
所有从原表进入本工具的正文只允许来自 M/N 两列；
J:L、O 及之后的人工成稿、质检与管理字段一律不进入任何输出。
"""

# 2.1：task 增加 project / tv2_meta 两个可选字段；旧状态文件缺字段时按
# project='r2v' 处理，不迁移、不丢历史。
SCHEMA_VERSION = "2.2"

# 原表 A:N 布局（零基索引），来自 2026-10-25 交接文档第 7 节。
COLUMN_MAP = {
    "A": 0, "B": 1, "C": 2, "D": 3, "E": 4, "F": 5, "G": 6, "H": 7,
    "I": 8, "J": 9, "K": 10, "L": 11, "M": 12, "N": 13,
}
REQUIRED_COLUMNS = 14  # A:N 完整一行；少于 14 列一律报错，不猜测字段归属

# 素材角色：只从 F/G/H/I 列提取，列含义是角色起点。
ROLE_IMAGE = "reference_image"
ROLE_AUDIO = "reference_audio"
ROLE_VIDEO = "reference_video"
ROLE_TARGET = "target_video"

ROLE_COLUMNS = [(5, ROLE_IMAGE), (6, ROLE_AUDIO), (7, ROLE_VIDEO), (8, ROLE_TARGET)]
ROLE_LABELS = {
    ROLE_IMAGE: "参考图片",
    ROLE_AUDIO: "参考音频",
    ROLE_VIDEO: "参考视频",
    ROLE_TARGET: "目标视频",
}
# 回扫模式带入的「已有 caption」是文本字段，不是下载素材。
ROLE_CAPTION = "existing_caption"
CAPTION_LABEL = "已有caption（待复核）"
# 发给AI.txt 附件编号对应区的显示前缀。
ROLE_TAGS = {
    ROLE_IMAGE: "图片",
    ROLE_AUDIO: "音频",
    ROLE_VIDEO: "视频",
}
TARGET_TAG = "目标视频（不占参考素材编号）"

# 下载/校验分层状态（三者不可互相冒充）。
ST_DOWNLOADED = "downloaded"        # 已收到文件（字节完整、类型/文件头通过）
ST_IDENTIFIED = "identified"        # 媒体可识别（图片可读尺寸/容器可解析）
ST_DECODED = "decoded"              # 完整解码通过（PIL 完整加载或 ffmpeg 深检）
ST_FAILED = "failed"
ST_PENDING = "pending"
ST_REUSED = "reused"                # 复用本机已验证文件（哈希一致）
ST_MISSING = "missing"             # 记录曾成功，但磁盘文件已丢失/损坏（需补下）

MANUAL_NAME_DEFAULT = "R2V标注工作手册10.23.md"
MANUAL_VERSION_DEFAULT = "2026-10-24"

EMPTY_INSTRUCTION_TEXT = "原表此字段为空，未补写。"


class IntakeError(Exception):
    """整批输入无法安全解析时抛出（如列数不足、无法识别任务行）。"""
