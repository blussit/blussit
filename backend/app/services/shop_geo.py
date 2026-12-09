"""Where the shop may deliver. Indian states/UTs, and the rule that without a GSTIN the shop sells only inside Madhya Pradesh."""
import re

STATES = [
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa", "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand",
    "Karnataka", "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram", "Nagaland", "Odisha", "Punjab", "Rajasthan",
    "Sikkim", "Tamil Nadu", "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal",
    "Andaman and Nicobar Islands", "Chandigarh", "Dadra and Nagar Haveli and Daman and Diu", "Delhi", "Jammu and Kashmir", "Ladakh", "Lakshadweep", "Puducherry",
]
HOME_STATE = "Madhya Pradesh"
_MP_PREFIXES = ("45", "46", "47", "48")  # postal circles of Madhya Pradesh (49 is Chhattisgarh)


def effective_states(gstin: str | None, delivery_states: list[str] | None) -> list[str]:
    """States we deliver to. No GSTIN -> only Madhya Pradesh (GST registration is generally needed for inter-state sales of goods).
    With a GSTIN -> the admin's list, and an empty list means all of India."""
    if not (gstin or "").strip():
        return [HOME_STATE]
    chosen = [s for s in (delivery_states or []) if s in STATES]
    return chosen or list(STATES)


def check_destination(state: str, pincode: str, allowed: list[str]) -> str | None:
    """None when the address is deliverable, else a customer-facing reason."""
    if not re.fullmatch(r"[1-9]\d{5}", pincode or ""):
        return "Enter a valid 6-digit pincode"
    if state not in STATES:
        return "Choose a state"
    mp_pin = pincode[:2] in _MP_PREFIXES
    if state == HOME_STATE and not mp_pin:
        return "That pincode is not in Madhya Pradesh"
    if mp_pin and state != HOME_STATE:
        return "That pincode is in Madhya Pradesh - please choose Madhya Pradesh"
    if state not in allowed:
        where = allowed[0] if len(allowed) == 1 else "some states"
        return f"We currently deliver only within {where}" if len(allowed) == 1 else f"We do not deliver to {state} yet"
    return None
