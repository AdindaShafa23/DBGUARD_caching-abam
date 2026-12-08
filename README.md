# DBGuard

**PostgreSQL Performance Degradation Simulation, Monitoring & Automated Intervention Platform**

DBGuard mereproduksi kasus nyata di sistem informasi akademik: saat periode FRS, jumlah user
bersamaan melonjak sementara query sinkronisasi data warehouse yang berat ikut berjalan. Akibatnya
response time naik dan database akhirnya tidak bisa melayani request dengan normal. Di sebuah
database eksperimen yang terisolasi, DBGuard bisa:

* **mensimulasikan** tiga penyebabnya (lonjakan user bersamaan, heavy query, tekanan koneksi)
  dengan beban yang dibatasi dan bisa dihentikan;
* **memonitor** statistik PostgreSQL yang asli secara live (dashboard, Prometheus, Grafana);
* **mendeteksi** slow query, lock wait, deadlock dan koneksi penuh lewat agent otomatis yang
  menyimpan insiden dan mengirim email;
* **menindaklanjuti insiden secara otomatis** dan membuat **laporan rangkuman insiden** (resume
  report): penyebab, dampak, query/koneksi bermasalah, tindakan agent, status pemulihan, dan
  rekomendasi pencegahan;
* **menganalisis** execution plan (EXPLAIN / EXPLAIN ANALYZE) beserta rekomendasi;
* **mengoptimasi dan membuktikannya**: eksperimen index before/after yang terukur, plus uji k6
  baseline/load/spike yang tersimpan untuk dibandingkan.

> ⚠️ Untuk keperluan edukasi. Hanya arahkan ke database eksperimen yang terisolasi, **jangan
> pernah ke database production**.

![Overview](docs/screenshots/dashboard.png)

---

## Daftar isi

1. [Cara cepat: jalankan dengan Docker (direkomendasikan)](#1-cara-cepat-jalankan-dengan-docker-direkomendasikan)
2. [Cek bahwa semuanya sudah jalan](#2-cek-bahwa-semuanya-sudah-jalan)
3. [Tutorial pemakaian: dari normal → degradasi → deteksi → optimasi](#3-tutorial-pemakaian)
4. [Perintah sehari-hari (stop, start, reset, log)](#4-perintah-sehari-hari)
5. [Konfigurasi `.env`](#5-konfigurasi-env)
6. [Troubleshooting](#6-troubleshooting)
7. [Menjalankan tanpa Docker (manual)](#7-menjalankan-tanpa-docker-manual)
8. [Menjalankan automated test](#8-menjalankan-automated-test)
9. [Struktur project, hasil terukur & dokumentasi lain](#9-struktur-project-hasil-terukur--dokumentasi-lain)

---

## 1. Cara cepat: jalankan dengan Docker (direkomendasikan)

Dengan Docker, kamu **tidak perlu** menginstall PostgreSQL, Python, Node.js, k6, Prometheus
maupun Grafana. Semuanya berjalan di container.

### 1.1 Yang perlu disiapkan

| Kebutuhan | Keterangan |
|---|---|
| **Docker Desktop** (Windows / macOS) atau **Docker Engine + Compose plugin** (Linux) | Docker Compose **v2** (perintahnya `docker compose`, bukan `docker-compose`). Cek: `docker compose version` |
| RAM kosong ± **4 GB** | Docker Desktop: Settings → Resources → Memory minimal 4 GB |
| Disk kosong ± **3 GB** | untuk image dan volume database |
| Koneksi internet | hanya saat build/pull image pertama kali |
| Port yang belum dipakai | `8080`, `8000`, `3000`, `9090`, `8025`, `5432`, `9187` (bisa diganti di `.env`, lihat [§6](#6-troubleshooting)) |

Windows: pastikan Docker Desktop memakai backend **WSL 2** (default di versi baru).
macOS Apple Silicon (M1/M2/M3) didukung; image otomatis dibuild untuk ARM.

### 1.2 Langkah-langkah

**Langkah 1: ambil source code**

```bash
git clone <url-repo-kamu> dbguard      # atau ekstrak dbguard.zip
cd dbguard
```

**Langkah 2: buat file `.env` dari template**

```bash
# macOS / Linux / Git Bash
cp .env.example .env

# Windows PowerShell
Copy-Item .env.example .env
```

Buka `.env` lalu **ganti tiga password** ini (bebas, asal huruf/angka tanpa spasi atau `@ : / #`):

```env
POSTGRES_PASSWORD=change_me_db_password        # password database
EXPORTER_DB_PASSWORD=change_me_exporter_password
GRAFANA_ADMIN_PASSWORD=change_me_grafana_password
```

Variabel lain sudah punya default yang langsung jalan. File `.env` sudah masuk `.gitignore`,
jadi tidak akan ikut ter-commit.

**Langkah 3: build dan jalankan semua service**

```bash
docker compose up --build -d
```

Start pertama butuh sekitar **3–8 menit** (download image, build frontend & backend). Yang
terjadi otomatis:

1. PostgreSQL 16 start dengan `pg_stat_statements` aktif, dan role `dbguard_exporter` dibuat.
2. Backend menjalankan migrasi Alembic (16 tabel).
3. Backend mengisi dataset eksperimen (`SEED_SCALE=medium`: 20.000 user, 1.000 produk, 400.000
   transaksi, ±1 juta item; ±30 detik). Seeding hanya terjadi kalau database masih kosong.
4. Monitoring agent, Prometheus, postgres_exporter, Grafana (dashboard sudah ter-provision),
   Mailpit dan frontend ikut start.

**Langkah 4: tunggu sampai semua service sehat**

```bash
docker compose ps
```

Tunggu sampai `backend` berstatus **`(healthy)`** dan semua service lain **`Up`**. Untuk melihat
proses start backend:

```bash
docker compose logs -f backend
```

Backend siap kalau muncul log `"msg": "DBGuard API started"`. Tekan `Ctrl+C` untuk keluar dari
tampilan log (container tetap berjalan).

**Langkah 5: buka aplikasinya**

| Service | URL | Login |
|---|---|---|
| **DBGuard (aplikasi utama)** | **http://localhost:8080** | – |
| API + Swagger docs | http://localhost:8000/docs | – |
| Grafana | http://localhost:3000 | otomatis masuk sebagai viewer; admin: `admin` / `GRAFANA_ADMIN_PASSWORD` |
| Prometheus | http://localhost:9090 | – |
| Mailpit (inbox email alert) | http://localhost:8025 | – |

Selesai. Lanjut ke [§2](#2-cek-bahwa-semuanya-sudah-jalan) untuk memastikan semuanya terhubung.

---

## 2. Cek bahwa semuanya sudah jalan

Checklist 2 menit:

| # | Cek | Hasil yang diharapkan |
|---|---|---|
| 1 | `curl http://localhost:8000/api/health` (atau buka di browser) | `"status": "ok"`, `"database": {"up": true, ...}`, `"prometheus": {"reachable": true}` |
| 2 | Buka http://localhost:8080 | Halaman **Overview**; di header ada titik hijau **`dbguard_lab connected`** |
| 3 | Kartu status di Overview | **HEALTHY** dengan 8 KPI terisi (setelah ±10 detik; TPS dan Avg Query Duration butuh 2 sampel) |
| 4 | Menu **Alerts & Incidents** → kartu *Monitoring agent* | Health **HEALTHY · running**, *Last execution* terus bertambah |
| 5 | Menu **Live Monitoring** → tab *Prometheus & Grafana* | 3 target (`postgres_exporter`, `dbguard_api`, `prometheus`) berstatus **HEALTHY** |
| 6 | http://localhost:3000 | Dashboard **DBGuard — PostgreSQL Lab Overview** terbuka dan grafiknya terisi |
| 7 | Menu **Performance Testing** | Tidak ada banner merah "k6 is not installed" |
| 8 | Menu **Incident Reports** | Halaman terbuka (kosong sampai ada insiden pertama; coba jalankan simulasi skenario A) |

Kalau salah satu gagal, lihat [§6 Troubleshooting](#6-troubleshooting).

---

## 3. Tutorial pemakaian

Alur ini sekaligus skenario demo ±10 menit:
**beban naik → database tertekan → performa turun → terdeteksi → dirangkum → dianalisis → dioptimasi → pulih.**

### Langkah A: lihat kondisi normal (Overview)

Buka **Overview**. Semua angka diambil langsung dari statistik PostgreSQL
(`pg_stat_activity`, `pg_stat_database`, `pg_stat_statements`) setiap 5 detik:

* **Database Status, Active/Maximum Connections, Connection Utilization**
* **Slow Queries** (query aktif ≥ threshold), **Transactions/sec**, **Cache Hit Ratio**,
  **Avg Query Duration**
* Grafik riwayat (15m / 1h / 6h / 24h): koneksi, performa query, throughput, rollback rate, tren
  slow query.

Status dihitung dari threshold di menu Settings: **HEALTHY / WARNING / CRITICAL**, atau
**UNKNOWN** kalau data monitoring tidak tersedia. DBGuard tidak pernah menampilkan "sehat" palsu.

### Langkah B: buat database terdegradasi (Simulation Lab)

Buka **Simulation Lab**, pilih skenario, atur parameternya, lalu klik **Start simulation**.

| Skenario | Yang disimulasikan | Rekomendasi setting untuk demo |
|---|---|---|
| **A · Concurrent user spike** | User bersamaan (thread) yang membaca riwayat order, mencari transaksi via reference code, checkout dan update status, lewat connection pool yang dibatasi | Virtual users **100**, workload **Mixed**, durasi **90 s**, centang **"Run the warehouse-sync heavy query in parallel"** (meniru insiden FRS + sinkronisasi DW) |
| **B · Heavy query** | Query analitik berat dari template (JOIN multi tabel, GROUP BY, sort besar, filter dataset besar) | Pilih *Revenue by category per month* + *Top customers*, concurrency **3** |
| **C · Connection pressure** | Membuka banyak koneksi tambahan: idle, active (`pg_sleep`), idle in transaction, atau **lock contention** | 40 koneksi, mode **Active** (memicu slow query) atau **Lock contention** (memicu lock wait) |

Selama simulasi berjalan, kamu bisa melihat jumlah worker, operasi, ops/s, latency rata-rata dan
p95, koneksi DB serta sesi yang menunggu lock, semuanya live. Tombol **Stop** benar-benar
menghentikan worker dan membatalkan query yang sedang berjalan. Hasil akhir (p50/p95/p99,
throughput, error per jenis) tersimpan di **Simulation history**.

Batas keamanan: jumlah user, durasi dan koneksi punya batas maksimum (bisa diubah di Settings).
Skenario C tidak akan pernah mengambil slot koneksi terakhir, jadi monitoring tetap bisa jalan.

### Langkah C: amati degradasinya (Overview, Live Monitoring, Grafana)

* **Overview**: status berubah ke **WARNING/CRITICAL** beserta alasannya (misalnya
  "Connection utilization 85%", "12 session(s) waiting on locks", "3 new deadlock(s)").
* **Live Monitoring**:
  * *Connections*: grafik koneksi terhadap garis threshold dan `max_connections`, plus koneksi per aplikasi.
  * *Queries*: query yang sedang berjalan (literal disamarkan), slow query, top statement dari
    `pg_stat_statements`.
  * *Locks*: sesi yang terblokir, sesi pemblokir, wait event.
  * *Database*: ukuran, uptime, commit/rollback, cache hit, deadlock, temp file, dan sumber setiap metrik.
  * *Prometheus & Grafana*: status scrape target, grafik dari Prometheus, tombol ke Grafana.
* **Grafana** (http://localhost:3000): dashboard yang sama dari sisi postgres_exporter dan
  metrik DBGuard.

### Langkah D: lihat deteksi otomatis (Alerts & Incidents)

Monitoring agent berjalan terus (default tiap 10 detik) dan membuat alert ketika:

| Kondisi | Severity default |
|---|---|
| Query berjalan ≥ 2 s / ≥ 5 s | WARNING / CRITICAL |
| Utilisasi koneksi ≥ 70% / ≥ 90% | WARNING / CRITICAL |
| Sesi menunggu lock ≥ 5 s | WARNING (CRITICAL kalau ≥ 15 s) |
| Ada deadlock baru | CRITICAL |
| Cache hit ratio per interval < 90% | WARNING |
| Database tidak bisa dihubungi | CRITICAL |
| Statement dengan mean time tinggi (`pg_stat_statements`) | INFO |

Setiap alert berisi ID, waktu, severity, database, metrik, nilai terukur, threshold, query ID,
deskripsi, **rekomendasi tindakan**, dan status acknowledgement. Alert dideduplikasi: 50 sesi
yang menjalankan query lambat yang sama menjadi **1 alert**. Alert otomatis berstatus *resolved*
saat kondisinya sudah normal. Klik sebuah alert lalu **Acknowledge**.

**Email**: dengan `.env` default, email alert WARNING/CRITICAL dikirim ke **Mailpit** dan bisa
dilihat di http://localhost:8025. Untuk email sungguhan, lihat [§5](#5-konfigurasi-env).

**Intervensi query (opsional)**: di detail alert yang punya PID, panel *Guarded intervention*
bisa menjalankan **Dry run** untuk `pg_cancel_backend` (membatalkan query, sesi tetap ada) atau
`pg_terminate_backend` (memutus sesi). Eksekusi sungguhan **mati secara default**. Untuk
mengaktifkannya, set `INTERVENTION_ENABLED=true` di `.env`, jalankan `docker compose up -d`, lalu
ketik konfirmasi persis seperti `cancel 12345`. Hanya sesi milik simulasi DBGuard yang lolos
pemeriksaan keamanan, dan setiap permintaan tercatat di *Intervention log*.

### Langkah D2: baca laporan rangkuman insiden otomatis (Incident Reports)

Agent tidak berhenti di alert. Begitu ada degradasi, agent **menindaklanjutinya sampai selesai**
dan menulis laporan rangkuman:

1. **Insiden dibuka otomatis.** Pada cycle pertama yang menemukan kondisi WARNING/CRITICAL, agent
   membuat laporan berstatus **Ongoing**. Di Overview muncul banner *Incident ongoing*.
2. **Follow-up tiap cycle.** Selama degradasi berlangsung, laporan diperbarui setiap cycle
   (default 10 detik) dengan data terbaru.
3. **Pemulihan dipastikan.** Setelah database sehat **3 cycle berturut-turut**, laporan ditutup
   sebagai **Recovered**, waktu berakhirnya degradasi dicatat, dan rangkuman otomatis **dikirim
   lewat email**.

Buka menu **Incident Reports** untuk melihatnya. Isi laporan:

| Bagian | Isi (dihitung dari data yang tercatat) |
|---|---|
| Ringkasan | Jumlah incident per severity (critical/warning/info), puncak utilisasi koneksi, jumlah slow query, status database, durasi, deadlock, query terlama |
| Periode | Waktu mulai dan berakhirnya degradasi |
| **Root cause** | Penyebab utama beserta buktinya: lonjakan concurrent user (dari simulasi/uji k6 yang berjalan), query warehouse/analitik berat (beserta durasi eksekusinya), peningkatan koneksi, lock contention/deadlock, query tertahan lock, cache hit turun, database tidak bisa dihubungi |
| **Impact** | Durasi statement sebelum vs puncak, koneksi terpakai, query terlama, p95/p99 dan operasi gagal per workload, sesi yang menunggu lock, rasio rollback, downtime |
| **Problematic queries / connections** | Pola query (literal disamarkan) dengan jumlah sesi, durasi maksimum, wait event dan aplikasi; aplikasi pemakai koneksi terbanyak; workload yang sedang berjalan |
| **Automated response** | Apa yang benar-benar dilakukan agent: alert yang dibuat dan dideduplikasi, slow query yang dicatat, email yang terkirim, intervensi, alert yang ditutup otomatis, berapa kali laporan diperbarui |
| **Recovery status** | Recovered / Ongoing, kapan pulih, dan setelah berapa lama |
| **Recommendation** | Rekomendasi pencegahan sesuai penyebab: index, jadwal sinkronisasi warehouse di luar jam sibuk, connection pool/PgBouncer, urutan locking, `statement_timeout`, uji beban sebelum FRS |
| Timeline | Urutan kejadian: simulasi dimulai, alert muncul, alert selesai |

Tombol yang tersedia: **Markdown** (unduh `.md`), **Print / PDF** (layout cetak terang, tanpa
sidebar), dan **E-mail** (kirim ulang). Kamu juga bisa membuat laporan untuk periode tertentu
lewat **Generate on request** (misalnya 30 menit terakhir).

Teks laporan berbahasa Indonesia, dan waktunya memakai zona `REPORT_TIMEZONE` (default
`Asia/Jakarta`). Tidak ada angka yang dikarang: kalau suatu bukti tidak tercatat, bagian itu
tidak diisi.

### Langkah E: cari penyebabnya (Query Analyzer)

1. Buka **Query Analyzer**, pilih template **Transaction lookup by reference code**.
2. Biarkan **EXPLAIN ANALYZE** tercentang, lalu klik **Analyze**.
3. Hasilnya: waktu eksekusi, cost, rows, *execution plan tree* (node `Seq Scan on transactions`
   berwarna kuning, ratusan ribu baris dibuang oleh filter), dan rekomendasi
   *"Selective filter answered by a sequential scan… An index on (reference_code)…"*.

Query hanya bisa dipilih dari template yang disediakan (tidak ada input SQL bebas). Parameter
divalidasi, dan EXPLAIN ANALYZE berjalan di transaksi **READ ONLY** dengan `statement_timeout`.

### Langkah F: optimasi dan bandingkan (Optimization experiment)

Masih di Query Analyzer, bagian **Optimization experiment — before / after index**:

1. Pilih case **Index for payment reference lookup**, lalu klik **Run experiment**.
2. DBGuard menjalankan: drop index → ANALYZE → warm-up → N× EXPLAIN ANALYZE →
   **CREATE INDEX** → ANALYZE → warm-up → N× EXPLAIN ANALYZE, dengan query, parameter dan data
   yang sama.
3. Hasilnya: median before vs after, persentase perbedaan, grafik tiap run, kedua plan
   berdampingan, dan apakah index benar-benar dipakai.
4. **Drop demo index** mengembalikan tabel ke kondisi belum dioptimasi, supaya eksperimen bisa
   diulang.

Case kedua (*status + time window*) sengaja ditampilkan apa adanya: index dipakai, tapi
peningkatannya kecil karena filternya kurang selektif. Angka tidak pernah dibuat-buat.

### Langkah G: buktikan dengan performance test (Performance Testing / k6)

1. Buka **Performance Testing**.
2. Pilih profil: **Baseline** (VU konstan), **Load** (naik bertahap 25% → 50% → 100%), atau
   **Spike** (lonjakan mendadak dalam 5 detik, lalu turun untuk melihat recovery).
3. Isi **Label**, misalnya `spike (before index)`, lalu **Run test**. Selama berjalan, grafik
   latency/throughput/VU tampil per detik, dan tombol **Cancel** menghentikan k6.
4. Setelah selesai: total request, sukses/gagal, avg, median, **p90, p95, p99**, req/s, error rate.
5. Centang 2–6 test di **Test history** untuk membandingkan, misalnya baseline vs spike before
   index vs spike after index.

Alternatif sekali jalan (langkah E–G otomatis, hasilnya disimpan ke `testing/reports/`):

```bash
docker compose exec backend python /app/scripts/run_experiment.py --api http://localhost:8000
# atau dari host (butuh Python 3):
python3 scripts/run_experiment.py --api http://localhost:8000
```

### Langkah H: atur threshold (Settings)

Menu **Settings** untuk mengubah threshold alert, interval monitoring, cooldown email dan batas
keamanan simulasi. Nilai disimpan di PostgreSQL, dan agent memakainya mulai cycle berikutnya
tanpa restart. Password tidak pernah ditampilkan di sini.

---

## 4. Perintah sehari-hari

```bash
docker compose ps                          # status semua service
docker compose logs -f backend             # log API (JSON terstruktur)
docker compose logs -f monitoring_agent    # log agent
docker compose stop                        # hentikan sementara (data aman)
docker compose start                       # nyalakan lagi
docker compose down                        # hapus container, DATA TETAP AMAN (volume disimpan)
docker compose up -d                       # nyalakan lagi setelah down
docker compose up --build -d               # rebuild setelah mengubah source code

# Ganti ukuran dataset (menghapus & mengisi ulang tabel bisnis):
docker compose run --rm backend seed small     # 100k transaksi (±7 s)
docker compose run --rm backend seed medium    # 400k transaksi (±30 s)
docker compose run --rm backend seed large     # 1 juta transaksi (±1–2 menit)

# Masuk ke database:
docker compose exec postgres psql -U dbguard -d dbguard_lab
```

**Reset total (DESTRUKTIF):** menghapus database, data Prometheus dan Grafana, lalu memulai dari nol.

```bash
docker compose down -v
docker compose up --build -d
```

---

## 5. Konfigurasi `.env`

| Variabel | Default | Fungsi |
|---|---|---|
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | `dbguard_lab` / `dbguard` / – | Database eksperimen. **Wajib ganti password** |
| `EXPORTER_DB_USER` / `EXPORTER_DB_PASSWORD` | `dbguard_exporter` / – | Role read-only (`pg_monitor`) untuk postgres_exporter |
| `SEED_SCALE` | `medium` | Ukuran dataset saat start pertama: `small` / `medium` / `large` |
| `FRONTEND_PORT`, `API_PORT`, `GRAFANA_PORT`, `PROMETHEUS_PORT`, `MAILPIT_UI_PORT`, `DB_PORT`, `EXPORTER_PORT` | 8080, 8000, 3000, 9090, 8025, 5432, 9187 | Port di host |
| `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD` | `admin` / – | Login admin Grafana |
| `SLOW_QUERY_THRESHOLD` / `SLOW_QUERY_CRITICAL_THRESHOLD` | 2 / 5 (detik) | Threshold awal slow query |
| `CONNECTION_WARNING_THRESHOLD` / `CONNECTION_CRITICAL_THRESHOLD` | 70 / 90 (%) | Threshold awal utilisasi koneksi |
| `MONITORING_INTERVAL` | 10 (detik) | Interval agent |
| `MAX_VIRTUAL_USERS`, `MAX_CONNECTION_PRESSURE`, `STATEMENT_TIMEOUT_MS` | 100, 70, 30000 | Batas keamanan |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_USE_TLS`, `SMTP_FROM`, `ALERT_EMAIL` | Mailpit lokal | Email alert. Kosongkan `SMTP_HOST` untuk mematikan |
| `INTERVENTION_ENABLED` | `false` | `true` = boleh eksekusi cancel/terminate (tetap dengan konfirmasi) |
| `REPORT_TIMEZONE` | `Asia/Jakarta` | Zona waktu di teks laporan rangkuman insiden |

Threshold di `.env` hanya nilai awal; setelah diubah lewat menu Settings, nilai di database yang dipakai.

**Contoh email sungguhan (Gmail):** buat *App Password* di akun Google (butuh 2-Step
Verification), lalu:

```env
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=emailkamu@gmail.com
SMTP_PASSWORD=app-password-16-karakter
SMTP_USE_TLS=true
SMTP_FROM=emailkamu@gmail.com
ALERT_EMAIL=tujuan@contoh.com
```

Setelah mengubah `.env`, jalankan `docker compose up -d` (container yang terdampak dibuat ulang).

---

## 6. Troubleshooting

| Gejala | Penyebab & solusi |
|---|---|
| `Bind for 0.0.0.0:5432 failed: port is already allocated` (atau port lain) | Port dipakai aplikasi lain, misalnya PostgreSQL lokal. Ganti port di `.env` (`DB_PORT=5433`, `FRONTEND_PORT=8081`, dll.) lalu `docker compose up -d` |
| `backend` lama di status `health: starting` | Normal di start pertama (migrasi + seeding). Pantau `docker compose logs -f backend`. Kalau ada error password, lihat baris berikut |
| Log backend: `password authentication failed` | Password di `.env` diubah **setelah** database pernah dibuat. Password PostgreSQL hanya diset saat volume pertama kali dibuat. Kembalikan password lama, atau reset: `docker compose down -v` lalu `up --build -d` |
| Container `backend`/`postgres` error `exec ... no such file or directory` atau `$'\r': command not found` (Windows) | File `.sh` ter-checkout dengan CRLF. Repo sudah punya `.gitattributes`; jalankan `git rm --cached -r . && git reset --hard`, atau di VS Code ubah *CRLF → LF* untuk `database/init/01-init.sh` dan `backend/docker-entrypoint.sh`, lalu `docker compose down -v && docker compose up --build -d` |
| Header aplikasi: `dbguard_lab unreachable` | Database mati / belum siap. Cek `docker compose ps` dan `docker compose logs postgres` |
| Overview berstatus **UNKNOWN** | Sampler belum punya data (tunggu 10 detik) atau backend baru restart |
| Agent "offline" di Alerts | Service `monitoring_agent` tidak jalan. Cek `docker compose logs monitoring_agent`, lalu `docker compose up -d monitoring_agent` |
| Tab Prometheus: target `postgres_exporter` **down** | `EXPORTER_DB_PASSWORD` diubah setelah database dibuat (role-nya dibuat saat init). Reset volume, atau di psql: `ALTER ROLE dbguard_exporter PASSWORD '...';` |
| Grafana kosong / "No data" | Tunggu ±30 detik setelah start (rate butuh beberapa sampel). Pastikan Prometheus target `up` |
| Laporan insiden tetap *Ongoing* | Agent menunggu 3 cycle sehat berturut-turut. Kalau masih ada alert WARNING/CRITICAL (misalnya simulasi masih berjalan), laporan tetap terbuka. Cek menu Alerts |
| Tidak ada email di Mailpit | Pastikan `SMTP_HOST=mailpit` dan `ALERT_EMAIL` terisi. Email hanya untuk WARNING/CRITICAL, dengan cooldown 5 menit per jenis alert |
| Simulasi ditolak "exceeds the configured limit" | Batas keamanan. Naikkan di menu Settings |
| Build lambat / gagal download | Butuh internet untuk image Docker Hub, npm, PyPI dan release k6 di GitHub. Ulangi `docker compose up --build -d` |
| Laptop berat saat simulasi 100 user | Turunkan virtual users, atau pakai `SEED_SCALE=small` |

---

## 7. Menjalankan tanpa Docker (manual)

Pakai cara ini kalau tidak bisa memakai Docker. Butuh 4 terminal.

### 7.1 Install

| Software | Versi | Wajib? |
|---|---|---|
| PostgreSQL + contrib (`pg_stat_statements`) | 16 (14+ seharusnya bisa) | ✅ |
| Python | 3.12 (minimal 3.10; image Docker memakai 3.12) | ✅ |
| Node.js | 20 atau 22 | ✅ |
| k6 | 0.54+ (https://grafana.com/docs/k6/latest/set-up/install-k6/) | untuk Performance Testing |
| Prometheus 2.53 + postgres_exporter 0.15 | – | opsional (fitur lain tetap jalan tanpa ini) |
| Grafana 11 | – | opsional |

### 7.2 Siapkan PostgreSQL

1. Edit `postgresql.conf`. Lokasinya bisa dicek dengan `psql -U postgres -c "SHOW config_file;"`.
   Tambahkan atau ubah:

   ```conf
   shared_preload_libraries = 'pg_stat_statements'
   pg_stat_statements.track = top        # JANGAN 'all': membuat postgres_exporter error 500
   track_io_timing = on
   max_connections = 100
   ```

2. **Restart** PostgreSQL (Windows: Services → postgresql-x64-16 → Restart; Linux:
   `sudo systemctl restart postgresql`; macOS Homebrew: `brew services restart postgresql@16`).
3. Buat role, database dan extension sebagai superuser:

   ```bash
   psql -U postgres -c "CREATE ROLE dbguard LOGIN PASSWORD 'dbguard_dev_pw';"
   psql -U postgres -c "GRANT pg_monitor, pg_signal_backend TO dbguard;"
   psql -U postgres -c "CREATE DATABASE dbguard_lab OWNER dbguard;"
   psql -U postgres -d dbguard_lab -c "CREATE EXTENSION IF NOT EXISTS pg_stat_statements;"
   # hanya kalau memakai postgres_exporter:
   psql -U postgres -d dbguard_lab -c "CREATE ROLE dbguard_exporter LOGIN PASSWORD 'exporter_dev_pw'; GRANT pg_monitor TO dbguard_exporter;"
   ```

### 7.3 Terminal 1: backend API

```bash
cd backend
python -m venv .venv
# macOS/Linux:            source .venv/bin/activate
# Windows PowerShell:     .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Buat file `backend/.env`:

```env
DATABASE_URL=postgresql+psycopg://dbguard:dbguard_dev_pw@localhost:5432/dbguard_lab
PROMETHEUS_URL=http://localhost:9090
K6_TARGET_URL=http://localhost:8000
CORS_ORIGINS=http://localhost:5173
# opsional (lihat tabel §5): SMTP_HOST=..., ALERT_EMAIL=...
```

Lalu jalankan migrasi, seed data, dan API:

```bash
alembic upgrade head
python -m app.database.seed --scale medium
uvicorn app.main:app --port 8000 --workers 1
```

`--workers 1` wajib, karena state simulasi dan k6 disimpan di memori proses API.

### 7.4 Terminal 2: monitoring agent

```bash
cd backend
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
python -m app.agent.runner
```

### 7.5 Terminal 3: frontend

```bash
cd frontend
npm ci
npm run dev
```

Buka **http://localhost:5173**. Vite otomatis meneruskan `/api` ke `localhost:8000`.

### 7.6 Terminal 4 (opsional): postgres_exporter + Prometheus

```bash
# macOS/Linux
export DATA_SOURCE_NAME="postgresql://dbguard_exporter:exporter_dev_pw@localhost:5432/dbguard_lab?sslmode=disable"
postgres_exporter --collector.stat_statements --collector.long_running_transactions &
cd monitoring/prometheus && prometheus --config.file=prometheus.local.yml
```

Untuk Grafana manual: tambahkan datasource Prometheus `http://localhost:9090` dengan UID
`dbguard-prometheus`, lalu import `monitoring/grafana/dashboards/dbguard-overview.json`.

Pastikan `k6` ada di PATH (`k6 version`). Kalau tidak, Performance Testing menampilkan pesan
bahwa k6 belum terinstall, sementara fitur lain tetap berjalan.

---

## 8. Menjalankan automated test

```bash
# Backend: 29 test (unit + integrasi ke PostgreSQL asli; butuh database yang sudah dimigrasi & di-seed)
cd backend && pytest -q
# Di Docker:
docker compose exec backend pytest -q

# Frontend: 11 test (navigasi, indikator DB, error/empty state, kontrol simulasi, laporan insiden)
cd frontend && npm test
```

Detail cakupan test dan hasil pengukuran ada di [docs/testing.md](docs/testing.md).

---

## 9. Struktur project, hasil terukur & dokumentasi lain

```
backend/      FastAPI (api, core, database, models, schemas, services, simulation,
              monitoring, testing [k6 runner], agent), migrasi Alembic, tests, Dockerfile
frontend/     React + Vite + TypeScript + Tailwind + Recharts (8 halaman), Dockerfile, nginx.conf
monitoring/   prometheus/ (config Docker & lokal, alert rules) · grafana/ (provisioning + dashboard)
testing/      k6/dbguard.js (baseline | load | spike) · reports/ (hasil run_experiment.py)
database/     init/ (pg_stat_statements + role exporter)
scripts/      run_experiment.py
docs/         architecture.md · api.md · testing.md · screenshots/
docker-compose.yml · .env.example
```

**Hasil terukur** (lab pengembangan, 2 vCPU, dataset medium, k6 spike 60 VU):

| | Req/s | p95 | p99 |
|---|---|---|---|
| Sebelum index | 96,3 | 442,6 ms | 549,1 ms |
| Sesudah index | 206,8 | 84,8 ms | 140,0 ms |

Lookup reference code: 16,27 ms → 0,022 ms (median 7 run, index scan terkonfirmasi).
Angka di laptop kamu akan berbeda; jalankan ulang `scripts/run_experiment.py` untuk mendapatkan
angkamu sendiri.

**Dokumentasi lain:**
* [docs/architecture.md](docs/architecture.md): diagram arsitektur (Mermaid), alur data, skema, keputusan desain
* [docs/api.md](docs/api.md): semua endpoint REST (juga di http://localhost:8000/docs)
* [docs/testing.md](docs/testing.md): hasil test dan eksperimen

**Keterbatasan yang diketahui:** belum ada autentikasi (khusus lab lokal); API harus 1 worker;
cache hit ratio di KPI bersifat kumulatif sejak stats reset; ketersediaan `pg_stat_statements`
dan akses exporter berbeda-beda di managed PostgreSQL (metrik yang tidak tersedia ditandai,
tidak dikarang).
