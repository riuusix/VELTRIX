# 01 — Maksud Proyek VELTRIX

## 1. Ringkasan
**VELTRIX** adalah platform personal market intelligence untuk memantau, menganalisis, dan memprediksi pergerakan harga cryptocurrency. Proyek dimulai dengan aset native **Gram (`GRAM`)** pada jaringan **The Open Network (TON)** (`https://gram.org`, CoinGecko ID `the-open-network`, `contract_address = NULL`), dengan desain multi-aset agar cryptocurrency lain dapat ditambahkan tanpa membangun ulang sistem.

## 2. Tujuan Utama
- Memantau harga cryptocurrency secara otomatis dan berkala.
- Menyimpan dan mengelola data historis secara terstruktur dan terisolasi.
- Menampilkan analisis pasar dan indikator teknikal melalui dashboard (dark mode).
- Menghasilkan prediksi harga (1 jam, 24 jam, 7 hari) berbasis machine learning dengan evaluasi yang transparan.
- Mengirimkan notifikasi dan ringkasan pasar melalui Telegram Bot.
- Memantau nilai portofolio secara sederhana.

## 3. Batasan & Keamanan
- VELTRIX adalah alat analisis dan informasi pasar, **bukan trading bot**.
- Sistem **tidak** menyimpan private key, seed phrase, ataupun melakukan transaksi otomatis.
- Data yang belum tersedia wajib ditampilkan sebagai *unavailable*, bukan angka dummy.

## 4. Prinsip Pengembangan (Ponytail — Mode FULL)
- Pilih implementasi paling sederhana yang tetap benar.
- Hindari overengineering, abstraksi prematur, dan dependency tanpa alasan teknis.
- Jangan mengorbankan keamanan, validasi, error handling, dan pengujian.
- Gunakan project Supabase yang sama dengan TrackerThings namun terisolasi penuh pada schema `gram_market` tanpa menyentuh schema `public`.
