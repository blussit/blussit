"""The money EVENT LOG (docs/MONEY_SINGLE_SOURCE.md §3.2, §4 stage 2, §6.2) — history, written ALONGSIDE the old fields.

An event is a `booking_adjustments` row with `ledger_event: true` (no new collection). The log is the DELTA of `derive()` across
one write, so `reduce(events) == the booking's own money` BY CONSTRUCTION for every writer that records its change here:

    charge            Δ of the gross bill (total + discounts)                     detail.source = "bill"
    discount          −Δ of a discount part                                        detail.part ∈ other | manager | captain
    tip               Δ of the tip (and the bucket it sits in)                     detail.bucket
    payment           Δ amount received (≥ 0)   detail {cash, online, method}
    payment_correction  the same, when money received went DOWN
    wallet_spend      Δ of the customer's own wallet balance spent on the bill
    refund_due        Δ of the money owed back to the customer                     (never credits the wallet)
    handover          Δ of the cash the booking's captain holds
    earning_set       Δ of the captain's earning for the job                       detail.absolute
    completed | cancelled | refund | reversal   amount 0 — the money STATE changed   detail.state
    opening           amount 0 — the snapshot a LEGACY booking had before its first ledger write (lazy: no history is invented)
    ack | legacy_correction   written by the Money Check (admin decisions)

All amounts are signed integer PAISE. The log is APPEND-ONLY: a correction is a new event, nothing is edited or deleted.
It is switched on by the admin-owned setting `money_ledger_write` (default OFF, read with a 30 s cache). With it off NOTHING
here writes and nothing reads events. Boot / deploy never write events — only a money transaction (or the admin backfill).

ENTITY EVENTS (12-22, docs/MONEY_SINGLE_SOURCE.md §8): money that is NOT a booking — a plan sale, a society payment, a shop order, a
refund, a captain's accrued pay — records its history the same way, in the same collection, with `entity_type` + `entity_id` (and no
booking). `record_entity_event(...)` appends ONE keyed event inside the caller's transaction; `entity_balance(events)` is the pure
reducer. Kinds are free-form per entity type (`sale`, `refund`, `accrue`, `pay`, `reversal`, …); amounts are signed integer paise.
Their `booking_id` is the synthetic string `"{entity_type}:{entity_id}"`, so the existing unique `(booking_id, seq)` index gives every
entity its own gap-free sequence and the unique `key` makes a replay a no-op — no second index and no new collection.

Events are written INSIDE the caller's transaction (`session`), so a money change and its history commit or roll back together.
`ts` / `ist_day` are stored on the event (no per-screen timezone maths); events carry no `actor_id` / `created_at`, so the staff
price-change throttle and the adjustment-history screens (which key on those) never see them."""
from __future__ import annotations

import logging
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId

from app.services import booking_money as bm
from app.utils.timezone import now_ist

logger = logging.getLogger(__name__)

SETTING_KEY = "money_ledger_write"
_CACHE_SECONDS = 30.0
_flag_cache: dict[str, tuple[float, bool]] = {}

# What a booking's ledger tracks (all integer paise). `gross` = total + every discount: so total = gross − discounts.
COMPONENTS = (
    "gross", "disc_other", "disc_manager", "disc_captain", "tip", "amount_paid", "paid_cash", "paid_online",
    "wallet_applied", "refund_due", "captain_held", "captain_earning",
)
ENTITY_TYPES = frozenset({"booking", "plan_sale", "society_payment", "shop_order", "refund", "captain_pay"})
EVENT_KINDS = frozenset({
    "opening", "charge", "discount", "tip", "payment", "payment_correction", "wallet_spend", "refund_due", "refund", "handover",
    "earning_set", "completed", "cancelled", "reversal", "legacy_correction", "ack", "catch_up",
})
_DEFAULT_STATE = {"status": "open", "terminal": None, "deleted": False, "tip_bucket": "paid_cash"}

# What a money transaction captured about its bookings BEFORE it wrote: {"on": bool, "before": {booking_id: doc}} where `{}` means
# "this write creates the booking". `MoneyService.commit` opens one; the universal after-money-change hook (`sync_after`) reads it,
# so a legacy booking's first ledger write still knows what the booking was and its first change is an event, not a silent opening.
_SCOPE: ContextVar[dict | None] = ContextVar("money_events_scope", default=None)


def open_scope(on: bool) -> tuple[dict, Any]:
    """(scope, token) — a fresh scope, or the enclosing one (token None) when a money transaction is already running."""
    cur = _SCOPE.get()
    if cur is not None:
        cur["on"] = cur["on"] or on
        return cur, None
    scope = {"on": on, "before": {}}
    return scope, _SCOPE.set(scope)


def close_scope(token) -> None:
    if token is not None:
        _SCOPE.reset(token)


async def capture(db, session, scope: dict, booking_ids) -> None:
    """Remember how these bookings looked BEFORE the write (first capture wins; a booking that is not there yet is `{}`)."""
    if not scope.get("on"):
        return
    for raw in booking_ids or []:
        sid = str(raw)
        if sid in scope["before"] or not ObjectId.is_valid(sid):
            continue
        scope["before"][sid] = await db.bookings.find_one({"_id": ObjectId(sid)}, session=session) or {}


# -- the switch ----------------------------------------------------------------------------------------------------------------


async def enabled(db) -> bool:
    """Is the event log on? The admin-owned setting `money_ledger_write` (default OFF). Cached 30 s per database."""
    now = time.monotonic()
    key = getattr(db, "name", "") or str(id(db))
    hit = _flag_cache.get(key)
    if hit and now - hit[0] < _CACHE_SECONDS:
        return hit[1]
    value = False
    try:
        doc = await db.settings.find_one({"key": SETTING_KEY, "is_deleted": {"$ne": True}})
        value = bool(((doc or {}).get("value") or {}).get("enabled"))
    except Exception:  # noqa: BLE001 — a settings read must never stop a money write; off is the safe answer
        logger.warning("Could not read the %s setting", SETTING_KEY, exc_info=True)
    _flag_cache[key] = (now, value)
    return value


def clear_flag_cache(db=None) -> None:
    if db is None:
        _flag_cache.clear()
    else:
        _flag_cache.pop(getattr(db, "name", "") or str(id(db)), None)


async def set_enabled(db, on: bool, admin_id: str | None = None) -> dict:
    """Switch the event log on / off (admin route). History of the change goes to `settings_history` (SettingRepository)."""
    from app.repositories.content_repository import SettingRepository

    await SettingRepository(db).upsert(
        SETTING_KEY, {"enabled": bool(on)}, "Write the money event log alongside the booking money fields", updated_by=admin_id,
    )
    clear_flag_cache(db)
    return {"enabled": bool(on)}


# -- what a booking says, as ledger components -----------------------------------------------------------------------------------


def components(booking: dict | None) -> dict[str, int]:
    """The ledger components of one booking (paise), computed from `derive()` — no money formula lives here."""
    d = bm.derive(booking or {})
    p = bm.paise
    disc = d["discount"]
    return {
        "gross": p(d["total"]) + p(disc["total"]),
        "disc_other": p(disc["total"]) - p(disc["manager"]),
        "disc_manager": p(disc["manager"]) - p(disc["captain"]),
        "disc_captain": p(disc["captain"]),
        "tip": p(d["tip"]["amount"]),
        "amount_paid": p(d["amount_paid"]),
        "paid_cash": p(d["paid_cash"]),
        "paid_online": p(d["paid_online"]),
        "wallet_applied": p(d["wallet_applied"]),
        "refund_due": p(d["refund_due_amount"]),
        "captain_held": p(d["captain_cash_held"]),
        "captain_earning": p(d["captain_earning"]),
    }


def state_of(booking: dict | None) -> dict:
    """The non-amount facts the money readings depend on: status class, a terminal refund state, deleted, the tip's bucket."""
    booking = booking or {}
    status = booking.get("status")
    stored = booking.get("payment_status")
    return {
        "status": "completed" if status == "completed" else "cancelled" if status == "cancelled" else "open",
        "terminal": stored if stored in ("refund_due", "refunded") else None,
        "deleted": bool(booking.get("is_deleted")),
        "tip_bucket": bm.tip_bucket(booking)[0],
    }


def _zero() -> dict[str, int]:
    return {k: 0 for k in COMPONENTS}


def _marker_kind(state: dict) -> str:
    if state["deleted"] or state["status"] == "cancelled":
        return "cancelled"
    if state["status"] == "completed":
        return "completed"
    if state["terminal"]:
        return "refund"
    return "reversal"


# -- the reducer ---------------------------------------------------------------------------------------------------------------


def reduce(events: list[dict]) -> dict:
    """Fold a booking's ledger events (any order; sorted by `seq` here) into its money: `{components, state, balance, events,
    last_rev, opened}`. `balance` has the same keys `derive()` returns for the facts the log carries (rupees)."""
    comp = _zero()
    state = dict(_DEFAULT_STATE)
    opened = False
    last_rev = None
    rows = sorted((e for e in events or [] if e.get("ledger_event")), key=lambda e: e.get("seq") or 0)
    for e in rows:
        kind = e.get("kind")
        detail = e.get("detail") or {}
        amt = int(e.get("amount_paise") or 0)
        if e.get("rev") is not None:
            last_rev = e["rev"]
        if kind == "opening":
            snap = detail.get("snapshot") or {}
            comp = {k: int((snap.get("components") or {}).get(k, 0)) for k in COMPONENTS}
            state = {**_DEFAULT_STATE, **(snap.get("state") or {})}
            opened = True
            continue
        if kind in ("charge",):
            comp["gross"] += amt
        elif kind == "discount":
            part = {"other": "disc_other", "manager": "disc_manager", "captain": "disc_captain"}.get(detail.get("part"))
            if part:
                comp[part] += -amt
        elif kind == "tip":
            comp["tip"] += amt
        elif kind in ("payment", "payment_correction"):
            comp["amount_paid"] += amt
            comp["paid_cash"] += int(detail.get("cash") or 0)
            comp["paid_online"] += int(detail.get("online") or 0)
        elif kind == "wallet_spend":
            comp["wallet_applied"] += amt
        elif kind == "refund_due":
            comp["refund_due"] += amt
        elif kind == "handover":
            comp["captain_held"] += amt
        elif kind == "earning_set":
            comp["captain_earning"] += amt
        elif kind == "catch_up":
            for k, v in (detail.get("deltas") or {}).items():
                if k in comp:
                    comp[k] += int(v)
        if detail.get("state"):
            state = {**state, **detail["state"]}
        if kind == "tip" and detail.get("bucket"):
            state["tip_bucket"] = detail["bucket"]
    return {"components": comp, "state": state, "balance": to_balance(comp, state), "events": len(rows), "last_rev": last_rev, "opened": opened}


def to_balance(comp: dict, state: dict) -> dict:
    """The rupee reading of ledger components, in `derive()`'s shape (only the keys the log carries), including the amount still
    due and the payment status — computed with the SAME functions a booking uses (`money_view`), from the components."""
    r = lambda paise_: round(paise_ / 100.0, 2)  # noqa: E731
    disc_total = comp["disc_other"] + comp["disc_manager"] + comp["disc_captain"]
    total = r(comp["gross"] - disc_total)
    synthetic = {
        "total_amount": total, "wallet_applied": r(comp["wallet_applied"]), "amount_paid": r(comp["amount_paid"]),
        "payment_status": state.get("terminal"), "status": "cancelled" if state.get("status") == "cancelled" else None,
        "is_deleted": bool(state.get("deleted")),
    }
    view = bm.money_view(synthetic)
    return {
        "total": total, "wallet_applied": r(comp["wallet_applied"]), "amount_paid": r(comp["amount_paid"]),
        "paid_cash": r(comp["paid_cash"]), "paid_online": r(comp["paid_online"]), "amount_due": view["amount_due"],
        "payment_status": view["payment_status"], "captain_cash_held": r(comp["captain_held"]),
        "captain_earning": r(comp["captain_earning"]),
        "tip": {"amount": r(comp["tip"]), "bucket": state.get("tip_bucket")},
        "discount": {
            "total": r(disc_total), "manager": r(comp["disc_manager"] + comp["disc_captain"]), "captain": r(comp["disc_captain"]),
            "other": r(comp["disc_other"]),
        },
        "refund_due_amount": r(comp["refund_due"]),
    }


def parity(booking: dict | None, events: list[dict]) -> list[dict]:
    """Where reduce(events) differs from the booking's own money: `[{key, ledger, booking, diff}]` (rupees; empty = in step).
    Compared: every ledger component, the state the readings depend on, and the amount due / payment status they imply."""
    got = reduce(events)
    mine = components(booking)
    out: list[dict] = []
    for key in COMPONENTS:
        if got["components"][key] != mine[key]:
            out.append({"key": key, "ledger": got["components"][key] / 100.0, "booking": mine[key] / 100.0,
                        "diff": round((got["components"][key] - mine[key]) / 100.0, 2)})
    d = bm.derive(booking or {})
    bal = got["balance"]
    for key in ("amount_due", "payment_status"):
        if bal[key] != d[key]:
            out.append({"key": key, "ledger": bal[key], "booking": d[key], "diff": None})
    mine_state = state_of(booking)
    for key in ("status", "terminal", "deleted"):
        if got["state"].get(key) != mine_state[key]:
            out.append({"key": f"state.{key}", "ledger": got["state"].get(key), "booking": mine_state[key], "diff": None})
    return out


# -- writing -------------------------------------------------------------------------------------------------------------------


def _actor(actor: dict | None) -> dict:
    a = actor or {}
    return {"id": a.get("id"), "role": a.get("role"), "name": a.get("name") or a.get("full_name")}


def _events_from_delta(base: dict, new: dict, base_state: dict, new_state: dict, detail: dict | None) -> list[dict]:
    """The ledger events that turn `base` (components, state) into `new`. Pure."""
    detail = dict(detail or {})
    out: list[dict] = []

    def add(kind: str, amount: int, **extra) -> None:
        out.append({"kind": kind, "amount_paise": int(amount), "detail": {**detail, **extra}})

    d = {k: new[k] - base[k] for k in COMPONENTS}
    if d["gross"]:
        add("charge", d["gross"], source="bill")
    for comp, part in (("disc_other", "other"), ("disc_manager", "manager"), ("disc_captain", "captain")):
        if d[comp]:
            add("discount", -d[comp], part=part)
    if d["tip"] or new_state["tip_bucket"] != base_state["tip_bucket"]:
        add("tip", d["tip"], bucket=new_state["tip_bucket"])
    if d["amount_paid"] or d["paid_cash"] or d["paid_online"]:
        method = "cash" if d["paid_cash"] and not d["paid_online"] else "online" if d["paid_online"] and not d["paid_cash"] else "mixed"
        add("payment" if d["amount_paid"] >= 0 else "payment_correction", d["amount_paid"],
            cash=d["paid_cash"], online=d["paid_online"], method=method)
    if d["wallet_applied"]:
        add("wallet_spend", d["wallet_applied"])
    if d["refund_due"]:
        add("refund_due", d["refund_due"])
    if d["captain_held"]:
        add("handover", d["captain_held"])
    if d["captain_earning"]:
        add("earning_set", d["captain_earning"], absolute=new["captain_earning"] / 100.0)
    changed = {k: new_state[k] for k in ("status", "terminal", "deleted") if new_state[k] != base_state[k]}
    if changed:
        add(_marker_kind(new_state), 0, state={k: new_state[k] for k in ("status", "terminal", "deleted")})
    return out


def opening_doc(booking: dict, seq: int, *, corr: str, intent: str, actor: dict | None = None, at: str = "first_write") -> dict:
    """The `opening` event of a booking at its CURRENT numbers (amount 0 — no history is invented). Shared by the admin backfill;
    the key `ev:{booking}:{seq}` is the same shape `record_change` writes, so the unique index makes a second opening impossible."""
    bid = str(booking["_id"])
    return {
        "ledger_event": True, "booking_id": bid, "visit_id": booking.get("booking_group_id"), "seq": seq, "key": f"ev:{bid}:{seq}",
        "corr": corr, "kind": "opening", "amount_paise": 0, "ts": datetime.now(timezone.utc), "ist_day": now_ist().strftime("%Y-%m-%d"),
        "rev": booking.get("money_rev"), "intent": intent, "actor": _actor(actor),
        "center_id": booking.get("service_center_id"), "customer_id": booking.get("customer_id"), "captain_id": booking.get("captain_id"),
        "detail": {"snapshot": {"components": components(booking), "state": state_of(booking)}, "at": at}, "reverses": None,
    }


async def record_change(
    db, session, before: dict | None, after: dict | None, intent: str, *, corr: str | None = None, actor: dict | None = None,
    detail: dict | None = None,
) -> list[dict]:
    """Append the ledger events of ONE money write, inside the caller's transaction. `before` / `after` are the booking documents
    around the write:
      before = {}      a booking created by this write (its ledger starts at zero)
      before = a doc   the state before; a legacy booking with no events gets an `opening` snapshot of it first
      before = None    unknown (a writer that did not capture it): a legacy booking is opened AT its current state, and a
                       booking that already has events is brought level (any gap a bypassing writer left is booked with this change)
    Nothing happens while the switch is off. Returns the rows written."""
    if not after or not after.get("_id") or not await enabled(db):
        return []
    bid = str(after["_id"])
    rows = await db.booking_adjustments.find({"booking_id": bid, "ledger_event": True}, session=session).sort("seq", 1).to_list(length=None)
    seq0 = await db.booking_adjustments.count_documents({"booking_id": bid}, session=session)
    corr = corr or uuid.uuid4().hex
    now_utc = datetime.now(timezone.utc)
    ist_day = now_ist().strftime("%Y-%m-%d")
    new, new_state = components(after), state_of(after)
    pending: list[dict] = []  # (kind, amount, detail) dicts

    if rows:  # the ledger is the base: whatever a writer that bypassed the log left behind is booked with this change
        cur = reduce(rows)
        base, base_state = cur["components"], cur["state"]
    elif before is None:
        pending.append({"kind": "opening", "amount_paise": 0, "detail": {"snapshot": {"components": new, "state": new_state}, "at": "first_write"}})
        base, base_state = new, new_state
    elif not before:
        base, base_state = _zero(), dict(_DEFAULT_STATE)
    else:
        was, was_state = components(before), state_of(before)
        pending.append({"kind": "opening", "amount_paise": 0, "detail": {"snapshot": {"components": was, "state": was_state}, "at": "first_write"}})
        base, base_state = was, was_state

    pending.extend(_events_from_delta(base, new, base_state, new_state, detail))
    if not pending:
        return []
    docs = []
    for i, p in enumerate(pending):
        seq = seq0 + 1 + i
        docs.append({
            "ledger_event": True, "booking_id": bid, "visit_id": after.get("booking_group_id"), "seq": seq, "key": f"ev:{bid}:{seq}",
            "corr": corr, "kind": p["kind"], "amount_paise": p["amount_paise"], "ts": now_utc, "ist_day": ist_day,
            "rev": after.get("money_rev"), "intent": intent, "actor": _actor(actor),
            "center_id": after.get("service_center_id"), "customer_id": after.get("customer_id"), "captain_id": after.get("captain_id"),
            "detail": p["detail"], "reverses": None,
        })
    await db.booking_adjustments.insert_many(docs, session=session)
    return docs


async def sync_after(
    db, session, booking_or_id, intent: str = "money_change", *, actor: dict | None = None, detail: dict | None = None, corr: str | None = None,
) -> list[dict]:
    """Bring the log level with a booking AFTER a write whose `before` was not captured (the universal hook calls this): the
    booking is re-read inside the transaction; a legacy booking with no events is opened at its current state, one with events
    gets the delta since its last event. Cheap no-op while the switch is off."""
    if not await enabled(db):
        return []
    if isinstance(booking_or_id, dict) and booking_or_id.get("_id") and "status" in booking_or_id:
        oid = booking_or_id["_id"]
    else:
        raw = booking_or_id.get("_id") if isinstance(booking_or_id, dict) else booking_or_id
        if not ObjectId.is_valid(str(raw or "")):
            return []
        oid = ObjectId(str(raw))
    after = await db.bookings.find_one({"_id": oid}, session=session)
    if not after:
        return []
    scope = _SCOPE.get()
    before = (scope or {}).get("before", {}).get(str(oid)) if scope else None
    return await record_change(db, session, before, after, intent, corr=corr, actor=actor, detail=detail)


async def record_write(db, session, before: dict | None, booking_id, intent: str, *, actor: dict | None = None, detail: dict | None = None) -> list[dict]:
    """For a writer that updated the booking itself inside `session`: re-read it there and record the change from `before`."""
    if not await enabled(db) or not ObjectId.is_valid(str(booking_id or "")):
        return []
    after = await db.bookings.find_one({"_id": ObjectId(str(booking_id))}, session=session)
    return await record_change(db, session, before, after, intent, actor=actor, detail=detail) if after else []


def entity_ref(entity_type: str, entity_id: str) -> str:
    """The synthetic `booking_id` an entity's events carry (keeps the unique (booking_id, seq) index working)."""
    return f"{entity_type}:{entity_id}"


async def record_entity_event(
    db, session, entity_type: str, entity_id, kind: str, amount_paise: int, *, key: str, corr: str | None = None,
    actor: dict | None = None, center_id: str | None = None, detail: dict | None = None, customer_id: str | None = None,
    captain_id: str | None = None,
) -> dict | None:
    """Append ONE ledger event for a non-booking entity, inside the caller's transaction. Returns the row, or None when the
    switch is off, or when `key` already exists (a replay is a no-op — the unique `key` index decides, so two racing writers
    produce one event). `key` MUST be deterministic from what the user did (e.g. `refund:{order_id}:{n}`), never random.

    Money domains use it through their intent API (PlanMoney / SocietyMoney / ShopMoney / RefundMoney / CaptainPay — the next
    waves); the figures themselves are read by `finance_picture`, never from here."""
    if entity_type not in ENTITY_TYPES or entity_type == "booking":
        raise ValueError(f"record_entity_event: unknown entity type {entity_type!r}")
    if not key or not str(entity_id or ""):
        raise ValueError("record_entity_event needs an entity id and a deterministic key")
    if not await enabled(db):
        return None
    ref = entity_ref(entity_type, str(entity_id))
    if await db.booking_adjustments.find_one({"key": key}, {"_id": 1}, session=session):
        return None
    seq = await db.booking_adjustments.count_documents({"booking_id": ref}, session=session) + 1
    now_utc = datetime.now(timezone.utc)
    doc = {
        "ledger_event": True, "booking_id": ref, "entity_type": entity_type, "entity_id": str(entity_id), "visit_id": None,
        "seq": seq, "key": key, "corr": corr or uuid.uuid4().hex, "kind": kind, "amount_paise": int(amount_paise), "ts": now_utc,
        "ist_day": now_ist().strftime("%Y-%m-%d"), "rev": None, "intent": entity_type, "actor": _actor(actor),
        "center_id": center_id, "customer_id": customer_id, "captain_id": captain_id, "detail": dict(detail or {}), "reverses": None,
    }
    await db.booking_adjustments.insert_one(doc, session=session)
    return doc


def entity_balance(events: list[dict]) -> dict:
    """Fold an entity's events (any order) into `{total_paise, by_kind, count, last_seq}` — pure. `total_paise` is the signed sum
    of every event's amount; each domain gives its kinds a sign convention (sale +, refund −, accrue +, pay −)."""
    by_kind: dict[str, int] = {}
    total = 0
    last = 0
    rows = [e for e in events or [] if e.get("ledger_event")]
    for e in rows:
        amt = int(e.get("amount_paise") or 0)
        by_kind[e.get("kind")] = by_kind.get(e.get("kind"), 0) + amt
        total += amt
        last = max(last, int(e.get("seq") or 0))
    return {"total_paise": total, "by_kind": by_kind, "count": len(rows), "last_seq": last}


async def entity_events_of(db, entity_type: str, entity_id) -> list[dict]:
    return await db.booking_adjustments.find(
        {"booking_id": entity_ref(entity_type, str(entity_id)), "ledger_event": True},
    ).sort("seq", 1).to_list(length=None)


async def events_of(db, booking_id: str) -> list[dict]:
    return await db.booking_adjustments.find({"booking_id": str(booking_id), "ledger_event": True}).sort("seq", 1).to_list(length=None)


async def parity_for(db, booking: dict) -> list[dict]:
    """Convenience for the stage-3 report: this booking's own money against its ledger."""
    return parity(booking, await events_of(db, str(booking["_id"])))
