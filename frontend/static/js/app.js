document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.onclick = () => {
      switchTab(btn.dataset.tab);
      if (btn.dataset.tab === "inventory") Inventory.load();
      if (btn.dataset.tab === "cards" && !document.getElementById("cardResults").innerHTML) Cards.search();
      if (btn.dataset.tab === "settings") {
        Settings.refreshSyncStatus();
        Settings.refreshOllamaStatus();
      }
    };
  });

  Inventory.init();
  Cards.init();
  Decks.init();
  Settings.init();

  Decks.loadList();
  Settings.refreshSyncStatus();

  // Poll sync status every 15s while on the settings/decks tab so the
  // header pill updates once the background sync finishes.
  setInterval(() => Settings.refreshSyncStatus(), 15000);
});
