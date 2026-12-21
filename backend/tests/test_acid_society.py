"""Society money ACID (money programme P4, A5/PL6): activating or renewing a society plan writes the passes, the
enrollment's payment record and the society_payments revenue row in ONE transaction — a failure at the revenue
write leaves no passes, no half-activated enrollment, and the same action can simply be repeated."""
import itertools
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.services.society_service import SocietyService

from tests.society_factories import enroll, make_admin, make_center, make_resident, make_society, make_template, staff

pytestmark = pytest.mark.asyncio
_seq = itertools.count(1)


class _Boom(RuntimeError):
    pass


class _FailingPayments:
    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        return getattr(self._real, name)

    async def create(self, *a, **kw):
        raise _Boom("crash writing the revenue row")


@pytest.fixture(autouse=True)
async def _tidy(db):
    since = datetime.now(timezone.utc) - timedelta(seconds=1)
    yield
    await db.payment_orders.delete_many({"created_at": {"$gte": since}})
    await db.pass_claims.delete_many({"created_at": {"$gte": since}})


@pytest.fixture
async def rig(db, cleanup):
    center = await make_center(db, cleanup, spot=2)
    manager_id, _ = await staff(db, cleanup, center["id"])
    society = await make_society(db, cleanup, center, name=f"Acid Court {next(_seq)}")
    plan = await make_template(db, cleanup)
    await make_admin(db, cleanup)
    return {"society": society, "plan": plan, "manager": manager_id}


async def test_activation_crash_leaves_nothing_half_done_and_can_be_repeated(db, cleanup, rig):
    resident = await make_resident(db, cleanup)
    view = await enroll(db, rig["society"], resident, rig["plan"]["id"], cars=2)
    service = SocietyService(db)
    enrollment = await service.get_enrollment(view["id"])
    status_before = enrollment["status"]

    broken = SocietyService(db)
    broken.payments = _FailingPayments(broken.payments)
    with pytest.raises(_Boom):
        await broken.activate(enrollment, method="cash", actor_id=rig["manager"])

    assert await db.user_subscriptions.count_documents({"enrollment_id": view["id"]}) == 0
    assert await db.society_payments.count_documents({"enrollment_id": view["id"]}) == 0
    fresh = await service.get_enrollment(view["id"])
    assert fresh["status"] == status_before  # not stuck "active" — it is still waiting to be activated
    assert await db.pass_claims.count_documents({"customer_id": resident["_id"].__str__()}) == 0

    done = await SocietyService(db).activate(await service.get_enrollment(view["id"]), method="cash", actor_id=rig["manager"])
    assert done["activated"] == 2
    assert await db.user_subscriptions.count_documents({"enrollment_id": view["id"]}) == 2
    rows = await db.society_payments.find({"enrollment_id": view["id"]}).to_list(length=5)
    assert len(rows) == 1 and rows[0]["car_count"] == 2 and rows[0]["kind"] == "activation"
    # Every pass is bound to its claim (the plate/car lock points at the real pass).
    for sub in await db.user_subscriptions.find({"enrollment_id": view["id"]}).to_list(length=5):
        assert await db.pass_claims.count_documents({"subscription_id": str(sub["_id"])}) >= 1

    # Activating again is refused (no second set of passes, no second revenue row).
    with pytest.raises(Exception):
        await SocietyService(db).activate(await service.get_enrollment(view["id"]), method="cash", actor_id=rig["manager"])
    assert await db.society_payments.count_documents({"enrollment_id": view["id"]}) == 1


async def test_renewal_crash_renews_no_pass_without_its_revenue_row(db, cleanup, rig):
    resident = await make_resident(db, cleanup)
    view = await enroll(db, rig["society"], resident, rig["plan"]["id"], cars=1)
    service = SocietyService(db)
    await service.activate(await service.get_enrollment(view["id"]), method="cash", actor_id=rig["manager"])
    sub = await db.user_subscriptions.find_one({"enrollment_id": view["id"]})
    enrollment = await service.get_enrollment(view["id"])
    end_before, count_before = sub["end_date"], sub.get("renewal_count", 0)

    broken = SocietyService(db)
    broken.payments = _FailingPayments(broken.payments)
    with pytest.raises(_Boom):
        await broken.renew(enrollment, method="cash", actor_id=rig["manager"], subscription_ids=[str(sub["_id"])])
    after = await db.user_subscriptions.find_one({"_id": sub["_id"]})
    assert after["end_date"] == end_before and after.get("renewal_count", 0) == count_before
    assert await db.society_payments.count_documents({"enrollment_id": view["id"], "kind": "renewal"}) == 0

    result = await SocietyService(db).renew(enrollment, method="cash", actor_id=rig["manager"], subscription_ids=[str(sub["_id"])])
    assert result["renewed"] == 1
    after = await db.user_subscriptions.find_one({"_id": sub["_id"]})
    assert after["renewal_count"] == count_before + 1
    assert await db.society_payments.count_documents({"enrollment_id": view["id"], "kind": "renewal"}) == 1
