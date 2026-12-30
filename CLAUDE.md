# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository Status

This repository is Owen's Obsidian vault (business notes for ZenAquatique) plus one code project:

- `docs/` — **AquaRappel**, a PWA (plain HTML/CSS/JS, no build step) that reminds
  Owen in French about unchecked to-do items and speaks them aloud (Web Speech
  API), plus a real conversational assistant (Google Gemini, via a Supabase Edge
  Function) that can add/check/uncheck/delete tasks from natural-language
  French messages or voice input. Tasks sync across devices via Supabase
  (Postgres + Auth + Realtime), have optional due dates, and trigger real Web
  Push notifications (received even with the app closed) sent by a
  pg_cron-scheduled Edge Function within a per-user time window (default
  10h-22h Europe/Paris) — a once-daily "due today" digest plus periodic
  unchecked-task reminders. See `docs/README.md` for full setup (Supabase
  project, Gemini API key, Edge Function deploys, VAPID keys, cron migration)
  — those need Owen's own free accounts, so `docs/js/config.js` ships with
  placeholder values until he fills them in. Static frontend hosted for free
  via GitHub Pages (Settings → Pages → Deploy from branch → `main` / `docs`).
  The service worker is network-first for same-origin requests (always serves
  the latest deploy when online) and never caches cross-origin (Supabase)
  responses — both were sources of stale-data bugs earlier in this project's
  history, worth remembering before "simplifying" that logic back.
- `supabase/` — `schema.sql` + `migration_002_reminders_calendar.sql` (tables,
  RLS policies, due_date column, pg_cron schedule) and
  `functions/chat/index.ts` (the Gemini bridge) +
  `functions/send-reminders/index.ts` (the Web Push sender, invoked by
  pg_cron every 15 min, uses the service-role key auto-injected into every
  Edge Function). Deployed via the Supabase dashboard or CLI, not via this
  repo's CI (there isn't one). VAPID keys for Web Push: the public one lives
  in `docs/js/config.js` (safe, public by design); the private one is a
  Supabase Edge Function secret only — never commit it to this repo.
- `compta/` — **Compta ZenAquatique**, système de comptabilité automatique
  micro-entreprise (vente de marchandises, franchise de TVA, versement
  libératoire, URSSAF mensuelle). Python/FastAPI + SQLite + PWA vanilla,
  hébergé sur le serveur Contabo d'Owen via Docker Compose + Caddy (HTTPS).
  Import mensuel du CSV Banque Populaire, sync Shopify (API Admin), justificatifs
  PDF lus par Gemini, bilans PDF auto le 1er du mois / 1er janvier, auth
  email + mot de passe + 2FA. Montants en centimes. Taux/seuils = réglages
  (à revérifier chaque année). Onglet Dépôt (tous les envois de fichiers au même endroit : relevés, Shopify, frais de port, justificatifs). Onglets Mois/Trésorerie (budget par enveloppe en % du CA)/URSSAF/Rentabilité (par commande : coûts produits dans `products`, lignes de commande dans `order_lines`, import CSV commandes ou API). Menu d'accueil (Comptabilité / Gestion des stocks) ; stocks : table `stock_items` lue depuis un tableur CSV (`compta/app/stock.py`, onglets Suivi / À recommander / Source). Tests : `cd compta && python -m pytest`.
  Voir `compta/README.md` et `compta/DEPLOY.md`. Ne jamais commiter `.env`
  (jeton Shopify, clé Gemini).
- Everything else (`Contexte/`, `Projets/`, `Calendrier Publication/`, `Mémoire Agent/`, `Scripts/`, `Analyse Marché/`, `Références/`) is Markdown notes, not code.

Update this file as the project grows to document build commands, test runners, and architecture decisions.

## - Navigation-dans-le-contexte
quand tu as besoin de comprendre le code, les docs, ou les fichiers de ce projet :
1. TOUJOURS interroger le graph de connaissance en premier : '/graphify query "ta question"'
2. Ne lire les fichiers bruts que si je dit explicitement "lis le fichier" ou "regarde le fichier brut"
3. Utiliser 'graphify-out/wiki/index.md' comme point d'entrée pour naviguer dans la structure

## - Mise à jour du serveur (consigne d'Owen)
À CHAQUE livraison qui touche `compta/`, donner à Owen exactement ces deux blocs de code, l'un après l'autre,
sans les reformuler, pour qu'il les copie-colle (le 1er le connecte, le 2e se tape une fois connecté) :

```bash
ssh root@31.220.95.115
```

```bash
cd /opt/pub && git pull origin claude/keen-goldberg-b5po1h && cd compta && docker compose up -d --build --force-recreate app
```

Puis lui dire de fermer/rouvrir la web app et de vérifier le numéro de version affiché en haut (`compta/app/version.py`,
à incrémenter à chaque livraison). Ce dépôt doit rester privé : ce bloc contient l'adresse du serveur.
