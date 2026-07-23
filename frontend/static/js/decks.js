const Decks = {
  currentDeck: null,
  pricingByName: {},

  async loadList() {
    const decks = await API.get("/api/decks");
    const tbody = document.querySelector("#decksTable tbody");
    tbody.innerHTML = decks
      .map((d) => {
        const total = d.cards.reduce((s, c) => s + (c.board !== "side" ? c.quantity : 0), 0);
        return `
        <tr data-id="${d.id}">
          <td><a href="#" class="deck-link">${UI.esc(d.name)}</a></td>
          <td>${UI.esc(d.format)}</td>
          <td>${UI.esc((d.commander_names || []).join(", "))}</td>
          <td>${total}</td>
          <td class="muted small">${new Date(d.updated_at).toLocaleString()}</td>
          <td><button class="icon-btn" data-action="delete">✕</button></td>
        </tr>`;
      })
      .join("");

    tbody.querySelectorAll(".deck-link").forEach((a) => {
      a.onclick = (e) => {
        e.preventDefault();
        this.open(parseInt(e.target.closest("tr").dataset.id, 10));
      };
    });
    tbody.querySelectorAll("button[data-action='delete']").forEach((btn) => {
      btn.onclick = async (e) => {
        const id = e.target.closest("tr").dataset.id;
        if (!confirm("Delete this deck permanently?")) return;
        await API.del(`/api/decks/${id}`);
        this.loadList();
      };
    });
  },

  openNewDeckForm() {
    UI.showModal(`
      <h3>New Deck</h3>
      <div class="field"><label>Name</label><input id="nd_name" placeholder="e.g. Bruce Banner Stompy" /></div>
      <div class="field"><label>Format</label>
        <select id="nd_format">
          ${["commander", "standard", "pioneer", "modern", "legacy", "vintage", "pauper", "brawl", "oathbreaker"]
            .map((f) => `<option value="${f}">${f}</option>`)
            .join("")}
        </select>
      </div>
      <div class="field"><label>Commander(s) (comma separated, if applicable)</label><input id="nd_cmd" /></div>
      <div class="modal-actions">
        <button class="btn" id="cancelBtn">Cancel</button>
        <button class="btn primary" id="createBtn">Create</button>
      </div>
    `);
    document.getElementById("cancelBtn").onclick = () => UI.closeModal();
    document.getElementById("createBtn").onclick = async () => {
      const name = document.getElementById("nd_name").value.trim();
      if (!name) { UI.toast("Name is required", true); return; }
      const commanders = document.getElementById("nd_cmd").value.split(",").map((s) => s.trim()).filter(Boolean);
      const deck = await API.post("/api/decks", {
        name,
        format: document.getElementById("nd_format").value,
        commander_names: commanders,
      });
      UI.closeModal();
      await this.loadList();
      this.open(deck.id);
    };
  },

  openImportForm() {
    UI.showModal(`
      <h3>Import Decklist</h3>
      <div class="field"><label>Deck Name</label><input id="im_name" placeholder="Imported Deck" /></div>
      <div class="field"><label>Format</label>
        <select id="im_format">
          ${["commander", "standard", "pioneer", "modern", "legacy", "vintage", "pauper", "brawl", "oathbreaker"]
            .map((f) => `<option value="${f}">${f}</option>`)
            .join("")}
        </select>
      </div>
      <div class="field"><label>Source format (auto-detect works for Arena/plain text)</label>
        <select id="im_hint">
          <option value="">Auto-detect</option>
          <option value="arena">Arena</option>
          <option value="mtgo">MTGO (.dek XML)</option>
          <option value="plaintext">Plain text</option>
        </select>
      </div>
      <div class="field"><label>Paste decklist</label><textarea id="im_text" rows="10" placeholder="1 Sol Ring&#10;4 Lightning Bolt&#10;..."></textarea></div>
      <div class="field"><label><input type="checkbox" id="im_add_inv" /> Also add these cards to my inventory</label></div>
      <div class="modal-actions">
        <button class="btn" id="cancelBtn">Cancel</button>
        <button class="btn primary" id="doImportBtn">Import</button>
      </div>
    `);
    document.getElementById("cancelBtn").onclick = () => UI.closeModal();
    document.getElementById("doImportBtn").onclick = async () => {
      const text = document.getElementById("im_text").value;
      if (!text.trim()) { UI.toast("Paste a decklist first", true); return; }
      try {
        const deck = await API.post("/api/decks/import", {
          text,
          format_hint: document.getElementById("im_hint").value || null,
          deck_name: document.getElementById("im_name").value.trim() || null,
          deck_format: document.getElementById("im_format").value,
          add_to_inventory: document.getElementById("im_add_inv").checked,
        });
        UI.closeModal();
        await this.loadList();
        this.open(deck.id);
      } catch (e) {
        // Keep the modal open (edits preserved) and surface allocation conflicts.
        UI.toast(this._conflictMessage(e), true);
      }
    };
  },

  // Builds a readable message from a 409 allocation-conflict error body,
  // falling back to the raw error message for anything else.
  _conflictMessage(e) {
    const detail = e && e.status === 409 && e.body ? e.body.detail : null;
    if (detail && detail.conflicts && detail.conflicts.length) {
      const parts = detail.conflicts.map((c) => {
        const where = (c.decks || []).map((d) => `${d.deck} (${d.quantity})`).join(", ");
        return `${c.card_name}: need ${c.requested}, own ${c.owned}, ${c.used_elsewhere} used elsewhere${where ? ` in ${where}` : ""}`;
      });
      return `Not enough owned copies — ${parts.join("; ")}`;
    }
    return e.message;
  },

  async open(deckId) {
    this.currentDeck = await API.get(`/api/decks/${deckId}`);
    document.getElementById("decksList").classList.add("hidden");
    document.getElementById("deckEditor").classList.remove("hidden");
    document.getElementById("deckEditorTitle").textContent = `${this.currentDeck.name} (${this.currentDeck.format})`;
    document.getElementById("aiOutput").classList.add("hidden");
    document.getElementById("missingResult").classList.add("hidden");
    this.closeCompare();
    this.pricingByName = {};
    this.renderBoards();
    this.loadPricing();
  },

  close() {
    document.getElementById("decksList").classList.remove("hidden");
    document.getElementById("deckEditor").classList.add("hidden");
    this.currentDeck = null;
    this.loadList();
  },

  cardRowHtml(c) {
    return `
      <div class="deck-card-row" data-id="${c.id}">
        ${UI.cardThumb(c.card_name)}
        <input type="number" class="qty-input" min="0" value="${c.quantity}" data-field="quantity" />
        <span class="name">${UI.cardNameLink(c.card_name)}</span>
        <span class="card-price muted small">${UI.money(this.pricingByName[c.card_name])}</span>
        <select data-field="board">
          <option value="commander" ${c.board === "commander" ? "selected" : ""}>Commander</option>
          <option value="main" ${c.board === "main" ? "selected" : ""}>Main</option>
          <option value="side" ${c.board === "side" ? "selected" : ""}>Side</option>
          <option value="maybe" ${c.board === "maybe" ? "selected" : ""}>Maybe</option>
        </select>
        <button class="icon-btn" data-action="remove">✕</button>
      </div>`;
  },

  renderBoards() {
    const boards = { commander: [], main: [], side: [], maybe: [] };
    for (const c of this.currentDeck.cards) boards[c.board]?.push(c);

    // Commander(s): flat list in the Command Zone sidebar, never grouped.
    const cmdEl = document.getElementById("deckBoardCommander");
    cmdEl.innerHTML = boards.commander.length
      ? boards.commander.map((c) => this.cardRowHtml(c)).join("")
      : `<div class="muted small">No commander set.</div>`;

    // Main deck: grouped into type sections with per-section headers/counts.
    const mainEl = document.getElementById("deckBoardMain");
    if (!boards.main.length) {
      mainEl.innerHTML = "";
    } else {
      mainEl.innerHTML = groupByType(boards.main)
        .map(([group, list]) => {
          const count = list.reduce((s, c) => s + c.quantity, 0);
          return `<div class="deck-group">
            <div class="deck-board-title">${group} (${count})</div>
            ${list.map((c) => this.cardRowHtml(c)).join("")}
          </div>`;
        })
        .join("");
    }

    // Sideboard / maybeboard: their own flat sections, restyled to match.
    const flatBoard = (list, title, elId) => {
      const el = document.getElementById(elId);
      if (!list.length) { el.innerHTML = ""; return; }
      const count = list.reduce((s, c) => s + c.quantity, 0);
      el.innerHTML =
        `<div class="deck-group"><div class="deck-board-title">${title} (${count})</div>` +
        list.map((c) => this.cardRowHtml(c)).join("") + `</div>`;
    };
    flatBoard(boards.side, "Sideboard", "deckBoardSide");
    flatBoard(boards.maybe, "Maybeboard", "deckBoardMaybe");

    document.querySelectorAll(".deck-card-row button[data-action='remove']").forEach((btn) => {
      btn.onclick = (e) => {
        const row = e.target.closest(".deck-card-row");
        const id = parseInt(row.dataset.id, 10);
        this.currentDeck.cards = this.currentDeck.cards.filter((c) => c.id !== id);
        this.renderBoards();
      };
    });
    document.querySelectorAll(".deck-card-row input[data-field='quantity']").forEach((inp) => {
      inp.onchange = (e) => {
        const row = e.target.closest(".deck-card-row");
        const id = parseInt(row.dataset.id, 10);
        const card = this.currentDeck.cards.find((c) => c.id === id);
        card.quantity = parseInt(e.target.value, 10) || 0;
      };
    });
    document.querySelectorAll(".deck-card-row select[data-field='board']").forEach((sel) => {
      sel.onchange = (e) => {
        const row = e.target.closest(".deck-card-row");
        const id = parseInt(row.dataset.id, 10);
        const card = this.currentDeck.cards.find((c) => c.id === id);
        card.board = e.target.value;
        this.renderBoards();
      };
    });

    this.renderCurve();
  },

  renderCurve() {
    const buckets = {};
    for (const c of this.currentDeck.cards) {
      if (c.board !== "main" && c.board !== "commander") continue;
    }
    // Client-side approximation using mana value isn't available without
    // card data; ask the backend via analyze endpoint for an accurate curve
    // lazily only when requested (Analyze button). For a lightweight live
    // view we just show total counts per board.
    const el = document.getElementById("curveChart");
    const counts = { commander: 0, main: 0, side: 0, maybe: 0 };
    for (const c of this.currentDeck.cards) counts[c.board] += c.quantity;
    el.innerHTML = `<div class="muted small">Main: ${counts.main} &nbsp;·&nbsp; Commander: ${counts.commander} &nbsp;·&nbsp; Side: ${counts.side}<br/>Click "Analyze Current Deck" for a full mana curve.</div>`;
  },

  async loadPricing() {
    const box = document.getElementById("deckPricing");
    if (!this.currentDeck) return;
    try {
      const p = await API.get(`/api/decks/${this.currentDeck.id}/pricing`);
      this.pricingByName = {};
      for (const c of p.cards) this.pricingByName[c.card_name] = c.unit_price;
      const unknown = p.unknown_priced
        ? `<div class="muted small">${p.unknown_priced} card(s) have unknown pricing (excluded).</div>`
        : "";
      box.innerHTML = `
        <div class="price-line"><span>Total deck value</span><strong>${UI.money(p.total_value)}</strong></div>
        <div class="price-line"><span>Cost to complete</span><strong>${UI.money(p.cost_to_complete)}</strong></div>
        ${unknown}`;
      // Repaint rows so the per-card price spans pick up the loaded prices.
      this.renderBoards();
    } catch (e) {
      box.textContent = "Pricing unavailable.";
    }
  },

  async searchForAdd(query) {
    if (!query || query.length < 2) {
      document.getElementById("deckCardSuggestions").classList.add("hidden");
      return;
    }
    const result = await API.get(`/api/cards/search?q=${encodeURIComponent(query)}&limit=8`);
    const box = document.getElementById("deckCardSuggestions");
    if (!result.results.length) { box.classList.add("hidden"); return; }
    box.innerHTML = result.results
      .map((c) => `<div class="suggestion-item" data-name="${UI.esc(c.name)}">${UI.esc(c.name)} <span class="muted small">${UI.esc(c.type_line || "")}</span></div>`)
      .join("");
    box.classList.remove("hidden");
    box.querySelectorAll(".suggestion-item").forEach((item) => {
      item.onclick = () => {
        this.addCard(item.dataset.name);
        document.getElementById("deckCardSearch").value = "";
        box.classList.add("hidden");
      };
    });
  },

  addCard(name) {
    const existing = this.currentDeck.cards.find((c) => c.card_name === name && c.board === "main");
    if (existing) {
      existing.quantity += 1;
    } else {
      this.currentDeck.cards.push({ id: `tmp-${Date.now()}-${Math.random()}`, card_name: name, quantity: 1, board: "main" });
    }
    this.renderBoards();
  },

  async saveCards() {
    const payload = this.currentDeck.cards
      .filter((c) => c.quantity > 0)
      .map((c) => ({ card_name: c.card_name, quantity: c.quantity, board: c.board }));
    try {
      this.currentDeck = await API.put(`/api/decks/${this.currentDeck.id}/cards`, payload);
      this.renderBoards();
      this.loadPricing();
      UI.toast("Deck saved");
    } catch (e) {
      // On a 409 allocation conflict, keep the user's in-progress edits
      // (currentDeck.cards is only reassigned on success above) and show
      // which cards are over-allocated.
      UI.toast(this._conflictMessage(e), true);
    }
  },

  async checkMissing() {
    const result = await API.get(`/api/decks/${this.currentDeck.id}/missing-from-inventory`);
    const box = document.getElementById("missingResult");
    box.classList.remove("hidden");
    if (!result.missing.length) {
      box.textContent = "You own enough copies of every card in this deck.";
      return;
    }
    box.innerHTML =
      "<strong>Missing from inventory:</strong><br/>" +
      result.missing.map((m) => `${UI.esc(m.card_name)}: need ${m.needed}, own ${m.owned}`).join("<br/>");
  },

  async exportDeck() {
    const fmt = document.getElementById("exportFormatSelect").value;
    const text = await API.get(`/api/decks/${this.currentDeck.id}/export?format=${fmt}`);
    const blob = new Blob([text], { type: "text/plain" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${this.currentDeck.name.replace(/[^a-z0-9]+/gi, "_")}.${fmt === "mtgo" ? "dek" : "txt"}`;
    a.click();
    URL.revokeObjectURL(url);
  },

  async deleteDeck() {
    if (!confirm("Delete this deck permanently?")) return;
    await API.del(`/api/decks/${this.currentDeck.id}`);
    this.close();
  },

  async aiSuggest() {
    const btn = document.getElementById("aiSuggestBtn");
    btn.disabled = true;
    btn.textContent = "Thinking...";
    try {
      const req = {
        deck_id: this.currentDeck.id,
        format: this.currentDeck.format,
        commander_names: this.currentDeck.commander_names || [],
        theme: document.getElementById("aiTheme").value.trim() || null,
        owned_only: document.getElementById("aiOwnedOnly").checked,
        budget: this._budgetValue(),
      };
      const result = await API.post("/api/ai/suggest-deck", req);
      this._aiAttempts = result.ai_attempts || [];
      this.renderAiSuggestion(result);
    } catch (e) {
      this._aiAttempts = [];
      UI.toast(e.message, true);
      this._renderAiError(e.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Suggest a Deck";
    }
  },

  // Parses the optional Budget input into a number, or null when blank.
  _budgetValue() {
    const raw = document.getElementById("aiBudget").value.trim();
    if (!raw) return null;
    const n = Number(raw);
    return Number.isFinite(n) && n >= 0 ? n : null;
  },

  // Cost-to-complete / over-budget banner shared by suggest + compare views.
  _costBanner(result) {
    if (result.estimated_cost == null) return "";
    const cls = result.over_budget ? "budget-over" : "budget-ok";
    let text = `Estimated cost to complete: ${UI.money(result.estimated_cost)}`;
    if (result.budget != null) text += ` (budget ${UI.money(result.budget)})`;
    if (result.unknown_priced) text += ` · ${result.unknown_priced} unpriced`;
    return `<div class="budget-banner ${cls}">${UI.esc(text)}</div>`;
  },

  // "View AI Output" debug button HTML (shown after any AI action). Always
  // rendered so the user can inspect the raw model output on success or failure.
  _viewOutputBtnHtml() {
    return `<button class="btn small view-ai-output-btn" type="button">View AI Output</button>`;
  },

  // Attaches the click handler for any .view-ai-output-btn inside `container`,
  // opening the raw-output modal with the last action's captured attempts.
  _wireViewOutput(container) {
    const btn = container.querySelector(".view-ai-output-btn");
    if (btn) btn.onclick = () => UI.showRawOutputModal(this._aiAttempts || []);
  },

  // Renders an AI error into the output panel, still exposing the raw output so
  // the user can self-diagnose a failed run.
  _renderAiError(message) {
    const out = document.getElementById("aiOutput");
    out.classList.remove("hidden");
    out.innerHTML = `<div class="warning-item">⚠ ${UI.esc(message)}</div>${this._viewOutputBtnHtml()}`;
    this._wireViewOutput(out);
  },

  renderAiSuggestion(result) {
    const out = document.getElementById("aiOutput");
    out.classList.remove("hidden");
    const warningsHtml = result.warnings.length
      ? `<div>${result.warnings.map((w) => `<div class="warning-item">⚠ ${UI.esc(w)}</div>`).join("")}</div>`
      : "";
    out.innerHTML = `
      <div class="ai-note">${UI.esc(result.raw_ai_text || "")}</div>
      ${this._costBanner(result)}
      ${warningsHtml}
      <div class="ai-suggest-diff">
        ${result.deck.map((c) => `<div class="diff-row">${c.quantity}x ${UI.esc(c.card_name)} <span class="muted">(${c.board})</span></div>`).join("")}
      </div>
      <button class="btn primary full" id="applyAiSuggestionBtn">Apply This Deck</button>
      ${this._viewOutputBtnHtml()}
    `;
    this._wireViewOutput(out);
    document.getElementById("applyAiSuggestionBtn").onclick = () => {
      this.currentDeck.cards = result.deck.map((c) => ({
        id: `tmp-${Date.now()}-${Math.random()}`,
        card_name: c.card_name,
        quantity: c.quantity,
        board: c.board,
      }));
      this.renderBoards();
      UI.toast("Applied. Review and click 'Save Changes' to persist.");
    };
  },

  async aiCompare() {
    const btn = document.getElementById("aiCompareBtn");
    btn.disabled = true;
    btn.textContent = "Building...";
    try {
      const req = {
        deck_id: this.currentDeck.id,
        format: this.currentDeck.format,
        commander_names: this.currentDeck.commander_names || [],
        theme: document.getElementById("aiTheme").value.trim() || null,
        owned_only: document.getElementById("aiOwnedOnly").checked,
        budget: this._budgetValue(),
      };
      const [result, inventory] = await Promise.all([
        API.post("/api/ai/suggest-deck", req),
        API.get("/api/inventory"),
      ]);
      const owned = {};
      for (const it of inventory) owned[it.card_name] = (owned[it.card_name] || 0) + it.quantity;
      this._aiAttempts = result.ai_attempts || [];
      this.renderCompare(result, owned);
    } catch (e) {
      this._aiAttempts = [];
      UI.toast(e.message, true);
      this._renderAiError(e.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Compare Optimized Build";
    }
  },

  // Renders the current deck side-by-side with an AI-optimized build, using
  // the same type-grouped layout on both sides, marking added/removed cards.
  renderCompare(result, owned) {
    const view = document.getElementById("compareView");
    document.getElementById("deckGroups").classList.add("hidden");

    const current = this.currentDeck.cards.filter((c) => c.board === "main" || c.board === "commander");
    const suggested = result.deck.filter((c) => c.board === "main" || c.board === "commander");
    const currentNames = new Set(current.map((c) => c.card_name));
    const suggestedNames = new Set(suggested.map((c) => c.card_name));

    const scryfallLink = (name) => {
      const url = `https://scryfall.com/search?q=%21%22${encodeURIComponent(name)}%22`;
      return `<a class="scryfall-link" href="${url}" target="_blank" rel="noopener" title="Look up on Scryfall">↗ find</a>`;
    };

    const compareRow = (c, state) => {
      // state: "added" | "removed" | "same". For added cards not sufficiently
      // owned, offer a Scryfall look-up link.
      const marker = state === "added" ? "+" : state === "removed" ? "−" : "";
      const need = c.quantity || 1;
      const showLink = state === "added" && (owned[c.card_name] || 0) < need;
      return `<div class="compare-card-row ${state}">
        ${UI.cardThumb(c.card_name)}
        <span class="marker">${marker}</span>
        <span class="qty">${c.quantity}x</span>
        <span class="name">${UI.cardNameLink(c.card_name)}</span>
        ${showLink ? scryfallLink(c.card_name) : ""}
      </div>`;
    };

    const columnHtml = (cards, otherNames, side) => {
      return groupByType(cards)
        .map(([group, list]) => {
          const rows = list
            .map((c) => {
              let state = "same";
              if (side === "suggested" && !otherNames.has(c.card_name)) state = "added";
              if (side === "current" && !otherNames.has(c.card_name)) state = "removed";
              return compareRow(c, state);
            })
            .join("");
          const count = list.reduce((s, c) => s + c.quantity, 0);
          return `<div class="deck-group"><div class="deck-board-title">${group} (${count})</div>${rows}</div>`;
        })
        .join("");
    };

    const addedCount = suggested.filter((c) => !currentNames.has(c.card_name)).length;
    const removedCount = current.filter((c) => !suggestedNames.has(c.card_name)).length;

    view.classList.remove("hidden");
    view.innerHTML = `
      <div class="compare-header">
        <h3>Optimized Build Comparison</h3>
        <div class="compare-legend">
          <span class="added">+ ${addedCount} to add</span>
          <span class="removed">− ${removedCount} to cut</span>
        </div>
        <div class="row-actions">
          <button class="btn primary" id="applyCompareBtn">Apply Optimized Build</button>
          <button class="btn" id="closeCompareBtn">Back to Editor</button>
          ${this._viewOutputBtnHtml()}
        </div>
      </div>
      ${result.raw_ai_text ? `<div class="ai-note">${UI.esc(result.raw_ai_text)}</div>` : ""}
      ${this._costBanner(result)}
      ${(result.warnings || []).length ? `<div>${result.warnings.map((w) => `<div class="warning-item">⚠ ${UI.esc(w)}</div>`).join("")}</div>` : ""}
      <div class="compare-columns">
        <div class="compare-col">
          <div class="compare-col-title">Current Deck</div>
          ${columnHtml(current, suggestedNames, "current") || '<div class="muted small">Empty.</div>'}
        </div>
        <div class="compare-col">
          <div class="compare-col-title">Optimized Suggestion</div>
          ${columnHtml(suggested, currentNames, "suggested") || '<div class="muted small">No suggestion.</div>'}
        </div>
      </div>
    `;

    this._wireViewOutput(view);
    document.getElementById("closeCompareBtn").onclick = () => this.closeCompare();
    document.getElementById("applyCompareBtn").onclick = () => {
      this.currentDeck.cards = result.deck.map((c) => ({
        id: `tmp-${Date.now()}-${Math.random()}`,
        card_name: c.card_name,
        quantity: c.quantity,
        board: c.board,
      }));
      this.closeCompare();
      this.renderBoards();
      UI.toast("Applied. Review and click 'Save Changes' to persist.");
    };
  },

  closeCompare() {
    document.getElementById("compareView").classList.add("hidden");
    document.getElementById("compareView").innerHTML = "";
    document.getElementById("deckGroups").classList.remove("hidden");
  },

  async aiAnalyze() {
    const btn = document.getElementById("aiAnalyzeBtn");
    btn.disabled = true;
    btn.textContent = "Analyzing...";
    try {
      const result = await API.post("/api/ai/analyze-deck", { deck_id: this.currentDeck.id });
      this._aiAttempts = result.ai_attempts || [];
      const out = document.getElementById("aiOutput");
      out.classList.remove("hidden");
      out.innerHTML = `<div class="ai-note">${UI.esc(result.analysis)}</div>${this._viewOutputBtnHtml()}`;
      this._wireViewOutput(out);
      this.renderCurveChart(result.curve);
    } catch (e) {
      this._aiAttempts = [];
      UI.toast(e.message, true);
      this._renderAiError(e.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Analyze Current Deck";
    }
  },

  renderCurveChart(curve) {
    const el = document.getElementById("curveChart");
    const mc = curve.mana_curve || {};
    const order = ["0", "1", "2", "3", "4", "5", "6", "7+"];
    const max = Math.max(1, ...Object.values(mc));
    el.innerHTML = order
      .filter((k) => mc[k] !== undefined)
      .map((k) => {
        const h = Math.round((mc[k] / max) * 60) + 4;
        return `<div class="curve-bar" style="height:${h}px"><span class="curve-count">${mc[k]}</span><span class="curve-label">${k}</span></div>`;
      })
      .join("");
  },

  init() {
    document.getElementById("newDeckBtn").onclick = () => this.openNewDeckForm();
    document.getElementById("importDeckBtn").onclick = () => this.openImportForm();
    document.getElementById("backToDecksBtn").onclick = () => this.close();
    document.getElementById("saveDeckCardsBtn").onclick = () => this.saveCards();
    document.getElementById("missingBtn").onclick = () => this.checkMissing();
    document.getElementById("exportDeckBtn").onclick = () => this.exportDeck();
    document.getElementById("deleteDeckBtn").onclick = () => this.deleteDeck();
    document.getElementById("aiCompareBtn").onclick = () => this.aiCompare();
    document.getElementById("aiSuggestBtn").onclick = () => this.aiSuggest();
    document.getElementById("aiAnalyzeBtn").onclick = () => this.aiAnalyze();
    document.getElementById("deckCardSearch").oninput = debounce((e) => this.searchForAdd(e.target.value.trim()), 250);
    document.addEventListener("click", (e) => {
      if (!e.target.closest(".add-card-row")) document.getElementById("deckCardSuggestions").classList.add("hidden");
    });
  },
};
