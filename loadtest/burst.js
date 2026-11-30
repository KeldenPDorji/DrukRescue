// k6 burst test: 100 incident reports in under a minute, so the dispatch.requests queue grows
// and the Dispatch HPA scales 2 -> 6 (rescue.md section 12). Owner: TASKS.md C1. See loadtest/README.md.
//
//   python3 loadtest/units.py add --base http://drukrescue.local     # once: 100 extra teams + vehicles
//   k6 run -e BASE_URL=http://drukrescue.local -e CITIZEN_EMAIL=... -e CITIZEN_PASSWORD=... \
//          -e ADMIN_EMAIL=... -e ADMIN_PASSWORD=... loadtest/burst.js
//   python3 loadtest/units.py cleanup --base http://drukrescue.local  # cancel the reports, free the units
//
// Verification: every report is verified by the admin right after it is created, so AUTO_VERIFY can stay
// "false" for the demo walkthrough. If AUTO_VERIFY is "true", leave ADMIN_* out: the verify step is skipped
// (but then teardown can't measure dispatch, because only admins see every incident).
//
// After the burst, teardown polls the incidents (as admin) until every report is DISPATCHED or WAIT_SECONDS
// pass, and records time-to-dispatch. Without enough free units, reports stay VERIFIED ("unassigned" after
// DISPATCH_MAX_ATTEMPTS). That still shows the scaling, but the summary then says how many were unassigned.
import http from "k6/http";
import { check, sleep } from "k6";
import { Counter, Trend } from "k6/metrics";
import { textSummary } from "https://jslib.k6.io/k6-summary/0.0.2/index.js";

const BASE = `${__ENV.BASE_URL || "http://localhost:8000"}/api`;
const TYPES = ["FLOOD", "LANDSLIDE", "FIRE", "MEDICAL", "ACCIDENT"];
const REPORTS = Number(__ENV.REPORTS || 100);
const WAIT_SECONDS = Number(__ENV.WAIT_SECONDS || 180);
const MARKER = "Load test"; // location_name; loadtest/units.py cleanup cancels these

const reported = new Counter("incidents_reported");
const verified = new Counter("incidents_verified");
const dispatched = new Counter("incidents_dispatched");
const undispatched = new Counter("incidents_not_dispatched");
const timeToDispatch = new Trend("time_to_dispatch", true);

export const options = {
  scenarios: {
    burst: { executor: "shared-iterations", vus: 20, iterations: REPORTS, maxDuration: "60s" },
  },
  teardownTimeout: `${WAIT_SECONDS + 30}s`,
  thresholds: {
    http_req_failed: ["rate<0.01"],
    "http_req_duration{name:report}": ["p(95)<1000"],
    "http_req_duration{name:verify}": ["p(95)<1000"],
    incidents_reported: [`count>=${REPORTS}`],
    checks: ["rate>0.99"],
  },
};

const json = (token) => ({
  headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
});

function login(email, password) {
  const res = http.post(`${BASE}/auth/login`, JSON.stringify({ email, password }), json());
  if (!check(res, { "logged in": (r) => r.status === 200 })) {
    throw new Error(`login failed for ${email}: ${res.status} ${res.body}`);
  }
  return res.json("access_token");
}

export function setup() {
  if (!__ENV.CITIZEN_EMAIL) throw new Error("set CITIZEN_EMAIL and CITIZEN_PASSWORD (from make seed)");
  return {
    citizen: login(__ENV.CITIZEN_EMAIL, __ENV.CITIZEN_PASSWORD),
    admin: __ENV.ADMIN_EMAIL ? login(__ENV.ADMIN_EMAIL, __ENV.ADMIN_PASSWORD) : null,
    startedAt: new Date().toISOString(),
  };
}

export default function (data) {
  const body = {
    type: TYPES[Math.floor(Math.random() * TYPES.length)],
    severity: "HIGH",
    description: "Load test report",
    lat: 27.44 + Math.random() * 0.06,
    lng: 89.62 + Math.random() * 0.05,
    district: "Thimphu",
    location_name: MARKER,
  };
  const res = http.post(`${BASE}/incidents`, JSON.stringify(body), { ...json(data.citizen), tags: { name: "report" } });
  if (!check(res, { "reported (201)": (r) => r.status === 201 })) return;
  reported.add(1);

  if (data.admin && res.json("status") === "REPORTED") {
    const verify = http.post(`${BASE}/incidents/${res.json("id")}/verify`, null, { ...json(data.admin), tags: { name: "verify" } });
    if (check(verify, { "verified (200)": (r) => r.status === 200 })) verified.add(1);
  }
}

// Wait for Dispatch to drain the queue and measure reported -> dispatched for this run's incidents.
export function teardown(data) {
  if (!data.admin) {
    console.warn("no ADMIN_EMAIL: skipping the dispatch measurement");
    return;
  }
  const since = Date.parse(data.startedAt);
  const deadline = Date.now() + WAIT_SECONDS * 1000;
  let mine = [];
  for (;;) {
    const res = http.get(`${BASE}/incidents?limit=500`, { ...json(data.admin), tags: { name: "poll" } });
    mine = (res.status === 200 ? res.json() : []).filter(
      (i) => i.location_name === MARKER && Date.parse(i.created_at) >= since - 1000,
    );
    const waiting = mine.filter((i) => !i.dispatched_at && i.status === "VERIFIED").length;
    console.log(`teardown: ${mine.length - waiting}/${mine.length} dispatched, ${waiting} waiting`);
    if (waiting === 0 || Date.now() > deadline) break;
    sleep(5);
  }
  for (const i of mine) {
    if (i.dispatched_at) {
      dispatched.add(1);
      timeToDispatch.add(Date.parse(i.dispatched_at) - Date.parse(i.created_at));
    } else {
      undispatched.add(1);
    }
  }
}

export function handleSummary(data) {
  const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
  const dir = __ENV.RESULTS_DIR || "loadtest/results";
  const text = textSummary(data, { indent: " ", enableColors: false });
  return {
    stdout: textSummary(data, { indent: " ", enableColors: true }),
    [`${dir}/burst-${stamp}.txt`]: text,
    [`${dir}/burst-${stamp}.json`]: JSON.stringify(data, null, 2),
  };
}
