import pytest

from app.api.signals import get_price_feed
from app.main import app
from tests.test_signals import FakePrices


def _headers(client, email="alice@example.com"):
    token = client.post("/api/v1/auth/signup", json={"email": email, "password": "correct-horse"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(db_client):
    app.dependency_overrides[get_price_feed] = lambda: FakePrices(last=250.0)
    yield db_client
    app.dependency_overrides.pop(get_price_feed, None)


def test_every_agent_route_needs_a_signed_in_user(client):
    for path in ["/api/v1/signals", "/api/v1/signals/scorecard", "/api/v1/news/impacts", "/api/v1/news/holding-warnings", "/api/v1/sources", "/api/v1/paper"]:
        assert client.get(path).status_code == 401, path
    assert client.post("/api/v1/paper/buy", json={"symbol": "ZENTEC", "quantity": 1}).status_code == 401


def test_empty_agents_answer_with_empty_lists(client):
    h = _headers(client)
    for path in ["/api/v1/signals", "/api/v1/signals/scorecard", "/api/v1/news/impacts", "/api/v1/sources", "/api/v1/paper"]:
        r = client.get(path, headers=h)
        assert r.status_code == 200 and r.json() == [], path


def test_paper_trading_round_trip_and_privacy(client):
    alice, bob = _headers(client), _headers(client, "bob@example.com")
    bought = client.post("/api/v1/paper/buy", json={"symbol": "zentec", "quantity": 4}, headers=alice)
    assert bought.status_code == 201 and bought.json()["buy_price"] == 250.0 and bought.json()["symbol"] == "ZENTEC"
    tid = bought.json()["id"]
    assert client.get("/api/v1/paper", headers=bob).json() == []
    assert client.post(f"/api/v1/paper/{tid}/sell", headers=bob).status_code == 404
    sold = client.post(f"/api/v1/paper/{tid}/sell", headers=alice)
    assert sold.status_code == 200 and sold.json()["sell_price"] == 250.0 and sold.json()["net_return"] < 0
    assert client.post(f"/api/v1/paper/{tid}/sell", headers=alice).json()["detail"]["code"] == "ALREADY_SOLD"
    assert client.post("/api/v1/paper/buy", json={"symbol": "ZENTEC", "quantity": 0}, headers=alice).status_code == 422
