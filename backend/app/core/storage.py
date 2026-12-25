"""
Minimal storage abstraction for user-uploaded files (captain before/after
photos today, and anything else that needs a real file upload later).

STORAGE_PROVIDER selects the backend. "local" writes to disk under UPLOAD_DIR
and serves the file back through the app's own StaticFiles mount (see
app.main) — fine for a single dev/staging instance. "r2" uploads to
Cloudflare R2 (signed S3-compatible PUT, no SDK dependency) and returns the
public object URL — required for any host with an ephemeral filesystem, where
local uploads vanish on every deploy.

Whatever the provider, the contract is the same: give it raw bytes, get
back a short public URL. Only that URL string is ever meant to touch a
MongoDB document — never the raw file bytes. That distinction matters: it
was skipped for captain photos (the frontend sent a base64 data-URI
straight into a booking's `image_url` field), which ballooned each booking
document to ~1.4MB. MongoDB happily stored that, but it made every
full-document read on the bookings collection punishingly slow — an
index-only op like count_documents stayed instant, while find() (needed for
every booking list — admin, manager, captain, customer) had to physically
pull each 1.4MB document off disk and became slow enough to look hung,
and only gets worse as more bookings/photos accumulate. Routing uploads
through here instead keeps every booking document a few KB regardless of
how many photos exist.
"""
import asyncio
import hashlib
import hmac
import io
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

import httpx
from fastapi import UploadFile
from pymongo import ReturnDocument

from app.core.config import settings
from app.core.exceptions import BadRequestException, NotFoundException, StorageUnavailableException
from app.core.http_client import shared_client

logger = logging.getLogger(__name__)

# Where locally-stored uploads are reachable when PUBLIC_BASE_URL isn't
# configured — i.e. a developer running this backend on its default port.
# Production sets PUBLIC_BASE_URL and never falls back here.
LOCAL_FALLBACK_BASE_URL = "http://localhost:8000"

ALLOWED_CONTENT_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/heic": "heic",
    "image/heif": "heif",
}
ALLOWED_DOCUMENT_TYPES = {
    **ALLOWED_CONTENT_TYPES,
    "application/pdf": "pdf",
}
MAX_UPLOAD_BYTES = 8 * 1024 * 1024  # 8MB — generous for a phone-camera photo, not for abuse
# Every URL this module hands out is well under this; a stored "photo URL"
# longer than it is not one of ours.
MAX_STORED_URL_LENGTH = 500


def _r2_http() -> httpx.AsyncClient:
    return shared_client("r2_storage", 60)


def upload_root() -> Path:
    return Path(settings.UPLOAD_DIR)


def private_root() -> Path:
    """Where the local provider keeps identity documents. Deliberately NOT
    under upload_root(): that directory is mounted as public static files
    (/uploads), this one is reachable only through the authorized download
    route."""
    return Path(settings.KYC_PRIVATE_DIR)


# Document keys are server-generated: documents/<32 hex>.<ext>. Anything
# else (traversal, other prefixes, odd characters) is never looked up.
DOCUMENT_KEY_RE = re.compile(r"^documents/[A-Za-z0-9_-]{1,64}\.(jpg|png|webp|heic|heif|pdf)$")
# Served content type comes from the stored extension (decided server-side
# from the file's own bytes at upload) — never from the client or from the
# object store's metadata.
DOCUMENT_MEDIA_TYPES = {
    "jpg": "image/jpeg", "png": "image/png", "webp": "image/webp",
    "heic": "image/heic", "heif": "image/heif", "pdf": "application/pdf",
}


def is_valid_document_key(key: str | None) -> bool:
    return bool(key) and bool(DOCUMENT_KEY_RE.match(key))


def document_media_type(key: str) -> str:
    return DOCUMENT_MEDIA_TYPES.get(key.rsplit(".", 1)[-1].lower(), "application/octet-stream")


# Magic-byte prefixes for the accepted formats — the client's Content-Type
# header is attacker-controlled; the first bytes of the file are not.
_MAGIC_PREFIXES: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xd8\xff", "jpg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"RIFF", "webp"),  # RIFF....WEBP — refined below
)


def _sniff_image_ext(head: bytes) -> str | None:
    for prefix, ext in _MAGIC_PREFIXES:
        if head.startswith(prefix):
            if ext == "webp" and head[8:12] != b"WEBP":
                continue
            return ext
    # HEIC/HEIF: ISO-BMFF "ftyp" box with a heic/heif/mif1 brand.
    if len(head) >= 12 and head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"heif", b"mif1", b"msf1"):
        return "heic"
    return None


# --- WebP re-encoding for site pictures (services, tiles, products, banners) ---
WEBP_MAX_DIMENSION = 1600  # the largest a site picture is ever shown is far below this
WEBP_QUALITY = 80
# Refuse absurd canvases up front — a small file can decode to gigabytes of pixels.
MAX_IMAGE_PIXELS = 40_000_000
# A transparent graphic this small is tried lossless too (logos, icons) and the smaller file wins.
LOSSLESS_TRY_MAX_SIDE = 512


def optimize_to_webp(data: bytes, ext: str) -> tuple[bytes, str]:
    """Re-encode a JPEG/PNG/WebP site picture as a smaller WebP: orientation
    applied then all metadata dropped, longest side capped at WEBP_MAX_DIMENSION,
    never upscaled. Returns (bytes, extension). The ORIGINAL comes back
    unchanged when it can't be improved (already small, animated, not a
    format we re-encode, or the WebP wouldn't be smaller) or can't be decoded —
    the magic-byte check upstream already vouched for what it is."""
    if ext not in ("jpg", "png", "webp"):
        return data, ext
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        im = Image.open(io.BytesIO(data))
        width, height = im.size
        if width * height > MAX_IMAGE_PIXELS:
            raise BadRequestException("That picture is too large in pixels — please upload one under about 6000 x 6000")
        if getattr(im, "is_animated", False):
            return data, ext
        needs_resize = max(width, height) > WEBP_MAX_DIMENSION
        if ext == "webp" and not needs_resize:
            return data, ext  # already the target format and size: re-encoding would only lose quality
        im.load()
        im = ImageOps.exif_transpose(im)
        if needs_resize or max(im.size) > WEBP_MAX_DIMENSION:
            im.thumbnail((WEBP_MAX_DIMENSION, WEBP_MAX_DIMENSION), Image.LANCZOS)
        has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
        im = im.convert("RGBA" if has_alpha else "RGB")  # also drops the palette / CMYK / 16-bit modes
        out = io.BytesIO()
        im.save(out, "WEBP", quality=WEBP_QUALITY, method=4)  # no exif/icc passed: metadata is stripped
        best = out.getvalue()
        if has_alpha and max(im.size) <= LOSSLESS_TRY_MAX_SIDE:
            lossless = io.BytesIO()
            im.save(lossless, "WEBP", lossless=True, method=4)
            if len(lossless.getvalue()) < len(best):
                best = lossless.getvalue()
        if not needs_resize and len(best) >= len(data):
            return data, ext
        return best, "webp"
    except BadRequestException:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return data, ext


async def save_photo_upload(file: UploadFile, *, optimize: bool = False) -> str:
    """Validates and persists one uploaded photo, returns its public URL.
    optimize=True (site pictures only) stores a smaller WebP instead of the
    original bytes; job proof photos and anything WhatsApp must accept
    (campaign headers need JPEG/PNG) leave it off and are stored as sent."""
    if not ALLOWED_CONTENT_TYPES.get(file.content_type or ""):
        raise BadRequestException("Only JPEG, PNG, WEBP, or HEIC photos are accepted")

    # Stream in chunks and abort the moment the cap is crossed — reading the
    # whole body first meant a multi-GB POST sat fully in RAM before the 8MB
    # check ever ran (an easy OOM on a small single-worker box).
    chunks: list[bytes] = []
    received = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        received += len(chunk)
        if received > MAX_UPLOAD_BYTES:
            raise BadRequestException("Photo is too large (max 8MB)")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise BadRequestException("The uploaded file is empty")

    # The stored extension comes from the actual bytes, never the header —
    # an HTML/script payload labeled image/png must not land on our origin.
    ext = _sniff_image_ext(data[:16])
    if not ext:
        raise BadRequestException("That file doesn't look like a photo — please upload a real JPEG/PNG/WEBP/HEIC image")

    content_type = file.content_type or "application/octet-stream"
    if optimize:
        data, ext = await asyncio.to_thread(optimize_to_webp, data, ext)
        content_type = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}.get(ext, content_type)

    if settings.STORAGE_PROVIDER == "r2":
        return await _r2_upload(data, ext, content_type)
    if settings.STORAGE_PROVIDER != "local":
        raise BadRequestException(f"Storage provider '{settings.STORAGE_PROVIDER}' is not configured")

    subdir = upload_root() / "photos"
    subdir.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}.{ext}"
    (subdir / filename).write_bytes(data)

    # An ABSOLUTE url: these are rendered by the frontend, which is served
    # from a different origin, so a host-less "/uploads/..." would 404
    # there. Blank config (dev) means this backend's local address.
    base = (settings.PUBLIC_BASE_URL or LOCAL_FALLBACK_BASE_URL).rstrip("/")
    return f"{base}/uploads/photos/{filename}"


MAX_VIDEO_BYTES = 30 * 1024 * 1024  # 30 MB: a short product clip, not a film


def _sniff_video_ext(head: bytes) -> str | None:
    """mp4 (ISO-BMFF "ftyp" box, but not a phone's .mov or a HEIC photo) or webm (EBML header)."""
    if len(head) >= 12 and head[4:8] == b"ftyp" and head[8:12] not in (b"qt  ", b"heic", b"heix", b"heif", b"mif1", b"msf1"):
        return "mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm"
    return None


async def save_video_upload(file: UploadFile) -> str:
    """Validates and stores one short product video (MP4 or WebM, up to 30 MB); returns its public URL.
    The stored type comes from the file's own bytes, never the client's header."""
    chunks: list[bytes] = []
    received = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        received += len(chunk)
        if received > MAX_VIDEO_BYTES:
            raise BadRequestException("The video is too large - keep it under 30 MB (a short clip of 30 to 60 seconds is plenty)")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise BadRequestException("The uploaded file is empty")
    ext = _sniff_video_ext(data[:16])
    if not ext:
        raise BadRequestException("Use an MP4 or WebM video. A phone .mov file can be exported as MP4 first.")
    content_type = "video/mp4" if ext == "mp4" else "video/webm"
    if settings.STORAGE_PROVIDER == "r2":
        return await _r2_upload(data, ext, content_type, prefix="videos")
    if settings.STORAGE_PROVIDER != "local":
        raise BadRequestException(f"Storage provider '{settings.STORAGE_PROVIDER}' is not configured")
    subdir = upload_root() / "videos"
    subdir.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}.{ext}"
    (subdir / filename).write_bytes(data)
    base_url = (settings.PUBLIC_BASE_URL or LOCAL_FALLBACK_BASE_URL).rstrip("/")
    return f"{base_url}/uploads/videos/{filename}"


async def save_document_upload(file: UploadFile) -> str:
    """Validate and persist an identity document through the configured provider."""
    extension = ALLOWED_DOCUMENT_TYPES.get(file.content_type or "")
    if not extension:
        raise BadRequestException("Only PDF, JPEG, PNG, WEBP, or HEIC documents are accepted")

    chunks: list[bytes] = []
    received = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        received += len(chunk)
        if received > MAX_UPLOAD_BYTES:
            raise BadRequestException("Document is too large (max 8MB)")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise BadRequestException("The uploaded document is empty")

    if extension == "pdf" and not data.startswith(b"%PDF-"):
        raise BadRequestException("That file doesn't look like a valid PDF")
    if extension != "pdf":
        # The stored extension (hence the type it is served as) comes from
        # the file's own bytes, never from the client's header.
        sniffed = _sniff_image_ext(data[:16])
        if not sniffed:
            raise BadRequestException("That file doesn't look like a valid image")
        extension = sniffed

    if settings.STORAGE_PROVIDER == "r2":
        key = await _r2_upload(
            data,
            extension,
            DOCUMENT_MEDIA_TYPES.get(extension, "application/octet-stream"),
            prefix="documents",
            bucket=settings.R2_PRIVATE_BUCKET_NAME,
            private=True,
        )
        return f"{settings.PUBLIC_BASE_URL.rstrip('/')}{settings.API_V1_PREFIX}/uploads/document/{quote(key, safe='/')}"
    if settings.STORAGE_PROVIDER != "local":
        raise BadRequestException(f"Storage provider '{settings.STORAGE_PROVIDER}' is not configured")

    subdir = private_root() / "documents"
    subdir.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}.{extension}"
    (subdir / filename).write_bytes(data)
    # Local documents are private too: the URL is the authorized download
    # route, never a static /uploads path.
    return f"{_document_route_base()}documents/{filename}"


def _local_upload_base() -> str:
    return f"{(settings.PUBLIC_BASE_URL or LOCAL_FALLBACK_BASE_URL).rstrip('/')}/uploads/"


def _document_route_base() -> str:
    base = (settings.PUBLIC_BASE_URL or LOCAL_FALLBACK_BASE_URL).rstrip("/")
    return f"{base}{settings.API_V1_PREFIX}/uploads/document/"


def is_own_upload_url(url: str | None) -> bool:
    """True only for a URL our own storage handed out: the public R2
    bucket, the protected document-download route, or (local storage, dev)
    this backend's /uploads/ mount. Records that store a photo/document
    URL (before/after photos, KYC) accept nothing else — an arbitrary URL
    there renders a stranger's image in staff screens, or (KYC) names
    someone else's private document."""
    if not url or len(url) > MAX_STORED_URL_LENGTH or any(ch.isspace() for ch in url) or ".." in url:
        return False
    prefixes = []
    if settings.R2_PUBLIC_BASE_URL:
        prefixes.append(f"{settings.R2_PUBLIC_BASE_URL.rstrip('/')}/")
    if settings.PUBLIC_BASE_URL or settings.STORAGE_PROVIDER == "local":
        prefixes.append(_document_route_base())
    if settings.STORAGE_PROVIDER == "local":
        prefixes.append(_local_upload_base())
    return any(url.startswith(p) and len(url) > len(p) for p in prefixes)


def document_key_for_url(url: str) -> str | None:
    """The storage key behind a document URL save_document_upload returned
    ("documents/<id>.<ext>"), or None for any other URL."""
    for base in (_document_route_base() if (settings.PUBLIC_BASE_URL or settings.STORAGE_PROVIDER == "local") else None, _local_upload_base()):
        if base and url.startswith(base):
            key = unquote(url[len(base):]).strip("/")
            if key.startswith("documents/") and ".." not in key.split("/"):
                return key
    return None


def photo_key_for_url(url: str | None) -> str | None:
    """The storage key behind a photo URL save_photo_upload returned — the
    R2 object key ("<prefix>/<id>.<ext>") or, local storage, "photos/<file>"
    — else None (not one of ours)."""
    if not url or not is_own_upload_url(url):
        return None
    bases = []
    if settings.R2_PUBLIC_BASE_URL:
        bases.append(f"{settings.R2_PUBLIC_BASE_URL.rstrip('/')}/")
    if settings.STORAGE_PROVIDER == "local":
        bases.append(_local_upload_base())
    for base in bases:
        if url.startswith(base):
            key = unquote(url[len(base):]).strip("/")
            if key and ".." not in key.split("/") and not key.startswith("documents/"):
                return key
    return None


# --- Photo upload records (audit CAP-02) ---------------------------------
# Every photo upload is recorded in `uploaded_photos`:
#   {_id: <storage key>, url, uploader_id, role, service_center_id,
#    created_at (UTC), used_by: None | {booking_id, step, at}}
# A captain's before/after photo step CLAIMS its photo with
# claim_uploaded_photo: only the captain who uploaded it, only a recent
# upload, and only once — so one old URL can't serve as both before and
# after photo, or on two bookings, or for another captain.
PHOTO_RECORDS = "uploaded_photos"
PHOTO_CLAIM_MAX_AGE = timedelta(hours=6)


async def record_photo_upload(db, url: str, uploader_id: str, role: str, service_center_id: str | None = None) -> dict:
    """Record who uploaded this photo, when. Raises if it can't — an
    unrecorded photo could never be claimed by a job step anyway."""
    key = photo_key_for_url(url)
    if not key:
        raise BadRequestException("Photo upload to storage failed - please try again")
    doc = {
        "_id": key, "url": url, "uploader_id": uploader_id, "role": role, "service_center_id": service_center_id,
        "created_at": datetime.now(timezone.utc), "used_by": None,
    }
    await db[PHOTO_RECORDS].insert_one(doc)
    return doc


async def claim_uploaded_photo(
    db, url: str | None, captain_id: str, *, booking_id: str, step: str, max_age: timedelta = PHOTO_CLAIM_MAX_AGE,
) -> dict | None:
    """Atomically mark this upload as used by (booking, step) — only when
    `captain_id` uploaded it, within `max_age`, and nothing used it before.
    Returns the claimed record, or None: the caller refuses the photo
    ("take a fresh photo"). One guarded write, so two steps racing for the
    same file can't both win."""
    key = photo_key_for_url(url)
    if not key:
        return None
    now = datetime.now(timezone.utc)
    return await db[PHOTO_RECORDS].find_one_and_update(
        {"_id": key, "uploader_id": captain_id, "created_at": {"$gte": now - max_age}, "used_by": None},
        {"$set": {"used_by": {"booking_id": booking_id, "step": step, "at": now}}},
        return_document=ReturnDocument.AFTER,
    )


def _aws_signing_key(secret: str, date_stamp: str, region: str, service: str) -> bytes:
    key = ("AWS4" + secret).encode()
    for part in (date_stamp, region, service, "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return key


def _r2_config(bucket_override: str | None = None) -> tuple[str, str, str, str, str]:
    endpoint = settings.R2_ENDPOINT_URL.rstrip("/")
    bucket = (bucket_override or settings.R2_BUCKET_NAME).strip("/")
    public_base = settings.R2_PUBLIC_BASE_URL.rstrip("/")
    access_key = settings.R2_ACCESS_KEY_ID
    secret_key = settings.R2_SECRET_ACCESS_KEY
    if not endpoint and public_base and bucket:
        parsed = urlparse(public_base)
        if parsed.netloc.endswith(".r2.cloudflarestorage.com"):
            endpoint = f"{parsed.scheme}://{parsed.netloc}"
    if not (endpoint and bucket and access_key and secret_key) or (bucket_override is None and not public_base):
        raise BadRequestException("Cloudflare R2 storage selected but credentials are not configured")
    return endpoint, bucket, public_base, access_key, secret_key


async def _r2_upload(
    data: bytes,
    ext: str,
    content_type: str,
    prefix: str | None = None,
    bucket: str | None = None,
    private: bool = False,
) -> str:
    """Signed S3-compatible PUT to Cloudflare R2. R2 accepts the standard
    AWS Signature V4 flow with region "auto"; the object is then read back
    via R2_PUBLIC_BASE_URL."""
    endpoint, bucket, public_base, access_key, secret_key = _r2_config(bucket)
    object_prefix = (prefix if prefix is not None else settings.R2_UPLOAD_PREFIX).strip("/")
    key = f"{object_prefix}/{uuid.uuid4().hex}.{ext}" if object_prefix else f"{uuid.uuid4().hex}.{ext}"

    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or not parsed.netloc:
        raise BadRequestException("Cloudflare R2 endpoint must be an https URL")

    encoded_bucket = quote(bucket, safe="")
    encoded_key = "/".join(quote(part, safe="") for part in key.split("/"))
    canonical_uri = f"/{encoded_bucket}/{encoded_key}"
    url = f"{endpoint}{canonical_uri}"

    now = datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    region = "auto"
    service = "s3"
    payload_hash = hashlib.sha256(data).hexdigest()
    host = parsed.netloc
    # Public objects get a year-long cache lifetime: the key is a random uuid, so a file never changes
    # under its URL. Without it the browser re-downloaded service photos on every visit (Lighthouse:
    # "efficient cache lifetimes"). Private documents are served through the API, which sets its own.
    cache_control = None if private else "public, max-age=31536000, immutable"
    if cache_control:
        signed_headers = "cache-control;content-type;host;x-amz-content-sha256;x-amz-date"
        canonical_headers = (
            f"cache-control:{cache_control}\n"
            f"content-type:{content_type}\n"
            f"host:{host}\n"
            f"x-amz-content-sha256:{payload_hash}\n"
            f"x-amz-date:{amz_date}\n"
        )
    else:
        signed_headers = "content-type;host;x-amz-content-sha256;x-amz-date"
        canonical_headers = (
            f"content-type:{content_type}\n"
            f"host:{host}\n"
            f"x-amz-content-sha256:{payload_hash}\n"
            f"x-amz-date:{amz_date}\n"
        )
    canonical_request = "\n".join(("PUT", canonical_uri, "", canonical_headers, signed_headers, payload_hash))
    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join((
        "AWS4-HMAC-SHA256",
        amz_date,
        credential_scope,
        hashlib.sha256(canonical_request.encode()).hexdigest(),
    ))
    signing_key = _aws_signing_key(secret_key, date_stamp, region, service)
    signature = hmac.new(signing_key, string_to_sign.encode(), hashlib.sha256).hexdigest()
    authorization = (
        "AWS4-HMAC-SHA256 "
        f"Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )

    request_headers = {
        "Authorization": authorization,
        "Content-Type": content_type,
        "X-Amz-Content-SHA256": payload_hash,
        "X-Amz-Date": amz_date,
    }
    if cache_control:
        request_headers["Cache-Control"] = cache_control

    try:
        response = await _r2_http().put(url, content=data, headers=request_headers)
    except httpx.HTTPError as exc:  # connect/read timeout, DNS, reset — R2 is down, not the photo
        logger.warning("R2 upload unreachable: %s", type(exc).__name__)
        raise StorageUnavailableException() from exc
    if response.status_code >= 500 or response.status_code == 429:
        logger.warning("R2 upload failed on R2's side: HTTP %s", response.status_code)
        raise StorageUnavailableException()
    if response.status_code >= 300:
        raise BadRequestException("Photo upload to storage failed - please try again")
    if private:
        return key
    return f"{public_base}/{encoded_key}"


async def _r2_delete(key: str, bucket_name: str | None = None) -> bool:
    """Signed DELETE of one object (public bucket unless `bucket_name` names another, e.g. the private one). True = gone (or it was
    never there); raises StorageUnavailableException for an outage so a retention pass keeps the record and tries again on the next pass."""
    endpoint, bucket, _, access_key, secret_key = _r2_config(bucket_name)
    parsed = urlparse(endpoint)
    encoded_bucket = quote(bucket, safe="")
    encoded_key = "/".join(quote(part, safe="") for part in key.split("/"))
    canonical_uri = f"/{encoded_bucket}/{encoded_key}"
    url = f"{endpoint}{canonical_uri}"
    now = datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(b"").hexdigest()
    signed_headers = "host;x-amz-content-sha256;x-amz-date"
    canonical_headers = f"host:{parsed.netloc}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n"
    canonical_request = "\n".join(("DELETE", canonical_uri, "", canonical_headers, signed_headers, payload_hash))
    credential_scope = f"{date_stamp}/auto/s3/aws4_request"
    string_to_sign = "\n".join(("AWS4-HMAC-SHA256", amz_date, credential_scope, hashlib.sha256(canonical_request.encode()).hexdigest()))
    signature = hmac.new(_aws_signing_key(secret_key, date_stamp, "auto", "s3"), string_to_sign.encode(), hashlib.sha256).hexdigest()
    authorization = f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, SignedHeaders={signed_headers}, Signature={signature}"
    try:
        response = await _r2_http().delete(url, headers={"Authorization": authorization, "X-Amz-Content-Sha256": payload_hash, "X-Amz-Date": amz_date})
    except httpx.HTTPError as exc:
        logger.warning("R2 delete unreachable: %s", type(exc).__name__)
        raise StorageUnavailableException() from exc
    if response.status_code >= 500 or response.status_code == 429:
        raise StorageUnavailableException()
    if response.status_code == 404:
        return True  # already gone
    if response.status_code == 403:
        logger.warning("R2 refused a photo delete (403) — check the storage credentials; the record is kept")
        return False
    return response.status_code < 300


async def delete_stored_photo(key: str | None) -> bool:
    """Remove the stored file behind an `uploaded_photos` record (its `_id` is the storage key). Never touches documents/ (KYC) keys
    or anything outside the photo area. True = the file is gone (or was already gone); False = refused (not a photo key);
    raises StorageUnavailableException when the store is down."""
    key = (key or "").strip().strip("/")
    if not key or ".." in key.split("/") or key.startswith("documents/"):
        return False
    if settings.STORAGE_PROVIDER == "r2":
        return await _r2_delete(key)
    if settings.STORAGE_PROVIDER != "local":
        return False
    root = upload_root().resolve()
    target = (root / key).resolve()
    if root not in target.parents:  # path traversal guard
        return False
    try:
        target.unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove a stored photo file", exc_info=True)
        raise StorageUnavailableException()
    return True


async def _r2_get(bucket_name: str, key: str) -> bytes | None:
    """Signed GET of one object. None = no such object; raises for outages."""
    endpoint, bucket, _, access_key, secret_key = _r2_config(bucket_name)
    parsed = urlparse(endpoint)
    encoded_bucket = quote(bucket, safe="")
    encoded_key = "/".join(quote(part, safe="") for part in key.split("/"))
    canonical_uri = f"/{encoded_bucket}/{encoded_key}"
    url = f"{endpoint}{canonical_uri}"
    now = datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(b"").hexdigest()
    signed_headers = "host;x-amz-content-sha256;x-amz-date"
    canonical_headers = f"host:{parsed.netloc}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n"
    canonical_request = "\n".join(("GET", canonical_uri, "", canonical_headers, signed_headers, payload_hash))
    credential_scope = f"{date_stamp}/auto/s3/aws4_request"
    string_to_sign = "\n".join((
        "AWS4-HMAC-SHA256", amz_date, credential_scope,
        hashlib.sha256(canonical_request.encode()).hexdigest(),
    ))
    signing_key = _aws_signing_key(secret_key, date_stamp, "auto", "s3")
    signature = hmac.new(signing_key, string_to_sign.encode(), hashlib.sha256).hexdigest()
    authorization = (
        "AWS4-HMAC-SHA256 "
        f"Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    try:
        response = await _r2_http().get(url, headers={
            "Authorization": authorization,
            "X-Amz-Content-Sha256": payload_hash,
            "X-Amz-Date": amz_date,
        })
    except httpx.HTTPError as exc:
        logger.warning("R2 document fetch unreachable: %s", type(exc).__name__)
        raise StorageUnavailableException("Document storage is unreachable right now — please try again in a minute.") from exc
    if response.status_code >= 500 or response.status_code == 429:
        raise StorageUnavailableException("Document storage is unreachable right now — please try again in a minute.")
    if response.status_code in (403, 404):
        return None
    if response.status_code >= 300:
        raise BadRequestException("Document could not be retrieved")
    return response.content


async def download_private_document(key: str) -> tuple[bytes, str]:
    """Read one identity document. The key is validated against the
    server-generated shape first (no traversal, no foreign prefixes), and
    the returned type comes from the extension allowlist — never from the
    object store's metadata or a client header.

    local provider: the private directory (a file left in the old public
    uploads/documents folder is still readable until the boot migration
    moves it). r2: the private bucket; if the object is not there yet
    (documents uploaded before the private bucket existed), the legacy
    bucket is tried so production keeps working during the migration."""
    if not is_valid_document_key(key):
        raise NotFoundException("Document not found — it may have been removed; ask the owner to upload it again.")
    content_type = document_media_type(key)
    if settings.STORAGE_PROVIDER == "local":
        name = key.split("/", 1)[1]
        for root in (private_root(), upload_root()):
            path = root / "documents" / name
            if path.is_file():
                return path.read_bytes(), content_type
        raise NotFoundException("Document not found — it may have been removed; ask the owner to upload it again.")
    data = await _r2_get(settings.R2_PRIVATE_BUCKET_NAME, key)
    if data is None and settings.R2_BUCKET_NAME != settings.R2_PRIVATE_BUCKET_NAME:
        data = await _r2_get(settings.R2_BUCKET_NAME, key)
    if data is None:
        raise NotFoundException("Document not found — it may have been removed; ask the owner to upload it again.")
    return data, content_type
