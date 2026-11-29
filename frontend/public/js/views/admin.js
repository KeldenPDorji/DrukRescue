// Command Centre (admin) view, demo steps 2 and 4.
//   Incidents: GET /incidents (poll 5 s) with Verify / Re-dispatch / Cancel, timeline panel
//   Alerts:    POST /alerts, GET /alerts?active=true, POST /alerts/{id}/cancel           (B1)
//   Units:     GET /responders, GET /vehicles
//   Stats:     counts from the incident list + GET /analytics/stats when D3 is deployed
//   Staff:     POST /auth/accounts {role: RESPONDER} then POST /responders {user_id}
// Forms live outside the polled containers, so typing is never wiped by a refresh.
import { api, esc, poll } from "../api.js";
import { ago, badge, clock, mapLink, onAction, toast, unavailable } from "../ui.js";

const SEVERITIES = ["LOW", "MEDIUM", "HIGH", "CRITICAL"];
const DISTRICTS = ["Thimphu", "Paro", "Punakha", "Wangdue Phodrang", "Chukha", "Bumthang", "Trashigang", "Sarpang"];
const SEV_RANK = { CRITICAL: 0, HIGH: 1, MEDIUM: 2, LOW: 3 };

const state = { scope: "active", selected: null, incidents: [] };

function tile(label, value, note = "", cls = "") {
  return `<div class="tile ${cls}"><div class="tile-value">${esc(value)}</div><div class="tile-label">${esc(label)}</div>${note ? `<div class="tile-note">${esc(note)}</div>` : ""}</div>`;
}

function actionButtons(inc) {
  const id = esc(inc.id);
  const out = [];
  if (inc.status === "REPORTED") out.push(`<button data-action="verify" data-id="${id}">Verify</button>`);
  if (inc.status === "VERIFIED") out.push(`<button class="secondary" data-action="redispatch" data-id="${id}">Re-dispatch</button>`);
  if (!["RESOLVED", "CANCELLED", "IN_PROGRESS"].includes(inc.status)) {
    out.push(`<button class="secondary danger" data-action="cancel-incident" data-id="${id}">Cancel</button>`);
  }
  out.push(`<button class="secondary" data-action="select" data-id="${id}">Timeline</button>`);
  return out.join("");
}

function incidentRow(inc) {
  const unit = inc.assigned_team
    ? `${esc(inc.assigned_team)}<br><span class="muted small">${esc(inc.assigned_vehicle_name || "")}${inc.eta_minutes ? ` · ETA ${Math.round(inc.eta_minutes)} min` : ""}</span>`
    : `<span class="muted">–</span>`;
  return `
    <tr class="${state.selected === inc.id ? "selected" : ""}">
      <td><strong>${esc(inc.id)}</strong><br><span class="muted small">${esc(ago(inc.created_at))}</span></td>
      <td>${esc(inc.type)}<br>${badge(inc.severity)}</td>
      <td>${esc(inc.location_name || "")}<br><span class="muted small">${esc(inc.district || "")}</span></td>
      <td>${badge(inc.status, "s")}</td>
      <td>${unit}</td>
      <td class="actions">${actionButtons(inc)}</td>
    </tr>`;
}

export function renderAdmin(root, user) {
  root.classList.add("wide");
  root.innerHTML = `
    <section class="card">
      <div class="card-head">
        <h1>Command Centre</h1>
        <span class="muted">${esc(user.name)} · updates every 5 s</span>
      </div>
      <div class="tiles" id="tiles"></div>
    </section>

    <div class="grid-2">
      <section class="card span-2">
        <div class="card-head">
          <h2>Incidents</h2>
          <div class="seg" role="group" aria-label="Which incidents">
            <button class="seg-btn on" data-action="scope" data-scope="active">Active</button>
            <button class="seg-btn" data-action="scope" data-scope="all">All</button>
          </div>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Incident</th><th>Type</th><th>Place</th><th>Status</th><th>Assigned</th><th></th></tr></thead>
            <tbody id="incident-rows"><tr><td colspan="6" class="muted">Loading…</td></tr></tbody>
          </table>
        </div>
      </section>

      <section class="card" id="detail">
        <h2>Timeline</h2>
        <p class="muted">Pick an incident to see its timeline.</p>
      </section>

      <section class="card">
        <h2>Issue area alert</h2>
        <form id="alert-form">
          <label>Title <input name="title" required minlength="3" maxlength="200" placeholder="Flash flood warning – Babesa"></label>
          <label>Message <textarea name="message" required minlength="3" maxlength="1000" placeholder="Move to higher ground now. Avoid the Wang Chhu riverbank."></textarea></label>
          <div class="row">
            <label>District
              <select name="district"><option value="">Nationwide</option>${DISTRICTS.map((d) => `<option>${esc(d)}</option>`).join("")}</select>
            </label>
            <label>Severity
              <select name="severity">${SEVERITIES.map((s) => `<option ${s === "HIGH" ? "selected" : ""}>${s}</option>`).join("")}</select>
            </label>
            <label>Expires in
              <select name="expires">
                <option value="">Never</option><option value="60">1 hour</option><option value="360" selected>6 hours</option>
                <option value="1440">24 hours</option>
              </select>
            </label>
          </div>
          <button>Issue alert</button>
          <p class="error" id="alert-error"></p>
        </form>
        <h3>Active alerts</h3>
        <div id="alerts" class="muted">Loading…</div>
      </section>

      <section class="card">
        <h2>Analytics</h2>
        <div id="analytics" class="muted">Loading…</div>
      </section>

      <section class="card span-2">
        <h2>Responders</h2>
        <div class="table-wrap"><table>
          <thead><tr><th>Team</th><th>Lead</th><th>District</th><th>Status</th><th>Incident</th><th>Position</th></tr></thead>
          <tbody id="responder-rows"><tr><td colspan="6" class="muted">Loading…</td></tr></tbody>
        </table></div>
        <h2>Vehicles</h2>
        <div class="table-wrap"><table>
          <thead><tr><th>Registration</th><th>Kind</th><th>District</th><th>Status</th><th>Incident</th><th>Position</th></tr></thead>
          <tbody id="vehicle-rows"><tr><td colspan="6" class="muted">Loading…</td></tr></tbody>
        </table></div>
      </section>

      <section class="card span-2">
        <h2>Add a responder team</h2>
        <p class="muted small">Creates a RESPONDER login and links it to a new team. Share the password with them privately.</p>
        <form id="responder-form">
          <div class="row">
            <label>Lead name <input name="name" required maxlength="120"></label>
            <label>Email (login) <input name="email" type="email" required></label>
            <label>Temporary password <input name="password" type="password" minlength="8" required autocomplete="new-password"></label>
          </div>
          <div class="row">
            <label>Team <input name="team" required maxlength="120" placeholder="Rescue Team 09"></label>
            <label>District <select name="district">${DISTRICTS.map((d) => `<option>${esc(d)}</option>`).join("")}</select></label>
            <label>Phone <input name="phone" type="tel" maxlength="32"></label>
          </div>
          <button>Create team</button>
          <p class="error" id="responder-error"></p>
        </form>
      </section>
    </div>`;

  const $ = (id) => document.getElementById(id);

  // --- incidents ---------------------------------------------------------------------------
  async function refreshIncidents() {
    const query = state.scope === "active" ? "active=true&limit=100" : "limit=100";
    const incidents = await api(`/incidents?${query}`).catch((err) => { toast(err.message, true); return null; });
    if (!incidents) return;
    // Most urgent on top: waiting for a human first, then by severity, then newest.
    const waiting = (i) => (i.status === "REPORTED" ? 0 : i.status === "VERIFIED" ? 1 : 2);
    incidents.sort((a, b) => waiting(a) - waiting(b) || SEV_RANK[a.severity] - SEV_RANK[b.severity]
      || b.created_at.localeCompare(a.created_at));
    state.incidents = incidents;
    $("incident-rows").innerHTML = incidents.length
      ? incidents.map(incidentRow).join("")
      : `<tr><td colspan="6" class="muted">No ${state.scope === "active" ? "active " : ""}incidents.</td></tr>`;
    renderTiles();
    if (state.selected) refreshDetail();
  }

  function renderTiles(units = state.units) {
    const active = state.incidents.filter((i) => !["RESOLVED", "CANCELLED"].includes(i.status));
    const count = (s) => active.filter((i) => i.status === s).length;
    const critical = active.filter((i) => i.severity === "CRITICAL").length;
    const tiles = [
      tile("Need verifying", count("REPORTED"), "", count("REPORTED") ? "attention" : ""),
      tile("Awaiting a team", count("VERIFIED"), "", count("VERIFIED") ? "attention" : ""),
      tile("Teams on the way", count("DISPATCHED")),
      tile("On scene", count("IN_PROGRESS")),
      tile("Critical active", critical, "", critical ? "attention" : ""),
    ];
    if (units) {
      tiles.push(tile("Teams available", `${units.respondersFree}/${units.responders}`));
      tiles.push(tile("Vehicles available", `${units.vehiclesFree}/${units.vehicles}`));
    }
    $("tiles").innerHTML = tiles.join("");
  }

  async function refreshDetail() {
    const inc = state.incidents.find((i) => i.id === state.selected)
      || await api(`/incidents/${encodeURIComponent(state.selected)}`).catch(() => null);
    const timeline = await api(`/incidents/${encodeURIComponent(state.selected)}/timeline`).catch(() => null);
    if (!inc || !timeline) return;
    $("detail").innerHTML = `
      <div class="card-head"><h2>${esc(inc.id)}</h2>${badge(inc.status, "s")}</div>
      <p class="lead">${esc(inc.type)} ${badge(inc.severity)} · ${esc(inc.location_name || inc.district || "")}</p>
      <p>${esc(inc.description)}</p>
      <p class="muted small">Reported ${esc(ago(inc.created_at))} · ${mapLink(inc.lat, inc.lng, "Open map")}
        ${inc.photo_url ? ` · <a href="${esc(inc.photo_url)}" target="_blank" rel="noopener noreferrer">Photo</a>` : ""}</p>
      <ol class="timeline">${timeline.map((t) => `
        <li><span class="muted small">${esc(clock(t.at))}</span>
          ${badge(t.stage || t.status, t.stage ? "st" : "s")} ${esc(t.note || "")}
          <span class="muted small">${esc(t.actor_id || "")}</span></li>`).join("")}</ol>`;
  }

  // --- alerts ------------------------------------------------------------------------------
  async function refreshAlerts() {
    try {
      const alerts = await api("/alerts?active=true");
      $("alerts").classList.toggle("muted", alerts.length === 0);
      $("alerts").innerHTML = alerts.length ? alerts.map((a) => `
        <div class="alert-item sev-border-${esc(a.severity)}">
          <div class="row-between"><strong>${esc(a.title)}</strong>
            <button class="secondary small danger" data-action="cancel-alert" data-id="${esc(a.id)}">Cancel</button></div>
          <div>${esc(a.message)}</div>
          <div class="muted small">${badge(a.severity)} ${esc(a.district || "Nationwide")} · ${esc(ago(a.issued_at))}
            ${a.expires_at ? ` · until ${esc(clock(a.expires_at))}` : ""}</div>
        </div>`).join("") : "No active alerts.";
    } catch (err) {
      $("alerts").textContent = unavailable(err, "The alert service");
    }
  }

  $("alert-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    const body = { title: f.title, message: f.message, severity: f.severity, district: f.district || null };
    if (f.expires) body.expires_at = new Date(Date.now() + Number(f.expires) * 60000).toISOString();
    try {
      await api("/alerts", { method: "POST", body });
      e.target.reset();
      $("alert-error").textContent = "";
      toast("Alert issued. Every user is being notified.");
      refreshAlerts();
    } catch (err) {
      $("alert-error").textContent = err.message;
    }
  });

  // --- units -------------------------------------------------------------------------------
  const position = (u) => (u.lat != null ? mapLink(u.lat, u.lng, `${u.lat.toFixed(3)}, ${u.lng.toFixed(3)}`) : "–");

  async function refreshUnits() {
    const [responders, vehicles] = await Promise.all([
      api("/responders").catch(() => null), api("/vehicles").catch(() => null),
    ]);
    if (responders) {
      $("responder-rows").innerHTML = responders.length ? responders.map((r) => `
        <tr><td>${esc(r.team)}</td><td>${esc(r.name)}${r.user_id ? "" : ` <span class="muted small">(no login)</span>`}</td>
          <td>${esc(r.district || "")}</td><td>${badge(r.status, "r")}</td>
          <td>${esc(r.current_incident_id || "")}</td><td>${position(r)}</td></tr>`).join("")
        : `<tr><td colspan="6" class="muted">No responders. Run make seed or add a team below.</td></tr>`;
    }
    if (vehicles) {
      $("vehicle-rows").innerHTML = vehicles.length ? vehicles.map((v) => `
        <tr><td>${esc(v.registration)}</td><td>${esc(v.kind.replace("_", " "))}</td><td>${esc(v.district || "")}</td>
          <td>${badge(v.status, "r")}</td><td>${esc(v.current_incident_id || "")}</td><td>${position(v)}</td></tr>`).join("")
        : `<tr><td colspan="6" class="muted">No vehicles.</td></tr>`;
    }
    if (responders && vehicles) {
      state.units = {
        responders: responders.length, respondersFree: responders.filter((r) => r.status === "AVAILABLE").length,
        vehicles: vehicles.length, vehiclesFree: vehicles.filter((v) => v.status === "AVAILABLE").length,
      };
      renderTiles();
    }
  }

  $("responder-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    try {
      const account = await api("/auth/accounts", {
        method: "POST", body: { name: f.name, email: f.email, password: f.password, role: "RESPONDER" },
      });
      await api("/responders", {
        method: "POST", body: { name: f.name, team: f.team, district: f.district, phone: f.phone || null, user_id: account.id },
      });
      e.target.reset();
      $("responder-error").textContent = "";
      toast(`${f.team} created. ${f.email} can log in now.`);
      refreshUnits();
    } catch (err) {
      $("responder-error").textContent = err.message;
    }
  });

  // --- analytics (D3) ----------------------------------------------------------------------
  async function refreshAnalytics() {
    const since = new Date(Date.now() - 24 * 3600 * 1000).toISOString();
    try {
      const s = await api(`/analytics/stats?since=${encodeURIComponent(since)}`);
      const list = (obj) => Object.entries(obj || {}).sort((a, b) => b[1] - a[1])
        .map(([k, v]) => `<li><span>${esc(k.replace(/_/g, " "))}</span><strong>${esc(v)}</strong></li>`).join("") || "<li class=\"muted\">–</li>";
      const secs = (v) => (v == null ? "–" : v < 120 ? `${Math.round(v)} s` : `${(v / 60).toFixed(1)} min`);
      $("analytics").classList.remove("muted");
      $("analytics").innerHTML = `
        <p class="muted small">Last 24 hours</p>
        <div class="tiles compact">
          ${tile("Reports", s.total)}
          ${tile("Avg time to dispatch", secs(s.avg_time_to_dispatch_seconds))}
          ${tile("p95 time to dispatch", secs(s.p95_time_to_dispatch_seconds))}
        </div>
        <div class="breakdowns">
          <div><h3>By type</h3><ul class="kv">${list(s.by_type)}</ul></div>
          <div><h3>By district</h3><ul class="kv">${list(s.by_district)}</ul></div>
          <div><h3>By status</h3><ul class="kv">${list(s.by_status)}</ul></div>
        </div>`;
    } catch (err) {
      $("analytics").textContent = unavailable(err, "Analytics");
    }
  }

  // --- actions -----------------------------------------------------------------------------
  onAction(root, {
    async verify({ id }) {
      await api(`/incidents/${encodeURIComponent(id)}/verify`, { method: "POST" });
      toast(`${id} verified. Dispatch is assigning the nearest team.`);
      await refreshIncidents();
    },
    async redispatch({ id }) {
      await api(`/incidents/${encodeURIComponent(id)}/redispatch`, { method: "POST" });
      toast(`${id} sent to Dispatch again.`);
      await refreshIncidents();
    },
    async "cancel-incident"({ id }) {
      const reason = window.prompt(`Cancel ${id}? Assigned units will be released.\nReason:`);
      if (reason === null) return;
      await api(`/incidents/${encodeURIComponent(id)}/cancel`, { method: "POST", body: { reason: reason.trim() || null } });
      toast(`${id} cancelled.`);
      await refreshIncidents();
    },
    async select({ id }) {
      state.selected = id;
      if (state.incidents.length) $("incident-rows").innerHTML = state.incidents.map(incidentRow).join("");
      await refreshDetail();
      if (window.matchMedia("(max-width: 900px)").matches) $("detail").scrollIntoView({ behavior: "smooth" });
    },
    async scope({ scope }, el) {
      state.scope = scope;
      root.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("on", b === el));
      await refreshIncidents();
    },
    async "cancel-alert"({ id }) {
      if (!window.confirm("Cancel this alert? Users will stop seeing it as active.")) return;
      await api(`/alerts/${encodeURIComponent(id)}/cancel`, { method: "POST" });
      toast("Alert cancelled.");
      await refreshAlerts();
    },
  });

  poll(refreshIncidents);
  poll(refreshUnits, 10000);
  poll(refreshAlerts, 15000);
  poll(refreshAnalytics, 30000);
}
