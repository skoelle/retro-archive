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
})();
