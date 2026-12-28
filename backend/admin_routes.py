import time
import unicodedata
from datetime import timedelta

import stripe
from flask import Blueprint, Response, request, jsonify
from werkzeug.exceptions import NotFound

import auth
import oidc
from models import (
    db, Booking, Child, Client, LoginAttempt, MAX_CHILDREN_PER_BOOKING, PushSubscription, age_months,
    find_or_create_child, find_or_create_client, generate_unique_reference, utcnow,
)
import stats as stats_mod
import calendar_service
import email_service
import payment_routes
import payments
import push_service
from validation import (
    BOOKING_LIMITS, EMAIL_RE, REGIMES, STATUSES,
    BadInput, choice, date_arg, int_arg, json_body, parse_children, parse_date, parse_time, too_long,
)

admin_bp = Blueprint("admin", __name__, url_prefix="/api/admin")


@admin_bp.after_request
def renew_session(response):
    # Sliding session: active use keeps her signed in; an idle or stolen cookie
    # lapses TOKEN_MAX_AGE after its last renewal.
    token = request.cookies.get(auth.COOKIE_NAME)
    if request.endpoint not in ("admin.login", "admin.logout") and auth.token_needs_renewal(token):
        data = auth.token_data(token)
        auth.set_auth_cookie(response, auth.issue_token(data.get("via"), data.get("since")))
    return response


LOGIN_MAX_FAILURES = 10
LOGIN_WINDOW = timedelta(minutes=15)


@admin_bp.route("/login", methods=["POST"])
def login():
    if not auth.password_login_enabled():
        return jsonify({"error": "password_login_disabled"}), 403
    data = json_body()
    password = data.get("password")
    if not isinstance(password, str):
        password = ""

    ip = request.remote_addr or "unknown"
    now = utcnow()
    recent = LoginAttempt.query.filter(
        LoginAttempt.ip == ip, LoginAttempt.created_at >= now - LOGIN_WINDOW).count()
    if recent >= LOGIN_MAX_FAILURES:
        return jsonify({"error": "rate_limited",
                        "message": "Demasiadas tentativas. Tente novamente mais tarde."}), 429

    if not auth.verify_password(password):
        db.session.add(LoginAttempt(ip=ip, created_at=now))
        LoginAttempt.query.filter(LoginAttempt.created_at < now - timedelta(days=1)).delete()
        db.session.commit()
        time.sleep(auth.LOGIN_FAIL_DELAY)
        return jsonify({"error": "invalid_credentials"}), 401

    LoginAttempt.query.filter_by(ip=ip).delete()
    db.session.commit()
    resp = jsonify({"ok": True})
    return auth.set_auth_cookie(resp, auth.issue_token())


@admin_bp.route("/logout", methods=["POST"])
def logout():
    # A session from Entra is ended there too, or the next "Entrar" would skip the password.
    via = auth.token_data(request.cookies.get(auth.COOKIE_NAME)).get("via")
    logout_url = oidc.end_session_url(oidc.SITE_URL + "/admin") if via == "entra" else None
    resp = jsonify({"ok": True, "logout_url": logout_url})
    return auth.clear_auth_cookie(resp)


@admin_bp.route("/session")
def session():
    token = request.cookies.get(auth.COOKIE_NAME)
    return jsonify({"authenticated": auth.verify_token(token),
                    "password_login": auth.password_login_enabled(), "entra": oidc.enabled()})


def _booking_admin_dict(b):
    d = b.to_dict()
    d["idade"] = b.idade
    d["duration_minutes"] = b.duration_minutes
    d["updated_at"] = b.updated_at.isoformat() if b.updated_at else None
    d["is_first"] = b.is_first
    d["payment_method_type"] = b.payment_method_type
    d["capture_before"] = b.capture_before.isoformat() if b.capture_before else None
    d["refundable"] = float(payments.refundable(b))
    d["terms_accepted_at"] = b.terms_accepted_at.isoformat() if b.terms_accepted_at else None
    d["terms_version"] = b.terms_version
    d["paid_manually"] = b.paid_manually
    d["payment_link"] = bool(b.payment_link)
    d["pay_deadline"] = b.hold_expires_at.isoformat() if b.payment_link and b.hold_expires_at else None
    d["pay_clicked_at"] = b.pay_clicked_at.isoformat() if b.pay_clicked_at else None
    # Presencial payments are not tracked by the app, so they have no answer here.
    d["paid_in_full"] = bool(b.paid_manually or (
        b.payment_status == "paid" and b.amount_paid is not None and b.amount_paid >= b.price
    )) if (b.regime or "").lower() == "online" else None
    c = b.client
    d["client"] = {"id": c.id, "nome": c.nome, "email": c.email, "contacto": c.contacto} if c else None
    d["children"] = [{"id": k.id, "nome": k.nome} for k in b.children]
    # What the unauthenticated form typed differs from the profile: hers to check.
    d["client_mismatch"] = bool(c and c.nome and (b.nome != c.nome or b.contacto != c.contacto))
    return d


# SQL twin of paid_in_full above, for the table's payment filter.
PAID_IN_FULL = db.or_(
    Booking.paid_manually.is_(True),
    db.and_(Booking.payment_status == "paid", Booking.amount_paid >= Booking.price),
)


def _sync_calendar(booking):
    """Reconcile the Google Calendar event with the booking's status: a confirmed
    booking must have an up-to-date event; any other status must have none. This
    pushes admin date/time/detail edits straight to the agenda, creates the event
    when an admin re-confirms a cancelled/pending booking, and removes it when a
    booking is moved out of the confirmed state."""
    if booking.status == "confirmado":
        booking.google_event_id = calendar_service.update_event(booking.google_event_id, booking)
    elif booking.google_event_id:
        calendar_service.delete_event(booking.google_event_id)
        booking.google_event_id = None


# Privacy Policy §5: cancelled or never-confirmed bookings are kept at most 12 months.
# Purged inline like LoginAttempt, since an in-process scheduler would run once per
# gunicorn worker and replica.
# shortcut: only runs when the admin panel lists bookings; move to an ACA Job if the
# panel can go unopened for weeks.
UNCONFIRMED_RETENTION = timedelta(days=365)


def _purge_expired_bookings():
    cutoff = utcnow().date() - UNCONFIRMED_RETENTION
    Booking.query.filter(
        Booking.status != "confirmado", Booking.slot_date < cutoff,
        # Money moved: a fiscal record, kept 10 years (Privacy Policy §5).
        Booking.amount_paid.is_(None),
        Booking.paid_manually.isnot(True),
    ).delete(synchronize_session=False)
    # A client left with no bookings goes too, once it is as old as the rule.
    # ORM deletes, not a bulk one, so its children cascade on SQLite as well.
    for client in Client.query.filter(~Client.bookings.any(), Client.created_at < utcnow() - UNCONFIRMED_RETENTION):
        db.session.delete(client)
    db.session.commit()


_ACCENTED = "áàâãäéèêëíìîïóòôõöúùûüçñÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇÑ"


def _fold(text):
    """Lowercase without accents, so "jose" finds "José"."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def _fold_col(col):
    # Nested replace works on SQLite and Postgres alike; SQLite's lower() only folds A–Z,
    # hence the capitals in _ACCENTED.
    expr = db.func.lower(col)
    for c in _ACCENTED:
        expr = db.func.replace(expr, c, _fold(c))
    return expr


@admin_bp.route("/bookings")
@auth.require_admin
def list_bookings():
    _purge_expired_bookings()
    payment_routes.expire_overdue()
    q = Booking.query
    status = request.args.get("status", "all")
    regime = request.args.get("regime", "all")
    payment = request.args.get("payment", "all")
    local = request.args.get("local_consulta", "").strip()
    sujeito = request.args.get("sujeito", "").strip()
    date_from = date_arg("date_from")
    date_to = date_arg("date_to")
    search = _fold(request.args.get("q", "").strip())

    if status in ("pendente", "confirmado", "revisao", "cancelado"):
        q = q.filter(Booking.status == status)
    if regime in ("presencial", "online"):
        q = q.filter(db.func.lower(Booking.regime) == regime)
    if payment in ("pago", "por_pagar"):
        q = q.filter(db.func.lower(Booking.regime) == "online")
        # coalesce: NULL payment columns mean unpaid, not unknown.
        q = q.filter(PAID_IN_FULL if payment == "pago" else db.not_(db.func.coalesce(PAID_IN_FULL, False)))
    if local:
        q = q.filter(Booking.local_consulta == local)
    if sujeito:
        q = q.filter(Booking.sujeito == sujeito)
    if date_from:
        q = q.filter(Booking.slot_date >= date_from)
    if date_to:
        q = q.filter(Booking.slot_date <= date_to)
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        q = q.filter(db.or_(
            _fold_col(Booking.nome).like(like),
            db.func.lower(Booking.email).like(like),
            db.func.lower(Booking.reference).like(like),
        ))

    # Date is the only sortable column the table offers; anything else falls back
    # to it. `id` breaks ties so paging is stable: two bookings sharing a date and
    # time would otherwise come back in an arbitrary order per query, which can
    # repeat or skip a row between pages.
    if request.args.get("order", "desc").lower() == "asc":
        q = q.order_by(Booking.slot_date.asc(), Booking.slot_time.asc(), Booking.id.asc())
    else:
        q = q.order_by(Booking.slot_date.desc(), Booking.slot_time.desc(), Booking.id.desc())

    # Out-of-range numbers are clamped; only non-numbers are rejected.
    page = max(1, int_arg("page", 1, -10**9, 10**9))
    per_page = min(100, max(1, int_arg("per_page", 25, -10**9, 10**9)))
    total = q.count()
    rows = q.offset((page - 1) * per_page).limit(per_page).all()

    # Drop the ORDER BY (slot_date/slot_time) before aggregating: an aggregate-only
    # SELECT with no GROUP BY cannot carry an ORDER BY on non-grouped columns —
    # PostgreSQL rejects it (SQLite silently allows it, which is why tests miss it).
    agg = q.order_by(None).with_entities(
        db.func.count().label("cnt"),
        db.func.count(db.case((Booking.status == "confirmado", 1))).label("confirmed"),
        db.func.coalesce(
            db.func.sum(db.case((Booking.status == "confirmado", Booking.price), else_=0)),
            0,
        ).label("faturado"),
    ).first()

    bookings = [_booking_admin_dict(b) for b in rows]
    pages = max(1, (total + per_page - 1) // per_page)
    return jsonify({
        "bookings": bookings,
        "summary": {
            "count": agg.cnt,
            "confirmed_count": agg.confirmed,
            "faturado": round(float(agg.faturado), 2),
        },
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "pages": pages,
        },
    })


@admin_bp.route("/stats")
@auth.require_admin
def stats_view():
    regime = request.args.get("regime", "all")
    local = request.args.get("local_consulta", "").strip()
    date_from = date_arg("date_from")
    date_to = date_arg("date_to")
    group_by = request.args.get("group_by", "week")
    if group_by not in ("day", "week", "month"):
        group_by = "week"

    q = Booking.query
    if regime in ("presencial", "online"):
        q = q.filter(db.func.lower(Booking.regime) == regime)
    if local:
        q = q.filter(Booking.local_consulta == local)
    if date_from:
        q = q.filter(Booking.slot_date >= date_from)
    if date_to:
        q = q.filter(Booking.slot_date <= date_to)

    rows = [{
        "regime": b.regime, "price": b.price, "status": b.status,
        "local_consulta": b.local_consulta, "slot_date": b.slot_date,
    } for b in q.all()]

    result = stats_mod.summarize(rows)
    result["series"] = stats_mod.build_series(rows, group_by)
    result["group_by"] = group_by
    return jsonify(result)


@admin_bp.route("/locations")
@auth.require_admin
def locations_view():
    rows = (db.session.query(Booking.local_consulta)
            .filter(Booking.local_consulta.isnot(None))
            .distinct().all())
    locs = sorted({r[0] for r in rows if r[0]})
    return jsonify({"locations": locs})


# Everything the admin must supply to create a booking by hand. `contexto` and
# `local_consulta` are optional, and `status` defaults below.
CREATE_REQUIRED = (
    "nome", "email", "contacto", "idade", "sujeito", "tipo_consulta",
    "regime", "slot_date", "slot_time", "duration_minutes", "price",
)

_TEXT_FIELDS = ("nome", "contacto", "sujeito", "tipo_consulta", "regime", "local_consulta", "contexto")
_OPTIONAL_TEXT = ("local_consulta", "contexto")


def _number(value, field, kind, lo, hi):
    if isinstance(value, bool):
        raise BadInput(f"invalid_{field}", field)
    try:
        n = kind(value.strip() if isinstance(value, str) else value)
    except (ValueError, TypeError):
        raise BadInput(f"invalid_{field}", field)
    if not lo <= n <= hi:
        raise BadInput(f"invalid_{field}", field)
    return n


def _clean_fields(data):
    """Validated values for every booking field present (and not null) in `data`.

    Raises BadInput before anything is written, so a rejected edit never
    half-applies. Looser than the public form on purpose: sujeito, tipo_consulta
    and local_consulta stay free text — the modal edits sujeito as text, and older
    bookings hold values the form no longer offers.
    """
    present = {k: v for k, v in data.items() if v is not None}
    out = {}
    for f in _TEXT_FIELDS:
        if f not in present:
            continue
        if not isinstance(present[f], str):
            raise BadInput("invalid_field", f)
        out[f] = present[f].strip() or None
        if out[f] is None and f not in _OPTIONAL_TEXT:
            raise BadInput("empty_field", f)
    if "idade" in present:
        v = present["idade"]
        if isinstance(v, bool) or not isinstance(v, (str, int)) or not str(v).strip():
            raise BadInput("invalid_field", "idade")
        out["idade"] = str(v).strip()
    if "email" in present:
        email = present["email"].strip().lower() if isinstance(present["email"], str) else ""
        if not EMAIL_RE.match(email):
            raise BadInput("invalid_email", "email")
        out["email"] = email

    field = too_long(out, BOOKING_LIMITS)
    if field:
        raise BadInput("field_too_long", field)
    if "regime" in out:
        choice(out, "regime", REGIMES)

    if "status" in present:
        if present["status"] not in STATUSES:
            raise BadInput("invalid_status", "status")
        out["status"] = present["status"]
    if "price" in present:
        out["price"] = _number(present["price"], "price", float, 0, 1000)
    if "duration_minutes" in present:
        out["duration_minutes"] = _number(present["duration_minutes"], "duration_minutes", int, 15, 240)
    if present.get("slot_date"):
        out["slot_date"] = parse_date(present["slot_date"])
    if present.get("slot_time"):
        out["slot_time"] = parse_time(present["slot_time"])
    if "paid_manually" in present:
        if not isinstance(present["paid_manually"], bool):
            raise BadInput("invalid_field", "paid_manually")
        out["paid_manually"] = present["paid_manually"]
    return out


def _id(value, field):
    if isinstance(value, bool) or not isinstance(value, int):
        raise BadInput(f"invalid_{field}", field)
    return value


def _link_client(booking, data):
    """Apply `client_id` and `child_ids` (0..2 children of that client) from `data`."""
    if data.get("client_id") is not None:
        client = db.session.get(Client, _id(data["client_id"], "client_id"))
        if not client:
            raise BadInput("invalid_client_id", "client_id")
        booking.client = client
    if "child_ids" in data:
        ids = data["child_ids"] or []
        if not isinstance(ids, list) or len(ids) > MAX_CHILDREN_PER_BOOKING:
            raise BadInput("invalid_child_ids", "child_ids")
        mine = {k.id: k for k in booking.client.children}
        if any(_id(i, "child_ids") not in mine for i in ids):
            raise BadInput("invalid_child_ids", "child_ids")
        booking.children = [mine[i] for i in dict.fromkeys(ids)]
    else:
        # A booking moved to another client cannot keep the old client's children.
        booking.children = [k for k in booking.children if k.client_id == booking.client.id]


def _parse_is_first(value):
    """Three-state: True (primeira), False (seguimento), None (not recorded).

    An empty string is the admin leaving the field blank, which must stay NULL
    rather than collapsing to False — "not recorded" and "seguimento" are
    different facts.
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "primeira")


@admin_bp.route("/bookings", methods=["POST"])
@auth.require_admin
def create_booking_admin():
    """Manual entry from the admin table.

    Deliberately skips the availability check the public form runs: she is
    recording a consultation already agreed with the client, so she must be able
    to place it on an occupied slot, outside the working windows, or on a
    feriado. Judging a collision is hers, not the booking rules'.
    """
    data = json_body()

    # A baby booking for a new client can bring its children (name + birth date),
    # as the public form does; their profiles are created and the age computed.
    new_kids = []
    if data.get("client_id") is None and data.get("criancas") and str(data.get("sujeito", "")).strip().lower() == "bebé":
        new_kids = parse_children(data["criancas"], MAX_CHILDREN_PER_BOOKING)

    # Emptiness, not falsiness — a price of 0 is a legitimate value.
    missing = [f for f in CREATE_REQUIRED if data.get(f) in (None, "") and not (f == "idade" and new_kids)]
    if missing:
        return jsonify({"error": "missing_fields", "fields": missing}), 400
    if new_kids:
        on = parse_date(data["slot_date"], "slot_date")
        data = {**data, "idade": " / ".join(f"{age_months(birth, on)} meses" for _, birth in new_kids)}

    # A payment link: the booking waits for the client's payment, which confirms it.
    payment_link = bool(data.get("payment_link"))
    status = "aguarda_pagamento" if payment_link else (data.get("status") or "confirmado")
    fields = _clean_fields({**data, "status": status})
    if fields["regime"].lower() == "online":
        fields["local_consulta"] = None
    elif payment_link:
        return jsonify({"error": "online_only"}), 400
    if payment_link and not payments.enabled():
        return jsonify({"error": "payments_unavailable"}), 503

    booking = Booking(
        # From a profile (client_id) the booking joins that client; else by email.
        client=None if data.get("client_id") is not None
        else find_or_create_client(fields["email"], fields["nome"], fields["contacto"]),
        reference=generate_unique_reference(),
        sujeito=fields["sujeito"],
        tipo_consulta=fields["tipo_consulta"],
        regime=fields["regime"],
        local_consulta=fields.get("local_consulta"),
        nome=fields["nome"],
        idade=fields["idade"],
        email=fields["email"],
        contacto=fields["contacto"],
        contexto=fields.get("contexto"),
        slot_date=fields["slot_date"],
        slot_time=fields["slot_time"],
        duration_minutes=fields["duration_minutes"],
        price=fields["price"],
        is_first=_parse_is_first(data.get("is_first")),
        status=fields["status"],
        paid_manually=fields.get("paid_manually") if fields["regime"].lower() == "online" else None,
    )
    db.session.add(booking)
    with db.session.no_autoflush:  # client_id is set only inside, so no flush before it
        _link_client(booking, data)
    if new_kids:
        booking.children = [find_or_create_child(booking.client, nome, birth) for nome, birth in new_kids]
    if payment_link:
        # No Checkout yet: the client's link opens one when clicked (payments.pay_url).
        payments.start_link(booking)
    db.session.add(booking)
    db.session.commit()

    if payment_link:
        url = payments.pay_url(booking)
        partial = []
        if bool(data.get("notify", False)):
            try:
                email_service.send_payment_link_client(booking, url)
            except Exception as e:
                partial.append(f"email: {e}")
        return jsonify({"booking": _booking_admin_dict(booking), "payment_url": url,
                        "partial_failures": partial}), 201

    partial = []
    try:
        _sync_calendar(booking)
        db.session.commit()
    except Exception as e:
        partial.append(f"calendar: {e}")
    # Silence is the default: a manually entered booking is usually one already
    # agreed with the client, so notifying is the deliberate choice, not the
    # accident. (Edit defaults the other way, where a silent change is the
    # surprise.) The modal always sends the flag explicitly; this governs any
    # caller that omits it.
    #
    # A booking created straight into `revisao` or `cancelado` gets no email
    # either way: there is no prior request for either message to reply to.
    if bool(data.get("notify", False)):
        try:
            if booking.status == "confirmado":
                email_service.send_booking_confirmed_client(booking)
            elif booking.status == "pendente":
                email_service.send_booking_received_client(booking)
        except Exception as e:
            partial.append(f"email: {e}")

    return jsonify({"booking": _booking_admin_dict(booking), "partial_failures": partial}), 201


@admin_bp.route("/bookings/<reference>", methods=["PUT"])
@auth.require_admin
def edit_booking(reference):
    booking = Booking.query.filter_by(reference=reference.upper()).first()
    if not booking:
        return jsonify({"error": "not_found"}), 404

    data = json_body()
    # The admin chooses per-save whether the client is emailed the new details.
    notify = bool(data.get("notify", True))
    fields = _clean_fields(data)
    # Before the capture below, so a bad client or child id never follows a charge.
    # Nothing is committed on an error: the session is rolled back at teardown.
    if booking.client:
        _link_client(booking, data)
    # Moving a booking into confirmado is when a held payment is charged.
    if fields.get("status") == "confirmado" and booking.status != "confirmado":
        try:
            payments.capture(booking)
        except payments.PaymentError as e:
            return jsonify({"error": "capture_failed", "message": str(e)}), 409
    slot_before = (booking.slot_date, booking.slot_time)
    for field, value in fields.items():
        setattr(booking, field, value)
    # A rescheduled unpaid link gets the deadline (and reminder) of its new slot.
    if (booking.payment_link and booking.status == "aguarda_pagamento"
            and (booking.slot_date, booking.slot_time) != slot_before):
        payments.start_link(booking)
    if "is_first" in data:
        booking.is_first = _parse_is_first(data["is_first"])
    if booking.regime and booking.regime.lower() == "online":
        booking.local_consulta = None
    else:
        booking.paid_manually = None

    db.session.commit()

    partial = []
    try:
        _sync_calendar(booking)
        db.session.commit()
    except Exception as e:
        partial.append(f"calendar: {e}")
    if notify:
        try:
            email_service.send_booking_updated_client(booking)
        except Exception as e:
            partial.append(f"email: {e}")

    return jsonify({"booking": _booking_admin_dict(booking), "partial_failures": partial})


@admin_bp.route("/bookings/<reference>/cancel", methods=["POST"])
@auth.require_admin
def cancel_booking_admin(reference):
    booking = Booking.query.filter_by(reference=reference.upper()).first()
    if not booking:
        return jsonify({"error": "not_found"}), 404
    if booking.status == "cancelado":
        return jsonify({"error": "already_cancelled"}), 400
    # The body is optional; the panel may send {"notify": false, "refund": true, "amount": 20}.
    data = request.get_json(force=True, silent=True)
    data = data if isinstance(data, dict) else {}
    notify = bool(data.get("notify", True))
    refunded = 0
    # An unpaid Checkout (e.g. a payment link she sent): close it so it can't be paid.
    if booking.payment_status == "pending":
        payments.expire_checkout(booking)
    # A hold is always released: an unconfirmed booking can't keep the client's money.
    if booking.payment_status == "authorized" or data.get("refund"):
        try:
            refunded = payments.release_or_refund(booking, _refund_amount(data))
        except payments.PaymentError as e:
            db.session.rollback()
            return jsonify({"error": "refund_failed", "message": str(e)}), 409
    booking.status = "cancelado"
    booking.updated_at = utcnow()
    db.session.commit()
    if booking.google_event_id:
        calendar_service.delete_event(booking.google_event_id)
    # No nutritionist email: she cancelled it herself, and that template says the client did.
    if notify:
        email_service.send_booking_cancelled_client(booking, refunded)
    return jsonify({"booking": _booking_admin_dict(booking)})


def _refund_amount(data):
    """The amount in a refund request, or None for 'everything left'."""
    if data.get("amount") in (None, ""):
        return None
    return _number(data["amount"], "amount", float, 0.01, 1000)


@admin_bp.route("/bookings/<reference>/refund", methods=["POST"])
@auth.require_admin
def refund_booking_admin(reference):
    """A manual refund of any amount up to what is left, e.g. agreed with a client
    who cancelled inside the notice period. A refund always cancels the booking."""
    booking = Booking.query.filter_by(reference=reference.upper()).first()
    if not booking:
        return jsonify({"error": "not_found"}), 404
    data = request.get_json(force=True, silent=True)
    data = data if isinstance(data, dict) else {}
    if payments.refundable(booking) <= 0:
        return jsonify({"error": "nothing_to_refund"}), 400
    try:
        refunded = payments.release_or_refund(booking, _refund_amount(data))
    except payments.PaymentError as e:
        db.session.rollback()
        return jsonify({"error": "refund_failed", "message": str(e)}), 409
    was_cancelled = booking.status == "cancelado"
    booking.status = "cancelado"
    booking.updated_at = utcnow()
    db.session.commit()
    if booking.google_event_id:
        calendar_service.delete_event(booking.google_event_id)
        booking.google_event_id = None
        db.session.commit()
    if data.get("notify", True):
        # One email: the cancellation one already states the refund.
        if was_cancelled:
            email_service.send_refund_client(booking, refunded)
        else:
            email_service.send_booking_cancelled_client(booking, refunded)
    return jsonify({"booking": _booking_admin_dict(booking), "refunded": float(refunded)})


@admin_bp.route("/bookings/<reference>/payment-link")
@auth.require_admin
def payment_link(reference):
    booking = Booking.query.filter_by(reference=reference.upper()).first()
    if not booking or booking.status != "aguarda_pagamento" or booking.payment_status != "pending":
        return jsonify({"error": "not_found"}), 404
    if booking.payment_link:
        return jsonify({"url": payments.pay_url(booking)})
    try:
        url = payments.checkout_url(booking)
    except stripe.StripeError as e:
        return jsonify({"error": "payment_error", "message": str(e)}), 502
    # An expired Checkout has no URL (a converted link still waiting for its reminder).
    if not url:
        return jsonify({"error": "link_expired"}), 410
    return jsonify({"url": url})


@admin_bp.route("/bookings/<reference>/meet-link")
@auth.require_admin
def meet_link(reference):
    booking = Booking.query.filter_by(reference=reference.upper()).first()
    if not booking:
        return jsonify({"error": "not_found"}), 404
    # Read from the calendar event, so a Meet Inês changed in Google is what she sees.
    return jsonify({"url": calendar_service.get_meet_link(booking.google_event_id)})


@admin_bp.route("/bookings/<reference>/calendar.ics")
@auth.require_admin
def booking_calendar(reference):
    """The booking as an .ics file, so Inês can add it to her phone's own calendar."""
    booking = Booking.query.filter_by(reference=reference.upper()).first()
    if not booking:
        return jsonify({"error": "not_found"}), 404
    online = (booking.regime or "").lower() == "online"
    link = calendar_service.get_meet_link(booking.google_event_id) if online else None
    details = "\n".join(filter(None, [
        f"Google Meet: {link}" if link else None,
        f"Cliente: {booking.client.nome or booking.nome}" if booking.client else f"Cliente: {booking.nome}",
        f"Contacto: {booking.contacto}",
        f"Referência: {booking.reference}",
    ]))  # No `contexto`: it can hold health data and this file leaves the app.
    ics = email_service.booking_ics(
        booking, f"[IB] {booking.patient_label} — {booking.tipo_consulta}", details,
        link or ("Online" if online else booking.local_consulta or "Presencial"), link)
    return Response(ics, mimetype="text/calendar", headers={
        "Content-Disposition": f'attachment; filename="{booking.reference}.ics"'})


def _unpaid_link(reference):
    booking = Booking.query.filter_by(reference=reference.upper()).first()
    if booking and booking.payment_link and booking.status == "aguarda_pagamento":
        return booking
    return None


@admin_bp.route("/bookings/<reference>/payment-link", methods=["POST"])
@auth.require_admin
def new_payment_link(reference):
    """A backup when a link is not working: issue a new one, which makes every
    older link (and any open Checkout) stop working. The deadline does not move."""
    booking = _unpaid_link(reference)
    if not booking:
        return jsonify({"error": "not_found"}), 404
    if not payments.close_checkout(booking):
        db.session.rollback()
        return jsonify({"error": "already_paid"}), 409
    booking.stripe_session_id = None
    booking.pay_link_version = (booking.pay_link_version or 0) + 1
    db.session.commit()
    return jsonify({"url": payments.pay_url(booking), "booking": _booking_admin_dict(booking)})


@admin_bp.route("/bookings/<reference>/payment-link/email", methods=["POST"])
@auth.require_admin
def email_payment_link(reference):
    booking = _unpaid_link(reference)
    if not booking:
        return jsonify({"error": "not_found"}), 404
    email_service.send_payment_link_client(booking, payments.pay_url(booking))
    return jsonify({"ok": True})


@admin_bp.route("/bookings/<reference>", methods=["DELETE"])
@auth.require_admin
def delete_booking_admin(reference):
    booking = Booking.query.filter_by(reference=reference.upper()).first()
    if not booking:
        return jsonify({"error": "not_found"}), 404
    # A payment arriving for a deleted booking would match nothing.
    if booking.payment_status == "pending":
        payments.expire_checkout(booking)
    if booking.google_event_id:
        calendar_service.delete_event(booking.google_event_id)
    db.session.delete(booking)
    db.session.commit()
    return jsonify({"ok": True})


# ---- Clientes ----

CLIENT_LIMITS = {"nome": 200, "email": 200, "contacto": 50, "notas": 5000}


def _today():
    return calendar_service.now_azores().date()


def _child_dict(k, today):
    return {"id": k.id, "nome": k.nome, "notas": k.notas,
            "data_nascimento": k.data_nascimento.isoformat() if k.data_nascimento else None,
            "idade_meses": age_months(k.data_nascimento, today) if k.data_nascimento else None}


def _client_dict(c, full=False):
    today = _today()
    live = [b for b in c.bookings if b.status != "cancelado"]
    upcoming = sorted((b for b in live if b.slot_date >= today), key=lambda b: (b.slot_date, b.slot_time))
    d = {
        "id": c.id, "nome": c.nome, "email": c.email, "contacto": c.contacto, "notas": c.notas,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "por_completar": not c.nome,
        "children": [_child_dict(k, today) for k in c.children],
        "booking_count": len(c.bookings),
        "next_booking": ({"reference": upcoming[0].reference, "slot_date": upcoming[0].slot_date.isoformat(),
                          "slot_time": upcoming[0].slot_time.strftime("%H:%M")} if upcoming else None),
        "pendentes": sum(b.status in ("pendente", "aguarda_pagamento") for b in live),
        "por_pagar": sum((b.regime or "").lower() == "online" and not _booking_admin_dict(b)["paid_in_full"]
                         for b in live),
    }
    if full:
        rows = sorted(c.bookings, key=lambda b: (b.slot_date, b.slot_time), reverse=True)
        d["bookings"] = [_booking_admin_dict(b) for b in rows]
    return d


def _clean_client(data, partial):
    out = {}
    for f in ("nome", "contacto", "notas"):
        if f in data:
            v = data[f]
            if v is not None and not isinstance(v, str):
                raise BadInput("invalid_field", f)
            out[f] = (v or "").strip() or None
    if "email" in data or not partial:
        email = data.get("email").strip().lower() if isinstance(data.get("email"), str) else ""
        if not EMAIL_RE.match(email):
            raise BadInput("invalid_email", "email")
        out["email"] = email
    if not partial and not out.get("nome"):
        raise BadInput("empty_field", "nome")
    field = too_long(out, CLIENT_LIMITS)
    if field:
        raise BadInput("field_too_long", field)
    return out


def _email_taken(email, client_id=None):
    other = Client.query.filter_by(email=email).first()
    return other is not None and other.id != client_id


def _get_client(client_id):
    client = db.session.get(Client, client_id)
    if not client:
        raise NotFound()
    return client


@admin_bp.route("/clients")
@auth.require_admin
def list_clients():
    q = Client.query.options(db.selectinload(Client.bookings), db.selectinload(Client.children))
    search = _fold(request.args.get("q", "").strip())
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        q = q.filter(db.or_(
            _fold_col(Client.nome).like(like),
            Client.email.like(like),
            Client.contacto.like(like),
            Client.children.any(_fold_col(Child.nome).like(like)),
        ))
    page = max(1, int_arg("page", 1, -10**9, 10**9))
    per_page = min(100, max(1, int_arg("per_page", 25, -10**9, 10**9)))
    total = q.count()
    rows = (q.order_by(Client.nome.is_(None).desc(), db.func.lower(Client.nome), Client.id)
            .offset((page - 1) * per_page).limit(per_page).all())
    return jsonify({"clients": [_client_dict(c) for c in rows],
                    "pagination": {"page": page, "per_page": per_page, "total": total,
                                   "pages": max(1, -(-total // per_page))}})


@admin_bp.route("/clients/<int:client_id>")
@auth.require_admin
def get_client(client_id):
    return jsonify({"client": _client_dict(_get_client(client_id), full=True)})


@admin_bp.route("/clients", methods=["POST"])
@auth.require_admin
def create_client():
    fields = _clean_client(json_body(), partial=False)
    if _email_taken(fields["email"]):
        return jsonify({"error": "email_taken"}), 409
    client = Client(**fields)
    db.session.add(client)
    db.session.commit()
    return jsonify({"client": _client_dict(client, full=True)}), 201


@admin_bp.route("/clients/<int:client_id>", methods=["PUT"])
@auth.require_admin
def edit_client(client_id):
    client = _get_client(client_id)
    fields = _clean_client(json_body(), partial=True)
    if "email" in fields and _email_taken(fields["email"], client.id):
        return jsonify({"error": "email_taken"}), 409
    for field, value in fields.items():
        setattr(client, field, value)
    db.session.commit()
    return jsonify({"client": _client_dict(client, full=True)})


@admin_bp.route("/clients/<int:client_id>", methods=["DELETE"])
@auth.require_admin
def delete_client(client_id):
    client = _get_client(client_id)
    # Bookings carry payments and calendar events: she deletes those one by one first.
    if client.bookings:
        return jsonify({"error": "has_bookings"}), 409
    db.session.delete(client)
    db.session.commit()
    return jsonify({"ok": True})


def _clean_child(data, partial):
    out = {}
    if "nome" in data or not partial:
        nome = data.get("nome").strip() if isinstance(data.get("nome"), str) else ""
        if not nome:
            raise BadInput("empty_field", "nome")
        out["nome"] = nome
    if "data_nascimento" in data:
        raw = data["data_nascimento"]
        birth = parse_date(raw, "data_nascimento") if raw else None
        if birth and birth > _today():
            raise BadInput("invalid_data_nascimento", "data_nascimento")
        out["data_nascimento"] = birth
    if "notas" in data:
        if data["notas"] is not None and not isinstance(data["notas"], str):
            raise BadInput("invalid_field", "notas")
        out["notas"] = (data["notas"] or "").strip() or None
    field = too_long(out, {"nome": 200, "notas": 5000})
    if field:
        raise BadInput("field_too_long", field)
    return out


def _get_child(client, child_id):
    child = next((k for k in client.children if k.id == child_id), None)
    if not child:
        raise NotFound()
    return child


@admin_bp.route("/clients/<int:client_id>/children", methods=["POST"])
@auth.require_admin
def create_child(client_id):
    client = _get_client(client_id)
    client.children.append(Child(**_clean_child(json_body(), partial=False)))
    db.session.commit()
    return jsonify({"client": _client_dict(client, full=True)}), 201


@admin_bp.route("/clients/<int:client_id>/children/<int:child_id>", methods=["PUT"])
@auth.require_admin
def edit_child(client_id, child_id):
    client = _get_client(client_id)
    child = _get_child(client, child_id)
    for field, value in _clean_child(json_body(), partial=True).items():
        setattr(child, field, value)
    db.session.commit()
    return jsonify({"client": _client_dict(client, full=True)})


@admin_bp.route("/clients/<int:client_id>/children/<int:child_id>", methods=["DELETE"])
@auth.require_admin
def delete_child(client_id, child_id):
    client = _get_client(client_id)
    child = _get_child(client, child_id)
    if child.bookings:
        return jsonify({"error": "has_bookings"}), 409
    db.session.delete(child)
    db.session.commit()
    return jsonify({"ok": True})


# ---------- Push notifications ----------

@admin_bp.route("/push/key")
@auth.require_admin
def push_key():
    if not push_service.enabled():
        return jsonify({"error": "push_unavailable"}), 404
    return jsonify({"key": push_service.VAPID_PUBLIC_KEY})


@admin_bp.route("/push/subscribe", methods=["POST"])
@auth.require_admin
def push_subscribe():
    data = json_body()
    endpoint, keys = data.get("endpoint"), data.get("keys")
    # Only a push service URL over https; the browser supplies it, but this is a trust boundary.
    if (not isinstance(endpoint, str) or not endpoint.startswith("https://") or len(endpoint) > 2000
            or not isinstance(keys, dict) or not all(isinstance(keys.get(k), str) for k in ("p256dh", "auth"))
            or len(keys["p256dh"]) > 200 or len(keys["auth"]) > 100):
        return jsonify({"error": "invalid_subscription"}), 400
    sub = PushSubscription.query.filter_by(endpoint=endpoint).first() or PushSubscription(endpoint=endpoint)
    sub.p256dh, sub.auth = keys["p256dh"], keys["auth"]
    db.session.add(sub)
    db.session.commit()
    return jsonify({"ok": True}), 201


@admin_bp.route("/push/unsubscribe", methods=["POST"])
@auth.require_admin
def push_unsubscribe():
    endpoint = json_body().get("endpoint")
    if isinstance(endpoint, str):
        PushSubscription.query.filter_by(endpoint=endpoint).delete()
        db.session.commit()
    return jsonify({"ok": True})
