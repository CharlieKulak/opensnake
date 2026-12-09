/**
 * OpenSnake Studio Block-Driven Game Engine.
 * Executes declarative Scratch-style block scripts safely with bounded step budgets.
 * Supports custom PNG sprites, synth sounds, movement modes, painted tiles,
 * projectiles, NPCs, branching dialogue, inventory, flags, and custom functions.
 */

const THEMES = {
  neon:   { bg: "#090d1a", grid: "#13203b", wall: "#334155", wallBorder: "#64748b", text: "#e2e8f0" },
  forest: { bg: "#071a10", grid: "#103220", wall: "#3f6212", wallBorder: "#84cc16", text: "#ecfccb" },
  lava:   { bg: "#1a0806", grid: "#33120d", wall: "#7c2d12", wallBorder: "#f97316", text: "#ffedd5" },
  ice:    { bg: "#081626", grid: "#102d47", wall: "#0284c7", wallBorder: "#7dd3fc", text: "#e0f2fe" },
  retro:  { bg: "#0e1a08", grid: "#1b3310", wall: "#4d7c0f", wallBorder: "#a3e635", text: "#d9f99d" },
  void:   { bg: "#0d061c", grid: "#1f113d", wall: "#5b21b6", wallBorder: "#c084fc", text: "#f3e8ff" },
};

const TILE_COLORS = {
  floor: null,
  grass: "rgba(34,197,94,0.22)",
  water: "rgba(56,189,248,0.34)",
  lava:  "rgba(249,115,22,0.36)",
  ice:   "rgba(186,230,253,0.32)",
  path:  "rgba(180,140,90,0.30)",
  sand:  "rgba(250,204,21,0.26)",
};

const DIRS = {
  up:    { x: 0, y: -1, opp: "down", left: "left", right: "right" },
  down:  { x: 0, y: 1,  opp: "up",   left: "right", right: "left" },
  left:  { x: -1, y: 0, opp: "right", left: "down", right: "up" },
  right: { x: 1, y: 0,  opp: "left",  left: "up", right: "down" },
};

class SoundFX {
  constructor() { this.ctx = null; }
  ensureCtx() {
    if (!this.ctx) this.ctx = new (window.AudioContext || window.webkitAudioContext)();
    return this.ctx;
  }
  playSynth(patch) {
    try {
      const ctx = this.ensureCtx();
      const base = ctx.currentTime;
      const waveMap = { sine: "sine", square: "square", triangle: "triangle", saw: "sawtooth" };
      for (const n of (patch.notes || [])) {
        const start = base + (Number(n.delay) || 0);
        const dur = Math.max(0.02, Number(n.dur) || 0.1);
        const gain = ctx.createGain();
        gain.connect(ctx.destination);
        const g = Math.max(0.01, Math.min(0.4, (Number(n.gain) || 0.25) * 0.45));
        gain.gain.setValueAtTime(g, start);
        gain.gain.exponentialRampToValueAtTime(0.001, start + dur);
        if (patch.wave === "noise") {
          const buf = ctx.createBuffer(1, Math.floor(ctx.sampleRate * dur), ctx.sampleRate);
          const data = buf.getChannelData(0);
          for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
          const src = ctx.createBufferSource();
          src.buffer = buf;
          src.connect(gain);
          src.start(start);
        } else {
          const osc = ctx.createOscillator();
          osc.type = waveMap[patch.wave] || "square";
          const f0 = Math.max(40, Number(n.freq) || 440);
          const f1 = Math.max(40, f0 + (Number(n.slide) || 0));
          osc.frequency.setValueAtTime(f0, start);
          if (f1 !== f0) osc.frequency.linearRampToValueAtTime(f1, start + dur);
          osc.connect(gain);
          osc.start(start);
          osc.stop(start + dur + 0.01);
        }
      }
    } catch {}
  }
  play(kind, customMap = null) {
    try {
      if (typeof kind === "string" && kind.startsWith("sfx:") && customMap) {
        const patch = customMap[kind.slice(4)];
        if (patch) return this.playSynth(patch);
      }
      const ctx = this.ensureCtx();
      const now = ctx.currentTime;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.connect(gain);
      gain.connect(ctx.destination);
      gain.gain.setValueAtTime(0.11, now);
      if (kind === "eat") {
        osc.type = "triangle";
        osc.frequency.setValueAtTime(520, now);
        osc.frequency.exponentialRampToValueAtTime(780, now + 0.08);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.1);
        osc.start(now); osc.stop(now + 0.1);
      } else if (kind === "powerup") {
        osc.type = "sine";
        osc.frequency.setValueAtTime(440, now);
        osc.frequency.setValueAtTime(660, now + 0.06);
        osc.frequency.setValueAtTime(880, now + 0.12);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.22);
        osc.start(now); osc.stop(now + 0.22);
      } else if (kind === "boom") {
        osc.type = "sawtooth";
        osc.frequency.setValueAtTime(140, now);
        osc.frequency.exponentialRampToValueAtTime(40, now + 0.22);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.24);
        osc.start(now); osc.stop(now + 0.24);
      } else if (kind === "portal") {
        osc.type = "sine";
        osc.frequency.setValueAtTime(280, now);
        osc.frequency.exponentialRampToValueAtTime(920, now + 0.16);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.18);
        osc.start(now); osc.stop(now + 0.18);
      } else if (kind === "win") {
        osc.type = "triangle";
        osc.frequency.setValueAtTime(523, now);
        osc.frequency.setValueAtTime(659, now + 0.09);
        osc.frequency.setValueAtTime(784, now + 0.18);
        osc.frequency.setValueAtTime(1046, now + 0.27);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.45);
        osc.start(now); osc.stop(now + 0.45);
      } else if (kind === "lose") {
        osc.type = "sawtooth";
        osc.frequency.setValueAtTime(260, now);
        osc.frequency.exponentialRampToValueAtTime(90, now + 0.35);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.38);
        osc.start(now); osc.stop(now + 0.38);
      } else {
        osc.type = "square";
        osc.frequency.setValueAtTime(600, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.07);
        osc.start(now); osc.stop(now + 0.07);
      }
    } catch {}
  }
}

const SFX = new SoundFX();

class StudioEngine {
  constructor(canvas, callbacks = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.cb = callbacks;
    this.running = false;
    this.timerId = null;
    this.project = null;
    this.spriteImages = {};
    this.customSounds = {};
    this.resetState({
      width: 18, height: 14, tick_ms: 130, wrap: false,
      theme: "neon", snake_color: "#22c55e", start_length: 3, start_apples: 2, goal_score: 0,
    }, [], {});
  }

  loadAssets(assets) {
    this.spriteImages = {};
    this.customSounds = {};
    for (const sp of (assets?.sprites || [])) {
      if (sp.id && sp.png) {
        const img = new Image();
        img.onload = () => this.render();
        img.src = sp.png.startsWith("data:") ? sp.png : `data:image/png;base64,${sp.png}`;
        this.spriteImages[sp.id] = img;
      }
    }
    for (const snd of (assets?.sounds || [])) {
      if (snd.id) this.customSounds[snd.id] = snd;
    }
  }

  resetState(config, scripts, assets) {
    this.cfg = { ...config };
    this.scripts = scripts || [];
    this.loadAssets(assets || {});
    this.w = Math.max(8, Math.min(40, Number(this.cfg.width) || 18));
    this.h = Math.max(8, Math.min(28, Number(this.cfg.height) || 14));
    this.tickMs = Math.max(45, Math.min(400, Number(this.cfg.tick_ms) || 130));
    this.wrap = Boolean(this.cfg.wrap);
    this.theme = this.cfg.theme || "neon";
    this.snakeColor = this.cfg.snake_color || "#22c55e";
    this.goalScore = Math.max(0, Number(this.cfg.goal_score) || 0);
    this.moveMode = this.cfg.move_mode || "snake";
    this.growOnEat = this.cfg.grow_on_eat !== false;
    this.allowReverse = Boolean(this.cfg.allow_reverse);
    this.solidEdges = Boolean(this.cfg.solid_edges);
    this.solidWalls = Boolean(this.cfg.solid_walls);
    this.headSprite = this.cfg.head_sprite || "";
    this.bodySprite = this.cfg.body_sprite || "";
    this.foodSprite = this.cfg.food_sprite || "";
    this.wallSprite = this.cfg.wall_sprite || "";

    const cx = Math.floor(this.w / 2);
    const cy = Math.floor(this.h / 2);
    const startLen = Math.max(1, Math.min(12, Number(this.cfg.start_length) || 3));
    this.snake = [];
    for (let i = 0; i < startLen; i++) {
      this.snake.push({ x: Math.max(0, cx - i), y: cy });
    }
    this.dir = "right";
    this.dirQueue = [];
    this.stepPending = false;
    this.pendingGrow = 0;
    this.shield = 0;
    this.score = 0;
    this.tick = 0;
    this.elapsedMs = 0;
    this.over = false;
    this.won = false;
    this.endMessage = "";
    this.vars = {};
    this.flags = {};
    this.items = {};
    this.tiles = {};
    for (const t of (this.cfg.initial_tiles || [])) {
      this.tiles[`${t.x},${t.y}`] = t.tile;
    }
    this.objects = (this.cfg.initial_objects || []).map((o) => ({ x: o.x, y: o.y, kind: o.kind, sprite: o.sprite || "" }));
    this.npcs = (this.cfg.initial_npcs || []).map((n) => ({
      ...n, hp: Number(n.hp) || 3, say: "", sayTicks: 0, patrolDir: 1,
    }));
    this.projectiles = [];
    this.dialogue = null;
    this.bots = [];
    this.flashColor = null;
    this.flashTicks = 0;
    this.threads = [];
    this.timerTrack = {};
    this.scoreTriggered = new Set();

    const startApples = Math.max(0, Math.min(15, Number(this.cfg.start_apples ?? 2)));
    for (let i = 0; i < startApples; i++) this.spawnObjectRandom("apple");
  }

  start(project) {
    this.stop();
    this.project = project;
    this.resetState(project.config, project.scripts, project.assets);
    this.running = true;
    this.fireHat("on_start");
    this.render();
    this.notifyHud();
    this.scheduleNext();
  }

  stop() {
    this.running = false;
    if (this.timerId) {
      clearTimeout(this.timerId);
      this.timerId = null;
    }
  }

  preview(project) {
    this.stop();
    this.project = project;
    this.resetState(project.config, project.scripts, project.assets);
    this.render();
    this.notifyHud();
  }

  scheduleNext() {
    if (!this.running || this.over) return;
    this.timerId = setTimeout(() => {
      if (!this.running || this.over) return;
      this.step();
      this.scheduleNext();
    }, this.tickMs);
  }

  handleKey(rawKey) {
    if (!this.running || this.over) return;
    const k = rawKey.toLowerCase();
    if (this.dialogue) {
      const choices = this.dialogue.choices || [];
      if (choices.length && ["1", "2", "3"].includes(k)) {
        const ch = choices[Number(k) - 1];
        if (ch) {
          this.dialogue = null;
          this.fireHat("on_dialogue_choice", { choice_id: ch.id });
        }
      } else if ((k === " " || k === "enter" || k === "e") && !choices.length) {
        this.dialogue = null;
      }
      this.render();
      this.notifyHud();
      return;
    }

    const dirMap = { arrowup: "up", w: "up", arrowdown: "down", s: "down", arrowleft: "left", a: "left", arrowright: "right", d: "right" };
    if (dirMap[k]) {
      if (this.moveMode === "car") {
        if (dirMap[k] === "left") this.queueDir(DIRS[this.dir].left);
        else if (dirMap[k] === "right") this.queueDir(DIRS[this.dir].right);
      } else {
        this.queueDir(dirMap[k]);
      }
      if (this.moveMode === "step" || this.moveMode === "free") {
        this.stepPending = true;
      }
    }
    if (k === "e" || k === "enter") {
      this.tryInteractNpc();
    }
    const hatMap = {
      " ": "space", space: "space", shift: "shift", e: "e", enter: "enter", q: "q",
      "1": "1", "2": "2", "3": "3",
      arrowup: "up", arrowdown: "down", arrowleft: "left", arrowright: "right",
      w: "w", a: "a", s: "s", d: "d",
    };
    if (hatMap[k]) {
      this.fireHat("on_key", { key: hatMap[k] });
      this.render();
      this.notifyHud();
    }
  }

  tryInteractNpc() {
    if (!this.snake.length) return;
    const h = this.snake[0];
    const npc = this.npcs.find((n) => Math.abs(n.x - h.x) + Math.abs(n.y - h.y) <= 1);
    if (!npc) return;
    const had = this.fireHat("on_interact", { npc_id: npc.id });
    if (!had && npc.dialogue) {
      this.dialogue = { speaker: npc.name, portrait: npc.sprite || "", text: npc.dialogue, choices: [] };
    }
  }

  queueDir(d) {
    if (!DIRS[d]) return;
    const last = this.dirQueue.length ? this.dirQueue[this.dirQueue.length - 1] : this.dir;
    const canRev = this.allowReverse || this.snake.length <= 1;
    if (d !== last && (canRev || DIRS[d].opp !== last) && this.dirQueue.length < 3) {
      this.dirQueue.push(d);
    } else if (d === last && (this.moveMode === "step" || this.moveMode === "free")) {
      this.stepPending = true;
    }
  }

  step() {
    if (this.dialogue) {
      this.render();
      return;
    }
    this.tick++;
    this.elapsedMs += this.tickMs;
    if (this.flashTicks > 0) this.flashTicks--;
    for (const n of this.npcs) {
      if (n.sayTicks > 0) n.sayTicks--;
    }

    const nextThreads = [];
    for (const th of this.threads) {
      th.wait--;
      if (th.wait <= 0) this.runQueue(th.queue, th.scriptId);
      else nextThreads.push(th);
    }
    this.threads = nextThreads;

    this.stepProjectiles();

    const shouldMove = (this.moveMode !== "step" && this.moveMode !== "free") || this.stepPending || this.dirQueue.length > 0;
    this.stepPending = false;
    if (shouldMove) {
      this.movePlayerOnce();
      if (this.over) return this.finishRender();
    }

    this.afterMove();
  }

  movePlayerOnce() {
    if (this.dirQueue.length) this.dir = this.dirQueue.shift();
    const head = this.snake[0];
    let nx = head.x + DIRS[this.dir].x;
    let ny = head.y + DIRS[this.dir].y;

    if (nx < 0 || nx >= this.w || ny < 0 || ny >= this.h) {
      if (this.wrap) {
        nx = (nx + this.w) % this.w;
        ny = (ny + this.h) % this.h;
      } else if (this.moveMode === "bounce") {
        this.dir = DIRS[this.dir].opp;
        return;
      } else if (this.solidEdges) {
        this.fireHat("on_hit", { target: "edge" });
        return;
      } else {
        this.handleCollision("edge", "Hit the arena edge!");
        return;
      }
    }

    const hitNpc = this.npcs.find((n) => n.x === nx && n.y === ny);
    if (hitNpc) {
      this.fireHat("on_npc_touch", { npc_id: hitNpc.id });
      if (hitNpc.solid) {
        const had = this.fireHat("on_interact", { npc_id: hitNpc.id });
        if (!had && hitNpc.dialogue && !this.dialogue) {
          this.dialogue = { speaker: hitNpc.name, portrait: hitNpc.sprite || "", text: hitNpc.dialogue, choices: [] };
        }
        return;
      }
    }

    const objIdx = this.objects.findIndex((o) => o.x === nx && o.y === ny);
    const obj = objIdx >= 0 ? this.objects[objIdx] : null;

    if (obj && obj.kind === "wall") {
      if (this.solidWalls) {
        this.fireHat("on_hit", { target: "wall" });
        return;
      }
      if (this.moveMode === "bounce") {
        this.dir = DIRS[this.dir].opp;
        return;
      }
      this.handleCollision("wall", "Crashed into a wall!");
      if (this.over) return;
      if (this.shield >= 0) this.objects.splice(objIdx, 1);
    } else if (obj && obj.kind === "bomb") {
      this.objects.splice(objIdx, 1);
      SFX.play("boom", this.customSounds);
      this.flashColor = "#ef4444";
      this.flashTicks = 2;
      this.handleCollision("bomb", "Hit a bomb!");
      if (this.over) return;
    }

    const hitBot = this.bots.some((b) => b.alive && b.body.some((seg) => seg.x === nx && seg.y === ny));
    if (hitBot) {
      this.handleCollision("bot", "Collided with a rival snake!");
      if (this.over) return;
    }

    if (this.snake.length > 1) {
      const bodyCheck = this.pendingGrow > 0 ? this.snake : this.snake.slice(0, -1);
      if (bodyCheck.some((seg) => seg.x === nx && seg.y === ny)) {
        this.handleCollision("self", "Ran into yourself!");
        if (this.over) return;
      }
    }

    if (obj && obj.kind === "portal") {
      const others = this.objects.filter((o) => o.kind === "portal" && (o.x !== nx || o.y !== ny));
      if (others.length) {
        const dest = others[Math.floor(Math.random() * others.length)];
        nx = dest.x;
        ny = dest.y;
        SFX.play("portal", this.customSounds);
        this.flashColor = "#a855f7";
        this.flashTicks = 1;
      }
    }

    this.snake.unshift({ x: nx, y: ny });
    if (this.pendingGrow > 0) this.pendingGrow--;
    else this.snake.pop();

    if (obj && ["apple", "golden", "poison", "boost"].includes(obj.kind)) {
      const idxNow = this.objects.indexOf(obj);
      if (idxNow >= 0) this.objects.splice(idxNow, 1);
      if (obj.kind === "poison") {
        this.shrinkSnake(2);
        this.score = Math.max(0, this.score - 2);
        SFX.play("boom", this.customSounds);
        this.flashColor = "#a855f7";
        this.flashTicks = 2;
      } else if (this.growOnEat) {
        this.pendingGrow += 1;
      }
      const hasEatHat = this.scripts.some((s) => s.hat && s.hat.op === "on_eat");
      if (!hasEatHat && obj.kind !== "poison") {
        this.score += obj.kind === "golden" ? 5 : 1;
        SFX.play("eat", this.customSounds);
        this.spawnObjectRandom("apple");
      } else {
        this.fireHat("on_eat", { food: obj.kind });
      }
    }
  }

  stepProjectiles() {
    const keep = [];
    for (const p of this.projectiles) {
      p.x += DIRS[p.dir].x;
      p.y += DIRS[p.dir].y;
      p.left--;
      if (p.x < 0 || p.x >= this.w || p.y < 0 || p.y >= this.h || p.left <= 0) continue;
      const wall = this.objects.find((o) => o.kind === "wall" && o.x === p.x && o.y === p.y);
      if (wall) { this.fireHat("on_projectile_hit", { target: "wall" }); continue; }
      const npc = this.npcs.find((n) => n.x === p.x && n.y === p.y);
      if (npc) {
        this.damageNpc(npc.id, p.damage || 1);
        this.fireHat("on_projectile_hit", { target: "npc" });
        continue;
      }
      const bot = this.bots.find((b) => b.alive && b.body.some((s) => s.x === p.x && s.y === p.y));
      if (bot) {
        bot.alive = false;
        this.fireHat("on_projectile_hit", { target: "bot" });
        continue;
      }
      keep.push(p);
    }
    this.projectiles = keep;
  }

  stepNpcs() {
    if (this.tick % 2 !== 0 || !this.snake.length) return;
    const h = this.snake[0];
    for (const n of this.npcs) {
      if (n.behavior === "idle") continue;
      let d = null;
      if (n.behavior === "wander") d = ["up", "down", "left", "right"][Math.floor(Math.random() * 4)];
      else if (n.behavior === "patrol") d = n.patrolDir > 0 ? "right" : "left";
      else if (n.behavior === "follow" || n.behavior === "chase") {
        d = Math.abs(h.x - n.x) >= Math.abs(h.y - n.y) ? (h.x > n.x ? "right" : "left") : (h.y > n.y ? "down" : "up");
      } else if (n.behavior === "flee") {
        d = Math.abs(h.x - n.x) >= Math.abs(h.y - n.y) ? (h.x > n.x ? "left" : "right") : (h.y > n.y ? "up" : "down");
      }
      if (!d) continue;
      const nx = n.x + DIRS[d].x;
      const ny = n.y + DIRS[d].y;
      if (nx < 0 || nx >= this.w || ny < 0 || ny >= this.h) {
        if (n.behavior === "patrol") n.patrolDir *= -1;
        continue;
      }
      if (this.objects.some((o) => o.kind === "wall" && o.x === nx && o.y === ny)) {
        if (n.behavior === "patrol") n.patrolDir *= -1;
        continue;
      }
      if (nx === h.x && ny === h.y) {
        this.fireHat("on_npc_touch", { npc_id: n.id });
        if (n.behavior === "chase") this.handleCollision("npc", `Caught by ${n.name}!`);
        continue;
      }
      n.x = nx;
      n.y = ny;
    }
  }

  damageNpc(id, amount) {
    const idx = this.npcs.findIndex((n) => id === "any" || n.id === id);
    if (idx < 0) return;
    this.npcs[idx].hp -= amount;
    if (this.npcs[idx].hp <= 0) {
      const deadId = this.npcs[idx].id;
      this.npcs.splice(idx, 1);
      this.fireHat("on_npc_defeat", { npc_id: deadId });
    }
  }

  afterMove() {
    if (this.over) return this.finishRender();
    this.stepBots();
    this.stepNpcs();
    this.fireHat("on_tick");
    this.checkTimers();
    this.checkScores();
    if (!this.over && this.goalScore > 0 && this.score >= this.goalScore) {
      this.endGame(true, `Goal of ${this.goalScore} reached!`);
    }
    this.finishRender();
  }

  finishRender() {
    this.render();
    this.notifyHud();
  }

  handleCollision(target, defaultMsg) {
    this.fireHat("on_hit", { target });
    if (this.over) return;
    if (this.shield > 0) {
      this.shield--;
      this.flashColor = "#38bdf8";
      this.flashTicks = 2;
      SFX.play("powerup", this.customSounds);
      this.showBanner(`Shield absorbed ${target}! (${this.shield} left)`);
      return;
    }
    SFX.play("lose", this.customSounds);
    this.endGame(false, defaultMsg);
  }

  endGame(won, message) {
    if (this.over) return;
    this.over = true;
    this.won = Boolean(won);
    this.endMessage = message || (won ? "You Win!" : "Game Over!");
    this.stop();
    if (this.cb.onGameOver) {
      this.cb.onGameOver({ won: this.won, score: this.score, message: this.endMessage, durationMs: Math.round(this.elapsedMs) });
    }
  }

  stepBots() {
    for (const bot of this.bots) {
      if (!bot.alive || !bot.body.length) continue;
      const head = bot.body[0];
      const candidates = ["up", "down", "left", "right"].filter((d) => DIRS[d].opp !== bot.dir);
      const foods = this.objects.filter((o) => ["apple", "golden", "boost"].includes(o.kind));
      const target = bot.ai === "aggressive" && this.snake.length
        ? this.snake[0]
        : (foods[0] || this.snake[0] || { x: Math.floor(this.w / 2), y: Math.floor(this.h / 2) });
      let bestDir = bot.dir;
      let bestScore = -1e9;
      for (const d of candidates) {
        let nx = head.x + DIRS[d].x;
        let ny = head.y + DIRS[d].y;
        if (this.wrap) { nx = (nx + this.w) % this.w; ny = (ny + this.h) % this.h; }
        if (nx < 0 || nx >= this.w || ny < 0 || ny >= this.h) continue;
        const blocked = this.objects.some((o) => (o.kind === "wall" || o.kind === "bomb") && o.x === nx && o.y === ny)
          || bot.body.some((s) => s.x === nx && s.y === ny);
        if (blocked) continue;
        const dist = Math.abs(nx - target.x) + Math.abs(ny - target.y);
        const sc = -dist + Math.random() * (bot.ai === "easy" ? 3.5 : 0.6);
        if (sc > bestScore) { bestScore = sc; bestDir = d; }
      }
      bot.dir = bestDir;
      let nx = head.x + DIRS[bot.dir].x;
      let ny = head.y + DIRS[bot.dir].y;
      if (this.wrap) { nx = (nx + this.w) % this.w; ny = (ny + this.h) % this.h; }
      if (nx < 0 || nx >= this.w || ny < 0 || ny >= this.h) { bot.alive = false; continue; }
      bot.body.unshift({ x: nx, y: ny });
      const fIdx = this.objects.findIndex((o) => o.x === nx && o.y === ny && ["apple", "golden"].includes(o.kind));
      if (fIdx >= 0) { this.objects.splice(fIdx, 1); this.spawnObjectRandom("apple"); }
      else bot.body.pop();
    }
  }

  checkTimers() {
    const sec = this.elapsedMs / 1000;
    for (const sc of this.scripts) {
      if (sc.hat && sc.hat.op === "on_timer") {
        const interval = Math.max(0.5, Number(sc.hat.args?.seconds) || 3);
        const last = this.timerTrack[sc.id] || 0;
        if (sec - last >= interval) {
          this.timerTrack[sc.id] = sec;
          this.pulse(sc.id);
          this.runQueue([...(sc.blocks || [])], sc.id);
        }
      }
    }
  }

  checkScores() {
    for (const sc of this.scripts) {
      if (sc.hat && sc.hat.op === "on_score") {
        const val = Number(sc.hat.args?.value) || 10;
        if (this.score >= val && !this.scoreTriggered.has(sc.id)) {
          this.scoreTriggered.add(sc.id);
          this.pulse(sc.id);
          this.runQueue([...(sc.blocks || [])], sc.id);
        }
      }
    }
  }

  fireHat(op, ctx = {}) {
    let matched = false;
    for (const sc of this.scripts) {
      if (!sc.hat || sc.hat.op !== op) continue;
      const args = sc.hat.args || {};
      if (op === "on_eat" && args.food !== "any" && args.food !== ctx.food) continue;
      if (op === "on_hit" && args.target !== ctx.target) continue;
      if (op === "on_key" && args.key !== ctx.key) continue;
      if ((op === "on_interact" || op === "on_npc_touch" || op === "on_npc_defeat") && args.npc_id !== "any" && args.npc_id !== ctx.npc_id) continue;
      if (op === "on_dialogue_choice" && args.choice_id !== ctx.choice_id) continue;
      if (op === "on_fn" && args.name !== ctx.name) continue;
      if (op === "on_projectile_hit" && args.target !== "any" && args.target !== ctx.target) continue;
      matched = true;
      this.pulse(sc.id);
      this.runQueue([...(sc.blocks || [])], sc.id);
      if (this.over) break;
    }
    return matched;
  }

  pulse(scriptId) {
    if (this.cb.onScriptPulse) this.cb.onScriptPulse(scriptId);
  }

  runQueue(queue, scriptId, budget = { ops: 0 }) {
    while (queue.length && !this.over) {
      if (++budget.ops > 400) return;
      const blk = queue.shift();
      const op = blk.op;
      const a = blk.args || {};
      if (op === "wait_ticks") {
        const w = Math.max(1, Math.min(100, Number(a.ticks) || 1));
        this.threads.push({ wait: w, queue, scriptId });
        return;
      } else if (op === "repeat") {
        const times = Math.max(1, Math.min(25, Number(a.times) || 1));
        const body = blk.body || [];
        const expanded = [];
        for (let i = 0; i < times; i++) expanded.push(...body);
        queue.unshift(...expanded);
      } else if (op === "if") {
        if (this.evalCond(a.cond)) queue.unshift(...(blk.body || []));
      } else if (op === "if_else") {
        queue.unshift(...(this.evalCond(a.cond) ? (blk.body || []) : (blk.else_body || [])));
      } else if (op === "call_fn") {
        this.fireHat("on_fn", { name: a.name || "" });
      } else {
        this.execBlock(op, a);
      }
    }
  }

  evalCond(c) {
    if (!c) return false;
    const cmp = (l, op, r) => (op === ">" ? l > r : op === "<" ? l < r : op === ">=" ? l >= r : op === "<=" ? l <= r : l === r);
    if (c.op === "score_cmp") return cmp(this.score, c.cmp, Number(c.value) || 0);
    if (c.op === "length_cmp") return cmp(this.snake.length, c.cmp, Number(c.value) || 0);
    if (c.op === "time_cmp") return cmp(this.elapsedMs / 1000, c.cmp, Number(c.value) || 0);
    if (c.op === "var_cmp") return cmp(Number(this.vars[c.name] || 0), c.cmp, Number(c.value) || 0);
    if (c.op === "chance") return Math.random() * 100 < (Number(c.pct) || 0);
    if (c.op === "has_shield") return this.shield > 0;
    if (c.op === "has_flag") return Boolean(this.flags[c.name]);
    if (c.op === "has_item") return cmp(Number(this.items[c.item] || 0), c.cmp || ">=", Number(c.value) || 1);
    if (c.op === "npc_exists") return c.npc_id === "any" ? this.npcs.length > 0 : this.npcs.some((n) => n.id === c.npc_id);
    if (c.op === "near_npc") {
      if (!this.snake.length) return false;
      const h = this.snake[0];
      const dist = Number(c.dist) || 2;
      return this.npcs.some((n) => (c.npc_id === "any" || n.id === c.npc_id) && (Math.abs(n.x - h.x) + Math.abs(n.y - h.y)) <= dist);
    }
    if (c.op === "count_cmp") {
      let n = 0;
      if (c.kind === "bots") n = this.bots.filter((b) => b.alive).length;
      else if (c.kind === "npcs") n = this.npcs.length;
      else if (c.kind === "food") n = this.objects.filter((o) => ["apple", "golden", "poison", "boost"].includes(o.kind)).length;
      else if (c.kind === "walls") n = this.objects.filter((o) => o.kind === "wall").length;
      else if (c.kind === "bombs") n = this.objects.filter((o) => o.kind === "bomb").length;
      else if (c.kind === "portals") n = this.objects.filter((o) => o.kind === "portal").length;
      return cmp(n, c.cmp, Number(c.value) || 0);
    }
    return false;
  }

  execBlock(op, a) {
    if (op === "set_move_mode") this.moveMode = a.mode || "snake";
    else if (op === "set_speed") this.tickMs = Math.max(45, Math.min(400, Number(a.ms) || 120));
    else if (op === "change_speed") this.tickMs = Math.max(45, Math.min(400, this.tickMs + (Number(a.delta) || 0)));
    else if (op === "grow") this.pendingGrow += Math.max(1, Math.min(20, Number(a.amount) || 1));
    else if (op === "shrink") this.shrinkSnake(Number(a.amount) || 1);
    else if (op === "set_snake_color") this.snakeColor = a.color || "#22c55e";
    else if (op === "set_player_sprite") { this.headSprite = a.head || ""; this.bodySprite = a.body || ""; }
    else if (op === "teleport_random") {
      const spot = this.freeSpot();
      if (spot && this.snake.length) { this.snake[0].x = spot.x; this.snake[0].y = spot.y; }
    } else if (op === "teleport_xy") {
      if (this.snake.length) {
        this.snake[0].x = Math.max(0, Math.min(this.w - 1, Number(a.x) || 0));
        this.snake[0].y = Math.max(0, Math.min(this.h - 1, Number(a.y) || 0));
      }
    } else if (op === "turn") {
      const d = a.dir === "random" ? ["up", "down", "left", "right"][Math.floor(Math.random() * 4)] : a.dir;
      this.queueDir(d);
    } else if (op === "dash") {
      const steps = Math.max(1, Math.min(8, Number(a.steps) || 3));
      for (let i = 0; i < steps && !this.over; i++) this.movePlayerOnce();
    } else if (op === "give_shield") this.shield = Math.min(20, this.shield + (Number(a.hits) || 1));
    else if (op === "reverse_snake") {
      if (this.snake.length >= 2) {
        this.snake.reverse();
        const dx = this.snake[0].x - this.snake[1].x;
        const dy = this.snake[0].y - this.snake[1].y;
        this.dir = dx > 0 ? "right" : dx < 0 ? "left" : dy > 0 ? "down" : "up";
        this.dirQueue = [];
      }
    } else if (op === "set_wrap") this.wrap = Boolean(a.enabled);
    else if (op === "set_solid_walls") this.solidWalls = Boolean(a.enabled);
    else if (op === "set_grow_on_eat") this.growOnEat = Boolean(a.enabled);
    else if (op === "shoot_projectile") {
      if (this.snake.length && this.projectiles.length < 24) {
        this.projectiles.push({
          x: this.snake[0].x, y: this.snake[0].y, dir: this.dir,
          color: a.color || "#38bdf8", sprite: a.sprite || "",
          left: Number(a.range) || 12, damage: Number(a.damage) || 1,
        });
      }
    } else if (op === "spawn_random") this.spawnObjectRandom(a.kind || "apple", a.sprite || "");
    else if (op === "spawn_xy") {
      this.objects.push({
        x: Math.max(0, Math.min(this.w - 1, Number(a.x) || 0)),
        y: Math.max(0, Math.min(this.h - 1, Number(a.y) || 0)),
        kind: a.kind || "wall", sprite: a.sprite || "",
      });
    } else if (op === "set_tile") {
      this.tiles[`${a.x},${a.y}`] = a.tile || "grass";
    } else if (op === "clear_tiles") {
      this.tiles = {};
    } else if (op === "clear_objects") {
      if (a.kind === "all") { this.objects = []; this.bots = []; this.npcs = []; this.projectiles = []; }
      else if (a.kind === "food") this.objects = this.objects.filter((o) => !["apple", "golden", "poison", "boost"].includes(o.kind));
      else if (a.kind === "walls") this.objects = this.objects.filter((o) => o.kind !== "wall");
      else if (a.kind === "bombs") this.objects = this.objects.filter((o) => o.kind !== "bomb");
      else if (a.kind === "portals") this.objects = this.objects.filter((o) => o.kind !== "portal");
      else if (a.kind === "bots") this.bots = [];
      else if (a.kind === "npcs") this.npcs = [];
      else if (a.kind === "projectiles") this.projectiles = [];
    } else if (op === "spawn_npc") {
      if (this.npcs.length < 24) {
        const existing = this.npcs.findIndex((n) => n.id === a.id);
        const npc = {
          id: a.id || `npc_${this.npcs.length + 1}`, name: a.name || "Villager",
          x: Math.max(0, Math.min(this.w - 1, Number(a.x) || 4)),
          y: Math.max(0, Math.min(this.h - 1, Number(a.y) || 4)),
          sprite: a.sprite || "", color: a.color || "#38bdf8",
          behavior: a.behavior || "idle", solid: a.solid !== false,
          hp: Number(a.hp) || 3, say: "", sayTicks: 0, patrolDir: 1,
        };
        if (existing >= 0) this.npcs[existing] = npc;
        else this.npcs.push(npc);
      }
    } else if (op === "move_npc") {
      const n = this.npcs.find((x) => x.id === a.id);
      if (n && this.snake.length) {
        let d = a.dir || "random";
        const h = this.snake[0];
        if (d === "random") d = ["up", "down", "left", "right"][Math.floor(Math.random() * 4)];
        else if (d === "toward_player") d = Math.abs(h.x - n.x) >= Math.abs(h.y - n.y) ? (h.x > n.x ? "right" : "left") : (h.y > n.y ? "down" : "up");
        else if (d === "away_player") d = Math.abs(h.x - n.x) >= Math.abs(h.y - n.y) ? (h.x > n.x ? "left" : "right") : (h.y > n.y ? "up" : "down");
        if (DIRS[d]) {
          n.x = Math.max(0, Math.min(this.w - 1, n.x + DIRS[d].x));
          n.y = Math.max(0, Math.min(this.h - 1, n.y + DIRS[d].y));
        }
      }
    } else if (op === "set_npc_behavior") {
      const n = this.npcs.find((x) => x.id === a.id);
      if (n) n.behavior = a.behavior || "wander";
    } else if (op === "set_npc_sprite") {
      const n = this.npcs.find((x) => x.id === a.id);
      if (n) n.sprite = a.sprite || "";
    } else if (op === "npc_say") {
      const n = this.npcs.find((x) => x.id === a.id);
      if (n) { n.say = a.text || ""; n.sayTicks = 24; }
    } else if (op === "damage_npc") {
      this.damageNpc(a.id || "any", Number(a.amount) || 1);
    } else if (op === "remove_npc") {
      this.npcs = this.npcs.filter((x) => x.id !== a.id);
    } else if (op === "show_dialogue") {
      this.dialogue = {
        speaker: a.speaker || "Narrator", portrait: a.portrait || "",
        text: a.text || "", choices: a.choices || [],
      };
    } else if (op === "close_dialogue") {
      this.dialogue = null;
    } else if (op === "spawn_bot") {
      if (this.bots.filter((b) => b.alive).length < 6) {
        const sp = this.freeSpot();
        if (sp) {
          this.bots.push({
            body: [{ x: sp.x, y: sp.y }, { x: Math.max(0, sp.x - 1), y: sp.y }, { x: Math.max(0, sp.x - 2), y: sp.y }],
            dir: "right", ai: a.ai || "easy", color: a.color || "#f97316", alive: true,
          });
        }
      }
    } else if (op === "set_theme") { if (THEMES[a.theme]) this.theme = a.theme; }
    else if (op === "flash_screen") { this.flashColor = a.color || "#facc15"; this.flashTicks = 2; }
    else if (op === "play_sound") SFX.play(a.sound || "eat", this.customSounds);
    else if (op === "change_score") this.score += Number(a.delta) || 0;
    else if (op === "set_score") this.score = Number(a.value) || 0;
    else if (op === "set_var") this.vars[a.name || "v"] = Number(a.value) || 0;
    else if (op === "change_var") this.vars[a.name || "v"] = (Number(this.vars[a.name || "v"]) || 0) + (Number(a.delta) || 0);
    else if (op === "set_flag") this.flags[a.name || "flag"] = Boolean(a.value);
    else if (op === "give_item") this.items[a.item || "key"] = (Number(this.items[a.item || "key"]) || 0) + (Number(a.amount) || 1);
    else if (op === "take_item") this.items[a.item || "key"] = Math.max(0, (Number(this.items[a.item || "key"]) || 0) - (Number(a.amount) || 1));
    else if (op === "show_banner") this.showBanner(a.text || "");
    else if (op === "win_game") this.endGame(true, a.message || "You Win!");
    else if (op === "lose_game") this.endGame(false, a.message || "Game Over!");
  }

  shrinkSnake(amount) {
    const minLen = this.moveMode === "snake" ? 2 : 1;
    for (let i = 0; i < amount && this.snake.length > minLen; i++) this.snake.pop();
  }

  freeSpot() {
    const used = new Set();
    for (const s of this.snake) used.add(`${s.x},${s.y}`);
    for (const o of this.objects) used.add(`${o.x},${o.y}`);
    for (const n of this.npcs) used.add(`${n.x},${n.y}`);
    for (const b of this.bots) if (b.alive) for (const s of b.body) used.add(`${s.x},${s.y}`);
    for (let tries = 0; tries < 80; tries++) {
      const x = Math.floor(Math.random() * this.w);
      const y = Math.floor(Math.random() * this.h);
      if (!used.has(`${x},${y}`)) return { x, y };
    }
    return null;
  }

  spawnObjectRandom(kind, sprite = "") {
    if (this.objects.length >= 160) return;
    const sp = this.freeSpot();
    if (sp) this.objects.push({ x: sp.x, y: sp.y, kind, sprite });
  }

  showBanner(text) {
    this.log(text);
    if (this.cb.onBanner) this.cb.onBanner(text);
  }

  log(msg) {
    if (this.cb.onLog) this.cb.onLog(msg);
  }

  notifyHud() {
    if (this.cb.onHud) {
      this.cb.onHud({
        score: this.score, length: this.snake.length, tickMs: this.tickMs,
        shield: this.shield, timeSec: (this.elapsedMs / 1000).toFixed(1),
        vars: { ...this.vars, ...this.items },
      });
    }
  }

  drawSprite(ctx, id, px, py, cell) {
    const img = id && this.spriteImages[id];
    if (img && img.complete && img.naturalWidth > 0) {
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(img, px + 1, py + 1, cell - 2, cell - 2);
      return true;
    }
    return false;
  }

  render() {
    const ctx = this.ctx;
    const cw = this.canvas.width;
    const ch = this.canvas.height;
    const th = THEMES[this.theme] || THEMES.neon;
    ctx.fillStyle = th.bg;
    ctx.fillRect(0, 0, cw, ch);

    const cell = Math.floor(Math.min(cw / this.w, ch / this.h));
    const ox = Math.floor((cw - cell * this.w) / 2);
    const oy = Math.floor((ch - cell * this.h) / 2);

    // Painted Tiles
    for (const [k, tname] of Object.entries(this.tiles)) {
      const col = TILE_COLORS[tname];
      if (!col) continue;
      const [tx, ty] = k.split(",").map(Number);
      ctx.fillStyle = col;
      ctx.fillRect(ox + tx * cell, oy + ty * cell, cell, cell);
    }

    // Grid
    ctx.strokeStyle = th.grid;
    ctx.lineWidth = 1;
    for (let x = 0; x <= this.w; x++) {
      ctx.beginPath(); ctx.moveTo(ox + x * cell + 0.5, oy); ctx.lineTo(ox + x * cell + 0.5, oy + this.h * cell); ctx.stroke();
    }
    for (let y = 0; y <= this.h; y++) {
      ctx.beginPath(); ctx.moveTo(ox, oy + y * cell + 0.5); ctx.lineTo(ox + this.w * cell, oy + y * cell + 0.5); ctx.stroke();
    }

    // Objects
    for (const o of this.objects) {
      const px = ox + o.x * cell;
      const py = oy + o.y * cell;
      const spId = o.sprite || (o.kind === "wall" ? this.wallSprite : (o.kind === "apple" ? this.foodSprite : ""));
      if (this.drawSprite(ctx, spId, px, py, cell)) continue;
      const pad = Math.max(2, Math.floor(cell * 0.14));
      if (o.kind === "wall") {
        ctx.fillStyle = th.wall; ctx.fillRect(px + 1, py + 1, cell - 2, cell - 2);
        ctx.strokeStyle = th.wallBorder; ctx.strokeRect(px + 2, py + 2, cell - 4, cell - 4);
      } else if (o.kind === "apple") {
        ctx.fillStyle = "#ef4444"; ctx.beginPath(); ctx.arc(px + cell / 2, py + cell / 2, cell * 0.36, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = "#22c55e"; ctx.fillRect(px + cell * 0.46, py + pad, cell * 0.14, cell * 0.18);
      } else if (o.kind === "golden") {
        ctx.fillStyle = "#facc15"; ctx.beginPath(); ctx.arc(px + cell / 2, py + cell / 2, cell * 0.38, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = "#fef08a"; ctx.lineWidth = 2; ctx.stroke();
      } else if (o.kind === "poison") {
        ctx.fillStyle = "#a855f7"; ctx.beginPath(); ctx.arc(px + cell / 2, py + cell / 2, cell * 0.34, 0, Math.PI * 2); ctx.fill();
      } else if (o.kind === "boost") {
        ctx.fillStyle = "#38bdf8"; ctx.beginPath();
        ctx.moveTo(px + cell / 2, py + pad); ctx.lineTo(px + cell - pad, py + cell / 2);
        ctx.lineTo(px + cell / 2, py + cell - pad); ctx.lineTo(px + pad, py + cell / 2); ctx.closePath(); ctx.fill();
      } else if (o.kind === "bomb") {
        ctx.fillStyle = "#1e293b"; ctx.beginPath(); ctx.arc(px + cell / 2, py + cell / 2, cell * 0.36, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = "#ef4444"; ctx.lineWidth = 2; ctx.stroke();
      } else if (o.kind === "portal") {
        ctx.strokeStyle = "#c084fc"; ctx.lineWidth = 3; ctx.beginPath(); ctx.arc(px + cell / 2, py + cell / 2, cell * 0.34, 0, Math.PI * 2); ctx.stroke();
      }
    }

    // NPCs
    for (const n of this.npcs) {
      const px = ox + n.x * cell;
      const py = oy + n.y * cell;
      if (!this.drawSprite(ctx, n.sprite, px, py, cell)) {
        ctx.fillStyle = n.color || "#38bdf8";
        ctx.beginPath(); ctx.arc(px + cell / 2, py + cell / 2, cell * 0.38, 0, Math.PI * 2); ctx.fill();
      }
      ctx.fillStyle = "#f8fafc";
      ctx.font = "bold 10px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(n.name, px + cell / 2, py - 3);
      if (n.say && n.sayTicks > 0) {
        ctx.fillStyle = "rgba(15,23,42,0.9)";
        const tw = Math.min(180, ctx.measureText(n.say).width + 14);
        ctx.fillRect(px + cell / 2 - tw / 2, py - 26, tw, 18);
        ctx.fillStyle = "#fde047";
        ctx.fillText(n.say, px + cell / 2, py - 14);
      }
    }

    // Projectiles
    for (const p of this.projectiles) {
      const px = ox + p.x * cell;
      const py = oy + p.y * cell;
      if (!this.drawSprite(ctx, p.sprite, px, py, cell)) {
        ctx.fillStyle = p.color || "#38bdf8";
        ctx.beginPath(); ctx.arc(px + cell / 2, py + cell / 2, cell * 0.22, 0, Math.PI * 2); ctx.fill();
      }
    }

    for (const bot of this.bots) {
      if (bot.alive) this.drawSnake(ctx, bot.body, bot.color, bot.dir, cell, ox, oy, false, "", "");
    }
    this.drawSnake(ctx, this.snake, this.snakeColor, this.dir, cell, ox, oy, this.shield > 0, this.headSprite, this.bodySprite);

    if (this.flashTicks > 0 && this.flashColor) {
      ctx.fillStyle = this.flashColor; ctx.globalAlpha = 0.22; ctx.fillRect(0, 0, cw, ch); ctx.globalAlpha = 1;
    }

    // Dialogue box overlay
    if (this.dialogue) {
      const bh = 112;
      const bx = 18, by = ch - bh - 14, bw = cw - 36;
      ctx.fillStyle = "rgba(10,16,28,0.94)";
      ctx.fillRect(bx, by, bw, bh);
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 2;
      ctx.strokeRect(bx, by, bw, bh);
      let tx = bx + 16;
      if (this.dialogue.portrait && this.drawSprite(ctx, this.dialogue.portrait, bx + 12, by + 16, 76)) {
        tx = bx + 100;
      }
      ctx.textAlign = "left";
      ctx.fillStyle = "#fde047";
      ctx.font = "bold 14px sans-serif";
      ctx.fillText(this.dialogue.speaker, tx, by + 24);
      ctx.fillStyle = "#f1f5f9";
      ctx.font = "13px sans-serif";
      ctx.fillText(this.dialogue.text.slice(0, 88), tx, by + 48);
      const chs = this.dialogue.choices || [];
      ctx.fillStyle = "#38bdf8";
      ctx.font = "bold 12px sans-serif";
      if (chs.length) {
        ctx.fillText(chs.map((c, i) => `[${i + 1}] ${c.label}`).join("   "), tx, by + 88);
      } else {
        ctx.fillText("Press SPACE or ENTER to continue...", tx, by + 88);
      }
    }
  }

  drawSnake(ctx, body, color, dir, cell, ox, oy, shielded, headSprite, bodySprite) {
    for (let i = body.length - 1; i >= 0; i--) {
      const seg = body[i];
      const px = ox + seg.x * cell;
      const py = oy + seg.y * cell;
      const sp = i === 0 ? headSprite : bodySprite;
      if (this.drawSprite(ctx, sp, px, py, cell)) {
        if (i === 0 && shielded) { ctx.strokeStyle = "#38bdf8"; ctx.lineWidth = 2.5; ctx.strokeRect(px + 1, py + 1, cell - 2, cell - 2); }
        continue;
      }
      const pad = i === 0 ? 1 : 2;
      ctx.fillStyle = color;
      ctx.globalAlpha = i === 0 ? 1 : Math.max(0.55, 1 - (i / (body.length + 6)) * 0.4);
      ctx.beginPath();
      ctx.roundRect(px + pad, py + pad, cell - pad * 2, cell - pad * 2, Math.max(3, cell * 0.22));
      ctx.fill();
      if (i === 0 && shielded) { ctx.strokeStyle = "#38bdf8"; ctx.lineWidth = 2.5; ctx.stroke(); }
      ctx.globalAlpha = 1;
      if (i === 0) {
        ctx.fillStyle = "#fff";
        const ex1 = dir === "left" ? 0.28 : dir === "right" ? 0.72 : 0.32;
        const ey1 = dir === "up" ? 0.28 : dir === "down" ? 0.72 : 0.32;
        const ex2 = dir === "left" ? 0.28 : dir === "right" ? 0.72 : 0.68;
        const ey2 = dir === "up" ? 0.28 : dir === "down" ? 0.72 : 0.68;
        ctx.beginPath();
        ctx.arc(px + cell * ex1, py + cell * ey1, Math.max(2, cell * 0.1), 0, Math.PI * 2);
        ctx.arc(px + cell * ex2, py + cell * ey2, Math.max(2, cell * 0.1), 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }
}

window.StudioEngine = StudioEngine;
