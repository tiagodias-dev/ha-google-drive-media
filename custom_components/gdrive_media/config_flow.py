from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from .api import parse_folders
from .const import API_BASE, CONF_FOLDERS, CONF_HIDDEN_SOURCES, CONF_RADIO_COUNTRY_FIRST, CONF_RADIO_COUNTRY_ONLY, DOMAIN, SCOPE
from .const import CONF_AI_TASK, DEFAULT_AI_TASK
from .hide import async_available_sources

_LOGGER = logging.getLogger(__name__)


class OAuth2FlowHandler(config_entry_oauth2_flow.AbstractOAuth2FlowHandler, domain=DOMAIN):
    DOMAIN = DOMAIN
    VERSION = 1

    @property
    def logger(self) -> logging.Logger:
        return _LOGGER

    @property
    def extra_authorize_data(self) -> dict[str, Any]:
        return {"scope": SCOPE, "access_type": "offline", "prompt": "consent"}

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="reauth_confirm")
        return await self.async_step_user()

    async def async_oauth_create_entry(self, data: dict[str, Any]) -> ConfigFlowResult:
        session = async_get_clientsession(self.hass)
        resp = await session.get(
            f"{API_BASE}/about",
            params={"fields": "user(emailAddress,displayName)"},
            headers={"Authorization": f"Bearer {data['token']['access_token']}"},
        )
        if resp.status != 200:
            return self.async_abort(reason="cannot_connect")
        user = (await resp.json()).get("user", {})
        email = user.get("emailAddress") or "Google Drive"
        await self.async_set_unique_id(email.lower())
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data=data)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=email, data=data)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return DriveOptionsFlow()


class DriveOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            text = user_input.get(CONF_FOLDERS, "")
            lines = [line for line in text.splitlines() if line.strip()]
            if len(parse_folders(text)) != len(lines):
                errors[CONF_FOLDERS] = "invalid_folder"
            else:
                return self.async_create_entry(
                    data={
                        CONF_FOLDERS: text,
                        CONF_HIDDEN_SOURCES: user_input.get(CONF_HIDDEN_SOURCES, []),
                        CONF_RADIO_COUNTRY_FIRST: user_input.get(CONF_RADIO_COUNTRY_FIRST, False),
                        CONF_RADIO_COUNTRY_ONLY: user_input.get(CONF_RADIO_COUNTRY_ONLY, False),
                        CONF_AI_TASK: user_input.get(CONF_AI_TASK, DEFAULT_AI_TASK),
                    }
                )
        options = self.config_entry.options
        hidden = list(options.get(CONF_HIDDEN_SOURCES, []))
        sources = await async_available_sources(self.hass)
        for domain in hidden:
            sources.setdefault(domain, domain)
        schema = vol.Schema(
            {
                vol.Optional(CONF_FOLDERS, default=options.get(CONF_FOLDERS, "")): TextSelector(
                    TextSelectorConfig(multiline=True)
                ),
                vol.Optional(CONF_HIDDEN_SOURCES, default=hidden): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value=domain, label=name)
                            for domain, name in sorted(sources.items(), key=lambda item: item[1].lower())
                        ],
                        multiple=True,
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Optional(
                    CONF_RADIO_COUNTRY_FIRST, default=options.get(CONF_RADIO_COUNTRY_FIRST, False)
                ): BooleanSelector(),
                vol.Optional(
                    CONF_RADIO_COUNTRY_ONLY, default=options.get(CONF_RADIO_COUNTRY_ONLY, False)
                ): BooleanSelector(),
                vol.Optional(CONF_AI_TASK, default=options.get(CONF_AI_TASK, DEFAULT_AI_TASK)): EntitySelector(
                    EntitySelectorConfig(domain="ai_task")
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
