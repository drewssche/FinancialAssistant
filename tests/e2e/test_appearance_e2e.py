"""Appearance is local, live and independent of account preferences."""
import pytest
from playwright.sync_api import expect
from tests.e2e.test_plans_ui_e2e import (
    _login_and_open_dashboard,
    page_with_plans_api_mock,
    static_server_url,
)


@pytest.mark.e2e
@pytest.mark.parametrize("width", [320, 390, 1440])
def test_appearance_on_device(static_server_url, page_with_plans_api_mock, width):
    page, _ = page_with_plans_api_mock
    page.set_viewport_size({"width": width, "height": 920})
    page.emulate_media(color_scheme="dark")
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    _login_and_open_dashboard(page, static_server_url)

    root = page.locator("html")
    expect(root).to_have_attribute("data-theme", "light")
    kpi = page.locator("#dashboardKpiPrimary .analytics-kpi-card").first
    expect(kpi).to_have_css("border-top-width", "1px")
    expect(kpi).to_have_css("background-color", "rgb(255, 255, 255)")
    if width < 900:
        menu = page.locator("#mobileNavToggleBtn")
        assert menu.bounding_box()["y"] + menu.bounding_box()["height"] <= page.locator("#addOperationCta").bounding_box()["y"]
        menu.click()
    page.locator("#themeToggle").click()
    expect(root).to_have_attribute("data-theme", "dark")
    expect(kpi).not_to_have_css("background-color", "rgb(255, 255, 255)")
    page.locator('#mainNav [data-section="settings"]').click()
    dark = page.locator('[data-theme-choice="dark"]')
    expect(dark).to_have_attribute("aria-pressed", "true")
    system = page.locator('[data-theme-choice="system"]')
    system.click()
    page.emulate_media(color_scheme="light")
    expect(root).to_have_attribute("data-theme", "light")
    expect(system).to_have_attribute("aria-pressed", "true")
    assert system.evaluate("b => b.getBoundingClientRect().right <= innerWidth")
    dark.click()
    expect(root).to_have_attribute("data-theme", "dark")
    page.reload()
    expect(root).to_have_attribute("data-theme", "dark")
    expect(dark).to_have_attribute("aria-pressed", "true")
    assert not errors


@pytest.mark.e2e
def test_appearance_without_storage(static_server_url, page_with_plans_api_mock):
    page, _ = page_with_plans_api_mock
    page.add_init_script("""for (const method of ["getItem", "setItem"]) {
        const original = Storage.prototype[method];
        Storage.prototype[method] = function(key, ...args) {
            if (key === "finasist.theme") throw new DOMException("Blocked", "SecurityError");
            return original.call(this, key, ...args);
        };
    }""")
    _login_and_open_dashboard(page, static_server_url)
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    page.locator("#themeToggle").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
