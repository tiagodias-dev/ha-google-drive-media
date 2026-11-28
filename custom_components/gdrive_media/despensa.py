from __future__ import annotations

import json
import logging
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util, slugify

from .const import CONF_AI_TASK, DEFAULT_AI_TASK, DOMAIN, SIGNAL_DESPENSA

_LOGGER = logging.getLogger(__name__)
_DATA = f"{DOMAIN}_despensa"
MAX_MOVIMENTOS = 800
UNIDADES = ("UN", "KG", "L")
CATEGORIAS_COM_STOCK = ("alimentacao", "casa", "saude", "outras")

PEDIDOS_IA = {
    "compras": "Sugere o que comprar na próxima ida ao supermercado. Parte do stock atual, dos mínimos e do que se compra habitualmente. Indica quantidades.",
    "provisionamento": "Diz para quantos dias chega o stock dos produtos habituais, ao ritmo das compras recentes, e o que convém repor primeiro.",
    "poupancas": "Aponta onde se pode poupar: categorias e produtos em que se gasta mais, subidas de preço entre compras e alternativas mais baratas.",
    "receitas": "Sugere 5 refeições simples que se podem fazer só com o que há em stock. Para cada uma indica os ingredientes do stock que usa e o que faltaria.",
}


def _entry(hass: HomeAssistant) -> ConfigEntry | None:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry
    return None


def _parse_json(text: str) -> Any:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("\n") + 1:] if "\n" in text else text
    for abre, fecha in (("[", "]"), ("{", "}")):
        i, j = text.find(abre), text.rfind(fecha)
        if i != -1 and j > i:
            try:
                return json.loads(text[i:j + 1])
            except ValueError:
                continue
    return json.loads(text)


class Despensa:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.despensa")
        self.catalogo: dict[str, dict[str, Any]] = {}
        self.stock: dict[str, dict[str, Any]] = {}
        self.custom: dict[str, dict[str, Any]] = {}
        self.lista: list[dict[str, Any]] = []
        self.propostas: dict[str, dict[str, Any]] = {}
        self.movimentos: list[dict[str, Any]] = []

    async def async_load(self) -> None:
        def ler() -> dict[str, Any]:
            return json.loads((Path(__file__).parent / "catalogo_pt.json").read_text(encoding="utf-8"))

        base = await self.hass.async_add_executor_job(ler)
        for categoria, itens in base.items():
            for pid, nome, unidade, habitual in itens:
                self.catalogo[pid] = {"id": pid, "nome": nome, "categoria": categoria, "unidade": unidade, "qtd_habitual": habitual}
        data = await self._store.async_load() or {}
        self.stock = data.get("stock", {})
        self.custom = data.get("custom", {})
        self.lista = data.get("lista", [])
        self.propostas = data.get("propostas", {})
        self.movimentos = data.get("movimentos", [])
        for pid, p in self.custom.items():
            self.catalogo[pid] = {"id": pid, **p, "custom": True}

    def _guardar(self) -> None:
        self._store.async_delay_save(
            lambda: {"stock": self.stock, "custom": self.custom, "lista": self.lista, "propostas": self.propostas,
                     "movimentos": self.movimentos}, 1)
        async_dispatcher_send(self.hass, SIGNAL_DESPENSA)

    # ---------- stock ----------
    def _linha(self, pid: str) -> dict[str, Any]:
        return self.stock.setdefault(pid, {"qtd": 0.0, "minimo": 1.0, "habitual": False, "compras": 0, "ultima_compra": None})

    def _movimento(self, pid: str, delta: float, origem: str, ref: str | None = None, valor: float | None = None) -> None:
        self.movimentos.insert(0, {"quando": dt_util.utcnow().isoformat(), "pid": pid, "delta": round(delta, 3), "origem": origem,
                                   "ref": ref, "valor": valor})
        del self.movimentos[MAX_MOVIMENTOS:]

    def ajustar(self, pid: str, *, delta: float | None = None, qtd: float | None = None, minimo: float | None = None,
                habitual: bool | None = None, origem: str = "manual", ref: str | None = None, valor: float | None = None) -> dict[str, Any]:
        if pid not in self.catalogo:
            raise ValueError("Produto desconhecido")
        linha = self._linha(pid)
        antes = linha["qtd"]
        if qtd is not None:
            linha["qtd"] = max(0.0, round(float(qtd), 3))
        if delta:
            linha["qtd"] = max(0.0, round(linha["qtd"] + float(delta), 3))
        if minimo is not None:
            linha["minimo"] = max(0.0, float(minimo))
        if habitual is not None:
            linha["habitual"] = bool(habitual)
        if linha["qtd"] != antes:
            self._movimento(pid, linha["qtd"] - antes, origem, ref, valor)
            if origem == "fatura":
                linha["compras"] = linha.get("compras", 0) + 1
                linha["ultima_compra"] = dt_util.utcnow().isoformat()
                if linha["compras"] >= 2:
                    linha["habitual"] = True
        self._guardar()
        return linha

    def esquecer(self, pid: str) -> None:
        """Deixa de seguir o produto: sai do stock e do histórico de movimentos (um produto criado à mão sai também do catálogo)."""
        self.stock.pop(pid, None)
        self.movimentos = [m for m in self.movimentos if m.get("pid") != pid]
        if pid in self.custom:
            del self.custom[pid]
            self.catalogo.pop(pid, None)
            self.lista = [i for i in self.lista if i.get("pid") != pid]
        self._guardar()

    def criar_produto(self, nome: str, categoria: str, unidade: str) -> dict[str, Any]:
        nome = nome.strip()
        if not nome:
            raise ValueError("Falta o nome")
        pid = f"meu_{slugify(nome)}"
        if pid in self.catalogo:
            raise ValueError("Já existe um produto com esse nome")
        self.custom[pid] = {"nome": nome, "categoria": categoria.strip() or "Casa e outros", "unidade": unidade, "qtd_habitual": 1}
        self.catalogo[pid] = {"id": pid, **self.custom[pid], "custom": True}
        self._linha(pid)
        self._guardar()
        return self.catalogo[pid]

    # ---------- lista de compras ----------
    def sugestoes(self) -> list[dict[str, Any]]:
        """Produtos habituais (ou com stock seguido) que estão no mínimo ou abaixo e ainda não estão na lista."""
        na_lista = {i.get("pid") for i in self.lista if not i.get("feito")}
        out = []
        for pid, linha in self.stock.items():
            p = self.catalogo.get(pid)
            if not p or pid in na_lista:
                continue
            if linha["qtd"] <= linha.get("minimo", 1) and (linha.get("habitual") or linha.get("compras", 0) > 0):
                falta = max(float(p.get("qtd_habitual") or 1) - linha["qtd"], 1 if p["unidade"] == "UN" else 0.5)
                out.append({"pid": pid, "nome": p["nome"], "categoria": p["categoria"], "unidade": p["unidade"],
                            "qtd": round(falta, 2), "stock": linha["qtd"], "minimo": linha.get("minimo", 1),
                            "motivo": "sem stock" if linha["qtd"] <= 0 else "abaixo do mínimo"})
        return sorted(out, key=lambda s: (s["stock"] > 0, s["categoria"], s["nome"]))

    def lista_add(self, pid: str | None, nome: str | None, qtd: float) -> dict[str, Any]:
        if pid and pid not in self.catalogo:
            raise ValueError("Produto desconhecido")
        if not pid and not (nome or "").strip():
            raise ValueError("Falta o produto")
        for item in self.lista:
            if not item.get("feito") and ((pid and item.get("pid") == pid) or (not pid and item.get("nome", "").lower() == nome.strip().lower())):
                item["qtd"] = round(item["qtd"] + qtd, 2)
                self._guardar()
                return item
        p = self.catalogo.get(pid) if pid else None
        item = {"id": secrets.token_hex(6), "pid": pid, "nome": p["nome"] if p else nome.strip(), "unidade": p["unidade"] if p else "UN",
                "categoria": p["categoria"] if p else "Outros", "qtd": round(qtd, 2), "feito": False}
        self.lista.append(item)
        self._guardar()
        return item

    def lista_update(self, item_id: str, changes: dict[str, Any]) -> None:
        for item in self.lista:
            if item["id"] == item_id:
                item.update(changes)
        self._guardar()

    def lista_remove(self, item_id: str | None, feitos: bool = False) -> None:
        self.lista = [i for i in self.lista if not ((feitos and i.get("feito")) or i["id"] == item_id)]
        self._guardar()

    # ---------- faturas -> proposta de entrada em stock ----------
    async def _ia(self, instrucoes: str, nome: str) -> str:
        entry = _entry(self.hass)
        entity_id = (entry.options.get(CONF_AI_TASK) if entry else None) or DEFAULT_AI_TASK
        result = await self.hass.services.async_call(
            "ai_task", "generate_data", {"task_name": nome, "entity_id": entity_id, "instructions": instrucoes},
            blocking=True, return_response=True)
        data = (result or {}).get("data")
        return data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)

    async def propor(self, fatura: dict[str, Any]) -> dict[str, Any] | None:
        linhas = fatura.get("linhas") or []
        if not linhas:
            return None
        catalogo = "\n".join(f"{p['id']} | {p['nome']} | {p['categoria']} | {p['unidade']}" for p in self.catalogo.values())
        artigos = "\n".join(
            f"{i} | {l.get('descricao')} | qtd {l.get('qtd')} {l.get('unidade') or ''} | {l.get('total')} EUR" for i, l in enumerate(linhas))
        instrucoes = f"""Liga cada artigo de um talão de supermercado português a um tipo de produto do catálogo da despensa.

Catálogo (id | nome | categoria | unidade de stock):
{catalogo}

Artigos do talão (índice | descrição | quantidade | total):
{artigos}

Regras:
- Usa só ids do catálogo. Se nenhum tipo servir (sacos, serviços, artigos não consumíveis, dúvidas), usa null.
- qtd é a quantidade a somar ao stock, na unidade de stock do produto: UN conta embalagens ou unidades; KG e L usam o peso ou volume
  total (ex.: 2 pacotes de arroz de 1 kg são 2 KG; um pack de 6 leites de 1 L são 6 L; fruta ao peso usa os kg do talão).
- Não inventes: se a quantidade não for clara, usa a quantidade do talão.
Devolve apenas JSON, uma lista com um objeto por artigo: [{{"i": 0, "pid": "leite_meio_gordo", "qtd": 6}}]"""
        mapa: dict[int, dict[str, Any]] = {}
        try:
            for m in _parse_json(await self._ia(instrucoes, "ligar talão ao stock")):
                if isinstance(m, dict) and isinstance(m.get("i"), int):
                    mapa[m["i"]] = m
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Proposta de stock falhou para a fatura %s: %s", fatura.get("id"), err)
            return None
        proposta = {"fatura_id": fatura["id"], "criado": dt_util.utcnow().isoformat(), "comerciante": fatura.get("comerciante"),
                    "data": fatura.get("data_documento"), "total": fatura.get("total"), "linhas": []}
        for i, l in enumerate(linhas):
            m = mapa.get(i) or {}
            pid = m.get("pid") if m.get("pid") in self.catalogo else None
            try:
                qtd = float(m.get("qtd") or l.get("qtd") or 1)
            except (TypeError, ValueError):
                qtd = 1.0
            l["pid"] = pid
            l["categoria_produto"] = self.catalogo[pid]["categoria"] if pid else None
            proposta["linhas"].append({"i": i, "descricao": l.get("descricao"), "total": l.get("total"), "pid": pid, "qtd": round(qtd, 3)})
        self.propostas[fatura["id"]] = proposta
        self._guardar()
        return proposta

    def aplicar(self, fatura_id: str, linhas: list[dict[str, Any]]) -> int:
        if fatura_id not in self.propostas:
            raise ValueError("Proposta não encontrada")
        totais = {l["i"]: l.get("total") for l in self.propostas[fatura_id]["linhas"]}
        n = 0
        for l in linhas:
            if l.get("pid") in self.catalogo and float(l.get("qtd") or 0) > 0:
                self.ajustar(l["pid"], delta=float(l["qtd"]), origem="fatura", ref=fatura_id, valor=totais.get(l.get("i")))
                n += 1
        del self.propostas[fatura_id]
        self._guardar()
        return n

    def rejeitar(self, fatura_id: str) -> None:
        self.propostas.pop(fatura_id, None)
        self._guardar()

    # ---------- sugestões da IA (só texto, nunca altera nada) ----------
    async def aconselhar(self, pedido: str, faturas: list[dict[str, Any]]) -> str:
        stock = [f"{self.catalogo[pid]['nome']}: {l['qtd']} {self.catalogo[pid]['unidade']} (mínimo {l.get('minimo', 1)}"
                 f"{', habitual' if l.get('habitual') else ''})" for pid, l in self.stock.items() if pid in self.catalogo]
        limite = (dt_util.now() - timedelta(days=90)).date().isoformat()
        compras: list[str] = []
        gastos: dict[str, dict[str, float]] = {}
        for f in faturas:
            data = str(f.get("data_documento") or "")
            if data < limite:
                continue
            mes = data[:7]
            cat = f.get("categoria_sugerida") or "outras"
            gastos.setdefault(mes, {})[cat] = round(gastos.setdefault(mes, {}).get(cat, 0) + float(f.get("total") or 0), 2)
            for l in f.get("linhas") or []:
                compras.append(f"{data} | {f.get('comerciante')} | {l.get('descricao')} | {l.get('qtd')} | {l.get('preco_unit')} | {l.get('total')}")
        instrucoes = f"""És o conselheiro da despensa e das finanças da casa do Tiago, em português de Portugal.
{PEDIDOS_IA[pedido]}

Só dás sugestões: não alteras o stock, a lista de compras nem nada na casa. Baseia-te apenas nos dados abaixo e diz quando
os dados não chegam para concluir. Responde em texto simples, com listas curtas, sem tabelas.

Stock atual:
{chr(10).join(stock) or "(sem produtos em stock)"}

Lista de compras atual: {", ".join(i["nome"] for i in self.lista if not i.get("feito")) or "(vazia)"}

Gastos por mês e categoria (EUR): {json.dumps(gastos, ensure_ascii=False)}

Artigos comprados nos últimos 90 dias (data | loja | artigo | qtd | preço unitário | total):
{chr(10).join(compras[:400]) or "(sem talões)"}"""
        return await self._ia(instrucoes, f"conselho {pedido}")

    def estado(self) -> dict[str, Any]:
        return {"catalogo": list(self.catalogo.values()), "stock": self.stock, "lista": self.lista,
                "propostas": list(self.propostas.values()), "sugestoes": self.sugestoes(), "movimentos": self.movimentos[:60]}


def despensa(hass: HomeAssistant) -> Despensa | None:
    return hass.data.get(_DATA)


async def async_setup(hass: HomeAssistant) -> Despensa:
    if (existing := hass.data.get(_DATA)) is not None:
        return existing
    d = Despensa(hass)
    await d.async_load()
    hass.data[_DATA] = d
    for cmd in (ws_get, ws_stock, ws_esquecer, ws_produto, ws_lista_add, ws_lista_update, ws_lista_remove, ws_propor, ws_aplicar, ws_rejeitar, ws_ia):
        websocket_api.async_register_command(hass, cmd)
    return d


def _erro(connection: websocket_api.ActiveConnection, msg: dict[str, Any], err: Exception) -> None:
    connection.send_error(msg["id"], "despensa_error", str(err))


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "gdrive_media/despensa/get"})
@callback
def ws_get(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    connection.send_result(msg["id"], despensa(hass).estado())


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "gdrive_media/despensa/stock",
    vol.Required("pid"): str,
    vol.Optional("delta"): vol.Coerce(float),
    vol.Optional("qtd"): vol.All(vol.Coerce(float), vol.Range(min=0)),
    vol.Optional("minimo"): vol.All(vol.Coerce(float), vol.Range(min=0)),
    vol.Optional("habitual"): bool,
})
@callback
def ws_stock(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    try:
        d = despensa(hass)
        d.ajustar(msg["pid"], delta=msg.get("delta"), qtd=msg.get("qtd"), minimo=msg.get("minimo"), habitual=msg.get("habitual"))
        connection.send_result(msg["id"], d.estado())
    except ValueError as err:
        _erro(connection, msg, err)


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "gdrive_media/despensa/esquecer", vol.Required("pid"): str})
@callback
def ws_esquecer(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    d = despensa(hass)
    d.esquecer(msg["pid"])
    connection.send_result(msg["id"], d.estado())


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "gdrive_media/despensa/produto",
    vol.Required("nome"): str,
    vol.Optional("categoria", default="Casa e outros"): str,
    vol.Optional("unidade", default="UN"): vol.In(UNIDADES),
})
@callback
def ws_produto(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    try:
        d = despensa(hass)
        d.criar_produto(msg["nome"], msg["categoria"], msg["unidade"])
        connection.send_result(msg["id"], d.estado())
    except ValueError as err:
        _erro(connection, msg, err)


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "gdrive_media/despensa/lista_add",
    vol.Optional("pid"): vol.Any(str, None),
    vol.Optional("nome"): vol.Any(str, None),
    vol.Optional("qtd", default=1): vol.All(vol.Coerce(float), vol.Range(min=0.01)),
})
@callback
def ws_lista_add(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    try:
        d = despensa(hass)
        d.lista_add(msg.get("pid"), msg.get("nome"), msg["qtd"])
        connection.send_result(msg["id"], d.estado())
    except ValueError as err:
        _erro(connection, msg, err)


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "gdrive_media/despensa/lista_update",
    vol.Required("item_id"): str,
    vol.Optional("feito"): bool,
    vol.Optional("qtd"): vol.All(vol.Coerce(float), vol.Range(min=0.01)),
})
@callback
def ws_lista_update(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    d = despensa(hass)
    d.lista_update(msg["item_id"], {k: msg[k] for k in ("feito", "qtd") if k in msg})
    connection.send_result(msg["id"], d.estado())


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "gdrive_media/despensa/lista_remove",
    vol.Optional("item_id"): vol.Any(str, None),
    vol.Optional("feitos", default=False): bool,
})
@callback
def ws_lista_remove(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    d = despensa(hass)
    d.lista_remove(msg.get("item_id"), msg["feitos"])
    connection.send_result(msg["id"], d.estado())


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "gdrive_media/despensa/propor", vol.Required("fatura_id"): str})
@websocket_api.async_response
async def ws_propor(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    from .faturas import manager

    mgr = manager(hass)
    fatura = next((r for r in (mgr.records if mgr else []) if r["id"] == msg["fatura_id"]), None)
    if fatura is None:
        connection.send_error(msg["id"], "not_found", "Fatura não encontrada")
        return
    d = despensa(hass)
    proposta = await d.propor(fatura)
    if proposta is None:
        connection.send_error(msg["id"], "sem_proposta", "Não foi possível ligar os artigos desta fatura ao stock")
        return
    await mgr._save()
    connection.send_result(msg["id"], d.estado())


@websocket_api.require_admin
@websocket_api.websocket_command({
    vol.Required("type"): "gdrive_media/despensa/aplicar",
    vol.Required("fatura_id"): str,
    vol.Required("linhas"): [vol.Schema({vol.Required("i"): int, vol.Required("pid"): vol.Any(str, None), vol.Required("qtd"): vol.Coerce(float)})],
})
@websocket_api.async_response
async def ws_aplicar(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    from .faturas import manager

    d = despensa(hass)
    try:
        n = d.aplicar(msg["fatura_id"], msg["linhas"])
    except ValueError as err:
        _erro(connection, msg, err)
        return
    mgr = manager(hass)
    if mgr:
        await mgr.atualizar(msg["fatura_id"], {"stock_aplicado": dt_util.utcnow().isoformat()})
    connection.send_result(msg["id"], {**d.estado(), "aplicados": n})


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "gdrive_media/despensa/rejeitar", vol.Required("fatura_id"): str})
@callback
def ws_rejeitar(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    d = despensa(hass)
    d.rejeitar(msg["fatura_id"])
    connection.send_result(msg["id"], d.estado())


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "gdrive_media/despensa/ia", vol.Required("pedido"): vol.In(list(PEDIDOS_IA))})
@websocket_api.async_response
async def ws_ia(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    from .faturas import manager

    mgr = manager(hass)
    try:
        texto = await despensa(hass).aconselhar(msg["pedido"], mgr.records if mgr else [])
    except Exception as err:  # noqa: BLE001
        connection.send_error(msg["id"], "ia_error", f"A IA não respondeu: {err}")
        return
    connection.send_result(msg["id"], {"texto": texto})
