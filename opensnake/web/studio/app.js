const TOKEN_KEY = "opensnake_token";
const USER_KEY = "opensnake_user";

let token = localStorage.getItem(TOKEN_KEY) || "";
let username = localStorage.getItem(USER_KEY) || "";
let authMode = "login";

let templates = [];
let allTags = ["arcade", "survival", "puzzle", "chaos", "speed", "bots", "maze", "classic"];
let hubTag = "";
let hubMine = false;

let activeCat = "events";
let selectedScriptIdx = 0;
let dragData = null;

// Current project in the block editor
let project = {
  id: null,
  title: "My First Snake Game",
  description: "",
  tags: ["arcade"],
  published: true,
  config: {
    width: 18, height: 14, tick_ms: 130, wrap: false,
    theme: "neon", snake_color: "#22c55e", start_length: 3, start_apples: 2, goal_score: 0,
  },
  scripts: [],
};

// Currently playing community/template game
let playingGame = null;
let playingIsCommunity = false;

const $ = (id) => document.getElementById(id);
const escapeHtml = (s) => String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const deepClone = (x) => JSON.parse(JSON.stringify(x));

// ---- Block Catalogue (Scratch-like categories & block specs) -------------------------

const CATEGORIES = [
  { id: "events",  name: "Events",  color: "#f59e0b" },
  { id: "snake",   name: "Snake",   color: "#3b82f6" },
  { id: "world",   name: "World",   color: "#10b981" },
  { id: "control", name: "Control", color: "#f97316" },
  { id: "vars",    name: "Score",   color: "#a855f7" },
];

const HAT_SPECS = {
  on_start: { label: "when game starts", defaults: {} },
  on_tick:  { label: "every move tick", defaults: {} },
  on_eat:   { label: "when snake eats", defaults: { food: "apple" } },
  on_hit:   { label: "when snake hits", defaults: { target: "wall" } },
  on_key:   { label: "when key pressed", defaults: { key: "space" } },
  on_timer: { label: "every N seconds", defaults: { seconds: 3 } },
  on_score: { label: "when score reaches", defaults: { value: 20 } },
};

const BLOCK_SPECS = {
  // Snake
  set_speed:       { cat: "snake", label: "set speed to (ms)", defaults: { ms: 100 } },
  change_speed:    { cat: "snake", label: "change speed by (ms)", defaults: { delta: -3 } },
  grow:            { cat: "snake", label: "grow snake by", defaults: { amount: 2 } },
  shrink:          { cat: "snake", label: "shrink snake by", defaults: { amount: 1 } },
  set_snake_color: { cat: "snake", label: "set snake color", defaults: { color: "#38bdf8" } },
  teleport_random: { cat: "snake", label: "teleport snake randomly", defaults: {} },
  teleport_xy:     { cat: "snake", label: "teleport snake to x, y", defaults: { x: 5, y: 5 } },
  turn:            { cat: "snake", label: "turn snake", defaults: { dir: "random" } },
  give_shield:     { cat: "snake", label: "give shield hits", defaults: { hits: 1 } },
  reverse_snake:   { cat: "snake", label: "reverse snake direction", defaults: {} },
  set_wrap:        { cat: "snake", label: "set wrap walls", defaults: { enabled: true } },
  // World
  spawn_random:    { cat: "world", label: "spawn object randomly", defaults: { kind: "golden" } },
  spawn_xy:        { cat: "world", label: "spawn object at x, y", defaults: { kind: "wall", x: 5, y: 5 } },
  clear_objects:   { cat: "world", label: "clear objects", defaults: { kind: "bombs" } },
  spawn_bot:       { cat: "world", label: "spawn bot snake", defaults: { ai: "easy", color: "#f97316" } },
  set_theme:       { cat: "world", label: "set board theme", defaults: { theme: "lava" } },
  flash_screen:    { cat: "world", label: "flash screen", defaults: { color: "#facc15" } },
  play_sound:      { cat: "world", label: "play sound", defaults: { sound: "powerup" } },
  // Control
  repeat:          { cat: "control", label: "repeat N times", c: true, defaults: { times: 3 } },
  if:              { cat: "control", label: "if <condition> then", c: true, defaults: { cond: { op: "chance", pct: 30 } } },
  if_else:         { cat: "control", label: "if <condition> then / else", c: true, hasElse: true, defaults: { cond: { op: "score_cmp", cmp: ">=", value: 10 } } },
  wait_ticks:      { cat: "control", label: "wait N ticks", defaults: { ticks: 5 } },
  win_game:        { cat: "control", label: "win game", defaults: { message: "You Win!" } },
  lose_game:       { cat: "control", label: "game over", defaults: { message: "Game Over!" } },
  // Vars & Score
  change_score:    { cat: "vars", label: "change score by", defaults: { delta: 1 } },
  set_score:       { cat: "vars", label: "set score to", defaults: { value: 0 } },
  set_var:         { cat: "vars", label: "set variable", defaults: { name: "energy", value: 3 } },
  change_var:      { cat: "vars", label: "change variable", defaults: { name: "energy", delta: 1 } },
  show_banner:     { cat: "vars", label: "show banner", defaults: { text: "Nice!" } },
};

const PALETTE_ITEMS = {
  events:  Object.keys(HAT_SPECS).map((op) => ({ isHat: true, op, label: HAT_SPECS[op].label })),
  snake:   Object.keys(BLOCK_SPECS).filter((op) => BLOCK_SPECS[op].cat === "snake").map((op) => ({ op, label: BLOCK_SPECS[op].label })),
  world:   Object.keys(BLOCK_SPECS).filter((op) => BLOCK_SPECS[op].cat === "world").map((op) => ({ op, label: BLOCK_SPECS[op].label })),
  control: Object.keys(BLOCK_SPECS).filter((op) => BLOCK_SPECS[op].cat === "control").map((op) => ({ op, label: BLOCK_SPECS[op].label })),
  vars:    Object.keys(BLOCK_SPECS).filter((op) => BLOCK_SPECS[op].cat === "vars").map((op) => ({ op, label: BLOCK_SPECS[op].label })),
};

// ---- Helpers & API -------------------------------------------------------------------

function showToast(msg, isErr = false) {
  const el = $("toast");
  el.textContent = msg;
  el.className = "toast" + (isErr ? " err" : "");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), 3800);
}

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  if (token) headers["Authorization"] = "Bearer " + token;
  const res = await fetch(path, { ...opts, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && token) logout(false);
    throw new Error(data.error || `Request failed (${res.status})`);
  }
  return data;
}

function renderAuthBar() {
  const bar = $("userBar");
  if (token && username) {
    bar.innerHTML = `<span class="user-pill">👤 ${escapeHtml(username)}</span><button class="btn btn-ghost btn-sm" id="logoutBtn">Log Out</button>`;
    $("logoutBtn").onclick = () => logout(true);
  } else {
    bar.innerHTML = `<button class="btn btn-primary btn-sm" id="openAuthBtn">Log In</button>`;
    $("openAuthBtn").onclick = () => openAuth("login");
  }
}

function openAuth(mode = "login") {
  authMode = mode;
  $("authModal").classList.remove("hidden");
  $("authError").textContent = "";
  document.querySelectorAll(".auth-tabs .tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.auth === authMode));
  $("authTitle").textContent = authMode === "login" ? "Log In to OpenSnake" : "Create Account";
  $("authSubmitBtn").textContent = authMode === "login" ? "Log In" : "Create Account";
  $("authUser").focus();
}

async function logout(notify = true) {
  if (notify && token) { try { await api("/api/logout", { method: "POST" }); } catch {} }
  token = ""; username = "";
  localStorage.removeItem(TOKEN_KEY); localStorage.removeItem(USER_KEY);
  renderAuthBar();
}

function switchView(view) {
  editorEngine.stop();
  playEngine.stop();
  $("hubView").classList.toggle("hidden", view !== "hub");
  $("editorView").classList.toggle("hidden", view !== "editor");
  $("playView").classList.toggle("hidden", view !== "play");
  $("navHubBtn").classList.toggle("active", view === "hub");
  $("navEditorBtn").classList.toggle("active", view === "editor");
  $("navPlayBtn").classList.toggle("active", view === "play");
  $("navPlayBtn").classList.toggle("hidden", !playingGame);
  if (view === "hub") loadHubGames();
  if (view === "editor") {
    renderEditor();
    editorEngine.preview(project);
  }
}

// ---- Engines -------------------------------------------------------------------------

let bannerTimerEditor = null;
const editorEngine = new StudioEngine($("editorCanvas"), {
  onHud(h) {
    $("hudScore").textContent = h.score;
    $("hudLen").textContent = h.length;
    $("hudSpeed").textContent = `${h.tickMs}ms`;
    $("hudShield").textContent = h.shield;
    $("hudTime").textContent = `${h.timeSec}s`;
    const entries = Object.entries(h.vars);
    $("hudVars").innerHTML = entries.length
      ? entries.map(([k, v]) => `<span class="var-chip">${escapeHtml(k)} = ${v}</span>`).join("")
      : "No variables yet";
  },
  onBanner(text) {
    const b = $("editorBanner");
    b.textContent = text;
    b.classList.remove("hidden");
    clearTimeout(bannerTimerEditor);
    bannerTimerEditor = setTimeout(() => b.classList.add("hidden"), 2500);
  },
  onLog(msg) {
    const el = $("editorLog");
    const line = document.createElement("div");
    line.textContent = `> ${msg}`;
    el.prepend(line);
    while (el.children.length > 20) el.removeChild(el.lastChild);
  },
  onScriptPulse(sid) {
    const stack = document.querySelector(`.script-stack[data-sid="${sid}"]`);
    if (stack) {
      stack.classList.add("pulse");
      setTimeout(() => stack.classList.remove("pulse"), 220);
    }
  },
  onGameOver(res) {
    const ov = $("editorOverlay");
    ov.classList.remove("hidden");
    ov.innerHTML = `<h3>${res.won ? "🏆 Victory!" : "💥 Game Over"}</h3><p>${escapeHtml(res.message)}</p><p>Final Score: <strong>${res.score}</strong></p><button class="flag-btn" onclick="runEditorGame()">🚩 Play Again</button>`;
  },
});

let bannerTimerPlay = null;
const playEngine = new StudioEngine($("playCanvas"), {
  onHud(h) {
    $("pHudScore").textContent = h.score;
    $("pHudLen").textContent = h.length;
    $("pHudSpeed").textContent = `${h.tickMs}ms`;
    $("pHudShield").textContent = h.shield;
    $("pHudTime").textContent = `${h.timeSec}s`;
  },
  onBanner(text) {
    const b = $("playBanner");
    b.textContent = text;
    b.classList.remove("hidden");
    clearTimeout(bannerTimerPlay);
    bannerTimerPlay = setTimeout(() => b.classList.add("hidden"), 2500);
  },
  async onGameOver(res) {
    const ov = $("playOverlay");
    ov.classList.remove("hidden");
    ov.innerHTML = `<h3>${res.won ? "🏆 Victory!" : "💥 Game Over"}</h3><p>${escapeHtml(res.message)}</p><p>Score: <strong>${res.score}</strong></p><button class="flag-btn" onclick="startPlayGame()">🚩 Play Again</button>`;
    if (playingIsCommunity && playingGame && playingGame.id) {
      try {
        const stat = await api(`/api/studio/games/${playingGame.id}/play`, {
          method: "POST",
          body: JSON.stringify({ score: res.score, won: res.won, duration_ms: res.durationMs }),
        });
        playingGame.plays = stat.plays;
        playingGame.leaderboard = stat.leaderboard;
        renderPlaySide();
      } catch {}
    }
  },
});

window.runEditorGame = function() {
  $("editorOverlay").classList.add("hidden");
  $("editorLog").innerHTML = "";
  editorEngine.start(project);
};

window.startPlayGame = function() {
  if (!playingGame) return;
  $("playOverlay").classList.add("hidden");
  playEngine.start(playingGame);
};

// Keyboard handling
window.addEventListener("keydown", (e) => {
  if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
  if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", " "].includes(e.key)) {
    if (editorEngine.running || playEngine.running) e.preventDefault();
  }
  if (editorEngine.running) editorEngine.handleKey(e.key);
  if (playEngine.running) playEngine.handleKey(e.key);
});

// ---- Hub (Roblox-style Discover) -----------------------------------------------------

async function loadTemplates() {
  try {
    const res = await api("/api/studio/templates");
    templates = res.templates || [];
    if (res.tags) allTags = res.tags;
    renderTagPills();
    renderTemplatesGrid();
    const sel = $("templatePicker");
    sel.innerHTML = `<option value="">Load Template...</option>` +
      templates.map((t, i) => `<option value="${i}">${escapeHtml(t.title)}</option>`).join("");
  } catch (e) {
    showToast(e.message, true);
  }
}

function renderTagPills() {
  const wrap = $("tagPills");
  wrap.innerHTML = `<button class="tag-pill ${hubTag === "" ? "active" : ""}" data-tag="">All</button>` +
    allTags.map((t) => `<button class="tag-pill ${hubTag === t ? "active" : ""}" data-tag="${t}">#${t}</button>`).join("");
  wrap.querySelectorAll(".tag-pill").forEach((b) => {
    b.onclick = () => { hubTag = b.dataset.tag; renderTagPills(); loadHubGames(); };
  });
}

function renderTemplatesGrid() {
  $("templatesGrid").innerHTML = templates.map((t, i) => `
    <div class="game-card">
      <div class="card-thumb theme-${escapeHtml(t.config.theme)}">
        <div class="thumb-top">
          <span class="thumb-badge">Template</span>
          <span class="thumb-badge">${t.scripts.length} scripts</span>
        </div>
        <div class="thumb-snake">
          ${[0,1,2,3].map(() => `<span class="thumb-seg" style="background:${escapeHtml(t.config.snake_color)}"></span>`).join("")}
        </div>
      </div>
      <div class="card-body">
        <div class="card-title">${escapeHtml(t.title)}</div>
        <div class="card-desc">${escapeHtml(t.description)}</div>
        <div class="card-tags">${(t.tags || []).map((x) => `<span class="mini-tag">${escapeHtml(x)}</span>`).join("")}</div>
        <div class="card-actions">
          <button class="btn btn-primary btn-sm" onclick="playTemplate(${i})">▶ Play</button>
          <button class="btn btn-secondary btn-sm" onclick="editTemplate(${i})">🧱 Remix</button>
        </div>
      </div>
    </div>
  `).join("");
}

async function loadHubGames() {
  const params = new URLSearchParams();
  if ($("hubSearch").value.trim()) params.set("q", $("hubSearch").value.trim());
  params.set("sort", $("hubSort").value);
  if (hubTag) params.set("tag", hubTag);
  if (hubMine) params.set("mine", "1");
  try {
    const res = await api(`/api/studio/games?${params.toString()}`);
    const list = res.games || [];
    const grid = $("gamesGrid");
    if (!list.length) {
      grid.innerHTML = `<div class="empty-ws">${hubMine ? "You haven't saved any games yet. Click '+ New Game' to build one!" : "No published community games yet — be the first to publish one!"}</div>`;
      return;
    }
    grid.innerHTML = list.map((g) => `
      <div class="game-card">
        <div class="card-thumb theme-${escapeHtml(g.theme)}">
          <div class="thumb-top">
            <span class="thumb-badge">${g.published ? "Public" : "Draft"}</span>
            <span class="thumb-badge">🧱 ${g.block_count} blocks</span>
          </div>
          <div class="thumb-snake">
            ${[0,1,2,3].map(() => `<span class="thumb-seg" style="background:${escapeHtml(g.snake_color)}"></span>`).join("")}
          </div>
        </div>
        <div class="card-body">
          <div class="card-title">${escapeHtml(g.title)}</div>
          <div class="card-author">by ${escapeHtml(g.author)}</div>
          <div class="card-desc">${escapeHtml(g.description || "Custom Scratch-block Snake game.")}</div>
          <div class="card-tags">${(g.tags || []).map((x) => `<span class="mini-tag">${escapeHtml(x)}</span>`).join("")}</div>
          <div class="card-stats">
            <span>▶ ${g.plays} plays</span>
            <span>❤️ ${g.likes}</span>
            <span>${g.top_score ? `🏆 ${g.top_score.score}` : ""}</span>
          </div>
          <div class="card-actions">
            <button class="btn btn-primary btn-sm" onclick="openCommunityPlay(${g.id})">▶ Play</button>
            <button class="btn btn-secondary btn-sm" onclick="${g.mine ? `openCommunityEdit(${g.id})` : `remixCommunityGame(${g.id})`}">${g.mine ? "✏️ Edit" : "🔀 Remix"}</button>
          </div>
        </div>
      </div>
    `).join("");
  } catch (e) {
    showToast(e.message, true);
  }
}

window.playTemplate = function(idx) {
  const t = deepClone(templates[idx]);
  playingGame = { ...t, author: "OpenSnake Templates", plays: 0, likes: 0, liked: false, leaderboard: [] };
  playingIsCommunity = false;
  openPlayView();
};

window.editTemplate = function(idx) {
  const t = deepClone(templates[idx]);
  project = {
    id: null,
    title: t.title,
    description: t.description,
    tags: t.tags || ["arcade"],
    published: true,
    config: t.config,
    scripts: t.scripts,
  };
  selectedScriptIdx = 0;
  switchView("editor");
};

window.openCommunityPlay = async function(id) {
  try {
    playingGame = await api(`/api/studio/games/${id}`);
    playingIsCommunity = true;
    openPlayView();
  } catch (e) {
    showToast(e.message, true);
  }
};

window.openCommunityEdit = async function(id) {
  try {
    const g = await api(`/api/studio/games/${id}`);
    project = {
      id: g.id, title: g.title, description: g.description, tags: g.tags || [],
      published: g.published, config: g.config, scripts: g.scripts,
    };
    selectedScriptIdx = 0;
    switchView("editor");
  } catch (e) {
    showToast(e.message, true);
  }
};

window.remixCommunityGame = async function(id) {
  if (!token) { openAuth("login"); return showToast("Log in to remix community games."); }
  try {
    const g = await api(`/api/studio/games/${id}/remix`, { method: "POST" });
    project = {
      id: g.id, title: g.title, description: g.description, tags: g.tags || [],
      published: g.published, config: g.config, scripts: g.scripts,
    };
    selectedScriptIdx = 0;
    showToast(`Remixed "${g.title}" into your drafts!`);
    switchView("editor");
  } catch (e) {
    showToast(e.message, true);
  }
};

function openPlayView() {
  switchView("play");
  renderPlaySide();
  startPlayGame();
}

function renderPlaySide() {
  if (!playingGame) return;
  $("playTitle").textContent = playingGame.title;
  $("playMeta").textContent = `by ${playingGame.author}` + (playingIsCommunity ? ` · ▶ ${playingGame.plays} plays` : " · Starter Template");
  $("playDesc").textContent = playingGame.description || "Custom snake game created in OpenSnake Studio.";
  $("playTags").innerHTML = (playingGame.tags || []).map((t) => `<span class="mini-tag">${escapeHtml(t)}</span>`).join("");
  $("playLikeBtn").classList.toggle("hidden", !playingIsCommunity);
  $("playLikeBtn").textContent = `${playingGame.liked ? "💖 Liked" : "❤️ Like"} (${playingGame.likes || 0})`;
  $("playEditBtn").classList.toggle("hidden", !(playingIsCommunity && playingGame.mine));
  const lb = $("playLeaderboard");
  if (!playingIsCommunity) {
    lb.innerHTML = `<div class="play-notice">Remix &amp; publish this template to start your own leaderboard!</div>`;
  } else if (!playingGame.leaderboard || !playingGame.leaderboard.length) {
    lb.innerHTML = `<div class="play-notice">No scores recorded yet. Finish a run while logged in!</div>`;
  } else {
    lb.innerHTML = playingGame.leaderboard.map((s, i) => `
      <div class="lb-row">
        <span><strong>#${i + 1}</strong> ${escapeHtml(s.player)} ${s.won ? "🏆" : ""}</span>
        <strong>${s.score}</strong>
      </div>
    `).join("");
  }
}

// ---- Scratch Block Editor Rendering & Drag/Drop --------------------------------------

function renderPalette() {
  $("catRail").innerHTML = CATEGORIES.map((c) => `
    <button class="cat-btn ${activeCat === c.id ? "active" : ""}" data-cat="${c.id}">
      <span class="cat-dot" style="background:${c.color}"></span>
      <span>${c.name}</span>
    </button>
  `).join("");
  $("catRail").querySelectorAll(".cat-btn").forEach((b) => {
    b.onclick = () => { activeCat = b.dataset.cat; renderPalette(); };
  });

  const catColor = CATEGORIES.find((c) => c.id === activeCat)?.color || "#3b82f6";
  const items = PALETTE_ITEMS[activeCat] || [];
  $("paletteList").innerHTML = `<div class="palette-hint">${activeCat === "events" ? "Click or drag to start a new script:" : "Drag into a script, or click to add:"}</div>` +
    items.map((it) => `
      <div class="pal-block ${it.isHat ? "hat" : ""}" draggable="true" data-op="${it.op}" data-hat="${it.isHat ? "1" : "0"}" style="background:${catColor}">
        ${escapeHtml(it.label)}
      </div>
    `).join("");

  $("paletteList").querySelectorAll(".pal-block").forEach((el) => {
    const isHat = el.dataset.hat === "1";
    const op = el.dataset.op;
    el.ondragstart = (e) => {
      dragData = { source: "palette", isHat, op };
      e.dataTransfer.setData("text/plain", op);
    };
    el.onclick = () => {
      if (isHat) {
        project.scripts.push({
          id: "s" + Date.now() + Math.floor(Math.random() * 99),
          hat: { op, args: deepClone(HAT_SPECS[op].defaults) },
          blocks: [],
        });
        selectedScriptIdx = project.scripts.length - 1;
      } else {
        if (!project.scripts.length) {
          project.scripts.push({ id: "s" + Date.now(), hat: { op: "on_start", args: {} }, blocks: [] });
          selectedScriptIdx = 0;
        }
        const idx = Math.max(0, Math.min(selectedScriptIdx, project.scripts.length - 1));
        project.scripts[idx].blocks.push(makeBlock(op));
      }
      renderScripts();
    };
  });
}

function makeBlock(op) {
  const sp = BLOCK_SPECS[op];
  const blk = { op, args: deepClone(sp.defaults) };
  if (sp.c) blk.body = [];
  if (sp.hasElse) blk.else_body = [];
  return blk;
}

function renderEditor() {
  $("projTitle").value = project.title;
  $("projStatusBadge").textContent = project.id ? (project.published ? `Published #${project.id}` : `Draft #${project.id}`) : "Unsaved";
  $("deleteGameBtn").classList.toggle("hidden", !project.id);
  renderPalette();
  renderScripts();
}

function renderScripts() {
  const ws = $("scriptsCanvas");
  ws.innerHTML = "";
  if (!project.scripts.length) {
    ws.innerHTML = `<div class="empty-ws"><h3>Start Coding with Blocks!</h3><p>Click an orange <strong>Events</strong> hat block on the left (like <em>when game starts</em> or <em>when snake eats</em>), or pick a starter template above.</p></div>`;
    return;
  }
  project.scripts.forEach((sc, sIdx) => {
    const stack = document.createElement("div");
    stack.className = "script-stack" + (sIdx === selectedScriptIdx ? " selected" : "");
    stack.dataset.sid = sc.id;
    stack.onclick = (e) => {
      if (e.target.closest("input,select,button")) return;
      selectedScriptIdx = sIdx;
      document.querySelectorAll(".script-stack").forEach((el, i) => el.classList.toggle("selected", i === sIdx));
    };

    // Hat block
    stack.appendChild(renderHatEl(sc, sIdx));

    // Command blocks
    const bodyFrag = renderBlockListEl(sc.blocks, sIdx, []);
    stack.appendChild(bodyFrag);
    ws.appendChild(stack);
  });
}

function makeSelect(options, value, onChange) {
  const sel = document.createElement("select");
  sel.className = "blk-sel";
  options.forEach((opt) => {
    const o = document.createElement("option");
    o.value = opt; o.textContent = opt;
    if (String(opt) === String(value)) o.selected = true;
    sel.appendChild(o);
  });
  sel.onchange = () => onChange(sel.value);
  return sel;
}

function makeNum(value, min, max, onChange) {
  const inp = document.createElement("input");
  inp.type = "number"; inp.className = "blk-in num";
  inp.value = value; inp.min = min; inp.max = max;
  inp.onchange = () => onChange(Number(inp.value));
  return inp;
}

function makeTxt(value, placeholder, onChange) {
  const inp = document.createElement("input");
  inp.type = "text"; inp.className = "blk-in txt";
  inp.value = value || ""; inp.placeholder = placeholder;
  inp.onchange = () => onChange(inp.value);
  return inp;
}

function makeColor(value, onChange) {
  const inp = document.createElement("input");
  inp.type = "color"; inp.className = "blk-col";
  inp.value = value || "#22c55e";
  inp.onchange = () => onChange(inp.value);
  return inp;
}

function renderHatEl(sc, sIdx) {
  const el = document.createElement("div");
  el.className = "sblock hat cat-events";
  const row = document.createElement("div");
  row.className = "sblock-row";
  const op = sc.hat.op;
  const a = sc.hat.args || (sc.hat.args = {});
  const addSpan = (t) => { const s = document.createElement("span"); s.textContent = t; row.appendChild(s); };

  if (op === "on_start") addSpan("🚩 when game starts");
  else if (op === "on_tick") addSpan("⏱ every move tick");
  else if (op === "on_eat") {
    addSpan("🍎 when snake eats");
    row.appendChild(makeSelect(["any", "apple", "golden", "poison", "boost"], a.food || "any", (v) => a.food = v));
  } else if (op === "on_hit") {
    addSpan("💥 when snake hits");
    row.appendChild(makeSelect(["wall", "bomb", "self", "edge", "bot"], a.target || "wall", (v) => a.target = v));
  } else if (op === "on_key") {
    addSpan("⌨️ when key");
    row.appendChild(makeSelect(["space", "shift", "w", "a", "s", "d", "up", "down", "left", "right"], a.key || "space", (v) => a.key = v));
    addSpan("pressed");
  } else if (op === "on_timer") {
    addSpan("⏰ every");
    row.appendChild(makeNum(a.seconds ?? 3, 0.5, 60, (v) => a.seconds = v));
    addSpan("sec");
  } else if (op === "on_score") {
    addSpan("🏆 when score reaches");
    row.appendChild(makeNum(a.value ?? 20, 1, 100000, (v) => a.value = v));
  }

  const ctrls = document.createElement("div");
  ctrls.className = "sblock-controls";
  const delBtn = document.createElement("button");
  delBtn.className = "mini-act"; delBtn.textContent = "✕"; delBtn.title = "Delete script";
  delBtn.onclick = () => { project.scripts.splice(sIdx, 1); renderScripts(); };
  ctrls.appendChild(delBtn);
  row.appendChild(ctrls);
  el.appendChild(row);
  return el;
}

function renderCondPill(cond, onReplace) {
  const pill = document.createElement("span");
  pill.className = "cond-pill";
  const ops = ["chance", "score_cmp", "length_cmp", "time_cmp", "var_cmp", "count_cmp", "has_shield"];
  const labels = {
    chance: "random %", score_cmp: "score", length_cmp: "length",
    time_cmp: "time(s)", var_cmp: "var", count_cmp: "count", has_shield: "has shield",
  };
  const sel = document.createElement("select");
  sel.className = "blk-sel";
  ops.forEach((op) => {
    const o = document.createElement("option");
    o.value = op; o.textContent = labels[op];
    if (cond.op === op) o.selected = true;
    sel.appendChild(o);
  });
  sel.onchange = () => {
    const op = sel.value;
    if (op === "chance") onReplace({ op, pct: 30 });
    else if (op === "var_cmp") onReplace({ op, name: "energy", cmp: ">=", value: 3 });
    else if (op === "count_cmp") onReplace({ op, kind: "bombs", cmp: ">", value: 8 });
    else if (op === "has_shield") onReplace({ op });
    else onReplace({ op, cmp: ">=", value: 10 });
  };
  pill.appendChild(sel);

  if (cond.op === "chance") {
    pill.appendChild(makeNum(cond.pct ?? 30, 1, 100, (v) => cond.pct = v));
    const s = document.createElement("span"); s.textContent = "%"; pill.appendChild(s);
  } else if (cond.op === "var_cmp") {
    pill.appendChild(makeTxt(cond.name || "energy", "var", (v) => cond.name = v));
    pill.appendChild(makeSelect([">", "<", ">=", "<=", "=="], cond.cmp || ">=", (v) => cond.cmp = v));
    pill.appendChild(makeNum(cond.value ?? 1, -10000, 10000, (v) => cond.value = v));
  } else if (cond.op === "count_cmp") {
    pill.appendChild(makeSelect(["food", "walls", "bombs", "portals", "bots"], cond.kind || "food", (v) => cond.kind = v));
    pill.appendChild(makeSelect([">", "<", ">=", "<=", "=="], cond.cmp || ">", (v) => cond.cmp = v));
    pill.appendChild(makeNum(cond.value ?? 5, 0, 200, (v) => cond.value = v));
  } else if (["score_cmp", "length_cmp", "time_cmp"].includes(cond.op)) {
    pill.appendChild(makeSelect([">", "<", ">=", "<=", "=="], cond.cmp || ">=", (v) => cond.cmp = v));
    pill.appendChild(makeNum(cond.value ?? 10, -10000, 100000, (v) => cond.value = v));
  }
  return pill;
}

function renderBlockListEl(list, sIdx, path) {
  const wrap = document.createElement("div");
  list.forEach((blk, bIdx) => {
    const sp = BLOCK_SPECS[blk.op] || { cat: "snake", label: blk.op };
    const el = document.createElement("div");
    el.className = `sblock cat-${sp.cat}`;
    el.draggable = true;
    el.ondragstart = (e) => {
      e.stopPropagation();
      dragData = { source: "workspace", list, idx: bIdx };
      e.dataTransfer.setData("text/plain", blk.op);
    };

    const row = document.createElement("div");
    row.className = "sblock-row";
    const addSpan = (t) => { const s = document.createElement("span"); s.textContent = t; row.appendChild(s); };
    const a = blk.args || (blk.args = {});
    const op = blk.op;

    if (op === "set_speed") { addSpan("set speed to"); row.appendChild(makeNum(a.ms ?? 120, 45, 400, (v) => a.ms = v)); addSpan("ms"); }
    else if (op === "change_speed") { addSpan("change speed by"); row.appendChild(makeNum(a.delta ?? -3, -100, 100, (v) => a.delta = v)); addSpan("ms"); }
    else if (op === "grow") { addSpan("grow snake by"); row.appendChild(makeNum(a.amount ?? 1, 1, 20, (v) => a.amount = v)); }
    else if (op === "shrink") { addSpan("shrink snake by"); row.appendChild(makeNum(a.amount ?? 1, 1, 20, (v) => a.amount = v)); }
    else if (op === "set_snake_color") { addSpan("set snake color"); row.appendChild(makeColor(a.color, (v) => a.color = v)); }
    else if (op === "teleport_random") { addSpan("teleport snake to random spot"); }
    else if (op === "teleport_xy") { addSpan("teleport x:"); row.appendChild(makeNum(a.x ?? 5, 0, 31, (v) => a.x = v)); addSpan("y:"); row.appendChild(makeNum(a.y ?? 5, 0, 23, (v) => a.y = v)); }
    else if (op === "turn") { addSpan("turn snake"); row.appendChild(makeSelect(["up", "down", "left", "right", "random"], a.dir || "random", (v) => a.dir = v)); }
    else if (op === "give_shield") { addSpan("give shield +"); row.appendChild(makeNum(a.hits ?? 1, 1, 20, (v) => a.hits = v)); addSpan("hits"); }
    else if (op === "reverse_snake") { addSpan("reverse snake"); }
    else if (op === "set_wrap") { addSpan("wrap walls"); row.appendChild(makeSelect(["on", "off"], a.enabled ? "on" : "off", (v) => a.enabled = v === "on")); }
    else if (op === "spawn_random") { addSpan("spawn"); row.appendChild(makeSelect(["apple", "golden", "poison", "boost", "bomb", "wall", "portal"], a.kind || "apple", (v) => a.kind = v)); addSpan("randomly"); }
    else if (op === "spawn_xy") { addSpan("spawn"); row.appendChild(makeSelect(["apple", "golden", "poison", "boost", "bomb", "wall", "portal"], a.kind || "wall", (v) => a.kind = v)); addSpan("x:"); row.appendChild(makeNum(a.x ?? 5, 0, 31, (v) => a.x = v)); addSpan("y:"); row.appendChild(makeNum(a.y ?? 5, 0, 23, (v) => a.y = v)); }
    else if (op === "clear_objects") { addSpan("clear all"); row.appendChild(makeSelect(["all", "food", "walls", "bombs", "portals", "bots"], a.kind || "bombs", (v) => a.kind = v)); }
    else if (op === "spawn_bot") { addSpan("spawn"); row.appendChild(makeSelect(["easy", "aggressive"], a.ai || "easy", (v) => a.ai = v)); addSpan("bot"); row.appendChild(makeColor(a.color || "#f97316", (v) => a.color = v)); }
    else if (op === "set_theme") { addSpan("set theme"); row.appendChild(makeSelect(["neon", "forest", "lava", "ice", "retro", "void"], a.theme || "neon", (v) => a.theme = v)); }
    else if (op === "flash_screen") { addSpan("flash screen"); row.appendChild(makeColor(a.color || "#facc15", (v) => a.color = v)); }
    else if (op === "play_sound") { addSpan("play sound"); row.appendChild(makeSelect(["eat", "powerup", "boom", "win", "lose", "portal", "beep"], a.sound || "eat", (v) => a.sound = v)); }
    else if (op === "change_score") { addSpan("change score by"); row.appendChild(makeNum(a.delta ?? 1, -1000, 1000, (v) => a.delta = v)); }
    else if (op === "set_score") { addSpan("set score to"); row.appendChild(makeNum(a.value ?? 0, -10000, 100000, (v) => a.value = v)); }
    else if (op === "set_var") { addSpan("set var"); row.appendChild(makeTxt(a.name || "energy", "name", (v) => a.name = v)); addSpan("to"); row.appendChild(makeNum(a.value ?? 0, -10000, 10000, (v) => a.value = v)); }
    else if (op === "change_var") { addSpan("change var"); row.appendChild(makeTxt(a.name || "energy", "name", (v) => a.name = v)); addSpan("by"); row.appendChild(makeNum(a.delta ?? 1, -10000, 10000, (v) => a.delta = v)); }
    else if (op === "show_banner") { addSpan("show banner"); row.appendChild(makeTxt(a.text || "Nice!", "message", (v) => a.text = v)); }
    else if (op === "wait_ticks") { addSpan("wait"); row.appendChild(makeNum(a.ticks ?? 3, 1, 100, (v) => a.ticks = v)); addSpan("ticks"); }
    else if (op === "win_game") { addSpan("🏆 win game:"); row.appendChild(makeTxt(a.message || "You Win!", "message", (v) => a.message = v)); }
    else if (op === "lose_game") { addSpan("💥 game over:"); row.appendChild(makeTxt(a.message || "Game Over!", "message", (v) => a.message = v)); }
    else if (op === "repeat") { addSpan("repeat"); row.appendChild(makeNum(a.times ?? 3, 1, 25, (v) => a.times = v)); addSpan("times"); }
    else if (op === "if" || op === "if_else") {
      addSpan("if");
      if (!a.cond) a.cond = { op: "chance", pct: 30 };
      row.appendChild(renderCondPill(a.cond, (nc) => { a.cond = nc; renderScripts(); }));
      addSpan("then");
    }

    // Move up/down/delete controls
    const ctrls = document.createElement("div");
    ctrls.className = "sblock-controls";
    if (bIdx > 0) {
      const up = document.createElement("button");
      up.className = "mini-act"; up.textContent = "↑"; up.title = "Move up";
      up.onclick = () => { [list[bIdx - 1], list[bIdx]] = [list[bIdx], list[bIdx - 1]]; renderScripts(); };
      ctrls.appendChild(up);
    }
    if (bIdx < list.length - 1) {
      const dn = document.createElement("button");
      dn.className = "mini-act"; dn.textContent = "↓"; dn.title = "Move down";
      dn.onclick = () => { [list[bIdx + 1], list[bIdx]] = [list[bIdx], list[bIdx + 1]]; renderScripts(); };
      ctrls.appendChild(dn);
    }
    const del = document.createElement("button");
    del.className = "mini-act"; del.textContent = "✕"; del.title = "Remove block";
    del.onclick = () => { list.splice(bIdx, 1); renderScripts(); };
    ctrls.appendChild(del);
    row.appendChild(ctrls);
    el.appendChild(row);

    // C-block inner containers
    if (sp.c) {
      if (!Array.isArray(blk.body)) blk.body = [];
      const bodyBox = document.createElement("div");
      bodyBox.className = "c-body";
      bodyBox.appendChild(renderBlockListEl(blk.body, sIdx, [...path, bIdx, "body"]));
      el.appendChild(bodyBox);
      if (sp.hasElse) {
        if (!Array.isArray(blk.else_body)) blk.else_body = [];
        const elseLbl = document.createElement("div");
        elseLbl.className = "c-else-label"; elseLbl.textContent = "else";
        el.appendChild(elseLbl);
        const elseBox = document.createElement("div");
        elseBox.className = "c-body";
        elseBox.appendChild(renderBlockListEl(blk.else_body, sIdx, [...path, bIdx, "else"]));
        el.appendChild(elseBox);
      }
    }
    wrap.appendChild(el);
  });

  // Drop zone at end of list
  const dz = document.createElement("div");
  dz.className = "drop-zone";
  dz.textContent = "+ drop block here";
  dz.ondragover = (e) => { e.preventDefault(); dz.classList.add("over"); };
  dz.ondragleave = () => dz.classList.remove("over");
  dz.ondrop = (e) => {
    e.preventDefault(); e.stopPropagation();
    dz.classList.remove("over");
    if (!dragData) return;
    if (dragData.source === "palette") {
      if (dragData.isHat) {
        project.scripts.push({ id: "s" + Date.now(), hat: { op: dragData.op, args: deepClone(HAT_SPECS[dragData.op].defaults) }, blocks: [] });
        selectedScriptIdx = project.scripts.length - 1;
      } else {
        list.push(makeBlock(dragData.op));
      }
    } else if (dragData.source === "workspace") {
      if (dragData.list === list) {
        const [moved] = list.splice(dragData.idx, 1);
        list.push(moved);
      } else {
        const [moved] = dragData.list.splice(dragData.idx, 1);
        list.push(moved);
      }
    }
    dragData = null;
    renderScripts();
  };
  wrap.appendChild(dz);
  return wrap;
}

// Allow dropping hat blocks directly onto empty scripts canvas
$("scriptsCanvas").ondragover = (e) => { if (dragData && dragData.isHat) e.preventDefault(); };
$("scriptsCanvas").ondrop = (e) => {
  if (dragData && dragData.source === "palette" && dragData.isHat) {
    e.preventDefault();
    project.scripts.push({
      id: "s" + Date.now() + Math.floor(Math.random() * 99),
      hat: { op: dragData.op, args: deepClone(HAT_SPECS[dragData.op].defaults) },
      blocks: [],
    });
    selectedScriptIdx = project.scripts.length - 1;
    dragData = null;
    renderScripts();
  }
};

// ---- Save / Publish / Settings -------------------------------------------------------

async function saveProject(published) {
  if (!token) { openAuth("login"); return showToast("Log in to save or publish games."); }
  project.title = $("projTitle").value.trim() || "Untitled Snake Game";
  project.published = published;
  const payload = {
    title: project.title,
    description: project.description,
    tags: project.tags,
    config: project.config,
    scripts: project.scripts,
    published,
  };
  try {
    const saved = project.id
      ? await api(`/api/studio/games/${project.id}`, { method: "PUT", body: JSON.stringify(payload) })
      : await api("/api/studio/games", { method: "POST", body: JSON.stringify(payload) });
    project.id = saved.id;
    project.title = saved.title;
    project.published = saved.published;
    renderEditor();
    showToast(published ? `Published "${saved.title}" to the Community Hub!` : `Saved "${saved.title}" as a draft.`);
  } catch (e) {
    showToast(e.message, true);
  }
}

function openSettings() {
  $("cfgDesc").value = project.description || "";
  $("cfgWidth").value = project.config.width;
  $("cfgHeight").value = project.config.height;
  $("cfgTick").value = project.config.tick_ms;
  $("cfgTheme").value = project.config.theme;
  $("cfgColor").value = project.config.snake_color;
  $("cfgLen").value = project.config.start_length;
  $("cfgApples").value = project.config.start_apples;
  $("cfgGoal").value = project.config.goal_score;
  $("cfgWrap").checked = Boolean(project.config.wrap);
  const tw = $("cfgTagsWrap");
  tw.innerHTML = allTags.map((t) => `
    <button type="button" class="tag-pill ${(project.tags || []).includes(t) ? "active" : ""}" data-t="${t}">#${t}</button>
  `).join("");
  tw.querySelectorAll(".tag-pill").forEach((b) => {
    b.onclick = () => {
      const t = b.dataset.t;
      if (project.tags.includes(t)) project.tags = project.tags.filter((x) => x !== t);
      else if (project.tags.length < 4) project.tags.push(t);
      b.classList.toggle("active", project.tags.includes(t));
    };
  });
  $("settingsModal").classList.remove("hidden");
}

// ---- Wire UI Events ------------------------------------------------------------------

$("navHubBtn").onclick = () => switchView("hub");
$("navEditorBtn").onclick = () => switchView("editor");
$("navPlayBtn").onclick = () => { if (playingGame) switchView("play"); };

$("newBlankBtn").onclick = () => {
  if (templates.length) {
    editTemplate(0);
    project.title = "My Custom Snake Game";
    renderEditor();
  } else {
    switchView("editor");
  }
};

$("hubSearch").oninput = () => { clearTimeout($("hubSearch")._t); $("hubSearch")._t = setTimeout(loadHubGames, 200); };
$("hubSort").onchange = loadHubGames;
$("hubMineBtn").onclick = () => {
  if (!token) { openAuth("login"); return showToast("Log in to view your games."); }
  hubMine = !hubMine;
  $("hubMineBtn").classList.toggle("active", hubMine);
  loadHubGames();
};

$("projTitle").oninput = () => { project.title = $("projTitle").value; };
$("templatePicker").onchange = (e) => {
  const idx = e.target.value;
  if (idx !== "") { editTemplate(Number(idx)); e.target.value = ""; }
};
$("openSettingsBtn").onclick = openSettings;
$("closeSettingsBtn").onclick = () => $("settingsModal").classList.add("hidden");
$("applySettingsBtn").onclick = () => {
  project.description = $("cfgDesc").value.trim();
  project.config = {
    width: Number($("cfgWidth").value) || 18,
    height: Number($("cfgHeight").value) || 14,
    tick_ms: Number($("cfgTick").value) || 130,
    theme: $("cfgTheme").value,
    snake_color: $("cfgColor").value,
    start_length: Number($("cfgLen").value) || 3,
    start_apples: Number($("cfgApples").value) || 0,
    goal_score: Number($("cfgGoal").value) || 0,
    wrap: $("cfgWrap").checked,
  };
  $("settingsModal").classList.add("hidden");
  editorEngine.preview(project);
  showToast("Board settings updated.");
};

$("saveDraftBtn").onclick = () => saveProject(false);
$("publishBtn").onclick = () => saveProject(true);
$("deleteGameBtn").onclick = async () => {
  if (!project.id || !confirm(`Delete "${project.title}" permanently?`)) return;
  try {
    await api(`/api/studio/games/${project.id}`, { method: "DELETE" });
    project.id = null;
    showToast("Game deleted.");
    switchView("hub");
  } catch (e) { showToast(e.message, true); }
};
$("clearScriptsBtn").onclick = () => {
  if (!confirm("Clear all scripts in the workspace?")) return;
  project.scripts = [];
  renderScripts();
};

$("editorRunBtn").onclick = window.runEditorGame;
$("editorStopBtn").onclick = () => { editorEngine.stop(); $("editorOverlay").classList.add("hidden"); };
$("playRunBtn").onclick = window.startPlayGame;
$("playStopBtn").onclick = () => { playEngine.stop(); $("playOverlay").classList.add("hidden"); };

document.querySelectorAll(".dpad-btn").forEach((b) => {
  b.onclick = () => {
    if (!editorEngine.running) runEditorGame();
    if (b.dataset.dir) editorEngine.queueDir(b.dataset.dir);
    if (b.dataset.key) editorEngine.handleKey(b.dataset.key);
  };
});

$("playLikeBtn").onclick = async () => {
  if (!token) { openAuth("login"); return showToast("Log in to like games."); }
  if (!playingIsCommunity || !playingGame) return;
  try {
    const res = await api(`/api/studio/games/${playingGame.id}/like`, { method: "POST" });
    playingGame.likes = res.likes;
    playingGame.liked = res.liked;
    renderPlaySide();
  } catch (e) { showToast(e.message, true); }
};

$("playRemixBtn").onclick = () => {
  if (!playingGame) return;
  if (playingIsCommunity && playingGame.id) {
    remixCommunityGame(playingGame.id);
  } else {
    project = {
      id: null, title: `${playingGame.title} (Remix)`, description: playingGame.description,
      tags: deepClone(playingGame.tags || ["arcade"]), published: true,
      config: deepClone(playingGame.config), scripts: deepClone(playingGame.scripts),
    };
    switchView("editor");
  }
};

$("playEditBtn").onclick = () => {
  if (playingIsCommunity && playingGame && playingGame.id) openCommunityEdit(playingGame.id);
};

// Auth modal events
$("closeAuthBtn").onclick = () => $("authModal").classList.add("hidden");
document.querySelectorAll(".auth-tabs .tab-btn").forEach((b) => {
  b.onclick = () => openAuth(b.dataset.auth);
});
$("authForm").onsubmit = async (e) => {
  e.preventDefault();
  $("authError").textContent = "";
  try {
    const res = await api(authMode === "login" ? "/api/login" : "/api/register", {
      method: "POST",
      body: JSON.stringify({ username: $("authUser").value.trim(), password: $("authPass").value }),
    });
    token = res.token; username = res.username;
    localStorage.setItem(TOKEN_KEY, token); localStorage.setItem(USER_KEY, username);
    $("authModal").classList.add("hidden");
    $("authPass").value = "";
    renderAuthBar();
    showToast(`Logged in as ${username}!`);
    loadHubGames();
  } catch (err) { $("authError").textContent = err.message; }
};

// Boot
(async function init() {
  renderAuthBar();
  if (token) {
    try {
      const me = await api("/api/me");
      username = me.name;
      localStorage.setItem(USER_KEY, username);
      renderAuthBar();
    } catch {}
  }
  await loadTemplates();
  if (templates.length) {
    const t = deepClone(templates[0]);
    project.config = t.config;
    project.scripts = t.scripts;
    project.description = t.description;
  }
  loadHubGames();
})();
