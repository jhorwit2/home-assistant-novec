"""Client for NOVEC's SmartHub usage endpoint.

The endpoint is not a published NOVEC developer API.  Keep its details in this
module so the rest of the integration remains independent of its wire format.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime
import time
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout

from .billing import Bill, parse_bills_response
from .const import API_BASE_URL, UTILITY_TIME_ZONE
from .parser import (
    DiscoveredAccount,
    NovecApiError,
    NovecDataPendingError,
    UsageInterval,
    parse_accounts_response,
    parse_usage_response,
)
from .time_window import usage_query_window

REQUEST_TIMEOUT = ClientTimeout(total=60)
# SmartHub tokens have been seen to last 299 seconds. Renew a little early.
TOKEN_LIFETIME_SECONDS = 240
POLL_ATTEMPTS = 20
POLL_DELAY_SECONDS = 2.0


class NovecAuthenticationError(NovecApiError):
    """SmartHub rejected the username or password."""


class NovecApiClient:
    """Asynchronous client for the NOVEC NISC SmartHub endpoint.

    The session must belong to this client alone, because signing in clears its
    cookies.
    """

    def __init__(
        self,
        session: ClientSession,
        username: str,
        password: str,
        account_number: str = "",
        service_location: str = "",
    ) -> None:
        """Set up the client; nothing is sent until the first request."""
        self._session = session
        self._username = username
        self._password = password
        self._account_number = account_number
        self._service_location = service_location
        self._token: str | None = None
        self._token_time = 0.0

    async def async_authenticate(self) -> None:
        """Start a new SmartHub session.

        NovecAuthenticationError is raised only here, so it always means that
        the login itself was refused and never that a session had expired.
        """
        self._token = None
        self._session.cookie_jar.clear()
        try:
            async with self._session.post(
                f"{API_BASE_URL}/services/oauth/auth/v2",
                data={"userId": self._username, "password": self._password},
                timeout=REQUEST_TIMEOUT,
            ) as response:
                if response.status in (401, 403):
                    raise NovecAuthenticationError("SmartHub rejected the login")
                if response.status >= 400:
                    # A login that needs a two-factor code gets a 500 with this text.
                    if "could not be verified" in await response.text():
                        raise NovecAuthenticationError(
                            "SmartHub could not verify the login"
                        )
                    raise NovecApiError(f"login failed: HTTP {response.status}")
                payload: Any = await response.json(content_type=None)
        except (ClientError, TimeoutError, ValueError) as err:
            raise NovecApiError(f"login failed: {type(err).__name__}") from err

        if not isinstance(payload, dict):
            raise NovecApiError("login failed: unexpected response")
        token = payload.get("authorizationToken")
        if not isinstance(token, str) or not token:
            raise NovecAuthenticationError("SmartHub did not return a login token")
        self._token = token
        self._token_time = time.monotonic()

    async def async_fetch_usage(
        self, first_day: date, last_day: date
    ) -> list[UsageInterval]:
        """Return the usage for a range of whole days, which may be empty."""
        start, end = usage_query_window(first_day, last_day)
        request_data = {
            "timeFrame": "HOURLY",
            "userId": self._username,
            "screen": "USAGE_EXPLORER",
            "includeDemand": False,
            "serviceLocationNumber": self._service_location,
            "accountNumber": self._account_number,
            "industries": ["ELECTRIC"],
            "startDateTime": int(start.timestamp() * 1000),
            "endDateTime": int(end.timestamp() * 1000),
        }
        for attempt in range(POLL_ATTEMPTS):
            if attempt:
                await asyncio.sleep(POLL_DELAY_SECONDS)
            payload = await self._async_request(
                "POST", "/services/secured/utility-usage/poll", json=request_data
            )
            try:
                return parse_usage_response(payload, UTILITY_TIME_ZONE)
            except NovecDataPendingError:
                continue
        raise NovecApiError("usage data was not ready in time")

    async def async_fetch_bills(self, since: datetime) -> list[Bill]:
        """Return the bills posted since an instant, oldest first."""
        payload = await self._async_request(
            "GET",
            "/services/secured/billing/history",
            params={
                "account": self._account_number,
                "start": str(int(since.timestamp() * 1000)),
                "end": str(int(time.time() * 1000)),
            },
        )
        return parse_bills_response(payload, self._service_location)

    async def async_discover_accounts(self) -> list[DiscoveredAccount]:
        """Discover electric account/service-location pairs for this login."""
        payload = await self._async_request(
            "GET",
            "/services/secured/user-data",
            params={"userId": self._username},
        )
        accounts = parse_accounts_response(payload)
        if not accounts:
            raise NovecApiError("no electric account/service location was found")
        return accounts

    async def _async_request(self, method: str, path: str, **kwargs: Any) -> Any:
        """Send an authenticated request, signing in again if the session ended."""
        for may_retry in (True, False):
            if (
                self._token is None
                or time.monotonic() - self._token_time > TOKEN_LIFETIME_SECONDS
            ):
                await self.async_authenticate()
            try:
                async with self._session.request(
                    method,
                    f"{API_BASE_URL}{path}",
                    headers={
                        "Authorization": f"Bearer {self._token}",
                        "X-Nisc-Smarthub-Username": self._username,
                    },
                    timeout=REQUEST_TIMEOUT,
                    **kwargs,
                ) as response:
                    if response.status in (401, 403):
                        self._token = None
                        if may_retry:
                            continue
                    if response.status >= 400:
                        raise NovecApiError(f"{path}: HTTP {response.status}")
                    return await response.json(content_type=None)
            except (ClientError, TimeoutError, ValueError) as err:
                raise NovecApiError(f"{path}: {type(err).__name__}") from err
        raise AssertionError("unreachable")
