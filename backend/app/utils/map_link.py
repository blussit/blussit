"""Opens a Google Maps short link (maps.app.goo.gl/...) to read the coordinates it points at.

Only Google hosts are ever contacted: the link and every redirect are checked first, so this can't be used to make the
server fetch anything else.
"""
import re
from typing import Optional
from urllib.parse import unquote, urlparse

import httpx

_SHORT = {"maps.app.goo.gl", "goo.gl"}
_GOOGLE = _SHORT | {"www.google.com", "google.com", "maps.google.com", "www.google.co.in", "consent.google.com"}
_NUM = r"(-?\d{1,3}\.\d+)"
_PATTERNS = [
    rf"!3d{_NUM}!4d{_NUM}",
    rf"[?&](?:q|query|ll|destination|daddr)=(?:loc:)?{_NUM},\+?\s*{_NUM}",
    rf"/(?:place|search|dir)/(?:[^/]*/)?{_NUM},\+?{_NUM}",
    rf"@{_NUM},{_NUM}",
]


def point_in(url: str) -> Optional[tuple[float, float]]:
    text = unquote(url)
    for pattern in _PATTERNS:
        m = re.search(pattern, text)
        if m:
            lat, lng = float(m.group(1)), float(m.group(2))
            if abs(lat) <= 90 and abs(lng) <= 180:
                return lat, lng
    return None


def _allowed(url: str, hosts: set[str]) -> bool:
    parts = urlparse(url)
    return parts.scheme == "https" and (parts.hostname or "") in hosts and parts.port in (None, 443)


async def resolve(url: str) -> Optional[tuple[float, float]]:
    if not _allowed(url, _SHORT):
        return None
    async with httpx.AsyncClient(timeout=6.0, follow_redirects=False) as client:
        for _hop in range(4):
            res = await client.get(url)
            url = str(res.headers.get("location") or "")
            if not url:
                return None
            found = point_in(url)
            if found:
                return found
            if not _allowed(url, _GOOGLE):
                return None
    return None
