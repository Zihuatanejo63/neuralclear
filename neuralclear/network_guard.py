"""Public-internet SSRF, DNS-rebinding TOCTOU, cloud-metadata, redirect, and cross-origin guards.

Prevents Confused-Deputy SSRF, DNS-Rebinding TOCTOU, and Cross-Origin Bait-and-Switch attacks:
1. Blocks HTTP 3xx redirects unconditionally (prevents open-redirect -> internal IP bypass).
2. Always blocks cloud metadata / link-local (``169.254.0.0/16``, ``fe80::/10``), unspecified
   (``0.0.0.0``, ``::``), and multicast addresses—even in local test mode.
3. By default in public mode (``allow_loopback=False``), rejects loopback (``127.0.0.0/8``,
   ``::1``), RFC 1918 private ranges (``10/8``, ``172.16/12``, ``192.168/16``), unique-local
   IPv6 (``fc00::/7``), and CGNAT (``100.64/10``).
4. **Zero-TOCTOU Pinned-IP Socket Dialing**: ``PinnedSafeHTTPConnection`` and
   ``PinnedSafeHTTPSConnection`` resolve DNS ONCE inside ``connect()``, validate every returned
   A/AAAA address, and dial TCP directly to the validated IP literal (preserving ``Host`` and TLS
   SNI ``server_hostname``), making TTL=0 DNS Rebinding attacks impossible.
"""

from __future__ import annotations

import errno
import http.client
import ipaddress
import socket
import ssl
from typing import Callable
import urllib.error
import urllib.parse
import urllib.request

from .core import ProtocolError

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
DNSResolver = Callable[[str, int], list[tuple[object, ...]]]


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

    # Unwrap IPv4-mapped IPv6 (e.g., ::ffff:169.254.169.254 or ::ffff:127.0.0.1)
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


def resolve_and_validate_host(
    hostname: str,
    port: int,
    *,
    allow_loopback: bool = False,
    allow_private: bool = False,
    resolver: DNSResolver | None = None,
) -> list[str]:
    """Resolve ``hostname`` once and verify EVERY returned A/AAAA record passes SSRF policy."""
    dns_fn = resolver or (
        lambda host, p: socket.getaddrinfo(host, p, proto=socket.IPPROTO_TCP)
    )
    try:
        infos = dns_fn(hostname, port)
    except OSError as exc:
        raise ProtocolError(f"SSRF_DNS_RESOLUTION_FAILED: cannot resolve '{hostname}'") from exc
    if not infos:
        raise ProtocolError(f"SSRF_DNS_RESOLUTION_FAILED: empty DNS answer for '{hostname}'")

    verified_ips: list[str] = []
    for entry in infos:
        sockaddr = entry[4]
        ip_literal = str(sockaddr[0])  # type: ignore[index]
        validate_resolved_ip(
            ip_literal, allow_loopback=allow_loopback, allow_private=allow_private
        )
        if ip_literal not in verified_ips:
            verified_ips.append(ip_literal)
    return verified_ips


def assert_url_ssrf_safe(
    url: str,
    *,
    allow_loopback: bool = False,
    allow_private: bool = False,
    resolver: DNSResolver | None = None,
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

    return resolve_and_validate_host(
        parsed.hostname,
        port,
        allow_loopback=allow_loopback,
        allow_private=allow_private,
        resolver=resolver,
    )


def assert_same_origin(expected_origin_url: str, candidate_url: str) -> None:
    """Enforce identical ``(scheme, hostname, port)`` to block Cross-Origin Descriptor Hijacking."""
    p1 = urllib.parse.urlsplit(expected_origin_url)
    p2 = urllib.parse.urlsplit(candidate_url)
    port1 = p1.port or (443 if p1.scheme == "https" else 80)
    port2 = p2.port or (443 if p2.scheme == "https" else 80)
    if (
        p1.scheme != p2.scheme
        or (p1.hostname or "").lower() != (p2.hostname or "").lower()
        or port1 != port2
    ):
        raise ProtocolError(
            f"CROSS_ORIGIN_ENDPOINT_FORBIDDEN: '{candidate_url}' origin differs from '{expected_origin_url}'"
        )


def _dial_pinned_tcp(
    hostname: str,
    port: int,
    timeout: float | None,
    *,
    allow_loopback: bool,
    allow_private: bool,
    resolver: DNSResolver | None,
) -> socket.socket:
    verified_ips = resolve_and_validate_host(
        hostname,
        port,
        allow_loopback=allow_loopback,
        allow_private=allow_private,
        resolver=resolver,
    )
    last_err: OSError | None = None
    for ip_lit in verified_ips:
        try:
            sock = socket.create_connection((ip_lit, port), timeout=timeout)
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError as exc:
                if exc.errno != errno.ENOPROTOOPT:
                    sock.close()
                    raise
            return sock
        except OSError as exc:
            last_err = exc
    raise OSError(f"cannot connect to validated IPs {verified_ips}: {last_err}")


class PinnedSafeHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection that resolves DNS once, validates IPs, and dials the pinned IP literal."""

    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: float | None = 10.0,
        *,
        allow_loopback: bool = False,
        allow_private: bool = False,
        resolver: DNSResolver | None = None,
    ):
        super().__init__(host, port=port, timeout=timeout)
        self._allow_loopback = allow_loopback
        self._allow_private = allow_private
        self._resolver = resolver

    def connect(self) -> None:
        self.sock = _dial_pinned_tcp(
            self.host,
            self.port,
            self.timeout,
            allow_loopback=self._allow_loopback,
            allow_private=self._allow_private,
            resolver=self._resolver,
        )


class PinnedSafeHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection dialing the pinned validated IP while preserving TLS SNI ``server_hostname``."""

    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: float | None = 10.0,
        *,
        allow_loopback: bool = False,
        allow_private: bool = False,
        resolver: DNSResolver | None = None,
        context: ssl.SSLContext | None = None,
    ):
        super().__init__(host, port=port, timeout=timeout, context=context)
        self._allow_loopback = allow_loopback
        self._allow_private = allow_private
        self._resolver = resolver

    def connect(self) -> None:
        raw_sock = _dial_pinned_tcp(
            self.host,
            self.port,
            self.timeout,
            allow_loopback=self._allow_loopback,
            allow_private=self._allow_private,
            resolver=self._resolver,
        )
        server_hostname = self._tunnel_host if self._tunnel_host else self.host
        self.sock = self._context.wrap_socket(raw_sock, server_hostname=server_hostname)


def create_pinned_http_connection(
    base_url: str,
    *,
    timeout: float = 10.0,
    allow_loopback: bool = True,
    allow_private: bool = True,
    resolver: DNSResolver | None = None,
) -> http.client.HTTPConnection:
    """Create a Keep-Alive HTTP/HTTPS connection pinned against DNS Rebinding & SSRF."""
    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ProtocolError("SSRF_INVALID_URL: base_url must be http or https")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if parsed.scheme == "https":
        return PinnedSafeHTTPSConnection(
            parsed.hostname,
            port,
            timeout=timeout,
            allow_loopback=allow_loopback,
            allow_private=allow_private,
            resolver=resolver,
        )
    return PinnedSafeHTTPConnection(
        parsed.hostname,
        port,
        timeout=timeout,
        allow_loopback=allow_loopback,
        allow_private=allow_private,
        resolver=resolver,
    )


def build_ssrf_safe_opener(
    *,
    allow_loopback: bool = True,
    allow_private: bool = True,
    resolver: DNSResolver | None = None,
) -> urllib.request.OpenerDirector:
    """Build a urllib opener with pinned-IP DNS-rebinding defense, no proxies, and 0 redirects."""

    class _PinnedHTTPHandler(urllib.request.HTTPHandler):
        def http_open(self, req):  # type: ignore[override]
            return self.do_open(
                lambda host, **kw: PinnedSafeHTTPConnection(
                    host,
                    allow_loopback=allow_loopback,
                    allow_private=allow_private,
                    resolver=resolver,
                    **kw,
                ),
                req,
            )

    class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, req):  # type: ignore[override]
            return self.do_open(
                lambda host, **kw: PinnedSafeHTTPSConnection(
                    host,
                    allow_loopback=allow_loopback,
                    allow_private=allow_private,
                    resolver=resolver,
                    **kw,
                ),
                req,
                context=self._context,
            )

    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _PinnedHTTPHandler(),
        _PinnedHTTPSHandler(),
        _NoRedirectHandler(),
    )
