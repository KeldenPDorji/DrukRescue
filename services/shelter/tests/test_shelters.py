from conftest import ADMIN, CITIZEN

BABESA = {"name": "Babesa Higher Secondary School", "district": "Thimphu", "lat": 27.4447, "lng": 89.6476,
          "capacity": 200, "contact_phone": "+975 2 351 234"}
CHANGJIJI = {"name": "Changjiji Community Hall", "district": "Thimphu", "lat": 27.4797, "lng": 89.6427, "capacity": 80}
PARO = {"name": "Paro Dzong Hall", "district": "Paro", "lat": 27.4305, "lng": 89.4133, "capacity": 120}


def make(client, body=BABESA, **kw):
    res = client.post("/shelters", json={**body, **kw}, headers=ADMIN)
    assert res.status_code == 201, res.text
    return res.json()


def test_create_and_get(client):
    s = make(client, occupied=50)
    assert s["free"] == 150 and s["is_open"] is True
    assert client.get(f"/shelters/{s['id']}", headers=CITIZEN).json()["name"] == BABESA["name"]


def test_missing_is_404(client):
    assert client.get("/shelters/999", headers=CITIZEN).status_code == 404
    assert client.patch("/shelters/999", json={"occupied": 1}, headers=ADMIN).status_code == 404
    assert client.delete("/shelters/999", headers=ADMIN).status_code == 404


def test_citizens_cannot_write(client):
    s = make(client)
    assert client.post("/shelters", json=PARO, headers=CITIZEN).status_code == 403
    assert client.patch(f"/shelters/{s['id']}", json={"occupied": 1}, headers=CITIZEN).status_code == 403
    assert client.delete(f"/shelters/{s['id']}", headers=CITIZEN).status_code == 403
    assert client.get("/shelters").status_code == 401


def test_validation(client):
    for bad in ({"capacity": -1}, {"lat": 91}, {"occupied": 201}, {"name": ""}, {"contact_phone": "<script>"}):
        assert client.post("/shelters", json={**BABESA, **bad}, headers=ADMIN).status_code == 422, bad


def test_duplicate_name_conflicts(client):
    make(client)
    assert client.post("/shelters", json=BABESA, headers=ADMIN).status_code == 409


def test_list_filters(client):
    make(client)
    closed = make(client, CHANGJIJI, is_open=False)
    make(client, PARO)
    assert len(client.get("/shelters", headers=CITIZEN).json()) == 3
    thimphu = client.get("/shelters", params={"district": "Thimphu"}, headers=CITIZEN).json()
    assert {s["name"] for s in thimphu} == {BABESA["name"], CHANGJIJI["name"]}
    open_thimphu = client.get("/shelters", params={"district": "Thimphu", "open_only": "true"}, headers=CITIZEN).json()
    assert [s["name"] for s in open_thimphu] == [BABESA["name"]]
    assert closed["id"] not in [s["id"] for s in open_thimphu]


def test_patch_occupancy(client):
    s = make(client)
    res = client.patch(f"/shelters/{s['id']}", json={"occupied": 190}, headers=ADMIN)
    assert res.status_code == 200 and res.json()["free"] == 10
    # More people than beds, against the stored capacity: 409; both in one body: 422
    assert client.patch(f"/shelters/{s['id']}", json={"occupied": 201}, headers=ADMIN).status_code == 409
    assert client.patch(f"/shelters/{s['id']}", json={"capacity": 100}, headers=ADMIN).status_code == 409
    assert client.patch(f"/shelters/{s['id']}", json={"capacity": 10, "occupied": 11}, headers=ADMIN).status_code == 422
    assert client.patch(f"/shelters/{s['id']}", json={"capacity": None}, headers=ADMIN).status_code == 422
    assert client.get(f"/shelters/{s['id']}", headers=ADMIN).json()["occupied"] == 190


def test_delete(client):
    s = make(client)
    assert client.delete(f"/shelters/{s['id']}", headers=ADMIN).status_code == 204
    assert client.get(f"/shelters/{s['id']}", headers=CITIZEN).status_code == 404


def test_nearby_skips_closed_and_full_and_sorts(client, location):
    babesa = make(client)
    make(client, CHANGJIJI, is_open=False)
    make(client, PARO, occupied=120)  # full
    far = make(client, name="Wangdue School", district="Wangdue", lat=27.48, lng=89.90, capacity=50)

    res = client.get("/shelters/nearby", params={"lat": 27.45, "lng": 89.65}, headers=CITIZEN)
    assert res.status_code == 200
    results = res.json()
    assert [s["id"] for s in results] == [babesa["id"], far["id"]]
    assert results[0]["free"] == 200 and results[0]["distance_km"] < results[1]["distance_km"]
    assert location.requests[0]["limit"] == 5


def test_nearby_limit_and_empty(client, location):
    assert client.get("/shelters/nearby", params={"lat": 27.45, "lng": 89.65}, headers=CITIZEN).json() == []
    assert location.requests == []  # nothing to rank, so Location is not called
    make(client)
    make(client, CHANGJIJI)
    res = client.get("/shelters/nearby", params={"lat": 27.45, "lng": 89.65, "limit": 1}, headers=CITIZEN)
    assert len(res.json()) == 1
    assert client.get("/shelters/nearby", params={"lat": 100, "lng": 89.65}, headers=CITIZEN).status_code == 422


def test_nearby_when_location_is_down(client, location):
    make(client)
    location.down = True
    assert client.get("/shelters/nearby", params={"lat": 27.45, "lng": 89.65}, headers=CITIZEN).status_code == 503


def test_free_beds_gauge(client):
    make(client, occupied=50)
    make(client, CHANGJIJI, is_open=False)
    metrics = client.get("/metrics").text
    assert 'drukrescue_shelter_free_beds{district="Thimphu"} 150.0' in metrics
