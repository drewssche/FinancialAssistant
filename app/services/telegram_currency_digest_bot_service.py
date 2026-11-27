from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.logging import log_background_job_event
from app.repositories.currency_repo import NBRB_RATE_SOURCES, CurrencyRepository
from app.repositories.preference_repo import PreferenceRepository
from app.repositories.user_repo import UserRepository
from app.services.activity_service import ActivityService
from app.services.bank_currency_rate_refresh_service import BankCurrencyRateRefreshService
from app.services.bank_currency_rate_registry import display_scale
from app.services.currency_rate_refresh_service import CurrencyRateRefreshService
from app.services.currency_service import CurrencyService
from app.services.telegram_currency_digest_chart_data_service import TelegramCurrencyDigestChartDataService
from app.services.telegram_currency_digest_chart_renderer import TelegramCurrencyDigestChartRenderer
from app.services.telegram_message_format import ICON_CURRENCY, signed_decimal, title, trend_icon


@dataclass(frozen=True)
class TelegramCurrencyDigestDelivery:
    chat_id: str
    text: str
    user_id: int
    tracked_currencies: list[str]
    photo_png: bytes | None = None
    photo_caption: str | None = None


@dataclass(frozen=True)
class TelegramCurrencyDigestManualReceipt:
    sent_at: datetime
    scheduled_slot_consumed: bool


class TelegramCurrencyDigestManualError(ValueError):
    pass


class TelegramCurrencyDigestIdentityMissingError(TelegramCurrencyDigestManualError):
    pass


class TelegramCurrencyDigestTrackedCurrenciesMissingError(TelegramCurrencyDigestManualError):
    pass


def currency_digest_delivery_lock_name(user_id: int) -> str:
    return f"telegram_currency_digest_delivery:{int(user_id)}"


class TelegramCurrencyDigestBotService:
    PHOTO_CAPTION_LIMIT = 1024

    def __init__(self, db: Session):
        self.db = db
        self.repo = CurrencyRepository(db)
        self.preferences = PreferenceRepository(db)
        self.users = UserRepository(db)
        self.currency_service = CurrencyService(db)
        self.refresh_service = CurrencyRateRefreshService(db)
        self.bank_refresh_service = BankCurrencyRateRefreshService(db)
        self.chart_data_service = TelegramCurrencyDigestChartDataService(db)
        self.chart_renderer: TelegramCurrencyDigestChartRenderer | None = None
        self.activity = ActivityService(db)

    def list_due_deliveries(self) -> list[TelegramCurrencyDigestDelivery]:
        deliveries: list[TelegramCurrencyDigestDelivery] = []
        for identity, preference in self.repo.list_telegram_digest_targets():
            user_id = int(identity.user_id)
            prefs = preference.data if preference and isinstance(preference.data, dict) else {}
            config = self._get_digest_config(prefs)
            if not config["enabled"] or not config["tracked_currencies"]:
                continue
            if not self._is_due_now(config):
                continue
            self.refresh_service.refresh_user_tracked_rates(user_id=user_id, prefs=prefs)
            self.bank_refresh_service.refresh_user_selected_rates(user_id=user_id, prefs=prefs)
            deliveries.append(
                self._build_delivery(
                    user_id=user_id,
                    chat_id=str(identity.provider_user_id),
                    config=config,
                )
            )
        return deliveries

    def build_manual_delivery(self, *, user_id: int) -> TelegramCurrencyDigestDelivery:
        """Build an on-demand digest from cached rates without changing schedule state."""
        chat_id = self.users.get_telegram_id_for_user(user_id)
        if not chat_id:
            raise TelegramCurrencyDigestIdentityMissingError(
                "К аккаунту не привязан Telegram для отправки дайджеста"
            )
        preference = self.preferences.get_or_create(user_id)
        prefs = preference.data if isinstance(preference.data, dict) else {}
        config = self._get_digest_config(prefs)
        if not config["tracked_currencies"]:
            raise TelegramCurrencyDigestTrackedCurrenciesMissingError(
                "Выберите хотя бы одну отслеживаемую валюту"
            )
        return self._build_delivery(
            user_id=user_id,
            chat_id=str(chat_id),
            config=config,
        )

    def _build_delivery(
        self,
        *,
        user_id: int,
        chat_id: str,
        config: dict,
    ) -> TelegramCurrencyDigestDelivery:
        as_of = datetime.now(config["timezone"]).date()
        currencies = config["tracked_currencies"]
        current_rates = {}
        for currency in currencies:
            rows = self.currency_service.get_rate_history(
                user_id=user_id, currency=currency, limit=2, date_to=as_of, sources=NBRB_RATE_SOURCES,
            )
            if rows:
                latest = rows[-1]
                daily_change = None
                if len(rows) == 2 and rows[0]["rate_date"] == latest["rate_date"] - timedelta(days=1):
                    daily_change = latest["rate"] - rows[0]["rate"]
                current_rates[currency] = {**latest, "change_value": daily_change}
        bank_rows = self.currency_service.get_bank_rates(user_id=user_id, currencies=currencies)
        bank_rates = {}
        for currency in currencies:
            fresh = [row for row in bank_rows if row["currency"] == currency and not row["stale"]]
            if fresh:
                bank_rates[currency] = self.chart_data_service.best_bank_rates(fresh)
        text = self.build_digest_text(
            currencies=currencies, current_rates=current_rates, bank_rates=bank_rates, as_of=as_of,
        )
        photo_png = self._build_chart_png(
            user_id=user_id,
            current_rates=current_rates, bank_rates=bank_rates, as_of=as_of, config=config,
        )
        return TelegramCurrencyDigestDelivery(
            chat_id=chat_id,
            text=text,
            user_id=user_id,
            tracked_currencies=list(config["tracked_currencies"]),
            photo_png=photo_png,
            photo_caption=self.build_photo_caption(text) if photo_png else None,
        )

    def mark_delivery_sent(
        self,
        delivery: TelegramCurrencyDigestDelivery,
        *,
        delivery_format: str = "text",
    ) -> None:
        preference = self.preferences.get_fresh(delivery.user_id, for_update=True)
        prefs = dict(preference.data) if isinstance(preference.data, dict) else {}
        config = self._get_digest_config(prefs)
        currency_prefs = dict(prefs.get("currency")) if isinstance(prefs.get("currency"), dict) else {}
        now_local = datetime.now(config["timezone"])
        currency_prefs["last_digest_sent_on"] = now_local.date().isoformat()
        currency_prefs.pop("digest_delivery_claimed_on", None)
        prefs["currency"] = currency_prefs
        preference.data = prefs
        self.activity.record(
            user_id=delivery.user_id,
            actor_user_id=None,
            entity_type="currency_portfolio",
            entity_id=delivery.user_id,
            event_type="telegram_sent",
            title="Валютный дайджест Telegram отправлен",
            source="telegram",
            created_at=now_local,
            metadata={
                "message_type": "currency_digest",
                "delivery_trigger": "scheduled",
                "sent_at": now_local.isoformat(),
                "chat_id": delivery.chat_id,
                "tracked_currencies": delivery.tracked_currencies,
                "delivery_format": delivery_format,
            },
        )
        self.db.commit()
        log_background_job_event(
            "currency_digest",
            "digest_marked_sent",
            user_id=delivery.user_id,
            tracked_count=len(delivery.tracked_currencies),
            sent_on=currency_prefs["last_digest_sent_on"],
            delivery_format=delivery_format,
        )

    def mark_manual_delivery_sent(
        self,
        delivery: TelegramCurrencyDigestDelivery,
        *,
        delivery_format: str,
    ) -> TelegramCurrencyDigestManualReceipt:
        # Delivery rendering and Telegram upload can take several seconds. Reload
        # the row after that network delay so runtime markers are merged into the
        # latest browser-saved preferences instead of overwriting them.
        preference = self.preferences.get_fresh(delivery.user_id, for_update=True)
        prefs = dict(preference.data) if isinstance(preference.data, dict) else {}
        config = self._get_digest_config(prefs)
        now_local = datetime.now(config["timezone"])
        scheduled_slot_consumed = self._should_consume_scheduled_slot(config, now_local=now_local)
        if scheduled_slot_consumed:
            currency_prefs = dict(prefs.get("currency")) if isinstance(prefs.get("currency"), dict) else {}
            currency_prefs["last_digest_sent_on"] = now_local.date().isoformat()
            currency_prefs.pop("digest_delivery_claimed_on", None)
            prefs["currency"] = currency_prefs
            preference.data = prefs
        self.activity.record(
            user_id=delivery.user_id,
            actor_user_id=delivery.user_id,
            entity_type="currency_portfolio",
            entity_id=delivery.user_id,
            event_type="telegram_sent",
            title="Валютный дайджест Telegram отправлен вручную",
            source="web",
            created_at=now_local,
            metadata={
                "message_type": "currency_digest",
                "delivery_trigger": "manual",
                "sent_at": now_local.isoformat(),
                "chat_id": delivery.chat_id,
                "tracked_currencies": delivery.tracked_currencies,
                "delivery_format": delivery_format,
                "scheduled_slot_consumed": scheduled_slot_consumed,
            },
        )
        self.db.commit()
        log_background_job_event(
            "currency_digest",
            "manual_digest_marked_sent",
            user_id=delivery.user_id,
            tracked_count=len(delivery.tracked_currencies),
            delivery_format=delivery_format,
            scheduled_slot_consumed=scheduled_slot_consumed,
        )
        return TelegramCurrencyDigestManualReceipt(
            sent_at=now_local,
            scheduled_slot_consumed=scheduled_slot_consumed,
        )

    def mark_manual_delivery_unconfirmed(self, delivery: TelegramCurrencyDigestDelivery) -> bool:
        """Close a due slot after an ambiguous Telegram timeout without claiming success."""
        preference = self.preferences.get_fresh(delivery.user_id, for_update=True)
        prefs = dict(preference.data) if isinstance(preference.data, dict) else {}
        config = self._get_digest_config(prefs)
        now_local = datetime.now(config["timezone"])
        scheduled_slot_consumed = self._should_consume_scheduled_slot(config, now_local=now_local)
        if scheduled_slot_consumed:
            currency_prefs = dict(prefs.get("currency")) if isinstance(prefs.get("currency"), dict) else {}
            currency_prefs["last_digest_sent_on"] = now_local.date().isoformat()
            currency_prefs.pop("digest_delivery_claimed_on", None)
            prefs["currency"] = currency_prefs
            preference.data = prefs
        self.db.commit()
        log_background_job_event(
            "currency_digest",
            "manual_digest_delivery_unconfirmed",
            user_id=delivery.user_id,
            scheduled_slot_consumed=scheduled_slot_consumed,
        )
        return scheduled_slot_consumed

    def claim_delivery(self, delivery: TelegramCurrencyDigestDelivery) -> bool:
        # The candidate was preloaded before the per-user delivery lock. Force a
        # database round-trip now so a manual send committed by another Session
        # can suppress this scheduled delivery.
        preference = self.preferences.get_fresh(delivery.user_id, for_update=True)
        prefs = dict(preference.data) if isinstance(preference.data, dict) else {}
        config = self._get_digest_config(prefs)
        today = datetime.now(config["timezone"]).date().isoformat()
        if (
            not config["enabled"]
            or not config["tracked_currencies"]
            or config.get("last_digest_sent_on") == today
            or config.get("digest_delivery_claimed_on") == today
            or not self._is_due_now(config)
        ):
            self.db.rollback()
            return False
        currency_prefs = dict(prefs.get("currency")) if isinstance(prefs.get("currency"), dict) else {}
        currency_prefs["digest_delivery_claimed_on"] = today
        prefs["currency"] = currency_prefs
        preference.data = prefs
        self.db.commit()
        log_background_job_event(
            "currency_digest",
            "digest_delivery_claimed",
            user_id=delivery.user_id,
            claimed_on=today,
        )
        return True

    def release_delivery(self, delivery: TelegramCurrencyDigestDelivery) -> None:
        preference = self.preferences.get_fresh(delivery.user_id, for_update=True)
        prefs = dict(preference.data) if isinstance(preference.data, dict) else {}
        currency_prefs = dict(prefs.get("currency")) if isinstance(prefs.get("currency"), dict) else {}
        currency_prefs.pop("digest_delivery_claimed_on", None)
        prefs["currency"] = currency_prefs
        preference.data = prefs
        self.db.commit()

    @staticmethod
    def build_digest_text(*, currencies, current_rates, bank_rates, as_of: date) -> str:
        lines = [title(ICON_CURRENCY, "Курсы валют на сегодня")]
        for currency in currencies:
            scale = display_scale(currency)
            label = f"{scale} {currency}" if scale > 1 else currency
            row = current_rates.get(currency)
            if row is None:
                lines.append(f"ℹ️ {label} · нет курса НБРБ")
            else:
                change = row["change_value"]
                icon = trend_icon(change) if change is not None else "ℹ️"
                rate = Decimal(row["rate"]) * scale
                line = f"{icon} {label} · курс НБРБ {rate:.4f}"
                if row["rate_date"] != as_of:
                    line += f" на {row['rate_date']:%d.%m.%Y}"
                if change is not None:
                    line += f", {signed_decimal(change * scale, places=4)} за день"
                lines.append(line)
            if currency in bank_rates:
                buy, sell = bank_rates[currency]
                lines.append(
                    f"🏦 Покупка {Decimal(buy['buy_rate']):.4f} ({buy['bank_name']}) · "
                    f"Продажа {Decimal(sell['sell_rate']):.4f} ({sell['bank_name']})"
                )
        return "\n".join(lines)

    def build_photo_caption(self, text: str) -> str:
        normalized = str(text or "").strip()
        if self._telegram_text_units(normalized) <= self.PHOTO_CAPTION_LIMIT:
            return normalized
        suffix = "\n… Остальные детали — в приложении."
        available = self.PHOTO_CAPTION_LIMIT - self._telegram_text_units(suffix)
        kept_lines = []
        for line in normalized.splitlines():
            candidate = "\n".join([*kept_lines, line])
            if self._telegram_text_units(candidate) > available:
                break
            kept_lines.append(line)
        if kept_lines:
            return "\n".join(kept_lines) + suffix
        return self._truncate_to_telegram_units(normalized, available).rstrip() + suffix

    @staticmethod
    def _telegram_text_units(value: str) -> int:
        return len(value.encode("utf-16-le")) // 2

    @classmethod
    def _truncate_to_telegram_units(cls, value: str, limit: int) -> str:
        if limit <= 0:
            return ""
        lower = 0
        upper = len(value)
        while lower < upper:
            middle = (lower + upper + 1) // 2
            if cls._telegram_text_units(value[:middle]) <= limit:
                lower = middle
            else:
                upper = middle - 1
        return value[:lower]

    def _build_chart_png(self, *, user_id: int, current_rates: dict, bank_rates: dict, as_of: date, config: dict) -> bytes | None:
        if not config["chart_enabled"]:
            return None
        try:
            payload = self.chart_data_service.build_payload(
                user_id=user_id,
                tracked_currencies=config["tracked_currencies"],
                bank_codes=config["bank_rate_banks"],
                current_rates=current_rates,
                bank_rates=bank_rates,
                as_of=as_of,
            )
            if self.chart_renderer is None:
                self.chart_renderer = TelegramCurrencyDigestChartRenderer()
            return self.chart_renderer.render(payload)
        except Exception as exc:  # noqa: BLE001 - a text digest must remain available.
            log_background_job_event(
                "currency_digest",
                "chart_render_failed",
                user_id=user_id,
                error_type=type(exc).__name__,
            )
            return None

    def _get_digest_config(self, prefs: dict) -> dict:
        currency_prefs = prefs.get("currency") if isinstance(prefs.get("currency"), dict) else {}
        ui_prefs = prefs.get("ui") if isinstance(prefs.get("ui"), dict) else {}
        timezone_name = str(ui_prefs.get("timezone") or "").strip()
        if not timezone_name or timezone_name == "auto":
            timezone_name = str(ui_prefs.get("browser_timezone") or "").strip()
        timezone_obj = ZoneInfo(timezone_name or "Europe/Minsk")
        tracked = currency_prefs.get("tracked_currencies")
        if not isinstance(tracked, list):
            tracked = list(self.currency_service.DEFAULT_TRACKED_CURRENCIES)
        return {
            "enabled": currency_prefs.get("telegram_digest_enabled", False) is True,
            "time": str(currency_prefs.get("telegram_digest_time") or "10:00"),
            "timezone": timezone_obj,
            "tracked_currencies": [str(item).strip().upper() for item in tracked if str(item).strip()],
            "bank_rate_banks": list(currency_prefs.get("bank_rate_banks") or []),
            "chart_enabled": currency_prefs.get("telegram_digest_chart_enabled", True) is not False,
            "last_digest_sent_on": str(currency_prefs.get("last_digest_sent_on") or "").strip(),
            "digest_delivery_claimed_on": str(currency_prefs.get("digest_delivery_claimed_on") or "").strip(),
        }

    def _is_due_now(self, config: dict) -> bool:
        now_local = datetime.now(config["timezone"])
        today = now_local.date().isoformat()
        if config.get("last_digest_sent_on") == today or config.get("digest_delivery_claimed_on") == today:
            return False
        return self._is_schedule_time_reached(config, now_local=now_local)

    def _should_consume_scheduled_slot(self, config: dict, *, now_local: datetime) -> bool:
        if not config.get("enabled"):
            return False
        if config.get("last_digest_sent_on") == now_local.date().isoformat():
            return False
        return self._is_schedule_time_reached(config, now_local=now_local)

    @staticmethod
    def _is_schedule_time_reached(config: dict, *, now_local: datetime) -> bool:
        time_str = str(config["time"] or "10:00")
        try:
            hours_str, minutes_str = time_str.split(":", 1)
            reminder_hour = int(hours_str)
            reminder_minute = int(minutes_str)
        except (ValueError, TypeError):
            reminder_hour = 10
            reminder_minute = 0
        return (now_local.hour, now_local.minute) >= (reminder_hour, reminder_minute)
