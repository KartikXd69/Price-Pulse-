const state = {
  products: [],
  filter: "all",
  search: "",
  previewData: null,
};

const CURRENCY_SYMBOLS = {
  INR: "₹",
  USD: "$",
  EUR: "€",
  GBP: "£",
};

function fmtPrice(val, currency = "INR") {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  const sym = CURRENCY_SYMBOLS[(currency || "INR").toUpperCase()] || `${currency} `;
  return `${sym}${Number(val).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function fmtTime(iso) {
  if (!iso) return "Never";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleString();
}

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showToast(msg, type = "info") {
  const el = document.getElementById("uiToast");
  el.textContent = msg;
  el.className = `ui-toast ${type}`;
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => {
    el.classList.add("hidden");
  }, 3600);
}

async function api(path, options = {}) {
  const resp = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.error || `Request failed (${resp.status})`);
  }
  return data;
}

function openModal(id) {
  document.getElementById(id).classList.remove("hidden");
}

function closeModal(id) {
  document.getElementById(id).classList.add("hidden");
}

document.querySelectorAll("[data-close]").forEach((btn) => {
  btn.addEventListener("click", () => closeModal(btn.dataset.close));
});

async function loadProducts() {
  try {
    const data = await api("/api/products");
    state.products = data.products || [];
    renderStats(data.stats || {}, data.unread_count || 0);
    renderProducts();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function renderStats(stats, unreadCount) {
  document.getElementById("statTotal").textContent = stats.total_products ?? 0;
  document.getElementById("statActive").textContent = `${stats.active_products ?? 0} active monitors`;
  document.getElementById("statGoals").textContent = stats.goals_reached ?? 0;
  document.getElementById("statDrops").textContent = stats.price_drops ?? 0;
  document.getElementById("statUnread").textContent = unreadCount;

  const badge = document.getElementById("unreadBadge");
  if (unreadCount > 0) {
    badge.textContent = unreadCount;
    badge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
  }
}

function filteredProducts() {
  const q = state.search.trim().toLowerCase();
  return state.products.filter((p) => {
    if (q) {
      const hay = `${p.name} ${p.url} ${p.site}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    if (state.filter === "goal") {
      return p.current_price !== null && p.target_price !== null && p.current_price <= p.target_price;
    }
    if (state.filter === "drop") {
      return p.current_price !== null && p.initial_price !== null && p.current_price < p.initial_price;
    }
    if (["amazon", "flipkart", "bookswagon"].includes(state.filter)) {
      return p.site === state.filter;
    }
    return true;
  });
}

function siteBadgeClass(site) {
  if (site === "amazon") return "site-amazon";
  if (site === "flipkart") return "site-flipkart";
  if (site === "bookswagon") return "site-bookswagon";
  return "site-generic";
}

function renderProducts() {
  const container = document.getElementById("productsContainer");
  const empty = document.getElementById("emptyState");
  const list = filteredProducts();

  if (state.products.length === 0) {
    container.innerHTML = "";
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");

  if (list.length === 0) {
    container.innerHTML = `<div class="empty-state" style="grid-column:1/-1;"><p>No products match the current search or filter.</p></div>`;
    return;
  }

  container.innerHTML = list
    .map((p) => {
      const goalMet = p.current_price !== null && p.target_price !== null && p.current_price <= p.target_price;
      const dropped = p.current_price !== null && p.initial_price !== null && p.current_price < p.initial_price;
      let deltaHtml = "";
      if (p.current_price !== null && p.initial_price) {
        const diff = p.current_price - p.initial_price;
        const pct = (diff / p.initial_price) * 100;
        if (Math.abs(diff) >= 0.01) {
          const cls = diff < 0 ? "delta-down" : "delta-up";
          const arrow = diff < 0 ? "▼" : "▲";
          deltaHtml = `<span class="price-delta ${cls}">${arrow} ${Math.abs(pct).toFixed(1)}% vs start</span>`;
        }
      }

      const thumb = p.image_url
        ? `<img class="product-thumb" src="${esc(p.image_url)}" alt="" />`
        : `<div class="product-thumb-placeholder">🛍</div>`;

      return `
        <article class="product-card ${goalMet ? "goal-met" : ""} ${p.is_active ? "" : "paused"}">
          <div class="product-top">
            ${thumb}
            <div class="product-meta">
              <div class="tags-row">
                <span class="site-tag ${siteBadgeClass(p.site)}">${esc(p.site)}</span>
                ${goalMet ? `<span class="status-tag tag-goal">Goal Reached</span>` : ""}
                ${!goalMet && dropped ? `<span class="status-tag tag-drop">Price Dropped</span>` : ""}
                ${p.availability === "Out of Stock" ? `<span class="status-tag tag-oos">Out of Stock</span>` : ""}
                ${!p.is_active ? `<span class="status-tag tag-paused">Paused</span>` : ""}
              </div>
              <h3 class="product-title">
                <a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">${esc(p.name)}</a>
              </h3>
            </div>
          </div>

          <div class="price-row">
            <span class="price-current">${fmtPrice(p.current_price, p.currency)}</span>
            ${deltaHtml}
          </div>

          <div class="price-facts">
            <div class="fact-box">
              <span class="fact-label">Goal Price</span>
              <span class="fact-val">${p.target_price !== null ? fmtPrice(p.target_price, p.currency) : "Any drop"}</span>
            </div>
            <div class="fact-box">
              <span class="fact-label">Lowest</span>
              <span class="fact-val">${fmtPrice(p.lowest_price, p.currency)}</span>
            </div>
            <div class="fact-box">
              <span class="fact-label">Interval</span>
              <span class="fact-val">${p.check_interval_minutes}m</span>
            </div>
          </div>

          ${p.last_error ? `<div class="error-banner">${esc(p.last_error)}</div>` : ""}

          <div class="card-footer">
            <span class="last-checked">Checked: ${esc(fmtTime(p.last_checked_at))}</span>
            <div class="card-actions">
              <button class="btn btn-secondary btn-sm" onclick="checkOne(${p.id}, this)">Check</button>
              <button class="btn btn-secondary btn-sm" onclick="openHistory(${p.id})">Chart</button>
              <button class="btn btn-secondary btn-sm" onclick="openEditModal(${p.id})">Edit</button>
              <button class="btn btn-secondary btn-sm" onclick="togglePause(${p.id}, ${p.is_active ? "false" : "true"})">
                ${p.is_active ? "Pause" : "Resume"}
              </button>
              <button class="btn btn-danger btn-sm" onclick="deleteProduct(${p.id})">Delete</button>
            </div>
          </div>
        </article>
      `;
    })
    .join("");
}

window.checkOne = async (id, btn) => {
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Checking...";
  try {
    const res = await api(`/api/products/${id}/check`, { method: "POST" });
    if (res.ok) {
      showToast(res.notification ? `Alert triggered: ${res.notification.title}` : "Price updated!", "success");
    } else {
      showToast(res.error || "Check failed", "error");
    }
    await loadProducts();
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
};

window.togglePause = async (id, active) => {
  try {
    await api(`/api/products/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ is_active: active }),
    });
    await loadProducts();
  } catch (err) {
    showToast(err.message, "error");
  }
};

window.deleteProduct = async (id) => {
  if (!confirm("Stop tracking this product and delete its price history?")) return;
  try {
    await api(`/api/products/${id}`, { method: "DELETE" });
    showToast("Product removed.", "success");
    await loadProducts();
  } catch (err) {
    showToast(err.message, "error");
  }
};

function resetProductForm() {
  state.previewData = null;
  document.getElementById("editProductId").value = "";
  document.getElementById("productModalTitle").textContent = "Track New Product";
  document.getElementById("saveProductBtn").textContent = "Save & Start Tracking";
  document.getElementById("productUrl").disabled = false;
  document.getElementById("previewUrlBtn").classList.remove("hidden");
  document.getElementById("manualPriceGroup").classList.remove("hidden");
  document.getElementById("productForm").reset();
  document.getElementById("checkInterval").value = "60";
  document.getElementById("notifyTarget").checked = true;
  document.getElementById("notifyDrop").checked = true;
  document.getElementById("previewBox").classList.add("hidden");
  document.getElementById("previewBox").innerHTML = "";
}

window.openEditModal = (id) => {
  const p = state.products.find((item) => item.id === id);
  if (!p) return;
  resetProductForm();
  document.getElementById("editProductId").value = String(p.id);
  document.getElementById("productModalTitle").textContent = "Edit Tracked Product";
  document.getElementById("saveProductBtn").textContent = "Save Changes";
  document.getElementById("productUrl").value = p.url;
  document.getElementById("productUrl").disabled = true;
  document.getElementById("previewUrlBtn").classList.add("hidden");
  document.getElementById("manualPriceGroup").classList.add("hidden");
  document.getElementById("productName").value = p.name;
  document.getElementById("targetPrice").value = p.target_price ?? "";
  document.getElementById("checkInterval").value = String(p.check_interval_minutes);
  document.getElementById("customSelector").value = p.custom_selector || "";
  document.getElementById("notifyTarget").checked = Boolean(p.notify_on_target);
  document.getElementById("notifyDrop").checked = Boolean(p.notify_on_any_drop);
  openModal("productModal");
};

document.getElementById("addProductBtn").addEventListener("click", () => {
  resetProductForm();
  openModal("productModal");
});

document.getElementById("emptyAddBtn").addEventListener("click", () => {
  resetProductForm();
  openModal("productModal");
});

document.getElementById("previewUrlBtn").addEventListener("click", async () => {
  const url = document.getElementById("productUrl").value.trim();
  const customSelector = document.getElementById("customSelector").value.trim();
  if (!url) {
    showToast("Paste a product URL first.", "error");
    return;
  }
  const btn = document.getElementById("previewUrlBtn");
  btn.disabled = true;
  btn.textContent = "Fetching...";
  try {
    const preview = await api("/api/products/preview", {
      method: "POST",
      body: JSON.stringify({ url, custom_selector: customSelector }),
    });
    state.previewData = preview;
    if (!document.getElementById("productName").value.trim()) {
      document.getElementById("productName").value = preview.name;
    }
    const box = document.getElementById("previewBox");
    box.innerHTML = `
      ${preview.image_url ? `<img src="${esc(preview.image_url)}" alt="" />` : ""}
      <div>
        <div style="font-weight:700;font-size:13.5px;">${esc(preview.name)}</div>
        <div style="font-size:13px;color:#34d399;font-weight:700;">
          Detected: ${fmtPrice(preview.price, preview.currency)} · ${esc(preview.site.toUpperCase())} · ${esc(preview.availability)}
        </div>
      </div>
    `;
    box.classList.remove("hidden");
    showToast("Product details fetched!", "success");
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Auto-Fetch";
  }
});

document.getElementById("productForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const editId = document.getElementById("editProductId").value;
  const saveBtn = document.getElementById("saveProductBtn");
  saveBtn.disabled = true;

  const targetVal = document.getElementById("targetPrice").value.trim();
  const manualVal = document.getElementById("manualPrice").value.trim();

  try {
    if (editId) {
      await api(`/api/products/${editId}`, {
        method: "PATCH",
        body: JSON.stringify({
          name: document.getElementById("productName").value.trim(),
          target_price: targetVal ? Number(targetVal) : null,
          check_interval_minutes: Number(document.getElementById("checkInterval").value),
          custom_selector: document.getElementById("customSelector").value.trim(),
          notify_on_target: document.getElementById("notifyTarget").checked,
          notify_on_any_drop: document.getElementById("notifyDrop").checked,
        }),
      });
      showToast("Product updated.", "success");
    } else {
      const payload = {
        url: document.getElementById("productUrl").value.trim(),
        name: document.getElementById("productName").value.trim(),
        target_price: targetVal ? Number(targetVal) : null,
        check_interval_minutes: Number(document.getElementById("checkInterval").value),
        custom_selector: document.getElementById("customSelector").value.trim(),
        notify_on_target: document.getElementById("notifyTarget").checked,
        notify_on_any_drop: document.getElementById("notifyDrop").checked,
        auto_fetch: true,
      };
      if (state.previewData && state.previewData.url === payload.url) {
        payload.current_price = state.previewData.price;
        payload.currency = state.previewData.currency;
        payload.image_url = state.previewData.image_url;
        payload.availability = state.previewData.availability;
      } else if (manualVal) {
        payload.current_price = Number(manualVal);
        payload.auto_fetch = false;
      }
      const res = await api("/api/products", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (res.product.last_error) {
        showToast(`Added, but initial fetch hit an error: ${res.product.last_error}`, "error");
      } else {
        showToast("Product added and monitoring started!", "success");
      }
    }
    closeModal("productModal");
    await loadProducts();
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    saveBtn.disabled = false;
  }
});

function buildSvgChart(history, targetPrice, currency) {
  if (!history.length) {
    return `<p class="hint" style="text-align:center;padding:24px 0;">No price history recorded yet.</p>`;
  }
  const w = 740;
  const h = 230;
  const padL = 62;
  const padR = 20;
  const padT = 20;
  const padB = 34;

  const prices = history.map((x) => x.price);
  if (targetPrice !== null && targetPrice !== undefined) prices.push(Number(targetPrice));
  let minP = Math.min(...prices);
  let maxP = Math.max(...prices);
  if (minP === maxP) {
    minP = Math.max(0, minP * 0.9);
    maxP = maxP * 1.1 || 100;
  }
  const padRange = (maxP - minP) * 0.1;
  minP = Math.max(0, minP - padRange);
  maxP = maxP + padRange;

  const xPos = (i) =>
    history.length === 1
      ? (w - padL - padR) / 2 + padL
      : padL + (i / (history.length - 1)) * (w - padL - padR);
  const yPos = (p) => padT + ((maxP - p) / (maxP - minP)) * (h - padT - padB);

  const pts = history.map((pt, idx) => `${xPos(idx).toFixed(1)},${yPos(pt.price).toFixed(1)}`).join(" ");
  const targetLine =
    targetPrice !== null && targetPrice !== undefined
      ? `<line x1="${padL}" y1="${yPos(targetPrice).toFixed(1)}" x2="${w - padR}" y2="${yPos(targetPrice).toFixed(1)}" stroke="#10b981" stroke-dasharray="6 4" stroke-width="1.5" />
         <text x="${w - padR - 4}" y="${yPos(targetPrice) - 5}" text-anchor="end" fill="#34d399" font-size="11">Goal: ${esc(fmtPrice(targetPrice, currency))}</text>`
      : "";

  const circles = history
    .map((pt, idx) => {
      const cx = xPos(idx).toFixed(1);
      const cy = yPos(pt.price).toFixed(1);
      return `<circle cx="${cx}" cy="${cy}" r="4" fill="#60a5fa" stroke="#0f172a" stroke-width="1.5">
                <title>${esc(fmtTime(pt.checked_at))}: ${esc(fmtPrice(pt.price, currency))}</title>
              </circle>`;
    })
    .join("");

  return `
    <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;display:block;">
      <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${h - padB}" stroke="#334155" />
      <line x1="${padL}" y1="${h - padB}" x2="${w - padR}" y2="${h - padB}" stroke="#334155" />
      <text x="${padL - 8}" y="${padT + 10}" text-anchor="end" fill="#94a3b8" font-size="11">${esc(fmtPrice(maxP, currency))}</text>
      <text x="${padL - 8}" y="${h - padB}" text-anchor="end" fill="#94a3b8" font-size="11">${esc(fmtPrice(minP, currency))}</text>
      ${targetLine}
      <polyline fill="none" stroke="#3b82f6" stroke-width="2.5" points="${pts}" />
      ${circles}
    </svg>
  `;
}

window.openHistory = async (id) => {
  try {
    const data = await api(`/api/products/${id}/history`);
    const p = data.product;
    const history = data.history || [];
    document.getElementById("historyTitle").textContent = p.name;
    document.getElementById("historySubtitle").textContent = `${p.site.toUpperCase()} · ${history.length} price checkpoints`;

    document.getElementById("historyStats").innerHTML = `
      <div class="fact-box"><span class="fact-label">Current</span><span class="fact-val">${fmtPrice(p.current_price, p.currency)}</span></div>
      <div class="fact-box"><span class="fact-label">Lowest</span><span class="fact-val">${fmtPrice(p.lowest_price, p.currency)}</span></div>
      <div class="fact-box"><span class="fact-label">Highest</span><span class="fact-val">${fmtPrice(p.highest_price, p.currency)}</span></div>
      <div class="fact-box"><span class="fact-label">Goal</span><span class="fact-val">${p.target_price !== null ? fmtPrice(p.target_price, p.currency) : "—"}</span></div>
    `;
    document.getElementById("chartWrap").innerHTML = buildSvgChart(history, p.target_price, p.currency);

    const rows = [...history].reverse();
    document.getElementById("historyRows").innerHTML = rows.length
      ? rows
          .map(
            (r) => `
          <tr>
            <td>${esc(fmtTime(r.checked_at))}</td>
            <td><strong>${fmtPrice(r.price, r.currency)}</strong></td>
            <td>${esc(r.availability)}</td>
          </tr>
        `
          )
          .join("")
      : `<tr><td colspan="3" style="text-align:center;color:#94a3b8;">No history entries yet.</td></tr>`;

    openModal("historyModal");
  } catch (err) {
    showToast(err.message, "error");
  }
};

async function loadAlerts() {
  const data = await api("/api/notifications");
  const list = data.notifications || [];
  const container = document.getElementById("alertsList");
  if (!list.length) {
    container.innerHTML = `<p class="hint" style="text-align:center;padding:24px 0;">No notifications yet. You'll see price drop and goal-reached alerts here.</p>`;
    return;
  }
  container.innerHTML = list
    .map(
      (n) => `
      <div class="alert-item ${n.is_read ? "" : "unread"}">
        <div>
          <div class="alert-title">${esc(n.title)}</div>
          <div class="alert-msg">${esc(n.message)}</div>
          <div class="alert-meta">
            ${esc(fmtTime(n.created_at))} · Channels: ${esc((n.channels_sent || []).join(", "))}
          </div>
        </div>
        ${
          n.is_read
            ? `<span class="hint">Read</span>`
            : `<button class="btn btn-secondary btn-sm" onclick="markOneRead(${n.id})">Mark Read</button>`
        }
      </div>
    `
    )
    .join("");
}

window.markOneRead = async (id) => {
  await api(`/api/notifications/${id}/read`, { method: "POST" });
  await loadAlerts();
  await loadProducts();
};

document.getElementById("alertsBtn").addEventListener("click", async () => {
  await loadAlerts();
  openModal("alertsModal");
});

document.getElementById("markAllReadBtn").addEventListener("click", async () => {
  await api("/api/notifications/read-all", { method: "POST" });
  await loadAlerts();
  await loadProducts();
});

document.getElementById("clearAlertsBtn").addEventListener("click", async () => {
  await api("/api/notifications", { method: "DELETE" });
  await loadAlerts();
  await loadProducts();
});

document.getElementById("checkAllBtn").addEventListener("click", async () => {
  const btn = document.getElementById("checkAllBtn");
  btn.disabled = true;
  btn.textContent = "Checking...";
  try {
    const res = await api("/api/products/check-all", { method: "POST" });
    showToast(`Checked ${res.checked_count} product(s).`, "success");
    await loadProducts();
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.innerHTML = `<span class="btn-icon">↻</span> Check All Now`;
  }
});

document.getElementById("settingsBtn").addEventListener("click", async () => {
  try {
    const data = await api("/api/settings");
    const s = data.settings || {};
    document.getElementById("toastEnabled").checked = s.toast_enabled === "true";
    document.getElementById("emailEnabled").checked = s.email_enabled === "true";
    document.getElementById("smtpHost").value = s.smtp_host || "";
    document.getElementById("smtpPort").value = s.smtp_port || "587";
    document.getElementById("smtpUser").value = s.smtp_username || "";
    document.getElementById("smtpPassword").value = s.smtp_password || "";
    document.getElementById("emailFrom").value = s.email_from || "";
    document.getElementById("emailTo").value = s.email_to || "";
    document.getElementById("cooldownMinutes").value = s.cooldown_minutes || "180";
    openModal("settingsModal");
  } catch (err) {
    showToast(err.message, "error");
  }
});

function gatherSettingsForm() {
  return {
    toast_enabled: document.getElementById("toastEnabled").checked,
    email_enabled: document.getElementById("emailEnabled").checked,
    smtp_host: document.getElementById("smtpHost").value.trim(),
    smtp_port: document.getElementById("smtpPort").value.trim() || "587",
    smtp_username: document.getElementById("smtpUser").value.trim(),
    smtp_password: document.getElementById("smtpPassword").value,
    email_from: document.getElementById("emailFrom").value.trim(),
    email_to: document.getElementById("emailTo").value.trim(),
    cooldown_minutes: document.getElementById("cooldownMinutes").value.trim() || "180",
  };
}

document.getElementById("settingsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/settings", {
      method: "PUT",
      body: JSON.stringify(gatherSettingsForm()),
    });
    showToast("Settings saved.", "success");
    closeModal("settingsModal");
  } catch (err) {
    showToast(err.message, "error");
  }
});

document.getElementById("testToastBtn").addEventListener("click", async () => {
  try {
    const res = await api("/api/settings/test-toast", { method: "POST" });
    if (res.ok) {
      showToast("Desktop toast sent!", "success");
    } else {
      showToast(res.error || "Desktop toast failed.", "error");
    }
    await loadProducts();
  } catch (err) {
    showToast(err.message, "error");
  }
});

document.getElementById("testEmailBtn").addEventListener("click", async () => {
  const btn = document.getElementById("testEmailBtn");
  btn.disabled = true;
  btn.textContent = "Sending...";
  try {
    const res = await api("/api/settings/test-email", {
      method: "POST",
      body: JSON.stringify(gatherSettingsForm()),
    });
    if (res.ok) {
      showToast("Test email sent successfully!", "success");
    } else {
      showToast(res.error || "Failed to send test email.", "error");
    }
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Send Test Email";
  }
});

document.getElementById("searchInput").addEventListener("input", (e) => {
  state.search = e.target.value;
  renderProducts();
});

document.getElementById("filterPills").addEventListener("click", (e) => {
  const btn = e.target.closest(".pill");
  if (!btn) return;
  document.querySelectorAll("#filterPills .pill").forEach((p) => p.classList.remove("active"));
  btn.classList.add("active");
  state.filter = btn.dataset.filter;
  renderProducts();
});

loadProducts();
setInterval(loadProducts, 30000);
