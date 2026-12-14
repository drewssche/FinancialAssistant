from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Iterable

from sqlalchemy.orm import Session

from app.core.logging import log_background_job_event
from app.repositories.currency_repo import NBRB_RATE_SOURCES
from app.services.bank_currency_rate_refresh_service import MINSK_TZ, BankCurrencyRateRefreshService
from app.services.bank_currency_rate_registry import BANK_RATE_PROVIDERS, BANK_RATE_STALE_MINUTES, display_scale
from app.services.currency_service import CurrencyService
from app.services.telegram_currency_digest_chart_renderer import (
    CurrencyDigestChartPanel,
    CurrencyDigestChartPoint,
    CurrencyDigestChartSeries,
    TelegramCurrencyDigestChartPayload,
)


@dataclass(frozen=True, slots=True)
class DigestBankRates:
    rate_date: date
    buy: dict
    sell: dict
    status: str

    @staticmethod
    def source(row: dict) -> str:
        channel = row.get("channel_label")
        return f"{row['bank_name']} · {channel}" if channel else row["bank_name"]

    @property
    def buy_point(self) -> CurrencyDigestChartPoint:
        return CurrencyDigestChartPoint(self.rate_date, Decimal(self.buy["buy_rate"]), self.source(self.buy))

    @property
    def sell_point(self) -> CurrencyDigestChartPoint:
        return CurrencyDigestChartPoint(self.rate_date, Decimal(self.sell["sell_rate"]), self.source(self.sell))


class TelegramCurrencyDigestChartDataService:
    """Build a renderer-ready seven-day snapshot from the existing FX stores."""

    PERIOD_DAYS = 7
    MAX_PANELS = 4

    def __init__(self, db: Session):
        self.currency_service = CurrencyService(db)
        self.bank_rate_service = BankCurrencyRateRefreshService(db)

    @staticmethod
    def _minsk(value: datetime) -> datetime:
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(MINSK_TZ)

    def bank_days(
        self, *, user_id: int, currency: str, bank_codes: list[str], current: list[dict],
        now: datetime, include_history: bool,
    ) -> list[DigestBankRates]:
        """Use a bank's publication day for the chart and its last successful fetch for availability."""
        if not bank_codes:
            return []
        as_of = now.date()
        start = as_of - timedelta(days=self.PERIOD_DAYS - 1)
        by_day: dict[date, dict[str, dict]] = defaultdict(dict)
        for row in current:
            if row["currency"] != currency or not self._selected(row, bank_codes):
                continue
            day = self._minsk(row["quoted_at"] or row["fetched_at"]).date()
            if start <= day <= as_of:
                by_day[day][row["bank_code"]] = row

        # Today's cache and historical points should never compete for the same date.
        if include_history or as_of not in by_day:
            try:
                history = self.bank_rate_service.get_user_rate_history(
                    user_id=user_id, currency=currency, bank_codes=bank_codes, date_from=start,
                    date_to=as_of - timedelta(days=1) if as_of in by_day else as_of,
                    limit=self.PERIOD_DAYS if include_history else 1,
                )
            except Exception as exc:  # noqa: BLE001 - keep available rates if optional history fails.
                log_background_job_event("currency_digest", "bank_history_failed", error_type=type(exc).__name__)
                history = []
            for row in history:
                if self._selected(row, bank_codes):
                    by_day[self._as_date(row["rate_date"])].setdefault(row["bank_code"], row)

        days = []
        cutoff = now - timedelta(minutes=BANK_RATE_STALE_MINUTES)
        for day, rows in sorted(by_day.items()):
            candidates = list(rows.values())
            # A rate can stand unchanged for hours. Limit today's comparison
            # to recently checked banks whenever at least one responded.
            recent = [
                row for row in candidates
                if day == as_of and cutoff <= self._minsk(row["fetched_at"]) <= now
            ]
            candidates = recent or candidates
            status = f"последние данные за {day:%d.%m}"
            if day == as_of:
                times = sorted(self._minsk(row["fetched_at"]).strftime("%H:%M") for row in candidates)
                checked = times[0] if times[0] == times[-1] else f"{times[0]}–{times[-1]}"
                status = (
                    f"{len(candidates)} из {len(bank_codes)} · проверено в {checked}"
                    if recent else f"без обновления · данные на {checked}"
                )
            buy, sell = self.best_bank_rates(candidates)
            days.append(DigestBankRates(day, buy, sell, status))
        return days

    @staticmethod
    def _selected(row: dict, bank_codes: list[str]) -> bool:
        code = row["bank_code"]
        return (
            code in bank_codes and row["base_currency"] == "BYN"
            and row["channel"] == BANK_RATE_PROVIDERS[code]["channel"]
        )

    def build_payload(
        self,
        *,
        user_id: int,
        tracked_currencies: Iterable[str],
        current_rates: dict,
        bank_rates: dict[str, list[DigestBankRates]],
        as_of: date,
    ) -> TelegramCurrencyDigestChartPayload:
        date_from = as_of - timedelta(days=self.PERIOD_DAYS - 1)
        yesterday = as_of - timedelta(days=1)
        panels = []
        seen = set()
        for raw_currency in tracked_currencies:
            if len(panels) >= self.MAX_PANELS:
                break
            currency = str(raw_currency or "").strip().upper()
            if not currency or currency == "BYN" or currency in seen:
                continue
            seen.add(currency)
            scale = Decimal(display_scale(currency))
            nbrb_rows = self.currency_service.get_rate_history(
                user_id=user_id,
                currency=currency,
                limit=32,
                date_from=date_from,
                date_to=yesterday,
                sources=NBRB_RATE_SOURCES,
            )
            current = current_rates.get(currency)
            if current and current["rate_date"] == as_of:
                nbrb_rows = [*nbrb_rows, current]
            series = [
                CurrencyDigestChartSeries(
                    kind="nbrb",
                    label="НБРБ",
                    points=tuple(
                        CurrencyDigestChartPoint(
                            day=self._as_date(row["rate_date"]),
                            value=Decimal(row["rate"]) * scale,
                            source_label="НБРБ",
                        )
                        for row in nbrb_rows
                    ),
                )
            ]
            days = bank_rates.get(currency, [])
            if days:
                series.append(
                    CurrencyDigestChartSeries(
                        kind="bank_buy",
                        label="Покупка банком",
                        points=tuple(day.buy_point for day in days),
                    )
                )
                series.append(
                    CurrencyDigestChartSeries(
                        kind="bank_sell",
                        label="Продажа банком",
                        points=tuple(day.sell_point for day in days),
                    )
                )
            panels.append(
                CurrencyDigestChartPanel(
                    currency=currency,
                    display_label=f"{int(scale)} {currency}" if scale > 1 else currency,
                    series=tuple(series),
                    bank_status=days[-1].status if days else None,
                )
            )
        return TelegramCurrencyDigestChartPayload(
            as_of=as_of,
            panels=tuple(panels),
            show_banks=bool(bank_rates),
        )

    @staticmethod
    def _as_date(value) -> date:
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        return date.fromisoformat(str(value))

    @staticmethod
    def best_bank_rates(rows: list[dict]) -> tuple[dict, dict]:
        return (
            max(rows, key=lambda row: Decimal(row["buy_rate"])),
            min(rows, key=lambda row: Decimal(row["sell_rate"])),
        )
