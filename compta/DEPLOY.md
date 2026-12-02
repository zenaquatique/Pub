# Déploiement sur le serveur Contabo (pas à pas, depuis zéro)

Durée : ~30 minutes. Vous aurez besoin de l'adresse IP de votre serveur et de l'accès à la zone DNS de `zen-aquatique.fr`.

## 1. DNS
Chez votre registrar, créez un enregistrement **A** : `compta` → IP du serveur Contabo
(donne `compta.zen-aquatique.fr`). Attendez quelques minutes.

## 2. Connexion au serveur
```bash
ssh root@IP_DU_SERVEUR
```
Si le système n'est pas Ubuntu/Debian, utilisez une réinstallation Ubuntu 24.04 depuis le panneau Contabo.

## 3. Installer Docker et le pare-feu
```bash
curl -fsSL https://get.docker.com | sh
apt-get install -y ufw git
ufw allow OpenSSH && ufw allow 80 && ufw allow 443 && ufw --force enable
```

## 4. Récupérer le code
```bash
git clone https://github.com/zenaquatique/pub.git /opt/pub
cd /opt/pub && git checkout claude/keen-goldberg-b5po1h   # puis main une fois fusionné
cd compta
```

## 5. Configurer
```bash
cp .env.example .env
python3 -c "import secrets;print(secrets.token_hex(32))"   # copier le résultat dans SECRET_KEY
nano .env      # DOMAIN, SECRET_KEY, informations entreprise, jeton Shopify, clé Gemini
chmod 600 .env
```

## 6. Démarrer
```bash
mkdir -p data && chown -R 1000:1000 data   # le conteneur tourne en utilisateur 1000 (sinon : Permission denied)
docker compose up -d --build
docker compose exec app python create_user.py
```
La 2e commande crée votre compte et affiche un **QR code** : scannez-le avec Google Authenticator / Authy / 2FAS.
Notez la clé de secours affichée.

Ouvrez `https://compta.zen-aquatique.fr` : connexion avec email + mot de passe + code 2FA.
Sur le téléphone : menu du navigateur → « Ajouter à l'écran d'accueil » (installe l'app).

## 7. Shopify
**Méthode simple (recommandée, aucun réglage)** : une fois par mois, Admin Shopify → Commandes → Exporter → « Toutes les commandes » → CSV, puis déposez le fichier dans l'app (*Ventes Shopify → Importer*). Rien à configurer sur le serveur.

*Option avancée (synchronisation automatique par API)* : créez une app dans https://dev.shopify.com/dashboard avec les accès `read_orders`, `read_all_orders`, `read_shopify_payments_payouts`, installez-la sur la boutique, puis renseignez `SHOPIFY_CLIENT_ID` et `SHOPIFY_CLIENT_SECRET` dans `.env` (ou `SHOPIFY_ACCESS_TOKEN` si vous avez un ancien jeton `shpat_...`). Les deux méthodes ne se doublent pas : une commande déjà importée en CSV est remplacée par sa version API.

## 7 bis. Gemini (lecture IA des justificatifs, gratuit)
Créez une clé sur https://aistudio.google.com/apikey → `.env` → `GEMINI_API_KEY`. Sans clé, une lecture simplifiée est utilisée.

## 8. Sauvegardes (important : ce sont vos données comptables)
```bash
crontab -e   # ajouter :
0 4 * * * /opt/pub/compta/backup.sh >> /var/log/compta-backup.log 2>&1
```
Copiez régulièrement `~/backups-compta/` hors du serveur (par exemple sur votre PC ou Google Drive).
Obligation légale : conserver les justificatifs 10 ans.

## Mise à jour
```bash
cd /opt/pub && git pull && cd compta && docker compose up -d --build
```

## Dépannage
- `Permission denied` au démarrage : `chown -R 1000:1000 data` puis `docker compose restart app`.
- Voir les journaux : `docker compose logs -f app`
- Le certificat HTTPS échoue : vérifiez que le DNS pointe bien vers le serveur et que les ports 80/443 sont ouverts.
- Mot de passe ou 2FA perdu : `docker compose exec app python -c "from app import db;c=db.connect();c.execute('DELETE FROM users');c.commit()"` puis relancer `create_user.py`.
