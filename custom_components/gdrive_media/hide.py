from __future__ import annotations

import dataclasses
import logging
from typing import Any

from homeassistant.core import HomeAssistant

from .const import CONF_HIDDEN_SOURCES, CONF_RADIO_COUNTRY_FIRST, CONF_RADIO_COUNTRY_ONLY, DOMAIN

_LOGGER = logging.getLogger(__name__)
_STATE_KEY = f"{DOMAIN}_hidden_sources"


def _hidden(hass: HomeAssistant) -> set[str]:
    hidden: set[str] = set()
    for entry in hass.config_entries.async_entries(DOMAIN):
        hidden.update(entry.options.get(CONF_HIDDEN_SOURCES, []))
    hidden.discard(DOMAIN)
    return hidden


def _option(hass: HomeAssistant, key: str) -> bool:
    return any(entry.options.get(key, False) for entry in hass.config_entries.async_entries(DOMAIN))


def _pin_country(hass: HomeAssistant, children: list[Any]) -> list[Any]:
    country = (hass.config.country or "").upper()
    if not country:
        return children
    target = f"country/{country}"
    pinned = [child for child in children if getattr(child, "identifier", None) == target]
    if not pinned:
        return children
    return pinned + [child for child in children if getattr(child, "identifier", None) != target]


def async_install(hass: HomeAssistant) -> None:
    if hass.data.get(_STATE_KEY):
        return
    try:
        from homeassistant.components.media_source import models
    except ImportError:
        _LOGGER.warning("Media source models not available; hidden sources disabled")
        return
    original = getattr(models.MediaSourceItem, "async_browse", None)
    if original is None:
        _LOGGER.warning("MediaSourceItem.async_browse not found; hidden sources disabled")
        return

    async def async_browse(self: Any, *args: Any, **kwargs: Any) -> Any:
        domain = getattr(self, "domain", None)
        radio_root = domain == "radio_browser" and not getattr(self, "identifier", None)
        country = (self.hass.config.country or "").upper()
        if radio_root and country and _option(self.hass, CONF_RADIO_COUNTRY_ONLY):
            try:
                result = await original(dataclasses.replace(self, identifier=f"country/{country}"), *args, **kwargs)
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Radio Browser country %s not available, showing the default list", country)
            else:
                result.title = "Radio Browser"
                return result
        result = await original(self, *args, **kwargs)
        if radio_root and getattr(result, "children", None) and _option(self.hass, CONF_RADIO_COUNTRY_FIRST):
            result.children = _pin_country(self.hass, result.children)
        if domain is None and getattr(result, "children", None):
            hidden = _hidden(self.hass)
            if hidden:
                result.children = [
                    child for child in result.children if getattr(child, "domain", None) not in hidden
                ]
        return result

    models.MediaSourceItem.async_browse = async_browse
    hass.data[_STATE_KEY] = original


async def async_available_sources(hass: HomeAssistant) -> dict[str, str]:
    try:
        from homeassistant.components.media_source.models import _async_get_media_sources

        sources = await _async_get_media_sources(hass)
    except Exception:  # noqa: BLE001
        return {}
    return {domain: source.name for domain, source in sources.items() if domain != DOMAIN}
