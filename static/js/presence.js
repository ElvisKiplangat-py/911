(() => {
    const script = document.currentScript;
    const heartbeatUrl = script?.dataset.heartbeatUrl;
    const csrfToken = script?.dataset.csrfToken;
    if (!heartbeatUrl || !csrfToken) return;

    let inFlight = false;
    const heartbeat = async () => {
        if (inFlight || document.visibilityState === "hidden" || !navigator.onLine) return;
        inFlight = true;
        try {
            await fetch(heartbeatUrl, {
                method: "POST",
                credentials: "same-origin",
                headers: { "X-CSRF-Token": csrfToken },
                cache: "no-store",
            });
        } catch (_) {
            // A missed heartbeat is harmless; the next visible page can retry.
        } finally {
            inFlight = false;
        }
    };

    heartbeat();
    window.setInterval(heartbeat, 60_000);
    document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible") heartbeat();
    });
})();
