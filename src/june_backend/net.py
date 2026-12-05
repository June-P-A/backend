"""Which addresses a model may be reached at, so a model address can't be used to reach cloud secrets or, on a
public deploy, the server's own private network (SSRF)."""

import asyncio
import ipaddress
import socket
from urllib.parse import urlparse

from june_backend import config

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

# Cloud servers answer secrets at these (AWS, GCP, Azure, Alibaba, AWS over IPv6).
_METADATA_NAMES = {"metadata", "metadata.google.internal"}
_METADATA_IPS = {
    ipaddress.ip_address(address)
    for address in ("169.254.169.254", "100.100.100.200", "168.63.129.16", "fd00:ec2::254")
}
_SHARED = ipaddress.ip_network("100.64.0.0/10")  # carrier-grade NAT, also used inside clouds


def _ipv4_shorthand(host: str) -> ipaddress.IPv4Address | None:
    """IPv4 written the old ways browsers and C libraries still accept: 2852039166, 0xA9FEA9FE, 0251.254.169.254."""
    parts = host.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    numbers = []
    for part in parts:
        try:
            if part.lower().startswith("0x"):
                numbers.append(int(part, 16))
            elif len(part) > 1 and part.startswith("0"):
                numbers.append(int(part, 8))
            else:
                numbers.append(int(part, 10))
        except ValueError:
            return None
    *head, last = numbers
    if any(number > 255 for number in head) or last >= 256 ** (4 - len(head)):
        return None
    value = 0
    for number in head:
        value = value * 256 + number
    return ipaddress.IPv4Address((value << (8 * (4 - len(head)))) | last)


def literal_address(host: str) -> IPAddress | None:
    """The IP address `host` spells out, in any form, or None if it is a name."""
    host = host.strip("[]").rstrip(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = _ipv4_shorthand(host)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped
    return address


def refused(address: IPAddress) -> bool:
    """Metadata, link-local and other special addresses always; loopback and private ones on a public deploy."""
    if address in _METADATA_IPS or address.is_link_local or address.is_multicast or address.is_unspecified:
        return True
    # Before `is_reserved`, which also covers ::1.
    if address.is_loopback or address.is_private or (address.version == 4 and address in _SHARED):
        return config.SERVERLESS
    return address.is_reserved


def refused_host(host: str) -> bool:
    """Checks what can be told from the address as written, without looking the name up."""
    host = host.lower().rstrip(".")
    if host in _METADATA_NAMES:
        return True
    address = literal_address(host)
    return address is not None and refused(address)


async def refused_url(url: str) -> bool:
    """Also looks the name up, so a name that points at a refused address (e.g. 169.254.169.254.nip.io) is caught."""
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    if refused_host(host):
        return True
    if literal_address(host) is not None:
        return False
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        return False  # can't be reached at all, which connecting will report
    for *_, sockaddr in found:
        address = ipaddress.ip_address(str(sockaddr[0]).split("%")[0])
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        if refused(address):
            return True
    return False
