const fmtDate = (iso) => {
  if (!iso) return "";
  const d = new Date(iso);
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  return sameDay
    ? d.toLocaleTimeString("pt-PT", { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString("pt-PT", { day: "2-digit", month: "2-digit", year: d.getFullYear() === now.getFullYear() ? undefined : "2-digit" });
};

const fmtFull = (iso) => (iso ? new Date(iso).toLocaleString("pt-PT", { dateStyle: "full", timeStyle: "short" }) : "");

const fmtSize = (n) => {
  if (!n) return "";
  const u = ["B", "KB", "MB", "GB"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${i ? n.toFixed(1).replace(".", ",") : n} ${u[i]}`;
};

const senderName = (from) => {
  const m = /^\s*"?([^"<]*?)"?\s*<([^>]+)>/.exec(from || "");
  return m ? (m[1] || m[2]) : (from || "");
};

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const BASE_CSS = `
  :host { display: block; }
  ha-card { overflow: hidden; }
  .bar { display: flex; gap: 8px; align-items: center; padding: 12px 16px; border-bottom: 1px solid var(--divider-color); flex-wrap: wrap; }
  .bar h2 { margin: 0; font-size: 1.1em; font-weight: 500; flex: 1 1 auto; }
  input, select { font: inherit; color: var(--primary-text-color); background: var(--card-background-color); border: 1px solid var(--divider-color); border-radius: 8px; padding: 6px 10px; }
  input { min-width: 180px; flex: 1 1 220px; }
  button { font: inherit; cursor: pointer; border: 1px solid var(--divider-color); background: none; color: var(--primary-color); border-radius: 8px; padding: 6px 12px; }
  button:disabled { opacity: .4; cursor: default; }
  .msg { padding: 24px 16px; color: var(--secondary-text-color); }
  .err { color: var(--error-color); }
`;

class GmailListCard extends HTMLElement {
  setConfig(config) {
    this._config = { title: "Email", label: "INBOX", limit: 25, message_path: "/apple-home/email-ver", ...config };
    this._tokens = [null];
    this._page = 0;
    this._query = "";
    this._label = this._config.label;
    this._sel = new Set();
    this._confirm = false;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) { this._loadLabels(); this._load(); }
  }

  connectedCallback() { if (this._hass && this._messages) this._load(); }

  getCardSize() { return 10; }
  getGridOptions() { return { columns: "full", rows: "auto" }; }

  async _loadLabels() {
    try {
      const labels = await this._hass.callWS({ type: "gdrive_media/gmail/labels" });
      const order = ["INBOX", "STARRED", "IMPORTANT", "SENT", "DRAFT", "SPAM", "TRASH"];
      const names = { INBOX: "Caixa de entrada", STARRED: "Com estrela", IMPORTANT: "Importante", SENT: "Enviados", DRAFT: "Rascunhos", SPAM: "Spam", TRASH: "Lixo", "": "Todo o correio" };
      const system = order.filter((id) => labels.some((l) => l.id === id)).map((id) => ({ id, name: names[id] }));
      const user = labels.filter((l) => l.type === "user").sort((a, b) => a.name.localeCompare(b.name));
      this._labels = [...system, { id: "", name: names[""] }, ...user];
      this._render();
    } catch (e) { /* labels are optional */ }
  }

  async _load() {
    this._loading = true; this._error = null; this._render();
    try {
      const res = await this._hass.callWS({
        type: "gdrive_media/gmail/list",
        label: this._label || null,
        query: this._query || null,
        page_token: this._tokens[this._page],
        limit: this._config.limit,
      });
      this._messages = res.messages;
      this._sel = new Set();
      this._confirm = false;
      this._tokens[this._page + 1] = res.next_page_token || undefined;
    } catch (e) {
      this._error = e.code === "reauth_required" ? "Falta autorizar o Gmail: Definições → Dispositivos e serviços → Google Drive Media → Reautenticar." : (e.message || String(e));
    }
    this._loading = false; this._render();
  }

  async _bulk(restore) {
    if (!restore && !this._confirm) { this._confirm = true; this._render(); return; }
    const ids = [...this._sel];
    this._busy = true; this._render();
    try {
      const res = await this._hass.callWS({ type: "gdrive_media/gmail/trash", message_ids: ids, restore });
      if (res.failed.length) this._error = `${res.failed.length} email(s) não foram ${restore ? "restaurados" : "eliminados"}.`;
    } catch (e) { this._error = e.message || String(e); }
    this._busy = false; this._confirm = false;
    await this._load();
  }

  _open(id) {
    const path = `${this._config.message_path}?id=${encodeURIComponent(id)}`;
    history.pushState(null, "", path);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    const rows = (this._messages || []).map((m) => `
      <tr data-id="${esc(m.id)}" class="${m.unread ? "unread" : ""}">
        <td class="chk"><input type="checkbox" data-sel="${esc(m.id)}" ${this._sel.has(m.id) ? "checked" : ""}></td>
        <td class="from" title="${esc(m.from)}">${esc(senderName(m.from))}</td>
        <td class="subj"><span class="s">${esc(m.subject || "(sem assunto)")}</span><span class="snip"> — ${esc(m.snippet)}</span></td>
        <td class="att">${m.attachments ? "📎" : ""}</td>
        <td class="date" title="${esc(fmtFull(m.date))}">${esc(fmtDate(m.date))}</td>
      </tr>`).join("");
    const labelOptions = (this._labels || [{ id: this._label, name: "Caixa de entrada" }])
      .map((l) => `<option value="${esc(l.id)}" ${l.id === (this._label || "") ? "selected" : ""}>${esc(l.name)}</option>`).join("");
    this.shadowRoot.innerHTML = `
      <style>${BASE_CSS}
        table { width: 100%; border-collapse: collapse; table-layout: fixed; }
        th { text-align: left; font-weight: 500; font-size: .85em; color: var(--secondary-text-color); padding: 8px 12px; border-bottom: 1px solid var(--divider-color); }
        td { padding: 10px 12px; border-bottom: 1px solid var(--divider-color); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        tr[data-id] { cursor: pointer; }
        tr[data-id]:hover td { background: var(--secondary-background-color); }
        tr.unread td { font-weight: 600; }
        .chk { width: 36px; text-align: center; padding-right: 0; } .chk input { min-width: 0; width: 16px; height: 16px; cursor: pointer; }
        .actions { display: flex; gap: 8px; align-items: center; padding: 8px 16px; border-bottom: 1px solid var(--divider-color); background: var(--secondary-background-color); }
        .danger { color: var(--error-color); border-color: var(--error-color); }
        .from { width: 24%; } .att { width: 32px; text-align: center; } .date { width: 90px; text-align: right; color: var(--secondary-text-color); }
        .snip { color: var(--secondary-text-color); font-weight: 400; }
        .pager { display: flex; justify-content: flex-end; gap: 8px; padding: 10px 16px; }
        @media (max-width: 600px) { .from { width: 34%; } .snip { display: none; } }
      </style>
      <ha-card>
        <div class="bar">
          <h2>${esc(this._config.title)}</h2>
          <select id="label">${labelOptions}</select>
          <input id="q" type="search" placeholder="Pesquisar (ex.: from:edp has:attachment)" value="${esc(this._query)}">
          <button id="refresh" title="Atualizar">↻</button>
        </div>
        ${this._sel.size ? `<div class="actions">
          <span>${this._sel.size} selecionado(s)</span><span style="flex:1"></span>
          ${this._label === "TRASH"
            ? `<button id="restore" ${this._busy ? "disabled" : ""}>Restaurar</button>`
            : `<button id="del" class="danger" ${this._busy ? "disabled" : ""}>${this._confirm ? `Confirmar: enviar ${this._sel.size} para o Lixo` : "Eliminar selecionados"}</button>`}
          <button id="clear">Cancelar</button></div>` : ""}
        ${this._error ? `<div class="msg err">${esc(this._error)}</div>` : ""}
        ${this._loading && !this._messages ? `<div class="msg">A carregar…</div>` : ""}
        ${this._messages && !this._messages.length && !this._loading ? `<div class="msg">Sem emails.</div>` : ""}
        ${this._messages && this._messages.length ? `
          <table>
            <thead><tr><th class="chk"><input type="checkbox" id="all" ${this._messages.length && this._sel.size === this._messages.length ? "checked" : ""}></th><th class="from">De</th><th>Assunto</th><th class="att"></th><th class="date">Data</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>` : ""}
        <div class="pager">
          <button id="prev" ${this._page === 0 || this._loading ? "disabled" : ""}>‹ Anteriores</button>
          <button id="next" ${!this._tokens[this._page + 1] || this._loading ? "disabled" : ""}>Seguintes ›</button>
        </div>
      </ha-card>`;
    const root = this.shadowRoot;
    root.querySelectorAll("tr[data-id]").forEach((tr) => tr.addEventListener("click", (e) => { if (!e.target.closest(".chk")) this._open(tr.dataset.id); }));
    root.querySelectorAll("input[data-sel]").forEach((cb) => cb.addEventListener("change", (e) => {
      e.stopPropagation();
      if (cb.checked) this._sel.add(cb.dataset.sel); else this._sel.delete(cb.dataset.sel);
      this._confirm = false; this._render();
    }));
    root.getElementById("all")?.addEventListener("change", (e) => {
      this._sel = e.target.checked ? new Set(this._messages.map((m) => m.id)) : new Set();
      this._confirm = false; this._render();
    });
    root.getElementById("del")?.addEventListener("click", () => this._bulk(false));
    root.getElementById("restore")?.addEventListener("click", () => this._bulk(true));
    root.getElementById("clear")?.addEventListener("click", () => { this._sel = new Set(); this._confirm = false; this._render(); });
    root.getElementById("label").addEventListener("change", (e) => { this._label = e.target.value; this._reset(); });
    root.getElementById("q").addEventListener("keydown", (e) => { if (e.key === "Enter") { this._query = e.target.value.trim(); this._reset(); } });
    root.getElementById("refresh").addEventListener("click", () => this._load());
    root.getElementById("prev").addEventListener("click", () => { this._page--; this._load(); });
    root.getElementById("next").addEventListener("click", () => { this._page++; this._load(); });
  }

  _reset() { this._tokens = [null]; this._page = 0; this._messages = null; this._load(); }
}

class GmailMessageCard extends HTMLElement {
  setConfig(config) {
    this._config = { list_path: "/apple-home/email", ...config };
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._onLocation = () => this._check();
    this._render();
  }

  connectedCallback() { window.addEventListener("location-changed", this._onLocation); window.addEventListener("popstate", this._onLocation); this._check(); }
  disconnectedCallback() { window.removeEventListener("location-changed", this._onLocation); window.removeEventListener("popstate", this._onLocation); }

  set hass(hass) { const first = !this._hass; this._hass = hass; if (first) this._check(); }
  getCardSize() { return 12; }
  getGridOptions() { return { columns: "full", rows: "auto" }; }

  _check() {
    if (!this._hass) return;
    const id = new URLSearchParams(location.search).get("id");
    if (id && id !== this._id) { this._id = id; this._load(); }
    if (!id) { this._id = null; this._message = null; this._render(); }
  }

  async _load() {
    this._loading = true; this._error = null; this._message = null; this._confirm = false; this._att = {}; this._render();
    try {
      this._message = await this._hass.callWS({ type: "gdrive_media/gmail/get", message_id: this._id });
    } catch (e) {
      this._error = e.code === "reauth_required" ? "Falta autorizar o Gmail: Definições → Dispositivos e serviços → Google Drive Media → Reautenticar." : (e.message || String(e));
    }
    this._loading = false; this._render();
  }

  async _saveAtt(i, fatura) {
    const a = this._message.attachments[i];
    this._att = this._att || {};
    this._att[i] = { busy: fatura ? "fatura" : "save" };
    this._render();
    try {
      const result = await this._hass.callWS({
        type: "gdrive_media/gmail/save_attachment",
        message_id: this._id, attachment_id: a.attachment_id, filename: a.filename, mime_type: a.mime_type, fatura,
      });
      this._att[i] = { result };
    } catch (e) { this._att[i] = { error: e.message || String(e) }; }
    this._render();
  }

  async _trash(restore) {
    if (!restore && !this._confirm) { this._confirm = true; this._render(); return; }
    this._busy = true; this._render();
    try {
      const res = await this._hass.callWS({ type: "gdrive_media/gmail/trash", message_ids: [this._id], restore });
      if (res.failed.length) throw new Error(restore ? "Não foi possível restaurar." : "Não foi possível eliminar.");
      this._busy = false; this._confirm = false;
      if (restore) { await this._load(); } else { this._id = null; this._back(); }
    } catch (e) { this._busy = false; this._confirm = false; this._error = e.message || String(e); this._render(); }
  }

  _back() {
    history.pushState(null, "", this._config.list_path);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    const m = this._message;
    let body = "";
    if (m) {
      const st = this._att || {};
      const atts = m.attachments.map((a, i) => {
        const s = st[i] || {};
        const res = s.result
          ? (s.result.fatura
              ? `<span class="ok">${s.result.fatura.duplicado ? "Já registada" : "Fatura registada"}: ${esc(s.result.fatura.comerciante || a.filename)}${s.result.fatura.total != null ? ` · ${Number(s.result.fatura.total).toFixed(2)} €` : ""} · ${esc(s.result.fatura.drive_pasta || "")}${s.result.fatura.estado === "rever" ? " · <b>rever</b>" : ""}</span>`
              : `<span class="ok">Guardado em ${esc(s.result.anexo.drive_pasta)}</span>`)
          : s.error ? `<span class="err">${esc(s.error)}</span>` : "";
        return `
        <div class="attrow">
          <a class="att" href="${esc(a.url)}" target="_blank" rel="noopener">
            <span class="ico">${a.mime_type.startsWith("image/") ? "🖼️" : a.mime_type === "application/pdf" ? "📄" : "📎"}</span>
            <span class="nm">${esc(a.filename)}</span><span class="sz">${esc(fmtSize(a.size))}</span>
          </a>
          <button data-save="${i}" ${s.busy ? "disabled" : ""}>Guardar na Drive</button>
          <button data-fatura="${i}" ${s.busy ? "disabled" : ""}>${s.busy === "fatura" ? "A ler fatura…" : "É fatura"}</button>
          ${s.busy === "save" ? "<span>A guardar…</span>" : ""} ${res}
        </div>`;
      }).join("");
      body = `
        <div class="head">
          <h2>${esc(m.subject || "(sem assunto)")}</h2>
          <div class="meta"><b>De:</b> ${esc(m.from)}</div>
          <div class="meta"><b>Para:</b> ${esc(m.to)}${m.cc ? ` · <b>Cc:</b> ${esc(m.cc)}` : ""}</div>
          <div class="meta"><b>Data:</b> ${esc(fmtFull(m.date))}</div>
        </div>
        ${m.attachments.length ? `<div class="atts"><div class="lbl">Anexos (${m.attachments.length})</div>${atts}</div>` : ""}
        <iframe id="body" sandbox="allow-same-origin allow-popups allow-popups-to-escape-sandbox" referrerpolicy="no-referrer"></iframe>`;
    }
    this.shadowRoot.innerHTML = `
      <style>${BASE_CSS}
        .head { padding: 16px; border-bottom: 1px solid var(--divider-color); }
        .head h2 { margin: 0 0 8px; font-size: 1.25em; font-weight: 500; }
        .meta { color: var(--secondary-text-color); font-size: .9em; line-height: 1.6; word-break: break-word; }
        .meta b { color: var(--primary-text-color); font-weight: 500; }
        .atts { padding: 12px 16px; border-bottom: 1px solid var(--divider-color); display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
        .atts .lbl { width: 100%; font-size: .85em; color: var(--secondary-text-color); }
        a.att { display: inline-flex; gap: 8px; align-items: center; padding: 6px 10px; border: 1px solid var(--divider-color); border-radius: 8px; color: var(--primary-text-color); text-decoration: none; max-width: 100%; }
        a.att:hover { border-color: var(--primary-color); }
        .attrow { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; width: 100%; }
        .ok { color: var(--success-color, #2e7d32); font-size: .9em; } .err { color: var(--error-color); font-size: .9em; }
        a.att .nm { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 320px; }
        a.att .sz { color: var(--secondary-text-color); font-size: .85em; }
        .danger { color: var(--error-color); border-color: var(--error-color); }
        iframe { display: block; width: 100%; min-height: 480px; border: 0; background: #fff; }
      </style>
      <ha-card>
        <div class="bar">
          <button id="back">‹ Voltar</button>
          <span style="flex:1"></span>
          ${m ? (m.labels.includes("TRASH")
            ? `<button id="restore" ${this._busy ? "disabled" : ""}>Restaurar</button>`
            : `<button id="del" class="danger" ${this._busy ? "disabled" : ""}>${this._confirm ? "Confirmar: enviar para o Lixo" : "Eliminar"}</button>`) : ""}
          ${m ? `<a href="${esc(m.gmail_url)}" target="_blank" rel="noopener"><button>Abrir no Gmail</button></a>` : ""}
        </div>
        ${!this._id ? `<div class="msg">Escolhe um email na lista.</div>` : ""}
        ${this._loading ? `<div class="msg">A carregar…</div>` : ""}
        ${this._error ? `<div class="msg err">${esc(this._error)}</div>` : ""}
        ${body}
      </ha-card>`;
    this.shadowRoot.getElementById("back").addEventListener("click", () => this._back());
    this.shadowRoot.querySelectorAll("button[data-save]").forEach((b) => b.addEventListener("click", () => this._saveAtt(Number(b.dataset.save), false)));
    this.shadowRoot.querySelectorAll("button[data-fatura]").forEach((b) => b.addEventListener("click", () => this._saveAtt(Number(b.dataset.fatura), true)));
    this.shadowRoot.getElementById("del")?.addEventListener("click", () => this._trash(false));
    this.shadowRoot.getElementById("restore")?.addEventListener("click", () => this._trash(true));
    const frame = this.shadowRoot.getElementById("body");
    if (frame && m) {
      const content = m.html
        ? m.html
        : `<pre style="white-space:pre-wrap;font:14px/1.5 system-ui,sans-serif;margin:0">${esc(m.text || m.snippet || "")}</pre>`;
      frame.srcdoc = `<!doctype html><html><head><meta charset="utf-8"><base target="_blank"><style>body{margin:16px;font:14px/1.5 system-ui,sans-serif;color:#202124;word-break:break-word}img{max-width:100%;height:auto}</style></head><body>${content}</body></html>`;
      frame.addEventListener("load", () => {
        try { frame.style.height = `${Math.max(480, frame.contentDocument.documentElement.scrollHeight + 24)}px`; } catch (e) { /* cross-origin sandbox */ }
      });
    }
  }
}

customElements.define("gmail-list-card", GmailListCard);
customElements.define("gmail-message-card", GmailMessageCard);
window.customCards = window.customCards || [];
window.customCards.push(
  { type: "gmail-list-card", name: "Gmail · lista", description: "Lista de emails do Gmail (Google Drive Media)" },
  { type: "gmail-message-card", name: "Gmail · email", description: "Email aberto com anexos (Google Drive Media)" },
);

const CAT_NAMES = {
  eletricidade: "Eletricidade", agua: "Água", gas: "Gás", internet: "Internet", telecomunicacoes: "Telecomunicações",
  seguros: "Seguros", condominio: "Condomínio", alimentacao: "Alimentação", casa: "Casa", transporte: "Transporte",
  saude: "Saúde", outras: "Outras", "por-classificar": "Por classificar",
};
const eur = (n) => (n == null ? "" : `${Number(n).toLocaleString("pt-PT", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} €`);

class FaturasCard extends HTMLElement {
  setConfig(config) {
    this._config = { title: "Faturas", ...config };
    this._mes = "";
    this._cat = "";
    this._soRever = false;
    this._open = null;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._render();
  }

  set hass(hass) { const first = !this._hass; this._hass = hass; if (first) this._load(); }
  connectedCallback() { if (this._hass && this._records) this._load(); }
  getCardSize() { return 10; }
  getGridOptions() { return { columns: "full", rows: "auto" }; }

  async _load() {
    try {
      const res = await this._hass.callWS({ type: "gdrive_media/faturas/list" });
      this._records = res.records;
      this._error = null;
    } catch (e) { this._error = e.message || String(e); }
    this._render();
  }

  async _upload(files) {
    this._uploading = { total: files.length, done: 0, results: [] };
    this._render();
    for (const file of files) {
      const form = new FormData();
      form.append("file", file, file.name);
      try {
        const resp = await this._hass.fetchWithAuth("/api/gdrive_media/faturas/upload", { method: "POST", body: form });
        const data = await resp.json();
        this._uploading.results.push(resp.ok ? data : { erro: data.message || resp.statusText, ficheiro_original: file.name });
      } catch (e) { this._uploading.results.push({ erro: String(e), ficheiro_original: file.name }); }
      this._uploading.done++;
      this._render();
    }
    await this._load();
  }

  async _update(id, changes) {
    await this._hass.callWS({ type: "gdrive_media/faturas/update", record_id: id, ...changes });
    await this._load();
  }

  async _delete(id) {
    if (this._confirmDel !== id) { this._confirmDel = id; this._render(); return; }
    this._confirmDel = null;
    await this._hass.callWS({ type: "gdrive_media/faturas/delete", record_id: id });
    this._open = null;
    await this._load();
  }

  _filtered() {
    return (this._records || []).filter((r) =>
      (!this._mes || String(r.data_documento || r.criado || "").startsWith(this._mes)) &&
      (!this._cat || (r.categoria_sugerida || "por-classificar") === this._cat) &&
      (!this._soRever || r.estado === "rever"));
  }

  _detail(r) {
    const linhas = (r.linhas || []).map((l) => `<tr><td>${esc(l.descricao)}</td><td class="n">${l.qtd ?? ""} ${esc(l.unidade || "")}</td><td class="n">${eur(l.preco_unit)}</td><td class="n">${l.desconto ? "-" + eur(l.desconto) : ""}</td><td class="n">${eur(l.total)}</td></tr>`).join("");
    const iva = (r.taxas_iva || []).map((t) => `${t.taxa}%: ${eur(t.valor)} (base ${eur(t.base)})`).join(" · ");
    const cats = Object.keys(CAT_NAMES).filter((c) => c !== "por-classificar").map((c) => `<option value="${c}" ${c === r.categoria_sugerida ? "selected" : ""}>${CAT_NAMES[c]}</option>`).join("");
    return `<tr class="detail"><td colspan="7">
      <div class="dgrid">
        <div><b>Comerciante</b> ${esc(r.comerciante || "—")}</div>
        <div><b>NIF</b> ${esc(r.nif_emitente || "—")}</div>
        <div><b>N.º</b> ${esc(r.numero_documento || "—")}</div>
        <div><b>ATCUD</b> ${esc(r.atcud || "—")}</div>
        <div><b>Data</b> ${esc(r.data_documento || "—")}${r.data_vencimento ? ` · <b>Vence</b> ${esc(r.data_vencimento)}` : ""}</div>
        <div><b>IVA</b> ${eur(r.iva) || "—"}${iva ? ` <small>(${esc(iva)})</small>` : ""}</div>
        ${r.periodo_inicio || r.consumo != null ? `<div><b>Período</b> ${esc(r.periodo_inicio || "?")} → ${esc(r.periodo_fim || "?")}${r.consumo != null ? ` · <b>Consumo</b> ${r.consumo} ${esc(r.unidade_consumo || "")}` : ""}</div>` : ""}
        <div><b>Confiança</b> ${r.confianca != null ? Math.round(r.confianca * 100) + "%" : "—"} · <b>Origem</b> ${esc(r.origem)}</div>
      </div>
      ${(r.problemas || []).length ? `<div class="warn">⚠ ${r.problemas.map(esc).join(" · ")}</div>` : ""}
      ${linhas ? `<table class="lines"><thead><tr><th>Artigo</th><th class="n">Qtd</th><th class="n">Preço</th><th class="n">Desc.</th><th class="n">Total</th></tr></thead><tbody>${linhas}</tbody></table>` : ""}
      <div class="dact">
        ${r.drive_url ? `<a href="${esc(r.drive_url)}" target="_blank" rel="noopener"><button>Abrir na Drive</button></a>` : ""}
        <select data-cat="${esc(r.id)}">${cats}</select>
        ${r.estado === "rever" ? `<button data-ok="${esc(r.id)}">Marcar como revista</button>` : `<button data-rever="${esc(r.id)}">Marcar para rever</button>`}
        <button class="danger" data-delrec="${esc(r.id)}">${this._confirmDel === r.id ? "Confirmar: remover registo" : "Remover registo"}</button>
        <small>Remover só apaga o registo; o ficheiro fica na Drive (${esc(r.drive_pasta || "")}).</small>
      </div>
    </td></tr>`;
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    const all = this._records || [];
    const meses = [...new Set(all.map((r) => String(r.data_documento || r.criado || "").slice(0, 7)).filter(Boolean))].sort().reverse();
    const rows = this._filtered();
    const total = rows.reduce((s, r) => s + (Number(r.total) || 0), 0);
    const porCat = {};
    rows.forEach((r) => { const c = r.categoria_sugerida || "por-classificar"; porCat[c] = (porCat[c] || 0) + (Number(r.total) || 0); });
    const chips = Object.entries(porCat).sort((a, b) => b[1] - a[1]).map(([c, v]) => `<span class="chip">${esc(CAT_NAMES[c] || c)} <b>${eur(v)}</b></span>`).join("");
    const up = this._uploading;
    const upHtml = up ? `<div class="up">${up.done < up.total ? `A processar ${up.done + 1} de ${up.total}…` : "Concluído."}
      ${up.results.map((r) => r.erro ? `<div class="err">${esc(r.ficheiro_original)}: ${esc(r.erro)}</div>`
        : `<div class="ok">${esc(r.ficheiro_original)} → ${r.duplicado ? "já registada" : "registada"}: ${esc(r.comerciante || "?")} ${eur(r.total)} · ${esc(r.drive_pasta || "")}${r.estado === "rever" ? " · <b>rever</b>" : ""}</div>`).join("")}</div>` : "";
    const body = rows.map((r) => `
      <tr data-id="${esc(r.id)}" class="${r.estado === "rever" ? "rever" : ""}">
        <td>${esc(r.data_documento || "—")}</td>
        <td class="nm">${esc(r.comerciante || r.ficheiro_original || "—")}</td>
        <td>${esc(CAT_NAMES[r.categoria_sugerida] || CAT_NAMES["por-classificar"])}</td>
        <td class="n">${eur(r.total)}</td>
        <td class="n">${eur(r.iva)}</td>
        <td>${r.estado === "rever" ? "⚠ rever" : "✓"}</td>
        <td>${r.drive_url ? `<a href="${esc(r.drive_url)}" target="_blank" rel="noopener" title="Abrir na Drive">↗</a>` : ""}</td>
      </tr>${this._open === r.id ? this._detail(r) : ""}`).join("");
    this.shadowRoot.innerHTML = `
      <style>${BASE_CSS}
        table { width: 100%; border-collapse: collapse; }
        th { text-align: left; font-weight: 500; font-size: .85em; color: var(--secondary-text-color); padding: 8px 12px; border-bottom: 1px solid var(--divider-color); }
        td { padding: 9px 12px; border-bottom: 1px solid var(--divider-color); }
        tr[data-id] { cursor: pointer; } tr[data-id]:hover td { background: var(--secondary-background-color); }
        tr.rever td:nth-child(6) { color: var(--warning-color, #b26a00); font-weight: 500; }
        .n { text-align: right; white-space: nowrap; } .nm { max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .sum { display: flex; gap: 8px; flex-wrap: wrap; padding: 10px 16px; border-bottom: 1px solid var(--divider-color); align-items: center; }
        .chip { border: 1px solid var(--divider-color); border-radius: 999px; padding: 3px 10px; font-size: .85em; }
        .tot { font-size: 1.15em; margin-right: 8px; }
        tr.detail td { background: var(--secondary-background-color); cursor: default; }
        .dgrid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 6px 16px; font-size: .9em; margin-bottom: 8px; }
        .dgrid b { color: var(--secondary-text-color); font-weight: 500; margin-right: 4px; }
        table.lines { margin: 8px 0; } table.lines td, table.lines th { padding: 4px 8px; font-size: .9em; }
        .dact { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 8px; }
        .warn { color: var(--warning-color, #b26a00); margin: 6px 0; font-size: .9em; }
        .danger { color: var(--error-color); border-color: var(--error-color); }
        .up { padding: 10px 16px; border-bottom: 1px solid var(--divider-color); font-size: .9em; }
        .ok { color: var(--success-color, #2e7d32); } .err { color: var(--error-color); }
        label.chk { display: inline-flex; gap: 6px; align-items: center; font-size: .9em; }
        input[type=file] { display: none; }
      </style>
      <ha-card>
        <div class="bar">
          <h2>${esc(this._config.title)}</h2>
          <select id="mes"><option value="">Todos os meses</option>${meses.map((m) => `<option ${m === this._mes ? "selected" : ""}>${m}</option>`).join("")}</select>
          <select id="cat"><option value="">Todas as categorias</option>${Object.entries(CAT_NAMES).map(([k, v]) => `<option value="${k}" ${k === this._cat ? "selected" : ""}>${v}</option>`).join("")}</select>
          <label class="chk"><input type="checkbox" id="rever" ${this._soRever ? "checked" : ""}> Só por rever</label>
          <button id="submit" ${up && up.done < up.total ? "disabled" : ""}>＋ Submeter fatura</button>
          <input type="file" id="file" accept="application/pdf,image/*" multiple>
        </div>
        ${upHtml}
        <div class="sum"><span class="tot"><b>${eur(total)}</b> em ${rows.length} fatura(s)</span>${chips}</div>
        ${this._error ? `<div class="msg err">${esc(this._error)}</div>` : ""}
        ${!this._records && !this._error ? `<div class="msg">A carregar…</div>` : ""}
        ${this._records && !rows.length ? `<div class="msg">Sem faturas. Usa “Submeter fatura” ou “É fatura” num anexo de email.</div>` : ""}
        ${rows.length ? `<table><thead><tr><th>Data</th><th>Comerciante</th><th>Categoria</th><th class="n">Total</th><th class="n">IVA</th><th>Estado</th><th></th></tr></thead><tbody>${body}</tbody></table>` : ""}
      </ha-card>`;
    const root = this.shadowRoot;
    root.getElementById("mes").addEventListener("change", (e) => { this._mes = e.target.value; this._render(); });
    root.getElementById("cat").addEventListener("change", (e) => { this._cat = e.target.value; this._render(); });
    root.getElementById("rever").addEventListener("change", (e) => { this._soRever = e.target.checked; this._render(); });
    root.getElementById("submit").addEventListener("click", () => root.getElementById("file").click());
    root.getElementById("file").addEventListener("change", (e) => { const f = [...e.target.files]; if (f.length) this._upload(f); });
    root.querySelectorAll("tr[data-id]").forEach((tr) => tr.addEventListener("click", (e) => {
      if (e.target.closest("a")) return;
      this._open = this._open === tr.dataset.id ? null : tr.dataset.id; this._confirmDel = null; this._render();
    }));
    root.querySelectorAll("[data-ok]").forEach((b) => b.addEventListener("click", () => this._update(b.dataset.ok, { estado: "ok" })));
    root.querySelectorAll("[data-rever]").forEach((b) => b.addEventListener("click", () => this._update(b.dataset.rever, { estado: "rever" })));
    root.querySelectorAll("[data-delrec]").forEach((b) => b.addEventListener("click", () => this._delete(b.dataset.delrec)));
    root.querySelectorAll("select[data-cat]").forEach((s) => s.addEventListener("change", () => this._update(s.dataset.cat, { categoria_sugerida: s.value })));
  }
}

customElements.define("faturas-card", FaturasCard);
window.customCards.push({ type: "faturas-card", name: "Faturas", description: "Faturas extraídas (Google Drive Media)" });
