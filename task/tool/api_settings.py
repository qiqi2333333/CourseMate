"""AI 接口配置与客户端（DeepSeek 官方 + OpenAI 兼容中转平台）

基于原 V6.0.5 的 api_settings.py 改造，直接使用项目已有的 requests 调用
OpenAI 兼容的 /chat/completions 接口，无需额外安装 openai SDK。

支持两类接入方式：
1. DeepSeek 官方接口（默认）：https://api.deepseek.com
2. 任意 OpenAI 兼容的中转/聚合平台：填写其 Base URL + 模型名即可

设计要点：
- Base URL 自动规范化：补全协议、去掉多余的 /chat/completions、非官方域名自动补 /v1
- 错误信息翻译成中文可操作提示，避免只抛出 SDK 原始异常
- 供 GUI「测试连接」与答题流程共用，保证两边行为一致
"""
import json
import os
import re
import time
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter

DEFAULT_BASE = 'https://api.deepseek.com'
DEFAULT_MODEL = 'deepseek-chat'
CONFIG_REL = os.path.join('task', 'tool', 'account_info.json')

# 复用 TCP/TLS 连接（避免每次 AI 答题都重新握手），并复用配置读取（按 mtime 失效）
_SESSION = requests.Session()
_SESSION.mount('https://', HTTPAdapter(pool_connections=4, pool_maxsize=8))
_SESSION.mount('http://', HTTPAdapter(pool_connections=4, pool_maxsize=8))
_SETTINGS_CACHE = {'mtime': None, 'value': None}

# 常见可选模型，仅做下拉提示，用户可自由填写中转平台支持的任意模型名
PRESET_MODELS = [
    'deepseek-chat', 'deepseek-reasoner',
    'gpt-4o-mini', 'gpt-4o', 'gpt-4.1-mini',
    'gemini-2.0-flash',
    'glm-4-flash', 'qwen-plus', 'qwen-max',
]


class _HTTPStatusError(Exception):
    """把 HTTP 非 2xx 响应包装成带 status_code / response 的异常"""

    def __init__(self, status_code, body):
        self.status_code = status_code
        self.response = type('Response', (), {'text': body})()
        super().__init__(f'{status_code} {body[:300]}')


def _config_path():
    """定位 account_info.json：优先当前工作目录，其次本模块所在目录向上两级"""
    if os.path.exists(CONFIG_REL):
        return CONFIG_REL
    here = os.path.dirname(os.path.abspath(__file__))
    alt = os.path.join(os.path.dirname(os.path.dirname(here)), 'task', 'tool', 'account_info.json')
    return alt if os.path.exists(alt) else CONFIG_REL


def normalize_base_url(url: str) -> str:
    """把用户填的各种写法统一成 OpenAI SDK 可用的 base_url"""
    url = (url or '').strip().strip('"\'')
    if not url:
        return DEFAULT_BASE
    if not re.match(r'^https?://', url, re.I):
        url = 'https://' + url
    url = re.sub(r'/+$', '', url)
    url = re.sub(r'/(chat/completions|completions|models|embeddings)$', '', url, flags=re.I)
    parsed = urlsplit(url)
    host = parsed.netloc.lower()
    path = parsed.path.rstrip('/')
    if 'deepseek.com' in host:
        return url
    if not path.endswith('/v1') and '/v1/' not in (path + '/'):
        url += '/v1'
    return url


def load_ai_settings() -> dict:
    """读取接口地址与模型名（API Key 不在此处，仍由调用方传入）；按文件 mtime 缓存。"""
    path = _config_path()
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = None
    if _SETTINGS_CACHE['value'] is not None and _SETTINGS_CACHE['mtime'] == mtime:
        return dict(_SETTINGS_CACHE['value'])
    base, model = DEFAULT_BASE, DEFAULT_MODEL
    try:
        with open(path, 'r', encoding='utf-8-sig') as f:
            data = json.load(f)
        base = (data.get('API_BASE') or '').strip() or base
        model = (data.get('API_MODEL') or '').strip() or model
    except Exception:
        pass
    value = {'base_url': normalize_base_url(base), 'model': model}
    _SETTINGS_CACHE['mtime'] = mtime
    _SETTINGS_CACHE['value'] = value
    return dict(value)


def chat_completion(api_key: str, prompt: str, model: str = None,
                    base_url: str = None, temperature: float = 0.3,
                    max_tokens: int = None, timeout: float = 60) -> str:
    """调用 OpenAI 兼容的 chat/completions 接口，返回回复文本"""
    settings = load_ai_settings()
    base = normalize_base_url(base_url or settings['base_url'])
    mdl = (model or '').strip() or settings['model']
    endpoint = base if base.lower().endswith('/chat/completions') else base.rstrip('/') + '/chat/completions'
    headers = {
        'Authorization': f'Bearer {(api_key or "").strip()}',
        'Content-Type': 'application/json',
    }
    payload = {
        'model': mdl,
        'messages': [{'role': 'user', 'content': prompt}],
        'temperature': temperature,
        'stream': False,
    }
    if max_tokens is not None:
        payload['max_tokens'] = max_tokens
    resp = _SESSION.post(endpoint, headers=headers, json=payload, timeout=timeout)
    if resp.status_code >= 400:
        raise _HTTPStatusError(resp.status_code, resp.text)
    data = resp.json()
    return data['choices'][0]['message']['content']


def friendly_error(exc: Exception) -> str:
    """把 HTTP / requests 异常翻译成能指导用户下一步操作的中文说明"""
    name = type(exc).__name__
    msg = str(exc)
    status = getattr(exc, 'status_code', None)
    resp = getattr(exc, 'response', None)
    body = ''
    if resp is not None:
        try:
            body = resp.text[:200]
        except Exception:
            body = ''

    if status == 401 or name == 'AuthenticationError' or ' 401' in msg:
        return ('密钥校验失败(401)：该 Key 不被当前接口地址认可。\n'
                '中转平台请用它自己控制台的 Key，并确认接口地址填的是该平台的 Base URL。')
    if status == 403 or name == 'PermissionDeniedError' or ' 403' in msg:
        return f'无权访问(403)：Key 可能未开通该模型{("；" + body) if body else ""}'
    if status == 404 or name == 'NotFoundError' or ' 404' in msg:
        return '接口地址不存在(404)：中转平台地址通常需以 /v1 结尾，例如 https://xxx.com/v1。'
    if status == 429 or name == 'RateLimitError' or ' 429' in msg:
        return '触发限流(429)：该平台额度/并发受限，稍后重试或更换模型。'
    if status == 400 or name == 'BadRequestError' or ' 400' in msg:
        return (f'请求被拒绝(400)：多见于模型名不存在或余额不足。{("接口返回：" + body) if body else ""}\n'
                '请核对「模型名称」是否为该平台真实支持的模型。')
    if isinstance(exc, requests.exceptions.Timeout) or name == 'APITimeoutError':
        return '请求超时：接口地址可能不通，或该平台响应过慢。'
    if isinstance(exc, requests.exceptions.RequestException) or name == 'APIConnectionError':
        return ('无法连接接口地址：请检查 Base URL 拼写、是否需要代理，'
                '以及该域名在本机是否能访问。')
    if body:
        return f'{name}：{body}'
    return f'{name}：{msg[:200]}'


def test_connection(api_key: str, base_url: str = None, model: str = None) -> tuple:
    """连通性测试：发一条极短对话，返回 (是否成功, 提示文字)"""
    api_key = (api_key or '').strip()
    if not api_key:
        return False, '请先填写 API Key'
    settings = load_ai_settings()
    target_base = normalize_base_url(base_url) if base_url else settings['base_url']
    target_model = (model or '').strip() or settings['model']
    try:
        t0 = time.time()
        reply = chat_completion(
            api_key, '回复"OK"两个字母即可', model=target_model,
            base_url=target_base, temperature=0, max_tokens=8, timeout=45)
        cost = int((time.time() - t0) * 1000)
        preview = (reply or '').strip().replace('\n', ' ')[:20]
        return True, f'连接成功（{cost} ms）\n地址：{target_base}\n模型：{target_model}\n返回：{preview}'
    except Exception as exc:  # noqa: BLE001
        return False, friendly_error(exc)
