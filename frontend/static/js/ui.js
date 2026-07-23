const UI = {
  toast(message, isError = false) {
    const el = document.getElementById("toast");
    el.textContent = message;
    el.classList.toggle("error", isError);
    el.classList.remove("hidden");
    clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => el.classList.add("hidden"), 4000);
  },

  showModal(html) {
    const overlay = document.getElementById("modalOverlay");
    const box = document.getElementById("modalBox");
    box.innerHTML = html;
    overlay.classList.remove("hidden");
    overlay.onclick = (e) => {
      if (e.target === overlay) this.closeModal();
    };
  },
  closeModal() {
    document.getElementById("modalOverlay").classList.add("hidden");
  },

  esc(str) {
    const div = document.createElement("div");
    div.textContent = str == null ? "" : String(str);
    return div.innerHTML;
  },

  // Formats a USD amount, showing an em dash (never "$NaN") for unknown prices.
  money(value) {
    if (value == null || Number.isNaN(Number(value))) return "—";
    return "$" + Number(value).toFixed(2);
  },

  // Lazy-loaded thumbnail pointing at the local image-cache endpoint (which
  // fetches from Scryfall on first request and falls back to a placeholder).
  // The title carries the card name so the shared delegated click handler
  // (below) can open the enlarged modal without per-render wiring.
  cardThumb(name) {
    const src = `/api/cards/${encodeURIComponent(name)}/image`;
    return `<img class="card-thumb" loading="lazy" alt="" src="${src}" title="${UI.esc(name)}" data-card-name="${UI.esc(name)}" />`;
  },

  // Card-name link that opens the standalone detail page in a new tab. Used
  // everywhere a card name is rendered (deck rows, compare view, inventory).
  cardNameLink(name) {
    const href = `/card/${encodeURIComponent(name)}`;
    return `<a class="card-name-link" href="${href}" target="_blank" rel="noopener">${UI.esc(name)}</a>`;
  },

  // Centered lightbox showing a card's full cached image, scaled to fit.
  showCardModal(name) {
    const src = `/api/cards/${encodeURIComponent(name)}/image`;
    this.showModal(`
      <div class="card-modal">
        <img class="card-modal-img" src="${src}" alt="${UI.esc(name)}" />
        <div class="card-modal-name">${UI.esc(name)}</div>
        <div class="modal-actions"><button class="btn" id="cardModalCloseBtn">Close</button></div>
      </div>
    `);
    document.getElementById("cardModalCloseBtn").onclick = () => this.closeModal();
  },

  // Debug view: shows the raw, unparsed model response(s) for the last AI
  // action in a scrollable monospace block, one section per attempt (labeled
  // "Attempt 1" / "Attempt 2 (retry)"), with a copy-to-clipboard button. Works
  // identically for successful and failed actions.
  showRawOutputModal(attempts) {
    const list = (attempts && attempts.length) ? attempts : ["(no raw output was captured)"];
    const sections = list
      .map((raw, i) => {
        const label = i === 0 ? "Attempt 1" : `Attempt ${i + 1} (retry)`;
        return `<div class="raw-output-section">
          <div class="raw-output-label">${label}</div>
          <pre class="raw-output-pre">${UI.esc(raw)}</pre>
        </div>`;
      })
      .join("");
    this.showModal(`
      <div class="raw-output-modal">
        <h3>AI Raw Output</h3>
        <div class="raw-output-body">${sections}</div>
        <div class="modal-actions">
          <button class="btn" id="rawOutputCopyBtn">Copy to clipboard</button>
          <button class="btn primary" id="rawOutputCloseBtn">Close</button>
        </div>
      </div>
    `);
    document.getElementById("rawOutputCloseBtn").onclick = () => this.closeModal();
    document.getElementById("rawOutputCopyBtn").onclick = async () => {
      const text = list.join("\n\n----- next attempt -----\n\n");
      try {
        await navigator.clipboard.writeText(text);
        UI.toast("Copied raw output to clipboard.");
      } catch {
        UI.toast("Could not access clipboard.", true);
      }
    };
  },
};

// One shared, event-delegated handler: clicking any card thumbnail (deck
// editor, compare view, inventory table — anywhere UI.cardThumb renders one)
// opens the enlarged image modal. The card-name TEXT is a separate link that
// opens the detail page, so these two click targets never conflict.
document.addEventListener("click", (e) => {
  const thumb = e.target.closest(".card-thumb");
  if (thumb) {
    const name = thumb.dataset.cardName;
    if (name) {
      e.preventDefault();
      UI.showCardModal(name);
    }
  }
});

// Escape closes any open modal (form modals and the card image lightbox).
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") UI.closeModal();
});

// Type-priority order for grouping the deck (Moxfield-style). A card's group
// is the FIRST type in this list that appears in its type line, since many
// cards have multiple types (e.g. "Artifact Creature" -> Creature).
const TYPE_GROUP_ORDER = [
  "Planeswalker", "Creature", "Battle", "Instant", "Sorcery",
  "Artifact", "Enchantment", "Land",
];

function cardTypeGroup(card) {
  const tl = card.type_line || "";
  const types = card.types || [];
  for (const t of TYPE_GROUP_ORDER) {
    if (tl.includes(t) || types.includes(t)) return t;
  }
  return "Other";
}

// Groups a list of cards into { groupName: [cards] } following the priority
// order, dropping empty groups. Returns an ordered array of [name, list].
function groupByType(cards) {
  const groups = new Map();
  for (const t of [...TYPE_GROUP_ORDER, "Other"]) groups.set(t, []);
  for (const c of cards) groups.get(cardTypeGroup(c)).push(c);
  return [...groups.entries()].filter(([, list]) => list.length);
}

function switchTab(tabName) {
  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabName));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabName}`));
}
