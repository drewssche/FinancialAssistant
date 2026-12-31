(() => {
  window.App = window.App || {};
  window.App.templates = window.App.templates || {};
  window.App.templates.shell = `

    <div id="appShell" class="app-shell hidden">
      <div id="mobileNavOverlay" class="mobile-nav-overlay hidden"></div>
      <button id="mobileNavToggleBtn" class="mobile-nav-toggle" type="button" aria-label="Открыть меню" aria-expanded="false">☰</button>
      <aside class="sidebar" id="sidebarNav">
        <div class="sidebar-main">
          <div class="sidebar-head">
            <div class="brand" aria-label="ФинАсист">
              <img src="/static/favicon.svg?v=2" alt="" width="40" height="40" />
              <span>ФинАсист</span>
            </div>
            <button id="themeToggle" class="theme-toggle" type="button" aria-label="Сменить тему">
              ${window.App.icons.svg("moon")}${window.App.icons.svg("sun")}
            </button>
            <button id="mobileNavCloseBtn" class="mobile-nav-close" type="button" aria-label="Закрыть меню">×</button>
          </div>
          <div class="sidebar-today">
            <div id="todayWeekday" class="today-weekday">Сегодня</div>
            <div id="todayDate" class="today-date">--</div>
          </div>

          <nav class="nav" id="mainNav">
            <div class="nav-group-title">Обзор</div>
            <button class="nav-btn active" data-section="dashboard">${window.App.icons.svg("dashboard")}Дашборд</button>
            <button class="nav-btn" data-section="operations">${window.App.icons.svg("journal")}Операции</button>
            <button class="nav-btn" data-section="analytics">${window.App.icons.svg("chart")}Аналитика</button>
            <div class="nav-group-title">Учёт</div>
            <button class="nav-btn" data-section="plans">${window.App.icons.svg("calendar")}Планы</button>
            <button class="nav-btn" data-section="debts">${window.App.icons.svg("people")}Долги</button>
            <button class="nav-btn" data-section="currency">${window.App.icons.svg("exchange")}Валюта</button>
            <div class="nav-group-title">Справочники</div>
            <button class="nav-btn" data-section="item_catalog">${window.App.icons.svg("box")}Каталог</button>
            <button class="nav-btn" data-section="categories">${window.App.icons.svg("shapes")}Категории</button>
            <div class="nav-group-title hidden" data-admin-only>Работа</div>
            <button class="nav-btn hidden" data-admin-only data-section="work">${window.App.icons.svg("work")}Табель и зарплата</button>
            <div class="nav-group-title">Система</div>
            <button id="adminNavBtn" class="nav-btn hidden" data-admin-only data-section="admin">${window.App.icons.svg("shield")}Админ</button>
            <button class="nav-btn" data-section="settings">${window.App.icons.svg("sliders")}Настройки</button>
          </nav>
        </div>

        <div class="user-area">
          <div id="sessionStatusRow" class="session-status-panel hidden">
            <div class="session-status-copy">
              <span id="sessionStartedLabel">Сессия</span>
              <strong id="sessionRemainingLabel">Осталось 30 мин</strong>
              <span id="sessionExpiresLabel">Завершится --:--</span>
              <span id="sessionRenewedLabel" class="hidden"></span>
            </div>
            <button id="sessionRefreshBtn" class="btn btn-secondary session-renew-btn" type="button" title="Продлить сессию" aria-label="Продлить сессию"><span aria-hidden="true">⟳</span></button>
          </div>
          <div class="user-block user-block-static">
            <div class="avatar" id="userAvatar" aria-hidden="true">П</div>
            <div class="meta">
              <div id="userName">Пользователь</div>
              <div id="userHandle">Telegram</div>
            </div>
            <button id="sidebarLogoutBtn" class="user-logout-icon-btn" type="button" title="Выйти" aria-label="Выйти">
              <svg class="user-logout-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
                <path d="M10 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"></path>
                <path d="M13 8l5 4-5 4" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"></path>
                <path d="M18 12H9" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"></path>
              </svg>
            </button>
          </div>
        </div>
      </aside>

      <main class="main">
        <header class="topbar">
          <div class="topbar-title-block">
            <button id="sectionBackBtn" class="section-back-btn hidden" type="button" aria-label="Назад" title="Назад">
              <span class="section-back-btn-icon" aria-hidden="true">←</span>
            </button>
            <div>
            <h2 id="sectionTitle">Дашборд</h2>
            <p class="subtitle" id="sectionSubtitle" hidden></p>
            </div>
          </div>
          <div class="top-actions">
            <div class="cta-row">
              <button id="addOperationCta" class="btn btn-cta" aria-label="Добавить операцию" data-quick-tip type="button">${window.App.icons.svg("plus")}<span>Добавить<span class="cta-object"> операцию</span></span></button>
              <button id="scanReceiptCta" class="btn btn-secondary" data-quick-tip type="button">${window.App.icons.svg("receipt")}<span>Сканировать чек</span></button>
              <button id="addPlanCta" class="btn btn-cta hidden btn-icon" type="button" aria-label="Создать план" title="Создать план">${window.App.icons.svg("plus")}</button>
              <button id="addDebtCta" class="btn btn-cta hidden btn-icon" type="button" aria-label="Новый долг" title="Новый долг">${window.App.icons.svg("plus")}</button>
              <button id="addCategoryCta" class="btn btn-cta hidden" type="button">+ Создать категорию</button>
              <button id="addGroupCta" class="btn btn-secondary hidden" type="button">+ Создать группу</button>
              <button id="addItemTemplateCta" class="btn btn-cta hidden" type="button">+ Создать позицию</button>
              <button id="addItemSourceCta" class="btn btn-secondary hidden" type="button">+ Создать источник</button>
            </div>
          </div>
        </header>

        ${window.App.templates.shellSections || ""}

      </main>
      <aside class="activity-rail" aria-label="Быстрые инструменты">
        <button id="activityCenterToggleBtn" class="activity-center-toggle" type="button" aria-label="Открыть последние действия" title="Последние действия" aria-controls="activityCenterDrawer" aria-expanded="false">
          <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
            <path d="M3 12a9 9 0 1 0 3-6.7" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"></path>
            <path d="M3 4.5v5h5M12 7v5l3 2" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"></path>
          </svg>
          <span id="activityCenterBadge" class="activity-center-badge hidden" aria-hidden="true"></span>
        </button>
      </aside>
      <div id="activityCenterOverlay" class="activity-center-overlay hidden" aria-hidden="true"></div>
      <aside id="activityCenterDrawer" class="activity-center-drawer hidden" aria-label="Последние действия" aria-hidden="true">
        <div class="activity-center-head">
          <div>
            <h3>Последние действия</h3>

          </div>
          <button id="activityCenterCloseBtn" class="activity-center-icon-btn" type="button" aria-label="Свернуть последние действия" title="Свернуть">
            <span aria-hidden="true">×</span>
          </button>
        </div>
        <div id="activityCenterList" class="activity-center-list" role="feed" aria-live="polite">
          <div class="activity-center-state muted-small">Загрузка...</div>
        </div>
        <div class="activity-center-footer">
          <button id="activityCenterAllBtn" class="btn btn-secondary" type="button">Вся история</button>
        </div>
      </aside>
      <div id="sessionRecoveryOverlay" class="session-recovery-overlay hidden" role="dialog" aria-modal="true" aria-labelledby="sessionRecoveryTitle">
        <section class="session-recovery-panel">
          <div class="login-brand-motion" aria-hidden="true">
            <img class="login-brand-mark" src="/static/favicon.svg?v=2" alt="" width="52" height="52" />
          </div>
          <h3 id="sessionRecoveryTitle">Нужно обновить сессию</h3>
          <p id="sessionRecoveryMessage">Данные формы сохранены. Обновите авторизацию, чтобы продолжить.</p>
          <button id="sessionRecoveryBtn" class="btn btn-primary" type="button">Продолжить через Telegram</button>
        </section>
      </div>
      <div id="financeCalculatorOverlay" class="finance-calculator-overlay hidden" aria-hidden="true"></div>
      <aside id="financeCalculatorDrawer" class="finance-calculator-drawer hidden" data-modal-layer role="dialog" aria-label="Финансовый калькулятор" aria-hidden="true">
        <div class="finance-calculator-head">
          <div>
            <h3>Калькулятор</h3>

          </div>
          <button id="financeCalculatorClose" class="btn btn-secondary finance-calculator-close" data-modal-close type="button" aria-label="Закрыть калькулятор">×</button>
        </div>
        <div id="financeCalculatorTabs" class="segmented finance-calculator-tabs" role="tablist" aria-label="Режим калькулятора">
          <button class="segmented-btn active" type="button" data-calculator-mode="discount">Скидка</button>
          <button class="segmented-btn" type="button" data-calculator-mode="change">Изменение</button>
          <button class="segmented-btn" type="button" data-calculator-mode="unit">За единицу</button>
          <button class="segmented-btn" type="button" data-calculator-mode="split">Разделить</button>
        </div>
        <div id="financeCalculatorFields" class="finance-calculator-fields"></div>
        <div id="financeCalculatorResult" class="finance-calculator-result" aria-live="polite"></div>
      </aside>
    </div>
`;
})();
