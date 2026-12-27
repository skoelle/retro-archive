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

  const QUICK_FILTER_KEYS = ["no_guide", "conflict", "needs_extract", "missing_device"];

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
})();
