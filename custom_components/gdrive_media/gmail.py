from __future__ import annotations

import asyncio
import base64
import binascii
import mimetypes
import re
from datetime import timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote

import voluptuous as vol
from aiohttp import ClientError, ClientResponseError, web

from homeassistant.components import websocket_api
from homeassistant.components.http import HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback

from .api import DriveClient
from .const import DOMAIN

GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
_SIGN_TTL = timedelta(hours=6)
_REGISTERED = f"{DOMAIN}_gmail_registered"
_SAFE_NAME = re.compile(r"[^\w.\- ()]+", re.UNICODE)


def _b64(data: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except (binascii.Error, ValueError):
        return b""


def _headers(payload: dict[str, Any]) -> dict[str, str]:
    return {h.get("name", "").lower(): h.get("value", "") for h in payload.get("headers", [])}


def _iso(date_header: str) -> str | None:
    try:
        return parsedate_to_datetime(date_header).isoformat()
    except (TypeError, ValueError, IndexError):
        return None


def _loaded_entry(hass: HomeAssistant, entry_id: str | None = None) -> ConfigEntry | None:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED and (entry_id is None or entry.entry_id == entry_id):
            return entry
    return None


class GmailClient:
    def __init__(self, drive: DriveClient) -> None:
        self._drive = drive

    async def _get(self, path: str, params: list[tuple[str, str]] | dict[str, str] | None = None) -> dict[str, Any]:
        resp = await self._drive._http.get(f"{GMAIL_API}{path}", params=params, headers=await self._drive._headers())
        resp.raise_for_status()
        return await resp.json()

    async def _post(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = await self._drive._http.post(f"{GMAIL_API}{path}", json=payload or {}, headers=await self._drive._headers())
        resp.raise_for_status()
        try:
            return await resp.json(content_type=None)
        except ValueError:
            return {}

    async def trash(self, message_id: str) -> None:
        await self._post(f"/messages/{message_id}/trash")

    async def untrash(self, message_id: str) -> None:
        await self._post(f"/messages/{message_id}/untrash")

    async def labels(self) -> list[dict[str, Any]]:
        data = await self._get("/labels")
        return [
            {"id": label["id"], "name": label.get("name", label["id"]), "type": label.get("type")}
            for label in data.get("labels", [])
        ]

    async def list(self, label: str | None, query: str | None, page_token: str | None, limit: int) -> dict[str, Any]:
        params: list[tuple[str, str]] = [("maxResults", str(limit))]
        if label:
            params.append(("labelIds", label))
        if query:
            params.append(("q", query))
        if page_token:
            params.append(("pageToken", page_token))
        data = await self._get("/messages", params)
        ids = [m["id"] for m in data.get("messages", [])]
        semaphore = asyncio.Semaphore(8)

        async def meta(message_id: str) -> dict[str, Any]:
            async with semaphore:
                msg = await self._get(
                    f"/messages/{message_id}",
                    [("format", "metadata"), ("metadataHeaders", "From"), ("metadataHeaders", "Subject"), ("metadataHeaders", "Date")],
                )
            payload = msg.get("payload", {})
            headers = _headers(payload)
            return {
                "id": msg["id"],
                "thread_id": msg.get("threadId"),
                "from": headers.get("from", ""),
                "subject": headers.get("subject", ""),
                "date": _iso(headers.get("date", "")) or None,
                "internal_date": msg.get("internalDate"),
                "snippet": msg.get("snippet", ""),
                "unread": "UNREAD" in msg.get("labelIds", []),
                "attachments": payload.get("mimeType", "").startswith("multipart/mixed"),
            }

        messages = await asyncio.gather(*(meta(message_id) for message_id in ids))
        return {"messages": list(messages), "next_page_token": data.get("nextPageToken"), "estimate": data.get("resultSizeEstimate")}

    async def message(self, message_id: str) -> dict[str, Any]:
        return await self._get(f"/messages/{message_id}", {"format": "full"})

    async def attachment(self, message_id: str, attachment_id: str) -> bytes:
        data = await self._get(f"/messages/{message_id}/attachments/{attachment_id}")
        return _b64(data.get("data", ""))


async def _part_data(client: GmailClient, message_id: str, part: dict[str, Any]) -> bytes:
    body = part.get("body", {})
    if body.get("data"):
        return _b64(body["data"])
    if body.get("attachmentId"):
        return await client.attachment(message_id, body["attachmentId"])
    return b""


def _charset(part: dict[str, Any]) -> str:
    for header in part.get("headers", []):
        if header.get("name", "").lower() == "content-type":
            match = re.search(r"charset=\"?([\w\-]+)", header.get("value", ""), re.I)
            if match:
                return match.group(1)
    return "utf-8"


def _walk(part: dict[str, Any]):
    yield part
    for child in part.get("parts", []) or []:
        yield from _walk(child)


def _attachment_url(entry_id: str, message_id: str, attachment_id: str, filename: str) -> str:
    safe = _SAFE_NAME.sub("_", filename).strip() or "anexo"
    return f"/api/gdrive_media/gmail/{entry_id}/{message_id}/{attachment_id}/{quote(safe)}"


async def _describe(hass: HomeAssistant, entry: ConfigEntry, client: GmailClient, message_id: str) -> dict[str, Any]:
    msg = await client.message(message_id)
    payload = msg.get("payload", {})
    headers = _headers(payload)
    html = text = None
    attachments: list[dict[str, Any]] = []
    inline: dict[str, str] = {}
    for part in _walk(payload):
        mime = part.get("mimeType", "")
        filename = part.get("filename") or ""
        body = part.get("body", {})
        part_headers = _headers(part)
        if body.get("attachmentId") and (filename or part_headers.get("content-id")):
            name = filename or f"inline{len(inline) + 1}{mimetypes.guess_extension(mime) or ''}"
            url = async_sign_path(hass, _attachment_url(entry.entry_id, message_id, body["attachmentId"], name), _SIGN_TTL)
            if cid := part_headers.get("content-id"):
                inline[cid.strip("<>")] = url
            if filename:
                attachments.append({"filename": filename, "mime_type": mime, "size": body.get("size", 0), "url": url, "attachment_id": body["attachmentId"]})
            continue
        if mime == "text/html" and html is None:
            html = (await _part_data(client, message_id, part)).decode(_charset(part), errors="replace")
        elif mime == "text/plain" and text is None:
            text = (await _part_data(client, message_id, part)).decode(_charset(part), errors="replace")
    if html:
        for cid, url in inline.items():
            html = html.replace(f"cid:{cid}", url)
    return {
        "id": msg["id"],
        "thread_id": msg.get("threadId"),
        "from": headers.get("from", ""),
        "to": headers.get("to", ""),
        "cc": headers.get("cc", ""),
        "subject": headers.get("subject", ""),
        "date": _iso(headers.get("date", "")),
        "snippet": msg.get("snippet", ""),
        "labels": msg.get("labelIds", []),
        "html": html,
        "text": text,
        "attachments": attachments,
        "gmail_url": f"https://mail.google.com/mail/u/?authuser={quote(entry.title)}#all/{msg['id']}",
    }


def _client(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> tuple[ConfigEntry, GmailClient] | None:
    entry = _loaded_entry(hass, msg.get("entry_id"))
    if entry is None:
        connection.send_error(msg["id"], "not_loaded", "Conta Google não disponível")
        return None
    return entry, GmailClient(entry.runtime_data)


async def _guard(connection: websocket_api.ActiveConnection, msg: dict[str, Any], coro) -> None:
    try:
        connection.send_result(msg["id"], await coro)
    except ClientResponseError as err:
        code = "reauth_required" if err.status in (401, 403) else "gmail_error"
        connection.send_error(msg["id"], code, f"Gmail respondeu {err.status}: {err.message}")
    except ClientError as err:
        connection.send_error(msg["id"], "gmail_error", str(err))


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "gdrive_media/gmail/list",
        vol.Optional("entry_id"): str,
        vol.Optional("label", default="INBOX"): vol.Any(str, None),
        vol.Optional("query"): vol.Any(str, None),
        vol.Optional("page_token"): vol.Any(str, None),
        vol.Optional("limit", default=25): vol.All(int, vol.Range(min=1, max=100)),
    }
)
@websocket_api.async_response
async def ws_list(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    if (found := _client(hass, connection, msg)) is None:
        return
    _, client = found
    await _guard(connection, msg, client.list(msg.get("label") or None, msg.get("query"), msg.get("page_token"), msg["limit"]))


@websocket_api.require_admin
@websocket_api.websocket_command(
    {vol.Required("type"): "gdrive_media/gmail/get", vol.Required("message_id"): str, vol.Optional("entry_id"): str}
)
@websocket_api.async_response
async def ws_get(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    if (found := _client(hass, connection, msg)) is None:
        return
    entry, client = found
    await _guard(connection, msg, _describe(hass, entry, client, msg["message_id"]))


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "gdrive_media/gmail/labels", vol.Optional("entry_id"): str})
@websocket_api.async_response
async def ws_labels(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    if (found := _client(hass, connection, msg)) is None:
        return
    _, client = found
    await _guard(connection, msg, client.labels())


async def _bulk(client: GmailClient, action: str, ids: list[str]) -> dict[str, Any]:
    func = client.trash if action == "trash" else client.untrash
    done: list[str] = []
    failed: list[str] = []
    for message_id in ids:
        try:
            await func(message_id)
            done.append(message_id)
        except ClientError:
            failed.append(message_id)
    return {"done": done, "failed": failed}


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "gdrive_media/gmail/trash",
        vol.Required("message_ids"): vol.All([str], vol.Length(min=1, max=100)),
        vol.Optional("restore", default=False): bool,
        vol.Optional("entry_id"): str,
    }
)
@websocket_api.async_response
async def ws_trash(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    if (found := _client(hass, connection, msg)) is None:
        return
    _, client = found
    await _guard(connection, msg, _bulk(client, "untrash" if msg["restore"] else "trash", msg["message_ids"]))


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "gdrive_media/gmail/save_attachment",
        vol.Required("message_id"): str,
        vol.Required("attachment_id"): str,
        vol.Required("filename"): str,
        vol.Optional("mime_type"): vol.Any(str, None),
        vol.Optional("fatura", default=False): bool,
        vol.Optional("entry_id"): str,
    }
)
@websocket_api.async_response
async def ws_save_attachment(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    from .faturas import _public, manager

    if (found := _client(hass, connection, msg)) is None:
        return
    entry, client = found
    mgr = manager(hass)
    if mgr is None:
        connection.send_error(msg["id"], "not_loaded", "Faturas não disponíveis")
        return

    async def run() -> dict[str, Any]:
        data = await client.attachment(msg["message_id"], msg["attachment_id"])
        if msg["fatura"]:
            return {"fatura": _public(await mgr.processar(entry, data, msg["filename"], msg.get("mime_type"), "email", msg["message_id"]))}
        return {"anexo": await mgr.guardar_anexo(entry, data, msg["filename"], msg.get("mime_type"))}

    await _guard(connection, msg, run())


class GmailAttachmentView(HomeAssistantView):
    url = "/api/gdrive_media/gmail/{entry_id}/{message_id}/{attachment_id}/{filename}"
    name = "api:gdrive_media:gmail_attachment"
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(self, request: web.Request, entry_id: str, message_id: str, attachment_id: str, filename: str) -> web.Response:
        if not request["hass_user"].is_admin:
            raise web.HTTPForbidden
        entry = _loaded_entry(self.hass, entry_id)
        if entry is None:
            raise web.HTTPNotFound
        try:
            data = await GmailClient(entry.runtime_data).attachment(message_id, attachment_id)
        except ClientResponseError as err:
            raise web.HTTPNotFound if err.status == 404 else web.HTTPBadGateway from err
        except ClientError as err:
            raise web.HTTPBadGateway from err
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        disposition = "inline" if content_type.startswith(("image/", "text/plain")) or content_type == "application/pdf" else "attachment"
        return web.Response(
            body=data,
            content_type=content_type,
            headers={
                "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(filename)}",
                "Cache-Control": "private, max-age=600",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "sandbox",
            },
        )


@callback
def async_register(hass: HomeAssistant) -> None:
    if hass.data.get(_REGISTERED):
        return
    websocket_api.async_register_command(hass, ws_list)
    websocket_api.async_register_command(hass, ws_get)
    websocket_api.async_register_command(hass, ws_labels)
    websocket_api.async_register_command(hass, ws_trash)
    websocket_api.async_register_command(hass, ws_save_attachment)
    hass.http.register_view(GmailAttachmentView(hass))
    hass.data[_REGISTERED] = True
