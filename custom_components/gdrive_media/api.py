from __future__ import annotations

import json
import re
from typing import Any

from aiohttp import ClientResponse, ClientSession

from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import API_BASE, APP_PROP, FILE_FIELDS, FOLDER_MIME, UPLOAD_API

_FOLDER_RE = re.compile(r"folders/([A-Za-z0-9_-]+)")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,}$")
_THUMB_SIZE_RE = re.compile(r"=s\d+$")
_CRLF = "\r\n"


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


def _q_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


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

    async def find_folder(self, name: str, parent: str | None, role: str = "folder") -> str | None:
        query = [
            f"mimeType = '{FOLDER_MIME}'",
            "trashed = false",
            f"name = '{_q_escape(name)}'",
            f"appProperties has {{ key='{APP_PROP}' and value='{role}' }}",
        ]
        if parent:
            query.append(f"'{parent}' in parents")
        resp = await self._http.get(
            f"{API_BASE}/files",
            params={"q": " and ".join(query), "fields": "files(id,name)", "pageSize": "10", "spaces": "drive"},
            headers=await self._headers(),
        )
        resp.raise_for_status()
        files = (await resp.json()).get("files", [])
        return files[0]["id"] if files else None

    async def create_folder(self, name: str, parent: str | None, role: str = "folder") -> str:
        meta: dict[str, Any] = {"name": name, "mimeType": FOLDER_MIME, "appProperties": {APP_PROP: role}}
        if parent:
            meta["parents"] = [parent]
        resp = await self._http.post(f"{API_BASE}/files", params={"fields": "id"}, json=meta, headers=await self._headers())
        resp.raise_for_status()
        return (await resp.json())["id"]

    async def ensure_path(self, root_name: str, parts: list[str]) -> str:
        parent = await self.find_folder(root_name, None, "root") or await self.create_folder(root_name, None, "root")
        for part in parts:
            parent = await self.find_folder(part, parent) or await self.create_folder(part, parent)
        return parent

    async def upload(self, name: str, mime: str, data: bytes, parent: str, app_props: dict[str, str] | None = None) -> dict[str, Any]:
        boundary = "gdrivemediaboundary7f3a"
        meta: dict[str, Any] = {"name": name, "parents": [parent]}
        if app_props:
            meta["appProperties"] = app_props
        head = (
            f"--{boundary}{_CRLF}Content-Type: application/json; charset=UTF-8{_CRLF}{_CRLF}{json.dumps(meta)}{_CRLF}"
            f"--{boundary}{_CRLF}Content-Type: {mime}{_CRLF}{_CRLF}"
        )
        body = head.encode() + data + f"{_CRLF}--{boundary}--".encode()
        headers = await self._headers()
        headers["Content-Type"] = f"multipart/related; boundary={boundary}"
        resp = await self._http.post(
            UPLOAD_API,
            params={"uploadType": "multipart", "fields": "id,name,webViewLink"},
            data=body,
            headers=headers,
        )
        resp.raise_for_status()
        return await resp.json()

    async def download(self, file_id: str) -> bytes:
        resp = await self.open(file_id, None)
        try:
            return await resp.read()
        finally:
            resp.release()
