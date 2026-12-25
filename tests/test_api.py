from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from payout_ledger import matching, samples
from payout_ledger.api import create_app, read_tokens
from payout_ledger.db import Connection

TOKEN = "a-token-for-the-tests"
INVOICE = {
    "number": "F2026-0001",
    "customer": "Ada",
    "cents": 1000,
    "issued_on": "2026-03-01",
}


@pytest.fixture
def client(url: str) -> Iterator[TestClient]:
    app = create_app(url, {TOKEN: "bo"})
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client


def key(value: str) -> dict[str, str]:
    return {"Idempotency-Key": f"request-{value}"}


def test_nothing_works_without_a_token(client: TestClient) -> None:
    for headers in ({"Authorization": ""}, {"Authorization": "Bearer wrong"}):
        assert client.get("/api/overview", headers=headers).status_code == 401
        answer = client.post("/api/invoices", json=INVOICE, headers=headers | key("1"))
        assert answer.status_code == 401


def test_there_is_no_default_token(monkeypatch: pytest.MonkeyPatch) -> None:
    assert read_tokens("") == {}
    with pytest.raises(ValueError, match="16"):
        read_tokens("bo:short")


def test_a_repeated_request_gets_the_first_answer(client: TestClient) -> None:
    first = client.post("/api/invoices", json=INVOICE, headers=key("1"))
    again = client.post("/api/invoices", json=INVOICE, headers=key("1"))
    assert (first.status_code, again.status_code) == (201, 201)
    assert first.json() == again.json()
    assert "Idempotency-Replayed" not in first.headers
    assert again.headers["Idempotency-Replayed"] == "true"


def test_a_key_belongs_to_one_request(client: TestClient) -> None:
    client.post("/api/invoices", json=INVOICE, headers=key("1"))
    other = client.post("/api/invoices", json=INVOICE | {"cents": 5}, headers=key("1"))
    assert (other.status_code, other.json()["code"]) == (409, "key_reused")
    assert client.post("/api/invoices", json=INVOICE).status_code == 422, "a key is required"


def test_a_refused_request_can_succeed_later_with_the_same_key(client: TestClient) -> None:
    client.post(
        "/api/statements",
        content=samples.camt("1", 0, [("B1", 1000, "Ada", "bike")]),
        headers=key("s"),
    )
    body = {"targets": [{"kind": "invoice", "id": 1, "cents": 1000}]}
    url = "/api/movements/1/allocations"
    refused = client.post(url, json=body, headers=key("a"))
    assert (refused.status_code, refused.json()["code"]) == (404, "unknown_target")
    client.post("/api/invoices", json=INVOICE, headers=key("i"))
    assert client.post(url, json=body, headers=key("a")).status_code == 201


def test_review_a_payment_from_queue_to_trail(client: TestClient, conn: Connection) -> None:
    client.post("/api/invoices", json=INVOICE, headers=key("i"))
    lines = [("B1", 1000, "Ada", "for the bike")]
    client.post("/api/statements", content=samples.camt("1", 0, lines), headers=key("s"))
    matching.run(conn)

    [item] = client.get("/api/movements").json()["items"]
    assert item["review_reason"] == "no_reference"
    detail = client.get(f"/api/movements/{item['id']}").json()
    hint = detail["suggestions"][0]
    target = {"kind": hint["kind"], "id": hint["id"], "cents": hint["open_cents"]}
    done = client.post(
        f"/api/movements/{item['id']}/allocations", json={"targets": [target]}, headers=key("a")
    )
    assert done.status_code == 201
    assert client.get("/api/movements").json()["items"] == []

    trail = client.get(f"/api/movements/{item['id']}").json()["trail"]
    assert [entry["actor"] for entry in trail] == ["bo", "bo"]
    overview = client.get("/api/overview").json()
    assert overview["counts"] == {"review": 0, "waiting": 0, "explained": 1}
    assert all(check["ok"] for check in overview["checks"])

    [id] = done.json()["ids"]
    assert client.post(f"/api/allocations/{id}/reversal", headers=key("r")).status_code == 201
    assert client.get("/api/movements").json()["items"][0]["review_reason"] == "reversed"


def test_search_takes_wildcards_literally(client: TestClient) -> None:
    client.post("/api/invoices", json=INVOICE, headers=key("i"))
    assert len(client.get("/api/invoices", params={"q": "ada"}).json()["items"]) == 1
    assert client.get("/api/invoices", params={"q": "%%"}).json()["items"] == []
