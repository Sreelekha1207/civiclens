/* CivicLens web app - plain JavaScript, no build step. Text lives in i18n.js. */
"use strict";

const state = {
  token: null, user: null, meta: null, picked: null, authMode: "login",
  notifs: { unread: 0, items: [] }, notifTimer: null,
};
const maps = { report: null, heat: null, markers: null, pin: null, heatLayer: null };
const EMOJI = { pothole: "\u{1F573}\uFE0F", garbage: "\u{1F5D1}\uFE0F", waterlogging: "\u{1F30A}", streetlight: "\u{1F4A1}" };
const STATUS_COLOR = { open: "#d97706", in_progress: "#2563eb", escalated: "#dc2626", resolved: "#15803d" };
const STATUSES = ["open", "in_progress", "escalated", "resolved"];

/* ---------- tiny helpers ---------- */
const $ = (s, root = document) => root.querySelector(s);
function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) n.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid != null && kid !== false) n.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return n; // user text only ever goes in as text nodes, never as HTML
}
const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* ignore */ } },
  del(k) { try { localStorage.removeItem(k); } catch { /* ignore */ } },
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const catLabel = (k) => t("cat." + k);
const currentView = () => (document.querySelector(".view:not(.hidden)") || {}).id || "";

let toastTimer;
function toast(msg, bad = false) {
  const box = $("#toast");
  box.textContent = msg;
  box.className = "toast" + (bad ? " bad" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.add("hidden"), 3500);
}
function ago(ts) {
  const s = Date.now() / 1000 - ts;
  if (s < 3600) return t("ago.min", { n: Math.max(1, Math.round(s / 60)) });
  if (s < 86400) return t("ago.h", { n: Math.round(s / 3600) });
  return t("ago.d", { n: Math.round(s / 86400) });
}
function span(sec) {
  const h = Math.abs(sec) / 3600;
  return h < 48 ? t("unit.h", { n: Math.max(1, Math.round(h)) }) : t("unit.d", { n: Math.round(h / 24) });
}
function dueText(r) {
  if (r.status === "resolved") return t("time.resolved", { t: ago(r.resolved_at) });
  const d = r.due_at - Date.now() / 1000;
  return d < 0 ? t("time.overdue", { t: span(d) }) : t("time.due", { t: span(d) });
}

class ApiError extends Error {
  constructor(message, status, code) { super(message); this.status = status; this.code = code; }
}
async function api(path, { method = "GET", json, form } = {}) {
  const headers = {};
  if (state.token) headers.Authorization = "Bearer " + state.token;
  let body;
  if (json) { headers["Content-Type"] = "application/json"; body = JSON.stringify(json); }
  if (form) body = form;
  const res = await fetch("/api" + path, { method, headers, body });
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) {
    let msg = data && data.detail;
    if (Array.isArray(msg)) msg = msg.map((e) => e.msg).join("; ");
    if (res.status === 401 && state.token && path !== "/login") logout(true);
    throw new ApiError(msg || res.statusText || "Something went wrong", res.status, data && data.code);
  }
  return data;
}

/* ---------- language ---------- */
function initLanguage() {
  const sel = $("#lang");
  sel.replaceChildren(...Object.entries(LANGS).map(([code, name]) => el("option", { value: code }, name)));
  const saved = store.get("cl_lang") || (navigator.language || "en").slice(0, 2);
  setLang(saved);
  sel.value = getLang();
  sel.addEventListener("change", () => { setLang(sel.value); store.set("cl_lang", getLang()); rerender(); });
  applyStaticText();
}
function rerender() {
  applyStaticText();
  updateAuthUI();
  fillSelects();
  updateAiUi();
  updateLocInfo();
  refreshAll();
  if (currentView() === "view-officer") loadOfficer();
  if (currentView() === "view-dash") loadDashboard();
  renderNotifs();
}

/* ---------- auth ---------- */
function setSession(token, user) {
  state.token = token; state.user = user;
  if (token) store.set("cl_token", token);
  updateAuthUI();
  startNotifPolling();
}
function logout(expired = false) {
  state.token = null; state.user = null; store.del("cl_token");
  stopNotifPolling();
  updateAuthUI();
  showView("report");
  refreshAll();
  if (expired) toast(t("toast.expired"), true);
}
function updateAuthUI() {
  const u = state.user;
  $("#authBtn").textContent = u ? t("auth.logout") : t("auth.login");
  $("#authBtn").title = u ? u.username : "";
  $("#officerTab").classList.toggle("hidden", !(u && (u.role === "officer" || u.role === "admin")));
  $("#mineWrap").classList.toggle("hidden", !u);
  $("#bell").classList.toggle("hidden", !u);
  if (!u) $("#notifPanel").classList.add("hidden");
}
function openAuth(mode) {
  state.authMode = mode;
  const login = mode === "login";
  $("#authTitle").textContent = login ? t("auth.login") : t("auth.create");
  $("#authSubmit").textContent = login ? t("auth.login") : t("auth.signup");
  $("#authSwitch").textContent = login ? t("auth.new") : t("auth.have");
  $("#emailWrap").classList.toggle("hidden", login);
  $("#authError").classList.add("hidden");
  $("#authDialog").showModal();
}
$("#authBtn").addEventListener("click", () => (state.user ? logout() : openAuth("login")));
$("#authCancel").addEventListener("click", () => $("#authDialog").close());
$("#authSwitch").addEventListener("click", (e) => { e.preventDefault(); openAuth(state.authMode === "login" ? "register" : "login"); });
$("#authForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = { username: $("#authUser").value.trim(), password: $("#authPass").value };
  const email = $("#authEmail").value.trim();
  if (state.authMode === "register" && email) body.email = email;
  try {
    const out = await api(state.authMode === "login" ? "/login" : "/register", { method: "POST", json: body });
    setSession(out.token, out.user);
    $("#authDialog").close();
    $("#authPass").value = "";
    toast(t("toast.welcome", { name: out.user.username }));
    refreshAll();
  } catch (err) {
    const box = $("#authError");
    box.textContent = err.message; box.classList.remove("hidden");
  }
});

/* ---------- tabs ---------- */
function showView(name) {
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("hidden", v.id !== "view-" + name));
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
  if (name === "report" && maps.report) setTimeout(() => maps.report.invalidateSize(), 60);
  if (name === "officer") loadOfficer();
  if (name === "dash") loadDashboard();
}
document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => showView(b.dataset.view)));

/* ---------- map (citizen view) ---------- */
function initMap() {
  const first = state.meta.wards[0] || state.meta.city;
  maps.report = L.map("map").setView([first.lat, first.lng], 12);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, attribution: "&copy; OpenStreetMap contributors",
  }).addTo(maps.report);
  maps.markers = L.layerGroup().addTo(maps.report);
  maps.report.on("click", (e) => setLocation(e.latlng.lat, e.latlng.lng));
}
function updateLocInfo() {
  const p = state.picked;
  $("#locInfo").textContent = p ? t("form.locSet", { lat: p.lat.toFixed(5), lng: p.lng.toFixed(5) }) : t("form.noLoc");
}
function setLocation(lat, lng, pan = false) {
  state.picked = { lat, lng };
  if (maps.pin) maps.pin.setLatLng([lat, lng]);
  else {
    maps.pin = L.marker([lat, lng], { draggable: true }).addTo(maps.report);
    maps.pin.on("dragend", () => { const p = maps.pin.getLatLng(); setLocation(p.lat, p.lng); });
  }
  if (pan) maps.report.setView([lat, lng], 17);
  updateLocInfo();
}
$("#locBtn").addEventListener("click", () => {
  if (!navigator.geolocation) return toast(t("toast.noLoc"), true);
  navigator.geolocation.getCurrentPosition(
    (p) => setLocation(p.coords.latitude, p.coords.longitude, true),
    () => toast(t("toast.locFail"), true),
    { enableHighAccuracy: true, timeout: 10000 });
});
function drawMarkers(reports) {
  maps.markers.clearLayers();
  reports.forEach((r) => {
    const m = L.circleMarker([r.lat, r.lng], {
      radius: 8 + r.severity, color: "#fff", weight: 2, fillColor: STATUS_COLOR[r.status], fillOpacity: 0.9,
    });
    m.bindPopup(el("div", {},
      el("b", {}, `${EMOJI[r.category]} ${catLabel(r.category)}`), el("br"),
      t("status." + r.status), r.priority != null ? ` - ${t("card.priority", { n: r.priority })}` : ""));
    m.addTo(maps.markers);
  });
}

/* ---------- form + selects ---------- */
function aiInfo() { return (state.meta && state.meta.ai) || {}; }
function fillSelects() {
  if (!state.meta) return;
  const ai = aiInfo();
  const ready = ai.status === "ready";
  const keepCat = $("#category").value, keepF = $("#fCategory").value, keepS = $("#fStatus").value;
  const cats = Object.keys(state.meta.categories);
  $("#category").replaceChildren(
    el("option", { value: "" }, ready ? t("form.ai") : t("form.choose")),
    ...cats.map((k) => el("option", { value: k }, `${EMOJI[k]} ${catLabel(k)}`)));
  $("#category").value = keepCat;
  $("#category").required = !ready;
  $("#fCategory").replaceChildren(el("option", { value: "" }, t("list.all")),
    ...cats.map((k) => el("option", { value: k }, catLabel(k))));
  $("#fCategory").value = keepF;
  $("#fStatus").replaceChildren(el("option", { value: "" }, t("list.allStatus")),
    ...STATUSES.map((k) => el("option", { value: k }, t("status." + k))));
  $("#fStatus").value = keepS;
}
function updateAiUi() {
  const ai = aiInfo();
  const clip = ai.status === "ready" && ai.backend === "clip";
  $("#severityWrap").classList.toggle("hidden", clip);   // CLIP estimates severity itself
  const note = $("#aiNote");
  const text = clip ? t("form.sevAi") : ai.status === "loading" ? t("ai.loading") : "";
  note.textContent = text;
  note.classList.toggle("hidden", !text);
}
async function pollAiStatus() {
  for (let i = 0; i < 80 && aiInfo().status === "loading"; i++) {
    await sleep(15000);
    try { state.meta = await api("/meta"); } catch { continue; }
    fillSelects(); updateAiUi();
  }
}
$("#photo").addEventListener("change", (e) => {
  const f = e.target.files[0];
  const img = $("#preview");
  if (!f) return img.classList.add("hidden");
  img.src = URL.createObjectURL(f);
  img.classList.remove("hidden");
});

function showResult(out) {
  const box = $("#reportResult");
  box.className = "result" + (out.duplicate ? " dup" : "");
  const rep = out.report;
  const lines = [el("b", {}, t({ created: "result.created", duplicate_added: "result.dupAdded", duplicate_self: "result.dupSelf" }[out.code] || "result.created"))];
  if (!out.duplicate) {
    lines.push(el("br"), `${catLabel(rep.category)} - ${t("card.priority", { n: rep.priority })} - ${t("card.votes", { n: rep.upvotes })}`);
    if (out.ai && out.ai.category) {
      const key = out.ai.severity ? "ai.detected" : "ai.detectedNoSev";
      lines.push(el("br"), t(key, { cat: catLabel(out.ai.category), pct: Math.round(out.ai.confidence * 100), sev: out.ai.severity }));
    }
    if (out.privacy && out.privacy.blurred) lines.push(el("br"), t("privacy.blurred", { n: out.privacy.blurred }));
  }
  box.replaceChildren(...lines);
}

async function sendReport(fd) {
  const btn = $("#submitBtn"), box = $("#reportResult");
  btn.disabled = true; btn.textContent = t("form.submitting");
  try {
    const out = await api("/reports", { method: "POST", form: fd });
    showResult(out);
    if (!out.duplicate) { $("#reportForm").reset(); $("#preview").classList.add("hidden"); }
    refreshAll();
  } catch (err) {
    box.className = "result bad";
    if (err.code === "not_civic") {
      box.replaceChildren(el("b", {}, t("err.not_civic")), el("br"),
        el("button", { class: "btn small warn", type: "button", onclick: () => {
          const chosen = $("#category").value;           // the AI could not name the problem, so the citizen must
          if (!chosen) { toast(t("form.chooseFirst"), true); $("#category").focus(); return; }
          fd.set("category", chosen); fd.set("override_ai", "true"); sendReport(fd);
        } }, t("form.override")));
    } else {
      box.textContent = err.message;
    }
  } finally {
    btn.disabled = false; btn.textContent = t("form.submit");
  }
}
$("#reportForm").addEventListener("submit", (e) => {
  e.preventDefault();
  if (!state.user) { toast(t("toast.loginFirst"), true); return openAuth("login"); }
  if (!state.picked) return toast(t("toast.tapMap"), true);
  const file = $("#photo").files[0];
  if (!file) return toast(t("toast.addPhoto"), true);
  const fd = new FormData();
  fd.append("photo", file);
  fd.append("lat", state.picked.lat);
  fd.append("lng", state.picked.lng);
  fd.append("description", $("#description").value);
  if (!$("#severityWrap").classList.contains("hidden")) fd.append("severity", $("#severity").value);
  if ($("#category").value) fd.append("category", $("#category").value);
  sendReport(fd);
});

/* ---------- report cards ---------- */
function whyScore(r) {
  const max = { severity: 40, upvotes: 25, age: 20, critical_place: 15 };
  const rows = [];
  for (const [k, pts] of Object.entries(r.priority_breakdown)) {
    rows.push(el("span", {}, t("why." + k)),
      el("div", { class: "bar" }, el("i", { style: `width:${Math.round((pts / max[k]) * 100)}%` })),
      el("span", {}, `${pts}/${max[k]}`));
  }
  return el("details", {}, el("summary", {}, t("card.why")), el("div", { class: "why" }, rows));
}

function reportCard(r, { officer = false } = {}) {
  const thumb = r.photo
    ? el("img", { class: "thumb", src: r.photo, alt: catLabel(r.category), loading: "lazy" })
    : el("div", { class: "thumb", "aria-hidden": "true" }, EMOJI[r.category]);

  const actions = el("div", { class: "actions" });
  if (!officer && r.status !== "resolved" && state.user) {
    actions.append(el("button", {
      class: "btn small", disabled: r.voted,
      onclick: async () => {
        try { await api(`/reports/${r.id}/upvote`, { method: "POST" }); toast(t("toast.vote")); refreshAll(); }
        catch (err) { toast(err.message, true); }
      },
    }, r.voted ? t("card.voted") : t("card.me2")));
  }
  if (officer && r.status !== "resolved") {
    if (r.status !== "in_progress") {
      actions.append(el("button", { class: "btn small", onclick: () => changeStatus(r, "in_progress") }, t("officer.start")));
    }
    const file = el("input", { type: "file", accept: "image/*", class: "hidden", onchange: (e) => {
      if (e.target.files[0]) changeStatus(r, "resolved", e.target.files[0]);
    } });
    actions.append(file, el("button", { class: "btn small primary", onclick: () => file.click() }, t("officer.resolve")));
  }

  const body = el("div", {},
    el("h3", {}, `${EMOJI[r.category]} ${catLabel(r.category)}`, el("span", { class: `badge ${r.status}` }, t("status." + r.status))),
    el("div", { class: "meta" }, [r.ward_name, ago(r.created_at), t("card.votes", { n: r.upvotes })].filter(Boolean).join(" \u00B7 ")),
    r.description ? el("p", { class: "desc" }, r.description) : null,
    el("div", {},
      el("span", { class: "pill" + (r.overdue ? " late" : "") }, dueText(r)), " ",
      r.priority != null ? el("span", { class: "pill" }, t("card.priority", { n: r.priority })) : null, " ",
      r.near_critical ? el("span", { class: "pill crit" }, t("card.near")) : null,
      r.escalation_level ? el("span", { class: "pill late" }, " " + t("card.escalation", { n: r.escalation_level })) : null),
    r.priority_breakdown ? whyScore(r) : null,
    actions);

  const card = el("article", { class: "card report" }, thumb, body);
  if (r.status === "resolved" && r.after_photo) {
    card.append(el("div", { class: "pair" },
      el("figure", {}, el("img", { src: r.photo || "", alt: t("card.before"), loading: "lazy" }), t("card.before")),
      el("figure", {}, el("img", { src: r.after_photo, alt: t("card.after"), loading: "lazy" }), t("card.after"))));
  }
  return card;
}
async function changeStatus(r, status, file) {
  const fd = new FormData();
  fd.append("status", status);
  if (file) fd.append("after_photo", file);
  try {
    await api(`/reports/${r.id}/status`, { method: "PATCH", form: fd });
    toast(status === "resolved" ? t("toast.resolved") : t("toast.progress"));
    refreshAll(); loadOfficer();
  } catch (err) { toast(err.message, true); }
}

/* ---------- lists ---------- */
async function loadReports() {
  const q = new URLSearchParams();
  if ($("#fCategory").value) q.set("category", $("#fCategory").value);
  if ($("#fStatus").value) q.set("status", $("#fStatus").value);
  if ($("#fMine").checked && state.user) q.set("mine", "true");
  const items = await api("/reports?" + q);
  $("#reportList").replaceChildren(...(items.length ? items.map((r) => reportCard(r)) : [el("p", { class: "empty" }, t("list.empty"))]));
  drawMarkers(items);
}
["#fCategory", "#fStatus", "#fMine"].forEach((s) => $(s).addEventListener("change", () => loadReports().catch((e) => toast(e.message, true))));

async function exportCsv() {
  const res = await fetch("/api/admin/export.csv", { headers: { Authorization: "Bearer " + state.token } });
  if (!res.ok) return toast("Export failed", true);
  const a = el("a", { href: URL.createObjectURL(await res.blob()), download: "civiclens-reports.csv" });
  document.body.append(a); a.click(); a.remove();
}

async function loadOfficer() {
  const u = state.user;
  if (!u || u.role === "citizen") return;
  const ward = u.ward_id ? state.meta.wards.find((w) => w.id === u.ward_id) : null;
  $("#officerTitle").textContent = t("officer.title", { ward: ward ? ward.name : t("officer.allWards") });
  const tools = $("#adminTools");
  tools.replaceChildren();
  if (u.role === "admin") {
    tools.append(
      el("button", { class: "btn small warn", onclick: async () => {
        const out = await api("/admin/escalate", { method: "POST" }).catch((e) => toast(e.message, true));
        if (out) { toast(t("admin.escalated", { n: out.escalated })); loadOfficer(); }
      } }, t("admin.escalate")),
      el("button", { class: "btn small", onclick: async () => {
        await api("/admin/demo-data", { method: "POST" }).catch((e) => toast(e.message, true));
        toast(t("admin.demoAdded")); refreshAll(); loadOfficer();
      } }, t("admin.demo")),
      el("button", { class: "btn small", onclick: exportCsv }, t("admin.export")));
  }
  const q = new URLSearchParams();
  if (u.ward_id) q.set("ward_id", u.ward_id);
  const items = (await api("/reports?" + q)).filter((r) => r.status !== "resolved");
  $("#officerList").replaceChildren(...(items.length
    ? items.map((r) => reportCard(r, { officer: true }))
    : [el("p", { class: "empty" }, t("officer.empty"))]));
}

/* ---------- dashboard ---------- */
function renderTrend(daily) {
  const max = Math.max(1, ...daily.flatMap((d) => [d.reported, d.resolved]));
  const root = $("#trend");
  root.setAttribute("aria-label", daily.map((d) => `${d.date}: ${d.reported}/${d.resolved}`).join(", "));
  root.replaceChildren(...daily.map((d) => el("div", { class: "day", title: `${d.date}: ${d.reported} / ${d.resolved}` },
    el("div", { class: "bars" },
      el("i", { class: "b rep", style: `height:${(d.reported / max) * 100}%` }),
      el("i", { class: "b res", style: `height:${(d.resolved / max) * 100}%` })),
    el("span", {}, d.date.slice(8)))));
}

async function loadDashboard() {
  const tz = -new Date().getTimezoneOffset();            // minutes east of UTC (India = 330)
  const [s, heat] = await Promise.all([api("/stats?tz=" + tz), api("/heatmap")]);
  const stat = (v, label) => el("div", { class: "stat" }, el("b", {}, v), el("span", {}, label));
  $("#statCards").replaceChildren(
    stat(s.total, t("stat.reports")),
    stat(s.resolution_rate + "%", t("stat.resolved")),
    stat(s.avg_resolution_hours != null ? t("unit.h", { n: s.avg_resolution_hours }) : "-", t("stat.avgfix")),
    stat(s.sla_on_time_percent != null ? s.sla_on_time_percent + "%" : "-", t("stat.sla")),
    stat(s.overdue_open, t("stat.overdue")));
  renderTrend(s.daily);

  const maxCat = Math.max(1, ...Object.values(s.by_category));
  $("#catBars").replaceChildren(...Object.keys(state.meta.categories).map((k) => {
    const n = s.by_category[k] || 0;
    return el("div", { class: "hbar" }, el("span", {}, `${EMOJI[k]} ${catLabel(k)}`),
      el("div", { class: "bar" }, el("i", { style: `width:${(n / maxCat) * 100}%` })), el("span", {}, n));
  }));

  const rows = s.wards.map((w) => el("tr", {},
    el("td", {}, w.name), el("td", {}, w.total),
    el("td", {}, w.resolution_rate != null ? w.resolution_rate + "%" : "-"),
    el("td", {}, w.avg_resolution_hours != null ? t("unit.h", { n: w.avg_resolution_hours }) : "-")));
  $("#wardTable").replaceChildren(el("table", {},
    el("thead", {}, el("tr", {}, ["th.ward", "th.reports", "th.resolved", "th.avgfix"].map((k) => el("th", {}, t(k))))),
    el("tbody", {}, rows)));

  if (!maps.heat) {
    const first = state.meta.wards[0] || state.meta.city;
    maps.heat = L.map("heatmap").setView([first.lat, first.lng], 11);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: "&copy; OpenStreetMap contributors",
    }).addTo(maps.heat);
  }
  if (maps.heatLayer) maps.heat.removeLayer(maps.heatLayer);
  maps.heatLayer = L.heatLayer(heat.map((p) => [p.lat, p.lng, p.weight]),
    { radius: 28, blur: 20, minOpacity: 0.35, gradient: { 0.3: "#fde68a", 0.6: "#f97316", 1.0: "#b91c1c" } }).addTo(maps.heat);
  setTimeout(() => maps.heat.invalidateSize(), 60);
}

/* ---------- notifications ---------- */
function renderNotifs() {
  const { unread, items } = state.notifs;
  const badge = $("#bellCount");
  badge.textContent = unread > 9 ? "9+" : unread;
  badge.classList.toggle("hidden", !unread);
  $("#notifList").replaceChildren(...(items.length ? items.map((n) => el("div", { class: "notif" + (n.read ? "" : " unread") },
    el("div", {}, t("notif." + n.kind, { cat: n.category ? catLabel(n.category) : "", id: n.report_id, level: n.data.level || "" })),
    el("div", { class: "meta" }, ago(n.created_at)))) : [el("p", { class: "empty" }, t("notif.none"))]));
}
async function loadNotifs() {
  if (!state.user) return;
  try { state.notifs = await api("/notifications"); renderNotifs(); } catch { /* ignore */ }
}
function startNotifPolling() {
  stopNotifPolling();
  loadNotifs();
  state.notifTimer = setInterval(loadNotifs, 30000);
}
function stopNotifPolling() {
  clearInterval(state.notifTimer);
  state.notifs = { unread: 0, items: [] };
  renderNotifs();
}
function toggleNotifPanel(show) {
  const panel = $("#notifPanel");
  const open = show === undefined ? panel.classList.contains("hidden") : show;
  if (open) panel.style.top = document.querySelector(".top").getBoundingClientRect().bottom + 6 + "px";  // sit below the header
  panel.classList.toggle("hidden", !open);
  if (open) renderNotifs();
}
$("#bell").addEventListener("click", (e) => { e.stopPropagation(); toggleNotifPanel(); });
document.addEventListener("click", (e) => {                  // tap anywhere else to close it
  if (!e.target.closest("#notifPanel")) toggleNotifPanel(false);
});
$("#markRead").addEventListener("click", async () => {
  try { await api("/notifications/read", { method: "POST" }); await loadNotifs(); } catch (e) { toast(e.message, true); }
});

/* ---------- install as an app (PWA) ---------- */
let installPrompt = null;
window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); installPrompt = e; $("#installBtn").classList.remove("hidden"); });
window.addEventListener("appinstalled", () => $("#installBtn").classList.add("hidden"));
$("#installBtn").addEventListener("click", async () => {
  if (!installPrompt) return;
  installPrompt.prompt();
  await installPrompt.userChoice;
  installPrompt = null;
  $("#installBtn").classList.add("hidden");
});
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => { /* needs https or localhost */ }));
}

/* ---------- start ---------- */
function refreshAll() {
  loadReports().catch((e) => toast(e.message, true));
}
async function start() {
  initLanguage();
  try {
    state.meta = await api("/meta");
  } catch (err) {
    return toast(t("toast.server") + ": " + err.message, true);
  }
  fillSelects();
  updateAiUi();
  initMap();
  updateLocInfo();
  const saved = store.get("cl_token");
  if (saved) {
    state.token = saved;
    try { state.user = await api("/me"); startNotifPolling(); } catch { state.token = null; store.del("cl_token"); }
  }
  updateAuthUI();
  refreshAll();
  pollAiStatus();
}
start();
