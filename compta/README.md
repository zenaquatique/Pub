# Compta ZenAquatique

Comptabilité automatique d'une micro-entreprise (vente de marchandises, BIC, franchise de TVA, versement libératoire, déclaration URSSAF mensuelle).

## Ce que fait le système
| Besoin | Fonctionnement |
|---|---|
| Recettes / dépenses | Import mensuel de l'export CSV/OFX Banque Populaire (doublons ignorés), classement automatique par règles modifiables (le classement manuel crée une règle) |
| Ventes | Import mensuel de l'export CSV des commandes Shopify (aucune config) ; option : synchronisation nocturne par API (commandes, remboursements, versements) avec rapprochement versement ↔ crédit bancaire |
| Justificatifs | Dépôt de PDF dans l'app ; lecture par Gemini (ou heuristique) ; rattachement automatique à la dépense bancaire de même montant ; liste des dépenses sans justificatif |
| TVA / URSSAF / impôts | CA encaissé, cotisations, CFP, taxe chambre, versement libératoire, seuils (plafond micro-BIC, franchise TVA), alertes d'échéance |
| Bilans | PDF mensuel généré le 1er de chaque mois (mois précédent) et annuel le 1er janvier (année civile), rangés dans *Rapports* (visualisation + téléchargement) |
| Accès | PWA responsive (téléphone + PC), connexion email + mot de passe + 2FA |

## Règles de calcul
CA = ventes Shopify encaissées (TTC = HT, pas de TVA) − remboursements (à leur date) + autres recettes bancaires. Les versements Shopify ne sont **jamais** comptés comme CA (c'est le virement des mêmes commandes) : seul le brut des commandes compte, car les frais Shopify ne sont pas déductibles en micro.
Les taux/seuils (Réglages) sont des valeurs par défaut **à vérifier chaque année** sur autoentrepreneur.urssaf.fr.
Les bilans sont des synthèses de gestion indicatives, pas des déclarations officielles.

## Développement
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
DATA_DIR=./data COOKIE_SECURE=0 .venv/bin/python create_user.py
DATA_DIR=./data COOKIE_SECURE=0 .venv/bin/uvicorn app.main:app --reload
```
Déploiement : voir [DEPLOY.md](DEPLOY.md).

## Onglets de l'application

- **Dépôt** : tous les envois de fichiers au même endroit (relevés de compte, ventes Shopify, frais de port Sendcloud/PDF, justificatifs), avec en bas la vérification des commandes et versements importés.
- **Mois / Trésorerie / URSSAF** : chiffres du mois, budget par enveloppe en % du CA, cotisations.
- **Rentabilité** : bénéfice de chaque commande (coût des produits, coût réel du colis + carton, pub, URSSAF…), catalogue de coûts produits, ajout manuel d'un colis.
- **Rentabilité** (ex-Santé) : ratios mensuels et annuels comparés aux repères e-commerce, et commandes une par une (bloc repliable). Les coûts des produits sont dans Réglages › Coûts produits, les frais de port réels dans Dépôt.
- **Banque / Justificatifs** : classer les opérations, corriger les justificatifs déjà lus.

## Accès en lecture seule (jeton)

Réglages › « Accès en lecture seule » : crée un jeton `cpt_…` (30 jours, révocable). Il s'envoie en `Authorization: Bearer …` et n'autorise
que les requêtes **GET** (aucune modification), jamais la gestion des jetons ni les fichiers (justificatifs, PDF). Seul son hachage SHA-256 est stocké.
Ne jamais le coller dans un chat ni le commiter.

## Menu d'accueil et gestion des stocks

L'application s'ouvre sur un menu **ZenAquatique** : *Comptabilité* (tout ce qui existait) ou *Gestion des stocks*.
Stocks : onglets **Suivi** (quantité et seuil de chaque article, boutons − / +), **À recommander** (articles sous leur seuil, quantité
conseillée, coût estimé d'après les coûts produits, bouton « Copier la liste ») et **Source et réglages**.
La quantité vient d'un tableur : lien CSV public (lu toutes les 6 h et à la demande) ou tableau collé. Colonnes détectées
automatiquement (« Produit »/« Stock »…) ou nommées dans les réglages ; seuils et catégories saisis à la main ne sont jamais écrasés.
Le lien doit être en https et pointer vers un site public (contrôle anti-SSRF). Rappels sur téléphone : étape suivante (Web Push, clés VAPID à créer sur le serveur).

