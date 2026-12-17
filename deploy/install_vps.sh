#!/usr/bin/env bash
# Pasang radar di VPS Linux (Ubuntu/Debian). Jalankan sebagai root DI VPS, dari folder hasil upload:
#   sudo bash deploy/install_vps.sh
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
DEST=/opt/marketplace-radar

apt-get update
apt-get install -y python3 python3-venv adb rsync
id radar >/dev/null 2>&1 || useradd --system --create-home --shell /usr/sbin/nologin radar

mkdir -p "$DEST"
rsync -a --exclude data --exclude reports --exclude .venv --exclude captures "$SRC"/ "$DEST"/
python3 -m venv "$DEST/.venv"
"$DEST/.venv/bin/pip" install --upgrade pip
"$DEST/.venv/bin/pip" install -r "$DEST/requirements.txt"
[ -f "$DEST/config.toml" ] || cp "$DEST/config.example.toml" "$DEST/config.toml"
mkdir -p "$DEST/data" "$DEST/reports"
chown -R radar:radar "$DEST"
chmod +x "$DEST/deploy/run_collect.sh" "$DEST/deploy/run_job.sh"

if [ ! -f /etc/marketplace-radar.env ]; then
  cp "$DEST/deploy/marketplace-radar.env.example" /etc/marketplace-radar.env
  chmod 600 /etc/marketplace-radar.env
fi

cp "$DEST"/deploy/systemd/radar-collect.service "$DEST"/deploy/systemd/radar-collect.timer \
   "$DEST"/deploy/systemd/radar-web.service "$DEST"/deploy/systemd/radar-job@* /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now radar-collect.timer
systemctl enable --now radar-web.service

echo
echo "Selesai. Langkah berikutnya:"
echo "  1) Edit /etc/marketplace-radar.env (RADAR_ADB_SERIAL = IP Tailscale HP:5555)"
echo "  2) Edit $DEST/config.toml (daftar toko benchmark)"
echo "  3) Cek: sudo -u radar $DEST/.venv/bin/python -m radar -c $DEST/config.toml doctor"
echo "  4) Jadwal: systemctl list-timers radar-collect.timer"
echo "  5) Model lain (aktifkan yang dipakai saja, setelah targetnya diisi di config.toml), contoh:"
echo "     systemctl enable --now radar-job@shelf.timer radar-job@stock.timer"
