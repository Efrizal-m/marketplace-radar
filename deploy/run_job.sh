#!/usr/bin/env bash
# Satu sesi model analytics lain:  deploy/run_job.sh <reviews|shelf|brand|stock|promo> [opsi collect ...]
# Mengambil data lewat HP, lalu memperbarui reports/<model>_latest.html. Dipanggil systemd timer / cron.
set -uo pipefail
cd "$(dirname "$0")/.."
if [ -f .venv/bin/activate ]; then source .venv/bin/activate; fi
JOB="${1:?pakai: run_job.sh <reviews|shelf|brand|stock|promo> [opsi]}"; shift
CONFIG="${RADAR_CONFIG:-config.toml}"

# Jeda acak 0-10 menit supaya jam mulai tidak selalu sama
if [ "${RADAR_NO_JITTER:-0}" != "1" ]; then sleep $(( RANDOM % 600 )); fi

# rc=4: HP sedang dipakai model lain -> tunggu 5 menit, maksimal 2 jam
rc=4; tries=0
while [ "$rc" = "4" ] && [ "$tries" -lt 24 ]; do
  python -m radar -c "$CONFIG" "$JOB" collect "$@"; rc=$?
  if [ "$rc" = "4" ]; then tries=$((tries + 1)); sleep 300; fi
done
mkdir -p reports
python -m radar -c "$CONFIG" "$JOB" report --out "reports/${JOB}_latest.html"
exit $rc
