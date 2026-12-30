# -*- coding: utf-8 -*-
"""基于 Windows DPAPI 的本地机密存储

- 加解密绑定当前 Windows 用户，密钥由系统管理，不落盘、不硬编码在源码里
- 与原作者 xxt/crypto.py 的固定 AES_KEY 方案相比：拿到源码 + 配置文件也无法在其他机器/其他用户下解密
- 存储格式: "dpapi1:<base64>"，旧明文值读取时原样返回（自动兼容、下次保存时升级为密文）

参考: CryptProtectData / CryptUnprotectData (crypt32.dll)
"""
from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes

_CRYPTPROTECT_UI_FORBIDDEN = 0x01
_ENTROPY = b"xuexitong-shuake.secure_store.v1"


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _make_blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, len(data))
    blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    return blob, buf  # buf 必须在调用期间保持存活


def _blob_to_bytes(blob: _DATA_BLOB) -> bytes:
    try:
        return ctypes.string_at(blob.pbData, blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob.pbData)


def protect(text: str) -> str:
    """加密字符串；空串原样返回"""
    if not text:
        return text
    in_blob, _ = _make_blob(text.encode("utf-8"))
    ent_blob, _ = _make_blob(_ENTROPY)
    out_blob = _DATA_BLOB()
    ok = ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(in_blob), None, ctypes.byref(ent_blob),
        None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptProtectData 调用失败")
    return "dpapi1:" + base64.b64encode(_blob_to_bytes(out_blob)).decode("ascii")


def unprotect(stored: str) -> str:
    """解密；非 dpapi1 前缀（历史明文）原样返回"""
    if not stored or not stored.startswith("dpapi1:"):
        return stored
    raw = base64.b64decode(stored[len("dpapi1:"):])
    in_blob, _ = _make_blob(raw)
    ent_blob, _ = _make_blob(_ENTROPY)
    out_blob = _DATA_BLOB()
    ok = ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, ctypes.byref(ent_blob),
        None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptUnprotectData 调用失败（可能换过 Windows 用户）")
    return _blob_to_bytes(out_blob).decode("utf-8")


# 需要加密的 account_info.json 字段
SENSITIVE_FIELDS = ("password", "API_KEY")  # 恢复 AI 答题后，API Key 同样加密落盘


def encrypt_dict(data: dict) -> dict:
    """写盘前调用：敏感字段转密文（幂等）"""
    out = dict(data)
    for k in SENSITIVE_FIELDS:
        v = out.get(k)
        if isinstance(v, str) and v and not v.startswith("dpapi1:"):
            out[k] = protect(v)
    return out


def decrypt_dict(data: dict) -> dict:
    """读盘后调用：敏感字段自动还原为明文"""
    out = dict(data)
    for k in SENSITIVE_FIELDS:
        v = out.get(k)
        if isinstance(v, str) and v.startswith("dpapi1:"):
            out[k] = unprotect(v)
    return out
