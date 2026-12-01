"""Token-authorized booking actions triggered from the nutritionist's notification
email (Confirmar / Solicitar Alteração).

The nutritionist is not logged in when she clicks a link in her inbox, so each link
carries a signed, time-limited token (see auth.sign_booking_action) that binds one
booking reference to one action. That signature is the authorization.

The email link is a GET that only *renders* a confirmation page; the state change
happens on the POST from that page. This two-step keeps email-client / anti-malware
link prefetchers — which issue GETs — from firing the action by accident.
"""
import logging
from datetime import datetime

import stripe
from flask import Blueprint, request, Response, redirect
from markupsafe import escape

import auth
from models import db, Booking, utcnow
import calendar_service
import email_service
import payments

logger = logging.getLogger("ibnutricao.booking_action")

booking_action_bp = Blueprint("booking_action", __name__, url_prefix="/api/bookings")

_ACTION_LABEL = {"confirm": "Confirmar Consulta", "revise": "Solicitar Alteração"}


def _page(heading, message, *, accent="#B94448", status=200, form_action="'self'"):
    """A small self-contained branded HTML page (no external assets)."""
    html = f"""<!doctype html>
<html lang="pt">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>IB Nutrição</title>
</head>
<body style="margin:0;background:#FDF7F7;font-family:'Jost',Arial,sans-serif;color:#2C1A1A;">
  <div style="max-width:520px;margin:48px auto;background:white;border-radius:12px;
              padding:40px 32px;box-shadow:0 4px 24px rgba(0,0,0,0.06);text-align:center;">
    <h1 style="font-family:Georgia,serif;font-weight:400;color:{accent};font-size:1.5rem;margin-top:0;">{heading}</h1>
    <div style="color:#2C1A1A;font-size:1rem;line-height:1.6;">{message}</div>
  </div>
</body>
</html>"""
    resp = Response(html, status=status, mimetype="text/html")
    # The page carries a live action token: never framed, cached or leaked via Referer.
    resp.headers["Content-Security-Policy"] = (
        f"default-src 'none'; style-src 'unsafe-inline'; form-action {form_action}; "
        "frame-ancestors 'none'; base-uri 'none'"
    )
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _summary(booking):
    return (f"<div style='background:#FDF7F7;border-radius:8px;padding:16px;margin:20px 0;"
            f"text-align:left;font-size:0.92rem;'>"
            f"<div><strong>Referência:</strong> {escape(booking.reference)}</div>"
            f"<div><strong>Cliente:</strong> {escape(booking.nome)}</div>"
            f"<div><strong>Data:</strong> {email_service._fmt_date(booking.slot_date)}</div>"
            f"<div><strong>Hora:</strong> {booking.slot_time.strftime('%H:%M')}</div>"
            f"</div>")


def _confirm_form(token, action, booking):
    label = _ACTION_LABEL[action]
    accent = "#5A8A5A" if action == "confirm" else "#B94448"
    if action == "confirm":
        intro = ("Vai <strong>confirmar</strong> esta consulta. O cliente receberá um "
                 "email a informar que a consulta foi confirmada.")
    else:
        intro = ("Vai <strong>solicitar uma alteração</strong>. O cliente será informado "
                 "de que a disponibilidade mudou e de que entrará em contacto para remarcar.")
    body = f"""
    <p>{intro}</p>
    {_summary(booking)}
    <form method="post" action="/api/bookings/action" style="margin-top:24px;">
      <input type="hidden" name="token" value="{escape(token)}">
      <button type="submit"
              style="background:{accent};color:white;border:none;font-weight:600;
                     padding:14px 32px;border-radius:8px;font-size:1rem;cursor:pointer;">{label}</button>
    </form>
    """
    return _page(label, body, accent=accent)


def _load(token):
    """Resolve a token to (data, booking). Either may be None."""
    data = auth.verify_booking_action(token)
    if not data:
        return None, None
    booking = Booking.query.filter_by(reference=data["ref"]).first()
    return data, booking


def _blocked(booking):
    """A page explaining why no action is possible on this booking, or None."""
    ref = escape(booking.reference)
    if booking.status == "cancelado":
        return _page("Consulta cancelada",
                     f"A consulta <strong>{ref}</strong> foi cancelada, "
                     "pelo que não é possível efetuar esta ação.")
    if datetime.combine(booking.slot_date, booking.slot_time) < calendar_service.now_azores():
        return _page("Consulta já realizada",
                     f"A data da consulta <strong>{ref}</strong> já passou, "
                     "pelo que não é possível efetuar esta ação.")
    return None


@booking_action_bp.route("/action", methods=["GET"])
def action_page():
    token = request.args.get("token", "")
    data, booking = _load(token)
    if not data or not booking:
        logger.warning("Booking action GET with invalid/unknown token")
        return _page("Ligação inválida",
                     "Esta ligação é inválida ou expirou. Por favor consulte o email original.",
                     status=400)
    blocked = _blocked(booking)
    if blocked:
        return blocked
    return _confirm_form(token, data["action"], booking)


@booking_action_bp.route("/action", methods=["POST"])
def action_execute():
    token = request.form.get("token", "")
    data, booking = _load(token)
    if not data or not booking:
        logger.warning("Booking action POST with invalid/unknown token")
        return _page("Ligação inválida",
                     "Esta ligação é inválida ou expirou. Por favor consulte o email original.",
                     status=400)

    action, ref = data["action"], booking.reference

    blocked = _blocked(booking)
    if blocked:
        return blocked

    target = "confirmado" if action == "confirm" else "revisao"

    # Idempotent: repeated clicks (or a prefetch that slipped through) must not
    # re-run the side effects (calendar event, client email).
    if booking.status == target:
        logger.info("Booking action %s no-op (already %s) for %s", action, target, ref)
        return _already_done_page(action, ref)

    if action == "confirm":
        # Confirming is when a held payment is charged; no charge, no confirmation.
        try:
            payments.capture(booking)
        except payments.PaymentError as e:
            db.session.rollback()
            logger.error("Booking confirm: capture failed for %s: %s", ref, e)
            return _page("Pagamento não cobrado",
                         f"Não foi possível cobrar o pagamento da consulta <strong>{escape(ref)}</strong> "
                         "(a autorização pode ter expirado), pelo que não foi confirmada. "
                         "Contacte o cliente para nova marcação.", status=409)

    booking.status = target
    if action == "confirm":
        # Approval is the moment the appointment enters her calendar.
        try:
            booking.google_event_id = calendar_service.create_event(booking)
        except Exception as e:
            logger.error("Booking confirm: calendar event failed for %s: %s", ref, e)
    elif booking.google_event_id:
        # Rejected after a prior confirm: remove it from the calendar so it stops
        # holding the slot and doesn't linger in the agenda.
        try:
            calendar_service.delete_event(booking.google_event_id)
        except Exception as e:
            logger.error("Booking revise: calendar delete failed for %s: %s", ref, e)
        booking.google_event_id = None
    db.session.commit()

    try:
        if action == "confirm":
            email_service.send_booking_confirmed_client(booking)
        else:
            email_service.send_booking_review_client(booking)
    except Exception as e:
        logger.error("Booking action %s: client email failed for %s: %s", action, ref, e)

    logger.info("Booking action %s applied to %s (status=%s)", action, ref, target)

    if action == "confirm":
        return _page("Consulta confirmada ✓",
                     f"A consulta <strong>{escape(ref)}</strong> foi confirmada. "
                     "O cliente foi notificado por email.",
                     accent="#5A8A5A")
    return _page("Alteração solicitada",
                 f"O cliente da consulta <strong>{escape(ref)}</strong> foi informado de que "
                 "a disponibilidade mudou e de que irá entrar em contacto para remarcar.")


def _already_done_page(action, ref):
    if action == "confirm":
        return _page("Já confirmada",
                     f"A consulta <strong>{escape(ref)}</strong> já tinha sido confirmada. "
                     "Não foi enviado novo email.",
                     accent="#5A8A5A")
    return _page("Alteração já solicitada",
                 f"A consulta <strong>{escape(ref)}</strong> já tinha sido marcada para revisão. "
                 "Não foi enviado novo email.")


# ---- Client pay link (admin payment links) ----
#
# The emailed link never expires by itself: it works until the booking's payment
# deadline (payments.link_deadline), and only in its current version. GET renders
# the page (link scanners prefetch GETs); the POST opens a short Checkout.

_PAY_FORM_ACTION = "'self' https://checkout.stripe.com"  # Chrome checks form-action on the redirect


def _pay_blocked(data, booking):
    """A page explaining why this link cannot be paid now, or None."""
    if not data or not booking or not booking.payment_link:
        return _page("Ligação inválida",
                     "Esta ligação é inválida. Por favor consulte o email original.", status=400)
    ref = escape(booking.reference)
    if booking.status == "confirmado" or booking.payment_status == "paid":
        return _page("Consulta já paga",
                     f"O pagamento da consulta <strong>{ref}</strong> já foi recebido. "
                     "Não precisa de fazer mais nada.", accent="#5A8A5A")
    if data["v"] != (booking.pay_link_version or 0):
        return _page("Link substituído",
                     "Este link já não é válido. Contacte a nutricionista para receber um novo.",
                     status=410)
    blocked = _blocked(booking)
    if blocked:
        return blocked
    if booking.status != "aguarda_pagamento" or not booking.hold_expires_at or booking.hold_expires_at <= utcnow():
        return _page("Prazo de pagamento terminado",
                     f"O prazo para pagar a consulta <strong>{ref}</strong> terminou e o horário foi "
                     f"libertado. Para remarcar, contacte {escape(email_service.REPLY_TO)}.", status=410)
    return None


@booking_action_bp.route("/pay", methods=["GET"])
def pay_page():
    token = request.args.get("token", "")
    data = auth.verify_pay_link(token)
    booking = Booking.query.filter_by(reference=data["ref"]).first() if data else None
    blocked = _pay_blocked(data, booking)
    if blocked:
        return blocked
    body = f"""
    <p>A sua consulta está reservada e fica confirmada assim que o pagamento for efetuado.</p>
    {_summary(booking)}
    <p>Prazo de pagamento: <strong>{email_service._fmt_deadline(booking.hold_expires_at)}</strong>
       (hora dos Açores).</p>
    <form method="post" action="/api/bookings/pay" style="margin-top:24px;">
      <input type="hidden" name="token" value="{escape(token)}">
      <button type="submit"
              style="background:#B94448;color:white;border:none;font-weight:600;
                     padding:14px 32px;border-radius:8px;font-size:1rem;cursor:pointer;">Pagar {float(booking.price):.0f}€</button>
    </form>
    """
    return _page("Pagamento da Consulta", body, form_action=_PAY_FORM_ACTION)


@booking_action_bp.route("/pay", methods=["POST"])
def pay_start():
    data = auth.verify_pay_link(request.form.get("token", ""))
    # Locked so two quick clicks cannot open two Checkouts, the first of which
    # would then match no booking when paid.
    booking = Booking.query.filter_by(reference=data["ref"]).with_for_update().first() if data else None
    blocked = _pay_blocked(data, booking)
    if blocked:
        db.session.rollback()
        return blocked
    booking.pay_clicked_at = booking.pay_clicked_at or utcnow()
    try:
        session = None
        if booking.stripe_session_id:
            current = stripe.checkout.Session.retrieve(booking.stripe_session_id)
            if current.status == "open":
                session = current  # never replace an open Checkout: it could still be paid
            elif current.status == "complete":
                db.session.commit()
                return _page("Pagamento recebido",
                             "O pagamento já foi recebido e a consulta fica confirmada em instantes.",
                             accent="#5A8A5A")
        if session is None:
            session = payments.create_checkout(booking, admin_link=True)
    except stripe.StripeError as e:
        db.session.rollback()
        logger.error("Pay link: Checkout for %s failed: %s", booking.reference, e)
        return _page("Pagamento indisponível",
                     "Não foi possível abrir a página de pagamento. Tente novamente dentro de alguns minutos.",
                     status=502)
    db.session.commit()
    return redirect(session.url, code=303)
