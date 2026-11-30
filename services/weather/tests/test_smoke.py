from conftest import CITIZEN


def test_service_boots(client):
    assert client.get("/healthz").json()["status"] == "ok"
    assert "thimphu" in client.get("/weather", headers=CITIZEN).json()
