"""Delhivery, read-only: can a pincode be delivered to, and which payment methods does it take there.

Nothing here creates or changes anything at Delhivery. With no token, or when Delhivery can't be reached, the answer is
None ("unknown") and checkout carries on with the shop's own delivery rules: a courier outage must not stop sales.
"""
import logging
import re
import time
from typing import Optional

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

BASE_URL = "https://track.delhivery.com"
CACHE_SECONDS = 6 * 3600
RETRY_SECONDS = 60  # how long a failed lookup is remembered, so an outage doesn't slow every checkout
CACHE_SIZE = 5000
_cache: dict[str, tuple[float, Optional[dict]]] = {}

STATE_CODES = {
    "AP": "Andhra Pradesh", "AR": "Arunachal Pradesh", "AS": "Assam", "BR": "Bihar", "CG": "Chhattisgarh", "CT": "Chhattisgarh", "GA": "Goa",
    "GJ": "Gujarat", "HR": "Haryana", "HP": "Himachal Pradesh", "JH": "Jharkhand", "KA": "Karnataka", "KL": "Kerala", "MP": "Madhya Pradesh",
    "MH": "Maharashtra", "MN": "Manipur", "ML": "Meghalaya", "MZ": "Mizoram", "NL": "Nagaland", "OR": "Odisha", "OD": "Odisha", "PB": "Punjab",
    "RJ": "Rajasthan", "SK": "Sikkim", "TN": "Tamil Nadu", "TS": "Telangana", "TG": "Telangana", "TR": "Tripura", "UP": "Uttar Pradesh",
    "UK": "Uttarakhand", "UT": "Uttarakhand", "UA": "Uttarakhand", "WB": "West Bengal", "AN": "Andaman and Nicobar Islands", "CH": "Chandigarh",
    "DN": "Dadra and Nagar Haveli and Daman and Diu", "DD": "Dadra and Nagar Haveli and Daman and Diu", "DL": "Delhi", "JK": "Jammu and Kashmir",
    "LA": "Ladakh", "LD": "Lakshadweep", "PY": "Puducherry",
}


def clear_cache() -> None:
    _cache.clear()


async def _fetch(pincode: str) -> dict:
    async with httpx.AsyncClient(timeout=4.0) as client:
        res = await client.get(f"{BASE_URL}/c/api/pin-codes/json/", params={"filter_codes": pincode}, headers={"Authorization": f"Token {settings.DELHIVERY_API_TOKEN}"})
        res.raise_for_status()
        return res.json()


def _read(body: dict) -> dict:
    codes = body["delivery_codes"]  # an empty list means Delhivery doesn't serve the pincode
    if not codes:
        return {"serviceable": False, "prepaid": False, "cod": False, "city": "", "state": None}
    row = codes[0]["postal_code"]
    paused = "embargo" in str(row.get("remarks") or "").lower()
    prepaid, cod = not paused and row.get("pre_paid") == "Y", not paused and row.get("cod") == "Y"
    return {"serviceable": prepaid or cod, "prepaid": prepaid, "cod": cod, "city": str(row.get("city") or row.get("district") or "").strip(),
            "state": STATE_CODES.get(str(row.get("state_code") or "").upper())}


async def check_pincode(pincode: str) -> Optional[dict]:
    """{serviceable, prepaid, cod, city, state} from Delhivery, or None when it can't be known right now."""
    if not settings.DELHIVERY_API_TOKEN or not re.fullmatch(r"[1-9]\d{5}", pincode or ""):
        return None
    hit = _cache.get(pincode)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    try:
        info, keep = _read(await _fetch(pincode)), CACHE_SECONDS
    except Exception as exc:  # noqa: BLE001 - never let the courier break checkout
        logger.warning("Delhivery pincode check failed: %s", type(exc).__name__)
        info, keep = None, RETRY_SECONDS
    if len(_cache) >= CACHE_SIZE:
        _cache.clear()
    _cache[pincode] = (time.monotonic() + keep, info)
    return info
