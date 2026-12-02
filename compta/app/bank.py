"""Import des exports Banque Populaire (CSV ou OFX) et catégorisation."""
import csv
import hashlib
import io
import re
from datetime import datetime

from . import config


def decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def parse_amount(s: str) -> int | None:
    s = (s or "").strip().replace("\xa0", "").replace(" ", "").replace("€", "")
    if not s:
        return None
    s = s.replace(",", ".")
    if s.count(".") > 1:  # séparateur de milliers
        s = s.replace(".", "", s.count(".") - 1)
    try:
        return round(float(s) * 100)
    except ValueError:
        return None


def parse_date(s: str) -> str | None:
    s = (s or "").strip()
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%d-%m-%Y", "%Y%m%d"):
        try:
            return datetime.strptime(s[:10] if "%Y-" in fmt else s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _norm(h: str) -> str:
    h = h.lower().strip()
    for a, b in (("é", "e"), ("è", "e"), ("ê", "e"), ("à", "a"), ("ç", "c")):
        h = h.replace(a, b)
    return re.sub(r"[^a-z]+", " ", h).strip()


def _find(headers: dict, *names):
    for n in names:
        for h, i in headers.items():
            if n in h:
                return i
    return None


def parse_csv(text: str) -> list[dict]:
    """Détecte le séparateur et les colonnes (date, libellé, débit/crédit ou montant).

    Banque Populaire exporte typiquement : Date de comptabilisation;Libelle simplifie;
    Libelle operation;Reference;Informations complementaires;Type operation;Categorie;
    Sous categorie;Debit;Credit;Date operation;Date de valeur;Pointage operation
    (parfois précédé de lignes d'en-tête de compte).
    """
    lines = text.splitlines()
    start = 0
    for i, ln in enumerate(lines):
        n = _norm(ln)
        if "date" in n and ("debit" in n or "montant" in n or "credit" in n):
            start = i
            break
    body = "\n".join(lines[start:])
    delim = max((";", ",", "\t"), key=lambda d: body.split("\n", 1)[0].count(d))
    rows = list(csv.reader(io.StringIO(body), delimiter=delim))
    if not rows:
        return []
    headers = {_norm(h): i for i, h in enumerate(rows[0])}
    i_date = _find(headers, "date de comptabilisation", "date operation", "date")
    i_lab = _find(headers, "libelle operation", "libelle simplifie", "libelle", "description")
    i_lab2 = _find(headers, "informations complementaires", "reference")
    i_deb = _find(headers, "debit")
    i_cre = _find(headers, "credit")
    i_amt = _find(headers, "montant")
    if i_date is None or i_lab is None or (i_amt is None and i_deb is None and i_cre is None):
        raise ValueError("Format de CSV non reconnu : colonnes date / libellé / montant introuvables.")
    out = []
    for r in rows[1:]:
        if len(r) <= max(x for x in (i_date, i_lab) if x is not None):
            continue
        d = parse_date(r[i_date])
        if not d:
            continue
        if i_amt is not None and (i_deb is None and i_cre is None):
            amt = parse_amount(r[i_amt])
        else:
            deb = parse_amount(r[i_deb]) if i_deb is not None and i_deb < len(r) else None
            cre = parse_amount(r[i_cre]) if i_cre is not None and i_cre < len(r) else None
            amt = (cre or 0) - abs(deb or 0) if (deb or cre) else None
        if amt is None:
            continue
        label = " ".join(x.strip() for x in (
            r[i_lab], r[i_lab2] if i_lab2 is not None and i_lab2 < len(r) else "") if x.strip())
        out.append({"date": d, "label": label[:300], "amount_cents": amt})
    return out


def parse_ofx(text: str) -> list[dict]:
    out = []
    for blk in re.findall(r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>))", text, re.S | re.I):
        g = lambda tag: (re.search(rf"<{tag}>([^<\r\n]*)", blk, re.I) or [None, ""])[1].strip()
        d = parse_date(g("DTPOSTED")[:8])
        amt = parse_amount(g("TRNAMT"))
        if d and amt is not None:
            out.append({"date": d, "label": (g("NAME") + " " + g("MEMO")).strip()[:300],
                        "amount_cents": amt})
    return out


def parse_file(filename: str, raw: bytes) -> list[dict]:
    text = decode(raw)
    if filename.lower().endswith((".ofx", ".qfx")) or "<OFX>" in text.upper()[:2000]:
        return parse_ofx(text)
    return parse_csv(text)


def categorize(con, label: str, amount_cents: int) -> tuple[str, str]:
    """(catégorie, type) via les règles par mot-clé (insensible à la casse)."""
    up = label.upper()
    for r in con.execute("SELECT * FROM category_rules ORDER BY LENGTH(keyword) DESC"):
        if r["keyword"].upper() in up:
            kind = r["kind"]
            # Une règle « dépense » ne s'applique pas à un crédit et inversement.
            if kind == "depense" and amount_cents > 0:
                continue
            if kind in ("recette", "payout") and amount_cents < 0:
                continue
            return r["category"], kind
    if amount_cents > 0:
        return "A classer", "recette"
    return "A classer", "depense"


def import_rows(con, rows: list[dict], source: str = "banque") -> dict:
    """Insère sans doublon (empreinte date+libellé+montant+n° d'occurrence)."""
    seen: dict[str, int] = {}
    added = dups = skipped = 0
    for r in rows:
        if r["date"] < config.HISTORY_START:
            skipped += 1
            continue
        base = f"{r['date']}|{r['label']}|{r['amount_cents']}"
        seen[base] = seen.get(base, 0) + 1
        uid = hashlib.sha256(f"{base}|{seen[base]}".encode()).hexdigest()[:32]
        cat, kind = categorize(con, r["label"], r["amount_cents"])
        cur = con.execute(
            "INSERT OR IGNORE INTO transactions(uid,date,label,amount_cents,category,kind) "
            "VALUES(?,?,?,?,?,?)", (uid, r["date"], r["label"], r["amount_cents"], cat, kind))
        added += cur.rowcount
        dups += 1 - cur.rowcount
    return {"added": added, "duplicates": dups, "before_history_start": skipped}


def reapply_rules(con) -> int:
    """Reclasse les transactions encore « A classer » avec les règles actuelles."""
    n = 0
    for t in con.execute("SELECT id,label,amount_cents FROM transactions WHERE category='A classer'").fetchall():
        cat, kind = categorize(con, t["label"], t["amount_cents"])
        if cat != "A classer":
            con.execute("UPDATE transactions SET category=?,kind=? WHERE id=?", (cat, kind, t["id"]))
            n += 1
    return n
