(() => {
  const state = {
    customers: [],
    logs: [],
    settings: {},
    filter: "all",
    search: "",
    logFilter: "",
    selectedDow: 4,
    activeTab: "rentals",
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
    }, 3200);
  }

  async function api(url, options = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401) {
      window.location.href = "/login";
      throw new Error("Unauthorized");
    }
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  function switchTab(tab) {
    state.activeTab = tab;
    ["rentals", "logs", "settings"].forEach((t) => {
      $(`tab-${t}`).classList.toggle("hidden", t !== tab);
    });
    document.querySelectorAll("[data-tab]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tab);
    });
    if (tab === "logs") {
      loadLogs();
    }
  }

  function renderBanner() {
    const banner = $("modeBanner");
    const provider = state.settings.provider || "dry_run";
    if (provider === "dry_run") {
      banner.className = "banner warn";
      banner.innerHTML = `
        <span><strong>Dry-Run Mode:</strong> Reminders are simulated in Logs. Switch to <em>Free Mobile Push Alert (ntfy.sh)</em> in Settings to get free alerts on your phone, or use <em>Open in WhatsApp</em> anytime.</span>
        <button class="btn btn-sm" type="button" id="bannerSettingsBtn">Setup Free Alerts</button>
      `;
      banner.classList.remove("hidden");
      $("bannerSettingsBtn").onclick = () => switchTab("settings");
    } else if (provider === "ntfy" && !state.settings.ntfy_topic) {
      banner.className = "banner warn";
      banner.innerHTML = `
        <span><strong>Finish ntfy Setup:</strong> Enter a secret ntfy topic in Settings so your phone receives free due-rent alerts.</span>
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
        const hay = `${c.name} ${c.phone} ${c.car_model} ${c.rego}`.toLowerCase();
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

        return `
          <article class="customer-card ${c.is_due_soon ? "due-soon" : ""} ${c.status === "paused" ? "paused" : ""}">
            <div class="card-top">
              <div>
                <h3 class="customer-name">${escapeHtml(c.name)}</h3>
                <div class="customer-sub">${escapeHtml(carText)} · ${escapeHtml(c.phone)}</div>
              </div>
              <div class="amount-pill">${escapeHtml(c.amount_formatted)}</div>
            </div>

            <div class="badges">${statusBadge}${readyBadge}${dueBadge}${failBadge}</div>

            <div class="schedule-meta">
              <div>Schedule: <strong>${escapeHtml(c.schedule_label)}</strong></div>
              <div>Next Reminder: <strong>${escapeHtml(c.next_run_local)}</strong></div>
              <div>Last Sent: <strong>${escapeHtml(c.last_sent_local)}</strong> · Last Paid: <strong>${escapeHtml(c.last_paid_local)}</strong></div>
            </div>

            <div class="card-actions">
              <a class="btn btn-whatsapp" href="${escapeHtml(c.wa_me_url)}" target="_blank" rel="noopener">Open in WhatsApp</a>
              ${
                c.pending_manual_send
                  ? `<button class="btn" type="button" data-action="mark_sent" data-id="${c.id}">Sent ✓</button>`
                  : `<button class="btn" type="button" data-action="send" data-id="${c.id}">Send Auto Now</button>`
              }
              <button class="btn btn-primary" type="button" data-action="paid" data-id="${c.id}">Mark Paid</button>
            </div>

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
    populateSettings(data.settings || {});
    renderStats(data.stats || {});
    renderCustomers();
    if (state.activeTab === "logs") renderLogs(state.logs);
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
    $("custCar").value = isEdit ? customer.car_model : "";
    $("custRego").value = isEdit ? customer.rego : "";
    $("custAmount").value = isEdit ? customer.rent_amount : "";
    $("custFrequency").value = isEdit ? customer.frequency : "weekly";
    $("custSendTime").value = isEdit ? customer.send_time : "09:00";
    $("custDayOfMonth").value = isEdit ? customer.day_of_month : 1;
    $("custIntervalDays").value = isEdit ? customer.interval_days : 7;
    $("custAnchorDate").value = isEdit ? customer.anchor_date : new Date().toISOString().slice(0, 10);
    $("custTimezone").value = isEdit
      ? customer.timezone
      : state.settings.timezone || "Australia/Sydney";
    $("custCustomMessage").value = isEdit ? customer.custom_message : "";
    selectWeekday(isEdit ? customer.day_of_week : 4);
    updateFrequencyUI();
    $("customerModal").classList.add("open");
    refreshPreview();
  }

  function closeCustomerModal() {
    $("customerModal").classList.remove("open");
  }

  async function handleCardAction(action, id) {
    const customer = state.customers.find((c) => c.id === id);
    if (!customer) return;

    if (action === "edit") {
      openCustomerModal(customer);
      return;
    }

    if (action === "delete") {
      if (!confirm(`Delete ${customer.name}?`)) return;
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
      await api(`/api/customers/${id}/mark-paid`, { method: "POST" });
      showToast(`Marked ${customer.name} paid — next reminder scheduled.`);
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

  function bindEvents() {
    document.querySelectorAll("[data-tab]").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    $("topAddBtn").addEventListener("click", () => openCustomerModal());
    $("mobileAddBtn").addEventListener("click", () => openCustomerModal());
    $("closeModalBtn").addEventListener("click", closeCustomerModal);
    $("customerModal").addEventListener("click", (e) => {
      if (e.target === $("customerModal")) closeCustomerModal();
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
      handleCardAction(btn.dataset.action, Number(btn.dataset.id)).catch((err) =>
        showToast(err.message, true)
      );
    });

    document.querySelectorAll("#weekdayPicker .day-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectWeekday(btn.dataset.dow);
        refreshPreview();
      });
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
        car_model: $("custCar").value,
        rego: $("custRego").value,
        rent_amount: $("custAmount").value,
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
        closeCustomerModal();
        await loadDashboard();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $("setProvider").addEventListener("change", toggleProviderBoxes);

    $("genTopicBtn").addEventListener("click", () => {
      const rand = Math.random().toString(36).slice(2, 10);
      $("setNtfyTopic").value = `au-rent-${rand}`;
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
