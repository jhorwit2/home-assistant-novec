"""Config flow for NOVEC SmartHub."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import NovecApiClient, NovecApiError, NovecAuthenticationError
from .const import (
    CONF_ACCOUNT_NUMBER,
    CONF_ACCOUNT_SELECTION,
    CONF_SERVICE_LOCATION,
    DOMAIN,
)
from .parser import DiscoveredAccount


class NovecConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a NOVEC SmartHub config flow."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize temporary config-flow state."""
        self._accounts: dict[str, DiscoveredAccount] = {}
        self._credentials: dict[str, str] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle the initial setup step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            client = NovecApiClient(
                session=async_get_clientsession(self.hass),
                username=user_input[CONF_USERNAME],
                password=user_input[CONF_PASSWORD],
                account_number="",
                service_location="",
            )
            try:
                accounts = await client.async_discover_accounts()
            except NovecAuthenticationError:
                errors["base"] = "invalid_auth"
            except NovecApiError:
                errors["base"] = "cannot_connect"
            else:
                self._credentials = user_input
                self._accounts = {account.key: account for account in accounts}
                if len(self._accounts) == 1:
                    return await self._async_create_entry(next(iter(self._accounts.values())))
                return await self.async_step_account()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )

    async def async_step_account(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Let a user select one account when their login has several."""
        if user_input is not None:
            account = self._accounts[user_input[CONF_ACCOUNT_SELECTION]]
            return await self._async_create_entry(account)

        choices = {
            key: (
                f"Account ••••{account.account_number[-4:]} "
                f"· service location ••••{account.service_location[-4:]}"
            )
            for key, account in self._accounts.items()
        }
        return self.async_show_form(
            step_id="account",
            data_schema=vol.Schema(
                {vol.Required(CONF_ACCOUNT_SELECTION): vol.In(choices)}
            ),
        )

    async def _async_create_entry(
        self, account: DiscoveredAccount
    ) -> config_entries.ConfigFlowResult:
        """Create an entry using an account discovered after login."""
        await self.async_set_unique_id(account.key)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"NOVEC account ••••{account.account_number[-4:]}",
            data={
                **self._credentials,
                CONF_ACCOUNT_NUMBER: account.account_number,
                CONF_SERVICE_LOCATION: account.service_location,
            },
        )
