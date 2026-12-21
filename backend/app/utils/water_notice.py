"""The "water and electricity needed at your location" notice — one rule, one wording.

A water-based wash (Jet, Foam, Star, Deep Cleaning, Bike Wash …) needs a tap and a power socket from the customer; a
WATERLESS wash needs neither. `is_waterless` is a real flag on the service (admin owns it on the Services page), so the
rule is data-driven: the notice is left out ONLY when the visit has at least one wash and every wash on it is
waterless. Add-ons never decide it. Unsure (nothing known, a service that can't be found) always shows the notice —
a missing notice costs a wasted trip, a surplus one costs a line of text.
"""
from typing import Iterable, Optional

from bson import ObjectId

# Same words everywhere the customer reads them; Title Case where it is a heading.
HEADING = "⚠️ Water 💧 And Electricity ⚡ Needed At Your Location"
# Before confirming (the bot's summary, one line).
BEFORE_CONFIRM = "⚠️ Water 💧 And Electricity ⚡ Needed At Your Location."
# After confirming (the last message the customer reads).
AFTER_CONFIRM = "⚠️ Please keep water 💧 and electricity ⚡ ready at your location."
# The WhatsApp template footer / plain-text sentence.
KEEP_READY = "⚠️ Keep water 💧 and electricity ⚡ ready."


def services_need_water_power(services: Iterable[Optional[dict]]) -> bool:
    """True when the visit needs the customer's water and power."""
    washes = [s for s in services if s and not s.get("is_addon")]
    if not washes:
        return True
    return not all(bool(s.get("is_waterless")) for s in washes)


async def visit_needs_water_power(db, service_ids: Iterable[str]) -> bool:
    """`services_need_water_power` for the services with these ids (the booking's or the bot line's)."""
    ids = [ObjectId(str(i)) for i in set(service_ids or []) if i and ObjectId.is_valid(str(i))]
    if not ids:
        return True
    rows = await db.services.find({"_id": {"$in": ids}}, {"is_addon": 1, "is_waterless": 1}).to_list(length=None)
    if len(rows) < len(ids):
        return True  # a service we can't see: show it
    return services_need_water_power(rows)
