"""SSRF target validation: loopback rules, domain allowlist and DNS checks."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit


class SSRFError(ValueError):
    pass


def _ipv4_from_parts(host: str) -> ipaddress.IPv4Address | None:
    parts = host.split(".")
    if not (1 <= len(parts) <= 4):
        return None
    nums: list[int] = []
    for part in parts:
        if not part:
            return None
        try:
            if part.lower().startswith("0x"):
                val = int(part, 16)
            elif len(part) > 1 and part.startswith("0"):
                val = int(part, 8)
            elif part.isdigit():
                val = int(part, 10)
            else:
                return None
        except ValueError:
            return None
        nums.append(val)
    if len(nums) == 1:
        if not 0 <= nums[0] <= 0xFFFFFFFF:
            return None
        return ipaddress.IPv4Address(nums[0])
    limits = [255] * (len(nums) - 1) + [256 ** (5 - len(nums)) - 1]
    if any(n > lim for n, lim in zip(nums, limits)):
        return None
    return ipaddress.IPv4Address(_pack_ipv4(nums))


def _pack_ipv4(nums: list[int]) -> int:
    value = nums[0]
    shift_bytes = 4 - len(nums)
    for n in nums[1:-1]:
        value = (value << 8) | n
    return (value << (8 * (shift_bytes + 1))) | nums[-1]


def parse_ip_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    h = host.strip().strip("[]")
    try:
        return ipaddress.ip_address(h)
    except ValueError:
        pass
    return _ipv4_from_parts(h)


def _check_public_or_loopback(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_loopback: bool,
    label: str,
) -> None:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        if allow_loopback:
            return
        raise SSRFError(f"{label}: 不允许回环地址 {ip}")
    if ip.is_unspecified:
        raise SSRFError(f"{label}: 不允许未指定地址 {ip}")
    if (
        ip.is_private
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
    ):
        raise SSRFError(f"{label}: 拒绝私有/链路本地/保留地址 {ip}")


def validate_url(
    url: str,
    *,
    allowed_hosts: Iterable[str] = (),
    allow_loopback: bool = True,
    resolve_dns: bool = True,
    resolver: Callable[..., list] | None = None,
) -> str:
    if not isinstance(url, str) or not url.strip():
        raise SSRFError("URL 不能为空")
    try:
        parsed = urlsplit(url.strip())
    except ValueError as exc:
        raise SSRFError("URL 格式无效") from exc
    if parsed.scheme.lower() not in ("http", "https"):
        raise SSRFError("仅允许 http/https 协议")
    if parsed.username is not None or parsed.password is not None:
        raise SSRFError("URL 不允许携带用户信息")
    host = parsed.hostname
    if not host:
        raise SSRFError("URL 缺少主机名")
    host_l = host.lower().rstrip(".")
    whitelist = {h.lower().rstrip(".") for h in allowed_hosts}

    literal = parse_ip_literal(host)
    if literal is not None:
        _check_public_or_loopback(literal, allow_loopback=allow_loopback, label="IP")
        return url

    if host_l == "localhost":
        if not allow_loopback:
            raise SSRFError("不允许回环地址 localhost")
        return url

    if host_l not in whitelist:
        raise SSRFError(f"域名不在白名单内: {host_l}")

    if resolve_dns:
        getaddrinfo = resolver or socket.getaddrinfo
        try:
            infos = getaddrinfo(host_l, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
        except OSError as exc:
            raise SSRFError(f"域名解析失败: {host_l}") from exc
        if not infos:
            raise SSRFError(f"域名无解析结果: {host_l}")
        for info in infos:
            ip = parse_ip_literal(str(info[4][0]))
            if ip is None:
                raise SSRFError(f"非法 DNS 解析结果: {info}")
            _check_public_or_loopback(ip, allow_loopback=False, label=f"DNS({host_l})")
    return url
