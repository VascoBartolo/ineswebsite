from datetime import date, timedelta

import app as app_module
from models import Booking, Child, Client, age_months, db
from tests.conftest import TEST_PASSWORD, make_booking
from tests.test_bookings import _future_monday, _noop_emails, _payload


def _baby(**over):
    kids = over.pop("criancas", [{"nome": "Ana", "data_nascimento": "2026-03-01"}])
    return _payload(**{"sujeito": "bebé", "tipo_consulta": "introdução alimentar", "idade": None,
                       "nome": "Mãe Teste", "criancas": kids, **over})


def _login(client):
    assert client.post("/api/admin/login", json={"password": TEST_PASSWORD}).status_code == 200


def test_age_months():
    assert age_months(date(2026, 1, 15), date(2026, 7, 14)) == 5
    assert age_months(date(2026, 1, 15), date(2026, 7, 15)) == 6
    assert age_months(date(2025, 12, 31), date(2026, 1, 31)) == 1


def test_public_booking_creates_client_and_child(client, app, monkeypatch):
    _noop_emails(monkeypatch)
    r = client.post("/api/bookings", json=_baby())
    assert r.status_code == 201, r.get_json()
    with app.app_context():
        c = Client.query.one()
        assert (c.nome, c.email, c.contacto) == ("Mãe Teste", "maria@teste.pt", "960000000")
        assert [k.nome for k in c.children] == ["Ana"]
        assert c.children[0].data_nascimento == date(2026, 3, 1)
        b = Booking.query.one()
        assert b.client_id == c.id and [k.nome for k in b.children] == ["Ana"]
        assert b.patient_label == "Ana"


def test_second_booking_reuses_client_child_and_never_overwrites(client, app, monkeypatch):
    _noop_emails(monkeypatch)
    assert client.post("/api/bookings", json=_baby()).status_code == 201
    # Same email, different typed name and phone, same child name in other case.
    r = client.post("/api/bookings", json=_baby(
        nome="Outra Pessoa", contacto="910000000", email="MARIA@teste.pt", slot_time="18:00",
        criancas=[{"nome": "ana", "data_nascimento": "2025-01-01"}]))
    assert r.status_code == 201, r.get_json()
    with app.app_context():
        c = Client.query.one()
        assert (c.nome, c.contacto) == ("Mãe Teste", "960000000")
        assert Child.query.count() == 1
        assert Child.query.one().data_nascimento == date(2026, 3, 1)
        assert Booking.query.count() == 2


def test_twins_price_and_limit(client, monkeypatch):
    _noop_emails(monkeypatch)
    two = [{"nome": "Ana", "data_nascimento": "2026-03-01"}, {"nome": "Rui", "data_nascimento": "2026-03-01"}]
    r = client.post("/api/bookings", json=_baby(criancas=two))
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["booking"]["price"] == 65.0  # presencial, primeira
    three = two + [{"nome": "Eva", "data_nascimento": "2026-03-01"}]
    r = client.post("/api/bookings", json=_baby(criancas=three, slot_time="18:00"))
    assert r.status_code == 400 and r.get_json()["error"] == "invalid_criancas"


def test_baby_booking_needs_children(client, monkeypatch):
    _noop_emails(monkeypatch)
    r = client.post("/api/bookings", json=_baby(criancas=None))
    assert r.status_code == 400 and r.get_json()["error"] == "invalid_criancas"
    future = (date.today() + timedelta(days=5)).isoformat()
    r = client.post("/api/bookings", json=_baby(criancas=[{"nome": "Ana", "data_nascimento": future}]))
    assert r.status_code == 400 and r.get_json()["error"] == "invalid_data_nascimento"


def test_compute_price_two_children():
    cp = app_module.compute_price
    assert (cp(True, "presencial", 2), cp(False, "presencial", 2), cp(True, "online", 2)) == (65, 60, 60)
    assert (cp(True, "presencial"), cp(False, "presencial"), cp(True, "online")) == (55, 50, 50)


def test_lookup_accepts_corrected_profile_email(client, app):
    with app.app_context():
        b = make_booking(reference="IB-LOOK1")
        b.client.email = "novo@teste.pt"
        db.session.commit()
    r = client.post("/api/bookings/lookup", json={"reference": "IB-LOOK1", "email": "novo@teste.pt"})
    assert r.status_code == 200
    r = client.post("/api/bookings/lookup", json={"reference": "IB-LOOK1", "email": "cliente@teste.pt"})
    assert r.status_code == 200


def test_client_emails_follow_profile(app):
    with app.app_context():
        b = make_booking()
        b.client.email = "novo@teste.pt"
        assert b.recipient == "novo@teste.pt"


def test_admin_client_crud_and_guards(client, app):
    _login(client)
    r = client.post("/api/admin/clients", json={"nome": "Joana", "email": "Joana@X.pt", "contacto": "9"})
    assert r.status_code == 201, r.get_json()
    cid = r.get_json()["client"]["id"]
    assert r.get_json()["client"]["email"] == "joana@x.pt"
    assert client.post("/api/admin/clients", json={"nome": "J2", "email": "joana@x.pt"}).status_code == 409
    assert client.post("/api/admin/clients", json={"email": "sem@nome.pt"}).status_code == 400

    r = client.post(f"/api/admin/clients/{cid}/children", json={"nome": "Tó", "data_nascimento": "2026-01-10"})
    assert r.status_code == 201
    kid = r.get_json()["client"]["children"][0]
    assert kid["nome"] == "Tó" and kid["idade_meses"] is not None

    r = client.put(f"/api/admin/clients/{cid}", json={"notas": "alergia a ovo"})
    assert r.status_code == 200 and r.get_json()["client"]["notas"] == "alergia a ovo"

    # A booking for her blocks deleting the client and the child it names.
    r = client.post("/api/admin/bookings", json={
        "client_id": cid, "child_ids": [kid["id"]], "nome": "Joana", "email": "joana@x.pt",
        "contacto": "9", "idade": "3 meses", "sujeito": "bebé", "tipo_consulta": "introdução alimentar",
        "regime": "presencial", "slot_date": "2026-12-30", "slot_time": "10:00",
        "duration_minutes": 60, "price": 55, "status": "confirmado"})
    assert r.status_code == 201, r.get_json()
    body = r.get_json()["booking"]
    assert body["client"]["id"] == cid and body["children"] == [{"id": kid["id"], "nome": "Tó"}]
    assert client.delete(f"/api/admin/clients/{cid}/children/{kid['id']}").status_code == 409
    assert client.delete(f"/api/admin/clients/{cid}").status_code == 409

    r = client.get(f"/api/admin/clients/{cid}")
    assert r.status_code == 200 and len(r.get_json()["client"]["bookings"]) == 1
    assert client.get("/api/admin/clients/9999").status_code == 404


def test_admin_child_ids_must_belong_to_client(client, app):
    _login(client)
    with app.app_context():
        other = Client(email="o@x.pt", nome="O")
        other.children.append(Child(nome="Alheio"))
        db.session.add(other)
        db.session.commit()
        foreign_child = other.children[0].id
        b = make_booking(reference="IB-OWN1")
        ref = b.reference
    r = client.put(f"/api/admin/bookings/{ref}", json={"child_ids": [foreign_child], "notify": False})
    assert r.status_code == 400 and r.get_json()["error"] == "invalid_child_ids"


def test_admin_list_clients_search_and_flags(client, app):
    _login(client)
    with app.app_context():
        make_booking(reference="IB-L1", email="a@x.pt", nome="Alice", status="pendente")
        sem_nome = Client(email="b@x.pt")
        sem_nome.children.append(Child(nome="Bebé Zé"))
        db.session.add(sem_nome)
        db.session.commit()
    r = client.get("/api/admin/clients")
    rows = r.get_json()["clients"]
    assert [c["email"] for c in rows] == ["b@x.pt", "a@x.pt"]  # "Por completar" first
    assert rows[0]["por_completar"] is True and rows[1]["pendentes"] == 1
    for q in ("zé", "ZE", "bebe ze"):
        r = client.get(f"/api/admin/clients?q={q}")
        assert [c["email"] for c in r.get_json()["clients"]] == ["b@x.pt"]
    assert [c["email"] for c in client.get("/api/admin/clients?q=ALÍCE").get_json()["clients"]] == ["a@x.pt"]


def test_clients_list_is_paged(client, app):
    with app.app_context():
        db.session.add_all([Client(email=f"c{i:02d}@x.pt", nome=f"Cliente {i:02d}") for i in range(30)])
        db.session.commit()
    _login(client)
    first = client.get("/api/admin/clients").get_json()
    assert len(first["clients"]) == 25
    assert first["pagination"] == {"page": 1, "per_page": 25, "total": 30, "pages": 2}
    second = client.get("/api/admin/clients?page=2").get_json()
    assert [c["nome"] for c in second["clients"]] == [f"Cliente {i}" for i in range(25, 30)]
    found = client.get("/api/admin/clients?q=cliente 07").get_json()
    assert [c["email"] for c in found["clients"]] == ["c07@x.pt"] and found["pagination"]["pages"] == 1
