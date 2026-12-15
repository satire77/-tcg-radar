/* TCG Radar — Interactive iPhone PWA Client */

const state = {
  tab: "alerts",
  alertGame: "all",
  alertType: "all",
  catalogGame: "all",
  catalogStock: "all",
  catalogSite: "all",
  catalogSort: "recent",
  catalogQuery: "",
  toastTimer: null,
};

const SITE_NAMES = {
  distriwiz: "Distriwiz",
  pointplus: "NAP Presse",
};

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showToast(message, kind = "") {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.className = "toast show" + (kind ? ` ${kind}` : "");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => {
    el.classList.remove("show");
  }, 3400);
}

async function apiFetch(url, options = {}) {
  const resp = await fetch(url, {
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });
  if (resp.status === 401) {
    window.location.href = "/login";
    throw new Error("Session expirée");
  }
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || data.message || `Erreur (${resp.status})`);
  }
  return data;
}

function formatRelativeTime(iso) {
  if (!iso) return "Jamais";
  const d = new Date(iso);
  const diffSec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
  if (diffSec < 60) return "À l'instant";
  if (diffSec < 3600) return `Il y a ${Math.floor(diffSec / 60)} min`;
  if (diffSec < 86400) return `Il y a ${Math.floor(diffSec / 3600)} h`;
  return d.toLocaleDateString("fr-FR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function gameBadge(game) {
  if (game === "pokemon") return '<span class="badge badge-pokemon">⚡ Pokémon</span>';
  return '<span class="badge badge-onepiece">🏴‍☠️ One Piece</span>';
}

function eventBadge(type) {
  if (type === "RESTOCK") return '<span class="badge badge-restock">🔥 Retour stock</span>';
  if (type === "RELISTED") return '<span class="badge badge-preorder">🔄 Réapparition</span>';
  if (type === "PREORDER") return '<span class="badge badge-preorder">⏳ Précommande</span>';
  if (type === "OUT_OF_STOCK") return '<span class="badge badge-oos">❌ Rupture</span>';
  if (type === "REMOVED") return '<span class="badge badge-oos">🗑️ Supprimé</span>';
  return '<span class="badge badge-new">🆕 Nouveau</span>';
}

function stockBadge(status, isPreorder) {
  if (status === "out_of_stock") return '<span class="badge badge-oos">Non en stock</span>';
  if (isPreorder || status === "preorder") return '<span class="badge badge-preorder">⏳ Précommande</span>';
  if (status === "in_stock") return '<span class="badge badge-new">En stock</span>';
  return '<span class="badge badge-oos">Non en stock</span>';
}

function renderThumb(imageUrl, game) {
  if (imageUrl) {
    return `<img class="product-thumb" src="${esc(imageUrl)}" alt="" loading="lazy" onerror="this.style.display='none'" />`;
  }
  return `<div class="product-thumb-fallback">${game === "pokemon" ? "⚡" : "🏴‍☠️"}</div>`;
}

/* ---------- Tab Switching ---------- */

function switchTab(tabName) {
  state.tab = tabName;
  document.querySelectorAll(".view").forEach((el) => el.classList.remove("active"));
  document.querySelectorAll(".tab-btn").forEach((el) => el.classList.remove("active"));

  const view = document.getElementById(`view-${tabName}`);
  const btn = document.querySelector(`.tab-btn[data-tab="${tabName}"]`);
  if (view) view.classList.add("active");
  if (btn) btn.classList.add("active");

  if (tabName === "alerts") {
    loadOverview();
    loadAlerts();
  } else if (tabName === "catalog") {
    loadProducts();
  } else if (tabName === "sites") {
    loadSites();
  } else if (tabName === "settings") {
    loadSettings();
    loadOverview();
  }
}

/* ---------- Overview ---------- */

async function loadOverview() {
  try {
    const data = await apiFetch("/api/overview");
    const dot = document.getElementById("header-dot");
    const statusText = document.getElementById("header-status");

    if (data.active_window) {
      dot.classList.add("active");
      statusText.textContent = `Veille active (${data.window_label}) • ${data.paris_time}`;
    } else {
      dot.classList.remove("active");
      statusText.textContent = `En pause (${data.window_label}) • ${data.paris_time}`;
    }

    document.getElementById("stat-alerts-24h").textContent = data.counts.alerts_24h;
    document.getElementById("stat-products").textContent = data.counts.products;
    document.getElementById("stat-sites").textContent = `${data.counts.configured_sites}/${data.counts.total_sites}`;
    document.getElementById("db-backend-label").textContent = `Base : ${data.db_backend}`;

    // Show onboarding helper until both at least 1 site and Telegram are set up
    const banner = document.getElementById("setup-banner");
    const sitesBtn = document.getElementById("banner-sites-btn");
    const tgBtn = document.getElementById("banner-tg-btn");
    const sitesDone = data.counts.configured_sites > 0;
    const tgDone = data.telegram_configured;

    if (!sitesDone || !tgDone) {
      banner.style.display = "block";
      sitesBtn.classList.toggle("done", sitesDone);
      sitesBtn.textContent = sitesDone ? "✓ Comptes grossistes ajoutés" : "1. Ajouter tes comptes grossistes";
      tgBtn.classList.toggle("done", tgDone);
      tgBtn.textContent = tgDone ? "✓ Telegram connecté" : "2. Connecter Telegram";
    } else {
      banner.style.display = "none";
    }

    // Recent scans list in Settings
    const scansEl = document.getElementById("recent-scans-list");
    if (!data.recent_scans || data.recent_scans.length === 0) {
      scansEl.innerHTML = '<div class="scan-summary">Aucun scan lancé pour le moment.</div>';
    } else {
      scansEl.innerHTML = data.recent_scans
        .map((r) => {
          const triggerLabel = r.trigger === "cron" ? "Auto (cron)" : r.trigger === "scheduler" ? "Auto" : "Manuel";
          return `
            <div class="scan-row">
              <div>
                <strong>${esc(triggerLabel)}</strong>
                <div class="scan-summary">${esc(r.summary || r.status)}</div>
              </div>
              <div class="scan-time">${esc(formatRelativeTime(r.started_at))}</div>
            </div>
          `;
        })
        .join("");
    }
  } catch (err) {
    console.error(err);
  }
}

/* ---------- Alerts ---------- */

async function loadAlerts() {
  const listEl = document.getElementById("alerts-list");
  try {
    const params = new URLSearchParams({
      game: state.alertGame,
      event_type: state.alertType,
      limit: "60",
    });
    const data = await apiFetch(`/api/alerts?${params.toString()}`);
    if (!data.alerts.length) {
      listEl.innerHTML = `
        <div class="empty-state">
          <div class="empty-icon">📡</div>
          <h3>Aucune alerte pour l'instant</h3>
          <p>Dès qu'un nouveau produit, un retour en stock ou une précommande Pokémon ou One Piece apparaît, il s'affichera ici et sur Telegram.</p>
        </div>
      `;
      return;
    }

    listEl.innerHTML = data.alerts
      .map((a) => {
        const lang = a.language ? `<span class="badge badge-neutral">${esc(a.language)}</span>` : "";
        const siteLabel = SITE_NAMES[a.site_key] || a.site_key;
        const tgBadge = a.telegram_sent ? '<span class="badge badge-neutral">Telegram ✓</span>' : "";
        let alertStockBadge = "";
        if (a.event_type === "NEW" || a.event_type === "RELISTED" || a.event_type === "PREORDER") {
          const detLow = (a.details || "").toLowerCase();
          if (detLow.includes("hors stock") || a.stock_status === "out_of_stock") {
            alertStockBadge = '<span class="badge badge-oos">❌ Hors stock</span>';
          } else if (detLow.includes("en stock") || a.stock_status === "in_stock") {
            alertStockBadge = '<span class="badge badge-new">✅ En stock</span>';
          }
        }
        return `
          <article class="product-card" data-alert-id="${a.id}">
            ${renderThumb(a.image_url, a.game)}
            <div class="product-body">
              <div class="badge-row">
                ${eventBadge(a.event_type)}
                ${alertStockBadge}
                ${gameBadge(a.game)}
                ${lang}
                ${tgBadge}
              </div>
              <h3 class="product-title">${esc(a.title)}</h3>
              <div class="product-meta">
                <span>${esc(siteLabel)} • ${esc(formatRelativeTime(a.created_at))}</span>
                ${a.price_text ? `<span class="product-price">${esc(a.price_text)}</span>` : ""}
              </div>
              <div class="product-actions">
                <a class="link-open" href="${esc(a.url)}" target="_blank" rel="noopener noreferrer">Ouvrir la fiche ↗</a>
                <button class="btn-dismiss" type="button" data-dismiss-id="${a.id}">Masquer</button>
              </div>
            </div>
          </article>
        `;
      })
      .join("");

    listEl.querySelectorAll("[data-dismiss-id]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.dismissId;
        try {
          await apiFetch(`/api/alerts/${id}`, { method: "DELETE" });
          btn.closest(".product-card")?.remove();
          loadOverview();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });
  } catch (err) {
    listEl.innerHTML = `<div class="empty-state"><p>${esc(err.message)}</p></div>`;
  }
}

/* ---------- Catalog ---------- */

async function loadProducts() {
  const listEl = document.getElementById("catalog-list");
  const countEl = document.getElementById("catalog-count");
  try {
    const params = new URLSearchParams({
      game: state.catalogGame,
      stock: state.catalogStock,
      site: state.catalogSite,
      sort: state.catalogSort,
      q: state.catalogQuery,
      limit: "250",
    });
    const data = await apiFetch(`/api/products?${params.toString()}`);
    const total = typeof data.total === "number" ? data.total : data.products.length;
    if (countEl) {
      if (total === 0) {
        countEl.textContent = "0 produit correspondant";
      } else if (total > data.products.length) {
        countEl.textContent = `${total} produits (${data.products.length} affichés)`;
      } else {
        countEl.textContent = `${total} ${total > 1 ? "produits" : "produit"}`;
      }
    }
    if (!data.products.length) {
      listEl.innerHTML = `
        <div class="empty-state">
          <div class="empty-icon">🃏</div>
          <h3>Aucun produit trouvé</h3>
          <p>Aucun article ne correspond aux filtres sélectionnés.</p>
        </div>
      `;
      return;
    }

    listEl.innerHTML = data.products
      .map((p) => {
        const lang = p.language ? `<span class="badge badge-neutral">${esc(p.language)}</span>` : "";
        const siteLabel = SITE_NAMES[p.site_key] || p.site_key;
        const dateLabel =
          state.catalogSort === "created"
            ? `Ajouté : ${formatRelativeTime(p.first_seen_at)}`
            : p.last_restock_at
              ? `En stock : ${formatRelativeTime(p.last_restock_at)}`
              : `Ajouté : ${formatRelativeTime(p.first_seen_at)}`;
        return `
          <article class="product-card">
            ${renderThumb(p.image_url, p.game)}
            <div class="product-body">
              <div class="badge-row">
                ${gameBadge(p.game)}
                ${stockBadge(p.stock_status, p.is_preorder)}
                ${lang}
              </div>
              <h3 class="product-title">${esc(p.title)}</h3>
              <div class="product-meta">
                <span>${esc(siteLabel)} • ${esc(dateLabel)}</span>
                ${p.price_text ? `<span class="product-price">${esc(p.price_text)}</span>` : ""}
              </div>
              <div class="product-actions">
                <a class="link-open" href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">Ouvrir sur ${esc(siteLabel)} ↗</a>
                <button class="btn-dismiss" type="button" data-hide-product-id="${p.id}">Masquer</button>
              </div>
            </div>
          </article>
        `;
      })
      .join("");

    listEl.querySelectorAll("[data-hide-product-id]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.hideProductId;
        try {
          await apiFetch(`/api/products/${id}/hide`, { method: "POST" });
          showToast("Article masqué définitivement", "success");
          loadProducts();
          loadOverview();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });
  } catch (err) {
    listEl.innerHTML = `<div class="empty-state"><p>${esc(err.message)}</p></div>`;
  }
}

/* ---------- Sites ---------- */

const STATUS_LABELS = {
  ok: "Connecté",
  ready: "Prêt",
  not_configured: "À configurer",
  auth_error: "Identifiants invalides",
  error: "Erreur",
};

async function loadSites() {
  const container = document.getElementById("sites-container");
  try {
    const data = await apiFetch("/api/sites");
    container.innerHTML = data.sites
      .map((s) => {
        const statusLabel = STATUS_LABELS[s.last_status] || s.last_status;
        const pwdPlaceholder = s.has_password
          ? "Mot de passe enregistré (chiffré) — laisser vide pour garder"
          : "Ton mot de passe sur ce site";
        const lastInfo = s.last_message
          ? `${s.last_message}${s.last_scan_at ? ` • ${formatRelativeTime(s.last_scan_at)}` : ""}`
          : "Aucun scan encore effectué.";

        return `
          <div class="card" data-site-card="${esc(s.site_key)}">
            <div class="card-head">
              <div>
                <h3 class="card-title">${esc(s.display_name)}</h3>
                <div class="card-subtitle">${esc(s.base_url)}</div>
              </div>
              <span class="site-status ${esc(s.last_status)}">${esc(statusLabel)}</span>
            </div>

            <div class="status-message">${esc(lastInfo)}</div>

            <div class="toggle-row" style="margin-bottom:8px;">
              <span style="font-size:13.5px; font-weight:600;">Surveillance activée</span>
              <label class="switch">
                <input type="checkbox" class="site-enabled" ${s.enabled ? "checked" : ""} />
                <span class="slider"></span>
              </label>
            </div>

            <div class="field">
              <label>Identifiant / Email de connexion</label>
              <input type="text" inputmode="email" autocapitalize="off" autocorrect="off" spellcheck="false" class="input site-username" value="${esc(s.username)}" placeholder="ton-email@boutique.fr" autocomplete="off" />
            </div>

            <div class="field">
              <label>Mot de passe</label>
              <input type="password" class="input site-password" placeholder="${esc(pwdPlaceholder)}" autocomplete="new-password" />
            </div>

            <div class="btn-group">
              <button type="button" class="btn btn-primary btn-site-save">Enregistrer</button>
              <button type="button" class="btn btn-secondary btn-site-test">Tester la connexion</button>
            </div>
          </div>
        `;
      })
      .join("");

    container.querySelectorAll("[data-site-card]").forEach((card) => {
      const siteKey = card.dataset.siteCard;
      const saveBtn = card.querySelector(".btn-site-save");
      const testBtn = card.querySelector(".btn-site-test");

      saveBtn.addEventListener("click", async () => {
        const username = card.querySelector(".site-username").value.trim();
        const password = card.querySelector(".site-password").value;
        const enabled = card.querySelector(".site-enabled").checked;

        saveBtn.disabled = true;
        try {
          const res = await apiFetch(`/api/sites/${siteKey}`, {
            method: "PUT",
            body: JSON.stringify({ username, password: password || null, enabled }),
          });
          showToast(res.message || "Enregistré !", "success");
          loadSites();
          loadOverview();
        } catch (err) {
          showToast(err.message, "error");
        } finally {
          saveBtn.disabled = false;
        }
      });

      testBtn.addEventListener("click", async () => {
        const username = card.querySelector(".site-username").value.trim();
        const password = card.querySelector(".site-password").value;

        testBtn.disabled = true;
        const oldText = testBtn.textContent;
        testBtn.innerHTML = '<span class="spinner"></span> Test...';
        try {
          const res = await apiFetch(`/api/sites/${siteKey}/test`, {
            method: "POST",
            body: JSON.stringify({ username: username || null, password: password || null }),
          });
          showToast(res.message, res.ok ? "success" : "error");
          loadSites();
        } catch (err) {
          showToast(err.message, "error");
        } finally {
          testBtn.disabled = false;
          testBtn.textContent = oldText;
        }
      });
    });
  } catch (err) {
    container.innerHTML = `<div class="empty-state"><p>${esc(err.message)}</p></div>`;
  }
}

/* ---------- Settings ---------- */

function formatHHMM(h, m) {
  return `${String(h ?? 0).padStart(2, "0")}:${String(m ?? 0).padStart(2, "0")}`;
}

function parseHHMM(val, fallbackH, fallbackM) {
  const parts = String(val || "").split(":");
  if (parts.length === 2) {
    const h = parseInt(parts[0], 10);
    const m = parseInt(parts[1], 10);
    if (!Number.isNaN(h) && !Number.isNaN(m) && h >= 0 && h <= 23 && m >= 0 && m <= 59) {
      return [h, m];
    }
  }
  return [fallbackH, fallbackM];
}

async function loadSettings() {
  try {
    const data = await apiFetch("/api/settings");
    document.getElementById("tg-enabled").checked = data.telegram_enabled;
    document.getElementById("tg-chat-id").value = data.telegram_chat_id || "";
    const tokenInput = document.getElementById("tg-token");
    tokenInput.value = "";
    tokenInput.placeholder = data.has_telegram_token
      ? "Token enregistré (chiffré) — laisser vide pour garder"
      : "Coller le token donné par @BotFather";
    document.getElementById("tg-token-hint").textContent = data.has_telegram_token
      ? "✓ Un token Telegram est déjà enregistré et chiffré."
      : "Chiffré automatiquement dans la base de données.";

    document.getElementById("sched-start").value = formatHHMM(data.scan_start_hour, data.scan_start_minute ?? 0);
    document.getElementById("sched-end").value = formatHHMM(data.scan_end_hour, data.scan_end_minute ?? 0);
    document.getElementById("sched-interval").value = String(data.scan_interval_minutes);
    document.getElementById("cron-url-input").value = data.cron_url;
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ---------- Event Listeners ---------- */

document.addEventListener("DOMContentLoaded", () => {
  // Bottom tabs
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.getElementById("banner-sites-btn").addEventListener("click", () => switchTab("sites"));
  document.getElementById("banner-tg-btn").addEventListener("click", () => switchTab("settings"));

  // Alert filters
  document.getElementById("alert-game-filters").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip");
    if (!btn) return;
    document.querySelectorAll("#alert-game-filters .chip").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    state.alertGame = btn.dataset.game;
    loadAlerts();
  });

  document.getElementById("alert-type-filters").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip");
    if (!btn) return;
    document.querySelectorAll("#alert-type-filters .chip").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    state.alertType = btn.dataset.type;
    loadAlerts();
  });

  // Catalog filters & search
  document.getElementById("catalog-game-filters").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip");
    if (!btn) return;
    document.querySelectorAll("#catalog-game-filters .chip").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    state.catalogGame = btn.dataset.game;
    loadProducts();
  });

  document.getElementById("catalog-stock-filters").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip");
    if (!btn) return;
    document.querySelectorAll("#catalog-stock-filters .chip").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    state.catalogStock = btn.dataset.stock;
    loadProducts();
  });

  document.getElementById("catalog-site-filters").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip");
    if (!btn) return;
    document.querySelectorAll("#catalog-site-filters .chip").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    state.catalogSite = btn.dataset.site;
    loadProducts();
  });

  document.getElementById("catalog-sort").addEventListener("change", (e) => {
    state.catalogSort = e.target.value;
    loadProducts();
  });

  let searchTimer = null;
  document.getElementById("catalog-search").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.catalogQuery = e.target.value.trim();
      loadProducts();
    }, 240);
  });

  // Manual scan button
  const scanBtn = document.getElementById("btn-scan-now");
  scanBtn.addEventListener("click", async () => {
    scanBtn.disabled = true;
    scanBtn.innerHTML = '<span class="spinner"></span> Scan...';
    try {
      const res = await apiFetch("/api/scan/now", {
        method: "POST",
        body: JSON.stringify({}),
      });
      showToast(res.summary || res.message || "Scan terminé !", "success");
      loadOverview();
      if (state.tab === "alerts") loadAlerts();
      if (state.tab === "catalog") loadProducts();
      if (state.tab === "sites") loadSites();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      scanBtn.disabled = false;
      scanBtn.textContent = "Scanner";
    }
  });

  // Telegram save
  document.getElementById("btn-tg-save").addEventListener("click", async () => {
    const bot_token = document.getElementById("tg-token").value.trim() || null;
    const chat_id = document.getElementById("tg-chat-id").value.trim();
    const telegram_enabled = document.getElementById("tg-enabled").checked;
    try {
      const res = await apiFetch("/api/settings/telegram", {
        method: "PUT",
        body: JSON.stringify({ bot_token, chat_id, telegram_enabled }),
      });
      showToast(res.message, "success");
      loadSettings();
      loadOverview();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Telegram auto-detect Chat ID
  document.getElementById("btn-tg-detect").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    const oldText = btn.textContent;
    btn.innerHTML = '<span class="spinner"></span> Recherche...';
    try {
      const bot_token = document.getElementById("tg-token").value.trim() || null;
      const res = await apiFetch("/api/settings/telegram/detect-chat", {
        method: "POST",
        body: JSON.stringify({ bot_token }),
      });
      if (res.ok && res.chat_id) {
        document.getElementById("tg-chat-id").value = res.chat_id;
        showToast(res.message, "success");
        loadOverview();
      } else {
        showToast(res.message, "error");
      }
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = oldText;
    }
  });

  // Telegram test button
  document.getElementById("btn-tg-test").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    const oldText = btn.textContent;
    btn.innerHTML = '<span class="spinner"></span> Envoi...';
    try {
      const bot_token = document.getElementById("tg-token").value.trim() || null;
      const chat_id = document.getElementById("tg-chat-id").value.trim() || null;
      const res = await apiFetch("/api/settings/telegram/test", {
        method: "POST",
        body: JSON.stringify({ bot_token, chat_id }),
      });
      showToast(res.message, res.ok ? "success" : "error");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = oldText;
    }
  });

  // Schedule save
  document.getElementById("btn-sched-save").addEventListener("click", async () => {
    const [scan_start_hour, scan_start_minute] = parseHHMM(document.getElementById("sched-start").value, 6, 58);
    const [scan_end_hour, scan_end_minute] = parseHHMM(document.getElementById("sched-end").value, 0, 23);
    const scan_interval_minutes = parseInt(document.getElementById("sched-interval").value, 10);
    try {
      const res = await apiFetch("/api/settings/schedule", {
        method: "PUT",
        body: JSON.stringify({
          scan_start_hour,
          scan_start_minute,
          scan_end_hour,
          scan_end_minute,
          scan_interval_minutes,
        }),
      });
      showToast(res.message, "success");
      loadOverview();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Copy cron URL
  document.getElementById("btn-copy-cron").addEventListener("click", async () => {
    const input = document.getElementById("cron-url-input");
    try {
      await navigator.clipboard.writeText(input.value);
      showToast("Lien cron copié !", "success");
    } catch {
      input.select();
      document.execCommand("copy");
      showToast("Lien cron copié !", "success");
    }
  });

  // Change password
  document.getElementById("password-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const current_password = document.getElementById("pwd-current").value;
    const new_password = document.getElementById("pwd-new").value;
    try {
      const res = await apiFetch("/api/settings/password", {
        method: "POST",
        body: JSON.stringify({ current_password, new_password }),
      });
      document.getElementById("pwd-current").value = "";
      document.getElementById("pwd-new").value = "";
      showToast(res.message, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Logout
  document.getElementById("btn-logout").addEventListener("click", async () => {
    await apiFetch("/api/auth/logout", { method: "POST" });
    window.location.href = "/login";
  });

  // Register Service Worker
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  // Initial load
  loadOverview();
  loadAlerts();
});
