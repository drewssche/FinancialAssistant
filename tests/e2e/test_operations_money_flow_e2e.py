from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from tests.e2e.test_receipt_picker_store_scope_e2e import _login

sync_api = pytest.importorskip("playwright.sync_api", reason="playwright is not installed")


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
def page_with_money_flow_api_mock(request):
    preferences = {
        "preferences_version": 1,
        "data": {
            "dashboard": {"period": "day", "custom_date_from": "", "custom_date_to": ""},
            "operations": {"mode": "operations", "filters": {"kind": "", "q": "", "source": "all"}, "sort_preset": "date"},
            "ui": {"active_section": "dashboard", "timezone": "Europe/Minsk", "currency": "BYN", "currency_position": "suffix"},
            "currency": {"tracked_currencies": ["USD", "EUR"]},
        },
    }
    metrics = {
        "last_money_flow_source": "all",
        "last_money_flow_currency_scope": "all",
        "bank_rate_refreshes": 0,
        "last_refreshed_bank": None,
        "nbrb_rate_refreshes": 0,
        "last_rate_options_as_of": None,
        "history_fill_calls": 0,
        "generic_history_calls": 0,
        "historical_nbrb_ready": False,
        "movement_updates": [],
    }
    operations = []
    money_flow_items = [
        {
            "id": "fx:7001",
            "source_kind": "fx",
            "source_id": 7001,
            "flow_direction": "outflow",
            "event_date": "2026-03-06",
            "amount": "31.00",
            "original_amount": "31.00",
            "currency": "BYN",
            "base_currency": "BYN",
            "fx_rate": "1.000000",
            "title": "Покупка USD",
            "subtitle": "За BYN · курс 3.000000",
            "note": "покупка usd",
            "asset_currency": "USD",
            "quote_currency": "BYN",
            "trade_side": "buy",
            "can_open_source": True,
            "open_section": "currency",
            "open_label": "Сделка",
        },
        {
            "id": "debt-repayment:9102",
            "source_kind": "debt",
            "source_id": 9001,
            "flow_direction": "inflow",
            "event_date": "2026-03-04",
            "amount": "30.00",
            "original_amount": "30.00",
            "currency": "BYN",
            "base_currency": "BYN",
            "fx_rate": "1.000000",
            "title": "Мне вернули долг",
            "subtitle": "Иван",
            "note": "частично",
            "counterparty_id": 1,
            "counterparty_name": "Иван",
            "can_open_source": True,
            "open_section": "debts",
            "open_label": "Движения долга",
        },
        {
            "id": "debt-issuance:9101",
            "source_kind": "debt",
            "source_id": 9001,
            "flow_direction": "outflow",
            "event_date": "2026-03-03",
            "amount": "100.00",
            "original_amount": "100.00",
            "currency": "BYN",
            "base_currency": "BYN",
            "fx_rate": "1.000000",
            "title": "Я дал в долг",
            "subtitle": "Иван",
            "note": "на ремонт",
            "counterparty_id": 1,
            "counterparty_name": "Иван",
            "can_open_source": True,
            "open_section": "debts",
            "open_label": "Движения долга",
        },
        {
            "id": "operation:1",
            "source_kind": "operation",
            "source_id": 1,
            "flow_direction": "inflow",
            "event_date": "2026-03-01",
            "amount": "70.00",
            "original_amount": "70.00",
            "currency": "BYN",
            "base_currency": "BYN",
            "fx_rate": "1.000000",
            "title": "Без категории",
            "subtitle": "Обычная операция",
            "note": "salary",
            "source_plan_id": 77,
            "can_open_source": False,
            "receipt_items": [
                {
                    "name": "Кофе",
                    "quantity": "1.000",
                    "unit_price": "20.00",
                    "regular_unit_price": "25.00",
                    "is_discounted": True,
                    "line_total": "20.00",
                    "shop_name": "Кофейня",
                    "category_id": None,
                    "category_name": "Напитки",
                },
                {
                    "name": "Сэндвич",
                    "receipt_codes": [{"kind": "retailer", "code": "CAFE-0007"}],
                    "quantity": "1.000",
                    "unit_price": "20.00",
                    "line_total": "20.00",
                    "shop_name": "Кофейня",
                    "category_id": None,
                    "category_name": "Перекус",
                },
                {
                    "name": "Яблоки",
                    "quantity": "1.000",
                    "unit_price": "30.00",
                    "line_total": "30.00",
                    "shop_name": "Кофейня",
                    "category_id": None,
                    "category_name": "Фрукты",
                },
            ],
        },
        {
            "id": "operation:2",
            "source_kind": "operation",
            "source_id": 2,
            "flow_direction": "outflow",
            "event_date": "2026-03-02",
            "amount": "15.00",
            "original_amount": "5.00",
            "currency": "USD",
            "base_currency": "BYN",
            "fx_rate": "3.000000",
            "title": "Иностранная операция",
            "subtitle": "Обычная операция",
            "note": "foreign",
            "can_open_source": False,
        },
    ]
    debt_cards = [
        {
            "counterparty_id": 1,
            "counterparty": "Иван",
            "principal_total": "100.00",
            "repaid_total": "30.00",
            "outstanding_total": "70.00",
            "status": "active",
            "nearest_due_date": "2026-04-01",
            "debts": [
                {
                    "id": 9001,
                    "counterparty_id": 1,
                    "direction": "lend",
                    "principal": "100.00",
                    "repaid_total": "30.00",
                    "forgiven_total": "0.00",
                    "outstanding_total": "70.00",
                    "start_date": "2026-03-03",
                    "due_date": "2026-04-01",
                    "note": "на ремонт",
                    "created_at": "2026-03-03T10:00:00Z",
                    "issuances": [
                        {"id": 9101, "amount": "100.00", "current_base_amount": "100.00", "issuance_date": "2026-03-03", "note": "на ремонт"},
                    ],
                    "repayments": [
                        {"id": 9102, "amount": "30.00", "current_base_amount": "30.00", "repayment_date": "2026-03-04", "note": "частично"},
                    ],
                    "forgivenesses": [],
                }
            ],
        }
    ]
    currency_overview = {
        "base_currency": "BYN",
        "tracked_currencies": ["USD", "EUR"],
        "total_book_value": "0.00",
        "total_current_value": "0.00",
        "total_result_value": "0.00",
        "total_unrealized_result_value": "0.00",
        "total_realized_result_value": "0.00",
        "total_combined_result_value": "0.00",
        "buy_volume_base": "31.00",
        "sell_volume_base": "0.00",
        "buy_average_rate": "3.000000",
        "sell_average_rate": "0.000000",
        "buy_trades_count": 1,
        "sell_trades_count": 0,
        "active_positions": 1,
        "positions": [],
        "recent_trades": [
            {
                "id": 7001,
                "side": "buy",
                "asset_currency": "USD",
                "quote_currency": "BYN",
                "quantity": "10.00",
                "unit_price": "3.000000",
                "fee": "1.00",
                "trade_date": "2026-03-06",
                "note": "покупка usd",
            }
        ],
        "current_rates": [{"currency": "USD", "rate": "3.1000", "rate_date": "2026-03-27", "source": "nb"}],
    }

    def rate_options(currency: str, as_of: str | None = None) -> dict:
        scale = 100 if currency == "RUB" else 1
        historical = bool(as_of)
        nbrb_display = "3.560000" if currency == "RUB" else ("2.950000" if historical else "3.100000")
        nbrb_unit = "0.035600" if currency == "RUB" else ("2.950000" if historical else "3.100000")
        refreshed_sell = "3.300000" if metrics["bank_rate_refreshes"] else "3.240000"
        sell_rate = "3.650000" if currency == "RUB" else refreshed_sell
        sell_unit = "0.036500" if currency == "RUB" else refreshed_sell
        return {
            "currency": currency,
            "base_currency": "BYN",
            "display_scale": scale,
            "nbrb_rate": ({
                "rate": nbrb_display,
                "unit_rate": nbrb_unit,
                "scale": scale,
                "rate_date": as_of or "2026-03-27",
                "source": "nbrb_auto_unit",
            } if not historical or metrics["historical_nbrb_ready"] else None),
            "bank_rates": [
                {
                    "bank_code": "technobank",
                    "bank_name": "Технобанк",
                    "currency": currency,
                    "base_currency": "BYN",
                    "scale": scale,
                    "buy_rate": "3.120000" if currency != "RUB" else "3.450000",
                    "sell_rate": sell_rate,
                    "buy_unit_rate": "3.120000" if currency != "RUB" else "0.034500",
                    "sell_unit_rate": sell_unit,
                    "channel": "cash",
                    "channel_label": "наличные",
                    "location_name": "Минск",
                    "quoted_at": "2026-03-27T09:15:00Z",
                    "fetched_at": "2026-03-27T09:16:00Z",
                    "stale": False,
                }
            ],
            "providers": [
                {"bank_code": "priorbank", "bank_name": "Приорбанк", "channel": "online", "channel_label": "онлайн", "has_quote": False},
                {"bank_code": "technobank", "bank_name": "Технобанк", "channel": "cash", "channel_label": "наличные", "has_quote": True},
                {"bank_code": "bsb", "bank_name": "БСБ Банк", "channel": "cash", "channel_label": "наличные", "has_quote": False},
                {"bank_code": "sber", "bank_name": "Сбер Банк", "channel": "cash", "channel_label": "наличные", "has_quote": False},
            ],
        }

    def json_response(route, payload: dict | list, status: int = 200):
        route.fulfill(status=status, content_type="application/json", body=json.dumps(payload, ensure_ascii=False))

    def handler(route, request):
        parsed = urlparse(request.url)
        path = parsed.path
        query = parse_qs(parsed.query)
        method = request.method.upper()

        if path == "/api/v1/auth/telegram" and method == "POST":
            return json_response(route, {"access_token": "e2e-token", "token_type": "bearer"})
        if path == "/api/v1/users/me" and method == "GET":
            return json_response(route, {"id": 1, "display_name": "Money Flow User", "username": "money_flow_user", "status": "approved", "is_admin": False})
        if path == "/api/v1/preferences":
            if method == "GET":
                return json_response(route, preferences)
            if method == "PUT":
                payload = json.loads(request.post_data or "{}")
                preferences["preferences_version"] = payload.get("preferences_version", preferences["preferences_version"])
                preferences["data"] = payload.get("data", preferences["data"])
                return json_response(route, preferences)
        if path == "/api/v1/categories/groups" and method == "GET":
            return json_response(route, [])
        if path == "/api/v1/categories" and method == "GET":
            if "page" in query and "page_size" in query:
                return json_response(route, {"items": [], "total": 0, "page": 1, "page_size": 20})
            return json_response(route, [])
        if path == "/api/v1/dashboard/summary" and method == "GET":
            return json_response(route, {"income_total": "0.00", "expense_total": "0.00", "balance": "0.00"})
        if path == "/api/v1/operations" and method == "GET":
            return json_response(route, {"items": operations, "total": len(operations), "page": 1, "page_size": 20})
        if path == "/api/v1/operations/1" and method == "GET":
            return json_response(route, {
                "id": 1,
                "kind": "income",
                "amount": "70.00",
                "original_amount": "70.00",
                "currency": "BYN",
                "base_currency": "BYN",
                "operation_date": "2026-03-01",
                "note": "salary",
                "receipt_items": money_flow_items[3]["receipt_items"],
            })
        if path == "/api/v1/operations/summary" and method == "GET":
            return json_response(route, {"income_total": "0.00", "expense_total": "0.00", "balance": "0.00", "total": 0})
        def filter_money_flow_items(source: str, currency_scope: str):
            items = money_flow_items if source == "all" else [item for item in money_flow_items if item["source_kind"] == source]
            if currency_scope == "base":
                return [item for item in items if item.get("currency") == item.get("base_currency")]
            if currency_scope == "foreign":
                return [item for item in items if item.get("currency") != item.get("base_currency")]
            return items

        if path == "/api/v1/operations/money-flow" and method == "GET":
            source = (query.get("source") or ["all"])[0]
            currency_scope = (query.get("currency_scope") or ["all"])[0]
            metrics["last_money_flow_source"] = source
            metrics["last_money_flow_currency_scope"] = currency_scope
            items = filter_money_flow_items(source, currency_scope)
            return json_response(route, {"items": items, "total": len(items), "page": 1, "page_size": 20})
        if path == "/api/v1/operations/money-flow/summary" and method == "GET":
            source = (query.get("source") or ["all"])[0]
            currency_scope = (query.get("currency_scope") or ["all"])[0]
            items = filter_money_flow_items(source, currency_scope)
            income_total = sum(float(item["amount"]) for item in items if item["flow_direction"] == "inflow")
            expense_total = sum(float(item["amount"]) for item in items if item["flow_direction"] == "outflow")
            return json_response(route, {
                "income_total": f"{income_total:.2f}",
                "expense_total": f"{expense_total:.2f}",
                "balance": f"{income_total - expense_total:.2f}",
                "total": len(items),
            })
        if path == "/api/v1/debts/cards" and method == "GET":
            return json_response(route, debt_cards)
        if path.startswith("/api/v1/debts/9001/movements/") and method in {"GET", "PATCH"}:
            movement_kind, movement_id = path.split("/")[-2:]
            item = next(item for item in money_flow_items if item["id"] == f"debt-{movement_kind}:{movement_id}")
            if method == "PATCH":
                payload = json.loads(request.post_data or "{}")
                metrics["movement_updates"].append({"path": path, **payload})
                item.update(amount=str(payload["amount"]), original_amount=str(payload["amount"]),
                            event_date=payload["event_date"], note=payload.get("note"))
            return json_response(route, {
                "id": int(movement_id), "debt_id": 9001, "movement_kind": movement_kind,
                "amount": item["original_amount"], "currency": item["currency"],
                "event_date": item["event_date"], "note": item["note"], "title": item["title"],
                "counterparty": item["counterparty_name"], "flow_direction": item["flow_direction"],
            })
        if path == "/api/v1/currency/overview" and method == "GET":
            return json_response(route, currency_overview)
        if path == "/api/v1/currency/rate-options" and method == "GET":
            as_of = (query.get("as_of") or [None])[0]
            metrics["last_rate_options_as_of"] = as_of
            return json_response(route, rate_options((query.get("currency") or ["USD"])[0].upper(), as_of))
        if path == "/api/v1/currency/rate-options/refresh" and method == "POST":
            metrics["bank_rate_refreshes"] += 1
            metrics["last_refreshed_bank"] = (query.get("bank_code") or [None])[0]
            return json_response(route, rate_options((query.get("currency") or ["USD"])[0].upper()))
        if path == "/api/v1/currency/rates/refresh" and method == "POST":
            metrics["nbrb_rate_refreshes"] += 1
            return json_response(route, [])
        if path == "/api/v1/currency/rates/history" and method == "GET":
            metrics["generic_history_calls"] += 1
            return json_response(route, [{"currency": "EUR", "rate": "9.990000", "rate_date": "2026-03-05", "source": "manual"}])
        if path == "/api/v1/currency/rates/history/fill" and method == "POST":
            metrics["history_fill_calls"] += 1
            metrics["historical_nbrb_ready"] = True
            return json_response(route, [{"currency": "EUR", "rate": "2.950000", "rate_date": "2026-03-05", "source": "nbrb_history_unit"}])
        if path == "/api/v1/currency/available-balance" and method == "GET":
            return json_response(route, {
                "currency": (query.get("currency") or ["USD"])[0],
                "as_of": (query.get("as_of") or ["2026-03-05"])[0],
                "available_quantity": "100.000000",
                "current_quantity": "100.000000",
            })
        if path == "/api/v1/currency/trades" and method == "GET":
            trades = currency_overview["recent_trades"]
            return json_response(route, {"items": trades, "total": len(trades), "page": 1, "page_size": 20})
        if path == "/api/v1/currency/performance/history" and method == "GET":
            return json_response(route, {
                "base_currency": "BYN",
                "currency": "USD",
                "date_from": "2026-03-01",
                "date_to": "2026-03-31",
                "points": [
                    {
                        "point_date": "2026-03-06",
                        "book_value": "31.00",
                        "current_value": "31.00",
                        "unrealized_result_value": "0.00",
                        "realized_result_value": "0.00",
                        "total_result_value": "0.00",
                    }
                ],
            })
        if path == "/api/v1/test/money-flow-metrics" and method == "GET":
            return json_response(route, metrics)
        return json_response(route, {"detail": f"Unhandled mock route: {method} {path}"}, status=404)

    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as exc:  # pragma: no cover
            pytest.skip(f"Chromium is not available for Playwright: {exc}")
        device = getattr(request, "param", None)
        options = p.devices["Pixel 7"] if device == "phone" else {}
        if device == "desktop":
            options = {"viewport": {"width": 1440, "height": 900}}
        page = browser.new_page(**options)
        page.route("https://telegram.org/js/telegram-web-app.js", lambda route: route.fulfill(content_type="application/javascript", body=""))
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
        page.route("**/api/v1/**", handler)
        try:
            yield page
        finally:
            browser.close()


def _open_app(page, static_server_url: str):
    page.goto(f"{static_server_url}/static/index.html")
    _login(page)


@pytest.mark.e2e
def test_debt_movement_opens_and_saves_in_operations_even_when_debt_is_hidden(
    static_server_url: str, page_with_money_flow_api_mock,
):
    page = page_with_money_flow_api_mock
    expect = sync_api.expect
    # Closed debts are absent from the default cards endpoint.
    page.route("**/api/v1/debts/cards*", lambda route: route.fulfill(
        content_type="application/json", body="[]",
    ))
    _open_app(page, static_server_url)
    page.click("button[data-section='operations']")
    row = page.locator('#operationsBody [data-money-flow-row-id="debt-repayment:9102"]')
    row.click()
    expect(page.locator("#editModal")).to_be_visible()
    expect(page.locator("#operationsSection")).to_be_visible()
    expect(page.locator("#editDebtMovementContext")).to_have_text("Мне вернули долг · Иван")
    expect(page.locator("#editAmount")).to_have_value("30.00")
    expect(page.locator("#editDate")).to_have_value("2026-03-04")
    expect(page.locator("#editNote")).to_have_value("частично")
    expect(page.locator("#editCurrency")).to_be_disabled()
    expect(page.locator("#editKindSwitch")).to_be_hidden()
    expect(page.locator("#editOperationModeSwitch")).to_be_hidden()
    expect(page.locator("#editCategoryField")).to_be_hidden()
    page.fill("#editAmount", "22")
    page.fill("#editDate", "2026-03-05")
    page.fill("#editNote", "Уточнён возврат")
    with page.expect_response(lambda response: "/movements/repayment/9102" in response.url
                              and response.request.method == "PATCH") as saved:
        page.locator('button[type="submit"][form="editOperationForm"]').click()
    assert saved.value.status == 200
    expect(row).to_contain_text("Уточнён возврат")
    expect(row).to_contain_text("22,00")
    expect(row).to_contain_text("05.03.2026")
    expect(page.locator("#operationsSection")).to_be_visible()
    metrics = page.evaluate("async () => (await fetch('/api/v1/test/money-flow-metrics')).json()")
    assert metrics["movement_updates"] == [{
        "path": "/api/v1/debts/9001/movements/repayment/9102",
        "amount": 22, "event_date": "2026-03-05", "note": "Уточнён возврат",
    }]
    page.click("#closeEditModalBtn")
    # The direct edit action must use the same movement editor, not the whole debt.
    issuance = page.locator('#operationsBody [data-money-flow-row-id="debt-issuance:9101"]')
    expect(issuance.locator("[data-copy-operation-id]")).to_have_count(0)
    page.locator('button[data-open-source-kind="debt"][data-money-flow-id="debt-issuance:9101"]').click()
    expect(page.locator("#editDebtMovementContext")).to_have_text("Я дал в долг · Иван")
    expect(page.locator("#editAmount")).to_have_value("100.00")
    page.click("#closeEditModalBtn")
    # Ordinary operations keep their full editor after closing a debt movement.
    page.locator('#operationsBody [data-money-flow-row-id="operation:1"] td').first.click()
    expect(page.locator("#editModal")).to_be_visible()
    expect(page.locator("#editDebtMovementInfo")).to_be_hidden()
    expect(page.locator("#editCurrency")).to_be_enabled()
    expect(page.locator("#editOperationModeSwitch")).to_be_visible()
    expect(page.locator("#editAmount")).to_have_value("70.00")


@pytest.mark.e2e
@pytest.mark.parametrize("page_with_money_flow_api_mock", ["desktop", "phone"], indirect=True)
def test_operation_number_in_journal_receipt_and_editor(static_server_url, page_with_money_flow_api_mock):
    page = page_with_money_flow_api_mock
    expect = sync_api.expect
    page.add_init_script("""
        window.copies = [];
        Object.defineProperty(navigator, 'clipboard', {value: {
          writeText: async id => { window.copies.push(id); }
        }});
    """)
    _open_app(page, static_server_url)
    page.evaluate("window.App.actions.switchSection('operations')")
    row = page.locator('#operationsBody [data-money-flow-row-id="operation:1"]')
    number = row.locator('[data-copy-operation-id]')
    expect(number).to_have_text("№1")
    expect(page.locator('#operationsBody [data-money-flow-source]:not([data-money-flow-source="operation"]) [data-copy-operation-id]')).to_have_count(0)
    number.locator("svg").click()
    expect(page.locator("#editModal")).to_be_hidden()
    expect(page.locator("#operationReceiptModal")).to_be_hidden()
    assert page.evaluate("window.copies") == ["1"]
    row.locator('[data-receipt-view-id="1"]').click()
    receipt_number = page.locator('#operationReceiptMeta [data-copy-operation-id="1"]')
    expect(receipt_number).to_be_visible()
    receipt_number.press("Enter")
    page.locator("#closeOperationReceiptModalBtn").click()
    row.locator('[data-open-source-kind="operation"]').click()
    edit_number = page.locator('#editModal [data-copy-operation-id="1"]')
    expect(edit_number).to_be_visible()
    edit_number.click()
    assert page.evaluate("window.copies") == ["1", "1", "1"]
    expect(page.locator("#editModal")).to_be_visible()
    assert page.locator("#editModal .panel-head").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    page.locator("#closeEditModalBtn").click()
    page.locator('#operationsBody [data-money-flow-row-id="debt-repayment:9102"]').click()
    expect(page.locator("#editDebtMovementContext")).to_be_visible()
    expect(page.locator("#editModal [data-copy-operation-id]")).to_have_count(0)


@pytest.mark.e2e
def test_denied_clipboard_selects_only_the_operation_id(static_server_url, page_with_money_flow_api_mock):
    page = page_with_money_flow_api_mock
    _open_app(page, static_server_url)
    page.evaluate("window.App.actions.switchSection('operations')")
    page.wait_for_selector('#operationsBody [data-money-flow-source="operation"]')
    page.evaluate("""() => {
        Object.defineProperty(navigator, 'clipboard', {value: {
          writeText: async () => { throw new Error('denied'); }
        }});
        const item = {id: 3591, operation_date: "2026-12-15", kind: "expense", amount: 15.08};
        const core = window.App.core;
        document.querySelector('#operationsBody').replaceChildren(
          core.createOperationRow(item), core.createOperationRow(item, {preview: true}));
    }""")
    button = page.locator("#operationsBody [data-copy-operation-id]")
    sync_api.expect(button).to_have_count(1)
    button.click()
    page.wait_for_function("getSelection().toString() === '3591'")
    sync_api.expect(page.locator("#editModal")).to_be_hidden()


@pytest.mark.e2e
@pytest.mark.parametrize("width", [1280, 430])
def test_operation_direct_actions_edit_and_delete_confirmation(static_server_url, page_with_money_flow_api_mock, width):
    page = page_with_money_flow_api_mock
    page.set_viewport_size({"width": width, "height": 950})
    _open_app(page, static_server_url)
    page.evaluate("window.App.actions.switchSection('operations')")
    row = page.locator('#operationsBody [data-money-flow-row-id="operation:1"]')
    menu = row.locator(".record-icon-actions")
    menu.locator('[data-open-source-kind="operation"]').click()
    sync_api.expect(page.locator("#editModal")).to_be_visible()
    sync_api.expect(page.locator("#editAmount")).to_have_value("70.00")
    page.locator("#closeEditModalBtn").click()
    menu.locator("[data-delete-operation-source-id]").click()
    sync_api.expect(page.locator("#confirmModal")).to_be_visible()
    page.locator("#confirmCancelBtn").click()
    sync_api.expect(row).to_be_visible()


@pytest.mark.e2e
def test_operations_period_popover_changes_period(static_server_url: str, page_with_money_flow_api_mock):
    page = page_with_money_flow_api_mock
    _open_app(page, static_server_url)

    page.click("button[data-section='operations']")
    page.wait_for_selector("#operationsSection:not(.hidden)")
    page.locator("#operationsPeriodTrigger").click()
    page.wait_for_selector("#operationsPeriodPopover:not(.hidden)")
    page.locator("#operationsPeriodPopover [data-operations-period-choice='week']").click()
    page.wait_for_function("() => window.App.state.period === 'week'")

    assert page.evaluate("() => window.App.state.period") == "week"
    assert page.evaluate("() => window.App.state.customDateFrom") == ""
    assert page.evaluate("() => window.App.state.customDateTo") == ""


@pytest.mark.e2e
def test_operations_money_flow_mode_supports_source_filter_and_drilldown(static_server_url: str, page_with_money_flow_api_mock):
    page = page_with_money_flow_api_mock
    _open_app(page, static_server_url)

    page.click("button[data-section='operations']")
    page.wait_for_selector("#operationsSection:not(.hidden)")
    assert page.locator("#operationsModeTabs").count() == 0
    page.wait_for_selector("#operationsSourceTabs")
    page.wait_for_selector("#operationsBody tr")

    table_text = page.locator("#operationsBody").inner_text()
    assert "Я дал в долг" in table_text
    assert "Мне вернули долг" in table_text
    assert "Покупка USD" in table_text

    page.click("#operationsSourceTabs button[data-operations-source='debt']")
    page.wait_for_function(
        """
        () => document.querySelector('#operationsSourceTabs .segmented-btn.active')?.dataset.operationsSource === 'debt'
        """
    )
    page.wait_for_function(
        """
        async () => {
          const response = await fetch('/api/v1/test/money-flow-metrics');
          const payload = await response.json();
          return payload.last_money_flow_source === 'debt';
        }
        """
    )
    debt_only_text = page.locator("#operationsBody").inner_text()
    assert "Я дал в долг" in debt_only_text
    assert "Покупка USD" not in debt_only_text

    page.click("#operationsSourceTabs button[data-operations-source='all']")
    page.wait_for_function(
        """
        () => document.querySelector('#operationsSourceTabs .segmented-btn.active')?.dataset.operationsSource === 'all'
        """
    )
    page.wait_for_function(
        """
        async () => {
          const response = await fetch('/api/v1/test/money-flow-metrics');
          const payload = await response.json();
          return payload.last_money_flow_source === 'all';
        }
        """
    )
    page.click("#operationsCurrencyScopeTabs button[data-operations-currency-scope='foreign']")
    page.wait_for_function(
        """
        () => document.querySelector('#operationsCurrencyScopeTabs .segmented-btn.active')?.dataset.operationsCurrencyScope === 'foreign'
        """
    )
    page.wait_for_function(
        """
        async () => {
          const response = await fetch('/api/v1/test/money-flow-metrics');
          const payload = await response.json();
          return payload.last_money_flow_currency_scope === 'foreign';
        }
        """
    )
    foreign_only_text = page.locator("#operationsBody").inner_text()
    assert "Иностранная операция" in foreign_only_text
    assert "Я дал в долг" not in foreign_only_text

    page.evaluate(
        """
        () => window.App.actions.openMoneyFlowSource({
          sourceKind: 'debt',
          sourceId: '9001',
          mode: 'history',
        })
        """
    )
    page.wait_for_selector("#debtHistoryModal:not(.hidden)")
    assert "Иван" in page.locator("#debtHistoryModal").inner_text()

    page.evaluate(
        """
        () => window.App.actions.openMoneyFlowSource({
          sourceKind: 'fx',
          sourceId: '7001',
        })
        """
    )
    page.wait_for_selector("#currencySection:not(.hidden)")
    page.wait_for_selector("#createModal:not(.hidden)")
    assert page.locator("#createTitle").inner_text().strip() == "Редактировать обмен"
    assert page.locator("#currencyAsset").input_value() == "USD"


@pytest.mark.e2e
def test_operations_receipt_chip_opens_same_positions_modal_as_kebab(
    static_server_url: str,
    page_with_money_flow_api_mock,
):
    page = page_with_money_flow_api_mock
    _open_app(page, static_server_url)

    page.click("button[data-section='operations']")
    page.wait_for_selector("#operationsSection:not(.hidden)")
    receipt_chip = page.locator(
        "#operationsBody tr[data-money-flow-source='operation'][data-money-flow-source-id='1'] "
        ".operation-category-stack button[data-receipt-view-id='1']"
    )
    receipt_chip.click()

    page.wait_for_selector("#operationReceiptModal:not(.hidden)")
    assert "Кофе" in page.locator("#operationReceiptModal").inner_text()


@pytest.mark.e2e
def test_operation_row_shows_receipt_categories_discount_and_clean_source(
    static_server_url: str,
    page_with_money_flow_api_mock,
):
    page = page_with_money_flow_api_mock
    _open_app(page, static_server_url)

    page.click("button[data-section='operations']")
    page.wait_for_selector("#operationsSection:not(.hidden)")
    row = page.locator(
        "#operationsBody tr[data-money-flow-source='operation'][data-money-flow-source-id='1']"
    )
    context = row.locator('td[data-label="Контекст"]')
    source = row.locator('td[data-label="Источник"]')

    assert "Напитки" in (context.text_content() or "")
    assert "Перекус" in (context.text_content() or "")
    assert "Фрукты" in (context.text_content() or "")
    assert "Скидка чека −6.7%" in (context.text_content() or "")
    assert row.get_attribute("data-money-flow-source") == "operation"
    assert "Из плана #77" in (source.text_content() or "")
    assert "Без категории" not in (source.text_content() or "")


@pytest.mark.e2e
def test_edit_operation_header_exposes_receipt_positions_action(
    static_server_url: str,
    page_with_money_flow_api_mock,
):
    page = page_with_money_flow_api_mock
    _open_app(page, static_server_url)

    page.evaluate(
        """
        async () => {
          const item = await window.App.core.requestJson('/api/v1/operations/1', {
            headers: window.App.core.authHeaders(),
          });
          await window.App.getRuntimeModule('operation-modal').openEditModal(item);
        }
        """
    )
    page.wait_for_selector("#editModal:not(.hidden)")
    expect_positions = page.locator("#editModalReceiptBtn")
    assert expect_positions.is_visible()
    assert expect_positions.get_attribute("title") == "Позиции"

    expect_positions.click()
    page.wait_for_selector("#operationReceiptModal:not(.hidden)")
    assert "Кофе" in page.locator("#operationReceiptModal").inner_text()


@pytest.mark.e2e
def test_saved_bank_operation_keeps_snapshot_until_explicit_refresh(
    static_server_url: str,
    page_with_money_flow_api_mock,
):
    page = page_with_money_flow_api_mock
    _open_app(page, static_server_url)

    page.evaluate(
        """
        async () => {
          await window.App.getRuntimeModule('operation-modal').openEditModal({
            id: 42,
            kind: 'expense',
            amount: '63.60',
            original_amount: '20.00',
            currency: 'USD',
            base_currency: 'BYN',
            fx_rate: '3.180000',
            fx_rate_source: 'bank',
            fx_bank_code: 'technobank',
            fx_bank_name: 'Технобанк',
            fx_bank_channel: 'cash',
            fx_rate_kind: 'sell',
            fx_rate_scale: 1,
            fx_rate_display: '3.180000',
            fx_quoted_at: '2026-03-05T09:00:00Z',
            fx_fetched_at: '2026-03-05T09:01:00Z',
            fx_rate_stale: true,
            fx_payment_mode: 'foreign_balance',
            operation_date: '2026-03-05',
            category_id: null,
            note: 'Сохранённая операция в USD',
            receipt_items: [],
            fx_settlement: null,
          });
        }
        """
    )
    page.wait_for_selector("#editModal:not(.hidden)")
    page.wait_for_selector("#editFxRateField:not(.hidden)")
    page.wait_for_function("() => document.querySelector('#editFxBankOptions')?.textContent.includes('Технобанк')")
    assert page.locator("#editCurrency").input_value() == "USD"
    assert page.locator("#editFxRateSource").input_value() == "bank"
    assert page.locator("#editFxRate").input_value() == "3.1800"
    assert page.locator("#editFxSettlementBlock").is_hidden()
    assert "Продажа банком" in page.locator("#editFxRateMeta").inner_text()
    assert "наличные" in page.locator("#editFxRateMeta").inner_text()
    assert "котировка устарела" in page.locator("#editFxRateMeta").inner_text()

    page.fill("#editAmount", "25")
    page.fill("#editNote", "Меняется только сумма и комментарий")
    frozen_payload = page.evaluate(
        "() => window.App.getRuntimeModule('operation-modal').getOperationFxPolicyPayload('edit', { isPlan: false })"
    )
    assert frozen_payload == {
        "fx_rate_source": "bank",
        "fx_bank_code": "technobank",
        "fx_bank_channel": "cash",
        "fx_rate_kind": "sell",
        "fx_payment_mode": "valuation",
        "fx_manual_rate": None,
        "fx_refresh_rate": False,
    }
    assert page.locator("#editFxRate").input_value() == "3.1800"

    assert page.locator("#editFxPaymentModeSwitch").count() == 0

    page.evaluate(
        """
        () => {
          const core = window.App.core;
          const originalRequest = core.requestJson;
          window.__restoreBankRefreshRequest = () => { core.requestJson = originalRequest; };
          core.requestJson = (url, options) => {
            if (String(url).includes('/currency/rate-options/refresh?')) {
              return Promise.resolve({
                currency: 'USD', base_currency: 'BYN', display_scale: 1,
                nbrb_rate: null,
                bank_rates: [{
                  bank_code: 'technobank', bank_name: 'Технобанк', currency: 'USD', base_currency: 'BYN', scale: 1,
                  buy_rate: '3.120000', sell_rate: '3.240000', buy_unit_rate: '3.120000', sell_unit_rate: '3.240000',
                  channel: 'cash', channel_label: 'наличные', quoted_at: '2026-03-05T09:00:00Z',
                  fetched_at: '2026-03-05T09:01:00Z', stale: true,
                }],
                providers: [{ bank_code: 'technobank', bank_name: 'Технобанк', channel: 'cash', channel_label: 'наличные', has_quote: true }],
              });
            }
            return originalRequest(url, options);
          };
        }
        """
    )
    page.click("#editFxRateRefreshBtn")
    page.wait_for_function("() => document.querySelector('#editFxRateHint')?.textContent.includes('Сохранённый курс не изменён')")
    assert page.locator("#editFxRate").input_value() == "3.1800"
    rejected_refresh_payload = page.evaluate(
        "() => window.App.getRuntimeModule('operation-modal').getOperationFxPolicyPayload('edit', { isPlan: false })"
    )
    assert rejected_refresh_payload["fx_refresh_rate"] is False
    page.evaluate("() => window.__restoreBankRefreshRequest()")

    page.click("#editFxRateRefreshBtn")
    page.wait_for_function("() => document.querySelector('#editFxRate')?.value === '3.3000'")
    assert "котировка устарела" not in page.locator("#editFxRateMeta").inner_text()
    refreshed_payload = page.evaluate(
        "() => window.App.getRuntimeModule('operation-modal').getOperationFxPolicyPayload('edit', { isPlan: false })"
    )
    assert refreshed_payload["fx_refresh_rate"] is True
    assert refreshed_payload["fx_bank_channel"] == "cash"
    refresh_metrics = page.evaluate(
        "async () => (await fetch('/api/v1/test/money-flow-metrics')).json()"
    )
    assert refresh_metrics["bank_rate_refreshes"] == 1
    assert refresh_metrics["last_refreshed_bank"] == "technobank"

    page.evaluate("() => window.App.getRuntimeModule('operation-modal').setOperationKind('edit', 'income')")
    assert page.locator("#editFxRateKind").input_value() == "buy"
    assert "Покупка банком" in page.locator("#editFxRateMeta").inner_text()

    desktop_geometry = page.evaluate(
        """
        () => {
          const card = document.querySelector('#editModal .modal-card');
          const policy = document.querySelector('#editFxRateField');
          return {
            pageOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
            cardOverflow: card.scrollWidth > card.clientWidth + 1,
            policyInside: policy.getBoundingClientRect().right <= card.getBoundingClientRect().right + 1,
          };
        }
        """
    )
    assert desktop_geometry == {"pageOverflow": False, "cardOverflow": False, "policyInside": True}

    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(100)
    mobile_geometry = page.evaluate(
        """
        () => {
          const card = document.querySelector('#editModal .modal-card');
          const policy = document.querySelector('#editFxRateField');
          return {
            pageOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
            cardOverflow: card.scrollWidth > card.clientWidth + 1,
            policyInside: policy.getBoundingClientRect().right <= card.getBoundingClientRect().right + 1,
          };
        }
        """
    )
    assert mobile_geometry == {"pageOverflow": False, "cardOverflow": False, "policyInside": True}


@pytest.mark.e2e
def test_legacy_rub_operation_hydrates_as_saved_manual_rate_per_100(
    static_server_url: str,
    page_with_money_flow_api_mock,
):
    page = page_with_money_flow_api_mock
    _open_app(page, static_server_url)

    page.evaluate(
        """
        async () => {
          await window.App.getRuntimeModule('operation-modal').openEditModal({
            id: 43,
            kind: 'expense',
            amount: '35.60',
            original_amount: '1000.00',
            currency: 'RUB',
            base_currency: 'BYN',
            fx_rate: '0.035600',
            fx_rate_source: null,
            operation_date: '2026-03-05',
            category_id: null,
            note: 'Историческая операция в RUB',
            receipt_items: [],
            fx_settlement: null,
          });
        }
        """
    )
    page.wait_for_selector("#editFxRateField:not(.hidden)")
    assert page.locator("#editFxRateSource").input_value() == "manual"
    assert page.locator("#editFxRateLabel").inner_text() == "Курс BYN за 100 RUB"
    assert page.locator("#editFxRate").input_value() == "3.5600"

    context = page.evaluate(
        "() => window.App.getRuntimeModule('operation-modal').getOperationCurrencyContext('edit')"
    )
    assert context["scale"] == 100
    assert context["fxRate"] == pytest.approx(0.0356)
    payload = page.evaluate(
        "() => window.App.getRuntimeModule('operation-modal').getOperationFxPolicyPayload('edit', { isPlan: false })"
    )
    assert payload["fx_rate_source"] == "manual"
    assert payload["fx_manual_rate"] == "3.560000"
    assert payload["fx_refresh_rate"] is False


@pytest.mark.e2e
def test_new_foreign_operation_defaults_to_nbrb_and_ignores_stale_currency_response(
    static_server_url: str,
    page_with_money_flow_api_mock,
):
    page = page_with_money_flow_api_mock
    _open_app(page, static_server_url)
    page.evaluate("() => window.App.getRuntimeModule('operation-modal').openCreateModal()")
    page.wait_for_selector("#createModal:not(.hidden)")

    page.evaluate(
        """
        () => {
          const core = window.App.core;
          const originalRequest = core.requestJson;
          window.__restoreFxRequest = () => { core.requestJson = originalRequest; };
          const options = (currency, rate) => ({
            currency,
            base_currency: 'BYN',
            display_scale: 1,
            nbrb_rate: { rate, unit_rate: rate, scale: 1, rate_date: '2026-08-19', source: 'nbrb_auto_unit' },
            bank_rates: [{
              bank_code: 'technobank', bank_name: 'Технобанк', currency, base_currency: 'BYN', scale: 1,
              buy_rate: '3.120000', sell_rate: '3.250000', buy_unit_rate: '3.120000', sell_unit_rate: '3.250000',
              channel: 'cash', channel_label: 'наличные', quoted_at: '2026-08-19T08:00:00Z',
              fetched_at: '2026-08-19T08:01:00Z', stale: false,
            }],
            providers: [{ bank_code: 'technobank', bank_name: 'Технобанк', channel: 'cash', channel_label: 'наличные', has_quote: true }],
          });
          let resolveEur;
          const eurPromise = new Promise((resolve) => { resolveEur = resolve; });
          window.__resolveDelayedEur = () => resolveEur(options('EUR', '3.490000'));
          core.requestJson = (url, requestOptions) => {
            if (String(url).includes('/currency/rate-options?')) {
              if (String(url).includes('currency=EUR')) return eurPromise;
              if (String(url).includes('currency=USD')) return Promise.resolve(options('USD', '3.110000'));
            }
            return originalRequest(url, requestOptions);
          };
          const currency = document.querySelector('#opCurrency');
          currency.value = 'EUR';
          currency.dispatchEvent(new Event('change', { bubbles: true }));
          currency.value = 'USD';
          currency.dispatchEvent(new Event('change', { bubbles: true }));
        }
        """
    )
    page.wait_for_function(
        "() => document.querySelector('#opCurrency')?.value === 'USD' && document.querySelector('#opFxRate')?.value === '3.1100'"
    )
    assert page.locator("#opFxRateSource").input_value() == "nbrb"

    page.evaluate("() => window.__resolveDelayedEur()")
    page.wait_for_timeout(100)
    assert page.locator("#opCurrency").input_value() == "USD"
    assert page.locator("#opFxRate").input_value() == "3.1100"

    page.click('#opFxRateSourceSwitch button[data-fx-rate-source="bank"]')
    page.wait_for_function("() => document.querySelector('#opFxRate')?.value === '3.2500'")
    payload = page.evaluate(
        "() => window.App.getRuntimeModule('operation-modal').getOperationFxPolicyPayload('create', { isPlan: false })"
    )
    assert payload == {
        "fx_rate_source": "bank",
        "fx_bank_code": "technobank",
        "fx_bank_channel": "cash",
        "fx_rate_kind": "sell",
        "fx_payment_mode": "valuation",
        "fx_manual_rate": None,
    }
    page.evaluate("() => window.__restoreFxRequest()")


@pytest.mark.e2e
def test_past_nbrb_preview_uses_as_of_option_and_ignores_manual_history_row(
    static_server_url: str,
    page_with_money_flow_api_mock,
):
    page = page_with_money_flow_api_mock
    _open_app(page, static_server_url)
    page.evaluate("() => window.App.getRuntimeModule('operation-modal').openCreateModal()")
    page.wait_for_selector("#createModal:not(.hidden)")
    page.fill("#opDate", "2026-03-05")
    page.select_option("#opCurrency", "EUR")

    page.wait_for_function("() => document.querySelector('#opFxRate')?.value === '2.9500'")
    assert page.locator("#opFxRateSource").input_value() == "nbrb"
    assert "05.03.2026" in page.locator("#opFxRateMeta").inner_text()
    payload = page.evaluate(
        "() => window.App.getRuntimeModule('operation-modal').getOperationFxPolicyPayload('create', { isPlan: false })"
    )
    assert payload["fx_rate_source"] == "nbrb"
    assert payload["fx_manual_rate"] is None

    metrics = page.evaluate("async () => (await fetch('/api/v1/test/money-flow-metrics')).json()")
    assert metrics["last_rate_options_as_of"] == "2026-03-05"
    assert metrics["history_fill_calls"] == 1
    assert metrics["generic_history_calls"] == 0


@pytest.mark.e2e
@pytest.mark.parametrize('width',[320,390,800,1440])
def test_compact_debt_movement_date_is_readable_and_controls_fit(static_server_url,page_with_money_flow_api_mock,width):
    page=page_with_money_flow_api_mock
    page.set_viewport_size({'width':width,'height':950})
    _open_app(page,static_server_url)
    page.evaluate("window.App.getRuntimeModule('debt-movement-editor').open(9001,'debt-repayment:9102')")
    sync_api.expect(page.locator('#editModal')).to_be_visible()
    page.locator('#editDate').fill('2026-10-25')
    date = page.locator('#editDate')
    date_box = date.bounding_box()
    assert date.evaluate('''n=>{
      const s=getComputedStyle(n),c=document.createElement('canvas').getContext('2d');c.font=s.font;
      return n.clientWidth-parseFloat(s.paddingLeft)-parseFloat(s.paddingRight)>=c.measureText('25.10.2026').width+12;
    }''')
    amount=page.locator('#editAmountCompound').bounding_box()
    assert amount['y']>=date_box['y']+date_box['height']+4
    for button in page.locator('#editDateField button').all():
        if not button.is_visible():
            continue
        b=button.bounding_box()
        assert b['x']>=date_box['x']+4 and b['x']+b['width']<=date_box['x']+date_box['width']-4
        assert b['y']>=date_box['y']+3 and b['y']+b['height']<=date_box['y']+date_box['height']-3
    if page.locator('#editDateField .date-step-btn-next').is_visible():
        page.locator('#editDateField .date-step-btn-next').click()
        sync_api.expect(date).to_have_value('2026-10-26')
    card=page.locator('#editModal .operation-modal-card')
    assert card.evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    page.screenshot(path=f'/tmp/fa-debt-movement-date-{width}.png')


@pytest.mark.e2e
def test_search_shows_receipt_shop_once_and_one_reset(static_server_url, page_with_money_flow_api_mock):
    page = page_with_money_flow_api_mock
    _open_app(page, static_server_url)
    page.click("button[data-section='operations']")
    search = page.locator("#filterQ")
    search.fill("Кофейня")
    matched = page.locator("#operationsBody [data-operation-row-id='1'] .mobile-note-cell")
    page.wait_for_function("""() => document.querySelector('#operationsBody [data-operation-row-id="1"] .mobile-note-cell')?.textContent.includes('Магазин')""")
    assert matched.inner_text().count("Кофейня") == 1
    search.fill("cafe-0007")
    sync_api.expect(matched).to_contain_text("В чеке · Сэндвич")
    page.locator("#operationsBody button[data-receipt-view-id='1']").first.click()
    found = page.locator("#operationReceiptItems [data-matched-product]")
    sync_api.expect(found).to_have_count(1)
    sync_api.expect(found).to_contain_text("Сэндвич")
    page.locator("#closeOperationReceiptModalBtn").click()
    reset = page.locator("#resetOperationsFiltersBtn")
    sync_api.expect(reset).to_have_accessible_name("Сбросить фильтры и поиск")
    reset.click()
    assert search.input_value() == ""
    assert reset.is_disabled()
    page.click("#operationsSourceTabs button[data-operations-source='debt']")
    assert reset.is_enabled()
    reset.click()
    page.wait_for_selector('#operationsSourceTabs button.active[data-operations-source=all]')


@pytest.mark.e2e
@pytest.mark.parametrize(("page_with_money_flow_api_mock", "width"), [
    ("desktop", 1440), ("desktop", 820), ("phone", 390),
], indirect=["page_with_money_flow_api_mock"])
def test_journal_long_comments_keep_columns_and_links(static_server_url, page_with_money_flow_api_mock, width, tmp_path):
    page = page_with_money_flow_api_mock
    page.set_viewport_size({"width": width, "height": 900})
    expect = sync_api.expect
    url = "https://shop.example/product/" + "cable-adapters-" * 9 + "sku-1895/?color=black&size=1"
    note = "Кабель для поездок. " * 7 + "\nНомер заказа <" + "1234567890" * 9 + ">"
    common = {"source_kind": "operation", "flow_direction": "outflow", "event_date": "2026-11-23",
              "currency": "BYN", "base_currency": "BYN", "original_amount": "15.87", "amount": "15.87",
              "category_name": "Электроника и аксессуары", "note": "Заказ"}
    items = [{**common, "id": f"operation:{i}", "source_id": i} for i in (1, 2)]
    items[0]["receipt_items"] = [{"name": "Кабель", "shop_name": "Магазин",
                                  "category_name": common["category_name"], "quantity": "1", "unit_price": "15.87",
                                  "line_total": "15.87"}]
    items[0]["tags"] = ["поездки"]
    page.route("**/api/v1/operations/money-flow?*", lambda route: route.fulfill(
        json={"items": items, "total": len(items), "page": 1, "page_size": 20},
    ))
    _open_app(page, static_server_url)
    if page.locator("#mobileNavToggleBtn").is_visible():
        page.locator("#mobileNavToggleBtn").click()
    page.locator("button[data-section='operations']").click()
    row = page.locator("#operationsBody [data-operation-row-id='1']")
    other_note = page.locator("#operationsBody [data-operation-row-id='2'] .mobile-note-cell")
    # The cell also holds the hidden activity counter until the first note.
    expect(other_note).to_have_text("Заказ", use_inner_text=True)
    page.evaluate("document.fonts.ready")
    widths = "tr => Array.from(tr.cells, cell => cell.getBoundingClientRect().width)"
    before = row.evaluate(widths)

    items[0]["note"], items[1]["note"] = url, note
    page.locator("#operationsSourceTabs [data-operations-source='operation']").click()
    link = row.get_by_role("link", name="shop.example", exact=True)
    expect(link).to_have_attribute("href", url)
    expect(link).to_have_attribute("title", url)
    expect(row.get_by_role("button", name="#поездки")).to_be_visible()
    text = other_note.locator(".operation-comment-text")
    assert text.text_content() == note
    assert text.evaluate("el => el.getClientRects().length > 2")
    assert row.evaluate(widths) == pytest.approx(before, abs=1)
    assert other_note.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    table_wrap = page.locator("#operationsSection .table-wrap")
    assert table_wrap.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    table_wrap.screenshot(path=tmp_path / f"journal-notes-{width}.png", scale="css")

    page.context.route("https://shop.example/**", lambda route: route.fulfill(body="Товар"))
    with page.expect_popup() as opened:
        link.click()
    opened.value.wait_for_url(url)
    opened.value.close()
    expect(page.locator("#editModal")).to_be_hidden()
    page.locator("#filterQ").fill("sku-1895")
    matched_link = row.get_by_role("link")
    expect(matched_link.locator("mark")).to_have_text("sku-1895")
    expect(matched_link).to_have_attribute("href", url)
    assert table_wrap.evaluate("el => el.scrollWidth <= el.clientWidth + 1")


@pytest.mark.e2e
@pytest.mark.parametrize("page_with_money_flow_api_mock", ["desktop", "phone"], indirect=True)
def test_historical_card_expense_keeps_receipt_currency_in_editor(static_server_url, page_with_money_flow_api_mock):
    page = page_with_money_flow_api_mock
    _open_app(page, static_server_url)
    page.evaluate("""() => window.App.getRuntimeModule('operation-modal').openEditModal({
        id: 43, kind: 'expense', amount: '30.00', original_amount: '10.00', currency: 'USD',
        base_currency: 'BYN', receipt_currency: 'BYN', fx_payment_mode: 'valuation',
        fx_rate: '3.000000', fx_rate_source: 'manual', fx_rate_date: '2026-03-05', operation_date: '2026-03-05',
        receipt_items: [{name: 'Товар', shop_name: 'Магазин', quantity: '1', unit_price: '30.00', line_total: '30.00'}]
    })""")
    expect = sync_api.expect
    expect(page.locator("#editAmount")).to_have_value("10.00")
    expect(page.locator("#editCurrency")).to_have_value("USD")
    expect(page.locator("#editAmountCompound #editCurrency")).to_be_visible()
    expect(page.locator("#editReceiptItemsList [data-receipt-currency-slot]").first).to_have_text("BYN")
    expect(page.locator("#editFxComputedAmount")).to_contain_text("30,00")
    expect(page.locator("#editModal .operation-payment-details")).to_have_count(0)
    writes = []
    def capture(route):
        writes.append(route.request.post_data_json)
        route.fulfill(status=200, content_type="application/json", body='{"id":43}')
    page.route("**/api/v1/operations/43", capture)
    with page.expect_response(lambda response: response.url.endswith("/api/v1/operations/43")
                              and response.request.method == "PATCH") as saved:
        page.locator("#submitEditOperationBtn").click()
    assert saved.value.ok
    assert len(writes) == 1
    payload = writes[0]
    assert payload["currency"] == "USD" and float(payload["amount"]) == 10
    assert float(payload["receipt_items"][0]["unit_price"]) == 30
    assert payload["fx_payment_mode"] == "valuation" and not payload.get("fx_settlement")


@pytest.fixture
def receipt_ledger():
    from tests.api.test_operations_api import _client_lifecycle

    yield from _client_lifecycle()


@pytest.mark.e2e
@pytest.mark.parametrize("page_with_money_flow_api_mock", ["desktop", "phone"], indirect=True)
def test_find_old_receipt_and_open_matching_line(static_server_url, page_with_money_flow_api_mock, receipt_ledger):
    page = page_with_money_flow_api_mock
    shop = "Пекарня у дома"
    catalog_name = "Хлеб ржаной"
    printed_name = "Буханка <Бородинская>"
    product = receipt_ledger.post("/api/v1/operations/catalog-products", json={"name": catalog_name})
    assert product.status_code == 201
    lines = [{"name": f"Позиция {i}", "shop_name": shop, "quantity": "1", "unit_price": "1.00"} for i in range(16)]
    lines.append({**lines[0], "name": printed_name, "product_id": product.json()["id"], "unit_price": "2.50"})
    saved = receipt_ledger.post("/api/v1/operations", json={
        "kind": "expense", "operation_date": "2020-04-05", "receipt_items": lines,
    })
    assert saved.status_code == 201, saved.text
    operation_id = saved.json()["id"]

    def journal_read(route):
        url = urlparse(route.request.url)
        response = receipt_ledger.get(url.path + "?" + url.query)
        route.fulfill(status=response.status_code, content_type="application/json", body=response.content)

    page.route("**/api/v1/operations/money-flow*", journal_read)
    page.route("**/api/v1/operations/money-flow/summary*", journal_read)
    detail_requests = []
    page.on("request", lambda req: detail_requests.append(req.url) if urlparse(req.url).path == f"/api/v1/operations/{operation_id}" else None)
    _open_app(page, static_server_url)
    phone = page.evaluate("navigator.maxTouchPoints > 0")
    if phone:
        page.locator("#mobileNavToggleBtn").tap()
    page.locator("button[data-section='operations']").click()
    search = page.get_by_role("textbox", name="Поиск по магазину, товару, комментарию, штрихкоду или артикулу")
    search.fill("Бородинская")
    page.get_by_role("button", name="Искать за всё время").click()
    row = page.locator(f"#operationsBody tr[data-operation-row-id='{operation_id}']")
    expect = sync_api.expect
    expect(row.locator(".receipt-search-preview mark")).to_have_text("Бородинская")
    expect(row.locator(".mobile-note-cell")).to_contain_text(shop)
    button = row.get_by_role("button", name="Открыть чек")
    if phone:
        assert button.bounding_box()["height"] >= 44
        button.tap()
    else:
        button.focus()
        page.keyboard.press("Enter")
    modal = page.locator("#operationReceiptModal")
    match = modal.locator("[data-matched-product]")
    expect(match).to_be_focused()
    expect(match).to_be_in_viewport(ratio=0.9)
    expect(match.locator(".operation-receipt-title strong")).to_have_text(printed_name)
    expect(modal.locator(".operation-receipt-item")).to_have_count(len(lines))
    expect(modal.locator("#operationReceiptMeta")).to_contain_text("05.04.2020")
    assert modal.locator(".modal-card").evaluate("n => n.scrollWidth <= n.clientWidth + 1")
    page.keyboard.press("Escape")
    expect(button).to_be_focused()
    expect(search).to_have_value("Бородинская")

    search.fill(catalog_name)
    expect(row.locator(".receipt-search-preview mark")).to_have_text(catalog_name)
    row.locator(".mobile-note-cell").click()
    expect(match.locator("mark")).to_have_text(catalog_name)
    modal.get_by_role("button", name="Закрыть").click()
    search.fill(shop)
    expect(row.locator(".receipt-search-preview mark")).to_have_text(shop)
    row.get_by_role("button", name="Открыть чек").click()
    expect(modal.locator("#operationReceiptMeta mark")).to_have_text(shop)
    expect(modal.locator(".operation-receipt-item").first).to_be_in_viewport()
    assert not detail_requests


def _open_journal_tag(page, static_server_url, receipt_ledger, operation_id, tag):
    def read_from_ledger(route):
        url = urlparse(route.request.url)
        response = receipt_ledger.get(url.path + "?" + url.query)
        route.fulfill(status=response.status_code, content_type="application/json", body=response.content)

    for path in ("money-flow*", "money-flow/summary*", "purpose-tags/summary?*"):
        page.route("**/api/v1/operations/" + path, read_from_ledger)
    _open_app(page, static_server_url)
    phone = page.evaluate("navigator.maxTouchPoints > 0")
    if phone:
        page.locator("#mobileNavToggleBtn").tap()
    page.locator("button[data-section='operations']").click()
    page.get_by_role("textbox", name="Поиск по магазину, товару, комментарию, штрихкоду или артикулу").fill("#" + tag)
    chip = page.locator(f"#operationsBody tr[data-operation-row-id='{operation_id}'] button[data-purchase-tag]").first
    search_all = page.get_by_role("button", name="Искать за всё время")
    chip.or_(search_all).first.wait_for()
    if search_all.is_visible():
        search_all.click()
    chip.click()
    return chip, phone, page.get_by_role("dialog", name="Сводка по тегу #" + tag)


@pytest.mark.e2e
@pytest.mark.parametrize("page_with_money_flow_api_mock", ["desktop", "phone"], indirect=True)
def test_shared_tag_balance_from_journal(static_server_url, page_with_money_flow_api_mock, receipt_ledger, tmp_path):
    page = page_with_money_flow_api_mock
    tag = "совместная-поездка"
    fields = {"kind": "expense", "operation_date": "2026-12-25", "tags": [tag]}
    ops = "/api/v1/operations"
    receipt = receipt_ledger.post(ops, json={
        **fields, "currency": "RUB", "fx_rate": "0.036641", "note": "Общий обед",
        "receipt_items": [{"name": "Обед", "quantity": 2, "unit_price": 500,
                           "debt_shares": [{"counterparty": "Ира", "quantity": 1, "amount": 500}]}],
    })
    assert receipt.status_code == 201, receipt.text
    assert receipt_ledger.post(ops, json={**fields, "note": "Такси", "amount": 25}).is_success
    chip, phone, dialog = _open_journal_tag(page, static_server_url, receipt_ledger, receipt.json()["id"], tag)
    expect = sync_api.expect
    if phone:
        page.set_viewport_size({"width": 320, "height": 640})
    for label, value in [("Всего оплатил", "61,64"), ("Моя часть", "43,32")]:
        metric = dialog.locator(".tag-result").filter(has_text=label)
        expect(metric.locator(".tag-net")).to_contain_text(value)
        expect(metric.locator("small")).to_contain_text("25,00")
    expect(dialog.locator(".tag-entry").filter(has_text="Общий обед")).to_contain_text("Моя часть 500,00")
    expect(dialog.locator(".tag-entry").filter(has_text="Такси")).not_to_contain_text("Моя часть")
    expect(dialog.get_by_text("По курсам на даты операций")).to_be_visible()
    assert dialog.evaluate("d => [...d.querySelectorAll('div,section,li')].every(n => n.scrollWidth <= n.clientWidth + 1)")
    dialog.screenshot(path=tmp_path / ("shared-phone.png" if phone else "shared-desktop.png"))
    page.keyboard.press("Escape")
    assert receipt_ledger.post(ops, json={**fields, "kind": "income", "amount": 50}).is_success
    chip.click()
    expect(dialog.locator(".tag-shared-income")).to_contain_text("Итог по моей части · +6,68")


@pytest.mark.e2e
@pytest.mark.parametrize("page_with_money_flow_api_mock", ["desktop", "phone"], indirect=True)
def test_tag_balance_from_journal(static_server_url, page_with_money_flow_api_mock, receipt_ledger, tmp_path):
    page = page_with_money_flow_api_mock
    tag = "др-2026"
    ops = "/api/v1/operations"

    def post(kind, day, **fields):
        response = receipt_ledger.post(ops, json={"kind":kind, "operation_date":day, **fields})
        assert response.status_code == 201, response.text
        return response.json()["id"]

    gift_id = post("income", "2026-11-20", amount="100.00", note="Подарок на день рождения", tags=[tag])
    for day, note, amount in [
        ("20", "Такси за заказом", "22.49"), ("19", "Украшения для праздника", "40.00"),
        ("18", "Белая футболка с печатью на заказ, размер XL, печать на хлопке", "57.50"),
        ("17", "Футболка с принтом", "44.72"), ("16", "Подарочная футболка", "34.30"),
    ]:
        post("expense", "2026-11-" + day, amount=amount, note=note, tags=[tag])
    post("expense", "2026-11-11", receipt_items=[
        {"name":"Фотобумага", "quantity":1, "unit_price":"71.73", "tags":[tag]},
        {"name":"Кабель", "quantity":1, "unit_price":"10.00"},
    ])
    chip, phone, dialog = _open_journal_tag(page, static_server_url, receipt_ledger, gift_id, tag)
    expect = sync_api.expect
    expect(dialog.locator(".tag-net")).to_contain_text("−170,74")
    expect(dialog.get_by_role("heading", name="Итог · расход")).to_be_visible()
    expect(dialog.locator(".tag-breakdown")).to_contain_text("100,00")
    expect(dialog.locator(".tag-breakdown")).to_contain_text("270,74")
    expect(dialog.locator(".tag-entry")).to_have_count(7)
    expect(dialog.locator(".tag-entry").filter(has_text="Подарок на день рождения")).to_contain_text("+100,00")
    expect(dialog.locator(".tag-entry").filter(has_text="Фотобумага")).to_contain_text("−71,73")
    expect(dialog.get_by_text("Запланировано")).to_have_count(0)
    if phone:
        page.set_viewport_size({"width":320, "height":640})
    assert dialog.evaluate("""d => {
      const b = d.querySelector('.tag-dialog-body');
      const r = d.getBoundingClientRect();
      return b.scrollWidth <= b.clientWidth + 1 && r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight;
    }""")
    dialog.screenshot(path=tmp_path / ("tag-phone.png" if phone else "tag-desktop.png"))
    dialog.locator(".tag-dialog-body").evaluate("b => b.scrollTop = b.scrollHeight")
    expect(dialog.get_by_role("button", name="Закрыть сводку", exact=True)).to_be_in_viewport()
    page.keyboard.press("Escape")
    expect(chip).to_be_focused()

    post("income", "2026-11-21", amount="170.74", tags=[tag])
    chip.click()
    expect(dialog.get_by_role("heading", name="Нулевой баланс")).to_be_visible()
    expect(dialog.locator(".tag-net")).to_contain_text("0,00")
    dialog.get_by_role("button", name="Закрыть сводку", exact=True).click()
    post("income", "2026-11-21", amount="1.00", tags=[tag])
    chip.click()
    expect(dialog.get_by_role("heading", name="Итог · доход")).to_be_visible()
    expect(dialog.locator(".tag-net")).to_contain_text("+1,00")


@pytest.mark.e2e
def test_journal_controls_fit_panel_and_share_sorting(static_server_url, page_with_money_flow_api_mock):
    page = page_with_money_flow_api_mock
    page.set_viewport_size({"width": 1497, "height": 850})
    _open_app(page, static_server_url)
    page.click("button[data-section='operations']")
    page.wait_for_selector("#operationsBody tr")
    page.evaluate("document.fonts.ready")
    expect = sync_api.expect
    reset = page.locator("#resetOperationsFiltersBtn")
    expect(reset).to_be_hidden()
    exchange = page.locator("#operationsSourceTabs [data-operations-source=fx]")
    tip = page.locator(".quick-tip.is-visible")
    exchange.hover()
    assert tip.text_content(timeout=500) == "Обмены валют"
    assert tip.evaluate("el => getComputedStyle(el).transitionDelay.split(',').every(d => !parseFloat(d))")
    page.keyboard.press("Escape")
    expect(tip).to_have_count(0)
    page.mouse.move(1, 1)
    page.locator("#operationsSourceTabs [data-operations-source=debt]").focus()
    page.keyboard.press("Tab")
    expect(exchange).to_be_focused()
    expect(tip).to_have_text("Обмены валют")
    page.keyboard.press("Tab")
    expect(tip).to_have_text("Все валюты")
    page.locator("#kindFilters [data-kind=expense] svg").click()
    expect(page.locator("#kindFilters [data-kind=expense]")).to_have_attribute("aria-pressed", "true")
    expect(reset).to_be_visible()
    expect(page.locator("#kindFilters svg")).to_have_count(2)

    for width in (1920, 1497, 1440, 1280, 1180, 1100, 1024, 900, 854, 820, 768, 641, 640, 430, 390, 360, 320):
        page.set_viewport_size({"width": width, "height": 875})
        result = page.locator("#operationsSection").evaluate("""section => {
          const q = selector => section.querySelector(selector);
          const rect = selector => q(selector).getBoundingClientRect();
          const grid = q('.operations-controls-grid');
          const fields = ['.period-control', '#kindFilters', '#operationsSourceTabs', '#operationsCurrencyScopeTabs'];
          const rows = fields.map(s => Math.round(rect(s).top));
          const checking = section.querySelectorAll('.operations-controls-grid, .operations-control-card, .operations-search-row, .operations-summary-grid, .segmented-btn, .table-wrap, .record-icon-actions');
          const overflow = [...checking].filter(el => el.clientWidth && el.scrollWidth > el.clientWidth + 1)
            .map(el => [el.id || el.className, el.scrollWidth, el.clientWidth]);
          const sort = rect('#operationsSortTabs'), count = rect('.operations-count');
          const table = rect('.table-wrap');
          const clipped = [...section.querySelectorAll('.record-icon-actions button')].some(el => {
            const box = el.getBoundingClientRect();
            return box.width && (box.left < table.left - 1 || box.right > table.right + 1);
          });
          return {cols: getComputedStyle(grid).gridTemplateColumns.split(' ').length,
                  widths: grid.clientWidth, rows: new Set(rows).size, overflow, clipped,
                  sortVisible: sort.width > 0, headerVisible: rect('thead').width > 0,
                  search: rect('#filterQ').height, countOverlap: sort.width > 0 && count.right > sort.left,
                  pageOverflow: document.documentElement.scrollWidth > innerWidth + 1};
        }""")
        assert not result["overflow"] and not result["clipped"] and not result["pageOverflow"], (width, result)
        assert result["cols"] == (4 if result["widths"] >= 850 else 2 if result["widths"] >= 440 else 1)
        assert result["cols"] * result["rows"] == 4, (width, result)
        assert result["sortVisible"] != result["headerVisible"], (width, result)
        assert result["search"] >= 42 and not result["countOverlap"], (width, result)

    reset.click()
    expect(reset).to_be_hidden()
    amount = page.locator("#operationsSortTabs [data-op-sort=amount]")
    amount.click()
    expect(amount).to_have_attribute("aria-pressed", "true")
    expect(amount.locator("span")).to_have_text("↑")
    amount.click()
    expect(amount.locator("span")).to_have_text("↓")
    page.set_viewport_size({"width": 1497, "height": 850})
    header = page.locator("#operationsSection th[data-sort-key=amount]")
    expect(header).to_have_attribute("aria-sort", "descending")
    header.click()
    expect(header).to_have_attribute("aria-sort", "ascending")
    page.set_viewport_size({"width": 390, "height": 844})
    expect(amount.locator("span")).to_have_text("↑")
