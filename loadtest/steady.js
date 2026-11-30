// k6 steady low-rate traffic for the zero-downtime check (TASKS.md C4, demo step 9).
// Run it while a Deployment rolls (scripts/zero-downtime.sh does both). Pass = 0 failed requests.
//
//   k6 run -e BASE_URL=http://drukrescue.local -e CITIZEN_EMAIL=... -e CITIZEN_PASSWORD=... \
//          [-e RATE=5] [-e DURATION=90s] loadtest/steady.js
//
// Each iteration lists the citizen's incidents (gateway -> incident) and reads one public endpoint,
// so a rollout of gateway or incident is exercised. Reads only: nothing to clean up afterwards.
import http from "k6/http";
import { check } from "k6";
import { textSummary } from "https://jslib.k6.io/k6-summary/0.0.2/index.js";

const BASE = `${__ENV.BASE_URL || "http://localhost:8000"}/api`;
const PATH = __ENV.TARGET_PATH || "/incidents?limit=5";

export const options = {
  scenarios: {
    steady: {
      executor: "constant-arrival-rate",
      rate: Number(__ENV.RATE || 5),
      timeUnit: "1s",
      duration: __ENV.DURATION || "90s",
      preAllocatedVUs: 10,
      maxVUs: 30,
    },
  },
  thresholds: {
    http_req_failed: ["rate==0"], // zero failed requests during the rollout
    checks: ["rate==1"],
  },
};

export function setup() {
  const res = http.post(`${BASE}/auth/login`,
    JSON.stringify({ email: __ENV.CITIZEN_EMAIL, password: __ENV.CITIZEN_PASSWORD }),
    { headers: { "Content-Type": "application/json" } });
  if (res.status !== 200) throw new Error(`login failed: ${res.status} ${res.body}`);
  return { token: res.json("access_token") };
}

export default function (data) {
  const res = http.get(`${BASE}${PATH}`, { headers: { Authorization: `Bearer ${data.token}` }, tags: { name: "read" } });
  check(res, { "200": (r) => r.status === 200 });
}

export function handleSummary(data) {
  const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
  const dir = __ENV.RESULTS_DIR || "loadtest/results";
  return {
    stdout: textSummary(data, { indent: " ", enableColors: true }),
    [`${dir}/steady-${stamp}.txt`]: textSummary(data, { indent: " ", enableColors: false }),
  };
}
