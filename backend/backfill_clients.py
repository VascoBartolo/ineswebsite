"""Link every booking that has no client to one (migrations/005_clients.sql, step 3).

    python backfill_clients.py --dry-run   # counts only, nothing written
    python backfill_clients.py

One client per lowercased email. Bookings are walked newest first, so the client
gets the latest phone, and the name of the latest adult booking. A baby booking
never named the parent: its `nome` becomes a child, and a client with only baby
bookings is left without a name ("Por completar") for the admin to fill in.
Only bookings without a client are touched, so it is safe to re-run. Prints
counts only, never names: the output lands in container logs.
"""
import sys

from sqlalchemy import text

from models import db, Booking, Client, find_or_create_child
from validation import _canon


def backfill():
    counts = {"bookings": 0, "clients": 0, "children": 0}
    clients = {c.email: c for c in Client.query.all()}
    rows = Booking.query.filter(Booking.client_id.is_(None)).order_by(
        Booking.created_at.desc(), Booking.id.desc()).all()
    for b in rows:
        email = b.email.strip().lower()
        client = clients.get(email)
        if not client:
            client = Client(email=email, contacto=b.contacto, created_at=b.created_at)
            db.session.add(client)
            clients[email] = client
            counts["clients"] += 1
        if _canon(b.sujeito or "") == _canon("bebé"):
            before = len(client.children)
            child = find_or_create_child(client, b.nome)
            counts["children"] += len(client.children) - before
            if child not in b.children:
                b.children.append(child)
        elif not client.nome:
            client.nome = b.nome
        b.client = client
        counts["bookings"] += 1
    db.session.flush()
    counts["por_completar"] = Client.query.filter(Client.nome.is_(None)).count()
    return counts


def main(dry_run):
    from app import app
    with app.app_context():
        counts = backfill()
        left = Booking.query.filter(Booking.client_id.is_(None)).count()
        if dry_run:
            db.session.rollback()
        else:
            if left == 0 and db.engine.dialect.name == "postgresql":
                db.session.execute(text("ALTER TABLE bookings ALTER COLUMN client_id SET NOT NULL"))
            db.session.commit()
        print(f"{'DRY RUN — ' if dry_run else ''}bookings linked: {counts['bookings']}, "
              f"clients created: {counts['clients']}, children created: {counts['children']}, "
              f"clients 'Por completar': {counts['por_completar']}, bookings still without client: {left}")


if __name__ == "__main__":
    main("--dry-run" in sys.argv[1:])
