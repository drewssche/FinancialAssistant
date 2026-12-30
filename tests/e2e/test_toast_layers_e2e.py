"""Notifications must stay visible and actionable above custom and native modal stacks."""
import pytest
from playwright.sync_api import expect
from tests.e2e.test_operation_editor_ux_e2e import open_editor
from tests.e2e import test_receipt_picker_store_scope_e2e as receipts

static_server_url = receipts.static_server_url
page_with_receipt_api_mock = receipts.page_with_receipt_api_mock


@pytest.mark.e2e
@pytest.mark.parametrize('width', [320, 1440])
@pytest.mark.parametrize('popover', [True, False])
def test_toasts_above_modal_stack_with_actions_and_cleanup(static_server_url, page_with_receipt_api_mock, width, popover):
    p=page_with_receipt_api_mock
    if not popover:
        p.add_init_script('HTMLElement.prototype.showPopover=undefined;HTMLElement.prototype.hidePopover=undefined;')
    open_editor(p,static_server_url,width)
    errors=[]
    p.on('pageerror',lambda error:errors.append(str(error)))
    p.locator('#createModal .operation-note-details:not([open]) summary').click()
    p.locator('#opNote').focus()
    p.evaluate("window.testToast=window.App.core.notify('Операция обновлена',{type:'success',durationMs:60000})")
    expect(p.locator('#opNote')).to_be_focused()
    toast=p.locator('#toastArea .toast').last

    def assert_front():
        expect(toast).to_be_visible()
        p.wait_for_function("""()=>{
          const button=document.querySelector('#toastArea .toast:last-child button');
          if(!button)return false;const b=button.getBoundingClientRect();
          return button.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));
        }""")
        b=toast.bounding_box()
        assert b['x']>=0 and b['x']+b['width']<=width+1
        assert b['y']>=0 and b['y']+b['height']<=1000

    assert_front()
    # Opening another custom overlay cannot dim an already visible notice.
    p.evaluate("document.querySelector('#confirmModal').classList.remove('hidden')")
    assert_front()
    p.evaluate("document.querySelector('#confirmModal').classList.add('hidden')")
    # Native modal top-layer order is opening order, not document order.
    for selector in ['#appChoiceDialog','#receiptScanDialog']:
        p.evaluate("selector=>document.querySelector(selector).showModal()",selector)
        assert_front()
        expect(p.locator(selector+' > #toastArea')).to_have_count(1)
    p.evaluate("document.querySelector('#receiptScanDialog').close()")
    assert_front()
    expect(p.locator('#appChoiceDialog > #toastArea')).to_have_count(1)
    toast.locator('[data-toast-close]').click()
    expect(p.locator('#toastArea .toast')).to_have_count(0)
    p.wait_for_function("document.querySelector('#toastArea').parentElement===document.body")
    # Toast creation inside a native modal must not steal keyboard focus.
    choice=p.locator('#appChoiceDialog')
    choice.locator('input').focus()
    p.evaluate("window.App.core.notify('Проверьте сумму',{type:'error',durationMs:60000})")
    expect(choice.locator('input')).to_be_focused()
    assert_front()
    p.screenshot(path=f'/tmp/fa-toast-layers-{width}-{popover}.png')
    toast.locator('[data-toast-close]').click()
    # Undo stays clickable without closing the native modal or duplicating its action.
    p.evaluate("window.undoCount=0;window.App.core.showUndoToast('Позиция удалена',async()=>{window.undoCount++;return 'Отменено';},60000)")
    assert_front()
    toast.locator('[data-toast-undo]').click()
    p.wait_for_function('window.undoCount===1')
    expect(choice).to_be_visible()
    p.evaluate("document.querySelector('#appChoiceDialog').close()")
    assert_front()
    expect(p.locator('body > #toastArea')).to_have_count(1)
    # Automatic expiry hides the top layer, leaving the underlying form interactive.
    p.mouse.move(2, 2)
    p.evaluate("for(const id of [...window.App.state.toasts.keys()])window.App.core.dismissToast(id);window.App.core.notify('Готово',{durationMs:100})")
    expect(p.locator('#toastArea .toast')).to_have_count(0,timeout=5000)
    if popover:
        assert not p.locator('#toastArea').evaluate("n=>n.matches(':popover-open')")
    p.locator('#opNote').fill('Черновик сохранён')
    assert p.locator('#opNote').input_value()=='Черновик сохранён'
    assert errors==[]


@pytest.mark.e2e
def test_hover_and_focus_pause_only_one_countdown(static_server_url, page_with_receipt_api_mock):
    page = page_with_receipt_api_mock
    open_editor(page, static_server_url, 1440)
    page.mouse.move(5, 5)
    page.evaluate("""() => {
      const {core, state} = window.App;
      state.lastActivityMutationAt = Date.now();
      window.notice = core.notify("Расход записан", {type:"success", durationMs:2400});
      window.timer = state.toasts.get(window.notice).countdown;
      window.timer.currentTime = 1500;
    }""")
    toast = page.locator(".toast-success").last
    toast.hover()
    page.wait_for_function("timer.playState === 'paused' && !timer.pending")
    remaining = page.evaluate("timer.currentTime")
    scale = toast.locator(".toast-progress-bar").evaluate("node=>getComputedStyle(node).transform")
    toast.locator("[data-toast-activity]").focus()
    page.mouse.move(0, 0)
    page.evaluate("window.App.core.notify('Другая запись', {durationMs: 120})")
    expect(page.get_by_text("Другая запись", exact=True)).to_have_count(0)
    page.wait_for_timeout(950)
    assert page.evaluate("timer.currentTime") == remaining
    assert toast.locator(".toast-progress-bar").evaluate("node=>getComputedStyle(node).transform") == scale
    toast.locator("[data-toast-close]").focus()
    assert page.evaluate("timer.playState") == "paused"
    page.locator("#opAmount").focus()
    page.wait_for_function("timer.playState === 'running' && !timer.pending")
    assert page.evaluate("timer.currentTime") >= remaining
    page.wait_for_function("!window.App.state.toasts.has(window.notice)", timeout=1700)
    expect(toast).to_have_count(0)


@pytest.mark.e2e
@pytest.mark.parametrize("page_with_receipt_api_mock", [{"has_touch": True}], indirect=True)
def test_touch_undo_is_held_until_release(static_server_url, page_with_receipt_api_mock):
    page = page_with_receipt_api_mock
    open_editor(page, static_server_url, 320)
    page.evaluate("""() => {
      window.undoCount = 0;
      const {core,state} = window.App;
      const id = core.showUndoToast("Покупка удалена", async()=>{window.undoCount++});
      window.timer = state.toasts.get(id).countdown;
    }""")
    toast = page.locator(".toast").last
    assert page.evaluate("timer.effect.getTiming().duration") == 8000
    for button in toast.locator("button").all():
        box = button.bounding_box()
        assert box["height"] >= 44 and box["width"] >= 44 and box["x"] + box["width"] <= 320
    toast.dispatch_event("pointerdown", {"pointerType":"touch","pointerId":7})
    page.wait_for_function("timer.playState === 'paused' && !timer.pending")
    toast.dispatch_event("pointerup", {"pointerType":"touch","pointerId":7})
    page.wait_for_function("timer.playState === 'running'")
    toast.locator("[data-toast-undo]").tap()
    assert page.evaluate("window.undoCount") == 1
