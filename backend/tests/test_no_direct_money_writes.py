"""S1.10 (REPORT-ONLY for now) — who writes the derived money keys of a booking.

docs/MONEY_SINGLE_SOURCE.md §3.4: only the money writer (`MoneyService`) may store a derived money key. Today ~26 files
still write them directly; later workers move them onto the writer one file group at a time. Until then this test only
REPORTS the inventory (run with `-s` to read it) and asserts nothing about other files — it becomes strict (allow-list) once
the moves land. It does assert the inventory itself still works, and that `MoneyService` is among the writers."""
import re
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
DERIVED_KEYS = (
    "amount_paid", "paid_cash", "paid_online", "amount_due", "wallet_applied", "captain_cash_collected", "captain_cash_returned",
    "captain_wallet_posted", "platform_earning", "refund_due_amount", "paid_back_total", "tip_received", "discount_absorbed",
)
# a write is a dict key being assigned in a $set / $inc / fields dict, or a `fields["key"] =` assignment
_PATTERN = re.compile(r"""(?:["'](%s)["']\s*:|\[["'](%s)["']\]\s*=(?!=))""" % ("|".join(DERIVED_KEYS), "|".join(DERIVED_KEYS)))


def inventory() -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for path in sorted(APP.rglob("*.py")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        hits: dict[str, int] = {}
        for m in _PATTERN.finditer(text):
            key = m.group(1) or m.group(2)
            hits[key] = hits.get(key, 0) + 1
        if hits:
            out[str(path.relative_to(APP))] = hits
    return out


def test_report_the_files_that_write_derived_money_keys(capsys):
    inv = inventory()
    with capsys.disabled():
        print("\n== files that assign derived money keys (allow-list candidates) ==")
        for name, hits in sorted(inv.items(), key=lambda kv: -sum(kv[1].values())):
            print(f"{sum(hits.values()):4d}  {name}  {dict(sorted(hits.items()))}")
    assert "services/money_service.py" in inv, "the writer itself must show up in the inventory"
