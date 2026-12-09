/**
 * OpenSnake Studio Block-Driven Snake Game Engine.
 * Executes declarative Scratch-style block scripts safely with bounded step budgets.
 */

const THEMES = {
  neon:   { bg: "#090d1a", grid: "#13203b", wall: "#334155", wallBorder: "#64748b", text: "#e2e8f0" },
  forest: { bg: "#071a10", grid: "#103220", wall: "#3f6212", wallBorder: "#84cc16", text: "#ecfccb" },
  lava:   { bg: "#1a0806", grid: "#33120d", wall: "#7c2d12", wallBorder: "#f97316", text: "#ffedd5" },
  ice:    { bg: "#081626", grid: "#102d47", wall: "#0284c7", wallBorder: "#7dd3fc", text: "#e0f2fe" },
  retro:  { bg: "#0e1a08", grid: "#1b3310", wall: "#4d7c0f", wallBorder: "#a3e635", text: "#d9f99d" },
  void:   { bg: "#0d061c", grid: "#1f113d", wall: "#5b21b6", wallBorder: "#c084fc", text: "#f3e8ff" },
};

const DIRS = {
  up:    { x: 0, y: -1, opp: "down" },
  down:  { x: 0, y: 1,  opp: "up" },
  left:  { x: -1, y: 0, opp: "right" },
  right: { x: 1, y: 0,  opp: "left" },
};

class SoundFX {
  constructor() { this.ctx = null; }
  play(kind) {
    try {
      if (!this.ctx) this.ctx = new (window.AudioContext || window.webkitAudioContext)();
      const ctx = this.ctx;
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
    this.resetState({
      width: 18, height: 14, tick_ms: 130, wrap: false,
      theme: "neon", snake_color: "#22c55e", start_length: 3, start_apples: 2, goal_score: 0,
    }, []);
  }

  resetState(config, scripts) {
    this.cfg = { ...config };
    this.scripts = scripts || [];
    this.w = Math.max(8, Math.min(32, Number(this.cfg.width) || 18));
    this.h = Math.max(8, Math.min(24, Number(this.cfg.height) || 14));
    this.tickMs = Math.max(45, Math.min(400, Number(this.cfg.tick_ms) || 130));
    this.wrap = Boolean(this.cfg.wrap);
    this.theme = this.cfg.theme || "neon";
    this.snakeColor = this.cfg.snake_color || "#22c55e";
    this.goalScore = Math.max(0, Number(this.cfg.goal_score) || 0);

    const cx = Math.floor(this.w / 2);
    const cy = Math.floor(this.h / 2);
    const startLen = Math.max(2, Math.min(12, Number(this.cfg.start_length) || 3));
    this.snake = [];
    for (let i = 0; i < startLen; i++) {
      this.snake.push({ x: Math.max(0, cx - i), y: cy });
    }
    this.dir = "right";
    this.dirQueue = [];
    this.pendingGrow = 0;
    this.shield = 0;
    this.score = 0;
    this.tick = 0;
    this.elapsedMs = 0;
    this.over = false;
    this.won = false;
    this.endMessage = "";
    this.vars = {};
    this.objects = []; // {x, y, kind}
    this.bots = [];    // {body:[{x,y}], dir, ai, color, alive}
    this.flashColor = null;
    this.flashTicks = 0;
    this.threads = []; // waiting continuations: {wait, queue, scriptId}
    this.timerTrack = {}; // scriptId -> last trigger elapsed sec
    this.scoreTriggered = new Set();

    const startApples = Math.max(0, Math.min(15, Number(this.cfg.start_apples ?? 2)));
    for (let i = 0; i < startApples; i++) this.spawnObjectRandom("apple");
  }

  start(project) {
    this.stop();
    this.project = project;
    this.resetState(project.config, project.scripts);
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
    this.resetState(project.config, project.scripts);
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
    const dirMap = { arrowup: "up", w: "up", arrowdown: "down", s: "down", arrowleft: "left", a: "left", arrowright: "right", d: "right" };
    if (dirMap[k]) this.queueDir(dirMap[k]);
    const hatMap = {
      " ": "space", space: "space", shift: "shift",
      arrowup: "up", arrowdown: "down", arrowleft: "left", arrowright: "right",
      w: "w", a: "a", s: "s", d: "d",
    };
    if (hatMap[k]) {
      this.fireHat("on_key", { key: hatMap[k] });
      this.render();
      this.notifyHud();
    }
  }

  queueDir(d) {
    if (!DIRS[d]) return;
    const last = this.dirQueue.length ? this.dirQueue[this.dirQueue.length - 1] : this.dir;
    if (d !== last && DIRS[d].opp !== last && this.dirQueue.length < 3) {
      this.dirQueue.push(d);
    }
  }

  step() {
    this.tick++;
    this.elapsedMs += this.tickMs;
    if (this.flashTicks > 0) this.flashTicks--;

    // Advance waiting script threads
    const nextThreads = [];
    for (const th of this.threads) {
      th.wait--;
      if (th.wait <= 0) {
        this.runQueue(th.queue, th.scriptId);
      } else {
        nextThreads.push(th);
      }
    }
    this.threads = nextThreads;

    // Move player snake
    if (this.dirQueue.length) this.dir = this.dirQueue.shift();
    const head = this.snake[0];
    let nx = head.x + DIRS[this.dir].x;
    let ny = head.y + DIRS[this.dir].y;

    if (nx < 0 || nx >= this.w || ny < 0 || ny >= this.h) {
      if (this.wrap) {
        nx = (nx + this.w) % this.w;
        ny = (ny + this.h) % this.h;
      } else {
        this.handleCollision("edge", "Hit the arena edge!");
        if (this.over) return this.finishRender();
        return this.afterMove();
      }
    }

    // Check object collision at (nx, ny)
    const objIdx = this.objects.findIndex((o) => o.x === nx && o.y === ny);
    const obj = objIdx >= 0 ? this.objects[objIdx] : null;

    if (obj && obj.kind === "wall") {
      this.handleCollision("wall", "Crashed into a wall!");
      if (this.over) return this.finishRender();
      if (this.shield >= 0) this.objects.splice(objIdx, 1); // shield smashed the wall
    } else if (obj && obj.kind === "bomb") {
      this.objects.splice(objIdx, 1);
      SFX.play("boom");
      this.flashColor = "#ef4444";
      this.flashTicks = 2;
      this.handleCollision("bomb", "Hit a bomb!");
      if (this.over) return this.finishRender();
    }

    // Check bot collision
    const hitBot = this.bots.some((b) => b.alive && b.body.some((seg) => seg.x === nx && seg.y === ny));
    if (hitBot) {
      this.handleCollision("bot", "Collided with a rival snake!");
      if (this.over) return this.finishRender();
    }

    // Check self collision
    const bodyCheck = this.pendingGrow > 0 ? this.snake : this.snake.slice(0, -1);
    if (bodyCheck.some((seg) => seg.x === nx && seg.y === ny)) {
      this.handleCollision("self", "Ran into yourself!");
      if (this.over) return this.finishRender();
    }

    // Portal teleport
    if (obj && obj.kind === "portal") {
      const others = this.objects.filter((o) => o.kind === "portal" && (o.x !== nx || o.y !== ny));
      if (others.length) {
        const dest = others[Math.floor(Math.random() * others.length)];
        nx = dest.x;
        ny = dest.y;
        SFX.play("portal");
        this.flashColor = "#a855f7";
        this.flashTicks = 1;
      }
    }

    // Commit head move
    this.snake.unshift({ x: nx, y: ny });
    if (this.pendingGrow > 0) {
      this.pendingGrow--;
    } else {
      this.snake.pop();
    }

    // Food consumption
    if (obj && ["apple", "golden", "poison", "boost"].includes(obj.kind)) {
      const idxNow = this.objects.indexOf(obj);
      if (idxNow >= 0) this.objects.splice(idxNow, 1);
      if (obj.kind === "poison") {
        this.shrinkSnake(2);
        this.score = Math.max(0, this.score - 2);
        SFX.play("boom");
        this.flashColor = "#a855f7";
        this.flashTicks = 2;
      } else {
        this.pendingGrow += 1;
      }
      // If user didn't add any on_eat script, give default +1 score & respawn apple so blank games still play!
      const hasEatHat = this.scripts.some((s) => s.hat && s.hat.op === "on_eat");
      if (!hasEatHat && obj.kind !== "poison") {
        this.score += obj.kind === "golden" ? 5 : 1;
        SFX.play("eat");
        this.spawnObjectRandom("apple");
      } else {
        this.fireHat("on_eat", { food: obj.kind });
      }
    }

    this.afterMove();
  }

  afterMove() {
    if (this.over) return this.finishRender();
    this.stepBots();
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
    const hadHat = this.fireHat("on_hit", { target });
    if (this.over) return;
    if (this.shield > 0) {
      this.shield--;
      this.flashColor = "#38bdf8";
      this.flashTicks = 2;
      SFX.play("powerup");
      this.showBanner(`Shield absorbed ${target}! (${this.shield} left)`);
      return;
    }
    if (!hadHat) {
      SFX.play("lose");
      this.endGame(false, defaultMsg);
    } else {
      // Even if a custom on_hit script ran without calling win/lose, edge/self still ends game unless shielded
      if (target === "edge" || target === "self" || target === "wall" || target === "bomb" || target === "bot") {
        SFX.play("lose");
        this.endGame(false, defaultMsg);
      }
    }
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
      if (fIdx >= 0) {
        this.objects.splice(fIdx, 1);
        this.spawnObjectRandom("apple");
      } else {
        bot.body.pop();
      }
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
      if (++budget.ops > 400) {
        this.log("Step budget limit reached in tick");
        return;
      }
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
        if (this.evalCond(a.cond)) {
          queue.unshift(...(blk.body || []));
        }
      } else if (op === "if_else") {
        if (this.evalCond(a.cond)) {
          queue.unshift(...(blk.body || []));
        } else {
          queue.unshift(...(blk.else_body || []));
        }
      } else {
        this.execBlock(op, a);
      }
    }
  }

  evalCond(c) {
    if (!c) return false;
    const cmp = (l, op, r) => {
      if (op === ">") return l > r;
      if (op === "<") return l < r;
      if (op === ">=") return l >= r;
      if (op === "<=") return l <= r;
      return l === r;
    };
    if (c.op === "score_cmp") return cmp(this.score, c.cmp, Number(c.value) || 0);
    if (c.op === "length_cmp") return cmp(this.snake.length, c.cmp, Number(c.value) || 0);
    if (c.op === "time_cmp") return cmp(this.elapsedMs / 1000, c.cmp, Number(c.value) || 0);
    if (c.op === "var_cmp") return cmp(Number(this.vars[c.name] || 0), c.cmp, Number(c.value) || 0);
    if (c.op === "chance") return Math.random() * 100 < (Number(c.pct) || 0);
    if (c.op === "has_shield") return this.shield > 0;
    if (c.op === "count_cmp") {
      let n = 0;
      if (c.kind === "bots") n = this.bots.filter((b) => b.alive).length;
      else if (c.kind === "food") n = this.objects.filter((o) => ["apple", "golden", "poison", "boost"].includes(o.kind)).length;
      else if (c.kind === "walls") n = this.objects.filter((o) => o.kind === "wall").length;
      else if (c.kind === "bombs") n = this.objects.filter((o) => o.kind === "bomb").length;
      else if (c.kind === "portals") n = this.objects.filter((o) => o.kind === "portal").length;
      return cmp(n, c.cmp, Number(c.value) || 0);
    }
    return false;
  }

  execBlock(op, a) {
    if (op === "set_speed") this.tickMs = Math.max(45, Math.min(400, Number(a.ms) || 120));
    else if (op === "change_speed") this.tickMs = Math.max(45, Math.min(400, this.tickMs + (Number(a.delta) || 0)));
    else if (op === "grow") this.pendingGrow += Math.max(1, Math.min(20, Number(a.amount) || 1));
    else if (op === "shrink") this.shrinkSnake(Number(a.amount) || 1);
    else if (op === "set_snake_color") this.snakeColor = a.color || "#22c55e";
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
    } else if (op === "give_shield") this.shield = Math.min(20, this.shield + (Number(a.hits) || 1));
    else if (op === "reverse_snake") {
      if (this.snake.length >= 2) {
        this.snake.reverse();
        const dx = this.snake[0].x - this.snake[1].x;
        const dy = this.snake[0].y - this.snake[1].y;
        if (dx > 0) this.dir = "right";
        else if (dx < 0) this.dir = "left";
        else if (dy > 0) this.dir = "down";
        else if (dy < 0) this.dir = "up";
        this.dirQueue = [];
      }
    } else if (op === "set_wrap") this.wrap = Boolean(a.enabled);
    else if (op === "spawn_random") this.spawnObjectRandom(a.kind || "apple");
    else if (op === "spawn_xy") {
      const x = Math.max(0, Math.min(this.w - 1, Number(a.x) || 0));
      const y = Math.max(0, Math.min(this.h - 1, Number(a.y) || 0));
      this.objects.push({ x, y, kind: a.kind || "wall" });
    } else if (op === "clear_objects") {
      if (a.kind === "all") { this.objects = []; this.bots = []; }
      else if (a.kind === "food") this.objects = this.objects.filter((o) => !["apple", "golden", "poison", "boost"].includes(o.kind));
      else if (a.kind === "walls") this.objects = this.objects.filter((o) => o.kind !== "wall");
      else if (a.kind === "bombs") this.objects = this.objects.filter((o) => o.kind !== "bomb");
      else if (a.kind === "portals") this.objects = this.objects.filter((o) => o.kind !== "portal");
      else if (a.kind === "bots") this.bots = [];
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
    else if (op === "play_sound") SFX.play(a.sound || "eat");
    else if (op === "change_score") this.score += Number(a.delta) || 0;
    else if (op === "set_score") this.score = Number(a.value) || 0;
    else if (op === "set_var") this.vars[a.name || "v"] = Number(a.value) || 0;
    else if (op === "change_var") this.vars[a.name || "v"] = (Number(this.vars[a.name || "v"]) || 0) + (Number(a.delta) || 0);
    else if (op === "show_banner") this.showBanner(a.text || "");
    else if (op === "win_game") this.endGame(true, a.message || "You Win!");
    else if (op === "lose_game") this.endGame(false, a.message || "Game Over!");
  }

  shrinkSnake(amount) {
    for (let i = 0; i < amount && this.snake.length > 2; i++) this.snake.pop();
  }

  freeSpot() {
    const used = new Set();
    for (const s of this.snake) used.add(`${s.x},${s.y}`);
    for (const o of this.objects) used.add(`${o.x},${o.y}`);
    for (const b of this.bots) if (b.alive) for (const s of b.body) used.add(`${s.x},${s.y}`);
    for (let tries = 0; tries < 80; tries++) {
      const x = Math.floor(Math.random() * this.w);
      const y = Math.floor(Math.random() * this.h);
      if (!used.has(`${x},${y}`)) return { x, y };
    }
    return null;
  }

  spawnObjectRandom(kind) {
    if (this.objects.length >= 160) return;
    const sp = this.freeSpot();
    if (sp) this.objects.push({ x: sp.x, y: sp.y, kind });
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
        score: this.score,
        length: this.snake.length,
        tickMs: this.tickMs,
        shield: this.shield,
        timeSec: (this.elapsedMs / 1000).toFixed(1),
        vars: { ...this.vars },
      });
    }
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

    // Grid
    ctx.strokeStyle = th.grid;
    ctx.lineWidth = 1;
    for (let x = 0; x <= this.w; x++) {
      ctx.beginPath();
      ctx.moveTo(ox + x * cell + 0.5, oy);
      ctx.lineTo(ox + x * cell + 0.5, oy + this.h * cell);
      ctx.stroke();
    }
    for (let y = 0; y <= this.h; y++) {
      ctx.beginPath();
      ctx.moveTo(ox, oy + y * cell + 0.5);
      ctx.lineTo(ox + this.w * cell, oy + y * cell + 0.5);
      ctx.stroke();
    }

    // Objects
    for (const o of this.objects) {
      const px = ox + o.x * cell;
      const py = oy + o.y * cell;
      const pad = Math.max(2, Math.floor(cell * 0.14));
      if (o.kind === "wall") {
        ctx.fillStyle = th.wall;
        ctx.fillRect(px + 1, py + 1, cell - 2, cell - 2);
        ctx.strokeStyle = th.wallBorder;
        ctx.strokeRect(px + 2, py + 2, cell - 4, cell - 4);
      } else if (o.kind === "apple") {
        ctx.fillStyle = "#ef4444";
        ctx.beginPath();
        ctx.arc(px + cell / 2, py + cell / 2, cell * 0.36, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "#22c55e";
        ctx.fillRect(px + cell * 0.46, py + pad, cell * 0.14, cell * 0.18);
      } else if (o.kind === "golden") {
        ctx.fillStyle = "#facc15";
        ctx.beginPath();
        ctx.arc(px + cell / 2, py + cell / 2, cell * 0.38, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = "#fef08a";
        ctx.lineWidth = 2;
        ctx.stroke();
      } else if (o.kind === "poison") {
        ctx.fillStyle = "#a855f7";
        ctx.beginPath();
        ctx.arc(px + cell / 2, py + cell / 2, cell * 0.34, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "#0b1020";
        ctx.fillRect(px + cell * 0.35, py + cell * 0.45, cell * 0.3, cell * 0.12);
      } else if (o.kind === "boost") {
        ctx.fillStyle = "#38bdf8";
        ctx.beginPath();
        ctx.moveTo(px + cell / 2, py + pad);
        ctx.lineTo(px + cell - pad, py + cell / 2);
        ctx.lineTo(px + cell / 2, py + cell - pad);
        ctx.lineTo(px + pad, py + cell / 2);
        ctx.closePath();
        ctx.fill();
      } else if (o.kind === "bomb") {
        ctx.fillStyle = "#1e293b";
        ctx.beginPath();
        ctx.arc(px + cell / 2, py + cell / 2, cell * 0.36, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = "#ef4444";
        ctx.lineWidth = 2;
        ctx.stroke();
        ctx.fillStyle = "#f97316";
        ctx.fillRect(px + cell * 0.45, py + pad, cell * 0.14, cell * 0.18);
      } else if (o.kind === "portal") {
        ctx.strokeStyle = "#c084fc";
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.arc(px + cell / 2, py + cell / 2, cell * 0.34, 0, Math.PI * 2);
        ctx.stroke();
        ctx.fillStyle = "rgba(168,85,247,.35)";
        ctx.fill();
      }
    }

    // Bots
    for (const bot of this.bots) {
      if (!bot.alive) continue;
      this.drawSnake(ctx, bot.body, bot.color, bot.dir, cell, ox, oy, false);
    }

    // Player snake
    this.drawSnake(ctx, this.snake, this.snakeColor, this.dir, cell, ox, oy, this.shield > 0);

    // Screen flash
    if (this.flashTicks > 0 && this.flashColor) {
      ctx.fillStyle = this.flashColor;
      ctx.globalAlpha = 0.22;
      ctx.fillRect(0, 0, cw, ch);
      ctx.globalAlpha = 1;
    }
  }

  drawSnake(ctx, body, color, dir, cell, ox, oy, shielded) {
    for (let i = body.length - 1; i >= 0; i--) {
      const seg = body[i];
      const px = ox + seg.x * cell;
      const py = oy + seg.y * cell;
      const pad = i === 0 ? 1 : 2;
      ctx.fillStyle = color;
      ctx.globalAlpha = i === 0 ? 1 : Math.max(0.55, 1 - (i / (body.length + 6)) * 0.4);
      ctx.beginPath();
      ctx.roundRect(px + pad, py + pad, cell - pad * 2, cell - pad * 2, Math.max(3, cell * 0.22));
      ctx.fill();
      if (i === 0 && shielded) {
        ctx.strokeStyle = "#38bdf8";
        ctx.lineWidth = 2.5;
        ctx.stroke();
      }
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
