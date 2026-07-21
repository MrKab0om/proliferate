const Cards = {
  async search() {
    const q = document.getElementById("cardSearchInput").value.trim();
    const format = document.getElementById("cardFormatFilter").value;
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (format) params.set("format", format);
    params.set("limit", "60");
    const result = await API.get(`/api/cards/search?${params.toString()}`);
    this.render(result.results);
  },

  render(cards) {
    const grid = document.getElementById("cardResults");
    if (!cards.length) {
      grid.innerHTML = `<p class="muted">No cards found. If the database looks empty, check Settings &rarr; MTGJSON sync status.</p>`;
      return;
    }
    grid.innerHTML = cards
      .map(
        (c) => `
      <div class="card-tile">
        <div class="card-name">${UI.esc(c.name)}</div>
        <div class="card-mana">${UI.esc(c.mana_cost || "")}${c.mana_value != null ? ` (MV ${c.mana_value})` : ""}</div>
        <div class="card-type">${UI.esc(c.type_line || "")}</div>
        <div class="card-text">${UI.esc(c.text || "")}</div>
      </div>`
      )
      .join("");
  },

  init() {
    document.getElementById("cardSearchBtn").onclick = () => this.search();
    document.getElementById("cardSearchInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") this.search();
    });
  },
};
