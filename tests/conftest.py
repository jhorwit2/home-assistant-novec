"""A simulated SmartHub portal and a Home Assistant entry that uses it."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.novec.const import DOMAIN, UTILITY_TIME_ZONE

USERNAME = "user@example.com"
PASSWORD = "correct"
ACCOUNT = "0012345"
LOCATION = "11"
NOW = datetime(2026, 9, 11, 16, 7, tzinfo=UTC)  # 12:07 in Virginia
TODAY = date(2026, 9, 11)


class FakePortal:
    """SmartHub with 15-minute data and sessions that end."""

    def __init__(self) -> None:
        self.password = PASSWORD
        self.token: str | None = None
        self.logins = 0
        self.polls: list[tuple[datetime, datetime]] = []
        self.login_status = 200
        self.poll_status = 200
        self.pending = 0
        # Uses 0.25 kWh in every interval from first_data up to data_until.
        self.first_data = datetime(2026, 8, 20)
        self.data_until = datetime(2026, 9, 10, 23, 0)
        self.bills: list[dict[str, Any]] = []
        self.bills_status = 200
        self.overrides: dict[datetime, float] = {}

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_post("/services/oauth/auth/v2", self._login)
        app.router.add_get("/services/secured/user-data", self._user_data)
        app.router.add_post("/services/secured/utility-usage/poll", self._poll)
        app.router.add_get("/services/secured/billing/history", self._bills)
        return app

    def expire_session(self) -> None:
        self.token = None

    async def _login(self, request: web.Request) -> web.Response:
        self.logins += 1
        form = await request.post()
        if self.login_status != 200:
            return web.Response(status=self.login_status)
        if form["password"] != self.password:
            return web.json_response({"status": "INVALID"})
        self.token = f"token-{self.logins}"
        return web.json_response({"authorizationToken": self.token})

    def _authorized(self, request: web.Request) -> bool:
        return (
            self.token is not None
            and request.headers["Authorization"] == f"Bearer {self.token}"
        )

    async def _user_data(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.Response(status=401)
        return web.json_response(
            [
                {
                    "account": ACCOUNT,
                    "serviceLocationIdToServiceLocationSummary": {
                        LOCATION: {"id": {"srvLocNbr": LOCATION}}
                    },
                }
            ]
        )

    async def _bills(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.Response(status=401)
        if self.bills_status != 200:
            return web.Response(status=self.bills_status)
        assert request.query["account"] == ACCOUNT
        return web.json_response([{"billOverviews": self.bills}])

    async def _poll(self, request: web.Request) -> web.Response:
        if not self._authorized(request):
            return web.Response(status=401)
        if self.poll_status != 200:
            return web.Response(status=self.poll_status)
        if self.pending:
            self.pending -= 1
            return web.json_response({"status": "PENDING"})
        body = await request.json()
        start, end = (
            datetime.fromtimestamp(body[key] / 1000, UTILITY_TIME_ZONE).replace(
                tzinfo=None
            )
            for key in ("startDateTime", "endDateTime")
        )
        self.polls.append((start, end))
        points: list[dict[str, Any]] = []
        clock = max(start, self.first_data)
        while clock <= end and clock < self.data_until:
            points.append(
                {
                    "x": int(clock.replace(tzinfo=UTC).timestamp() * 1000),
                    "y": self.overrides.get(clock, 0.25),
                }
            )
            clock += timedelta(minutes=15)
        series = [{"name": "meter", "data": points}] if points else []
        return web.json_response(
            {
                "status": "COMPLETE",
                "data": {"ELECTRIC": [{"type": "USAGE", "series": series}]},
            }
        )


def make_bill(
    read_from: date, read_to: date, kwh: float, amount: float, billed: int = 0
) -> dict[str, Any]:
    """Return an invented bill in SmartHub's format."""

    def midnight(day: date) -> int:
        start = datetime(day.year, day.month, day.day, tzinfo=UTILITY_TIME_ZONE)
        return int(start.timestamp() * 1000)

    def charge(kind: str, value: float, location: str | None = LOCATION) -> dict:
        return {"chargeType": kind, "chargeAmount": value, "serviceLocation": location}

    return {
        "billingDate": midnight(read_to) + billed,
        "originalBillAmount": amount,
        "charges": [
            charge("SERVICE", 20),
            charge("USAGE", amount - 27),
            charge("TAX", 6.5),
            charge("OTHER", 0.5, None),
            charge("TRANSACTION_INQUIRY_FOR_A_BILLING", 90),
            charge("PAYMENT", -90),
            charge("USAGE", 1000, "another location"),
        ],
        "serviceLocations": [
            {
                "serviceLocation": LOCATION,
                "readings": [
                    {
                        "previousReadDate": midnight(read_from),
                        "presentReadDate": midnight(read_to),
                        "usage": kwh,
                    }
                ],
            }
        ],
    }


@pytest.fixture
async def portal(socket_enabled: None) -> AsyncGenerator[FakePortal]:
    """Run the simulated portal and point the client at it."""
    fake = FakePortal()
    server = TestServer(fake.app())
    await server.start_server()
    with (
        patch(
            "custom_components.novec.api.API_BASE_URL",
            str(server.make_url("")).rstrip("/"),
        ),
        patch("custom_components.novec.api.POLL_DELAY_SECONDS", 0),
        patch("custom_components.novec.coordinator.BACKFILL_PAUSE_SECONDS", 0),
    ):
        yield fake
    await server.close()


@pytest.fixture
def entry() -> MockConfigEntry:
    """Return an entry as the config flow creates it."""
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=f"{ACCOUNT}:{LOCATION}",
        version=1,
        minor_version=2,
        data={
            "username": USERNAME,
            "password": PASSWORD,
            "account_number": ACCOUNT,
            "service_location": LOCATION,
        },
    )
