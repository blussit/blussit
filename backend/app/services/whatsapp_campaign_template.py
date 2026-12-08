"""
The festival / broadcast WhatsApp template and the rules for the one thing
an admin types into it.

`blussit_festival_greeting` (MARKETING, en): IMAGE header (the festival
picture, sent by public URL), a BODY with exactly one variable {{1}} (the
admin's message) and the footer "Reply STOP to opt out". No buttons: the bot
already treats a free-text "STOP" as the marketing opt-out
(WhatsAppBotService._OPT_OUT_WORDS), so a quick-reply button would add
nothing. Definition only — the founder submits it (Admin -> WhatsApp ->
Templates, or `python -m app.scripts.print_festival_template` for Meta's
create-template call).
"""
import re
import struct
import unicodedata
import zlib

from app.core.config import settings
from app.core.exceptions import BadRequestException

FESTIVAL_TEMPLATE_LANGUAGE = "en"
MAX_MESSAGE_CHARS = 600
FOOTER_TEXT = "Reply STOP to opt out"

# A variable may not start or end a body, so fixed words sit on both sides.
FESTIVAL_BODY = "Greetings from Blussit!\n\n{{1}}\n\nWarm wishes, Team Blussit"
FESTIVAL_EXAMPLE_MESSAGE = (
    "Wishing you and your family a very happy Diwali! Treat your car to a sparkling clean this festive week."
)
HEADER_HANDLE_PLACEHOLDER = "<HEADER_HANDLE_FROM_META_RESUMABLE_UPLOAD>"

# Zero-width / bidi format characters are dropped, except the joiner and the
# variation selector that emoji sequences (family, flags, skin tones) need.
_KEEP_FORMAT = {"‍", "️"}


def festival_template_name() -> str:
    """The template's BASE name (what the founder configured). The version actually used
    is `resolve_festival_template` — a rejected name is resubmitted as `<name>_v2`, ..."""
    return settings.WHATSAPP_FESTIVAL_TEMPLATE_NAME or "blussit_festival_greeting"


_LIVE = ("APPROVED", "PENDING", "IN_APPEAL", "PAUSED")


async def festival_family(db) -> list[dict]:
    """Every stored version of the festival template, newest version first."""
    from app.services.whatsapp_crm_service import split_version

    base, _ = split_version(festival_template_name())
    rows = await db.whatsapp_templates.find({"name": {"$regex": f"^{re.escape(base)}(_v[0-9]+)?$"}}).to_list(length=50)
    return sorted((r for r in rows if split_version(r["name"])[0] == base), key=lambda r: split_version(r["name"])[1], reverse=True)


async def resolve_festival_template(db) -> dict | None:
    """The row campaigns use: the newest APPROVED version, else the newest live one
    (pending / paused), else the newest row (rejected ...), else None."""
    family = await festival_family(db)
    for r in family:
        if r.get("status") == "APPROVED" and not r.get("disabled"):
            return r
    for r in family:
        if r.get("status") in _LIVE and not r.get("disabled"):
            return r
    return family[0] if family else None


def sample_header_png(width: int = 800, height: int = 418, rgb: tuple[int, int, int] = (212, 175, 55)) -> bytes:
    """A small valid solid-colour PNG (pure Python — Pillow is not installed): Meta wants a
    sample picture for an IMAGE-header template; the real picture is sent per campaign."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    row = b"\x00" + bytes(rgb) * width
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * height, 9))
        + chunk(b"IEND", b"")
    )


def sanitize_message(text: str | None, *, max_chars: int = MAX_MESSAGE_CHARS) -> str:
    """The admin's text as one safe template parameter. Meta rejects a
    parameter with a newline, a tab or four or more spaces in a row (132000),
    so every whitespace run — line breaks included — becomes ONE space.
    Control characters go; emoji stay. Raises when nothing is left or the
    result is longer than `max_chars` (never silently cut: the admin would
    send a sentence they did not write)."""
    cleaned = []
    for ch in unicodedata.normalize("NFC", str(text or "")):
        cat = unicodedata.category(ch)
        if ch.isspace() or cat in ("Zl", "Zp", "Zs"):
            cleaned.append(" ")
        elif cat == "Cc":
            continue
        elif cat == "Cf" and ch not in _KEEP_FORMAT:
            continue
        else:
            cleaned.append(ch)
    out = re.sub(r" +", " ", "".join(cleaned)).strip()
    if not out:
        raise BadRequestException("Write the message first")
    if len(out) > max_chars:
        raise BadRequestException(f"The message is {len(out)} characters - keep it to {max_chars} or fewer")
    return out


def render_message(message: str) -> str:
    """What the customer reads under the image (for the preview)."""
    return FESTIVAL_BODY.replace("{{1}}", message)


def festival_template_payload(header_handle: str | None = None, name: str | None = None) -> dict:
    """The exact body of Meta's create-template call
    (POST /{WABA_ID}/message_templates)."""
    return {
        "name": name or festival_template_name(),
        "language": FESTIVAL_TEMPLATE_LANGUAGE,
        "category": "MARKETING",
        "components": [
            {"type": "HEADER", "format": "IMAGE", "example": {"header_handle": [header_handle or HEADER_HANDLE_PLACEHOLDER]}},
            {"type": "BODY", "text": FESTIVAL_BODY, "example": {"body_text": [[FESTIVAL_EXAMPLE_MESSAGE]]}},
            {"type": "FOOTER", "text": FOOTER_TEXT},
        ],
    }


async def submit_festival_template(db) -> dict:
    """Submit the festival template to Meta (Admin -> WhatsApp -> Campaigns, or the bootstrap).
    Without WHATSAPP_FESTIVAL_HEADER_HANDLE a sample picture is uploaded to Meta's Resumable
    Upload API and the handle it returns is used — nothing to configure. An existing live
    version (approved / pending) is left alone; a rejected one is resubmitted as the next
    version (Meta refuses the same name unchanged). Never raises for a Meta refusal."""
    from datetime import datetime, timezone

    from app.core.exceptions import BadRequestException
    from app.services.whatsapp_crm_service import split_version, versioned_name
    from app.services.whatsapp_service import get_whatsapp_provider

    family = await festival_family(db)
    live = next((r for r in family if r.get("status") in _LIVE and not r.get("disabled")), None)
    if live:
        return {"name": live["name"], "status": live["status"], "note": "already exists"}
    base, _ = split_version(festival_template_name())
    if not family:
        name = base
    else:
        newest = family[0]
        name = versioned_name(base, split_version(newest["name"])[1] + 1)
    provider = get_whatsapp_provider(db)
    handle = settings.WHATSAPP_FESTIVAL_HEADER_HANDLE
    if not handle:
        try:
            handle = await provider.mint_header_handle(sample_header_png(), "image/png", "blussit-festival-sample.png")
        except BadRequestException as exc:
            return {"name": name, "status": "ERROR", "note": f"Could not get a sample-image handle from Meta: {exc.message}"}
    result = await provider.create_template(festival_template_payload(handle, name))
    if result.get("error"):
        return {"name": name, "status": "ERROR", "note": str(result["error"])}
    await db.whatsapp_templates.update_one(
        {"name": name},
        {"$set": {"name": name, "status": result.get("status", "PENDING"), "category": result.get("category", "MARKETING"),
                  "language": FESTIVAL_TEMPLATE_LANGUAGE, "body": FESTIVAL_BODY, "param_count": 1, "disabled": False,
                  "has_url_param": False, "rejected_reason": None, "synced_at": datetime.now(timezone.utc)},
         "$setOnInsert": {"created_at": datetime.now(timezone.utc)}},
        upsert=True,
    )
    return {"name": name, "status": result.get("status", "PENDING"), "category": result.get("category", "MARKETING"),
            "note": "festival campaign template submitted"}
