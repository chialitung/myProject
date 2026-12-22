"""Bounded outbound HTTP helpers with safe error classification and audit categories."""

from __future__ import annotations

import json
import random
import threading
import time
from collections import deque
from datetime import UTC, datetime

import httpx

_RECENT = deque(maxlen=20)
_ERROR_LOCK = threading.Lock()


def classify_status(code):
    if code == 429:
        return "rate_limit"
    if code in (401, 403):
        return "auth"
    if 500 <= code <= 599:
        return "server"
    if 400 <= code <= 499:
        return "client"
    return "unknown"


class HttpFailure(Exception):
    def __init__(self, category, message, *, status=None, response_received=False):
        super().__init__(message)
        self.category = category
        self.message = message
        self.status = status
        self.response_received = bool(response_received)


def record_error(category, phase=""):
    entry = {
        "category": str(category),
        "phase": str(phase)[:40],
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    with _ERROR_LOCK:
        _RECENT.append(entry)


def recent_errors():
    with _ERROR_LOCK:
        return [dict(item) for item in _RECENT]


def reset_for_tests():
    with _ERROR_LOCK:
        _RECENT.clear()


def make_client(*, transport=None, timeout=45, verify=True, follow_redirects=False):
    return httpx.Client(
        transport=transport,
        verify=verify,
        trust_env=False,
        follow_redirects=follow_redirects,
        timeout=timeout,
        limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
    )


def _stopped(stop):
    if stop is None:
        return False
    if hasattr(stop, "is_set"):
        return bool(stop.is_set())
    try:
        return bool(stop())
    except Exception:  # noqa: BLE001 - cancellation probes never break the request
        return False


def _sleep(seconds, stop):
    deadline = time.monotonic() + max(0.0, seconds)
    while not _stopped(stop):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.05, remaining))


def request_stream(
    client,
    url,
    *,
    payload,
    headers,
    timeout=45,
    deadline=None,
    stop=None,
    max_bytes=512000,
    phase="",
    retries=2,
    retry_delay=0.25,
    config_check=None,
    read_error_body=False,
):
    """POST JSON and return (status, headers, raw_bytes).

    Only connection failures before any upstream response are retried. Once an
    HTTP response is received, failures are never retried automatically.
    """
    attempts = 1 + max(0, int(retries))
    for attempt in range(attempts):
        if _stopped(stop):
            raise HttpFailure("cancelled", "已取消", response_received=False)
        if config_check is not None:
            config_check()
        response_received = False
        try:
            with client.stream("POST", url, json=payload, headers=headers, timeout=timeout) as res:
                response_received = True
                status = res.status_code
                response_headers = dict(res.headers)
                if status != 200:
                    raw = bytearray()
                    if read_error_body:
                        for chunk in res.iter_bytes():
                            raw.extend(chunk)
                            if len(raw) > max_bytes:
                                break
                    return status, response_headers, bytes(raw)
                raw = bytearray()
                declared = response_headers.get("content-length")
                if isinstance(declared, str) and declared.isdigit() and int(declared) > max_bytes:
                    record_error("size", phase)
                    raise HttpFailure("size", "模型服务响应过大", status=status, response_received=True)
                for chunk in res.iter_bytes():
                    if _stopped(stop):
                        record_error("cancelled", phase)
                        raise HttpFailure("cancelled", "已取消", status=status, response_received=True)
                    if deadline is not None and time.monotonic() > deadline:
                        record_error("timeout", phase)
                        raise HttpFailure("timeout", "模型服务响应超时", status=status, response_received=True)
                    raw.extend(chunk)
                    if len(raw) > max_bytes:
                        record_error("size", phase)
                        raise HttpFailure("size", "模型服务响应过大", status=status, response_received=True)
                return status, response_headers, bytes(raw)
        except HttpFailure:
            raise
        except httpx.ConnectTimeout as exc:
            record_error("connect", phase)
            if attempt + 1 < attempts:
                _sleep(retry_delay * (2**attempt) + random.uniform(0, retry_delay * 0.2), stop)
                continue
            raise HttpFailure("connect", "无法连接模型服务，请检查网络后重试") from exc
        except httpx.ConnectError as exc:
            record_error("connect", phase)
            if attempt + 1 < attempts:
                _sleep(retry_delay * (2**attempt) + random.uniform(0, retry_delay * 0.2), stop)
                continue
            raise HttpFailure("connect", "无法连接模型服务，请检查网络后重试") from exc
        except httpx.TimeoutException as exc:
            record_error("timeout", phase)
            raise HttpFailure(
                "timeout", "模型服务响应超时，请稍后再试", response_received=response_received
            ) from exc
        except (httpx.HTTPError, OSError) as exc:
            record_error("network", phase)
            raise HttpFailure(
                "network", "模型服务网络异常，请稍后再试", response_received=response_received
            ) from exc
    raise HttpFailure("connect", "无法连接模型服务，请检查网络后重试")


def post_json(
    client,
    url,
    *,
    payload,
    headers,
    timeout=45,
    deadline=None,
    stop=None,
    max_bytes=512000,
    phase="",
    retries=2,
    retry_delay=0.25,
    config_check=None,
    parse_hook=None,
):
    status, _response_headers, raw = request_stream(
        client,
        url,
        payload=payload,
        headers=headers,
        timeout=timeout,
        deadline=deadline,
        stop=stop,
        max_bytes=max_bytes,
        phase=phase,
        retries=retries,
        retry_delay=retry_delay,
        config_check=config_check,
    )
    if status != 200:
        category = classify_status(status)
        record_error(category, phase)
        raise HttpFailure(category, f"模型服务返回 HTTP {status}", status=status, response_received=True)
    try:
        return json.loads(raw, object_pairs_hook=parse_hook)
    except (ValueError, UnicodeDecodeError) as exc:
        record_error("parse", phase)
        raise HttpFailure("parse", "模型返回的 JSON 无法解析", status=status, response_received=True) from exc
