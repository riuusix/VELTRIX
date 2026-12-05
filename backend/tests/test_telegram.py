"""Unit tests untuk Phase 6 Telegram Bot UX Redesign, Access Control, Alert Engine & Webhook.

Seluruh panggilan ke Telegram Bot API di-mock (nol HTTP request eksternal).
"""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import threading
import time
import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as app_main
from app.currency import CurrencyProviderError, CurrencyRateService, ExchangeRateQuote
from app.main import app, get_currency_service, get_repo
from app.ml import train_and_evaluate_horizon
from app.telegram_bot import (
    ACCESS_DENIED_MESSAGE,
    BUSY_CALLBACK_TOAST,
    BUSY_MESSAGE,
    LOADING_MESSAGES,
    REQUEST_FAILED_MESSAGE,
    TELEGRAM_MAX_LENGTH,
    ActiveRequestRegistry,
    AlertEvaluator,
    TelegramAPIError,
    TelegramBotClient,
    TelegramCommandHandler,
    _truncate_html,
)

ASSET = {
    "id": 1,
    "symbol": "GRAM",
    "name": "Gram",
    "network": "ton",
    "contract_address": None,
    "provider": "coingecko",
    "provider_asset_id": "the-open-network",
    "is_active": True,
}

BANNED_INTERNAL_TERMS = (
    "not_qualified",
    "insufficient_data",
    "Insufficient Data",
    "snapshot_agg",
    "Stopped · Stale",
    "Active · Fresh",
    "Periodic snapshots (not OHLCV)",
)


class _StubFXProvider:
    source = "frankfurter"

    def fetch_rate(self, base: str, quote: str) -> ExchangeRateQuote:
        return ExchangeRateQuote(
            base=base,
            quote=quote,
            rate=Decimal("16000"),
            source="frankfurter",
            last_updated="2026-12-05",
            fetched_at=datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc),
        )


class _FailingFXProvider:
    source = "frankfurter"

    def fetch_rate(self, base: str, quote: str) -> ExchangeRateQuote:
        raise CurrencyProviderError("FX down")


class _MockRepo:
    def __init__(self, rows=None, runs=None, candles=None, fail_on_call=False):
        self._rows = rows if rows is not None else []
        self._runs = runs if runs is not None else []
        self._candles = candles or {
            "total_candles": 2,
            "earliest_hour": datetime(2026, 12, 1, 20, 0, tzinfo=timezone.utc),
            "latest_hour": datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc),
            "total_aggregated_samples": 9,
        }
        self._fail = fail_on_call

    def get_asset_by_symbol(self, symbol: str):
        if self._fail:
            raise RuntimeError("sensitive_db_url=postgresql://user:secret@host/db")
        return ASSET if symbol.upper() == "GRAM" else None

    def get_latest_price(self, asset_id: int):
        return self._rows[-1] if self._rows else None

    def get_price_history(self, asset_id: int, *, limit: int = 500):
        return self._rows[-limit:]

    def get_recent_collector_runs(self, *, limit: int = 100):
        return self._runs[:limit]

    def get_hourly_candle_stats(self, asset_id: int):
        return self._candles


def _make_handler(repo, allowed=("123456",), artifacts_dir=None, fx_provider=None) -> TelegramCommandHandler:
    kwargs = {}
    if artifacts_dir is not None:
        kwargs["artifacts_dir"] = artifacts_dir
    return TelegramCommandHandler(
        repo=repo,
        currency_service=CurrencyRateService(provider=fx_provider or _StubFXProvider()),
        allowed_chat_ids=frozenset(allowed),
        expected_interval_seconds=60,
        **kwargs,
    )


def _sample_rows(count: int = 10, start: datetime | None = None, source: str = "coingecko") -> list[dict]:
    base = start or datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
    return [
        {
            "bucket_at": base + timedelta(minutes=i),
            "price_usd": Decimal(f"{0.72 + i * 0.002:.6f}"),
            "source": source,
        }
        for i in range(count)
    ]


def _assert_no_raw_internal_terms(text: str) -> None:
    for term in BANNED_INTERNAL_TERMS:
        assert term not in text, f"Raw internal term leaked into user message: {term!r}"
    assert len(text) <= TELEGRAM_MAX_LENGTH


def test_command_parsing_and_access_control():
    now = datetime(2026, 12, 5, 10, 10, tzinfo=timezone.utc)
    runs = [{"status": "success", "finished_at": now - timedelta(seconds=20)}]
    handler = _make_handler(_MockRepo(rows=_sample_rows(10), runs=runs), allowed=("999",))

    assert handler.parse_command("/price@VeltrixBot extra") == "/price"
    assert handler.parse_command("  /STATUS  ") == "/status"
    assert handler.parse_command("") == ""

    # Unauthorized chat ditolak untuk text maupun callback
    assert handler.handle_text("111", "/price", now=now) == ACCESS_DENIED_MESSAGE
    assert handler.handle_text(None, "/start", now=now) == ACCESS_DENIED_MESSAGE
    assert handler.handle_callback("111", "cmd:price", now=now).text == ACCESS_DENIED_MESSAGE

    # Empty allowlist menolak semua chat
    empty_handler = _make_handler(_MockRepo(rows=_sample_rows(10)), allowed=())
    assert empty_handler.handle_text("999", "/start", now=now) == ACCESS_DENIED_MESSAGE

    # Authorized onboarding, help, unknown
    start_resp = handler.handle_text_response("999", "/start", now=now)
    assert "Selamat Datang di VELTRIX" in start_resp.text
    assert start_resp.reply_markup is not None
    _assert_no_raw_internal_terms(start_resp.text)

    help_resp = handler.handle_text_response("999", "/help", now=now)
    assert "Informasi Pasar" in help_resp.text
    assert "Intelijen Pasar" in help_resp.text
    assert "Pemantauan Sistem" in help_resp.text
    _assert_no_raw_internal_terms(help_resp.text)

    unknown = handler.handle_text("999", "/trade", now=now)
    assert "belum tersedia" in unknown.lower()


def test_all_commands_natural_indonesian_and_no_raw_terms(tmp_path):
    now = datetime(2026, 12, 5, 10, 10, tzinfo=timezone.utc)
    fresh_runs = [{"status": "success", "finished_at": now - timedelta(seconds=30)}]
    handler = _make_handler(_MockRepo(rows=_sample_rows(9), runs=fresh_runs), artifacts_dir=tmp_path)

    for cmd in ("/start", "/help", "/price", "/market", "/analysis", "/predict", "/status", "/history"):
        resp = handler.handle_text_response("123456", cmd, now=now)
        assert resp.text
        _assert_no_raw_internal_terms(resp.text)

    price_msg = handler.handle_text("123456", "/price", now=now)
    assert "HARGA GRAM" in price_msg
    assert "Data harga tersedia dan terbaru." in price_msg
    assert "Rp " in price_msg
    assert "CoinGecko" in price_msg

    market_msg = handler.handle_text("123456", "/market", now=now)
    assert "RINGKASAN PASAR GRAM" in market_msg
    assert "Data historis belum mencukupi" in market_msg
    assert "Riwayat harga GRAM masih terbatas" in market_msg

    analysis_msg = handler.handle_text("123456", "/analysis", now=now)
    assert "ANALISIS PASAR VELTRIX" in analysis_msg
    assert "RINGKASAN EKSEKUTIF" in analysis_msg
    assert "TEMUAN UTAMA" in analysis_msg
    assert "RISIKO &amp; BATASAN" in analysis_msg
    assert "KESIMPULAN VELTRIX" in analysis_msg
    assert "Rata-rata 7 periode" in analysis_msg
    # Pastikan /market dan /analysis jelas berbeda
    assert market_msg != analysis_msg

    predict_msg = handler.handle_text("123456", "/predict", now=now)
    assert "Prediksi belum tersedia" in predict_msg
    assert "1 Jam — Belum tersedia" in predict_msg

    status_msg = handler.handle_text("123456", "/status", now=now)
    assert "Layanan Backend: <b>Aktif</b>" in status_msg
    assert "Pengumpulan Data: <b>Aktif</b>" in status_msg
    assert "Catatan harga tersedia: <b>9</b>" in status_msg

    hist_msg = handler.handle_text("123456", "/history", now=now)
    assert "RIWAYAT HARGA GRAM" in hist_msg
    assert "Perubahan selama rentang tercatat" in hist_msg
    assert "9 catatan harga" in hist_msg


def test_sufficient_market_and_analysis_indicators():
    now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
    rows = _sample_rows(60)
    runs = [{"status": "success", "finished_at": now - timedelta(seconds=15)}]
    handler = _make_handler(_MockRepo(rows=rows, runs=runs))

    market_msg = handler.handle_text("123456", "/market", now=now)
    assert "Bullish" in market_msg
    assert "RSI (14): <b>" in market_msg
    assert "MACD: <b>" in market_msg
    _assert_no_raw_internal_terms(market_msg)

    analysis_msg = handler.handle_text("123456", "/analysis", now=now)
    assert "Rata-rata 50 periode" in analysis_msg
    assert "catatan harga berkala, bukan data perdagangan bursa" in analysis_msg
    _assert_no_raw_internal_terms(analysis_msg)


def test_stale_missing_price_and_missing_fx_handling(tmp_path):
    now = datetime(2026, 12, 5, 10, 10, tzinfo=timezone.utc)

    # Stale data + missing FX
    stale_runs = [{"status": "success", "finished_at": now - timedelta(hours=2)}]
    stale_handler = _make_handler(
        _MockRepo(rows=_sample_rows(2), runs=stale_runs),
        artifacts_dir=tmp_path,
        fx_provider=_FailingFXProvider(),
    )
    price_stale = stale_handler.handle_text("123456", "/price", now=now)
    assert "pengumpulan data sedang berhenti" in price_stale.lower()
    assert "Kurs IDR belum tersedia" in price_stale
    _assert_no_raw_internal_terms(price_stale)

    status_stale = stale_handler.handle_text("123456", "/status", now=now)
    assert "Pengumpulan Data: <b>Berhenti</b>" in status_stale
    assert "PERHATIAN" in status_stale
    _assert_no_raw_internal_terms(status_stale)

    # Empty DB
    empty_handler = _make_handler(_MockRepo(rows=[], runs=[]), artifacts_dir=tmp_path)
    assert "belum tersedia" in empty_handler.handle_text("123456", "/price", now=now).lower()
    assert "belum ada riwayat harga" in empty_handler.handle_text("123456", "/history", now=now).lower()


def test_predict_command_formats_qualified_model(tmp_path):
    base = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    hourly_rows = [
        {"bucket_at": base + timedelta(hours=i), "price_usd": round(1.0 + 0.002 * i, 6), "source": "fixture"}
        for i in range(160)
    ]
    train_and_evaluate_horizon(hourly_rows, symbol="GRAM", horizon="1h", artifacts_dir=tmp_path)
    handler = _make_handler(_MockRepo(rows=hourly_rows), artifacts_dir=tmp_path)
    out = handler.handle_text("123456", "/predict")
    assert "<b>1 JAM</b>" in out
    assert "Tervalidasi" in out
    assert "<b>24 JAM</b>\nBelum tersedia" in out
    _assert_no_raw_internal_terms(out)


def test_html_escaping_and_message_length_guard():
    now = datetime(2026, 12, 5, 10, 10, tzinfo=timezone.utc)
    runs = [{"status": "success", "finished_at": now - timedelta(seconds=10)}]
    rows = _sample_rows(1, source="<script>alert(1)&</script>")
    handler = _make_handler(_MockRepo(rows=rows, runs=runs))

    msg = handler.handle_text("123456", "/price", now=now)
    assert "<script>" not in msg
    assert "&lt;Script&gt;" in msg or "&lt;script&gt;" in msg

    long_html = "<b>Header</b>\n" + ("a" * 4500) + "<b>tail</b>"
    truncated = _truncate_html(long_html, limit=4000)
    assert len(truncated) <= 4000
    assert truncated.endswith("…")


def test_handler_sanitizes_internal_errors():
    handler = _make_handler(_MockRepo(fail_on_call=True))
    reply = handler.handle_text("123456", "/price")
    assert "belum dapat diselesaikan" in reply.lower()
    assert "secret" not in reply
    assert "postgresql://" not in reply


def test_telegram_client_missing_token_and_error_redaction(monkeypatch):
    client_no_token = TelegramBotClient(None)
    assert client_no_token.is_configured is False
    with pytest.raises(TelegramAPIError, match="TELEGRAM_BOT_TOKEN"):
        client_no_token.send_message("123", "hello")

    secret_token = "987654321:SUPER_SECRET_BOT_TOKEN_DO_NOT_LEAK"
    client = TelegramBotClient(secret_token)

    def _raise_timeout(self, *args, **kwargs):
        raise httpx.TimeoutException(f"timed out requesting /bot{secret_token}/sendMessage")

    monkeypatch.setattr(httpx.Client, "post", _raise_timeout)
    with pytest.raises(TelegramAPIError) as exc_info:
        client.send_message("123", "ping")
    assert secret_token not in str(exc_info.value)

    class _FakeResp:
        status_code = 502

        def json(self):
            return {"ok": False}

    monkeypatch.setattr(httpx.Client, "post", lambda self, *a, **kw: _FakeResp())
    with pytest.raises(TelegramAPIError, match="HTTP 502") as exc_http:
        client.send_message("123", "ping")
    assert secret_token not in str(exc_http.value)


def test_alert_evaluator_formatting_recovery_deterioration_cooldown_and_stale_guard():
    t0 = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
    ev = AlertEvaluator(price_change_threshold_pct=5.0, cooldown_seconds=1800)

    # Stale data suppresses price/condition alerts, emits data_stale once
    a1 = ev.evaluate(
        is_data_fresh=False,
        collector_status="success",
        price_change_pct=9.5,
        current_price_usd=1.10,
        market_condition="Bullish",
        now=t0,
    )
    assert [a.alert_key for a in a1] == ["data_stale"]
    assert "PENGUMPULAN DATA BERHENTI" in a1[0].message

    # Duplicate within cooldown is suppressed
    assert ev.evaluate(is_data_fresh=False, collector_status="success", now=t0 + timedelta(minutes=5)) == []

    # Fresh recovery emits collector_recovered + price_move_up + ml_qualified_1h + ml_deterioration_24h
    a3 = ev.evaluate(
        is_data_fresh=True,
        collector_status="success",
        price_change_pct=6.2,
        current_price_usd=1.08,
        market_condition="Bullish",
        newly_qualified_horizons=["1h"],
        degraded_horizons=["24h"],
        now=t0 + timedelta(minutes=10),
    )
    keys = {a.alert_key for a in a3}
    assert keys == {"collector_recovered", "price_move_up", "ml_qualified_1h", "ml_deterioration_24h"}
    for alert in a3:
        _assert_no_raw_internal_terms(alert.message)

    # Condition change triggers alert; same price_move_up still in cooldown
    a4 = ev.evaluate(
        is_data_fresh=True,
        collector_status="success",
        price_change_pct=7.0,
        current_price_usd=1.09,
        market_condition="High Volatility",
        now=t0 + timedelta(minutes=15),
    )
    assert [a.alert_key for a in a4] == ["condition_high_volatility"]
    assert "PERUBAHAN KONDISI PASAR" in a4[0].message

    # After cooldown expires, price_move_up can fire again
    a5 = ev.evaluate(
        is_data_fresh=True,
        collector_status="success",
        price_change_pct=5.5,
        current_price_usd=1.12,
        market_condition="High Volatility",
        now=t0 + timedelta(minutes=45),
    )
    assert [a.alert_key for a in a5] == ["price_move_up"]
    assert "PERINGATAN PASAR VELTRIX" in a5[0].message


def test_webhook_endpoint_secret_verification_message_and_callback(monkeypatch):
    sent_messages: list[tuple[str, str, dict | None]] = []
    acked_callbacks: list[str] = []

    def _fake_send(self, chat_id, text, *, parse_mode="HTML", reply_markup=None):
        assert parse_mode == "HTML"
        sent_messages.append((str(chat_id), text, reply_markup))
        return {"ok": True}

    monkeypatch.setattr(TelegramBotClient, "send_message", _fake_send)
    monkeypatch.setattr(TelegramBotClient, "answer_callback_query", lambda self, cb_id: acked_callbacks.append(cb_id))
    monkeypatch.setattr(
        "app.main.settings",
        replace(
            app_main.settings,
            telegram_bot_token="123:TEST_TOKEN",
            telegram_allowed_chat_ids=frozenset({"777"}),
            telegram_webhook_secret="my-webhook-secret",
        ),
    )

    app.dependency_overrides[get_repo] = lambda: _MockRepo(rows=_sample_rows(10))
    app.dependency_overrides[get_currency_service] = lambda: CurrencyRateService(provider=_StubFXProvider())
    try:
        client = TestClient(app)
        payload = {"update_id": 1, "message": {"chat": {"id": 777}, "text": "/start"}}

        # Invalid secret -> 403
        r_bad = client.post(
            "/api/telegram/webhook",
            json=payload,
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
        )
        assert r_bad.status_code == 403

        # Valid message -> 200 with HTML & inline keyboard
        r_ok = client.post(
            "/api/telegram/webhook",
            json=payload,
            headers={"X-Telegram-Bot-Api-Secret-Token": "my-webhook-secret"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["sent"] is True
        assert len(sent_messages) == 1
        assert sent_messages[0][0] == "777"
        assert sent_messages[0][2] is not None

        # Valid inline keyboard callback_query -> 200 + ack + loading + final edit
        cb_payload = {
            "update_id": 2,
            "callback_query": {
                "id": "cb-99",
                "data": "cmd:price",
                "message": {"message_id": 55, "chat": {"id": 777}},
            },
        }
        edited_texts: list[tuple[str, int, str, dict | None]] = []
        edited_markups: list[tuple[str, int, dict | None]] = []

        monkeypatch.setattr(
            TelegramBotClient,
            "edit_message_text",
            lambda self, cid, mid, txt, *, parse_mode="HTML", reply_markup=None: (
                edited_texts.append((str(cid), mid, txt, reply_markup)) or {"ok": True}
            ),
        )
        monkeypatch.setattr(
            TelegramBotClient,
            "edit_message_reply_markup",
            lambda self, cid, mid, *, reply_markup=None: (
                edited_markups.append((str(cid), mid, reply_markup)) or {"ok": True}
            ),
        )

        r_cb = client.post(
            "/api/telegram/webhook",
            json=cb_payload,
            headers={"X-Telegram-Bot-Api-Secret-Token": "my-webhook-secret"},
        )
        assert r_cb.status_code == 200
        assert acked_callbacks == ["cb-99"]
        assert edited_markups == [("777", 55, None)]
        assert len(edited_texts) == 2
        assert "VELTRIX PRICE UPDATE" in edited_texts[0][2]
        assert "HARGA GRAM" in edited_texts[1][2]
        assert edited_texts[1][3] is not None  # keyboard restored
    finally:
        app.dependency_overrides.clear()


class _RecordingTelegramClient(TelegramBotClient):
    """Klien Telegram deterministik untuk memverifikasi urutan interaksi loading/edit/ack."""

    def __init__(self, *, fail_edit: bool = False, fail_send: bool = False) -> None:
        super().__init__("123:MOCK_TOKEN")
        self.fail_edit = fail_edit
        self.fail_send = fail_send
        self.events: list[tuple] = []
        self._msg_seq = 100
        self._lock = threading.Lock()

    def send_message(self, chat_id, text, *, parse_mode="HTML", reply_markup=None):
        if self.fail_send:
            raise TelegramAPIError("Timeout saat menghubungi Telegram Bot API.")
        with self._lock:
            self._msg_seq += 1
            mid = self._msg_seq
            self.events.append(("send", str(chat_id), mid, text, reply_markup))
        return {"ok": True, "result": {"message_id": mid}}

    def edit_message_text(self, chat_id, message_id, text, *, parse_mode="HTML", reply_markup=None):
        if self.fail_edit:
            raise TelegramAPIError("Message cannot be edited")
        with self._lock:
            self.events.append(("edit_text", str(chat_id), int(message_id), text, reply_markup))
        return {"ok": True}

    def edit_message_reply_markup(self, chat_id, message_id, *, reply_markup=None):
        if self.fail_edit:
            raise TelegramAPIError("Markup cannot be edited")
        with self._lock:
            self.events.append(("edit_markup", str(chat_id), int(message_id), reply_markup))
        return {"ok": True}

    def answer_callback_query(self, callback_query_id, text=None):
        with self._lock:
            self.events.append(("ack", callback_query_id, text))


class _ControlledRepo(_MockRepo):
    """Repo dengan barrier/event untuk menguji konkurensi & timeout secara deterministik."""

    def __init__(self, *, delay_event: threading.Event | None = None, entered_event: threading.Event | None = None, **kwargs):
        super().__init__(**kwargs)
        self.delay_event = delay_event
        self.entered_event = entered_event
        self.call_count = 0
        self._lock = threading.Lock()

    def get_asset_by_symbol(self, symbol: str):
        with self._lock:
            self.call_count += 1
        if self.entered_event is not None:
            self.entered_event.set()
        if self.delay_event is not None:
            self.delay_event.wait(timeout=5.0)
        return super().get_asset_by_symbol(symbol)


def test_request_locking_same_chat_busy_and_different_chats_concurrent():
    entered = threading.Event()
    release_work = threading.Event()
    repo = _ControlledRepo(rows=_sample_rows(10), delay_event=release_work, entered_event=entered)
    handler = _make_handler(repo, allowed=("100", "200"))
    registry = ActiveRequestRegistry(timeout_seconds=10.0)
    client = _RecordingTelegramClient()

    upd_chat1_first = {"message": {"chat": {"id": 100}, "text": "/price"}}
    upd_chat1_dup_text = {"message": {"chat": {"id": 100}, "text": "/market"}}
    upd_chat1_dup_cb = {"callback_query": {"id": "cb-dup", "data": "cmd:price", "message": {"message_id": 10, "chat": {"id": 100}}}}

    results: dict[str, dict] = {}
    t1 = threading.Thread(
        target=lambda: results.__setitem__("first", handler.process_update(upd_chat1_first, client, registry=registry))
    )
    t1.start()
    assert entered.wait(timeout=2.0)

    # Permintaan kedua pada chat yang sama ditolak tanpa menjalankan backend
    res_dup_text = handler.process_update(upd_chat1_dup_text, client, registry=registry)
    assert res_dup_text["status"] == "busy"
    assert any(ev[0] == "send" and ev[1] == "100" and BUSY_MESSAGE in ev[3] for ev in client.events)

    # Callback duplikat cukup di-ack dengan toast, tidak spam pesan baru
    send_count_before = sum(1 for ev in client.events if ev[0] == "send")
    res_dup_cb = handler.process_update(upd_chat1_dup_cb, client, registry=registry)
    assert res_dup_cb["status"] == "busy"
    assert ("ack", "cb-dup", BUSY_CALLBACK_TOAST) in client.events
    assert sum(1 for ev in client.events if ev[0] == "send") == send_count_before

    # Chat berbeda (200) tetap dapat berjalan tanpa terblokir oleh chat 100
    repo_chat2 = _MockRepo(rows=_sample_rows(10))
    handler_chat2 = _make_handler(repo_chat2, allowed=("100", "200"))
    res_chat2 = handler_chat2.process_update({"message": {"chat": {"id": 200}, "text": "/price"}}, client, registry=registry)
    assert res_chat2["status"] == "ok"

    release_work.set()
    t1.join(timeout=3.0)
    assert results["first"]["status"] == "ok"
    assert repo.call_count == 1
    assert not registry.is_active("100")

    # Text command mengirim loading lalu mengedit menjadi hasil akhir (bukan kirim pesan akhir terpisah)
    chat1_sends = [ev for ev in client.events if ev[0] == "send" and ev[1] == "100" and "PRICE UPDATE" in ev[3]]
    chat1_edits = [ev for ev in client.events if ev[0] == "edit_text" and ev[1] == "100" and "HARGA GRAM" in ev[3]]
    assert len(chat1_sends) == 1
    assert len(chat1_edits) == 1
    assert chat1_edits[0][2] == chat1_sends[0][2]  # same message_id edited
    assert chat1_edits[0][4] is not None  # keyboard restored


def test_callback_lifecycle_ack_remove_keyboard_edit_and_restore_on_failure():
    # 1. Success callback: ack -> remove markup -> loading edit -> final edit with restored keyboard
    handler_ok = _make_handler(_MockRepo(rows=_sample_rows(10)), allowed=("500",))
    registry = ActiveRequestRegistry(timeout_seconds=10.0)
    client = _RecordingTelegramClient()
    cb_upd = {
        "callback_query": {
            "id": "cb-1",
            "data": "cmd:analysis",
            "message": {"message_id": 42, "chat": {"id": 500}},
        }
    }
    res = handler_ok.process_update(cb_upd, client, registry=registry)
    assert res["status"] == "ok"
    assert not registry.is_active("500")
    assert client.events[0] == ("ack", "cb-1", None)
    assert client.events[1] == ("edit_markup", "500", 42, None)
    assert client.events[2][0] == "edit_text" and LOADING_MESSAGES["/analysis"] == client.events[2][3]
    assert client.events[3][0] == "edit_text" and "ANALISIS PASAR VELTRIX" in client.events[3][3]
    assert client.events[3][4] is not None  # keyboard restored

    # 2. Backend exception: lock released + failure message + recovery keyboard restored
    handler_err = _make_handler(_MockRepo(fail_on_call=True), allowed=("500",))
    client_err = _RecordingTelegramClient()
    res_err = handler_err.process_update(cb_upd, client_err, registry=registry)
    assert res_err["status"] == "error"
    assert not registry.is_active("500")
    assert client_err.events[-1][0] == "edit_text"
    assert REQUEST_FAILED_MESSAGE == client_err.events[-1][3]
    assert client_err.events[-1][4] is not None  # recovery keyboard restored


def test_timeout_edit_failure_telegram_failure_and_unauthorized_callbacks():
    # 1. Backend timeout releases lock and shows failure + recovery keyboard
    never_set = threading.Event()
    slow_repo = _ControlledRepo(rows=_sample_rows(10), delay_event=never_set)
    handler_slow = _make_handler(slow_repo, allowed=("600",))
    registry = ActiveRequestRegistry(timeout_seconds=0.1)
    client = _RecordingTelegramClient()

    res_to = handler_slow.process_update(
        {"message": {"chat": {"id": 600}, "text": "/predict"}},
        client,
        registry=registry,
        timeout_seconds=0.05,
    )
    assert res_to["status"] == "timeout"
    assert not registry.is_active("600")
    assert any(ev[0] == "edit_text" and ev[3] == REQUEST_FAILED_MESSAGE and ev[4] is not None for ev in client.events)

    # 2. Message edit failure falls back to send_message and releases lock
    handler_ok = _make_handler(_MockRepo(rows=_sample_rows(10)), allowed=("600",))
    client_edit_fail = _RecordingTelegramClient(fail_edit=True)
    res_ef = handler_ok.process_update(
        {"callback_query": {"id": "cb-ef", "data": "cmd:status", "message": {"message_id": 9, "chat": {"id": 600}}}},
        client_edit_fail,
        registry=registry,
    )
    assert res_ef["status"] == "ok"
    assert res_ef["sent"] is True
    assert not registry.is_active("600")
    assert any(ev[0] == "send" and "STATUS SISTEM VELTRIX" in ev[3] for ev in client_edit_fail.events)

    # 3. Telegram API total failure on send still releases lock
    client_send_fail = _RecordingTelegramClient(fail_send=True, fail_edit=True)
    res_sf = handler_ok.process_update(
        {"message": {"chat": {"id": 600}, "text": "/history"}},
        client_send_fail,
        registry=registry,
    )
    assert res_sf["sent"] is False
    assert not registry.is_active("600")

    # 4. Unauthorized callback and text never execute backend
    spy_repo = _ControlledRepo(rows=_sample_rows(10))
    handler_auth = _make_handler(spy_repo, allowed=("600",))
    client_unauth = _RecordingTelegramClient()
    r_u_cb = handler_auth.process_update(
        {"callback_query": {"id": "cb-u", "data": "cmd:price", "message": {"message_id": 1, "chat": {"id": 999}}}},
        client_unauth,
        registry=registry,
    )
    r_u_txt = handler_auth.process_update(
        {"message": {"chat": {"id": 999}, "text": "/price"}},
        client_unauth,
        registry=registry,
    )
    assert r_u_cb["status"] == "unauthorized"
    assert r_u_txt["status"] == "unauthorized"
    assert spy_repo.call_count == 0
    assert ("ack", "cb-u", None) in client_unauth.events


def test_stale_request_cleanup_and_not_modified_handling(monkeypatch):
    reg = ActiveRequestRegistry(timeout_seconds=10.0, stale_grace_seconds=2.0)
    req1 = reg.try_acquire("700", "/price", now=100.0)
    assert req1 is not None
    # Still active before expiry (100 + 10 + 2 = 112)
    assert reg.try_acquire("700", "/market", now=111.0) is None
    assert reg.cleanup_stale(now=111.0) == 0

    # After expiry, stale lock is safely recovered and old request_id cannot release new lock
    req2 = reg.try_acquire("700", "/market", now=113.0)
    assert req2 is not None and req2.request_id != req1.request_id
    assert reg.release("700", req1.request_id) is False
    assert reg.is_active("700", now=114.0) is True
    assert reg.release("700", req2.request_id) is True
    assert reg.is_active("700", now=114.0) is False

    # TelegramBotClient handles HTTP 400 "message is not modified" gracefully
    class _NotModifiedResp:
        status_code = 400

        def json(self):
            return {"ok": False, "description": "Bad Request: message is not modified"}

    monkeypatch.setattr(httpx.Client, "post", lambda self, *a, **kw: _NotModifiedResp())
    tg = TelegramBotClient("123:SECRET_TOKEN")
    res = tg.edit_message_text("700", 12, "<b>Same</b>")
    assert res == {"ok": True, "not_modified": True}
