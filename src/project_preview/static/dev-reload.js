(() => {
  "use strict";

  const {devPage} = document.currentScript.dataset;
  let styleVersion = document.currentScript.dataset.devStyle;

  async function updateStyles(version) {
    const links = document.querySelectorAll('link[rel="stylesheet"]');
    const loaded = await Promise.all([...links].map(link => new Promise(resolve => {
      const replacement = link.cloneNode();
      const url = new URL(link.href);
      url.searchParams.set("dev", version);
      replacement.href = url.href;
      replacement.addEventListener("load", () => {
        link.remove();
        resolve(true);
      }, {once: true});
      replacement.addEventListener("error", () => {
        replacement.remove();
        resolve(false);
      }, {once: true});
      link.after(replacement);
    })));
    if (loaded.every(Boolean)) styleVersion = version;
  }

  async function checkVersion() {
    try {
      const response = await fetch("/__dev/version", {cache: "no-store"});
      if (response.ok) {
        const {page, style} = await response.json();
        if (typeof page === "string" && page !== devPage) {
          window.location.reload();
          return;
        }
        if (typeof style === "string" && style !== styleVersion) await updateStyles(style);
      }
    } catch (_error) {
      // Retry while the local server is unavailable.
    }
    window.setTimeout(checkVersion, 750);
  }
  window.setTimeout(checkVersion, 750);
})();
