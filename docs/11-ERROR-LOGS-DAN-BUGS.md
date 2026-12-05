# 11 — Error Logs dan Bugs (VELTRIX)

## 1. Advisory Lock Terlepas Prematur Sebelum Siklus Collector Berjalan
- **Tanggal**: 2026-12-02 (ditemukan saat audit **Phase 5.2**)
- **Komponen**: `backend/app/db.py` (`try_advisory_lock`) & `backend/app/collector.py` (`collect_once`)
- **Pesan Error / Gejala**: Tidak memunculkan exception, tetapi `pg_try_advisory_lock` pada implementasi Phase 5.1 dijalankan di dalam `with self._connect() as conn:` yang langsung menutup koneksi begitu fungsi kembali—sehingga session-level advisory lock langsung terlepas sebelum siklus collector berjalan. Selain itu, `DATABASE_URL` lokal terdeteksi memakai **Supabase Transaction Pooler (port 6543)** di mana session-level lock tidak aman lintas transaksi.
- **Penyebab**: Lifecycle koneksi lock ditutup terlalu cepat dan tidak menggunakan transaction-level advisory lock.
- **Solusi**: Mengganti `try_advisory_lock`/`release_advisory_lock` dengan context manager `advisory_lock(lock_key)` yang menahan koneksi khusus dengan transaksi terbuka menggunakan `pg_try_advisory_xact_lock(hashtext(%s))` selama seluruh blok `collect_once`, lalu melakukan `rollback()` di `finally` (konsisten pada Transaction Pooler 6543, Session Pooler 5432, dan Direct Postgres 5432, serta otomatis lepas jika proses crash).
- **Status**: **Terselesaikan & Terverifikasi Live** — lulus real two-process concurrency test pada Supabase port `6543` (`PROC_A_LOCKED=True` → `PROC_B_STATUS=skipped_overlap RUN_ID=0` → `PROC_A_RELEASED` → `PROC_C_LOCKED=True`) serta regression test di `backend/tests/test_reliability.py`.
