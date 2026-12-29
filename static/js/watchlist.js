/* SpendWise AI — Price Drop Watchlist Client */
(function () {
  "use strict";

  let wlState = {
    items: [],
    summary: {
      total_watched: 0,
      at_target_count: 0,
      total_watched_value: 0,
      total_potential_savings: 0,
      biggest_drop_amount: 0,
      biggest_drop_name: "",
      unread_notifications: 0
    },
    notifications: [],
    provider: { configured: false, provider_name: "Manual Tracking", mode: "manual", note: "" }
  };

  let currentFilter = "all";
  let currentSort = "recent";
  let wlHistoryChart = null;
  let pendingDeleteId = null;

  const CATEGORY_ICONS = {
    "Electronics": "bi-cpu-fill",
    "Laptops & Mobiles": "bi-laptop",
    "Home Appliances": "bi-tv",
    "Fashion": "bi-bag-fill",
    "Beauty & Personal Care": "bi-stars",
    "Footwear": "bi-brightness-alt-high-fill",
    "Accessories": "bi-smartwatch",
    "Furniture & Home": "bi-lamp-fill",
    "Other": "bi-box-seam-fill"
  };

  function readJsonTag(id) {
    try {
      const el = document.getElementById(id);
      return el ? JSON.parse(el.textContent) : null;
    } catch (_) {
      return null;
    }
  }

  function esc(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(url) {
    const s = String(url || "").trim();
    return /^https?:\/\//i.test(s) ? s : "#";
  }

  function fmtINR(amount) {
    const n = Number(amount || 0);
    return `₹${n.toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
  }

  function fmtTimestamp(ts) {
    if (!ts) return "Just now";
    const iso = String(ts).replace(" ", "T");
    const d = new Date(iso.endsWith("Z") ? iso : `${iso}Z`);
    if (Number.isNaN(d.getTime())) return String(ts);
    return d.toLocaleString("en-IN", {
      day: "2-digit",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit"
    });
  }

  function showToast(msg, isError) {
    const el = document.getElementById("wlStatusBanner");
    if (!el) return;
    el.className = `alert ${isError ? "alert-danger" : "alert-success"} py-2 px-3 small mb-3`;
    el.textContent = msg;
    el.classList.remove("d-none");
    window.clearTimeout(showToast._timer);
    showToast._timer = window.setTimeout(() => {
      el.classList.add("d-none");
    }, 5500);
  }

  function applyServerState(data) {
    if (!data) return;
    if (Array.isArray(data.items)) wlState.items = data.items;
    if (data.summary) wlState.summary = data.summary;
    if (Array.isArray(data.notifications)) wlState.notifications = data.notifications;
    if (data.provider) wlState.provider = data.provider;
    renderAll();
  }

  function getFilteredSortedItems() {
    let list = wlState.items.slice();
    if (currentFilter === "target_reached") {
      list = list.filter((it) => it.status === "target_reached");
    } else if (currentFilter === "price_dropped") {
      list = list.filter((it) => it.price_change < 0);
    } else if (currentFilter === "price_increased") {
      list = list.filter((it) => it.price_change > 0);
    } else if (currentFilter === "waiting") {
      list = list.filter((it) => !it.target_reached);
    }

    if (currentSort === "lowest_price") {
      list.sort((a, b) => a.current_price - b.current_price);
    } else if (currentSort === "biggest_discount") {
      list.sort((a, b) => b.price_drop_amount - a.price_drop_amount);
    } else {
      list.sort((a, b) => String(b.updated_at || "").localeCompare(String(a.updated_at || "")));
    }
    return list;
  }

  function statusMeta(item) {
    if (item.target_reached) {
      return { cls: "sw-wl-status-target", icon: "bi-check-circle-fill", label: "Target Price Reached" };
    }
    if (item.price_change < 0) {
      return { cls: "sw-wl-status-drop", icon: "bi-graph-down-arrow", label: "Price Dropped" };
    }
    if (item.price_change > 0) {
      return { cls: "sw-wl-status-up", icon: "bi-graph-up-arrow", label: "Price Increased" };
    }
    return { cls: "sw-wl-status-wait", icon: "bi-hourglass-split", label: "Waiting for Target" };
  }

  function renderSummary() {
    const s = wlState.summary || {};
    const setTxt = (id, v) => {
      const el = document.getElementById(id);
      if (el) el.textContent = v;
    };
    setTxt("wlSumTotal", String(s.total_watched || 0));
    setTxt("wlSumAtTarget", String(s.at_target_count || 0));
    setTxt("wlSumPotential", fmtINR(s.total_potential_savings || 0));
    setTxt("wlSumBiggestDrop", fmtINR(s.biggest_drop_amount || 0));
    setTxt(
      "wlSumBiggestDropName",
      s.biggest_drop_name ? s.biggest_drop_name : "No drops recorded yet"
    );
    setTxt("wlSumWatchedVal", fmtINR(s.total_watched_value || 0));

    // Overview optional strip (does NOT affect expenses or cash balance!)
    const strip = document.getElementById("overviewWatchlistStrip");
    if (strip) {
      const hasItems = (s.total_watched || 0) > 0;
      strip.classList.toggle("d-none", !hasItems);
      setTxt("ovWlCount", String(s.total_watched || 0));
      setTxt("ovWlValue", fmtINR(s.total_watched_value || 0));
      setTxt("ovWlSavings", fmtINR(s.total_potential_savings || 0));
      setTxt("ovWlTargetCount", String(s.at_target_count || 0));
    }

    // Provider mode indicator
    const modeBadge = document.getElementById("wlProviderBadge");
    const modeNote = document.getElementById("wlProviderNote");
    if (modeBadge) {
      const isApi = wlState.provider && wlState.provider.configured;
      modeBadge.textContent = isApi ? wlState.provider.provider_name : "Manual Tracking Mode";
      modeBadge.className = `badge rounded-pill ${isApi ? "sw-bg-blue" : "sw-bg-soft text-dark"}`;
    }
    if (modeNote && wlState.provider) {
      modeNote.textContent = wlState.provider.note || "";
    }

    // Unread notification badges (header + section)
    const unread = Number(s.unread_notifications || 0);
    ["headerWlNotifBadge", "wlNotifBtnBadge"].forEach((id) => {
      const b = document.getElementById(id);
      if (!b) return;
      b.textContent = unread > 99 ? "99+" : String(unread);
      b.classList.toggle("d-none", unread <= 0);
    });
  }

  function renderCards() {
    const grid = document.getElementById("wlProductsGrid");
    if (!grid) return;
    const list = getFilteredSortedItems();

    if (wlState.items.length === 0) {
      grid.innerHTML = `
        <div class="col-12">
          <div class="sw-wl-empty">
            <i class="bi bi-tag fs-2 text-muted mb-2 d-block"></i>
            <h6 class="sw-display fw-bold mb-1">Your Price Drop Watchlist is empty</h6>
            <p class="small text-muted mb-3">
              Add products you plan to buy, set your target price, track price changes over time, and evaluate affordability with Before You Buy.
            </p>
            <button type="button" class="btn btn-dark btn-sm rounded-pill px-4" data-wl-open-add="1">
              <i class="bi bi-plus-lg me-1"></i>Add First Product
            </button>
          </div>
        </div>
      `;
      return;
    }

    if (list.length === 0) {
      grid.innerHTML = `
        <div class="col-12">
          <div class="sw-wl-empty py-4">
            <div class="fw-semibold small text-dark mb-1">No products match this filter</div>
            <button type="button" class="btn btn-outline-secondary btn-sm rounded-pill px-3 mt-1" id="wlResetFilterBtn">
              Show All Products
            </button>
          </div>
        </div>
      `;
      const rst = document.getElementById("wlResetFilterBtn");
      if (rst) {
        rst.addEventListener("click", () => {
          currentFilter = "all";
          document.querySelectorAll("[data-wl-filter]").forEach((b) => {
            b.classList.toggle("active", b.getAttribute("data-wl-filter") === "all");
          });
          renderCards();
        });
      }
      return;
    }

    grid.innerHTML = list.map((it) => {
      const st = statusMeta(it);
      const iconCls = CATEGORY_ICONS[it.category] || "bi-box-seam-fill";
      const srcLabel = it.last_price_source === "provider_api" ? "API Verified" : "Manual Update";
      const srcClass = it.last_price_source === "provider_api" ? "is-api" : "";
      const deltaClass =
        it.price_change < 0 ? "sw-wl-delta-down" : it.price_change > 0 ? "sw-wl-delta-up" : "sw-wl-delta-flat";
      const deltaText =
        it.price_change === 0
          ? "No change"
          : `${it.price_change < 0 ? "−" : "+"}${fmtINR(Math.abs(it.price_change))} (${it.price_change_pct > 0 ? "+" : ""}${it.price_change_pct}%)`;

      const imgHtml = it.image_url
        ? `<img src="${esc(safeUrl(it.image_url))}" alt="${esc(it.product_name)}" loading="lazy" data-fallback-icon="${esc(iconCls)}" />`
        : `<i class="bi ${esc(iconCls)}"></i>`;

      const targetGapHtml = it.target_reached
        ? `<span class="sw-wl-delta-down"><i class="bi bi-stars me-1"></i>At/below target</span>`
        : `<span class="text-muted">${fmtINR(it.gap_to_target)} above target</span>`;

      const notesHtml = it.notes
        ? `<div class="small text-muted mt-2 text-truncate" title="${esc(it.notes)}"><i class="bi bi-sticky me-1"></i>${esc(it.notes)}</div>`
        : "";

      const evalBtnClass = it.target_reached ? "btn-success" : "btn-outline-primary";

      return `
        <div class="col-md-6 col-xl-4">
          <div class="sw-wl-card ${it.target_reached ? "is-target-reached" : ""}">
            <div class="d-flex gap-3 mb-2">
              <div class="sw-wl-img-wrap">${imgHtml}</div>
              <div class="min-w-0 flex-grow-1">
                <div class="d-flex flex-wrap align-items-center gap-1 mb-1">
                  <span class="sw-wl-platform"><i class="bi bi-shop"></i>${esc(it.platform)}</span>
                  <span class="sw-wl-status-badge ${st.cls}"><i class="bi ${st.icon}"></i>${st.label}</span>
                </div>
                <h6 class="sw-display fw-bold mb-1 text-truncate" title="${esc(it.product_name)}">${esc(it.product_name)}</h6>
                <div class="d-flex flex-wrap align-items-center gap-1">
                  <span class="text-muted" style="font-size: 0.72rem;">${esc(it.category)}</span>
                  <span class="sw-wl-source-pill ${srcClass}">${srcLabel}</span>
                </div>
              </div>
            </div>

            <div class="sw-wl-price-box mb-2">
              <div class="d-flex justify-content-between align-items-end gap-2">
                <div>
                  <div class="text-muted" style="font-size: 0.68rem;">Current Price</div>
                  <div class="sw-display fw-bold fs-4 tabular-nums lh-1">${fmtINR(it.current_price)}</div>
                </div>
                <div class="text-end">
                  <div class="text-muted" style="font-size: 0.68rem;">Target Price</div>
                  <div class="sw-display fw-bold fs-6 tabular-nums">${fmtINR(it.target_price)}</div>
                </div>
              </div>
              <div class="d-flex justify-content-between align-items-center mt-2 pt-2 border-top small">
                <span class="${deltaClass} tabular-nums">${deltaText}</span>
                <span class="tabular-nums" style="font-size: 0.73rem;">${targetGapHtml}</span>
              </div>
              <div class="d-flex justify-content-between align-items-center mt-1 text-muted" style="font-size: 0.68rem;">
                <span>Orig: ${fmtINR(it.original_price)}</span>
                <span>Updated ${esc(fmtTimestamp(it.last_checked_at))}</span>
              </div>
            </div>

            ${notesHtml}

            <div class="sw-wl-actions">
              <button type="button" class="btn btn-sm ${evalBtnClass} rounded-pill px-2 py-1" data-wl-eval="${it.item_id}" title="Check affordability in Before You Buy">
                <i class="bi bi-bag-check me-1"></i>Before You Buy
              </button>
              <button type="button" class="btn btn-sm btn-outline-dark rounded-pill px-2 py-1" data-wl-price="${it.item_id}" title="Update price manually">
                <i class="bi bi-pencil-square me-1"></i>Update Price
              </button>
              <button type="button" class="btn btn-sm btn-outline-secondary rounded-pill px-2 py-1" data-wl-history="${it.item_id}" title="View price history chart">
                <i class="bi bi-graph-up"></i>
              </button>
              <button type="button" class="btn btn-sm btn-outline-secondary rounded-pill px-2 py-1" data-wl-edit="${it.item_id}" title="Edit target price & details">
                <i class="bi bi-sliders2"></i>
              </button>
              <a href="${esc(safeUrl(it.product_url))}" target="_blank" rel="noopener noreferrer" class="btn btn-sm btn-outline-secondary rounded-pill px-2 py-1" title="Open product page">
                <i class="bi bi-box-arrow-up-right"></i>
              </a>
              ${
                wlState.provider && wlState.provider.configured
                  ? `<button type="button" class="btn btn-sm btn-outline-primary rounded-pill px-2 py-1" data-wl-check="${it.item_id}" title="Check latest price via configured API"><i class="bi bi-arrow-repeat"></i></button>`
                  : ""
              }
              <button type="button" class="btn btn-sm btn-outline-danger rounded-pill px-2 py-1 ms-auto" data-wl-delete="${it.item_id}" title="Remove from watchlist">
                <i class="bi bi-trash3"></i>
              </button>
            </div>
          </div>
        </div>
      `;
    }).join("");

    // Safe fallback if a manual image URL fails to load
    grid.querySelectorAll("img[data-fallback-icon]").forEach((img) => {
      img.addEventListener("error", () => {
        const icon = img.getAttribute("data-fallback-icon") || "bi-box-seam-fill";
        const parent = img.parentElement;
        if (parent) parent.innerHTML = `<i class="bi ${esc(icon)}"></i>`;
      });
    });
  }

  function renderNotifications() {
    const listEl = document.getElementById("wlNotifList");
    if (!listEl) return;
    const notifs = wlState.notifications || [];
    if (notifs.length === 0) {
      listEl.innerHTML = `
        <div class="sw-wl-empty py-4">
          <i class="bi bi-bell-slash fs-3 text-muted mb-2 d-block"></i>
          <div class="small fw-semibold text-dark">No price alerts yet</div>
          <div class="small text-muted">Notifications appear automatically when a verified price update reaches your target, drops significantly, or increases.</div>
        </div>
      `;
      return;
    }

    listEl.innerHTML = notifs.map((n) => {
      const isUnread = Number(n.is_read) === 0;
      const isTarget = n.notif_type === "target_reached";
      const iconCls = isTarget
        ? "bi-check-circle-fill text-success"
        : n.notif_type === "price_drop"
        ? "bi-graph-down-arrow text-primary"
        : "bi-graph-up-arrow text-danger";
      const cardCls = `${isUnread ? "is-unread" : ""} ${isTarget ? "is-target" : ""}`;
      const srcTag = n.source === "provider_api" ? "API Verified" : "Manual Update";

      return `
        <div class="sw-wl-notif-card ${cardCls} mb-2">
          <div class="d-flex justify-content-between align-items-start gap-2 mb-1">
            <div class="fw-bold small text-dark"><i class="bi ${iconCls} me-1"></i>${esc(n.title)}</div>
            ${isUnread ? '<span class="badge rounded-pill bg-primary" style="font-size: 0.62rem;">New</span>' : ""}
          </div>
          <div class="small text-muted mb-2">${esc(n.message)}</div>
          <div class="d-flex flex-wrap justify-content-between align-items-center gap-1" style="font-size: 0.7rem;">
            <span class="text-muted">${srcTag} · ${esc(fmtTimestamp(n.created_at))}</span>
            <div class="d-flex gap-1">
              ${
                isTarget
                  ? `<button type="button" class="btn btn-sm btn-success py-0 px-2 rounded-pill" data-wl-eval="${n.item_id}" style="font-size:0.7rem;">Evaluate</button>`
                  : ""
              }
              <a href="${esc(safeUrl(n.product_url))}" target="_blank" rel="noopener noreferrer" class="btn btn-sm btn-outline-secondary py-0 px-2 rounded-pill" style="font-size:0.7rem;">Open</a>
              ${
                isUnread
                  ? `<button type="button" class="btn btn-sm btn-outline-primary py-0 px-2 rounded-pill" data-wl-mark-read="${n.notif_id}" style="font-size:0.7rem;">Mark read</button>`
                  : ""
              }
            </div>
          </div>
        </div>
      `;
    }).join("");
  }

  function renderAll() {
    renderSummary();
    renderCards();
    renderNotifications();
  }

  function openAddModal(existingItem) {
    const modalEl = document.getElementById("wlProductModal");
    if (!modalEl || typeof bootstrap === "undefined") return;
    const isEdit = Boolean(existingItem);
    document.getElementById("wlProductModalTitle").textContent = isEdit
      ? "Edit Watchlist Product"
      : "Add Product to Watchlist";
    document.getElementById("wlEditItemId").value = isEdit ? String(existingItem.item_id) : "";
    document.getElementById("wlNameInput").value = isEdit ? existingItem.product_name : "";
    document.getElementById("wlUrlInput").value = isEdit ? existingItem.product_url : "";
    document.getElementById("wlImageInput").value = isEdit ? (existingItem.image_url || "") : "";
    document.getElementById("wlCategoryInput").value = isEdit ? existingItem.category : "Electronics";
    document.getElementById("wlCurrentPriceWrap").classList.toggle("d-none", isEdit);
    const currInput = document.getElementById("wlCurrentPriceInput");
    currInput.required = !isEdit;
    currInput.value = isEdit ? String(existingItem.current_price) : "";
    document.getElementById("wlTargetPriceInput").value = isEdit ? String(existingItem.target_price) : "";
    document.getElementById("wlNotesInput").value = isEdit ? (existingItem.notes || "") : "";
    const fb = document.getElementById("wlProductFormError");
    fb.classList.add("d-none");
    fb.textContent = "";
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
  }

  function openPriceModal(item) {
    const modalEl = document.getElementById("wlPriceModal");
    if (!modalEl || typeof bootstrap === "undefined") return;
    document.getElementById("wlPriceItemId").value = String(item.item_id);
    document.getElementById("wlPriceProductName").textContent = item.product_name;
    document.getElementById("wlPriceCurrentLabel").textContent = fmtINR(item.current_price);
    document.getElementById("wlPriceTargetLabel").textContent = fmtINR(item.target_price);
    document.getElementById("wlNewPriceInput").value = "";
    document.getElementById("wlPriceNoteInput").value = "";
    const fb = document.getElementById("wlPriceFormError");
    fb.classList.add("d-none");
    fb.textContent = "";
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
  }

  async function openHistoryModal(itemId) {
    const modalEl = document.getElementById("wlHistoryModal");
    if (!modalEl || typeof bootstrap === "undefined") return;
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
    document.getElementById("wlHistoryBodyStats").innerHTML = '<div class="small text-muted">Loading price history...</div>';
    document.getElementById("wlHistoryTableBody").innerHTML = "";

    try {
      const res = await fetch(`/api/watchlist/${itemId}/history`);
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Could not load history.");
      const it = data.item;
      const hist = data.history || [];

      document.getElementById("wlHistoryModalTitle").textContent = it.product_name;
      document.getElementById("wlHistoryBodyStats").innerHTML = `
        <div class="col-4"><div class="sw-wl-price-box text-center py-2"><div class="text-muted" style="font-size:0.68rem;">Original</div><div class="sw-display fw-bold tabular-nums">${fmtINR(it.original_price)}</div></div></div>
        <div class="col-4"><div class="sw-wl-price-box text-center py-2"><div class="text-muted" style="font-size:0.68rem;">Latest</div><div class="sw-display fw-bold tabular-nums">${fmtINR(it.current_price)}</div></div></div>
        <div class="col-4"><div class="sw-wl-price-box text-center py-2"><div class="text-muted" style="font-size:0.68rem;">Target</div><div class="sw-display fw-bold tabular-nums">${fmtINR(it.target_price)}</div></div></div>
      `;

      document.getElementById("wlHistoryTableBody").innerHTML = hist
        .slice()
        .reverse()
        .map((h) => `
          <tr>
            <td class="small">${esc(fmtTimestamp(h.recorded_at))}</td>
            <td class="small fw-bold tabular-nums">${fmtINR(h.price)}</td>
            <td class="small"><span class="sw-wl-source-pill ${h.source === "provider_api" ? "is-api" : ""}">${h.source === "provider_api" ? "API Verified" : "Manual"}</span></td>
            <td class="small text-muted">${esc(h.note || "")}</td>
          </tr>
        `)
        .join("");

      const canvas = document.getElementById("wlHistoryChart");
      if (canvas && typeof Chart !== "undefined") {
        if (wlHistoryChart) wlHistoryChart.destroy();
        const labels = hist.map((h) => fmtTimestamp(h.recorded_at));
        const prices = hist.map((h) => Number(h.price));
        const targetLine = hist.map(() => Number(it.target_price));
        wlHistoryChart = new Chart(canvas.getContext("2d"), {
          type: "line",
          data: {
            labels,
            datasets: [
              {
                label: "Recorded Price (₹)",
                data: prices,
                borderColor: "#7c3aed",
                backgroundColor: "rgba(124, 58, 237, 0.12)",
                fill: true,
                tension: 0.25,
                pointRadius: 5,
                pointBackgroundColor: "#7c3aed"
              },
              {
                label: "Target Price (₹)",
                data: targetLine,
                borderColor: "#359420",
                borderDash: [6, 5],
                pointRadius: 0,
                fill: false
              }
            ]
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
              legend: { position: "bottom" }
            },
            scales: {
              y: {
                beginAtZero: false,
                ticks: {
                  callback: (v) => `₹${Number(v).toLocaleString("en-IN")}`
                }
              }
            }
          }
        });
      }
    } catch (err) {
      document.getElementById("wlHistoryBodyStats").innerHTML = `<div class="col-12 small text-danger">${esc(err.message)}</div>`;
    }
  }

  function sendToBeforeYouBuy(item) {
    // Close notification drawer if open
    const drawerEl = document.getElementById("wlNotifDrawer");
    if (drawerEl && typeof bootstrap !== "undefined") {
      const inst = bootstrap.Offcanvas.getInstance(drawerEl);
      if (inst) inst.hide();
    }

    const nameInput = document.getElementById("item_name");
    const priceInput = document.getElementById("item_price");
    const wlIdInput = document.getElementById("evalWatchlistItemId");
    const banner = document.getElementById("evalWatchlistBanner");
    const evalSection = document.getElementById("evaluator");

    if (nameInput) nameInput.value = item.product_name;
    if (priceInput) priceInput.value = String(item.current_price);
    if (wlIdInput) wlIdInput.value = String(item.item_id);
    if (banner) {
      const targetMsg = item.target_reached
        ? `Target price (${fmtINR(item.target_price)}) reached — checking if it actually fits your buffer & goals.`
        : `Still ${fmtINR(item.gap_to_target)} above your target (${fmtINR(item.target_price)}).`;
      banner.textContent = `Watchlist item linked: ${item.product_name} (${fmtINR(item.current_price)}). ${targetMsg}`;
      banner.classList.remove("d-none");
    }
    if (evalSection) {
      evalSection.scrollIntoView({ behavior: "smooth", block: "center" });
    }
    const evalBtn = document.getElementById("evalSubmitBtn");
    if (evalBtn) evalBtn.focus();
  }

  async function submitProductForm(e) {
    e.preventDefault();
    const errEl = document.getElementById("wlProductFormError");
    errEl.classList.add("d-none");
    const editId = document.getElementById("wlEditItemId").value.trim();
    const currVal = Number(document.getElementById("wlCurrentPriceInput").value || 0);
    const tgtVal = Number(document.getElementById("wlTargetPriceInput").value || 0);

    if (tgtVal <= 0) {
      errEl.textContent = "Target price must be greater than ₹0.";
      errEl.classList.remove("d-none");
      return;
    }

    const payload = {
      product_name: document.getElementById("wlNameInput").value.trim(),
      product_url: document.getElementById("wlUrlInput").value.trim(),
      image_url: document.getElementById("wlImageInput").value.trim(),
      category: document.getElementById("wlCategoryInput").value,
      target_price: tgtVal,
      notes: document.getElementById("wlNotesInput").value.trim()
    };
    if (!editId) {
      if (currVal <= 0) {
        errEl.textContent = "Current price must be greater than ₹0.";
        errEl.classList.remove("d-none");
        return;
      }
      payload.current_price = currVal;
    }

    const submitBtn = document.getElementById("wlProductSaveBtn");
    submitBtn.disabled = true;
    try {
      const res = await fetch(editId ? `/api/watchlist/${editId}` : "/api/watchlist", {
        method: editId ? "PUT" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Could not save product.");
      applyServerState(data);
      bootstrap.Modal.getOrCreateInstance(document.getElementById("wlProductModal")).hide();
      const extraNote =
        !editId && currVal <= tgtVal
          ? " Note: current price is already at or below your target price."
          : "";
      showToast(
        editId ? "Watchlist product updated." : `Added "${payload.product_name}" to your Watchlist.${extraNote}`,
        false
      );
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("d-none");
    } finally {
      submitBtn.disabled = false;
    }
  }

  async function submitPriceForm(e) {
    e.preventDefault();
    const errEl = document.getElementById("wlPriceFormError");
    errEl.classList.add("d-none");
    const itemId = document.getElementById("wlPriceItemId").value;
    const price = document.getElementById("wlNewPriceInput").value;
    const note = document.getElementById("wlPriceNoteInput").value.trim();
    const btn = document.getElementById("wlPriceSaveBtn");
    btn.disabled = true;
    try {
      const res = await fetch(`/api/watchlist/${itemId}/price`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ price, note })
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Could not update price.");
      applyServerState(data);
      bootstrap.Modal.getOrCreateInstance(document.getElementById("wlPriceModal")).hide();
      if (data.notification && data.notification.notif_type === "target_reached") {
        showToast(`🎉 ${data.notification.title}! Check your alerts or run Before You Buy.`, false);
      } else if (!data.price_changed) {
        showToast("Price unchanged — timestamp refreshed (no duplicate notification created).", false);
      } else {
        showToast("Manual price update recorded in price history.", false);
      }
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("d-none");
    } finally {
      btn.disabled = false;
    }
  }

  async function handleCheckProvider(itemId) {
    try {
      const res = await fetch(`/api/watchlist/${itemId}/check`, { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Price check failed.");
      applyServerState(data);
      const msg =
        (data.provider_result && data.provider_result.reason) ||
        (data.checked ? "Verified price checked via API." : "No update available.");
      showToast(msg, !data.checked && data.provider_result && data.provider_result.supported);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function handleMarkRead(notifId) {
    try {
      const res = await fetch("/api/watchlist/notifications/read", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(notifId ? { notif_id: notifId } : {})
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Could not mark notifications read.");
      applyServerState(data);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function wireEvents() {
    document.getElementById("wlAddProductBtn")?.addEventListener("click", () => openAddModal(null));
    document.getElementById("wlProductForm")?.addEventListener("submit", submitProductForm);
    document.getElementById("wlPriceForm")?.addEventListener("submit", submitPriceForm);
    document.getElementById("wlMarkAllReadBtn")?.addEventListener("click", () => handleMarkRead(null));

    document.getElementById("wlNotifOpenBtn")?.addEventListener("click", () => {
      const el = document.getElementById("wlNotifDrawer");
      if (el && typeof bootstrap !== "undefined") bootstrap.Offcanvas.getOrCreateInstance(el).show();
    });
    document.getElementById("headerWlNotifBtn")?.addEventListener("click", () => {
      const el = document.getElementById("wlNotifDrawer");
      if (el && typeof bootstrap !== "undefined") bootstrap.Offcanvas.getOrCreateInstance(el).show();
    });

    document.querySelectorAll("[data-wl-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-wl-filter]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        currentFilter = btn.getAttribute("data-wl-filter") || "all";
        renderCards();
      });
    });

    document.getElementById("wlSortSelect")?.addEventListener("change", (e) => {
      currentSort = e.target.value || "recent";
      renderCards();
    });

    document.getElementById("wlConfirmDeleteBtn")?.addEventListener("click", async () => {
      if (!pendingDeleteId) return;
      const btn = document.getElementById("wlConfirmDeleteBtn");
      btn.disabled = true;
      try {
        const res = await fetch(`/api/watchlist/${pendingDeleteId}`, { method: "DELETE" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Could not remove product.");
        applyServerState(data);
        bootstrap.Modal.getOrCreateInstance(document.getElementById("wlDeleteModal")).hide();
        showToast("Product and its history removed from Watchlist.", false);
      } catch (err) {
        showToast(err.message, true);
      } finally {
        pendingDeleteId = null;
        btn.disabled = false;
      }
    });

    document.addEventListener("click", (evt) => {
      const openAdd = evt.target.closest("[data-wl-open-add]");
      if (openAdd) {
        openAddModal(null);
        return;
      }
      const evalBtn = evt.target.closest("[data-wl-eval]");
      if (evalBtn) {
        const it = wlState.items.find((x) => x.item_id === Number(evalBtn.getAttribute("data-wl-eval")));
        if (it) sendToBeforeYouBuy(it);
        return;
      }
      const priceBtn = evt.target.closest("[data-wl-price]");
      if (priceBtn) {
        const it = wlState.items.find((x) => x.item_id === Number(priceBtn.getAttribute("data-wl-price")));
        if (it) openPriceModal(it);
        return;
      }
      const histBtn = evt.target.closest("[data-wl-history]");
      if (histBtn) {
        openHistoryModal(Number(histBtn.getAttribute("data-wl-history")));
        return;
      }
      const editBtn = evt.target.closest("[data-wl-edit]");
      if (editBtn) {
        const it = wlState.items.find((x) => x.item_id === Number(editBtn.getAttribute("data-wl-edit")));
        if (it) openAddModal(it);
        return;
      }
      const checkBtn = evt.target.closest("[data-wl-check]");
      if (checkBtn) {
        handleCheckProvider(Number(checkBtn.getAttribute("data-wl-check")));
        return;
      }
      const delBtn = evt.target.closest("[data-wl-delete]");
      if (delBtn) {
        const it = wlState.items.find((x) => x.item_id === Number(delBtn.getAttribute("data-wl-delete")));
        if (!it) return;
        pendingDeleteId = it.item_id;
        document.getElementById("wlDeleteProductName").textContent = it.product_name;
        bootstrap.Modal.getOrCreateInstance(document.getElementById("wlDeleteModal")).show();
        return;
      }
      const markBtn = evt.target.closest("[data-wl-mark-read]");
      if (markBtn) {
        handleMarkRead(Number(markBtn.getAttribute("data-wl-mark-read")));
      }
    });

    // Clear linked watchlist badge if user manually edits the item name to something else
    document.getElementById("item_name")?.addEventListener("input", () => {
      const wlIdEl = document.getElementById("evalWatchlistItemId");
      const banner = document.getElementById("evalWatchlistBanner");
      if (wlIdEl && wlIdEl.value) {
        wlIdEl.value = "";
        if (banner) banner.classList.add("d-none");
      }
    });
  }

  function bootstrapWatchlist() {
    const init = readJsonTag("watchlistInitData");
    if (init) {
      applyServerState(init);
    } else {
      renderAll();
    }
    wireEvents();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bootstrapWatchlist);
  } else {
    bootstrapWatchlist();
  }
})();
