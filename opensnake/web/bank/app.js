const TOKEN_KEY = "opensnake_token";
const USER_KEY = "opensnake_user";

let token = localStorage.getItem(TOKEN_KEY) || "";
let username = localStorage.getItem(USER_KEY) || "";
let authMode = "login";
let activeVault = "savings";
let bankData = null;

const $ = (id) => document.getElementById(id);
const fmt = (n) => Math.round(Number(n) || 0).toLocaleString();

function showToast(msg, isErr = false) {
  const el = $("toast");
  el.textContent = msg;
  el.className = "toast" + (isErr ? " err" : "");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), 4000);
}

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  if (token) headers["Authorization"] = "Bearer " + token;
  const res = await fetch(path, { ...opts, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && token) {
      logout(false);
    }
    throw new Error(data.error || `Request failed (${res.status})`);
  }
  return data;
}

function fmtDuration(sec) {
  if (sec <= 0) return "Now";
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m`;
}

function fmtTime(iso) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

function renderAuthBar() {
  const bar = $("userBar");
  if (token && username) {
    bar.innerHTML = `
      <span class="user-pill">👤 ${escapeHtml(username)}</span>
      <button class="btn btn-ghost btn-sm" id="logoutBtn">Log Out</button>
    `;
    $("logoutBtn").onclick = () => logout(true);
    $("loggedOutCard").classList.add("hidden");
    $("bankApp").classList.remove("hidden");
  } else {
    bar.innerHTML = `<button class="btn btn-primary" id="openAuthBtn">Log In / Sign Up</button>`;
    $("openAuthBtn").onclick = () => openAuth("login");
    $("loggedOutCard").classList.remove("hidden");
    $("bankApp").classList.add("hidden");
  }
}

function escapeHtml(s) {
  return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function openAuth(mode = "login") {
  authMode = mode;
  $("authModal").classList.remove("hidden");
  $("authError").textContent = "";
  updateAuthTabs();
  $("authUser").focus();
}

function updateAuthTabs() {
  document.querySelectorAll(".auth-tabs .tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.auth === authMode);
  });
  $("authTitle").textContent = authMode === "login" ? "Log In to OpenSnake" : "Create OpenSnake Account";
  $("authSubmitBtn").textContent = authMode === "login" ? "Log In" : "Create Account";
}

async function logout(notifyServer = true) {
  if (notifyServer && token) {
    try { await api("/api/logout", { method: "POST" }); } catch {}
  }
  token = "";
  username = "";
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
  bankData = null;
  renderAuthBar();
}

async function loadBank() {
  if (!token) return;
  try {
    const me = await api("/api/me");
    username = me.name;
    localStorage.setItem(USER_KEY, username);
    bankData = await api("/api/bank");
    renderAuthBar();
    renderBank();
  } catch (e) {
    showToast(e.message, true);
  }
}

function renderBank() {
  if (!bankData) return;
  const d = bankData;
  const c = d.credit;

  $("garnishAlert").classList.toggle("hidden", !d.garnishing);

  $("walletVal").textContent = fmt(d.wallet);
  $("savingsVal").textContent = fmt(d.savings);
  $("hyVal").textContent = fmt(d.high_yield);
  $("savingsRateHint").textContent = `${(d.rates.savings_daily * 100).toFixed(1)}%/day · First ${fmt(d.rates.insured_cap)} insured`;
  $("hyLockHint").textContent = d.hy_lock_seconds > 0
    ? `${(d.rates.high_yield_daily * 100).toFixed(1)}%/day · Locked ${fmtDuration(d.hy_lock_seconds)} (10% early fee)`
    : `${(d.rates.high_yield_daily * 100).toFixed(1)}%/day · Unlocked · 100% Uninsured`;

  $("scoreTopVal").textContent = c.score;
  $("tierTopBadge").textContent = c.tier;
  $("tierTopBadge").style.background = c.color;
  $("tierTopBadge").style.color = "#04101f";
  $("creditTopHint").textContent = `Available credit: ${fmt(c.available_credit)} (${(c.daily_rate * 100).toFixed(1)}%/day)`;

  // Risk meter
  const r = d.risk;
  $("riskSummaryText").textContent = `${fmt(r.insured)} insured · ${fmt(r.at_risk)} at risk (${r.at_risk_pct}%)`;
  const safePct = r.total > 0 ? (r.insured / r.total) * 100 : 100;
  $("meterSafe").style.width = `${safePct}%`;
  $("meterRisk").style.width = `${100 - safePct}%`;
  $("totalInterestVal").textContent = fmt(d.total_interest_earned);
  $("totalLostVal").textContent = fmt(d.total_risk_lost);

  updateVaultNote();
  updateWithdrawPreview();

  // Credit gauge
  const pct = (c.score - c.min) / (c.max - c.min);
  const arcLen = 251.3;
  $("gaugeArc").style.strokeDashoffset = String(arcLen * (1 - Math.max(0, Math.min(1, pct))));
  $("gaugeArc").style.stroke = c.color;
  $("creditScoreVal").textContent = c.score;
  $("creditScoreVal").style.color = c.color;
  $("tierBadge").textContent = c.tier;
  $("tierBadge").style.background = c.color;
  $("tierBadge").style.color = "#04101f";

  const f = c.factors;
  $("fPay").textContent = `${f.payment_history}/100`;
  $("fPayBar").style.width = `${f.payment_history}%`;
  $("fUtil").textContent = `${f.utilization}/100`;
  $("fUtilBar").style.width = `${f.utilization}%`;
  $("fStand").textContent = `${f.account_standing}/100`;
  $("fStandBar").style.width = `${f.account_standing}%`;
  $("fExp").textContent = `${f.credit_experience}/100`;
  $("fExpBar").style.width = `${f.credit_experience}%`;
  $("creditStatsText").textContent =
    `On-time loans: ${c.stats.on_time_loans} · Late: ${c.stats.late_loans} · Defaults: ${c.stats.defaults} · Limit: ${fmt(c.max_loan)}`;

  if (c.starter_limited) {
    $("starterNote").classList.remove("hidden");
    $("starterNote").innerHTML = `Starter credit limit active (<strong>${fmt(c.max_loan)}</strong>). Earn 500+ gameplay points or repay a loan on time to unlock your full tier limit of <strong>${fmt(c.tier_max_loan)}</strong>!`;
  } else {
    $("starterNote").classList.add("hidden");
  }

  // Loan controls
  $("loanTerm").max = String(c.max_term_days);
  if (Number($("loanTerm").value) > c.max_term_days) $("loanTerm").value = String(c.max_term_days);
  $("loanTermLabel").textContent = $("loanTerm").value;
  $("loanAmount").max = String(Math.max(d.rates.min_loan, c.available_credit));
  updateLoanQuote();

  // Active loans
  const al = $("activeLoansList");
  if (!d.active_loans.length) {
    al.innerHTML = `<div class="empty-msg">No active loans. Borrow above to build your credit history!</div>`;
  } else {
    al.innerHTML = d.active_loans.map((ln) => `
      <div class="loan-item ${ln.overdue ? "overdue" : ""}">
        <div class="loan-top">
          <strong>Loan #${ln.id} · Owed: ${fmt(ln.total_owed)}</strong>
          <span class="badge" style="background:${ln.overdue ? "#ef4444" : "#38bdf8"};color:#04101f">${ln.status.toUpperCase()}</span>
        </div>
        <div class="loan-details">
          <span>Principal: ${fmt(ln.remaining_principal)}</span>
          <span>Interest: ${fmt(ln.accrued_interest)}</span>
          <span>Late fees: ${fmt(ln.late_fees)}</span>
          <span>Rate: ${(ln.daily_rate * 100).toFixed(1)}%/day</span>
          <span>${ln.seconds_left >= 0 ? "Due in " + fmtDuration(ln.seconds_left) : "Overdue by " + fmtDuration(-ln.seconds_left)}</span>
        </div>
        <div class="loan-repay-row">
          <input type="number" id="repayInput_${ln.id}" min="1" max="${ln.total_owed}" placeholder="Amount to repay">
          <button class="btn btn-secondary btn-sm" onclick="repayLoan(${ln.id}, false)">Pay Part</button>
          <button class="btn btn-primary btn-sm" onclick="repayLoan(${ln.id}, true)">Pay All (${fmt(ln.total_owed)})</button>
        </div>
      </div>
    `).join("");
  }

  // Past loans
  const pl = $("pastLoansList");
  if (!d.past_loans.length) {
    pl.innerHTML = `<div class="empty-msg">No completed loans yet.</div>`;
  } else {
    pl.innerHTML = d.past_loans.slice(0, 6).map((ln) => `
      <div class="tx-item">
        <div class="tx-left">
          <span>Loan #${ln.id} · Borrowed ${fmt(ln.principal)} (Paid ${fmt(ln.total_paid)})</span>
          <span class="tx-time">${ln.status} · Repaid ${fmtTime(ln.repaid_at)}</span>
        </div>
        <span class="badge">${ln.status === "repaid" ? "✓ On Time" : "Late"}</span>
      </div>
    `).join("");
  }

  // Transactions
  const txl = $("txList");
  if (!d.transactions.length) {
    txl.innerHTML = `<div class="empty-msg">No bank transactions yet.</div>`;
  } else {
    txl.innerHTML = d.transactions.map((t) => `
      <div class="tx-item">
        <div class="tx-left">
          <span>${escapeHtml(t.detail)}</span>
          <span class="tx-time">${escapeHtml(t.kind.toUpperCase())} · ${fmtTime(t.created)}</span>
        </div>
        <span class="tx-amt ${t.amount >= 0 ? "pos" : "neg"}">${t.amount >= 0 ? "+" : ""}${fmt(t.amount)}</span>
      </div>
    `).join("");
  }

  // Global risk events
  const evl = $("eventsList");
  if (!d.events.length) {
    evl.innerHTML = `<div class="empty-msg">No vault risk events have occurred yet. Events roll every 6 hours while deposits are held.</div>`;
  } else {
    evl.innerHTML = d.events.map((ev) => `
      <div class="event-item ${escapeHtml(ev.kind)}">
        <div class="event-title">
          <span>${escapeHtml(ev.title)}</span>
          <span class="tx-time">${fmtTime(ev.created)}</span>
        </div>
        <p class="event-desc">${escapeHtml(ev.description)} ${ev.affected ? `(${ev.affected} vault${ev.affected === 1 ? "" : "s"} impacted, net ${ev.total_impact >= 0 ? "+" : ""}${fmt(ev.total_impact)})` : ""}</p>
      </div>
    `).join("");
  }
}

function updateVaultNote() {
  if (!bankData) return;
  const note = $("vaultNote");
  if (activeVault === "savings") {
    note.className = "vault-note";
    note.innerHTML = `🛡️ <strong>Standard Savings:</strong> Earns <strong>${(bankData.rates.savings_daily * 100).toFixed(1)}%/day</strong>. Withdraw anytime with 0 fee. First <strong>${fmt(bankData.rates.insured_cap)}</strong> is 100% insured; anything above is exposed to vault heists &amp; flash crashes.`;
  } else {
    note.className = "vault-note warn";
    const lockTxt = bankData.hy_lock_seconds > 0
      ? `Currently locked for <strong>${fmtDuration(bankData.hy_lock_seconds)}</strong>.`
      : `Currently unlocked.`;
    note.innerHTML = `⚡ <strong>High-Yield Risk Vault:</strong> Earns <strong>${(bankData.rates.high_yield_daily * 100).toFixed(1)}%/day</strong>, but deposits lock for 48h (<strong>10% early-withdrawal penalty</strong>) and balances are <strong>100% uninsured</strong> during heists &amp; crashes! ${lockTxt}`;
  }
}

function updateWithdrawPreview() {
  if (!bankData) return;
  const amt = Number($("vaultAmount").value) || 0;
  const el = $("withdrawFeePreview");
  if (activeVault === "high_yield" && bankData.hy_lock_seconds > 0 && amt > 0) {
    const fee = Math.max(1, Math.round(amt * bankData.rates.high_yield_early_fee));
    el.textContent = `⚠️ Early withdrawal from locked High-Yield Vault incurs a 10% fee (${fmt(fee)} pts) — you'd receive ${fmt(Math.max(0, amt - fee))} pts.`;
  } else {
    el.textContent = "";
  }
}

function updateLoanQuote() {
  if (!bankData) return;
  const c = bankData.credit;
  const amt = Math.max(0, Number($("loanAmount").value) || 0);
  const term = Math.max(1, Number($("loanTerm").value) || 1);
  const fee = amt > 0 ? Math.max(10, Math.round(amt * bankData.rates.origination_fee)) : 0;
  const net = Math.max(0, amt - fee);
  const estInt = Math.ceil(amt * c.daily_rate * term);
  const totalRepay = amt + estInt;
  $("loanQuote").innerHTML = `
    <div>Daily Interest: <strong>${(c.daily_rate * 100).toFixed(1)}%/day</strong></div>
    <div>Origination Fee (2%): <strong>${fmt(fee)}</strong></div>
    <div>Cash to Wallet: <strong>${fmt(net)}</strong></div>
    <div>Est. Payoff (${term}d): <strong>${fmt(totalRepay)}</strong></div>
  `;
}

window.repayLoan = async function(loanId, full) {
  try {
    const amount = full ? "all" : Number($(`repayInput_${loanId}`).value);
    const res = await api("/api/bank/loan/repay", {
      method: "POST",
      body: JSON.stringify({ loan_id: loanId, amount }),
    });
    bankData = res;
    renderBank();
    showToast(res.closed
      ? `Loan #${loanId} paid off! Credit history ${res.credit_delta >= 0 ? "+" : ""}${res.credit_delta}.`
      : `Paid ${fmt(res.paid)} toward Loan #${loanId}.`);
  } catch (e) {
    showToast(e.message, true);
  }
};

// Event bindings
$("openAuthBtn").onclick = () => openAuth("login");
$("heroAuthBtn").onclick = () => openAuth("login");
$("closeAuthBtn").onclick = () => $("authModal").classList.add("hidden");
document.querySelectorAll(".auth-tabs .tab-btn").forEach((b) => {
  b.onclick = () => { authMode = b.dataset.auth; updateAuthTabs(); };
});

$("authForm").onsubmit = async (e) => {
  e.preventDefault();
  $("authError").textContent = "";
  try {
    const res = await api(authMode === "login" ? "/api/login" : "/api/register", {
      method: "POST",
      body: JSON.stringify({ username: $("authUser").value.trim(), password: $("authPass").value }),
    });
    token = res.token;
    username = res.username;
    localStorage.setItem(TOKEN_KEY, token);
    localStorage.setItem(USER_KEY, username);
    $("authModal").classList.add("hidden");
    $("authPass").value = "";
    await loadBank();
    showToast(`Welcome, ${username}!`);
  } catch (err) {
    $("authError").textContent = err.message;
  }
};

document.querySelectorAll(".vault-tabs .tab-btn").forEach((b) => {
  b.onclick = () => {
    activeVault = b.dataset.vault;
    document.querySelectorAll(".vault-tabs .tab-btn").forEach((x) => x.classList.toggle("active", x === b));
    updateVaultNote();
    updateWithdrawPreview();
  };
});

document.querySelectorAll(".quick-btn").forEach((b) => {
  b.onclick = () => {
    if (!bankData) return;
    const pct = Number(b.dataset.pct);
    const basis = Math.max(bankData.wallet, activeVault === "savings" ? bankData.savings : bankData.high_yield);
    $("vaultAmount").value = String(Math.max(100, Math.floor(basis * pct)));
    updateWithdrawPreview();
  };
});

$("vaultAmount").oninput = updateWithdrawPreview;
$("loanAmount").oninput = updateLoanQuote;
$("loanTerm").oninput = () => { $("loanTermLabel").textContent = $("loanTerm").value; updateLoanQuote(); };
$("refreshBtn").onclick = () => loadBank();

$("depositBtn").onclick = async () => {
  try {
    const amount = Number($("vaultAmount").value);
    const res = await api("/api/bank/deposit", {
      method: "POST",
      body: JSON.stringify({ amount, account: activeVault }),
    });
    bankData = res;
    renderBank();
    showToast(`Deposited ${fmt(res.deposited)} into ${activeVault === "savings" ? "Standard Savings" : "High-Yield Vault"}.`);
  } catch (e) {
    showToast(e.message, true);
  }
};

$("withdrawBtn").onclick = async () => {
  try {
    const amount = Number($("vaultAmount").value);
    const res = await api("/api/bank/withdraw", {
      method: "POST",
      body: JSON.stringify({ amount, account: activeVault }),
    });
    bankData = res;
    renderBank();
    showToast(res.fee
      ? `Withdrew ${fmt(res.withdrawn)} (early fee ${fmt(res.fee)}, received ${fmt(res.net)}).`
      : `Withdrew ${fmt(res.net)} to wallet.`);
  } catch (e) {
    showToast(e.message, true);
  }
};

$("applyLoanBtn").onclick = async () => {
  try {
    const amount = Number($("loanAmount").value);
    const term_days = Number($("loanTerm").value);
    const res = await api("/api/bank/loan/apply", {
      method: "POST",
      body: JSON.stringify({ amount, term_days }),
    });
    bankData = res;
    renderBank();
    showToast(`Loan #${res.loan_id} approved! ${fmt(res.disbursed)} disbursed to wallet.`);
  } catch (e) {
    showToast(e.message, true);
  }
};

renderAuthBar();
if (token) loadBank();
