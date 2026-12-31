from __future__ import annotations

import json
import re
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

sync_api = pytest.importorskip("playwright.sync_api", reason="playwright is not installed")
expect = sync_api.expect


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    return {
        **browser_context_args,
        "timezone_id": "Europe/Minsk",
    }


def _set_mock_telegram(page):
    page.route("https://telegram.org/js/telegram-web-app.js", lambda route: route.fulfill(content_type="application/javascript", body="/* Mocked Telegram SDK. */"))
    page.add_init_script(
        """
        window.Telegram = {
          WebApp: {
            initData: "mock-init-data",
            ready() {},
            expand() {},
          }
        };
        """
    )


def _restore_mock_telegram(page):
    page.evaluate(
        """
        () => {
          window.Telegram = {
            WebApp: {
              initData: "mock-init-data",
              ready() {},
              expand() {},
            }
          };
        }
        """
    )


@pytest.fixture(scope="module")
def static_server_url() -> str:
    repo_root = Path(__file__).resolve().parents[2]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    process = subprocess.Popen(
        [sys.executable, "-m", "tests.e2e.static_server", str(port), "--bind", "127.0.0.1"],
        cwd=str(repo_root),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1):
                break
        except Exception:
            time.sleep(0.1)
    else:
        process.terminate()
        process.wait(timeout=5)
        raise RuntimeError("Static server did not start in time")

    try:
        yield url
    finally:
        process.terminate()
        process.wait(timeout=5)


@pytest.fixture()
def page_with_analytics_api_mock(page):
    preferences = {
        "preferences_version": 1,
        "data": {
            "dashboard": {"period": "day", "custom_date_from": "", "custom_date_to": ""},
            "operations": {"filters": {"kind": "", "q": ""}},
            "analytics": {
                "tab": "calendar",
                "calendar_view": "month",
                "month_anchor": "2026-03",
                "summary_period": "month",
                "period": "month",
                "granularity": "day",
            },
            "currency": {
                "tracked_currencies": ["USD", "EUR", "RUB"],
                "bank_rate_banks": ["priorbank", "technobank", "bsb", "sber"],
            },
            "ui": {"active_section": "dashboard", "timezone": "Europe/Moscow"},
        },
    }

    operations_payload = {"items": [], "total": 0, "page": 1, "page_size": 20}
    money_flow_queries = []
    currency_overview = {
        "base_currency": "BYN",
        "tracked_currencies": ["USD", "EUR", "RUB"],
        "active_positions": 1,
        "total_book_value": "320.00",
        "total_current_value": "336.00",
        "total_result_value": "16.00",
        "buy_trades_count": 1,
        "sell_trades_count": 0,
        "buy_volume_base": "320.00",
        "sell_volume_base": "0.00",
        "buy_average_rate": "3.2000",
        "sell_average_rate": "0.0000",
        "positions": [
            {
                "currency": "USD",
                "quantity": "100.00",
                "average_buy_rate": "3.2000",
                "book_value": "320.00",
                "current_rate": "3.3600",
                "current_rate_date": "2026-03-28",
                "current_value": "336.00",
                "result_value": "16.00",
                "result_pct": 5.0,
                "realized_result_value": "0.00",
            }
        ],
        "recent_trades": [],
        "current_rates": [
            {
                "currency": "USD",
                "rate": "3.3600",
                "rate_date": "2026-03-28",
                "source": "manual",
                "previous_rate": "3.3400",
                "change_value": "0.0200",
                "change_pct": 0.6,
                "average_buy_rate": "3.2000",
                "average_sell_rate": "0.0000",
            },
            {
                "currency": "EUR",
                "rate": "3.5200",
                "rate_date": "2026-03-28",
                "source": "manual",
                "previous_rate": "3.5000",
                "change_value": "0.0200",
                "change_pct": 0.57,
                "average_buy_rate": "0.0000",
                "average_sell_rate": "0.0000",
            },
            {
                "currency": "RUB",
                "rate": "0.0356",
                "rate_date": "2026-03-28",
                "source": "nbrb_auto",
                "previous_rate": "0.0355",
                "change_value": "0.0001",
                "change_pct": 0.28,
                "average_buy_rate": "0.0000",
                "average_sell_rate": "0.0000",
            },
        ],
    }
    currency_history = {
        "USD": [
            {"currency": "USD", "rate": "3.3000", "rate_date": "2026-03-20"},
            {"currency": "USD", "rate": "3.3300", "rate_date": "2026-03-23"},
            {"currency": "USD", "rate": "3.3600", "rate_date": "2026-03-28"},
        ],
        "EUR": [
            {"currency": "EUR", "rate": "3.4400", "rate_date": "2026-03-20"},
            {"currency": "EUR", "rate": "3.4800", "rate_date": "2026-03-23"},
            {"currency": "EUR", "rate": "3.5200", "rate_date": "2026-03-28"},
        ],
        "RUB": [
            {"currency": "RUB", "rate": "0.0353", "rate_date": "2026-03-20"},
            {"currency": "RUB", "rate": "0.0355", "rate_date": "2026-03-23"},
            {"currency": "RUB", "rate": "0.0356", "rate_date": "2026-03-28"},
        ],
    }
    bank_currency_history = {
        "USD": [
            {"bank_code": "priorbank", "bank_name": "Приорбанк", "currency": "USD", "base_currency": "BYN", "scale": 1, "buy_rate": "3.3000", "sell_rate": "3.3600", "channel": "online", "channel_label": "онлайн", "rate_date": "2026-03-23"},
            {"bank_code": "priorbank", "bank_name": "Приорбанк", "currency": "USD", "base_currency": "BYN", "scale": 1, "buy_rate": "3.3200", "sell_rate": "3.3800", "channel": "online", "channel_label": "онлайн", "rate_date": "2026-03-28"},
            {"bank_code": "technobank", "bank_name": "Технобанк", "currency": "USD", "base_currency": "BYN", "scale": 1, "buy_rate": "3.2900", "sell_rate": "3.3900", "channel": "cash", "channel_label": "наличные", "rate_date": "2026-03-28"},
        ],
        "EUR": [
            {"bank_code": "priorbank", "bank_name": "Приорбанк", "currency": "EUR", "base_currency": "BYN", "scale": 1, "buy_rate": "3.4400", "sell_rate": "3.5200", "channel": "online", "channel_label": "онлайн", "rate_date": "2026-03-23"},
            {"bank_code": "priorbank", "bank_name": "Приорбанк", "currency": "EUR", "base_currency": "BYN", "scale": 1, "buy_rate": "3.4600", "sell_rate": "3.5400", "channel": "online", "channel_label": "онлайн", "rate_date": "2026-03-28"},
            {"bank_code": "technobank", "bank_name": "Технобанк", "currency": "EUR", "base_currency": "BYN", "scale": 1, "buy_rate": "3.4500", "sell_rate": "3.5500", "channel": "cash", "channel_label": "наличные", "rate_date": "2026-03-23"},
            {"bank_code": "technobank", "bank_name": "Технобанк", "currency": "EUR", "base_currency": "BYN", "scale": 1, "buy_rate": "3.4700", "sell_rate": "3.5700", "channel": "cash", "channel_label": "наличные", "rate_date": "2026-03-28"},
            {"bank_code": "bsb", "bank_name": "БСБ Банк", "currency": "EUR", "base_currency": "BYN", "scale": 1, "buy_rate": "3.4300", "sell_rate": "3.5800", "channel": "cash", "channel_label": "наличные", "rate_date": "2026-03-28"},
        ],
        "RUB": [
            {"bank_code": "priorbank", "bank_name": "Приорбанк", "currency": "RUB", "base_currency": "BYN", "scale": 100, "buy_rate": "3.5000", "sell_rate": "3.6200", "channel": "online", "channel_label": "онлайн", "rate_date": "2026-03-23"},
            {"bank_code": "priorbank", "bank_name": "Приорбанк", "currency": "RUB", "base_currency": "BYN", "scale": 100, "buy_rate": "3.5200", "sell_rate": "3.6400", "channel": "online", "channel_label": "онлайн", "rate_date": "2026-03-28"},
            {"bank_code": "technobank", "bank_name": "Технобанк", "currency": "RUB", "base_currency": "BYN", "scale": 100, "buy_rate": "3.5100", "sell_rate": "3.6500", "channel": "cash", "channel_label": "наличные", "rate_date": "2026-03-28"},
        ],
    }
    history_fill_calls = []
    history_fill_queries = []
    currency_history_queries = []
    bank_history_queries = []
    bank_history_fill_queries = []
    bank_history_fill_post_overrides = []
    bank_history_fill_status_responses = []

    def json_response(route, payload: dict | list, status: int = 200):
        route.fulfill(status=status, content_type="application/json", body=json.dumps(payload, ensure_ascii=False))

    def calendar_month_payload(month: str) -> dict:
        return {
            "month": month,
            "month_start": f"{month}-01",
            "month_end": f"{month}-31",
            "income_total": "1840.00",
            "expense_total": "1210.00",
            "balance": "630.00",
            "operations_count": 18,
            "weeks": [
                {
                    "week_start": f"{month}-03",
                    "week_end": f"{month}-09",
                    "income_total": "900.00",
                    "expense_total": "420.00",
                    "balance": "480.00",
                    "operations_count": 7,
                    "days": [
                        {
                            "date": f"{month}-{day:02d}",
                            "in_month": True,
                            "income_total": "120.00" if day in {3, 7} else "0.00",
                            "expense_total": "80.00" if day in {4, 8} else "15.00",
                            "balance": "40.00",
                            "operations_count": 2 if day == 8 else 1,
                        }
                        for day in range(3, 10)
                    ],
                },
                {
                    "week_start": f"{month}-10",
                    "week_end": f"{month}-16",
                    "income_total": "940.00",
                    "expense_total": "790.00",
                    "balance": "150.00",
                    "operations_count": 11,
                    "days": [
                        {
                            "date": f"{month}-{day:02d}",
                            "in_month": True,
                            "income_total": "220.00" if day == 12 else "0.00",
                            "expense_total": "60.00" if day != 14 else "250.00",
                            "balance": "10.00",
                            "operations_count": 2,
                        }
                        for day in range(10, 17)
                    ],
                },
            ],
        }

    def calendar_year_payload(year: int) -> dict:
        months = []
        for month in range(1, 13):
            months.append(
                {
                    "month": f"{year}-{month:02d}",
                    "income_total": f"{1000 + month * 10:.2f}",
                    "expense_total": f"{700 + month * 7:.2f}",
                    "balance": f"{300 + month * 3:.2f}",
                    "operations_count": 8 + month,
                }
            )
        return {
            "year": year,
            "year_start": f"{year}-01-01",
            "year_end": f"{year}-12-31",
            "income_total": "14400.00",
            "expense_total": "9600.00",
            "balance": "4800.00",
            "operations_count": 180,
            "months": months,
        }

    def highlights_payload(month: str, period: str = "month") -> dict:
        date_from = "2026-01-10" if period == "all_time" else f"{month}-01"
        date_to = "2026-06-16" if period == "all_time" else f"{month}-31"
        return {
            "period": period,
            "category_breakdown_kind": "expense",
            "date_from": date_from,
            "date_to": date_to,
            "month": month,
            "month_start": f"{month}-01",
            "month_end": f"{month}-31",
            "income_total": "1840.00",
            "expense_total": "1210.00",
            "balance": "630.00",
            "prev_income_total": "1700.00",
            "prev_expense_total": "1247.00",
            "prev_balance": "453.00",
            "prev_operations_count": 16,
            "operations_count": 18,
            "avg_daily_expense": "39.03",
            "max_expense_day_date": f"{month}-14",
            "max_expense_day_total": "250.00",
            "income_change_pct": 8.0,
            "expense_change_pct": -3.0,
            "balance_change_pct": 15.0,
            "operations_change_pct": 5.0,
            "category_breakdown": [
                {
                    "category_id": 1,
                    "category_name": "Еда",
                    "category_kind": "expense",
                    "total_amount": "540.00",
                    "total_expense": "540.00",
                    "share_pct": 44.6,
                    "operations_count": 6,
                    "change_pct": 12.0,
                },
                {
                    "category_id": 2,
                    "category_name": "Транспорт",
                    "category_kind": "expense",
                    "total_amount": "670.00",
                    "total_expense": "670.00",
                    "share_pct": 55.4,
                    "operations_count": 12,
                    "change_pct": -4.0,
                }
            ],
            "top_operations": [
                {"amount": "250.00", "operation_date": f"{month}-14", "kind": "expense", "note": "Крупная покупка"}
            ],
            "top_categories": [
                {
                    "category_id": 1,
                    "category_name": "Еда",
                    "category_kind": "expense",
                    "total_amount": "540.00",
                    "total_expense": "540.00",
                    "share_pct": 44.6,
                    "operations_count": 6,
                    "change_pct": 12.0,
                }
            ],
            "anomalies": [
                {"amount": "250.00", "operation_date": f"{month}-14", "category_name": "Еда", "ratio_to_median": 2.8, "note": "Аномалия"}
            ],
            "top_positions": [
                {"name": "Кофе", "shop_name": "Соседи", "max_unit_price": "12.50", "purchases_count": 4, "total_spent": "41.50", "avg_unit_price": "10.38"}
            ],
            "frequent_positions": [
                {"template_id": 11, "name": "Кофе зерновой", "shop_name": "Соседи", "purchases_count": 8, "quantity_total": "12.000", "amount_total": "84.60", "quantity_totals": {"pieces": "12", "rows_count": 8}, "amount_totals": {"BYN": "84.60"}},
                {"template_id": 12, "name": "Молоко", "shop_name": "Green", "purchases_count": 5, "quantity_total": "5.000", "amount_total": "20.00", "quantity_totals": {"pieces": "5", "rows_count": 5}, "amount_totals": {"BYN": "20.00"}},
            ],
            "price_increases": [
                {
                    "template_id": 11,
                    "name": "Кофе",
                    "shop_name": "Соседи",
                    "change_pct": 11.0,
                    "change_amount": "1.00",
                    "previous_avg_unit_price": "9.00",
                    "current_avg_unit_price": "10.00",
                    "previous_samples_count": 3,
                    "current_samples_count": 4,
                    "previous_purchases_count": 3,
                    "current_purchases_count": 4,
                    "timeline": [
                        {"date": f"{month}-05", "avg_unit_price": "9.50", "samples_count": 2},
                        {"date": f"{month}-18", "avg_unit_price": "10.00", "samples_count": 2},
                    ],
                }
            ],
            "top_discount_savings": [
                {
                    "name": "Капучино 0,2",
                    "shop_name": "Cofix",
                    "savings_total": "2.00",
                    "regular_total": "7.00",
                    "actual_total": "5.00",
                    "discount_pct": 28.57,
                    "quantity_total": "1.000",
                    "purchases_count": 1,
                    "template_id": 11,
                    "type_breakdown": [
                        {
                            "discount_type": "coupon",
                            "savings_total": "2.00",
                            "regular_total": "7.00",
                            "actual_total": "5.00",
                            "discount_pct": 28.57,
                            "purchases_count": 1,
                        }
                    ],
                    "timeline": [{"date": f"{month}-18", "discount_type": "coupon", "savings_total": "2.00", "purchases_count": 1}],
                }
            ],
        }


    def positions_payload(period: str, anchor: str = "2026-03-15") -> dict:
        if period == "year":
            labels = ["Янв", "Фев", "Мар", "Апр", "Май", "Июн", "Июл", "Авг", "Сен", "Окт", "Ноя", "Дек"]
            buckets = [
                {
                    "key": f"2026-{month:02d}",
                    "label": label,
                    "date_from": f"2026-{month:02d}-01",
                    "date_to": f"2026-{month:02d}-28",
                }
                for month, label in enumerate(labels, start=1)
            ]
            date_from, date_to = "2026-01-01", "2026-12-31"
        elif period == "day":
            buckets = [{"key": "2026-03-15", "label": "15.03", "date_from": "2026-03-15", "date_to": "2026-03-15"}]
            date_from = date_to = "2026-03-15"
        elif period == "week":
            anchor_date = date.fromisoformat(anchor)
            week_start = anchor_date - timedelta(days=anchor_date.weekday())
            week_days = [week_start + timedelta(days=offset) for offset in range(7)]
            buckets = [
                {"key": day.isoformat(), "label": day.strftime("%d.%m"), "date_from": day.isoformat(), "date_to": day.isoformat()}
                for day in week_days
            ]
            date_from, date_to = week_days[0].isoformat(), week_days[-1].isoformat()
        else:
            buckets = [
                {"key": f"2026-03-{day:02d}", "label": str(day), "date_from": f"2026-03-{day:02d}", "date_to": f"2026-03-{day:02d}"}
                for day in range(1, 32)
            ]
            date_from, date_to = "2026-03-01", "2026-03-31"

        def values(active_indexes: set[int], quantity: int, amount: str) -> list[dict]:
            return [
                {
                    "key": bucket["key"],
                    "purchases_count": 1 if index in active_indexes else 0,
                    "quantity_total": str(quantity if index in active_indexes else 0),
                    "quantity_totals": {"pieces": str(quantity if index in active_indexes else 0)},
                    "amount_totals": {"BYN": amount if index in active_indexes else "0.00"},
                    "amount_total": amount if index in active_indexes else "0.00",
                }
                for index, bucket in enumerate(buckets)
            ]

        first_active = {0, min(4, len(buckets) - 1)}
        second_active = {min(2, len(buckets) - 1)}
        return {
            "period": period,
            "anchor": anchor,
            "date_from": date_from,
            "date_to": date_to,
            "buckets": buckets,
            "summary": {"purchases_count": len(first_active) + len(second_active),
                        "quantity_totals": {"pieces": str(len(first_active) * 2 + len(second_active))},
                        "amount_totals": {"BYN": str(len(first_active) * 18 + len(second_active) * 4)}},
            "positions": [
                {
                    "template_id": 11,
                    "name": "Кофе зерновой",
                    "shop_name": "Соседи",
                    "purchases_count": len(first_active),
                    "quantity_total": str(len(first_active) * 2),
                    "quantity_totals": {"pieces": str(len(first_active) * 2)},
                    "amount_totals": {"BYN": str(len(first_active) * 18)},
                    "amount_total": str(len(first_active) * 18),
                    "buckets": values(first_active, 2, "18.00"),
                },
                {
                    "template_id": 12,
                    "name": "Молоко",
                    "shop_name": "Green",
                    "purchases_count": len(second_active),
                    "quantity_total": str(len(second_active)),
                    "quantity_totals": {"pieces": str(len(second_active))},
                    "amount_totals": {"BYN": str(len(second_active) * 4)},
                    "amount_total": str(len(second_active) * 4),
                    "buckets": values(second_active, 1, "4.00"),
                },
            ],
        }

    def handler(route, request):
        nonlocal operations_payload
        parsed = urlparse(request.url)
        path = parsed.path
        query = parse_qs(parsed.query)
        method = request.method.upper()

        if path == "/api/v1/auth/telegram" and method == "POST":
            return json_response(route, {"access_token": "e2e-token", "token_type": "bearer"})
        if path == "/api/v1/auth/public-config" and method == "GET":
            return json_response(route, {"telegram_bot_username": "FinanceWeaselBot", "browser_login_available": True})

        if path == "/api/v1/users/me" and method == "GET":
            return json_response(route, {"id": 1, "display_name": "Analytics User", "username": "analytics_user", "status": "approved", "is_admin": False})

        if path == "/api/v1/preferences":
            if method == "GET":
                return json_response(route, preferences)
            if method == "PUT":
                payload = json.loads(request.post_data or "{}")
                preferences["preferences_version"] = payload.get("preferences_version", preferences["preferences_version"])
                preferences["data"] = payload.get("data", preferences["data"])
                return json_response(route, preferences)

        if path == "/api/v1/operations/catalog-products" and method == "GET":
            return json_response(route, {"items": [], "total": 0, "page": 1, "page_size": 20})

        if path == "/api/v1/categories/groups" and method == "GET":
            return json_response(route, [])

        if path == "/api/v1/categories" and method == "GET":
            if "page" in query and "page_size" in query:
                return json_response(route, {"items": [], "total": 0, "page": 1, "page_size": 20})
            return json_response(route, [])

        if path == "/api/v1/dashboard/summary" and method == "GET":
            return json_response(
                route,
                {
                    "income_total": "0.00",
                    "expense_total": "0.00",
                    "balance": "0.00",
                    "debt_lend_outstanding": "25.00",
                    "debt_borrow_outstanding": "100.00",
                    "debt_net_position": "-75.00",
                },
            )

        if path == "/api/v1/dashboard/operations" and method == "GET":
            return json_response(route, operations_payload)

        if path == "/api/v1/dashboard/analytics" and method == "GET":
            return json_response(route, {"items": [], "total": 0, "page": 1, "page_size": 20})

        if path == "/api/v1/dashboard/analytics/calendar" and method == "GET":
            month = (query.get("month") or ["2026-03"])[0]
            return json_response(route, calendar_month_payload(month))

        if path == "/api/v1/dashboard/analytics/calendar/year" and method == "GET":
            year = int((query.get("year") or ["2026"])[0])
            return json_response(route, calendar_year_payload(year))

        if path == "/api/v1/dashboard/analytics/highlights" and method == "GET":
            month = (query.get("month") or ["2026-03"])[0]
            period = (query.get("period") or ["month"])[0]
            payload = highlights_payload(month, period)
            if period == "custom":
                payload["date_from"] = query["date_from"][0]
                payload["date_to"] = query["date_to"][0]
            return json_response(route, payload)


        if path == "/api/v1/dashboard/analytics/positions" and method == "GET":
            period = (query.get("period") or ["month"])[0]
            anchor = (query.get("anchor") or ["2026-03-15"])[0]
            return json_response(route, positions_payload(period, anchor))

        if path == "/api/v1/debts/cards" and method == "GET":
            return json_response(route, [])

        if path == "/api/v1/currency/rate-options":
            return json_response(route, {"currency": "USD", "base_currency": "BYN", "display_scale": 1,
                                         "providers": [], "bank_rates": [], "nbrb_rate": None})

        if path == "/api/v1/currency/overview" and method == "GET":
            selected_currency = (query.get("currency") or ["all"])[0]
            if selected_currency and selected_currency != "all":
                payload = dict(currency_overview)
                payload["positions"] = [item for item in currency_overview["positions"] if item["currency"] == selected_currency]
                payload["current_rates"] = [item for item in currency_overview["current_rates"] if item["currency"] == selected_currency]
                payload["tracked_currencies"] = ["USD", "EUR", "RUB"]
                payload["active_positions"] = len(payload["positions"])
                payload["total_book_value"] = payload["positions"][0]["book_value"] if payload["positions"] else "0.00"
                payload["total_current_value"] = payload["positions"][0]["current_value"] if payload["positions"] else "0.00"
                payload["total_result_value"] = payload["positions"][0]["result_value"] if payload["positions"] else "0.00"
                return json_response(route, payload)
            return json_response(route, currency_overview)

        if path == "/api/v1/currency/trades" and method == "GET":
            return json_response(route, {"items": [], "total": 0, "page": 1, "page_size": 20})

        if path == "/api/v1/currency/rates/history" and method == "GET":
            selected_currency = (query.get("currency") or ["USD"])[0]
            currency_history_queries.append(query)
            return json_response(route, currency_history.get(selected_currency, []))

        if path == "/api/v1/currency/bank-rates/history" and method == "GET":
            selected_currency = (query.get("currency") or ["EUR"])[0]
            bank_history_queries.append(query)
            return json_response(route, bank_currency_history.get(selected_currency, []))

        if path == "/api/v1/currency/bank-rates/history/fill/status" and method == "GET":
            if bank_history_fill_status_responses:
                return json_response(route, bank_history_fill_status_responses.pop(0))
            return json_response(route, None)

        if path == "/api/v1/currency/bank-rates/history/fill" and method == "POST":
            bank_history_fill_queries.append(query)
            if bank_history_fill_post_overrides:
                return json_response(route, bank_history_fill_post_overrides.pop(0), status=202)
            return json_response(route, {
                "id": 1,
                "status": "completed",
                "date_from": (query.get("date_from") or ["2025-03-29"])[0],
                "date_to": (query.get("date_to") or ["2026-03-28"])[0],
                "bank_codes": query.get("bank_code", []),
                "currencies": ["USD", "EUR", "RUB"],
                "processed_steps": 10,
                "total_steps": 10,
                "quotes_processed": 30,
                "error_count": 0,
                "progress": {},
            }, status=202)

        if path == "/api/v1/currency/rates/history/fill" and method == "POST":
            selected_currency = (query.get("currency") or ["USD"])[0]
            history_fill_calls.append(selected_currency)
            history_fill_queries.append(query)
            return json_response(route, currency_history.get(selected_currency, []), status=201)

        if path == "/api/v1/operations/money-flow" and method == "GET":
            money_flow_queries.append(query)
            return json_response(route, {
                "items": [
                    {
                        "id": "operation:1",
                        "source_kind": "operation",
                        "source_id": 1,
                        "flow_direction": "outflow",
                        "event_date": (query.get("date_from") or ["2026-03-01"])[0],
                        "amount": "80.00",
                        "original_amount": "80.00",
                        "currency": "BYN",
                        "base_currency": "BYN",
                        "fx_rate": "1.000000",
                        "title": "Еда",
                        "subtitle": "Обычная операция",
                        "category_id": int((query.get("category_id") or ["1"])[0]),
                        "category_name": "Еда",
                    }
                ],
                "total": 1,
                "page": 1,
                "page_size": 20,
            })

        if path == "/api/v1/operations/money-flow/summary" and method == "GET":
            return json_response(route, {
                "income_total": "0.00",
                "expense_total": "80.00",
                "balance": "-80.00",
                "total": 1,
            })

        if path == "/api/v1/operations" and method == "GET":
            if method == "GET":
                date_from = (query.get("date_from") or [""])[0]
                date_to = (query.get("date_to") or [""])[0]
                if date_from and date_to:
                    operations_payload = {
                        "items": [
                            {
                                "id": 1,
                                "kind": "expense",
                                "amount": "80.00",
                                "operation_date": date_from,
                                "category_id": None,
                                "note": "Операция из аналитики",
                            }
                        ],
                        "total": 1,
                        "page": 1,
                        "page_size": 20,
                    }
                return json_response(route, operations_payload)

        return json_response(route, {"detail": f"Unhandled mock route: {method} {path}"}, status=404)

    _set_mock_telegram(page)
    page.route("**/api/v1/**", handler)
    page.route("**/api/v1/currency/performance/history?*", lambda route: route.fulfill(json={"points": [], "date_from": "2026-01-01", "date_to": "2026-03-31"}))
    page._currency_history_fill_calls = history_fill_calls
    page._currency_history_fill_queries = history_fill_queries
    page._currency_history_queries = currency_history_queries
    page._bank_currency_history_queries = bank_history_queries
    page._bank_currency_history_fill_queries = bank_history_fill_queries
    page._bank_currency_history_fill_post_overrides = bank_history_fill_post_overrides
    page._bank_currency_history_fill_status_responses = bank_history_fill_status_responses
    page._analytics_money_flow_queries = money_flow_queries
    yield page


def _login_analytics(page):
    page.wait_for_function("() => Boolean(window.App?.getRuntimeModule?.('session'))")
    _restore_mock_telegram(page)
    page.evaluate("() => window.App.getRuntimeModule('session').refreshTelegramLoginUi?.()")
    page.wait_for_function("() => !document.getElementById('appShell').classList.contains('hidden') || (document.getElementById('telegramLoginBtn')?.offsetWidth > 0)")
    if page.locator("#telegramLoginBtn").is_visible():
        page.locator("#telegramLoginBtn").click()
    page.wait_for_selector("#appShell:not(.hidden)")



def _open_context_report(page, report):
    section, attr, view = {
        "positions": ("item_catalog", "item-catalog-view", "purchases"),
        "commerce": ("item_catalog", "item-catalog-view", "discounts"),
        "currency": ("currency", "currency-view", "rates"),
    }[report]
    page.evaluate("section => window.App.getRuntimeModule('navigation').switchSection(section)", section)
    page.locator(f"button[data-{attr}='{view}']").click()
    if report == "currency" and not page.locator("#currencyChartDetails").evaluate("node => node.open"):
        page.locator("#currencyChartDetails summary").click()


def _open_mobile_analytics(page, static_server_url: str):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{static_server_url}/static/index.html")
    _login_analytics(page)
    page.click("#mobileNavToggleBtn")
    page.click("button[data-section='analytics']")
    page.wait_for_selector("#analyticsSection:not(.hidden)")


def _open_desktop_app(page, static_server_url: str):
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(f"{static_server_url}/static/index.html")
    _login_analytics(page)


@pytest.mark.e2e
def test_structure_donut_defaults_to_period_total_in_center(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_mobile_analytics(page, static_server_url)
    page.locator("button[data-analytics-tab='structure']").click()
    page.wait_for_selector("#analyticsStructurePanel:not(.hidden)")

    page.wait_for_selector("#analyticsCategoryBreakdownChartValue")
    expect(page.locator("#analyticsCategoryBreakdownChartTitle")).to_have_text("Итог периода")
    expect(page.locator("#analyticsCategoryBreakdownChartValue")).to_contain_text("1\u00a0210,00")


@pytest.mark.e2e
@pytest.mark.parametrize("width,paid", [(320, "21.60"), (390, "21.60"), (1440, "21.60"), (390, "0.00")])
def test_shared_receipt_personal_breakdown(page_with_analytics_api_mock, static_server_url, width, paid):
    page = page_with_analytics_api_mock

    def shared_receipt(route):
        kind = parse_qs(urlparse(route.request.url).query).get("category_kind", ["expense"])[0]
        route.fulfill(json={
            "date_from": "2026-12-14", "date_to": "2026-12-14", "category_breakdown_kind": kind,
            "expense_total": paid, "cashflow_expense_total": paid, "personal_expense_total": "6.46",
            "category_breakdown": [{
                "category_id": 5, "category_kind": "expense", "category_name": "Мясные изделия",
                "total_amount": "6.46", "share_pct": 100, "operations_count": 1,
            }],
        })

    page.route("**/api/v1/dashboard/analytics/highlights?*", shared_receipt)
    if width < 640:
        _open_mobile_analytics(page, static_server_url)
        page.set_viewport_size({"width": width, "height": 844})
        page.locator("button[data-analytics-tab='structure']").click()
        target = "analytics"
    else:
        _open_desktop_app(page, static_server_url)
        target = "dashboard"
    chart = f"#{target}CategoryBreakdownChart"
    expect(page.locator(chart + "Title")).to_have_text("Личные расходы")
    expect(page.locator(chart + "Title")).to_be_visible()
    expect(page.locator(chart + "Value")).to_be_visible()
    assert page.locator(chart + "Title").evaluate("node => node.scrollHeight <= node.clientHeight + 1")
    expect(page.locator(chart + "Value")).to_contain_text("6,46")
    expect(page.locator(f"#{target}CategoryBreakdownList")).to_contain_text("Мясные изделия")
    page.locator(f"button[data-{target}-category-kind='all']").click()
    expect(page.locator(chart + "Meta")).to_contain_text("Расход 6,46")
    expect(page.locator(chart + "Meta")).not_to_contain_text("21,60")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


@pytest.mark.e2e
def test_desktop_breakdown_lists_match_chart_height(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_desktop_app(page, static_server_url)
    page.wait_for_selector("#dashboardStructurePanel .analytics-category-breakdown-chart-card")
    page.wait_for_selector("#dashboardCategoryBreakdownList .analytics-insight-item")
    dashboard_geometry = page.evaluate(
        """
        () => {
          const chart = document.querySelector('#dashboardStructurePanel .analytics-category-breakdown-chart-card')?.getBoundingClientRect();
          const list = document.querySelector('#dashboardCategoryBreakdownList')?.getBoundingClientRect();
          return chart && list ? { chartHeight: chart.height, listHeight: list.height } : null;
        }
        """
    )
    assert dashboard_geometry is not None
    assert abs(dashboard_geometry["chartHeight"] - dashboard_geometry["listHeight"]) <= 1

    page.evaluate(
        """
        async () => {
          window.App.state.activeSection = 'analytics';
          window.App.state.analyticsTab = 'structure';
          document.getElementById('dashboardSection')?.classList.add('hidden');
          document.getElementById('analyticsSection')?.classList.remove('hidden');
          window.App.getRuntimeModule('analytics')?.applyAnalyticsTabUi?.();
          await window.App.getRuntimeModule('analytics')?.loadAnalyticsSection?.({ force: true });
        }
        """
    )
    page.wait_for_selector("#analyticsStructurePanel:not(.hidden)")
    page.wait_for_selector("#analyticsCategoryBreakdownList .analytics-insight-item")
    analytics_geometry = page.evaluate(
        """
        () => {
          const chart = document.querySelector('#analyticsStructurePanel .analytics-category-breakdown-chart-card')?.getBoundingClientRect();
          const donut = document.querySelector('#analyticsStructurePanel .analytics-category-donut')?.getBoundingClientRect();
          const list = document.querySelector('#analyticsCategoryBreakdownList')?.getBoundingClientRect();
          return chart && donut && list ? {
            chartHeight: chart.height,
            listHeight: list.height,
            chartTop: chart.top,
            chartBottom: chart.bottom,
            donutTop: donut.top,
            donutBottom: donut.bottom,
          } : null;
        }
        """
    )
    assert analytics_geometry is not None
    assert abs(analytics_geometry["chartHeight"] - analytics_geometry["listHeight"]) <= 1
    assert analytics_geometry["donutTop"] >= analytics_geometry["chartTop"] - 1
    assert analytics_geometry["donutBottom"] <= analytics_geometry["chartBottom"] + 1
    page.locator("#analyticsCategoryBreakdownList .analytics-insight-item").first.hover()
    page.wait_for_selector("#analyticsCategoryBreakdownSvg .analytics-category-slice.is-active")
    hover_geometry = page.evaluate(
        """
        () => {
          const card = document.querySelector('#analyticsStructurePanel .analytics-category-breakdown-chart-card')?.getBoundingClientRect();
          const svg = document.getElementById('analyticsCategoryBreakdownSvg');
          const slice = svg?.querySelector('.analytics-category-slice.is-active');
          const svgRect = svg?.getBoundingClientRect();
          const sliceRect = slice?.getBoundingClientRect();
          return card && svg && svgRect && sliceRect ? {
            cardLeft: card.left,
            cardRight: card.right,
            sliceLeft: sliceRect.left,
            sliceRight: sliceRect.right,
            svgOverflow: getComputedStyle(svg).overflow,
          } : null;
        }
        """
    )
    assert hover_geometry is not None
    assert hover_geometry["svgOverflow"] == "visible"
    assert hover_geometry["sliceLeft"] >= hover_geometry["cardLeft"] - 1
    assert hover_geometry["sliceRight"] <= hover_geometry["cardRight"] + 1
    page.screenshot(path="/tmp/finasist-structure-donut-desktop.png", full_page=True)


@pytest.mark.e2e
def test_dashboard_position_ranking_routes_to_operations_and_full_analytics(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_desktop_app(page, static_server_url)
    page.evaluate("() => window.App.actions.switchSection('dashboard')")
    page.wait_for_selector("#dashboardPositionsRanking .analytics-position-ranking-row")
    expect(page.locator("#dashboardPositionsRanking .analytics-position-ranking-row")).to_have_count(2)
    expect(page.locator("#dashboardPositionsRanking")).to_contain_text("Кофе зерновой")
    expect(page.locator("#dashboardPositionsRanking")).to_contain_text("8 пок.")
    expect(page.locator("#dashboardPositionsRanking")).to_contain_text("84,60\u00a0\ue901")
    ranking_currency_font = page.locator("#dashboardPositionsRanking .analytics-position-ranking-copy small").first.evaluate(
        "node => getComputedStyle(node).fontFamily"
    )
    assert "nbrb" in ranking_currency_font
    assert page.evaluate("() => document.fonts.check('10px nbrb', '\ue901')") is True
    expect(page.locator("#dashboardDebtLendKpi strong")).to_have_class("amount-income")
    expect(page.locator("#dashboardDebtBorrowKpi strong")).to_have_class("amount-expense")
    expect(page.locator("#dashboardDebtNetKpi strong")).to_have_class("amount-expense")
    page.screenshot(path="/tmp/finasist-dashboard-ranking.png", full_page=True)

    page.locator("#dashboardPositionsRanking .analytics-position-ranking-row").first.click()
    page.wait_for_selector("#operationsSection:not(.hidden)")
    assert page.evaluate("() => window.App.state.operationsItemTemplateFilterId") == 11
    assert page.evaluate("() => window.App.state.period") == "custom"

    _open_desktop_app(page, static_server_url)
    page.evaluate("() => window.App.actions.switchSection('dashboard')")
    page.wait_for_selector("#dashboardPositionsRanking .analytics-position-ranking-row")
    page.locator("#openPositionsAnalyticsBtn").click()
    page.wait_for_selector("#analyticsPositionsPanel:not(.hidden)")
    assert page.evaluate("() => window.App.state.itemCatalogView") == "purchases"


@pytest.mark.e2e
def test_mobile_analytics_structure_excludes_price_and_discount_insights(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_mobile_analytics(page, static_server_url)
    page.locator("button[data-analytics-tab='structure']").click()
    page.wait_for_selector("#analyticsStructurePanel:not(.hidden)")
    assert page.locator("#analyticsStructurePanel .analytics-price-insight-block").count() == 0
    expect(page.locator("#analyticsViewTabs button")).to_have_count(2)


@pytest.mark.e2e
def test_mobile_analytics_tabs_stay_above_period_controls(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_mobile_analytics(page, static_server_url)
    page.locator("button[data-analytics-tab='structure']").click()
    page.wait_for_selector("#analyticsStructurePanel:not(.hidden)")
    page.wait_for_selector("#analyticsGlobalScopePanel:not(.hidden)")

    geometry = page.evaluate(
        """
        () => {
          const tabs = document.querySelector('#analyticsViewTabs')?.getBoundingClientRect();
          const scope = document.querySelector('#analyticsGlobalScopePanel:not(.hidden)')?.getBoundingClientRect();
          if (!tabs || !scope) {
            return null;
          }
          return {
            tabsTop: tabs.top,
            tabsBottom: tabs.bottom,
            scopeTop: scope.top,
          };
        }
        """
    )

    assert geometry is not None
    assert geometry["scopeTop"] >= geometry["tabsBottom"] - 1


@pytest.mark.e2e
def test_mobile_analytics_global_period_popover_changes_period(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_mobile_analytics(page, static_server_url)
    page.locator("button[data-analytics-tab='structure']").click()
    page.wait_for_selector("#analyticsStructurePanel:not(.hidden)")
    page.wait_for_selector("#analyticsGlobalScopePanel:not(.hidden)")
    page.locator("#analyticsGlobalPeriodTrigger").click()
    page.wait_for_selector("#analyticsGlobalPeriodPopover:not(.hidden)")
    page.locator("#analyticsGlobalPeriodPopover [data-analytics-period-choice='week']").click()
    page.wait_for_function("() => window.App.state.analyticsGlobalPeriod === 'week'")

    assert page.evaluate("() => window.App.state.analyticsGlobalPeriod") == "week"
    assert page.evaluate("() => window.App.state.analyticsGlobalDateFrom") == ""
    assert page.evaluate("() => window.App.state.analyticsGlobalDateTo") == ""


@pytest.mark.e2e
def test_mobile_analytics_structure_all_time_period_loads_without_error(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_mobile_analytics(page, static_server_url)
    page.locator("button[data-analytics-tab='structure']").click()
    page.wait_for_selector("#analyticsStructurePanel:not(.hidden)")
    page.locator("#analyticsGlobalPeriodTrigger").click()
    page.wait_for_selector("#analyticsGlobalPeriodPopover:not(.hidden)")
    page.locator("#analyticsGlobalPeriodPopover [data-analytics-period-choice='all_time']").click()
    page.wait_for_function("() => window.App.state.analyticsGlobalPeriod === 'all_time'")

    expect(page.locator("#analyticsGlobalPeriodControlLabel")).to_have_text("10.01.2026 - 16.06.2026")
    expect(page.locator("#analyticsCategoryBreakdownList .analytics-insight-item")).to_have_count(2)
    expect(page.locator(".toast, .status-error")).to_have_count(0)


@pytest.mark.e2e
def test_mobile_structure_period_arrows_update_visible_label(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_mobile_analytics(page, static_server_url)
    page.locator("button[data-analytics-tab='structure']").click()
    page.wait_for_selector("#analyticsStructurePanel:not(.hidden)")
    expect(page.locator("#analyticsGlobalPeriodControlLabel")).to_have_text("01.03.2026 - 31.03.2026")

    page.locator("button[data-analytics-period-step='-1']").click()
    page.wait_for_function("() => window.App.state.analyticsGlobalPeriod === 'custom'")

    current_month_start = date.today().replace(day=1)
    previous_month_end = current_month_start - timedelta(days=1)
    previous_month_start = previous_month_end.replace(day=1)
    expected_range = f"{previous_month_start:%d.%m.%Y} - {previous_month_end:%d.%m.%Y}"
    expect(page.locator("#analyticsGlobalPeriodControlLabel")).to_have_text(expected_range)


@pytest.mark.e2e
def test_mobile_position_analytics_renders_matrix_and_drills_into_operations(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_mobile_analytics(page, static_server_url)
    _open_context_report(page, "positions")
    page.wait_for_selector("#analyticsPositionsPanel:not(.hidden)")
    page.wait_for_selector("#analyticsPositionsMatrixBody .analytics-position-cell.has-value")

    expect(page.locator("#analyticsPositionsSummary .analytics-position-kpi")).to_have_count(5)
    expect(page.locator("#analyticsPositionsSummary")).to_contain_text("Позиций")
    expect(page.locator("#analyticsPositionsMobileFocus")).to_contain_text("Кофе зерновой")
    page.locator("button[data-analytics-positions-metric='pieces']").click()
    expect(page.locator("#analyticsPositionsMobileFocus .analytics-positions-focus-head")).to_contain_text("4")

    page.locator("#analyticsPositionsPeriodTrigger").click()
    page.wait_for_selector("#analyticsPositionsPeriodPopover:not(.hidden)")
    page.locator("button[data-analytics-positions-period-choice='week']").click()
    page.wait_for_function("() => window.App.state.analyticsPositionsPeriod === 'week'")
    expect(page.locator("#analyticsPositionsRangeLabel")).not_to_have_text("Нет периода")
    expect(page.locator("#analyticsPositionsMobileFocus .analytics-position-focus-bar")).to_have_count(7)

    control_geometry = page.evaluate(
        """
        () => {
          const previous = document.getElementById('analyticsPositionsPrevBtn')?.getBoundingClientRect();
          const current = document.getElementById('analyticsPositionsPeriodTrigger')?.getBoundingClientRect();
          const next = document.getElementById('analyticsPositionsNextBtn')?.getBoundingClientRect();
          return previous && current && next ? {
            previousWidth: previous.width,
            currentWidth: current.width,
            nextWidth: next.width,
            previousHeight: previous.height,
            nextHeight: next.height,
          } : null;
        }
        """
    )
    assert control_geometry is not None
    assert abs(control_geometry["previousWidth"] - control_geometry["nextWidth"]) <= 1
    assert abs(control_geometry["previousHeight"] - control_geometry["nextHeight"]) <= 1
    assert control_geometry["currentWidth"] > control_geometry["previousWidth"]

    expect(page.locator("#analyticsPositionsRanking .analytics-position-ranking-row")).to_have_count(2)
    expect(page.locator("#analyticsPositionsRankingTitle")).to_have_text("Больше всего: шт. товара")
    page.locator("#analyticsPositionsSortBtn").click()
    expect(page.locator("#analyticsPositionsRankingTitle")).to_have_text("Меньше всего: шт. товара")
    expect(page.locator("#analyticsPositionsRanking .analytics-position-ranking-row").first).to_contain_text("Молоко")
    page.locator("#analyticsPositionsSortBtn").click()
    expect(page.locator("#analyticsPositionsRankingTitle")).to_have_text("Больше всего: шт. товара")

    anchor_before_shift = date.fromisoformat(page.evaluate("() => window.App.state.analyticsPositionsAnchor"))
    page.locator("#analyticsPositionsPrevBtn").click()
    page.wait_for_function(
        "anchor => window.App.state.analyticsPositionsAnchor !== anchor",
        arg=anchor_before_shift.isoformat(),
    )
    anchor_after_shift = date.fromisoformat(page.evaluate("() => window.App.state.analyticsPositionsAnchor"))
    assert (anchor_before_shift - anchor_after_shift).days == 7

    geometry = page.evaluate(
        """
        () => {
          const panel = document.getElementById('analyticsPositionsPanel');
          const matrix = document.getElementById('analyticsPositionsMatrixWrap');
          const body = document.documentElement;
          if (!panel || !matrix) return null;
          const panelRect = panel.getBoundingClientRect();
          return {
            viewportWidth: window.innerWidth,
            panelLeft: panelRect.left,
            panelRight: panelRect.right,
            bodyClientWidth: body.clientWidth,
            bodyScrollWidth: body.scrollWidth,
            matrixClientWidth: matrix.clientWidth,
            matrixScrollWidth: matrix.scrollWidth,
          };
        }
        """
    )
    assert geometry is not None
    assert geometry["panelLeft"] >= -1
    assert geometry["panelRight"] <= geometry["viewportWidth"] + 1
    assert geometry["bodyScrollWidth"] <= geometry["bodyClientWidth"] + 1
    assert geometry["matrixScrollWidth"] > geometry["matrixClientWidth"]
    page.screenshot(path="/tmp/finasist-positions-mobile.png", full_page=True)

    page.locator("#analyticsPositionsMatrixBody .analytics-position-cell.has-value").first.click()
    page.wait_for_selector("#operationsSection:not(.hidden)")
    state = page.evaluate(
        """
        () => ({
          period: window.App.state.period,
          kind: window.App.state.filterKind,
          templateId: window.App.state.operationsItemTemplateFilterId,
          templateName: window.App.state.operationsItemTemplateFilterName,
        })
        """
    )
    assert state == {
        "period": "custom",
        "kind": "expense",
        "templateId": 11,
        "templateName": "Кофе зерновой",
    }
    expect(page.locator("#operationsKindFilterChip")).to_be_hidden()
    expect(page.locator('#kindFilters [data-kind="expense"]')).to_have_class(re.compile(r"\bactive\b"))
    assert page.evaluate("() => window.scrollY") <= 1
    expect(page.locator("#operationsItemTemplateFilterChip > strong")).to_have_text("Кофе зерновой")
    page.screenshot(path="/tmp/finasist-operations-filters-back-mobile.png", full_page=False)
    page.locator('#kindFilters [data-kind=""]').click()
    expect(page.locator("#operationsKindFilterChip")).to_be_hidden()
    expect(page.locator("#operationsItemTemplateFilterChip")).to_be_visible()
    expect(page.locator("#sectionBackBtn")).to_be_visible()
    expect(page.locator("#sectionBackBtn")).to_have_attribute("aria-label", "Назад к Покупкам")
    page.locator("#sectionBackBtn").click()
    page.wait_for_selector("#analyticsPositionsPanel:not(.hidden)")
    expect(page.locator("button[data-item-catalog-view='purchases']")).to_have_class(re.compile(r"\bactive\b"))


@pytest.mark.e2e
def test_mobile_prices_and_discounts_tab_renders_rankings_and_restores_context(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_mobile_analytics(page, static_server_url)
    _open_context_report(page, "commerce")
    page.wait_for_selector("#analyticsCommercePanel:not(.hidden)")

    expect(page.locator("#analyticsCommerceRankingTitle")).to_have_text("Лучшие скидки")
    page.locator("button[data-analytics-commerce-discount-type='coupon']").click()
    expect(page.locator("#analyticsCommerceRanking")).to_contain_text("Капучино 0,2")
    expect(page.locator("#analyticsCommerceSummary")).to_contain_text("2,00")
    page.screenshot(path="/tmp/finasist-commerce-mobile.png", full_page=True)

    page.locator("#analyticsCommerceFocus .analytics-commerce-timeline-bar").click()
    page.wait_for_selector("#operationsSection:not(.hidden)")
    expect(page.locator("#sectionBackBtn")).to_have_attribute("aria-label", "Назад к Скидкам")
    page.locator("#sectionBackBtn").click()
    page.wait_for_selector("#analyticsCommercePanel:not(.hidden)")
    expect(page.locator("button[data-analytics-commerce-mode='discounts']")).to_have_class(re.compile(r"\bactive\b"))


@pytest.mark.e2e
@pytest.mark.parametrize(("width", "height"), [(320, 720), (390, 844), (768, 900), (1440, 900)])
def test_prices_discounts_tab_has_no_page_overflow(
    page_with_analytics_api_mock,
    static_server_url: str,
    width: int,
    height: int,
):
    page = page_with_analytics_api_mock
    if width < 900:
        _open_mobile_analytics(page, static_server_url)
        page.set_viewport_size({"width": width, "height": height})
    else:
        _open_desktop_app(page, static_server_url)
        page.evaluate("() => window.App.actions.switchSection('analytics')")
        page.wait_for_selector("#analyticsSection:not(.hidden)")

    _open_context_report(page, "commerce")
    page.wait_for_selector("#analyticsCommercePanel:not(.hidden)")
    geometry = page.evaluate(
        """
        () => {
          const panel = document.getElementById('analyticsCommercePanel')?.getBoundingClientRect();
          const tabs = document.getElementById('itemCatalogViewTabs')?.getBoundingClientRect();
          const body = document.documentElement;
          return panel && tabs ? {
            viewportWidth: window.innerWidth,
            panelLeft: panel.left,
            panelRight: panel.right,
            tabsLeft: tabs.left,
            tabsRight: tabs.right,
            bodyClientWidth: body.clientWidth,
            bodyScrollWidth: body.scrollWidth,
          } : null;
        }
        """
    )
    assert geometry is not None
    assert geometry["panelLeft"] >= -1
    assert geometry["panelRight"] <= geometry["viewportWidth"] + 1
    assert geometry["tabsLeft"] >= -1
    assert geometry["tabsRight"] <= geometry["viewportWidth"] + 1
    assert geometry["bodyScrollWidth"] <= geometry["bodyClientWidth"] + 1
    if width == 1440:
        page.screenshot(path="/tmp/finasist-commerce-desktop.png", full_page=True)


@pytest.mark.e2e
def test_desktop_position_analytics_keeps_sticky_columns_inside_panel(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_desktop_app(page, static_server_url)
    page.evaluate(
        """
        async () => {
          window.App.state.itemCatalogView = 'purchases';
          await window.App.actions.switchSection('item_catalog');
          await window.App.actions.loadAnalyticsPositions({ force: true });
        }
        """
    )
    page.wait_for_selector("#analyticsPositionsPanel:not(.hidden)")
    page.wait_for_selector("#analyticsPositionsMatrixBody .analytics-position-cell.has-value")

    geometry = page.evaluate(
        """
        () => {
          const panel = document.getElementById('analyticsPositionsPanel');
          const matrix = document.getElementById('analyticsPositionsMatrixWrap');
          const stickyName = matrix?.querySelector('.analytics-position-sticky-name');
          const stickyTotal = matrix?.querySelector('.analytics-position-sticky-total');
          if (!panel || !matrix || !stickyName || !stickyTotal) return null;
          matrix.scrollLeft = matrix.scrollWidth;
          const panelRect = panel.getBoundingClientRect();
          const matrixRect = matrix.getBoundingClientRect();
          const nameRect = stickyName.getBoundingClientRect();
          const totalRect = stickyTotal.getBoundingClientRect();
          return {
            panelLeft: panelRect.left,
            panelRight: panelRect.right,
            matrixLeft: matrixRect.left,
            matrixRight: matrixRect.right,
            nameLeft: nameRect.left,
            totalRight: totalRect.right,
            bodyClientWidth: document.documentElement.clientWidth,
            bodyScrollWidth: document.documentElement.scrollWidth,
          };
        }
        """
    )
    assert geometry is not None
    assert geometry["matrixLeft"] >= geometry["panelLeft"] - 1
    assert geometry["matrixRight"] <= geometry["panelRight"] + 1
    assert geometry["nameLeft"] >= geometry["matrixLeft"] - 1
    assert geometry["totalRight"] <= geometry["matrixRight"] + 1
    assert geometry["bodyScrollWidth"] <= geometry["bodyClientWidth"] + 1
    page.screenshot(path="/tmp/finasist-positions-desktop.png", full_page=True)


@pytest.mark.e2e
@pytest.mark.parametrize(("width", "height"), [(320, 720), (768, 900)])
def test_position_analytics_has_no_page_overflow_at_boundary_widths(
    page_with_analytics_api_mock,
    static_server_url: str,
    width: int,
    height: int,
):
    page = page_with_analytics_api_mock

    _open_mobile_analytics(page, static_server_url)
    page.evaluate("() => window.App.core.closeMobileNav()")
    page.set_viewport_size({"width": width, "height": height})
    page.wait_for_timeout(250)
    _open_context_report(page, "positions")
    page.wait_for_selector("#analyticsPositionsPanel:not(.hidden)")
    page.wait_for_selector("#analyticsPositionsMatrixBody .analytics-position-cell.has-value")

    geometry = page.evaluate(
        """
        () => {
          const panel = document.getElementById('analyticsPositionsPanel');
          const periodLabel = document.getElementById('analyticsPositionsPeriodControlLabel');
          const rect = panel?.getBoundingClientRect();
          return rect ? {
            left: rect.left,
            right: rect.right,
            viewportWidth: window.innerWidth,
            bodyClientWidth: document.documentElement.clientWidth,
            bodyScrollWidth: document.documentElement.scrollWidth,
            periodLabelClientWidth: periodLabel?.clientWidth || 0,
            periodLabelScrollWidth: periodLabel?.scrollWidth || 0,
          } : null;
        }
        """
    )
    assert geometry is not None
    assert geometry["left"] >= -1
    assert geometry["right"] <= geometry["viewportWidth"] + 1
    assert geometry["bodyScrollWidth"] <= geometry["bodyClientWidth"] + 1
    assert geometry["periodLabelScrollWidth"] <= geometry["periodLabelClientWidth"] + 1
    page.screenshot(path=f"/tmp/finasist-positions-{width}.png", full_page=True)


@pytest.mark.e2e
def test_opening_analytics_calendar_does_not_fail_when_other_tabs_endpoints_are_unavailable(page, static_server_url: str):
    preferences = {
        "preferences_version": 1,
        "data": {
            "dashboard": {"period": "day", "custom_date_from": "", "custom_date_to": ""},
            "operations": {"filters": {"kind": "", "q": ""}},
            "analytics": {
                "tab": "calendar",
                "calendar_view": "month",
                "month_anchor": "2026-03",
                "summary_period": "month",
                "period": "month",
                "granularity": "day",
            },
            "ui": {"active_section": "dashboard", "timezone": "Europe/Moscow"},
        },
    }

    def json_response(route, payload: dict | list, status: int = 200):
        route.fulfill(status=status, content_type="application/json", body=json.dumps(payload, ensure_ascii=False))

    def handler(route, request):
        parsed = urlparse(request.url)
        path = parsed.path
        method = request.method.upper()

        if path == "/api/v1/auth/telegram" and method == "POST":
            return json_response(route, {"access_token": "e2e-token", "token_type": "bearer"})
        if path == "/api/v1/users/me" and method == "GET":
            return json_response(route, {"id": 1, "display_name": "Analytics User", "username": "analytics_user", "status": "approved", "is_admin": False})
        if path == "/api/v1/preferences":
            if method == "GET":
                return json_response(route, preferences)
            if method == "PUT":
                return json_response(route, preferences)
        if path == "/api/v1/categories/groups" and method == "GET":
            return json_response(route, [])
        if path == "/api/v1/categories" and method == "GET":
            return json_response(route, [])
        if path == "/api/v1/dashboard/summary" and method == "GET":
            return json_response(route, {"income_total": "0.00", "expense_total": "0.00", "balance": "0.00"})
        if path == "/api/v1/dashboard/operations" and method == "GET":
            return json_response(route, {"items": [], "total": 0, "page": 1, "page_size": 20})
        if path == "/api/v1/debts/cards" and method == "GET":
            return json_response(route, [])
        if path == "/api/v1/operations" and method == "GET":
            return json_response(route, {"items": [], "total": 0, "page": 1, "page_size": 20})
        if path == "/api/v1/dashboard/analytics/calendar" and method == "GET":
            return json_response(
                route,
                {
                    "month": "2026-03",
                    "month_start": "2026-03-01",
                    "month_end": "2026-03-31",
                    "income_total": "100.00",
                    "expense_total": "50.00",
                    "balance": "50.00",
                    "operations_count": 2,
                    "weeks": [],
                },
            )
        if path == "/api/v1/dashboard/analytics/highlights" and method == "GET":
            return json_response(route, {"detail": "highlights unavailable"}, status=503)
        return json_response(route, {"detail": f"Unhandled mock route: {method} {path}"}, status=404)

    _set_mock_telegram(page)
    page.route("**/api/v1/**", handler)
    page.route("**/api/v1/currency/performance/history?*", lambda route: route.fulfill(json={"points": [], "date_from": "2026-01-01", "date_to": "2026-03-31"}))
    page.goto(f"{static_server_url}/static/index.html")
    _restore_mock_telegram(page)
    page.evaluate("() => window.App.getRuntimeModule('session')?.refreshTelegramLoginUi?.()")
    try:
        page.locator("#telegramLoginBtn").wait_for(state="visible", timeout=1200)
        page.click("#telegramLoginBtn")
        page.wait_for_selector("#appShell:not(.hidden)")
    except Exception:
        page.evaluate(
            """
            () => window.App.getRuntimeModule('session')?.tryAutoTelegramLogin?.().catch(() => null)
            """
        )
        page.wait_for_selector("#appShell:not(.hidden)")
    page.click("button[data-section='analytics']")
    page.wait_for_selector("#analyticsSection:not(.hidden)")
    page.wait_for_selector("#analyticsCalendarPanel:not(.hidden)")
    page.wait_for_timeout(150)

    assert page.locator(".toast-text:has-text('Не удалось открыть раздел «Аналитика»')").count() == 0
    assert page.locator("#analyticsMonthLabel").text_content().strip() != ""


@pytest.mark.e2e
def test_mobile_analytics_calendar_scroll_wrap_reaches_last_columns(static_server_url: str, page_with_analytics_api_mock):
    page = page_with_analytics_api_mock
    _open_mobile_analytics(page, static_server_url)

    page.click("button[data-analytics-tab='calendar']")
    page.wait_for_selector("#analyticsCalendarPanel:not(.hidden)")
    page.wait_for_selector("#analyticsCalendarBody .analytics-day-btn")

    geometry = page.evaluate(
        """
        () => {
          const wrap = document.querySelector('.analytics-calendar-scroll-wrap');
          const lastHeader = document.querySelector('#analyticsMonthGridWrap th:last-child');
          if (!wrap || !lastHeader) {
            return null;
          }
          wrap.scrollLeft = wrap.scrollWidth;
          const wrapRect = wrap.getBoundingClientRect();
          const headerRect = lastHeader.getBoundingClientRect();
          return {
            clientWidth: wrap.clientWidth,
            scrollWidth: wrap.scrollWidth,
            scrollLeft: wrap.scrollLeft,
            wrapRight: wrapRect.right,
            headerRight: headerRect.right,
          };
        }
        """
    )

    assert geometry is not None
    assert geometry["scrollWidth"] > geometry["clientWidth"]
    assert geometry["scrollLeft"] > 0
    assert geometry["headerRight"] <= geometry["wrapRight"] + 2


@pytest.mark.e2e
def test_analytics_calendar_highlights_current_day_and_month(static_server_url: str, page_with_analytics_api_mock):
    page = page_with_analytics_api_mock
    page.add_init_script(
        """
        (() => {
          const RealDate = Date;
          const fixedNow = new RealDate("2026-03-08T12:00:00");
          class MockDate extends RealDate {
            constructor(...args) {
              super(...(args.length ? args : [fixedNow.getTime()]));
            }
            static now() {
              return fixedNow.getTime();
            }
            static parse(value) {
              return RealDate.parse(value);
            }
            static UTC(...args) {
              return RealDate.UTC(...args);
            }
          }
          window.Date = MockDate;
        })();
        """
    )
    _open_mobile_analytics(page, static_server_url)

    page.click("button[data-analytics-tab='calendar']")
    page.wait_for_selector("#analyticsCalendarPanel:not(.hidden)")
    page.wait_for_selector(".analytics-day-cell-today button[data-analytics-date='2026-03-08']")

    page.click("button[data-analytics-calendar-view='year']")
    page.wait_for_selector("#analyticsYearGridWrap:not(.hidden)")
    page.wait_for_selector(".analytics-year-quarter[data-analytics-quarter='1']")
    assert page.locator(".analytics-year-quarter").count() == 4
    page.wait_for_selector(".analytics-year-card-current[data-analytics-month-anchor='2026-03']")


@pytest.mark.e2e
def test_analytics_calendar_month_picker_sizes_to_content(static_server_url: str, page_with_analytics_api_mock):
    page = page_with_analytics_api_mock
    _open_mobile_analytics(page, static_server_url)

    page.click("button[data-analytics-tab='calendar']")
    page.wait_for_selector("#analyticsCalendarPanel:not(.hidden)")
    page.click("#analyticsGridMonthTrigger")
    page.wait_for_selector("#analyticsGridMonthPopover:not(.hidden)")

    geometry = page.evaluate(
        """
        () => {
          const popover = document.getElementById('analyticsGridMonthPopover');
          const rect = popover.getBoundingClientRect();
          return {
            width: rect.width,
            right: rect.right,
            clientWidth: popover.clientWidth,
            scrollWidth: popover.scrollWidth,
            viewportWidth: window.innerWidth,
          };
        }
        """
    )

    assert geometry["width"] < 300, geometry
    assert geometry["right"] <= geometry["viewportWidth"] + 1
    assert geometry["scrollWidth"] <= geometry["clientWidth"]


@pytest.mark.e2e
def test_mobile_analytics_year_view_card_opens_month_view(static_server_url: str, page_with_analytics_api_mock):
    page = page_with_analytics_api_mock
    _open_mobile_analytics(page, static_server_url)

    page.click("button[data-analytics-tab='calendar']")
    page.wait_for_selector("#analyticsCalendarPanel:not(.hidden)")
    page.click("button[data-analytics-calendar-view='year']")
    page.wait_for_selector("#analyticsYearGridWrap:not(.hidden)")
    page.wait_for_selector(".analytics-year-quarter")
    page.wait_for_selector("#analyticsYearGrid .analytics-year-card")
    page.click("#analyticsYearGrid .analytics-year-card")
    page.wait_for_selector("#analyticsMonthGridWrap:not(.hidden)")

    state = page.evaluate(
        """
        () => ({
          view: window.App.state.analyticsCalendarView,
          monthAnchor: window.App.state.analyticsMonthAnchor,
          monthWrapHidden: document.getElementById('analyticsMonthGridWrap')?.classList.contains('hidden'),
          yearWrapHidden: document.getElementById('analyticsYearGridWrap')?.classList.contains('hidden'),
        })
        """
    )

    assert state["view"] == "month"
    assert state["monthAnchor"] == "2026-01"
    assert state["monthWrapHidden"] is False
    assert state["yearWrapHidden"] is True


@pytest.mark.e2e
def test_mobile_analytics_day_tap_opens_operations_for_exact_date(static_server_url: str, page_with_analytics_api_mock):
    page = page_with_analytics_api_mock
    _open_mobile_analytics(page, static_server_url)

    page.click("button[data-analytics-tab='calendar']")
    page.wait_for_selector("#analyticsCalendarPanel:not(.hidden)")
    page.click("button[data-analytics-date='2026-03-08']")
    page.wait_for_selector("#operationsSection:not(.hidden)")

    state = page.evaluate(
        """
        () => ({
          activeSection: window.App.state.activeSection,
          period: window.App.state.period,
          dateFrom: window.App.state.customDateFrom,
          dateTo: window.App.state.customDateTo,
        })
        """
    )

    assert state["activeSection"] == "operations"
    assert state["period"] == "custom"
    assert state["dateFrom"] == "2026-03-08"
    assert state["dateTo"] == "2026-03-08"


@pytest.mark.e2e
def test_mobile_analytics_category_drilldown_opens_operations_with_filter(
    static_server_url: str, page_with_analytics_api_mock
):
    page = page_with_analytics_api_mock
    _open_mobile_analytics(page, static_server_url)

    page.click("button[data-analytics-tab='structure']")
    page.wait_for_selector("#analyticsStructurePanel:not(.hidden)")
    page.wait_for_selector("#analyticsCategoryBreakdownList [data-analytics-category-id='1']")
    page.locator("#analyticsCategoryBreakdownList [data-analytics-category-id='1']", has_text="Еда").get_by_role(
        "button",
        name="Открыть операции",
    ).click()
    page.wait_for_selector("#operationsSection:not(.hidden)")
    page.wait_for_function("() => window.App.state.operationsCategoryFilterId === 1")

    state = page.evaluate(
        """
        () => ({
          activeSection: window.App.state.activeSection,
          period: window.App.state.period,
          categoryId: window.App.state.operationsCategoryFilterId,
          categoryName: window.App.state.operationsCategoryFilterName,
          kind: window.App.state.filterKind,
        })
        """
    )
    queries = page._analytics_money_flow_queries
    last_query = queries[-1] if queries else {}

    assert state["activeSection"] == "operations"
    assert state["period"] == "month"
    assert state["categoryId"] == 1
    assert state["categoryName"] == "Еда"
    assert state["kind"] == "expense"
    assert last_query.get("category_id") == ["1"]
    assert last_query.get("direction") == ["outflow"]


@pytest.mark.e2e
def test_currency_analytics_all_mode_renders_multi_currency_chart_and_backfill(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_mobile_analytics(page, static_server_url)
    _open_context_report(page, "currency")
    page.wait_for_selector("#analyticsCurrencyPanel:not(.hidden)")
    page.click("button[data-analytics-currency-chart-mode='nbrb']")
    page.click("button[data-analytics-currency-filter='all']")
    page.click("button[data-analytics-currency-period='all_time']")
    page.wait_for_selector("#analyticsCurrencyChart .currency-chart-series")

    assert page.locator("#currencyQuotesTabs [data-quote-currency]").count() >= 3
    expect(page.locator("#analyticsCurrencyChartLegend [data-analytics-chart-series-toggle='nbrb-USD']")).to_contain_text("USD")
    expect(page.locator("#analyticsCurrencyChartLegend [data-analytics-chart-series-toggle='nbrb-EUR']")).to_contain_text("EUR")
    expect(page.locator("#analyticsCurrencyChartLegend [data-analytics-chart-series-toggle='nbrb-RUB']")).to_contain_text("100 RUB")
    assert page.locator("#analyticsCurrencyChart .currency-chart-series").count() >= 2
    history_query_count = len(getattr(page, "_currency_history_queries", []))
    page.click("#analyticsCurrencyChartLegend [data-analytics-chart-series-toggle='nbrb-USD']")
    expect(page.locator("#analyticsCurrencyChart .currency-chart-series")).to_have_count(2)
    assert len(getattr(page, "_currency_history_queries", [])) == history_query_count
    page.click("#analyticsCurrencyChartLegend [data-analytics-chart-series-toggle='nbrb-EUR']")
    page.click("#analyticsCurrencyChartLegend [data-analytics-chart-series-toggle='nbrb-RUB']")
    expect(page.locator("#analyticsCurrencyChartShowAllBtn")).to_be_visible()
    page.click("#analyticsCurrencyChartShowAllBtn")
    expect(page.locator("#analyticsCurrencyChart .currency-chart-series")).to_have_count(3)
    page.locator("#analyticsCurrencyChart .trend-bucket").last.hover()
    expect(page.locator("#analyticsCurrencyPanel .analytics-chart-tooltip")).to_contain_text("3.5600 BYN за 100 RUB")
    chart_geometry = page.locator("#analyticsCurrencyChart").evaluate(
        """
        node => {
          const wrap = node.closest(".analytics-trend-chart-wrap");
          return {
            chartWidth: node.getBoundingClientRect().width,
            wrapWidth: wrap.getBoundingClientRect().width,
            scrollWidth: wrap.scrollWidth,
            clientWidth: wrap.clientWidth,
            overflowX: getComputedStyle(wrap).overflowX,
          };
        }
        """
    )
    assert chart_geometry["chartWidth"] > chart_geometry["wrapWidth"] + 80
    assert chart_geometry["scrollWidth"] > chart_geometry["clientWidth"] + 80
    assert chart_geometry["overflowX"] == "auto"

    page.click("#analyticsCurrencyBackfillBtn")
    page.wait_for_timeout(200)
    assert sorted(getattr(page, "_currency_history_fill_calls", [])) == ["EUR", "RUB", "USD"]
    fill_queries = getattr(page, "_currency_history_fill_queries", [])
    assert len(fill_queries) == 3
    fill_dates_from = {query.get("date_from", [""])[0] for query in fill_queries}
    fill_dates_to = {query.get("date_to", [""])[0] for query in fill_queries}
    assert len(fill_dates_from) == 1
    assert len(fill_dates_to) == 1
    assert date.fromisoformat(next(iter(fill_dates_to))) - date.fromisoformat(next(iter(fill_dates_from))) == timedelta(days=364)
    history_queries = getattr(page, "_currency_history_queries", [])
    all_time_queries = [query for query in history_queries if query.get("limit") == ["3660"]]
    assert {query.get("currency", [""])[0] for query in all_time_queries} >= {"EUR", "RUB", "USD"}


@pytest.mark.e2e
def test_currency_analytics_bank_mode_compares_buy_sell_and_scales_rub(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_mobile_analytics(page, static_server_url)
    _open_context_report(page, "currency")
    page.wait_for_selector("#analyticsCurrencyPanel:not(.hidden)")
    expect(page.locator("button[data-analytics-currency-chart-mode='banks']")).to_have_class(re.compile(r"\bactive\b"))
    page.click("button[data-analytics-bank-chart-currency='EUR']")
    page.wait_for_selector("#analyticsCurrencyChart [data-series-id='priorbank-buy']")

    buy_line = page.locator("#analyticsCurrencyChart [data-series-id='priorbank-buy'] polyline")
    sell_line = page.locator("#analyticsCurrencyChart [data-series-id='priorbank-sell'] polyline")
    expect(buy_line).to_have_count(1)
    expect(sell_line).to_have_attribute("stroke-dasharray", "8 5")
    expect(page.locator("#analyticsCurrencyChart [data-series-id='priorbank-buy']")).to_have_attribute("data-marker-shape", "circle")
    expect(page.locator("#analyticsCurrencyChart [data-series-id='priorbank-sell']")).to_have_attribute("data-marker-shape", "diamond")
    expect(page.locator("#analyticsCurrencyChart [data-series-id='priorbank-sell'] rect")).to_have_count(2)
    expect(page.locator("[data-analytics-chart-bank-toggle='sber']")).to_be_disabled()
    expect(page.locator("[data-analytics-chart-bank-toggle='bsb']")).not_to_be_disabled()

    bank_query_count = len(getattr(page, "_bank_currency_history_queries", []))
    page.click("button[data-analytics-chart-series-toggle='priorbank-sell']")
    page.wait_for_selector("#analyticsCurrencyChart [data-series-id='priorbank-buy']")
    expect(page.locator("#analyticsCurrencyChart [data-series-id='priorbank-sell']")).to_have_count(0)
    assert len(getattr(page, "_bank_currency_history_queries", [])) == bank_query_count
    page.click("button[data-analytics-chart-bank-toggle='priorbank']")
    expect(page.locator("#analyticsCurrencyChart [data-series-id^='priorbank-']")).to_have_count(0)
    page.click("button[data-analytics-chart-bank-toggle='priorbank']")
    expect(page.locator("#analyticsCurrencyChart [data-series-id^='priorbank-']")).to_have_count(2)
    assert len(getattr(page, "_bank_currency_history_queries", [])) == bank_query_count

    page.click("button[data-analytics-bank-chart-currency='RUB']")
    expect(page.locator("#analyticsCurrencyChartContext")).to_contain_text("BYN за 100 RUB")
    page.wait_for_selector("#analyticsCurrencyChart [data-series-id='nbrb-reference']")
    mobile_chart_wrapper = page.locator("#analyticsCurrencyPanel .analytics-trend-chart-wrap")
    mobile_scroll_width_before = mobile_chart_wrapper.evaluate("node => node.scrollWidth")
    page.locator("#analyticsCurrencyChart .trend-bucket").last.hover()
    expect(page.locator("#analyticsCurrencyPanel .analytics-chart-tooltip")).to_contain_text("НБРБ · официальный курс: 3.5600 BYN за 100 RUB")
    mobile_scroll_width_after = mobile_chart_wrapper.evaluate("node => node.scrollWidth")
    assert mobile_scroll_width_after <= mobile_scroll_width_before + 1

    queries = getattr(page, "_bank_currency_history_queries", [])
    assert queries
    assert queries[-1].get("currency") == ["RUB"]
    assert queries[-1].get("bank_code") == ["priorbank", "technobank", "bsb", "sber"]

    expect(page.locator("#analyticsCurrencyBackfillBtn")).to_have_attribute("aria-label", "Подгрузить историю банков")
    page.click("#analyticsCurrencyBackfillBtn")
    page.wait_for_timeout(250)
    bank_fill_queries = getattr(page, "_bank_currency_history_fill_queries", [])
    assert len(bank_fill_queries) == 1
    assert bank_fill_queries[0].get("bank_code") == ["priorbank", "technobank", "bsb", "sber"]
    assert date.fromisoformat(bank_fill_queries[0]["date_to"][0]) - date.fromisoformat(bank_fill_queries[0]["date_from"][0]) <= timedelta(days=365)


@pytest.mark.e2e
def test_currency_chart_right_edge_tooltip_does_not_create_desktop_scrollbar(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_desktop_app(page, static_server_url)
    page.click("button[data-section='analytics']")
    page.wait_for_selector("#analyticsSection:not(.hidden)")
    _open_context_report(page, "currency")
    page.wait_for_selector("#analyticsCurrencyPanel:not(.hidden)")
    page.wait_for_selector("#analyticsCurrencyChart [data-series-id='priorbank-buy']")

    wrapper = page.locator("#analyticsCurrencyPanel .analytics-trend-chart-wrap")
    before = wrapper.evaluate("node => ({ clientWidth: node.clientWidth, scrollWidth: node.scrollWidth })")
    page.locator("#analyticsCurrencyChart .trend-bucket").last.hover()
    expect(wrapper.locator(".analytics-chart-tooltip")).to_be_visible()
    after = wrapper.evaluate(
        """
        node => {
          const tooltip = node.querySelector('.analytics-chart-tooltip');
          return {
            clientWidth: node.clientWidth,
            scrollWidth: node.scrollWidth,
            tooltipClientWidth: tooltip.clientWidth,
            tooltipScrollWidth: tooltip.scrollWidth,
          };
        }
        """
    )

    assert before["scrollWidth"] <= before["clientWidth"] + 1
    assert after["scrollWidth"] <= after["clientWidth"] + 1
    assert after["tooltipScrollWidth"] <= after["tooltipClientWidth"] + 1


@pytest.mark.e2e
def test_currency_bank_backfill_polling_does_not_overwrite_nbrb_mode(page_with_analytics_api_mock, static_server_url: str):
    page = page_with_analytics_api_mock

    _open_mobile_analytics(page, static_server_url)
    _open_context_report(page, "currency")
    page.wait_for_selector("#analyticsCurrencyPanel:not(.hidden)")
    page.wait_for_selector("#analyticsCurrencyChart [data-series-id='priorbank-buy']")

    queued_job = {
        "id": 7,
        "status": "queued",
        "date_from": "2026-03-20",
        "date_to": "2026-03-28",
        "bank_codes": ["priorbank", "technobank", "bsb", "sber"],
        "currencies": ["USD", "EUR", "RUB"],
        "processed_steps": 0,
        "total_steps": 18,
        "quotes_processed": 0,
        "error_count": 0,
        "progress": {
            "priorbank": {
                "bank_name": "Приорбанк",
                "capability": "backfill",
                "status": "queued",
                "processed_days": 0,
                "total_days": 9,
            },
            "technobank": {
                "bank_name": "Технобанк",
                "capability": "accumulating",
                "status": "accumulating",
            },
            "sber": {
                "bank_name": "Сбер Банк",
                "capability": "unavailable",
                "status": "unavailable",
            },
        },
    }
    completed_job = {
        **queued_job,
        "status": "completed",
        "processed_steps": 18,
        "quotes_processed": 27,
        "progress": {
            **queued_job["progress"],
            "priorbank": {
                **queued_job["progress"]["priorbank"],
                "status": "completed",
                "processed_days": 9,
            },
        },
    }
    page._bank_currency_history_fill_post_overrides.append(queued_job)
    page._bank_currency_history_fill_status_responses.append(completed_job)

    page.click("#analyticsCurrencyBackfillBtn")
    expect(page.locator("#analyticsCurrencyBackfillBtn")).to_be_disabled()
    page.click("button[data-analytics-currency-chart-mode='nbrb']")
    expect(page.locator("#analyticsCurrencyBackfillBtn")).to_have_attribute("aria-label", "Идёт подгрузка истории банков")
    expect(page.locator("button[data-analytics-currency-chart-mode='nbrb']")).to_have_class(re.compile(r"\bactive\b"))
    page.wait_for_selector("#analyticsCurrencyChart .currency-chart-series")
    expect(page.locator("#analyticsCurrencyChartContext")).to_contain_text("Официальные курсы НБРБ")
    expect(page.locator("#analyticsCurrencyChartCoverage")).to_contain_text("НБРБ")
    expect(page.locator("#analyticsCurrencyChartCoverage")).not_to_contain_text("История банков:")

    expect(page.locator("#analyticsCurrencyBackfillBtn")).to_have_attribute("aria-label", "Подгрузить историю НБРБ", timeout=3_000)
    expect(page.locator("#analyticsCurrencyChartCoverage")).to_contain_text("НБРБ")


@pytest.mark.e2e
@pytest.mark.parametrize('width', [320, 390, 1440])
def test_catalog_discount_custom_period_and_analytics_ownership(page_with_analytics_api_mock, static_server_url, width):
    page = page_with_analytics_api_mock
    _open_mobile_analytics(page, static_server_url)
    page.set_viewport_size({'width': width, 'height': 900})
    page.evaluate('window.App.core.setMobileNavOpen(false)')
    expect(page.locator('#analyticsViewTabs button')).to_have_count(2)
    _open_context_report(page, 'commerce')
    page.locator('#analyticsGlobalPeriodTrigger').click()
    page.locator('[data-quick-period-scope="analytics"][data-quick-period-action="custom"]').click()
    page.locator('[data-period-custom-mode="range"]').click()
    page.locator('#customDateFrom').fill('2026-03-10')
    page.locator('#customDateTo').fill('2026-03-20')
    page.locator('#submitPeriodCustomBtn').click()
    expect(page.locator('#periodCustomModal')).to_be_hidden()
    expect(page.locator('#analyticsGlobalPeriodControlLabel')).to_have_text('10.03.2026 - 20.03.2026')
    assert page.evaluate('window.App.state.analyticsGlobalPeriod') == 'custom'
    assert page.evaluate('window.App.state.activeSection') == 'item_catalog'
    page.evaluate("window.App.getRuntimeModule('navigation').switchSection('analytics')")
    page.locator('[data-analytics-tab="structure"]').click()
    expect(page.locator('#analyticsSection #analyticsGlobalScopePanel')).to_be_visible()
    expect(page.locator('#analyticsTrendsPanel')).to_have_count(0)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')


@pytest.mark.e2e
@pytest.mark.parametrize('width', [320, 1440])
def test_structure_has_no_trend_chart_or_request(page_with_analytics_api_mock, static_server_url, width):
    page = page_with_analytics_api_mock
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    _open_mobile_analytics(page, static_server_url)
    page.set_viewport_size({'width': width, 'height': 900})
    page.locator('[data-analytics-tab="structure"]').click()
    expect(page.locator('#analyticsCategoryBreakdownList')).to_contain_text('Еда')
    expect(page.locator('#analyticsTrendsPanel, #analyticsTrendChart, #analyticsGranularityTabs')).to_have_count(0)
    page.locator('button[data-analytics-period-step="-1"]').click()
    expect(page.locator('#analyticsCategoryBreakdownList')).to_contain_text('Еда')
    assert not any('/analytics/trend' in url or 'app-features-analytics-trend.js' in url for url in requests)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
    page.screenshot(path=f'/tmp/fa-structure-no-chart-{width}.png')


@pytest.mark.e2e
def test_shared_structure_period_ignores_late_report_responses(page_with_analytics_api_mock, static_server_url):
    page = page_with_analytics_api_mock
    _open_mobile_analytics(page, static_server_url)
    page.locator('[data-analytics-tab="structure"]').click()
    expect(page.locator('#analyticsCategoryBreakdownList')).to_contain_text('Еда')
    base = page.evaluate('window.App.state.analyticsHighlightsData')
    pending = []
    page.route('**/api/v1/dashboard/analytics/highlights?*', lambda route: pending.append(route))
    for month in ['04', '05']:
        page.evaluate('''month => {
            Object.assign(window.App.state, {analyticsGlobalPeriod:'custom', analyticsGlobalDateFrom:`2026-${month}-01`, analyticsGlobalDateTo:`2026-${month}-28`});
            window.App.getRuntimeModule('analytics').loadAnalyticsSection({force:true});
        }''', month)
        page.wait_for_timeout(150)
    assert len(pending) == 2
    for month in ['05', '04']:
        for route in [r for r in pending if f'2026-{month}-01' in r.request.url]:
            payload = dict(base)
            payload.update(date_from=f'2026-{month}-01', date_to=f'2026-{month}-28', period='custom')
            route.fulfill(json=payload)
        page.wait_for_timeout(150)
    expect(page.locator('#analyticsGlobalPeriodControlLabel')).to_have_text('01.05.2026 - 28.05.2026')


@pytest.mark.e2e
@pytest.mark.parametrize("width", [390, 1440])
def test_calendar_uses_one_cashflow_difference_at_every_level(static_server_url, page_with_analytics_api_mock, width):
    page = page_with_analytics_api_mock
    # Ordinary result is +60, but debt/FX movements make the full result -30.
    totals = dict(income_total="100", expense_total="40", balance="60",
                  cashflow_income_total="190", cashflow_expense_total="220", cashflow_total="-30",
                  operations_count=2, cashflow_events_count=5, debt_events_count=2, debt_cashflow_total="-80",
                  fx_events_count=1, fx_cashflow_total="-10")

    def month_response(route):
        month = parse_qs(urlparse(route.request.url).query)["month"][0]
        day = dict(totals, date=f"{month}-01", in_month=True)
        route.fulfill(json=dict(totals, month=month, month_start=f"{month}-01", month_end=f"{month}-28",
                               weeks=[dict(totals, days=[day])]))

    def year_response(route):
        year = int(parse_qs(urlparse(route.request.url).query)["year"][0])
        months = [dict(totals, month=f"{year}-{month:02d}") for month in range(1, 13)]
        route.fulfill(json=dict(totals, year=year, year_start=f"{year}-01-01", year_end=f"{year}-12-31", months=months))

    page.route("**/dashboard/analytics/calendar?*", month_response)
    page.route("**/dashboard/analytics/calendar/year?*", year_response)
    _open_mobile_analytics(page, static_server_url)
    page.set_viewport_size({"width": width, "height": 1000})
    page.locator('[data-analytics-tab="calendar"]').click()
    day = page.locator("#analyticsCalendarBody .analytics-day-btn").first
    expect(day).to_contain_text("Разница: -30")
    assert day.inner_text().count("Разница") == 1
    assert day.get_attribute("data-analytics-calendar-tooltip").count("Разница") == 1
    week = page.locator("#analyticsCalendarBody tr").first
    assert week.locator(".analytics-week-total").count() == 4
    expect(week.locator(".analytics-week-total").last).to_contain_text("Разница: -30")
    assert page.locator("#analyticsMonthGridWrap th").all_text_contents()[-4:] == ["Пришло", "Ушло", "События", "Разница"]
    page.locator('[data-analytics-calendar-view="year"]').click()
    quarter = page.locator('[data-analytics-quarter="1"]')
    expect(quarter).to_be_visible()
    summary = quarter.locator(".analytics-year-quarter-totals")
    expect(summary).to_contain_text("-90")
    assert summary.inner_text().count("Разница") == 1
    assert summary.locator(".analytics-year-quarter-total").count() == 4
    for month in quarter.locator(".analytics-year-card").all():
        assert month.inner_text().count("Разница") == 1
        expect(month).to_contain_text("Пришло: 190")
        expect(month).to_contain_text("Ушло: 220")
        expect(month.locator(".analytics-negative")).to_contain_text("Разница: -30")
    expect(page.locator("#analyticsCalendarTotals .analytics-kpi-card")).to_have_count(3)
    expect(page.locator(".toast-text")).to_have_count(0)
    page.locator("#analyticsCalendarPanel").screenshot(path=f"/tmp/fa-calendar-difference-{width}.png")


@pytest.mark.e2e
@pytest.mark.parametrize('width', [320, 390, 1024, 1440])
def test_summary_chips_and_shared_hover(page_with_analytics_api_mock, static_server_url, width):
    page = page_with_analytics_api_mock
    _open_desktop_app(page, static_server_url)
    page.set_viewport_size({'width': width, 'height': 900})
    page.wait_for_selector('#dashboardKpiPrimary .analytics-kpi-card')
    page.evaluate('''() => {
      const a = window.App.analyticsShared;
      a.renderPeriodKpiBlocks(document.getElementById('dashboardKpiPrimary'), document.getElementById('dashboardKpiSecondary'), null, {
        period:'month', cashflow_income_total:2000, cashflow_expense_total:1304.07,
        cashflow_total:695.93, balance:1416.32, debt_cashflow_total:-720.39,
        cashflow_events_count:83, avg_daily_expense:108.49,
        category_breakdown:[{category_name:'Подписки',category_kind:'expense',change_amount:-402.57},
          {category_name:'Одежда',category_kind:'expense',change_amount:355.56},
          {category_name:'Баня/сауна и оздоровительные процедуры',category_kind:'expense',change_amount:80}]
      }, a.formatPct);
    }''')
    expect(page.locator('.period-result-parts .meta-chip')).to_have_count(2)
    expect(page.locator('.period-category-changes .meta-chip')).to_have_count(3)
    assert page.evaluate('''() => [...document.querySelectorAll('.period-result-parts .meta-chip,.period-category-changes .meta-chip')].every(n => {
        const r=n.getBoundingClientRect(); return r.left>=0 && r.right<=innerWidth && n.scrollWidth<=n.clientWidth+1;
    })''')
    page.locator('#dashboardAnalyticsPanel').screenshot(path=f'/tmp/fa-summary-chips-{width}.png')
    profiles = []
    for surface in ['dashboard', 'analytics']:
        if surface == 'analytics':
            page.evaluate('''async () => {
              window.App.state.activeSection='analytics'; window.App.state.analyticsTab='structure';
              document.getElementById('dashboardSection').classList.add('hidden');
              document.getElementById('analyticsSection').classList.remove('hidden');
              window.App.getRuntimeModule('analytics').applyAnalyticsTabUi();
              await window.App.getRuntimeModule('analytics').loadAnalyticsSection({force:true});
            }''')
        row = page.locator(f'#{surface}CategoryBreakdownList .analytics-insight-item').first
        row.hover()
        active = page.locator(f'#{surface}CategoryBreakdownSvg .analytics-category-slice.is-active')
        expect(active).to_have_count(1)
        # Compare the two charts after the stroke transition, not at arbitrary animation frames.
        active.evaluate('(n) => Promise.all(n.getAnimations().map(animation => animation.finished))')
        profiles.append(active.evaluate('(n) => {const s=getComputedStyle(n);return [s.transitionDuration,s.transitionTimingFunction,s.strokeWidth];}'))
        page.locator(f'#{surface}StructurePanel').screenshot(path=f'/tmp/fa-hover-{surface}-{width}.png')
        row.dispatch_event('mouseleave')
        page.mouse.move(0, 0)
        expect(active).to_have_count(0)
    assert profiles[0] == profiles[1]


@pytest.mark.e2e
@pytest.mark.parametrize("width", [320, 390, 1440])
def test_income_cards_on_dashboard_and_in_analytics(page_with_analytics_api_mock, static_server_url, width):
    page = page_with_analytics_api_mock

    def report(route):
        query = parse_qs(urlparse(route.request.url).query)
        kind = query.get("category_kind", ["expense"])[0]
        level = query.get("category_breakdown_level", ["category"])[0]
        parts = [
            ("regular", "Зарплата", "5000.00"),
            ("additional", "Премия", "3045.00"),
            ("other", "Переводы от людей", "1955.00"),
        ]
        route.fulfill(json={
            "date_from": "2026-12-01", "date_to": "2026-12-28",
            "category_breakdown_kind": kind, "category_breakdown_level": level,
            "income_total": "10000.00", "expense_total": "0.00",
            "income_structure": [
                {"bucket": key, "amount": amount, "categories": [{"name": name, "amount": amount}]}
                for key, name, amount in parts
            ] if kind == "income" else [],
            "category_breakdown": [
                {"category_id": i, "category_kind": "income", "category_name": name,
                 "total_amount": amount, "share_pct": float(amount) / 100, "operations_count": 1}
                for i, (_, name, amount) in enumerate(parts, 1)
            ] if kind == "income" else [],
        })

    page.route("**/api/v1/dashboard/analytics/highlights?*", report)
    if width < 640:
        _open_mobile_analytics(page, static_server_url)
        page.set_viewport_size({"width": width, "height": 844})
        page.locator("button[data-analytics-tab='structure']").click()
        target = "analytics"
    else:
        _open_desktop_app(page, static_server_url)
        target = "dashboard"
    cards = page.locator(f"#{target}IncomeStructure")
    expect(cards).to_be_hidden()
    page.locator(f"button[data-{target}-category-kind='income']").click()
    expect(cards).to_be_visible()
    expect(cards.locator(".income-card")).to_have_count(3)
    expect(cards.locator(".income-regular")).to_contain_text("50%")
    expect(cards.locator(".income-additional")).to_contain_text("3\u00a0045,00")
    cards.locator(".income-additional summary").click()
    expect(cards.locator(".income-additional .income-parts")).to_be_visible()
    expect(cards.locator(".income-additional .income-parts")).to_contain_text("Премия")
    assert cards.evaluate("node => node.scrollWidth <= node.clientWidth")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.locator(f"button[data-{target}-breakdown-level='group']").click()
    expect(cards.locator(".income-regular")).to_contain_text("50%")
    page.locator(f"button[data-{target}-category-kind='expense']").click()
    expect(cards).to_be_hidden()


@pytest.mark.e2e
def test_income_bucket_is_editable_for_income_categories_only(page_with_analytics_api_mock, static_server_url):
    page = page_with_analytics_api_mock
    _open_desktop_app(page, static_server_url)
    page.set_viewport_size({"width": 390, "height": 844})
    page.route("**/api/v1/categories/910", lambda r: r.fulfill(json={"id": 910, **r.request.post_data_json}))
    page.evaluate("() => window.App.getRuntimeModule('category-actions').openCreateCategoryModal()")
    field = page.locator("#categoryIncomeBucket")
    expect(page.locator('[data-choice-for="categoryIncomeBucket"]')).to_be_hidden()
    page.locator("[data-cat-create-kind=income]").click()
    expect(field).to_have_value("")
    page.locator('[data-choice-for="categoryIncomeBucket"] [data-choice="additional"]').click()
    page.locator("[data-cat-create-kind=expense]").click()
    expect(page.locator('[data-choice-for="categoryIncomeBucket"]')).to_be_hidden()
    page.locator("#closeCreateCategoryModalBtn").click()
    page.evaluate("""() => window.App.getRuntimeModule('category-actions').openEditCategoryModal({
        id:910, name:'Авторские', kind:'income', income_bucket:'additional'
    })""")
    edit = page.locator("#editCategoryIncomeBucket")
    expect(edit).to_have_value("additional")
    page.locator('[data-choice-for="editCategoryIncomeBucket"] [data-choice="regular"]').click()
    with page.expect_request("**/api/v1/categories/910", timeout=5000) as request:
        page.locator("#submitEditCategoryBtn").click()
    assert request.value.post_data_json["income_bucket"] == "regular"
    expect(page.locator("#submitEditCategoryBtn")).to_be_enabled()
    expect(page.locator("#editCategoryModal")).to_be_visible()
    expect(edit).to_have_value("regular")


@pytest.mark.e2e
def test_calendar_navigation_fits_at_sidebar_breakpoints(static_server_url, page_with_analytics_api_mock):
    page = page_with_analytics_api_mock
    _open_desktop_app(page, static_server_url)
    page.evaluate("window.App.getRuntimeModule('navigation').switchSection('analytics')")
    page.click("[data-analytics-tab=calendar]")
    for width in (320, 390, 640, 641, 768, 900, 901, 960, 1024, 1180, 1181):
        page.set_viewport_size({"width": width, "height": 844})
        for scale in (1, 1.15):
            page.evaluate("s => document.documentElement.style.setProperty('--ui-scale', s)", scale)
            bounds = page.locator("#analyticsCalendarPanel").evaluate("""panel => {
                const frame = panel.getBoundingClientRect();
                const ids = ['analyticsPrevGridBtn', 'analyticsGridMonthTrigger', 'analyticsNextGridBtn', 'analyticsTodayGridBtn'];
                const boxes = ids.map(id => document.getElementById(id).getBoundingClientRect());
                return boxes.map((b, i) => b.width >= 40 && b.left >= frame.left && b.right <= frame.right
                    && b.right <= innerWidth && Math.abs(b.top - boxes[0].top) < 2
                    && (!i || b.left > boxes[i-1].right));
            }""")
            assert all(bounds), (width, scale, bounds)
    page.set_viewport_size({"width": 768, "height": 844})
    page.click("#analyticsNextGridBtn")
    page.click("#analyticsTodayGridBtn")
    page.click("[data-analytics-calendar-view=year]")
    page.wait_for_selector("#analyticsGridYearTrigger")
    page.click("[data-analytics-calendar-view=all_time]")
    assert not page.locator("#analyticsTodayGridBtn").is_visible()
