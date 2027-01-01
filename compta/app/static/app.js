"use strict";
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const eur = c => (c / 100).toLocaleString("fr-FR", {style: "currency", currency: "EUR"});
const dfr = d => d ? d.split("-").reverse().join("/") : "";
const MOIS = ["janvier","février","mars","avril","mai","juin","juillet","août","septembre","octobre","novembre","décembre"];
let YEAR = new Date().getFullYear();
let ME = null, MONTH = new Date().toISOString().slice(0, 7);

function toast(msg) { const t = $("#toast"); t.textContent = msg; t.className = "show"; setTimeout(() => t.className = "", 3500); }

async function api(path, opts = {}) {
  if (opts.json) { opts.body = JSON.stringify(opts.json); opts.headers = {"Content-Type": "application/json"}; }
  const r = await fetch("/api" + path, {credentials: "same-origin", ...opts});
  if (r.status === 401 && path !== "/login" && path !== "/me") { ME = null; render(); throw new Error("Session expirée"); }
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch {} throw new Error(m); }
  return r.json();
}
const guard = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message); } };

// ---------- Navigation ----------
const PAGES = {dash: ["Tableau de bord", pDash], depot: ["Dépôt", pDepot], mois: ["Mois", pMois], treso: ["Trésorerie", pTreso], urssaf: ["URSSAF", pUrssaf], sante: ["Rentabilité", pSante], tx: ["Banque", pTx], rec: ["Justificatifs", pRec],
  couts: ["Coûts produits", pCouts], rap: ["Rapports", pRap], set: ["Réglages", pSet],
  stockdash: ["Tableau de bord", pStockDash], thresholds: ["Seuils proposés", pThresholds], hub: ["Menu", pHub], stock: ["Suivi des stocks", pStock], reorder: ["À recommander", pReorder], stockset: ["Source et réglages", pStockSet]};
// barre du haut : chaque entrée regroupe des pages (les liens #dash, #mois, #tx… restent valables)
const NAV = [["Accueil", [["dash", "Tableau de bord"], ["mois", "Mois"]]], ["Trésorerie", [["treso", "Trésorerie"]]], ["Rentabilité", [["sante", "Rentabilité"]]],
  ["Dépôt", [["depot", "Envoyer des fichiers"], ["tx", "Banque"], ["rec", "Justificatifs"]]], ["URSSAF", [["urssaf", "URSSAF"]]], ["Réglages", [["set", "Réglages"], ["couts", "Coûts produits"], ["rap", "Rapports"]]]];
const STOCK_NAV = [["Tableau de bord", [["stockdash", "Tableau de bord"]]], ["Suivi", [["stock", "Suivi des stocks"], ["thresholds", "Seuils proposés"]]], ["À recommander", [["reorder", "À recommander"]]], ["Réglages", [["stockset", "Source et réglages"]]]];
const STOCK_PAGES = new Set(["stockdash", "stock", "reorder", "stockset", "thresholds"]);
function page() { if (location.hash === "#rent") location.hash = "#sante"; return location.hash.slice(1) in PAGES ? location.hash.slice(1) : "hub"; }
window.addEventListener("hashchange", render);

async function render() {
  const root = $("#app");
  if (!ME) { try { ME = await api("/me"); } catch { return loginView(root); } }
  const cur = page();
  const nav = STOCK_PAGES.has(cur) ? STOCK_NAV : NAV;
  root.innerHTML = `<header><h1><a href="#hub" style="color:inherit;text-decoration:none">💧 ${esc(ME.company)}</a> · ${STOCK_PAGES.has(cur) ? "Stocks" : cur === "hub" ? "Menu" : "Compta"} <small style="font-weight:400;font-size:.6rem;opacity:.6">v ${esc(ME.version || "?")}</small></h1><button id="out">Quitter</button></header>
    ${cur === "hub" ? "" : `<nav><a href="#hub">⌂ Menu</a>${nav.map(([t, subs]) => `<a href="#${subs[0][0]}" class="${subs.some(x => x[0] === cur) ? "on" : ""}">${t}</a>`).join("")}</nav>`}
    ${(() => { const g = nav.find(([, subs]) => subs.some(x => x[0] === cur)); return g && g[1].length > 1 ? `<div class="subnav">${g[1].map(([k, t]) => `<a href="#${k}" class="${k === cur ? "on" : ""}">${t}</a>`).join("")}</div>` : ""; })()}
    <main id="main">Chargement…</main>`;
  $("#out").onclick = guard(async () => { await api("/logout", {method: "POST"}); ME = null; render(); });
  guard(PAGES[cur][1])($("#main"));
}

function loginView(root) {
  root.innerHTML = `<div class="login"><h2>💧 Compta ZenAquatique</h2><div class="card">
    <label>Email</label><input id="em" type="email" autocomplete="username">
    <label>Mot de passe</label><input id="pw" type="password" autocomplete="current-password">
    <label>Code 2FA (6 chiffres)</label><input id="cd" type="text" inputmode="numeric" pattern="[0-9]*" autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="8" style="letter-spacing:.3em;font-size:1.2rem;color:#000;background:#fff">
    <p><button class="pri" id="go" style="width:100%">Se connecter</button></p></div></div>`;
  const go = guard(async () => {
    await api("/login", {method: "POST", json: {email: $("#em").value, password: $("#pw").value, code: $("#cd").value.replace(/\D/g, "")}});
    ME = null; render();
  });
  $("#go").onclick = go; $("#cd").addEventListener("keydown", e => { if (e.key === "Enter") go(); });
}

const yearPicker = () => `<select id="yp">${[0,1,2,3].map(i => new Date().getFullYear() - i).map(v => `<option ${v === YEAR ? "selected" : ""}>${v}</option>`).join("")}</select>`;
const bindYear = (el, fn) => { const s = el.querySelector("#yp"); if (s) s.onchange = () => { YEAR = +s.value; fn(el); }; };
const monthPicker = (id) => `<input type="month" id="${id}" value="${MONTH}" style="max-width:11rem">`;

// ---------- Graphique (cases à cocher + agrandissement) ----------
const SERIES = [["CA", "#0b6e8a", x => x.ca], ["Charges", "#d97706", x => x.operating_expenses],
  ["Cotisations + impôt", "#7c3aed", x => x.prelevements_total], ["Bénéfice", "#16a34a", x => x.indicative_result],
  ["Marge brute", "#db2777", x => x.gross_margin]];
let SERIES_ON = new Set(JSON.parse(localStorage.getItem("series_on") || '["CA","Charges","Cotisations + impôt","Bénéfice"]'));
const MC = ["jan","fév","mar","avr","mai","juin","juil","août","sep","oct","nov","déc"];
function chartSvg(months, big) {
  const act = SERIES.filter(([n]) => SERIES_ON.has(n));
  const vals = act.flatMap(([, , f]) => months.map(f));
  const hi = Math.max(1, ...vals), lo = Math.min(0, ...vals), H = 150, W = 340, X0 = 22;
  const yy = v => 10 + (hi - v) / (hi - lo) * H, xx = i => X0 + i * (W - X0) / 11;
  const lines = act.map(([, c, f]) => `<polyline fill="none" stroke="${c}" stroke-width="2" points="${months.map((m, i) => xx(i) + "," + yy(f(m))).join(" ")}"/>` +
    months.map((m, i) => `<circle cx="${xx(i)}" cy="${yy(f(m))}" r="2.2" fill="${c}"><title>${MC[i]} : ${eur(f(m))}</title></circle>`).join("")).join("");
  const grid = [0, .25, .5, .75, 1].map(t => { const v = lo + (hi - lo) * t; return `<line x1="${X0}" x2="${W + 10}" y1="${yy(v)}" y2="${yy(v)}" stroke="#e3e9ec"/><text x="${X0 - 3}" y="${yy(v) + 3}" font-size="7" text-anchor="end" fill="#6a7c84">${Math.round(v / 10000) / 10}k</text>`; }).join("");
  const xl = MC.map((n, i) => `<text x="${xx(i)}" y="${H + 24}" font-size="7.5" text-anchor="middle" fill="#6a7c84">${n}</text>`).join("");
  return `<svg viewBox="0 0 ${W + 14} ${H + 30}" width="100%" style="${big ? "max-height:80vh" : "cursor:zoom-in"}" class="${big ? "" : "zoom"}">${grid}${xl}${lines}</svg>`;
}
function chartBlock(months, big) {
  const legend = SERIES.map(([n, c]) => `<label style="display:inline-flex;align-items:center;gap:.3rem;margin:0 .8rem .3rem 0;white-space:nowrap;cursor:pointer">
    <input type="checkbox" data-s="${esc(n)}" ${SERIES_ON.has(n) ? "checked" : ""}><i style="display:inline-block;width:.9rem;height:.28rem;background:${c}"></i>${n}</label>`).join("");
  return chartSvg(months, big) + `<div class="mut" style="font-size:.9rem;margin-top:.4rem">${legend}</div>` + (big ? "" : '<div class="mut" style="font-size:.8rem">Touchez le graphique pour l\'agrandir.</div>');
}
function bindChart(root, months, big) {
  const redraw = () => { root.innerHTML = chartBlock(months, big); bindChart(root, months, big); };
  root.querySelectorAll("[data-s]").forEach(cb => cb.onchange = () => {
    cb.checked ? SERIES_ON.add(cb.dataset.s) : SERIES_ON.delete(cb.dataset.s);
    localStorage.setItem("series_on", JSON.stringify([...SERIES_ON])); redraw(); });
  const z = root.querySelector("svg.zoom"); if (z) z.onclick = () => openModal(months);
}
function openModal(months) {
  const o = document.createElement("div"); o.id = "modal";
  o.innerHTML = `<div class="mbox"><button class="sec mclose">✕ Fermer</button><div id="mch"></div></div>`;
  document.body.appendChild(o);
  const box = o.querySelector("#mch"); box.innerHTML = chartBlock(months, true); bindChart(box, months, true);
  const close = () => { o.remove(); const c = $("#ch"); if (c) { c.innerHTML = chartBlock(months); bindChart(c, months); } };
  o.querySelector(".mclose").onclick = close; o.onclick = e => { if (e.target === o) close(); };
}

// ---------- Tableau de bord ----------
async function pDash(el) {
  const [d, hh] = await Promise.all([api("/dashboard?year=" + YEAR), api("/health?year=" + YEAR).catch(() => ({}))]);
  const m = d.month, y = d.year, ht = hh.total;
  const isCur = YEAR === new Date(d.today).getFullYear(), curM = isCur ? new Date(d.today).getMonth() : 11;
  const chart = chartBlock(y.months.slice(0, curM + 1));
  const rows = y.months.slice(0, curM + 1).map((m, i) => `<tr><td>${MOIS[i]}${m.ca_is_estimate ? " *" : ""}</td><td class="n">${eur(m.ca)}</td><td class="n">${eur(m.operating_expenses)}</td>
    <td class="n">${eur(m.prelevements_total)}</td><td class="n ${m.indicative_result < 0 ? "neg" : "pos"}"><b>${eur(m.indicative_result)}</b></td></tr>`).join("");
  const tot = `<tr><td><b>Total ${YEAR}</b></td><td class="n"><b>${eur(y.ca)}</b></td><td class="n"><b>${eur(y.operating_expenses)}</b></td>
    <td class="n"><b>${eur(y.prelevements_total)}</b></td><td class="n ${y.indicative_result < 0 ? "neg" : "pos"}"><b>${eur(y.indicative_result)}</b></td></tr>`;
  const pct = Math.min(100, y.ca / y.plafond * 100), pt = Math.min(100, y.ca / y.seuil_tva * 100);
  el.innerHTML = `
  ${d.alerts.map(a => `<div class="alert ${a.level}">${esc(a.text)}
     ${a.declare_key ? `<p style="margin:.5rem 0 0"><a class="btn pri" href="https://www.autoentrepreneur.urssaf.fr/" target="_blank" rel="noopener">Déclarer sur autoentrepreneur.urssaf.fr ↗</a>
     <button class="sec" data-dk="${a.declare_key}">Marquer comme déclaré</button></p>` : ""}</div>`).join("")}
  <div class="grid">
    <div class="card kpi"><div class="l">CA ${MOIS[new Date(d.today).getMonth()]}</div><div class="v">${eur(m.ca)}</div><div class="l">${m.shop_orders} commande(s) Shopify</div></div>
    <div class="card kpi"><div class="l">À payer URSSAF + impôt (mois)</div><div class="v">${eur(m.prelevements_total)}</div></div>
    <div class="card kpi"><div class="l">CA ${YEAR}</div><div class="v">${eur(y.ca)}</div></div>
    <div class="card kpi"><div class="l">Marge brute (CA − achats − expédition − emballages)</div><div class="v">${eur(y.gross_margin)}</div><div class="l">${y.ca ? (y.gross_margin / y.ca * 100).toFixed(0) : 0} % du CA</div></div>
    ${ht ? `<div class="card kpi"><div class="l">Résultat réel de l'année (ventes)</div><div class="v ${ht.net_cents < 0 ? "neg" : "pos"}">${eur(ht.net_cents)}</div><div class="l">${ht.net_pct} % du CA · stock vendu, URSSAF et provision d'impôt retirés (comme dans Rentabilité)</div></div>` : ""}
    <div class="card kpi"><div class="l">Résultat de trésorerie (année)</div><div class="v ${y.indicative_result < 0 ? "neg" : "pos"}">${eur(y.indicative_result)}</div><div class="l">stock acheté (pas forcément vendu), sans provision d'impôt : l'argent réellement gagné sur le compte</div></div>
  </div>
  <div class="card"><div class="row"><b>Année</b>${yearPicker()}</div></div>
  <div class="card"><h2>Évolution mois par mois</h2><div id="ch">${chart}</div></div>
  <div class="card"><h2>Résultats de chaque mois</h2><div class="tw"><table><tr><th>Mois</th><th class="n">CA</th><th class="n">Charges</th><th class="n">Cotis. + impôt</th><th class="n">Bénéfice</th></tr>${rows}${tot}</table></div>
    <p class="mut" style="font-size:.85rem">Bénéfice = CA − charges d'exploitation − cotisations URSSAF/CFP/CCI − versement libératoire (indicatif). * CA estimé d'après les versements bancaires.</p></div>
  <div class="card"><h2>Mes démarches</h2><div class="row">
    <a class="btn" href="https://www.autoentrepreneur.urssaf.fr/" target="_blank" rel="noopener">Déclarer / payer l'URSSAF ↗</a>
    <a class="btn" href="https://www.impots.gouv.fr/" target="_blank" rel="noopener">impots.gouv.fr ↗</a>
    <a class="btn" href="https://s1aeuj-nn.myshopify.com/admin" target="_blank" rel="noopener">Shopify ↗</a></div>
    <p class="mut" style="font-size:.85rem">Si tu optes pour le versement libératoire, l'impôt se paie avec les cotisations sur le site de l'URSSAF ; sinon il est calculé avec ta déclaration de revenus (impots.gouv.fr).</p></div>
  <div class="card"><h2>Seuils de l'année</h2>
    <div class="row mut">Plafond micro-BIC ${eur(y.plafond)} — ${pct.toFixed(1)} %</div><div class="bar"><i style="width:${pct}%"></i></div>
    <div class="row mut" style="margin-top:.6rem">Franchise de TVA ${eur(y.seuil_tva)} — ${pt.toFixed(1)} %</div><div class="bar"><i style="width:${pt}%"></i></div></div>`;
  bindChart(el, y.months.slice(0, curM + 1)); bindYear(el, pDash);
  el.querySelectorAll("[data-dk]").forEach(b => b.onclick = guard(async () => {
    await api("/declare", {method: "POST", json: {key: b.dataset.dk}}); toast("Noté"); render(); }));
}

// ---------- Banque ----------
async function pTx(el) {
  el.innerHTML = `<div class="alert info">Pour ajouter un relevé de compte → onglet <a href="#depot"><b>Dépôt</b></a>.</div>
    <div class="card"><div class="row">${monthPicker("tm")}<input id="tq" placeholder="Rechercher…" style="flex:1">
      <label style="margin:0"><input type="checkbox" id="tu"> À classer</label></div><div class="tw" id="tl"></div></div>`;
  const cats = (await api("/dashboard")).categories;
  const load = guard(async () => {
    MONTH = $("#tm").value || MONTH;
    const q = new URLSearchParams({month: $("#tm").value, q: $("#tq").value, only_unclassified: $("#tu").checked});
    if (!$("#tm").value) q.delete("month");
    const rows = await api("/transactions?" + q);
    $("#tl").innerHTML = `<table><tr><th>Date</th><th>Libellé</th><th>Compte</th><th>Catégorie</th><th>Type</th><th class="n">Montant</th><th>PJ</th></tr>` +
      rows.map(t => `<tr><td>${dfr(t.date)}</td><td>${esc(t.label)}</td><td class="mut">${esc((t.account||"").split(" ")[0])}</td>
      <td><input list="cl" value="${esc(t.category)}" data-id="${t.id}" data-f="category" size="16"></td>
      <td><select data-id="${t.id}" data-f="kind">${["recette","depense","payout","ignore","settlement"].map(k => `<option ${k === t.kind ? "selected" : ""}>${k}</option>`).join("")}</select></td>
      <td class="n ${t.amount_cents < 0 ? "neg" : "pos"}">${eur(t.amount_cents)}</td>
      <td>${t.receipts ? '<span class="tag good">✓</span>' : (t.amount_cents < 0 ? '<span class="tag bad">manque</span>' : "")}</td></tr>`).join("") +
      `</table><datalist id="cl">${[...new Set([...cats, "A classer", "Cotisations URSSAF", "Impots", "Versement Shopify", "Versement Stripe", "Versement PayPal", "Virement interne", "Prelevement personnel", "Reinvestissement"])].map(c => `<option>${esc(c)}</option>`).join("")}</datalist>`;
    $("#tl").querySelectorAll("[data-id]").forEach(i => i.onchange = guard(async () => {
      await api("/transactions/" + i.dataset.id, {method: "PATCH", json: {[i.dataset.f]: i.value, learn: i.dataset.f === "category"}});
      toast("Enregistré");
    }));
  });
  $("#tm").onchange = load; $("#tq").oninput = load; $("#tu").onchange = load; load();
}

// ---------- Justificatifs ----------
async function pRec(el) {
  el.innerHTML = `<div class="alert info">Pour ajouter des justificatifs → onglet <a href="#depot"><b>Dépôt</b></a>.</div>
    <div class="card"><h2>Justificatifs</h2><div class="tw" id="rl"></div></div>`;
  const load = guard(async () => {
    const rows = await api("/receipts");
    $("#rl").innerHTML = rows.length ? `<table><tr><th>Date</th><th>Fournisseur</th><th>Catégorie</th><th class="n">Montant</th><th>Banque</th><th></th></tr>` +
      rows.map(r => `<tr><td>${dfr(r.doc_date)}</td><td>${esc(r.supplier)}</td><td>${esc(r.category)}</td>
      <td class="n">${r.amount_cents != null ? eur(r.amount_cents) : "?"}</td>
      <td>${r.tx_id ? `<span class="tag good">${dfr(r.tx_date)} ${esc((r.tx_label || "").slice(0, 25))}</span>` : '<span class="tag bad">non rattaché</span>'}</td>
      <td><a href="/api/receipts/${r.id}/file" target="_blank">Voir</a> · <a href="#" data-e="${r.id}">Corriger</a> · <a href="#" data-d="${r.id}">Suppr.</a></td></tr>`).join("") + "</table>"
      : '<p class="mut">Aucun justificatif.</p>';
    $("#rl").querySelectorAll("[data-d]").forEach(a => a.onclick = guard(async e => { e.preventDefault();
      if (confirm("Supprimer ce justificatif ?")) { await api("/receipts/" + a.dataset.d, {method: "DELETE"}); load(); } }));
    $("#rl").querySelectorAll("[data-e]").forEach(a => a.onclick = guard(async e => { e.preventDefault();
      const r = rows.find(x => x.id == a.dataset.e);
      const sup = prompt("Fournisseur", r.supplier); if (sup === null) return;
      const amt = prompt("Montant TTC (€)", r.amount_cents != null ? r.amount_cents / 100 : ""); if (amt === null) return;
      const dt = prompt("Date (AAAA-MM-JJ)", r.doc_date || ""); if (dt === null) return;
      await api("/receipts/" + r.id, {method: "PATCH", json: {supplier: sup, amount_cents: Math.round(parseFloat(amt.replace(",", ".")) * 100), doc_date: dt || null, unlink: true}});
      await api("/receipts/" + r.id, {method: "PATCH", json: {}}); load(); }));
  });
  load();
}

// ---------- Ventes Shopify ----------
// ---------- Commandes (partagé) ----------
// lignes « commande » (cliquables) + détail repliable ; partagé par Rentabilité et Santé
function orderRowsHtml(orders) {
  const cls = v => v < 0 ? "neg" : "pos";
  return orders.map(o => `<tr class="oc" data-o="${esc(o.id)}" style="cursor:pointer"><td>${dfr(o.date)}</td><td><b>${esc(o.name)}</b> ${o.lines_missing ? '<span class="tag bad">sans articles</span>' : o.unknown_lines ? '<span class="tag bad">coût inconnu</span>' : ""}</td>
      <td class="n">${eur(o.revenue_cents)}</td><td class="n">${eur(o.cogs_cents)}</td><td class="n ${cls(o.net_cents)}"><b>${eur(o.net_cents)}</b></td><td class="n ${cls(o.net_cents)}">${o.net_pct} %</td></tr>
    <tr class="od" data-o="${esc(o.id)}" hidden><td colspan="6" style="background:#f6f9fa">
      <div class="tw"><table><tr><th>Article</th><th class="n">Qté</th><th class="n">Prix vendu</th><th class="n">Coût unité</th><th class="n">Coût total</th></tr>
        ${o.lines.map(l => `<tr><td>${esc(l.title)}${l.product ? "" : ' <span class="tag bad">produit inconnu</span>'}${l.product && !l.known ? ' <span class="tag bad">coût à saisir</span>' : ""}</td><td class="n">${l.qty}</td><td class="n">${eur(l.price_cents)}</td><td class="n">${eur(l.unit_cost_cents)}</td><td class="n">${eur(l.cost_cents)}</td></tr>`).join("") || '<tr><td colspan="5" class="mut">Pas de détail d\'articles pour cette commande : réimporte l\'export des commandes dans « Ventes Shopify ».</td></tr>'}</table></div>
      <table style="max-width:30rem"><tr><td>Encaissé (dont ${eur(o.shipping_paid_cents)} de port payé par le client)</td><td class="n"><b>${eur(o.revenue_cents)}</b></td></tr>
        <tr><td>− Coût des produits</td><td class="n">${eur(o.cogs_cents)}</td></tr>
        <tr><td><b>= Marge brute</b></td><td class="n"><b>${eur(o.gross_margin_cents)}</b></td></tr>
        <tr><td>− Frais de carte (estimés)</td><td class="n">${eur(o.card_cents)}</td></tr>
        <tr><td>− URSSAF</td><td class="n">${eur(o.urssaf_cents)}</td></tr>
        <tr><td>− Provision impôt</td><td class="n">${eur(o.tax_cents)}</td></tr>
        <tr><td>− Envoi ${o.ship_real ? `(coût réel du colis ${eur(o.ship_cents - o.pack_cents)} + carton ${eur(o.pack_cents)})` : "+ emballage (moyenne)"}</td><td class="n">${eur(o.ship_cents)}</td></tr>
        <tr><td>− Part de publicité</td><td class="n">${eur(o.pub_cents)}</td></tr>
        <tr><th>= Bénéfice net de la commande</th><th class="n ${cls(o.net_cents)}">${eur(o.net_cents)} (${o.net_pct} %)</th></tr></table></td></tr>`).join("");
}
function bindOrderToggles(root) {
  root.querySelectorAll("tr.oc").forEach(tr => tr.onclick = () => root.querySelectorAll(`tr.od[data-o="${CSS.escape(tr.dataset.o)}"]`).forEach(d => d.hidden = !d.hidden));
}

// ---------- Réglages › Coûts des produits (coût d'achat de chaque produit : sert à calculer la marge de chaque commande) ----------
async function pCouts(el) {
  if (!el.dataset.m) el.dataset.m = MONTH;
  const [prods, r, sd] = await Promise.all([api("/products"), api("/profit?month=" + el.dataset.m), api("/stock/dashboard").catch(() => ({unpriced_items: [], unpriced: 0}))]);
  prods.sort((a, b) => ((a.unit_cost_calc_cents || a.unit_cost_cents) ? 1 : 0) - ((b.unit_cost_calc_cents || b.unit_cost_cents) ? 1 : 0));   // produits sans coût en premier
  const num = v => { const x = parseFloat(String(v).replace(",", ".")); return isNaN(x) ? null : x; };

  const opts = sel => `<option value="">— choisir le produit du catalogue —</option>` + prods.map(p => `<option value="${p.id}" ${p.id === sel ? "selected" : ""}>${esc(p.name)}</option>`).join("");
  const unk = r.unknown_titles.map(u => u.pid
    ? `<tr><td>${esc(u.title)}<br><span class="mut">reconnu comme « ${esc(prods.find(p => p.id === u.pid)?.name || "")} » mais sans coût</span></td><td class="n">${u.qty}</td>
        <td><input data-cc="${u.pid}" placeholder="Coût unité €" size="8" inputmode="decimal"> <button class="sec" data-cs="${u.pid}">Enregistrer</button></td></tr>`
    : `<tr><td>${esc(u.title)}</td><td class="n">${u.qty}</td>
        <td><select data-ls="${esc(u.title)}">${opts(u.sug)}</select> <button class="sec" data-lb="${esc(u.title)}">Lier</button><br>
        <span class="mut">ou nouveau produit :</span> <input data-uc="${esc(u.title)}" placeholder="Coût unité €" size="8" inputmode="decimal"> <button class="sec" data-ua="${esc(u.title)}">Créer</button></td></tr>`).join("");
  el.innerHTML = `<div class="card"><div class="row"><input type="month" id="rm" value="${r.month}" style="max-width:11rem"><span class="mut">Les articles non reconnus dépendent du mois choisi.</span></div></div>
    ${sd.unpriced_items.length ? `<div class="card" style="border:2px solid #d97706"><h2>⚠️ Stock sans coût d'achat (${sd.unpriced})</h2><p class="mut">Ces articles sont en stock mais n'ont pas de coût : ils comptent pour 0 € dans la valeur du stock. Saisis le coût d'une unité et enregistre.</p>
      <div class="tw"><table><tr><th>Article</th><th class="n">Stock</th><th>Coût unité €</th></tr>${sd.unpriced_items.map(x => `<tr><td>${esc(x.name)}</td><td class="n">${x.qty}</td>
        <td><input data-sc="${x.id}" size="6" placeholder="0,00" inputmode="decimal"> <button class="sec" data-sk="${x.id}" data-pid="${x.product_id || ""}" data-nm="${esc(x.name)}">OK</button></td></tr>`).join("")}</table></div></div>` : ""}
    ${unk ? `<div class="card"><h2>Articles non reconnus</h2><p class="mut">Ces noms Shopify ne correspondent à aucun produit de ton catalogue, ou n'ont pas de coût : ils sont comptés à 0 € dans le calcul, mais restent signalés. Pour une plante ou une crevette que tu élèves toi-même, saisis <b>0</b> : c'est accepté comme un vrai coût. Lie-les au bon produit (le nom Shopify devient un alias) ou crée un produit.</p><div class="tw"><table><tr><th>Article Shopify</th><th class="n">Qté</th><th>Action</th></tr>${unk}</table></div></div>` : ""}
    <div class="alert info">Le coût de chaque produit sert à calculer la marge brute dans Rentabilité.</div>
    <div class="card"><h2>Coûts des produits (${prods.length})</h2>${prods.some(p => !(p.unit_cost_calc_cents || p.unit_cost_cents)) ? '<p class="mut" style="font-size:.85rem">Les produits <b>sans coût</b> sont en haut, sur fond orangé.</p>' : ""}
      <div class="tw"><table><tr><th>Produit</th><th class="n">Unités / pot</th><th class="n">Coût du pot €</th><th class="n">Coût unité €</th><th class="n">Prix vente €</th><th></th></tr>
      ${prods.map(p => `<tr data-p="${p.id}" ${(p.unit_cost_calc_cents || p.unit_cost_cents) ? "" : 'style="background:#fff4e0"'}><td><input data-f="name" value="${esc(p.name)}" size="22"><br><input data-f="aliases" value="${esc(p.aliases)}" size="22" placeholder="autres noms Shopify, séparés par des virgules" class="mut"></td>
        <td class="n"><input data-f="units" value="${p.units_per_pot}" size="3" inputmode="numeric"></td>
        <td class="n"><input data-f="pot" value="${p.pot_cost_cents != null ? p.pot_cost_cents / 100 : ""}" size="5" inputmode="decimal"></td>
        <td class="n"><input data-f="unit" value="${p.pot_cost_cents != null ? "" : p.unit_cost_cents / 100}" placeholder="${p.pot_cost_cents != null ? (p.unit_cost_calc_cents / 100).toFixed(2) : ""}" size="5" inputmode="decimal"></td>
        <td class="n"><input data-f="price" value="${p.price_cents != null ? p.price_cents / 100 : ""}" size="5" inputmode="decimal"></td>
        <td><button class="sec" data-sp="${p.id}">Enregistrer</button> <button class="sec" data-dp="${p.id}">✕</button></td></tr>`).join("")}</table></div>
      <h3>Ajouter un produit</h3><div class="row" style="flex-wrap:wrap"><input id="np" placeholder="Nom (comme sur Shopify)" style="flex:1;min-width:10rem">
        <input id="nu" placeholder="Unités / pot" size="6" value="1" inputmode="numeric"><input id="npc" placeholder="Coût du pot €" size="8" inputmode="decimal">
        <input id="nuc" placeholder="ou coût unité €" size="8" inputmode="decimal"><input id="npp" placeholder="Prix vente €" size="8" inputmode="decimal"><button class="pri" id="nb">Ajouter</button></div>
      <p class="mut" style="font-size:.85rem">Si tu renseignes un coût de pot, le coût d'une unité est calculé (coût du pot ÷ unités par pot). Sinon saisis directement le coût d'une unité.</p></div>`;
  el.querySelectorAll("[data-sk]").forEach(b => b.onclick = guard(async () => {
    const v = num(el.querySelector(`[data-sc="${b.dataset.sk}"]`).value);
    if (v == null || v < 0) return toast("Saisis un coût");
    if (b.dataset.pid) await api(`/products/${b.dataset.pid}/cost`, {method: "POST", json: {unit_cost: v}});
    else await api("/products", {method: "POST", json: {name: b.dataset.nm, units_per_pot: 1, unit_cost: v}});
    toast("Coût enregistré"); pCouts(el); }));
  el.querySelectorAll("[data-sp]").forEach(b => b.onclick = guard(async () => {
    const tr = b.closest("tr"), f = k => tr.querySelector(`[data-f="${k}"]`).value;
    await api("/products", {method: "POST", json: {name: f("name"), aliases: f("aliases"), units_per_pot: parseInt(f("units")) || 1,
      pot_cost: num(f("pot")), unit_cost: num(f("unit")), price: num(f("price"))}}); toast("Enregistré"); pCouts(el); }));
  el.querySelectorAll("[data-dp]").forEach(b => b.onclick = guard(async () => {
    if (!confirm("Supprimer ce produit ?")) return;
    await api("/products/" + b.dataset.dp, {method: "DELETE"}); pCouts(el); }));
  $("#nb").onclick = guard(async () => {
    await api("/products", {method: "POST", json: {name: $("#np").value, units_per_pot: parseInt($("#nu").value) || 1,
      pot_cost: num($("#npc").value), unit_cost: num($("#nuc").value), price: num($("#npp").value)}}); toast("Ajouté"); pCouts(el); });
  $("#rm").onchange = () => { el.dataset.m = $("#rm").value || MONTH; MONTH = el.dataset.m; pCouts(el); };
  el.querySelectorAll("[data-ua]").forEach(b => b.onclick = guard(async () => {
    const t = b.dataset.ua, v = num(el.querySelector(`[data-uc="${CSS.escape(t)}"]`).value);
    if (v == null) return toast("Saisis un coût");
    await api("/products", {method: "POST", json: {name: t, units_per_pot: 1, unit_cost: v}}); toast("Ajouté"); pCouts(el); }));
  el.querySelectorAll("[data-lb]").forEach(b => b.onclick = guard(async () => {
    const t = b.dataset.lb, id = parseInt(el.querySelector(`[data-ls="${CSS.escape(t)}"]`).value);
    if (!id) return toast("Choisis le produit");
    await api("/products/link", {method: "POST", json: {title: t, product_id: id}}); toast("Lié"); pCouts(el); }));
  el.querySelectorAll("[data-cs]").forEach(b => b.onclick = guard(async () => {
    const v = num(el.querySelector(`[data-cc="${b.dataset.cs}"]`).value);
    if (v == null) return toast("Saisis un coût");
    await api(`/products/${b.dataset.cs}/cost`, {method: "POST", json: {unit_cost: v}}); toast("Enregistré"); pCouts(el); }));
}

// ---------- Santé de la boutique (ratios vs repères e-commerce) ----------
async function pSante(el) {
  const h = await api("/health?year=" + YEAR);
  const col = st => st === "good" ? "#16a34a" : st === "mid" ? "#d97706" : "#dc2626";
  const cell = (v, st) => `<td class="n" style="color:${col(st)}"><b>${v} %</b></td>`;
  const t = h.total;
  const kpi = (k, key, v) => `<div class="card kpi"><div class="l">${h.bench[k].label}</div><div class="v" style="color:${col(t.status[k])}">${v} %</div><div class="l">${h.bench[k].note}</div></div>`;
  el.innerHTML = `<div class="card"><div class="row">${yearPicker()}<span class="mut">Ratios en % du CA, comparés aux repères e-commerce. Vert = dans le repère, orange = moyen, rouge = à corriger.</span></div></div>` + (!t ? '<div class="card"><p class="mut">Pas encore de CA cette année.</p></div>' : `
    <div class="grid">${kpi("gross", "gross_pct", t.gross_pct)}${kpi("marketing", "marketing_pct", t.marketing_pct)}${kpi("logistics", "logistics_pct", t.logistics_pct)}${kpi("net", "net_pct", t.net_pct)}</div>
    ${h.tips.length ? `<div class="card"><h2>À surveiller</h2>${h.tips.map(x => `<p><b>${esc(x.label)}</b> : ${x.pct} % du CA, repère ${x.target} % maximum. Revenir au repère te ferait gagner environ <b class="pos">${eur(x.gain_cents)}</b> sur l'année.</p>`).join("")}</div>` : ""}
    <div class="card"><h2>Mois par mois</h2><div class="tw cmpw"><table class="cmp"><tr><th>Mois</th><th class="n">CA</th><th class="n">Marge</th><th class="n">Mkt</th><th class="n">Logist.</th><th class="n">Fixes</th><th class="n">Net</th></tr>
      ${h.months.map(m => { const notes = [m.basis !== "vendu" && m.why_not_sold ? "stock acheté : " + m.why_not_sold : "", m.ship_basis !== "colis" && m.ship_why ? "expédition d'après la banque : " + m.ship_why : ""].filter(Boolean);
        return `<tr><td>${MOIS[+m.month.slice(5) - 1]}${m.basis === "vendu" ? ' <span class="tag good" title="Coût produits = stock vendu">vendu</span>' : ""}${m.ship_basis === "colis" ? ' <span class="tag good" title="Expédition = coût réel des colis Sendcloud + carton (tous les colis du mois sont importés)">colis</span>' : ""}</td><td class="n">${Math.round(m.ca_cents / 100).toLocaleString("fr-FR")} €</td>${cell(m.gross_pct, m.status.gross)}${cell(m.marketing_pct, m.status.marketing)}${cell(m.logistics_pct, m.status.logistics)}<td class="n">${m.fixed_pct} %</td>${cell(m.net_pct, m.status.net)}</tr>`
        + (notes.length ? `<tr class="nt"><td colspan="7" class="mut" style="font-size:.72rem;padding-top:0">${esc(MOIS[+m.month.slice(5) - 1])} : ${notes.map(esc).join(" · ")}</td></tr>` : ""); }).join("")}
      <tr><th>Année</th><th class="n">${eur(t.ca_cents)}</th><th class="n" style="color:${col(t.status.gross)}">${t.gross_pct} %</th><th class="n" style="color:${col(t.status.marketing)}">${t.marketing_pct} %</th><th class="n" style="color:${col(t.status.logistics)}">${t.logistics_pct} %</th><th class="n">${t.fixed_pct} %</th><th class="n" style="color:${col(t.status.net)}">${t.net_pct} %</th></tr></table></div>
      <p class="mut" style="font-size:.85rem">Net = CA − coût des produits − marketing − logistique et frais de paiement − frais fixes − URSSAF − provision d'impôt (${eur(t.net_cents)} sur l'année). Le coût des produits est le stock <b>vendu</b> quand le détail des commandes est connu (mois marqués « vendu »), sinon le stock <b>acheté</b> ; l\'expédition est le coût réel des colis + carton pour les mois marqués « colis » (seulement quand toutes les commandes du mois ont leur colis importé), sinon les prélèvements de la banque : un mois avec un gros achat paraît alors très mauvais, et le suivant très bon. Regarde surtout la ligne « Année ».</p></div>`);
  el.insertAdjacentHTML("beforeend", `<div class="card"><details id="so"><summary><h2 style="display:inline">Commandes, une par une</h2></summary>
    <div class="row" style="margin-top:.5rem">${monthPicker("sm")}<span class="mut">Touche une commande pour voir son détail.</span></div><div id="sor"></div></details></div>`);
  const loadSo = guard(async () => {
    MONTH = $("#sm").value || MONTH;
    const r = await api("/profit?month=" + MONTH);
    $("#sor").innerHTML = `<div class="tw"><table><tr><th>Date</th><th>Commande</th><th class="n">CA</th><th class="n">Produits</th><th class="n">Net</th><th class="n">%</th></tr>${orderRowsHtml(r.orders) || '<tr><td colspan="6" class="mut">Aucune commande ce mois-ci.</td></tr>'}</table></div>
      <p class="mut">${r.count} commande(s) · ${r.loss_count} à perte</p>
      <table style="max-width:32rem"><tr><td>Net des commandes (avant frais fixes)</td><td class="n">${eur(r.net_cents)}</td><td class="n">${r.net_pct} %</td></tr>
        <tr><td>− Frais fixes du mois (abonnements, assurance…)</td><td class="n">${eur(r.fixed_cents)}</td><td></td></tr>
        <tr><th>= Bénéfice complet du mois</th><th class="n ${r.full_net_cents < 0 ? "neg" : "pos"}">${eur(r.full_net_cents)}</th><th class="n ${r.full_net_cents < 0 ? "neg" : "pos"}">${r.full_net_pct} %</th></tr></table>`;
    if (r.compare) {
      const c = r.compare, T = c.table, O = c.orders;
      const line = (lab, k) => `<tr><td>${lab}</td><td class="n">${eur(T[k])}</td><td class="n">${eur(O[k])}</td><td class="n ${Math.abs(T[k] - O[k]) < 100 ? "mut" : "neg"}">${T[k] - O[k] ? eur(T[k] - O[k]) : "–"}</td></tr>`;
      $("#sor").insertAdjacentHTML("beforeend", `<details><summary><b>Pourquoi deux pourcentages ?</b> (tableau : ${c.table_net_pct} % · commandes : ${r.full_net_pct} %)</summary>
        <div class="tw"><table><tr><th>Poste du mois</th><th class="n">Tableau mois par mois</th><th class="n">Commande par commande</th><th class="n">Écart</th></tr>
        ${line("Chiffre d'affaires", "ca")}${line("Coût des produits vendus", "cogs")}${line("Publicité", "pub")}${line("Logistique + frais de paiement", "logistics")}${line("Frais fixes", "fixed")}${line("URSSAF", "levies")}${line("Provision d'impôt", "tax")}
        <tr><th>Bénéfice</th><th class="n">${eur(c.table_net_cents)}</th><th class="n">${eur(r.full_net_cents)}</th><th class="n">${eur(c.table_net_cents - r.full_net_cents)}</th></tr></table></div>
        <p class="mut">Un écart en rouge (plus de 1 €) montre le poste qui explique la différence entre les deux pourcentages.</p></details>`);
    }
    bindOrderToggles($("#sor"));
  });
  $("#so").addEventListener("toggle", () => { if ($("#so").open) loadSo(); });
  $("#sm").onchange = loadSo;
  bindYear(el, pSante);
}

// carte « Frais de port réels » du mois (liste des colis, colis à rattacher, ajout manuel) — dans Dépôt
function portCardHtml(sh) {
  return `<div class="card"><details><summary><h2 style="display:inline">Frais de port réels (${sh.parcels.length} colis${sh.unassigned.length ? `, ${sh.unassigned.length} à rattacher` : ""})</h2></summary>
      ${sh.parcels.length ? `<p><b>${sh.parcels.length}</b> colis ce mois-ci : port payé au transporteur <b>${eur(sh.cost_cents)}</b>, port encaissé auprès des clients <b>${eur(sh.paid_cents)}</b> → <b class="${sh.balance_cents < 0 ? "neg" : "pos"}">${sh.balance_cents < 0 ? "tu perds " : "tu gagnes "}${eur(Math.abs(sh.balance_cents))}</b> sur les envois.</p>
      <div class="tw"><table><tr><th>Commande</th><th>Transporteur</th><th class="n">Poids</th><th class="n">Payé</th><th class="n">Encaissé</th><th></th></tr>${sh.parcels.map(x => `<tr><td>${esc(x.order_name || "?")}</td><td>${esc(x.carrier)}</td><td class="n">${x.weight_g ? (x.weight_g / 1000).toFixed(2) + " kg" : ""}</td><td class="n">${eur(x.cost_cents)}</td><td class="n">${x.paid != null ? eur(x.paid) : ""}</td><td><button class="sec" data-ds="${x.id}">✕</button></td></tr>`).join("")}</table></div>` : `<p class="mut">Aucun colis importé pour ce mois-ci. ${r.ship_real_count ? "" : "La rentabilité utilise la moyenne : " + eur(r.ship_cost_cents) + " par commande."}</p>`}
      ${sh.unassigned.length ? `<div class="alert warning"><b>${sh.unassigned.length} colis à rattacher à une commande</b> (la facture ne donne pas le numéro de commande). Choisis ou tape le numéro : le coût réel remplace alors la moyenne pour cette commande.</div>
        <div class="tw"><table><tr><th>Date</th><th>Transporteur · destinataire</th><th class="n">Coût</th><th>Commande</th><th></th></tr>${sh.unassigned.map(u => `<tr><td>${dfr(u.date)}</td><td>${esc(u.carrier)}${u.recipient ? ` · <b>${esc(u.recipient)}</b>` : ""}${(u.suggest || []).length ? `<div style="margin-top:.25rem">${u.suggest.map(c => `<button class="sec" data-sg="${u.id}" data-o="${esc(c.name)}" style="font-size:.75rem;margin:.1rem">${esc(c.name)} · ${esc(c.customer || "?")} · ${dfr(c.paid_date)} · ${eur(c.gross_cents)}</button>`).join("")}</div>` : ""}</td><td class="n">${eur(u.cost_cents)}</td>
          <td><input data-ai="${u.id}" list="cand${u.id}" placeholder="n° commande" size="9" value="${esc((u.order_name || "").replace("#", ""))}"><datalist id="cand${u.id}">${u.candidates.map(c => `<option value="${esc(c.name.replace("#", ""))}">${esc(c.name)} · ${dfr(c.paid_date)} · ${esc(c.customer || "")} · ${eur(c.gross_cents)}</option>`).join("")}</datalist></td>
          <td><button class="sec" data-as="${u.id}">Rattacher</button> <button class="sec" data-ds="${u.id}">✕</button></td></tr>`).join("")}</table></div>` : ""}
      ${sh.unassigned.some(u => u.date && u.date < "2026-01-01") ? '<p><button class="sec" id="po">Supprimer les colis d\'avant 2026 sans commande</button> <span class="mut">(aucune commande de 2025 dans l\'application : ils ne peuvent pas être rattachés)</span></p>' : ""}
      ${sh.unassigned.length > 1 ? '<p><button class="pri" id="aa">Rattacher automatiquement ceux qui sont sûrs</button> <span class="mut">(une seule commande possible à cette date)</span></p>' : ""}
      <h3>Ajouter un colis à la main</h3><div class="row" style="flex-wrap:wrap"><input id="mo" placeholder="N° commande (ex. 1977)" size="12"><input id="mc" placeholder="Coût payé €" size="8" inputmode="decimal"><input id="mt" placeholder="Transporteur" size="12"><button class="pri" id="mb">Ajouter</button></div></details></div>`;
}
function bindPort(root, refresh) {
  const num = v => { const x = parseFloat(String(v).replace(",", ".")); return isNaN(x) ? null : x; };
  if (root.querySelector("#po")) root.querySelector("#po").onclick = guard(async () => {
    if (!confirm("Supprimer tous les colis sans commande datés d'avant le début de l'historique ? Les colis rattachés à une commande ne sont pas touchés.")) return;
    const r = await api("/shipping/purge-old", {method: "POST"}); toast(`${r.deleted} colis supprimé(s)`); refresh(); });
  root.querySelectorAll("[data-sg]").forEach(b => b.onclick = guard(async () => {
    await api(`/shipping/${b.dataset.sg}/assign`, {method: "POST", json: {order: b.dataset.o}}); toast("Rattaché"); refresh(); }));
  if (root.querySelector("#aa")) root.querySelector("#aa").onclick = guard(async () => { const r = await api("/shipping/auto-assign", {method: "POST"});
    const why = Object.entries(r.why || {}).map(([k, v]) => `${v} × ${k}`).join(" · ");
    alert(`${r.assigned} colis rattaché(s), ${r.left} restant(s).` + (why ? `\n\nPourquoi les autres ne sont pas rattachés :\n${why}` : "")); refresh(); });
  root.querySelectorAll("[data-as]").forEach(b => b.onclick = guard(async () => {
    const v = root.querySelector(`[data-ai="${b.dataset.as}"]`).value; if (!v) return toast("Saisis le numéro de commande");
    await api(`/shipping/${b.dataset.as}/assign`, {method: "POST", json: {order: v}}); toast("Rattaché"); refresh(); }));
  root.querySelectorAll("[data-ds]").forEach(b => b.onclick = guard(async () => { await api("/shipping/" + b.dataset.ds, {method: "DELETE"}); refresh(); }));
  root.querySelector("#mb").onclick = guard(async () => {
    const c = num(root.querySelector("#mc").value); if (!root.querySelector("#mo").value || c == null) return toast("N° de commande et coût requis");
    await api("/shipping/manual", {method: "POST", json: {order: root.querySelector("#mo").value, cost: c, carrier: root.querySelector("#mt").value}}); toast("Ajouté"); refresh(); });
}

// ---------- Dépôt : tous les fichiers au même endroit ----------
async function pDepot(el) {
  const zone = (id, title, help, accept, extra = "") => `<div class="card"><h2>${title}</h2><p class="mut">${help}</p>
    <div class="row">${extra}<input type="file" id="${id}f" accept="${accept}" multiple> <button class="pri" id="${id}b">Envoyer</button></div><div id="${id}r"></div></div>`;
  el.innerHTML = `<div class="alert info">Dépose ici tous tes fichiers, au même endroit. Chaque zone sait quoi en faire ; rien n'est compté deux fois si tu renvoies le même fichier.</div>
    ${zone("bk", "1. Relevés de compte", "Une fois par mois : relevé de ta banque en PDF, CSV ou OFX. Les virements entre tes propres comptes sont ignorés automatiquement.", ".pdf,.csv,.ofx,.qfx,.txt",
      '<select id="bka"><option>Banque Populaire</option><option>Fortuneo</option><option>American Express</option><option>Autre compte</option></select>')}
    ${zone("sh", "2. Ventes Shopify", "Export des commandes (Commandes → Exporter → « Toutes les commandes » → CSV), rapport mensuel (Analyses → Ventes totales) ou export des versements Shopify Payments (frais réels).", ".csv,.txt")}
    ${ME.shopify_configured ? '<div class="card"><button class="sec" id="shs">Synchroniser Shopify automatiquement (API)</button><div id="shsr"></div></div>' : ""}
    ${zone("pt", "3. Frais de port", "Factures du transporteur (PDF) ou export CSV de tes colis (Sendcloud…) : chaque colis est rattaché à sa commande par son numéro.", ".pdf,.csv,.txt")}
    <div class="card"><h2>3 bis. Noms des destinataires La Poste</h2>
      <p class="mut">Les factures La Poste n'indiquent pas le client. Sur laposte.fr/pro → <b>Mes commandes</b>, sélectionne toute la page (Ctrl+A), copie (Ctrl+C) et colle ici : l'application lit le nom du destinataire, le prix et la date de chaque colis, puis rattache les colis aux commandes dont le client porte le même nom. Quand le nom est ambigu, le colis reste à rattacher à la main, avec son nom affiché. Colle autant de fois que tu veux (page par page) : rien n'est compté deux fois.</p>
      <textarea id="lpt" rows="5" style="width:100%" placeholder="Colle ici le texte copié de la page « Mes commandes »…"></textarea>
      <p><button class="pri" id="lpb">Lire et rattacher</button></p><div id="lpr"></div></div>
    ${zone("rc", "4. Justificatifs (factures, tickets)", ME.gemini_configured ? "PDF lus automatiquement par l'IA, puis rattachés à la dépense bancaire correspondante." : "PDF (lecture IA non configurée : lecture simplifiée, vérifie les montants).", "application/pdf")}
    <div class="card"><h2>Vérifier ce qui est importé</h2><div class="row">${monthPicker("vm")}</div></div>
    <div class="card"><h2>Frais de port importés, mois par mois</h2><div class="tw" id="vs"></div>
      <p class="mut" style="font-size:.85rem">« Sans colis » = commandes du mois qui n'ont pas encore leur coût de port. Quand il vaut 0, Rentabilité affiche « colis » pour ce mois.</p></div>
    <div id="vp2"></div>
    <div class="card"><h2>Commandes sans frais de port rattachés (mois choisi ci-dessus)</h2><div class="tw" id="vx"></div>
      <p class="mut" style="font-size:.85rem">Ce sont les commandes qui n'ont encore aucun colis. Cherche leur colis dans tes factures ou ta liste Sendcloud / La Poste : une commande remise en main propre n'en a pas, c'est normal.</p></div>
    <div class="card"><h2>Commandes Shopify</h2><div class="tw" id="vo"></div></div>
    <div class="card"><h2>Versements Shopify Payments</h2><div class="tw" id="vp"></div></div>`;
  const showOrders = guard(async () => {
    MONTH = $("#vm").value || MONTH;
    const r = await api("/orders?month=" + $("#vm").value);
    const tot = r.orders.reduce((s, o) => s + o.gross_cents - o.refunded_cents, 0);
    $("#vo").innerHTML = `<table><tr><th>Date</th><th>Commande</th><th>Client</th><th class="n">Montant</th><th class="n">Remb.</th></tr>` +
      r.orders.map(o => `<tr><td>${dfr(o.paid_date)}</td><td>${esc(o.name)}</td><td>${esc(o.customer)}</td><td class="n">${eur(o.gross_cents)}</td><td class="n">${o.refunded_cents ? eur(o.refunded_cents) : ""}</td></tr>`).join("") +
      `<tr><th colspan="3">Total net</th><th class="n" colspan="2">${eur(tot)}</th></tr></table>`;
    $("#vp").innerHTML = `<table><tr><th>Date</th><th class="n">Montant</th><th>Banque</th></tr>` + r.payouts.map(p =>
      `<tr><td>${dfr(p.date)}</td><td class="n">${eur(p.amount_cents)}</td><td>${p.tx_id ? '<span class="tag good">rapproché</span>' : '<span class="tag bad">non retrouvé</span>'}</td></tr>`).join("") + "</table>";
  });
  const showShip = guard(async () => {
    const rows = await api("/shipping/summary");
    $("#vs").innerHTML = rows.length ? `<table><tr><th>Mois</th><th class="n">Colis</th><th class="n">Coût</th><th class="n">Rattachés</th><th class="n">Sans commande</th><th class="n">Commandes</th><th class="n">Sans colis</th></tr>` +
      rows.map(m => `<tr><td>${MOIS[+m.month.slice(5) - 1] || m.month} ${m.month.slice(0, 4)}</td><td class="n">${m.parcels}</td><td class="n">${eur(m.cost_cents)}</td><td class="n">${m.assigned}</td><td class="n">${m.unassigned || ""}</td><td class="n">${m.orders}</td><td class="n ${m.orders_missing ? "neg" : "pos"}">${m.orders ? m.orders_missing : ""}</td></tr>`).join("") + "</table>"
      : '<p class="mut">Aucun colis importé pour l\'instant.</p>';
  });
  const showMissing = guard(async () => {
    const rows = await api("/shipping/missing?month=" + $("#vm").value);
    $("#vx").innerHTML = rows.length ? `<p><b>${rows.length}</b> commande(s) sans colis</p><table><tr><th>Commande</th><th>Date</th><th>Client</th><th class="n">Total</th><th class="n">Port payé</th><th>Coût réel du colis (€ TTC)</th></tr>` +
      rows.map(o => `<tr><td>${esc(o.name)}</td><td>${dfr(o.paid_date)}</td><td>${esc(o.customer || "—")}</td><td class="n">${eur(o.gross_cents)}</td><td class="n">${eur(o.shipping_cents || 0)}</td>
        <td><input data-mc="${esc(o.name)}" inputmode="decimal" placeholder="ex. 5,49" style="width:5.5rem"> <button class="sec" data-ma="${esc(o.name)}">Ajouter</button></td></tr>`).join("") + "</table>"
      : '<p class="pos">Toutes les commandes de ce mois ont leur colis.</p>';
    $("#vx").querySelectorAll("[data-ma]").forEach(b => b.onclick = guard(async () => {
      const v = parseFloat(($("#vx").querySelector(`[data-mc="${b.dataset.ma}"]`).value || "").replace(",", "."));
      if (!(v > 0)) return toast("Tape le coût réel du colis, en euros");
      await api("/shipping/manual", {method: "POST", json: {order: b.dataset.ma, cost: v}}); toast(`Colis ajouté à ${b.dataset.ma}`); showMissing(); showShip();
    }));
  });
  const showPort = guard(async () => {
    const sh = await api("/shipping?month=" + $("#vm").value);
    $("#vp2").innerHTML = portCardHtml(sh); bindPort($("#vp2"), showPort);
  });
  $("#vm").onchange = () => { showOrders(); showMissing(); showPort(); }; showOrders(); showShip(); showMissing(); showPort();
  const files = id => { const fs = [...$("#" + id + "f").files]; if (!fs.length) { toast("Choisis un ou plusieurs fichiers"); return null; } return fs; };
  const busy = async (id, fn) => { $("#" + id + "b").disabled = true; try { await fn(); $("#" + id + "f").value = ""; } finally { $("#" + id + "b").disabled = false; } };
  const ok = t => `<div class="alert info">${t}</div>`, ko = t => `<div class="alert danger">${t}</div>`;

  $("#bkb").onclick = guard(async () => { const fs = files("bk"); if (!fs) return; await busy("bk", async () => {
    const out = [];
    for (const f of fs) {
      const fd = new FormData(); fd.append("file", f); fd.append("account", $("#bka").value);
      try { const r = await api("/bank/import", {method: "POST", body: fd});
        out.push(ok(`<b>${esc(f.name)}</b> : ${r.added} ajoutée(s), ${r.duplicates} doublon(s)${r.before_history_start ? `, ${r.before_history_start} avant le début de l'historique` : ""}. Versements Shopify rapprochés : ${r.payouts_matched}. Virements internes repérés : ${r.internal_transfers_matched}. Justificatifs rattachés : ${r.receipts_matched}.`));
      } catch (e) { out.push(ko(`<b>${esc(f.name)}</b> : ${esc(e.message)}`)); }
      $("#bkr").innerHTML = out.join("");
    } }); });

  $("#shb").onclick = guard(async () => { const fs = files("sh"); if (!fs) return; await busy("sh", async () => {
    const out = [];
    for (const f of fs) {
      const fd = new FormData(); fd.append("file", f);
      try { const r = await api("/shopify/import-csv", {method: "POST", body: fd});
        out.push(ok(`<b>${esc(f.name)}</b> : ` + (r.kind === "frais shopify"
          ? `frais Shopify Payments importés : ${r.payouts} versement(s), frais réels ${eur(r.fees_cents)}, ajustements ${eur(-r.adjustments_cents)}.`
          : r.kind === "rapport mensuel" ? `rapport mensuel : ${r.months} mois, total ${eur(r.total_cents)} (${r.added} nouveau(x), ${r.updated} mis à jour).`
          : `${r.added} commande(s) ajoutée(s), ${r.updated} mise(s) à jour, ${r.skipped} ignorée(s) ; ${r.with_lines ?? 0} avec le détail des articles.`)));
      } catch (e) { out.push(ko(`<b>${esc(f.name)}</b> : ${esc(e.message || "fichier non reconnu (attendu : export CSV de Shopify)")}`)); }
      $("#shr").innerHTML = out.join("");
    } showOrders(); }); });
  if ($("#shs")) $("#shs").onclick = guard(async () => { $("#shs").disabled = true; try {
    const r = await api("/shopify/sync", {method: "POST"});
    $("#shsr").innerHTML = ok(`${r.orders} commande(s) synchronisée(s), ${r.payouts ?? 0} versement(s), ${r.matched} rapproché(s).${r.payouts_error ? " Versements : " + esc(r.payouts_error) : ""}`);
  } finally { $("#shs").disabled = false; } });

  $("#ptb").onclick = guard(async () => { const fs = files("pt"); if (!fs) return; await busy("pt", async () => {
    const res = {parcels: 0, added: 0, matched: 0, unassigned: 0, total_cents: 0, errors: [], notes: []};
    for (let i = 0; i < fs.length; i += 15) {                       // paquets de 15 fichiers (jusqu'à plusieurs dizaines de factures)
      const fd = new FormData(); fs.slice(i, i + 15).forEach(f => fd.append("files", f));
      const r = await api("/shipping/import", {method: "POST", body: fd});
      for (const k of ["parcels", "added", "matched", "unassigned", "total_cents"]) res[k] += r[k];
      res.errors.push(...r.errors); res.notes.push(...(r.notes || []));
      $("#ptr").innerHTML = ok(`${Math.min(i + 15, fs.length)} / ${fs.length} fichiers traités…`);
    }
    $("#ptr").innerHTML = (res.parcels || !(res.notes || []).length ? ok(`${res.added} colis ajouté(s) sur ${res.parcels} lu(s) (${eur(res.total_cents)}), dont ${res.matched} rattaché(s) à une commande${res.unassigned ? ` et ${res.unassigned} sans commande reconnue (à rattacher dans l'onglet Rentabilité, carte « Frais de port réels »)` : ""}.`) : "") + (res.notes || []).map(n => ok(esc(n))).join("") + res.errors.map(e => ko(esc(e))).join(""); showShip();
  }); });

  $("#lpb").onclick = guard(async () => {
    const t = $("#lpt").value.trim(); if (!t) return toast("Colle d'abord le texte de la page La Poste");
    $("#lpb").disabled = true; try {
      const r = await api("/shipping/laposte-list", {method: "POST", json: {text: t}});
      $("#lpr").innerHTML = ok(`${r.read} colis lus : <b>${r.attached}</b> rattachés à une commande par le nom du client, <b>${r.named_only}</b> avec leur nom mais sans commande sûre (à choisir dans Rentabilité), ${r.skipped} déjà connus. Rapprochés des factures : ${r.matched_invoice}${r.created ? `, ajoutés car absents des factures : ${r.created}` : ""}.` + (Object.keys(r.why || {}).length ? `<br>Pourquoi pas de commande : ${Object.entries(r.why).map(([k, v]) => `${v} × ${esc(k)}`).join(" · ")}.` : "")); showShip();
      $("#lpt").value = "";
    } finally { $("#lpb").disabled = false; } });
  $("#rcb").onclick = guard(async () => { const fs = files("rc"); if (!fs) return; await busy("rc", async () => {
    const fd = new FormData(); fs.forEach(f => fd.append("files", f));
    const res = await api("/receipts", {method: "POST", body: fd});
    $("#rcr").innerHTML = res.map(r => r.error ? ko(`${esc(r.filename)} : ${esc(r.error)}`)
      : ok(`${esc(r.filename)} → ${esc(r.supplier)} · ${r.amount_cents != null ? eur(r.amount_cents) : "montant ?"} · ${r.tx_id ? "rattaché à une dépense ✓" : "pas encore rattaché"}`)).join("");
  }); });
}

// ---------- Rapports ----------
async function pRap(el) {
  const y = new Date().getFullYear();
  el.innerHTML = `<div class="card"><h2>Générer un bilan</h2><div class="row">
    <select id="gk"><option value="mensuel">Mensuel</option><option value="annuel">Annuel</option></select>
    <input type="month" id="gp" value="${MONTH}"><button class="pri" id="gg">Générer</button></div>
    <p class="mut">Les bilans sont créés automatiquement le 1er de chaque mois (mois précédent) et le 1er janvier (année précédente).</p></div>
    <div class="card"><h2>Bilans disponibles</h2><div id="rl"></div></div>`;
  $("#gk").onchange = () => { $("#gp").type = $("#gk").value === "annuel" ? "number" : "month";
    $("#gp").value = $("#gk").value === "annuel" ? y : MONTH; };
  const load = guard(async () => {
    const rows = await api("/reports");
    $("#rl").innerHTML = rows.length ? `<table><tr><th>Période</th><th>Type</th><th>Créé le</th><th></th></tr>` + rows.map(r => `
      <tr><td>${esc(r.period)}</td><td>${esc(r.kind)}</td><td>${esc(r.created_at.slice(0, 16))}</td>
      <td><a href="/api/reports/${r.id}/download?inline=true" target="_blank">Voir</a> · <a href="/api/reports/${r.id}/download">Télécharger</a></td></tr>`).join("") + "</table>"
      : '<p class="mut">Aucun bilan pour le moment.</p>';
  });
  $("#gg").onclick = guard(async () => { await api("/reports/generate", {method: "POST", json: {kind: $("#gk").value, period: String($("#gp").value)}}); toast("Bilan généré"); load(); });
  load();
}

// ---------- Réglages ----------
const LAB = {cotisation_rate: "Cotisations sociales (% du CA)", cfp_rate: "Formation professionnelle (%)", cci_rate: "Taxe chambre (%)",
  liberatoire_enabled: "Versement libératoire (1 = oui, 0 = non)", liberatoire_rate: "Taux libératoire (%)", abattement: "Abattement BIC (%)",
  plafond_ca: "Plafond CA micro-BIC (€)", seuil_tva: "Seuil franchise TVA (€)", seuil_tva_majore: "Seuil TVA majoré (€)",
  count_shopify_adjustments: "Ajustements Shopify comptés en charge (1 = oui, 0 = non : déjà dans le CA)", card_fee_pct: "Frais de carte estimés (% du CA)", card_fee_fixed: "Frais de carte fixes (€ par commande)",
  acre_end: "Fin de l'ACRE (AAAA-MM-JJ, vide = aucune)", acre_cotisation_rate: "Cotisations pendant l'ACRE (%)", ship_real_from: "Rentabilité : expédition d'après les colis réels à partir du mois (AAAA-MM, vide = jamais)", packaging_per_order: "Carton + emballage par commande (€, ajouté au coût réel du colis)", ship_cost_per_order: "Envoi moyen par commande (€, vide = calculé) — sert si le colis réel n'est pas importé"};
async function pSet(el) {
  const s = await api("/settings"), rules = await api("/rules"), toks = await api("/tokens");
  el.innerHTML = `<div class="card"><h2>Taux et seuils</h2><p class="mut">À vérifier chaque année sur autoentrepreneur.urssaf.fr (valeurs par défaut : vente de marchandises).</p>
    ${Object.entries(LAB).map(([k, t]) => `<label>${t}</label><input data-k="${k}" value="${esc(s[k])}">`).join("")}
    <label>Fréquence de déclaration URSSAF</label><select data-k="urssaf_frequency"><option value="monthly" ${s.urssaf_frequency === "monthly" ? "selected" : ""}>Mensuelle</option><option value="quarterly" ${s.urssaf_frequency === "quarterly" ? "selected" : ""}>Trimestrielle</option></select>
    <p><button class="pri" id="ss">Enregistrer</button></p></div>
    <div class="card"><h2>Règles de classement automatique</h2>
    <div class="row"><input id="rk" placeholder="Mot-clé du libellé"><input id="rc" placeholder="Catégorie">
      <select id="rt"><option>depense</option><option>recette</option><option>payout</option><option>ignore</option></select><button class="pri" id="ra">Ajouter</button></div>
    <div class="tw"><table>${rules.map(r => `<tr><td>${esc(r.keyword)}</td><td>${esc(r.category)}</td><td>${esc(r.kind)}</td><td><a href="#" data-r="${r.id}">Suppr.</a></td></tr>`).join("")}</table></div></div>
    <div class="card"><h2>Compte</h2><p class="mut">Connecté : ${esc(ME.email)}. Shopify : ${ME.shopify_configured ? "configuré" : "non configuré"}. Gemini : ${ME.gemini_configured ? "configuré" : "non configuré"}.</p></div>`;
  el.insertAdjacentHTML("beforeend", `<div class="card"><h2>Accès en lecture seule</h2>
    <p class="mut">Un jeton permet à un assistant de <b>consulter</b> tes chiffres sans ton mot de passe ni ton code 2FA. Il ne peut <b>rien modifier</b>, ni lire les fichiers (justificatifs, PDF). Il expire au bout de 30 jours et tu peux le révoquer ici à tout moment.</p>
    <p><button class="pri" id="tk">Créer un jeton (30 jours)</button></p><div id="tkr"></div>
    ${toks.length ? `<div class="tw"><table><tr><th>Créé</th><th>Expire</th><th>Dernier usage</th><th></th></tr>${toks.map(t => `<tr><td>${dfr(t.created_at.slice(0, 10))}</td><td>${dfr(t.expires_at.slice(0, 10))}</td><td>${t.last_used_at ? dfr(t.last_used_at.slice(0, 10)) : "jamais"}</td><td><button class="sec" data-tr="${t.id}">Révoquer</button></td></tr>`).join("")}</table></div>` : '<p class="mut">Aucun jeton actif.</p>'}</div>`);
  $("#tk").onclick = guard(async () => { const r = await api("/tokens", {method: "POST", json: {label: "Lecture seule"}});
    $("#tkr").innerHTML = `<div class="alert warning"><b>Copie ce jeton maintenant : il ne sera plus jamais affiché.</b><br><input readonly value="${esc(r.token)}" style="width:100%" onclick="this.select()">
      <p class="mut">Ne le colle pas dans une conversation : donne-le uniquement via le formulaire sécurisé qu'on t'indique. Valable jusqu'au ${dfr(r.expires_at.slice(0, 10))}.</p></div>`; });
  el.insertAdjacentHTML("beforeend", '<div class="card" id="expc"></div>'); renderExport(el.querySelector("#expc"));
  el.querySelectorAll("[data-tr]").forEach(b => b.onclick = guard(async () => { if (!confirm("Révoquer ce jeton ?")) return; await api("/tokens/" + b.dataset.tr, {method: "DELETE"}); pSet(el); }));
  $("#ss").onclick = guard(async () => { const o = {}; el.querySelectorAll("[data-k]").forEach(i => o[i.dataset.k] = i.value);
    await api("/settings", {method: "PUT", json: o}); toast("Réglages enregistrés"); });
  $("#ra").onclick = guard(async () => { const r = await api("/rules", {method: "POST", json: {keyword: $("#rk").value, category: $("#rc").value, kind: $("#rt").value}});
    toast(r.reclassified + " transaction(s) reclassée(s)"); pSet(el); });
  el.querySelectorAll("[data-r]").forEach(a => a.onclick = guard(async e => { e.preventDefault(); await api("/rules/" + a.dataset.r, {method: "DELETE"}); pSet(el); }));
}

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js");
render();


// ---------- Détail d'un mois ----------
async function pMois(el) {
  el.innerHTML = `<div class="card"><div class="row">${monthPicker("mm")}</div></div><div id="md">Chargement…</div>`;
  const load = guard(async () => {
    MONTH = $("#mm").value || MONTH;
    const m = await api("/month?ym=" + MONTH);
    const mxe = Math.max(1, ...m.expenses.map(e => e.cents));
    $("#md").innerHTML = `<div class="grid">
      <div class="card kpi"><div class="l">CA${m.ca_is_estimate ? " (estimé)" : ""}</div><div class="v">${eur(m.ca)}</div><div class="l">${m.shop_orders} commande(s) · remboursements ${eur(m.refunds)}</div></div>
      <div class="card kpi"><div class="l">Charges d'exploitation</div><div class="v">${eur(m.operating_expenses)}</div></div>
      <div class="card kpi"><div class="l">Cotisations + impôt</div><div class="v">${eur(m.prelevements_total)}</div><div class="l">URSSAF ${eur(m.urssaf_total)} · libératoire ${eur(m.liberatoire)}</div></div>
      <div class="card kpi"><div class="l">Bénéfice indicatif</div><div class="v ${m.indicative_result < 0 ? "neg" : "pos"}">${eur(m.indicative_result)}</div></div></div>
    <div class="card"><h2>Ce qu'il y a à faire</h2>
      <p>Déclaration URSSAF à faire avant le <b>${dfr(m.urssaf_due_date)}</b> : ${eur(m.prelevements_total)} — ${m.declared ? "✅ déclarée" : "⏳ pas encore déclarée"}
      <a class="btn" href="https://www.autoentrepreneur.urssaf.fr/" target="_blank" rel="noopener">URSSAF ↗</a></p>
      <p>${m.missing_receipts} dépense(s) sans justificatif · ${m.unclassified} opération(s) à classer · <a href="#tx">voir la banque</a></p>
      <p>${m.report_id ? `<a class="btn pri" href="/api/reports/${m.report_id}/download?inline=true" target="_blank">Voir le bilan PDF</a> <a class="btn" href="/api/reports/${m.report_id}/download">Télécharger</a>` : `<button class="pri" id="mg">Générer le bilan PDF de ce mois</button>`}</p></div>
    <div class="card"><h2>Dépenses par catégorie</h2>${m.expenses.length ? `<p class="mut" style="font-size:.85rem">Touche une catégorie pour voir chaque dépense.</p><table>${m.expenses.map(e => `<tr class="cat" data-c="${esc(e.category)}" style="cursor:pointer"><td>${esc(e.category)} ›</td><td class="n">${eur(e.cents)}</td>
      <td style="width:35%"><div class="bar"><i style="width:${mxe ? Math.max(0, e.cents) / mxe * 100 : 0}%"></i></div></td></tr>`).join("")}</table>` : '<p class="mut">Aucune dépense ce mois-ci.</p>'}</div>`;
    document.querySelectorAll("#md tr.cat").forEach(tr => tr.onclick = guard(async () => {
      const d = await api("/month/category?ym=" + MONTH + "&category=" + encodeURIComponent(tr.dataset.c));
      const o = document.createElement("div"); o.id = "modal";
      o.innerHTML = `<div class="mbox"><button class="sec mclose">✕ Fermer</button><h2>${esc(d.category)} — ${MOIS[+MONTH.slice(5) - 1]} ${MONTH.slice(0, 4)}</h2>
        ${d.rows.length ? `<div class="tw"><table><tr><th>Date</th><th>Libellé</th><th>Compte</th><th class="n">Montant</th></tr>${d.rows.map(r => `<tr><td>${dfr(r.date)}</td><td>${esc(r.label)}</td><td class="mut">${esc((r.account || "").split(" ")[0])}</td><td class="n">${eur(r.cents)}</td></tr>`).join("")}
        <tr><th colspan="3">Total</th><th class="n">${eur(d.total)}</th></tr></table></div>` : '<p class="mut">Aucune opération détaillée (montant estimé par l\'application).</p>'}
        <p class="mut" style="font-size:.85rem">Pour corriger une ligne, ouvre l'onglet <a href="#tx" id="gotx">Banque</a> et change sa catégorie ou son type.</p></div>`;
      document.body.appendChild(o);
      const close = () => o.remove();
      o.querySelector(".mclose").onclick = close; o.onclick = e => { if (e.target === o) close(); };
      o.querySelector("#gotx").onclick = close;
    }));
    const g = $("#mg"); if (g) g.onclick = guard(async () => { await api("/reports/generate", {method: "POST", json: {kind: "mensuel", period: MONTH}}); toast("Bilan généré"); load(); });
  });
  $("#mm").onchange = load; load();
}

// ---------- Suivi URSSAF ----------
async function pUrssaf(el) {
  const u = await api("/urssaf?year=" + YEAR), last = u.months[11];
  const gap = last.due_cum - last.paid_cum;
  el.innerHTML = `<div class="card"><div class="row"><b>Année</b>${yearPicker()}</div></div>
  <div class="grid"><div class="card kpi"><div class="l">Dû sur l'année</div><div class="v">${eur(last.due_cum)}</div></div>
    <div class="card kpi"><div class="l">Payé (vu en banque)</div><div class="v">${eur(last.paid_cum)}</div></div>
    <div class="card kpi"><div class="l">Écart</div><div class="v ${gap > 0 ? "neg" : "pos"}">${eur(gap)}</div></div></div>
  <div class="card"><p class="mut">« Dû » = cotisations, CFP, CCI et versement libératoire calculés sur le CA du mois. « Payé » = débits classés « Cotisations URSSAF » dans la banque (le paiement se fait le mois suivant). Si ton compte URSSAF indique un autre montant, saisis le montant réellement déclaré dans la colonne dédiée : il remplace mon calcul pour ce mois.</p>
    <a class="btn pri" href="https://www.autoentrepreneur.urssaf.fr/" target="_blank" rel="noopener">Ouvrir mon compte URSSAF ↗</a></div>
  <div class="card"><h2>Mois par mois</h2><div class="tw"><table><tr><th>Mois</th><th class="n">CA</th><th class="n">Dû</th><th>À faire avant</th><th>Montant réel déclaré (€)</th><th>Déclaré</th><th class="n">Payé ce mois</th><th class="n">Écart cumulé</th></tr>
    ${u.months.map((r, i) => `<tr><td>${MOIS[i]}</td><td class="n">${eur(r.ca)}</td><td class="n">${eur(r.due)}</td><td>${dfr(r.due_date)}</td>
      <td><input data-dm="${r.month}" value="${r.declared_cents == null ? "" : (r.declared_cents / 100).toFixed(2).replace(".", ",")}" placeholder="auto" size="8" inputmode="decimal"></td>
      <td>${r.declared ? "✅" : r.due ? `<button class="sec" data-dk="declared:${r.month}">Marquer</button>` : "—"}</td><td class="n">${eur(r.paid)}</td>
      <td class="n ${r.due_cum - r.paid_cum > 0 ? "neg" : "pos"}">${eur(r.due_cum - r.paid_cum)}</td></tr>`).join("")}</table></div></div>
  <div class="card"><h2>Paiements URSSAF repérés</h2>${u.payments.length ? `<table>${u.payments.map(p => `<tr><td>${dfr(p.date)}</td><td>${esc(p.label)}</td><td class="mut">${esc((p.account || "").split(" ")[0])}</td><td class="n">${eur(-p.amount_cents)}</td></tr>`).join("")}</table>` : '<p class="mut">Aucun.</p>'}</div>`;
  bindYear(el, pUrssaf);
  el.querySelectorAll("[data-dm]").forEach(i => i.onchange = guard(async () => {
    const v = i.value.trim().replace(",", ".");
    await api("/urssaf/declared", {method: "PUT", json: {month: i.dataset.dm, euros: v === "" ? null : parseFloat(v)}}); toast("Enregistré"); pUrssaf(el); }));
  el.querySelectorAll("[data-dk]").forEach(b => b.onclick = guard(async () => { await api("/declare", {method: "POST", json: {key: b.dataset.dk}}); pUrssaf(el); }));
}


// ---------- Trésorerie : budget par enveloppe ----------
async function pTreso(el) {
  const now = new Date(), cur = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
  if (!el.dataset.m) el.dataset.m = cur;
  const [t, dash] = await Promise.all([api("/treasury?ym=" + el.dataset.m), api("/dashboard")]);
  const nx = await api("/treasury?ym=" + t.next_month);
  const nmo = MOIS[+t.next_month.slice(5) - 1];
  const nrows = nx.envelopes.filter(e => !["securite", "remuneration"].includes(e.key)).map(e => `<tr><td>${esc(e.label.split(" (")[0])}</td><td class="n">${eur(e.budget_cents)}</td>
      <td class="n">${eur(e.spent_cents + (e.upcoming_cents || 0))}</td><td class="n ${e.remaining_cents < 0 ? "neg" : "pos"}"><b>${eur(e.remaining_cents)}</b></td></tr>`).join("");
  const cats = dash.categories, mo = +t.month.slice(5), yr = t.month.slice(0, 4);
  const bm = MOIS[+t.base_month.slice(5) - 1];
  const rows = t.envelopes.map(e => {
    const over = e.remaining_cents < 0, pct = Math.min(100, e.used_pct);
    const det = e.categories.map(c => `<tr class="sub" data-p="${e.key}" hidden><td style="padding-left:1.4rem" class="mut">${esc(c.category)}</td><td></td><td></td><td class="n mut">${eur(c.cents)}</td><td></td><td></td></tr>`).join("");
    return `<tr class="env" data-k="${e.key}" style="cursor:pointer"><td><b>${esc(e.label)}</b>${e.categories.length ? " ›" : ""}</td><td class="n">${e.pct} %${e.pct_real != null && e.pct_real !== e.pct ? `<br><span class="mut" style="font-size:.75rem">réel ${e.pct_real} %</span>` : ""}</td><td class="n">${eur(e.budget_cents)}</td>
      <td class="n">${eur(e.spent_cents + (e.upcoming_cents || 0))}</td><td class="n ${over ? "neg" : "pos"}"><b>${eur(e.remaining_cents)}</b></td>
      ${t.cash ? `<td class="n"><b>${eur(e.available_cents)}</b></td>` : ""}
      <td style="width:22%"><div class="bar"><i style="width:${pct}%;background:${over ? "#dc2626" : e.used_pct > 80 ? "#d97706" : "var(--p)"}"></i></div></td></tr>${det}`;
  }).join("");
  const up = t.upcoming.map(u => `<tr><td>${esc(u.label)}</td><td>${u.date ? dfr(u.date) : "vers " + MOIS[+u.debit_month.slice(5) - 1]}</td><td class="mut">${esc(u.category)}</td><td class="n">${eur(u.amount_cents)}</td>
      <td>${u.kind === "prevu" ? `<button class="sec" data-del="${u.id}">Retirer</button>` : u.kind === "urssaf" ? '<a class="btn" href="https://www.autoentrepreneur.urssaf.fr/" target="_blank" rel="noopener">URSSAF ↗</a>' : ""}</td></tr>`).join("");
  el.innerHTML = `<div class="card"><div class="row"><input type="month" id="tm2" value="${t.month}" style="max-width:11rem">
      <span class="mut">Budget = pourcentage de ${t.base_n > 1 ? `la moyenne du CA des ${t.base_n} derniers mois` : `du CA de ${bm}`} (${eur(t.base_ca)}). Chaque dépense compte dans le mois de son prélèvement.</span></div></div>
    ${(() => { const days = t.last_tx_date ? Math.round((new Date(t.today) - new Date(t.last_tx_date)) / 864e5) : null;
      return t.month === cur && days !== null && days >= 3 ? `<div class="card" style="border:2px solid #d97706"><b style="color:#b45309">Ton relevé bancaire s'arrête au ${dfr(t.last_tx_date)} (il y a ${days} jours).</b>
        « Bénéfice actuel » ne compte que ce qui est importé : un prélèvement fait depuis n'apparaît pas encore, et reste dans « à prélever ». Réimporte ton relevé dans <a href="#depot">Dépôt, zone 1</a> : rien n'est compté deux fois.</div>` : ""; })()}
    ${t.month < cur ? "" : t.profit_final_month < 0 ? `<div class="card" style="border:2px solid #dc2626"><b class="neg">⚠ Attention : ${MOIS[mo - 1]} finit dans le rouge (${eur(t.profit_final_month)}) une fois tout prélevé. Ne passe pas de commande de plus.</b></div>` : t.profit_final_month < 5000 ? `<div class="card" style="border:2px solid #d97706"><b style="color:#b45309">Marge très faible : il ne te reste que ${eur(t.profit_final_month)} en ${MOIS[mo - 1]} une fois tout prélevé. Évite toute commande de plus.</b></div>` : ""}
    <div class="grid">
      <div class="card kpi"><div class="l">CA brut de ${MOIS[mo - 1]}</div><div class="v">${eur(t.ca_cur)}</div></div>
      <div class="card kpi"><div class="l">Bénéfice réel sur ventes de ${MOIS[mo - 1]}</div><div class="v ${t.profit_real < 0 ? "neg" : "pos"}">${eur(t.profit_real)}</div><div class="l">${t.profit_real_pct} % du CA · marge sur les ${t.orders_count} commandes (${eur(t.profit_real_orders)}) − frais fixes (${eur(t.profit_real_fixed)}). Compte le stock vendu, pas le stock acheté : c'est le même chiffre que l'onglet Rentabilité.</div></div>
      <div class="card kpi"><div class="l">Bénéfice actuel de ${MOIS[mo - 1]}</div><div class="v ${t.profit_cash < 0 ? "neg" : "pos"}">${eur(t.profit_cash)}</div><div class="l">avec seulement ce qui est déjà prélevé</div></div>
      <div class="card kpi"><div class="l">Bénéfice final de ${MOIS[mo - 1]}</div><div class="v ${t.profit_final_month < 0 ? "neg" : "pos"}">${eur(t.profit_final_month)}</div><div class="l">une fois tout ce qui sera prélevé en ${MOIS[mo - 1]} retiré (${eur(t.upcoming_this_cents)} encore à prélever)</div></div>
      <div class="card kpi"><div class="l">Déjà engagé pour ${MOIS[+t.next_month.slice(5) - 1]}</div><div class="v" style="color:#b45309">${eur(-t.profit_next_start || 0)}</div><div class="l">commandes de ${MOIS[mo - 1]} prélevées en ${MOIS[+t.next_month.slice(5) - 1]} : à couvrir par les ventes de ${MOIS[+t.next_month.slice(5) - 1]}, pas une perte${t.upcoming_later_cents ? ` · ${eur(t.upcoming_later_cents)} plus tard` : ""}</div></div>
      <div class="card kpi"><div class="l">Bénéfice général ${t.general_year} une fois tout payé</div><div class="v ${t.profit_general < 0 ? "neg" : "pos"}">${eur(t.profit_general)}</div><div class="l">résultat de l'année ${eur(t.profit_year)} − ${eur(t.engaged_all_cents)} déjà engagés et pas encore prélevés. Ne dépend pas du mois affiché.</div></div>
      <div class="card kpi"><div class="l">Encore à payer</div><div class="v">${eur(t.upcoming_total)}</div><div class="l">${t.upcoming.length} prélèvement(s) à venir</div></div></div>
    <div class="card"><h2>Argent disponible sur mon compte</h2>
      <div class="row" style="flex-wrap:wrap"><label style="margin:0">Solde actuel de mes comptes (€)<br><input id="cb" inputmode="decimal" size="9" value="${t.cash ? t.cash.balance_cents / 100 : ""}"></label>
        <button class="pri" id="cbs">Enregistrer</button></div>
      ${t.cash ? `<p class="mut" style="font-size:.9rem">Saisi le ${t.cash.date ? dfr(t.cash.date) : "?"}. ${eur(t.cash.balance_cents)} − ${eur(t.cash.owed_cents)} d'URSSAF/cotisations à garder − ${eur(t.cash.engaged_cents)} de commandes déjà engagées =
        <b class="${t.cash.free_cents < 0 ? "neg" : "pos"}">${eur(t.cash.free_cents)} réellement libres</b>${t.cash.free_cents < 0 ? " (tu es à découvert une fois tout payé)" : ""}.
        La colonne « Dispo sur le compte » du tableau ci-dessous répartit cet argent entre les enveloppes, sans dépasser le budget restant de chacune.${t.cash.unassigned_cents ? ` ${eur(t.cash.unassigned_cents)} ne sont affectés à aucune enveloppe.` : ""}</p>`
        : '<p class="mut" style="font-size:.9rem">Entre le solde de tes comptes (Banque Populaire + Fortuneo + Amex) pour voir combien tu peux dépenser dans chaque enveloppe : stock, pub, rémunération…</p>'}</div>
    <div class="card"><h2>Budget de ${nmo} (déjà engagé)</h2><div class="tw"><table>
      <tr><th>Enveloppe</th><th class="n">Budget</th><th class="n">Déjà engagé</th><th class="n">Il reste</th></tr>${nrows}</table></div>
      <p class="mut" style="font-size:.85rem">Les commandes que tu passes maintenant et qui seront prélevées en ${nmo} comptent ici. Budget = pourcentage de la moyenne du CA des derniers mois (${eur(nx.base_ca)}).</p></div>
    <div class="card"><h2>Du CA brut au bénéfice net</h2><div class="tw"><table>
      <tr><th>Enveloppe</th><th class="n">%</th><th class="n">Budget</th><th class="n">Dépensé + à venir</th><th class="n">Il reste</th>${t.cash ? '<th class="n">Dispo sur le compte</th>' : ""}<th></th></tr>
      <tr><td><b>CA brut du mois</b></td><td></td><td class="n"></td><td class="n"><b>${eur(t.ca_cur)}</b></td><td></td>${t.cash ? "<td></td>" : ""}<td></td></tr>
      ${rows}
      <tr><th colspan="3">Bénéfice actuel (déjà prélevé)</th><th class="n" colspan="3">${eur(t.profit_cash)}</th></tr>
      <tr><th colspan="3">Bénéfice final du mois (prélevé en ${MOIS[mo - 1]})</th><th class="n" colspan="3">${eur(t.profit_final_month)} <span class="mut">(cotisations dues ${eur(t.levies_cur)} comprises)</span></th></tr>
      <tr><th colspan="3">Déjà engagé pour le mois suivant</th><th class="n" colspan="3">${eur(-t.profit_next_start || 0)}</th></tr></table></div>
      <p class="mut" style="font-size:.85rem">Touche une enveloppe pour voir ses catégories. Rouge = budget dépassé.</p>
      <details><summary>Modifier les pourcentages (total ${t.pct_total} %)</summary><div class="row" style="flex-wrap:wrap">
        ${t.envelopes.map(e => `<label style="margin:.3rem">${esc(e.label.split(" (")[0])}<br>${`<input data-b="budget_${e.key}" value="${e.pct}" size="4" inputmode="decimal"> %`}</label>`).join("")}
        <button class="pri" id="bs">Enregistrer</button></div></details></div>
    <div class="card"><h2>À venir</h2>${up ? `<div class="tw"><table><tr><th>Libellé</th><th>Prélèvement prévu</th><th>Catégorie</th><th class="n">Montant</th><th></th></tr>${up}</table></div>` : '<p class="mut">Rien à venir.</p>'}
      <h3>Ajouter une commande payée plus tard</h3><div class="row" style="flex-wrap:wrap">
        <input id="pl" placeholder="Ex. Commande Denerle" style="flex:1;min-width:10rem"><input id="pa" placeholder="Montant €" size="8" inputmode="decimal">
        <label style="margin:0">Commande<input type="date" id="po" value="${now.toISOString().slice(0, 10)}"></label>
        <label style="margin:0">Prélevée le<input type="date" id="pd"></label>
        <select id="pc">${cats.map(c => `<option ${c === "Achats de marchandises" ? "selected" : ""}>${esc(c)}</option>`).join("")}</select>
        <button class="pri" id="pb">Ajouter</button></div>
      <p class="mut" style="font-size:.85rem">Elle disparaît toute seule de cette liste quand le prélèvement de même montant apparaît dans ta banque. Les PDF de commande déposés dans Justificatifs et pas encore prélevés y figurent aussi.</p></div>`;
  $("#tm2").onchange = () => { el.dataset.m = $("#tm2").value || cur; pTreso(el); };
  el.querySelectorAll("tr.env").forEach(tr => tr.onclick = () => el.querySelectorAll(`tr.sub[data-p="${tr.dataset.k}"]`).forEach(r => r.hidden = !r.hidden));
  el.querySelectorAll("[data-del]").forEach(b => b.onclick = guard(async () => { await api("/planned/" + b.dataset.del, {method: "DELETE"}); pTreso(el); }));
  $("#pb").onclick = guard(async () => {
    const euros = parseFloat($("#pa").value.replace(",", "."));
    await api("/planned", {method: "POST", json: {label: $("#pl").value, euros, order_date: $("#po").value, debit_date: $("#pd").value || null, category: $("#pc").value}});
    toast("Ajouté"); pTreso(el); });
  $("#cbs").onclick = guard(async () => {
    await api("/settings", {method: "PUT", json: {cash_balance: $("#cb").value.trim(), cash_balance_date: now.toISOString().slice(0, 10)}});
    toast("Solde enregistré"); pTreso(el); });
  $("#bs").onclick = guard(async () => {
    const body = {}; el.querySelectorAll("[data-b]").forEach(i => body[i.dataset.b] = i.value);
    await api("/settings", {method: "PUT", json: body}); toast("Enregistré"); pTreso(el); });
}


// ---------- Menu d'accueil ZenAquatique ----------
async function pHub(el) {
  let st = null; try { st = await api("/stock"); } catch {}
  const sub = !st ? "" : st.reorder_count ? `<span class="tag bad">${st.reorder_count} à recommander</span>` : st.items.length ? "Tout est en ordre" : "Pas encore d'articles";
  el.innerHTML = `<div class="hub">
    <a class="hubt" href="#dash"><span>💶</span><b>Comptabilité</b><small>Résultat, trésorerie, URSSAF, rentabilité</small></a>
    <a class="hubt" href="#stockdash"><span>📦</span><b>Gestion des stocks</b><small>Suivi, seuils, à recommander</small><small>${sub}</small></a></div>`;
}

// ---------- Gestion des stocks ----------
const qn = v => { const x = parseFloat(String(v).replace(",", ".")); return isNaN(x) ? 0 : x; };
let STOCK_CAT = "", STOCK_Q = "";

async function pStock(el) {
  const d = await api("/stock");
  const cats = d.categories;
  const catOpts = sel => Object.entries(cats).map(([k, v]) => `<option value="${k}" ${k === sel ? "selected" : ""}>${esc(v)}</option>`).join("");
  const q = STOCK_Q.trim().toLowerCase();
  const shown = d.items.filter(i => (!STOCK_CAT || i.category === STOCK_CAT) && (!q || i.name.toLowerCase().includes(q)));
  const row = i => `<div class="si" data-id="${i.id}"><div class="sn"><b>${esc(i.name)}</b> ${i.to_reorder ? '<span class="tag bad">à recommander</span>' : ""}</div>
    <div class="sctl"><span class="sqty"><button class="sec" data-adj="-1" title="Retirer 1">−</button><input data-f="qty" value="${i.qty}" size="4" inputmode="decimal" style="text-align:center"><button class="sec" data-adj="1" title="Ajouter 1">+</button></span>
      <label class="smin"><input data-f="min_qty" value="${i.min_qty || ""}" placeholder="Seuil" size="3" inputmode="decimal" title="Seuil d'alerte"></label>
      <button class="pri" data-sv="${i.id}">OK</button><button class="sec" data-more="${i.id}">⋯</button></div>
    <div class="sd" hidden><div class="row" style="flex-wrap:wrap">
      <label style="margin:.2rem">Catégorie<br><select data-f="category">${catOpts(i.category)}</select></label>
      <label style="margin:.2rem">Quantité cible<br><input data-f="target_qty" value="${i.target_qty || ""}" placeholder="0" size="4" inputmode="decimal"></label>
      <label style="margin:.2rem">Fournisseur<br><input data-f="supplier" value="${esc(i.supplier)}" size="12"></label>
      <label style="margin:.2rem">Note<br><input data-f="note" value="${esc(i.note)}" size="14"></label>
      <button class="sec" data-hist="${i.id}">📈 Courbe</button><button class="sec" data-del="${i.id}">Supprimer</button></div><div class="hist" data-for="${i.id}"></div>
      <p class="mut" style="font-size:.8rem;margin:.2rem">${i.unit_cost_cents ? "Coût d'achat connu : " + eur(i.unit_cost_cents) + " l'unité. " : ""}Mis à jour ${i.updated_at ? esc(i.updated_at.replace("T", " ")) : "?"} (${esc(i.source)}).</p></div></div>`;
  el.innerHTML = `${d.reorder_count ? `<div class="alert warning"><b>${d.reorder_count} article(s) à recommander</b> — <a href="#reorder">voir la liste</a></div>` : ""}
    <div class="card"><div class="row" style="flex-wrap:wrap">
      <input id="sq" placeholder="Chercher un article…" value="${esc(STOCK_Q)}" style="flex:1;min-width:9rem">
      <select id="sc"><option value="">Toutes les catégories</option>${Object.entries(cats).map(([k, v]) => `<option value="${k}" ${k === STOCK_CAT ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></div>
      ${d.items.length ? `<div class="slist">${shown.map(row).join("") || '<p class="mut">Aucun article ne correspond.</p>'}</div>
      <p class="mut" style="font-size:.85rem">Seuil = quantité en dessous de laquelle l'article passe dans « À recommander » (0 = pas d'alerte). Touche « ⋯ » pour la catégorie, la quantité cible et le fournisseur.</p>`
        : `<p class="mut">Aucun article pour l'instant. Ajoute-en un ci-dessous, ou branche ton tableur dans <a href="#stockset">Source et réglages</a>.</p>`}</div>
    <div class="card"><h2>Ajouter un article</h2><div class="row" style="flex-wrap:wrap">
      <input id="an" placeholder="Nom de l'article" style="flex:1;min-width:10rem"><select id="ac">${catOpts("plantes")}</select>
      <input id="aq" placeholder="Stock" size="5" inputmode="decimal"><input id="am" placeholder="Seuil" size="5" inputmode="decimal"><button class="pri" id="ab">Ajouter</button></div></div>`;
  const rerender = () => pStock(el);
  el.querySelector("#sq").oninput = e => { STOCK_Q = e.target.value; clearTimeout(el._t); el._t = setTimeout(() => { rerender().then(() => { const i = el.querySelector("#sq"); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }); }, 250); };
  el.querySelector("#sc").onchange = e => { STOCK_CAT = e.target.value; rerender(); };
  const collect = id => {
    const a = el.querySelector(`.si[data-id="${id}"]`), b = a.querySelector(".sd");
    const it = d.items.find(x => x.id == id), g = (r, f) => r.querySelector(`[data-f="${f}"]`).value;
    return {id: +id, name: it.name, unit: it.unit, qty: qn(g(a, "qty")), min_qty: qn(g(a, "min_qty")), target_qty: qn(g(b, "target_qty")),
            category: g(b, "category"), supplier: g(b, "supplier"), note: g(b, "note")};
  };
  el.querySelectorAll("[data-sv]").forEach(b => b.onclick = guard(async () => { await api("/stock", {method: "POST", json: collect(b.dataset.sv)}); toast("Enregistré"); rerender(); }));
  el.querySelectorAll("[data-adj]").forEach(b => b.onclick = guard(async () => {
    const id = b.closest(".si").dataset.id, inp = b.closest(".si").querySelector('[data-f="qty"]');
    inp.value = Math.max(0, qn(inp.value) + +b.dataset.adj); await api("/stock", {method: "POST", json: collect(id)}); rerender();
  }));
  el.querySelectorAll("[data-more]").forEach(b => b.onclick = () => { const r = el.querySelector(`.si[data-id="${b.dataset.more}"] .sd`); r.hidden = !r.hidden; });
  el.querySelectorAll("[data-hist]").forEach(b => b.onclick = guard(async () => {
    const box = el.querySelector(`.hist[data-for="${b.dataset.hist}"]`);
    if (box.innerHTML) { box.innerHTML = ""; return; }
    const h = await api(`/stock/${b.dataset.hist}/history`), dt = x => x.slice(8) + "/" + x.slice(5, 7);
    box.innerHTML = `<h3 style="font-size:.95rem;margin:.5rem 0 .2rem">Évolution de « ${esc(h.name)} »</h3>
      ${h.points.length < 2 ? '<p class="mut" style="font-size:.85rem">Pas encore assez d\'historique (une photo par jour minimum) : la courbe se dessinera dès que ce stock aura été relevé deux jours différents.</p>' : ""}
      ${lineSvg(h.points.map(p => ({day: p.day, v: p.qty})), "#0b6e8a", v => Math.round(v * 10) / 10)}
      <p class="mut" style="font-size:.85rem">Stock ${h.qty}${h.min_qty ? " · seuil " + h.min_qty : ""} · ${h.sold_90} vendu(s) sur 90 jours.</p>
      ${h.moves.length ? `<div class="tw"><table><tr><th>Jour</th><th class="n">Avant → après</th></tr>${h.moves.map(m => `<tr><td>${dt(m.day)}</td><td class="n ${m.delta < 0 ? "neg" : "pos"}">${m.from} → ${m.to} (${m.delta > 0 ? "+" : ""}${m.delta})</td></tr>`).join("")}</table></div>` : ""}`;
  }));
  el.querySelectorAll("[data-del]").forEach(b => b.onclick = guard(async () => {
    if (!confirm("Supprimer cet article du suivi ? Il ne sera pas recréé par la synchronisation du tableur (tu pourras le réafficher dans Réglages).")) return; await api("/stock/" + b.dataset.del, {method: "DELETE"}); rerender();
  }));
  el.querySelector("#ab").onclick = guard(async () => {
    await api("/stock", {method: "POST", json: {name: el.querySelector("#an").value, category: el.querySelector("#ac").value, qty: qn(el.querySelector("#aq").value), min_qty: qn(el.querySelector("#am").value)}});
    toast("Article ajouté"); rerender();
  });
}

async function pReorder(el) {
  const d = await api("/stock");
  const r = d.reorder;
  const text = r.map(i => `- ${i.name} : ${i.suggested_qty}${i.supplier ? " (" + i.supplier + ")" : ""}`).join("\n");
  el.innerHTML = `<div class="card"><h2>À recommander${r.length ? " (" + r.length + ")" : ""}</h2>
    ${r.length ? `<div class="tw"><table><tr><th>Article</th><th class="n">Stock</th><th class="n">Seuil</th><th class="n">Conseillé</th><th class="n">Coût estimé</th></tr>
      ${r.map(i => `<tr><td><b>${esc(i.name)}</b>${i.supplier ? `<br><span class="mut">${esc(i.supplier)}</span>` : ""}</td><td class="n ${i.qty <= 0 ? "neg" : ""}">${i.qty}</td><td class="n">${i.min_qty}</td>
        <td class="n"><b>${i.suggested_qty}</b></td><td class="n">${i.suggested_cost_cents != null ? eur(i.suggested_cost_cents) : "—"}</td></tr>`).join("")}
      <tr><th colspan="4">Total estimé (articles dont le coût est connu)</th><th class="n">${eur(d.reorder_cost_cents)}</th></tr></table></div>
      <p><button class="pri" id="cp">Copier la liste</button></p>
      <p class="mut" style="font-size:.85rem">Quantité conseillée = quantité cible − stock, ou, sans cible, le double du seuil − stock. Les plus urgents sont en haut.</p>`
      : `<p class="mut">${d.items.some(i => i.min_qty) ? "Rien à recommander : tous tes articles sont au-dessus de leur seuil. ✅" : "Tu n'as réglé aucun seuil. Dans <a href=\"#stock\">Suivi des stocks</a>, mets un seuil minimum à côté des articles à surveiller."}</p>`}</div>`;
  const cp = el.querySelector("#cp");
  if (cp) cp.onclick = guard(async () => { await navigator.clipboard.writeText(text); toast("Liste copiée"); });
}

async function pStockSet(el) {
  const d = await api("/stock"), c = d.conf;
  el.innerHTML = `<div class="card"><h2>Source du stock : mon tableur</h2>
    <p class="mut">Colle ici le lien de ton tableur Google Sheets. L'application le relit toute seule toutes les 6 heures.</p>
    <label>Lien du tableur (CSV)</label><input id="su" value="${esc(c.url)}" placeholder="https://docs.google.com/spreadsheets/d/…/edit?gid=…" style="width:100%">
    <div class="row" style="flex-wrap:wrap"><label style="margin:.2rem">Colonne « article » (facultatif)<br><input id="sn" value="${esc(c.col_name)}" placeholder="détecté automatiquement"></label>
      <label style="margin:.2rem">Colonne « stock » (facultatif)<br><input id="sq2" value="${esc(c.col_qty)}" placeholder="détecté automatiquement"></label></div>
    <p><button class="pri" id="ss">Enregistrer</button> <button class="sec" id="sy">Synchroniser maintenant</button></p>
    <p class="mut" style="font-size:.85rem">${c.last_sync ? `Dernière lecture : ${esc(c.last_sync.replace("T", " "))} — ${esc(c.last_msg)}` : "Pas encore de lecture."}</p>
    <details><summary>Comment obtenir ce lien (Google Sheets)</summary><p class="mut" style="font-size:.9rem">Dans ton tableur : <b>Partager</b> › Accès général › <b>« Tous les utilisateurs disposant du lien »</b>, rôle <b>Lecteur</b>, puis copie le lien de la barre d'adresse (celui qui finit par <code>edit?gid=…</code>) : l'application le transforme toute seule. Seule la feuille dont le lien porte le « gid » est lue. Ne partage qu'un tableur sans nom de client.</p></details></div>
    <div class="card"><h2>Ou coller le tableau</h2><p class="mut">Copie les lignes de ton tableur (avec la ligne d'en-têtes) et colle-les ici.</p>
    <textarea id="st" rows="6" style="width:100%" placeholder="Produit;Stock&#10;Egeria densa;12"></textarea>
    <p><button class="sec" id="si">Importer</button></p></div>
    ${d.ignored.length ? `<div class="card"><h2>Articles masqués</h2><p class="mut" style="font-size:.85rem">Supprimés du suivi : la synchronisation du tableur les ignore.</p>${d.ignored.map(x => `<div class="row" style="justify-content:space-between;margin:.3rem 0"><span>${esc(x.name)}</span><button class="sec" data-unig="${esc(x.key)}">Réafficher</button></div>`).join("")}</div>` : ""}
    <div class="card"><h2>Rappels sur ton téléphone</h2><p class="mut">Deux types de notifications : une <b>dès qu'un article passe sous son seuil</b> (une seule fois par passage), et un <b>récapitulatif chaque samedi vers 9 h</b> de tout ce qu'il y a à recommander. À activer sur chaque appareil. Sur iPhone, l'application doit d'abord être ajoutée à l'écran d'accueil.</p>
      <p id="pst" class="mut"></p><p><button class="pri" id="pon">Activer sur cet appareil</button> <button class="sec" id="ptest">Envoyer un test</button> <button class="sec" id="poff">Désactiver ici</button></p></div>`;
  initPush(el);
  el.querySelectorAll("[data-unig]").forEach(b => b.onclick = guard(async () => { await api("/stock/ignored/" + encodeURIComponent(b.dataset.unig), {method: "DELETE"}); toast("Réaffiché (visible à la prochaine synchro)"); pStockSet(el); }));
  el.querySelector("#ss").onclick = guard(async () => {
    await api("/stock/settings", {method: "PUT", json: {url: el.querySelector("#su").value, col_name: el.querySelector("#sn").value, col_qty: el.querySelector("#sq2").value}});
    toast("Enregistré"); pStockSet(el);
  });
  el.querySelector("#sy").onclick = guard(async () => {
    await api("/stock/settings", {method: "PUT", json: {url: el.querySelector("#su").value, col_name: el.querySelector("#sn").value, col_qty: el.querySelector("#sq2").value}});
    try { const r = await api("/stock/sync", {method: "POST"}); toast(`${r.created} créés, ${r.updated} mis à jour`); } finally { pStockSet(el); }
  });
  el.querySelector("#si").onclick = guard(async () => { const r = await api("/stock/import", {method: "POST", json: {text: el.querySelector("#st").value}}); toast(`${r.created} créés, ${r.updated} mis à jour`); pStockSet(el); });
}


async function pThresholds(el) {
  const weeks = +(el.dataset.w || 2);
  const ratio = +(el.dataset.r || 1.25);
  const rows = await api("/stock/suggest?weeks=" + weeks + "&ratio=" + ratio);
  const sold = rows.filter(r => r.sold > 0).sort((a, b) => b.sold - a.sold);
  const none = rows.length - sold.length;
  el.innerHTML = `<div class="card"><h2>Seuils proposés d'après tes ventes</h2>
    <p class="mut">Seuil = ce que tu vends en <b>${weeks} semaines</b> (ventes des 90 derniers jours) ; cible = le seuil × ${String(ratio).replace(".", ",")}. Les packs ne sont pas décomptés article par article. Les articles jamais vendus ne reçoivent aucun seuil (${none}). Corrige les chiffres si besoin, puis valide.</p>
    <p><label>Couvrir <select id="tw">${[1, 2, 3, 4, 6].map(w => `<option ${w === weeks ? "selected" : ""}>${w}</option>`).join("")}</select> semaines de ventes · cible = seuil × <select id="tr">${[1.25, 1.5, 2].map(x => `<option ${x === ratio ? "selected" : ""}>${x}</option>`).join("")}</select></label></p>
    ${sold.length ? `<div class="slist">${sold.map(r => `<div class="si" data-id="${r.id}"><div class="sn"><b>${esc(r.name)}</b> <span class="mut">${r.sold} vendus · stock ${r.qty}${r.min_qty ? " · seuil actuel " + r.min_qty : ""}</span></div>
      <div class="sctl"><label class="smin">Seuil <input data-f="min" value="${r.suggest_min}" inputmode="decimal"></label><label class="smin">Cible <input data-f="tg" value="${r.suggest_target}" inputmode="decimal"></label></div></div>`).join("")}</div>
      <p><button class="pri" id="ta">Appliquer ces seuils (${sold.length} articles)</button></p>` : `<p class="mut">Aucune vente retrouvée sur les 90 derniers jours : importe d'abord tes commandes (Dépôt).</p>`}</div>`;
  el.querySelector("#tw").onchange = e => { el.dataset.w = e.target.value; pThresholds(el); };
  el.querySelector("#tr").onchange = e => { el.dataset.r = e.target.value; pThresholds(el); };
  const b = el.querySelector("#ta");
  if (b) b.onclick = guard(async () => {
    const items = [...el.querySelectorAll(".si")].map(r => ({id: +r.dataset.id, min_qty: qn(r.querySelector('[data-f="min"]').value), target_qty: qn(r.querySelector('[data-f="tg"]').value)}));
    const r = await api("/stock/apply", {method: "POST", json: {items}}); toast(`${r.updated} seuils enregistrés`); location.hash = "#reorder";
  });
}


function lineSvg(pts, color, fmt) {
  if (!pts.length) return '<p class="mut">Pas encore d\'historique.</p>';
  const W = 340, H = 120, X0 = 30, vals = pts.map(p => p.v), hi = Math.max(1, ...vals), lo = 0;
  const xx = i => X0 + (pts.length === 1 ? (W - X0) / 2 : i * (W - X0) / (pts.length - 1)), yy = v => 8 + (hi - v) / (hi - lo) * H;
  const grid = [0, .5, 1].map(t => { const v = lo + (hi - lo) * t; return `<line x1="${X0}" x2="${W + 8}" y1="${yy(v)}" y2="${yy(v)}" stroke="#e3e9ec"/><text x="${X0 - 3}" y="${yy(v) + 3}" font-size="7" text-anchor="end" fill="#6a7c84">${fmt(v)}</text>`; }).join("");
  const d = x => x.slice(8) + "/" + x.slice(5, 7);
  const first = `<text x="${X0}" y="${H + 24}" font-size="7.5" fill="#6a7c84">${d(pts[0].day)}</text>`, last = pts.length > 1 ? `<text x="${W + 8}" y="${H + 24}" font-size="7.5" text-anchor="end" fill="#6a7c84">${d(pts[pts.length - 1].day)}</text>` : "";
  return `<svg viewBox="0 0 ${W + 12} ${H + 30}" width="100%">${grid}${first}${last}<polyline fill="none" stroke="${color}" stroke-width="2" points="${pts.map((p, i) => xx(i) + "," + yy(p.v)).join(" ")}"/>` +
    pts.map((p, i) => `<circle cx="${xx(i)}" cy="${yy(p.v)}" r="2.4" fill="${color}"><title>${d(p.day)} : ${fmt(p.v)}</title></circle>`).join("") + "</svg>";
}
function barRows(rows, fmt, color) {
  const mx = Math.max(1, ...rows.map(r => r.v));
  return rows.map(r => `<div style="margin:.35rem 0"><div style="display:flex;justify-content:space-between;font-size:.9rem"><span>${esc(r.l)}</span><b>${fmt(r.v)}</b></div><div style="background:#e8f0f3;border-radius:4px;height:.55rem"><div style="width:${Math.max(2, r.v / mx * 100)}%;background:${color};height:100%;border-radius:4px"></div></div></div>`).join("");
}

async function pStockDash(el) {
  const d = await api("/stock/dashboard");
  if (!d.items_count) { el.innerHTML = `<div class="card"><p class="mut">Aucun article pour l'instant. Ajoute-en dans <a href="#stock">Suivi</a> ou branche ton tableur dans <a href="#stockset">Réglages</a>.</p></div>`; return; }
  const k = (v, l, c) => `<div class="kpi"><b ${c ? `class="${c}"` : ""}>${v}</b><small>${l}</small></div>`;
  const dt = x => x.slice(8) + "/" + x.slice(5, 7);
  el.innerHTML = `<div class="kpis">${k(d.units, "unités en stock")}${k(eur(d.value_cents), "valeur au coût" + (d.unpriced ? ` (${d.unpriced} sans coût)` : ""))}${k(d.out_of_stock, "en rupture (articles qui se vendent)", d.out_of_stock ? "neg" : "")}${k(d.reorder_count, "à recommander (≈ " + eur(d.reorder_cost_cents) + ")", d.reorder_count ? "neg" : "")}</div>
    <div class="card"><h2>Évolution du stock</h2>${d.series.length < 2 ? '<p class="mut" style="font-size:.85rem">L\'historique commence aujourd\'hui : une photo du stock est prise à chaque mise à jour (toutes les 6 h avec le tableur). Le graphique se remplira au fil des jours.</p>' : ""}
      <h3 style="font-size:.95rem;margin:.4rem 0">Unités</h3>${lineSvg(d.series.map(x => ({day: x.day, v: x.units})), "#0b6e8a", v => Math.round(v))}
      <h3 style="font-size:.95rem;margin:.4rem 0">Valeur au coût (€)</h3>${lineSvg(d.series.map(x => ({day: x.day, v: x.value_cents})), "#16a34a", v => Math.round(v / 100) + " €")}</div>
    <div class="card"><h2>Par catégorie</h2>${barRows(d.categories.map(c => ({l: `${c.label} · ${c.count} articles`, v: c.units})), v => v + " u.", "#0b6e8a")}
      <div class="tw"><table><tr><th>Catégorie</th><th class="n">Unités</th><th class="n">Valeur au coût</th><th class="n">Sans coût</th><th class="n">Ruptures</th></tr>${d.categories.map(c => `<tr><td>${esc(c.label)}</td><td class="n">${c.units}</td><td class="n">${eur(c.value_cents)}</td><td class="n ${c.unpriced ? "neg" : ""}">${c.unpriced}</td><td class="n ${c.out ? "neg" : ""}">${c.out}</td></tr>`).join("")}</table></div>
      <p class="mut" style="font-size:.85rem">Valeur = quantité × coût d'achat de ta compta (jamais le prix de vente). Un article en stock sans coût compte pour 0 €.</p></div>
    ${d.unpriced_items.length ? `<div class="card"><h2>Articles sans coût d'achat (${d.unpriced})</h2><p class="mut" style="font-size:.85rem">En stock mais sans coût dans <a href="#couts">Coûts produits</a> : ils ne comptent pas dans la valeur. Le nom doit correspondre au nom du produit (ou à un de ses alias).</p><div class="tw"><table><tr><th>Article</th><th class="n">Stock</th></tr>${d.unpriced_items.map(x => `<tr><td>${esc(x.name)}</td><td class="n">${x.qty}</td></tr>`).join("")}</table></div></div>` : ""}
    <div class="card"><h2>Bientôt en rupture</h2><p class="mut" style="font-size:.85rem">Nombre de jours que tient le stock au rythme des ventes des 90 derniers jours.</p>
      ${d.cover.length ? `<div class="tw"><table><tr><th>Article</th><th class="n">Stock</th><th class="n">Vendus 90 j</th><th class="n">Tient</th></tr>${d.cover.map(c => `<tr><td>${esc(c.name)}</td><td class="n">${c.qty}</td><td class="n">${c.sold}</td><td class="n ${c.days <= 7 ? "neg" : ""}"><b>${c.days <= 0 ? "rupture" : c.days + " j"}</b></td></tr>`).join("")}</table></div>` : '<p class="mut">Pas de vente retrouvée.</p>'}</div>
    <div class="card"><h2>Stock qui dort</h2><p class="mut" style="font-size:.85rem">En stock mais sans aucune vente en 90 jours : ${d.dormant_count} article(s)${d.dormant_value_cents ? ", ≈ " + eur(d.dormant_value_cents) + " immobilisés" : ""}. Attention aux plantes et crevettes, qui ne se gardent pas.</p>
      ${d.dormant.length ? `<div class="tw"><table><tr><th>Article</th><th class="n">Stock</th><th class="n">Valeur</th></tr>${d.dormant.map(x => `<tr><td>${esc(x.name)}</td><td class="n">${x.qty}</td><td class="n">${x.value_cents ? eur(x.value_cents) : "—"}</td></tr>`).join("")}</table></div>` : ""}</div>
    <div class="card"><h2>Derniers mouvements</h2>${d.moves.length ? `<div class="tw"><table><tr><th>Jour</th><th>Article</th><th class="n">Avant → après</th></tr>${d.moves.map(m => `<tr><td>${dt(m.day)}</td><td>${esc(m.name)}</td><td class="n ${m.delta < 0 ? "neg" : "pos"}">${m.from} → ${m.to} (${m.delta > 0 ? "+" : ""}${m.delta})</td></tr>`).join("")}</table></div>` : '<p class="mut" style="font-size:.85rem">Aucun mouvement enregistré pour l\'instant : ils apparaîtront dès que le stock changera entre deux mises à jour.</p>'}</div>`;
}


function b64u(s) { const p = "=".repeat((4 - s.length % 4) % 4), r = atob((s + p).replace(/-/g, "+").replace(/_/g, "/")); return Uint8Array.from(r, c => c.charCodeAt(0)); }
async function initPush(el) {
  const st = el.querySelector("#pst"), on = el.querySelector("#pon"), off = el.querySelector("#poff"), test = el.querySelector("#ptest");
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) { st.textContent = "Ce navigateur ne gère pas les notifications (sur iPhone : ajoute d'abord l'application à l'écran d'accueil)."; on.hidden = off.hidden = test.hidden = true; return; }
  const reg = await navigator.serviceWorker.ready, cur = await reg.pushManager.getSubscription();
  st.textContent = cur ? "✅ Notifications activées sur cet appareil." : Notification.permission === "denied" ? "Notifications bloquées dans les réglages du navigateur pour ce site." : "Pas encore activées sur cet appareil.";
  on.hidden = !!cur; off.hidden = !cur; test.hidden = !cur;
  on.onclick = guard(async () => {
    if (await Notification.requestPermission() !== "granted") { toast("Autorisation refusée"); return; }
    const {key} = await api("/push/key");
    const sub = await reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: b64u(key)});
    await api("/push/subscribe", {method: "POST", json: sub.toJSON()}); toast("Notifications activées"); initPush(el);
  });
  off.onclick = guard(async () => { const s = await reg.pushManager.getSubscription(); if (s) { await api("/push/unsubscribe", {method: "POST", json: {endpoint: s.endpoint}}); await s.unsubscribe(); } toast("Désactivées"); initPush(el); });
  test.onclick = guard(async () => { const r = await api("/push/test", {method: "POST"}); toast(r.sent ? "Test envoyé" : "Envoi impossible : " + ((r.errors || [])[0] || (r.removed ? "cet appareil n'était plus valide, réactive-le" : "raison inconnue"))); });
}


async function renderExport(c) {
  const x = await api("/export");
  c.innerHTML = `<h2>Export Excel et Google Sheet (chaque jour à 7 h)</h2>
    <p class="mut">Ventes par produit et par mois, coûts d'achat, prix de vente, marges, stocks et mouvements de stock, mis à jour tout seuls chaque matin. Sans noms de clients ni lignes bancaires.</p>
    <p class="${x.last_at ? (x.last_ok ? "pos" : "neg") : "mut"}" style="font-size:.9rem">${x.last_at ? `Dernière mise à jour : ${esc(x.last_at.replace("T", " ").slice(0, 16))} — ${esc(x.last_msg)}` : "Jamais exécuté."}</p>
    <p><button class="pri" id="xr">Mettre à jour maintenant</button> <a class="btn" href="/api/export/download">Télécharger l'Excel</a></p>
    <h3 style="font-size:1rem;margin:1rem 0 .3rem">Google Sheet</h3>
    <label>Lien du Google Sheet</label><input id="xs" value="${x.sheet ? "https://docs.google.com/spreadsheets/d/" + esc(x.sheet) + "/edit" : ""}" placeholder="https://docs.google.com/spreadsheets/d/…/edit" style="width:100%">
    <label>Nom de l'onglet où écrire</label><input id="xt" value="${esc(x.tab)}" style="width:100%">
    <p class="mut" style="font-size:.85rem">Seul cet onglet est effacé et réécrit chaque jour. Tes autres onglets ne sont jamais touchés.</p>
    <p><button class="sec" id="xsv">Enregistrer</button> ${x.stock_sheet && x.stock_sheet !== x.sheet ? '<button class="sec" id="xsame">Utiliser le même Google Sheet que le stock</button>' : ""}</p>
    <p class="${x.has_key ? "pos" : "mut"}" style="font-size:.9rem">${x.has_key ? `✅ Clé enregistrée. Partage ton Google Sheet en <b>Éditeur</b> avec : <b>${esc(x.email)}</b>` : "Aucune clé enregistrée : l'Excel est créé, mais le Google Sheet ne peut pas être mis à jour."}</p>
    <details ${x.has_key ? "" : "open"}><summary>${x.has_key ? "Remplacer ou retirer la clé" : "Comment connecter ton Google Sheet"}</summary>
      <ol class="mut" style="font-size:.9rem;padding-left:1.2rem"><li>Sur <b>console.cloud.google.com</b> : crée un projet, puis <b>Bibliothèque d'API › Google Sheets API › Activer</b>.</li>
        <li><b>IAM et administration › Comptes de service › Créer</b> (un nom au choix, aucun rôle nécessaire).</li>
        <li>Ouvre ce compte › <b>Clés › Ajouter une clé › JSON</b> : un fichier est téléchargé.</li>
        <li>Ouvre ce fichier (Bloc-notes), copie tout son contenu et colle-le ci-dessous, ici uniquement (jamais dans un chat).</li>
        <li>Dans ton Google Sheet : <b>Partager</b> › colle l'adresse e-mail du compte de service › <b>Éditeur</b>.</li></ol>
      <textarea id="xk" rows="4" style="width:100%" placeholder='{"type": "service_account", …}' autocomplete="off"></textarea>
      <p><button class="sec" id="xkv">Enregistrer la clé</button> ${x.has_key ? '<button class="sec" id="xkd">Retirer la clé</button>' : ""}</p>
      <p class="mut" style="font-size:.85rem">La clé reste sur ton serveur et n'est plus jamais affichée.</p></details>`;
  c.querySelector("#xr").onclick = guard(async () => {
    await api("/export/settings", {method: "PUT", json: {sheet: c.querySelector("#xs").value, tab: c.querySelector("#xt").value}});   // enregistre d'abord ce qui est tapé
    const r = await api("/export/run", {method: "POST"}); toast(r.ok ? "Export terminé" : "Export incomplet"); renderExport(c); });
  c.querySelector("#xsv").onclick = guard(async () => { await api("/export/settings", {method: "PUT", json: {sheet: c.querySelector("#xs").value, tab: c.querySelector("#xt").value}}); toast("Enregistré"); renderExport(c); });
  c.querySelector("#xkv").onclick = guard(async () => { const v = c.querySelector("#xk").value; if (!v.trim()) return toast("Colle le contenu du fichier JSON");
    const r = await api("/export/key", {method: "PUT", json: {json_key: v}}); c.querySelector("#xk").value = ""; toast("Clé enregistrée"); renderExport(c); });
  const same = c.querySelector("#xsame"); if (same) same.onclick = guard(async () => { await api("/export/settings", {method: "PUT", json: {sheet: x.stock_sheet, tab: c.querySelector("#xt").value}}); toast("Lien repris du stock"); renderExport(c); });
  const d = c.querySelector("#xkd"); if (d) d.onclick = guard(async () => { if (!confirm("Retirer la clé du serveur ?")) return; await api("/export/key", {method: "DELETE"}); renderExport(c); });
}
