(() => {
  "use strict";

  const filter = document.getElementById("page-filter");
  if (filter) {
    const rows = document.querySelectorAll("tr[data-search]");
    const empty = document.getElementById("filter-empty");
    filter.addEventListener("input", () => {
      const terms = filter.value.toLowerCase().split(/\s+/).filter(Boolean);
      let visible = 0;
      rows.forEach((row) => {
        const text = row.dataset.search.toLowerCase();
        const match = terms.every((term) => text.includes(term));
        row.classList.toggle("d-none", !match);
        if (match) visible += 1;
      });
      empty.classList.toggle("d-none", visible > 0 || rows.length === 0);
    });
  }

  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.className = "position-fixed top-0 start-0 opacity-0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    if (!ok) throw new Error("Copy failed");
  }

  document.querySelectorAll("[data-copy]").forEach((button) => {
    const icon = button.querySelector("i");
    let timer;
    button.addEventListener("click", async () => {
      let result = "bi-check-lg";
      try {
        await copyText(button.dataset.copy);
      } catch {
        result = "bi-x-lg";
      }
      clearTimeout(timer);
      icon.classList.remove("bi-clipboard", "bi-check-lg", "bi-x-lg");
      icon.classList.add(result);
      timer = setTimeout(() => {
        icon.classList.remove(result);
        icon.classList.add("bi-clipboard");
      }, 1500);
    });
  });

  const tabs = document.querySelectorAll("[data-auth-show]");
  tabs.forEach((tab) => {
    tab.addEventListener("click", (event) => {
      event.preventDefault();
      const mode = tab.dataset.authShow;
      document.querySelectorAll("[data-auth-form]").forEach((form) => {
        form.classList.toggle("d-none", form.dataset.authForm !== mode);
      });
      tabs.forEach((other) => other.classList.toggle("active", other === tab));
      const url = new URL(window.location.href);
      url.searchParams.set("mode", mode);
      history.replaceState(null, "", url);
    });
  });

  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
  });

  document.querySelectorAll("input[data-max-bytes]").forEach((input) => {
    input.addEventListener("change", () => {
      const file = input.files[0];
      const tooBig = file && file.size > Number(input.dataset.maxBytes);
      input.setCustomValidity(tooBig ? "This file is larger than the 2 MiB upload limit." : "");
      input.reportValidity();
    });
  });

  const pad = (n) => String(n).padStart(2, "0");
  document.querySelectorAll("time[data-auto]").forEach((el) => {
    const d = new Date(el.dateTime);
    let text = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} `
      + `${pad(d.getHours())}:${pad(d.getMinutes())}`;

    if (el.hasAttribute("data-offset")) {
      const offset = -d.getTimezoneOffset();
      const hours = Math.floor(Math.abs(offset) / 60);
      const minutes = Math.abs(offset) % 60;
      text += offset
        ? ` UTC${offset > 0 ? "+" : "-"}${hours}${minutes ? `:${pad(minutes)}` : ""}`
        : " UTC";
    }
    el.textContent = text;
  });

  const tzSelect = document.getElementById("tz-select");
  if (tzSelect) {
    tzSelect.addEventListener("change", () => {
      document.cookie = `tz=${tzSelect.value}; path=/; max-age=31536000; SameSite=Lax`;
      window.location.reload();
    });
  }
})();