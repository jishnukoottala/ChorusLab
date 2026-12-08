"""SSRF guard for outbound fetches (NFR-06).

Residual risk (documented in SECURITY.md): DNS rebinding between this check and the
socket connect. Mitigated by re-checking every redirect hop and short timeouts; full
mitigation would pin the connection to the vetted IP or use an egress proxy.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

from research_team.core.errors import UnsafeURLError

ALLOWED_SCHEMES = frozenset({"http", "https"})
BLOCKED_HOSTNAMES = frozenset({"localhost", "metadata.google.internal", "metadata"})


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
        or ip.is_reserved or ip.is_unspecified
    )


def check_url_syntax(url: str) -> str:
    """Cheap static checks. Returns the hostname."""
    parts = urlsplit(url)
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise UnsafeURLError(url, f"scheme {parts.scheme!r} not allowed")
    if parts.username or parts.password:
        raise UnsafeURLError(url, "credentials in URL")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeURLError(url, "missing host")
    if host in BLOCKED_HOSTNAMES or host.endswith((".localhost", ".internal", ".local")):
        raise UnsafeURLError(url, f"host {host!r} is internal")
    return host


async def assert_public_url(url: str) -> None:
    """Resolve the host and reject the URL if ANY resolved address is non-public."""
    host = check_url_syntax(url)
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        addresses = {literal}
    else:
        loop = asyncio.get_running_loop()
        try:
            infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise UnsafeURLError(url, f"DNS resolution failed: {exc}") from exc
        addresses = {ipaddress.ip_address(info[4][0]) for info in infos}
    blocked = sorted(str(a) for a in addresses if not _is_public(a))
    if blocked:
        raise UnsafeURLError(url, f"resolves to non-public address(es) {blocked}")
