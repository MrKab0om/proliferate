const Inventory = {
  items: [],

  availability: {},

  async load() {
    const q = document.getElementById("inventorySearch").value.trim();
    const [items, availability] = await Promise.all([
      API.get(`/api/inventory${q ? `?q=${encodeURIComponent(q)}` : ""}`),
      API.get("/api/inventory/availability"),
    ]);
    this.items = items;
    this.availability = {};
    for (const a of availability) this.availability[a.card_name] = a;
    this.render();
    const summary = await API.get("/api/inventory/summary");
    const value = UI.money(summary.total_value);
    const unknown = summary.unknown_priced
      ? ` · ${summary.unknown_priced} unpriced`
      : "";
    document.getElementById("inventorySummary").textContent =
      `${summary.unique_cards} unique cards · ${summary.total_quantity} total copies · ${value} total value${unknown}`;
  },

  render() {
    const tbody = document.querySelector("#inventoryTable tbody");
    tbody.innerHTML = this.items
      .map((it) => {
        const a = this.availability[it.card_name];
        const avail = a
          ? `<span class="${a.available_qty > 0 ? "avail-free" : "avail-used"}">${a.available_qty} free</span> <span class="muted small">/ ${a.allocated_qty} used</span>`
          : `<span class="muted small">—</span>`;
        return `
      <tr data-id="${it.id}">
        <td>${UI.cardThumb(it.card_name)}</td>
        <td>${UI.cardNameLink(it.card_name)}</td>
        <td>${UI.esc(it.set_code || "")}</td>
        <td>${UI.esc(it.collector_number || "")}</td>
        <td>${it.quantity}</td>
        <td class="avail-cell">${avail}</td>
        <td class="price-cell">${UI.money(it.unit_price)}</td>
        <td class="price-cell">${UI.money(it.line_value)}</td>
        <td>${it.foil ? "Yes" : ""}</td>
        <td>${UI.esc(it.condition || "")}</td>
        <td>${UI.esc(it.language || "")}</td>
        <td class="muted small">${UI.esc(it.notes || "")}</td>
        <td>
          <button class="icon-btn" data-action="edit" title="Edit">✎</button>
          <button class="icon-btn" data-action="delete" title="Delete">✕</button>
        </td>
      </tr>`;
      })
      .join("");

    tbody.querySelectorAll("button[data-action='delete']").forEach((btn) => {
      btn.onclick = async (e) => {
        const id = e.target.closest("tr").dataset.id;
        if (!confirm("Remove this inventory entry?")) return;
        await API.del(`/api/inventory/${id}`);
        this.load();
      };
    });
    tbody.querySelectorAll("button[data-action='edit']").forEach((btn) => {
      btn.onclick = (e) => {
        const id = e.target.closest("tr").dataset.id;
        const item = this.items.find((i) => String(i.id) === id);
        this.openForm(item);
      };
    });
  },

  openForm(item) {
    const isEdit = !!item;
    item = item || { card_name: "", set_code: "", collector_number: "", quantity: 1, foil: false, condition: "NM", language: "English", notes: "" };
    UI.showModal(`
      <h3>${isEdit ? "Edit" : "Add"} Inventory Item</h3>
      <div class="field"><label>Card Name</label><input id="f_name" value="${UI.esc(item.card_name)}" /></div>
      <div class="field"><label>Set Code</label><input id="f_set" value="${UI.esc(item.set_code || "")}" /></div>
      <div class="field"><label>Collector Number</label><input id="f_num" value="${UI.esc(item.collector_number || "")}" /></div>
      <div class="field"><label>Quantity</label><input id="f_qty" type="number" min="0" value="${item.quantity}" /></div>
      <div class="field"><label><input type="checkbox" id="f_foil" ${item.foil ? "checked" : ""} /> Foil</label></div>
      <div class="field"><label>Condition</label>
        <select id="f_cond">
          ${["NM", "LP", "MP", "HP", "DMG"].map((c) => `<option value="${c}" ${item.condition === c ? "selected" : ""}>${c}</option>`).join("")}
        </select>
      </div>
      <div class="field"><label>Language</label><input id="f_lang" value="${UI.esc(item.language || "English")}" /></div>
      <div class="field"><label>Notes</label><textarea id="f_notes" rows="2">${UI.esc(item.notes || "")}</textarea></div>
      <div class="modal-actions">
        <button class="btn" id="cancelBtn">Cancel</button>
        <button class="btn primary" id="saveBtn">${isEdit ? "Save" : "Add"}</button>
      </div>
    `);
    document.getElementById("cancelBtn").onclick = () => UI.closeModal();
    document.getElementById("saveBtn").onclick = async () => {
      const payload = {
        card_name: document.getElementById("f_name").value.trim(),
        set_code: document.getElementById("f_set").value.trim() || null,
        collector_number: document.getElementById("f_num").value.trim() || null,
        quantity: parseInt(document.getElementById("f_qty").value, 10) || 0,
        foil: document.getElementById("f_foil").checked,
        condition: document.getElementById("f_cond").value,
        language: document.getElementById("f_lang").value.trim() || "English",
        notes: document.getElementById("f_notes").value.trim() || null,
      };
      if (!payload.card_name) {
        UI.toast("Card name is required", true);
        return;
      }
      try {
        if (isEdit) await API.put(`/api/inventory/${item.id}`, payload);
        else await API.post("/api/inventory", payload);
        UI.closeModal();
        this.load();
      } catch (e) {
        UI.toast(e.message, true);
      }
    };
  },

  async importCsv(file) {
    const form = new FormData();
    form.append("file", file);
    try {
      const result = await API.postForm("/api/inventory/import-csv", form);
      UI.toast(`Imported ${result.imported} rows${result.warnings.length ? ` (${result.warnings.length} warnings)` : ""}`);
      if (result.warnings.length) console.warn(result.warnings);
      this.load();
    } catch (e) {
      UI.toast(e.message, true);
    }
  },

  exportCsv() {
    window.open("/api/inventory/export-csv", "_blank");
  },

  init() {
    document.getElementById("addInventoryBtn").onclick = () => this.openForm(null);
    document.getElementById("inventorySearch").oninput = debounce(() => this.load(), 300);
    document.getElementById("importCsvBtn").onclick = () => document.getElementById("csvFileInput").click();
    document.getElementById("csvFileInput").onchange = (e) => {
      if (e.target.files[0]) this.importCsv(e.target.files[0]);
      e.target.value = "";
    };
    document.getElementById("exportCsvBtn").onclick = () => this.exportCsv();
  },
};

function debounce(fn, ms) {
  let t;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}
