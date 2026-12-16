from sqlalchemy import select

from app.models import Customer


def test_missing_key_is_rejected(client):
    assert client.get("/me").status_code == 401


def test_wrong_key_is_rejected(client, customer_a):
    response = client.get("/me", headers={"Authorization": "Bearer ca_wrong"})
    assert response.status_code == 401


def test_each_key_maps_to_its_own_customer(client, customer_a, customer_b):
    assert client.get("/me", headers=customer_a).json()["name"] == "Customer A"
    assert client.get("/me", headers=customer_b).json()["name"] == "Customer B"


def test_customer_id_from_the_caller_is_ignored(client, customer_a, customer_b):
    b_id = client.get("/me", headers=customer_b).json()["id"]
    response = client.get(
        "/me", params={"customer_id": b_id}, headers=customer_a | {"X-Customer-ID": b_id}
    )
    assert response.json()["name"] == "Customer A"


def test_key_is_not_stored_in_plain_text(db, customer_a):
    api_key = customer_a["Authorization"].removeprefix("Bearer ")
    assert db.scalar(select(Customer)).api_key_hash != api_key
