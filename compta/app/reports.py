"""Génération des bilans PDF (mensuel le 1er du mois, annuel au 1er janvier)."""
from datetime import date, datetime

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import config, db, fiscal

MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]
BLUE = colors.HexColor("#0b6e8a")


def eur(cents) -> str:
    s = f"{cents / 100:,.2f}".replace(",", " ").replace(".", ",")
    return f"{s} €"


def _table(data, widths, header=True, bold_last=False):
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    st = [("FONTSIZE", (0, 0), (-1, -1), 9), ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
          ("ALIGN", (1, 0), (-1, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
          ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    if header:
        st += [("BACKGROUND", (0, 0), (-1, 0), BLUE), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
               ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]
    if bold_last:
        st += [("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
               ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#eef6f8"))]
    t.setStyle(TableStyle(st))
    return t


def _styles():
    ss = getSampleStyleSheet()
    return (ParagraphStyle("T", parent=ss["Title"], textColor=BLUE, fontSize=20),
            ParagraphStyle("H", parent=ss["Heading2"], textColor=BLUE, spaceBefore=12),
            ParagraphStyle("N", parent=ss["Normal"], fontSize=9),
            ParagraphStyle("S", parent=ss["Normal"], fontSize=7.5, textColor=colors.grey))


def _header(story, title, subtitle):
    T, H, N, S = _styles()
    story += [Paragraph(title, T), Paragraph(subtitle, N),
              Paragraph(f"{config.COMPANY_LEGAL_NAME} — {config.COMPANY_NAME} — SIRET {config.COMPANY_SIRET}<br/>"
                        f"{config.COMPANY_ADDRESS}", N), Spacer(1, 8)]


def _synthese(story, s, H):
    story.append(Paragraph("Chiffre d'affaires encaissé", H))
    rows = [["Poste", "Montant"],
            [f"Ventes Shopify ({s['shop_orders']} commande(s))", eur(s["shop_gross"])],
            ["Remboursements clients", "- " + eur(s["refunds"])],
            ["Autres recettes (hors Shopify)", eur(s["other_income"])],
            ["CA à déclarer", eur(s["ca"])]]
    story.append(_table(rows, [11 * cm, 5 * cm], bold_last=True))
    story.append(Paragraph("Cotisations et impôt sur le revenu", H))
    rows = [["Poste", "Montant"],
            ["Cotisations sociales (URSSAF)", eur(s["cotisations"])],
            ["Contribution formation professionnelle", eur(s["cfp"])],
            ["Taxe pour frais de chambre", eur(s["cci"])],
            ["Versement libératoire de l'impôt", eur(s["liberatoire"])],
            ["Total à payer", eur(s["prelevements_total"])]]
    story.append(_table(rows, [11 * cm, 5 * cm], bold_last=True))


def _expenses(story, s, H, N):
    story.append(Paragraph("Dépenses bancaires par catégorie", H))
    rows = [["Catégorie", "Montant"]] + [[e["category"], eur(e["cents"])] for e in s["expenses"]]
    if len(rows) == 1:
        rows.append(["Aucune dépense", eur(0)])
    story.append(_table(rows, [11 * cm, 5 * cm]))
    story.append(Paragraph("En micro-entreprise les dépenses ne sont pas déductibles : elles servent à "
                           "mesurer votre rentabilité réelle (résultat indicatif).", N))
    rows = [["Résultat indicatif (CA − prélèvements − dépenses d'exploitation)", eur(s["indicative_result"])]]
    story.append(Spacer(1, 4))
    story.append(_table(rows, [11 * cm, 5 * cm], header=False, bold_last=True))


def _controls(story, con, start, end, H, N):
    story.append(Paragraph("Contrôles", H))
    miss = fiscal.missing_receipts(con, start, end)
    unc = con.execute("SELECT COUNT(*) FROM transactions WHERE category='A classer' AND date>=? AND date<?",
                      (start.isoformat(), end.isoformat())).fetchone()[0]
    pend = con.execute("SELECT COUNT(*) FROM payouts WHERE tx_id IS NULL AND date>=? AND date<?",
                       (start.isoformat(), end.isoformat())).fetchone()[0]
    story.append(Paragraph(f"• Transactions non classées : {unc}<br/>"
                           f"• Versements Shopify non retrouvés en banque : {pend}<br/>"
                           f"• Dépenses sans justificatif : {len(miss)}", N))
    if miss:
        rows = [["Date", "Libellé", "Montant"]] + [
            [m["date"][8:] + "/" + m["date"][5:7], m["label"][:60], eur(-m["amount_cents"])] for m in miss[:40]]
        t = _table(rows, [2 * cm, 11 * cm, 3 * cm])
        story += [Spacer(1, 4), t]
        if len(miss) > 40:
            story.append(Paragraph(f"… et {len(miss) - 40} autre(s).", N))


def _build(path, story):
    _, _, _, S = _styles()
    story += [Spacer(1, 14), Paragraph(
        f"Document généré automatiquement le {datetime.now():%d/%m/%Y %H:%M}. Synthèse de gestion indicative "
        "établie d'après les données importées ; elle ne remplace pas vos déclarations officielles. "
        "Vérifiez les taux sur autoentrepreneur.urssaf.fr.", S)]
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm,
                      topMargin=1.8 * cm, bottomMargin=1.8 * cm,
                      title="Bilan " + config.COMPANY_NAME).build(story)


def monthly(con, year: int, month: int):
    T, H, N, S = _styles()
    start, end = fiscal.month_range(year, month)
    s = fiscal.summary(con, start, end)
    story = []
    _header(story, f"Bilan mensuel — {MOIS[month - 1]} {year}", f"Période du {start:%d/%m/%Y} au {(end.fromordinal(end.toordinal()-1)):%d/%m/%Y}")
    _synthese(story, s, H)
    _expenses(story, s, H, N)
    _controls(story, con, start, end, H, N)
    path = config.REPORTS_DIR / f"bilan-mensuel-{year}-{month:02d}.pdf"
    _build(path, story)
    _register(con, "mensuel", f"{year}-{month:02d}", path)
    return path


def annual(con, year: int):
    T, H, N, S = _styles()
    y = fiscal.year_summary(con, year)
    story = []
    _header(story, f"Bilan annuel — {year}", f"Exercice du 01/01/{year} au 31/12/{year}")
    _synthese(story, y, H)
    story.append(Paragraph("Détail mensuel", H))
    rows = [["Mois", "CA", "Cotis. + CFP/CCI", "Libératoire", "Dépenses"]]
    for i, m in enumerate(y["months"]):
        rows.append([MOIS[i].capitalize(), eur(m["ca"]), eur(m["urssaf_total"]), eur(m["liberatoire"]),
                     eur(m["operating_expenses"])])
    rows.append(["Total", eur(y["ca"]), eur(y["urssaf_total"]), eur(y["liberatoire"]), eur(y["operating_expenses"])])
    story.append(_table(rows, [3.5 * cm, 3.5 * cm, 3.5 * cm, 3.2 * cm, 3.3 * cm], bold_last=True))
    story.append(Paragraph("Seuils", H))
    rows = [["Seuil", "Limite", "CA", "Utilisé"],
            ["Plafond micro-BIC (vente)", eur(y["plafond"]), eur(y["ca"]), f"{y['ca'] / y['plafond'] * 100:.1f} %"],
            ["Franchise de TVA", eur(y["seuil_tva"]), eur(y["ca"]), f"{y['ca'] / y['seuil_tva'] * 100:.1f} %"]]
    story.append(_table(rows, [6 * cm, 3.5 * cm, 3.5 * cm, 3 * cm]))
    story.append(Paragraph("Déclaration de revenus (impôt)", H))
    story.append(Paragraph(
        f"CA à reporter (case 5KO/5NO selon régime) : <b>{eur(y['ca'])}</b>. "
        f"Abattement forfaitaire appliqué par l'administration : revenu imposable estimé "
        f"<b>{eur(y['taxable_base'])}</b> (si pas de versement libératoire).", N))
    _expenses(story, y, H, N)
    _controls(story, con, date(year, 1, 1), date(year + 1, 1, 1), H, N)
    path = config.REPORTS_DIR / f"bilan-annuel-{year}.pdf"
    _build(path, story)
    _register(con, "annuel", str(year), path)
    return path


def _register(con, kind, period, path):
    con.execute("INSERT INTO reports(kind,period,path) VALUES(?,?,?) "
                "ON CONFLICT(kind,period) DO UPDATE SET path=excluded.path,created_at=CURRENT_TIMESTAMP",
                (kind, period, str(path)))
