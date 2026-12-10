"""The Delhivery API: pincode check, shipment booking, tracking, cancellation, shipping label and pickup request.

Everything that talks to Delhivery lives here. The pincode check answers None ("unknown") when there is no token or
Delhivery can't be reached, so a courier outage never stops sales. The other calls raise CourierError, and the shop's
courier service decides whether to retry. `create_shipment`, `cancel_shipment` and `request_pickup` act on the live
account and may cost money: only shop_courier_service calls them.
"""
import json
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


class CourierError(Exception):
    """Delhivery didn't do it. `retry` = it may work later (network, their server); otherwise fix something first."""

    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.message, self.retry = message, retry


async def _call(method: str, path: str, **kwargs) -> dict:
    if not settings.DELHIVERY_API_TOKEN:
        raise CourierError("Delhivery isn't connected: the API token is missing on the server")
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            res = await client.request(method, f"{BASE_URL}{path}", headers={"Authorization": f"Token {settings.DELHIVERY_API_TOKEN}"}, **kwargs)
    except httpx.HTTPError as exc:
        raise CourierError(f"Couldn't reach Delhivery ({type(exc).__name__})", retry=True) from exc
    if res.status_code >= 500 or res.status_code == 429:
        raise CourierError(f"Delhivery is unavailable right now ({res.status_code})", retry=True)
    try:
        body = res.json()
    except ValueError:
        body = None
    if res.status_code >= 400:
        detail = " ".join(str(v) for v in body.values()) if isinstance(body, dict) else res.text
        raise CourierError(f"Delhivery refused ({res.status_code}): {detail[:250]}")
    if not isinstance(body, dict):
        raise CourierError("Delhivery sent an unreadable answer", retry=True)
    return body


async def create_shipment(shipment: dict, pickup_location: str) -> str:
    """Books one parcel and returns its waybill (tracking) number."""
    data = json.dumps({"shipments": [shipment], "pickup_location": {"name": pickup_location}}, ensure_ascii=False)
    body = await _call("POST", "/api/cmu/create.json", data={"format": "json", "data": data})
    package = (body.get("packages") or [{}])[0]
    if package.get("status") == "Success" and package.get("waybill"):
        return str(package["waybill"])
    remarks = package.get("remarks")
    why = " ".join(x for x in (remarks if isinstance(remarks, list) else [remarks]) if x) or body.get("rmk") or "no reason given"
    if "insufficient balance" in str(why).lower():
        raise CourierError("Your Delhivery wallet is low on balance. Recharge it in Delhivery One, then press Try Booking Again.")
    raise CourierError(f"Delhivery didn't book it: {str(why)[:250]}")


async def track(waybills: Optional[list[str]] = None, ref: Optional[str] = None) -> list[dict]:
    """The `Shipment` record of each parcel Delhivery knows, by waybill numbers or by our order reference."""
    body = await _call("GET", "/api/v1/packages/json/", params={"waybill": ",".join(waybills)} if waybills else {"ref_ids": ref})
    return [row["Shipment"] for row in body.get("ShipmentData") or [] if row.get("Shipment")]


async def cancel_shipment(waybill: str) -> None:
    body = await _call("POST", "/api/p/edit", json={"waybill": waybill, "cancellation": "true"})
    if body.get("status") not in (True, "true", "True"):
        raise CourierError(f"Delhivery didn't cancel it: {str(body.get('remark') or body.get('error') or 'no reason given')[:250]}")


async def sort_code(waybill: str) -> str:
    """The routing code Delhivery's sorters read; empty when they don't give one (the label is printed without it)."""
    try:
        body = await _call("GET", "/api/p/packing_slip", params={"wbns": waybill})
    except CourierError:
        return ""
    return str(((body.get("packages") or [{}])[0] or {}).get("sort_code") or "").strip()


async def label_url(waybill: str) -> str:
    body = await _call("GET", "/api/p/packing_slip", params={"wbns": waybill, "pdf": "true"})
    for package in body.get("packages") or []:
        if package.get("pdf_download_link"):
            return package["pdf_download_link"]
    raise CourierError("Delhivery has no label for this parcel yet. Try again in a minute.", retry=True)


async def request_pickup(pickup_location: str, date: str, time_: str, count: int) -> str:
    body = await _call("POST", "/fm/request/new/", json={"pickup_location": pickup_location, "pickup_date": date, "pickup_time": time_, "expected_package_count": count})
    if not body.get("pickup_id"):
        raise CourierError(f"Delhivery didn't schedule the pickup: {str(body.get('error') or body)[:250]}")
    return str(body["pickup_id"])
