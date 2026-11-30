import threading

import pytest
from conftest import ADMIN, CITIZEN


def make(client, item="BLANKET", district="Thimphu", quantity=100, threshold=20, **kw):
    res = client.post("/resources", headers=ADMIN, json={
        "item": item, "district": district, "quantity": quantity, "unit": "pcs", "low_stock_threshold": threshold, **kw,
    })
    assert res.status_code == 201, res.text
    return res.json()


def adjust(client, stock_id, delta, reason="issued to shelter", headers=ADMIN):
    return client.post(f"/resources/{stock_id}/adjust", json={"delta": delta, "reason": reason}, headers=headers)


def test_create_list_and_filter(client):
    make(client, item="BLANKET", district="Thimphu")
    make(client, item="WATER", district="Thimphu")
    make(client, item="WATER", district="Paro")

    def listed(**params):
        res = client.get("/resources", params=params, headers=CITIZEN)
        return [(s["district"], s["item"]) for s in res.json()]

    assert listed() == [("Paro", "WATER"), ("Thimphu", "BLANKET"), ("Thimphu", "WATER")]
    assert listed(district="Thimphu") == [("Thimphu", "BLANKET"), ("Thimphu", "WATER")]
    assert listed(item="WATER") == [("Paro", "WATER"), ("Thimphu", "WATER")]
    assert listed(item="WATER", district="Paro") == [("Paro", "WATER")]
    assert client.get("/resources", params={"item": "GOLD"}, headers=CITIZEN).status_code == 422


def test_get_one_and_404(client):
    s = make(client)
    assert client.get(f"/resources/{s['id']}", headers=CITIZEN).json()["quantity"] == 100
    assert client.get("/resources/999", headers=CITIZEN).status_code == 404


def test_duplicate_item_and_district_conflicts(client):
    make(client)
    body = {"item": "BLANKET", "district": "Thimphu", "quantity": 1, "unit": "pcs"}
    assert client.post("/resources", json=body, headers=ADMIN).status_code == 409
    # Surrounding spaces don't create a second entry for the same warehouse.
    assert client.post("/resources", json={**body, "district": " Thimphu "}, headers=ADMIN).status_code == 409
    assert client.post("/resources", json={**body, "district": "Paro"}, headers=ADMIN).status_code == 201


def test_low_stock_includes_the_threshold_itself(client):
    make(client, district="Below", quantity=5, threshold=20)
    make(client, district="Equal", quantity=20, threshold=20)
    make(client, district="Above", quantity=21, threshold=20)
    res = client.get("/resources/low-stock", headers=CITIZEN)
    assert [s["district"] for s in res.json()] == ["Below", "Equal"]
    assert all(s["low_stock"] for s in res.json())


def test_adjust_up_and_down(client):
    s = make(client, quantity=100)
    assert adjust(client, s["id"], -30).json()["quantity"] == 70
    assert adjust(client, s["id"], 5, reason="delivery").json()["quantity"] == 75
    assert adjust(client, s["id"], -75).json()["quantity"] == 0  # exactly zero is allowed


def test_adjust_only_touches_that_one_entry(client):
    a, b = make(client, district="Thimphu", quantity=100), make(client, district="Paro", quantity=100)
    adjust(client, a["id"], -30)
    assert client.get(f"/resources/{b['id']}", headers=CITIZEN).json()["quantity"] == 100


def test_adjust_never_goes_below_zero(client):
    s = make(client, quantity=10)
    res = adjust(client, s["id"], -11)
    assert res.status_code == 409 and "Only 10 pcs" in res.json()["detail"]
    assert client.get(f"/resources/{s['id']}", headers=CITIZEN).json()["quantity"] == 10  # unchanged


def test_adjust_cannot_overflow(client):
    s = make(client, quantity=1_000_000_000)
    assert adjust(client, s["id"], 1).status_code == 409


def test_concurrent_adjusts_never_overdraw(client, tmp_path):
    """20 requests race to take 10 each from a stock of 100: exactly 10 may win.

    Uses a file database so every thread really has its own connection and transaction
    (the default in-memory test database shares one connection).
    """
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import Session

    import app.main as main
    from app.models import Base, Stock
    from drukcommon import Principal, Role

    engine = create_engine(f"sqlite:///{tmp_path}/race.db", connect_args={"timeout": 30})
    event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA journal_mode=WAL"))
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Stock(id=1, item="WATER", district="Thimphu", quantity=100, unit="litres"))
        db.commit()

    barrier, results = threading.Barrier(20), []

    def take():
        barrier.wait()
        with Session(engine, expire_on_commit=False) as db:
            try:
                main.adjust(1, main.Adjust(delta=-10, reason="race"), Principal("admin-1", Role.ADMIN), db)
                results.append(200)
            except main.HTTPException as exc:
                results.append(exc.status_code)

    threads = [threading.Thread(target=take) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(results) == [200] * 10 + [409] * 10
    with Session(engine) as db:
        assert db.get(Stock, 1).quantity == 0


@pytest.mark.parametrize("body", [
    {"delta": 0, "reason": "nothing"},
    {"delta": -1, "reason": ""},
    {"delta": -1, "reason": "   "},
    {"delta": -1},
    {"delta": 1.5, "reason": "half a kit"},
    {"delta": 10**12, "reason": "too many"},
])
def test_adjust_validation(client, body):
    s = make(client)
    assert client.post(f"/resources/{s['id']}/adjust", json=body, headers=ADMIN).status_code == 422


def test_adjust_unknown_is_404(client):
    assert adjust(client, 999, 1).status_code == 404


def test_patch_threshold_and_unit_but_not_quantity(client):
    s = make(client, quantity=100, threshold=20)
    res = client.patch(f"/resources/{s['id']}", json={"low_stock_threshold": 150, "unit": "packs"}, headers=ADMIN)
    assert res.status_code == 200
    assert res.json()["unit"] == "packs" and res.json()["low_stock"] is True
    assert client.patch(f"/resources/{s['id']}", json={"quantity": 5}, headers=ADMIN).status_code == 422
    assert client.patch(f"/resources/{s['id']}", json={"unit": None}, headers=ADMIN).status_code == 422
    assert client.patch(f"/resources/{s['id']}", json={"low_stock_threshold": -1}, headers=ADMIN).status_code == 422
    assert client.patch("/resources/999", json={"unit": "x"}, headers=ADMIN).status_code == 404


@pytest.mark.parametrize("change", [
    {"item": "GOLD"}, {"quantity": -1}, {"district": ""}, {"unit": ""}, {"low_stock_threshold": -1}, {"unit": "x" * 17},
])
def test_create_validation(client, change):
    body = {"item": "TENT", "district": "Paro", "quantity": 1, "unit": "pcs", "low_stock_threshold": 0, **change}
    assert client.post("/resources", json=body, headers=ADMIN).status_code == 422


def test_writes_are_admin_only(client):
    s = make(client)
    body = {"item": "TENT", "district": "Paro", "quantity": 1, "unit": "pcs"}
    responder = {"X-User-Id": "resp-1", "X-User-Role": "RESPONDER"}
    for headers in (CITIZEN, responder):
        assert client.post("/resources", json=body, headers=headers).status_code == 403
        assert client.patch(f"/resources/{s['id']}", json={"unit": "x"}, headers=headers).status_code == 403
        assert adjust(client, s["id"], 1, headers=headers).status_code == 403
        assert client.get("/resources", headers=headers).status_code == 200
    assert client.get("/resources").status_code == 401


def test_metrics(client):
    make(client, item="WATER", district="Paro", quantity=7, threshold=10)
    text = client.get("/metrics").text
    assert 'drukrescue_resource_quantity{district="Paro",item="WATER"} 7.0' in text
    assert "drukrescue_resource_low_stock 1.0" in text
