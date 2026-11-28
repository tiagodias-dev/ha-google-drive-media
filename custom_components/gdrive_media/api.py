from __future__ import annotations

import re
from typing import Any

from aiohttp import ClientResponse, ClientSession

from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import API_BASE, FILE_FIELDS

_FOLDER_RE = re.compile(r"folders/([A-Za-z0-9_-]+)")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,}$")
_THUMB_SIZE_RE = re.compile(r"=s\d+$")


def parse_folder_id(value: str) -> str | None:
    value = value.strip()
    if match := _FOLDER_RE.search(value):
        return match.group(1)
    if value == "root" or _ID_RE.match(value):
        return value
    return None


def parse_folders(text: str) -> list[tuple[str | None, str]]:
    folders: list[tuple[str | None, str]] = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        name, _, ref = line.rpartition("|") if "|" in line else ("", "", line)
        folder_id = parse_folder_id(ref)
        if folder_id:
            folders.append((name.strip() or None, folder_id))
    return folders


class DriveClient:
    def __init__(self, hass: HomeAssistant, oauth: config_entry_oauth2_flow.OAuth2Session) -> None:
        self._oauth = oauth
        self._http: ClientSession = async_get_clientsession(hass)

    async def _headers(self) -> dict[str, str]:
        await self._oauth.async_ensure_token_valid()
        return {"Authorization": f"Bearer {self._oauth.token['access_token']}"}

    async def get(self, file_id: str) -> dict[str, Any]:
        resp = await self._http.get(
            f"{API_BASE}/files/{file_id}",
            params={"fields": FILE_FIELDS, "supportsAllDrives": "true"},
            headers=await self._headers(),
        )
        resp.raise_for_status()
        return await resp.json()

    async def children(self, folder_id: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            params = {
                "q": f"'{folder_id}' in parents and trashed = false",
                "fields": f"nextPageToken,files({FILE_FIELDS})",
                "orderBy": "folder,name_natural",
                "pageSize": "1000",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if page_token:
                params["pageToken"] = page_token
            resp = await self._http.get(f"{API_BASE}/files", params=params, headers=await self._headers())
            resp.raise_for_status()
            data = await resp.json()
            items.extend(data.get("files", []))
            page_token = data.get("nextPageToken")
            if not page_token:
                return items

    async def open(self, file_id: str, range_header: str | None) -> ClientResponse:
        headers = await self._headers()
        if range_header:
            headers["Range"] = range_header
        resp = await self._http.get(
            f"{API_BASE}/files/{file_id}",
            params={"alt": "media", "supportsAllDrives": "true"},
            headers=headers,
        )
        if resp.status >= 400:
            resp.release()
            resp.raise_for_status()
        return resp

    async def thumbnail(self, link: str, size: int) -> tuple[bytes, str]:
        url = _THUMB_SIZE_RE.sub(f"=s{size}", link) if _THUMB_SIZE_RE.search(link) else link
        resp = await self._http.get(url, headers=await self._headers())
        resp.raise_for_status()
        return await resp.read(), resp.headers.get("Content-Type", "image/jpeg")
