from datetime import date, datetime, time

import pytest

from backfill_clients import backfill
from models import Booking, Client, db


@pytest.fixture
def legacy_db(app):
    """Tables as production has them before the backfill: client_id still nullable."""
    col = Booking.__table__.c.client_id
    db.drop_all()
    col.nullable = True
    db.create_all()
    yield
    db.session.rollback()
    db.drop_all()
    col.nullable = False
    db.create_all()


def _legacy(ref, email, nome, sujeito, created, contacto="9"):
    db.session.add(Booking(
        reference=ref, sujeito=sujeito, tipo_consulta="t", regime="online", nome=nome, idade="3",
        email=email, contacto=contacto, slot_date=date(2026, 5, 1), slot_time=time(10, 0),
        duration_minutes=60, price=50, status="confirmado", created_at=created))


def test_backfill_groups_by_email_and_marks_por_completar(legacy_db):
    _legacy("IB-1", "Mae@X.pt", "Bebé Ana", "Bebé", datetime(2026, 1, 1), contacto="old")
    _legacy("IB-2", "mae@x.pt", "Mãe Real", "adulto", datetime(2026, 2, 1), contacto="new")
    _legacy("IB-3", "mae@x.pt", "bebé ana", "bebé", datetime(2026, 3, 1))
    _legacy("IB-4", "so-bebe@x.pt", "Zé", "bebé", datetime(2026, 3, 1))
    db.session.commit()

    counts = backfill()
    db.session.commit()
    assert counts == {"bookings": 4, "clients": 2, "children": 2, "por_completar": 1}

    mae = Client.query.filter_by(email="mae@x.pt").one()
    assert mae.nome == "Mãe Real"
    assert mae.contacto == "9"  # newest booking's phone
    assert [k.nome for k in mae.children] == ["bebé ana"]  # one child, matched case-insensitively
    assert {b.reference for b in mae.children[0].bookings} == {"IB-1", "IB-3"}
    assert Booking.query.filter_by(reference="IB-2").one().children == []
    assert Client.query.filter_by(email="so-bebe@x.pt").one().nome is None

    # Re-running touches nothing.
    assert backfill() == {"bookings": 0, "clients": 0, "children": 0, "por_completar": 1}
