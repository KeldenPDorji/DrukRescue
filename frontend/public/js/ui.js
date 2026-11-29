// Small UI helpers shared by the views. Everything that ends up in innerHTML goes through esc().
import { esc } from "./api.js";

// Coloured pill for a status / severity value, e.g. badge("CRITICAL").
export function badge(value, prefix = "b") {
  const v = String(value ?? "").toUpperCase();
  return `<span class="badge ${prefix}-${esc(v)}">${esc(v.replace(/_/g, " "))}</span>`;
}

// "3 min ago" / "2 h ago" / a date, from an ISO string.
export function ago(iso) {
  if (!iso) return "";
  const seconds = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}

export function clock(iso) {
  return iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
}

// Link that opens a point on OpenStreetMap (navigation, so the CSP's connect-src doesn't apply).
export function mapLink(lat, lng, label = "Map") {
  if (lat == null || lng == null) return "";
  const url = `https://www.openstreetmap.org/?mlat=${Number(lat)}&mlon=${Number(lng)}#map=16/${Number(lat)}/${Number(lng)}`;
  return `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`;
}

// One click handler for the whole view: <button data-action="verify" data-id="…">.
// The CSP forbids inline onclick=, so this is how buttons are wired.
export function onAction(root, handlers) {
  root.addEventListener("click", async (e) => {
    const el = e.target.closest("[data-action]");
    if (!el || !root.contains(el) || !handlers[el.dataset.action]) return;
    e.preventDefault();
    if (el.disabled) return;
    el.disabled = true;
    try {
      await handlers[el.dataset.action](el.dataset, el);
    } catch (err) {
      toast(err.message, true);
    } finally {
      el.disabled = false;
    }
  });
}

// Brief message at the top of the screen (errors stay longer).
export function toast(message, isError = false) {
  let box = document.getElementById("toast");
  if (!box) {
    box = document.createElement("div");
    box.id = "toast";
    box.setAttribute("role", "status");
    document.body.append(box);
  }
  box.textContent = message;
  box.className = isError ? "show error-toast" : "show";
  clearTimeout(box._timer);
  box._timer = setTimeout(() => { box.className = ""; }, isError ? 6000 : 3000);
}

// Friendlier text when a teammate's service isn't merged/deployed yet.
export function unavailable(err, what) {
  if (err?.status === 501 || err?.status === 404 || err?.status === 502 || err?.status === 503) {
    return `${what} is not available yet.`;
  }
  return err?.message || `Could not load ${what.toLowerCase()}.`;
}

// The browser's own timeout only starts after the user answers the permission prompt,
// so a prompt that is ignored would wait forever: fall back after `waitMs` regardless.
export function currentPosition(fallback, waitMs = 6000) {
  return new Promise((resolve) => {
    const approx = () => resolve({ ...fallback, approximate: true });
    if (!navigator.geolocation) return approx();
    const timer = setTimeout(approx, waitMs);
    navigator.geolocation.getCurrentPosition(
      (p) => { clearTimeout(timer); resolve({ lat: p.coords.latitude, lng: p.coords.longitude }); },
      () => { clearTimeout(timer); approx(); },
      { timeout: waitMs, maximumAge: 60000 },
    );
  });
}
