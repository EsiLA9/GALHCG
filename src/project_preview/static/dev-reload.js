(() => {
  "use strict";

  const initialVersion = document.currentScript.dataset.version;
  async function checkVersion() {
    try {
      const response = await fetch("/__dev/version", { cache: "no-store" });
      if (response.ok && (await response.json()).version !== initialVersion) {
        window.location.reload();
        return;
      }
    } catch (_error) {
      // Retry while the local server is unavailable.
    }
    window.setTimeout(checkVersion, 750);
  }
  window.setTimeout(checkVersion, 750);
})();
