"""Sandbox-isolated AI configuration, SSRF policy and secret handling."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from app.errors import AppError
from app.modules.ai.errors import AiDisabledError
from app.platform.config import paths_for_db
from app.platform.fs.atomic import atomic_write
from app.platform.http.ssrf import SSRFError, parse_ip_literal, validate_url
from app.platform.sandbox import ensure_private

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"
DEFAULT_ALLOWED_HOSTS = ("api.deepseek.com",)
KEY_ENV_VAR = "TM_BOARD2_DEEPSEEK_API_KEY"
VECTOR_PYTHON_ENV = "TM_BOARD2_VECTOR_PYTHON"
AI_SCRIPT_ENV = "TM_BOARD2_AI_SCRIPT_FILE"

DEFAULT_AI_CONFIG: dict[str, Any] = {
    "provider": "deepseek",
    "model": DEFAULT_MODEL,
    "base_url": DEFAULT_BASE_URL,
    "enabled": True,
    "allowed_hosts": list(DEFAULT_ALLOWED_HOSTS),
    "api_key": "",
    "input_price_yuan_per_million": 2.0,
    "output_price_yuan_per_million": 8.0,
}


def ai_config_path(db_path: str | Path) -> Path:
    return paths_for_db(db_path).config_dir / "ai.json"


def is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    h = host.strip().strip("[]").lower().rstrip(".")
    if h == "localhost":
        return True
    ip = parse_ip_literal(h)
    return bool(ip is not None and ip.is_loopback)


def is_loopback_url(base_url: str | None) -> bool:
    if not base_url or not isinstance(base_url, str):
        return False
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(base_url.strip())
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https"):
        return False
    return is_loopback_host(parts.hostname)


def validate_base_url(
    base_url: str,
    allowed_hosts: list[str] | None = None,
    *,
    resolve_dns: bool = True,
) -> str:
    hosts = set(DEFAULT_ALLOWED_HOSTS) | {str(h).lower().strip() for h in (allowed_hosts or []) if h}
    try:
        return validate_url(
            base_url,
            allowed_hosts=hosts,
            allow_loopback=True,
            resolve_dns=resolve_dns,
        )
    except SSRFError as exc:
        msg = str(exc)
        host = ""
        from urllib.parse import urlsplit

        try:
            host = (urlsplit(base_url).hostname or "").lower().rstrip(".")
        except ValueError:
            pass
        if msg.startswith("域名解析失败") and host in DEFAULT_ALLOWED_HOSTS:
            return validate_url(
                base_url,
                allowed_hosts=hosts,
                allow_loopback=True,
                resolve_dns=False,
            )
        raise AppError("ssrf_blocked", f"模型服务地址未通过安全校验：{exc}", 422) from exc


def validate_ai_updates(updates: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    if "allowed_hosts" in updates and updates["allowed_hosts"] is not None:
        raw_hosts = updates["allowed_hosts"]
        if not isinstance(raw_hosts, list) or any(
            not isinstance(h, str) or not h.strip() or "/" in h or ":" in h for h in raw_hosts
        ):
            raise AppError("validation_error", "allowed_hosts 须为域名列表（不含协议和端口）", 422)
        clean["allowed_hosts"] = sorted({h.strip().lower().rstrip(".") for h in raw_hosts})
    allowed_for_url = clean.get("allowed_hosts", updates.get("_existing_allowed_hosts"))

    if "provider" in updates:
        prov = str(updates["provider"] or "deepseek").strip().lower()
        if prov not in ("deepseek", "local", "openai_compatible", "custom", "fake", "replay"):
            raise AppError("validation_error", "不支持的 AI provider 类型", 422)
        clean["provider"] = prov
    if "model" in updates:
        model = updates["model"]
        if model is not None and not isinstance(model, str):
            raise AppError("validation_error", "model 须为字符串", 422)
        clean["model"] = (model or "").strip()
    if "base_url" in updates and updates["base_url"] is not None:
        base_url = str(updates["base_url"]).strip()
        clean["base_url"] = validate_base_url(
            base_url, clean.get("allowed_hosts") or allowed_for_url, resolve_dns=False
        )
        prov = clean.get("provider", str(updates.get("provider") or "deepseek").lower())
        if prov in ("local",) and not is_loopback_url(base_url):
            raise AppError("ssrf_blocked", "本地模型 provider 的 base_url 仅允许回环地址", 422)
    if "enabled" in updates and updates["enabled"] is not None:
        if not isinstance(updates["enabled"], bool):
            raise AppError("validation_error", "enabled 须为布尔值", 422)
        clean["enabled"] = updates["enabled"]
    for price_key in ("input_price_yuan_per_million", "output_price_yuan_per_million"):
        if price_key in updates and updates[price_key] is not None:
            val = updates[price_key]
            if isinstance(val, bool) or not isinstance(val, (int, float)) or val < 0 or val > 100000:
                raise AppError("validation_error", f"{price_key} 价格数值无效", 422)
            clean[price_key] = float(val)
    if "api_key" in updates:
        key = updates["api_key"]
        if key is None or key == "":
            clean["api_key"] = ""
        elif isinstance(key, str):
            clean["api_key"] = key.strip()
        else:
            raise AppError("validation_error", "api_key 须为字符串", 422)
    if updates.get("clear_api_key") is True:
        clean["api_key"] = ""
    return clean


def load_ai_config(db_path: str | Path) -> dict[str, Any]:
    path = ai_config_path(db_path)
    cfg = dict(DEFAULT_AI_CONFIG)
    cfg["allowed_hosts"] = list(DEFAULT_ALLOWED_HOSTS)
    source = "default"
    if path.is_file():
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise AiDisabledError("AI 配置文件损坏，请在设置页重新保存") from exc
        if isinstance(stored, dict):
            for k, v in stored.items():
                if k in DEFAULT_AI_CONFIG:
                    cfg[k] = v
            source = "sandbox_config"
    cfg["has_stored_key"] = bool(cfg.get("api_key"))
    env_key = os.environ.get(KEY_ENV_VAR)
    cfg["effective_api_key"] = cfg.get("api_key") or env_key or ""
    cfg["key_source"] = (
        "config_file" if cfg.get("api_key") else ("env:" + KEY_ENV_VAR if env_key else "none")
    )
    cfg["source"] = source
    return cfg


def save_ai_config(db_path: str | Path, updates: dict[str, Any]) -> dict[str, Any]:
    paths = paths_for_db(db_path)
    current = load_ai_config(db_path)
    merged_input = {**current, **updates, "_existing_allowed_hosts": current.get("allowed_hosts")}
    clean = validate_ai_updates(merged_input)
    base = dict(DEFAULT_AI_CONFIG)
    for k in DEFAULT_AI_CONFIG:
        if k in current:
            base[k] = current[k]
    if isinstance(current.get("allowed_hosts"), list):
        base["allowed_hosts"] = list(current["allowed_hosts"])
    for k, v in clean.items():
        base[k] = v
    if isinstance(base.get("allowed_hosts"), list):
        base["allowed_hosts"] = list(dict.fromkeys(base["allowed_hosts"]))
    target = paths.config_dir / "ai.json"
    atomic_write(
        target,
        json.dumps(base, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        root=paths.root,
        mode=0o600,
    )
    ensure_private(target, is_dir=False)
    return public_ai_config(db_path)


def public_ai_config(db_path: str | Path) -> dict[str, Any]:
    cfg = load_ai_config(db_path)
    base_url = str(cfg.get("base_url") or DEFAULT_BASE_URL)
    prov = str(cfg.get("provider") or "deepseek")
    is_local = prov == "local" or is_loopback_url(base_url)
    is_external = not is_loopback_url(base_url)
    has_key = bool(cfg.get("effective_api_key")) or is_local
    configured = bool(cfg.get("enabled", True)) and bool(cfg.get("model")) and (
        has_key or cfg.get("provider") in ("fake", "replay")
    )
    return {
        "provider": prov,
        "model": cfg.get("model") or "",
        "base_url": base_url,
        "enabled": bool(cfg.get("enabled", True)),
        "configured": configured,
        "model_configured": bool(cfg.get("model")),
        "has_api_key": bool(cfg.get("effective_api_key")),
        "key_source": cfg.get("key_source"),
        "source": cfg.get("source"),
        "allowed_hosts": list(cfg.get("allowed_hosts") or []),
        "is_external": is_external,
        "is_local": is_local,
        "input_price_yuan_per_million": cfg.get("input_price_yuan_per_million", 2.0),
        "output_price_yuan_per_million": cfg.get("output_price_yuan_per_million", 8.0),
    }


def redact_secret(text: str, *secrets: str) -> str:
    out = str(text or "")
    for secret in secrets:
        if secret and len(secret) >= 3:
            out = out.replace(secret, "***REDACTED***")
    return out
