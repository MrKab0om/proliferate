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
    if (!status.reachable) {
      box.innerHTML = `<span style="color:var(--danger)">Could not reach Ollama.</span> Make sure <code>ollama serve</code> is running, and that OLLAMA_HOST in your .env matches (default http://localhost:11434).`;
      return;
    }
    if (!status.model_available) {
      box.innerHTML = `Ollama is reachable, but model <strong>${UI.esc(status.configured_model)}</strong> is not installed.<br/>Run: <code>ollama pull ${UI.esc(status.configured_model)}</code><br/><span class="muted small">Installed: ${status.installed_models.join(", ") || "none"}</span>`;
      return;
    }
    box.innerHTML = `Connected. Using model <strong>${UI.esc(status.configured_model)}</strong>.`;
  },

  init() {
    document.getElementById("forceSyncBtn").onclick = async () => {
      await API.post("/api/sync/run?force=true");
      UI.toast("Sync started in the background. This can take a few minutes on the first run.");
      setTimeout(() => this.refreshSyncStatus(), 3000);
    };
    document.getElementById("refreshOllamaBtn").onclick = () => this.refreshOllamaStatus();
  },
};
