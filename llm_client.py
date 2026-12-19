"""OpenAI 兼容端点的极简客户端，仅用标准库，零新增打包依赖。

配置优先级：环境变量 > data_dir()/llm-config.json
  R2V_LLM_BASE_URL / R2V_LLM_API_KEY / R2V_LLM_MODEL / R2V_LLM_TIMEOUT
urllib 自动遵循 HTTPS_PROXY，可直接复用本机 Clash 通道。
密钥永不写日志、永不进任务包、永不进 build-info。
"""

import json
import os
import urllib.error
import urllib.request

from client_paths import data_dir

CONFIG_NAME = 'llm-config.json'
DEFAULT_TIMEOUT = 30.0


class LLMError(Exception):
    """面向用户的模型错误，消息中不含密钥。"""


def load_config():
    cfg = {
        'base_url': os.environ.get('R2V_LLM_BASE_URL', ''),
        'api_key': os.environ.get('R2V_LLM_API_KEY', ''),
        'model': os.environ.get('R2V_LLM_MODEL', ''),
        'timeout': os.environ.get('R2V_LLM_TIMEOUT', ''),
    }
    try:
        saved = json.loads((data_dir() / CONFIG_NAME).read_text(encoding='utf-8'))
        if isinstance(saved, dict):
            for key in cfg:
                if not cfg[key] and isinstance(saved.get(key), (str, int, float)):
                    cfg[key] = str(saved[key])
    except (OSError, ValueError, TypeError):
        pass
    try:
        cfg['timeout'] = float(cfg['timeout'] or DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        cfg['timeout'] = DEFAULT_TIMEOUT
    if not 1 <= cfg['timeout'] <= 120:
        cfg['timeout'] = DEFAULT_TIMEOUT
    return cfg


def configured():
    cfg = load_config()
    return bool(cfg['base_url'] and cfg['api_key'] and cfg['model'])


def chat(system, user, cfg=None):
    """返回模型文本；任何失败抛 LLMError，消息里不带密钥与地址。"""
    cfg = cfg or load_config()
    for key, label in (('base_url', '服务地址'), ('api_key', '密钥'),
                       ('model', '模型名')):
        if not cfg.get(key):
            raise LLMError('未配置 LLM %s；请设置环境变量或填写 llm-config.json，'
                           '也可继续手工填写六栏' % label)
    base = str(cfg['base_url']).strip().rstrip('/')
    if not base.startswith(('http://', 'https://')):
        raise LLMError('LLM 服务地址必须以 http:// 或 https:// 开头')
    endpoint = base if base.endswith('/chat/completions') \
        else base + '/chat/completions'
    payload = json.dumps({
        'model': cfg['model'],
        'messages': [{'role': 'system', 'content': system},
                     {'role': 'user', 'content': user}],
        'temperature': 0.2,
        'stream': False,
    }, ensure_ascii=False).encode('utf-8')
    request = urllib.request.Request(
        endpoint, data=payload, method='POST',
        headers={'Content-Type': 'application/json; charset=utf-8',
                 'Authorization': 'Bearer ' + str(cfg['api_key'])})
    try:
        with urllib.request.urlopen(request, timeout=cfg['timeout']) as response:
            body = json.loads(response.read(2_000_000).decode('utf-8'))
    except urllib.error.HTTPError as exc:
        raise LLMError('模型服务返回 HTTP %s，请检查地址、密钥与模型名' % exc.code) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise LLMError('模型服务连接失败或超时；可继续手工填写六栏') from None
    except (ValueError, UnicodeDecodeError):
        raise LLMError('模型返回不是有效 JSON') from None
    try:
        content = body['choices'][0]['message']['content']
    except (KeyError, IndexError, TypeError):
        raise LLMError('模型返回缺少文本内容') from None
    if not isinstance(content, str) or not content.strip():
        raise LLMError('模型返回内容为空')
    return content
