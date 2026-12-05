# 02 — Desain UI/UX (VELTRIX)

## 1. Identitas Visual & Prinsip Desain
- **Nama Produk**: **VELTRIX**
- **Tagline**: *Track. Analyze. Predict.*
- **Arah Visual**: Dark mode institusional yang bersih, fokus pada informasi pasar (terinspirasi kejelasan hierarki Bloomberg Terminal & TradingView tanpa menyalin tata letaknya dan tanpa dekorasi berlebih).
- **Prinsip Ponytail + Web Interface Guidelines**:
  - Menghindari tampilan generik penuh kartu mengambang; menggunakan panel berbatas garis tipis (*hairline dividers*) agar hierarki data langsung terbaca.
  - Tidak ada data dummy; kondisi *loading*, *error*, *empty*, *single snapshot*, dan *unavailable* dibedakan secara eksplisit.
  - Tidak melabeli data sebagai "real-time"; secara jujur menggunakan label **Periodic snapshot**.

## 2. Sistem Warna (Dark Mode Default)
| Token | Hex | Peran |
|-------|-----|-------|
| Canvas | `#0A0E14` | Latar utama halaman |
| Surface | `#101620` | Panel informasi & grafik |
| Rail / Topbar | `#0D121A` | Navigasi & header |
| Border | `#1E2736` | Pembatas garis tipis antar area |
| Foreground | `#E8EDF5` | Teks utama & angka harga |
| Muted | `#8A96A8` | Label sekunder & metadata |
| Accent | `#38BDF8` | Fokus interaktif, navigasi aktif, garis grafik |
| Positive / Negative / Degraded | `#22C55E` / `#EF4444` / `#F59E0B` | Status koneksi & perubahan harga |

## 3. Tipografi
- **UI Sans**: `IBM Plex Sans` (`next/font/google`) untuk judul, navigasi, dan teks penjelasan.
- **Angka & Telemetry**: `IBM Plex Mono` dengan `tabular-nums` untuk harga USD/IDR, volume, market cap, dan timestamp agar angka tetap sejajar saat refresh.

## 4. Struktur Halaman & Aksesibilitas
- **Skip Link**: `Skip to main content` untuk navigasi keyboard.
- **Navigation Rail**: `Overview` (aktif); `Market`, `Analytics`, `Predictions`, `Portfolio`, `Settings` dinonaktifkan dengan badge `Soon`.
- **Market Overview Strip**: Harga GRAM (USD & IDR), perubahan 24 jam (dihitung hanya bila histori ≥ 20 jam, selain itu `Unavailable`), Volume 24 jam, Market Cap, timestamp observasi, dan sumber data.
- **Price History Chart**: Recharts `AreaChart` dengan pilihan rentang `1H`, `6H`, `24H`, `7D`, `ALL`, tooltip gelap kustom, serta tampilan jujur untuk kondisi 1 snapshot tunggal.
- **Right Rail**: Panel `Market Intelligence` (`Unavailable` hingga Phase 4) dan `System Status` (status Backend API, Database `gram_market`, Collector, Last Successful Run, Data Source).
- **Responsivitas**: Desktop 2-kolom (`xl:grid-cols-12`), mobile 1-kolom bertumpuk rapi dengan header ringkas dan navigasi horizontal bebas *horizontal overflow* (terverifikasi pada `390×844`).
