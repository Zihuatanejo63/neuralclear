"""Public-internet SSRF, private-network IP, cloud-metadata, and redirect guards.

Prevents Confused-Deputy SSRF attacks when an agent connects to a peer-advertised
``endpoint`` URL:
1. Blocks HTTP 3xx redirects unconditionally (prevents open-redirect -> internal IP bypass).
2. Always blocks cloud metadata / link-local (``169.254.0.0/16``, ``fe80::/10``), unspecified
   (``0.0.0.0``, ``::``), and multicast addresses—even in local test mode.
3. By default in public mode (``allow_loopback=False``), resolves DNS via ``getaddrinfo`` and
   rejects loopback (``127.0.0.0/8``, ``::1``), RFC 1918 private ranges (``10/8``,
   ``172.16/12``, ``192.168/16``), unique-local IPv6 (``fc00::/7``), and CGNAT (``100.64/10``).
"""

from __future__ import annotations

import ipaddress
import socket
from typing import Callable
import urllib.error
import urllib.parse
import urllib.request

from .core import ProtocolError

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise ProtocolError(f"SSRF_REDIRECT_BLOCKED: HTTP {code} redirect to '{newurl}' is forbidden")


def validate_resolved_ip(
    ip_str: str,
    *,
    allow_loopback: bool = False,
    allow_private: bool = False,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Validate a single IP literal (including IPv4-mapped IPv6 unwrap) against SSRF rules."""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError as exc:
        raise ProtocolError(f"SSRF_INVALID_IP: invalid IP '{ip_str}'") from exc

    # Unwrap IPv4-mapped IPv6 (e.g., ::ffff:169.254.169.254 or ::ffff:127.0.0.1)!
    check_addr: ipaddress.IPv4Address | ipaddress.IPv6Address = addr
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        check_addr = addr.ipv4_mapped

    if (
        check_addr.is_link_local
        or check_addr.is_unspecified
        or check_addr.is_multicast
        or check_addr.is_reserved
    ):
        raise ProtocolError(
            f"SSRF_FORBIDDEN_ADDRESS: link-local, metadata, unspecified, or reserved IP '{ip_str}' blocked"
        )
    if isinstance(check_addr, ipaddress.IPv4Address) and check_addr in _CGNAT_NET and not allow_private:
        raise ProtocolError(f"SSRF_FORBIDDEN_ADDRESS: CGNAT IP '{ip_str}' blocked")

    if check_addr.is_loopback:
        if not allow_loopback:
            raise ProtocolError(
                f"SSRF_FORBIDDEN_ADDRESS: loopback IP '{ip_str}' blocked in public mode"
            )
        return check_addr

    if check_addr.is_private and not allow_private:
        raise ProtocolError(
            f"SSRF_FORBIDDEN_ADDRESS: private network IP '{ip_str}' blocked in public mode"
        )
    return check_addr


def assert_url_ssrf_safe(
    url: str,
    *,
    allow_loopback: bool = False,
    allow_private: bool = False,
    resolver: Callable[[str, int], list[tuple[object, ...]]] | None = None,
) -> list[str]:
    """Validate URL syntax and verify EVERY resolved DNS A/AAAA record passes SSRF policy."""
    if not isinstance(url, str) or not url or len(url) > 512:
        raise ProtocolError("SSRF_INVALID_URL: empty or oversized URL")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ProtocolError("SSRF_INVALID_URL: only http and https schemes with host are allowed")
    if parsed.username or parsed.password or parsed.fragment:
        raise ProtocolError("SSRF_INVALID_URL: URL credentials and fragments are forbidden")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise ProtocolError("SSRF_INVALID_URL: invalid port") from exc

    dns_fn = resolver or (
        lambda host, p: socket.getaddrinfo(host, p, proto=socket.IPPROTO_TCP)
    )
    try:
        infos = dns_fn(parsed.hostname, port)
    except OSError as exc:
        raise ProtocolError(f"SSRF_DNS_RESOLUTION_FAILED: cannot resolve '{parsed.hostname}'") from exc
    if not infos:
        raise ProtocolError(f"SSRF_DNS_RESOLUTION_FAILED: empty DNS answer for '{parsed.hostname}'")

    verified_ips: list[str] = []
    for entry in infos:
        sockaddr = entry[4]
        ip_literal = str(sockaddr[0])
        validate_resolved_ip(
            ip_literal, allow_loopback=allow_loopback, allow_private=allow_private
        )
        if ip_literal not in verified_ips:
            verified_ips.append(ip_literal)
    return verified_ips


def build_ssrf_safe_opener() -> urllib.request.OpenerDirector:
    """Build a urllib opener bypassing ambient proxies and rejecting all 3xx redirects."""
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _NoRedirectHandler(),
    )
