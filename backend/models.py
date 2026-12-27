import secrets
import string
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timezone

db = SQLAlchemy()


def utcnow():
    """Naive UTC, matching the existing timezone-less DateTime columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Client(db.Model):
    """The adult behind the bookings: always the contact, and the patient of adult
    consultations. Babies are Child rows under it. The profile is the editable truth;
    each booking keeps its own copy of what was typed when it was made."""
    __tablename__ = "clients"

    id = db.Column(db.Integer, primary_key=True)
    # NULL = "Por completar": backfilled from baby bookings, which never named the parent.
    nome = db.Column(db.String(200))
    email = db.Column(db.String(200), unique=True, nullable=False)  # stored lowercased
    contacto = db.Column(db.String(50))
    notas = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    children = db.relationship("Child", backref="client", cascade="all, delete-orphan",
                               order_by="Child.id")
    bookings = db.relationship("Booking", backref="client")


class Child(db.Model):
    __tablename__ = "children"

    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey("clients.id", ondelete="CASCADE"),
                          nullable=False, index=True)
    nome = db.Column(db.String(200), nullable=False)
    data_nascimento = db.Column(db.Date)  # NULL on children backfilled from old bookings
    notas = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)


booking_children = db.Table(
    "booking_children",
    db.Column("booking_id", db.Integer, db.ForeignKey("bookings.id", ondelete="CASCADE"), primary_key=True),
    db.Column("child_id", db.Integer, db.ForeignKey("children.id", ondelete="CASCADE"), primary_key=True),
)

MAX_CHILDREN_PER_BOOKING = 2  # siblings or twins: same duration, +10€


def age_months(birth, on):
    months = (on.year - birth.year) * 12 + on.month - birth.month
    return months - (1 if on.day < birth.day else 0)


def find_or_create_client(email, nome=None, contacto=None):
    """The client owning `email`, created if new. Never overwrites an existing
    profile: the public form is unauthenticated, so anyone can type any email."""
    email = email.strip().lower()
    client = Client.query.filter_by(email=email).first()
    if not client:
        client = Client(email=email, nome=nome or None, contacto=contacto or None)
        db.session.add(client)
        db.session.flush()
    return client


def find_or_create_child(client, nome, data_nascimento=None):
    """Matched by name within the client; an existing child is never modified."""
    wanted = nome.strip().casefold()
    for child in client.children:
        if child.nome.strip().casefold() == wanted:
            return child
    child = Child(nome=nome.strip(), data_nascimento=data_nascimento)
    client.children.append(child)
    db.session.flush()
    return child


class Booking(db.Model):
    __tablename__ = "bookings"

    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(30), unique=True, nullable=False)
    # NOT NULL in the model; in production the column becomes NOT NULL once
    # backfill_clients.py has run (see migrations/005_clients.sql).
    client_id = db.Column(db.Integer, db.ForeignKey("clients.id"), nullable=False, index=True)
    children = db.relationship("Child", secondary=booking_children, backref="bookings",
                               order_by="Child.id")
    sujeito = db.Column(db.String(20), nullable=False)
    tipo_consulta = db.Column(db.String(100), nullable=False)
    regime = db.Column(db.String(20), nullable=False)
    local_consulta = db.Column(db.String(100))
    nome = db.Column(db.String(200), nullable=False)
    # Free text, not an integer: babies' ages are given in months ("6 meses"),
    # adults' in years. The unit is conveyed by `sujeito` and the form label.
    idade = db.Column(db.String(50), nullable=False)
    email = db.Column(db.String(200), nullable=False)
    contacto = db.Column(db.String(50), nullable=False)
    contexto = db.Column(db.Text)
    slot_date = db.Column(db.Date, nullable=False, index=True)
    slot_time = db.Column(db.Time, nullable=False)
    duration_minutes = db.Column(db.Integer, nullable=False)
    # True = primeira consulta, False = consulta de seguimento, NULL = unknown.
    # Nullable on purpose: bookings taken before this column existed cannot all be
    # reconstructed — an online adult consultation costs 50€ and lasts 60 min
    # either way — and writing a guess would be indistinguishable from a fact.
    is_first = db.Column(db.Boolean)
    price = db.Column(db.Numeric(10, 2), nullable=False)
    # Full booking lifecycle in one field:
    #   pendente   — requested, awaiting the nutritionist's approval. HOLDS the slot,
    #                but no Google Calendar event exists yet.
    #   confirmado — approved by the nutritionist; calendar event created. HOLDS the slot.
    #   revisao    — rejected / needs a new time. Does NOT hold the slot.
    #   cancelado  — cancelled by the client. Does NOT hold the slot.
    #   aguarda_pagamento — online request sent to Stripe Checkout. HOLDS the slot
    #                only until hold_expires_at; becomes pendente once paid.
    status = db.Column(db.String(20), default="pendente", nullable=False, index=True)
    google_event_id = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    # Proof of acceptance of the Terms + Privacy Policy, taken server-side.
    # NULL on admin-created and older bookings.
    terms_accepted_at = db.Column(db.DateTime)
    terms_version = db.Column(db.String(32))

    # Online payment (see payments.py). NULL payment_status = no online payment
    # (presencial, admin-created, or booked before payments existed).
    #   pending    — Checkout open      authorized — card/PayPal held, not charged
    #   paid       — charged            released   — hold cancelled, nothing charged
    #   refunded   — fully refunded     expired    — Checkout abandoned
    payment_status = db.Column(db.String(20))
    payment_method_type = db.Column(db.String(30))
    stripe_session_id = db.Column(db.String(255))
    stripe_payment_intent = db.Column(db.String(255))
    amount_paid = db.Column(db.Numeric(10, 2))
    amount_refunded = db.Column(db.Numeric(10, 2))
    paid_at = db.Column(db.DateTime)
    hold_expires_at = db.Column(db.DateTime)
    # Deadline for the nutritionist to confirm: when a card/PayPal hold lapses,
    # or our own deadline for MB WAY, which is charged at once.
    capture_before = db.Column(db.DateTime)
    # Online booking paid outside Stripe (e.g. before Checkout existed), marked by the admin.
    paid_manually = db.Column(db.Boolean)
    # Admin payment link on the deadline rules (payments.link_deadline): held until
    # hold_expires_at, reminded at reminder_due_at. NULL = the old 24h link.
    payment_link = db.Column(db.Boolean)
    reminder_due_at = db.Column(db.DateTime)
    pay_clicked_at = db.Column(db.DateTime)
    # Bumped when the admin reissues the link, which invalidates older ones. NULL = 0.
    pay_link_version = db.Column(db.Integer)

    def to_dict(self):
        return {
            "reference": self.reference,
            "sujeito": self.sujeito,
            "tipo_consulta": self.tipo_consulta,
            "regime": self.regime,
            "local_consulta": self.local_consulta,
            "nome": self.nome,
            "idade": self.idade,
            "email": self.email,
            "contacto": self.contacto,
            "contexto": self.contexto,
            "slot_date": self.slot_date.isoformat(),
            "slot_time": self.slot_time.strftime("%H:%M"),
            "duration_minutes": self.duration_minutes,
            "is_first": self.is_first,
            "price": float(self.price),
            "status": self.status,
            "created_at": self.created_at.isoformat(),
            "payment_status": self.payment_status,
            "amount_paid": float(self.amount_paid) if self.amount_paid is not None else None,
            "amount_refunded": float(self.amount_refunded or 0),
            "criancas": [c.nome for c in self.children],
        }

    @property
    def patient_label(self):
        """Who is seen: the children of a baby consultation, else the adult."""
        return " e ".join(c.nome for c in self.children) or self.nome

    @property
    def recipient(self):
        """Client emails follow the profile, so a corrected address reaches them."""
        return self.client.email if self.client else self.email


class PushSubscription(db.Model):
    """A browser where the admin turned on notifications (her phone, her laptop)."""
    __tablename__ = "push_subscriptions"

    id = db.Column(db.Integer, primary_key=True)
    endpoint = db.Column(db.Text, nullable=False, unique=True)
    p256dh = db.Column(db.String(200), nullable=False)
    auth = db.Column(db.String(100), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)


class LoginAttempt(db.Model):
    """A failed admin login. Shared by every worker and replica, unlike the
    in-memory rate limiter. A new table, so db.create_all() creates it on boot."""
    __tablename__ = "login_attempts"

    id = db.Column(db.Integer, primary_key=True)
    ip = db.Column(db.String(64), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)


def generate_reference() -> str:
    chars = string.ascii_uppercase + string.digits
    token = "".join(secrets.choice(chars) for _ in range(8))
    return f"IB-{token}"


def generate_unique_reference() -> str:
    """A reference no existing booking already holds.

    Lives here rather than in app.py so the public booking form and the admin's
    manual entry cannot drift into two different reference formats.
    """
    reference = generate_reference()
    while Booking.query.filter_by(reference=reference).first():
        reference = generate_reference()
    return reference
