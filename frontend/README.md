# Frontend (task **B3**)

One web app with three role-based views. It is plain HTML + ES modules served by nginx, with no build step.
If the team prefers React/Vite, swap it in, but keep the same contract: the app is served on port 8080,
`/healthz` returns 200, and API calls go to `/api/...`.

"Live" status is **polling every 5 s** (`poll()` in `js/api.js`). There are no WebSockets, by design.

## What's done

- Login and citizen registration, with the JWT kept in `sessionStorage`
- Notifications panel (polls `/api/notifications/me`)
- **Citizen view** (`js/views/citizen.js`): active alerts (B1), report an emergency (browser geolocation,
  falls back to Babesa), "my reports" tracker, and the 3 nearest shelters with free beds (B2)
- **Responder view** (`js/views/responder.js`): go available / offline, share location, assignment cards with
  Accept → En route → On scene → Resolved, and Reject (B4), plus recently closed incidents
- **Command Centre** (`js/views/admin.js`): status tiles, incidents table (Verify / Re-dispatch / Cancel) sorted by
  urgency, timeline panel, issue/cancel area alerts, responders and vehicles, analytics stats (D3), and a form that
  creates a responder login and team in one go
- `js/ui.js`: shared helpers (badges, `onAction` click delegation, toast, map links, geolocation)

When a teammate's service isn't deployed yet (e.g. analytics), its card says "not available yet" instead of breaking.

Rules:
- Build HTML from data only via `esc()` or `textContent` (XSS). The nginx CSP blocks inline scripts
  **and inline styles**: wire buttons with `data-action` + `onAction()`, and style with classes in `css/style.css`.
- Never put tokens in URLs or `localStorage`.

## Run it

- With everything: `make up`, then open http://localhost:8080
- Frontend only, against a running gateway: `docker compose up -d --build frontend`
