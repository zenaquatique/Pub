#!/usr/bin/env bash
# Déploiement Compta ZenAquatique sur Contabo (Debian/Ubuntu, en root).
# Usage : bash deploy-contabo.sh   (demande la clé Gemini ; aucun secret dans ce fichier)
set -euo pipefail
BRANCH="${BRANCH:-claude/keen-goldberg-b5po1h}"
read -r -s -p "Clé Gemini (Entrée pour laisser vide) : " GKEY; echo
apt-get update -y && apt-get install -y git ufw curl openssl
command -v docker >/dev/null || curl -fsSL https://get.docker.com | sh
ufw allow OpenSSH && ufw allow 80 && ufw allow 443 && ufw --force enable
if [ -d /opt/pub/.git ]; then git -C /opt/pub fetch origin "$BRANCH" && git -C /opt/pub checkout "$BRANCH" && git -C /opt/pub pull origin "$BRANCH"
else git clone -b "$BRANCH" https://github.com/zenaquatique/Pub.git /opt/pub; fi
cd /opt/pub/compta
if [ ! -f .env ]; then
cat > .env <<ENV
DOMAIN=compta.zen-aquatique.fr
SECRET_KEY=$(openssl rand -hex 32)
COMPANY_NAME=ZenAquatique
COMPANY_LEGAL_NAME=Owen Gury
COMPANY_ADDRESS=52 route du pont, 24240 Thénac
COMPANY_SIRET=
ACTIVITY_START_DATE=2025-05-26
SHOPIFY_SHOP=s1aeuj-nn.myshopify.com
GEMINI_API_KEY=$GKEY
GEMINI_MODEL=gemini-3.8-flash
HISTORY_START=2026-01-01
ENV
chmod 600 .env
fi
mkdir -p data && chown -R 1000:1000 data
docker compose up -d --build
echo "--- Création de ton compte (email, mot de passe, QR 2FA) ---"
docker compose exec app python create_user.py
echo "OK -> https://compta.zen-aquatique.fr (le DNS 'compta' doit pointer vers ce serveur)"
