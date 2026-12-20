"""Which hosts count as "on this computer or its home network".

A model server on another computer of the user's network (Ollama on a
desktop with a GPU at http://192.168.0.20:11434) keeps the data off the
internet just as a loopback one does. `local_networks` (config) lists the
address ranges that count; by default loopback, the RFC 1918 ranges,
link-local and IPv6 unique-local. A name counts only when every address it
resolves to is in one of them, so a name that also resolves to a public
address is refused. Provider clients never follow redirects (_http.client),
so a local server cannot send a request on to a public host.

Limit: a name is resolved when it is checked and again when it is used; a
DNS answer that changes in between is not caught. Use an address (or a
.local name on a network you trust).
"""

from __future__ import annotations

import ipaddress
import socket
import sys
from collections.abc import Callable, Iterable

DEFAULT_LOCAL_NETWORKS = (
    "127.0.0.0/8",
    "::1/128",
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",
    "fc00::/7",
    "fe80::/10",
)

Resolver = Callable[[str], list[str]]


def _resolve(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return []
    return [str(info[4][0]).split("%")[0] for info in infos]


def networks(specs: Iterable[str] | None) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """`local_networks` as networks; ValueError names a bad entry."""
    out = []
    for spec in DEFAULT_LOCAL_NETWORKS if specs is None else specs:
        try:
            out.append(ipaddress.ip_network(str(spec).strip(), strict=False))
        except ValueError:
            raise ValueError(f"local_networks: {spec!r} is not an address range such as 192.168.0.0/16") from None
    return out


def _address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        ip = ipaddress.ip_address(text.strip("[]"))
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def host_is_local(host: str | None, specs: Iterable[str] | None = None, resolve: Resolver | None = None) -> bool:
    """True when every address `host` stands for is in `local_networks`."""
    if not host:
        return False
    name = host.strip("[]").lower().rstrip(".")
    nets = networks(specs)
    if name == "localhost":
        return True
    ip = _address(name)
    addresses = [ip] if ip is not None else [_address(a) for a in (resolve or _resolve)(name)]
    return bool(addresses) and all(a is not None and any(a in n for n in nets) for a in addresses)


_noted: set[str] = set()


def note_cleartext(host: str) -> None:
    """Once per host: plain http to a computer on the user's network."""
    if host in _noted:
        return
    _noted.add(host)
    print(
        f"note: http:// to {host} on your network is not encrypted; anyone on that network can read the "
        "screenshots. Use https:// or an SSH tunnel if the network is shared.",
        file=sys.stderr,
        flush=True,
    )
