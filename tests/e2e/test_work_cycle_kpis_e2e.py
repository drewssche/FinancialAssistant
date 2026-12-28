import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import pytest

from tests.e2e.test_receipt_picker_store_scope_e2e import (
    _login,
    page_with_receipt_api_mock as page_with_receipt_api_mock,
    static_server_url as static_server_url,
)

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect


@pytest.fixture
def work_page(request):
    page = request.getfixturevalue("page_with_receipt_api_mock")
    url = request.getfixturevalue("static_server_url")
    page.clock.install(time=datetime(2026, 9, 7, 13, 30, tzinfo=timezone.utc))
    advance = {"operation_id": 701, "operation_date": "2026-08-20", "amount": "1420.00", "currency": "BYN", "base_amount": "1420.00", "base_currency": "BYN", "source": "manual"}
    salary = {"operation_id": 702, "operation_date": "2026-09-04", "amount": "2854.78", "currency": "BYN", "base_amount": "2854.78", "base_currency": "BYN", "source": "category_match"}
    cycle = {
        "reference_year": 2026, "reference_month": 8, "label": "Зарплата за август 2026 г.",
        "window_from_exclusive": "2026-08-05", "window_to_inclusive": "2026-09-04", "status": "actual",
        "components": [
            {"role": "advance", "label": "Аванс", "nominal_date": "2026-08-20", "effective_date": "2026-08-20", "status": "actual", "actual_operations": [advance], "actual_totals": [{"currency": "BYN", "amount": "1420.00"}]},
            {"role": "salary", "label": "Основная часть", "nominal_date": "2026-09-05", "effective_date": "2026-09-04", "shifted": True, "status": "actual", "actual_operations": [salary], "actual_totals": [{"currency": "BYN", "amount": "2854.78"}]},
        ],
        "extras": [], "totals": [{"currency": "BYN", "actual_amount": "4274.78", "forecast_amount": "0", "expected_amount": "4274.78", "extras_amount": "0"}],
        "earnings_estimate": {"status": "actual", "reason": None, "currency": "BYN", "planned_days": 21, "planned_hours": "168.00", "basis_amount": "4274.78", "daily_amount": "203.56", "hourly_amount": "25.45"},
    }
    days = [{"date": f"2026-09-{day:02}", "weekday": (day + 1) % 7, "status": "workday", "status_label": "Рабочий день", "planned_hours": "8", "actual_hours": "4.5" if day == 7 else "8", "credited_hours": "4.5" if day == 7 else "8", "is_workday": True, "is_live": day == 7, "is_completed": day != 7, "hours_state": "live" if day == 7 else "actual"} for day in [1, 2, 3, 4, 7]]
    snapshot = {
        "year": 2026, "month": 9, "profile": {"standard_hours_per_day": "8", "workweek_days": [0, 1, 2, 3, 4], "workday_start_time": "09:00", "workday_end_time": "18:00", "lunch_start_time": "13:00", "lunch_end_time": "14:00", "advance_plan_id": 3, "salary_plan_id": 4},
        "summary": {"planned_hours": "176", "actual_hours": "36.5", "credited_hours": "36.5", "planned_days": 22, "completed_days": 4, "override_days": 0},
        "days": days, "salary_cycle": cycle, "payroll_operations": [salary],
        "payments": [{"role": "salary", "effective_date": "2026-09-04", "actual_operations": [salary]}, {"role": "advance", "effective_date": "2026-09-18", "forecast_visible": True, "forecast_amount": "1420.00", "forecast_currency": "BYN"}],
    }

    def respond(route, payload):
        route.fulfill(status=200, content_type="application/json", body=json.dumps(payload, ensure_ascii=False))

    def handler(route, req):
        path = urlparse(req.url).path
        if path == "/api/v1/work/month":
            return respond(route, snapshot)
        if path in {"/api/v1/work/contracts", "/api/v1/work/companies"}:
            return respond(route, [])
        if path == "/api/v1/work/statistics":
            query = parse_qs(urlparse(req.url).query)
            period = query.get("period", ["month"])[0]
            amount = {"month": "2854.78", "year": "32474.78", "all_time": "52474.78", "custom": "1420.00"}[period]
            return respond(route, {
                "date_from": "2026-01-01", "date_to": "2026-12-31", "planned_hours": "2072", "actual_hours": "1223",
                "earnings": {"totals": [{"currency": "BYN", "amount": amount}], "operation_count": 16, "received_through": "2026-09-09"},
                "months": [{"month": "2026-09", "planned_hours": "176", "actual_hours": "36.5", "earnings": [{"currency": "BYN", "amount": "2854.78"}]}],
            })
        if path.startswith("/api/v1/work/payments/"):
            return respond(route, {"items": [], "total": 0})
        route.fallback()

    page.route("**/api/v1/work/**", handler)
    page.route("**/api/v1/operations/catalog-products?*", lambda route: respond(route, {"items": [], "total": 0}))
    page.route("**/api/v1/plans?*", lambda route: respond(route, {"items": [{"id": 3, "note": "Аванс", "amount": "1420", "currency": "BYN"}, {"id": 4, "note": "Основная часть", "amount": "2854.78", "currency": "BYN"}]}))
    page.route("**/api/v1/users/me", lambda route: route.fulfill(json={"id":1,"display_name":"Admin","status":"approved","is_admin":True}))
    page.goto(f"{url}/static/index.html")
    page.evaluate("window.Telegram = {WebApp: {initData: 'mock-init-data', ready() {}, expand() {}}}")
    _login(page)
    page.evaluate("window.App.getRuntimeModule('navigation').switchSection('work')")
    page.evaluate("window.App.getRuntimeModule('work').loadWorkSection()")
    expect(page.locator(".work-salary-cycle-title strong")).to_have_text(cycle["label"])
    return page, snapshot


@pytest.mark.e2e
@pytest.mark.parametrize("width", [320, 390, 768, 1280, 1920])
def test_work_cycle_kpis_keep_one_period_and_fit_viewport(request, width):
    page, _ = request.getfixturevalue("work_page")
    page.set_viewport_size({"width": width, "height": 1100})
    expect(page.locator("#workTimesheetPeriodTitle")).to_contain_text("сентябрь 2026")
    expect(page.locator("#workSummaryGrid article")).to_have_count(2)
    expect(page.locator("#workSummaryGrid article").nth(1)).to_contain_text("4 из 22")
    expect(page.locator("#workSummaryGrid")).to_contain_text("сегодня в процессе")
    kpis = page.locator("#workMoneySummaryGrid .work-money-kpi-card")
    expect(kpis).to_have_count(1)
    expect(kpis.nth(0)).to_contain_text("4 274,78")
    expect(page.locator("#workMoneySummaryGrid")).not_to_contain_text("Итого")
    expect(page.locator("#workEarningsRates")).to_contain_text("203,56")
    expect(page.locator("#workEarningsRates")).to_contain_text("25,45")
    expect(page.locator("#workEarningsRates .work-time-kpi-rate")).to_have_count(2)
    expect(page.locator("#workEarningsRates .work-time-kpi-rate").nth(0)).to_contain_text("25,45")
    expect(page.locator("#workEarningsRates .work-time-kpi-rate").nth(1)).to_contain_text("203,56")
    expect(page.locator("#workEarningsRates .work-time-kpi-rate").nth(0)).to_contain_text("август 2026")
    assert "21 дн. / 168 ч" in page.locator(".work-time-kpi-rate").first.get_attribute("title")
    expect(page.locator("#workMoneySummaryGrid .work-time-kpi-rate")).to_have_count(0)
    expect(page.locator("#workPaymentsGrid .work-salary-cycle-component")).to_have_count(2)
    assert page.locator(".work-salary-cycle-component-advance").inner_text().replace("\u00a0", " ").count("1 420,00") == 1
    assert page.locator(".work-salary-cycle-component-advance").inner_text().count("20.08.2026") == 1
    expect(page.locator("#workPaymentsGrid")).to_contain_text("20.08.2026")
    expect(page.locator("#workPaymentsGrid")).not_to_contain_text("18.09.2026")
    expect(page.locator("#workPaymentsGrid .work-payment-card")).to_have_count(0)
    panel = page.locator(".work-hero-panel")
    expect(panel).not_to_contain_text("Получено за месяц")
    expect(panel).not_to_contain_text("К оплате")
    expect(panel).not_to_contain_text("Исключения")
    assert panel.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    assert panel.evaluate("el => [...el.querySelectorAll('.analytics-kpi-card, .work-salary-cycle-component')].every(n => n.getBoundingClientRect().right <= el.getBoundingClientRect().right + 1)")
    panel.screenshot(path=f"/tmp/work-cycle-kpis-{width}.png")


@pytest.mark.e2e
def test_cycle_actions_and_live_day_counter(request):
    page, _ = request.getfixturevalue("work_page")
    page.evaluate("window.App.getRuntimeModule('operations').openMoneyFlowSource = async value => { window.openedWorkPayment = value; }")
    page.click('#workPaymentsGrid [data-work-operation-id="701"]')
    assert page.evaluate("window.openedWorkPayment") == {"sourceKind": "operation", "sourceId": 701, "mode": "edit"}
    page.click('#workPaymentsGrid [data-work-open-plan-picker="advance"]')
    expect(page.locator("#workSettingsForm")).to_be_visible()
    expect(page.locator("#workAdvancePlan")).to_have_value("3")
    page.evaluate("window.App.getRuntimeModule('work').setView('timesheet')")
    before = page.locator("#workMoneySummaryGrid").inner_text()
    page.clock.fast_forward(5 * 60 * 60 * 1000)
    expect(page.locator("#workSummaryGrid article").nth(1)).to_contain_text("5 из 22")
    expect(page.locator("#workSummaryGrid article").nth(0)).to_contain_text("40 из 176")
    expect(page.locator("#workSummaryGrid")).not_to_contain_text("сегодня в процессе")
    assert page.locator("#workMoneySummaryGrid").inner_text() == before


@pytest.mark.e2e
@pytest.mark.parametrize("mode", ["forecast", "missing", "currency"])
def test_cycle_kpis_explain_forecast_and_unavailable_rates(request, mode):
    page, snapshot = request.getfixturevalue("work_page")
    cycle = snapshot["salary_cycle"]
    component = cycle["components"][1]
    component.update(status="missing" if mode == "missing" else "forecast", actual_operations=[], actual_totals=[], forecast_amount=None if mode == "missing" else "1200", forecast_currency="EUR" if mode == "currency" else "BYN")
    cycle["totals"] = [{"currency": "BYN", "actual_amount": "1420", "forecast_amount": "1200" if mode == "forecast" else "0", "expected_amount": "2620" if mode == "forecast" else "1420", "extras_amount": "0"}]
    if mode == "currency":
        cycle["totals"].append({"currency": "EUR", "actual_amount": "0", "forecast_amount": "1200", "expected_amount": "1200", "extras_amount": "0"})
    cycle["earnings_estimate"].update(status="forecast" if mode == "forecast" else "unavailable", reason=None if mode == "forecast" else "missing_payment" if mode == "missing" else "unresolved_currency", daily_amount="124.76" if mode == "forecast" else None, hourly_amount="15.60" if mode == "forecast" else None)
    page.evaluate("window.App.getRuntimeModule('work').loadWorkSection({refresh:true})")
    if mode == "forecast":
        expect(page.locator("#workEarningsRates")).to_contain_text("прогноз")
        expect(page.locator("#workEarningsRates")).to_contain_text("124,76")
        expect(page.locator(".work-money-kpi-forecast")).to_contain_text("1 200,00")
    else:
        expect(page.locator(".work-time-kpi-rate strong").first).to_have_text("—")
        expect(page.locator("#workEarningsRates")).not_to_contain_text("203,56")
        if mode == "missing":
            expect(page.locator(".work-money-kpi-forecast .work-money-kpi-values")).to_have_text("—")
            expect(page.locator("#workMoneySummaryGrid")).to_contain_text("Не все выплаты найдены")
        else:
            expect(page.locator("#workEarningsRates")).to_contain_text("Нет пересчёта всей зарплаты в BYN")


@pytest.mark.e2e
@pytest.mark.parametrize("width", [320, 390, 1280])
def test_work_statistics_earnings_follow_selected_period(request, width):
    page, _ = request.getfixturevalue("work_page")
    page.set_viewport_size({"width": width, "height": 1100})
    page.click('[data-work-view="statistics"]')
    earnings = page.locator(".work-statistics-earnings")
    expect(earnings).to_contain_text("2 854,78")
    for period, amount in [("year", "32 474,78"), ("all_time", "52 474,78"), ("month", "2 854,78")]:
        page.click(f'[data-work-stat-period="{period}"]')
        expect(earnings).to_contain_text(amount)
        expect(earnings).to_contain_text("без прогнозов")
    page.click('[data-work-stat-period="custom"]')
    page.fill('#workStatisticsDateFrom', '2026-08-20')
    page.fill('#workStatisticsDateTo', '2026-08-20')
    page.locator('#workStatisticsCustomForm button[type="submit"]').click()
    expect(earnings).to_contain_text("1 420,00")
    expect(page.locator(".work-statistics-month-earnings")).to_contain_text("2 854,78")
    page.click('[data-work-stat-period="year"]')
    expect(earnings).to_contain_text("32 474,78")
    section = page.locator('#workStatisticsView')
    section.screenshot(path=f"/tmp/work-statistics-earnings-{width}.png")
    assert section.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), section.evaluate("el => [...el.querySelectorAll('*')].filter(n => n.getBoundingClientRect().right > el.getBoundingClientRect().right + 1).map(n => [n.className, n.getBoundingClientRect().width]).slice(0, 15)")


@pytest.mark.e2e
def test_work_statistics_ignore_old_response_even_if_transport_ignores_abort(request):
    page, _ = request.getfixturevalue("work_page")
    page.click('[data-work-view="statistics"]')
    page.click('[data-work-stat-period="year"]')
    expect(page.locator(".work-statistics-earnings")).to_contain_text("32 474,78")
    page.evaluate("""() => {
        const original = window.App.core.requestJson;
        window.App.core.requestJson = (url, options) => {
            if (url.includes('/work/statistics?') && url.includes('anchor=2025')) {
                return new Promise(resolve => { window.resolveOldWorkStatistics = resolve; });
            }
            return original(url, options);
        };
    }""")
    page.click('#workStatisticsPrevBtn')
    expect(page.locator('#workStatisticsView')).to_have_attribute('aria-busy', 'true')
    page.click('#workStatisticsNextBtn')
    expect(page.locator(".work-statistics-earnings")).to_contain_text("32 474,78")
    page.evaluate("""() => window.resolveOldWorkStatistics({
        earnings: {totals: [{currency: 'BYN', amount: '999999'}]}, months: []
    })""")
    expect(page.locator(".work-statistics-earnings")).to_contain_text("32 474,78")
    expect(page.locator("#workStatisticsPeriodLabel")).to_have_text("2026")


@pytest.mark.e2e
@pytest.mark.parametrize("width", [320, 390, 1024, 1100, 1440])
def test_work_views_keep_calendar_first_and_day_draft(request, width):
    page, _ = request.getfixturevalue("work_page")
    page.set_viewport_size({"width": width, "height": 844})
    page.evaluate("window.App.core.setMobileNavOpen(false)")
    expect(page.locator('#workTimesheetView')).to_be_visible()
    geometry = page.evaluate('''() => {
      const calendar = document.querySelector('#workCalendarGrid').getBoundingClientRect();
      const payroll = document.querySelector('.work-payroll-sidebar').getBoundingClientRect();
      return {top: calendar.top, calendarBottom: calendar.bottom, payrollTop: payroll.top};
    }''')
    assert geometry['top'] < 520
    if width < 1400:
        assert geometry['payrollTop'] >= geometry['calendarBottom']
    page.locator('[data-work-date="2026-09-07"]').click()
    page.fill('#workDayNote', 'Черновик исключения')
    expect(page.locator('#workDayModal')).to_be_visible()
    page.keyboard.press('Escape')
    expect(page.locator('#workDayModal')).to_be_hidden()
    expect(page.locator('[data-work-date="2026-09-07"]')).to_be_focused()
    for view, selector in [('payments', '#workPaymentsView'), ('settings', '#workSettingsForm'), ('contracts', '#workContractsView')]:
        page.locator(f'[data-work-view="{view}"]').click()
        expect(page.locator(selector)).to_be_visible()
        expect(page.locator('#workMoneySummaryGrid')).to_be_hidden()
    page.locator('[data-work-view="timesheet"]').click()
    page.locator('[data-work-date="2026-09-07"]').click()
    expect(page.locator('#workDayForm')).to_be_visible()
    expect(page.locator('#workDayNote')).to_have_value('Черновик исключения')
    assert page.locator('#workDayForm button[type="submit"]').get_attribute('aria-label') == 'Сохранить исключение'


@pytest.mark.e2e
@pytest.mark.parametrize("width",[320,390,1440])
def test_work_contract_delete_requires_confirmation(request,width):
    page, _ = request.getfixturevalue('work_page')
    page.set_viewport_size({'width':width,'height':1000})
    deleted = []
    def contracts(route):
        if route.request.method == 'DELETE':
            deleted.append(route.request.url)
            route.fulfill(status=204)
        else:
            route.fulfill(json=[] if deleted else [{'id': 8, 'company': 'Компания с длинным названием', 'position': 'Ведущий специалист по компьютерной графике', 'note': 'Длинный комментарий об условиях работы и изменении оклада. ' * 5, 'effective_from': '2026-01-01', 'currency': 'BYN', 'salary_amount': '2000'}])
    page.route('**/api/v1/work/contracts', contracts)
    page.route('**/api/v1/work/contracts/8', contracts)
    page.evaluate("window.App.getRuntimeModule('work').loadWorkSection({refresh:true})")
    page.locator('[data-work-view="contracts"]').click()
    card=page.locator('.work-contract-card')
    expect(card).to_be_visible()
    assert card.evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    assert card.evaluate("n=>{const r=n.getBoundingClientRect();return [...n.querySelectorAll('strong,span,button')].every(e=>{const b=e.getBoundingClientRect();return b.left>=r.left+10&&b.right<=r.right-10;});}")
    assert page.locator('#workSection').evaluate('n=>n.scrollWidth<=n.clientWidth+1')
    card.screenshot(path=f'/tmp/fa-work-history-card-{width}.png')
    action = page.locator('[data-delete-work-contract="8"]')
    action.click()
    expect(page.locator('#confirmModal')).to_be_visible()
    assert not deleted
    page.locator('#confirmCancelBtn').click()
    expect(action).to_be_visible()
    assert not deleted
    action.click()
    page.locator('#confirmDeleteBtn').click()
    expect(action).to_have_count(0)
    assert len(deleted) == 1


@pytest.mark.e2e
@pytest.mark.parametrize('width', [320, 390, 1024, 1100, 1440])
def test_company_picker_layout_keyboard_custom_and_view_dismissal(work_page, width):
    page, _ = work_page
    page.route('**/api/v1/work/companies', lambda r: r.fulfill(json=[{'company': 'Битрикс', 'periods': []}, {'company': 'Очень длинное название компании для проверки переноса', 'periods': []}]))
    page.evaluate('window.App.getRuntimeModule("work").loadWorkSection()')
    page.set_viewport_size({'width': width, 'height': 900})
    page.evaluate('window.App.core.setMobileNavOpen(false)')
    page.locator('[data-work-view="settings"]').click()
    field = page.locator('#workCompany')
    field.fill('Битрикс')
    field.press('Escape')
    expect(page.locator('[role="listbox"][aria-label="Компании"]:visible')).to_have_count(0)
    field.fill('<b>Новая компания</b>')
    field.press('ArrowDown')
    field.press('Enter')
    expect(field).to_have_value('<b>Новая компания</b>')
    field.fill(',bnhbrc')  # wrong keyboard layout
    popup = page.locator('[role="listbox"][aria-label="Компании"]:visible')
    expect(popup).to_contain_text('Битрикс')
    field.press('ArrowDown')
    field.press('Enter')
    expect(field).to_have_value('Битрикс')
    field.click()
    expect(popup).to_be_visible()
    page.screenshot(path=f'/tmp/fa-company-picker-{width}.png', full_page=True)
    box = popup.bounding_box()
    assert box['x'] >= 0 and box['x'] + box['width'] <= width + 1
    field.press('Tab')
    expect(popup).to_have_count(0)
    field.click()
    page.locator('[data-work-view="contracts"]').click()
    expect(popup).to_have_count(0)
    page.locator('#workContractCompany').fill('Битрикс')
    page.locator('#workContractCompany').press('ArrowDown')
    page.locator('#workContractCompany').press('Enter')
    expect(page.locator('#workContractCompany')).to_have_value('Битрикс')
    page.locator('[data-work-view="settings"]').click()
    expect(field).to_have_value('Битрикс')


@pytest.mark.e2e
def test_work_day_modal_save_retry_range_and_reset(request):
    page, snapshot = request.getfixturevalue('work_page')
    page.evaluate('window.App.core.setMobileNavOpen(false)')
    writes = []
    fail = True

    def mutate(route):
        nonlocal fail
        writes.append((route.request.method, route.request.url, route.request.post_data_json))
        if fail:
            fail = False
            return route.fulfill(status=500, json={'detail': 'Попробуйте ещё раз'})
        snapshot['days'][-1]['is_manual'] = route.request.method != 'DELETE'
        route.fulfill(json={})

    page.route('**/api/v1/work/days', mutate)
    page.route('**/api/v1/work/days/**', mutate)
    day = page.locator('[data-work-date="2026-09-07"]')
    before_height = page.locator('#workTimesheetView').bounding_box()['height']
    day.click()
    expect(page.locator('#workDayStatus')).to_be_focused()
    assert page.locator('#workTimesheetView').bounding_box()['height'] == before_height
    page.locator('#closeWorkDayEditorBtn').focus()
    page.keyboard.press('Shift+Tab')
    expect(page.locator('#workDayForm button[type="submit"]')).to_be_focused()
    page.keyboard.press('Tab')
    expect(page.locator('#closeWorkDayEditorBtn')).to_be_focused()
    page.select_option('#workDayStatus', 'vacation')
    page.fill('#workDayDateTo', '2026-09-09')
    page.fill('#workDayNote', 'Отпуск')
    page.locator('#workDayForm button[type="submit"]').click()
    expect(page.locator('#workDayModal')).to_be_visible()
    expect(page.locator('#workDayForm button[type="submit"]')).to_be_enabled()
    expect(page.locator('#workDayNote')).to_have_value('Отпуск')
    page.locator('#workDayForm button[type="submit"]').click()
    expect(page.locator('#workDayModal')).to_be_hidden()
    expect(day).to_be_focused()
    assert len(writes) == 2
    assert writes[1][2] == {'status': 'vacation', 'planned_hours': 8, 'actual_hours': 0, 'credited_hours': 8, 'note': 'Отпуск', 'date_from': '2026-09-07', 'date_to': '2026-09-09'}
    day.click()
    page.locator('#resetWorkDayBtn').click()
    expect(page.locator('#workDayModal')).to_be_hidden()
    assert writes[-1][0] == 'DELETE'
    assert writes[-1][1].endswith('/days/2026-09-07')


@pytest.mark.e2e
def test_work_day_modal_blocks_duplicate_save_and_close_while_pending(request):
    page, _ = request.getfixturevalue('work_page')
    pending = []
    page.route('**/api/v1/work/days/**', lambda route: pending.append(route))
    page.locator('[data-work-date="2026-09-07"]').click()
    page.fill('#workDayActual', '7.25')
    page.locator('#workDayForm button[type="submit"]').click()
    expect(page.locator('#workDayForm')).to_have_attribute('aria-busy', 'true')
    expect(page.locator('#closeWorkDayEditorBtn')).to_be_disabled()
    page.evaluate('document.getElementById("workDayForm").requestSubmit()')
    page.keyboard.press('Tab')
    expect(page.locator('#workDayForm')).to_be_focused()
    page.keyboard.press('Escape')
    expect(page.locator('#workDayModal')).to_be_visible()
    assert len(pending) == 1
    assert pending[0].request.post_data_json['actual_hours'] == 7.25
    pending[0].fulfill(json={})
    expect(page.locator('#workDayModal')).to_be_hidden()


@pytest.mark.e2e
def test_work_payment_category_keeps_catalog_icon(work_page):
    page,_=work_page
    page.evaluate("window.App.state.categories.push({id:901,name:'Зарплата',kind:'income',icon:'💰'})")
    page.route('**/api/v1/work/payments/history?*',lambda route: route.fulfill(status=200,content_type='application/json',body=json.dumps({
        'items':[{'operation_id':701,'operation_date':'2026-09-04','amount':'1420.00','currency':'BYN',
                  'category_name':'Зарплата','source':'manual','role':'salary'}],'total':1})))
    page.evaluate("window.App.getRuntimeModule('work').loadWorkSection({refresh:true})")
    page.locator('[data-work-view="payments"]').click()
    expect(page.locator('#workActualPaymentsList .category-chip-icon')).to_have_text('💰')
    expect(page.locator('#workActualPaymentsList .category-chip-text')).to_have_text('Зарплата')


@pytest.mark.e2e
@pytest.mark.parametrize("width", [390, 1366])
def test_confirm_bonus_refreshes_income_categories(work_page, width):
    page, _ = work_page
    page.set_viewport_size({"width": width, "height": 840})
    categories = page.evaluate("window.App.state.categories.slice()")
    bonus = {"id": 1, "period": "2026-07", "kind": "bonus", "title": "Премия по КПИ · I полугодие 2026"}

    def confirm(route, request):
        assert request.post_data_json == {"amount": "3045.00", "received_date": "2026-09-07"}
        categories.append({"id": 900, "name": "Премия", "icon": "🏆", "kind": "income"})
        bonus.update(**request.post_data_json, operation_id=303, currency="BYN")
        route.fulfill(json={"operation_id": 303})

    page.route("**/api/v1/categories", lambda route: route.fulfill(json=categories))
    page.route("**/api/v1/work/payouts", lambda route: route.fulfill(json={"items": [bonus], "currency": "BYN"}))
    page.route("**/api/v1/work/payouts/1/confirm", confirm)
    page.evaluate("window.App.getRuntimeModule('work').loadWorkSection({refresh:true})")
    page.locator("#workPayouts [data-pay-confirm='1']").click()
    dialog = page.locator("dialog.payout-dialog")
    dialog.locator("[name=amount]").fill("3045")
    dialog.locator("[type=submit]").click()
    expect(page.locator("#workPayouts summary")).to_contain_text("История выплат (1)")
    assert page.evaluate("window.App.state.categories.filter(c => c.id === 900).map(c => c.name)") == ["Премия"]


@pytest.mark.e2e
@pytest.mark.parametrize("width", [390, 1366])
def test_work_unknown_payouts_can_be_dated_and_confirmed(work_page, width):
    page, snapshot = work_page
    page.set_viewport_size({"width": width, "height": 840})
    rows = [{"id": 1, "period": "2026-12", "kind": "bonus", "title": "Премия по КПИ · II полугодие 2026"},
            {"id": 2, "period": "2026-07", "kind": "bonus", "title": "Премия по КПИ · I полугодие 2026",
             "operation_id": 201, "amount": "2075.00", "currency": "BYN", "received_date": "2026-07-09"}]
    submitted = []

    def payouts(route, request):
        if request.method == "GET":
            return route.fulfill(json={"items": rows, "currency": "BYN"})
        payload = request.post_data_json
        submitted.append(payload)
        if request.url.endswith("/confirm"):
            rows[2].update(**payload, operation_id=333, currency="BYN")
            return route.fulfill(json={"operation_id": 333})
        if request.method == "POST":
            rows.append({"id": 3, "title": "Отпускные", **payload})
        else:
            rows[2].update(**payload)
        route.fulfill(json={"id": 3})

    page.route("**/api/v1/work/payouts", payouts)
    page.route("**/api/v1/work/payouts/**", payouts)
    page.route("**/api/v1/plans", lambda route: route.fulfill(json={"items": []}))
    page.route("**/api/v1/plans/history", lambda route: route.fulfill(json={"items": []}))
    page.route("**/api/v1/plans/forecast?*", lambda route: route.fulfill(json={"items": []}))
    page.evaluate("window.App.getRuntimeModule('work').loadWorkSection({refresh:true})")
    host = page.locator("#workPayouts")
    expect(host).to_contain_text("Декабрь 2026")
    host.locator("[data-pay-new='vacation']").click()
    dialog = page.locator("dialog.payout-dialog")
    assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    dialog.locator("[type=submit]").click()
    expect(host).to_contain_text("Дата выплаты не задана")
    assert submitted[0]["vacation_start"] is submitted[0]["scheduled_date"] is None
    page.evaluate("window.App.getRuntimeModule('navigation').switchSection('plans')")
    page.locator('[data-plans-horizon="all"]').click()
    planned = page.locator("#plansPayouts")
    expect(planned).to_contain_text("Дата выплаты не задана")
    planned.locator("[data-pay-edit='3']").click()
    dialog.locator("[name=scheduled_date]").fill("2026-09-10")
    dialog.locator("[type=submit]").click()
    expect(dialog).to_be_hidden()
    expect(planned).to_contain_text("10.09.2026")
    page.locator('[data-plans-horizon="7"]').click()
    expect(planned).not_to_contain_text("Декабрь 2026")
    planned.locator("[data-pay-confirm='3']").click()
    dialog.locator("[name=amount]").fill("123,45")
    dialog.locator("[type=submit]").click()
    expect(planned).to_be_hidden()
    assert submitted[-1] == {"received_date": "2026-09-07", "amount": "123.45"}
    page.evaluate("window.App.getRuntimeModule('navigation').switchSection('work')")
    host.locator("summary").click()
    expect(host).to_contain_text("№333")
    assert host.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
