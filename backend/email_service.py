import os
import smtplib
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import formataddr, formatdate, make_msgid
from urllib.parse import urlencode

import logging
import pytz
from markupsafe import escape

import auth
import calendar_service
import legal
import push_service
from calendar_service import TIMEZONE

logger = logging.getLogger("ibnutricao.email")

SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", 587))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASS = os.environ.get("SMTP_PASS", "")
NUTRITIONIST_EMAIL = os.environ.get("NUTRITIONIST_EMAIL", "inesbandarranutricao@gmail.com")
SITE_URL = os.environ.get("SITE_URL", "https://inesbandarranutricao.com")
# Display name shown to recipients, and where replies go by default. With a noreply
# sender (e.g. ibnutricao.noreply@gmail.com) this routes replies to a monitored inbox.
MAIL_FROM_NAME = os.environ.get("MAIL_FROM_NAME", "IB Nutrição")
REPLY_TO = os.environ.get("REPLY_TO", NUTRITIONIST_EMAIL)
# The visible "From"/envelope sender address. With a transactional provider the SMTP
# login (SMTP_USER, e.g. "resend") differs from the sender address, so this is separate.
# Defaults to SMTP_USER for plain Gmail where they're the same.
MAIL_FROM = os.environ.get("MAIL_FROM", SMTP_USER)

_WEEKDAYS = ["Segunda-feira", "Terça-feira", "Quarta-feira", "Quinta-feira", "Sexta-feira", "Sábado", "Domingo"]
_MONTHS = ["", "janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]


def _fmt_date(d):
    return f"{_WEEKDAYS[d.weekday()]}, {d.day} de {_MONTHS[d.month]} de {d.year}"


def _fmt_idade(booking):
    """Age is free text now (babies in months, adults in years). Append the unit
    derived from `sujeito` only when the value is a bare number, so a value the
    client already spelled out (e.g. "6 meses") is shown as-is, not doubled."""
    val = str(booking.idade).strip()
    unit = "meses" if (booking.sujeito or "").lower() == "bebé" else "anos"
    return f"{escape(val)} {unit}" if val.isdigit() else escape(val)


def _document(inner):
    """Wrap a template fragment in a complete HTML document.

    The templates below are fragments: they start at a bare <div> with no
    <html>, <head> or <body>. Gmail's mobile apps wrap such a fragment in a
    document of their own and mis-measure its height, so the message is cut off
    part-way down and only renders in full once it is reopened and re-laid out.
    Declaring a real document with a viewport removes that guesswork.

    color-scheme is declared so clients that force dark mode recolour the
    palette deliberately instead of inverting it themselves.
    """
    return (
        '<!DOCTYPE html>'
        '<html lang="pt"><head>'
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="color-scheme" content="light dark">'
        '<meta name="supported-color-schemes" content="light dark">'
        '</head>'
        '<body style="margin:0;padding:0;width:100%;background:#FDF7F7;">'
        f'{inner}'
        '</body></html>'
    )


def _send(to, subject, html, reply_to=None, ics=None):
    if not SMTP_USER or not SMTP_PASS:
        logger.info("(no SMTP configured) Would send to %s: %s", to, subject)
        return
    msg = MIMEMultipart("mixed" if ics else "alternative")
    # Encodes only the name; a raw "Nutrição <addr>" got encoded whole, which Resend rejects.
    msg["From"] = formataddr((MAIL_FROM_NAME, MAIL_FROM))
    msg["To"] = to
    reply_addr = reply_to or REPLY_TO
    if reply_addr:
        msg["Reply-To"] = reply_addr
    msg["Subject"] = subject
    # RFC 5322 requires Date and expects Message-ID. Without a Message-ID clients
    # may treat separate notifications as one conversation and fold the parts
    # they share; without Date the receiving server has to invent one, which
    # also counts against deliverability.
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=MAIL_FROM.split("@")[-1] if "@" in MAIL_FROM else None)
    msg.attach(MIMEText(_document(html), "html", "utf-8"))
    if ics:
        part = MIMEText(ics, "calendar", "utf-8")
        part.set_param("method", "PUBLISH")
        part.add_header("Content-Disposition", "attachment", filename="consulta.ics")
        msg.attach(part)
    try:
        # Bounded so a hung SMTP server cannot pin one of the two gunicorn workers.
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as server:
            server.starttls()
            server.login(SMTP_USER, SMTP_PASS)
            server.sendmail(MAIL_FROM, to, msg.as_string())
    except Exception as e:
        logger.error("Send error: %s", e)


def _send_client(booking, subject, html, ics=None):
    # Only online clients are emailed; the nutritionist contacts presencial clients herself.
    if (booking.regime or "").lower() != "online":
        logger.info("Presencial %s: client email not sent (%s)", booking.reference, subject)
        return
    _send(booking.recipient, subject, html, ics=ics)


def _base_style():
    return f"""
    <div style="font-family:'Jost',sans-serif;color:#2C1A1A;max-width:600px;margin:auto;background:#FDF7F7;border-radius:12px;padding:32px;">
    <div style="text-align:center;margin-bottom:24px;">
      <img src="{SITE_URL}/images/vermelho.png" alt="IB Nutrição" width="140"
           style="max-width:140px;height:auto;display:inline-block;border:0;outline:none;text-decoration:none;" />
    </div>
    """


def _fmt_time(booking):
    """Slot time with its zone. Slots are Azores wall-clock time and the offset
    moves with summer time (UTC−1 in winter, UTC+0 in summer), so name both —
    mainland clients booking online are an hour ahead."""
    start = pytz.timezone(TIMEZONE).localize(datetime.combine(booking.slot_date, booking.slot_time))
    minutes = int(start.utcoffset().total_seconds() // 60)
    hours, mins = divmod(abs(minutes), 60)
    offset = f"UTC{'−' if minutes < 0 else '+'}{hours}" + (f":{mins:02d}" if mins else "")
    return f"{booking.slot_time.strftime('%H:%M')} (hora dos Açores, {offset})"


def _fmt_time_mainland(booking):
    """The same moment on the mainland clock, where most online clients are."""
    start = pytz.timezone(TIMEZONE).localize(datetime.combine(booking.slot_date, booking.slot_time))
    return f"{start.astimezone(pytz.timezone('Europe/Lisbon')).strftime('%H:%M')} em Portugal continental"


def _booking_detail_block(booking):
    regime_info = escape(booking.regime)
    if booking.local_consulta:
        regime_info = f"{escape(booking.regime)} — {escape(booking.local_consulta)}"
    h, m = divmod(int(booking.duration_minutes), 60)
    dur = f"{h}h{m}m" if h and m else f"{h}h" if h else f"{m}m"
    return f"""
    <div style="background:white;border-radius:8px;padding:20px;margin:16px 0;border-left:4px solid #B94448;">
      <table style="width:100%;border-collapse:collapse;">
        <tr><td style="padding:5px 0;color:#7A5050;font-size:0.85rem;width:120px;">Referência</td>
            <td style="padding:5px 0;font-weight:600;font-size:1.1rem;color:#B94448;">{escape(booking.reference)}</td></tr>
        <tr><td style="padding:5px 0;color:#7A5050;font-size:0.85rem;">Data</td>
            <td style="padding:5px 0;">{_fmt_date(booking.slot_date)}</td></tr>
        <tr><td style="padding:5px 0;color:#7A5050;font-size:0.85rem;">Hora</td>
            <td style="padding:5px 0;">{_fmt_time(booking)}<br>
                <span style="color:#7A5050;font-size:0.85rem;">{_fmt_time_mainland(booking)}</span></td></tr>
        <tr><td style="padding:5px 0;color:#7A5050;font-size:0.85rem;">Duração</td>
            <td style="padding:5px 0;">{dur}</td></tr>
        <tr><td style="padding:5px 0;color:#7A5050;font-size:0.85rem;">Consulta</td>
            <td style="padding:5px 0;">{escape(booking.tipo_consulta)}</td></tr>
        <tr><td style="padding:5px 0;color:#7A5050;font-size:0.85rem;">Regime</td>
            <td style="padding:5px 0;">{regime_info}</td></tr>
        <tr><td style="padding:5px 0;color:#7A5050;font-size:0.85rem;">Preço</td>
            <td style="padding:5px 0;font-weight:600;">{float(booking.price):.0f}€</td></tr>
      </table>
    </div>
    """


def _fmt_deadline(dt):
    """A naive-UTC deadline in Azores wall-clock time."""
    local = pytz.utc.localize(dt).astimezone(pytz.timezone(TIMEZONE))
    return f"{_fmt_date(local.date())} às {local.strftime('%H:%M')}"


def _note(text):
    return (f'<div style="background:white;border-radius:8px;padding:14px 20px;margin:16px 0;'
            f'font-size:0.92rem;">{text}</div>')


def _payment_note(booking):
    """What happened to the client's money, for bookings paid online."""
    status = booking.payment_status
    if status == "authorized":
        return _note(
            f"<strong>Pagamento:</strong> o valor de {float(booking.price):.2f}€ está cativo no seu meio "
            "de pagamento e só é cobrado quando a nutricionista confirmar a consulta. Se não for "
            f"confirmada até {_fmt_deadline(booking.capture_before)}, a cativação é anulada sem qualquer custo.")
    if status == "paid" and booking.status == "confirmado":
        return _note(f"<strong>Pagamento:</strong> {float(booking.amount_paid):.2f}€ cobrados.")
    if status == "paid":
        return _note(
            f"<strong>Pagamento:</strong> {float(booking.amount_paid):.2f}€ pagos. Se a consulta não for "
            "confirmada, o valor é reembolsado na totalidade.")
    return ""


def _cancel_note(booking):
    """The cancellation rule, plus which Terms the client accepted (DL 24/2014
    art. 6.º: the contract confirmed on a durable medium)."""
    hours = legal.CANCELLATION_NOTICE_HOURS
    if booking.payment_status:
        rule = (f"Cancelamentos com pelo menos {hours} horas de antecedência são reembolsados na "
                f"totalidade; com menos de {hours} horas não há lugar a reembolso.")
    else:
        rule = f"Pedimos que eventuais cancelamentos sejam feitos com pelo menos {hours} horas de antecedência."
    terms = (f' Aplicam-se os <a href="{SITE_URL}/termos-e-condicoes" style="color:#B94448;">Termos e '
             f'Condições</a> aceites na marcação (versão {escape(booking.terms_version)}).'
             if booking.terms_version else "")
    return f'<p style="color:#7A5050;font-size:0.85rem;">{rule}{terms}</p>'


def _ics_text(value):
    # RFC 5545 TEXT escaping.
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _stamp(dt):
    return dt.strftime("%Y%m%dT%H%M%SZ")


def _utc_span(booking):
    start = pytz.timezone(TIMEZONE).localize(
        datetime.combine(booking.slot_date, booking.slot_time)).astimezone(pytz.utc)
    return start, start + timedelta(minutes=int(booking.duration_minutes))


def booking_ics(booking, title, details, location, link=None):
    """A one-event .ics file for the booking."""
    start, end = _utc_span(booking)
    # shortcut: no 75-octet line folding; add it if a calendar app rejects long lines.
    return "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//IB Nutricao//Marcacoes//PT", "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        # Stable per booking, so the file from a reschedule updates the same entry.
        f"UID:{booking.reference}@inesbandarranutricao.com",
        f"DTSTAMP:{_stamp(datetime.now(pytz.utc))}",
        f"DTSTART:{_stamp(start)}",
        f"DTEND:{_stamp(end)}",
        f"SUMMARY:{_ics_text(title)}",
        f"DESCRIPTION:{_ics_text(details)}",
        f"LOCATION:{_ics_text(location)}",
        *([f"URL:{link}"] if link else []),
        "END:VEVENT", "END:VCALENDAR",
    ]) + "\r\n"


def _calendar_links(booking):
    """The Meet link and add-to-calendar shortcuts of a confirmed online consultation:
    (html block, .ics text), or ("", None) when there is nothing to add yet."""
    if (booking.regime or "").lower() != "online" or booking.status != "confirmado":
        return "", None
    link = calendar_service.get_meet_link(booking.google_event_id)
    start, end = _utc_span(booking)

    title = f"Consulta IB Nutrição — {booking.tipo_consulta}"
    details = (f"Google Meet: {link}\n" if link else "") + f"Referência: {booking.reference}"
    location = link or "Online"
    gcal = "https://calendar.google.com/calendar/render?" + urlencode({
        "action": "TEMPLATE", "text": title, "dates": f"{_stamp(start)}/{_stamp(end)}",
        "details": details, "location": location,
    })
    ics = booking_ics(booking, title, details, location, link)

    button = ("display:inline-block;padding:12px 28px;border-radius:8px;text-decoration:none;"
              "font-weight:600;font-size:0.95rem;")
    meet = f"""
      <p style="margin:0 0 12px;">A consulta é feita por videochamada no Google Meet. À hora marcada, entre por aqui:</p>
      <p style="text-align:center;margin:0 0 8px;">
        <a href="{escape(link)}" style="{button}background:#B94448;color:white;">Entrar na videochamada</a></p>
      <p style="text-align:center;font-size:0.85rem;margin:0 0 20px;">
        <a href="{escape(link)}" style="color:#B94448;">{escape(link)}</a></p>
    """ if link else ""
    html = f"""
    <div style="background:white;border-radius:8px;padding:20px;margin:16px 0;">
      {meet}
      <p style="text-align:center;margin:0 0 8px;">
        <a href="{escape(gcal)}" style="{button}background:white;color:#B94448;border:1px solid #B94448;">Adicionar ao Google Calendar</a></p>
      <p style="color:#7A5050;font-size:0.82rem;text-align:center;margin:0;">
        Usa o Calendário da Apple ou o Outlook? Abra o ficheiro <strong>consulta.ics</strong> em anexo.</p>
    </div>
    """
    return html, ics


def send_booking_received_client(booking):
    """Sent right after the client books: the slot is reserved but still awaiting
    the nutritionist's confirmation."""
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#2C1A1A;">Consulta Marcada</h2>
    <p>Olá <strong>{escape(booking.nome)}</strong>,</p>
    <p>Recebemos o seu pedido de consulta e o horário ficou reservado. Aguarda apenas a
       confirmação da nutricionista — receberá um novo email assim que for confirmada.</p>
    {_booking_detail_block(booking)}
    <p>Para verificar, alterar ou cancelar a sua consulta, aceda a
       <a href="{SITE_URL}/marcar-consulta?tab=verificar&amp;ref={escape(booking.reference)}" style="color:#B94448;">{SITE_URL}/marcar-consulta</a>
       — a referência <strong>{escape(booking.reference)}</strong> já vai pré-preenchida, basta introduzir o email utilizado nesta marcação.</p>
    {_payment_note(booking)}
    {_cancel_note(booking)}
    <p>Se houver alguma questão por favor contactar {escape(REPLY_TO)}.</p>
    <p>Com os melhores cumprimentos,<br><strong>Inês Bandarra</strong><br>
       <span style="color:#7A5050;font-size:0.85rem;">Nutricionista Materno-Infantil &amp; Pediátrica</span></p>
    </div>
    """
    _send_client(booking, f"Consulta Marcada — {booking.reference}", html)


def send_booking_confirmed_client(booking):
    """Sent when the nutritionist confirms the request from her notification email."""
    calendar_html, ics = _calendar_links(booking)
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#2C1A1A;">Consulta Confirmada</h2>
    <p>Olá <strong>{escape(booking.nome)}</strong>,</p>
    <p>Boas notícias! A nutricionista <strong>confirmou</strong> a sua consulta. Guarde os detalhes abaixo.</p>
    {_booking_detail_block(booking)}
    {calendar_html}
    <p>Para verificar, alterar ou cancelar a sua consulta, aceda a
       <a href="{SITE_URL}/marcar-consulta?tab=verificar&amp;ref={escape(booking.reference)}" style="color:#B94448;">{SITE_URL}/marcar-consulta</a>
       — a referência <strong>{escape(booking.reference)}</strong> já vai pré-preenchida, basta introduzir o email utilizado nesta marcação.</p>
    {_payment_note(booking)}
    {_cancel_note(booking)}
    <p>Se houver alguma questão por favor contactar {escape(REPLY_TO)}.</p>
    <p>Com os melhores cumprimentos,<br><strong>Inês Bandarra</strong><br>
       <span style="color:#7A5050;font-size:0.85rem;">Nutricionista Materno-Infantil &amp; Pediátrica</span></p>
    </div>
    """
    _send_client(booking, f"Consulta Confirmada — {booking.reference}", html, ics=ics)


def send_payment_link_client(booking, url):
    """A booking the nutritionist created, confirmed once the client pays."""
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#2C1A1A;">Pagamento da Consulta</h2>
    <p>Olá <strong>{escape(booking.nome)}</strong>,</p>
    <p>A sua consulta está reservada. Fica confirmada assim que o pagamento for efetuado.</p>
    {_booking_detail_block(booking)}
    <p style="text-align:center;margin:24px 0;">
      <a href="{escape(url)}" style="background:#B94448;color:white;padding:12px 28px;border-radius:8px;text-decoration:none;font-weight:600;">Pagar consulta</a></p>
    {_note(f"<strong>Prazo:</strong> o link é válido até {_fmt_deadline(booking.hold_expires_at)}. "
           "Se o pagamento não for efetuado até lá, a marcação é cancelada e o horário libertado.")}
    {_cancel_note(booking)}
    <p>Se houver alguma questão por favor contactar {escape(REPLY_TO)}.</p>
    <p>Com os melhores cumprimentos,<br><strong>Inês Bandarra</strong><br>
       <span style="color:#7A5050;font-size:0.85rem;">Nutricionista Materno-Infantil &amp; Pediátrica</span></p>
    </div>
    """
    _send_client(booking, f"Pagamento da Consulta — {booking.reference}", html)


def send_payment_reminder_client(booking, url):
    """72h before the consultation: still unpaid, one day left to pay."""
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#2C1A1A;">Pagamento em Falta</h2>
    <p>Olá <strong>{escape(booking.nome)}</strong>,</p>
    <p>A sua consulta continua reservada, mas ainda não foi paga. Para a manter, efetue o
       pagamento até <strong>{_fmt_deadline(booking.hold_expires_at)}</strong> (hora dos Açores).</p>
    {_booking_detail_block(booking)}
    <p style="text-align:center;margin:24px 0;">
      <a href="{escape(url)}" style="background:#B94448;color:white;padding:12px 28px;border-radius:8px;text-decoration:none;font-weight:600;">Pagar consulta</a></p>
    {_note("Se o pagamento não for efetuado até lá, a marcação é cancelada e o horário libertado. "
           "Este botão funciona mesmo que um link de pagamento anterior já tenha expirado.")}
    <p>Se houver alguma questão por favor contactar {escape(REPLY_TO)}.</p>
    <p>Com os melhores cumprimentos,<br><strong>Inês Bandarra</strong><br>
       <span style="color:#7A5050;font-size:0.85rem;">Nutricionista Materno-Infantil &amp; Pediátrica</span></p>
    </div>
    """
    _send_client(booking, f"Pagamento em Falta — {booking.reference}", html)


def send_payment_link_lapsed_client(booking):
    """The payment deadline passed: the booking was cancelled and the slot freed."""
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#2C1A1A;">Marcação Cancelada</h2>
    <p>Olá <strong>{escape(booking.nome)}</strong>,</p>
    <p>Como o pagamento da consulta <strong style="color:#B94448;">{escape(booking.reference)}</strong>
       não foi efetuado dentro do prazo, a marcação foi cancelada e o horário libertado.</p>
    {_booking_detail_block(booking)}
    <p>Para marcar uma nova consulta, visite
       <a href="{SITE_URL}/marcar-consulta" style="color:#B94448;">{SITE_URL}/marcar-consulta</a>
       ou contacte {escape(REPLY_TO)}.</p>
    <p>Com os melhores cumprimentos,<br><strong>Inês Bandarra</strong></p>
    </div>
    """
    _send_client(booking, f"Marcação Cancelada — {booking.reference}", html)


def _nutritionist_client_block(booking):
    return (f"<p><strong>Cliente:</strong> {escape(booking.nome)} &nbsp;|&nbsp; "
            f"<strong>Email:</strong> {escape(booking.email)} &nbsp;|&nbsp; "
            f"<strong>Contacto:</strong> {escape(booking.contacto)}</p>")


def send_nutritionist_link_unpaid(booking, url):
    """Sent with the client's 72h reminder, so she can chase the payment herself."""
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#B94448;">Pagamento em Falta</h2>
    <p>Esta consulta ainda não foi paga. O cliente recebeu hoje um lembrete por email; se não pagar até
       <strong>{_fmt_deadline(booking.hold_expires_at)}</strong>, a marcação é cancelada
       automaticamente e o horário libertado.</p>
    {_booking_detail_block(booking)}
    {_nutritionist_client_block(booking)}
    {_note(f'Link de pagamento do cliente (pode reenviá-lo por WhatsApp): <a href="{escape(url)}" style="color:#B94448;">{escape(url)}</a>')}
    </div>
    """
    _send(NUTRITIONIST_EMAIL, f"Pagamento em Falta — {booking.reference} — {booking.nome}", html,
          reply_to=booking.email)
    push_service.notify_admin("Pagamento em falta", booking)


def send_nutritionist_link_lapsed(booking):
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#B94448;">Marcação Libertada</h2>
    <p>Esta consulta não foi paga dentro do prazo: foi cancelada automaticamente, o horário
       ficou livre e o cliente foi informado por email.</p>
    {_booking_detail_block(booking)}
    {_nutritionist_client_block(booking)}
    </div>
    """
    _send(NUTRITIONIST_EMAIL, f"Marcação Libertada — {booking.reference} — {booking.nome}", html,
          reply_to=booking.email)
    push_service.notify_admin("Marcação libertada (não paga)", booking)


def send_booking_review_client(booking):
    """Sent when the nutritionist flags that her availability changed and the
    requested slot needs to be revised. She will follow up with the client."""
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#B94448;">Consulta Necessita Revisão</h2>
    <p>Olá <strong>{escape(booking.nome)}</strong>,</p>
    <p>Surgiu um imprevisto e a disponibilidade da nutricionista alterou-se, pelo que
       não será possível realizar a consulta no horário pedido. Não se preocupe — a
       nutricionista irá entrar em contacto consigo para encontrar uma nova data.</p>
    {_booking_detail_block(booking)}
    {_note("<strong>Pagamento:</strong> mantém-se como está até acordarem uma nova data. "
           "Se não chegarem a acordo, é anulado ou reembolsado na totalidade.")
     if booking.payment_status in ("authorized", "paid") else ""}
    <p>Se preferir, pode desde já escolher um novo horário em
       <a href="{SITE_URL}/marcar-consulta?tab=verificar&amp;ref={escape(booking.reference)}" style="color:#B94448;">{SITE_URL}/marcar-consulta</a>
       ou contactar {escape(REPLY_TO)}.</p>
    <p>Pedimos desculpa pelo incómodo e agradecemos a compreensão.</p>
    <p>Com os melhores cumprimentos,<br><strong>Inês Bandarra</strong><br>
       <span style="color:#7A5050;font-size:0.85rem;">Nutricionista Materno-Infantil &amp; Pediátrica</span></p>
    </div>
    """
    _send_client(booking, f"Consulta Necessita Revisão — {booking.reference}", html)


def send_booking_updated_client(booking):
    calendar_html, ics = _calendar_links(booking)
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#2C1A1A;">Consulta Atualizada</h2>
    <p>Olá <strong>{escape(booking.nome)}</strong>,</p>
    <p>Os detalhes da sua consulta foram atualizados. Confirme abaixo os novos dados.</p>
    {_booking_detail_block(booking)}
    {calendar_html}
    <p>Para verificar, alterar ou cancelar a sua consulta, aceda a
       <a href="{SITE_URL}/marcar-consulta?tab=verificar&amp;ref={escape(booking.reference)}" style="color:#B94448;">{SITE_URL}/marcar-consulta</a>
       — a referência <strong>{escape(booking.reference)}</strong> já vai pré-preenchida, basta introduzir o email utilizado nesta marcação.</p>
    <p>Se algo não estiver correto por favor contactar {escape(REPLY_TO)}.</p>
    <p>Com os melhores cumprimentos,<br><strong>Inês Bandarra</strong></p>
    </div>
    """
    _send_client(booking, f"Consulta Atualizada — {booking.reference}", html, ics=ics)


def _action_url(booking, action):
    token = auth.sign_booking_action(booking.reference, action)
    return f"{SITE_URL}/api/bookings/action?token={token}"


def _nutritionist_action_block(booking):
    """Two signed action buttons (Confirmar / Solicitar Alteração). Each link opens a
    confirmation page that performs the action via POST, so email-client link
    prefetching cannot trigger it accidentally."""
    confirm_url = _action_url(booking, "confirm")
    revise_url = _action_url(booking, "revise")
    return f"""
    <div style="background:white;border-radius:8px;padding:20px;margin:16px 0;text-align:center;">
      <p style="color:#7A5050;font-size:0.9rem;margin:0 0 16px;">Responder a este pedido:</p>
      <table role="presentation" cellpadding="0" cellspacing="0" style="margin:0 auto;">
        <tr>
          <td style="padding:0 8px;">
            <a href="{confirm_url}"
               style="display:inline-block;background:#5A8A5A;color:white;text-decoration:none;
                      font-weight:600;padding:12px 28px;border-radius:8px;font-size:0.95rem;">Confirmar</a>
          </td>
          <td style="padding:0 8px;">
            <a href="{revise_url}"
               style="display:inline-block;background:#B94448;color:white;text-decoration:none;
                      font-weight:600;padding:12px 28px;border-radius:8px;font-size:0.95rem;">Solicitar Alteração</a>
          </td>
        </tr>
      </table>
      <p style="color:#7A5050;font-size:0.78rem;margin:16px 0 0;">
        Ao confirmar, o cliente recebe um email de confirmação. Ao solicitar alteração,
        o cliente é informado de que irá entrar em contacto para remarcar.</p>
    </div>
    """


def _nutritionist_payment_note(booking):
    method = escape(booking.payment_method_type or "")
    if booking.payment_status == "authorized":
        text = (f"<strong>Pagamento cativo</strong> ({method}), cobrado ao confirmar. "
                f"Confirme até <strong>{_fmt_deadline(booking.capture_before)}</strong>; "
                "depois disso a marcação é cancelada automaticamente.")
    elif booking.payment_status == "paid":
        text = (f"<strong>Pago</strong> ({method}). Confirme até "
                f"<strong>{_fmt_deadline(booking.capture_before)}</strong>; depois disso a marcação "
                "é cancelada e o cliente reembolsado automaticamente.")
    else:
        return ""
    return _note(text)


def send_nutritionist_new_booking(booking):
    # Not the text itself: it can hold health data (RGPD art. 9) and email leaves the EEA.
    ctx = "<tr><td style='padding:5px 0;color:#7A5050;font-size:0.85rem;'>Contexto</td><td style='padding:5px 0;'>Indicado pelo cliente — ver no painel de administração</td></tr>" if booking.contexto else ""
    kids = (f"<tr><td style='padding:5px 0;color:#7A5050;font-size:0.85rem;'>Criança(s)</td>"
            f"<td style='padding:5px 0;'>{escape(booking.patient_label)}</td></tr>") if booking.children else ""
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#B94448;">Nova Marcação Recebida</h2>
    {_booking_detail_block(booking)}
    <div style="background:white;border-radius:8px;padding:20px;margin:16px 0;">
      <table style="width:100%;border-collapse:collapse;">
        <tr><td style="padding:5px 0;color:#7A5050;font-size:0.85rem;width:120px;">Nome</td>
            <td style="padding:5px 0;font-weight:600;">{escape(booking.nome)}</td></tr>
        <tr><td style="padding:5px 0;color:#7A5050;font-size:0.85rem;">Idade</td>
            <td style="padding:5px 0;">{_fmt_idade(booking)}</td></tr>
        {kids}
        <tr><td style="padding:5px 0;color:#7A5050;font-size:0.85rem;">Email</td>
            <td style="padding:5px 0;">{escape(booking.email)}</td></tr>
        <tr><td style="padding:5px 0;color:#7A5050;font-size:0.85rem;">Contacto</td>
            <td style="padding:5px 0;">{escape(booking.contacto)}</td></tr>
        {ctx}
      </table>
    </div>
    {_nutritionist_payment_note(booking)}
    {_nutritionist_action_block(booking)}
    </div>
    """
    _send(NUTRITIONIST_EMAIL, f"Nova Marcação — {booking.reference} — {booking.nome}", html, reply_to=booking.email)
    push_service.notify_admin("Nova marcação", booking)


def _refund_text(booking, refunded):
    if refunded:
        return (f"Foi emitido um reembolso de <strong>{float(refunded):.2f}€</strong> para o meio de "
                "pagamento utilizado, que costuma ficar disponível em 5 a 10 dias úteis.")
    if booking.payment_status == "released":
        return "A cativação do pagamento foi anulada; não foi cobrado qualquer valor."
    if booking.payment_status == "paid":
        return "Não há lugar a reembolso. Para qualquer questão, contacte-nos."
    return ""


def send_booking_cancelled_client(booking, refunded=0):
    refund = _refund_text(booking, refunded)
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#2C1A1A;">Consulta Cancelada</h2>
    <p>Olá <strong>{escape(booking.nome)}</strong>,</p>
    <p>A sua consulta <strong style="color:#B94448;">{escape(booking.reference)}</strong> foi cancelada com sucesso.</p>
    {_note(refund) if refund else ""}
    <p>Para marcar uma nova consulta, visite
       <a href="{SITE_URL}/marcar-consulta" style="color:#B94448;">{SITE_URL}/marcar-consulta</a>.</p>
    <p>Com os melhores cumprimentos,<br><strong>Inês Bandarra</strong></p>
    </div>
    """
    _send_client(booking, f"Consulta Cancelada — {booking.reference}", html)


def send_payment_expired_client(booking, refunded):
    """The nutritionist did not confirm before the payment deadline."""
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#2C1A1A;">Marcação Não Confirmada</h2>
    <p>Olá <strong>{escape(booking.nome)}</strong>,</p>
    <p>Lamentamos, mas não foi possível confirmar a tempo o seu pedido de consulta
       <strong style="color:#B94448;">{escape(booking.reference)}</strong>, pelo que foi cancelado.</p>
    {_note(_refund_text(booking, refunded))}
    <p>Para marcar uma nova consulta, visite
       <a href="{SITE_URL}/marcar-consulta" style="color:#B94448;">{SITE_URL}/marcar-consulta</a>
       ou contacte {escape(REPLY_TO)}.</p>
    <p>Com os melhores cumprimentos,<br><strong>Inês Bandarra</strong></p>
    </div>
    """
    _send_client(booking, f"Marcação Não Confirmada — {booking.reference}", html)


def send_refund_client(booking, refunded):
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#2C1A1A;">Reembolso Emitido</h2>
    <p>Olá <strong>{escape(booking.nome)}</strong>,</p>
    <p>Relativamente à consulta <strong style="color:#B94448;">{escape(booking.reference)}</strong>:</p>
    {_note(_refund_text(booking, refunded))}
    <p>Se houver alguma questão por favor contactar {escape(REPLY_TO)}.</p>
    <p>Com os melhores cumprimentos,<br><strong>Inês Bandarra</strong></p>
    </div>
    """
    _send_client(booking, f"Reembolso — {booking.reference}", html)


def send_nutritionist_cancellation(booking):
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#B94448;">Cancelamento de Consulta</h2>
    <p>A seguinte consulta foi cancelada pelo cliente:</p>
    {_booking_detail_block(booking)}
    {_note(f"<strong>Pagamento:</strong> {escape(booking.payment_status)}; reembolsado "
           f"{float(booking.amount_refunded or 0):.2f}€. Se emitiu fatura-recibo, emita a nota de crédito correspondente.")
     if booking.payment_status else ""}
    <p><strong>Nome:</strong> {escape(booking.nome)} &nbsp;|&nbsp; <strong>Email:</strong> {escape(booking.email)} &nbsp;|&nbsp; <strong>Contacto:</strong> {escape(booking.contacto)}</p>
    </div>
    """
    _send(NUTRITIONIST_EMAIL, f"Cancelamento — {booking.reference} — {booking.nome}", html, reply_to=booking.email)
    push_service.notify_admin("Consulta cancelada pelo cliente", booking)


def send_contact_message(name, email, phone, subject, message):
    phone_row = f"<tr><td style='padding:5px 0;color:#7A5050;font-size:0.85rem;width:100px;'>Telefone</td><td style='padding:5px 0;'>{escape(phone)}</td></tr>" if phone else ""
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#B94448;">Nova Mensagem de Contacto</h2>
    <div style="background:white;border-radius:8px;padding:20px;margin:16px 0;border-left:4px solid #B94448;">
      <table style="width:100%;border-collapse:collapse;">
        <tr><td style="padding:5px 0;color:#7A5050;font-size:0.85rem;width:100px;">Nome</td>
            <td style="padding:5px 0;font-weight:600;">{escape(name)}</td></tr>
        <tr><td style="padding:5px 0;color:#7A5050;font-size:0.85rem;">Email</td>
            <td style="padding:5px 0;">{escape(email)}</td></tr>
        {phone_row}
        <tr><td style="padding:5px 0;color:#7A5050;font-size:0.85rem;">Assunto</td>
            <td style="padding:5px 0;">{escape(subject)}</td></tr>
      </table>
    </div>
    <div style="background:white;border-radius:8px;padding:20px;margin:16px 0;">
      <p style="color:#7A5050;font-size:0.85rem;margin-bottom:8px;">Mensagem:</p>
      <p style="white-space:pre-wrap;line-height:1.6;">{escape(message)}</p>
    </div>
    <p style="color:#7A5050;font-size:0.85rem;">Para responder, escreva diretamente para <a href="mailto:{escape(email)}" style="color:#B94448;">{escape(email)}</a>.</p>
    </div>
    """
    _send(NUTRITIONIST_EMAIL, f"Contacto — {name} — {subject}", html, reply_to=email)


def send_nutritionist_edit_request(booking, edit_message):
    html = _base_style() + f"""
    <h2 style="font-family:Georgia,serif;font-weight:400;color:#B94448;">Pedido de Alteração</h2>
    <p>O cliente com a referência <strong>{escape(booking.reference)}</strong> solicitou uma alteração à sua consulta.</p>
    {_booking_detail_block(booking)}
    <div style="background:white;border-radius:8px;padding:20px;margin:16px 0;border-left:4px solid #F1BEBF;">
      <p style="color:#7A5050;font-size:0.85rem;margin-bottom:8px;">Mensagem do cliente:</p>
      <p style="font-style:italic;">{escape(edit_message)}</p>
    </div>
    <p><strong>Contacto:</strong> {escape(booking.email)} / {escape(booking.contacto)}</p>
    <p>Por favor entre em contacto com o cliente para confirmar a alteração.</p>
    </div>
    """
    _send(NUTRITIONIST_EMAIL, f"Pedido de Alteração — {booking.reference} — {booking.nome}", html, reply_to=booking.email)
    push_service.notify_admin("Pedido de alteração", booking)
