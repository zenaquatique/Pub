"""Crée l'utilisateur (email + mot de passe) et affiche le QR code 2FA.

Usage :  python create_user.py   (ou : docker compose exec app python create_user.py)
"""
import getpass
import sys

import qrcode

from app import db, security

db.init()
email = input("Email : ").strip()
pw = getpass.getpass("Mot de passe (12 caractères minimum) : ")
if len(pw) < 12 or pw != getpass.getpass("Confirmer : "):
    sys.exit("Mot de passe trop court ou différent.")
uri = security.create_user(email, pw)
qr = qrcode.QRCode()
qr.add_data(uri)
qr.print_ascii(invert=True)
print("\nScannez ce QR code avec Google Authenticator / Authy / 2FAS.")
print("Clé de secours (à noter en lieu sûr) :", uri.split("secret=")[1].split("&")[0])
