from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SIGNAL_FATURAS
from .faturas import manager


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([FaturasMesSensor(entry), FaturasReverSensor(entry)])


class _FaturasSensor(SensorEntity):
    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry) -> None:
        self._attr_unique_id = f"{entry.entry_id}_{self._key}"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "Faturas", "manufacturer": "Google Drive Media"}

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_FATURAS, self._refresh))

    @callback
    def _refresh(self) -> None:
        self.async_write_ha_state()

    def _records(self) -> list[dict[str, Any]]:
        mgr = manager(self.hass)
        return mgr.records if mgr else []


class FaturasMesSensor(_FaturasSensor):
    _key = "total_mes"
    _attr_name = "Total do mês"
    _attr_icon = "mdi:receipt-text-outline"
    _attr_native_unit_of_measurement = "EUR"
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    def _mes(self) -> list[dict[str, Any]]:
        mes = dt_util.now().strftime("%Y-%m")
        return [r for r in self._records() if str(r.get("data_documento") or "").startswith(mes)]

    @property
    def native_value(self) -> float:
        return round(sum(float(r.get("total") or 0) for r in self._mes()), 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        por_categoria: dict[str, float] = {}
        for r in self._mes():
            cat = r.get("categoria_sugerida") or "por-classificar"
            por_categoria[cat] = round(por_categoria.get(cat, 0) + float(r.get("total") or 0), 2)
        return {"faturas": len(self._mes()), "por_categoria": por_categoria}


class FaturasReverSensor(_FaturasSensor):
    _key = "por_rever"
    _attr_name = "Por rever"
    _attr_icon = "mdi:file-alert-outline"
    _attr_native_unit_of_measurement = "faturas"

    @property
    def native_value(self) -> int:
        return sum(1 for r in self._records() if r.get("estado") == "rever")
