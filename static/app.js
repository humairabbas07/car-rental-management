(() => {
  const state = {
    customers: [],
    logs: [],
    finance: { summary: {}, cars: [], expenses: [], payments: [] },
    settings: {},
    filter: "all",
    search: "",
    logFilter: "",
    financePeriod: "all",
    ledgerFilter: "all",
    selectedDow: 4,
    activeTab: "rentals",
    confirmArmed: {},
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(msg, isError = false) {
    const el = $("toast");
    el.textContent = msg;
    el.className = `toast show${isError ? " error" : ""}`;
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => {
      el.className = "toast";
    }, 3400);
  }

  async function api(url, options = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401) {
      window.location.replace("/login");
      throw new Error("Unauthorized");
    }
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  function armOrConfirm(key, btnEl, label = "Tap again to delete") {
    if (state.confirmArmed[key]) {
      delete state.confirmArmed[key];
      return true;
    }
    state.confirmArmed[key] = true;
    const prevText = btnEl.textContent;
    btnEl.textContent = label;
    setTimeout(() => {
      if (state.confirmArmed[key]) {
        delete state.confirmArmed[key];
        if (btnEl.isConnected) btnEl.textContent = prevText;
      }
    }, 3000);
    return false;
  }

  function switchTab(tab) {
    state.activeTab = tab;
    ["rentals", "finance", "logs", "settings"].forEach((t) => {
      $(`tab-${t}`).classList.toggle("hidden", t !== tab);
    });
    document.querySelectorAll("[data-tab]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tab);
    });
    if (tab === "logs") loadLogs();
    if (tab === "finance") loadFinance();
  }

  function localTodayIso() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  let savedScrollY = 0;

  function openModal(modalId) {
    const el = $(modalId);
    if (!el.classList.contains("open")) {
      savedScrollY = window.scrollY || 0;
      document.body.classList.add("modal-open");
      el.classList.add("open");
      el.setAttribute("aria-hidden", "false");
      window.scrollTo(0, 0);
      if (!history.state || !history.state.modal) {
        history.pushState({ modal: modalId }, "");
      }
    }
  }

  function closeAllModals(fromPopState = false) {
    let wasOpen = false;
    ["customerModal", "expenseModal", "paymentModal"].forEach((id) => {
      const el = $(id);
      if (el && el.classList.contains("open")) {
        el.classList.remove("open");
        el.setAttribute("aria-hidden", "true");
        wasOpen = true;
      }
    });
    document.body.classList.remove("modal-open");
    if (wasOpen) {
      window.scrollTo(0, savedScrollY);
    }
    if (wasOpen && !fromPopState && history.state && history.state.modal) {
      history.replaceState({ page: "dashboard" }, "");
    }
  }

  window.addEventListener("popstate", () => {
    closeAllModals(true);
  });

  function renderBanner() {
    const banner = $("modeBanner");
    const provider = state.settings.provider || "dry_run";
    if (state.ephemeralStorage) {
      banner.className = "banner warn";
      banner.innerHTML = `
        <span><strong>Temporary Storage Warning:</strong> Add your Neon <code>DATABASE_URL</code> in Vercel Project Settings → Environment Variables and redeploy so your customers aren't wiped on serverless restarts.</span>
      `;
      banner.classList.remove("hidden");
      return;
    }
    if (provider === "dry_run") {
      banner.className = "banner warn";
      banner.innerHTML = `
        <span><strong>Dry-Run Mode:</strong> Reminders are simulated in Logs. Switch to <em>Free Mobile Push Alert (ntfy.sh)</em> in Settings to get free alerts on your phone, or use <em>Open in WhatsApp</em> / <em>Share to Group</em> anytime.</span>
        <button class="btn btn-sm" type="button" id="bannerSettingsBtn">Setup Free Alerts</button>
      `;
      banner.classList.remove("hidden");
      $("bannerSettingsBtn").onclick = () => switchTab("settings");
    } else if (provider === "ntfy" && !state.settings.ntfy_topic) {
      banner.className = "banner warn";
      banner.innerHTML = `
        <span><strong>Finish ntfy Setup:</strong> Generate a secret ntfy topic in Settings so your phone receives free due-rent alerts.</span>
        <button class="btn btn-sm" type="button" id="bannerSettingsBtn">Add Topic</button>
      `;
      banner.classList.remove("hidden");
      $("bannerSettingsBtn").onclick = () => switchTab("settings");
    } else {
      banner.className = "banner hidden";
    }
  }

  function renderStats(stats) {
    $("statActive").textContent = stats.active_customers ?? 0;
    $("statDueSoon").textContent = stats.due_soon ?? 0;
    $("statWeeklyTotal").textContent = stats.weekly_rent_total ?? "$0";
    $("statSentFailed").textContent = `${stats.recent_sent ?? 0} / ${stats.recent_failed ?? 0}`;
    const chip = $("dueFilterChip");
    if (chip) {
      const count = stats.due_soon ?? 0;
      chip.textContent = count > 0 ? `Due Now (${count})` : "Due Now";
    }
  }

  function filteredCustomers() {
    const q = state.search.trim().toLowerCase();
    return state.customers.filter((c) => {
      if (state.filter === "active" && c.status !== "active") return false;
      if (state.filter === "paused" && c.status !== "paused") return false;
      if (state.filter === "due" && !c.is_due_soon) return false;
      if (q) {
        const hay = `${c.name} ${c.phone} ${c.driver_licence} ${c.car_model} ${c.rego} ${c.whatsapp_group_name}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function renderCustomers() {
    const list = $("customersList");
    const rows = filteredCustomers();
    if (!rows.length) {
      list.innerHTML = `
        <div class="empty-state">
          <div style="font-size:28px;margin-bottom:8px">🚙</div>
          <div style="font-weight:700;margin-bottom:4px">No matching rental customers</div>
          <div class="muted" style="margin-bottom:14px">Add your first customer to start scheduling WhatsApp rent reminders.</div>
          <button class="btn btn-primary" type="button" id="emptyAddBtn">+ Add Rental Customer</button>
        </div>
      `;
      const btn = $("emptyAddBtn");
      if (btn) btn.onclick = () => openCustomerModal();
      return;
    }

    list.innerHTML = rows
      .map((c) => {
        const carText = [c.car_model, c.rego].filter(Boolean).join(" · ") || "No vehicle listed";
        const statusBadge = `<span class="badge ${escapeHtml(c.status)}">${escapeHtml(c.status.toUpperCase())}</span>`;
        const readyBadge = c.pending_manual_send ? `<span class="badge due">READY TO SEND</span>` : "";
        const dueBadge = !c.pending_manual_send && c.is_due_soon ? `<span class="badge due">DUE SOON</span>` : "";
        const failBadge =
          c.last_status && c.last_status.startsWith("failed")
            ? `<span class="badge failed">LAST SEND FAILED</span>`
            : "";
        const target = c.send_target === "group" ? "group" : "individual";
        const targetLabel =
          target === "group"
            ? `GROUP${c.whatsapp_group_name ? `: ${c.whatsapp_group_name}` : ""}`
            : "INDIVIDUAL";
        const targetBadge = `<span class="badge">${escapeHtml(targetLabel)}</span>`;

        const licenceLine = c.driver_licence
          ? `<div>Driving Licence: <strong>${escapeHtml(c.driver_licence)}</strong>${
              c.licence_expiry ? ` (Exp ${escapeHtml(c.licence_expiry)})` : ""
            }</div>`
          : "";

        const actionButtons = [];
        if (target === "group") {
          actionButtons.push(
            `<button class="btn btn-group" type="button" data-action="share_group" data-id="${c.id}">Share to Group</button>`
          );
        } else {
          actionButtons.push(
            `<a class="btn btn-whatsapp" href="${escapeHtml(c.wa_me_url)}" target="_blank" rel="noopener">Open in WhatsApp</a>`
          );
        }
        if (c.pending_manual_send) {
          actionButtons.push(
            `<button class="btn" type="button" data-action="mark_sent" data-id="${c.id}">Sent ✓</button>`
          );
        } else {
          actionButtons.push(
            `<button class="btn" type="button" data-action="send" data-id="${c.id}">Send Auto Now</button>`
          );
        }
        actionButtons.push(
          `<button class="btn btn-primary" type="button" data-action="paid" data-id="${c.id}">Mark Paid</button>`
        );

        const contactSub =
          target === "group"
            ? c.whatsapp_group_name || c.phone || "WhatsApp Group"
            : c.phone;

        return `
          <article class="customer-card ${c.is_due_soon ? "due-soon" : ""} ${c.status === "paused" ? "paused" : ""}">
            <div class="card-top">
              <div>
                <h3 class="customer-name">${escapeHtml(c.name)}</h3>
                <div class="customer-sub">${escapeHtml(carText)} · ${escapeHtml(contactSub)}</div>
              </div>
              <div class="amount-pill">${escapeHtml(c.amount_formatted)}</div>
            </div>

            <div class="badges">${statusBadge}${readyBadge}${dueBadge}${targetBadge}${failBadge}</div>

            <div class="schedule-meta">
              ${licenceLine}
              <div>Schedule: <strong>${escapeHtml(c.schedule_label)}</strong></div>
              <div>Next Reminder: <strong>${escapeHtml(c.next_run_local)}</strong></div>
              <div>Last Sent: <strong>${escapeHtml(c.last_sent_local)}</strong> · Last Paid: <strong>${escapeHtml(c.last_paid_local)}</strong></div>
            </div>

            <div class="card-actions">${actionButtons.join("")}</div>

            <div class="card-footer-actions">
              <button class="btn btn-sm" type="button" data-action="toggle" data-id="${c.id}">
                ${c.status === "active" ? "Pause" : "Resume"}
              </button>
              <button class="btn btn-sm" type="button" data-action="edit" data-id="${c.id}">Edit</button>
              <button class="btn btn-sm btn-danger" type="button" data-action="delete" data-id="${c.id}">Delete</button>
            </div>
          </article>
        `;
      })
      .join("");
  }

  function renderFinance() {
    const fin = state.finance || {};
    const s = fin.summary || {};
    $("finRevenue").textContent = s.total_revenue_formatted || "$0";
    $("finExpenses").textContent = s.total_expenses_formatted || "$0";
    const netEl = $("finNet");
    netEl.textContent = s.net_profit_formatted || "$0";
    netEl.className = `stat-value ${(s.net_profit || 0) >= 0 ? "profit-pos" : "profit-neg"}`;

    const carsList = $("carsFinanceList");
    const cars = fin.cars || [];
    if (!cars.length) {
      carsList.innerHTML = `<div class="empty-state"><div class="muted">No cars yet. Add customers or car expenses to see Revenue vs Expenses per car.</div></div>`;
    } else {
      carsList.innerHTML = cars
        .map((car) => {
          const total = (car.revenue || 0) + (car.expenses || 0);
          const revPct = total > 0 ? Math.round(((car.revenue || 0) / total) * 100) : 50;
          const expPct = total > 0 ? 100 - revPct : 0;
          const netClass = (car.net_profit || 0) >= 0 ? "profit-pos" : "profit-neg";
          const drivers = (car.active_drivers || []).join(", ") || "No active driver";
          return `
            <article class="customer-card">
              <div class="card-top">
                <div>
                  <h3 class="customer-name">${escapeHtml(car.car_model)}${car.rego ? ` · ${escapeHtml(car.rego)}` : ""}</h3>
                  <div class="customer-sub">Driver: ${escapeHtml(drivers)}</div>
                </div>
                <div class="amount-pill ${netClass}">${escapeHtml(car.net_profit_formatted)}</div>
              </div>
              <div class="pl-bar-track">
                <div class="pl-bar-rev" style="width:${revPct}%"></div>
                <div class="pl-bar-exp" style="width:${expPct}%"></div>
              </div>
              <div class="schedule-meta" style="grid-template-columns:repeat(2,1fr)">
                <div>Revenue (${car.payment_count}): <strong class="profit-pos">${escapeHtml(car.revenue_formatted)}</strong></div>
                <div>Expenses (${car.expense_count}): <strong class="profit-neg">${escapeHtml(car.expenses_formatted)}</strong></div>
              </div>
              <div style="display:flex;gap:8px;flex-wrap:wrap">
                <button class="btn btn-sm btn-danger" type="button" data-fin-action="add_exp" data-rego="${escapeHtml(car.rego)}" data-model="${escapeHtml(car.car_model)}">+ Expense</button>
                <button class="btn btn-sm btn-primary" type="button" data-fin-action="add_pay" data-rego="${escapeHtml(car.rego)}" data-model="${escapeHtml(car.car_model)}">+ Rent</button>
              </div>
            </article>
          `;
        })
        .join("");
    }

    const ledgerEl = $("financeLedgerList");
    const items = [];
    if (state.ledgerFilter !== "payments") {
      (fin.expenses || []).forEach((e) =>
        items.push({
          kind: "expense",
          id: e.id,
          date: e.expense_date,
          title: `${e.category} · ${[e.car_model, e.rego].filter(Boolean).join(" ") || "Car"}`,
          sub: e.description || "Expense",
          amount: `-${e.amount_formatted}`,
          cls: "profit-neg",
        })
      );
    }
    if (state.ledgerFilter !== "expenses") {
      (fin.payments || []).forEach((p) =>
        items.push({
          kind: "payment",
          id: p.id,
          date: p.payment_date,
          title: `Rent · ${p.customer_name || "Customer"}${p.rego ? ` (${p.rego})` : ""}`,
          sub: p.notes || "Rent payment",
          amount: `+${p.amount_formatted}`,
          cls: "profit-pos",
        })
      );
    }
    items.sort((a, b) => (b.date || "").localeCompare(a.date || "") || (b.id - a.id));

    if (!items.length) {
      ledgerEl.innerHTML = `<div class="empty-state"><div class="muted">No expenses or payments recorded in this period.</div></div>`;
      return;
    }

    ledgerEl.innerHTML = items
      .map(
        (it) => `
        <article class="customer-card">
          <div class="card-top">
            <div>
              <h3 class="customer-name" style="font-size:15px">${escapeHtml(it.title)}</h3>
              <div class="customer-sub">${escapeHtml(it.date)} · ${escapeHtml(it.sub)}</div>
            </div>
            <div style="text-align:right">
              <div class="amount-pill ${it.cls}" style="font-size:16px">${escapeHtml(it.amount)}</div>
              <button class="btn btn-sm btn-danger" style="margin-top:6px" type="button" data-ledger-del="${it.kind}" data-id="${it.id}">Delete</button>
            </div>
          </div>
        </article>
      `
      )
      .join("");
  }

  function renderLogs(logs) {
    const list = $("logsList");
    if (!logs.length) {
      list.innerHTML = `<div class="empty-state"><div class="muted">No reminder logs yet.</div></div>`;
      return;
    }
    list.innerHTML = logs
      .map((l) => {
        const badgeClass =
          l.status === "failed" ? "failed" : l.status === "paid" ? "completed" : "active";
        return `
          <article class="customer-card">
            <div class="card-top">
              <div>
                <h3 class="customer-name">${escapeHtml(l.customer_name)}</h3>
                <div class="customer-sub">${escapeHtml(l.phone)} · ${escapeHtml(l.created_local)}</div>
              </div>
              <span class="badge ${badgeClass}">${escapeHtml(l.status.toUpperCase())}</span>
            </div>
            <div class="schedule-meta" style="margin-top:8px">
              <div>Provider: <strong>${escapeHtml(l.provider)}</strong> · Trigger: <strong>${escapeHtml(l.trigger_type)}</strong></div>
            </div>
            ${l.message_body ? `<div class="preview-box">${escapeHtml(l.message_body)}</div>` : ""}
            ${l.error_message ? `<div class="alert-error" style="margin-top:8px;margin-bottom:0">${escapeHtml(l.error_message)}</div>` : ""}
          </article>
        `;
      })
      .join("");
  }

  function populateSettings(s) {
    state.settings = s;
    $("headerBusinessName").textContent = s.business_name || "AU Car Rentals";
    $("headerProviderBadge").textContent = `Provider: ${s.provider || "dry_run"}`;
    $("setBusinessName").value = s.business_name || "";
    $("setTimezone").value = s.timezone || "Australia/Sydney";
    $("setPayDetails").value = s.pay_details || "";
    $("setDefaultTemplate").value = s.default_template || "";
    $("setProvider").value = s.provider || "dry_run";
    $("setNtfyTopic").value = s.ntfy_topic || "";
    $("setNtfyServer").value = s.ntfy_server || "https://ntfy.sh";
    $("setNtfyAppUrl").value = s.ntfy_app_url || window.location.origin;
    $("setNtfyToken").value = s.ntfy_token || "";
    $("setGroupWebhook").value = s.group_webhook_url || "";
    $("setMetaPhoneId").value = s.meta_phone_number_id || "";
    $("setMetaToken").value = s.meta_access_token || "";
    $("setMetaUseTemplate").value = String(s.meta_use_template || "false");
    $("setMetaTemplateName").value = s.meta_template_name || "rent_reminder";
    $("setMetaTemplateLang").value = s.meta_template_lang || "en_AU";
    $("setTwilioSid").value = s.twilio_account_sid || "";
    $("setTwilioToken").value = s.twilio_auth_token || "";
    $("setTwilioFrom").value = s.twilio_whatsapp_from || "whatsapp:+14155238886";
    toggleProviderBoxes();
    renderBanner();
  }

  function toggleProviderBoxes() {
    const p = $("setProvider").value;
    $("ntfyConfigBox").classList.toggle("hidden", p !== "ntfy");
    $("metaConfigBox").classList.toggle("hidden", p !== "meta_cloud");
    $("twilioConfigBox").classList.toggle("hidden", p !== "twilio");
  }

  async function loadDashboard() {
    const data = await api("/api/dashboard");
    state.customers = data.customers || [];
    state.logs = data.logs || [];
    state.ephemeralStorage = Boolean(data.ephemeral_storage);
    populateSettings(data.settings || {});
    renderStats(data.stats || {});
    renderCustomers();
    if (state.activeTab === "logs") renderLogs(state.logs);
    if (state.activeTab === "finance") await loadFinance();
  }

  async function loadFinance() {
    const data = await api(`/api/finance?period=${encodeURIComponent(state.financePeriod)}`);
    state.finance = data;
    renderFinance();
  }

  async function loadLogs() {
    const qs = new URLSearchParams({ limit: "60" });
    if (state.logFilter) qs.set("status", state.logFilter);
    const data = await api(`/api/logs?${qs.toString()}`);
    state.logs = data.logs || [];
    renderLogs(state.logs);
  }

  function updateFrequencyUI() {
    const freq = $("custFrequency").value;
    $("weeklyOptions").classList.toggle("hidden", freq !== "weekly");
    $("monthlyOptions").classList.toggle("hidden", freq !== "monthly");
    $("intervalOptions").classList.toggle("hidden", freq !== "every_n_days");
    $("anchorOptions").classList.toggle("hidden", !["fortnightly", "every_n_days", "once"].includes(freq));
    $("anchorLabel").textContent = freq === "once" ? "Send Date" : "Start / Anchor Date";
  }

  function selectSendTarget(target) {
    const t = target === "group" ? "group" : "individual";
    $("custSendTarget").value = t;
    document.querySelectorAll("#targetToggle .seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.target === t);
    });
    const isGroup = t === "group";
    $("groupOptions").classList.toggle("hidden", !isGroup);
    $("custPhone").required = !isGroup;
    $("custPhoneLabel").textContent = isGroup ? "WhatsApp Phone (Optional)" : "WhatsApp Phone (AU) *";
    $("custGroupName").required = isGroup;
  }

  function selectWeekday(dow) {
    state.selectedDow = Number(dow);
    document.querySelectorAll("#weekdayPicker .day-btn").forEach((btn) => {
      btn.classList.toggle("active", Number(btn.dataset.dow) === state.selectedDow);
    });
  }

  let previewTimer = null;
  function refreshPreview() {
    clearTimeout(previewTimer);
    previewTimer = setTimeout(async () => {
      try {
        const res = await api("/api/preview-message", {
          method: "POST",
          body: JSON.stringify({
            name: $("custName").value,
            car_model: $("custCar").value,
            rego: $("custRego").value,
            rent_amount: $("custAmount").value || 0,
            frequency: $("custFrequency").value,
            send_time: $("custSendTime").value,
            day_of_week: state.selectedDow,
            day_of_month: $("custDayOfMonth").value || 1,
            interval_days: $("custIntervalDays").value || 7,
            anchor_date: $("custAnchorDate").value,
            timezone: $("custTimezone").value,
            custom_message: $("custCustomMessage").value,
          }),
        });
        $("livePreviewBox").textContent = res.rendered_message;
        $("previewNextRun").textContent = `Next: ${res.next_run_local}`;
      } catch (_) {}
    }, 180);
  }

  function openCustomerModal(customer = null) {
    const isEdit = Boolean(customer);
    $("modalTitle").textContent = isEdit ? "Edit Customer" : "Add Rental Customer";
    $("custId").value = isEdit ? customer.id : "";
    $("custName").value = isEdit ? customer.name : "";
    $("custPhone").value = isEdit ? customer.phone : "";
    $("custLicence").value = isEdit ? customer.driver_licence || "" : "";
    $("custLicenceExpiry").value = isEdit ? customer.licence_expiry || "" : "";
    $("custCar").value = isEdit ? customer.car_model : "";
    $("custRego").value = isEdit ? customer.rego : "";
    $("custAmount").value = isEdit ? customer.rent_amount : "";
    $("custGroupName").value = isEdit ? customer.whatsapp_group_name || "" : "";
    $("custGroupLink").value = isEdit ? customer.whatsapp_group_link || "" : "";
    $("custFrequency").value = isEdit ? customer.frequency : "weekly";
    $("custSendTime").value = isEdit ? customer.send_time : "09:00";
    $("custDayOfMonth").value = isEdit ? customer.day_of_month : 1;
    $("custIntervalDays").value = isEdit ? customer.interval_days : 7;
    $("custAnchorDate").value = isEdit ? customer.anchor_date : localTodayIso();
    $("custTimezone").value = isEdit
      ? customer.timezone
      : state.settings.timezone || "Australia/Sydney";
    $("custCustomMessage").value = isEdit ? customer.custom_message : "";
    selectWeekday(isEdit ? customer.day_of_week : 4);
    updateFrequencyUI();
    selectSendTarget(isEdit && customer.send_target === "group" ? "group" : "individual");
    openModal("customerModal");
    refreshPreview();
  }

  function openExpenseModal(rego = "", carModel = "") {
    $("expRego").value = rego;
    $("expCarModel").value = carModel;
    $("expAmount").value = "";
    $("expDate").value = localTodayIso();
    $("expDesc").value = "";
    openModal("expenseModal");
  }

  function openPaymentModal(rego = "", carModel = "") {
    const sel = $("payCustomerSelect");
    sel.innerHTML =
      `<option value="">-- Manual / Other Car --</option>` +
      state.customers
        .map(
          (c) =>
            `<option value="${c.id}" data-rego="${escapeHtml(c.rego)}" data-model="${escapeHtml(c.car_model)}" data-amt="${c.rent_amount}">${escapeHtml(c.name)} (${escapeHtml(c.rego || c.car_model || "Car")})</option>`
        )
        .join("");
    $("payRego").value = rego;
    $("payCarModel").value = carModel;
    $("payAmount").value = "";
    $("payDate").value = localTodayIso();
    $("payNotes").value = "";
    openModal("paymentModal");
  }

  async function shareToGroup(customer) {
    const text = customer.rendered_message || "";
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      }
    } catch (_) {}

    if (navigator.share) {
      try {
        await navigator.share({
          title: `Rent Reminder: ${customer.name}`,
          text,
        });
        showToast("Shared message! Tap 'Sent ✓' once posted.");
        return;
      } catch (err) {
        if (err && err.name === "AbortError") return;
      }
    }

    if (customer.whatsapp_group_link) {
      window.open(customer.whatsapp_group_link, "_blank", "noopener");
      showToast("Message copied! Paste it into the WhatsApp group.");
    } else {
      showToast("Message copied! Open your WhatsApp group and paste.");
    }
  }

  async function handleCardAction(action, id, btnEl) {
    const customer = state.customers.find((c) => c.id === id);
    if (!customer) return;

    if (action === "edit") {
      openCustomerModal(customer);
      return;
    }

    if (action === "share_group") {
      await shareToGroup(customer);
      return;
    }

    if (action === "delete") {
      if (!armOrConfirm(`cust_${id}`, btnEl, "Confirm?")) return;
      await api(`/api/customers/${id}`, { method: "DELETE" });
      showToast("Customer deleted.");
      await loadDashboard();
      return;
    }

    if (action === "toggle") {
      await api(`/api/customers/${id}/toggle`, { method: "POST" });
      showToast(customer.status === "active" ? "Reminder paused." : "Reminder resumed.");
      await loadDashboard();
      return;
    }

    if (action === "paid") {
      await api(`/api/customers/${id}/mark-paid`, { method: "POST", body: JSON.stringify({}) });
      showToast(`Logged payment for ${customer.name} & scheduled next cycle.`);
      await loadDashboard();
      return;
    }

    if (action === "mark_sent") {
      await api(`/api/customers/${id}/mark-sent`, { method: "POST" });
      showToast(`Marked ${customer.name} reminder as sent.`);
      await loadDashboard();
      return;
    }

    if (action === "send") {
      try {
        const res = await api(`/api/customers/${id}/send-now`, {
          method: "POST",
          body: JSON.stringify({}),
        });
        const label =
          res.status === "simulated"
            ? `Simulated message logged for ${customer.name}`
            : res.status === "notified"
              ? `Push alert sent to your phone for ${customer.name}!`
              : `WhatsApp sent to ${customer.name}!`;
        showToast(label);
      } catch (err) {
        showToast(err.message, true);
      }
      await loadDashboard();
    }
  }

  function generateRandomTopic() {
    const chars = "abcdefghijkmnpqrstuvwxyz23456789";
    const arr = new Uint8Array(18);
    if (window.crypto && window.crypto.getRandomValues) {
      window.crypto.getRandomValues(arr);
    } else {
      for (let i = 0; i < arr.length; i++) arr[i] = Math.floor(Math.random() * 256);
    }
    let out = "au-rent-";
    for (let i = 0; i < arr.length; i++) out += chars[arr[i] % chars.length];
    return out;
  }

  function bindEvents() {
    document.querySelectorAll("[data-tab]").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    $("topAddBtn").addEventListener("click", () => openCustomerModal());
    $("closeModalBtn").addEventListener("click", () => closeAllModals(false));
    $("closeExpenseModalBtn").addEventListener("click", () => closeAllModals(false));
    $("closePaymentModalBtn").addEventListener("click", () => closeAllModals(false));

    ["customerModal", "expenseModal", "paymentModal"].forEach((id) => {
      $(id).addEventListener("click", (e) => {
        if (e.target === $(id)) closeAllModals(false);
      });
    });

    $("addExpenseBtn").addEventListener("click", () => openExpenseModal());
    $("addPaymentBtn").addEventListener("click", () => openPaymentModal());

    $("payCustomerSelect").addEventListener("change", (e) => {
      const opt = e.target.selectedOptions[0];
      if (!opt || !opt.value) return;
      $("payRego").value = opt.dataset.rego || "";
      $("payCarModel").value = opt.dataset.model || "";
      $("payAmount").value = opt.dataset.amt || "";
    });

    $("searchInput").addEventListener("input", (e) => {
      state.search = e.target.value;
      renderCustomers();
    });

    document.querySelectorAll("[data-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.filter = btn.dataset.filter;
        document.querySelectorAll("[data-filter]").forEach((b) => b.classList.toggle("active", b === btn));
        renderCustomers();
      });
    });

    document.querySelectorAll("[data-period]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.financePeriod = btn.dataset.period;
        document.querySelectorAll("[data-period]").forEach((b) => b.classList.toggle("active", b === btn));
        loadFinance().catch((err) => showToast(err.message, true));
      });
    });

    document.querySelectorAll("[data-ledger]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.ledgerFilter = btn.dataset.ledger;
        document.querySelectorAll("[data-ledger]").forEach((b) => b.classList.toggle("active", b === btn));
        renderFinance();
      });
    });

    document.querySelectorAll("[data-log-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.logFilter = btn.dataset.logFilter;
        document
          .querySelectorAll("[data-log-filter]")
          .forEach((b) => b.classList.toggle("active", b === btn));
        loadLogs();
      });
    });

    $("customersList").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-action]");
      if (!btn) return;
      handleCardAction(btn.dataset.action, Number(btn.dataset.id), btn).catch((err) =>
        showToast(err.message, true)
      );
    });

    $("carsFinanceList").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-fin-action]");
      if (!btn) return;
      if (btn.dataset.finAction === "add_exp") {
        openExpenseModal(btn.dataset.rego || "", btn.dataset.model || "");
      } else if (btn.dataset.finAction === "add_pay") {
        openPaymentModal(btn.dataset.rego || "", btn.dataset.model || "");
      }
    });

    $("financeLedgerList").addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-ledger-del]");
      if (!btn) return;
      const kind = btn.dataset.ledgerDel;
      const id = Number(btn.dataset.id);
      if (!armOrConfirm(`led_${kind}_${id}`, btn, "Confirm?")) return;
      try {
        await api(`/api/${kind === "expense" ? "expenses" : "payments"}/${id}`, { method: "DELETE" });
        showToast("Entry deleted.");
        await loadFinance();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    document.querySelectorAll("#weekdayPicker .day-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectWeekday(btn.dataset.dow);
        refreshPreview();
      });
    });

    document.querySelectorAll("#targetToggle .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => selectSendTarget(btn.dataset.target));
    });

    [
      "custName",
      "custCar",
      "custRego",
      "custAmount",
      "custFrequency",
      "custSendTime",
      "custDayOfMonth",
      "custIntervalDays",
      "custAnchorDate",
      "custTimezone",
      "custCustomMessage",
    ].forEach((id) => {
      $(id).addEventListener("input", () => {
        if (id === "custFrequency") updateFrequencyUI();
        refreshPreview();
      });
      $(id).addEventListener("change", () => {
        if (id === "custFrequency") updateFrequencyUI();
        refreshPreview();
      });
    });

    $("customerForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = $("custId").value;
      const payload = {
        name: $("custName").value,
        phone: $("custPhone").value,
        driver_licence: $("custLicence").value,
        licence_expiry: $("custLicenceExpiry").value,
        car_model: $("custCar").value,
        rego: $("custRego").value,
        rent_amount: $("custAmount").value,
        send_target: $("custSendTarget").value,
        whatsapp_group_name: $("custGroupName").value,
        whatsapp_group_link: $("custGroupLink").value,
        frequency: $("custFrequency").value,
        send_time: $("custSendTime").value,
        day_of_week: state.selectedDow,
        day_of_month: Number($("custDayOfMonth").value || 1),
        interval_days: Number($("custIntervalDays").value || 7),
        anchor_date: $("custAnchorDate").value,
        timezone: $("custTimezone").value,
        custom_message: $("custCustomMessage").value,
      };
      try {
        if (id) {
          await api(`/api/customers/${id}`, { method: "PUT", body: JSON.stringify(payload) });
          showToast("Customer updated.");
        } else {
          await api("/api/customers", { method: "POST", body: JSON.stringify(payload) });
          showToast("Customer added & scheduled.");
        }
        closeAllModals(false);
        await loadDashboard();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $("expenseForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/api/expenses", {
          method: "POST",
          body: JSON.stringify({
            rego: $("expRego").value,
            car_model: $("expCarModel").value,
            category: $("expCategory").value,
            amount: $("expAmount").value,
            expense_date: $("expDate").value,
            description: $("expDesc").value,
          }),
        });
        closeAllModals(false);
        showToast("Car expense saved.");
        await loadFinance();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $("paymentForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/api/payments", {
          method: "POST",
          body: JSON.stringify({
            customer_id: $("payCustomerSelect").value || null,
            rego: $("payRego").value,
            car_model: $("payCarModel").value,
            amount: $("payAmount").value,
            payment_date: $("payDate").value,
            notes: $("payNotes").value,
          }),
        });
        closeAllModals(false);
        showToast("Rent payment logged.");
        await loadFinance();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $("setProvider").addEventListener("change", toggleProviderBoxes);

    $("genTopicBtn").addEventListener("click", () => {
      $("setNtfyTopic").value = generateRandomTopic();
    });

    $("testNtfyBtn").addEventListener("click", async () => {
      try {
        await api("/api/settings/test-ntfy", {
          method: "POST",
          body: JSON.stringify({
            ntfy_server: $("setNtfyServer").value,
            ntfy_topic: $("setNtfyTopic").value,
            ntfy_app_url: $("setNtfyAppUrl").value,
            ntfy_token: $("setNtfyToken").value,
          }),
        });
        showToast("Test push sent! Check the ntfy app on your phone.");
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $("templateTokens").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-token]");
      if (!btn) return;
      const ta = $("setDefaultTemplate");
      const token = btn.dataset.token;
      const start = ta.selectionStart ?? ta.value.length;
      const end = ta.selectionEnd ?? ta.value.length;
      ta.value = ta.value.slice(0, start) + token + ta.value.slice(end);
      ta.focus();
    });

    $("settingsForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData($("settingsForm"));
      const payload = Object.fromEntries(fd.entries());
      try {
        const res = await api("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
        populateSettings(res.settings || {});
        showToast("Settings saved.");
        await loadDashboard();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $("testSendBtn").addEventListener("click", async () => {
      const phone = $("testPhoneInput").value.trim();
      if (!phone) {
        showToast("Enter a mobile number to test.", true);
        return;
      }
      try {
        const res = await api("/api/settings/test-send", {
          method: "POST",
          body: JSON.stringify({ phone }),
        });
        showToast(`Test sent via ${res.provider}!`);
        await loadDashboard();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $("runDueCheckBtn").addEventListener("click", async () => {
      try {
        const res = await api("/api/scheduler/run-now", { method: "POST" });
        showToast(`Due check complete (${res.processed} processed).`);
        await loadDashboard();
        await loadLogs();
      } catch (err) {
        showToast(err.message, true);
      }
    });
  }

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  const urlParams = new URLSearchParams(window.location.search);
  const initialFilter = urlParams.get("filter");
  if (initialFilter && ["all", "due", "active", "paused"].includes(initialFilter)) {
    state.filter = initialFilter;
    document.querySelectorAll("[data-filter]").forEach((b) =>
      b.classList.toggle("active", b.dataset.filter === initialFilter)
    );
  }

  bindEvents();
  loadDashboard().catch((err) => showToast(err.message, true));
})();
