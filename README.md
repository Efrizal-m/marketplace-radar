# Marketplace Analytics lewat ADB — prototype 6 model

| No. | Model (dari laporan) | Perintah | Jadwal bawaan | Bagian README |
|---|---|---|---|---|
| 3 | Early Winning Product Radar | `radar collect` / `report` | Selasa & Jumat | 1–10 |
| 1 | Review & Pain-Point Mining | `radar reviews …` | tiap hari, jatah kecil | 11.2 |
| 2 | Share of Shelf & Ad Tracking | `radar shelf …` | 3x sehari | 11.3 |
| 4 | Brand Protection & MAP Monitoring | `radar brand …` | Senin, Rabu, Jumat | 11.4 |
| 5 | Stockout Alert | `radar stock …` | tiap hari pagi | 11.5 |
| 6 | Promo & Visual Offer Analytics | `radar promo …` | 19:30 WIB pada tanggal kembar/gajian | 11.6 |

Semua model memakai HP, pengaman, database, dan kuota harian yang sama. Bagian 1–10 menjelaskan dasar (HP, ADB,
VPS) memakai model no. 3; bagian 11 menjelaskan lima model lainnya.

## Model no. 3: Early Winning Product Radar

Prototype model **no. 3** dari laporan *Marketplace Analytics (Web Scraping vs ADB Automation)*:
membaca **tab Produk Terbaru** dari 30–50 toko benchmark lewat aplikasi resmi di HP Android (ADB, tanpa root),
menyimpan snapshot, lalu menghitung **pertumbuhan terjual/ulasan dalam 7–14 hari** untuk menandai produk yang
mulai naik (*breakout SKU*) sebelum pasar jenuh. Beban akses sangat rendah: **2x seminggu**.

Urutan marketplace: **Shopee → Tokopedia → Blibli** (masing-masing plugin terpisah, satu database).

```
HP Android (aplikasi Shopee/Tokopedia/Blibli)
   ▲  adb: uiautomator dump, screencap, input tap/swipe, am start (link toko)
   │  USB di laptop  —atau—  Tailscale 100.x.y.z:5555 dari VPS
Pengendali (laptop / VPS)
   radar collect  → data/raw/*.xml|png  +  database (snapshot per produk)
   radar score    → skor breakout (server, bukan di HP)
   radar report / serve → laporan HTML / dashboard
```

---

## 1. Status prototype: apa yang sudah teruji dan apa yang harus kamu cek

**Sudah teruji otomatis (163 test untuk seluruh 6 model, `pytest`) memakai HP tiruan** yang meniru layar toko ketiga aplikasi:

- Navigasi: buka link toko → tab *Produk* → urutan *Terbaru* (Tokopedia/Blibli lewat *Urutkan* → *Terbaru* → *Terapkan*).
  Halaman yang lambat termuat ditunggu (layar dibaca ulang sampai tombol/kartu muncul, maks. 30 detik) tanpa
  menambah hitungan kuota; halaman yang tidak pernah termuat dilewati, bukan dikira layar hitam.
  Setiap tap harus jatuh di dalam tombol agar layar berpindah, termasuk variasi koordinat acak.
- Pembacaan kartu produk dari XML: judul, harga (termasuk harga Shopee yang dipecah `Rp` + `35.000`), harga coret,
  terjual (`10RB+`, `1,2RB`, `250+ terjual`, `terjual 1 rb+`, `Terjual 1,2 rb`), rating, ulasan `(120)`, lokasi, label iklan.
- Scroll beberapa layar, buang duplikat, kartu yang terpotong diganti versi utuhnya, peringkat di tab Terbaru.
- Pengaman: berhenti otomatis + notifikasi saat **CAPTCHA, halaman login, peringatan akun, layar hitam**, masa jeda 48 jam,
  kuota halaman harian, cek baterai/suhu/layar terkunci, toko bermasalah dilewati.
- Skor: simulasi 4 run dalam 10 hari menandai produk yang melonjak sebagai BREAKOUT, produk baru sebagai BARU,
  dan angka `10RB+` yang tidak berubah tidak dihitung naik.
- Lapisan `adb` diuji dengan binary adb palsu (perintah yang dikirim, pengutipan URL, parsing `dumpsys`).
- CLI, laporan HTML, CSV, dan dashboard web.

**Belum bisa diuji dari sini — wajib kamu cek di HP asli:**

1. **Teks tombol & struktur layar asli.** Simulator dibuat mirip aplikasi, tetapi bukan salinannya. Nama tab
   (`Produk`, `Terbaru`, `Urutkan`, `Terapkan`) dan susunan kartu bisa berbeda per versi aplikasi. Langkah 4 di bawah
   menjelaskan cara mengecek dan menyetelnya lewat `config.toml` tanpa mengubah kode.
2. **Link toko membuka aplikasi.** Radar membuka toko dengan `am start -a VIEW -d <url> -p <package>`. Bila link
   `https://shopee.co.id/<nama_toko>` tidak terbuka di aplikasi, coba bentuk link lain (mis. link "Bagikan toko" dari aplikasi).
3. **Nama package aplikasi** (default: `com.shopee.id`, `com.tokopedia.tkpd`, `blibli.mobile.commerce`). `radar doctor` mengeceknya.
4. **Koneksi Tailscale + adb TCP** dari VPS ke HP, dan kestabilan setelah HP reboot.
5. Apakah aplikasi meminta login untuk melihat halaman toko (radar akan berhenti, tidak mencoba login).

---

## 2. Isi folder

```
radar/                 kode utama
  adb.py               lapisan ADB (dump UI, screencap, tap, swipe, buka link, kesehatan HP)
  uixml.py             parser XML uiautomator
  textparse.py         parsing harga, terjual (pembulatan), rating, ulasan
  cards.py             ekstraksi kartu produk generik dari layar
  guardrails.py        jeda acak, variasi koordinat, deteksi CAPTCHA/login/layar hitam, notifikasi Telegram
  collector.py         satu sesi pengambilan data per marketplace
  storage.py           SQLite (default) / PostgreSQL
  scoring.py           skor breakout 7–14 hari
  report.py, web.py    laporan HTML/CSV/JSON dan dashboard
  marketplaces/        plugin shopee.py, tokopedia.py, blibli.py (+ base.py, ui.py = selector model lain)
  session.py           kerangka sesi bersama semua model (buka link, baca layar, tap aman, kuota, auto-stop)
  pages.py             parser halaman produk, ulasan, panel varian/stok, voucher/flash sale
  classify.py          klasifikasi keluhan ulasan (aturan offline; Claude opsional)
  jobs/                model 1, 2, 4, 5, 6: reviews.py, shelf.py, brand.py, stock.py, promo.py, report.py
  lock.py              satu HP hanya dipakai satu model pada satu waktu
tests/                 test + simulator layar (fakeapp.py, fakejobs.py) + contoh XML di tests/fixtures/
deploy/                skrip VPS, systemd timer, Docker, contoh cron (run_collect.sh, run_job.sh)
config.example.toml    contoh config (salin ke config.toml)
docs/                  contoh_laporan.html (model 3) dan contoh_<model>.html (model lain), dari data simulasi
```

---

## 3. Setup di laptop

### 3.1 Kebutuhan
- **Python 3.11+** (inti radar hanya memakai pustaka standar). Paket di `requirements.txt` opsional tapi disarankan:
  Pillow (gambar kartu, deteksi layar hitam) dan **uiautomator2** (membaca layar yang tidak pernah diam, lihat 4.1).
- **Tesseract OCR** untuk Tokopedia (lihat 4.2): `sudo apt install tesseract-ocr tesseract-ocr-ind`. Image Docker
  radar sudah memuatnya.
- **Android platform-tools** (`adb`): unduh dari situs Android Developers, lalu tambahkan foldernya ke PATH.
  Linux: `sudo apt install adb`; macOS: `brew install android-platform-tools`.
- **HP Android cadangan** (laporan menyarankan HP khusus, bukan HP utama) dengan aplikasi Shopee, Tokopedia, Blibli terpasang.

### 3.2 Siapkan HP
1. Aktifkan **Opsi pengembang** (ketuk *Nomor build* 7x) → nyalakan **USB debugging**.
2. Sambungkan ke laptop, terima dialog "Izinkan USB debugging".
3. Matikan kunci layar (atau buka kunci sebelum run) dan nyalakan *Tetap aktif saat mengisi daya* (Opsi pengembang).
   Radar menyalakan layar sendiri sebelum tiap sesi dan tiap pembacaan layar, tetapi tidak bisa membuka kunci layar.
4. Opsional, membantu `uiautomator dump`: di Opsi pengembang set *Skala animasi* ke *Nonaktif*.
5. Buka tiap aplikasi sekali secara manual, tutup pop-up awal (izin notifikasi, onboarding). Bila aplikasi meminta login
   untuk melihat toko, login manual dengan **akun uji coba milikmu sendiri** (laporan: jangan akun utama). Radar tidak pernah login.

### 3.3 Pasang radar
```bash
cd marketplace-radar
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp config.example.toml config.toml # Windows: copy config.example.toml config.toml
python -m pytest -q                # harus: 70 passed
python -m radar doctor             # cek adb, HP, aplikasi, baterai, kuota
```

### 3.4 Isi toko benchmark
Edit `config.toml`, bagian `[[stores]]`: satu blok per toko (mulai 5–10 toko Shopee dalam satu kategori sempit,
sesuai *scope lock* di laporan, lalu naikkan ke 30–50).
```toml
[[stores]]
marketplace = "shopee"
key = "dapurrapi"                         # nama pendek unik
name = "Toko Dapur Rapi"
url = "https://shopee.co.id/dapurrapi"    # link toko
category = "dapur"
```

---

## 4. Menyetel ke aplikasi asli (lakukan sekali per marketplace)

1. Di HP, buka satu toko secara manual, masuk tab **Produk** dan pilih urutan **Terbaru**.
2. Jalankan:
   ```bash
   python -m radar capture -m shopee --name shopee_terbaru
   ```
   Hasilnya `captures/shopee_terbaru_*.xml` + `.png`, dan ringkasan seperti:
   ```
   Status layar: ok
   Kartu terbaca: 4
    1. Rak Bumbu Dapur Putar 360 ...  harga=89000 terjual=37 terjual (=37) rating=4.9 ...
   Navigasi '^Produk$': ada di [360,560][720,680]
   Navigasi '^Terbaru$': ada di [270,690][540,800]
   ```
3. Bila **Kartu terbaca: 0** atau judul/terjual salah: buka file XML, cari teks judul produk, lalu sesuaikan
   `[marketplaces.shopee.card_rules]` (mis. `min_title_len`, `ignore_patterns` untuk teks yang salah dianggap judul,
   atau `title_resource_ids` bila aplikasi memakai resource-id tetap). Uji ulang tanpa HP:
   `python -m radar parse-xml captures/shopee_terbaru_xxx.xml -m shopee`
4. Bila navigasi "tidak ada": lihat teks tombol sebenarnya di XML, ubah `nav_steps` di `[marketplaces.shopee]`.
   Tombol ikon tanpa teks bisa dicari lewat resource-id: `{ pattern = "^Urutkan$", rid = "layout_sort_chip$" }`.
   Bila daftar produk baru terlihat setelah digulir, isi `list_anchor` (teks yang tampil di atas daftar) dan
   `list_scrolls` (maks. berapa kali digulir sebelum halaman 1), seperti di plugin Blibli.
   Lakukan `capture` juga di halaman awal toko dan setelah tap *Produk*.
5. Uji satu toko sungguhan:
   ```bash
   python -m radar collect -m shopee --store dapurrapi
   python -m radar score
   ```
   Data mentah ada di `data/raw/shopee/<tanggal>/<toko>/` (XML + screenshot tiap layar) untuk dicek.

Ulangi untuk Tokopedia (`-m tokopedia`) dan Blibli (`-m blibli`).

### 4.1 Cara radar membaca layar (`[device] ui_backend`)
`uiautomator dump` bawaan Android hanya mau membaca layar yang sudah **diam 1 detik**. Halaman toko asli sering tidak
pernah diam: video Live di kepala toko Shopee, hitung mundur flash sale yang berganti tiap detik, dan halaman
Tokopedia yang sudah termuat penuh. Hasilnya `ERROR: could not get idle state` terus-menerus (teruji di HP asli,
18 Des 2026: hampir semua baca gagal, sedangkan layar Pengaturan yang statis terbaca dalam 2,6 detik).

Karena itu radar memakai paket Python **uiautomator2** bila terpasang (`ui_backend = "auto"`, default):
- Paket ini mengirim server kecil (`u2.apk`) ke `/data/local/tmp` di HP dan menjalankannya lewat `app_process`
  (**tidak dipasang sebagai aplikasi**). Pustaka AndroidX di dalamnya hanya mencatat peringatan bila layar tidak
  diam, lalu tetap membaca; lama tunggu layar diam dibatasi `idle_timeout_ms` (1500).
- Server hidup selama sesi dan dimatikan lagi di akhir `collect`/`capture`. Selama itu akses aksesibilitas
  (UiAutomation) aktif terus, bukan sesaat per baca seperti `uiautomator dump`, sehingga lebih mudah terlihat
  oleh aplikasi yang memeriksanya.
- Pengerasan dari radar: `u2.apk` disimpan di `/data/local/tmp/.radar/` (izin 700, isinya tidak bisa dicek aplikasi
  lain; lokasi bawaan `/data/local/tmp/u2.apk` berizin 777 dan dikenal luas), server memakai **port acak** per sesi
  (bukan 9008), dan sisa server dari sesi yang terputus dihentikan dulu. Port dipilih dari 20000–32000, di bawah
  port efemeral Android: port yang sedang dipakai koneksi aplikasi lain pernah membuat server gagal
  (`EADDRINUSE`); bila gagal, radar mencoba sekali lagi di port lain.
- **Sisa risiko:** server tidak punya autentikasi dan tidak bisa diikat ke localhost, jadi selama sesi ia bisa
  dihubungi dari jaringan yang sama dengan HP (Wi-Fi, tailnet). Pakai Wi-Fi yang kamu percaya (tanpa tamu), atau
  data seluler (koneksi masuk dari internet umumnya diblok operator; hanya perangkat tailnet-mu yang bisa masuk).
- Bila paketnya tidak ada atau servernya gagal jalan, radar kembali ke `uiautomator dump` (`"auto"`).
  `ui_backend = "uiautomator2"` mewajibkannya, `"cli"` selalu memakai `uiautomator dump`. `radar doctor`
  menampilkan cara baca yang dipakai.

Hasil uji HP asli (Infinix SMART 10, Android 15, 18 Des 2026):
- **Shopee 3.87**: jalan penuh lewat uiautomator2 (tab Produk → Terbaru → 3 layar, ±65 detik dan ±9 mAh per toko).
  Judul diawali `00` (lencana gambar *Star+*) dan tiap kartu memuat rating toko `4.8 Penilaian Toko`; keduanya
  sudah ditangani di aturan kartu Shopee (`title_strip_patterns`, `ignore_patterns`).
- **Tokopedia 45.4**: halaman toko terbuka langsung di tab Produk, tetapi **teks kartu, tab, dan tombol urutan tidak
  diekspos ke aksesibilitas sama sekali** (node kosong; hanya `product cover image`, `add to cart button`), baik
  lewat `uiautomator dump` maupun uiautomator2, juga bila aksesibilitas aktif sebelum aplikasi dibuka. Karena itu
  Tokopedia dibaca dengan **OCR** (4.2): Produk → Terbaru → 3 layar, ±11 produk, ±80 detik dan ±7 mAh per toko.
  Judul hasil OCR stabil antar-run (run kedua mengenali 10 dari 11 produk yang sama).
- **Blibli (Des 2026)**: teks terbaca lewat uiautomator2. Kunjungan pertama ke halaman seller menampilkan panduan
  "Oke, mengerti" (ditutup otomatis); tombol urutan berupa **ikon tanpa teks** (resource-id `layout_sort_chip`,
  langkah navigasi dengan `rid`) yang membuka lembar Terlaris/Termurah/Termahal/Terpopuler/**Terbaru**/Terdekat;
  daftar "Semua produk" ada di bawah flash sale dan kategori, jadi layar digulir dulu (`list_anchor`, `list_scrolls`).
  ±80 detik dan ±5 mAh per toko; harga coret dibaca dari `tv_strike_through_price` (ditulis tanpa "Rp").
  Seller nonaktif ("Seller sedang tidak aktif") langsung dilewati sebagai toko tidak ditemukan.

### 4.2 OCR untuk Tokopedia (`[marketplaces.tokopedia.ocr]`)
Bila dump layar nyaris tanpa teks (`mode = "auto"`: < 3 node bertext dan < 5% dari semua node), radar mengambil
screenshot dan membacanya dengan **Tesseract** di VPS/laptop (bukan di HP):
1. kotak gambar dari pohon UI (foto produk, ikon) ditutup putih dulu, supaya teks di dalam foto tidak ikut terbaca;
2. Tesseract (`--psm 11`, bahasa `ind+eng`, 1 thread) membaca kata + kotaknya; baris dengan kepercayaan rata-rata
   < 60 dibuang (sisa gambar, baris terpotong di tepi layar);
3. perbaikan kecil per marketplace (`fixups`), mis. `Rp8.000z` → `Rp8.000` (ikon di sebelah harga terbaca `z`);
4. judul 2 baris digabung lagi; baris harga, terjual, rating, dan lencana tidak ikut digabung;
5. tiap baris jadi node teks di kotak terdalam yang memuatnya (kartu, tab, baris urutan), lalu navigasi, pengaman
   (CAPTCHA/login), dan parser kartu bekerja seperti biasa.

Yang perlu diketahui:
- **Harga coret tidak dibaca**: garis coretnya membuat OCR salah baca (`Rp450-000`, `Rp9-909`), jadi baris itu
  ditolak; harga akhir, angka terjual (`13 terjual`, `96,5 rb terjual online`), dan rating terbaca.
- **Judul terpotong** sesuai tampilan (2 baris, diakhiri `...`). Produk dikenali dari judul terpotong itu.
- Biaya: ±2–3 detik CPU (1 core) per layar, ±6 layar per toko. Screenshot tidak dikirim ke mana pun.
- Setiap layar ber-OCR menyimpan `run<id>_<label>_ocr.xml` (pohon + teks OCR) di samping XML/PNG mentah. Untuk
  menyetel tanpa HP: `python -m radar parse-xml run5_p1.xml --png run5_p1.png -m tokopedia`.
- `mode = "always"` selalu memakai OCR (run batal bila tesseract tidak ada), `"off"` mematikannya.

---

## 5. Menjalankan

| Perintah | Fungsi |
|---|---|
| `python -m radar collect -m shopee` | ambil tab Terbaru semua toko Shopee di config |
| `python -m radar collect -m all` | Shopee lalu Tokopedia lalu Blibli (berhenti total bila ada CAPTCHA) |
| `python -m radar collect --dry-run -m all` | tampilkan toko yang akan diambil, tanpa menyentuh HP |
| `python -m radar score [--label BREAKOUT NAIK]` | tabel skor di terminal (`--format csv --out x.csv`) |
| `python -m radar report` | laporan HTML di `reports/` (dengan potongan gambar kartu sebagai bukti) |
| `python -m radar serve` | dashboard di http://127.0.0.1:8080 (filter per marketplace, `/api/scores` JSON) |
| `python -m radar doctor` | cek kesiapan |

**Skor baru bermakna setelah minimal 2 run dengan jarak ≥ 3 hari** (jadwal ideal: Selasa & Jumat).

### Arti label
- **BREAKOUT**: skor ≥ 60 dan ≥ 2 terjual/hari dalam jendela 14 hari.
- **NAIK**: skor ≥ 35 dan ada kenaikan.
- **BARU**: baru muncul di tab Terbaru, belum cukup data untuk dihitung.
- `(?)`: angka publik dibulatkan (mis. `10RB+`), kenaikan lebih kecil dari resolusinya belum pasti.

### Komponen skor (0–100, bobot di `[scoring]`)
- 40% **kecepatan** tambahan terjual per hari (skala log, 100/hari = penuh)
- 20% **pertumbuhan relatif** terhadap angka awal (0→300 lebih kuat dari 10RB→10,3RB)
- 25% **dibanding median toko** yang sama (toko besar tidak otomatis menang)
- 10% **kebaruan** produk di tab Terbaru, 5% **pertumbuhan ulasan**

Blibli jarang menampilkan angka terjual; bila tidak ada, radar memakai **jumlah ulasan** sebagai ukuran (kolom `metric = ulasan`).

---

## 6. Pengaman (guardrails) dari laporan

- Jeda acak 2,5–7 detik antar aksi, istirahat panjang tiap ±8 aksi, 20–60 detik antar toko; titik tap & geseran bervariasi.
- **Kuota 250 halaman/hari per HP** (laporan: batas aman 150–400). Toko yang paling lama tidak diambil didahulukan.
- Maks. 3 layar tab Terbaru per toko (≈ 12–18 produk terbaru).
- **Auto-stop** saat CAPTCHA, halaman login, peringatan akun ("aktivitas tidak biasa", "akun dibatasi"), atau layar
  hitam/FLAG_SECURE. Radar **tidak mencoba melewati** CAPTCHA atau blokir apa pun. Kejadian dicatat, notifikasi dikirim,
  dan run berikutnya **ditahan 48 jam**. Setelah kamu cek HP secara manual, jalankan dengan `--force` bila sudah aman.
- Run batal sebelum mulai bila baterai < 25%, suhu > 42°C, layar terkunci, atau aplikasi belum terpasang.
- Notifikasi Telegram: isi env `RADAR_TG_TOKEN` (token bot) dan `RADAR_TG_CHAT` (chat id). Tanpa itu, peringatan hanya di log/dashboard.

> **Catatan ketentuan layanan:** Shopee, Tokopedia, dan Blibli punya syarat penggunaan yang bisa membatasi
> pengambilan data otomatis, termasuk dari aplikasi. Prototype ini hanya membaca data publik yang terlihat oleh pembeli
> biasa, dengan beban sangat rendah, dan berhenti saat diminta verifikasi. Keputusan memakainya, dan untuk apa, ada
> di tanganmu; ada baiknya membaca ketentuan tiap marketplace sebelum dipakai untuk layanan komersial.

---

## 7. Pindah ke VPS (mis. 194.233.77.133)

Arsitektur sesuai laporan: **HP tetap di tempatmu**, VPS mengendalikannya lewat **Tailscale** (VPN privat) dan `adb` port 5555.
Port adb **tidak pernah** dibuka ke internet.

### 7.1 Tailscale
1. Pasang Tailscale di VPS (`curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up`) dan aplikasi Tailscale di HP,
   login ke akun Tailscale yang sama. Catat IP HP (`100.x.y.z`) di aplikasi Tailscale.
2. (Disarankan) Atur ACL Tailscale agar hanya VPS yang boleh mengakses HP port 5555.

### 7.2 adb lewat jaringan
Dari laptop, dengan HP tersambung USB:
```bash
adb tcpip 5555          # ulangi setiap kali HP reboot (lalu cabut USB)
```
Di VPS:
```bash
adb connect 100.x.y.z:5555
adb devices             # harus muncul "100.x.y.z:5555  device", terima dialog di HP bila muncul
```
Matikan koneksi adb dari laptop saat VPS yang mengendalikan (satu pengendali saja).

### 7.3 Upload dan pasang
Dari laptop (ganti `user` dengan user SSH-mu di VPS):
```bash
rsync -av --exclude .venv --exclude data --exclude reports --exclude captures \
  marketplace-radar/ user@194.233.77.133:~/marketplace-radar/
ssh user@194.233.77.133
cd ~/marketplace-radar && sudo bash deploy/install_vps.sh
```
Skrip ini: membuat user `radar`, memasang ke `/opt/marketplace-radar` dengan virtualenv, menyalin
`/etc/marketplace-radar.env`, dan menyalakan **systemd timer 2x seminggu (Selasa & Jumat, mulai 08:00 WIB, diacak sampai 3 jam)**
serta dashboard di 127.0.0.1:8080.

Lalu:
```bash
sudo nano /etc/marketplace-radar.env        # RADAR_ADB_SERIAL=100.x.y.z:5555, token Telegram (opsional)
sudo nano /opt/marketplace-radar/config.toml # salin daftar toko & penyetelan selector dari laptop
sudo -u radar /opt/marketplace-radar/.venv/bin/python -m radar -c /opt/marketplace-radar/config.toml doctor
systemctl list-timers radar-collect.timer
sudo systemctl start radar-collect.service   # uji satu sesi sekarang (log: journalctl -u radar-collect -f)
```
Pindahkan juga `data/radar.db` dari laptop bila ingin melanjutkan riwayat snapshot.

**Dashboard** dari laptop lewat SSH tunnel: `ssh -L 8080:127.0.0.1:8080 user@194.233.77.133`, lalu buka http://127.0.0.1:8080.
Jangan membuka port 8080/5555 di firewall VPS (`sudo ufw deny 5555; sudo ufw deny 8080`).

### 7.4 Alternatif
- **cron** (tanpa systemd timer): lihat `deploy/crontab.example`.
- **Docker** (jalur yang dipakai bila Python di VPS di bawah 3.11, mis. Ubuntu 20.04; image memakai Python 3.12).
  Kode di `/opt/marketplace-radar`, network host agar Tailscale terjangkau, dashboard di **127.0.0.1:8090**.
  ```bash
  # dari laptop: kirim hanya file yang ada di git (config.toml, data/, reports/ di VPS tidak tersentuh)
  git ls-files -z | rsync -a --from0 --files-from=- --no-owner --no-group ./ user@194.233.77.133:/opt/marketplace-radar/
  # di VPS, sekali saja: cp config.example.toml config.toml; cp deploy/marketplace-radar.env.example /etc/marketplace-radar.env
  cd /opt/marketplace-radar
  docker compose -f deploy/docker-compose.yml build
  docker compose -f deploy/docker-compose.yml run --rm radar doctor   # perintah radar apa pun: run --rm radar <perintah>
  docker compose -f deploy/docker-compose.yml up -d web               # dashboard: ssh -L 8090:127.0.0.1:8090 user@194.233.77.133
  ```
  Kunci adb disimpan di volume `adb-keys`, jadi izin debugging di HP cukup diterima sekali. Jalur Docker belum punya
  jadwal otomatis; timer systemd di `deploy/systemd/` memakai virtualenv, bukan Docker.
- **PostgreSQL**: `pip install "psycopg[binary]"`, isi `RADAR_DB_URL=postgresql://...` di `/etc/marketplace-radar.env`.
  Tabel dibuat otomatis. (Jalur PostgreSQL ditulis tapi belum diuji di sini; SQLite cukup untuk 30–50 toko.)

---

## 8. Menambah marketplace / toko
- Toko: tambah blok `[[stores]]`.
- Marketplace baru: salin `radar/marketplaces/blibli.py`, isi `package`, `domains`, `nav_steps`, aturan kartu,
  lalu daftarkan di `radar/marketplaces/__init__.py`. Tambah render layar di `tests/fakeapp.py` untuk test.

## 9. Masalah umum
| Gejala | Penyebab & langkah |
|---|---|
| `Device tidak siap` | kabel/USB debugging belum diizinkan; di VPS: `adb connect` ulang, cek Tailscale, ulangi `adb tcpip 5555` setelah HP reboot |
| `layar tidak terbaca padahal tidak hitam` | halaman belum termuat setelah `load_timeout_s`, atau `uiautomator dump` gagal: lihat PNG `_dumpfail`; pasang uiautomator2 (4.1), matikan animasi di Opsi pengembang |
| `could not get idle state` (log) | layar tidak pernah diam (video Live, hitung mundur): pakai uiautomator2 (4.1) |
| `... tesseract (OCR) belum terpasang` | layar Tokopedia tanpa teks aksesibilitas: pasang `tesseract-ocr` + `tesseract-ocr-ind` (4.2) |
| `Tidak menemukan '^Terbaru$'` | teks tombol berbeda: `capture` lalu sesuaikan `nav_steps` |
| `Tidak menemukan '^Penilaian Produk$'` (model 1) | judul bagian ulasan berubah: lihat `run<id>_toreviews*.xml`, sesuaikan `[marketplaces.shopee.ui] review_open` |
| kejadian `star_filter_missing` (model 1) | popup bintang berubah: lihat `run<id>_star<n>_open.xml`, sesuaikan `star_select`; ulasan tetap dibaca tanpa filter |
| laporan merek: toko "(tidak terbaca)" | detail dibuka tetapi bagian toko tidak ketemu dalam `detail_scrolls` gulir: lihat `run<id>_detail_<n>_s*.png`, naikkan `detail_scrolls` |
| model 5 mencatat `(tanpa varian)` padahal produknya bervarian | judul grup/chip varian tidak terbaca: lihat `run<id>_product.xml`/`_variants.xml`, sesuaikan `variant_header` / `variant_open` |
| `tidak ada kartu produk terbaca` | struktur kartu berbeda: `capture` + `parse-xml`, sesuaikan `card_rules` |
| `Masih masa jeda setelah 'captcha'` | buka HP, cek aplikasi normal kembali, lalu `collect --force` |
| `foreign_app` | link toko terbuka di browser/aplikasi lain: ganti bentuk URL toko |

## 10. Test
```bash
pip install -r requirements-dev.txt
python -m pytest -q
python tools/make_fixtures.py     # tulis ulang contoh XML di tests/fixtures/
python tools/demo_jobs.py         # tulis ulang docs/contoh_<model>.html
```

---

## 11. Lima model lainnya (1, 2, 4, 5, 6)

### 11.1 Yang sama untuk semua model

- **Setup HP, ADB, Tailscale, VPS: sama persis** dengan bagian 3 dan 7. Tidak ada yang perlu dipasang lagi.
- **Target ditulis di `config.toml`** di bagian `[jobs.<model>]` (contoh lengkap ada di `config.example.toml`).
  Cek isinya tanpa menyentuh HP: `python -m radar jobs` dan `python -m radar <model> collect --dry-run`.
- Perintah tiap model sama polanya:
  ```bash
  python -m radar <model> collect [-m shopee|tokopedia|blibli|all] [--target key ...] [--dry-run] [--force]
  python -m radar <model> report  [--days 30] [--out reports/x.html]   # laporan HTML
  python -m radar <model> csv     [--days 30] [--out reports/x]        # satu CSV per tabel (bisa dibuka di Excel)
  ```
- **Pengaman yang sama berlaku**: jeda acak, variasi titik tap, auto-stop + jeda 48 jam saat CAPTCHA/login/peringatan
  akun/layar hitam, cek baterai/suhu/layar terkunci, notifikasi Telegram. Tambahan untuk model baru:
  - Sesi **tidak pernah mengetuk** tombol yang mengubah sesuatu: Beli, Keranjang, Checkout, Bayar, Klaim voucher, Ikuti,
    Chat, Favorit, dan sejenisnya (daftar di `radar/session.py`). Bila selector salah dan mengarah ke tombol itu,
    sesi berhenti dengan galat, bukan mengetuknya.
  - Tidak login, tidak menyimpan nama/username pengulas atau pembeli.
  - **Kuota 250 halaman/hari dihitung untuk semua model bersama.** Tiap model juga punya `daily_page_cap` sendiri;
    target yang tidak kebagian jatah dikerjakan lebih dulu pada run berikutnya (bergilir otomatis).
  - **Satu HP, satu pekerjaan.** Bila dua jadwal bertabrakan, yang kedua menunggu (kode keluar 4; `run_job.sh`
    mencoba lagi tiap 5 menit sampai 2 jam).
- Catatan ketentuan layanan di bagian 6 berlaku untuk semua model.

**Anggaran halaman per hari (1 HP, kuota 250)** — angka bawaan di `config.example.toml`:

| Model | Biaya per target | `daily_page_cap` | Kira-kira muat |
|---|---|---|---|
| 3 Radar (Selasa & Jumat) | 3–4 layar per toko | (kuota umum) | 30 toko ≈ 100 halaman |
| 1 Ulasan | ±9 (produk + 3 bintang × 2 layar) | 50 | 5 produk/hari ≈ 35 produk/minggu |
| 2 Share of shelf | 3 layar per kata kunci (top 12) | 60 | 20 sesi/hari ≈ 6–7 kata kunci × 3 sesi |
| 4 Brand/MAP | ±6 layar + maks. 5 halaman detail | 40 | 3–4 kata kunci per hari jalan |
| 5 Stok | 1 + 1 per varian | 30 | 3–5 SKU/hari |
| 6 Promo | 3 layar per toko / kata kunci | 40 | 10–13 toko pada hari momen |

Jumlah semua jatah bisa melebihi 250 pada hari Selasa/Jumat; kuota umum tetap menang dan sisa target dikerjakan
besoknya. Laporan menyarankan 150–400 halaman/hari per HP. **Untuk skala laporan** (mis. 50 kata kunci × 3 sesi
untuk share of shelf) satu HP tidak cukup: kurangi kata kunci, turunkan `top_n`, atau pakai 2–3 HP (satu config dan
satu `device.serial` per HP).

**Menyetel selector untuk layar asli.** Model baru membaca layar lain (halaman produk, ulasan, panel varian, halaman
depan toko, hasil pencarian). Semua pola teksnya ada di `radar/marketplaces/ui.py` dan bisa ditimpa per marketplace
tanpa mengubah kode:
```bash
python -m radar capture --name ulasan -m shopee --page reviews    # buka layar ulasan di HP dulu
python -m radar parse-xml captures/ulasan_....xml -m shopee --page reviews
#   --page product | reviews | variants | offers
```
```toml
[marketplaces.shopee.ui]
star_filter = '^(★\s*)?{n}(\s*bintang|\s*★)?(\s*\([\d.,]+\s*(rb|jt)?\+?\))?$'
review_open = [{ pattern = "^lihat semua", near = "penilaian produk", scrolls = 3 }]
variant_open = [{ pattern = "^pilih variasi", optional = true, scrolls = 1 }]
search_url = "https://shopee.co.id/search?keyword={q}"
```

**Yang sudah teruji vs yang wajib dicek di HP asli.** Semua alur di bawah teruji di HP tiruan (`tests/fakejobs.py`) yang
meniru halaman produk, layar ulasan dengan filter bintang, panel varian, hasil pencarian dengan label iklan, dan halaman
depan toko dengan voucher/flash sale. Simulator itu buatan sendiri, bukan salinan aplikasi. Yang **belum terbukti**
dan perlu dicek sekali per marketplace dengan `capture` + `parse-xml --page`:
1. Teks tombol: "Lihat Semua" ulasan, chip bintang, "Pilih Variasi", label "Ad"/"Iklan", format hitung mundur flash sale.
2. Apakah link pencarian (`search_url`) dan link produk terbuka di aplikasi, bukan di browser.
3. Apakah aplikasi menampilkan **angka stok** per varian tanpa login. Bila tidak, model 5 hanya bisa membaca
   "ada / habis" (chip nonaktif), dan perkiraan laku/hari kosong.
4. Apakah ulasan bisa dibaca tanpa login (bila diminta login, sesi berhenti dan tidak mencoba login).
5. Kata seperti "akun diblokir" di dalam teks ulasan bisa memicu auto-stop. Ini sengaja dibiarkan (lebih aman berhenti),
   cek kejadiannya di laporan lalu jalankan dengan `--force` bila HP normal.

### 11.2 Model 1 — Review & Pain-Point Mining (`radar reviews`)

Membaca ulasan **1–3 bintang** produk pesaing (memakai filter bintang di aplikasi), mengelompokkan keluhan
(bahan, ukuran, warna beda, rusak, tidak berfungsi, tidak lengkap, palsu/KW, pengiriman, kemasan, bau/rasa,
efek samping, pelayanan, harga), lalu membuat **peta keluhan per kategori produk** dan contoh kalimatnya.

```toml
[jobs.reviews]
daily_page_cap = 60      # ±12 halaman per produk (Shopee, pages_per_star = 2) -> ±5 produk per hari
stars = [1, 2, 3]
pages_per_star = 2
rescan_days = 7          # produk yang sudah dibaca 7 hari terakhir dilewati
classifier = "rules"     # atau "claude"

[[jobs.reviews.targets]]
marketplace = "shopee"
name = "Serum pesaing A"
url = "https://shopee.co.id/product/111/222"   # link produk (shopid/itemid)
category = "skincare"
```
- Jalankan: `python -m radar reviews collect` lalu `python -m radar reviews report`.
- Klasifikasi ulang setelah mengubah aturan/pengklasifikasi: `python -m radar reviews reclassify`.
- Ulasan yang sama tidak disimpan dua kali. Nama pengulas dan balasan penjual tidak disimpan.
- **Pengklasifikasi.** Bawaan `rules`: aturan kata kunci Bahasa Indonesia (termasuk singkatan seperti "gk", "bgt"),
  offline dan gratis. Opsi `claude` memakai Claude API (model `claude-opus-5-5`) untuk ulasan yang bahasanya tidak
  baku. **Bila diaktifkan, teks ulasan (tanpa nama pengulas) dikirim ke Anthropic API dan dikenai biaya API.**
  Pasang `pip install anthropic`, lalu siapkan kredensial di laptop/VPS:
  ```bash
  ant auth login   # or set ANTHROPIC_API_KEY
  ```
  (Di VPS bisa juga lewat `ANTHROPIC_API_KEY` di `/etc/marketplace-radar.env`. Jangan menulis key di `config.toml`.)
  Bila Claude gagal atau tidak tersedia, ulasan otomatis diklasifikasi dengan aturan offline.
- Jadwal bawaan: tiap hari 10:30 WIB dengan jatah kecil, jadi daftar produk terbaca bergilir dalam seminggu.
- **Uji HP asli Shopee (18 Des 2026, satu produk tas sebagai contoh)**: ±3 menit dan ±12 halaman per produk,
  2 ulasan per bintang dengan `pages_per_star = 2` (kartu berisi video setinggi hampir satu layar). Tambah
  `pages_per_star` untuk lebih banyak ulasan (+1 ≈ +3 halaman per produk) dan naikkan `daily_page_cap`.
  - Shopee 3.87 tidak punya tombol "Lihat Semua" ulasan: judul bagian **"Penilaian Produk"** yang diketuk. Gulir untuk
    mencarinya memakai seret-tahan (lihat di bawah); swipe biasa meluncur melewati judul itu.
  - Filter bintang berupa popup (**Bintang** → baris bintang → **OK**), **satu bintang per kali**: tombolnya lalu
    bertuliskan "1 Bintang (59)". Filter dianggap terpasang bila tulisan itu berubah; bila tidak, daftar dibaca tanpa
    filter dan hanya ulasan yang ikon bintangnya ≤ 3 disimpan (kejadian `star_filter_missing` di laporan).
  - Satu ulasan = satu kartu `rating_card`. Bintang dibaca dari ikon `icon_star1..5`. Nama pengguna (`author_username`,
    huruf kecil seperti nama akun, lolos dari deteksi nama biasa) dibuang lewat resource-id. Balasan penjual dibuang.
    Ulasan dengan **"Update Penilaian"** tetap satu baris: `teks asli | Update: teks tambahan`. Isian seperti
    "Desain: Kecewa" atau "Kapasitas: ke besaran" ikut dibaca (sering berisi keluhannya).
  - **Gulir per kartu dengan seret-tahan** (`input motionevent`, Android 11+): swipe biasa meluncur ±20% lebih jauh
    dari usapannya sehingga bagian atas kartu berikutnya (ikon bintang, varian, awal teks) terpotong. Seret-tahan
    menggeser tepat sejauh yang dihitung, jadi kartu yang belum utuh dibawa ke atas daftar dan terbaca lengkap.
    Kartu yang lebih tinggi dari daftar dibaca dua bagian lalu disambung. Android < 11: kembali ke swipe biasa.
  - Ulasan tahun berjalan tertulis tanpa tahun ("06 Mar"); disimpan dengan tahunnya ("06 Mar 2026") agar tetap satu
    baris ketika aplikasi mulai menulis tahunnya.
  - Link produk: di aplikasi **Bagikan → Salin Link** memberi link pendek `id.shp.ee/...`; buka di browser lalu salin
    alamat akhirnya `https://shopee.co.id/product/<shopid>/<itemid>` (bentuk ini yang sudah teruji).
  - Aturan offline ditambah dari ulasan asli ("kecil banget", "ke besaran", "tidak sesuai yg dipesan"), tetapi keluhan
    berbahasa bebas masih bisa jatuh ke "lainnya" (mis. "bahannya kayak kanvas gak yakin waterproof"): pakai
    `classifier = "claude"` bila cakupannya kurang.
  - **Belum diuji di HP**: ulasan Tokopedia (layarnya tanpa teks aksesibilitas, perlu OCR) dan Blibli (produk contoh
    hanya menampilkan ulasan seller).

### 11.3 Model 2 — Share of Shelf & Ad Tracking (`radar shelf`)

Mencari kata kunci di aplikasi, membaca **top-N hasil pencarian** (posisi, posisi organik, label iklan, harga,
terjual, rating), mengenali merek dari alias, lalu menghitung:
- **share of shelf berbobot posisi** per merek per kata kunci, slot iklan per sesi, posisi terbaik;
- **kepadatan iklan per jam WIB** (karena dijalankan pagi, siang, malam) dan merek yang paling sering beriklan;
- **celah kata kunci**: permintaan tinggi (median terjual top-10 organik) × rating pemain rendah → label CELAH/PANTAU.

```toml
[jobs.shelf]
daily_page_cap = 60
top_n = 12
marketplaces = ["shopee", "tokopedia"]
keywords = ["serum niacinamide", "sunscreen spf 50"]
my_brands = ["Glowia"]
[jobs.shelf.brands]
Glowia = ["glowia"]
Somethinc = ["somethinc"]
```
- Tidak ada tap sama sekali: hasil pencarian dibuka lewat link pencarian lalu digulir. Halaman pertama ditunggu sampai
  kartu termuat (sama dengan model 3).
- **Uji HP asli (18 Des 2026, kata kunci uji "tas ransel")**: 12 hasil teratas terbaca di ketiga marketplace,
  ±40 detik per kata kunci per marketplace, lengkap dengan posisi, judul, merek (dari alias), harga, terjual, rating.
  - Shopee: label kartu "Garansi Harga Terbaik" (`itemCardLabel`) diabaikan; awalan judul `!!` (lencana Mall/ORI)
    dibuang; banner iklan toko di paling atas (berlabel "Ad") bukan produk dan tidak dihitung.
  - Tokopedia: kartu hasil pencarian tanpa teks aksesibilitas → OCR (skala 2×, ambang 200 untuk teks abu-abu kecil).
    Harga akhir dan harga coret satu baris → diambil harga pertama; judul = teks ≤ 220 px di atas harga
    (`title_max_gap`), jadi tulisan di dalam foto dan nama toko di bawah harga tidak ikut; lencana "Power Shop" dibuang.
    Angka terjual/rating sesekali salah baca (mis. 4,8 terbaca 4,0).
  - Blibli: judul hanya dari `tv_product_name`; "4,8 rating seller" (rating toko) diabaikan.
  - **Iklan belum terbukti**: di 12 teratas "tas ransel" tidak ada kartu produk berlabel iklan di ketiga aplikasi
    (hanya banner toko Shopee). Deteksi iklan memakai teks "Ad"/"Iklan"/"TopAds"/"Sponsored" pada kartu; cek ulang
    dengan kata kunci sungguhan (lihat `run<id>_search_p*.png`).
- Jadwal bawaan: 09:00, 13:00, 20:00 WIB. Kata kunci yang paling lama tidak dibaca didahulukan.

### 11.4 Model 4 — Brand Protection & MAP Monitoring (`radar brand`)

Mencari merek Anda, menandai listing yang **harganya di bawah MAP** (minimum advertised price, bisa berbeda per ukuran
lewat `map_rules`) dan **dugaan palsu** (kata seperti "KW", "grade ori", "replika" di judul, atau harga jauh di bawah
MAP). Halaman detail **hanya dibuka untuk listing yang mencurigakan** (maks. `max_detail_per_keyword`), untuk
mencatat nama toko, lokasi, dan screenshot sebagai bukti. Toko resmi di `official_stores` dipisahkan.

```toml
[[jobs.brand.brands]]
name = "Glowia"
aliases = ["glowia"]
map_price = 89000
tolerance_pct = 2
official_stores = ["Glowia Official"]
keywords = ["glowia serum", "glowia toner"]
map_rules = [{ match = "100ml", map_price = 129000 }]
```
- Hasil: tabel temuan (dugaan palsu dulu) dengan bukti, dan sensus penjual per merek. Notifikasi Telegram berisi ringkasan.
- **Tindak lanjut tetap manual**: radar tidak melapor ke marketplace, tidak menghubungi penjual. Temuan adalah dugaan
  otomatis; cek dulu sebelum bertindak.
- Jadwal bawaan: Senin, Rabu, Jumat 14:00 WIB.
- Kata di `counterfeit_words` dicocokkan sebagai **kata utuh** ("kw" tidak menandai "Kwalitas"); entri berisi `\`
  dianggap regex.
- **Uji HP asli (18 Des 2026, merek toko contoh, MAP rekaan)**: pembacaan hasil pencarian sama dengan model 2. Per kata
  kunci per marketplace ±1–2,5 menit dan 7–11 halaman dengan `max_detail_per_keyword = 2`; tiap detail yang dibuka
  = 1 halaman + paling banyak `detail_scrolls` (bawaan 3) gulir untuk mencari bagian toko.
  - **Nama toko**: Shopee di halaman detail, ±1 gulir di bawah judul (`labelShopUserName`). Tokopedia di halaman
    detail, tetapi bagian tokonya tanpa teks aksesibilitas: dibaca dengan OCR, nama = baris di atas lokasi toko
    ("Kab. Bekasi (+3 lokasi) · 319 total barang"); toko resmi (Mall) letaknya lebih bawah (±2 gulir). Blibli
    menulis nama toko resmi/flagship langsung di kartu hasil pencarian (tidak perlu membuka detail); penjual biasa
    hanya menulis kotanya, jadi detailnya dibuka (`tv_supplier_name`).
  - Harga untuk MAP diambil dari kartu hasil pencarian; layar detail yang sudah digulir berisi kartu rekomendasi
    produk lain, jadi harga/lokasinya tidak dipakai.
  - Setelah kembali dari detail, daftar hasil tetap di posisi yang sama (Shopee, Tokopedia, Blibli). Sebelum
    mengetuk kartu berikutnya radar tetap memastikan kartunya masih di tempat; bila daftar berpindah, kartu itu
    dilewati agar nama toko produk lain tidak tercatat sebagai bukti. Ketukan yang tidak membuka halaman produk
    tidak diikuti tombol kembali.
  - Toko yang cocok dengan `official_stores` ditandai `official_check` / `official_under_map`, bukan pelanggaran.
  - Harga jauh **di atas** MAP (mis. listing Rp2.400.000 untuk tas puluhan ribu) tidak dianggap pelanggaran.

### 11.5 Model 5 — Stockout Alert (`radar stock`)

Membuka halaman produk pesaing, membuka panel varian, mengetuk **tiap varian yang masih tersedia** (maks.
`max_variant_taps`) untuk membaca angka stok. Varian yang chip-nya nonaktif/bertulisan Habis dicatat stok 0 tanpa diketuk.
Peringatan dikirim saat varian **habis**, **semua varian habis**, atau **menipis** (≤ `low_stock`), dengan saran:
*"pertimbangkan menaikkan iklan untuk kata kunci '…'"* (kata kunci diisi per target). Laporan menampilkan papan stok
dan perkiraan laku per hari dari selisih stok.

```toml
[jobs.stock]
daily_page_cap = 60      # ±3–7 halaman per SKU (1 halaman produk + 1 per varian yang diketuk)
low_stock = 10
[[jobs.stock.targets]]
marketplace = "shopee"
name = "Hoodie pesaing"
url = "https://shopee.co.id/product/333/444"
keyword = "hoodie polos"
```
- Jadwal bawaan: tiap hari 07:00 WIB. Untuk SKU yang sangat laku, tambah jadwal (mis. 2x sehari) asal jatah cukup.
- Radar tidak menaikkan iklan sendiri; itu keputusanmu di Seller Center.
- **Uji HP asli (18 Des 2026, satu produk per marketplace)**: ±1 menit dan 3–7 halaman per SKU. Panel tombol
  Beli/Keranjang **tidak pernah dibuka**, jadi yang terbaca hanya yang tampil di halaman produk:

  | | Nama varian | Varian habis | Angka stok |
  |---|---|---|---|
  | Tokopedia | baris **"6 Warna ›"** membuka panel "Pilih varian" (chip bernama) | tombol panel jadi **"Stok Habis"** (teruji); foto di halaman produk bertulisan "Habis" | **"Stok tersedia"** tanpa angka; angka diduga hanya saat menipis ("Sisa N", belum terlihat) |
  | Shopee | deretan **foto tanpa teks**; nama terbaca setelah foto dipilih ("Warna: Navy") | **belum terlihat** (kedua produk uji tersedia semua); radar menganggap tulisan "Habis" di foto atau di halaman sebagai habis | **tidak ada** (hanya di panel Beli/Keranjang) |
  | Blibli | chip bernama + "Warna: graphite" | **"(Stok habis)"** di samping nama + spanduk "Stoknya lagi habis…" (teruji) | **tidak ada**; ada "Terjual 57" (angka pasti, per produk) |

  - Tiap varian diketuk satu per satu (maks. `max_variant_taps`) lalu dicek bahwa judul grupnya benar-benar
    berganti ke varian itu; varian yang sudah terpilih tidak diketuk lagi (bisa membatalkan pilihannya).
  - Foto Shopee yang tidak bisa dipilih memakai nama dari urutan cek sebelumnya, supaya peralihan
    "tersedia → habis" tetap terdeteksi sebagai varian yang sama.
  - Akibatnya **perkiraan laku/hari** (selisih angka stok) umumnya kosong; yang andal adalah peringatan
    **habis / tersedia lagi / semua varian habis**. Harga per varian ikut tercatat (Shopee bisa beda per warna).
  - Tokopedia membuka produk dari hasil pencarian sebagai lembar di atas daftar, tetapi link produk langsung (yang
    dipakai radar) membuka halaman penuh. Link produk: **Bagikan → Salin link** (`tk.tokopedia.com/...`), buka lalu salin
    alamat akhirnya tanpa `?share_id=...`. Blibli: link `/p/...` berakhiran `ps--...` atau `is--...`.

### 11.6 Model 6 — Promo & Visual Offer Analytics (`radar promo`)

Pada **momen ramai** (tanggal kembar seperti 12.12, tanggal gajian 25–3, prime time 19–22 WIB) membaca halaman depan
toko pesaing: **voucher toko** (nilai, minimal belanja, maksimal potongan), **flash sale** + hitung mundur (jadi jam
berakhir/mulai), **paket/bundling**, serta kartu produk terlaris dengan screenshot. Kartu juga bisa diambil dari
hasil pencarian kata kunci. Analisis:
- **pola di kartu terlaris vs kartu lain** (lift): diskon besar, harga coret, badge Mall/Star, gratis ongkir,
  bundling/bonus di judul, kata promo, huruf kapital, warna dominan thumbnail (butuh Pillow);
- kedalaman promo per momen, jadwal flash sale pesaing, dan tabel voucher.

```toml
[jobs.promo]
daily_page_cap = 40
pages_per_store = 3
payday_days = [25, 26, 27, 28, 29, 30, 31, 1, 2, 3]
marketplaces = ["shopee"]
keywords = ["serum wajah"]
[[jobs.promo.targets]]
marketplace = "shopee"
name = "Toko pesaing A"
url = "https://shopee.co.id/toko_pesaing_a"
```
- `python -m radar promo collect --only-moments` hanya jalan pada tanggal kembar/gajian (dipakai di jadwal 19:30 WIB).
- Tombol "Klaim" voucher tidak pernah diketuk. Lift adalah korelasi, bukan bukti sebab: pakai untuk memilih ide uji A/B.
- Halaman depan toko dibaca setelah termuat (ada kartu atau penawaran). Label promo di dalam kartu produk (Blibli
  "Diskon 8%") tidak dihitung sebagai voucher toko.
- **Uji HP asli (18 Des 2026)**: toko Shopee & Tokopedia (outdoor) dan Blibli (flagship elektronik) + kata kunci uji, ±2 menit per
  marketplace (6 halaman). Yang terbaca:
  - Blibli: voucher toko (nilai %, maks. potongan), flash sale + hitung mundur (jadi jam berakhir), kartu produk.
  - Shopee: flash sale hanya **penandanya** (ID blok `flash_sale_ongoing`; judul & jam berupa gambar), kartu
    "Kamu Mungkin Suka"; label stok "STOK TERBATAS" bukan judul.
  - Tokopedia: link mendarat di tab Produk, kartu lewat OCR **tanpa angka diskon** (harga coret ditolak, label diskon di
    foto). Karena itu pola diskon di laporan gabungan bias; baca laporan per marketplace (`promo report -m shopee`).
  - **Sebagian besar promo halaman depan toko berupa banner gambar** ("12.12 Year End Sale · Up to 85% · Extra
    Voucher"). OCR banner sudah dicoba: kata promonya terbaca, tetapi angkanya salah baca (85% → 5%, 12.12 → 2.1),
    jadi belum dipakai.

### 11.7 Jadwal di VPS

`install_vps.sh` menyalin unit systemd tetapi **tidak** menyalakan model lain secara otomatis. Setelah target di
`config.toml` diisi dan dicek dengan `--dry-run`, aktifkan yang dipakai saja:
```bash
sudo systemctl enable --now radar-job@reviews.timer radar-job@shelf.timer radar-job@brand.timer \
     radar-job@stock.timer radar-job@promo.timer
systemctl list-timers 'radar-*'
sudo systemctl start radar-job@stock.service      # jalankan sekali sekarang
journalctl -u radar-job@stock.service -n 50
```
Opsi tambahan per model dibaca dari `/etc/marketplace-radar.env`, mis. `RADAR_ARGS_promo=--only-moments`.
Tanpa systemd: pakai baris di `deploy/crontab.example` (`deploy/run_job.sh <model>`). Laporan terbaru tiap model
ditulis ke `reports/<model>_latest.html`; buka lewat SSH tunnel atau salin ke laptop.
