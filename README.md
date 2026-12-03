# TebuPi - Sistem Deteksi Kematangan Tebu

TebuPi adalah aplikasi web berbasis Django dan Raspberry Pi yang didesain untuk mendeteksi kematangan tebu melalui kamera (`Raspberry Pi Camera Module 3`). Aplikasi ini memungkinkan pengguna untuk melakukan _live streaming_ video, mengatur konfigurasi kamera secara real-time, dan mengambil gambar beresolusi tinggi yang terintegrasi dengan database MySQL menggunakan Docker.

## Fitur Utama

- **Live Camera Streaming**: Menampilkan umpan video *MJPEG* langsung dari modul kamera Raspberry Pi dengan *delay* yang sangat rendah (menggunakan `rpicam-vid`).
- **Live Configuration Edit**: Mengatur tingkat Kontras, Kecerahan (*Brightness*), *Zoom*, dan Fokus kamera secara *real-time* langsung dari antarmuka Web. Perubahan akan langsung diaplikasikan pada streaming video!
- **High-Resolution Capture**: Mengambil gambar beresolusi penuh (1080p) seketika dan mewarisi pengaturan kamera yang sedang digunakan.
- **Sistem Database MySQL (Docker)**: Setiap gambar yang ditangkap beserta parameter konfigurasinya akan dicatat secara otomatis ke dalam database MySQL.
- **Desain UI Modern (Glassmorphism)**: Antarmuka cantik yang dilengkapi dengan *Splash Screen*, *Loading Screen*, *Toast Notifications*, dan *Pop-up Modal*.

## Persyaratan Sistem

- Raspberry Pi (Disarankan Pi 4 atau Pi 5)
- Raspberry Pi Camera Module 3 (atau modul kamera berbasis `libcamera`)
- Python 3.9+
- Docker & Docker Compose (Untuk database MySQL & phpMyAdmin)

## Panduan Instalasi & Menjalankan Program

### 1. Jalankan Database (Docker)
Proyek ini menggunakan wadah Docker untuk menjalankan MySQL Database dan antarmuka phpMyAdmin.

Salin `.env.example` ke `.env` dan isi kedua kata sandi. Simpan `.env` dengan izin baca hanya untuk akun Anda. Jalankan dari direktori proyek:
```bash
docker compose up -d
```
Setelah database siap, buka phpMyAdmin di `http://<IP-Raspberry-Pi>:8080` dan masuk sebagai `tebupi_user` dengan nilai `TEBU_DB_PASSWORD`. Jika memakai volume MySQL lama, gunakan kata sandi yang sudah dikonfigurasi untuk volume itu.

### 2. Siapkan Lingkungan Python (Virtual Environment)
Aktifkan *Virtual Environment* dan pastikan dependensi Django sudah terinstal (termasuk `Pillow` dan `PyMySQL`).
```bash
source venv/bin/activate
pip install django pymysql cryptography Pillow
```

### 3. Migrasi Database Django
Buat `.tebupi_secret` sekali sebelum menjalankan Django. Muat `.env` saat menjalankan perintah Django secara manual. Layanan `tebupi-web.service` membaca `.env` saat dimulai.
```bash
test -f .tebupi_secret || (umask 077; python -c 'import secrets; print(secrets.token_urlsafe(64))' > .tebupi_secret)
set -a
. ./.env
set +a
python manage.py migrate
```

### 4. Jalankan Server Web
Jalankan server pengembangan Django di antarmuka publik:
```bash
python manage.py runserver 0.0.0.0:3000
```
Akses aplikasi melalui *browser* perangkat lain di jaringan yang sama: `http://<IP-Raspberry-Pi>:3000`.

## Catatan Penting
- **Masalah "Camera is busy"**: Program secara otomatis mengelola perebutan sumber daya antarmuka kamera (antara _streaming_ dan _capture_). Saat mengambil gambar, streaming akan dijeda sesaat dan dilanjutkan seketika secara otomatis.
- **Model Machine Learning**: Integrasi prediksi tingkat kematangan (*Machine Learning Model*) saat ini berstatus *placeholder* dan akan siap disematkan pada pembaruan program berikutnya.
