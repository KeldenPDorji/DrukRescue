#!/usr/bin/env python3
"""Seed demo data through the public API (so it exercises the gateway, auth and RBAC).

    python3 scripts/seed.py                              # docker-compose: http://localhost:8000
    python3 scripts/seed.py --base http://drukrescue.local

Creates: responder teams + vehicles around Thimphu/Paro/Punakha, two responder logins and one citizen login.
Admin credentials are read from ADMIN_EMAIL / ADMIN_PASSWORD, falling back to .env (BOOTSTRAP_ADMIN_*).
Safe to re-run: existing items (409) are skipped. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import secrets
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent

# (team, district, lat, lng)
TEAMS = [
    ("Rescue Team 01", "Thimphu", 27.4728, 89.6390),
    ("Rescue Team 02", "Thimphu", 27.4980, 89.6300),
    ("Rescue Team 03", "Thimphu", 27.4300, 89.6500),
    ("Rescue Team 04", "Thimphu", 27.4450, 89.6480),  # Babesa
    ("Rescue Team 05", "Paro", 27.4305, 89.4133),
    ("Rescue Team 06", "Paro", 27.4000, 89.4300),
    ("Rescue Team 07", "Punakha", 27.5916, 89.8774),
    ("Rescue Team 08", "Wangdue Phodrang", 27.4860, 89.8990),
]
# These two get a login, so you can demo the responder view. They are the nearest teams to Babesa, where reports land when the
# browser gives no location (it only does on https or localhost, so never on http://drukrescue.local).
LOGIN_TEAMS = {"Rescue Team 04": 1, "Rescue Team 03": 2}
# (registration, kind, district, lat, lng)
VEHICLES = [
    ("BP-1-A0001", "AMBULANCE", "Thimphu", 27.4700, 89.6400),
    ("BP-1-A0002", "AMBULANCE", "Thimphu", 27.4400, 89.6470),
    ("BP-1-F0001", "FIRE_TRUCK", "Thimphu", 27.4750, 89.6350),
    ("BP-1-R0001", "RESCUE", "Thimphu", 27.4460, 89.6490),
    ("BP-1-R0002", "RESCUE", "Thimphu", 27.4900, 89.6320),
    ("BP-1-P0001", "POLICE", "Thimphu", 27.4720, 89.6380),
    ("BP-2-A0001", "AMBULANCE", "Paro", 27.4300, 89.4150),
    ("BP-2-R0001", "RESCUE", "Paro", 27.4050, 89.4280),
    ("BP-3-A0001", "AMBULANCE", "Punakha", 27.5900, 89.8780),
    ("BP-3-R0001", "RESCUE", "Wangdue Phodrang", 27.4850, 89.9000),
]
# (name, district, lat, lng, capacity, contact_phone)
SHELTERS = [
    ("Babesa Higher Secondary School", "Thimphu", 27.4420, 89.6460, 250, "+975 2 351 001"),
    ("Changlimithang Stadium Hall", "Thimphu", 27.4660, 89.6400, 400, "+975 2 322 002"),
    ("Dechencholing Community Hall", "Thimphu", 27.5100, 89.6330, 120, None),
    ("Paro Higher Secondary School", "Paro", 27.4290, 89.4170, 200, "+975 8 271 003"),
    ("Punakha Dzong Hall", "Punakha", 27.5810, 89.8630, 150, None),
]

# (item, unit, quantity, low_stock_threshold), held in every district below. Punakha starts low on purpose,
# so the low-stock list and the dashboard have something to show.
STOCK = [
    ("MEDICAL_KIT", "kits", 120, 30),
    ("BLANKET", "pcs", 500, 100),
    ("WATER", "litres", 4000, 1000),
    ("FOOD", "packs", 900, 200),
    ("TENT", "pcs", 60, 15),
]
STOCK_DISTRICTS = {"Thimphu": 1.0, "Paro": 0.6, "Punakha": 0.2, "Wangdue Phodrang": 0.4}


def read_dotenv() -> dict[str, str]:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return {}
    pairs = (line.split("=", 1) for line in env_file.read_text().splitlines() if "=" in line and not line.startswith("#"))
    return {k.strip(): v.strip() for k, v in pairs}


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/") + "/api"
        self.token: str | None = None

    def call(self, method: str, path: str, body: dict | None = None, ok_conflict: bool = True):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                return json.loads(res.read() or b"null")
        except urllib.error.HTTPError as err:
            if err.code == 409 and ok_conflict:
                return None
            sys.exit(f"{method} {path} -> {err.code}: {err.read().decode()[:300]}")
        except urllib.error.URLError as err:
            sys.exit(f"Cannot reach {self.base} ({err.reason}). Is the stack running? (make up)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default=os.getenv("DRUKRESCUE_URL", "http://localhost:8000"))
    args = parser.parse_args()

    dotenv = read_dotenv()
    email = os.getenv("ADMIN_EMAIL") or dotenv.get("BOOTSTRAP_ADMIN_EMAIL")
    password = os.getenv("ADMIN_PASSWORD") or dotenv.get("BOOTSTRAP_ADMIN_PASSWORD")
    if not email or not password:
        sys.exit("Set ADMIN_EMAIL and ADMIN_PASSWORD (or create .env with `make env`).")

    api = Api(args.base)
    api.token = api.call("POST", "/auth/login", {"email": email, "password": password}, ok_conflict=False)["access_token"]
    print(f"Logged in as {email}")

    existing = {r["team"] for r in api.call("GET", "/responders")}
    demo_password = secrets.token_urlsafe(9)
    created_logins = []
    for team, district, lat, lng in TEAMS:
        if team in existing:
            continue
        user_id = None
        if team in LOGIN_TEAMS:
            n = LOGIN_TEAMS[team]
            login_email = f"responder{n}@drukrescue.bt"
            account = api.call("POST", "/auth/accounts", {"name": f"Responder {n}", "email": login_email,
                                                          "password": demo_password, "role": "RESPONDER"})
            if account:
                user_id = account["id"]
                created_logins.append(login_email)
        api.call("POST", "/responders", {"name": f"{team} lead", "team": team, "district": district,
                                         "lat": lat, "lng": lng, "user_id": user_id})
    print(f"Responders: {len(TEAMS)} teams")

    for registration, kind, district, lat, lng in VEHICLES:
        api.call("POST", "/vehicles", {"registration": registration, "kind": kind, "district": district, "lat": lat, "lng": lng})
    print(f"Vehicles: {len(VEHICLES)}")

    existing = {s["name"] for s in api.call("GET", "/shelters")}
    for name, district, lat, lng, capacity, phone in SHELTERS:
        if name not in existing:
            api.call("POST", "/shelters", {"name": name, "district": district, "lat": lat, "lng": lng,
                                           "capacity": capacity, "contact_phone": phone})
    print(f"Shelters: {len(SHELTERS)}")

    for district, share in STOCK_DISTRICTS.items():
        for item, unit, quantity, threshold in STOCK:
            api.call("POST", "/resources", {"item": item, "district": district, "quantity": int(quantity * share),
                                            "unit": unit, "low_stock_threshold": threshold})
    print(f"Resources: {len(STOCK_DISTRICTS) * len(STOCK)} stock entries")

    citizen = api.call("POST", "/auth/register", {"name": "Demo Citizen", "email": "citizen@drukrescue.bt",
                                                  "password": demo_password})
    if citizen:
        created_logins.append("citizen@drukrescue.bt")

    if created_logins:
        print("\nDemo logins created (password shown once):")
        for login in created_logins:
            print(f"  {login} / {demo_password}")


if __name__ == "__main__":
    main()
