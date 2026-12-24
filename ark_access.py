"""Optional Volcengine Ark client. No service calls on configuration or startup."""
import base64
import ctypes as ct
from ctypes import wintypes
from http.client import HTTPSConnection, HTTPException
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import threading

from PIL import Image
import numpy as np

MODEL = "doubao-seedream-5-5-261028"
_HOST = "ark.cn-beijing.volces.com"
_KEYFILE = Path(os.environ["LOCALAPPDATA"]) / "MiraFans" / "PortraitQueue" / "ark55.dpapi"
_FILE_LOCK = threading.Lock()
_MAX_RESPONSE = 24 * 1024 * 1024


class ArkFailure(Exception):
    """Only messages defined locally may be exposed to the UI."""


class _Blob(ct.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ct.c_void_p)]


def _protect(value, encrypt):
    # Windows DPAPI, user scope and CRYPTPROTECT_UI_FORBIDDEN, no system prompt.
    buf = ct.create_string_buffer(value)
    source = _Blob(len(value), ct.addressof(buf))
    result = _Blob()
    api = ct.WinDLL("crypt32", use_last_error=True)
    fn = api.CryptProtectData if encrypt else api.CryptUnprotectData
    fn.argtypes = [ct.POINTER(_Blob), ct.c_void_p, ct.c_void_p, ct.c_void_p,
                   ct.c_void_p, wintypes.DWORD, ct.POINTER(_Blob)]
    fn.restype = wintypes.BOOL
    free = ct.WinDLL("kernel32").LocalFree
    free.argtypes, free.restype = [ct.c_void_p], ct.c_void_p
    try:
        if not fn(ct.byref(source), None, None, None, None, 1, ct.byref(result)):
            raise ArkFailure("Windows 密钥保护不可用，请在当前电脑账户下重新保存。")
        return ct.string_at(result.data, result.size)
    finally:
        ct.memset(ct.addressof(buf), 0, len(buf))
        if result.data:
            ct.memset(result.data, 0, result.size)
            free(result.data)


def key_id():
    """Queue jobs bind to a random configuration identifier, never to a key."""
    with _FILE_LOCK:
        try:
            with _KEYFILE.open("rb") as stream:
                tag = stream.read(32)
                if re.fullmatch(b"[0-9a-f]{32}", tag) and stream.read(1):
                    return tag.decode("ascii")
        except OSError:
            pass
    return ""


def configure(meta):
    with _FILE_LOCK:
        if meta == {"clear": True}:
            _KEYFILE.unlink(missing_ok=True)
            return ""
        key = meta.get("key")
        if set(meta) != {"key"} or not isinstance(key, str) or not re.fullmatch(r"[!-~]{12,512}", key):
            raise ArkFailure("请只粘贴方舟 API Key，去掉空格、换行或 Bearer 前缀。")
        tag = secrets.token_hex(16)
        encrypted = _protect(key.encode("ascii"), True)
        _KEYFILE.parent.mkdir(exist_ok=True, parents=True)
        tmp = _KEYFILE.with_suffix(".writing")
        try:
            tmp.write_bytes(tag.encode("ascii") + encrypted)
            tmp.replace(_KEYFILE)
        finally:
            tmp.unlink(missing_ok=True)
        return tag


def _read_key(tag):
    with _FILE_LOCK:
        try:
            content = _KEYFILE.read_bytes()
            if tag and content[:32] == tag.encode("ascii"):
                return _protect(content[32:], False).decode("ascii")
        except (OSError, UnicodeError):
            pass
    raise ArkFailure("密钥已更换或清除，请重新选择补全方式。")


def _image_uri(rgb, reference=False):
    image = Image.fromarray(rgb)
    if reference:
        image.thumbnail((1440, 1920), Image.Resampling.LANCZOS)
    buf = BytesIO()
    image.save(buf, format="PNG")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return "data:image/png;base64," + encoded


def generate(source, reference, prompt, tag, reserve):
    """Fixed HTTPS origin, no redirects, URL downloads, logging or automatic retries."""
    images = [_image_uri(source)]
    if reference is not None:
        images.append(_image_uri(reference, True))
    height, width = source.shape[:2]
    payload = json.dumps({
        "model": MODEL, "prompt": prompt, "image": images if len(images) > 1 else images[0],
        "size": f"{width}x{height}", "response_format": "b64_json",
        "output_format": "png", "background": "opaque", "watermark": False,
    }, ensure_ascii=False).encode("utf-8")
    key = _read_key(tag)
    conn = HTTPSConnection(_HOST, timeout=120)
    try:
        # Persist before any paid request. Crash recovery cannot issue this call twice.
        reserve()
        conn.request("POST", "/api/v3/images/generations", payload, {
            "Authorization": "Bearer " + key, "Content-Type": "application/json",
        })
        response = conn.getresponse()
        status = response.status
        if status != 200:
            if status in (401, 403):
                raise ArkFailure("请检查 API Key 和 Seedream 5.5 的调用权限。")
            if status in (402, 429):
                raise ArkFailure("方舟额度不足或调用过于频繁，请检查账户。")
            if status == 404:
                raise ArkFailure("请检查方舟项目是否已开通 Seedream 5.5。")
            raise ArkFailure(f"方舟请求失败（HTTP {status}），请查看方舟控制台。")
        body = response.read(_MAX_RESPONSE + 1)
    except (OSError, HTTPException):
        raise ArkFailure("方舟连接中断或超时，扣费状态未知，未自动重试。") from None
    finally:
        conn.close()
    try:
        if len(body) > _MAX_RESPONSE:
            raise ValueError
        encoded = json.loads(body)["data"][0]["b64_json"]
        raw = base64.b64decode(encoded, validate=True)
        with Image.open(BytesIO(raw), formats=["PNG", "JPEG"]) as result:
            if (not 900_000 <= result.width * result.height <= 8_300_000 or
                    abs(result.width / result.height - width / height) > .018):
                raise ValueError
            return np.array(result.convert("RGB"))
    except (ValueError, IndexError, KeyError, TypeError, OSError, Image.DecompressionBombError):
        raise ArkFailure("方舟未返回可用的竖版成片，请在控制台核对结果。") from None
