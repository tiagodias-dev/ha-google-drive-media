const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const eur = (n) => (n == null || isNaN(n) ? "" : `${Number(n).toLocaleString("pt-PT", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} €`);
const num = (n) => Number(n).toLocaleString("pt-PT", { maximumFractionDigits: 2 });
const passo = (u) => (u === "UN" ? 1 : 0.5);
const MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
const nomeMes = (m) => { const [a, b] = m.split("-"); return `${MESES[Number(b) - 1]} ${a}`; };
const CAT = {
  eletricidade: "Eletricidade", agua: "Água", gas: "Gás", internet: "Internet", telecomunicacoes: "Telecomunicações",
  seguros: "Seguros", condominio: "Condomínio", alimentacao: "Alimentação", casa: "Casa", transporte: "Transporte",
  saude: "Saúde", outras: "Outras",
};

const CSS = `
  :host { display: block; }
  ha-card { overflow: hidden; }
  .bar { display: flex; gap: 8px; align-items: center; padding: 12px 16px; border-bottom: 1px solid var(--divider-color); flex-wrap: wrap; }
  .bar h2 { margin: 0; font-size: 1.1em; font-weight: 500; flex: 1 1 auto; }
  input, select { font: inherit; color: var(--primary-text-color); background: var(--card-background-color); border: 1px solid var(--divider-color); border-radius: 8px; padding: 6px 10px; }
  button { font: inherit; cursor: pointer; border: 1px solid var(--divider-color); background: none; color: var(--primary-color); border-radius: 8px; padding: 6px 12px; }
  button:disabled { opacity: .4; cursor: default; }
  button.pri { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
  .msg { padding: 20px 16px; color: var(--secondary-text-color); }
  .err { color: var(--error-color); }
  .sec { padding: 12px 16px; border-bottom: 1px solid var(--divider-color); }
  .sec h3 { margin: 0 0 8px; font-size: .95em; font-weight: 500; color: var(--secondary-text-color); }
  .n { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
  table { width: 100%; border-collapse: collapse; }
  th { text-align: left; font-weight: 500; font-size: .85em; color: var(--secondary-text-color); padding: 6px 10px; border-bottom: 1px solid var(--divider-color); }
  td { padding: 7px 10px; border-bottom: 1px solid var(--divider-color); }
  .qtd { display: inline-flex; align-items: center; gap: 6px; }
  .qtd button { width: 34px; height: 34px; padding: 0; border-radius: 50%; font-size: 1.2em; line-height: 1; }
  .qtd b { min-width: 64px; text-align: center; font-variant-numeric: tabular-nums; }
  .baixo b { color: var(--warning-color, #b26a00); } .zero b { color: var(--error-color); }
  .chip { display: inline-block; border: 1px solid var(--divider-color); border-radius: 999px; padding: 3px 10px; font-size: .85em; margin: 0 6px 6px 0; cursor: pointer; background: none; color: var(--primary-text-color); }
  .chip.on { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
  .ia { white-space: pre-wrap; background: var(--secondary-background-color); border-radius: 8px; padding: 12px; margin-top: 8px; font-size: .95em; line-height: 1.5; }
  .nota { font-size: .85em; color: var(--secondary-text-color); }
`;

class Base extends HTMLElement {
  setConfig(config) { this._config = config || {}; if (!this.shadowRoot) this.attachShadow({ mode: "open" }); this._init?.(); this._render(); }
  set hass(hass) { const first = !this._hass; this._hass = hass; if (first) this._load(); }
  connectedCallback() { if (this._hass && this._d) this._load(); }
  getCardSize() { return 10; }
  getGridOptions() { return { columns: "full", rows: "auto" }; }
  async _load() {
    try { this._d = await this._hass.callWS({ type: "gdrive_media/despensa/get" }); this._error = null; }
    catch (e) { this._error = e.message || String(e); }
    this._after?.(); this._render();
  }
  async _ws(type, data = {}) {
    try { this._d = await this._hass.callWS({ type: `gdrive_media/despensa/${type}`, ...data }); this._error = null; }
    catch (e) { this._error = e.message || String(e); }
    this._render();
  }
  _prod(pid) { return (this._d?.catalogo || []).find((p) => p.id === pid); }
  async _ia(pedido) {
    this._iaBusy = pedido; this._iaTexto = null; this._render();
    try { this._iaTexto = (await this._hass.callWS({ type: "gdrive_media/despensa/ia", pedido })).texto; }
    catch (e) { this._iaTexto = `Erro: ${e.message || e}`; }
    this._iaBusy = null; this._render();
  }
  _iaHtml(pedidos) {
    return `<div class="sec"><h3>Sugestões da IA</h3>
      ${pedidos.map(([k, v]) => `<button data-ia="${k}" ${this._iaBusy ? "disabled" : ""}>${this._iaBusy === k ? "A pensar…" : v}</button>`).join(" ")}
      <div class="nota" style="margin-top:6px">A IA só sugere: não altera o stock nem a lista.</div>
      ${this._iaTexto ? `<div class="ia">${esc(this._iaTexto)}</div>` : ""}</div>`;
  }
  _iaBind() { this.shadowRoot.querySelectorAll("[data-ia]").forEach((b) => b.addEventListener("click", () => this._ia(b.dataset.ia))); }
}

/* ---------- Stock ---------- */
class DespensaStockCard extends Base {
  _init() { this._cat = ""; this._q = ""; this._so = "stock"; this._edit = {}; }

  _proposta(p) {
    const opts = (sel) => `<option value="">— não entra no stock —</option>` + this._d.catalogo.slice().sort((a, b) => a.nome.localeCompare(b.nome, "pt"))
      .map((c) => `<option value="${c.id}" ${c.id === sel ? "selected" : ""}>${esc(c.nome)} (${c.unidade})</option>`).join("");
    const ed = (this._edit[p.fatura_id] ||= Object.fromEntries(p.linhas.map((l) => [l.i, { pid: l.pid, qtd: l.qtd, on: !!l.pid }])));
    return `<div class="sec" data-prop="${esc(p.fatura_id)}">
      <h3>Fatura validada: ${esc(p.comerciante || "?")} · ${esc(p.data || "")} · ${eur(p.total)}</h3>
      <div class="nota" style="margin-bottom:8px">A IA ligou os artigos ao stock. Confirma, corrige ou desmarca antes de entrar.</div>
      <table><thead><tr><th></th><th>Artigo do talão</th><th>Produto no stock</th><th class="n">Quantidade</th></tr></thead><tbody>
      ${p.linhas.map((l) => `<tr>
        <td><input type="checkbox" data-on="${l.i}" ${ed[l.i].on ? "checked" : ""}></td>
        <td>${esc(l.descricao)} <span class="nota">${eur(l.total)}</span></td>
        <td><select data-pid="${l.i}">${opts(ed[l.i].pid)}</select></td>
        <td class="n"><input type="number" data-qtd="${l.i}" value="${ed[l.i].qtd}" min="0" step="0.1" style="width:80px"> ${esc(this._prod(ed[l.i].pid)?.unidade || "")}</td>
      </tr>`).join("")}</tbody></table>
      <div style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap">
        <button class="pri" data-aplicar="${esc(p.fatura_id)}">Confirmar entrada em stock</button>
        <button data-rejeitar="${esc(p.fatura_id)}">Não atualizar o stock</button></div></div>`;
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    const d = this._d;
    let body = "";
    if (d) {
      const cats = [...new Set(d.catalogo.map((p) => p.categoria))];
      const q = this._q.toLowerCase();
      const linhas = d.catalogo.filter((p) => {
        const s = d.stock[p.id];
        if (this._so === "stock" && !s && !q) return false;
        if (this._so === "falta" && !(s && s.qtd <= (s.minimo ?? 1))) return false;
        return (!this._cat || p.categoria === this._cat) && (!q || p.nome.toLowerCase().includes(q));
      }).sort((a, b) => a.categoria.localeCompare(b.categoria, "pt") || a.nome.localeCompare(b.nome, "pt"));
      let ultima = "";
      const rows = linhas.map((p) => {
        const s = d.stock[p.id] || { qtd: 0, minimo: 1, habitual: false };
        const cls = s.qtd <= 0 ? "zero" : s.qtd <= (s.minimo ?? 1) ? "baixo" : "";
        const head = p.categoria !== ultima ? `<tr><th colspan="4">${esc(ultima = p.categoria)}</th></tr>` : "";
        return `${head}<tr>
          <td>${esc(p.nome)}</td>
          <td class="n"><span class="qtd ${cls}"><button data-menos="${p.id}" title="Gastei" ${s.qtd <= 0 ? "disabled" : ""}>−</button><b>${num(s.qtd)} ${p.unidade}</b><button data-mais="${p.id}" title="Entrou">+</button></span></td>
          <td class="n nota">mín. <input type="number" data-min="${p.id}" value="${s.minimo ?? 1}" min="0" step="${passo(p.unidade)}" style="width:64px"></td>
          <td class="n"><button class="chip ${s.habitual ? "on" : ""}" data-hab="${p.id}" title="Entra nas sugestões da lista de compras">habitual</button>
            <button class="chip" data-lista="${p.id}" title="Juntar à lista de compras">+ lista</button>
            ${d.stock[p.id] ? `<button class="chip" data-esq="${p.id}" title="Deixar de seguir este produto">${this._esq === p.id ? "Confirmar: tirar do stock" : "✕"}</button>` : ""}</td></tr>`;
      }).join("");
      body = `
        ${(d.propostas || []).map((p) => this._proposta(p)).join("")}
        <div class="bar">
          <select id="so"><option value="stock" ${this._so === "stock" ? "selected" : ""}>O que tenho</option><option value="falta" ${this._so === "falta" ? "selected" : ""}>Em falta ou no mínimo</option><option value="todos" ${this._so === "todos" ? "selected" : ""}>Catálogo completo</option></select>
          <select id="cat"><option value="">Todas as categorias</option>${cats.map((c) => `<option ${c === this._cat ? "selected" : ""}>${esc(c)}</option>`).join("")}</select>
          <input id="q" type="search" placeholder="Procurar produto para adicionar…" value="${esc(this._q)}" style="flex:1 1 200px">
        </div>
        ${rows ? `<table><tbody>${rows}</tbody></table>` : `<div class="msg">${this._so === "stock" ? "Ainda não tens nada em stock. Procura um produto acima e carrega em +, ou confirma a entrada de uma fatura." : "Nada a mostrar."}</div>`}
        <div class="sec"><h3>Produto que não está no catálogo</h3>
          <input id="novo" placeholder="Nome (sem marca)"> <select id="novou"><option>UN</option><option>KG</option><option>L</option></select>
          <select id="novoc">${cats.map((c) => `<option>${esc(c)}</option>`).join("")}</select> <button id="criar">Criar</button></div>
        ${this._iaHtml([["provisionamento", "Para quanto tempo chega?"], ["receitas", "Receitas com o que tenho"]])}`;
    }
    this.shadowRoot.innerHTML = `<style>${CSS}</style><ha-card>
      <div class="bar"><h2>${esc(this._config.title || "Stock")}</h2></div>
      ${this._error ? `<div class="msg err">${esc(this._error)}</div>` : ""}${!d && !this._error ? `<div class="msg">A carregar…</div>` : ""}${body}</ha-card>`;
    if (!d) return;
    const r = this.shadowRoot, on = (sel, ev, fn) => r.querySelectorAll(sel).forEach((el) => el.addEventListener(ev, () => fn(el)));
    on("[data-mais]", "click", (el) => this._ws("stock", { pid: el.dataset.mais, delta: passo(this._prod(el.dataset.mais).unidade) }));
    on("[data-menos]", "click", (el) => this._ws("stock", { pid: el.dataset.menos, delta: -passo(this._prod(el.dataset.menos).unidade) }));
    on("[data-min]", "change", (el) => this._ws("stock", { pid: el.dataset.min, minimo: Number(el.value) }));
    on("[data-hab]", "click", (el) => this._ws("stock", { pid: el.dataset.hab, habitual: !(d.stock[el.dataset.hab] || {}).habitual }));
    on("[data-lista]", "click", (el) => this._ws("lista_add", { pid: el.dataset.lista, qtd: this._prod(el.dataset.lista).qtd_habitual || 1 }));
    on("[data-esq]", "click", (el) => {
      if (this._esq !== el.dataset.esq) { this._esq = el.dataset.esq; this._render(); return; }
      this._esq = null; this._ws("esquecer", { pid: el.dataset.esq });
    });
    r.getElementById("so").addEventListener("change", (e) => { this._so = e.target.value; this._render(); });
    r.getElementById("cat").addEventListener("change", (e) => { this._cat = e.target.value; this._render(); });
    r.getElementById("q").addEventListener("change", (e) => { this._q = e.target.value.trim(); this._render(); });
    r.getElementById("criar").addEventListener("click", () => this._ws("produto", { nome: r.getElementById("novo").value, unidade: r.getElementById("novou").value, categoria: r.getElementById("novoc").value }));
    r.querySelectorAll("[data-prop]").forEach((sec) => {
      const id = sec.dataset.prop, ed = this._edit[id];
      sec.querySelectorAll("[data-on]").forEach((el) => el.addEventListener("change", () => { ed[el.dataset.on].on = el.checked; }));
      sec.querySelectorAll("[data-pid]").forEach((el) => el.addEventListener("change", () => { ed[el.dataset.pid].pid = el.value || null; ed[el.dataset.pid].on = !!el.value; this._render(); }));
      sec.querySelectorAll("[data-qtd]").forEach((el) => el.addEventListener("change", () => { ed[el.dataset.qtd].qtd = Number(el.value); }));
    });
    on("[data-aplicar]", "click", (el) => {
      const id = el.dataset.aplicar, ed = this._edit[id];
      const linhas = Object.entries(ed).filter(([, v]) => v.on && v.pid && v.qtd > 0).map(([i, v]) => ({ i: Number(i), pid: v.pid, qtd: v.qtd }));
      delete this._edit[id];
      this._ws("aplicar", { fatura_id: id, linhas });
    });
    on("[data-rejeitar]", "click", (el) => { delete this._edit[el.dataset.rejeitar]; this._ws("rejeitar", { fatura_id: el.dataset.rejeitar }); });
    this._iaBind();
  }
}

/* ---------- Lista de compras ---------- */
class ListaComprasCard extends Base {
  _render() {
    if (!this.shadowRoot || !this._config) return;
    const d = this._d;
    let body = "";
    if (d) {
      const abertos = d.lista.filter((i) => !i.feito), feitos = d.lista.filter((i) => i.feito);
      const linha = (i) => `<tr class="${i.feito ? "feito" : ""}">
        <td style="width:36px"><input type="checkbox" data-feito="${i.id}" ${i.feito ? "checked" : ""} style="width:20px;height:20px"></td>
        <td>${esc(i.nome)} <span class="nota">${esc(i.categoria || "")}</span></td>
        <td class="n"><span class="qtd"><button data-lm="${i.id}">−</button><b>${num(i.qtd)} ${esc(i.unidade)}</b><button data-lp="${i.id}">+</button></span></td>
        <td class="n"><button data-rem="${i.id}" title="Tirar da lista">✕</button></td></tr>`;
      body = `
        <div class="bar">
          <input id="novo" list="prods" placeholder="Juntar à lista (escreve o produto)…" style="flex:1 1 220px">
          <datalist id="prods">${d.catalogo.map((p) => `<option value="${esc(p.nome)}">`).join("")}</datalist>
          <button class="pri" id="add">Juntar</button>
        </div>
        ${d.sugestoes.length ? `<div class="sec"><h3>Sugestões pelo stock e pelo que compras habitualmente</h3>
          ${d.sugestoes.map((s) => `<button class="chip" data-sug="${s.pid}" data-q="${s.qtd}" title="${esc(s.motivo)}: tens ${num(s.stock)} ${s.unidade}">+ ${esc(s.nome)} · ${num(s.qtd)} ${s.unidade}</button>`).join("")}
          <div><button id="todas">Juntar todas (${d.sugestoes.length})</button></div></div>` : ""}
        ${abertos.length ? `<table><tbody>${abertos.map(linha).join("")}</tbody></table>` : `<div class="msg">A lista está vazia.</div>`}
        ${feitos.length ? `<div class="sec"><h3>Já no carrinho (${feitos.length})</h3><table><tbody>${feitos.map(linha).join("")}</tbody></table>
          <div style="margin-top:8px"><button id="limpar">Limpar os que já comprei</button>
          <span class="nota">O stock atualiza quando confirmares a fatura dessa compra.</span></div></div>` : ""}
        ${this._iaHtml([["compras", "O que devo comprar?"], ["poupancas", "Onde posso poupar?"]])}`;
    }
    this.shadowRoot.innerHTML = `<style>${CSS} tr.feito td { opacity: .55; text-decoration: line-through; }</style><ha-card>
      <div class="bar"><h2>${esc(this._config.title || "Lista de compras")}</h2></div>
      ${this._error ? `<div class="msg err">${esc(this._error)}</div>` : ""}${!d && !this._error ? `<div class="msg">A carregar…</div>` : ""}${body}</ha-card>`;
    if (!d) return;
    const r = this.shadowRoot, on = (sel, ev, fn) => r.querySelectorAll(sel).forEach((el) => el.addEventListener(ev, () => fn(el)));
    const item = (id) => d.lista.find((i) => i.id === id);
    const add = () => {
      const v = r.getElementById("novo").value.trim(); if (!v) return;
      const p = d.catalogo.find((c) => c.nome.toLowerCase() === v.toLowerCase());
      this._ws("lista_add", p ? { pid: p.id, qtd: p.qtd_habitual || 1 } : { nome: v, qtd: 1 });
    };
    r.getElementById("add").addEventListener("click", add);
    r.getElementById("novo").addEventListener("keydown", (e) => { if (e.key === "Enter") add(); });
    on("[data-sug]", "click", (el) => this._ws("lista_add", { pid: el.dataset.sug, qtd: Number(el.dataset.q) }));
    r.getElementById("todas")?.addEventListener("click", async () => { for (const s of d.sugestoes) await this._ws("lista_add", { pid: s.pid, qtd: s.qtd }); });
    on("[data-feito]", "change", (el) => this._ws("lista_update", { item_id: el.dataset.feito, feito: el.checked }));
    on("[data-lp]", "click", (el) => this._ws("lista_update", { item_id: el.dataset.lp, qtd: item(el.dataset.lp).qtd + passo(item(el.dataset.lp).unidade) }));
    on("[data-lm]", "click", (el) => { const i = item(el.dataset.lm), q = i.qtd - passo(i.unidade); q > 0 ? this._ws("lista_update", { item_id: i.id, qtd: q }) : this._ws("lista_remove", { item_id: i.id }); });
    on("[data-rem]", "click", (el) => this._ws("lista_remove", { item_id: el.dataset.rem }));
    r.getElementById("limpar")?.addEventListener("click", () => this._ws("lista_remove", { feitos: true }));
    this._iaBind();
  }
}

/* ---------- Finanças ---------- */
class FinancasCard extends Base {
  _init() { this._mes = null; this._drill = null; this._fat = null; }
  async _load() {
    try {
      this._f = (await this._hass.callWS({ type: "gdrive_media/faturas/list" })).records;
      this._d = await this._hass.callWS({ type: "gdrive_media/despensa/get" });
      this._error = null;
    } catch (e) { this._error = e.message || String(e); }
    this._render();
  }
  _barras(pares, { clicavel, fmt = eur } = {}) {
    const max = Math.max(...pares.map((p) => p[1]), 0.01);
    return `<div class="barras">${pares.map(([k, v, key]) => `
      <div class="bl ${clicavel ? "cl" : ""}" ${clicavel ? `data-drill="${esc(key ?? k)}"` : ""} title="${esc(k)}: ${fmt(v)}">
        <span class="k">${esc(k)}</span><span class="tr"><span class="fill" style="width:${Math.max(1, (v / max) * 100)}%"></span></span><span class="v">${fmt(v)}</span></div>`).join("")}</div>`;
  }
  _relatorio(mes, recs, porCat, total, anterior) {
    const linhas = [`RELATÓRIO DE CUSTOS · ${nomeMes(mes).toUpperCase()}`, "",
      `Total: ${eur(total)} em ${recs.length} fatura(s)` + (anterior != null ? ` · mês anterior: ${eur(anterior)} (${total >= anterior ? "+" : ""}${eur(total - anterior)})` : ""), "", "Por categoria:"];
    porCat.forEach(([k, v]) => linhas.push(`  ${k}: ${eur(v)} (${total ? Math.round((v / total) * 100) : 0} %)`));
    linhas.push("", "Faturas:");
    recs.slice().sort((a, b) => String(a.data_documento).localeCompare(b.data_documento)).forEach((r) =>
      linhas.push(`  ${r.data_documento} · ${r.comerciante} · ${CAT[r.categoria_sugerida] || "Outras"} · ${eur(r.total)}`));
    return linhas.join("\n");
  }
  _render() {
    if (!this.shadowRoot || !this._config) return;
    const f = (this._f || []).filter((r) => r.total != null && r.data_documento);
    let body = "";
    if (this._f) {
      const meses = [...new Set(f.map((r) => r.data_documento.slice(0, 7)))].sort().reverse();
      if (!this._mes || !meses.includes(this._mes)) this._mes = meses[0] || null;
      const soma = (rs) => rs.reduce((s, r) => s + Number(r.total || 0), 0);
      const doMes = f.filter((r) => r.data_documento.startsWith(this._mes || "x"));
      const total = soma(doMes);
      const iAnt = meses.indexOf(this._mes) + 1, ant = meses[iAnt] ? soma(f.filter((r) => r.data_documento.startsWith(meses[iAnt]))) : null;
      const agrupar = (rs, chave, valor = (r) => Number(r.total || 0)) => Object.entries(rs.reduce((o, r) => { const k = chave(r); o[k] = (o[k] || 0) + valor(r); return o; }, {})).sort((a, b) => b[1] - a[1]);
      const porCat = agrupar(doMes, (r) => r.categoria_sugerida || "outras").map(([k, v]) => [CAT[k] || k, v, k]);
      const evol = meses.slice(0, 12).reverse().map((m) => [nomeMes(m), soma(f.filter((r) => r.data_documento.startsWith(m))), m]);
      const linhasMes = doMes.filter((r) => r.tipo_documento === "recibo_compra").flatMap((r) => (r.linhas || []).map((l) => ({ ...l, loja: r.comerciante, data: r.data_documento })));
      const porTipo = agrupar(linhasMes, (l) => l.categoria_produto || "Por ligar ao stock", (l) => Number(l.total || 0));
      const nomeProd = (l) => this._prod(l.pid)?.nome || l.descricao;
      const topProd = agrupar(linhasMes, nomeProd, (l) => Number(l.total || 0)).slice(0, 10);
      const porLoja = agrupar(doMes.filter((r) => r.tipo_documento === "recibo_compra"), (r) => r.comerciante || "?");
      let drill = "";
      if (this._drill) {
        const rs = doMes.filter((r) => (r.categoria_sugerida || "outras") === this._drill);
        drill = `<div class="sec"><h3>${esc(CAT[this._drill] || this._drill)} em ${nomeMes(this._mes)} · ${eur(soma(rs))} <button id="fechar" style="float:right">Fechar</button></h3>
          <table><thead><tr><th>Data</th><th>Comerciante</th><th class="n">IVA</th><th class="n">Total</th></tr></thead><tbody>
          ${rs.map((r) => `<tr class="cl" data-fat="${esc(r.id)}"><td>${esc(r.data_documento)}</td><td>${esc(r.comerciante)}${r.consumo != null ? ` <span class="nota">${num(r.consumo)} ${esc(r.unidade_consumo || "")}</span>` : ""}</td><td class="n">${eur(r.iva)}</td><td class="n">${eur(r.total)}</td></tr>
            ${this._fat === r.id ? `<tr><td colspan="4" style="background:var(--secondary-background-color)">
              ${(r.linhas || []).length ? `<table><tbody>${r.linhas.map((l) => `<tr><td>${esc(l.descricao)}</td><td class="nota">${esc(l.categoria_produto || "")}</td><td class="n">${l.qtd ?? ""} ${esc(l.unidade || "")}</td><td class="n">${eur(l.total)}</td></tr>`).join("")}</tbody></table>` : `<span class="nota">Sem linhas (fatura de serviço).</span>`}
              ${r.drive_url ? `<div style="margin-top:6px"><a href="${esc(r.drive_url)}" target="_blank" rel="noopener">Abrir a fatura na Drive ↗</a></div>` : ""}</td></tr>` : ""}`).join("")}</tbody></table></div>`;
      }
      const delta = ant != null && ant > 0 ? ((total - ant) / ant) * 100 : null;
      body = !meses.length ? `<div class="msg">Ainda não há faturas. Submete uma na vista Faturas ou marca um anexo de email como fatura.</div>` : `
        <div class="tabs">${meses.slice(0, 12).reverse().map((m) => `<button class="tab ${m === this._mes ? "on" : ""}" data-mes="${m}">${nomeMes(m)}</button>`).join("")}</div>
        <div class="kpis">
          <div><span>Total do mês</span><b>${eur(total)}</b></div>
          <div><span>Mês anterior</span><b>${ant != null ? eur(ant) : "—"}</b>${delta != null ? `<em>${delta >= 0 ? "▲" : "▼"} ${Math.abs(delta).toFixed(0)} %</em>` : ""}</div>
          <div><span>Faturas</span><b>${doMes.length}</b></div>
          <div><span>Média por fatura</span><b>${doMes.length ? eur(total / doMes.length) : "—"}</b></div>
        </div>
        <div class="sec"><h3>Despesas por categoria <span class="nota">(toca numa barra para ver as faturas)</span></h3>${this._barras(porCat, { clicavel: true })}</div>
        ${drill}
        ${evol.length > 1 ? `<div class="sec"><h3>Total por mês</h3>${this._barras(evol)}</div>` : ""}
        ${linhasMes.length ? `<div class="sec"><h3>Supermercado em ${nomeMes(this._mes)}: por tipo de produto</h3>${this._barras(porTipo)}</div>
          <div class="sec"><h3>Supermercado: 10 produtos em que mais gastaste</h3>${this._barras(topProd)}</div>
          ${porLoja.length > 1 ? `<div class="sec"><h3>Supermercado: por loja</h3>${this._barras(porLoja)}</div>` : ""}` : ""}
        <div class="sec"><h3>Relatório mensal</h3>
          <button id="rel">${this._rel ? "Esconder relatório" : "Gerar relatório de custos"}</button> ${this._rel ? `<button id="copiar">Copiar</button> <button id="imprimir">Imprimir</button>` : ""}
          ${this._rel ? `<pre class="ia" id="reltxt">${esc(this._relatorio(this._mes, doMes, porCat, total, ant))}</pre>` : ""}</div>
        ${this._iaHtml([["poupancas", "Onde posso poupar?"], ["provisionamento", "Previsão de reposição"]])}`;
    }
    this.shadowRoot.innerHTML = `<style>${CSS}
      .tabs { display: flex; gap: 4px; padding: 8px 12px 0; border-bottom: 1px solid var(--divider-color); overflow-x: auto; }
      .tab { border: 0; border-bottom: 3px solid transparent; border-radius: 0; color: var(--secondary-text-color); white-space: nowrap; padding: 8px 12px; }
      .tab.on { color: var(--primary-color); border-bottom-color: var(--primary-color); font-weight: 500; }
      .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 0; border-bottom: 1px solid var(--divider-color); }
      .kpis div { padding: 14px 16px; } .kpis span { display: block; font-size: .85em; color: var(--secondary-text-color); }
      .kpis b { font-size: 1.5em; font-weight: 500; font-variant-numeric: tabular-nums; } .kpis em { font-style: normal; font-size: .85em; margin-left: 8px; color: var(--secondary-text-color); }
      .bl { display: grid; grid-template-columns: minmax(110px, 26%) 1fr 96px; gap: 10px; align-items: center; padding: 4px 0; }
      .bl.cl, tr.cl { cursor: pointer; } .bl.cl:hover .fill { opacity: .8; } tr.cl:hover td { background: var(--secondary-background-color); }
      .k { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } .v { text-align: right; font-variant-numeric: tabular-nums; }
      .tr { height: 14px; display: block; } .fill { display: block; height: 100%; min-width: 2px; background: var(--primary-color); border-radius: 0 4px 4px 0; }
      @media print { .tabs, button, .bar { display: none !important; } }
    </style><ha-card>
      <div class="bar"><h2>${esc(this._config.title || "Finanças")}</h2></div>
      ${this._error ? `<div class="msg err">${esc(this._error)}</div>` : ""}${!this._f && !this._error ? `<div class="msg">A carregar…</div>` : ""}${body}</ha-card>`;
    const r = this.shadowRoot;
    r.querySelectorAll("[data-mes]").forEach((b) => b.addEventListener("click", () => { this._mes = b.dataset.mes; this._drill = null; this._fat = null; this._render(); }));
    r.querySelectorAll("[data-drill]").forEach((b) => b.addEventListener("click", () => { this._drill = this._drill === b.dataset.drill ? null : b.dataset.drill; this._fat = null; this._render(); }));
    r.querySelectorAll("[data-fat]").forEach((b) => b.addEventListener("click", () => { this._fat = this._fat === b.dataset.fat ? null : b.dataset.fat; this._render(); }));
    r.getElementById("fechar")?.addEventListener("click", () => { this._drill = null; this._render(); });
    r.getElementById("rel")?.addEventListener("click", () => { this._rel = !this._rel; this._render(); });
    r.getElementById("copiar")?.addEventListener("click", () => navigator.clipboard?.writeText(r.getElementById("reltxt").textContent));
    r.getElementById("imprimir")?.addEventListener("click", () => {
      const w = window.open("", "_blank"); if (!w) return;
      w.document.write(`<pre style="font:14px/1.5 system-ui,sans-serif;white-space:pre-wrap">${esc(r.getElementById("reltxt").textContent)}</pre>`); w.document.close(); w.print();
    });
    this._iaBind();
  }
}

customElements.define("despensa-stock-card", DespensaStockCard);
customElements.define("lista-compras-card", ListaComprasCard);
customElements.define("financas-card", FinancasCard);
window.customCards = window.customCards || [];
window.customCards.push(
  { type: "despensa-stock-card", name: "Despensa · stock", description: "Stock da casa por tipo de produto" },
  { type: "lista-compras-card", name: "Lista de compras", description: "Lista de compras com sugestões pelo stock" },
  { type: "financas-card", name: "Finanças", description: "Despesas por mês e categoria, a partir das faturas" },
);
