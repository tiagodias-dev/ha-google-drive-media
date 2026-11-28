from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import mimetypes
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

import voluptuous as vol
from aiohttp import ClientError, web

from homeassistant.components import websocket_api
from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import CONF_AI_TASK, DEFAULT_AI_TASK, DOMAIN, SIGNAL_FATURAS

_LOGGER = logging.getLogger(__name__)
_DATA = f"{DOMAIN}_faturas"
_TMP_DIR = "gdrive_media_tmp"
ROOT_FATURAS = "Faturas"
ROOT_ANEXOS = "Anexos do email"
POR_CLASSIFICAR = "por-classificar"
MAX_UPLOAD = 25 * 1024 * 1024

SYSTEM_PROMPT = """És um extrator de dados de documentos fiscais portugueses. Recebes a imagem ou o
texto de uma fatura, fatura-recibo, fatura simplificada ou talão de compra emitido
em Portugal e devolves apenas JSON conforme o schema.

Regras de extração:
- Devolve exclusivamente o que está no documento. Nunca inventes nem estimes. Campo
  ausente ou ilegível fica null, nunca uma aproximação nem uma string vazia.
- Valores: número decimal com ponto, sem símbolo de moeda, sempre em EUR. "1.234,56"
  lê-se 1234.56.
- Datas: formato ISO AAAA-MM-DD. Documentos portugueses usam DD/MM/AAAA ou DD-MM-AAAA,
  logo 03/11/2026 é 2026-11-03, nunca 2026-03-11.
- nif_emitente: 9 dígitos do emitente do documento, o comerciante. Ignora o NIF do
  cliente, normalmente rotulado "Contribuinte", "NIF cliente" ou "Consumidor final".
  Se existirem dois NIF e não for claro qual é o do emitente, usa o que aparece no
  cabeçalho junto ao nome e endereço da empresa.
- total: valor final efetivamente pago, após descontos. Se existirem "Total a pagar"
  e "Subtotal", usa o primeiro.
- iva: soma do IVA de todas as taxas. Preenche taxas_iva com a decomposição quando o
  documento a apresentar (6%, 13%, 23% em Portugal continental; 4%, 9%, 16% nos Açores;
  5%, 12%, 22% na Madeira).

Classificação de tipo_documento:
- "fatura_servico" para fornecimento contínuo com período de consumo: eletricidade,
  água, gás, internet, telecomunicações, seguros, condomínio. Sinais: campos de
  leitura, período de faturação, kWh, m3, número de contador, CPE ou CUI.
- "recibo_compra" para compra pontual de bens ou serviços: supermercado, restauração,
  combustível, farmácia, lojas, oficina.

Linhas:
- Extrai linhas apenas em "recibo_compra". Em "fatura_servico" devolve linhas vazio.
- Uma linha por artigo. Ignora linhas que não sejam artigos: subtotais, totais, IVA,
  troco, pontos de cartão de fidelização, mensagens promocionais, poupança acumulada.
- Descontos associados a um artigo subtraem ao total dessa linha. Descontos gerais no
  fim do talão não geram linha, já estão refletidos no total.
- descricao: limpa a abreviatura do talão para nome legível quando é inequívoco
  ("LT MIMOSA MG 1L" para "Leite Mimosa Meio Gordo 1L"). Se tiveres dúvida, mantém
  o texto original.
- unidade: "UN", "KG", "L" ou null.

Campos de consumo, só em "fatura_servico":
- consumo e unidade_consumo a partir da leitura faturada: kWh em eletricidade, m3 em
  água e gás, GB ou null em internet.
- periodo_inicio e periodo_fim do período de faturação.

categoria_sugerida: escolhe uma das do enum com base no emitente e no conteúdo.
Supermercado é "alimentacao" ainda que inclua produtos de limpeza.

confianca: 0.0 a 1.0. Abaixo de 0.7 para documentos desfocados, cortados ou com
texto parcialmente ilegível. Isto determina se o registo vai para revisão manual."""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["tipo_documento", "comerciante", "data_documento", "total", "categoria_sugerida", "confianca", "linhas"],
    "properties": {
        "tipo_documento": {"type": "string", "enum": ["fatura_servico", "recibo_compra"]},
        "comerciante": {"type": "string"},
        "nif_emitente": {"type": "string", "nullable": True},
        "numero_documento": {"type": "string", "nullable": True},
        "atcud": {"type": "string", "nullable": True},
        "data_documento": {"type": "string"},
        "data_vencimento": {"type": "string", "nullable": True},
        "total": {"type": "number"},
        "iva": {"type": "number", "nullable": True},
        "taxas_iva": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["taxa", "base", "valor"],
                "properties": {"taxa": {"type": "number"}, "base": {"type": "number"}, "valor": {"type": "number"}},
            },
        },
        "periodo_inicio": {"type": "string", "nullable": True},
        "periodo_fim": {"type": "string", "nullable": True},
        "consumo": {"type": "number", "nullable": True},
        "unidade_consumo": {"type": "string", "nullable": True},
        "categoria_sugerida": {
            "type": "string",
            "enum": ["eletricidade", "agua", "gas", "internet", "telecomunicacoes", "seguros", "condominio",
                     "alimentacao", "casa", "transporte", "saude", "outras"],
        },
        "confianca": {"type": "number"},
        "linhas": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["descricao", "total"],
                "properties": {
                    "descricao": {"type": "string"},
                    "qtd": {"type": "number", "nullable": True},
                    "unidade": {"type": "string", "nullable": True},
                    "preco_unit": {"type": "number", "nullable": True},
                    "total": {"type": "number"},
                    "desconto": {"type": "number", "nullable": True},
                },
            },
        },
    },
}

CATEGORIAS = SCHEMA["properties"]["categoria_sugerida"]["enum"]
_JSON_RE = re.compile(r"\{.*\}", re.S)
_SAFE = re.compile(r"[^\w.\- ()€]+", re.UNICODE)


def nif_valido(nif: str | None) -> bool:
    if not nif or not re.fullmatch(r"\d{9}", nif):
        return False
    if nif[0] not in "1235689" and nif[:2] not in ("45", "70", "71", "72", "74", "75", "77", "79", "90", "91", "98", "99"):
        return False
    total = sum(int(d) * (9 - i) for i, d in enumerate(nif[:8]))
    check = 11 - total % 11
    return (0 if check >= 10 else check) == int(nif[8])


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def validar(dados: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    problemas: list[str] = []
    nif = dados.get("nif_emitente")
    if isinstance(nif, str):
        nif = re.sub(r"\D", "", nif)
        dados["nif_emitente"] = nif or None
    if dados.get("nif_emitente") and not nif_valido(dados["nif_emitente"]):
        problemas.append("NIF do emitente inválido")
    total = _num(dados.get("total"))
    if total is None:
        problemas.append("Total em falta")
    linhas = dados.get("linhas") or []
    if dados.get("tipo_documento") == "recibo_compra" and linhas and total:
        soma = sum(_num(linha.get("total")) or 0 for linha in linhas)
        if abs(soma - total) > abs(total) * 0.02:
            problemas.append(f"Soma das linhas ({soma:.2f}) difere do total ({total:.2f})")
    try:
        datetime.strptime(str(dados.get("data_documento")), "%Y-%m-%d")
    except ValueError:
        problemas.append("Data do documento inválida")
    if dados.get("categoria_sugerida") not in CATEGORIAS:
        dados["categoria_sugerida"] = "outras"
    confianca = _num(dados.get("confianca"))
    dados["confianca"] = 0.5 if problemas else (confianca if confianca is not None else 0.5)
    return dados, problemas


def _parse_json(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    try:
        return json.loads(text)
    except ValueError:
        if match := _JSON_RE.search(text):
            return json.loads(match.group(0))
        raise


class FaturasManager:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.faturas")
        self.records: list[dict[str, Any]] = []
        self._lock = asyncio.Lock()
        self._staged: dict[str, tuple[Path, str]] = {}

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.records = data.get("records", [])

    async def _save(self) -> None:
        await self._store.async_save({"records": self.records})
        async_dispatcher_send(self.hass, SIGNAL_FATURAS)

    def staged_path(self, token: str) -> tuple[Path, str] | None:
        return self._staged.get(token)

    def _tmp_dir(self) -> Path:
        return Path(self.hass.config.path(_TMP_DIR))

    async def _stage(self, data: bytes, mime: str) -> tuple[str, Path]:
        token = secrets.token_hex(12)
        ext = mimetypes.guess_extension(mime) or ".bin"
        path = self._tmp_dir() / f"{token}{ext}"

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        await self.hass.async_add_executor_job(write)
        self._staged[token] = (path, mime)
        return token, path

    async def _unstage(self, token: str) -> None:
        item = self._staged.pop(token, None)
        if item:
            await self.hass.async_add_executor_job(lambda: item[0].unlink(missing_ok=True))

    async def _extrair(self, entry: ConfigEntry, data: bytes, mime: str) -> dict[str, Any]:
        token, _ = await self._stage(data, mime)
        try:
            entity_id = entry.options.get(CONF_AI_TASK, DEFAULT_AI_TASK)
            instructions = (
                f"{SYSTEM_PROMPT}\n\nSchema JSON que a resposta tem de cumprir:\n{json.dumps(SCHEMA, ensure_ascii=False)}\n\n"
                "Devolve apenas o objeto JSON, sem texto antes ou depois e sem blocos de código.\n\n"
                "Extrai os dados deste documento."
            )
            result = await self.hass.services.async_call(
                "ai_task",
                "generate_data",
                {
                    "task_name": "extrair fatura",
                    "entity_id": entity_id,
                    "instructions": instructions,
                    "attachments": [{"media_content_id": f"media-source://{DOMAIN}/tmp/{token}", "media_content_type": mime}],
                },
                blocking=True,
                return_response=True,
            )
        finally:
            await self._unstage(token)
        raw = (result or {}).get("data")
        return raw if isinstance(raw, dict) else _parse_json(str(raw))

    def _find(self, **conds: Any) -> dict[str, Any] | None:
        for record in self.records:
            if all(record.get(k) == v and v for k, v in conds.items()):
                return record
        return None

    async def processar(
        self,
        entry: ConfigEntry,
        data: bytes,
        filename: str,
        mime: str | None,
        origem: str,
        email_id: str | None = None,
    ) -> dict[str, Any]:
        mime = mime or mimetypes.guess_type(filename)[0] or "application/octet-stream"
        digest = hashlib.sha256(data).hexdigest()
        async with self._lock:
            if existing := self._find(sha256=digest):
                return {**existing, "duplicado": True}
            record: dict[str, Any] = {
                "id": secrets.token_hex(8),
                "sha256": digest,
                "origem": origem,
                "email_id": email_id,
                "ficheiro_original": filename,
                "mime": mime,
                "criado": dt_util.utcnow().isoformat(),
            }
            problemas: list[str] = []
            try:
                dados = await self._extrair(entry, data, mime)
                dados, problemas = validar(dados)
                record.update(dados)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Extração falhou para %s: %s", filename, err)
                problemas = [f"Extração falhou: {err}"]
                record.update({"confianca": 0.0, "categoria_sugerida": None, "linhas": []})

            if not problemas or record.get("atcud") or record.get("numero_documento"):
                if dup := (
                    self._find(atcud=record.get("atcud"))
                    or self._find(nif_emitente=record.get("nif_emitente"), numero_documento=record.get("numero_documento"))
                ):
                    return {**dup, "duplicado": True}

            client = entry.runtime_data
            data_doc = record.get("data_documento") if not any("Data" in p for p in problemas) else None
            mes = (data_doc or dt_util.now().date().isoformat())[:7]
            categoria = record.get("categoria_sugerida") or POR_CLASSIFICAR
            ext = Path(filename).suffix or mimetypes.guess_extension(mime) or ""
            if record.get("comerciante") and record.get("total") is not None:
                nome = f"{data_doc or mes} {record['comerciante']} {record['total']:.2f}€{ext}"
            else:
                nome = filename
            nome = _SAFE.sub("_", nome).strip() or f"fatura{ext}"
            folder = await client.ensure_path(ROOT_FATURAS, [mes, categoria])
            uploaded = await client.upload(nome, mime, data, folder, {"gdrive_media_fatura": record["id"]})
            record.update(
                {
                    "drive_file_id": uploaded.get("id"),
                    "drive_url": uploaded.get("webViewLink"),
                    "drive_nome": uploaded.get("name"),
                    "drive_pasta": f"{ROOT_FATURAS}/{mes}/{categoria}",
                    "problemas": problemas,
                    "estado": "rever" if problemas or (record.get("confianca") or 0) < 0.7 else "ok",
                }
            )
            self.records.insert(0, record)
            await self._save()
            self._propor_stock(record)
            self.hass.bus.async_fire(f"{DOMAIN}_fatura_nova", {k: record.get(k) for k in ("id", "comerciante", "total", "data_documento", "categoria_sugerida", "estado")})
            return record

    def _propor_stock(self, record: dict[str, Any]) -> None:
        """Fatura de compras validada: a IA prepara a entrada em stock, que fica à espera da confirmação do utilizador."""
        from .despensa import despensa

        d = despensa(self.hass)
        if (
            d is None or record.get("estado") != "ok" or record.get("tipo_documento") != "recibo_compra"
            or not record.get("linhas") or record.get("stock_aplicado") or record["id"] in d.propostas
        ):
            return

        async def run() -> None:
            if await d.propor(record):
                await self._save()

        self.hass.async_create_task(run())

    async def guardar_anexo(self, entry: ConfigEntry, data: bytes, filename: str, mime: str | None) -> dict[str, Any]:
        mime = mime or mimetypes.guess_type(filename)[0] or "application/octet-stream"
        mes = dt_util.now().strftime("%Y-%m")
        client = entry.runtime_data
        folder = await client.ensure_path(ROOT_ANEXOS, [mes])
        uploaded = await client.upload(_SAFE.sub("_", filename).strip() or "anexo", mime, data, folder)
        return {"drive_file_id": uploaded.get("id"), "drive_url": uploaded.get("webViewLink"), "drive_pasta": f"{ROOT_ANEXOS}/{mes}"}

    async def atualizar(self, record_id: str, changes: dict[str, Any]) -> dict[str, Any] | None:
        for record in self.records:
            if record["id"] == record_id:
                record.update(changes)
                await self._save()
                if changes.get("estado") == "ok":
                    self._propor_stock(record)
                return record
        return None

    async def remover(self, record_id: str) -> bool:
        before = len(self.records)
        self.records = [r for r in self.records if r["id"] != record_id]
        from .despensa import despensa

        if (d := despensa(self.hass)) is not None:
            d.rejeitar(record_id)
        if len(self.records) != before:
            await self._save()
            return True
        return False


def manager(hass: HomeAssistant) -> FaturasManager | None:
    return hass.data.get(_DATA)


async def async_setup(hass: HomeAssistant) -> FaturasManager:
    if (existing := hass.data.get(_DATA)) is not None:
        return existing
    mgr = FaturasManager(hass)
    await mgr.async_load()
    hass.data[_DATA] = mgr
    websocket_api.async_register_command(hass, ws_list)
    websocket_api.async_register_command(hass, ws_update)
    websocket_api.async_register_command(hass, ws_delete)
    hass.http.register_view(FaturaUploadView(hass))
    return mgr


def _entry(hass: HomeAssistant) -> ConfigEntry | None:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry
    return None


def _public(record: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in record.items() if k != "sha256"}


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "gdrive_media/faturas/list"})
@callback
def ws_list(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    mgr = manager(hass)
    connection.send_result(msg["id"], {"records": [_public(r) for r in (mgr.records if mgr else [])], "categorias": CATEGORIAS})


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "gdrive_media/faturas/update",
        vol.Required("record_id"): str,
        vol.Optional("estado"): vol.In(["ok", "rever"]),
        vol.Optional("categoria_sugerida"): vol.In(CATEGORIAS),
    }
)
@websocket_api.async_response
async def ws_update(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    mgr = manager(hass)
    changes = {k: msg[k] for k in ("estado", "categoria_sugerida") if k in msg}
    record = await mgr.atualizar(msg["record_id"], changes) if mgr else None
    if record is None:
        connection.send_error(msg["id"], "not_found", "Fatura não encontrada")
    else:
        connection.send_result(msg["id"], _public(record))


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "gdrive_media/faturas/delete", vol.Required("record_id"): str})
@websocket_api.async_response
async def ws_delete(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    mgr = manager(hass)
    connection.send_result(msg["id"], {"removed": bool(mgr and await mgr.remover(msg["record_id"]))})


class FaturaUploadView(HomeAssistantView):
    url = "/api/gdrive_media/faturas/upload"
    name = "api:gdrive_media:faturas_upload"
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def post(self, request: web.Request) -> web.Response:
        if not request["hass_user"].is_admin:
            raise web.HTTPForbidden
        entry = _entry(self.hass)
        mgr = manager(self.hass)
        if entry is None or mgr is None:
            return self.json_message("Integração não disponível", 503)
        reader = await request.multipart()
        field = await reader.next()
        if field is None or field.name != "file":
            return self.json_message("Falta o ficheiro", 400)
        filename = field.filename or "fatura"
        chunks: list[bytes] = []
        size = 0
        while chunk := await field.read_chunk():
            size += len(chunk)
            if size > MAX_UPLOAD:
                return self.json_message("Ficheiro demasiado grande (máx. 25 MB)", 413)
            chunks.append(chunk)
        mime = field.headers.get("Content-Type")
        try:
            record = await mgr.processar(entry, b"".join(chunks), filename, mime, "upload")
        except ClientError as err:
            return self.json_message(f"Erro no Google Drive: {err}", 502)
        return self.json(_public(record))
