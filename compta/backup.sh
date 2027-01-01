#!/usr/bin/env bash
# Sauvegarde quotidienne : base SQLite (cohérente) + justificatifs + bilans. Garde 30 jours.
# Cron : 0 4 * * * /opt/pub/compta/backup.sh
set -euo pipefail
cd "$(dirname "$0")"
OUT="${BACKUP_DIR:-$HOME/backups-compta}"; mkdir -p "$OUT"
STAMP=$(date +%F)
docker compose exec -T app python - <<'PY'
import sqlite3
src = sqlite3.connect("/srv/data/compta.db"); dst = sqlite3.connect("/srv/data/compta.backup.db")
src.backup(dst); dst.close(); src.close()
PY
tar czf "$OUT/compta-$STAMP.tar.gz" -C data compta.backup.db justificatifs rapports
rm -f data/compta.backup.db
find "$OUT" -name 'compta-*.tar.gz' -mtime +30 -delete
echo "Sauvegarde OK : $OUT/compta-$STAMP.tar.gz"
