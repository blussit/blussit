"""Site pictures (services, tiles, products, banners) are stored as smaller WebP; everything else is stored as sent."""
import io
import os
import random

import pytest
from PIL import Image

from app.core import storage
from app.core.exceptions import BadRequestException
from tests.test_whatsapp_campaigns import _auth, _client

pytestmark = pytest.mark.asyncio


def _noisy(w: int, h: int, mode: str = "RGB") -> Image.Image:
    rnd = random.Random(7)
    base = Image.frombytes("RGB", (w, h), bytes(rnd.getrandbits(8) for _ in range(w * h * 3)))
    return base if mode == "RGB" else base.convert(mode)


def _encode(im: Image.Image, fmt: str, **kw) -> bytes:
    out = io.BytesIO()
    im.save(out, fmt, **kw)
    return out.getvalue()


def test_big_jpeg_becomes_a_smaller_capped_webp():
    jpeg = _encode(_noisy(2400, 1800), "JPEG", quality=95)
    out, ext = storage.optimize_to_webp(jpeg, "jpg")
    assert ext == "webp" and out[:4] == b"RIFF" and out[8:12] == b"WEBP"
    assert len(out) < len(jpeg)
    assert max(Image.open(io.BytesIO(out)).size) == storage.WEBP_MAX_DIMENSION


def test_small_picture_is_never_upscaled():
    png = _encode(_noisy(300, 200), "PNG")
    out, ext = storage.optimize_to_webp(png, "png")
    got = Image.open(io.BytesIO(out)).size if ext == "webp" else (300, 200)
    assert got == (300, 200)


def test_transparent_png_keeps_its_transparency():
    im = Image.new("RGBA", (400, 300), (0, 0, 0, 0))
    for x in range(100, 300):
        for y in range(80, 220):
            im.putpixel((x, y), (200, 30, 30, 255))
    png = _encode(im, "PNG")
    out, ext = storage.optimize_to_webp(png, "png")
    if ext == "webp":
        back = Image.open(io.BytesIO(out)).convert("RGBA")
        assert back.getpixel((5, 5))[3] == 0 and back.getpixel((150, 120))[3] == 255
    else:
        assert out == png  # only kept as PNG when the WebP would not have been smaller


def test_phone_orientation_is_applied_before_metadata_is_dropped():
    im = _noisy(300, 100)
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 clockwise to view
    jpeg = _encode(im, "JPEG", quality=90, exif=exif)
    out, ext = storage.optimize_to_webp(jpeg, "jpg")
    assert ext == "webp"
    assert Image.open(io.BytesIO(out)).size == (100, 300)
    assert not Image.open(io.BytesIO(out)).getexif()


def test_webp_already_small_is_left_alone():
    webp = _encode(_noisy(200, 200), "WEBP", quality=80)
    assert storage.optimize_to_webp(webp, "webp") == (webp, "webp")


def test_animated_webp_is_left_alone():
    frames = [_noisy(64, 64), _noisy(64, 64)]
    anim = _encode(frames[0], "WEBP", save_all=True, append_images=frames[1:], duration=100, loop=0)
    assert storage.optimize_to_webp(anim, "webp") == (anim, "webp")


def test_undecodable_bytes_fall_back_to_the_original():
    junk = b"\xff\xd8\xff" + os.urandom(64)
    assert storage.optimize_to_webp(junk, "jpg") == (junk, "jpg")


def test_other_formats_are_not_touched():
    assert storage.optimize_to_webp(b"anything", "heic") == (b"anything", "heic")


def test_absurd_canvas_is_refused():
    huge = _encode(Image.new("1", (7000, 7000)), "PNG")
    with pytest.raises(BadRequestException):
        storage.optimize_to_webp(huge, "png")


async def test_admin_image_route_stores_webp_and_campaign_route_stays_as_sent(db, tmp_path, monkeypatch):
    monkeypatch.setattr(storage.settings, "STORAGE_PROVIDER", "local")
    monkeypatch.setattr(storage, "upload_root", lambda: tmp_path)
    admin = await db.users.find_one({"role": "admin"})
    h = _auth(str(admin["_id"]), "admin", None, admin.get("token_version", 0))
    png = _encode(_noisy(900, 600), "PNG")
    async with _client() as c:
        r = await c.post("/api/v1/services/image", files={"file": ("pic.png", png, "image/png")}, headers=h)
    assert r.status_code == 200, r.text
    url = r.json()["data"]["url"]
    assert url.endswith(".webp")
    stored = next((tmp_path / "photos").glob("*.webp"))
    assert stored.read_bytes()[8:12] == b"WEBP" and stored.stat().st_size < len(png)
    await db.uploaded_photos.delete_many({"url": url})

    class _Up:  # a job-proof / WhatsApp-header style upload (optimize off) keeps the sent bytes and type
        content_type = "image/png"
        _once = [png]

        async def read(self, n=-1):
            return self._once.pop(0) if self._once else b""

    kept = await storage.save_photo_upload(_Up())
    assert kept.endswith(".png")
