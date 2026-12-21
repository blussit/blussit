"""
Blussit hot-path load tests (docs/SCALING.md, scripts/loadtest/README.md).

One locust User class per scenario, each paced at LOADTEST_RPS_PER_USER
requests/second (default 1), so `--users N` ~= N requests/second:

    ScanPage        GET  /api/v1/public/cards/{card_id}         (Contact Card scan page)
    CardOffer       GET  /api/v1/public/contact-card/offer      (+ POST .../quote, 1 in 4)
    BookingQuote    POST /api/v1/bookings/quote                 (signed-in customer)
    AuthMe          GET  /api/v1/auth/me
    PaymentWebhook  POST /api/v1/payments/webhook               (signed; 1 in 5 a replay)
    DialTarget      GET  /api/v1/telephony/exotel/dial-target   (Exotel's call-time lookup)
    CatalogueGets   GET  /services, /vehicle-types, /booking-policy, /homepage-config, /subscription-plans

    locust -f scripts/loadtest/locustfile.py --host http://127.0.0.1:8765 \
        --headless -u 50 -r 25 -t 60s --csv out/quote BookingQuote

A scenario whose route does not exist yet (404 on its first call) stops its
own users instead of reporting a wall of failures.

SAFETY: the host must be on this machine, or exactly LOADTEST_ALLOWED_HOST
(a staging host). blussit.com / api.blussit.com (production) are refused
whatever the variables say.
"""
import hashlib
import hmac
import json
import os
import random
import uuid
from urllib.parse import urlparse

from locust import HttpUser, constant_throughput, events, task
from locust.exception import StopUser

FIXTURE_PATH = os.environ.get("LOADTEST_FIXTURE", "")
FIXTURE = json.load(open(FIXTURE_PATH)) if FIXTURE_PATH else {}
RPS = float(os.environ.get("LOADTEST_RPS_PER_USER", "1"))
WEBHOOK_SECRET = os.environ.get("LOADTEST_WEBHOOK_SECRET", "")
EXOTEL_TOKEN = os.environ.get("LOADTEST_EXOTEL_TOKEN", "")
# Rotate X-Forwarded-For per request so per-IP limits see many clients (the
# backend must run with TRUST_PROXY_HEADERS=true for it to count).
ROTATE_XFF = os.environ.get("LOADTEST_ROTATE_XFF", "") == "1"

_LOCAL = {"localhost", "127.0.0.1", "::1"}
_PRODUCTION = ("blussit.com",)


@events.test_start.add_listener
def _refuse_production(environment, **_kwargs):
    host = urlparse(environment.host or "").hostname or ""
    allowed = os.environ.get("LOADTEST_ALLOWED_HOST", "").strip().lower()
    if any(host == p or host.endswith("." + p) for p in _PRODUCTION):
        raise SystemExit(f"Refusing to load-test production ({host}).")
    if host not in _LOCAL and host != allowed:
        raise SystemExit(f"Refusing host {host!r}: only this machine, or LOADTEST_ALLOWED_HOST (a staging host).")


def _xff() -> dict:
    if not ROTATE_XFF:
        return {}
    return {"X-Forwarded-For": f"10.{random.randint(0, 255)}.{random.randint(0, 255)}.{random.randint(1, 254)}"}


class _Scenario(HttpUser):
    abstract = True
    wait_time = constant_throughput(RPS)

    def _guard_missing(self, response) -> None:
        """First call 404 (route not built yet) -> stop this user quietly."""
        if response.status_code == 404 and not getattr(self, "_seen_ok", False):
            response.success()
            raise StopUser()
        self._seen_ok = True


class ScanPage(_Scenario):
    @task
    def scan(self):
        # Mostly live cards (a real scan: settings read + buffered activity),
        # some unassigned ones (the "new card" answer).
        live = FIXTURE.get("active_card_ids") or []
        cards = (live if live and random.random() < 0.8 else FIXTURE.get("card_ids")) or ["BLU0000000"]
        # After the first (known-card) call, 1 in 10 is an unknown card —
        # the "Card Not Found" path, a 404 that counts as served.
        unknown = getattr(self, "_seen_ok", False) and random.random() < 0.1
        card = f"ZZ{random.randint(10**7, 10**8 - 1)}" if unknown else random.choice(cards)
        with self.client.get(f"/api/v1/public/cards/{card}", name="/public/cards/{id}", headers=_xff(), catch_response=True) as r:
            if unknown and r.status_code == 404:
                r.success()
            else:
                self._guard_missing(r)


class CardOffer(_Scenario):
    @task(3)
    def offer(self):
        with self.client.get("/api/v1/public/contact-card/offer", name="/public/contact-card/offer", headers=_xff(), catch_response=True) as r:
            self._guard_missing(r)

    @task(1)
    def quote(self):
        body = {"quantity": 1, "method": "courier", "pincode": "452001"}
        with self.client.post("/api/v1/public/contact-card/quote", json=body, name="/public/contact-card/quote",
                              headers=_xff(), catch_response=True) as r:
            if r.status_code in (400, 409, 422):
                r.success()  # a business refusal is a served request
            else:
                self._guard_missing(r)


class BookingQuote(_Scenario):
    @task
    def quote(self):
        body = {
            "lines": [{"vehicle_type": FIXTURE.get("vehicle_type"), "quantity": 1, "service_ids": [FIXTURE.get("service_id")]}],
            "address_id": FIXTURE.get("address_id"),
        }
        headers = {"Authorization": f"Bearer {FIXTURE.get('token', '')}", **_xff()}
        self.client.post("/api/v1/bookings/quote", json=body, headers=headers, name="/bookings/quote")


class AuthMe(_Scenario):
    @task
    def me(self):
        self.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {FIXTURE.get('token', '')}", **_xff()}, name="/auth/me")


class PaymentWebhook(_Scenario):
    """A burst of signed Razorpay deliveries for orders we don't have: the
    full verify -> dedupe insert -> lookup -> mark processed path, with no
    money moved. 1 in 5 replays an earlier event id (Razorpay retries)."""

    def on_start(self):
        if not WEBHOOK_SECRET:
            raise StopUser()
        self._sent: list[str] = []

    @task
    def deliver(self):
        if self._sent and random.random() < 0.2:
            event_id = random.choice(self._sent)
        else:
            event_id = f"evt_lt_{uuid.uuid4().hex[:14]}"
            self._sent = (self._sent + [event_id])[-200:]
        raw = json.dumps({
            "event": "payment.captured",
            "payload": {"payment": {"entity": {"id": f"pay_lt_{event_id[-10:]}", "order_id": f"order_lt_{event_id[-10:]}", "status": "captured"}}},
        }).encode()
        signature = hmac.new(WEBHOOK_SECRET.encode(), raw, hashlib.sha256).hexdigest()
        self.client.post("/api/v1/payments/webhook", data=raw, name="/payments/webhook", headers={
            "Content-Type": "application/json", "X-Razorpay-Signature": signature, "X-Razorpay-Event-Id": event_id,
        })


class DialTarget(_Scenario):
    @task
    def dial(self):
        codes = FIXTURE.get("dial_codes") or ["12345678"]
        # Exotel's own parameter names (telephony_routes): a fresh CallSid per
        # call, the caller in CallFrom, the ExoPhone in CallTo, the keyed
        # digits quoted. With the seeded (unassigned) cards and calls off the
        # answer is a refusal prompt — the same reads and the call-row insert.
        params = {
            "CallSid": uuid.uuid4().hex, "CallFrom": f"09{random.randint(10**8, 10**9 - 1)}",
            "CallTo": os.environ.get("LOADTEST_EXOPHONE", "08000000000"),
            "digits": f'"{random.choice(codes)}"', "token": EXOTEL_TOKEN,
        }
        with self.client.get("/api/v1/telephony/exotel/dial-target", params=params, name="/telephony/exotel/dial-target",
                             catch_response=True) as r:
            self._guard_missing(r)


class CatalogueGets(_Scenario):
    PATHS = ("/api/v1/services?page_size=100", "/api/v1/vehicle-types", "/api/v1/booking-policy",
             "/api/v1/homepage-config", "/api/v1/subscription-plans")

    @task
    def catalogue(self):
        path = random.choice(self.PATHS)
        self.client.get(path, name=path.split("?")[0], headers=_xff())
