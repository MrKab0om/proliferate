const Settings = {
  async refreshSyncStatus() {
    const status = await API.get("/api/sync/status");
    const box = document.getElementById("syncStatusBox");
    const pill = document.getElementById("syncPill");
    if (status.status === "syncing") {
      box.textContent = "A sync is currently in progress (first sync can take a few minutes)...";
      pill.textContent = "MTGJSON: syncing...";
    } else if (status.cards_loaded) {
      box.textContent = `Loaded ${status.cards_loaded} cards. MTGJSON version ${status.mtgjson_version || "?"} ` +
        `(as of ${status.mtgjson_date || "?"}). Last synced: ${status.last_synced_at ? new Date(status.last_synced_at).toLocaleString() : "never"}.`;
      pill.textContent = `MTGJSON: ${status.cards_loaded} cards`;
    } else if (status.last_error) {
      box.textContent = `Last sync failed: ${status.last_error}`;
      pill.textContent = "MTGJSON: sync error";
    } else {
      box.textContent = "No card data loaded yet. A sync should start automatically shortly after the app launches.";
      pill.textContent = "MTGJSON: not synced";
    }
    return status;
  },

  async refreshOllamaStatus() {
    const status = await API.get("/api/ai/status");
    const box = document.getElementById("ollamaStatusBox");
    // The configured context window drives deck-suggestion reliability, so we
    // surface it in every state (a too-small num_ctx is the usual cause of
    // near-empty AI responses on large card databases).
    const ctxLine = status.num_ctx != null
      ? `<br/><span class="muted small">AI context size (num_ctx): <strong>${UI.esc(status.num_ctx)}</strong> tokens</span>`
      : "";
    if (!status.reachable) {
      box.innerHTML = `<span style="color:var(--danger)">Could not reach Ollama.</span> Make sure <code>ollama serve</code> is running, and that OLLAMA_HOST in your .env matches (default http://localhost:11434).${ctxLine}`;
      return;
    }
    if (!status.model_available) {
      box.innerHTML = `Ollama is reachable, but model <strong>${UI.esc(status.configured_model)}</strong> is not installed.<br/>Run: <code>ollama pull ${UI.esc(status.configured_model)}</code><br/><span class="muted small">Installed: ${status.installed_models.join(", ") || "none"}</span>${ctxLine}`;
      return;
    }
    box.innerHTML = `Connected. Using model <strong>${UI.esc(status.configured_model)}</strong>.${ctxLine}`;
  },

  init() {
    document.getElementById("forceSyncBtn").onclick = async () => {
      await API.post("/api/sync/run?force=true");
      UI.toast("Sync started in the background. This can take a few minutes on the first run.");
      setTimeout(() => this.refreshSyncStatus(), 3000);
    };
    document.getElementById("refreshOllamaBtn").onclick = () => this.refreshOllamaStatus();
    document.getElementById("refreshPricesBtn").onclick = async () => {
      const btn = document.getElementById("refreshPricesBtn");
      const box = document.getElementById("priceStatusBox");
      btn.disabled = true;
      btn.textContent = "Refreshing…";
      try {
        const result = await API.post("/api/prices/refresh");
        box.textContent = `Refreshed ${result.refreshed} of ${result.cached} cached card price(s) from Scryfall.`;
        UI.toast(`Refreshed ${result.refreshed} price(s).`);
      } catch (e) {
        UI.toast(e.message, true);
      } finally {
        btn.disabled = false;
        btn.textContent = "Refresh Prices";
      }
    };
  },
};
