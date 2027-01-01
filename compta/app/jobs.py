"""Tâches planifiées : synchro Shopify chaque nuit, bilan mensuel le 1er, bilan annuel le 1er janvier."""
import logging
from datetime import date

from apscheduler.schedulers.background import BackgroundScheduler

from . import config, db, export, push, receipts, reports, shopify, stock

log = logging.getLogger("compta.jobs")


def sync_job():
    if not shopify.configured():
        return  # mode import CSV manuel : rien à synchroniser
    try:
        with db.db() as con:
            log.info("Synchro Shopify : %s", shopify.sync_all(con))
            receipts.match_all(con)
    except Exception as e:  # ne jamais faire tomber le scheduler
        log.warning("Synchro Shopify impossible : %s", e)


def monthly_job(today: date | None = None):
    today = today or date.today()
    y, m = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    sync_job()
    with db.db() as con:
        reports.monthly(con, y, m)
        if today.month == 1:
            reports.annual(con, today.year - 1)
    log.info("Bilans générés pour %s-%02d", y, m)


def start() -> BackgroundScheduler:
    sch = BackgroundScheduler(timezone=config.TZ)
    sch.add_job(sync_job, "cron", hour=3, minute=30, id="sync", misfire_grace_time=3600)
    sch.add_job(stock.sync_job, "cron", hour="*/6", minute=10, id="stock", misfire_grace_time=3600)   # tableur de stock : toutes les 6 h
    sch.add_job(push.weekly_job, "cron", day_of_week="sat", hour=9, minute=7, id="push_weekly", misfire_grace_time=6 * 3600)   # récap du samedi
    sch.add_job(export.daily_job, "cron", hour=7, minute=0, id="export", misfire_grace_time=3600)   # fichier Excel + Google Sheet à jour chaque matin
    # Le 1er à 06:00 : après la synchro de 03:30, bilan du mois précédent.
    sch.add_job(monthly_job, "cron", day=1, hour=6, minute=0, id="monthly", misfire_grace_time=6 * 3600)
    sch.start()
    return sch
