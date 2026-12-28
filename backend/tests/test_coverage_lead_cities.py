"""Coverage requests by CITY: each request carries the city it is about (typed, or looked up from its pincode), the
summary counts EVERY city (not just two), and the list can be filtered by city."""
import pytest

from app.services import delhivery_service
from app.services.coverage_lead_service import CoverageLeadService, city_label

pytestmark = pytest.mark.asyncio

PHONES = [f"98000000{n:02d}" for n in range(10, 20)]


@pytest.fixture
async def leads(db, monkeypatch):
    await db.coverage_leads.delete_many({"phone": {"$in": PHONES}})
    cities = {"899001": "Testville", "899002": "Otherton"}

    async def fake_check(pincode):
        return {"city": cities[pincode]} if pincode in cities else None

    monkeypatch.setattr(delhivery_service, "check_pincode", fake_check)
    svc = CoverageLeadService(db)
    await svc.capture("A", PHONES[0], "", "testville", "Wants washes in their city")  # typed city, no pincode
    await svc.capture("B", PHONES[1], "", " Testville ", "Wants washes in their city")  # same city, other spelling
    await svc.capture("C", PHONES[2], "899001", "Some Colony")  # pincode → Testville; city_area is a locality
    await svc.capture("D", PHONES[3], "899002", None)  # WhatsApp style: pincode only → Otherton
    await svc.capture("E", PHONES[4], "899002", None)
    await svc.capture("F", PHONES[5], "899003", None)  # a pincode the courier has no city for
    yield svc
    await db.coverage_leads.delete_many({"phone": {"$in": PHONES}})


def _mine(rows):
    return [r for r in rows if r["phone"] in PHONES]


async def test_a_pincode_request_gets_its_city_and_a_locality_is_not_a_city(leads, db):
    rows, _ = await leads.list_for_admin(1, 100)
    by_phone = {r["phone"]: r for r in _mine(rows)}
    assert by_phone[PHONES[0]]["city"] == "Testville"
    assert by_phone[PHONES[2]]["city"] == "Testville" and by_phone[PHONES[2]]["city_area"] == "Some Colony"
    assert by_phone[PHONES[3]]["city"] == "Otherton"
    assert by_phone[PHONES[5]]["city"] is None


async def test_the_summary_counts_every_city_not_just_two(leads):
    summary = await leads.summary_for_admin()
    counts = {c["city"]: c["people"] for c in summary["cities"]}
    assert counts["Testville"] == 3 and counts["Otherton"] == 2
    assert len(summary["cities"]) >= 3  # the city-less request is counted too (as None), after the named ones
    people = [c["people"] for c in summary["cities"]]
    assert people == sorted(people, reverse=True)


async def test_the_list_filters_by_city_whatever_the_spelling(leads):
    rows, total = await leads.list_for_admin(1, 100, city="TESTVILLE")
    assert {r["phone"] for r in _mine(rows)} == {PHONES[0], PHONES[1], PHONES[2]}
    rows, _ = await leads.list_for_admin(1, 100, city=" otherton ")
    assert {r["phone"] for r in _mine(rows)} == {PHONES[3], PHONES[4]}


async def test_old_pincode_requests_get_a_city_on_the_next_summary(db, monkeypatch):
    await db.coverage_leads.delete_many({"phone": PHONES[6]})
    await db.coverage_leads.insert_one({"phone": PHONES[6], "name": "Old", "pincode": "899001", "requests_count": 1, "is_deleted": False})

    async def fake_check(pincode):
        return {"city": "Testville"}

    monkeypatch.setattr(delhivery_service, "check_pincode", fake_check)
    try:
        await CoverageLeadService(db).summary_for_admin()
        assert (await db.coverage_leads.find_one({"phone": PHONES[6]}))["city"] == "Testville"
    finally:
        await db.coverage_leads.delete_many({"phone": PHONES[6]})


def test_city_label_twin():
    assert city_label({"city_area": "bhopal", "pincode": ""}) == "Bhopal"
    assert city_label({"city_area": "Arera Colony", "pincode": "462016"}) == ""
    assert city_label({"city": "raipur", "city_area": "x", "pincode": "492001"}) == "Raipur"
