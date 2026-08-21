"""Client for NOVEC's SmartHub usage endpoint.

The endpoint is not a published NOVEC developer API.  Keep its details in this
module so the rest of the integration remains independent of its wire format.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from aiohttp import ClientError, ClientSession

from .const import API_BASE_URL
from .parser import (
    DiscoveredAccount,
    NovecApiError,
    NovecDataPendingError,
    UsageInterval,
    parse_usage_response,
    parse_accounts_response,
)


class NovecAuthenticationError(NovecApiError):
    """The SmartHub credentials were rejected."""


class NovecApiClient:
    """Asynchronous client for the NOVEC NISC SmartHub endpoint."""

    def __init__(
        self,
        session: ClientSession,
        username: str,
        password: str,
        account_number: str,
        service_location: str,
    ) -> None:
        self._session = session
        self._username = username
        self._password = password
        self._account_number = account_number
        self._service_location = service_location
        self._token: str | None = None

    async def async_authenticate(self) -> None:
        """Authenticate and cache a SmartHub bearer token."""
        try:
            async with self._session.post(
                f"{API_BASE_URL}/services/oauth/auth/v2",
                data={"userId": self._username, "password": self._password},
            ) as response:
                if response.status in (401, 403):
                    raise NovecAuthenticationError("invalid credentials")
                response.raise_for_status()
                payload: dict[str, Any] = await response.json()
        except NovecAuthenticationError:
            raise
        except (ClientError, asyncio.TimeoutError, ValueError) as err:
            raise NovecApiError("authentication request failed") from err

        token = payload.get("authorizationToken")
        if not isinstance(token, str) or not token:
            raise NovecAuthenticationError("authentication token was not returned")
        self._token = token

    async def async_fetch_usage(
        self, start: datetime, end: datetime, utility_timezone: ZoneInfo
    ) -> list[UsageInterval]:
        """Fetch usage intervals, retrying while SmartHub prepares a response."""
        if self._token is None:
            await self.async_authenticate()

        for attempt in range(5):
            try:
                return await self._async_poll_usage(start, end, utility_timezone)
            except NovecDataPendingError:
                if attempt == 4:
                    raise NovecApiError("NOVEC usage data was not ready in time")
                await asyncio.sleep(2)

        raise NovecApiError("NOVEC usage data was not returned")

    async def async_discover_accounts(self) -> list[DiscoveredAccount]:
        """Discover electric account/service-location pairs for this login."""
        if self._token is None:
            await self.async_authenticate()
        headers = {
            "Authorization": f"Bearer {self._token}",
            "X-Nisc-Smarthub-Username": self._username,
        }
        try:
            async with self._session.get(
                f"{API_BASE_URL}/services/secured/user-data",
                params={"userId": self._username},
                headers=headers,
            ) as response:
                if response.status in (401, 403):
                    self._token = None
                    raise NovecAuthenticationError("SmartHub session was rejected")
                response.raise_for_status()
                payload: Any = await response.json()
        except NovecAuthenticationError:
            raise
        except (ClientError, asyncio.TimeoutError, ValueError) as err:
            raise NovecApiError("account discovery request failed") from err

        accounts = parse_accounts_response(payload)
        if not accounts:
            raise NovecApiError("no electric account/service location was found")
        return accounts

    async def _async_poll_usage(
        self, start: datetime, end: datetime, utility_timezone: ZoneInfo
    ) -> list[UsageInterval]:
        """Submit one Usage Explorer poll request."""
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
        headers = {
            "Authorization": f"Bearer {self._token}",
            "X-Nisc-Smarthub-Username": self._username,
        }
        try:
            async with self._session.post(
                f"{API_BASE_URL}/services/secured/utility-usage/poll",
                json=request_data,
                headers=headers,
            ) as response:
                if response.status in (401, 403):
                    self._token = None
                    raise NovecAuthenticationError("SmartHub session was rejected")
                response.raise_for_status()
                payload: dict[str, Any] = await response.json()
        except (ClientError, asyncio.TimeoutError, ValueError) as err:
            raise NovecApiError("usage request failed") from err

        return parse_usage_response(payload, utility_timezone)
