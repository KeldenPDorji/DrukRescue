// Citizen view: active alerts, report an emergency, track your reports (polls every 5 s),
// and the 3 nearest shelters with free beds.
import { api, esc, poll } from "../api.js";
import { ago, badge, currentPosition, mapLink, unavailable } from "../ui.js";

const TYPES = ["FLOOD", "GLOF", "LANDSLIDE", "EARTHQUAKE", "FIRE", "ACCIDENT", "MEDICAL", "OTHER"];
const SEVERITIES = ["LOW", "MEDIUM", "HIGH", "CRITICAL"];
const BABESA = { lat: 27.4447, lng: 89.6476 }; // fallback when the browser can't give a location

function steps(inc) {
  const order = ["REPORTED", "VERIFIED", "DISPATCHED", "IN_PROGRESS", "RESOLVED"];
  if (inc.status === "CANCELLED") return `<span>✕ Cancelled</span>`;
  const reached = order.indexOf(inc.status);
  const labels = ["Reported", "Verified", "Team assigned", "On scene", "Resolved"];
  return labels.map((l, i) => `<span class="${i <= reached ? "done" : ""}">${i <= reached ? "✓" : "○"} ${l}</span>`).join("");
}

export function renderCitizen(root) {
  root.innerHTML = `
    <section class="card" id="alerts-card" hidden>
      <h1>Active alerts</h1>
      <div id="alerts"></div>
    </section>
    <section class="card">
      <h1>Report an emergency</h1>
      <form id="report">
        <div class="row">
          <label>Type <select name="type">${TYPES.map((t) => `<option>${t}</option>`).join("")}</select></label>
          <label>Severity <select name="severity">${SEVERITIES.map((s) => `<option ${s === "MEDIUM" ? "selected" : ""}>${s}</option>`).join("")}</select></label>
        </div>
        <label>What is happening? <textarea name="description" required minlength="3" maxlength="2000"></textarea></label>
        <div class="row">
          <label>Place <input name="location_name" placeholder="e.g. Babesa"></label>
          <label>District <input name="district" placeholder="e.g. Thimphu"></label>
        </div>
        <button>Send report</button>
        <p class="error" id="report-error"></p>
      </form>
    </section>
    <section class="card">
      <h1>My reports</h1>
      <div id="my-incidents" class="muted">Loading…</div>
    </section>
    <section class="card">
      <div class="card-head">
        <h1>Nearest shelters</h1>
        <button class="secondary small" id="shelters-refresh">Update my location</button>
      </div>
      <div id="shelters" class="muted">Finding your location…</div>
    </section>`;

  document.getElementById("report").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = Object.fromEntries(new FormData(e.target));
    const { lat, lng } = await currentPosition(BABESA);
    try {
      await api("/incidents", { method: "POST", body: { ...form, lat, lng } });
      e.target.reset();
      refresh();
    } catch (err) {
      document.getElementById("report-error").textContent = err.message;
    }
  });

  const list = document.getElementById("my-incidents");
  const refresh = async () => {
    const incidents = await api("/incidents?limit=20").catch(() => null);
    if (!incidents) return;
    list.classList.toggle("muted", incidents.length === 0);
    list.innerHTML = incidents.length ? incidents.map((i) => `
      <div class="incident">
        <strong>${esc(i.id)}</strong> · ${esc(i.type)} · ${esc(i.location_name || i.district || "")}
        <div class="steps">${steps(i)}</div>
        ${i.assigned_team ? `<div>${esc(i.assigned_team)} with ${esc(i.assigned_vehicle_name)}${i.eta_minutes ? ` · ETA ~${Math.round(i.eta_minutes)} min` : ""}</div>` : ""}
      </div>`).join("") : "No reports yet.";
  };
  poll(refresh);
  poll(refreshAlerts, 15000);

  let here = null;
  const sheltersBox = document.getElementById("shelters");
  async function refreshShelters() {
    here ??= await currentPosition(BABESA);
    try {
      const shelters = await api(`/shelters/nearby?lat=${here.lat}&lng=${here.lng}&limit=3`);
      sheltersBox.classList.toggle("muted", shelters.length === 0);
      sheltersBox.innerHTML = (here.approximate ? `<p class="muted small">Location unavailable: showing shelters near Babesa.</p>` : "")
        + (shelters.length ? shelters.map((s) => `
          <div class="shelter">
            <div class="row-between"><strong>${esc(s.name)}</strong><span class="free">${esc(s.free)} beds free</span></div>
            <div class="muted small">${esc(s.district)} · ${esc(s.distance_km.toFixed(1))} km away · ${mapLink(s.lat, s.lng, "Directions")}
              ${s.contact_phone ? ` · <a href="tel:${esc(s.contact_phone.replace(/[^0-9+]/g, ""))}">${esc(s.contact_phone)}</a>` : ""}</div>
            <div class="meter" role="img" aria-label="${esc(s.occupied)} of ${esc(s.capacity)} beds taken"><span class="w-${Math.min(10, Math.round((10 * s.occupied) / Math.max(s.capacity, 1)))}"></span></div>
          </div>`).join("") : "No open shelters with free space nearby.");
    } catch (err) {
      sheltersBox.textContent = unavailable(err, "Shelter information");
    }
  }
  document.getElementById("shelters-refresh").addEventListener("click", () => {
    here = null;
    sheltersBox.textContent = "Finding your location…";
    refreshShelters();
  });
  poll(refreshShelters, 30000);
}

async function refreshAlerts() {
  const card = document.getElementById("alerts-card");
  try {
    const alerts = await api("/alerts?active=true&limit=5");
    card.hidden = alerts.length === 0;
    document.getElementById("alerts").innerHTML = alerts.map((a) => `
      <div class="alert-item sev-border-${esc(a.severity)}">
        <div class="row-between"><strong>${esc(a.title)}</strong>${badge(a.severity)}</div>
        <div>${esc(a.message)}</div>
        <div class="muted small">${esc(a.district || "Nationwide")} · ${esc(ago(a.issued_at))}</div>
      </div>`).join("");
  } catch (err) {
    card.hidden = true; // nothing to warn about if the alert service is not up; notifications still arrive
    console.warn(unavailable(err, "Alerts"));
  }
}
