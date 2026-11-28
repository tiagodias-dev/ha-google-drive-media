from __future__ import annotations

from datetime import timedelta
from typing import Any

from aiohttp import ClientError

from homeassistant.components.http.auth import async_sign_path
from homeassistant.components.media_player import MediaClass, MediaType
from homeassistant.components.media_player.errors import BrowseError
from homeassistant.components.media_source import (
    BrowseMediaSource,
    MediaSource,
    MediaSourceItem,
    PlayMedia,
    Unresolvable,
)
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .api import DriveClient, parse_folders
from .const import CONF_FOLDERS, DOMAIN, FOLDER_MIME, ROOT_ID

_THUMB_TTL = timedelta(hours=12)


async def async_get_media_source(hass: HomeAssistant) -> DriveMediaSource:
    return DriveMediaSource(hass)


def _kind(file: dict[str, Any]) -> tuple[MediaClass, str, bool, bool]:
    mime = file.get("mimeType", "")
    if mime == FOLDER_MIME:
        return MediaClass.DIRECTORY, MediaType.CHANNELS, False, True
    if mime.startswith("image/"):
        return MediaClass.IMAGE, mime, True, False
    if mime.startswith("video/"):
        return MediaClass.VIDEO, mime, True, False
    if mime.startswith("audio/"):
        return MediaClass.MUSIC, mime, True, False
    if file.get("thumbnailLink"):
        return MediaClass.IMAGE, "image/jpeg", True, False
    return MediaClass.APP, mime or "application/octet-stream", False, False


def _size(value: Any) -> str | None:
    try:
        size = float(value)
    except (TypeError, ValueError):
        return None
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            text = f"{size:.0f}" if unit == "B" else f"{size:.1f}".replace(".", ",")
            return f"{text} {unit}"
        size /= 1024
    return None


def _row_title(file: dict[str, Any]) -> str:
    parts = [file.get("name", file.get("id", ""))]
    if (modified := dt_util.parse_datetime(file.get("modifiedTime") or "")) is not None:
        parts.append(dt_util.as_local(modified).strftime("%d/%m/%Y %H:%M"))
    if file.get("mimeType") != FOLDER_MIME and (size := _size(file.get("size"))):
        parts.append(size)
    return "  ·  ".join(parts)


class DriveMediaSource(MediaSource):
    name = "Drive"

    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(DOMAIN)
        self.hass = hass

    def _entries(self) -> list[ConfigEntry]:
        return [
            entry
            for entry in self.hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
        ]

    def _entry(self, entry_id: str) -> ConfigEntry:
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            raise BrowseError("Conta Google Drive não disponível")
        return entry

    def _sign(self, path: str) -> str:
        return async_sign_path(self.hass, path, _THUMB_TTL)

    def _node(self, entry_id: str, file: dict[str, Any], row: bool = False) -> BrowseMediaSource:
        media_class, content_type, can_play, can_expand = _kind(file)
        thumbnail = None
        if file.get("thumbnailLink") and not can_expand:
            thumbnail = self._sign(f"/api/gdrive_media/{entry_id}/{file['id']}/thumb")
        return BrowseMediaSource(
            domain=DOMAIN,
            identifier=f"{entry_id}/{file['id']}",
            media_class=media_class,
            media_content_type=content_type,
            title=_row_title(file) if row else file.get("name", file["id"]),
            can_play=can_play,
            can_expand=can_expand,
            thumbnail=thumbnail,
        )

    def _directory(self, identifier: str | None, title: str, children: list[BrowseMediaSource]) -> BrowseMediaSource:
        return BrowseMediaSource(
            domain=DOMAIN,
            identifier=identifier,
            media_class=MediaClass.DIRECTORY,
            media_content_type=MediaType.CHANNELS,
            title=title,
            can_play=False,
            can_expand=True,
            children=children,
            children_media_class=MediaClass.DIRECTORY,
        )

    async def async_browse_media(self, item: MediaSourceItem) -> BrowseMediaSource:
        identifier = item.identifier or ""
        try:
            if not identifier:
                entries = self._entries()
                if len(entries) == 1:
                    return await self._browse_entry(entries[0], top=True)
                return self._directory(
                    None,
                    self.name,
                    [
                        self._directory(entry.entry_id, entry.title, [])
                        for entry in entries
                    ],
                )
            entry_id, _, file_id = identifier.partition("/")
            entry = self._entry(entry_id)
            if not file_id:
                return await self._browse_entry(entry, top=False)
            return await self._browse_folder(entry, file_id)
        except ClientError as err:
            raise BrowseError(f"Erro ao ler o Google Drive: {err}") from err

    async def _browse_entry(self, entry: ConfigEntry, top: bool) -> BrowseMediaSource:
        client: DriveClient = entry.runtime_data
        folders = parse_folders(entry.options.get(CONF_FOLDERS, "")) or [("Meu Drive", ROOT_ID)]
        children = []
        for name, folder_id in folders:
            title = name
            if not title:
                title = "Meu Drive" if folder_id == ROOT_ID else (await client.get(folder_id)).get("name", folder_id)
            children.append(
                self._node(entry.entry_id, {"id": folder_id, "name": title, "mimeType": FOLDER_MIME})
            )
        node = self._directory(None if top else entry.entry_id, self.name if top else entry.title, children)
        return node

    async def _browse_folder(self, entry: ConfigEntry, folder_id: str) -> BrowseMediaSource:
        client: DriveClient = entry.runtime_data
        meta = {"name": "Meu Drive"} if folder_id == ROOT_ID else await client.get(folder_id)
        files = await client.children(folder_id)
        node = self._directory(f"{entry.entry_id}/{folder_id}", meta.get("name", folder_id), [])
        node.children = [self._node(entry.entry_id, file, row=True) for file in files]
        node.children_media_class = MediaClass.URL
        return node

    async def async_resolve_media(self, item: MediaSourceItem) -> PlayMedia:
        if (item.identifier or "").startswith("tmp/"):
            from .faturas import manager

            mgr = manager(self.hass)
            staged = mgr.staged_path(item.identifier[4:]) if mgr else None
            if staged is None:
                raise Unresolvable("Ficheiro temporário não encontrado")
            path, mime = staged
            return PlayMedia(f"/api/{DOMAIN}/tmp/{item.identifier[4:]}", mime, path=path)
        entry_id, _, file_id = (item.identifier or "").partition("/")
        if not file_id:
            raise Unresolvable("Ficheiro inválido")
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            raise Unresolvable("Conta Google Drive não disponível")
        client: DriveClient = entry.runtime_data
        try:
            meta = await client.get(file_id)
        except ClientError as err:
            raise Unresolvable(f"Erro ao ler o Google Drive: {err}") from err
        media_class, content_type, can_play, _ = _kind(meta)
        if not can_play:
            raise Unresolvable("Este tipo de ficheiro não pode ser aberto aqui")
        mime = meta.get("mimeType", "")
        if mime.startswith(("image/", "video/", "audio/")):
            return PlayMedia(f"/api/gdrive_media/{entry_id}/{file_id}/file", mime)
        return PlayMedia(f"/api/gdrive_media/{entry_id}/{file_id}/preview", content_type)
