import json
from datetime import date, time
from unittest.mock import MagicMock, patch

import pytest
from pywebpush import WebPushException

import email_service
import push_service
from models import PushSubscription, db
from tests.conftest import TEST_PASSWORD, make_booking

SUB = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "p" * 80, "auth": "a" * 20}}


@pytest.fixture
def admin_client(client):
    assert client.post("/api/admin/login", json={"password": TEST_PASSWORD}).status_code == 200
    return client


@pytest.fixture
def vapid(monkeypatch):
    monkeypatch.setattr(push_service, "VAPID_PUBLIC_KEY", "pub")
    monkeypatch.setattr(push_service, "VAPID_PRIVATE_KEY", "priv")


def test_push_routes_need_admin(client):
    assert client.get("/api/admin/push/key").status_code == 401
    assert client.post("/api/admin/push/subscribe", json=SUB).status_code == 401


def test_key_404_without_vapid(admin_client):
    assert admin_client.get("/api/admin/push/key").status_code == 404


def test_subscribe_upsert_and_unsubscribe(admin_client, app, vapid):
    assert admin_client.get("/api/admin/push/key").get_json() == {"key": "pub"}
    assert admin_client.post("/api/admin/push/subscribe", json=SUB).status_code == 201
    assert admin_client.post("/api/admin/push/subscribe", json={**SUB, "keys": {"p256dh": "q" * 80, "auth": "b" * 20}}).status_code == 201
    subs = PushSubscription.query.all()
    assert len(subs) == 1 and subs[0].auth == "b" * 20
    admin_client.post("/api/admin/push/unsubscribe", json={"endpoint": SUB["endpoint"]})
    assert PushSubscription.query.count() == 0


@pytest.mark.parametrize("bad", [
    {"endpoint": "http://push.example/abc", "keys": SUB["keys"]},
    {"endpoint": SUB["endpoint"]},
    {"endpoint": SUB["endpoint"], "keys": {"p256dh": 1, "auth": "a"}},
])
def test_subscribe_rejects_bad_input(admin_client, bad):
    assert admin_client.post("/api/admin/push/subscribe", json=bad).status_code == 400


def _add_sub(app, endpoint):
    db.session.add(PushSubscription(endpoint=endpoint, p256dh="p", auth="a"))
    db.session.commit()


def test_nutritionist_email_pushes_without_names(app, vapid):
    _add_sub(app, "https://push.example/1")
    b = make_booking(nome="Maria Secreta", slot_date=date(2027, 1, 2), slot_time=time(16, 0))
    with patch("push_service.webpush") as wp:
        email_service.send_nutritionist_new_booking(b)
    payload = wp.call_args.args[1]
    assert "Nova marca" in payload and "16:00" in payload and b.reference in payload
    assert "Maria" not in payload and "sáb 2 jan" in json.loads(payload)["body"]


def test_gone_subscription_is_deleted(app, vapid):
    _add_sub(app, "https://push.example/gone")
    _add_sub(app, "https://push.example/live")
    gone = WebPushException("gone", response=MagicMock(status_code=410))
    b = make_booking()

    def fake(sub, *a, **k):
        if sub["endpoint"].endswith("gone"):
            raise gone
    with patch("push_service.webpush", side_effect=fake):
        push_service.notify_admin("Nova marcação", b)
    assert [s.endpoint for s in PushSubscription.query.all()] == ["https://push.example/live"]


def test_push_failure_never_raises(app, vapid):
    _add_sub(app, "https://push.example/1")
    b = make_booking()
    with patch("push_service.webpush", side_effect=RuntimeError("network")):
        push_service.notify_admin("Nova marcação", b)
    assert PushSubscription.query.count() == 1
