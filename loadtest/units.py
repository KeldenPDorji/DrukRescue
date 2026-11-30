#!/usr/bin/env python3
"""Prepare and clean up for the burst test (TASKS.md C1). Standard library only.

    python3 loadtest/units.py add [--count 100] [--base http://drukrescue.local]
    python3 loadtest/units.py cleanup [--base ...]     # cancel load-test incidents -> Dispatch frees the units
    python3 loadtest/units.py remove [--base ...]      # delete the load-test teams and vehicles again

Why: `make seed` creates 8 teams and 10 vehicles. With 100 reports, ~90 would end up "unassigned"
after DISPATCH_MAX_ATTEMPTS. That still scales Dispatch, but a clean run should assign every report,
so `add` creates `--count` extra teams ("Load Team NNN") and vehicles ("LT-NNN") around Thimphu.

Calls are paced (~100/min) to stay under the gateway's per-user limit (RATE_LIMIT_PER_MINUTE=120).
Admin credentials: ADMIN_EMAIL / ADMIN_PASSWORD, falling back to .env (BOOTSTRAP_ADMIN_*).
"""

from __future__ import annotations

import argparse
import os
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from seed import Api, read_dotenv  # noqa: E402

TEAM_PREFIX = "Load Team "
VEHICLE_PREFIX = "LT-"
INCIDENT_MARKER = "Load test"  # location_name used by burst.js
KINDS = ["RESCUE", "AMBULANCE", "FIRE_TRUCK", "POLICE"]
PACE_SECONDS = 0.6


def login(base: str) -> Api:
    dotenv = read_dotenv()
    email = os.getenv("ADMIN_EMAIL") or dotenv.get("BOOTSTRAP_ADMIN_EMAIL")
    password = os.getenv("ADMIN_PASSWORD") or dotenv.get("BOOTSTRAP_ADMIN_PASSWORD")
    if not email or not password:
        sys.exit("Set ADMIN_EMAIL and ADMIN_PASSWORD (or BOOTSTRAP_ADMIN_* in .env)")
    api = Api(base)
    api.token = api.call("POST", "/auth/login", {"email": email, "password": password}, ok_conflict=False)["access_token"]
    return api


def paced(api: Api, method: str, path: str, body: dict | None = None):
    result = api.call(method, path, body)
    time.sleep(PACE_SECONDS)
    return result


def add(api: Api, count: int) -> None:
    rng = random.Random(42)  # noqa: S311 - map positions, not security; same positions every run
    teams = {r["team"] for r in api.call("GET", "/responders")}
    regs = {v["registration"] for v in api.call("GET", "/vehicles")}
    created = 0
    for i in range(1, count + 1):
        lat, lng = 27.44 + rng.random() * 0.06, 89.62 + rng.random() * 0.05
        team = f"{TEAM_PREFIX}{i:03d}"
        if team not in teams:
            paced(api, "POST", "/responders", {"name": f"{team} lead", "team": team, "district": "Thimphu",
                                               "lat": lat, "lng": lng})
            created += 1
        reg = f"{VEHICLE_PREFIX}{i:03d}"
        if reg not in regs:
            paced(api, "POST", "/vehicles", {"registration": reg, "kind": KINDS[i % len(KINDS)], "district": "Thimphu",
                                             "lat": lat + 0.001, "lng": lng + 0.001})
            created += 1
    print(f"Load-test units: {count} teams + {count} vehicles ({created} created now)")


def cleanup(api: Api) -> None:
    active = api.call("GET", "/incidents?active=true&limit=500") or []
    mine = [i for i in active if i.get("location_name") == INCIDENT_MARKER]
    for inc in mine:
        paced(api, "POST", f"/incidents/{inc['id']}/cancel", {"reason": "load test cleanup"})
    print(f"Cancelled {len(mine)} load-test incidents; Dispatch releases their units.")


def remove(api: Api) -> None:
    removed = 0
    for r in api.call("GET", "/responders"):
        if r["team"].startswith(TEAM_PREFIX):
            if r["status"] == "BUSY":
                print(f"skip {r['team']}: still BUSY on {r['current_incident_id']} (run cleanup first)")
                continue
            paced(api, "DELETE", f"/responders/{r['id']}")
            removed += 1
    for v in api.call("GET", "/vehicles"):
        if v["registration"].startswith(VEHICLE_PREFIX):
            if v["status"] == "BUSY":
                print(f"skip {v['registration']}: still BUSY (run cleanup first)")
                continue
            paced(api, "DELETE", f"/vehicles/{v['id']}")
            removed += 1
    print(f"Removed {removed} load-test units")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["add", "cleanup", "remove"])
    parser.add_argument("--base", default="http://localhost:8000")
    parser.add_argument("--count", type=int, default=100)
    args = parser.parse_args()
    api = login(args.base)
    {"add": lambda: add(api, args.count), "cleanup": lambda: cleanup(api), "remove": lambda: remove(api)}[args.command]()


if __name__ == "__main__":
    main()
