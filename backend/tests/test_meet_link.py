import email
import json
from datetime import date, time
from types import SimpleNamespace

import google.oauth2.credentials
import google.oauth2.service_account
from googleapiclient.discovery import build
from googleapiclient.http import HttpMockSequence

from conftest import make_booking
import calendar_service
import email_service

MEET = "https://meet.google.com/abc-defg-hij"


class _FakeService:
    """Records events().patch calls and answers them in order."""

    def __init__(self, responses):
        self.calls, self._responses = [], list(responses)

    def events(self):
        return self

    def patch(self, **kw):
        self.calls.append(kw)
        resp = self._responses.pop(0)
        return SimpleNamespace(execute=lambda **kw: resp)


def test_online_event_gets_meet_and_link_in_notes(app):
    svc = _FakeService([{"id": "evt", "hangoutLink": MEET, "description": "old"}, {}])
    calendar_service._attach_meet(svc, {"id": "evt", "description": "old"}, make_booking())

    create, notes = svc.calls
    assert create["conferenceDataVersion"] == 1
    assert create["body"]["conferenceData"]["createRequest"]["conferenceSolutionKey"] == {"type": "hangoutsMeet"}
    assert f"Google Meet: {MEET}" in notes["body"]["description"]
    # The availability check still reads the regime from the notes.
    assert calendar_service.parse_location_from_event(notes["body"]) == ("online", None)


def test_existing_meet_is_kept_and_presencial_gets_none(app):
    svc = _FakeService([{}])
    calendar_service._attach_meet(svc, {"id": "evt", "hangoutLink": MEET, "description": "old"}, make_booking())
    assert [list(c["body"]) for c in svc.calls] == [["description"]]

    svc = _FakeService([])
    presencial = make_booking(reference="IB-TEST0002", regime="presencial", local_consulta="Clínica Manus")
    calendar_service._attach_meet(svc, {"id": "evt"}, presencial)
    assert svc.calls == []


def test_confirmed_email_carries_meet_and_calendar(app, monkeypatch):
    sent = []
    monkeypatch.setattr(email_service, "_send",
                        lambda to, subject, html, reply_to=None, ics=None: sent.append((html, ics)))
    monkeypatch.setattr(email_service.calendar_service, "get_meet_link", lambda eid: MEET)

    # Azores is UTC−1 in winter: 16:30 there is 17:30Z.
    b = make_booking(slot_date=date(2026, 12, 7), slot_time=time(16, 30), google_event_id="evt")
    email_service.send_booking_confirmed_client(b)
    html, ics = sent[0]
    assert MEET in html
    assert "calendar.google.com/calendar/render" in html
    assert "20261207T173000Z%2F20261207T183000Z" in html
    assert "DTSTART:20261207T173000Z" in ics and "DTEND:20261207T183000Z" in ics
    assert "UID:IB-TEST0001@inesbandarranutricao.com" in ics
    assert f"URL:{MEET}" in ics

    sent.clear()
    email_service.send_booking_updated_client(make_booking(reference="IB-TEST0002", status="pendente"))
    html, ics = sent[0]
    assert ics is None and "Adicionar ao Google Calendar" not in html


def test_send_attaches_ics(monkeypatch):
    raw = []

    class FakeSMTP:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): pass
        def login(self, *a): pass
        def sendmail(self, frm, to, msg): raw.append(msg)

    monkeypatch.setattr(email_service.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(email_service, "SMTP_USER", "user")
    monkeypatch.setattr(email_service, "SMTP_PASS", "pass")
    monkeypatch.setattr(email_service, "MAIL_FROM", "from@example.com")

    email_service._send("to@example.com", "Assunto", "<p>x</p>", ics="BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n")
    msg = email.message_from_string(raw[0])
    assert msg.get_content_type() == "multipart/mixed"
    cal = next(p for p in msg.walk() if p.get_content_type() == "text/calendar")
    assert cal.get_param("method") == "PUBLISH" and cal.get_filename() == "consulta.ics"


def test_revoked_oauth_token_falls_back_to_service_account(monkeypatch, tmp_path):
    def revoked(self, request):
        raise RuntimeError("invalid_grant")

    service_account = object()
    built = {}
    key = tmp_path / "credentials.json"
    key.write_text("{}")
    monkeypatch.setenv("GOOGLE_OAUTH_REFRESH_TOKEN", "revoked-token")
    monkeypatch.setattr(google.oauth2.credentials.Credentials, "refresh", revoked)
    monkeypatch.setattr(google.oauth2.service_account.Credentials, "from_service_account_file",
                        lambda *a, **kw: service_account)
    monkeypatch.setattr(calendar_service, "CREDENTIALS_FILE", str(key))
    monkeypatch.setattr("googleapiclient.discovery.build",
                        lambda *a, credentials: built.setdefault("creds", credentials))

    calendar_service._get_service()
    assert built["creds"] is service_account


def test_admin_meet_link_endpoint(client, app, monkeypatch):
    from conftest import TEST_PASSWORD
    make_booking(google_event_id="evt")
    monkeypatch.setattr(calendar_service, "get_meet_link", lambda eid: MEET if eid == "evt" else None)

    assert client.get("/api/admin/bookings/IB-TEST0001/meet-link").status_code == 401
    client.post("/api/admin/login", json={"password": TEST_PASSWORD})
    assert client.get("/api/admin/bookings/ib-test0001/meet-link").get_json() == {"url": MEET}
    assert client.get("/api/admin/bookings/IB-NOPE/meet-link").status_code == 404


def test_rate_limited_note_is_retried(app, monkeypatch):
    """Google refuses quick successive writes to one event; the link must still reach the notes."""
    monkeypatch.setattr("time.sleep", lambda s: None)
    limited = json.dumps({"error": {"code": 403, "message": "Rate Limit Exceeded",
                                    "errors": [{"domain": "usageLimits", "reason": "rateLimitExceeded"}]}})
    http = HttpMockSequence([
        ({"status": "200"}, json.dumps({"id": "evt", "description": "old"})),
        ({"status": "200"}, json.dumps({"id": "evt", "description": "old", "hangoutLink": MEET})),
        ({"status": "403"}, limited),
        ({"status": "200"}, "{}"),
    ])
    svc = build("calendar", "v3", http=http)
    monkeypatch.setattr(calendar_service, "_get_service", lambda: svc)

    assert calendar_service.create_event(make_booking()) == "evt"
    uri, method, body, _ = http.request_sequence[-1]
    assert len(http.request_sequence) == 4 and method == "PATCH"
    assert MEET in json.loads(body)["description"]


def _admin(client):
    from conftest import TEST_PASSWORD
    assert client.post("/api/admin/login", json={"password": TEST_PASSWORD}).status_code == 200
    return client


def test_admin_calendar_file(app, monkeypatch):
    from models import db
    monkeypatch.setattr(calendar_service, "get_meet_link", lambda eid: MEET)
    b = make_booking(reference="IB-CAL00001", contexto="dados de saúde")
    db.session.add(b)
    db.session.commit()
    c = app.test_client()
    assert c.get("/api/admin/bookings/IB-CAL00001/calendar.ics").status_code == 401

    r = _admin(c).get("/api/admin/bookings/ib-cal00001/calendar.ics")
    assert r.status_code == 200 and r.mimetype == "text/calendar"
    body = r.get_data(as_text=True)
    assert "UID:IB-CAL00001@inesbandarranutricao.com" in body
    assert f"URL:{MEET}" in body and "SUMMARY:[IB]" in body
    assert "saúde" not in body
    assert c.get("/api/admin/bookings/IB-NOPE0000/calendar.ics").status_code == 404
