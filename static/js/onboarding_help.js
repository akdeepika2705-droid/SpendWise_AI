/* SpendWise AI — Onboarding Tour, Help Center & Contextual Help */
(function () {
  "use strict";

  const TOTAL_SLIDES = 7;
  let currentSlide = 0;
  let tourModalInstance = null;
  let helpDrawerInstance = null;
  let isPersisting = false;

  const CONTEXTUAL_HELP = {
    "overview-buffer": {
      title: "Cash Balance vs Spendable Buffer",
      what: "Shows two separate numbers so your savings goal is never double-counted.",
      how: "Compare Cash Balance (actual income minus expenses) with Spendable Buffer (after reserving your monthly savings commitment).",
      result: "A positive Spendable Buffer tells you how much you can safely spend without missing your savings goal."
    },
    "gamified": {
      title: "Gamified Savings",
      what: "Rewards real activity—transactions, receipt scans, purchase checks, and savings streaks—with XP and badges.",
      how: "Every 250 XP raises your level. Track your active consecutive-day streak separately from total money saved.",
      result: "Badges unlock only from genuine database activity, showing your monthly savings progress at a glance."
    },
    "forecast": {
      title: "AI Forecast",
      what: "Projects your month-end spending, balance, and potential savings from your current daily average.",
      how: "Switch between Spending, Income, and Balance tabs to inspect actual month-to-date values alongside projected totals.",
      result: "Actual bars show recorded amounts; projected bars estimate where the month will end if your pace stays the same."
    },
    "analysis": {
      title: "Spending Analysis",
      what: "Breaks down every month-to-date spending category with rupee amounts and percentages.",
      how: "Use the filter pills (All, Essential, Discretionary) to narrow down where your money goes.",
      result: "The donut chart and list always account for all recorded categories without omitting smaller ones."
    },
    "quick-add": {
      title: "Quick Add & Voice Expense",
      what: "Log income, essential bills, or everyday spending by typing or speaking naturally (Sarvam Saaras).",
      how: "Fill in the form directly, or record your voice, review the transcribed text, adjust amount/category if needed, and confirm.",
      result: "Nothing is saved from voice until you click Confirm, preventing accidental or duplicate entries."
    },
    "scanner": {
      title: "Scan & Understand",
      what: "Extracts amounts, categories, and recurring bills from receipts, statements, PDFs, images, or CSV/TXT files.",
      how: "Upload a supported file (.png, .jpg, .jpeg, .webp, .pdf, .csv, .txt), optionally enable syncing to transactions, and click Analyze.",
      result: "Displays total extracted spend, discretionary leaks, and duplicate counts skipped. Badges show Sarvam Vision or local fallback."
    },
    "bills": {
      title: "Bill Reminders",
      what: "Highlights recurring expenses detected in your latest uploaded statement or receipt.",
      how: "Upload a bill or monthly statement in Scan & Understand to populate upcoming recurring items automatically.",
      result: "Lists each recurring item, category, amount, and source file so you can plan essential cash flow ahead."
    },
    "evaluator": {
      title: "Before You Buy – Purchase Evaluator",
      what: "Uses Sarvam Prism (105B) to weigh a planned purchase against your budget, essentials, and savings goal.",
      how: "Enter the item name and price, then click Evaluate to receive Wait / Buy Now / Avoid probabilities.",
      result: "Shows verdict, timestamp, reasoning, and engine badge (Sarvam 105B vs local fallback when the API is unavailable)."
    },
    "coach": {
      title: "AI Savings Coach",
      what: "Generates personalized savings actions directly from your Monthly Context Snapshot.",
      how: "Click Generate Plan to analyze your real category totals and identify realistic ways to free up cash.",
      result: "Shows how estimated savings potential is calculated, actionable recommendations, assumptions, and the engine used."
    },
    "season-advisor": {
      title: "AI Smart Buying Season Advisor",
      what: "Recommends the best season in India to buy big-ticket items (AC, laptop, appliances, etc.) using Sarvam 105B.",
      how: "Type the product you plan to buy and submit to inspect seasonal demand, tips, and a target price suggestion.",
      result: "Prices are guidance estimates, not live store quotes. Clearly flags fallback mode if the AI service fails."
    },
    "trip-finder": {
      title: "Smart Trip Finder",
      what: "Finds international destinations that fit your travel budget, duration, departure city, and travellers.",
      how: "Enter your trip details, listen to each card in English, Tamil, or Hindi (Bulbul V4 Flash), or link a trip as a savings goal.",
      result: "Displays estimated flight, hotel, food, transport, and activity costs labeled clearly as estimates—not live ticket prices."
    },
    "goal-planner": {
      title: "Goal-Based Savings Planner",
      what: "Combines exact Python cash-flow math with Sarvam Prism strategy evaluation for multiple savings goals.",
      how: "Add a target amount, saved amount, and deadline. Compare strategies and allocate unallocated Daily Challenge funds without double-counting.",
      result: "Distinguishes monthly-equivalent from full calendar-month contributions and shows exact remaining buffer and deadline status."
    },
    "reminder": {
      title: "Daily Savings Challenge & Reminder Alarm",
      what: "Builds a daily saving habit by increasing your suggested amount each day (e.g., ₹50 + ₹50/day) with browser alarms.",
      how: "Set reminder time, starting amount, daily increment, and optional linked goal. Enable browser notifications and click Test Alarm to verify.",
      result: "Records at most one saved deposit per day, updates your streak, and confirms before resetting progress."
    },
    "watchlist": {
      title: "Price Drop Watchlist",
      what: "Tracks products you want to buy, compares current vs. target prices, logs price history, and alerts you on verified drops.",
      how: "Add a product URL, current price, and target price. Update prices manually (or via a configured API provider), view charts, and send items to Before You Buy.",
      result: "Watchlist prices never reduce your Cash Balance or expenses. Reaching a target price still requires checking affordability against your buffer and goals."
    }
  };

  function readJsonTag(id) {
    try {
      const el = document.getElementById(id);
      return el ? JSON.parse(el.textContent) : null;
    } catch (_) {
      return null;
    }
  }

  function escapeAttr(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function buildPopoverContent(cfg) {
    return (
      `<div class="sw-popover-row"><span class="sw-popover-label">What it does</span>${escapeAttr(cfg.what)}</div>` +
      `<div class="sw-popover-row"><span class="sw-popover-label">How to use it</span>${escapeAttr(cfg.how)}</div>` +
      `<div class="sw-popover-row"><span class="sw-popover-label">What results mean</span>${escapeAttr(cfg.result)}</div>`
    );
  }

  function showTourFeedback(message, isError) {
    const el = document.getElementById("tourFeedback");
    if (!el) return;
    if (!message) {
      el.classList.add("d-none");
      el.textContent = "";
      return;
    }
    el.textContent = message;
    el.className = `small mt-2 ${isError ? "text-danger" : "text-muted"}`;
  }

  function updateTourUI() {
    const slides = document.querySelectorAll(".sw-tour-slide");
    const dots = document.querySelectorAll(".sw-tour-dot");
    const stepLabel = document.getElementById("tourStepLabel");
    const progressFill = document.getElementById("tourProgressFill");
    const backBtn = document.getElementById("tourBackBtn");
    const nextBtn = document.getElementById("tourNextBtn");
    const finishBtn = document.getElementById("tourFinishBtn");
    const skipBtn = document.getElementById("tourSkipBtn");

    slides.forEach((slide, idx) => {
      slide.classList.toggle("is-active", idx === currentSlide);
    });
    dots.forEach((dot, idx) => {
      dot.classList.toggle("is-active", idx === currentSlide);
      dot.setAttribute("aria-current", idx === currentSlide ? "step" : "false");
    });

    if (stepLabel) {
      stepLabel.textContent = `Step ${currentSlide + 1} of ${TOTAL_SLIDES}`;
    }
    if (progressFill) {
      const pct = ((currentSlide + 1) / TOTAL_SLIDES) * 100;
      progressFill.style.width = `${pct.toFixed(2)}%`;
    }
    if (backBtn) {
      backBtn.disabled = currentSlide === 0 || isPersisting;
    }
    const isLast = currentSlide === TOTAL_SLIDES - 1;
    if (nextBtn) {
      nextBtn.classList.toggle("d-none", isLast);
      nextBtn.disabled = isPersisting;
    }
    if (finishBtn) {
      finishBtn.classList.toggle("d-none", !isLast);
      finishBtn.disabled = isPersisting;
    }
    if (skipBtn) {
      skipBtn.disabled = isPersisting;
    }
    showTourFeedback("", false);
  }

  function openTour(startIndex) {
    const modalEl = document.getElementById("onboardingTourModal");
    if (!modalEl || typeof bootstrap === "undefined") return;
    currentSlide = Math.max(0, Math.min(TOTAL_SLIDES - 1, Number(startIndex) || 0));
    updateTourUI();
    if (!tourModalInstance) {
      tourModalInstance = bootstrap.Modal.getOrCreateInstance(modalEl, {
        backdrop: "static",
        keyboard: false
      });
    }
    tourModalInstance.show();
  }

  async function persistOnboardingComplete() {
    if (isPersisting) return;
    isPersisting = true;
    updateTourUI();
    try {
      const res = await fetch("/api/onboarding/complete", {
        method: "POST",
        headers: { "Content-Type": "application/json" }
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.error || "Could not save onboarding status.");
      }
      if (tourModalInstance) {
        tourModalInstance.hide();
      }
    } catch (err) {
      showTourFeedback(
        `${err.message || "Unable to save status."} Closing now—you can revisit anytime in Help Center.`,
        true
      );
      setTimeout(() => {
        if (tourModalInstance) tourModalInstance.hide();
      }, 900);
    } finally {
      isPersisting = false;
      updateTourUI();
    }
  }

  async function handleRestartWalkthrough() {
    const btn = document.getElementById("restartWalkthroughBtn");
    const statusEl = document.getElementById("helpRestartStatus");
    if (btn) btn.disabled = true;
    if (statusEl) {
      statusEl.className = "small text-muted mt-2";
      statusEl.textContent = "Resetting walkthrough for your account...";
    }
    try {
      const res = await fetch("/api/onboarding/restart", {
        method: "POST",
        headers: { "Content-Type": "application/json" }
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.error || "Could not restart walkthrough.");
      }
      if (statusEl) {
        statusEl.textContent = "";
        statusEl.classList.add("d-none");
      }
      if (helpDrawerInstance) {
        helpDrawerInstance.hide();
      }
      setTimeout(() => openTour(0), 220);
    } catch (err) {
      if (statusEl) {
        statusEl.className = "small text-danger mt-2";
        statusEl.textContent = err.message || "Unable to restart walkthrough right now.";
      }
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function initHelpSearch() {
    const input = document.getElementById("helpSearchInput");
    const clearBtn = document.getElementById("helpSearchClearBtn");
    const emptyState = document.getElementById("helpEmptyState");
    const emptyResetBtn = document.getElementById("helpEmptyResetBtn");
    const countLabel = document.getElementById("helpMatchCount");
    const items = Array.from(document.querySelectorAll(".sw-help-item"));

    if (!input || items.length === 0) return;

    function applyFilter() {
      const query = input.value.trim().toLowerCase();
      if (clearBtn) {
        clearBtn.classList.toggle("d-none", query.length === 0);
      }

      let visibleCount = 0;
      items.forEach((item) => {
        const haystack = (
          (item.getAttribute("data-search") || "") +
          " " +
          (item.textContent || "")
        ).toLowerCase();
        const matches = query === "" || haystack.includes(query);
        item.classList.toggle("d-none", !matches);

        const collapseEl = item.querySelector(".accordion-collapse");
        const triggerEl = item.querySelector(".accordion-button");
        if (matches) {
          visibleCount += 1;
          if (query !== "" && collapseEl && typeof bootstrap !== "undefined") {
            const c = bootstrap.Collapse.getOrCreateInstance(collapseEl, { toggle: false });
            c.show();
          }
        } else if (query !== "" && collapseEl && collapseEl.classList.contains("show") && typeof bootstrap !== "undefined") {
          const c = bootstrap.Collapse.getOrCreateInstance(collapseEl, { toggle: false });
          c.hide();
          if (triggerEl) triggerEl.classList.add("collapsed");
        }
      });

      if (emptyState) {
        emptyState.classList.toggle("d-none", visibleCount > 0);
      }
      if (countLabel) {
        countLabel.textContent =
          query === ""
            ? `${items.length} help topics`
            : `${visibleCount} of ${items.length} matching topic${visibleCount === 1 ? "" : "s"}`;
      }
    }

    function clearSearch() {
      input.value = "";
      applyFilter();
      input.focus();
    }

    input.addEventListener("input", applyFilter);
    if (clearBtn) clearBtn.addEventListener("click", clearSearch);
    if (emptyResetBtn) emptyResetBtn.addEventListener("click", clearSearch);
    applyFilter();
  }

  function initContextualPopovers() {
    if (typeof bootstrap === "undefined" || !bootstrap.Popover) return;
    const triggers = Array.from(document.querySelectorAll(".sw-help-trigger[data-help-key]"));
    const instances = [];

    triggers.forEach((btn) => {
      const key = btn.getAttribute("data-help-key");
      const cfg = CONTEXTUAL_HELP[key];
      if (!cfg) return;

      const pop = new bootstrap.Popover(btn, {
        title: cfg.title,
        content: buildPopoverContent(cfg),
        html: true,
        trigger: "click",
        placement: btn.getAttribute("data-help-placement") || "auto",
        customClass: "sw-help-popover",
        sanitize: false,
        container: "body"
      });
      instances.push({ btn, pop });

      btn.addEventListener("show.bs.popover", () => {
        instances.forEach((entry) => {
          if (entry.btn !== btn) entry.pop.hide();
        });
      });
    });

    document.addEventListener("click", (evt) => {
      if (
        evt.target.closest(".sw-help-trigger") ||
        evt.target.closest(".popover.sw-help-popover")
      ) {
        return;
      }
      instances.forEach((entry) => entry.pop.hide());
    });

    document.addEventListener("keydown", (evt) => {
      if (evt.key === "Escape") {
        instances.forEach((entry) => entry.pop.hide());
      }
    });
  }

  function initHelpDrawerLinks() {
    const drawerEl = document.getElementById("helpCenterDrawer");
    if (!drawerEl || typeof bootstrap === "undefined") return;
    helpDrawerInstance = bootstrap.Offcanvas.getOrCreateInstance(drawerEl);

    const openBtn = document.getElementById("helpCenterBtn");
    if (openBtn) {
      openBtn.addEventListener("click", () => {
        helpDrawerInstance.show();
      });
    }

    drawerEl.querySelectorAll(".sw-help-jump-btn").forEach((link) => {
      link.addEventListener("click", () => {
        helpDrawerInstance.hide();
      });
    });
  }

  function initTourControls() {
    const backBtn = document.getElementById("tourBackBtn");
    const nextBtn = document.getElementById("tourNextBtn");
    const finishBtn = document.getElementById("tourFinishBtn");
    const skipBtn = document.getElementById("tourSkipBtn");
    const restartBtn = document.getElementById("restartWalkthroughBtn");
    const dots = document.querySelectorAll(".sw-tour-dot");
    const modalEl = document.getElementById("onboardingTourModal");

    if (backBtn) {
      backBtn.addEventListener("click", () => {
        if (currentSlide > 0) {
          currentSlide -= 1;
          updateTourUI();
        }
      });
    }
    if (nextBtn) {
      nextBtn.addEventListener("click", () => {
        if (currentSlide < TOTAL_SLIDES - 1) {
          currentSlide += 1;
          updateTourUI();
        }
      });
    }
    if (finishBtn) finishBtn.addEventListener("click", persistOnboardingComplete);
    if (skipBtn) skipBtn.addEventListener("click", persistOnboardingComplete);
    if (restartBtn) restartBtn.addEventListener("click", handleRestartWalkthrough);

    dots.forEach((dot) => {
      dot.addEventListener("click", () => {
        const idx = Number(dot.getAttribute("data-slide-index"));
        if (!Number.isNaN(idx) && idx >= 0 && idx < TOTAL_SLIDES) {
          currentSlide = idx;
          updateTourUI();
        }
      });
    });

    if (modalEl) {
      modalEl.addEventListener("keydown", (evt) => {
        if (evt.key === "ArrowRight" && currentSlide < TOTAL_SLIDES - 1) {
          currentSlide += 1;
          updateTourUI();
        } else if (evt.key === "ArrowLeft" && currentSlide > 0) {
          currentSlide -= 1;
          updateTourUI();
        }
      });
    }
  }

  function bootstrapOnboardingAndHelp() {
    initHelpDrawerLinks();
    initHelpSearch();
    initContextualPopovers();
    initTourControls();

    const initData = readJsonTag("onboardingInitData");
    if (initData && initData.show_onboarding === true) {
      openTour(0);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bootstrapOnboardingAndHelp);
  } else {
    bootstrapOnboardingAndHelp();
  }
})();
