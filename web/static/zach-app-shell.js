(() => {
  "use strict";
  const ready = () => {
    const nav = document.querySelector(".navbar");
    if (!nav || document.body.dataset.zpShell === "ready") return;
    document.body.dataset.zpShell = "ready";
    document.body.classList.add("zp-shell-ready");

    const links = [...nav.querySelectorAll("a[href]")].filter((link) => link.textContent.trim());
    if (!links.length) return;

    const tools = document.createElement("div");
    tools.className = "zp-shell-tools";
    tools.innerHTML = '<button class="zp-shell-button" type="button" aria-haspopup="dialog" aria-label="Ouvrir la navigation rapide">⌘ Navigation <span class="zp-kbd">Ctrl K</span></button>';
    document.body.append(tools);
    const button = tools.querySelector("button");

    const openPalette = () => {
      if (document.querySelector(".zp-command-backdrop")) return;
      const backdrop = document.createElement("div");
      backdrop.className = "zp-command-backdrop";
      backdrop.setAttribute("role", "presentation");
      const options = links.map((link) => {
        const current = link.classList.contains("active") ? ' aria-current="page"' : "";
        return `<a class="zp-command-link" href="${link.href}"${current}><span>${link.textContent.trim()}</span><span>→</span></a>`;
      }).join("");
      backdrop.innerHTML = `<section class="zp-command" role="dialog" aria-modal="true" aria-label="Navigation rapide"><div class="zp-command-header"><span>Navigation rapide</span><span class="zp-kbd">Échap</span></div><div class="zp-command-list">${options}</div></section>`;
      const close = () => backdrop.remove();
      backdrop.addEventListener("click", (event) => { if (event.target === backdrop) close(); });
      document.addEventListener("keydown", function escape(event) { if (event.key === "Escape") { close(); document.removeEventListener("keydown", escape); button.focus(); } });
      document.body.append(backdrop);
      backdrop.querySelector("a")?.focus();
    };
    button.addEventListener("click", openPalette);
    document.addEventListener("keydown", (event) => {
      const target = event.target;
      const writing = target instanceof HTMLElement && (target.matches("input, textarea, select") || target.isContentEditable);
      if (!writing && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        openPalette();
      }
    });
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ready, { once: true });
  else ready();
})();
