(() => {
  "use strict";
  const cfg = window.AQUARAPPEL_CONFIG;
  const sb = window.supabase.createClient(cfg.SUPABASE_URL, cfg.SUPABASE_ANON_KEY);
  const $ = (id) => document.getElementById(id);
  const eur = (n) => Number(n).toLocaleString("fr-FR", { style: "currency", currency: "EUR" });
  let history = [], attachment = null, rows = [];

  function bubble(role, text) {
    const d = document.createElement("div");
    d.className = "chat-msg " + role;
    d.textContent = text;
    $("chatLog").appendChild(d);
    $("chatLog").scrollTop = $("chatLog").scrollHeight;
  }

  function monthRange() {
    const [y, m] = $("month").value.split("-").map(Number);
    const last = new Date(y, m, 0).getDate();
    const p = (n) => String(n).padStart(2, "0");
    return [`${y}-${p(m)}-01`, `${y}-${p(m)}-${p(last)}`];
  }

  async function refresh() {
    const [from, to] = monthRange();
    const { data, error } = await sb.from("transactions").select("*")
      .gte("date", from).lte("date", to).order("date", { ascending: false });
    if (error) return bubble("assistant", "Erreur : " + error.message);
    rows = data;
    let rec = 0, dep = 0;
    $("rows").replaceChildren(...data.map((t) => {
      const amt = Number(t.amount);
      t.kind === "recette" ? (rec += amt) : (dep += amt);
      const tr = document.createElement("tr");
      [t.date, t.label, t.category].forEach((v) => { const td = document.createElement("td"); td.textContent = v; tr.appendChild(td); });
      const td = document.createElement("td");
      td.className = "num " + t.kind;
      td.textContent = (t.kind === "recette" ? "+" : "−") + eur(amt);
      tr.appendChild(td);
      return tr;
    }));
    $("kRec").textContent = eur(rec);
    $("kDep").textContent = eur(dep);
    $("kRes").textContent = eur(rec - dep);
  }

  function toBase64(file) {
    return new Promise((res, rej) => {
      const r = new FileReader();
      r.onload = () => res(String(r.result).split(",")[1]);
      r.onerror = rej;
      r.readAsDataURL(file);
    });
  }

  $("attachBtn").onclick = () => $("fileInput").click();
  $("fileInput").onchange = async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    if (f.size > 8 * 1024 * 1024) return bubble("assistant", "Fichier trop gros (8 Mo max).");
    attachment = { mimeType: f.type, data: await toBase64(f), name: f.name };
    $("attachInfo").hidden = false;
    $("attachInfo").textContent = "Pièce jointe : " + f.name;
  };

  $("chatForm").onsubmit = async (e) => {
    e.preventDefault();
    const message = $("chatInput").value.trim();
    if (!message && !attachment) return;
    bubble("user", message || "📎 " + attachment.name);
    $("chatInput").value = "";
    const image = attachment && { mimeType: attachment.mimeType, data: attachment.data };
    attachment = null; $("fileInput").value = ""; $("attachInfo").hidden = true;
    const { data, error } = await sb.functions.invoke("compta-agent", { body: { message, image, history: history.slice(-20) } });
    if (error || data?.error) return bubble("assistant", "Erreur : " + (data?.error || error.message));
    history.push({ role: "user", text: message }, { role: "assistant", text: data.reply });
    bubble("assistant", data.reply);
    if (data.actionsPerformed?.length) refresh();
  };

  $("exportBtn").onclick = () => {
    const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const csv = ["date;libelle;type;montant_ttc;tva;categorie;contrepartie",
      ...rows.map((t) => [t.date, q(t.label), t.kind, t.amount, t.vat_amount, q(t.category), q(t.counterparty)].join(";"))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob(["﻿" + csv], { type: "text/csv" }));
    a.download = `compta-${$("month").value}.csv`;
    a.click();
  };

  $("month").onchange = refresh;

  (async () => {
    const { data } = await sb.auth.getSession();
    if (!data.session) { $("authNeeded").hidden = false; return; }
    $("app").hidden = false;
    $("month").value = new Date().toISOString().slice(0, 7);
    bubble("assistant", "Salut ! Dis-moi tes recettes et dépenses, ou envoie-moi une photo de facture : je m'occupe de l'enregistrer et de la classer.");
    refresh();
  })();
})();
