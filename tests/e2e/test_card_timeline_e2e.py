from datetime import date
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

from tests.api.test_card_timeline import create_card
from tests.api.test_catalog_product_linkage_api import client
from tests.e2e.test_receipt_picker_store_scope_e2e import (
    _login,
    page_with_receipt_api_mock,
    static_server_url,
)


@pytest.mark.e2e
@pytest.mark.parametrize(
    "kind,section,width", [("operation", "operations", 1440), ("debt", "debts", 390), ("plan", "plans", 390)]
)
def test_card_timeline_from_section(
    static_server_url, page_with_receipt_api_mock, client, kind, section, width, tmp_path
):
    page = page_with_receipt_api_mock
    page.set_viewport_size({"width": width, "height": 850})
    today = date.today().isoformat()
    dates = {
        "operation": {"operation_date": today},
        "plan": {"scheduled_date": today},
        "debt": {"start_date": today, "due_date": None},
    }
    cid = create_card(client, kind, **dates[kind])
    if kind == "debt":
        client.patch("/api/v1/debts/" + str(cid), json={"due_date": "2030-01-15"}).raise_for_status()
    writes = []

    def backend(route):
        req = route.request
        url = urlsplit(req.url)
        if url.path.startswith(("/api/v1/activity/", "/api/v1/plans/")) or url.path in {
            "/api/v1/operations",
            "/api/v1/operations/money-flow",
            "/api/v1/debts/cards",
            "/api/v1/plans",
        }:
            body = req.post_data_json
            if req.method in ("POST", "PATCH"):
                writes.append(body)
            result = client.request(req.method, url.path + "?" + url.query, json=body)
            route.fulfill(status=result.status_code, json=result.json())
        else:
            route.fallback()

    page.route("**/api/v1/**", backend)
    page.goto(static_server_url + "/static/index.html")
    _login(page)
    page.evaluate("section => window.App.getRuntimeModule('navigation').switchSection(section)", section)
    origin = page.locator(f"#{section}Section")
    history = origin.locator(
        f'button[data-activity-entity-type="{kind}"][data-activity-entity-id="{cid}"]:visible'
    ).first
    history.click(timeout=10000)
    panel = page.locator("#cardTimeline")
    expect(panel).to_be_visible()
    expect(panel.get_by_text("Первый комментарий", exact=True).first).to_be_visible()
    if kind == "debt":
        expect(panel.locator(".timeline-change").filter(has_text="Срок")).to_contain_text("15.01.2030")
    box = panel.locator("textarea")
    message = "Уточнить " + "длинныйтекст" * 45
    box.fill(message)
    panel.get_by_role("button", name="Добавить", exact=True).dblclick()
    expect(panel.get_by_text(message, exact=True)).to_have_count(1)
    panel.get_by_role("button", name="Исправить заметку").click()
    box.fill("Заберу в субботу")
    panel.get_by_role("button", name="Сохранить", exact=True).click()
    expect(panel.get_by_text("Заберу в субботу", exact=True)).to_be_visible()
    panel.locator("summary", has_text="Изменено").last.click()
    expect(panel.get_by_text(message, exact=True)).to_be_visible()
    assert len(writes) == 2
    assert panel.evaluate("node => node.scrollWidth <= node.clientWidth + 1")
    page.locator("#activityModal .modal-card").screenshot(path=str(tmp_path / f"timeline-{kind}-{width}.png"))
    page.locator("#closeActivityModalBtn").click()
    count = origin.get_by_role(
        "button",
        name="Лента " + {"debt": "долга", "operation": "операции", "plan": "плана"}[kind] + ", заметок 1",
    ).first
    expect(count).to_have_text("Ещё 1")
    count.click()
    expect(panel.get_by_text("Заберу в субботу", exact=True)).to_be_visible()
    if kind == "operation":
        pencil = panel.get_by_role("button", name="Исправить заметку")
        note_id = pencil.get_attribute("data-edit-note")
        pencil.click()
        box.fill("Моя правка")
        client.patch(
            f"/api/v1/activity/{kind}/{cid}/notes/{note_id}",
            json={"revision": 1, "text": "Правка из другой вкладки"},
        ).raise_for_status()
        submit = panel.get_by_role("button", name="Сохранить", exact=True)
        submit.click()
        expect(submit).to_be_disabled()
        panel.get_by_role("button", name="Обновить ленту").click()
        expect(panel.get_by_text("Правка из другой вкладки", exact=True)).to_be_visible()
        expect(box).to_have_value("Моя правка")
        submit.click()
        expect(panel.get_by_text("Моя правка", exact=True)).to_be_visible()
