"""Pasted Google Maps short links: coordinates are read, and only Google is ever contacted."""
import httpx
import pytest

from app.utils import map_link

pytestmark = pytest.mark.asyncio


def test_coordinates_are_found_in_long_links():
    assert map_link.point_in("https://www.google.com/maps/place/X/@22.70,75.80,17z/data=!3d22.7196!4d75.8577") == (22.7196, 75.8577)
    assert map_link.point_in("https://maps.google.com/?q=22.7196,75.8577") == (22.7196, 75.8577)
    assert map_link.point_in("https://www.google.com/maps/search/22.7196,+75.8577") == (22.7196, 75.8577)
    assert map_link.point_in("https://www.google.com/maps") is None


async def test_only_google_links_are_followed(monkeypatch):
    asked: list[str] = []
    hops = {"https://maps.app.goo.gl/abc": "https://maps.google.com/?q=22.7,75.8", "https://maps.app.goo.gl/bad": "https://evil.example/?x"}

    async def get(self, url, **kw):
        asked.append(str(url))
        return httpx.Response(302, headers={"location": hops[str(url)]} if str(url) in hops else {})

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    assert await map_link.resolve("https://maps.app.goo.gl/abc") == (22.7, 75.8)
    asked.clear()
    for bad in ("http://maps.app.goo.gl/abc", "https://evil.example/x", "https://maps.app.goo.gl:8443/abc", "https://169.254.169.254/latest"):
        assert await map_link.resolve(bad) is None
    assert asked == []
    assert await map_link.resolve("https://maps.app.goo.gl/bad") is None and asked == ["https://maps.app.goo.gl/bad"]
