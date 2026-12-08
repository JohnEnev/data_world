/**
 * DataWorld Hybrid — Interactive Isometric City Frontend (ES Module, zero build step)
 */

const state = {
  sceneId: "ai-ecosystem",
  theme: "city",
  mode: "light",
  sceneData: null,
  selectedRepo: null,
  hoveredRepo: null,
  xray: 0,
  pulse: true,
  semFilter: "all",
  sparkMetric: "events",
  historyCache: new Map(),
  tavilyCache: new Map(),
  level3Cache: new Map(),
  currentModalVisual: null,
  sqlLog: [],
  activeSqlIdx: 0,
  sceneHeadlineQuery: null,
  customEntities: new Map(), // sceneId -> array of custom entities
  customRoads: new Map(),    // sceneId -> array of custom roads
  monthlyTotals: {},         // repo_name -> [{month, events, stars, prs, actors}]
  timelineMonths: [],        // ["2024-06-01", ..., "2026-04-01"]
  monthLogBounds: { lo: 1.5, hi: 4.5 },
  timeMetric: "share",       // "share" = share of GitHub activity, "raw" = raw event counts
  timeIndex: 0,              // 0 = 12m summary, 1..N = timelineMonths[idx - 1]
  timeTimer: null,
  offlineRepos: new Set(),   // Butterfly / Shock outage simulation
  inspectorCollapsed: false,
  pan: { x: 0, y: 0 },
  zoom: 0.92,
};

// DOM References
const el = {
  breadcrumbs: document.getElementById("breadcrumbs"),
  brandHomeBtn: document.getElementById("brandHomeBtn"),
  sceneTitle: document.getElementById("sceneTitle"),
  sceneSubtitle: document.getElementById("sceneSubtitle"),
  sceneStats: document.getElementById("sceneStats"),
  sceneBanner: document.querySelector(".scene-banner"),
  shockBanner: document.getElementById("shockBanner"),
  shockBannerText: document.getElementById("shockBannerText"),
  shockRestoreAllBtn: document.getElementById("shockRestoreAllBtn"),
  controlDock: document.querySelector(".control-dock"),
  timePlayBtn: document.getElementById("timePlayBtn"),
  timeSlider: document.getElementById("timeSlider"),
  timeMonthPill: document.getElementById("timeMonthPill"),
  timeResetBtn: document.getElementById("timeResetBtn"),
  timeMetricBtn: document.getElementById("timeMetricBtn"),
  viewport: document.getElementById("viewport"),
  worldTransform: document.getElementById("worldTransform"),
  cityStage: document.getElementById("cityStage"),
  roadsLayer: document.getElementById("roadsLayer"),
  buildingsLayer: document.getElementById("buildingsLayer"),
  labelsLayer: document.getElementById("labelsLayer"),
  xraySlider: document.getElementById("xraySlider"),
  xrayPct: document.getElementById("xrayPct"),
  pulseToggle: document.getElementById("pulseToggle"),
  semanticFilterChips: document.getElementById("semanticFilterChips"),
  zoomInBtn: document.getElementById("zoomInBtn"),
  zoomOutBtn: document.getElementById("zoomOutBtn"),
  zoomResetBtn: document.getElementById("zoomResetBtn"),
  customRepoForm: document.getElementById("customRepoForm"),
  customRepoInput: document.getElementById("customRepoInput"),
  customRepoBtn: document.getElementById("customRepoBtn"),
  modeToggleBtn: document.getElementById("modeToggleBtn"),
  modeIcon: document.getElementById("modeIcon"),
  inspectorToggleBtn: document.getElementById("inspectorToggleBtn"),
  inspectorToggleLabel: document.getElementById("inspectorToggleLabel"),
  inspectorReopenBtn: document.getElementById("inspectorReopenBtn"),
  sqlToggleBtn: document.getElementById("sqlToggleBtn"),
  sqlPillLabel: document.getElementById("sqlPillLabel"),
  sqlConsole: document.getElementById("sqlConsole"),
  sqlConsoleBar: document.getElementById("sqlConsoleBar"),
  sqlCollapseBtn: document.getElementById("sqlCollapseBtn"),
  sqlSummaryMeta: document.getElementById("sqlSummaryMeta"),
  sqlTabs: document.getElementById("sqlTabs"),
  sqlCode: document.getElementById("sqlCode"),
  copySqlBtn: document.getElementById("copySqlBtn"),
  toast: document.getElementById("toast"),

  // Inspector
  inspector: document.getElementById("inspector"),
  inspectorEmpty: document.getElementById("inspectorEmpty"),
  howtoStep2Title: document.getElementById("howtoStep2Title"),
  howtoStep2Body: document.getElementById("howtoStep2Body"),
  directoryList: document.getElementById("directoryList"),
  inspectorBody: document.getElementById("inspectorBody"),
  inspCloseBtn: document.getElementById("inspCloseBtn"),
  inspRole: document.getElementById("inspRole"),
  inspGrowthBadge: document.getElementById("inspGrowthBadge"),
  inspName: document.getElementById("inspName"),
  inspRepoLink: document.getElementById("inspRepoLink"),
  inspTagline: document.getElementById("inspTagline"),
  inspDistrictWrap: document.getElementById("inspDistrictWrap"),
  enterDistrictBtn: document.getElementById("enterDistrictBtn"),
  enterDistrictLabel: document.getElementById("enterDistrictLabel"),
  shockToggleBtn: document.getElementById("shockToggleBtn"),
  shockCard: document.getElementById("shockCard"),
  inspKpiHeading: document.getElementById("inspKpiHeading"),
  inspActivityScore: document.getElementById("inspActivityScore"),
  inspWindowNote: document.getElementById("inspWindowNote"),
  kpiGrid: document.getElementById("kpiGrid"),
  sparkTabs: document.getElementById("sparkTabs"),
  sparklineBox: document.getElementById("sparklineBox"),
  inspPhotoBadge: document.getElementById("inspPhotoBadge"),
  semanticPartsBox: document.getElementById("semanticPartsBox"),
  fallbackGenWrap: document.getElementById("fallbackGenWrap"),
  generateLandmarkBtn: document.getElementById("generateLandmarkBtn"),
  inspRoadCount: document.getElementById("inspRoadCount"),
  connectionsList: document.getElementById("connectionsList"),
  tavilyBtn: document.getElementById("tavilyBtn"),
  tavilyOutput: document.getElementById("tavilyOutput"),
  genChartBtn: document.getElementById("genChartBtn"),
  genFlowBtn: document.getElementById("genFlowBtn"),
  level3Output: document.getElementById("level3Output"),

  // Modal
  visualModal: document.getElementById("visualModal"),
  modalBackdrop: document.getElementById("modalBackdrop"),
  modalCloseBtn: document.getElementById("modalCloseBtn"),
  modalTitle: document.getElementById("modalTitle"),
  modalMeta: document.getElementById("modalMeta"),
  modalSvgHost: document.getElementById("modalSvgHost"),
  modalPrompt: document.getElementById("modalPrompt"),
  modalDownloadBtn: document.getElementById("modalDownloadBtn"),
};

// ============================================================================
// Formatting & Utilities
// ============================================================================
function fmtNum(n) {
  const num = Number(n || 0);
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(2)}M`;
  if (num >= 10_000) return `${(num / 1_000).toFixed(1)}k`;
  if (num >= 1_000) return `${(num / 1_000).toFixed(2)}k`;
  return String(num);
}

// ppm of platform-wide activity -> readable percentage of all GitHub activity
function fmtShare(ppm) {
  const pct = Number(ppm || 0) / 1e4;
  if (pct <= 0) return "0%";
  const digits = pct >= 1 ? 2 : pct >= 0.1 ? 3 : pct >= 0.01 ? 4 : 5;
  return `${pct.toFixed(digits)}%`;
}

function windowText() {
  const w = state.sceneData?.scene?.window || {};
  return {
    recent: w.recent || "Feb–Apr 2026",
    prior: w.prior || "Nov 2025–Jan 2026",
    year: w.year || "May 2025–Apr 2026",
    history: w.history || "Jun 2024–Apr 2026",
  };
}

function fmtGrowth(pct) {
  const v = Number(pct || 0);
  return `${v >= 0 ? "+" : ""}${v.toFixed(1)}%`;
}

function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

let toastTimer = null;
function showToast(msg, duration = 2800) {
  el.toast.textContent = msg;
  el.toast.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.toast.classList.add("hidden"), duration);
}

async function apiJson(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error || `HTTP ${res.status}`);
  }
  return data;
}

// ============================================================================
// Scene Entities & Roads Helpers (including Custom Repos)
// ============================================================================
function getAllEntities() {
  const base = state.sceneData?.entities || [];
  const extras = state.customEntities.get(state.sceneId) || [];
  return [...base, ...extras];
}

function getAllRoads() {
  const base = state.sceneData?.roads || [];
  const extras = state.customRoads.get(state.sceneId) || [];
  return [...base, ...extras];
}

function getEntity(repoName) {
  return getAllEntities().find((e) => e.repo_name === repoName) || null;
}

const MONTH_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function fmtMonthIso(iso) {
  if (!iso || iso.length < 7) return String(iso || "");
  const [yr, mo] = iso.slice(0, 7).split("-");
  const mName = MONTH_SHORT[Number(mo) - 1] || mo;
  return `${mName} ${yr}`;
}

function activeMonthIso() {
  if (state.timeIndex <= 0 || state.timeIndex > state.timelineMonths.length) return null;
  return state.timelineMonths[state.timeIndex - 1];
}

// log-scale value used for tower height while time-travelling (share-of-GitHub by default)
function monthLog(row) {
  if (state.timeMetric === "raw") return Math.log10(Math.max(Number(row?.events || 0), 5) + 1);
  return Math.log10(Math.max(Number(row?.share_ppm || 0), 0.5) + 1);
}

function recomputeMonthLogBounds() {
  const logs = [];
  Object.values(state.monthlyTotals).forEach((rows) => {
    if (Array.isArray(rows)) rows.forEach((r) => logs.push(monthLog(r)));
  });
  if (logs.length > 0) {
    const lo = Math.min(...logs);
    const hi = Math.max(...logs);
    state.monthLogBounds = { lo, hi: Math.max(hi, lo + 0.35) };
  }
}

function getRepoMonthRow(repoName, monthIso) {
  if (!monthIso) return null;
  const rows = state.monthlyTotals[repoName] || state.historyCache.get(repoName) || [];
  return rows.find((r) => String(r.month || "").slice(0, 7) === monthIso.slice(0, 7)) || null;
}

// ============================================================================
// Scene Loading & Rendering
// ============================================================================
async function loadScene(sceneId, { preserveSelection = false, refresh = false } = {}) {
  const prevSelected = preserveSelection ? state.selectedRepo : null;
  stopTimePlay();
  state.timeIndex = 0;
  if (!preserveSelection) {
    state.offlineRepos.clear();
  }
  state.sceneId = sceneId;
  el.sceneSubtitle.textContent = "Querying ClickHouse github.events & compiling semantic SVGs…";

  try {
    const data = await apiJson(
      `/api/scene/${encodeURIComponent(sceneId)}?theme=${encodeURIComponent(state.theme)}&refresh=${refresh ? 1 : 0}`
    );
    state.sceneData = data;
    document.documentElement.dataset.metaphor = data.theme.id;

    // Update theme buttons
    document.querySelectorAll("[data-theme-btn]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.themeBtn === data.theme.id);
    });

    // Update world switcher buttons
    const activeWorld = data.scene.id === "database-ecosystem" ? "database-ecosystem" : "ai-ecosystem";
    document.querySelectorAll("[data-world-btn]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.worldBtn === activeWorld);
    });

    // Hydrate 23-month Time-Travel timeline & pre-warm local sparkline cache (0 ms scrub)
    state.monthlyTotals = data.monthly_totals || {};
    state.timelineMonths = data.timeline_months || [];
    const allMonthLogs = [];
    Object.entries(state.monthlyTotals).forEach(([repo, rows]) => {
      if (Array.isArray(rows) && rows.length > 0) {
        state.historyCache.set(repo, rows);
        rows.forEach((r) => {
          allMonthLogs.push(monthLog(r));
        });
      }
    });
    if (allMonthLogs.length > 0) {
      const lo = Math.min(...allMonthLogs);
      const hi = Math.max(...allMonthLogs);
      state.monthLogBounds = { lo, hi: Math.max(hi, lo + 0.35) };
    }
    el.timeSlider.max = String(state.timelineMonths.length);
    el.timeSlider.value = "0";
    el.timeMonthPill.textContent = "12m Summary";
    el.timeResetBtn.classList.add("hidden");

    // If custom repos existed in this scene, keep them aligned to current theme
    if (prevSelected && getEntity(prevSelected)) {
      state.selectedRepo = prevSelected;
    } else {
      state.selectedRepo = null;
    }

    pushSqlQueries(data.queries || [], { updateHeaderPill: true });
    renderScene();
    if (state.selectedRepo) {
      selectEntity(state.selectedRepo, { fetchHistory: false });
    } else {
      renderInspectorEmpty();
    }
    fitViewportToStage();
  } catch (err) {
    console.error(err);
    showToast(`Failed to load scene: ${err.message}`, 4000);
  }
}

function formatSceneHeading(scene, theme) {
  if (scene.id === "database-ecosystem" && theme.id === "medieval") {
    return "Database Realm";
  }
  return `${scene.title} · ${theme.short_name}`;
}

function renderScene() {
  const data = state.sceneData;
  if (!data) return;

  el.sceneTitle.textContent = formatSceneHeading(data.scene, data.theme);
  el.sceneSubtitle.textContent = data.scene.subtitle;

  const entities = getAllEntities();
  const roads = getAllRoads();
  const totalEvents = entities.reduce((acc, e) => acc + Number(e.metrics?.total_events || 0), 0);
  const photoCount = entities.filter((e) => e.landmark?.has_photo).length;

  el.sceneStats.innerHTML = `
    <div class="stat-chip">
      <strong>${fmtNum(totalEvents)}</strong>
      <span>12m GitHub Events</span>
    </div>
    <div class="stat-chip">
      <strong>${roads.length}</strong>
      <span>${escapeHtml(data.theme.road_noun)}s</span>
    </div>
    <div class="stat-chip">
      <strong>${photoCount}/${entities.length}</strong>
      <span>Espresso 3D+SVG</span>
    </div>
  `;

  renderBreadcrumbs();
  renderRoads(entities, roads);
  renderBuildings(entities);
  applyFocusState();
}

function renderBreadcrumbs() {
  const crumbs = [...(state.sceneData?.scene?.breadcrumbs || [])];
  const sel = state.selectedRepo ? getEntity(state.selectedRepo) : null;

  const parts = [];
  crumbs.forEach((c, idx) => {
    const isLast = idx === crumbs.length - 1 && !sel;
    parts.push(
      `<button class="crumb-btn ${isLast ? "active" : ""}" data-crumb-scene="${escapeHtml(c.scene_id)}">${escapeHtml(c.label)}</button>`
    );
    if (idx < crumbs.length - 1 || sel) {
      parts.push(`<span class="crumb-sep">›</span>`);
    }
  });

  if (sel) {
    parts.push(`<span class="crumb-btn active">${escapeHtml(sel.label)}</span>`);
  }

  el.breadcrumbs.innerHTML = parts.join("");
  el.breadcrumbs.querySelectorAll("[data-crumb-scene]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.crumbScene;
      if (target === state.sceneId) {
        deselectEntity();
      } else {
        loadScene(target);
      }
    });
  });
}

function renderRoads(entities, roads) {
  const byRepo = new Map(entities.map((e) => [e.repo_name, e]));
  const ns = "http://www.w3.org/2000/svg";
  el.roadsLayer.innerHTML = "";

  const centerX = 640;
  const centerY = 412;

  roads.forEach((road) => {
    const src = byRepo.get(road.source);
    const dst = byRepo.get(road.target);
    if (!src || !dst) return;

    const x1 = src.position.x;
    const y1 = src.position.y;
    const x2 = dst.position.x;
    const y2 = dst.position.y;

    // Gentle outward curve from stage center for crisp isometric sightlines
    const mx = (x1 + x2) / 2;
    const my = (y1 + y2) / 2;
    const dx = mx - centerX;
    const dy = my - centerY;
    const dist = Math.hypot(dx, dy) || 1;
    const bend = 26;
    const cx = mx + (dx / dist) * bend;
    const cy = my + (dy / dist) * bend;

    const d = `M ${x1} ${y1} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${x2} ${y2}`;
    const strokeW = (2.5 + Number(road.weight || 0.4) * 7.5).toFixed(1);
    const speedS = (2.6 - Number(road.weight || 0.4) * 1.45).toFixed(2);

    // Quadratic midpoint at t=0.5
    const lx = 0.25 * x1 + 0.5 * cx + 0.25 * x2;
    const ly = 0.25 * y1 + 0.5 * cy + 0.25 * y2;

    const g = document.createElementNS(ns, "g");
    g.setAttribute("class", "road-group");
    g.dataset.source = road.source;
    g.dataset.target = road.target;
    g.style.setProperty("--road-speed", `${speedS}s`);

    const basePath = document.createElementNS(ns, "path");
    basePath.setAttribute("class", "road-base");
    basePath.setAttribute("d", d);
    basePath.setAttribute("stroke-width", strokeW);

    const flowPath = document.createElementNS(ns, "path");
    flowPath.setAttribute("class", "road-flow");
    flowPath.setAttribute("d", d);
    flowPath.setAttribute("stroke-width", Math.max(1.8, Number(strokeW) * 0.42).toFixed(1));

    const badgeG = document.createElementNS(ns, "g");
    badgeG.setAttribute("class", "road-badge");
    badgeG.setAttribute("transform", `translate(${lx.toFixed(1)}, ${ly.toFixed(1)})`);

    const rect = document.createElementNS(ns, "rect");
    rect.setAttribute("x", "-20");
    rect.setAttribute("y", "-10");
    rect.setAttribute("width", "40");
    rect.setAttribute("height", "20");
    rect.setAttribute("rx", "10");
    rect.setAttribute("fill", "var(--road-badge-bg)");
    rect.setAttribute("stroke", "var(--road-badge-border)");
    rect.setAttribute("stroke-width", "1");

    const txt = document.createElementNS(ns, "text");
    txt.setAttribute("x", "0");
    txt.setAttribute("y", "3.5");
    txt.setAttribute("text-anchor", "middle");
    txt.setAttribute("font-size", "10");
    txt.setAttribute("font-weight", "700");
    txt.setAttribute("fill", "var(--road-badge-text)");
    txt.textContent = String(road.shared_contributors);

    badgeG.appendChild(rect);
    badgeG.appendChild(txt);
    g.appendChild(basePath);
    g.appendChild(flowPath);
    g.appendChild(badgeG);

    g.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const targetRepo = state.selectedRepo === road.source ? road.target : road.source;
      selectEntity(targetRepo);
    });

    el.roadsLayer.appendChild(g);
  });
}

function renderBuildings(entities) {
  el.buildingsLayer.innerHTML = "";
  el.labelsLayer.innerHTML = "";
  // Painter's order: sort back-to-front by Y
  const ordered = [...entities].sort((a, b) => a.position.y - b.position.y);

  ordered.forEach((ent, zIdx) => {
    const node = document.createElement("div");
    node.className = `building-node ${ent.landmark?.has_photo ? "" : "no-photo"}`;
    node.dataset.repo = ent.repo_name;
    node.dataset.growthTier = ent.visual?.growth_tier || "steady";
    node.style.setProperty("--x", `${ent.position.x}px`);
    node.style.setProperty("--y", `${ent.position.y}px`);
    node.style.setProperty("--scale", String(ent.visual?.height_scale || 1));
    node.style.setProperty("--pulse-dur", `${ent.visual?.pulse_duration_s || 2.2}s`);
    node.style.zIndex = String(10 + zIdx);

    const photoHtml = ent.landmark?.png_url
      ? `<div class="layer-photo"><img src="${escapeHtml(ent.landmark.png_url)}" alt="${escapeHtml(ent.label)}" draggable="false" /></div>`
      : "";

    const portalBadge = ent.child_scene
      ? `<span class="bl-portal" title="Double-click to enter neighborhood">District ↘</span>`
      : "";

    node.innerHTML = `
      <div class="building-hit">
        <div class="pedestal-ring"></div>
        <div class="landmark-stack">
          ${photoHtml}
          <div class="layer-vector">${ent.landmark?.svg || ""}</div>
        </div>
      </div>
    `;

    // Render nameplate into dedicated top overlay layer so neighboring towers can NEVER occlude labels
    const labelEl = document.createElement("div");
    labelEl.className = "building-label";
    labelEl.dataset.repo = ent.repo_name;
    labelEl.style.setProperty("--x", `${ent.position.x}px`);
    labelEl.style.setProperty("--y", `${ent.position.y}px`);
    const rankNum = ent.visual?.rank ?? (zIdx + 1);
    labelEl.innerHTML = `
      <span class="bl-rank">#${rankNum}</span>
      <span class="bl-name">${escapeHtml(ent.label)}</span>
      <span class="bl-metric">${fmtNum(ent.metrics?.total_events)}</span>
      <span class="bl-mom-slot"></span>
      ${portalBadge}
      <span class="bl-shock-slot"></span>
    `;

    const onEnter = () => {
      state.hoveredRepo = ent.repo_name;
      applyFocusState();
    };
    const onLeave = () => {
      if (state.hoveredRepo === ent.repo_name) {
        state.hoveredRepo = null;
        applyFocusState();
      }
    };
    const onClick = (ev) => {
      ev.stopPropagation();
      selectEntity(ent.repo_name);
    };
    const onDblClick = (ev) => {
      ev.stopPropagation();
      if (ent.child_scene) {
        loadScene(ent.child_scene);
      }
    };

    [node, labelEl].forEach((target) => {
      target.addEventListener("mouseenter", onEnter);
      target.addEventListener("mouseleave", onLeave);
      target.addEventListener("click", onClick);
      target.addEventListener("dblclick", onDblClick);
    });

    el.buildingsLayer.appendChild(node);
    el.labelsLayer.appendChild(labelEl);
  });
}

function computeShockNetwork() {
  const entities = getAllEntities();
  const roads = getAllRoads();
  const offline = state.offlineRepos;
  const impactedMap = new Map(); // repo -> { devs: number, sources: string[] }
  let totalImpactedDevs = 0;

  if (offline.size > 0) {
    roads.forEach((r) => {
      const srcOff = offline.has(r.source);
      const dstOff = offline.has(r.target);
      if (srcOff && !dstOff) {
        const cur = impactedMap.get(r.target) || { devs: 0, sources: [] };
        cur.devs += Number(r.shared_contributors || 0);
        if (!cur.sources.includes(r.source)) cur.sources.push(r.source);
        impactedMap.set(r.target, cur);
        totalImpactedDevs += Number(r.shared_contributors || 0);
      } else if (dstOff && !srcOff) {
        const cur = impactedMap.get(r.source) || { devs: 0, sources: [] };
        cur.devs += Number(r.shared_contributors || 0);
        if (!cur.sources.includes(r.target)) cur.sources.push(r.target);
        impactedMap.set(r.source, cur);
        totalImpactedDevs += Number(r.shared_contributors || 0);
      }
    });
  }

  const totalSceneEvents = entities.reduce((acc, e) => acc + Number(e.metrics?.total_events || 0), 0);
  const offlineEvents = entities
    .filter((e) => offline.has(e.repo_name))
    .reduce((acc, e) => acc + Number(e.metrics?.total_events || 0), 0);
  const pctOffline = totalSceneEvents > 0 ? (offlineEvents / totalSceneEvents) * 100 : 0;

  return { impactedMap, totalImpactedDevs, pctOffline, offlineEvents, totalSceneEvents };
}

function applyFocusState() {
  const focusRepo = state.hoveredRepo || state.selectedRepo;
  const roads = getAllRoads();
  const connected = new Set();

  if (focusRepo) {
    connected.add(focusRepo);
    roads.forEach((r) => {
      if (r.source === focusRepo) connected.add(r.target);
      if (r.target === focusRepo) connected.add(r.source);
    });
  }

  const { impactedMap, totalImpactedDevs, pctOffline } = computeShockNetwork();
  const hasShock = state.offlineRepos.size > 0;

  el.cityStage.classList.toggle("has-focus", Boolean(focusRepo));

  el.buildingsLayer.querySelectorAll(".building-node").forEach((node) => {
    const repo = node.dataset.repo;
    const isOff = state.offlineRepos.has(repo);
    const isImp = !isOff && impactedMap.has(repo);
    node.classList.toggle("is-selected", repo === state.selectedRepo);
    node.classList.toggle("is-neighbor", Boolean(focusRepo && repo !== focusRepo && connected.has(repo)));
    node.classList.toggle("is-dimmed", Boolean(focusRepo && !connected.has(repo) && !isOff && !isImp));
    node.classList.toggle("is-offline", isOff);
    node.classList.toggle("is-impacted", isImp);
  });

  el.labelsLayer.querySelectorAll(".building-label").forEach((lbl) => {
    const repo = lbl.dataset.repo;
    const isOff = state.offlineRepos.has(repo);
    const imp = !isOff ? impactedMap.get(repo) : null;
    lbl.classList.toggle("is-selected", repo === state.selectedRepo);
    lbl.classList.toggle("is-neighbor", Boolean(focusRepo && repo !== focusRepo && connected.has(repo)));
    lbl.classList.toggle("is-dimmed", Boolean(focusRepo && !connected.has(repo) && !isOff && !imp));
    lbl.classList.toggle("is-offline", isOff);
    lbl.classList.toggle("is-impacted", Boolean(imp));

    const slot = lbl.querySelector(".bl-shock-slot");
    if (slot) {
      if (isOff) {
        slot.innerHTML = `<span class="bl-offline-pill">⚡ OFFLINE</span>`;
      } else if (imp) {
        slot.innerHTML = `<span class="bl-impact-pill" title="Shared contributors disrupted">⚠ ${imp.devs} devs</span>`;
      } else {
        slot.innerHTML = "";
      }
    }
  });

  el.roadsLayer.querySelectorAll(".road-group").forEach((rg) => {
    const isShockRoad = state.offlineRepos.has(rg.dataset.source) || state.offlineRepos.has(rg.dataset.target);
    const isConnected = Boolean(focusRepo && (rg.dataset.source === focusRepo || rg.dataset.target === focusRepo));
    rg.classList.toggle("road-shock", isShockRoad);
    rg.classList.toggle("road-active", isConnected && !isShockRoad);
    rg.classList.toggle("road-dim", Boolean(focusRepo && !isConnected && !isShockRoad));
  });

  // Update floating Shock Alert Banner (accurate share copy, never overlaps spire)
  if (hasShock) {
    const names = [...state.offlineRepos].map((r) => getEntity(r)?.label || r).join(", ");
    el.shockBannerText.textContent = `⚡ SHOCK ACTIVE · ${names} OFFLINE · ${pctOffline.toFixed(1)}% share of scene activity · ${totalImpactedDevs.toLocaleString()} shared devs disrupted`;
    el.shockBanner.classList.remove("hidden");
  } else {
    el.shockBanner.classList.add("hidden");
  }
}

function renderShockInspector(ent) {
  const isOff = state.offlineRepos.has(ent.repo_name);
  el.shockToggleBtn.textContent = isOff ? "✓ Restore Online" : "⚡ Simulate Outage";
  el.shockToggleBtn.classList.toggle("is-restore", isOff);

  const entities = getAllEntities();
  const roads = getAllRoads();
  const totalSceneEvents = entities.reduce((acc, e) => acc + Number(e.metrics?.total_events || 0), 0);

  if (isOff) {
    const repoEvents = Number(ent.metrics?.total_events || 0);
    const pctOffline = totalSceneEvents > 0 ? (repoEvents / totalSceneEvents) * 100 : 0;
    const neighbors = roads
      .filter((r) => r.source === ent.repo_name || r.target === ent.repo_name)
      .map((r) => {
        const other = r.source === ent.repo_name ? r.target : r.source;
        return {
          repo: other,
          label: getEntity(other)?.label || other,
          devs: Number(r.shared_contributors || 0),
        };
      })
      .sort((a, b) => b.devs - a.devs);
    const totalDevs = neighbors.reduce((acc, n) => acc + n.devs, 0);

    el.shockCard.innerHTML = `
      <div class="shock-card-header">
        <span>⚡ Shock Blast Radius</span>
        <span>OFFLINE</span>
      </div>
      <div class="shock-kpis">
        <div class="shock-kpi">
          <strong>${pctOffline.toFixed(1)}%</strong>
          <span>Share of scene activity</span>
        </div>
        <div class="shock-kpi">
          <strong>${totalDevs.toLocaleString()}</strong>
          <span>Shared devs impacted</span>
        </div>
      </div>
      <div class="shock-neighbors">
        ${neighbors
          .slice(0, 5)
          .map(
            (n) => `
            <button class="shock-neighbor-row" data-shock-jump="${escapeHtml(n.repo)}">
              <span>⚠ ${escapeHtml(n.label)}</span>
              <span>${n.devs} shared devs</span>
            </button>
          `
          )
          .join("")}
      </div>
      <button id="shockCardRestoreBtn" class="btn-shock is-restore btn-block">✓ Restore ${escapeHtml(ent.label)} Online</button>
    `;
    el.shockCard.classList.remove("hidden");
    el.shockCard.querySelectorAll("[data-shock-jump]").forEach((btn) => {
      btn.addEventListener("click", () => selectEntity(btn.dataset.shockJump));
    });
    el.shockCard.querySelector("#shockCardRestoreBtn")?.addEventListener("click", () => toggleRepoOutage(ent.repo_name));
    return;
  }

  // Check if this online building is directly impacted by an offline neighbor
  const { impactedMap } = computeShockNetwork();
  const imp = impactedMap.get(ent.repo_name);
  if (imp) {
    const srcLabels = imp.sources.map((r) => getEntity(r)?.label || r).join(", ");
    el.shockCard.innerHTML = `
      <div class="shock-card-header">
        <span>⚠ Upstream Shock Impact</span>
        <span>${imp.devs} devs disrupted</span>
      </div>
      <div class="muted" style="font-size:12px;">
        Directly linked via ClickHouse shared contributors to offline tower: <strong>${escapeHtml(srcLabels)}</strong>.
      </div>
      <div class="shock-neighbors">
        ${imp.sources
          .map(
            (r) => `
            <button class="shock-neighbor-row" data-shock-jump="${escapeHtml(r)}">
              <span>⚡ Inspect ${escapeHtml(getEntity(r)?.label || r)}</span>
              <span>OFFLINE</span>
            </button>
          `
          )
          .join("")}
      </div>
    `;
    el.shockCard.classList.remove("hidden");
    el.shockCard.querySelectorAll("[data-shock-jump]").forEach((btn) => {
      btn.addEventListener("click", () => selectEntity(btn.dataset.shockJump));
    });
  } else {
    el.shockCard.classList.add("hidden");
    el.shockCard.innerHTML = "";
  }
}

function toggleRepoOutage(repoName) {
  const ent = getEntity(repoName);
  if (!ent) return;
  if (state.offlineRepos.has(repoName)) {
    state.offlineRepos.delete(repoName);
    showToast(`✓ Restored ${ent.label} back online`);
  } else {
    state.offlineRepos.add(repoName);
    showToast(`⚡ Simulated outage on ${ent.label} — inspecting ClickHouse blast radius`);
  }
  applyFocusState();
  if (state.selectedRepo) {
    const sel = getEntity(state.selectedRepo);
    if (sel) renderShockInspector(sel);
  }
}

el.shockToggleBtn.addEventListener("click", () => {
  if (state.selectedRepo) toggleRepoOutage(state.selectedRepo);
});

el.shockRestoreAllBtn.addEventListener("click", () => {
  state.offlineRepos.clear();
  applyFocusState();
  if (state.selectedRepo) {
    const sel = getEntity(state.selectedRepo);
    if (sel) renderShockInspector(sel);
  }
  showToast("✓ All towers restored online");
});

// ============================================================================
// Inspector Drawer
// ============================================================================
function renderInspectorEmpty() {
  el.inspectorEmpty.classList.remove("hidden");
  el.inspectorBody.classList.add("hidden");

  // Context-aware Step 2 copy for Database Kingdom vs AI Ecosystem
  if (el.howtoStep2Title && el.howtoStep2Body) {
    if (state.sceneId === "database-ecosystem") {
      el.howtoStep2Title.textContent = "Inspect, simulate & time-travel";
      el.howtoStep2Body.textContent =
        "Click any database tower to inspect telemetry, simulate an outage, or scrub 23 months of history.";
    } else {
      el.howtoStep2Title.textContent = "Dive deeper (Level 2 → 3)";
      el.howtoStep2Body.textContent =
        "Enter Hugging Face or Inference Stack neighborhoods, or generate Espresso charts.";
    }
  }

  const entities = [...getAllEntities()].sort(
    (a, b) => Number(b.metrics?.total_events || 0) - Number(a.metrics?.total_events || 0)
  );
  el.directoryList.innerHTML = entities
    .map(
      (ent) => `
      <button class="dir-row" data-dir-repo="${escapeHtml(ent.repo_name)}">
        <div>
          <div class="dir-row-title">${escapeHtml(ent.label)} ${ent.child_scene ? "↘" : ""}</div>
          <div class="dir-row-sub">${escapeHtml(ent.repo_name)} · ${escapeHtml(ent.role)}</div>
        </div>
        <div class="dir-row-val">${fmtNum(ent.metrics?.total_events)}</div>
      </button>
    `
    )
    .join("");

  el.directoryList.querySelectorAll("[data-dir-repo]").forEach((btn) => {
    btn.addEventListener("click", () => selectEntity(btn.dataset.dirRepo));
  });
}

function deselectEntity() {
  state.selectedRepo = null;
  renderBreadcrumbs();
  applyFocusState();
  renderInspectorEmpty();
}

async function selectEntity(repoName, { fetchHistory = true } = {}) {
  const ent = getEntity(repoName);
  if (!ent) return;
  state.selectedRepo = repoName;

  if (state.inspectorCollapsed) {
    setInspectorCollapsed(false);
  }

  el.inspectorEmpty.classList.add("hidden");
  el.inspectorBody.classList.remove("hidden");
  renderBreadcrumbs();
  applyFocusState();

  // Header
  const win = windowText();
  const vis = ent.visual || {};
  const windowLabel = `${win.recent} vs ${win.prior} · share of all GitHub activity (stars, PRs, issues, forks, releases)`;
  el.inspRole.textContent = ent.role || "Repository";
  el.inspGrowthBadge.textContent = `${fmtGrowth(vis.growth_pct)} share vs GitHub`;
  el.inspGrowthBadge.title =
    `${windowLabel}. Raw event count change: ${fmtGrowth(vis.raw_growth_pct)}; ` +
    `all of GitHub in this dataset: ${fmtGrowth(vis.platform_growth_pct)}.`;
  el.inspGrowthBadge.className = `growth-badge ${ent.visual?.growth_tier || "steady"}`;
  if (el.inspWindowNote) {
    el.inspWindowNote.textContent =
      `${win.recent} vs ${win.prior}: share of GitHub activity ${fmtGrowth(vis.growth_pct)}. ` +
      `Raw events ${fmtGrowth(vis.raw_growth_pct)}, but the ClickHouse copy of all GitHub shrank ${fmtGrowth(vis.platform_growth_pct)} ` +
      `over the same months, so raw counts understate repos.`;
  }
  el.inspName.textContent = ent.label;
  el.inspRepoLink.textContent = `${ent.repo_name} ↗`;
  el.inspRepoLink.href = `https://github.com/${ent.repo_name}`;
  el.inspTagline.textContent = ent.tagline || "";

  if (ent.child_scene) {
    el.inspDistrictWrap.classList.remove("hidden");
    el.enterDistrictLabel.textContent = ent.child_label || "Neighborhood";
    el.enterDistrictBtn.onclick = () => loadScene(ent.child_scene);
  } else {
    el.inspDistrictWrap.classList.add("hidden");
  }

  // Butterfly / Shock outage button + blast radius card
  renderShockInspector(ent);

  // KPI Grid (clearly badged when Time-Travel is scrubbed to a single month)
  const m = ent.metrics || {};
  el.inspActivityScore.textContent = `Rank #${ent.visual?.rank ?? 1} · ${ent.visual?.share_pct ?? 0}% of scene`;
  syncKpiTimeframeState();
  const kpis = [
    ["Total Events", fmtNum(m.total_events)],
    ["Stars", fmtNum(m.stars)],
    ["Pull Requests", fmtNum(m.prs)],
    ["Pushes", fmtNum(m.pushes)],
    ["Issues", fmtNum(m.issues)],
    ["Contributors", fmtNum(m.unique_actors)],
    ["Share of GitHub", fmtShare(m.share_ppm)],
    ["Share growth", fmtGrowth(vis.growth_pct)],
    ["Raw growth", fmtGrowth(vis.raw_growth_pct)],
  ];
  el.kpiGrid.innerHTML = kpis
    .map(
      ([lbl, val]) => `
      <div class="kpi-card">
        <div class="kpi-val">${escapeHtml(val)}</div>
        <div class="kpi-lbl">${escapeHtml(lbl)}</div>
      </div>
    `
    )
    .join("");

  // Semantic SVG Parts Breakdown
  renderSemanticBreakdown(ent);

  // Connected Roads
  renderConnections(ent);

  // Tavily state
  const cachedTavily = state.tavilyCache.get(repoName);
  if (cachedTavily) {
    renderTavilyOutput(cachedTavily);
  } else {
    el.tavilyOutput.classList.add("hidden");
    el.tavilyOutput.innerHTML = "";
  }

  // Level 3 state
  const cachedChart = state.level3Cache.get(`${repoName}:chart`) || state.level3Cache.get(`${repoName}:flowchart`);
  if (cachedChart) {
    renderLevel3Output(cachedChart);
  } else {
    el.level3Output.classList.add("hidden");
    el.level3Output.innerHTML = "";
  }

  // Monthly history sparkline
  if (state.historyCache.has(repoName)) {
    renderSparkline(state.historyCache.get(repoName));
  } else if (fetchHistory) {
    el.sparklineBox.innerHTML = `<div class="loading-inline">Querying ClickHouse monthly history…</div>`;
    try {
      const res = await apiJson(`/api/entity/${repoName}/history`);
      state.historyCache.set(repoName, res.history || []);
      if (res.query) pushSqlQueries([res.query]);
      if (state.selectedRepo === repoName) {
        renderSparkline(res.history || []);
      }
    } catch (err) {
      el.sparklineBox.innerHTML = `<div class="loading-inline">Could not load history: ${escapeHtml(err.message)}</div>`;
    }
  }
}

function renderSemanticBreakdown(ent) {
  const lm = ent.landmark || {};
  const sem = lm.semantic || {};
  const partCounts = sem.part_counts || {};
  const entries = Object.entries(partCounts).slice(0, 10);

  el.inspPhotoBadge.textContent = lm.has_photo ? "Espresso SVG + 3D PNG" : "Procedural SVG Fallback";
  el.fallbackGenWrap.classList.toggle("hidden", !lm.is_fallback);

  if (entries.length === 0) {
    el.semanticPartsBox.innerHTML = `<span class="muted">No semantic part comments detected.</span>`;
    return;
  }

  // Map part names to role dots by checking DOM inside this building
  const buildingEl = el.buildingsLayer.querySelector(`.building-node[data-repo="${CSS.escape(ent.repo_name)}"]`);
  el.semanticPartsBox.innerHTML = entries
    .map(([part, count]) => {
      let role = "detail";
      if (buildingEl) {
        const match = buildingEl.querySelector(`[data-semantic-part="${CSS.escape(part)}"]`);
        if (match) role = match.dataset.semanticRole || "detail";
      }
      return `
        <button class="sem-chip" data-flash-part="${escapeHtml(part)}" title="Click to flash '${escapeHtml(part)}' vectors on the building">
          <span class="sem-dot sem-dot-${escapeHtml(role)}"></span>
          <span>${escapeHtml(part)}</span>
          <strong>${count}</strong>
        </button>
      `;
    })
    .join("");

  el.semanticPartsBox.querySelectorAll("[data-flash-part]").forEach((btn) => {
    btn.addEventListener("click", () => flashSemanticPart(ent.repo_name, btn.dataset.flashPart));
  });
}

let flashTimer = null;
function flashSemanticPart(repoName, partName) {
  const node = el.buildingsLayer.querySelector(`.building-node[data-repo="${CSS.escape(repoName)}"]`);
  if (!node) return;

  // Clear any prior spotlight cleanly
  el.buildingsLayer.querySelectorAll(".building-node.is-part-flashing").forEach((n) => n.classList.remove("is-part-flashing"));
  el.buildingsLayer.querySelectorAll(".dw-flash").forEach((t) => t.classList.remove("dw-flash"));
  clearTimeout(flashTimer);

  const targets = node.querySelectorAll(`[data-semantic-part="${CSS.escape(partName)}"]`);
  node.classList.add("is-part-flashing");
  targets.forEach((t) => {
    void t.offsetWidth;
    t.classList.add("dw-flash");
  });

  flashTimer = setTimeout(() => {
    node.classList.remove("is-part-flashing");
    targets.forEach((t) => t.classList.remove("dw-flash"));
  }, 2400);

  showToast(`Spotlighted ${targets.length} "${partName}" vector ${targets.length === 1 ? "part" : "parts"}`);
}

function renderConnections(ent) {
  const roads = getAllRoads()
    .filter((r) => r.source === ent.repo_name || r.target === ent.repo_name)
    .sort((a, b) => Number(b.shared_contributors) - Number(a.shared_contributors));

  el.inspRoadCount.textContent = `${roads.length} ${roads.length === 1 ? "road" : "roads"}`;
  if (roads.length === 0) {
    el.connectionsList.innerHTML = `<div class="muted">No shared-contributor roads in this view.</div>`;
    return;
  }

  el.connectionsList.innerHTML = roads
    .map((r) => {
      const otherRepo = r.source === ent.repo_name ? r.target : r.source;
      const otherEnt = getEntity(otherRepo);
      const otherName = otherEnt ? otherEnt.label : otherRepo;
      const actors = (r.top_actors || []).map((a) => `@${a}`).join(", ");
      return `
        <div class="conn-item" data-jump-repo="${escapeHtml(otherRepo)}">
          <div class="conn-top">
            <span>↔ ${escapeHtml(otherName)}</span>
            <span class="conn-count">${r.shared_contributors} shared</span>
          </div>
          ${actors ? `<div class="conn-actors">${escapeHtml(actors)}</div>` : ""}
        </div>
      `;
    })
    .join("");

  el.connectionsList.querySelectorAll("[data-jump-repo]").forEach((item) => {
    item.addEventListener("click", () => selectEntity(item.dataset.jumpRepo));
  });
}

function renderSparkline(history) {
  if (!history || history.length === 0) {
    el.sparklineBox.innerHTML = `<div class="loading-inline">No monthly history rows available.</div>`;
    return;
  }
  const metric = state.sparkMetric;
  const vals = history.map((d) => Number(d[metric] || 0));
  const maxVal = Math.max(...vals, 1);
  const minVal = Math.min(...vals, 0);
  const w = 330;
  const h = 88;
  const padX = 6;
  const padY = 10;

  const pts = history.map((d, i) => {
    const x = padX + (i / Math.max(history.length - 1, 1)) * (w - padX * 2);
    const y = h - padY - ((Number(d[metric] || 0) - minVal) / Math.max(maxVal - minVal, 1)) * (h - padY * 2);
    return { x, y, month: d.month.slice(0, 7), val: Number(d[metric] || 0) };
  });

  const lineD = pts.map((p, i) => `${i === 0 ? "M" : "L"} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(" ");
  const areaD = `${lineD} L ${pts[pts.length - 1].x.toFixed(1)} ${h - 2} L ${pts[0].x.toFixed(1)} ${h - 2} Z`;

  const latest = pts[pts.length - 1];
  const scrubbedIso = activeMonthIso();
  const activePt = scrubbedIso
    ? pts.find((p) => p.month === scrubbedIso.slice(0, 7)) || latest
    : latest;
  const cursorLineSvg = scrubbedIso
    ? `<line x1="${activePt.x.toFixed(1)}" y1="4" x2="${activePt.x.toFixed(1)}" y2="${h - 2}" stroke="var(--accent)" stroke-width="1.4" stroke-dasharray="3 3" opacity="0.85" />`
    : "";

  el.sparklineBox.innerHTML = `
    <div class="spark-meta-row">
      <span id="sparkHoverMonth">${scrubbedIso ? `Time-Travel: ${escapeHtml(fmtMonthIso(scrubbedIso))}` : `${escapeHtml(pts[0].month)} → ${escapeHtml(latest.month)}`}</span>
      <strong id="sparkHoverVal">${scrubbedIso ? fmtNum(activePt.val) : `Latest: ${fmtNum(latest.val)}`} ${escapeHtml(metric === "share_ppm" ? "ppm of GitHub" : metric)}</strong>
    </div>
    <svg class="spark-svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
      <defs>
        <linearGradient id="sparkAreaGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="var(--accent)" stop-opacity="0.34" />
          <stop offset="100%" stop-color="var(--accent)" stop-opacity="0.02" />
        </linearGradient>
      </defs>
      <path d="${areaD}" fill="url(#sparkAreaGrad)" />
      <path d="${lineD}" fill="none" stroke="var(--accent)" stroke-width="2.2" stroke-linejoin="round" />
      ${cursorLineSvg}
      <circle id="sparkDot" cx="${activePt.x.toFixed(1)}" cy="${activePt.y.toFixed(1)}" r="${scrubbedIso ? "5" : "4"}" fill="var(--accent)" stroke="#ffffff" stroke-width="1.5" />
    </svg>
  `;

  const svg = el.sparklineBox.querySelector(".spark-svg");
  const dot = el.sparklineBox.querySelector("#sparkDot");
  const mLbl = el.sparklineBox.querySelector("#sparkHoverMonth");
  const vLbl = el.sparklineBox.querySelector("#sparkHoverVal");

  svg.addEventListener("mousemove", (ev) => {
    const rect = svg.getBoundingClientRect();
    const relX = ((ev.clientX - rect.left) / Math.max(rect.width, 1)) * w;
    let best = pts[0];
    let bestDist = Infinity;
    for (const p of pts) {
      const d = Math.abs(p.x - relX);
      if (d < bestDist) {
        bestDist = d;
        best = p;
      }
    }
    dot.setAttribute("cx", best.x.toFixed(1));
    dot.setAttribute("cy", best.y.toFixed(1));
    mLbl.textContent = best.month;
    vLbl.textContent = `${best.val.toLocaleString()} ${metric}`;
  });
}

// ============================================================================
// Tavily & Level-3 Espresso Actions
// ============================================================================
function renderTavilyOutput(res) {
  const bullets = Array.isArray(res.bullets) && res.bullets.length > 0
    ? res.bullets
    : res.answer
      ? [res.answer]
      : [];
  const bulletsHtml = bullets.map((b) => `<li>${escapeHtml(b)}</li>`).join("");
  const spanLabel =
    res.peak_month && res.latest_month && res.peak_month !== res.latest_month
      ? `${res.peak_month} – ${res.latest_month}`
      : res.peak_month || res.latest_month || "2025 – 2026";
  const anchorHtml = `<div class="tavily-anchor">Notable releases &amp; ecosystem context (${escapeHtml(spanLabel)})</div>`;
  const sources = (res.results || [])
    .map(
      (r) =>
        `<a class="tavily-source" href="${escapeHtml(r.url)}" target="_blank" rel="noopener">↗ ${escapeHtml(r.title || r.url)}</a>`
    )
    .join("");
  el.tavilyOutput.innerHTML = `
    ${anchorHtml}
    <ul class="tavily-bullets">${bulletsHtml}</ul>
    <div class="tavily-sources">${sources}</div>
  `;
  el.tavilyOutput.classList.remove("hidden");
}

el.tavilyBtn.addEventListener("click", async () => {
  const ent = getEntity(state.selectedRepo);
  if (!ent) return;
  el.tavilyBtn.disabled = true;
  el.tavilyBtn.textContent = "Fetching web context…";
  try {
    const hist = state.historyCache.get(ent.repo_name) || [];
    const recentHist = hist.slice(-12);
    let peakMonth = null;
    let latestMonth = null;
    if (recentHist.length > 0) {
      const peakRow = recentHist.reduce((best, r) => (Number(r.events || 0) > Number(best.events || 0) ? r : best), recentHist[0]);
      peakMonth = String(peakRow.month || "").slice(0, 7) || null;
      latestMonth = String(recentHist[recentHist.length - 1].month || "").slice(0, 7) || null;
    }

    const res = await apiJson("/api/tavily/explain", {
      method: "POST",
      body: JSON.stringify({
        repo_name: ent.repo_name,
      }),
    });
    state.tavilyCache.set(ent.repo_name, res);
    if (state.selectedRepo === ent.repo_name) renderTavilyOutput(res);
  } catch (err) {
    showToast(`Tavily error: ${err.message}`, 3500);
  } finally {
    el.tavilyBtn.disabled = false;
    el.tavilyBtn.textContent = "Context from the Web (Tavily)";
  }
});

function formatEspressoBadge(res) {
  const sec = (Number(res.latency_ms || 0) / 1000).toFixed(1);
  if (res.source === "espresso-cache") {
    return `Cached SVG (orig. gen: ${sec}s)`;
  }
  if (res.source === "espresso-live") {
    return `Live Espresso (${sec}s)`;
  }
  return "Fallback SVG";
}

function renderLevel3Output(res) {
  const title = res.visual_type === "flowchart" ? "Ecosystem Flowchart" : "ClickHouse Trend Chart";
  const badge = formatEspressoBadge(res);
  el.level3Output.innerHTML = `
    <div class="level3-toolbar">
      <span><strong>${escapeHtml(title)}</strong> · ${escapeHtml(badge)}</span>
      <button id="expandLevel3Btn" class="chip-xs">Expand ⤢</button>
    </div>
    <div class="level3-svg-host">${res.svg}</div>
  `;
  el.level3Output.classList.remove("hidden");
  el.level3Output.querySelector("#expandLevel3Btn").addEventListener("click", () => openVisualModal(res, title));
}

async function triggerLevel3(visualType) {
  const ent = getEntity(state.selectedRepo);
  if (!ent) return;
  const btn = visualType === "flowchart" ? el.genFlowBtn : el.genChartBtn;
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Generating SVG…";
  try {
    const res = await apiJson("/api/espresso/visual", {
      method: "POST",
      body: JSON.stringify({
        repo_name: ent.repo_name,
        visual_type: visualType,
        scene_id: state.sceneId,
      }),
    });
    state.level3Cache.set(`${ent.repo_name}:${visualType}`, res);
    if (state.selectedRepo === ent.repo_name) {
      renderLevel3Output(res);
    }
    showToast(`Rendered Espresso ${visualType} (${res.source})`);
  } catch (err) {
    showToast(`Espresso error: ${err.message}`, 4000);
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
}

el.genChartBtn.addEventListener("click", () => triggerLevel3("chart"));
el.genFlowBtn.addEventListener("click", () => triggerLevel3("flowchart"));

el.generateLandmarkBtn.addEventListener("click", async () => {
  const ent = getEntity(state.selectedRepo);
  if (!ent) return;
  el.generateLandmarkBtn.disabled = true;
  el.generateLandmarkBtn.textContent = "Generating via F13 Espresso (~15s)…";
  try {
    await apiJson("/api/espresso/landmark", {
      method: "POST",
      body: JSON.stringify({
        theme: state.theme,
        slot: ent.landmark_slot,
        landmark_id: ent.landmark?.landmark_id || null,
      }),
    });
    showToast(`Generated Espresso 3D + SVG landmark for ${ent.label}!`);
    await loadScene(state.sceneId, { preserveSelection: true });
  } catch (err) {
    showToast(`Landmark generation failed: ${err.message}`, 4000);
  } finally {
    el.generateLandmarkBtn.disabled = false;
    el.generateLandmarkBtn.textContent = "Generate 3D + Vector Landmark with Espresso";
  }
});

// ============================================================================
// Modal Helpers
// ============================================================================
function openVisualModal(res, title) {
  state.currentModalVisual = res;
  el.modalTitle.textContent = `${res.repo_name} — ${title}`;
  el.modalMeta.textContent = `${formatEspressoBadge(res)} · Text elements: ${res.semantic?.text_count ?? 0}`;
  el.modalSvgHost.innerHTML = res.svg;
  el.modalPrompt.textContent = res.prompt || "";
  el.visualModal.classList.remove("hidden");
}

function closeVisualModal() {
  el.visualModal.classList.add("hidden");
}

el.modalCloseBtn.addEventListener("click", closeVisualModal);
el.modalBackdrop.addEventListener("click", closeVisualModal);
el.modalDownloadBtn.addEventListener("click", () => {
  if (!state.currentModalVisual) return;
  const blob = new Blob([state.currentModalVisual.svg], { type: "image/svg+xml;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${state.currentModalVisual.repo_name.replace("/", "_")}_${state.currentModalVisual.visual_type}.svg`;
  a.click();
  URL.revokeObjectURL(url);
});

// ============================================================================
// Custom Repo Live Injection
// ============================================================================
el.customRepoForm.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const raw = el.customRepoInput.value.trim();
  if (!raw) return;

  el.customRepoBtn.disabled = true;
  el.customRepoBtn.textContent = "…";
  try {
    const existing = getAllEntities().map((e) => e.repo_name);
    const extras = state.customEntities.get(state.sceneId) || [];
    const slotIndex = 6 + (extras.length % 3);

    const res = await apiJson("/api/entity/custom", {
      method: "POST",
      body: JSON.stringify({
        repo_name: raw,
        scene_id: state.sceneId,
        theme: state.theme,
        existing_repos: existing,
        slot_index: slotIndex,
      }),
    });

    if (!getEntity(res.entity.repo_name)) {
      state.customEntities.set(state.sceneId, [...extras, res.entity]);
      const prevRoads = state.customRoads.get(state.sceneId) || [];
      state.customRoads.set(state.sceneId, [...prevRoads, ...(res.roads || [])]);
    }
    pushSqlQueries(res.queries || []);
    el.customRepoInput.value = "";
    renderScene();
    selectEntity(res.entity.repo_name);
    showToast(`Added ${res.entity.repo_name} (${fmtNum(res.entity.metrics?.total_events)} events)`);
  } catch (err) {
    showToast(err.message, 3800);
  } finally {
    el.customRepoBtn.disabled = false;
    el.customRepoBtn.textContent = "Add";
  }
});

// ============================================================================
// ClickHouse SQL Console (Deduplicated + Header/Footer Timing Synced)
// ============================================================================
function shortQueryKind(label) {
  const head = String(label || "Query").split("·")[0].trim();
  if (/shared-contributor/i.test(head)) return "Roads";
  if (/scene metrics/i.test(head)) return "Metrics";
  if (/monthly history/i.test(head)) return "History";
  if (/custom repo/i.test(head)) return "Custom";
  return head;
}

function pushSqlQueries(queries, { updateHeaderPill = false } = {}) {
  if (!queries || queries.length === 0) return;

  if (updateHeaderPill) {
    // Scene load: cleanly replace prior scene queries so drill-down never duplicates footer tabs
    const ordered = [...queries];
    const withEngine = ordered.filter((q) => Number(q.server_ms || 0) > 0);
    const headline =
      withEngine.length > 0
        ? withEngine.reduce((best, q) => (Number(q.server_ms) < Number(best.server_ms) ? q : best))
        : ordered[0];

    // Place the headline query first so header pill and active footer query match 100%
    const rest = ordered.filter((q) => q !== headline);
    state.sqlLog = [headline, ...rest];
    state.sceneHeadlineQuery = headline;
    state.activeSqlIdx = 0;
    renderHeaderTelemetryPill();
    renderSqlConsole();
    return;
  }

  queries.forEach((q) => {
    // Deduplicate strictly by normalized visible tab label
    const tabKey = String(q.label || "").split("·")[0].trim().toLowerCase();
    state.sqlLog = state.sqlLog.filter(
      (item) => String(item.label || "").split("·")[0].trim().toLowerCase() !== tabKey
    );
    state.sqlLog.unshift(q);
  });
  state.sqlLog = state.sqlLog.slice(0, 5);
  state.activeSqlIdx = 0;
  renderSqlConsole();
}

function renderHeaderTelemetryPill() {
  const q = state.sceneHeadlineQuery;
  if (!q) return;
  const serverMs = Number(q.server_ms || 0);
  const elapsedMs = Number(q.elapsed_ms || 0);
  const kind = shortQueryKind(q.label);

  if (serverMs > 0) {
    el.sqlPillLabel.textContent = `ClickHouse · ${serverMs} ms (${kind})`;
  } else if (q.source === "fallback") {
    el.sqlPillLabel.textContent = `ClickHouse · 11.2B rows · Snapshot`;
  } else {
    el.sqlPillLabel.textContent = `ClickHouse · ${elapsedMs} ms (${kind})`;
  }
}

function formatTimingBadge(q) {
  const src = q.source || "cache";
  const serverMs = Number(q.server_ms || 0);
  const elapsedMs = Number(q.elapsed_ms || 0);
  const rowsRead = Number(q.rows_read || 0);
  const rowsParen = rowsRead > 0 ? ` (${fmtNum(rowsRead)} rows)` : "";

  if (src === "clickhouse") {
    const engine = serverMs > 0 ? `${serverMs} ms` : `${elapsedMs} ms`;
    return `ClickHouse Engine · ${engine}${rowsParen} · RTT ${elapsedMs} ms · ${q.rows ?? 0} result rows`;
  }
  if (src === "cache") {
    const cacheMs = elapsedMs > 0 && elapsedMs < 50 ? elapsedMs : 0.3;
    if (serverMs > 0) {
      return `ClickHouse Engine · ${serverMs} ms${rowsParen} · Cache ${cacheMs} ms`;
    }
    return `ClickHouse · Cache ${cacheMs} ms · ${q.rows ?? 0} rows`;
  }
  return `ClickHouse Snapshot · ${elapsedMs} ms · ${q.rows ?? 0} rows`;
}

function renderSqlConsole() {
  const latest = state.sqlLog[state.activeSqlIdx];
  if (!latest) return;

  el.sqlSummaryMeta.textContent = formatTimingBadge(latest);
  el.sqlCode.textContent = latest.sql;

  el.sqlTabs.innerHTML = state.sqlLog
    .slice(0, 5)
    .map(
      (q, i) =>
        `<button class="chip-xs ${i === state.activeSqlIdx ? "active" : ""}" data-sql-idx="${i}" title="${escapeHtml(q.label)}">${escapeHtml(q.label.split("·")[0].trim())}</button>`
    )
    .join("");

  el.sqlTabs.querySelectorAll("[data-sql-idx]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      state.activeSqlIdx = Number(btn.dataset.sqlIdx);
      renderSqlConsole();
    });
  });
}

function toggleSqlConsole() {
  const isCollapsed = el.sqlConsole.classList.toggle("collapsed");
  el.sqlCollapseBtn.textContent = isCollapsed ? "▲ Expand" : "▼ Collapse";
}

el.sqlToggleBtn.addEventListener("click", toggleSqlConsole);
el.sqlCollapseBtn.addEventListener("click", (ev) => {
  ev.stopPropagation();
  toggleSqlConsole();
});
el.sqlConsoleBar.addEventListener("click", toggleSqlConsole);
el.copySqlBtn.addEventListener("click", (ev) => {
  ev.stopPropagation();
  const q = state.sqlLog[state.activeSqlIdx];
  if (!q) return;
  navigator.clipboard?.writeText(q.sql);
  showToast("Copied ClickHouse SQL to clipboard");
});

// ============================================================================
// X-Ray Slider, Pulse Toggle, Semantic Filters, Theme & Day/Night
// ============================================================================
function setXray(val) {
  const pct = Math.max(0, Math.min(100, Number(val)));
  state.xray = pct;
  el.xraySlider.value = String(pct);
  el.xrayPct.textContent = `${pct}%`;
  const ratio = pct / 100;
  document.documentElement.style.setProperty("--xray-photo-opacity", ratio.toFixed(3));
  document.documentElement.style.setProperty("--xray-vector-opacity", (1 - ratio * 0.96).toFixed(3));
}

el.xraySlider.addEventListener("input", (ev) => setXray(ev.target.value));
document.querySelectorAll("[data-xray-preset]").forEach((btn) => {
  btn.addEventListener("click", () => setXray(btn.dataset.xrayPreset));
});

el.pulseToggle.addEventListener("change", (ev) => {
  state.pulse = ev.target.checked;
  el.cityStage.classList.toggle("pulse-active", state.pulse);
});

el.semanticFilterChips.querySelectorAll("[data-sem-filter]").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.semFilter = btn.dataset.semFilter;
    el.semanticFilterChips.querySelectorAll("[data-sem-filter]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    if (state.semFilter === "all") {
      delete el.cityStage.dataset.semFilter;
    } else {
      el.cityStage.dataset.semFilter = state.semFilter;
    }
  });
});

// ============================================================================
// Time-Travel Scrub Bar (Jun 2024 -> Apr 2026 + Play/Pause)
// ============================================================================
function stopTimePlay() {
  if (state.timeTimer) {
    clearInterval(state.timeTimer);
    state.timeTimer = null;
  }
  if (el.timePlayBtn) {
    el.timePlayBtn.textContent = "▶ Play";
    el.timePlayBtn.classList.remove("playing");
  }
}

function syncKpiTimeframeState() {
  const monthIso = activeMonthIso();
  if (el.kpiGrid) {
    el.kpiGrid.classList.toggle("is-aggregate-dimmed", Boolean(monthIso));
  }
  if (el.inspKpiHeading) {
    el.inspKpiHeading.textContent = monthIso
      ? `12m Aggregate (Scrubbed: ${fmtMonthIso(monthIso)})`
      : `ClickHouse Telemetry (${windowText().year})`;
  }
}

function applyTimelineFrame(rawIdx) {
  const maxIdx = state.timelineMonths.length;
  const idx = Math.max(0, Math.min(maxIdx, Number(rawIdx) || 0));
  state.timeIndex = idx;
  el.timeSlider.value = String(idx);
  // Hide Reset 12m chip when already at 12m Summary so "12m Summary" never duplicates
  el.timeResetBtn.classList.toggle("hidden", idx === 0);

  const monthIso = activeMonthIso();
  const prevMonthIso = idx > 1 ? state.timelineMonths[idx - 2] : null;
  const entities = getAllEntities();
  const { lo, hi } = state.monthLogBounds;
  const span = Math.max(hi - lo, 0.35);

  let frameTotalEvents = 0;

  entities.forEach((ent) => {
    const node = el.buildingsLayer.querySelector(`.building-node[data-repo="${CSS.escape(ent.repo_name)}"]`);
    const lbl = el.labelsLayer.querySelector(`.building-label[data-repo="${CSS.escape(ent.repo_name)}"]`);
    if (!node || !lbl) return;

    const metricSpan = lbl.querySelector(".bl-metric");
    const momSlot = lbl.querySelector(".bl-mom-slot");
    if (!monthIso) {
      // Restore 12-month summary proportions
      node.style.setProperty("--scale", String(ent.visual?.height_scale || 1));
      node.style.setProperty("--pulse-dur", `${ent.visual?.pulse_duration_s || 2.2}s`);
      const ev12 = Number(ent.metrics?.total_events || 0);
      frameTotalEvents += ev12;
      if (metricSpan) metricSpan.textContent = fmtNum(ev12);
      if (momSlot) momSlot.innerHTML = "";
    } else {
      const mRow = getRepoMonthRow(ent.repo_name, monthIso);
      const ev = Number(mRow?.events || 0);
      frameTotalEvents += ev;
      const lv = monthLog(mRow);
      const norm = Math.max(0, Math.min(1, (lv - lo) / span));
      const scale = (0.72 + norm * 0.56).toFixed(3);
      const pulseDur = (3.6 - norm * 2.5).toFixed(2);
      node.style.setProperty("--scale", scale);
      node.style.setProperty("--pulse-dur", `${pulseDur}s`);
      if (metricSpan) metricSpan.textContent = `${fmtNum(ev)}/mo`;
      if (momSlot) {
        if (prevMonthIso) {
          const prevRow = getRepoMonthRow(ent.repo_name, prevMonthIso);
          const useShare = state.timeMetric !== "raw";
          const prevVal = Number(useShare ? prevRow?.share_ppm : prevRow?.events) || 0;
          const curVal = Number(useShare ? mRow?.share_ppm : mRow?.events) || 0;
          if (prevVal > 0) {
            const mom = ((curVal - prevVal) / prevVal) * 100;
            const cls = mom >= 2 ? "up" : mom <= -2 ? "down" : "flat";
            momSlot.innerHTML = `<span class="bl-mom ${cls}" title="${useShare ? "Change in share of all GitHub activity" : "Change in raw events"}">${mom >= 0 ? "+" : ""}${Math.round(mom)}% MoM${useShare ? " share" : ""}</span>`;
          } else {
            momSlot.innerHTML = "";
          }
        } else {
          momSlot.innerHTML = "";
        }
      }
    }
  });

  if (!monthIso) {
    el.timeMonthPill.textContent = "12m Summary";
  } else {
    el.timeMonthPill.textContent = fmtMonthIso(monthIso);
  }

  // Update first scene stat chip with current frame total
  const firstChip = el.sceneStats.querySelector(".stat-chip");
  if (firstChip) {
    const strong = firstChip.querySelector("strong");
    const sub = firstChip.querySelector("span");
    if (strong) strong.textContent = fmtNum(frameTotalEvents);
    if (sub) sub.textContent = monthIso ? `${fmtMonthIso(monthIso)} Events` : "12m GitHub Events";
  }

  syncKpiTimeframeState();

  // Refresh sparkline active-month dot when a building is selected
  if (state.selectedRepo && state.historyCache.has(state.selectedRepo)) {
    renderSparkline(state.historyCache.get(state.selectedRepo));
  }
}

el.timeMetricBtn.addEventListener("click", () => {
  state.timeMetric = state.timeMetric === "share" ? "raw" : "share";
  el.timeMetricBtn.textContent = state.timeMetric === "share" ? "Share of GitHub" : "Raw events";
  recomputeMonthLogBounds();
  applyTimelineFrame(state.timeIndex);
});

el.timeSlider.addEventListener("input", (ev) => {
  stopTimePlay();
  applyTimelineFrame(ev.target.value);
});

el.timeResetBtn.addEventListener("click", () => {
  stopTimePlay();
  applyTimelineFrame(0);
});

el.timePlayBtn.addEventListener("click", () => {
  if (state.timeTimer) {
    stopTimePlay();
    return;
  }
  if (state.timelineMonths.length === 0) return;
  if (state.timeIndex <= 0 || state.timeIndex >= state.timelineMonths.length) {
    applyTimelineFrame(1);
  }
  el.timePlayBtn.textContent = "⏸ Pause";
  el.timePlayBtn.classList.add("playing");
  state.timeTimer = setInterval(() => {
    const next = state.timeIndex + 1;
    if (next > state.timelineMonths.length) {
      applyTimelineFrame(1);
    } else {
      applyTimelineFrame(next);
    }
  }, 520);
});

// World Switcher (AI Ecosystem | Database Kingdom)
document.querySelectorAll("[data-world-btn]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const nextWorld = btn.dataset.worldBtn;
    if (nextWorld === state.sceneId) return;
    loadScene(nextWorld);
  });
});

document.querySelectorAll("[data-theme-btn]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const nextTheme = btn.dataset.themeBtn;
    if (nextTheme === state.theme) return;
    state.theme = nextTheme;
    loadScene(state.sceneId, { preserveSelection: true });
  });
});

el.brandHomeBtn.addEventListener("click", () => loadScene("ai-ecosystem"));
el.inspCloseBtn.addEventListener("click", deselectEntity);

el.sparkTabs.querySelectorAll("[data-spark-metric]").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.sparkMetric = btn.dataset.sparkMetric;
    el.sparkTabs.querySelectorAll("[data-spark-metric]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    if (state.selectedRepo && state.historyCache.has(state.selectedRepo)) {
      renderSparkline(state.historyCache.get(state.selectedRepo));
    }
  });
});

function toggleDarkMode() {
  state.mode = state.mode === "light" ? "dark" : "light";
  document.documentElement.dataset.mode = state.mode;
  el.modeIcon.textContent = state.mode === "dark" ? "☀" : "◐";
}

el.modeToggleBtn.addEventListener("click", toggleDarkMode);

// ============================================================================
// Pan & Zoom Controls + Unobstructed Viewport Fit + Collapsible Inspector
// ============================================================================
function applyWorldTransform() {
  el.worldTransform.style.transform = `translate(${state.pan.x.toFixed(1)}px, ${state.pan.y.toFixed(1)}px) scale(${state.zoom.toFixed(3)})`;
}

function fitToView() {
  const rect = el.viewport.getBoundingClientRect();
  if (!rect.width || !rect.height) return;

  // Measure actual unobstructed region inside stage-pane (already excludes open inspector panel)
  const bannerH = el.sceneBanner ? Math.min(115, el.sceneBanner.getBoundingClientRect().height + 18) : 84;
  const dockH = el.controlDock ? Math.min(155, el.controlDock.getBoundingClientRect().height + 22) : 118;
  const padX = 32;

  const availW = Math.max(280, rect.width - padX * 2);
  const availH = Math.max(240, rect.height - bannerH - dockH);

  // Actual city stage visual envelope: buildings + baseplate + bottom nameplates span ~1220 x 700
  const scaleX = availW / 1220;
  const scaleY = availH / 700;
  state.zoom = Math.max(0.38, Math.min(1.22, Math.min(scaleX, scaleY)));

  // Center vertically inside the unobstructed band between top banner and bottom control dock
  const verticalShift = (bannerH - dockH) / 2;
  state.pan = { x: 0, y: verticalShift };
  applyWorldTransform();
}

const fitViewportToStage = fitToView;

function setInspectorCollapsed(collapsed) {
  state.inspectorCollapsed = Boolean(collapsed);
  el.inspector.classList.toggle("collapsed", state.inspectorCollapsed);
  el.inspectorReopenBtn.classList.toggle("hidden", !state.inspectorCollapsed);
  el.inspectorToggleBtn.setAttribute("aria-expanded", String(!state.inspectorCollapsed));
  el.inspectorToggleLabel.textContent = state.inspectorCollapsed ? "Show Panel" : "Hide Panel";
  fitToView();
  setTimeout(fitToView, 220);
}

el.inspectorToggleBtn.addEventListener("click", () => setInspectorCollapsed(!state.inspectorCollapsed));
el.inspectorReopenBtn.addEventListener("click", () => setInspectorCollapsed(false));

if (typeof ResizeObserver !== "undefined") {
  let resizeFitTimer = null;
  const ro = new ResizeObserver(() => {
    clearTimeout(resizeFitTimer);
    resizeFitTimer = setTimeout(fitToView, 40);
  });
  ro.observe(el.viewport);
}

let dragActive = false;
let dragMoved = false;
let dragStart = { x: 0, y: 0 };
let panStart = { x: 0, y: 0 };

el.viewport.addEventListener("pointerdown", (ev) => {
  if (ev.target.closest(".building-hit, .building-label")) return;
  dragActive = true;
  dragMoved = false;
  dragStart = { x: ev.clientX, y: ev.clientY };
  panStart = { ...state.pan };
  el.viewport.classList.add("dragging");
  el.viewport.setPointerCapture(ev.pointerId);
});

el.viewport.addEventListener("pointermove", (ev) => {
  if (!dragActive) return;
  const dx = ev.clientX - dragStart.x;
  const dy = ev.clientY - dragStart.y;
  if (Math.abs(dx) > 4 || Math.abs(dy) > 4) dragMoved = true;
  state.pan = { x: panStart.x + dx, y: panStart.y + dy };
  applyWorldTransform();
});

el.viewport.addEventListener("pointerup", () => {
  if (!dragActive) return;
  dragActive = false;
  el.viewport.classList.remove("dragging");
  if (!dragMoved && state.selectedRepo) {
    deselectEntity();
  }
});

el.viewport.addEventListener(
  "wheel",
  (ev) => {
    ev.preventDefault();
    const factor = ev.deltaY < 0 ? 1.08 : 0.92;
    state.zoom = Math.max(0.35, Math.min(2.2, state.zoom * factor));
    applyWorldTransform();
  },
  { passive: false }
);

el.zoomInBtn.addEventListener("click", () => {
  state.zoom = Math.min(2.2, state.zoom * 1.15);
  applyWorldTransform();
});
el.zoomOutBtn.addEventListener("click", () => {
  state.zoom = Math.max(0.35, state.zoom * 0.87);
  applyWorldTransform();
});
el.zoomResetBtn.addEventListener("click", fitToView);
window.addEventListener("resize", fitToView);

// Keyboard shortcuts
window.addEventListener("keydown", (ev) => {
  if (ev.target.tagName === "INPUT" || ev.target.tagName === "TEXTAREA") return;
  if (ev.key === "Escape") {
    if (!el.visualModal.classList.contains("hidden")) {
      closeVisualModal();
    } else if (state.selectedRepo) {
      deselectEntity();
    }
  } else if (ev.key.toLowerCase() === "m") {
    state.theme = state.theme === "city" ? "medieval" : "city";
    loadScene(state.sceneId, { preserveSelection: true });
  } else if (ev.key.toLowerCase() === "d") {
    toggleDarkMode();
  } else if (ev.key.toLowerCase() === "i") {
    setInspectorCollapsed(!state.inspectorCollapsed);
  }
});

// Boot
setXray(0);
loadScene("ai-ecosystem");
