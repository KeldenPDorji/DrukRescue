// Responder view (demo step 5): my status, share location, my assignments with progress buttons.
// Polls every 5 s. The incident service only returns incidents assigned to this responder.
import { api, esc, poll } from "../api.js";
import { ago, badge, clock, currentPosition, mapLink, onAction, toast } from "../ui.js";

const THIMPHU = { lat: 27.4728, lng: 89.639 };
const ASSIGNMENT_STAGES = ["ACCEPTED", "EN_ROUTE", "ON_SCENE"];

// Stages reported since *this* assignment started. Earlier entries may belong to a team that rejected it.
function stagesSinceAssigned(timeline) {
  let start = 0;
  timeline.forEach((t, i) => {
    if (t.status === "DISPATCHED" && !t.stage) start = i;
  });
  return new Set(timeline.slice(start).map((t) => t.stage).filter(Boolean));
}

function actionsFor(inc, stages) {
  const btn = (stage, label, cls = "") =>
    `<button class="${cls}" data-action="progress" data-id="${esc(inc.id)}" data-stage="${stage}">${label}</button>`;
  const reject = `<button class="secondary danger" data-action="reject" data-id="${esc(inc.id)}">Reject</button>`;
  if (inc.status === "IN_PROGRESS") return btn("RESOLVED", "Mark resolved", "ok");
  if (inc.status !== "DISPATCHED") return "";
  if (stages.has("EN_ROUTE")) return btn("ON_SCENE", "Arrived on scene") + reject;
  if (stages.has("ACCEPTED")) return btn("EN_ROUTE", "En route") + reject;
  return btn("ACCEPTED", "Accept") + reject;
}

function progressSteps(inc, stages) {
  const reached = {
    ACCEPTED: stages.has("ACCEPTED") || stages.has("EN_ROUTE") || inc.status !== "DISPATCHED",
    EN_ROUTE: stages.has("EN_ROUTE") || inc.status !== "DISPATCHED",
    ON_SCENE: inc.status === "IN_PROGRESS" || inc.status === "RESOLVED",
  };
  const labels = { ACCEPTED: "Accepted", EN_ROUTE: "En route", ON_SCENE: "On scene" };
  return ASSIGNMENT_STAGES.map((s) => `<span class="${reached[s] ? "done" : ""}">${reached[s] ? "✓" : "○"} ${labels[s]}</span>`).join("");
}

function assignmentCard(inc, timeline) {
  const stages = stagesSinceAssigned(timeline);
  const recent = timeline.slice(-3).reverse()
    .map((t) => `<li><span class="muted">${esc(clock(t.at))}</span> ${esc(t.note || t.stage || t.status)}</li>`).join("");
  return `
    <article class="assignment sev-border-${esc(inc.severity)}">
      <div class="assignment-head">
        <strong>${esc(inc.id)}</strong> ${badge(inc.severity)} ${badge(inc.status, "s")}
        <span class="muted push">${esc(ago(inc.dispatched_at || inc.created_at))}</span>
      </div>
      <p class="lead">${esc(inc.type)} at ${esc(inc.location_name || inc.district || "unknown place")}</p>
      <p>${esc(inc.description)}</p>
      <p class="muted">
        Vehicle ${esc(inc.assigned_vehicle_name || "–")}
        ${inc.eta_minutes ? ` · ETA ~${Math.round(inc.eta_minutes)} min` : ""}
        · ${mapLink(inc.lat, inc.lng, "Open map")}
      </p>
      <div class="steps">${progressSteps(inc, stages)}</div>
      <div class="row actions">${actionsFor(inc, stages)}</div>
      ${recent ? `<ul class="mini-timeline">${recent}</ul>` : ""}
    </article>`;
}

export function renderResponder(root, user) {
  root.innerHTML = `
    <section class="card">
      <div class="card-head">
        <h1>Responder</h1>
        <span id="me-status"></span>
      </div>
      <p id="me-info" class="muted">Loading your profile…</p>
      <div class="row">
        <button data-action="status" data-status="AVAILABLE" id="go-available">Go available</button>
        <button class="secondary" data-action="status" data-status="OFFLINE" id="go-offline">Go offline</button>
        <button class="secondary" data-action="share-location">Share my location</button>
      </div>
      <p class="muted small" id="location-info"></p>
    </section>
    <section class="card">
      <h1>My assignments</h1>
      <div id="assignments" class="muted">Loading…</div>
    </section>
    <section class="card">
      <h2>Recently closed</h2>
      <div id="history" class="muted">Loading…</div>
    </section>`;

  const $ = (id) => document.getElementById(id);

  async function refreshMe() {
    try {
      const me = await api("/responders/me");
      $("me-status").innerHTML = badge(me.status, "r");
      $("me-info").textContent = `${me.name} · ${me.team}${me.district ? ` · ${me.district}` : ""}`
        + (me.current_incident_id ? ` · on ${me.current_incident_id}` : "");
      $("go-available").hidden = me.status === "AVAILABLE" || me.status === "BUSY";
      $("go-offline").hidden = me.status === "OFFLINE" || me.status === "BUSY";
    } catch (err) {
      $("me-info").textContent = err.status === 404
        ? `Hello ${user.name}. Your account is not linked to a responder team yet. Ask the command centre.`
        : err.message;
      $("go-available").hidden = $("go-offline").hidden = true;
    }
  }

  async function refreshAssignments() {
    const incidents = await api("/incidents?active=true&limit=20").catch(() => null);
    if (!incidents) return;
    const box = $("assignments");
    if (!incidents.length) {
      box.classList.add("muted");
      box.textContent = "No active assignments. Stay available and you will be notified.";
      return;
    }
    const timelines = await Promise.all(incidents.map((i) => api(`/incidents/${encodeURIComponent(i.id)}/timeline`).catch(() => [])));
    box.classList.remove("muted");
    box.innerHTML = incidents.map((inc, n) => assignmentCard(inc, timelines[n])).join("");
  }

  async function refreshHistory() {
    const done = await api("/incidents?active=false&limit=5").catch(() => null);
    if (!done) return;
    const box = $("history");
    box.classList.toggle("muted", done.length === 0);
    box.innerHTML = done.length
      ? `<ul class="plain">${done.map((i) => `<li><strong>${esc(i.id)}</strong> ${esc(i.type)} · ${esc(i.location_name || i.district || "")} ${badge(i.status, "s")} <span class="muted">${esc(ago(i.resolved_at))}</span></li>`).join("")}</ul>`
      : "Nothing yet.";
  }

  const refresh = () => Promise.all([refreshMe(), refreshAssignments(), refreshHistory()]);

  onAction(root, {
    async status({ status }) {
      await api("/responders/me/status", { method: "PATCH", body: { status } });
      toast(status === "AVAILABLE" ? "You are available for dispatch." : "You are offline.");
      await refreshMe();
    },
    async "share-location"() {
      const pos = await currentPosition(THIMPHU);
      await api("/responders/me/location", { method: "PATCH", body: { lat: pos.lat, lng: pos.lng } });
      $("location-info").textContent = `Location shared at ${new Date().toLocaleTimeString()}`
        + (pos.approximate ? " (browser location unavailable: used Thimphu centre)" : "");
      toast("Location shared.");
    },
    async progress({ id, stage }) {
      await api(`/incidents/${encodeURIComponent(id)}/progress`, { method: "POST", body: { stage } });
      toast(stage === "RESOLVED" ? `${id} resolved. Well done.` : `${id}: ${stage.replace("_", " ").toLowerCase()}`);
      await refresh();
    },
    async reject({ id }) {
      const reason = window.prompt(`Reject ${id}? Another team will be dispatched.\nReason (optional):`);
      if (reason === null) return;
      await api(`/incidents/${encodeURIComponent(id)}/reject`, { method: "POST", body: { reason: reason.trim() || null } });
      toast(`${id} rejected. Dispatch is finding another team.`);
      await refresh();
    },
  });

  poll(refresh);
}
