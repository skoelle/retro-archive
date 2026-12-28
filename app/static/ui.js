(() => {
  const SUBMIT_SELECTOR = 'button[type="submit"], input[type="submit"]';
  const HTMX_ATTRIBUTES = ["hx-get", "hx-post", "hx-put", "hx-patch", "hx-delete"];

  function isHtmxForm(form) {
    return HTMX_ATTRIBUTES.some((name) => form.hasAttribute(name));
  }

  function resetForm(form) {
    delete form.dataset.submitting;
    form.removeAttribute("aria-busy");
    form.querySelectorAll('[data-submit-guard="true"]').forEach((button) => {
      button.disabled = false;
      button.removeAttribute("data-submit-guard");
    });
  }

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    if ((form.getAttribute("method") || "get").toLowerCase() === "get") return;
    if (isHtmxForm(form)) return;
    if (form.dataset.submitting === "true") {
      event.preventDefault();
      return;
    }
    form.dataset.submitting = "true";
    form.setAttribute("aria-busy", "true");
    form.querySelectorAll(SUBMIT_SELECTOR).forEach((button) => {
      if (!button.disabled) {
        button.disabled = true;
        button.setAttribute("data-submit-guard", "true");
      }
    });
  });

  window.addEventListener("pageshow", () => {
    document.querySelectorAll("form").forEach(resetForm);
  });

  const QUICK_FILTER_KEYS = [
    "no_guide",
    "conflict",
    "needs_extract",
    "missing_device",
    "over_15gb",
  ];

  function syncSearchQuickFlags() {
    const form = document.querySelector("#search-form");
    if (!form) return;
    const params = new URLSearchParams(window.location.search);
    QUICK_FILTER_KEYS.forEach((name) => {
      const existing = form.querySelector(`input[type="hidden"][name="${name}"]`);
      if (params.get(name) === "1") {
        if (existing) {
          existing.value = "1";
        } else {
          const input = document.createElement("input");
          input.type = "hidden";
          input.name = name;
          input.value = "1";
          form.appendChild(input);
        }
      } else if (existing) {
        existing.remove();
      }
    });
  }

  function scheduleSearchQuickFlagSync() {
    window.setTimeout(syncSearchQuickFlags, 0);
  }

  let pendingJobView = null;

  function isJobsTarget(target) {
    if (!(target instanceof Element)) return false;
    if (target.id === "jobs-panel" || target.id === "job-list") return true;
    return target.querySelector("#jobs-panel, #job-list") !== null;
  }

  function sameHtml(target, response) {
    const template = document.createElement("template");
    template.innerHTML = response;
    return template.innerHTML.trim() === target.innerHTML.trim();
  }

  function captureJobView() {
    const list = document.querySelector("#job-list");
    pendingJobView = {
      scrollTop: list ? list.scrollTop : 0,
      openDetails: Array.from(
        document.querySelectorAll("#job-list details.job-url-list[data-job-id]")
      )
        .filter((details) => details.open)
        .map((details) => details.getAttribute("data-job-id")),
    };
  }

  document.addEventListener("htmx:beforeSwap", (event) => {
    const target = event.detail.target;
    if (!isJobsTarget(target)) return;
    if (
      target.id === "job-list" &&
      typeof event.detail.serverResponse === "string" &&
      sameHtml(target, event.detail.serverResponse)
    ) {
      event.detail.shouldSwap = false;
      return;
    }
    captureJobView();
  });

  document.addEventListener("htmx:afterSwap", (event) => {
    if (!isJobsTarget(event.detail.target) || !pendingJobView) return;
    const state = pendingJobView;
    pendingJobView = null;
    const list = document.querySelector("#job-list");
    if (!list) return;
    document
      .querySelectorAll("#job-list details.job-url-list[data-job-id]")
      .forEach((details) => {
        if (state.openDetails.includes(details.getAttribute("data-job-id"))) {
          details.open = true;
        }
      });
    const maxScroll = Math.max(0, list.scrollHeight - list.clientHeight);
    list.scrollTop = Math.min(state.scrollTop, maxScroll);
  });

  document.addEventListener("htmx:afterSwap", scheduleSearchQuickFlagSync);
  document.addEventListener("htmx:afterSettle", scheduleSearchQuickFlagSync);
  document.addEventListener("htmx:historyRestore", scheduleSearchQuickFlagSync);
  document.addEventListener("htmx:pushedIntoHistory", scheduleSearchQuickFlagSync);
  document.addEventListener("htmx:replacedInHistory", scheduleSearchQuickFlagSync);
  window.addEventListener("popstate", scheduleSearchQuickFlagSync);

  document.addEventListener("keydown", (event) => {
    if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey) return;
    const target = event.target;
    if (target instanceof HTMLElement) {
      if (target.isContentEditable) return;
      if (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) return;
    }
    const input = document.querySelector('input[type="search"][name="q"]');
    if (!input) return;
    event.preventDefault();
    input.focus();
    input.select();
  });

  async function copyToClipboard(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const copied = document.execCommand("copy");
    area.remove();
    if (!copied) throw new Error("copy failed");
  }

  function showCopyState(button, label) {
    if (!button.dataset.copyLabel) {
      button.dataset.copyLabel = button.textContent;
    }
    window.clearTimeout(Number(button.dataset.copyTimer || 0));
    button.textContent = label;
    button.dataset.copyTimer = String(
      window.setTimeout(() => {
        button.textContent = button.dataset.copyLabel;
        delete button.dataset.copyLabel;
      }, 1500)
    );
  }

  function cancelLocationConfirm(form) {
    const trigger = form.querySelector("[data-confirm-trigger]");
    const actions = form.querySelector("[data-confirm-actions]");
    if (!trigger || !actions) return;
    actions.hidden = true;
    trigger.hidden = false;
    trigger.focus();
  }

  document.addEventListener("click", (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    const trigger = target.closest("[data-confirm-trigger]");
    if (trigger instanceof HTMLElement) {
      const form = trigger.closest("form");
      if (!form) return;
      const actions = form.querySelector("[data-confirm-actions]");
      if (!(actions instanceof HTMLElement)) return;
      trigger.hidden = true;
      actions.hidden = false;
      const submit = actions.querySelector(SUBMIT_SELECTOR);
      if (submit instanceof HTMLElement) submit.focus();
      return;
    }
    const cancel = target.closest("[data-confirm-cancel]");
    if (cancel instanceof HTMLElement) {
      const form = cancel.closest("form");
      if (form) cancelLocationConfirm(form);
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    document.querySelectorAll("[data-confirm-actions]:not([hidden])").forEach((actions) => {
      if (!(actions instanceof HTMLElement)) return;
      const form = actions.closest("form");
      if (form) cancelLocationConfirm(form);
    });
  });

  document.addEventListener("click", async (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    const button = target.closest("[data-copy-text]");
    if (!(button instanceof HTMLElement)) return;
    const text = button.getAttribute("data-copy-text") || "";
    try {
      await copyToClipboard(text);
      showCopyState(button, "Copied");
    } catch {
      showCopyState(button, "Copy failed");
    }
  });
})();
