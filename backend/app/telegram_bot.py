"""VELTRIX Phase 6 — Informational Telegram Bot, Access Control & Alert Engine.

Bot ini bersifat informasional & monitoring (BUKAN trading bot, tidak menyimpan
private key atau mengeksekusi transaksi). Tidak menggunakan dependency eksternal
tambahan selain `httpx` yang sudah tersedia.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import html
import logging
from pathlib import Path
import threading
import time
from typing import Any
import uuid

import httpx

from app.analysis import analyze_market
from app.config import get_settings
from app.currency import CurrencyRateService, FrankfurterRateProvider, convert_usd_to_quote
from app.db import MarketRepository
from app.ml import DEFAULT_ARTIFACTS_DIR, predict_all_horizons
from app.readiness import assess_data_quality, assess_ml_readiness

logger = logging.getLogger("veltrix.telegram")

ACCESS_DENIED_MESSAGE = (
    "🔒 <b>Akses Dibatasi</b>\n\n"
    "Bot VELTRIX ini hanya dapat digunakan oleh akun yang telah terdaftar."
)
FOOTER_BRAND = "VELTRIX • Track. Analyze. Predict."
FOOTER_DISCLAIMER = "Analisis informasional • Bukan nasihat keuangan"
FOOTER_ALERT = "Notifikasi pemantauan • Bukan sinyal transaksi"
TELEGRAM_MAX_LENGTH = 4000

TRACKED_COMMANDS: frozenset[str] = frozenset({
    "/price",
    "/market",
    "/analysis",
    "/predict",
    "/status",
    "/history",
})

LOADING_MESSAGES: dict[str, str] = {
    "/price": (
        "<b>💰 VELTRIX PRICE UPDATE</b>\n\n"
        "⏳ Sedang mengambil harga GRAM terbaru...\n\n"
        "Mohon tunggu sebentar."
    ),
    "/market": (
        "<b>📊 VELTRIX MARKET INTELLIGENCE</b>\n\n"
        "⏳ Sedang menganalisis kondisi pasar GRAM...\n\n"
        "Mengambil data dan memproses indikator pasar."
    ),
    "/analysis": (
        "<b>🧠 VELTRIX MARKET ANALYSIS</b>\n\n"
        "⏳ Sedang menyusun analisis pasar...\n\n"
        "VELTRIX sedang memeriksa indikator dan kondisi data yang tersedia."
    ),
    "/predict": (
        "<b>🔮 VELTRIX PRICE FORECAST</b>\n\n"
        "⏳ Sedang memeriksa kesiapan model prediksi..."
    ),
    "/status": (
        "<b>⚙️ VELTRIX SYSTEM STATUS</b>\n\n"
        "⏳ Sedang memeriksa kondisi layanan dan data..."
    ),
    "/history": (
        "<b>📈 VELTRIX MARKET HISTORY</b>\n\n"
        "⏳ Sedang mengambil riwayat harga GRAM..."
    ),
}

BUSY_MESSAGE = (
    "<b>⏳ VELTRIX SEDANG BEKERJA</b>\n\n"
    "Permintaan sebelumnya masih diproses.\n\n"
    "Tunggu sebentar, hasilnya akan muncul otomatis."
)

BUSY_CALLBACK_TOAST = "Permintaan sebelumnya masih diproses."

REQUEST_FAILED_MESSAGE = (
    "<b>⚠️ VELTRIX REQUEST FAILED</b>\n\n"
    "Maaf, permintaan belum dapat diselesaikan.\n\n"
    "Silakan coba kembali beberapa saat lagi."
)

_CONDITION_LABELS: dict[str, tuple[str, str]] = {
    "Bullish": ("🟢", "Bullish (Cenderung Menguat)"),
    "Bearish": ("🔴", "Bearish (Cenderung Melemah)"),
    "Sideways": ("🟡", "Sideways (Bergerak Mendatar)"),
    "High Volatility": ("🟡", "Volatilitas Tinggi"),
    "Low Volatility": ("🟡", "Volatilitas Rendah"),
    "Insufficient Data": ("🟡", "Data historis belum mencukupi"),
}

_TREND_LABELS: dict[str, str] = {
    "Bullish": "Menguat (Bullish)",
    "Bearish": "Melemah (Bearish)",
    "Sideways": "Mendatar (Sideways)",
    "Insufficient Data": "Belum dapat disimpulkan",
}

_MOMENTUM_LABELS: dict[str, str] = {
    "Positive": "Positif",
    "Negative": "Negatif",
    "Neutral": "Netral",
    "Insufficient Data": "Belum tersedia",
}

_VOLATILITY_LABELS: dict[str, str] = {
    "Low": "Rendah",
    "Moderate": "Sedang",
    "High": "Tinggi",
    "Insufficient Data": "Belum tersedia",
}

_MODEL_LABELS: dict[str, str] = {
    "naive_baseline": "Baseline Naif",
    "linear_regression": "Linear Regression",
    "random_forest": "Random Forest",
    "gradient_boosting": "Gradient Boosting",
}

_HORIZON_NAMES: dict[str, str] = {
    "1h": "1 Jam",
    "24h": "24 Jam",
    "7d": "7 Hari",
}


class TelegramAPIError(RuntimeError):
    """Error komunikasi dengan Telegram Bot API (tanpa menyertakan bot token)."""


@dataclass(frozen=True)
class BotResponse:
    """Respons terformat HTML beserta inline keyboard opsional."""

    text: str
    reply_markup: dict[str, Any] | None = None


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _header(title: str, subtitle: str = "MARKET INTELLIGENCE") -> str:
    return f"<b>{title}</b>\n<code>{_esc(subtitle)}</code>"


def _footer(note: str = FOOTER_BRAND) -> str:
    return f"<code>{_esc(note)}</code>"


def _truncate_html(text: str, limit: int = TELEGRAM_MAX_LENGTH) -> str:
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    cut = cleaned[: limit - 1]
    # Hindari memotong di tengah tag HTML
    if cut.rfind("<") > cut.rfind(">"):
        cut = cut[: cut.rfind("<")]
    return cut.rstrip() + "…"


def _inline_keyboard(rows: list[list[tuple[str, str]]]) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [{"text": label, "callback_data": cb} for label, cb in row]
            for row in rows
        ]
    }


def _fmt_usd(val: Any) -> str:
    if val is None:
        return "Belum tersedia"
    try:
        n = float(val)
    except (TypeError, ValueError):
        return "Belum tersedia"
    return f"${n:,.6f}" if n < 1 else f"${n:,.4f}"


def _fmt_idr(val: Decimal | None) -> str:
    if val is None:
        return "Belum tersedia"
    return f"Rp {int(round(val)):,}".replace(",", ".")


def _fmt_ts(val: Any) -> str:
    if not val:
        return "Belum tersedia"
    if isinstance(val, datetime):
        return val.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
    try:
        dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
    except ValueError:
        return _esc(val)


def _fmt_source(val: Any) -> str:
    raw = str(val or "coingecko").strip().lower()
    if raw == "coingecko":
        return "CoinGecko"
    return _esc(raw.title())


def _freshness_state(
    latest_run: dict[str, Any] | None,
    last_success_iso: str | None,
    expected_interval_sec: int,
    now: datetime,
) -> str:
    """Mengembalikan state internal terstruktur: fresh | stale | error | unavailable."""
    if latest_run and latest_run.get("status") == "failed":
        return "error"
    if not last_success_iso:
        return "unavailable"
    try:
        dt = datetime.fromisoformat(str(last_success_iso).replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return "unavailable"
    age_sec = max(0.0, (now - dt).total_seconds())
    threshold = max(180, expected_interval_sec * 3)
    return "fresh" if age_sec <= threshold else "stale"


def _rsi_note(val: float) -> str:
    if val >= 70:
        return "Berada di area jenuh beli (overbought)."
    if val <= 30:
        return "Berada di area jenuh jual (oversold)."
    return "Momentum berada di area netral."


def _macd_summary(macd_val: dict[str, Any]) -> tuple[str, str]:
    hist = float(macd_val.get("histogram", 0.0))
    if hist > 0:
        return "Positif", "Momentum jangka pendek menunjukkan penguatan."
    if hist < 0:
        return "Negatif", "Momentum jangka pendek menunjukkan pelemahan."
    return "Netral", "Momentum jangka pendek cenderung seimbang."


@dataclass(frozen=True)
class ActiveRequest:
    """Representasi permintaan aktif per chat untuk mencegah eksekusi ganda."""

    request_id: str
    chat_id: str
    command: str
    started_at: float
    expires_at: float


class ActiveRequestRegistry:
    """Registry concurrency-safe (1 permintaan aktif per chat) dengan pemulihan stale lock.

    shortcut: in-memory lock hanya berlaku dalam satu proses aplikasi, upgrade ke shared store
    (mis. Redis/PostgreSQL advisory lock per chat) bila menjalankan beberapa worker paralel.
    """

    def __init__(self, *, timeout_seconds: float = 20.0, stale_grace_seconds: float = 5.0) -> None:
        self.timeout_seconds = max(1.0, float(timeout_seconds))
        self.stale_grace_seconds = max(0.0, float(stale_grace_seconds))
        self._lock = threading.Lock()
        self._active: dict[str, ActiveRequest] = {}

    def _cleanup_stale_locked(self, now: float) -> int:
        stale_keys = [cid for cid, req in self._active.items() if now >= req.expires_at]
        for cid in stale_keys:
            req = self._active.pop(cid)
            logger.warning(
                "Membersihkan stale request lock untuk chat %s (cmd=%s, id=%s)",
                cid,
                req.command,
                req.request_id,
            )
        return len(stale_keys)

    def cleanup_stale(self, *, now: float | None = None) -> int:
        ts = time.monotonic() if now is None else now
        with self._lock:
            return self._cleanup_stale_locked(ts)

    def try_acquire(
        self,
        chat_id: str | int,
        command: str,
        *,
        timeout_seconds: float | None = None,
        now: float | None = None,
    ) -> ActiveRequest | None:
        cid = str(chat_id).strip()
        ts = time.monotonic() if now is None else now
        effective_timeout = self.timeout_seconds if timeout_seconds is None else max(1.0, float(timeout_seconds))
        with self._lock:
            self._cleanup_stale_locked(ts)
            if cid in self._active:
                return None
            req = ActiveRequest(
                request_id=uuid.uuid4().hex,
                chat_id=cid,
                command=command,
                started_at=ts,
                expires_at=ts + effective_timeout + self.stale_grace_seconds,
            )
            self._active[cid] = req
            return req

    def release(self, chat_id: str | int, request_id: str) -> bool:
        cid = str(chat_id).strip()
        with self._lock:
            current = self._active.get(cid)
            if current and current.request_id == request_id:
                del self._active[cid]
                return True
            return False

    def is_active(self, chat_id: str | int, *, now: float | None = None) -> bool:
        cid = str(chat_id).strip()
        ts = time.monotonic() if now is None else now
        with self._lock:
            self._cleanup_stale_locked(ts)
            return cid in self._active


class TelegramBotClient:
    """Klien HTTP minimal untuk Telegram Bot API (tidak pernah mencetak token di error/log)."""

    def __init__(
        self,
        bot_token: str | None,
        *,
        base_url: str = "https://api.telegram.org",
        timeout: float = 10.0,
    ) -> None:
        self._token = (bot_token or "").strip() or None
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    @property
    def is_configured(self) -> bool:
        return self._token is not None

    def _post(
        self,
        method: str,
        payload: dict[str, Any],
        *,
        ignore_not_modified: bool = False,
    ) -> dict[str, Any]:
        if not self._token:
            raise TelegramAPIError("TELEGRAM_BOT_TOKEN belum dikonfigurasi.")
        url = f"{self.base_url}/bot{self._token}/{method}"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, json=payload)
        except httpx.TimeoutException as exc:
            raise TelegramAPIError("Timeout saat menghubungi Telegram Bot API.") from exc
        except httpx.HTTPError as exc:
            raise TelegramAPIError("Kegagalan jaringan saat menghubungi Telegram Bot API.") from exc

        try:
            body = resp.json()
        except ValueError as exc:
            if resp.status_code != 200:
                raise TelegramAPIError(f"Telegram Bot API mengembalikan HTTP {resp.status_code}.") from exc
            raise TelegramAPIError("Respons Telegram Bot API bukan JSON valid.") from exc

        if ignore_not_modified and isinstance(body, dict):
            desc = str(body.get("description") or "").lower()
            if resp.status_code == 400 and "message is not modified" in desc:
                return {"ok": True, "not_modified": True}

        if resp.status_code != 200:
            raise TelegramAPIError(f"Telegram Bot API mengembalikan HTTP {resp.status_code}.")

        if not isinstance(body, dict) or not body.get("ok"):
            raise TelegramAPIError(f"Telegram Bot API menolak permintaan {method}.")
        return body

    def send_message(
        self,
        chat_id: str | int,
        text: str,
        *,
        parse_mode: str = "HTML",
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": str(chat_id),
            "text": _truncate_html(text),
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self._post("sendMessage", payload)

    def edit_message_text(
        self,
        chat_id: str | int,
        message_id: int,
        text: str,
        *,
        parse_mode: str = "HTML",
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": str(chat_id),
            "message_id": int(message_id),
            "text": _truncate_html(text),
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return self._post("editMessageText", payload, ignore_not_modified=True)

    def edit_message_reply_markup(
        self,
        chat_id: str | int,
        message_id: int,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": str(chat_id),
            "message_id": int(message_id),
            "reply_markup": reply_markup if reply_markup is not None else {"inline_keyboard": []},
        }
        return self._post("editMessageReplyMarkup", payload, ignore_not_modified=True)

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        if not self._token or not callback_query_id:
            return
        url = f"{self.base_url}/bot{self._token}/answerCallbackQuery"
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text[:180]
        try:
            with httpx.Client(timeout=self.timeout) as client:
                client.post(url, json=payload)
        except httpx.HTTPError:
            # Kegagalan kecil pada ack tombol tidak boleh menggagalkan balasan utama
            logger.debug("Gagal mengirim answerCallbackQuery.")

    def get_updates(self, offset: int | None = None, poll_timeout: int = 20) -> list[dict[str, Any]]:
        if not self._token:
            raise TelegramAPIError("TELEGRAM_BOT_TOKEN belum dikonfigurasi.")
        url = f"{self.base_url}/bot{self._token}/getUpdates"
        params: dict[str, Any] = {"timeout": poll_timeout}
        if offset is not None:
            params["offset"] = offset
        try:
            with httpx.Client(timeout=poll_timeout + self.timeout) as client:
                resp = client.get(url, params=params)
        except httpx.HTTPError as exc:
            raise TelegramAPIError("Gagal mengambil update Telegram.") from exc

        if resp.status_code != 200:
            raise TelegramAPIError(f"Telegram getUpdates HTTP {resp.status_code}.")
        body = resp.json()
        if not isinstance(body, dict) or not body.get("ok"):
            raise TelegramAPIError("Respons Telegram getUpdates tidak valid.")
        return list(body.get("result") or [])


class TelegramCommandHandler:
    """Router perintah Telegram dengan access control ketat & UX berbahasa Indonesia natural."""

    _CALLBACK_MAP: dict[str, str] = {
        "cmd:start": "/start",
        "cmd:help": "/help",
        "cmd:price": "/price",
        "cmd:market": "/market",
        "cmd:analysis": "/analysis",
        "cmd:predict": "/predict",
        "cmd:history": "/history",
        "cmd:status": "/status",
    }

    def __init__(
        self,
        *,
        repo: MarketRepository,
        currency_service: CurrencyRateService,
        allowed_chat_ids: frozenset[str],
        expected_interval_seconds: int = 60,
        artifacts_dir: Path = DEFAULT_ARTIFACTS_DIR,
    ) -> None:
        self.repo = repo
        self.currency_service = currency_service
        self.allowed_chat_ids = allowed_chat_ids
        self.expected_interval_seconds = expected_interval_seconds
        self.artifacts_dir = artifacts_dir

    def is_authorized(self, chat_id: str | int | None) -> bool:
        if chat_id is None or not self.allowed_chat_ids:
            return False
        return str(chat_id).strip() in self.allowed_chat_ids

    @staticmethod
    def parse_command(text: str | None) -> str:
        if not text:
            return ""
        first = text.strip().split()[0].lower()
        if "@" in first:
            first = first.split("@", 1)[0]
        return first

    def handle_text(
        self,
        chat_id: str | int | None,
        text: str | None,
        *,
        now: datetime | None = None,
    ) -> str:
        return self.handle_text_response(chat_id, text, now=now).text

    def handle_callback(
        self,
        chat_id: str | int | None,
        data: str | None,
        *,
        now: datetime | None = None,
    ) -> BotResponse:
        if not self.is_authorized(chat_id):
            return BotResponse(text=ACCESS_DENIED_MESSAGE)
        mapped = self._CALLBACK_MAP.get((data or "").strip().lower())
        if not mapped:
            return BotResponse(
                text=(
                    f"{_header('VELTRIX', 'PANDUAN')}\n\n"
                    "Tindakan tombol tidak dikenali. Gunakan /help untuk melihat daftar perintah."
                )
            )
        return self.handle_text_response(chat_id, mapped, now=now)

    def handle_update(
        self,
        update: dict[str, Any] | None,
        *,
        now: datetime | None = None,
    ) -> tuple[str | int | None, BotResponse | None, str | None]:
        """Memproses update Telegram (message atau callback_query)."""
        if not isinstance(update, dict):
            return None, None, None

        cb = update.get("callback_query")
        if isinstance(cb, dict):
            cb_id = str(cb.get("id") or "") or None
            msg = cb.get("message") or {}
            chat_id = (msg.get("chat") or {}).get("id")
            if chat_id is None:
                return None, None, cb_id
            return chat_id, self.handle_callback(chat_id, cb.get("data"), now=now), cb_id

        msg = update.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        text = msg.get("text")
        if chat_id is None or not text:
            return None, None, None
        return chat_id, self.handle_text_response(chat_id, text, now=now), None

    def _dispatch_command(self, cmd: str, current_time: datetime) -> BotResponse:
        if cmd == "/start":
            return self._cmd_start()
        if cmd == "/help":
            return self._cmd_help()
        if cmd == "/price":
            return self._cmd_price(current_time)
        if cmd == "/market":
            return self._cmd_market(current_time)
        if cmd == "/predict":
            return self._cmd_predict()
        if cmd == "/status":
            return self._cmd_status(current_time)
        if cmd == "/history":
            return self._cmd_history()
        if cmd == "/analysis":
            return self._cmd_analysis(current_time)
        return BotResponse(
            text=(
                f"{_header('VELTRIX', 'PERINTAH TIDAK DIKENALI')}\n\n"
                "Perintah tersebut belum tersedia. Pilih menu di bawah atau kirim /help untuk panduan singkat."
            ),
            reply_markup=_inline_keyboard([[("💰 Harga", "cmd:price"), ("📊 Pasar", "cmd:market"), ("❓ Panduan", "cmd:help")]]),
        )

    @staticmethod
    def _recovery_keyboard() -> dict[str, Any]:
        return _inline_keyboard([
            [("💰 Harga", "cmd:price"), ("📊 Pasar", "cmd:market"), ("⚙️ Status", "cmd:status")],
        ])

    def _run_with_timeout(
        self,
        cmd: str,
        *,
        timeout_seconds: float,
        now: datetime,
    ) -> tuple[BotResponse, str]:
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(self._dispatch_command, cmd, now)
        try:
            return future.result(timeout=timeout_seconds), "ok"
        except FutureTimeoutError:
            future.cancel()
            logger.warning("Timeout (%ss) saat memproses perintah Telegram '%s'", timeout_seconds, cmd)
            return BotResponse(text=REQUEST_FAILED_MESSAGE, reply_markup=self._recovery_keyboard()), "timeout"
        except Exception:
            logger.exception("Error saat memproses perintah Telegram '%s'", cmd)
            return BotResponse(text=REQUEST_FAILED_MESSAGE, reply_markup=self._recovery_keyboard()), "error"
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def process_update(
        self,
        update: dict[str, Any] | None,
        client: TelegramBotClient,
        *,
        registry: ActiveRequestRegistry | None = None,
        timeout_seconds: float | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Menjalankan siklus penuh Single Active Request per Chat (polling & webhook)."""
        if not isinstance(update, dict):
            return {"handled": False, "status": "ignored", "sent": False}

        is_callback = False
        cb_id: str | None = None
        cb_msg_id: int | None = None
        chat_id: str | int | None = None
        raw_cmd: str = ""

        cb = update.get("callback_query")
        if isinstance(cb, dict):
            is_callback = True
            cb_id = str(cb.get("id") or "") or None
            msg = cb.get("message") or {}
            chat_id = (msg.get("chat") or {}).get("id")
            cb_msg_id = msg.get("message_id")
            raw_data = (cb.get("data") or "").strip().lower()
            raw_cmd = self._CALLBACK_MAP.get(raw_data, "")
        else:
            msg = update.get("message") or {}
            chat_id = (msg.get("chat") or {}).get("id")
            text = msg.get("text")
            if chat_id is None or not text:
                return {"handled": False, "status": "ignored", "sent": False}
            raw_cmd = self.parse_command(text)

        if chat_id is None:
            if cb_id and client.is_configured:
                client.answer_callback_query(cb_id)
            return {"handled": False, "status": "ignored", "sent": False}

        # 1. Validasi otorisasi sebelum menyentuh lock atau backend
        if not self.is_authorized(chat_id):
            if cb_id and client.is_configured:
                client.answer_callback_query(cb_id)
            sent = False
            if client.is_configured:
                try:
                    client.send_message(chat_id, ACCESS_DENIED_MESSAGE)
                    sent = True
                except TelegramAPIError:
                    sent = False
            return {"handled": True, "status": "unauthorized", "sent": sent}

        current_time = now or datetime.now(timezone.utc)

        # 2. Perintah ringan/statis (/start, /help, perintah tak dikenal) tidak butuh loading state
        if raw_cmd not in TRACKED_COMMANDS:
            if cb_id and client.is_configured:
                client.answer_callback_query(cb_id)
            resp = (
                self.handle_callback(chat_id, cb.get("data"), now=current_time)
                if is_callback and isinstance(cb, dict)
                else self.handle_text_response(chat_id, raw_cmd, now=current_time)
            )
            sent = False
            if client.is_configured:
                try:
                    client.send_message(chat_id, resp.text, reply_markup=resp.reply_markup)
                    sent = True
                except TelegramAPIError:
                    sent = False
            return {"handled": True, "status": "ok", "sent": sent}

        # 3. Single Active Request per Chat (atomic lock)
        active_registry = registry or ActiveRequestRegistry(timeout_seconds=timeout_seconds or 20.0)
        effective_timeout = timeout_seconds if timeout_seconds is not None else active_registry.timeout_seconds
        active_req = active_registry.try_acquire(chat_id, raw_cmd, timeout_seconds=effective_timeout)

        if active_req is None:
            if is_callback:
                if cb_id and client.is_configured:
                    client.answer_callback_query(cb_id, text=BUSY_CALLBACK_TOAST)
                return {"handled": True, "status": "busy", "sent": False}
            sent = False
            if client.is_configured:
                try:
                    client.send_message(chat_id, BUSY_MESSAGE)
                    sent = True
                except TelegramAPIError:
                    sent = False
            return {"handled": True, "status": "busy", "sent": sent}

        try:
            # 4. Acknowledge callback query segera tanpa menunggu backend
            if is_callback and cb_id and client.is_configured:
                client.answer_callback_query(cb_id)

            # 5 & 6. Tampilkan pesan loading & lepas sementara inline keyboard pada callback
            loading_text = LOADING_MESSAGES[raw_cmd]
            loading_msg_id: int | None = None

            if client.is_configured:
                if is_callback and cb_msg_id is not None:
                    try:
                        client.edit_message_reply_markup(chat_id, cb_msg_id, reply_markup=None)
                        client.edit_message_text(chat_id, cb_msg_id, loading_text, reply_markup=None)
                        loading_msg_id = cb_msg_id
                    except TelegramAPIError:
                        try:
                            sent_loading = client.send_message(chat_id, loading_text)
                            loading_msg_id = (sent_loading.get("result") or {}).get("message_id")
                        except TelegramAPIError:
                            loading_msg_id = None
                else:
                    try:
                        sent_loading = client.send_message(chat_id, loading_text)
                        loading_msg_id = (sent_loading.get("result") or {}).get("message_id")
                    except TelegramAPIError:
                        loading_msg_id = None

            # 7. Jalankan operasi backend dengan batas timeout
            final_resp, run_status = self._run_with_timeout(
                raw_cmd,
                timeout_seconds=effective_timeout,
                now=current_time,
            )

            # 8 & 9. Ganti pesan loading menjadi hasil akhir & pulihkan inline keyboard
            sent = False
            if client.is_configured:
                if loading_msg_id is not None:
                    try:
                        client.edit_message_text(
                            chat_id,
                            loading_msg_id,
                            final_resp.text,
                            reply_markup=final_resp.reply_markup,
                        )
                        sent = True
                    except TelegramAPIError:
                        try:
                            client.send_message(chat_id, final_resp.text, reply_markup=final_resp.reply_markup)
                            sent = True
                        except TelegramAPIError:
                            sent = False
                else:
                    try:
                        client.send_message(chat_id, final_resp.text, reply_markup=final_resp.reply_markup)
                        sent = True
                    except TelegramAPIError:
                        sent = False

            return {"handled": True, "status": run_status, "sent": sent}
        finally:
            # 10. Selalu lepaskan lock berdasarkan request_id yang tepat
            active_registry.release(chat_id, active_req.request_id)

    def handle_text_response(
        self,
        chat_id: str | int | None,
        text: str | None,
        *,
        now: datetime | None = None,
    ) -> BotResponse:
        if not self.is_authorized(chat_id):
            return BotResponse(text=ACCESS_DENIED_MESSAGE)

        cmd = self.parse_command(text)
        current_time = now or datetime.now(timezone.utc)

        try:
            return self._dispatch_command(cmd, current_time)
        except Exception:
            logger.exception("Error handling Telegram command '%s'", cmd)
            return BotResponse(
                text=REQUEST_FAILED_MESSAGE,
                reply_markup=self._recovery_keyboard(),
            )

    def _cmd_start(self) -> BotResponse:
        text = (
            f"{_header('Selamat Datang di VELTRIX')}\n\n"
            "Asisten intelijen pasar pribadi Anda untuk memantau pergerakan aset <b>GRAM</b>.\n\n"
            "Pantau harga terkini, pahami kondisi pasar, baca analisis ringkas, dan ikuti perkembangan estimasi berbasis model tervalidasi dalam satu tempat.\n\n"
            "<b>Perintah Utama</b>\n"
            "• /price — Harga GRAM terkini (USD &amp; IDR)\n"
            "• /market — Ringkasan kondisi pasar\n"
            "• /analysis — Analisis pasar mendalam\n"
            "• /predict — Estimasi harga berbasis model\n"
            "• /history — Ringkasan riwayat harga\n"
            "• /status — Kesehatan sistem &amp; data\n"
            "• /help — Panduan lengkap\n\n"
            f"{_footer()}"
        )
        kb = _inline_keyboard([
            [("💰 Harga GRAM", "cmd:price"), ("📊 Kondisi Pasar", "cmd:market")],
            [("🧠 Analisis", "cmd:analysis"), ("🔮 Estimasi", "cmd:predict"), ("⚙️ Status", "cmd:status")],
        ])
        return BotResponse(text=_truncate_html(text), reply_markup=kb)

    def _cmd_help(self) -> BotResponse:
        text = (
            f"{_header('VELTRIX', 'PANDUAN PERINTAH')}\n\n"
            "<b>Informasi Pasar</b>\n"
            "• /price — Harga GRAM saat ini dalam USD dan IDR beserta kesegaran data.\n"
            "• /history — Ringkasan pergerakan dan rentang harga historis yang tercatat.\n\n"
            "<b>Intelijen Pasar</b>\n"
            "• /market — Gambaran cepat kondisi pasar, tren, momentum, dan indikator utama.\n"
            "• /analysis — Ringkasan analisis terstruktur lengkap dengan temuan dan batasan.\n"
            "• /predict — Status kesiapan model dan estimasi harga 1 jam, 24 jam, serta 7 hari.\n\n"
            "<b>Pemantauan Sistem</b>\n"
            "• /status — Kondisi layanan backend, pengumpulan data, dan kesiapan analitik.\n\n"
            f"{_footer()}"
        )
        kb = _inline_keyboard([
            [("💰 Harga", "cmd:price"), ("📊 Pasar", "cmd:market"), ("🧠 Analisis", "cmd:analysis")],
            [("🔮 Estimasi", "cmd:predict"), ("📈 Riwayat", "cmd:history"), ("⚙️ Status", "cmd:status")],
        ])
        return BotResponse(text=_truncate_html(text), reply_markup=kb)

    def _get_gram_asset(self) -> dict[str, Any] | None:
        return self.repo.get_asset_by_symbol("GRAM")

    def _cmd_price(self, now: datetime) -> BotResponse:
        asset = self._get_gram_asset()
        if not asset:
            return BotResponse(
                text=f"{_header('💰 HARGA GRAM')}\n\n🟡 Aset GRAM belum aktif di konfigurasi sistem.\n\n{_footer()}"
            )
        latest = self.repo.get_latest_price(int(asset["id"]))
        if not latest:
            return BotResponse(
                text=(
                    f"{_header('💰 HARGA GRAM')}\n\n"
                    "🟡 Data harga GRAM belum tersedia saat ini.\n"
                    "Belum ada catatan harga yang tersimpan.\n\n"
                    f"{_footer()}"
                ),
                reply_markup=_inline_keyboard([[("🔄 Perbarui Harga", "cmd:price"), ("⚙️ Status", "cmd:status")]]),
            )

        fx = self.currency_service.get_rate("USD", "IDR", now=now)
        fx_rate = Decimal(fx["rate"]) if fx.get("rate") else None
        idr_val = convert_usd_to_quote(latest.get("price_usd"), fx_rate)

        runs = self.repo.get_recent_collector_runs(limit=10)
        latest_run = runs[0] if runs else None
        last_success = next((r.get("finished_at") for r in runs if r.get("status") == "success"), None)
        state = _freshness_state(
            latest_run,
            last_success.isoformat() if isinstance(last_success, datetime) else last_success,
            self.expected_interval_seconds,
            now,
        )

        if state == "fresh":
            freshness_line = "🟢 Data harga tersedia dan terbaru."
        elif state == "error":
            freshness_line = "🔴 Menampilkan harga terakhir; pembaruan terbaru mengalami kendala."
        else:
            freshness_line = "🟡 Menampilkan harga terakhir; pengumpulan data sedang berhenti."

        idr_line = f"<code>{_esc(_fmt_idr(idr_val))}</code>" if idr_val is not None else "<code>Kurs IDR belum tersedia</code>"
        text = (
            f"{_header('💰 HARGA GRAM', 'GRAM / USD')}\n\n"
            f"<b>{_esc(_fmt_usd(latest.get('price_usd')))}</b>\n"
            f"{idr_line}\n\n"
            f"🕒 Pembaruan terakhir: {_esc(_fmt_ts(latest.get('bucket_at')))}\n"
            f"{freshness_line}\n\n"
            f"<code>Sumber: {_fmt_source(latest.get('source'))}</code>"
        )
        kb = _inline_keyboard([
            [("🔄 Perbarui Harga", "cmd:price"), ("📊 Kondisi Pasar", "cmd:market")],
            [("🧠 Analisis", "cmd:analysis")],
        ])
        return BotResponse(text=_truncate_html(text), reply_markup=kb)

    def _cmd_market(self, now: datetime) -> BotResponse:
        asset = self._get_gram_asset()
        if not asset:
            return BotResponse(
                text=f"{_header('📊 RINGKASAN PASAR GRAM')}\n\n🟡 Aset GRAM belum aktif di konfigurasi sistem.\n\n{_footer()}"
            )
        rows = self.repo.get_price_history(int(asset["id"]), limit=500)
        analysis = analyze_market(asset, rows)

        cond_raw = analysis["market_condition"]["classification"]
        cond_dot, cond_label = _CONDITION_LABELS.get(cond_raw, ("🟡", _esc(cond_raw)))
        trend_label = _TREND_LABELS.get(analysis["trend"]["classification"], "Belum dapat disimpulkan")
        mom_label = _MOMENTUM_LABELS.get(analysis["momentum"]["classification"], "Belum tersedia")
        vol_label = _VOLATILITY_LABELS.get(analysis["volatility"]["level"], "Belum tersedia")

        rsi = analysis["indicators"]["rsi_14"]
        macd = analysis["indicators"]["macd_12_26_9"]

        if rsi["status"] == "ok" and rsi["value"] is not None:
            rsi_block = f"• RSI (14): <b>{rsi['value']:.1f}</b>\n  {_rsi_note(float(rsi['value']))}"
        else:
            rsi_block = "• RSI (14): <b>Belum tersedia</b>"

        if macd["status"] == "ok" and macd["value"]:
            m_label, m_note = _macd_summary(macd["value"])
            macd_block = f"• MACD: <b>{m_label}</b>\n  {m_note}"
        else:
            macd_block = "• MACD: <b>Belum tersedia</b>"

        if analysis["status"] == "ok":
            insight = (
                f"Berdasarkan indikator yang tersedia, GRAM saat ini berada pada kondisi <b>{_esc(cond_label)}</b> "
                f"dengan tren {_esc(trend_label.lower())} dan volatilitas {_esc(vol_label.lower())}. "
                "Kondisi ini mencerminkan data historis terkini dan tidak menjamin pergerakan selanjutnya."
            )
        else:
            insight = (
                "Riwayat harga GRAM masih terbatas. VELTRIX membutuhkan lebih banyak pengamatan "
                "sebelum dapat menyimpulkan tren, momentum, dan volatilitas secara akurat."
            )

        updated_ts = _fmt_ts(analysis.get("latest_bucket_at") or now)
        text = (
            f"{_header('📊 RINGKASAN PASAR GRAM', 'KONDISI PASAR')}\n\n"
            f"{cond_dot} <b>{_esc(cond_label)}</b>\n\n"
            f"<code>INDIKATOR TEKNIKAL</code>\n"
            f"{rsi_block}\n"
            f"{macd_block}\n"
            f"• Tren: <b>{_esc(trend_label)}</b>\n"
            f"• Momentum: <b>{_esc(mom_label)}</b>\n"
            f"• Volatilitas: <b>{_esc(vol_label)}</b>\n\n"
            f"<code>WAWASAN VELTRIX</code>\n"
            f"{insight}\n\n"
            f"🕒 Diperbarui: {_esc(updated_ts)}\n"
            f"{_footer()}"
        )
        kb = _inline_keyboard([[("🧠 Analisis Mendalam", "cmd:analysis"), ("💰 Harga", "cmd:price")]])
        return BotResponse(text=_truncate_html(text), reply_markup=kb)

    def _cmd_analysis(self, now: datetime) -> BotResponse:
        asset = self._get_gram_asset()
        if not asset:
            return BotResponse(
                text=f"{_header('🧠 ANALISIS PASAR VELTRIX')}\n\n🟡 Aset GRAM belum aktif di konfigurasi sistem.\n\n{_footer(FOOTER_DISCLAIMER)}"
            )
        rows = self.repo.get_price_history(int(asset["id"]), limit=500)
        analysis = analyze_market(asset, rows)

        cond_raw = analysis["market_condition"]["classification"]
        _, cond_label = _CONDITION_LABELS.get(cond_raw, ("🟡", _esc(cond_raw)))
        trend_label = _TREND_LABELS.get(analysis["trend"]["classification"], "Belum dapat disimpulkan")
        mom_label = _MOMENTUM_LABELS.get(analysis["momentum"]["classification"], "Belum tersedia")
        vol_label = _VOLATILITY_LABELS.get(analysis["volatility"]["level"], "Belum tersedia")

        findings: list[str] = []
        for period in ("7", "20", "50"):
            sma = analysis["indicators"]["sma"][period]
            ema = analysis["indicators"]["ema"][period]
            if sma["status"] == "ok" and ema["status"] == "ok":
                findings.append(
                    f"• Rata-rata {period} periode — SMA: <b>{_esc(_fmt_usd(sma['value']))}</b> | EMA: <b>{_esc(_fmt_usd(ema['value']))}</b>"
                )
        if not findings:
            findings.append("• Rata-rata pergerakan (SMA/EMA): Belum tersedia")
        findings.append(f"• Tren: <b>{_esc(trend_label)}</b>")
        findings.append(f"• Momentum: <b>{_esc(mom_label)}</b>")
        findings.append(f"• Volatilitas: <b>{_esc(vol_label)}</b>")

        if analysis["status"] == "ok":
            exec_summary = (
                f"GRAM terpantau berada dalam fase <b>{_esc(cond_label)}</b> berdasarkan rangkaian "
                f"{analysis['sample_count']} catatan harga yang telah dianalisis."
            )
            limitations = (
                "Analisis menggunakan catatan harga berkala, bukan data perdagangan bursa. "
                "Indikator teknikal bersifat historis dan dapat berubah cepat mengikuti pasar."
            )
            conclusion = (
                f"Struktur indikator saat ini mengarah pada kondisi {_esc(cond_label.lower())}. "
                "Gunakan ringkasan ini sebagai bahan pemantauan, bukan dasar keputusan transaksi tunggal."
            )
        else:
            exec_summary = (
                "Data yang tersedia belum cukup untuk menghasilkan kesimpulan pasar yang kuat. "
                "Sebagian indikator masih menunggu tambahan riwayat harga GRAM."
            )
            limitations = (
                "Analisis masih terbatas karena riwayat harga belum mencukupi untuk seluruh indikator, "
                "serta menggunakan catatan harga berkala, bukan data perdagangan bursa."
            )
            conclusion = (
                "Belum ada dasar yang cukup untuk menyimpulkan arah pergerakan GRAM. "
                "Tunggu tambahan riwayat harga sebelum menarik kesimpulan pasar."
            )

        updated_ts = _fmt_ts(analysis.get("latest_bucket_at") or now)
        text = (
            f"{_header('🧠 ANALISIS PASAR VELTRIX', 'GRAM • MARKET INTELLIGENCE')}\n\n"
            f"<b>RINGKASAN EKSEKUTIF</b>\n{exec_summary}\n\n"
            f"<b>TEMUAN UTAMA</b>\n" + "\n".join(findings) + "\n\n"
            f"<b>RISIKO &amp; BATASAN</b>\n{limitations}\n\n"
            f"<b>KESIMPULAN VELTRIX</b>\n{conclusion}\n\n"
            f"🕒 {_esc(updated_ts)}\n"
            f"{_footer(FOOTER_DISCLAIMER)}"
        )
        kb = _inline_keyboard([[("🔮 Estimasi Model", "cmd:predict"), ("📊 Ringkasan Pasar", "cmd:market")]])
        return BotResponse(text=_truncate_html(text), reply_markup=kb)

    def _cmd_predict(self) -> BotResponse:
        asset = self._get_gram_asset()
        if not asset:
            return BotResponse(
                text=f"{_header('🔮 ESTIMASI HARGA GRAM')}\n\n🟡 Aset GRAM belum aktif di konfigurasi sistem.\n\n{_footer()}"
            )
        rows = self.repo.get_price_history(int(asset["id"]), limit=500)
        pred = predict_all_horizons(asset, rows, artifacts_dir=self.artifacts_dir)
        horizons = pred["horizons"]
        qualified = [h for h in horizons if h["status"] == "ok" and h["estimated_price_usd"] is not None]

        if not qualified:
            avail_lines = [
                f"• {_HORIZON_NAMES.get(h['horizon'], _esc(h['horizon_label']))} — Belum tersedia"
                for h in horizons
            ]
            text = (
                f"{_header('🔮 ESTIMASI HARGA GRAM', 'STATUS PREDIKSI')}\n\n"
                "🟡 <b>Prediksi belum tersedia</b>\n\n"
                "VELTRIX belum memiliki riwayat harga yang cukup untuk menghasilkan estimasi yang telah melalui validasi.\n\n"
                "<b>Yang dibutuhkan</b>\n"
                "• Riwayat harga yang lebih lengkap.\n"
                "• Pengumpulan data yang konsisten.\n"
                "• Pengujian akurasi model terhadap data historis.\n\n"
                "<b>Ketersediaan estimasi</b>\n"
                + "\n".join(avail_lines)
                + "\n\n"
                "🧠 VELTRIX akan menampilkan estimasi setelah model memenuhi persyaratan validasi.\n\n"
                f"{_footer(FOOTER_DISCLAIMER)}"
            )
            kb = _inline_keyboard([[("📊 Kondisi Pasar", "cmd:market"), ("⚙️ Status Sistem", "cmd:status")]])
            return BotResponse(text=_truncate_html(text), reply_markup=kb)

        est_blocks: list[str] = []
        for h in horizons:
            label = _HORIZON_NAMES.get(h["horizon"], _esc(h["horizon_label"])).upper()
            if h["status"] == "ok" and h["estimated_price_usd"] is not None:
                est_blocks.append(f"<b>{label}</b>\n{_esc(_fmt_usd(h['estimated_price_usd']))}")
            else:
                est_blocks.append(f"<b>{label}</b>\nBelum tersedia")

        primary = qualified[0]
        model_label = _MODEL_LABELS.get(str(primary.get("model_name") or ""), _esc(primary.get("model_name") or "Model"))
        bc = primary.get("baseline_comparison") or {}
        if bc.get("beats_baseline") is True:
            baseline_txt = "Lebih baik dari baseline"
        elif bc.get("beats_baseline") is False:
            baseline_txt = "Setara atau di bawah baseline"
        else:
            baseline_txt = "Tervalidasi pada data historis"

        text = (
            f"{_header('🔮 ESTIMASI HARGA GRAM', 'ESTIMASI BERBASIS MODEL')}\n\n"
            + "\n\n".join(est_blocks)
            + "\n\n"
            "<code>INFORMASI MODEL</code>\n"
            f"• Model terpilih: <b>{_esc(model_label)}</b>\n"
            "• Status validasi: <b>Tervalidasi</b>\n"
            f"• Perbandingan baseline: <b>{baseline_txt}</b>\n\n"
            "<code>CATATAN PENTING</code>\n"
            "Estimasi berbasis model historis, bukan jaminan harga di masa mendatang.\n\n"
            f"{_footer(FOOTER_DISCLAIMER)}"
        )
        kb = _inline_keyboard([[("🧠 Analisis", "cmd:analysis"), ("⚙️ Status Sistem", "cmd:status")]])
        return BotResponse(text=_truncate_html(text), reply_markup=kb)

    def _cmd_status(self, now: datetime) -> BotResponse:
        asset = self._get_gram_asset()
        if not asset:
            return BotResponse(
                text=f"{_header('⚙️ STATUS SISTEM VELTRIX', 'PEMANTAUAN SISTEM')}\n\n🟢 Layanan Backend: Aktif\n🟡 Aset GRAM belum aktif di konfigurasi.\n\n{_footer('VELTRIX • Pemantauan Sistem')}"
            )
        asset_id = int(asset["id"])
        rows = self.repo.get_price_history(asset_id, limit=2000)
        runs = self.repo.get_recent_collector_runs(limit=100)
        hourly = self.repo.get_hourly_candle_stats(asset_id)

        quality = assess_data_quality(
            asset=asset,
            raw_rows=rows,
            collector_runs=runs,
            hourly_stats=hourly,
            expected_interval_seconds=self.expected_interval_seconds,
        )
        readiness = assess_ml_readiness(
            asset=asset,
            raw_rows=rows,
            expected_interval_seconds=self.expected_interval_seconds,
            artifacts_dir=self.artifacts_dir,
        )
        analysis = analyze_market(asset, rows)

        latest_run = runs[0] if runs else None
        state = _freshness_state(
            latest_run,
            quality["collector"]["last_successful_collection"],
            self.expected_interval_seconds,
            now,
        )
        collector_map = {
            "fresh": ("🟢", "Aktif"),
            "stale": ("🟡", "Berhenti"),
            "error": ("🔴", "Mengalami kendala"),
            "unavailable": ("🟡", "Belum ada riwayat"),
        }
        col_dot, col_label = collector_map[state]

        dq_map = {
            "healthy": "Baik",
            "degraded": "Perlu perhatian",
            "insufficient_data": "Belum mencukupi",
        }
        dq_label = dq_map.get(quality["status"], "Belum mencukupi")

        analysis_label = "Aktif" if analysis["status"] == "ok" else ("Terbatas" if analysis["sample_count"] > 0 else "Belum tersedia")
        forecast_lines = []
        for h in readiness["horizons"]:
            h_name = _HORIZON_NAMES.get(h["horizon"], _esc(h["horizon_label"]))
            h_status = "Tersedia" if h.get("evaluation_ready") else "Belum tersedia"
            forecast_lines.append(f"• Estimasi {h_name}: <b>{h_status}</b>")

        attention_block = ""
        if state == "stale":
            attention_block = (
                "\n\n<b>PERHATIAN</b>\n"
                "Pengumpulan data sedang berhenti. Jalankan collector untuk melanjutkan pembaruan harga."
            )
        elif state == "error":
            attention_block = (
                "\n\n<b>PERHATIAN</b>\n"
                "Pembaruan data terakhir mengalami kendala. Periksa koneksi atau log collector."
            )

        text = (
            f"{_header('⚙️ STATUS SISTEM VELTRIX', 'KESEHATAN SISTEM')}\n\n"
            f"🟢 Layanan Backend: <b>Aktif</b>\n"
            f"{col_dot} Pengumpulan Data: <b>{col_label}</b>\n\n"
            f"<code>DATA PASAR</code>\n"
            f"• Catatan harga tersedia: <b>{quality['snapshots']['valid_usd_count']}</b>\n"
            f"• Periode data per jam: <b>{quality['hourly_aggregation']['total_candles']}</b>\n"
            f"• Pembaruan terakhir: <b>{_esc(_fmt_ts(quality['collector']['last_successful_collection']))}</b>\n"
            f"• Kondisi data: <b>{dq_label}</b>\n\n"
            f"<code>MESIN INTELIJEN</code>\n"
            f"• Analisis Pasar: <b>{analysis_label}</b>\n"
            + "\n".join(forecast_lines)
            + attention_block
            + f"\n\n{_footer('VELTRIX • Pemantauan Sistem')}"
        )
        kb = _inline_keyboard([[("🔄 Perbarui Status", "cmd:status"), ("💰 Harga GRAM", "cmd:price")]])
        return BotResponse(text=_truncate_html(text), reply_markup=kb)

    def _cmd_history(self) -> BotResponse:
        asset = self._get_gram_asset()
        if not asset:
            return BotResponse(
                text=f"{_header('📈 RIWAYAT HARGA GRAM')}\n\n🟡 Aset GRAM belum aktif di konfigurasi sistem.\n\n{_footer()}"
            )
        asset_id = int(asset["id"])
        rows = self.repo.get_price_history(asset_id, limit=2000)
        runs = self.repo.get_recent_collector_runs(limit=20)
        hourly = self.repo.get_hourly_candle_stats(asset_id)
        quality = assess_data_quality(
            asset=asset,
            raw_rows=rows,
            collector_runs=runs,
            hourly_stats=hourly,
            expected_interval_seconds=self.expected_interval_seconds,
        )
        snap = quality["snapshots"]
        dist = quality["distribution"]
        if snap["valid_usd_count"] == 0:
            return BotResponse(
                text=(
                    f"{_header('📈 RIWAYAT HARGA GRAM', 'RINGKASAN HISTORIS')}\n\n"
                    "🟡 Belum ada riwayat harga GRAM yang tercatat.\n\n"
                    f"{_footer()}"
                )
            )

        valid_prices: list[tuple[datetime, float]] = []
        for r in rows:
            p = r.get("price_usd")
            ts = r.get("bucket_at")
            if p is None or ts is None:
                continue
            try:
                pf = float(p)
                dt = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                if pf > 0:
                    valid_prices.append((dt.astimezone(timezone.utc), pf))
            except (TypeError, ValueError):
                continue
        valid_prices.sort(key=lambda item: item[0])

        latest_price = valid_prices[-1][1] if valid_prices else None
        diff_block = ""
        if len(valid_prices) >= 2 and valid_prices[0][1] > 0:
            first_price = valid_prices[0][1]
            diff = latest_price - first_price  # type: ignore[operator]
            pct = (diff / first_price) * 100.0
            sign = "+" if diff >= 0 else ""
            diff_block = (
                f"• Perubahan selama rentang tercatat: <b>{sign}{diff:.6f} USD ({sign}{pct:.2f}%)</b>\n"
            )

        text = (
            f"{_header('📈 RIWAYAT HARGA GRAM', 'RINGKASAN HISTORIS')}\n\n"
            f"<b>Harga Terbaru:</b> {_esc(_fmt_usd(latest_price))}\n\n"
            f"<code>RINGKASAN RENTANG TERCATAT</code>\n"
            f"• Rentang harga: <b>{_esc(_fmt_usd(dist['price_min_usd']))}</b> – <b>{_esc(_fmt_usd(dist['price_max_usd']))}</b>\n"
            f"• Rata-rata harga: <b>{_esc(_fmt_usd(dist['price_mean_usd']))}</b>\n"
            f"{diff_block}"
            f"• Jumlah pengamatan: <b>{snap['valid_usd_count']} catatan harga</b>\n"
            f"• Periode data per jam: <b>{quality['hourly_aggregation']['total_candles']}</b>\n\n"
            f"🕒 Periode: {_esc(_fmt_ts(snap['earliest_bucket_at']))} → {_esc(_fmt_ts(snap['latest_bucket_at']))}\n\n"
            f"{_footer()}"
        )
        kb = _inline_keyboard([[("💰 Harga Terkini", "cmd:price"), ("🧠 Analisis", "cmd:analysis")]])
        return BotResponse(text=_truncate_html(text), reply_markup=kb)


@dataclass(frozen=True)
class AlertEvent:
    alert_key: str
    severity: str
    message: str


class AlertEvaluator:
    """Evaluator notifikasi informasional dengan cooldown & deduplikasi (tanpa spam)."""

    def __init__(
        self,
        *,
        price_change_threshold_pct: float = 5.0,
        cooldown_seconds: int = 1800,
    ) -> None:
        self.price_change_threshold_pct = price_change_threshold_pct
        self.cooldown_seconds = cooldown_seconds
        self._last_sent: dict[str, datetime] = {}
        self._last_condition: str | None = None
        self._was_unhealthy: bool = False

    def _can_emit(self, key: str, now: datetime) -> bool:
        prev = self._last_sent.get(key)
        if prev is not None and (now - prev).total_seconds() < self.cooldown_seconds:
            return False
        self._last_sent[key] = now
        return True

    def evaluate(
        self,
        *,
        is_data_fresh: bool,
        collector_status: str,
        price_change_pct: float | None = None,
        current_price_usd: float | None = None,
        market_condition: str | None = None,
        newly_qualified_horizons: list[str] | None = None,
        degraded_horizons: list[str] | None = None,
        comparison_period: str = "periode pemantauan terakhir",
        now: datetime | None = None,
    ) -> list[AlertEvent]:
        current_time = now or datetime.now(timezone.utc)
        ts_str = _esc(_fmt_ts(current_time))
        alerts: list[AlertEvent] = []

        # 1. Health alerts (collector failed / stale / recovered)
        if collector_status == "failed":
            self._was_unhealthy = True
            if self._can_emit("collector_failure", current_time):
                alerts.append(
                    AlertEvent(
                        alert_key="collector_failure",
                        severity="warning",
                        message=(
                            "<b>🔴 GANGGUAN PENGUMPULAN DATA</b>\n\n"
                            "Pembaruan data pasar GRAM terakhir mengalami kendala.\n"
                            "Gunakan /status untuk memeriksa kondisi sistem.\n\n"
                            f"🕒 {ts_str}\n"
                            f"{_footer(FOOTER_ALERT)}"
                        ),
                    )
                )
        elif not is_data_fresh:
            self._was_unhealthy = True
            if self._can_emit("data_stale", current_time):
                alerts.append(
                    AlertEvent(
                        alert_key="data_stale",
                        severity="warning",
                        message=(
                            "<b>🟡 PENGUMPULAN DATA BERHENTI</b>\n\n"
                            "Data harga GRAM belum diperbarui melewati batas waktu normal.\n"
                            "Jalankan collector atau cek /status untuk detail.\n\n"
                            f"🕒 {ts_str}\n"
                            f"{_footer(FOOTER_ALERT)}"
                        ),
                    )
                )
        elif self._was_unhealthy and collector_status == "success":
            self._was_unhealthy = False
            if self._can_emit("collector_recovered", current_time):
                alerts.append(
                    AlertEvent(
                        alert_key="collector_recovered",
                        severity="info",
                        message=(
                            "<b>🟢 PENGUMPULAN DATA PULIH</b>\n\n"
                            "Pembaruan data pasar GRAM kembali berjalan normal.\n\n"
                            f"🕒 {ts_str}\n"
                            f"{_footer(FOOTER_ALERT)}"
                        ),
                    )
                )

        # Jangan kirim alert pergerakan harga atau kondisi pasar bila data stale/invalid
        if is_data_fresh:
            if (
                price_change_pct is not None
                and current_price_usd is not None
                and abs(price_change_pct) >= self.price_change_threshold_pct
            ):
                direction = "up" if price_change_pct > 0 else "down"
                key = f"price_move_{direction}"
                if self._can_emit(key, current_time):
                    alerts.append(
                        AlertEvent(
                            alert_key=key,
                            severity="info",
                            message=(
                                "<b>⚠️ PERINGATAN PASAR VELTRIX</b>\n\n"
                                "GRAM mengalami perubahan harga yang melewati ambang pemantauan.\n\n"
                                f"<b>Harga terbaru</b>\n{_esc(_fmt_usd(current_price_usd))}\n\n"
                                f"<b>Pergerakan teramati</b>\n{price_change_pct:+.2f}% ({_esc(comparison_period)})\n\n"
                                f"🕒 {ts_str}\n"
                                f"{_footer(FOOTER_ALERT)}"
                            ),
                        )
                    )

            if (
                market_condition
                and market_condition != "Insufficient Data"
                and self._last_condition is not None
                and market_condition != self._last_condition
            ):
                key = f"condition_{market_condition.lower().replace(' ', '_')}"
                if self._can_emit(key, current_time):
                    prev_lbl = _CONDITION_LABELS.get(self._last_condition, ("", self._last_condition))[1]
                    curr_lbl = _CONDITION_LABELS.get(market_condition, ("", market_condition))[1]
                    alerts.append(
                        AlertEvent(
                            alert_key=key,
                            severity="info",
                            message=(
                                "<b>📊 PERUBAHAN KONDISI PASAR</b>\n\n"
                                f"Kondisi pasar GRAM bergeser dari <b>{_esc(prev_lbl)}</b> "
                                f"menjadi <b>{_esc(curr_lbl)}</b>.\n\n"
                                f"🕒 {ts_str}\n"
                                f"{_footer(FOOTER_ALERT)}"
                            ),
                        )
                    )
            if market_condition and market_condition != "Insufficient Data":
                self._last_condition = market_condition

        for horizon in newly_qualified_horizons or []:
            key = f"ml_qualified_{horizon}"
            h_name = _HORIZON_NAMES.get(horizon.lower(), horizon.upper())
            if self._can_emit(key, current_time):
                alerts.append(
                    AlertEvent(
                        alert_key=key,
                        severity="info",
                        message=(
                            "<b>🔮 MODEL PREDIKSI SIAP</b>\n\n"
                            f"Model estimasi GRAM untuk horizon <b>{_esc(h_name)}</b> telah memenuhi validasi.\n"
                            "Gunakan /predict untuk melihat estimasi terbaru.\n\n"
                            f"🕒 {ts_str}\n"
                            f"{_footer(FOOTER_ALERT)}"
                        ),
                    )
                )

        for horizon in degraded_horizons or []:
            key = f"ml_deterioration_{horizon}"
            h_name = _HORIZON_NAMES.get(horizon.lower(), horizon.upper())
            if self._can_emit(key, current_time):
                alerts.append(
                    AlertEvent(
                        alert_key=key,
                        severity="warning",
                        message=(
                            "<b>⚠️ PENURUNAN KUALITAS MODEL</b>\n\n"
                            f"Evaluasi terbaru model horizon <b>{_esc(h_name)}</b> menunjukkan penurunan akurasi. "
                            "Gunakan estimasi dengan kehati-hatian ekstra.\n\n"
                            f"🕒 {ts_str}\n"
                            f"{_footer(FOOTER_ALERT)}"
                        ),
                    )
                )

        return alerts


def run_polling() -> None:
    """Runner long-polling lokal (tidak membutuhkan URL webhook HTTPS publik)."""
    settings = get_settings()
    client = TelegramBotClient(settings.telegram_bot_token, timeout=settings.http_timeout_seconds)
    if not client.is_configured:
        raise SystemExit("TELEGRAM_BOT_TOKEN belum disetel di backend/.env.")
    if not settings.telegram_allowed_chat_ids:
        raise SystemExit("TELEGRAM_ALLOWED_CHAT_IDS belum disetel di backend/.env.")

    repo = MarketRepository(settings.database_url)
    currency_svc = CurrencyRateService(
        provider=FrankfurterRateProvider(
            base_url=settings.fx_base_url,
            timeout=settings.http_timeout_seconds,
        ),
        cache_ttl_seconds=settings.fx_cache_ttl_seconds,
    )
    handler = TelegramCommandHandler(
        repo=repo,
        currency_service=currency_svc,
        allowed_chat_ids=settings.telegram_allowed_chat_ids,
        expected_interval_seconds=settings.collector_interval_seconds,
    )

    registry = ActiveRequestRegistry(timeout_seconds=settings.telegram_request_timeout_seconds)
    logger.info("Memulai VELTRIX Telegram Bot (long-polling)…")
    offset: int | None = None
    with ThreadPoolExecutor(max_workers=4) as pool:
        while True:
            try:
                updates = client.get_updates(offset=offset, poll_timeout=20)
                for upd in updates:
                    offset = int(upd["update_id"]) + 1
                    pool.submit(
                        handler.process_update,
                        upd,
                        client,
                        registry=registry,
                        timeout_seconds=settings.telegram_request_timeout_seconds,
                    )
            except KeyboardInterrupt:
                logger.info("VELTRIX Telegram Bot dihentikan.")
                return
            except Exception as exc:
                logger.error("Error siklus polling Telegram: %s", exc)
                time.sleep(5)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_polling()
