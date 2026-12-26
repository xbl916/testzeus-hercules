"""Encrypted, single-writer model registry and OpenAI-compatible probes."""

import asyncio
import ipaddress
import json
import os
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, DummyCookieJar, web
from cryptography.fernet import Fernet, InvalidToken


def require(ok, message):
    if not ok:
        raise web.HTTPBadRequest(text=message)


def validate(m, listing=False):
    base = m["base_url"]
    require(
        isinstance(base, str)
        and 0 < len(base) <= 2048
        and not any(c.isspace() or c in "\\?#" for c in base),
        "请填写不带参数的服务地址",
    )
    u = urlsplit(base)
    require(
        u.hostname
        and u.scheme in ("http", "https")
        and u.username is None
        and u.port != 0,
        "服务地址无效，不能包含凭据",
    )
    require(m.get("local") is True or u.scheme == "https", "外部服务请使用 HTTPS")
    try:
        ip = ipaddress.ip_address(u.hostname)
    except ValueError:
        pass
    else:
        require(
            not (ip.is_link_local or ip.is_unspecified or ip.is_multicast),
            "不支持该服务地址",
        )
    require(m["provider"] in ("vllm", "openai-compatible"), "服务类型无效")
    require(
        isinstance(m["model"], str)
        and (listing or m["model"])
        and len(m["model"]) <= 1024,
        "请填写模型名",
    )
    key = m.get("api_key", "")
    require(
        isinstance(key, str)
        and len(key) <= 8192
        and all(32 <= ord(c) < 127 for c in key),
        "密钥格式错误",
    )
    require(8 <= int(m.get("ego_options", 16)) <= 128, "候选上限应为 8 至 128")


def atomic(path, raw):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


class Registry:
    def __init__(self, root, seeds):
        self.file = root / "profiles.json"
        keyfile = Path(os.getenv("TEAM_PROFILE_KEY_FILE", root / ".profiles.key"))
        legacy = json.loads(self.file.read_bytes()) if self.file.exists() else {}
        encrypted = isinstance(legacy.get("fernet_v1"), str)
        if not keyfile.exists():
            if encrypted:
                raise RuntimeError("缺少模型主密钥，请恢复匹配的密钥文件")
            with os.fdopen(
                os.open(keyfile, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
            ) as f:
                f.write(Fernet.generate_key())
        self.cipher = Fernet(keyfile.read_bytes().strip())
        if encrypted:
            try:
                data = json.loads(self.cipher.decrypt(legacy["fernet_v1"]))
            except InvalidToken:
                raise RuntimeError("模型配置解密失败，请恢复匹配的密钥与数据") from None
            self.models = data["models"]
            self.deleted = set(data["deleted"])
        else:
            self.models = legacy
            self.deleted = set()
        changed = not encrypted
        for name, model in seeds.items():
            if name not in self.models and name not in self.deleted:
                self.models[name] = model
                changed = True
        for m in self.models.values():
            validate(m)
        if changed:
            self.save(self.models, self.deleted)

    def save(self, models, deleted):
        data = json.dumps(dict(models=models, deleted=sorted(deleted))).encode()
        token = self.cipher.encrypt(data).decode()
        atomic(self.file, json.dumps({"fernet_v1": token}).encode())
        self.models = models
        self.deleted = deleted

    def update(self, old, name, entry):
        models = self.models.copy()
        deleted = self.deleted.copy()
        if old and old != name:
            del models[old]
            deleted.add(old)
        if entry is not None:
            models[name] = entry
            deleted.discard(name)
        self.save(models, deleted)


def candidate(d, previous=None):
    base = d["base_url"].strip().rstrip("/")
    key = d.get("api_key", "").strip()
    if not key and previous and previous.get("api_key") and not d.get("clear_key"):
        require(
            base == previous["base_url"].rstrip("/"),
            "地址已改变，请重新输入密钥或勾选清除密钥",
        )
        key = previous["api_key"]
    entry = dict(
        provider=d["provider"],
        model=d.get("model", "").strip(),
        base_url=base,
        api_key=key,
        local=d["scope"] == "local",
        vision=d["vision"] == "yes",
        ego_options=int(d.get("ego_options", 16)),
    )
    validate(entry, d["op"] == "profile_list")
    return entry


async def probe(entry, listing):
    key = entry["api_key"]
    headers = {"Authorization": "Bearer " + key} if key else {}
    url = entry["base_url"] + ("/models" if listing else "/chat/completions")
    options = (
        {}
        if listing
        else {
            "json": {
                "model": entry["model"],
                "messages": [{"role": "user", "content": "Reply OK"}],
                "max_tokens": 16,
                "stream": False,
            }
        }
    )
    start = time.monotonic()
    try:
        async with ClientSession(
            timeout=ClientTimeout(total=30, sock_connect=6), cookie_jar=DummyCookieJar()
        ) as session:
            async with session.request(
                "GET" if listing else "POST",
                url,
                headers=headers,
                allow_redirects=False,
                **options,
            ) as res:
                if not 200 <= res.status < 300:
                    reason = {
                        401: "请检查 API Key",
                        403: "访问被拒绝",
                        404: "请核对 Base URL、模型名或接口支持情况",
                        429: "请求受限，请稍后重试",
                    }.get(res.status, "请检查服务配置，不支持重定向")
                    raise web.HTTPBadGateway(text=f"HTTP {res.status} · {reason}")
                raw = bytearray()
                async for chunk in res.content.iter_chunked(65536):
                    raw.extend(chunk)
                    require(len(raw) <= 2**21, "模型服务响应过大")
                payload = json.loads(raw)
    except asyncio.TimeoutError:
        raise web.HTTPGatewayTimeout(
            text="服务响应超时，请检查地址或模型负载"
        ) from None
    except (ClientError, ValueError, UnicodeError, RecursionError):
        raise web.HTTPBadGateway(
            text="连接失败或响应无效，请检查服务地址、网络和证书"
        ) from None
    require(isinstance(payload, dict), "模型接口响应格式错误")
    if listing:
        data = payload.get("data")
        require(isinstance(data, list), "缺少 data 模型列表，可手动填写模型名")
        names = sorted(
            {
                m["id"]
                for m in data
                if isinstance(m, dict)
                and isinstance(m.get("id"), str)
                and 0 < len(m["id"]) <= 1024
                and not (key and key in m["id"])
            }
        )
        require(names, "没有可用模型，请手动填写")
        return {"models": names}
    choices = payload.get("choices")
    require(
        isinstance(choices, list)
        and choices
        and isinstance(choices[0], dict)
        and isinstance(choices[0].get("message"), dict),
        "未收到有效的 Chat Completions 响应",
    )
    return {"ms": round((time.monotonic() - start) * 1000)}
