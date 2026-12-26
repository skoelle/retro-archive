(() => {
  const DEVICE_GROUP = "12_Device_Installations";
  const DEVICE_KIND = "device_installation";

  function syncForm(form, changedName = "") {
    const kind = form.elements.namedItem("kind");
    const group = form.elements.namedItem("group");
    const device = form.elements.namedItem("target_device");
    if (!kind || !group || !device) return;

    if (changedName === "kind") {
      if (kind.value === DEVICE_KIND) {
        group.value = DEVICE_GROUP;
      } else if (group.value === DEVICE_GROUP) {
        group.value = "";
      }
    } else if (changedName === "group") {
      if (group.value === DEVICE_GROUP) {
        kind.value = DEVICE_KIND;
      } else if (kind.value === DEVICE_KIND) {
        kind.value = "";
      }
    } else if (kind.value === DEVICE_KIND) {
      group.value = DEVICE_GROUP;
    } else if (group.value === DEVICE_GROUP) {
      kind.value = DEVICE_KIND;
    }

    const required = kind.value === DEVICE_KIND;
    device.required = required;
    const label = device.closest("label");
    if (label) {
      label.classList.toggle("is-required", required);
      const hint = label.querySelector("[data-device-hint]");
      if (hint) hint.textContent = required ? "required" : "optional";
    }
  }

  function syncAll() {
    document.querySelectorAll("[data-classification-form]").forEach((form) => syncForm(form));
  }

  document.addEventListener("change", (event) => {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    if (target.name !== "kind" && target.name !== "group") return;
    const form = target.closest("[data-classification-form]");
    if (form) syncForm(form, target.name);
  });
  document.addEventListener("htmx:afterSwap", syncAll);
  document.addEventListener("htmx:afterSettle", syncAll);
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", syncAll);
  } else {
    syncAll();
  }
})();
