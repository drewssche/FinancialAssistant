from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.services.bank_currency_rate_refresh_service import MINSK_TZ
from app.services.bank_currency_rate_registry import BANK_RATE_PROVIDERS
from app.services.telegram_currency_digest_bot_service import TelegramCurrencyDigestBotService
from app.services.telegram_currency_digest_chart_data_service import (
    TelegramCurrencyDigestChartDataService,
)


def _quote(code, buy, sell, *, currency="USD", checked=None, quoted=None, day=None):
    bank = BANK_RATE_PROVIDERS[code]
    return {
        "bank_code": code, "bank_name": bank["name"], "base_currency": "BYN", "currency": currency,
        "channel": bank["channel"], "channel_label": bank["channel_label"],
        "buy_rate": buy, "sell_rate": sell, "quoted_at": quoted, "fetched_at": checked, "rate_date": day,
    }


def test_chart_data_uses_seven_days_scales_only_nbrb_rub_and_selects_best_bank_rates():
    as_of = date(2026, 8, 26)
    now = datetime(2026, 8, 26, 13, tzinfo=MINSK_TZ)
    yesterday = as_of - timedelta(days=1)

    class _CurrencyService:
        def __init__(self):
            self.calls = []

        def get_rate_history(self, **kwargs):  # noqa: ANN003
            self.calls.append(kwargs)
            if kwargs["currency"] == "RUB":
                return [
                    {"rate_date": "2026-08-20", "rate": "0.035000"},
                ]
            return [
                {"rate_date": "2026-08-20", "rate": "3.100000"},
            ]

    class _BankRateService:
        def __init__(self):
            self.calls = []

        def get_user_rate_history(self, **kwargs):  # noqa: ANN003
            self.calls.append(kwargs)
            if kwargs["currency"] == "RUB":
                return [_quote("priorbank", "3.4500", "3.6200", currency="RUB", day=yesterday)]
            return [
                _quote("priorbank", "3.1800", "3.2600", day=yesterday),
                _quote("technobank", "3.1900", "3.2400", day=yesterday),
            ]

    service = object.__new__(TelegramCurrencyDigestChartDataService)
    service.currency_service = _CurrencyService()
    service.bank_rate_service = _BankRateService()

    bank_codes = ["priorbank", "technobank", "bsb"]
    bank_rates = {
        code: service.bank_days(
            user_id=1, currency=code, bank_codes=bank_codes, now=now, include_history=True,
            current=[_quote("priorbank", "3.2050", "3.29", checked=now), _quote("bsb", "3.19", "3.25", checked=now)],
        ) for code in ["USD", "RUB"]
    }
    payload = service.build_payload(
        user_id=1,
        tracked_currencies=["USD", "RUB", "USD", "BYN"],
        current_rates={
            "RUB": {"rate_date": as_of, "rate": "0.0356"},
            "USD": {"rate_date": as_of, "rate": "3.20"},
        },
        bank_rates=bank_rates,
        as_of=as_of,
    )

    assert [panel.currency for panel in payload.panels] == ["USD", "RUB"]
    assert payload.panels[1].display_label == "100 RUB"
    rub_nbrb = next(series for series in payload.panels[1].series if series.kind == "nbrb")
    assert [point.value for point in rub_nbrb.points] == [Decimal("3.500000"), Decimal("3.560000")]
    rub_bank_buy = next(series for series in payload.panels[1].series if series.kind == "bank_buy")
    assert rub_bank_buy.points[-1].value == Decimal("3.4500")
    assert rub_bank_buy.points[-1].day == yesterday
    assert payload.panels[1].bank_status == "последние данные за 25.08"

    usd_bank_buy = next(series for series in payload.panels[0].series if series.kind == "bank_buy")
    usd_bank_sell = next(series for series in payload.panels[0].series if series.kind == "bank_sell")
    assert usd_bank_buy.points[-2].value == Decimal("3.1900")
    assert usd_bank_buy.points[-1].source_label == "Приорбанк · онлайн"
    assert usd_bank_buy.points[-1].value == Decimal("3.2050")
    assert usd_bank_sell.points[-2].value == Decimal("3.2400")
    assert usd_bank_sell.points[-1].source_label == "БСБ Банк · наличные"
    assert usd_bank_sell.points[-1].value == Decimal("3.25")

    for call in service.currency_service.calls:
        assert call["date_from"] == date(2026, 8, 20)
        assert call["date_to"] == as_of - timedelta(days=1)
        assert call["sources"] == ("nbrb_auto_unit", "nbrb_history_unit")
    for call in service.bank_rate_service.calls:
        assert call["bank_codes"] == bank_codes
        assert call["date_from"] == date(2026, 8, 20)
        assert call["date_to"] == (yesterday if call["currency"] == "USD" else as_of)

    text = TelegramCurrencyDigestBotService.build_digest_text(
        currencies=["USD", "RUB"], current_rates={}, bank_rates=bank_rates, as_of=as_of,
    )
    assert "Банки · последние данные за 25.08\nПокупка 3,4500 · Приорбанк" in text
    assert "Банки · 2 из 3 · проверено в 13:00\nПокупка 3,2050" in text


def test_chart_data_keeps_missing_bank_series_absent():
    class _CurrencyService:
        def get_rate_history(self, **kwargs):  # noqa: ANN003
            return [{"rate_date": kwargs["date_to"], "rate": "3.100000"}]

    class _BankRateService:
        def get_user_rate_history(self, **kwargs):  # noqa: ANN003
            return []

    service = object.__new__(TelegramCurrencyDigestChartDataService)
    service.currency_service = _CurrencyService()
    service.bank_rate_service = _BankRateService()

    payload = service.build_payload(
        user_id=1,
        tracked_currencies=["EUR"],
        current_rates={}, bank_rates={},
        as_of=date(2026, 8, 26),
    )

    assert [series.kind for series in payload.panels[0].series] == ["nbrb"]
    assert not payload.show_banks


def test_caption_groups_shared_channel_once_but_retains_both_rates_per_currency():
    now = datetime(2026, 12, 14, 13, tzinfo=MINSK_TZ)
    service = TelegramCurrencyDigestChartDataService(None)
    bank_rates = {
        code: service.bank_days(
            user_id=1, currency=code, bank_codes=["bsb"], now=now, include_history=False,
            current=[_quote("bsb", buy, sell, checked=now, currency=code)],
        )
        for code, buy, sell in [("USD", "3.02", "3.04"), ("EUR", "3.25", "3.27")]
    }
    caption = TelegramCurrencyDigestBotService.build_digest_text(
        currencies=["USD", "EUR"], current_rates={}, bank_rates=bank_rates, as_of=now.date(),
    )
    assert caption.count("Обмен наличными") == caption.count("проверено") == 1
    assert caption.count("Покупка ") == caption.count("Продажа ") == 2
    assert "Покупка 3,0200 · БСБ Банк\nПродажа 3,0400 · БСБ Банк" in caption
    assert "Покупка 3,2500 · БСБ Банк\nПродажа 3,2700 · БСБ Банк" in caption


def test_unchanged_quotes_checked_at_1258_survive_the_1300_digest(monkeypatch):
    now = datetime(2026, 12, 14, 13, tzinfo=MINSK_TZ)
    checked = datetime(2026, 12, 14, 9, 58)  # A naive database timestamp is UTC.
    quotes = [
        _quote("technobank", "3.4853", "3.6700", currency="RUB", checked=checked, quoted=now.replace(hour=11, minute=50)),
        _quote("bsb", "3.4852", "3.6650", currency="RUB", checked=checked, quoted=now.replace(hour=12, minute=10)),
        _quote("priorbank", "3.6000", "3.6100", currency="RUB", checked=now.replace(hour=11, minute=54)),
        _quote("sber", "3.6001", "3.6099", currency="RUB", checked=checked),
    ]
    service = TelegramCurrencyDigestChartDataService(None)
    monkeypatch.setattr(service.bank_rate_service, "get_user_rate_history", lambda **kw: [])
    monkeypatch.setattr(service.currency_service, "get_rate_history", lambda **kw: [])
    for row in quotes:
        row["stale"] = True
    bank_rates = {"RUB": service.bank_days(
        user_id=1, currency="RUB", bank_codes=["technobank", "bsb", "priorbank"],
        current=quotes, now=now, include_history=True,
    )}
    official = {"RUB": {"rate": Decimal("0.036687"), "rate_date": now.date(), "change_value": Decimal("-0.000001")}}
    text = TelegramCurrencyDigestBotService.build_digest_text(
        currencies=["RUB"], current_rates=official, bank_rates=bank_rates, as_of=now.date(),
    )
    panel = service.build_payload(
        user_id=1, tracked_currencies=["RUB"], current_rates=official, bank_rates=bank_rates, as_of=now.date(),
    ).panels[0]
    assert panel.bank_status == "2 из 3 · проверено в 12:58"
    assert panel.bank_status in text
    assert "100 RUB · НБРБ 3,6687 · −0,0001 за день" in text
    assert "Покупка 3,4853 · Технобанк · наличные" in text
    assert "Продажа 3,6650 · БСБ Банк · наличные" in text
    assert [s.points[-1].value for s in panel.series] == [Decimal("3.6687"), Decimal("3.4853"), Decimal("3.6650")]
    assert all(s.points[-1].day == now.date() for s in panel.series)


def test_bank_days_never_redate_an_old_quote_and_mark_unconfirmed_data(monkeypatch):
    now = datetime(2026, 12, 14, 13, tzinfo=MINSK_TZ)
    service = TelegramCurrencyDigestChartDataService(None)
    monkeypatch.setattr(service.bank_rate_service, "get_user_rate_history", lambda **kw: [])
    options = dict(user_id=1, currency="USD", bank_codes=["bsb"], now=now, include_history=False)
    friday = now - timedelta(days=3)
    previous = _quote("bsb", "3.01", "3.08", checked=now, quoted=friday)
    days = service.bank_days(**options, current=[previous])
    assert days[-1].buy_point.day == days[-1].sell_point.day == friday.date()
    assert days[-1].status == "последние данные за 11.12"
    earlier = _quote("bsb", "3.01", "3.08", checked=now - timedelta(minutes=46))
    assert service.bank_days(**options, current=[earlier])[-1].status == "без обновления · данные на 12:14"
    assert service.bank_days(**options, current=[
        dict(previous, quoted_at=now - timedelta(days=7)), dict(previous, quoted_at=now + timedelta(days=1)),
        dict(previous, channel="online"), dict(previous, base_currency="EUR"),
    ]) == []


def test_bank_days_keep_current_rates_on_history_failure_and_skip_unselected_banks(monkeypatch):
    now = datetime(2026, 12, 14, 0, 10, tzinfo=MINSK_TZ)
    service = TelegramCurrencyDigestChartDataService(None)
    calls = []

    def unavailable(**kwargs):
        calls.append(kwargs)
        raise RuntimeError("history unavailable")

    monkeypatch.setattr(service.bank_rate_service, "get_user_rate_history", unavailable)
    current = [_quote("bsb", "3.02", "3.04", checked=datetime(2026, 12, 13, 21, 5, tzinfo=timezone.utc))]
    options = dict(user_id=1, currency="USD", now=now, current=current)
    assert not service.bank_days(**options, bank_codes=[], include_history=True)
    today = service.bank_days(**options, bank_codes=["bsb"], include_history=False)
    assert not calls
    assert today[0].rate_date == date(2026, 12, 14)
    assert today == service.bank_days(**options, bank_codes=["bsb"], include_history=True)
    assert len(calls) == 1


def test_chart_data_normalizes_datetime_rows_to_calendar_dates():
    assert TelegramCurrencyDigestChartDataService._as_date(
        datetime(2026, 8, 26, 23, 45, tzinfo=timezone.utc)
    ) == date(2026, 8, 26)
