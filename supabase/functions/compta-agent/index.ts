// AquaCompta — Edge Function "compta-agent"
// Agent IA (Gemini + function calling) qui tient la comptabilité : enregistre recettes/dépenses
// depuis une phrase ou une photo de facture, catégorise, corrige, supprime et produit des synthèses.
// Les écritures passent par le jeton de l'utilisateur (RLS). Secret requis : GEMINI_API_KEY.

import { createClient, type SupabaseClient } from "https://esm.sh/@supabase/supabase-js@2";

const GEMINI_API_KEY = Deno.env.get("GEMINI_API_KEY") ?? "";
const GEMINI_MODEL = Deno.env.get("GEMINI_MODEL") ?? "gemini-flash-latest";
const SUPABASE_URL = Deno.env.get("SUPABASE_URL") ?? "";
const SUPABASE_ANON_KEY = Deno.env.get("SUPABASE_ANON_KEY") ?? "";

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

const CATEGORIES = [
  "Ventes/Prestations", "Matériel & équipement", "Fournitures", "Carburant & déplacements",
  "Logiciels & abonnements", "Publicité & communication", "Assurance", "Frais bancaires",
  "Cotisations sociales (URSSAF)", "Impôts & taxes", "Sous-traitance", "Repas", "Autre",
];

const TX_PROPS = {
  date: { type: "string", description: "Date AAAA-MM-JJ." },
  label: { type: "string", description: "Libellé court." },
  kind: { type: "string", enum: ["recette", "depense"] },
  amount: { type: "number", description: "Montant TTC, positif." },
  vat_amount: { type: "number", description: "Dont TVA, 0 si inconnue/non applicable." },
  category: { type: "string", enum: CATEGORIES },
  counterparty: { type: "string", description: "Client ou fournisseur." },
};

const TOOLS = [
  {
    name: "add_transaction",
    description: "Enregistre une recette ou une dépense.",
    parameters: { type: "object", properties: TX_PROPS, required: ["label", "kind", "amount", "category"] },
  },
  {
    name: "update_transaction",
    description: "Corrige une écriture existante (id obligatoire, autres champs facultatifs).",
    parameters: { type: "object", properties: { id: { type: "string" }, ...TX_PROPS }, required: ["id"] },
  },
  {
    name: "delete_transaction",
    description: "Supprime une écriture.",
    parameters: { type: "object", properties: { id: { type: "string" } }, required: ["id"] },
  },
  {
    name: "list_transactions",
    description: "Liste des écritures filtrées (pour répondre aux questions ou retrouver un id).",
    parameters: {
      type: "object",
      properties: {
        from: { type: "string", description: "Date début AAAA-MM-JJ" },
        to: { type: "string", description: "Date fin AAAA-MM-JJ" },
        kind: { type: "string", enum: ["recette", "depense"] },
        category: { type: "string" },
        search: { type: "string", description: "Mot du libellé ou de la contrepartie" },
      },
    },
  },
  {
    name: "get_summary",
    description: "Synthèse chiffrée sur une période : totaux recettes/dépenses, résultat, TVA, par catégorie.",
    parameters: {
      type: "object",
      properties: { from: { type: "string" }, to: { type: "string" } },
      required: ["from", "to"],
    },
  },
];

function systemPrompt() {
  const today = new Date().toISOString().slice(0, 10);
  return `Tu es AquaCompta, l'agent comptable de ZenAquatique (micro-entreprise, France). Tutoie l'utilisateur, réponds en français, de façon concise, sans markdown.
Date du jour : ${today}. Les montants sont en euros TTC.
Tu tiens seul la compta : dès qu'un message ou une photo décrit une recette ou une dépense, enregistre-la avec add_transaction sans demander de confirmation, en déduisant la catégorie, la date (aujourd'hui par défaut) et la TVA si elle est lisible. Si le montant est vraiment absent ou illisible, demande-le.
Pour modifier ou supprimer, retrouve d'abord l'id avec list_transactions : ne devine jamais un id. Pour tout chiffre (totaux, résultat, TVA), appelle get_summary ou list_transactions : ne calcule jamais de tête.
Catégories autorisées : ${CATEGORIES.join(", ")}.
Rappelle simplement que tu n'es pas expert-comptable pour les questions fiscales complexes (seuils, cotisations).`;
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") return new Response(null, { headers: CORS });
  if (!GEMINI_API_KEY) return json({ error: "GEMINI_API_KEY non configurée." }, 500);

  try {
    const auth = req.headers.get("Authorization");
    if (!auth) return json({ error: "Non authentifié." }, 401);
    const body = await req.json();
    const message = String(body?.message ?? "");
    const image = body?.image as { mimeType: string; data: string } | undefined; // base64
    const history: Array<{ role: string; text: string }> = Array.isArray(body?.history) ? body.history : [];
    if (!message && !image) return json({ error: "Message manquant." }, 400);

    const supabase = createClient(SUPABASE_URL, SUPABASE_ANON_KEY, { global: { headers: { Authorization: auth } } });
    const { data: u, error: ue } = await supabase.auth.getUser();
    if (ue || !u?.user) return json({ error: "Session invalide." }, 401);
    const userId = u.user.id;

    const userParts: unknown[] = [{ text: message || "Enregistre cette pièce comptable." }];
    if (image?.data && /^(image\/(png|jpeg|webp)|application\/pdf)$/.test(image.mimeType)) {
      userParts.push({ inlineData: { mimeType: image.mimeType, data: image.data } });
    }
    const contents: Array<{ role: string; parts: unknown[] }> = [
      ...history.map((h) => ({ role: h.role === "assistant" ? "model" : "user", parts: [{ text: h.text }] })),
      { role: "user", parts: userParts },
    ];

    const actions: Array<{ name: string; args: unknown }> = [];
    let reply = await callGemini(contents);
    for (let i = 0; i < 6 && reply.calls.length; i++) {
      const responses = [];
      for (const c of reply.calls) {
        const result = await execute(supabase, userId, c.name, c.args);
        if (c.name.endsWith("_transaction")) actions.push({ name: c.name, args: c.args });
        responses.push({ functionResponse: { name: c.name, response: result } });
      }
      contents.push({ role: "model", parts: reply.raw }, { role: "function", parts: responses });
      reply = await callGemini(contents);
    }
    return json({ reply: reply.text || "C'est fait.", actionsPerformed: actions });
  } catch (e) {
    console.error(e);
    return json({ error: e instanceof Error ? e.message : "Erreur serveur." }, 500);
  }
});

async function callGemini(contents: unknown[]) {
  const res = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${GEMINI_MODEL}:generateContent`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "x-goog-api-key": GEMINI_API_KEY },
    body: JSON.stringify({
      system_instruction: { parts: [{ text: systemPrompt() }] },
      contents,
      tools: [{ function_declarations: TOOLS }],
    }),
  });
  if (!res.ok) throw new Error(`Gemini ${res.status} : ${await res.text()}`);
  const parts: any[] = (await res.json())?.candidates?.[0]?.content?.parts ?? [];
  return {
    text: parts.filter((p) => p.text).map((p) => p.text).join(" ").trim(),
    calls: parts.filter((p) => p.functionCall).map((p) => ({
      name: p.functionCall.name as string,
      args: (p.functionCall.args ?? {}) as Record<string, any>,
    })),
    raw: parts,
  };
}

function cleanTx(a: Record<string, any>) {
  const o: Record<string, unknown> = {};
  if (a.date) o.date = String(a.date);
  if (a.label) o.label = String(a.label).slice(0, 200);
  if (a.kind === "recette" || a.kind === "depense") o.kind = a.kind;
  if (a.amount != null) o.amount = Math.abs(Number(a.amount));
  if (a.vat_amount != null) o.vat_amount = Math.abs(Number(a.vat_amount));
  if (a.category) o.category = CATEGORIES.includes(a.category) ? a.category : "Autre";
  if (a.counterparty) o.counterparty = String(a.counterparty).slice(0, 200);
  return o;
}

async function execute(sb: SupabaseClient, userId: string, name: string, a: Record<string, any>) {
  switch (name) {
    case "add_transaction": {
      const row = { ...cleanTx(a), user_id: userId, source: "agent" };
      if (!row.label || !row.kind || row.amount == null || Number.isNaN(row.amount)) {
        return { ok: false, error: "Champs obligatoires manquants ou invalides." };
      }
      const { data, error } = await sb.from("transactions").insert(row).select().single();
      return error ? { ok: false, error: error.message } : { ok: true, transaction: data };
    }
    case "update_transaction": {
      if (!a.id) return { ok: false, error: "id manquant." };
      const { data, error } = await sb.from("transactions").update(cleanTx(a)).eq("id", String(a.id)).select().single();
      return error ? { ok: false, error: error.message } : { ok: true, transaction: data };
    }
    case "delete_transaction": {
      const { error } = await sb.from("transactions").delete().eq("id", String(a.id ?? ""));
      return error ? { ok: false, error: error.message } : { ok: true };
    }
    case "list_transactions": {
      let q = sb.from("transactions").select("id,date,label,kind,amount,vat_amount,category,counterparty")
        .order("date", { ascending: false }).limit(100);
      if (a.from) q = q.gte("date", a.from);
      if (a.to) q = q.lte("date", a.to);
      if (a.kind) q = q.eq("kind", a.kind);
      if (a.category) q = q.eq("category", a.category);
      if (a.search) {
        const s = String(a.search).replace(/[%,()]/g, " ");
        q = q.or(`label.ilike.%${s}%,counterparty.ilike.%${s}%`);
      }
      const { data, error } = await q;
      return error ? { ok: false, error: error.message } : { ok: true, count: data.length, transactions: data };
    }
    case "get_summary": {
      const { data, error } = await sb.from("transactions").select("kind,amount,vat_amount,category")
        .gte("date", a.from).lte("date", a.to).limit(5000);
      if (error) return { ok: false, error: error.message };
      let rec = 0, dep = 0, vatCollected = 0, vatDeductible = 0;
      const byCat: Record<string, number> = {};
      for (const t of data) {
        const amt = Number(t.amount), vat = Number(t.vat_amount);
        if (t.kind === "recette") { rec += amt; vatCollected += vat; } else { dep += amt; vatDeductible += vat; }
        byCat[`${t.kind}:${t.category}`] = (byCat[`${t.kind}:${t.category}`] ?? 0) + amt;
      }
      const r = (n: number) => Math.round(n * 100) / 100;
      return {
        ok: true, from: a.from, to: a.to, nb_ecritures: data.length,
        recettes: r(rec), depenses: r(dep), resultat: r(rec - dep),
        tva_collectee: r(vatCollected), tva_deductible: r(vatDeductible), par_categorie: byCat,
      };
    }
    default:
      return { ok: false, error: "Fonction inconnue : " + name };
  }
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...CORS } });
}
