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


def parse_pdf(raw: bytes) -> list[dict]:
    """Relevé PDF Banque Populaire : colonnes Date comptable | Libellé | Débit | Crédit.

    Les montants débit/crédit se distinguent par leur position horizontale sur la page
    (le texte extrait seul ne les différencie pas) ; un libellé trop long continue sur la
    ligne suivante, sans date.
    """
    from pypdf import PdfReader
    skip = ("Sauf erreur", "En cas de contestation", "Page ", "Date comptable")
    rows: list[dict] = []
    for page in PdfReader(io.BytesIO(raw)).pages:
        frags = []

        def visit(text, cm, tm, fd, fs):
            if text.strip():
                frags.append((tm[5], tm[4], text.strip()))

        page.extract_text(visitor_text=visit)
        width = float(page.mediabox.width)
        lines: list[list] = []
        for y, x, t in sorted(frags, key=lambda f: (-round(f[0]), f[1])):
            if lines and abs(lines[-1][0] - y) < 3:
                lines[-1][1].append((x, t))
            else:
                lines.append([y, [(x, t)]])
        last = None
        for y, fr in lines:
            fr.sort()
            date = next((parse_date(t) for x, t in fr if x < width * 0.1 and re.fullmatch(r"\d{2}/\d{2}/\d{4}", t)), None)
            label = " ".join(t for x, t in fr if width * 0.1 <= x < width * 0.62
                             and not re.fullmatch(r"-?[\d\s.]*,\d{2}\s*EUR", t))
            amt = next(((x, parse_amount(t.upper().replace("EUR", ""))) for x, t in fr
                        if re.fullmatch(r"-?[\d\s.\xa0]*,\d{2}\s*EUR", t, re.I)), None)
            if date and amt and amt[1] is not None:
                credit = amt[0] > width * 0.75
                last = {"date": date, "label": label, "amount_cents": abs(amt[1]) * (1 if credit else -1), "_y": y}
                rows.append(last)
            elif not date and label and last and 0 < last["_y"] - y < 20 and not label.startswith(skip):
                last["label"] += " " + label  # suite du libellé sur la ligne suivante
    for r in rows:
        r.pop("_y", None)
        r["label"] = re.sub(r"\s+", " ", r["label"]).strip()[:300]
    return rows


MOIS_FR = {"janvier": 1, "janv": 1, "fevrier": 2, "février": 2, "fevr": 2, "févr": 2, "mars": 3, "avril": 4, "avr": 4,
           "mai": 5, "juin": 6, "juillet": 7, "juil": 7, "aout": 8, "août": 8, "septembre": 9, "sept": 9,
           "octobre": 10, "oct": 10, "novembre": 11, "nov": 11, "decembre": 12, "décembre": 12, "dec": 12, "déc": 12}


def parse_amex_pdf(raw: bytes) -> dict:
    """Relevé American Express (carte France). Renvoie {'rows': [...], 'total_debit': cents, 'total_credit': cents}.

    Colonnes : date transaction + date enregistrement (x≈14) | détail (x≈100) | montant EUR (x≈490).
    Le montant d'un crédit (remboursement, paiement reçu) est suffixé « CR » ou négatif.
    Les totaux lus dans l'en-tête servent à vérifier l'extraction.
    """
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(raw))
    full = "\n".join((p.extract_text() or "") for p in reader.pages)
    m = re.search(r"([\d\s]+,\d{2}) - ([\d\s]+,\d{2}) \+ ([\d\s]+,\d{2}) = (-?[\d\s]+,\d{2})", full)
    totals = ({"total_credit": parse_amount(m.group(2)), "total_debit": parse_amount(m.group(3)),
               "due": parse_amount(m.group(4))} if m else {})
    end = re.search(r"au (\d{1,2}) (\w+) (\d{4})", full)
    if not end:
        raise ValueError("Relevé Amex : période introuvable.")
    end_year, end_month = int(end.group(3)), MOIS_FR.get(end.group(2).lower(), 12)
    rows: list[dict] = []
    for page in reader.pages:
        frags = []

        def visit(text, cm, tm, fd, fs):
            if text.strip():
                frags.append((tm[5], tm[4], text.strip()))

        page.extract_text(visitor_text=visit)
        # Le suffixe « CR » (crédit) est imprimé à part, quelques points sous le montant : on le recolle.
        for cr in [f for f in frags if f[2] == "CR"]:
            tgt = next((i for i, f in enumerate(frags) if f is not cr and 0 < f[0] - cr[0] < 16 and f[1] > 440
                        and re.fullmatch(r"-?[\d\s]+,\d{2}", f[2])), None)
            if tgt is not None:
                frags[tgt] = (frags[tgt][0], frags[tgt][1], frags[tgt][2] + " CR")
            frags.remove(cr)
        lines: list[list] = []
        for y, x, t in sorted(frags, key=lambda f: (-round(f[0]), f[1])):
            if lines and abs(lines[-1][0] - y) < 3:
                lines[-1][1].append((x, t))
            else:
                lines.append([y, [(x, t)]])
        for _, fr in lines:
            fr.sort()
            dm = next((re.match(r"^(\d{1,2}) ([a-zéûôèÉ]+)\.?", t, re.I) for x, t in fr if x < 60), None)
            amt = next((t for x, t in fr if x > 440 and re.fullmatch(r"-?[\d\s]+,\d{2}\s*(CR)?", t)), None)
            if not dm or amt is None or dm.group(2).lower().rstrip('.') not in MOIS_FR:
                continue
            month = MOIS_FR[dm.group(2).lower().rstrip('.')]
            year = end_year - (1 if month > end_month else 0)
            label = " ".join(t for x, t in fr if 60 <= x < 440)
            cents = parse_amount(amt.replace("CR", ""))
            if cents is None:
                continue
            credit = amt.rstrip().endswith("CR") or cents < 0
            rows.append({"date": f"{year}-{month:02d}-{int(dm.group(1)):02d}",
                         "label": re.sub(r"\s+", " ", label).strip()[:300],
                         "amount_cents": abs(cents) * (1 if credit else -1)})
    period_end = f"{end_year}-{end_month:02d}-{int(end.group(1)):02d}"
    return {"rows": rows, "end_date": period_end, **totals}


def is_amex_pdf(raw: bytes) -> bool:
    from pypdf import PdfReader
    try:
        t = PdfReader(io.BytesIO(raw)).pages[0].extract_text() or ""
    except Exception:
        return False
    return "American Express" in t and "Opérations pour" in t


def parse_statement(filename: str, raw: bytes) -> tuple[list[dict], dict | None]:
    """Comme parse_file, avec en plus les métadonnées d'un relevé Amex (date de fin, montant dû)."""
    if raw.startswith(b"%PDF") and is_amex_pdf(raw):
        res = parse_amex_pdf(raw)
        return parse_file(filename, raw), {"end_date": res["end_date"], "due": res.get("due"),
                                           "debit": res.get("total_debit"), "credit": res.get("total_credit")}
    return parse_file(filename, raw), None


def parse_file(filename: str, raw: bytes) -> list[dict]:
    if raw.startswith(b"%PDF"):
        if is_amex_pdf(raw):
            res = parse_amex_pdf(raw)
            d = -sum(r["amount_cents"] for r in res["rows"] if r["amount_cents"] < 0)
            c = sum(r["amount_cents"] for r in res["rows"] if r["amount_cents"] > 0)
            if res.get("total_debit") is not None and (d != res["total_debit"] or c != res["total_credit"]):
                raise ValueError(f"Relevé Amex : extraction incohérente (lu débit {d/100:.2f} / crédit {c/100:.2f}, "
                                 f"relevé {res['total_debit']/100:.2f} / {res['total_credit']/100:.2f}). Rien n'a été importé.")
            return res["rows"]
        return parse_pdf(raw)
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
            if kind in ("depense", "settlement") and amount_cents > 0:
                continue
            if kind in ("recette", "payout", "refund") and amount_cents < 0:
                continue
            if kind == "refund":  # remboursement reçu : vient en déduction des dépenses, jamais en CA
                return r["category"], "depense"
            return r["category"], kind
    if amount_cents > 0:
        return "A classer", "recette"
    return "A classer", "depense"


def import_rows(con, rows: list[dict], account: str = "Banque Populaire") -> dict:
    """Insère sans doublon, y compris si deux exports se chevauchent ou ont des libellés différents.

    Pour chaque (compte, date, montant) : si le fichier contient n opérations et la base en a déjà m,
    on n'ajoute que les n-m manquantes. Deux achats réellement identiques le même jour sont donc
    conservés, et un ré-import (même partiel) n'ajoute rien.
    """
    groups: dict[tuple, list[dict]] = {}
    skipped = 0
    for r in rows:
        if r["date"] < config.HISTORY_START:
            skipped += 1
            continue
        groups.setdefault((r["date"], r["amount_cents"]), []).append(r)
    added = dups = 0
    for (d, amt), lst in groups.items():
        have = con.execute("SELECT COUNT(*) FROM transactions WHERE account=? AND date=? AND amount_cents=?",
                           (account, d, amt)).fetchone()[0]
        for i, r in enumerate(lst):
            if i < have:
                dups += 1
                continue
            uid = hashlib.sha256(f"{account}|{d}|{amt}|{i}".encode()).hexdigest()[:32]
            cat, kind = categorize(con, r["label"], amt)
            if account == "American Express" and amt > 0:
                # Sur une carte, un crédit est soit le règlement du relevé, soit un remboursement d'achat : jamais du CA.
                cat, kind = (("Reglement carte Amex", "ignore") if "PRELEVEMENT AUTOMATIQUE" in r["label"].upper()
                             else ("Remboursement", "depense"))
            cur = con.execute(
                "INSERT OR IGNORE INTO transactions(uid,date,label,amount_cents,category,kind,account) "
                "VALUES(?,?,?,?,?,?,?)", (uid, d, r["label"], amt, cat, kind, account))
            added += cur.rowcount
            dups += 1 - cur.rowcount
    return {"added": added, "duplicates": dups, "before_history_start": skipped}


def save_amex_statement(con, meta: dict):
    if meta.get("due") is not None:
        con.execute("INSERT OR REPLACE INTO amex_statements(end_date,due_cents,debit_cents,credit_cents) VALUES(?,?,?,?)",
                    (meta["end_date"], meta["due"], meta.get("debit"), meta.get("credit")))


def cover_amex_settlements(con, max_days: int = 25) -> int:
    """Le prélèvement Amex sur Fortuneo/BP = « montant dû » d'un relevé dont on a le détail : on l'ignore
    (les achats détaillés sont déjà comptés), pour ne rien compter deux fois."""
    from datetime import date as _d
    n = 0
    stmts = con.execute("SELECT * FROM amex_statements").fetchall()
    for t in con.execute("SELECT * FROM transactions WHERE kind='settlement'").fetchall():
        for st in stmts:
            gap = (_d.fromisoformat(t["date"]) - _d.fromisoformat(st["end_date"])).days
            if st["due_cents"] == -t["amount_cents"] and 0 <= gap <= max_days:
                con.execute("UPDATE transactions SET kind='ignore',category='Reglement carte Amex (detaille)' WHERE id=?",
                            (t["id"],))
                n += 1
                break
    return n


def match_internal_transfers(con, window_days: int = 3) -> int:
    """Repère les virements entre vos comptes même quand le libellé ne le dit pas :
    un débit et un crédit de même montant, sur deux comptes différents, à quelques jours d'écart,
    sans ambiguïté. Les deux lignes passent en « Virement interne » (ignoré)."""
    from datetime import date as _d, timedelta
    pending = con.execute("SELECT * FROM transactions WHERE category='A classer'").fetchall()
    credits = [t for t in pending if t["amount_cents"] > 0]
    debits = [t for t in pending if t["amount_cents"] < 0]

    def near(a, b):
        return (a["account"] != b["account"] and a["amount_cents"] == -b["amount_cents"]
                and abs((_d.fromisoformat(a["date"]) - _d.fromisoformat(b["date"])).days) <= window_days)

    n = 0
    for c in credits:
        cands = [d for d in debits if near(c, d)]
        if len(cands) != 1:
            continue
        d = cands[0]
        if len([x for x in credits if near(x, d)]) != 1:  # ambiguïté dans l'autre sens
            continue
        con.execute("UPDATE transactions SET category='Virement interne',kind='ignore' WHERE id IN (?,?)",
                    (c["id"], d["id"]))
        n += 1
    return n


def reapply_rules(con) -> int:
    """Reclasse les transactions encore « A classer » avec les règles actuelles."""
    n = 0
    for t in con.execute("SELECT id,label,amount_cents FROM transactions WHERE category='A classer'").fetchall():
        cat, kind = categorize(con, t["label"], t["amount_cents"])
        if cat != "A classer":
            con.execute("UPDATE transactions SET category=?,kind=? WHERE id=?", (cat, kind, t["id"]))
            n += 1
    return n
