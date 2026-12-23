const $ = (id) => document.getElementById(id);
let state = null;
let adminData = null;
let token = sessionStorage.getItem("adminToken") || "";

const themeToggle = $("themeToggle");
const root = document.documentElement;
const savedTheme = localStorage.getItem("trackerTheme");
function setTheme(theme) {
  root.dataset.theme = theme;
  const dark = theme === "dark";
  themeToggle.setAttribute("aria-label", `Switch to ${dark ? "light" : "dark"} mode`);
  themeToggle.querySelector(".theme-label").textContent = `${dark ? "Light" : "Dark"} mode`;
  document.querySelector('meta[name="theme-color"]').content = dark ? "#0e0e0e" : "#f4f3ef";
}

setTheme(savedTheme || "dark");
themeToggle.addEventListener("click", () => {
  const theme = root.dataset.theme === "dark" ? "light" : "dark";
  setTheme(theme);
  localStorage.setItem("trackerTheme", theme);
});

const menuToggle = $("menuToggle");
const siteNav = $("siteNav");
function closeMenu() {
  siteNav.classList.remove("open");
  menuToggle.setAttribute("aria-expanded", "false");
  menuToggle.setAttribute("aria-label", "Open navigation");
}
menuToggle.addEventListener("click", () => {
  const open = menuToggle.getAttribute("aria-expanded") !== "true";
  siteNav.classList.toggle("open", open);
  menuToggle.setAttribute("aria-expanded", String(open));
  menuToggle.setAttribute("aria-label", open ? "Close navigation" : "Open navigation");
});
siteNav.addEventListener("click", (event) => {
  if (event.target.closest("a")) closeMenu();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeMenu();
});

const sections = [...document.querySelectorAll("main > section[id]")];
let observeBranches = () => {
  document.querySelectorAll(".branch").forEach((branch) => branch.classList.add("is-visible"));
};
if ("IntersectionObserver" in window) {
  const branchObserver = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        entry.target.classList.add("is-visible");
        branchObserver.unobserve(entry.target);
      }
    });
  }, { rootMargin: "0px 0px -12% 0px", threshold: 0 });
  observeBranches = () => {
    document.querySelectorAll(".branch:not(.is-visible)").forEach((branch) => branchObserver.observe(branch));
  };

  const revealObserver = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        entry.target.classList.add("is-visible");
        revealObserver.unobserve(entry.target);
      }
    });
  }, { rootMargin: "0px 0px -14% 0px", threshold: 0 });
  sections.slice(1).forEach((section) => revealObserver.observe(section));

  const navObserver = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (!entry.isIntersecting) return;
      document.querySelectorAll(".site-nav a").forEach((link) => {
        link.classList.toggle("active", link.hash === `#${entry.target.id}`);
      });
    });
  }, { threshold: .35 });
  [...sections, $("adminCard")].forEach((section) => navObserver.observe(section));
} else {
  sections.forEach((section) => section.classList.add("is-visible"));
}

const fmt = (iso, tz) => iso ? new Intl.DateTimeFormat("en-GB", {
  dateStyle: "medium", timeStyle: "short", timeZone: tz || "Asia/Dhaka" }).format(new Date(iso)) : "—";
const dateLabel = (iso) => {
  const [y, m, d] = String(iso).split("-").map(Number);
  if (!y || !m || !d) return iso;
  return new Date(y, m - 1, d).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
};
const priceText = (lo, hi) => {
  lo = Number(lo) || 0; hi = Number(hi) || 0;
  if (!lo) return "";
  if (!hi) hi = lo;
  return lo === hi ? `BDT ${lo}` : `BDT ${lo}\u2013${hi}`;
};
const LABEL = { LIVE: "LIVE", NOT_LIVE: "NOT LIVE YET", NOT_LISTED: "NOT LISTED" };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

async function api(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { "Content-Type": "application/json", "X-Admin-Token": token, ...(opts.headers || {}) } });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || r.statusText);
  return data;
}

async function load() {
  try {
    state = await (await fetch("/api/status")).json();
    render();
  } catch { $("pulse").textContent = "Server unreachable — retrying…"; }
}

function render() {
  const s = state, tz = s.timezone;
  $("movieTitle").textContent = s.movie.title;
  $("lastChecked").textContent = fmt(s.last_checked, tz);
  $("nextCheck").textContent = fmt(s.next_check, tz);
  $("interval").textContent = `Every ${s.interval_minutes} min`;
  $("updateEvery").textContent = `Every check (${s.interval_minutes} min)`;
  $("updateSub").textContent = "sent after each scan";
  $("rcount").textContent = s.recipients_count;
  $("branchCount").textContent = `${s.branches.length} monitored`;
  $("pulse").textContent = s.last_check_ok === false ? "Last check failed — will retry" : "Monitoring 24/7 on the server";

  const price = s.price_range ? priceText(s.price_range.min, s.price_range.max) : "";
  const dates = (s.default_dates || []).map(dateLabel).join(", ");
  $("targetLabel").textContent = `Tracking ${dates || "upcoming dates"}${price ? ` · tickets ${price}` : ""}`;
  $("targetSub").textContent = `2D and 3D shows count. Email sent after each scan.`;

  const link = $("officialLink");
  if (s.movie.page_url) { link.href = s.movie.page_url; link.hidden = false; }

  const poster = $("posterImage");
  const posterWrap = $("moviePoster");
  const posterFallback = $("posterFallback");
  const posterUrl = s.movie.found_on_site ? s.movie.poster_url : null;
  if (posterUrl) {
    poster.alt = `${s.movie.title} poster`;
    poster.onerror = () => {
      if (poster.getAttribute("src") === posterUrl) {
        poster.hidden = true;
        posterFallback.hidden = false;
      }
    };
    if (poster.getAttribute("src") !== posterUrl) poster.src = posterUrl;
    poster.hidden = false;
    posterFallback.hidden = true;
    posterWrap.hidden = false;
    $("overview").classList.add("has-poster");
  } else {
    poster.removeAttribute("src");
    poster.hidden = true;
    posterFallback.hidden = true;
    posterWrap.hidden = true;
    $("overview").classList.remove("has-poster");
  }

  const b = $("banner");
  if (s.any_live) {
    b.className = "banner live";
    $("bannerTitle").textContent = "TICKETS ARE LIVE";
    $("bannerSub").textContent = `Verified show times and booking links are below. An email is sent after every check (every ${s.interval_minutes} min).`;
  } else if (s.last_check_ok === false) {
    b.className = "banner err";
    $("bannerTitle").textContent = "Couldn't reach the site";
    $("bannerSub").textContent = (s.last_check_message || "") + " — no alerts are sent unless tickets are verified.";
  } else if (s.last_checked && !s.movie.found_on_site) {
    b.className = "banner wait";
    $("bannerTitle").textContent = "Not on the website yet";
    $("bannerSub").textContent = "The movie page hasn't appeared. We'll keep checking and email you after every check.";
  } else {
    b.className = "banner wait";
    $("bannerTitle").textContent = "Not live yet";
    $("bannerSub").textContent = `No matching tickets are on sale yet. You'll get an email after every check (every ${s.interval_minutes} min).`;
  }

  $("branchesList").innerHTML = s.branches.length ? s.branches.map(x => `
    <div class="branch ${x.is_primary ? "primary" : ""}">
      <div class="branch-head">
        <h3>${esc(x.branch)}${x.is_primary ? '<span class="tag">PRIMARY</span>' : ""}</h3>
        <span class="status s-${esc(x.status)}"><i></i>${esc(LABEL[x.status] || x.status)}</span>
      </div>
      <div class="detail">${esc(x.detail)}</div>
      ${x.status === "LIVE" && x.dates && x.dates.length ? `<ul class="slots">${x.dates.map(d => {
        const slots = (d.slots && d.slots.length) ? d.slots : [{ time: d.time, booking_url: d.booking_url, price_min: d.price_min, price_max: d.price_max }];
        return `
        <li class="date-group">
          <div class="date-head">
            <b>${esc(dateLabel(d.date))}</b>
            <span class="price">${esc(priceText(d.price_min, d.price_max))}</span>
          </div>
          <ul class="times">
            ${slots.map(sl => `
              <li>
                <span class="slot-time">${esc(sl.time)}</span>
                <span class="price">${esc(priceText(sl.price_min, sl.price_max))}</span>
                <a class="btn go sm" target="_blank" rel="noopener" href="${esc(sl.booking_url)}">Book</a>
              </li>`).join("")}
          </ul>
        </li>`; }).join("")}</ul>` : ""}
    </div>`).join("") : '<p class="muted">First check is running…</p>';
  observeBranches();

  $("history").innerHTML = s.updates.length ? s.updates.slice(0, 30).map(u => `
    <div class="h-item ${u.ok ? "" : "fail"}">
      <b>${esc(u.recipient)} · update ${fmt(u.sent_at, tz)}</b>
      <small>${u.ok ? "Sent" : "Failed: " + esc(u.error)} · ${esc(u.summary || "")}</small>
    </div>`).join("") : '<p class="muted">No update emails sent yet.</p>';

  tick();
}

function tick() {
  if (!state || !state.next_check) { $("countdown").textContent = ""; return; }
  const ms = new Date(state.next_check) - Date.now();
  if (ms <= 0) { $("countdown").textContent = "running…"; return; }
  const m = Math.floor(ms / 60000), s = Math.floor(ms % 60000 / 1000);
  $("countdown").textContent = `in ${m}m ${String(s).padStart(2, "0")}s`;
}

function renderRecipients() {
  const d = adminData;
  if (!d) return;
  if (!d.recipients.length) {
    $("recipients").innerHTML = '<p class="muted">No emails yet. Add one above.</p>';
    return;
  }
  $("recipients").innerHTML = d.recipients.map(r => {
    const allDates = Array.from(new Set([...(d.dates || []), ...(r.dates || [])])).sort();
    const fallback = (state && state.default_dates) || [];
    return `
    <div class="recipient" data-email="${esc(r.email)}">
      <div class="recipient-head"><b>${esc(r.email)}</b></div>
      <div class="pref-group">
        <label class="pref-label">Dates ${r.dates && r.dates.length ? "" : `<span class="hint">(default: ${esc(fallback.map(dateLabel).join(", "))})</span>`}</label>
        <div class="checks">
          ${allDates.map(dt => `<label class="check"><input type="checkbox" data-kind="date" value="${esc(dt)}" ${(r.dates || []).includes(dt) ? "checked" : ""}> ${esc(dateLabel(dt))}</label>`).join("") || '<span class="muted">No dates yet</span>'}
        </div>
      </div>
      <div class="pref-group">
        <label class="pref-label">Branches ${r.branches && r.branches.length ? "" : '<span class="hint">(all tracked branches)</span>'}</label>
        <div class="checks">
          ${(d.branches || []).map(br => `<label class="check"><input type="checkbox" data-kind="branch" value="${esc(br)}" ${(r.branches || []).includes(br) ? "checked" : ""}> ${esc(br)}</label>`).join("")}
        </div>
      </div>
      <label class="check daily"><input type="checkbox" data-kind="daily" ${r.daily ? "checked" : ""}> Email me an update after every check (every ${esc(state ? state.interval_minutes : 3)} min)</label>
      <div class="row tight">
        <button class="btn accent sm" data-action="save">Save preferences</button>
        <button class="btn ghost sm" data-action="remove">Remove</button>
      </div>
    </div>`;
  }).join("");
}

async function loadEmails() {
  try {
    adminData = await api("/api/recipients");
    $("adminPanel").hidden = false;
    $("adminMsg").textContent = "";
    sessionStorage.setItem("adminToken", token);
    renderRecipients();
  } catch (e) {
    adminData = null;
    $("adminPanel").hidden = true;
    $("adminMsg").textContent = e.message;
  }
}

$("unlock").onclick = () => { token = $("token").value.trim(); loadEmails(); };
$("addEmail").onclick = async () => {
  try {
    await api("/api/recipients", { method: "POST", body: JSON.stringify({ email: $("newEmail").value }) });
    $("newEmail").value = "";
    await loadEmails(); load();
  } catch (e) { $("adminMsg").textContent = e.message; }
};

$("recipients").onclick = async (ev) => {
  const btn = ev.target.closest("button[data-action]");
  if (!btn) return;
  const card = btn.closest(".recipient");
  const email = card.dataset.email;
  try {
    if (btn.dataset.action === "remove") {
      if (!confirm(`Stop all alerts for ${email}?`)) return;
      await api("/api/recipients/" + encodeURIComponent(email), { method: "DELETE" });
      $("adminMsg").textContent = "Removed.";
    } else {
      const dates = [...card.querySelectorAll('input[data-kind="date"]:checked')].map(i => i.value);
      const branches = [...card.querySelectorAll('input[data-kind="branch"]:checked')].map(i => i.value);
      const daily = card.querySelector('input[data-kind="daily"]').checked;
      await api("/api/recipients/" + encodeURIComponent(email), {
        method: "PATCH", body: JSON.stringify({ dates, branches, daily }),
      });
      $("adminMsg").textContent = "Preferences saved.";
    }
    await loadEmails(); load();
  } catch (e) { $("adminMsg").textContent = e.message; }
};

$("checkNow").onclick = async () => {
  $("adminMsg").textContent = "Checking the official site…";
  try {
    const r = await api("/api/check-now", { method: "POST" });
    $("adminMsg").textContent = r.ok ? `Check complete (${r.sent || 0} alert email(s) sent).` : "Check failed (see banner).";
    await load();
  } catch (e) { $("adminMsg").textContent = e.message; }
};

$("updateNow").onclick = async () => {
  $("adminMsg").textContent = "Sending update emails…";
  try {
    const r = await api("/api/update-now", { method: "POST" });
    $("adminMsg").textContent = `Update emails: ${r.sent} sent, ${r.skipped} skipped${r.failed ? `, ${r.failed} failed` : ""}.`;
    await load();
  } catch (e) { $("adminMsg").textContent = e.message; }
};

$("testMail").onclick = async () => {
  const to = $("newEmail").value || prompt("Send test email to:");
  if (!to) return;
  try {
    await api("/api/test-email", { method: "POST", body: JSON.stringify({ email: to }) });
    $("adminMsg").textContent = "Test email sent.";
  } catch (e) { $("adminMsg").textContent = e.message; }
};

if (token) { $("token").value = token; loadEmails(); }
load(); setInterval(load, 30000); setInterval(tick, 1000);
