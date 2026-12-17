#!/usr/bin/env bash
# Satu sesi radar: ambil data semua marketplace, lalu buat laporan. Dipanggil systemd timer / cron.
set -uo pipefail
cd "$(dirname "$0")/.."
if [ -f .venv/bin/activate ]; then source .venv/bin/activate; fi
CONFIG="${RADAR_CONFIG:-config.toml}"
MPS="${RADAR_MARKETPLACES:-shopee tokopedia blibli}"

# Jeda acak tambahan 0-20 menit supaya jam mulai tidak selalu sama
if [ "${RADAR_NO_JITTER:-0}" != "1" ]; then sleep $(( RANDOM % 1200 )); fi

rc=0
for mp in $MPS; do
  rc=4; tries=0
  # rc=4: HP sedang dipakai model lain -> tunggu 5 menit, maksimal 2 jam
  while [ "$rc" = "4" ] && [ "$tries" -lt 24 ]; do
    python -m radar -c "$CONFIG" collect -m "$mp"; rc=$?
    if [ "$rc" = "4" ]; then tries=$((tries + 1)); sleep 300; fi
  done
  # rc=3: berhenti otomatis (CAPTCHA/login/peringatan) -> jangan lanjut ke marketplace lain
  if [ "$rc" = "3" ]; then break; fi
done
mkdir -p reports
python -m radar -c "$CONFIG" report --out reports/latest.html
python -m radar -c "$CONFIG" score --format csv --out reports/latest.csv
exit $rc
