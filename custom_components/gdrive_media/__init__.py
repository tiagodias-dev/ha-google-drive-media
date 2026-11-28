from __future__ import annotations

from pathlib import Path

from aiohttp import ClientError, ClientResponseError, web

from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_entry_oauth2_flow

from . import despensa, faturas, gmail, hide
from .api import DriveClient
from .const import DOMAIN, SCOPES, STATIC_URL

type DriveConfigEntry = ConfigEntry[DriveClient]

PLATFORMS = [Platform.SENSOR]

_VIEW_KEY = f"{DOMAIN}_view"
_COPY_HEADERS = ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Last-Modified", "ETag")


async def async_setup_entry(hass: HomeAssistant, entry: DriveConfigEntry) -> bool:
    implementation = await config_entry_oauth2_flow.async_get_config_entry_implementation(hass, entry)
    oauth = config_entry_oauth2_flow.OAuth2Session(hass, entry, implementation)
    try:
        await oauth.async_ensure_token_valid()
    except ClientResponseError as err:
        if 400 <= err.status < 500:
            raise ConfigEntryAuthFailed from err
        raise ConfigEntryNotReady from err
    except ClientError as err:
        raise ConfigEntryNotReady from err
    granted = set((oauth.token.get("scope") or "").split())
    if not set(SCOPES) <= granted:
        raise ConfigEntryAuthFailed("Missing Google permissions; re-authorize to add Gmail access")

    entry.runtime_data = DriveClient(hass, oauth)
    hide.async_install(hass)
    if not hass.data.get(_VIEW_KEY):
        hass.http.register_view(DriveProxyView(hass))
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "www"), False)]
        )
        hass.data[_VIEW_KEY] = True
    gmail.async_register(hass)
    await faturas.async_setup(hass)
    await despensa.async_setup(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DriveConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_update_listener(hass: HomeAssistant, entry: DriveConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


class DriveProxyView(HomeAssistantView):
    url = "/api/gdrive_media/{entry_id}/{file_id}/{kind}"
    name = "api:gdrive_media"
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(self, request: web.Request, entry_id: str, file_id: str, kind: str) -> web.StreamResponse:
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            raise web.HTTPNotFound
        client: DriveClient = entry.runtime_data
        try:
            if kind in ("thumb", "preview"):
                meta = await client.get(file_id)
                link = meta.get("thumbnailLink")
                if not link:
                    raise web.HTTPNotFound
                body, content_type = await client.thumbnail(link, 400 if kind == "thumb" else 2000)
                return web.Response(
                    body=body,
                    content_type=content_type.split(";")[0],
                    headers={"Cache-Control": "private, max-age=3600"},
                )
            if kind != "file":
                raise web.HTTPNotFound
            upstream = await client.open(file_id, request.headers.get("Range"))
        except ClientResponseError as err:
            raise web.HTTPNotFound if err.status == 404 else web.HTTPBadGateway from err
        except ClientError as err:
            raise web.HTTPBadGateway from err

        response = web.StreamResponse(status=upstream.status)
        for header in _COPY_HEADERS:
            if header in upstream.headers:
                response.headers[header] = upstream.headers[header]
        try:
            await response.prepare(request)
            async for chunk in upstream.content.iter_chunked(65536):
                await response.write(chunk)
            await response.write_eof()
        finally:
            upstream.release()
        return response
