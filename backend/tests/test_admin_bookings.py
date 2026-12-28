from datetime import date, time
from conftest import TEST_PASSWORD, make_booking


def _auth(client):
    client.post("/api/admin/login", json={"password": TEST_PASSWORD})


def test_lists_all_bookings(client, app):
    with app.app_context():
        make_booking(reference="IB-A", email="a@x.pt")
        make_booking(reference="IB-B", email="b@x.pt", regime="presencial",
                     local_consulta="Clínica Manus")
    _auth(client)
    r = client.get("/api/admin/bookings")
    assert r.status_code == 200
    body = r.get_json()
    assert len(body["bookings"]) == 2
    assert body["summary"]["confirmed_count"] == 2


def test_filter_by_regime(client, app):
    with app.app_context():
        make_booking(reference="IB-A", regime="online")
        make_booking(reference="IB-B", regime="presencial", local_consulta="X")
    _auth(client)
    r = client.get("/api/admin/bookings?regime=presencial")
    refs = [b["reference"] for b in r.get_json()["bookings"]]
    assert refs == ["IB-B"]


def test_filter_by_status_and_search(client, app):
    with app.app_context():
        make_booking(reference="IB-A", nome="Ana Melo", status="confirmado")
        make_booking(reference="IB-B", nome="João Dias", status="cancelado")
    _auth(client)
    assert len(client.get("/api/admin/bookings?status=cancelado").get_json()["bookings"]) == 1
    assert len(client.get("/api/admin/bookings?q=ana").get_json()["bookings"]) == 1
    for q in ("joao", "JOAO", "jõão"):
        assert [b["reference"] for b in client.get(f"/api/admin/bookings?q={q}").get_json()["bookings"]] == ["IB-B"]


def test_filter_by_date_range(client, app):
    with app.app_context():
        make_booking(reference="IB-A", slot_date=date(2026, 7, 1))
        make_booking(reference="IB-B", slot_date=date(2026, 8, 1))
    _auth(client)
    r = client.get("/api/admin/bookings?date_from=2026-07-15&date_to=2026-07-31")
    assert r.get_json()["bookings"] == [] or all(
        b["slot_date"] >= "2026-07-15" for b in r.get_json()["bookings"])


def test_pagination_defaults(client, app):
    with app.app_context():
        make_booking(reference="IB-PG1")
    _auth(client)
    r = client.get("/api/admin/bookings")
    body = r.get_json()
    assert body["pagination"]["page"] == 1
    assert body["pagination"]["per_page"] == 25
    assert body["pagination"]["total"] == 1
    assert body["pagination"]["pages"] == 1


def test_pagination_paging(client, app):
    with app.app_context():
        for i in range(5):
            make_booking(reference=f"IB-PG{i:03d}")
    _auth(client)
    r1 = client.get("/api/admin/bookings?per_page=2&page=1")
    b1 = r1.get_json()
    assert len(b1["bookings"]) == 2
    assert b1["pagination"]["total"] == 5
    assert b1["pagination"]["pages"] == 3

    r2 = client.get("/api/admin/bookings?per_page=2&page=3")
    b2 = r2.get_json()
    assert len(b2["bookings"]) == 1
    assert b2["pagination"]["page"] == 3

    # Summary reflects ALL filtered rows, not just the page
    assert b1["summary"]["count"] == 5


def test_pagination_per_page_clamped(client, app):
    _auth(client)
    r = client.get("/api/admin/bookings?per_page=999")
    assert r.get_json()["pagination"]["per_page"] == 100


def test_list_sorts_by_date_desc_by_default(client, app):
    from datetime import date, time
    with app.app_context():
        make_booking(reference="IB-OLD", slot_date=date(2026, 1, 5), slot_time=time(16, 0))
        make_booking(reference="IB-MID", slot_date=date(2026, 6, 5), slot_time=time(16, 0))
        make_booking(reference="IB-NEW", slot_date=date(2026, 9, 5), slot_time=time(16, 0))
    _auth(client)
    refs = [b["reference"] for b in client.get("/api/admin/bookings").get_json()["bookings"]]
    assert refs == ["IB-NEW", "IB-MID", "IB-OLD"]


def test_list_sorts_by_date_asc_when_requested(client, app):
    from datetime import date, time
    with app.app_context():
        make_booking(reference="IB-OLD", slot_date=date(2026, 1, 5), slot_time=time(16, 0))
        make_booking(reference="IB-MID", slot_date=date(2026, 6, 5), slot_time=time(16, 0))
        make_booking(reference="IB-NEW", slot_date=date(2026, 9, 5), slot_time=time(16, 0))
    _auth(client)
    refs = [b["reference"] for b in client.get("/api/admin/bookings?order=asc").get_json()["bookings"]]
    assert refs == ["IB-OLD", "IB-MID", "IB-NEW"]


def test_sort_order_is_stable_across_pages(client, app):
    """Bookings sharing a date and time must not repeat or vanish between pages."""
    from datetime import date, time
    with app.app_context():
        for i in range(10):
            make_booking(reference=f"IB-T{i:02d}", slot_date=date(2026, 5, 5), slot_time=time(16, 0))
    _auth(client)
    seen = []
    for page in (1, 2):
        body = client.get(f"/api/admin/bookings?order=asc&page={page}&per_page=5").get_json()
        seen += [b["reference"] for b in body["bookings"]]
    assert len(seen) == 10
    assert len(set(seen)) == 10


def test_unknown_order_value_falls_back_to_desc(client, app):
    from datetime import date, time
    with app.app_context():
        make_booking(reference="IB-OLD", slot_date=date(2026, 1, 5), slot_time=time(16, 0))
        make_booking(reference="IB-NEW", slot_date=date(2026, 9, 5), slot_time=time(16, 0))
    _auth(client)
    refs = [b["reference"] for b in client.get("/api/admin/bookings?order=sideways").get_json()["bookings"]]
    assert refs == ["IB-NEW", "IB-OLD"]


def test_unconfirmed_bookings_purged_after_12_months(client, app):
    """Privacy Policy §5: cancelled / never-confirmed bookings kept at most 12 months.
    Confirmed ones are clinical history and must survive."""
    from datetime import timedelta
    from models import Booking, utcnow
    today = utcnow().date()
    old, recent = today - timedelta(days=400), today - timedelta(days=30)
    with app.app_context():
        make_booking(reference="IB-OLDCANC", status="cancelado", slot_date=old)
        make_booking(reference="IB-OLDPEND", status="pendente", slot_date=old)
        make_booking(reference="IB-OLDREVI", status="revisao", slot_date=old)
        make_booking(reference="IB-OLDCONF", status="confirmado", slot_date=old)
        make_booking(reference="IB-NEWCANC", status="cancelado", slot_date=recent)
    _auth(client)
    client.get("/api/admin/bookings")
    with app.app_context():
        left = {b.reference for b in Booking.query.all()}
    assert left == {"IB-OLDCONF", "IB-NEWCANC"}


def test_paid_in_full_and_payment_filter(client, app):
    with app.app_context():
        make_booking(reference="IB-STRIPE", payment_status="paid", amount_paid=50)
        make_booking(reference="IB-MANUAL", paid_manually=True)
        make_booking(reference="IB-REFUND", payment_status="refunded", amount_paid=50, amount_refunded=50)
        make_booking(reference="IB-LEGACY")
        make_booking(reference="IB-PRES", regime="presencial", local_consulta="X")
    _auth(client)

    body = client.get("/api/admin/bookings").get_json()["bookings"]
    assert {b["reference"]: b["paid_in_full"] for b in body} == {
        "IB-STRIPE": True, "IB-MANUAL": True, "IB-REFUND": False, "IB-LEGACY": False, "IB-PRES": None,
    }

    def refs(payment):
        r = client.get(f"/api/admin/bookings?payment={payment}")
        return {b["reference"] for b in r.get_json()["bookings"]}

    assert refs("pago") == {"IB-STRIPE", "IB-MANUAL"}
    assert refs("por_pagar") == {"IB-REFUND", "IB-LEGACY"}
