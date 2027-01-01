"""Config flow for NOVEC SmartHub."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig

from .api import NovecApiClient, NovecAuthenticationError
from .const import (
    CONF_ACCOUNT_NUMBER,
    CONF_ACCOUNT_SELECTION,
    CONF_RATE_SCHEDULE,
    CONF_SERVICE_LOCATION,
    DEFAULT_RATE_SCHEDULE,
    DOMAIN,
    RATE_SCHEDULE_NONE,
)
from .parser import DiscoveredAccount, NovecApiError
from .rates import SCHEDULES


class NovecConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a NOVEC SmartHub config flow."""

    VERSION = 1
    MINOR_VERSION = 2

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> NovecOptionsFlow:
        """Return the options flow."""
        return NovecOptionsFlow()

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
            accounts, errors = await self._async_sign_in(
                user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
            )
            if not errors:
                self._credentials = user_input
                self._accounts = {account.key: account for account in accounts}
                if len(self._accounts) == 1:
                    return await self._async_create_entry(accounts[0])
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

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> config_entries.ConfigFlowResult:
        """Ask for a new password after SmartHub kept refusing the saved one."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Check and save a new login for the same account."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            accounts, errors = await self._async_sign_in(
                user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
            )
            if not errors:
                if entry.unique_id not in {account.key for account in accounts}:
                    return self.async_abort(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME, default=entry.data[CONF_USERNAME]): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )

    async def _async_sign_in(
        self, username: str, password: str
    ) -> tuple[list[DiscoveredAccount], dict[str, str]]:
        """Return the accounts of a login, or the error to show."""
        client = NovecApiClient(
            async_create_clientsession(self.hass), username, password
        )
        try:
            return await client.async_discover_accounts(), {}
        except NovecAuthenticationError:
            return [], {"base": "invalid_auth"}
        except NovecApiError:
            return [], {"base": "cannot_connect"}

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


class NovecOptionsFlow(config_entries.OptionsFlowWithReload):
    """Let the user choose how usage is priced."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Ask for the rate schedule."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_RATE_SCHEDULE,
                        default=self.config_entry.options.get(
                            CONF_RATE_SCHEDULE, DEFAULT_RATE_SCHEDULE
                        ),
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[*SCHEDULES, RATE_SCHEDULE_NONE],
                            translation_key=CONF_RATE_SCHEDULE,
                        )
                    )
                }
            ),
        )
