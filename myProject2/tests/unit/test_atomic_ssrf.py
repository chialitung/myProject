from __future__ import annotations

import os
import socket

import pytest

from app.platform import sandbox
from app.platform.fs.atomic import atomic_write
from app.platform.http.ssrf import SSRFError, parse_ip_literal, validate_url


def test_atomic_write_success_and_cleanup_on_failure(tmp_path, monkeypatch):
    target = tmp_path / "sub" / "out.json"
    atomic_write(target, '{"a":1}', root=tmp_path)
    assert target.read_text() == '{"a":1}'

    def boom(fd):
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", boom)
    with pytest.raises(OSError):
        atomic_write(target, '{"b":2}', root=tmp_path)
    assert target.read_text() == '{"a":1}'
    leftovers = list((tmp_path / "sub").iterdir())
    assert leftovers == [target]


def test_atomic_write_rejects_symlink_and_escape(tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("safe")
    link = tmp_path / "link"
    link.symlink_to(victim)
    with pytest.raises(sandbox.SandboxViolation):
        atomic_write(link, "bad", root=tmp_path)
    assert victim.read_text() == "safe"
    with pytest.raises(sandbox.SandboxViolation):
        atomic_write(tmp_path / ".." / "escape", "bad", root=tmp_path)


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://10.1.2.3/internal",
        "http://172.16.0.1/",
        "http://192.168.1.10/",
        "http://0.0.0.0/",
        "http://0/",
        "http://169254169254/",
        "http://0xa9fea9fe/",
        "http://0251.0376.0251.0376/",
        "http://[::ffff:10.0.0.1]/",
        "http://user:pass@127.0.0.1/",
        "ftp://127.0.0.1/x",
    ],
)
def test_ssrf_blocks_metadata_private_and_encoded_ip(url):
    with pytest.raises(SSRFError):
        validate_url(url, allow_loopback=True)


@pytest.mark.parametrize(
    "url",
    ["http://2130706433:8080/", "http://0x7f000001/", "http://0177.0.0.1/"],
)
def test_ssrf_decimal_hex_octal_loopback_bypass(url):
    from urllib.parse import urlsplit

    assert parse_ip_literal(urlsplit(url).hostname).is_loopback
    assert validate_url(url) == url
    with pytest.raises(SSRFError):
        validate_url(url, allow_loopback=False)


def test_ssrf_loopback_and_whitelist_dns(monkeypatch):
    assert validate_url("http://127.0.0.1:11434/v1")
    assert validate_url("http://localhost:8080/api")
    def public_gai(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    assert validate_url("https://api.deepseek.com/v1", allowed_hosts=["api.deepseek.com"], resolver=public_gai)

    with pytest.raises(SSRFError):
        validate_url("https://evil.example.com/v1", allowed_hosts=["api.deepseek.com"])


def test_ssrf_whitelist_dns_rebinding_blocked_and_public_allowed(monkeypatch):
    def fake_gai(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_gai)
    url = "https://models.example.com/v1"
    assert validate_url(url, allowed_hosts=["models.example.com"], resolver=fake_gai) == url

    def evil_gai(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]

    with pytest.raises(SSRFError):
        validate_url(url, allowed_hosts=["models.example.com"], resolver=evil_gai)

    def private_gai(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.5", port))]

    with pytest.raises(SSRFError):
        validate_url(url, allowed_hosts=["models.example.com"], resolver=private_gai)
