"use strict";
if ("serviceWorker" in navigator && window.isSecureContext) {
  navigator.serviceWorker.register("/service-worker.js", { scope: "/" }).catch(() => {
    // Do not prevent normal use if the OS or browser disallows service workers.
  });
}
