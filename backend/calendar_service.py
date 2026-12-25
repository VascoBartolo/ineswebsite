import logging
import os
import re
import uuid
import pytz
from datetime import datetime, date, time, timedelta

import holidays_pt

logger = logging.getLogger("ibnutricao.calendar")

TIMEZONE = "Atlantic/Azores"
CALENDAR_ID = os.environ.get("GOOGLE_CALENDAR_ID", "primary")
# Google rate-limits quick successive writes to one event; the client waits and retries.
WRITE_RETRIES = 3
CREDENTIALS_FILE = os.environ.get("GOOGLE_CREDENTIALS_FILE", "/app/credentials.json")

# Working windows per weekday (Mon=0 … Sun=6). A day may have several windows;
# Saturday runs mornings plus a short afternoon block.
WORK_WINDOWS = {
    0: [(time(16, 30), time(20, 30))],
    1: [(time(16, 30), time(20, 30))],
    2: [(time(16, 30), time(20, 30))],
    3: [(time(16, 30), time(20, 30))],
    4: [(time(16, 30), time(20, 30))],
    5: [(time(9, 0), time(12, 0)), (time(13, 0), time(14, 30))],
    6: [],
}
SLOT_INTERVAL_MINUTES = 15
# No client booking starts after this, whatever its duration.
LATEST_START = time(19, 0)
TRAVEL_BUFFER = timedelta(minutes=30)


def now_azores():
    """Wall-clock time at the practice, naive — the frame slot_date/slot_time live in."""
    return datetime.now(pytz.timezone(TIMEZONE)).replace(tzinfo=None)


def _oauth_credentials():
    """Inês's own Google login, the only way to create Meet links (a service account can't)."""
    token = os.environ.get("GOOGLE_OAUTH_REFRESH_TOKEN")
    if not token:
        return None
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        creds = Credentials(
            None,
            refresh_token=token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=os.environ.get("GOOGLE_OAUTH_CLIENT_ID"),
            client_secret=os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET"),
        )
        creds.refresh(Request())
        return creds
    except Exception as e:
        # A revoked token must not blind availability to her calendar: use the service account.
        logger.error("OAuth refresh failed, falling back to the service account: %s", e)
        return None


def _get_service():
    creds = _oauth_credentials()
    if not creds and not os.path.exists(CREDENTIALS_FILE):
        return None
    try:
        from google.oauth2.service_account import Credentials
        from googleapiclient.discovery import build

        if not creds:
            creds = Credentials.from_service_account_file(
                CREDENTIALS_FILE, scopes=["https://www.googleapis.com/auth/calendar"]
            )
        return build("calendar", "v3", credentials=creds)
    except Exception as e:
        logger.error("Failed to build service: %s", e)
        return None


def _normalize_clinic(name):
    """Lowercase, strip city in parentheses, strip whitespace."""
    name = re.sub(r'\s*\([^)]*\)', '', name or '')
    return name.strip().lower()


# Keyword lists are lowercase; _normalize_clinic output is compared against them.
# Include accent variants so the nutritionist doesn't need to be precise.
_CLINIC_KEYWORDS = [
    ('manus',            ['manus']),
    ('psicologia_bessa', ['psicologia', 'flávia', 'flavia', 'bessa']),
]


# Weekdays (Mon=0 … Sun=6) on which a specific clinic does not open, layered on
# top of the general WORK_WINDOWS. Flávia Bessa is closed on Saturdays, so no
# presencial slot is ever offered there on a Saturday even though Saturday is a
# working day for online consultations and for the other clinic.
CLINIC_CLOSED_WEEKDAYS = {
    "psicologia_bessa": {5},
}


def _resolve_clinic(name):
    """Map a clinic string to a canonical ID via keyword matching.

    Falls back to the normalized string itself if no keyword matches,
    so unknown clinics still compare equal to themselves.
    """
    normalized = _normalize_clinic(name)
    for clinic_id, keywords in _CLINIC_KEYWORDS:
        if any(kw in normalized for kw in keywords):
            return clinic_id
    return normalized


def is_clinic_closed(query_date, location):
    """True when `location` is a presencial booking at a clinic that does not open
    on this weekday.

    Only constrains the clinic actually named in the request: online consultations
    and every other clinic keep the general WORK_WINDOWS availability untouched.
    A presencial request with no clinic chosen yet is not constrained either — the
    booking flow picks the clinic before the calendar, so that case only arises
    before the choice is narrowed.
    """
    if not location:
        return False
    regime, clinic = location
    if (regime or "").lower() != "presencial" or not clinic:
        return False
    return query_date.weekday() in CLINIC_CLOSED_WEEKDAYS.get(_resolve_clinic(clinic), ())


def parse_location_from_event(event):
    """
    Reads the 'Regime:' line from a Google Calendar event description.
    Returns a (regime, clinic) tuple, or None if not found.

    Accepted formats (case-insensitive, city in () optional):
        Regime: presencial — Clínica Manus (Angra do Heroísmo)
        Regime: Presencial - Clínica Manus
        Regime: online
    """
    description = (event.get("description") or "").strip()
    for line in description.split("\n"):
        line = line.strip()
        if line.lower().startswith("regime:"):
            value = line[7:].strip()
            lower_val = value.lower()
            if "presencial" in lower_val:
                # Split on em-dash, en-dash, or plain hyphen
                parts = re.split(r'\s*[—–\-]\s*', value, maxsplit=1)
                clinic = parts[1].strip() if len(parts) > 1 else None
                return ("presencial", clinic)
            if "online" in lower_val:
                return ("online", None)
    return None  # unknown — treated conservatively (buffer applied)


def needs_buffer(loc1, loc2):
    """
    Returns True when a 30-min travel buffer is required between two adjacent
    consultations with locations loc1 and loc2 (each a (regime, clinic) tuple
    or None for unknown).
    """
    if loc1 is None or loc2 is None:
        return True  # conservative: unknown location → assume travel needed
    regime1, clinic1 = loc1
    regime2, clinic2 = loc2
    if regime1 != regime2:
        return True  # presencial ↔ online always needs buffer
    if regime1 == "online":
        return False  # both online → no travel
    # both presencial: buffer only if different clinic (keyword-resolved comparison)
    return _resolve_clinic(clinic1) != _resolve_clinic(clinic2)


def get_gcal_events_range(start_date, end_date):
    """
    Fetches Google Calendar events for [start_date, end_date] inclusive in a SINGLE
    API call and buckets them by date. The month availability view relies on this so
    it doesn't issue one request per day.

    Returns {date: [{start_dt, end_dt, location}, ...]}.
    """
    service = _get_service()
    if not service:
        return {}

    tz = pytz.timezone(TIMEZONE)
    range_start = tz.localize(datetime.combine(start_date, time(0, 0)))
    range_end = tz.localize(datetime.combine(end_date, time(23, 59, 59)))

    try:
        result = (
            service.events()
            .list(
                calendarId=CALENDAR_ID,
                timeMin=range_start.isoformat(),
                timeMax=range_end.isoformat(),
                singleEvents=True,
                orderBy="startTime",
                maxResults=2500,
            )
            .execute()
        )
    except Exception as e:
        logger.error("API error: %s", e)
        return {}

    buckets = {}
    for event in result.get("items", []):
        start_str = event["start"].get("dateTime")
        end_str = event["end"].get("dateTime")
        if not start_str or not end_str:
            continue
        try:
            start_dt = datetime.fromisoformat(start_str).astimezone(tz).replace(tzinfo=None)
            end_dt = datetime.fromisoformat(end_str).astimezone(tz).replace(tzinfo=None)
        except Exception:
            continue
        buckets.setdefault(start_dt.date(), []).append({
            "start_dt": start_dt,
            "end_dt": end_dt,
            "location": parse_location_from_event(event),
        })

    return buckets


def get_gcal_events(query_date):
    """
    Returns Google Calendar events for the given date as a list of dicts:
      {start_dt: datetime, end_dt: datetime, location: tuple|None}
    """
    return get_gcal_events_range(query_date, query_date).get(query_date, [])


def get_available_slots(query_date, duration_minutes, all_events, new_location=None):
    """
    Returns list of available 'HH:MM' slot strings.

    all_events: list of {start_dt, end_dt, location} dicts (DB + GCal combined)
    new_location: (regime, clinic) tuple for the booking being checked, or None
    """
    # Feriados close the whole day regardless of regime or clinic, exactly like
    # Sunday does via an empty WORK_WINDOWS entry.
    if holidays_pt.is_holiday(query_date):
        return []

    # A clinic closed on this weekday constrains only presencial bookings naming
    # it; online and the other clinic keep their usual availability.
    if is_clinic_closed(query_date, new_location):
        return []

    windows = WORK_WINDOWS.get(query_date.weekday(), [])
    if not windows:
        return []

    tz = pytz.timezone(TIMEZONE)
    now_local = datetime.now(tz).replace(tzinfo=None)
    min_start = now_local + timedelta(hours=24)

    candidates = []
    for win_start, win_end in windows:
        window_end = datetime.combine(query_date, win_end)
        current = datetime.combine(query_date, win_start)
        while current + timedelta(minutes=duration_minutes) <= window_end:
            if current >= min_start and current.time() <= LATEST_START:
                candidates.append(current)
            current += timedelta(minutes=SLOT_INTERVAL_MINUTES)

    available = []
    for slot_start in candidates:
        slot_end = slot_start + timedelta(minutes=duration_minutes)

        # 1. Direct overlap with any existing event
        if any(slot_start < ev["end_dt"] and slot_end > ev["start_dt"] for ev in all_events):
            continue

        # 2. Travel buffer: last event ending before this slot
        prev_events = [ev for ev in all_events if ev["end_dt"] <= slot_start]
        if prev_events:
            last_prev = max(prev_events, key=lambda e: e["end_dt"])
            if needs_buffer(last_prev["location"], new_location):
                if slot_start - last_prev["end_dt"] < TRAVEL_BUFFER:
                    continue

        # 3. Travel buffer: first event starting after this slot
        next_events = [ev for ev in all_events if ev["start_dt"] >= slot_end]
        if next_events:
            first_next = min(next_events, key=lambda e: e["start_dt"])
            if needs_buffer(new_location, first_next["location"]):
                if first_next["start_dt"] - slot_end < TRAVEL_BUFFER:
                    continue

        available.append(slot_start.strftime("%H:%M"))

    return available


def _event_body(booking, meet_link=None):
    tz = pytz.timezone(TIMEZONE)
    start_dt = tz.localize(datetime.combine(booking.slot_date, booking.slot_time))
    end_dt = start_dt + timedelta(minutes=int(booking.duration_minutes))
    regime_info = booking.regime
    if booking.local_consulta:
        regime_info = f"{booking.regime} — {booking.local_consulta}"
    return {
        "summary": f"[IB] {booking.patient_label} — {booking.tipo_consulta}",
        "description": (
            f"Referência: {booking.reference}\n"
            f"Email: {booking.email}\n"
            f"Contacto: {booking.contacto}\n"
            f"Regime: {regime_info}\n"
            f"Preço: {float(booking.price):.0f}€\n"
            f"Duração: {booking.duration_minutes} min"
            + (f"\nGoogle Meet: {meet_link}" if meet_link else "")
            # No `contexto`: it can hold health data (RGPD art. 9) and Google is a US
            # processor. The admin panel shows it by reference.
        ),
        "start": {"dateTime": start_dt.isoformat(), "timeZone": TIMEZONE},
        "end": {"dateTime": end_dt.isoformat(), "timeZone": TIMEZONE},
    }


def _attach_meet(service, event, booking):
    """Give an online consultation's event a Google Meet, with its link also in the notes."""
    if (booking.regime or "").lower() != "online":
        return
    try:
        if not event.get("hangoutLink"):
            event = service.events().patch(
                calendarId=CALENDAR_ID, eventId=event["id"], conferenceDataVersion=1,
                body={"conferenceData": {"createRequest": {
                    "requestId": uuid.uuid4().hex,
                    "conferenceSolutionKey": {"type": "hangoutsMeet"},
                }}},
            ).execute(num_retries=WRITE_RETRIES)
        link = event.get("hangoutLink")
        if link and link not in (event.get("description") or ""):
            service.events().patch(
                calendarId=CALENDAR_ID, eventId=event["id"],
                body={"description": _event_body(booking, link)["description"]},
            ).execute(num_retries=WRITE_RETRIES)
    except Exception as e:
        # The event already exists; only the Meet is missing, so don't fail the booking.
        logger.error("Meet link for %s failed: %s", booking.reference, e)


def get_meet_link(event_id):
    if not event_id:
        return None
    service = _get_service()
    if not service:
        return None
    try:
        return service.events().get(calendarId=CALENDAR_ID, eventId=event_id).execute().get("hangoutLink")
    except Exception as e:
        logger.error("Get event error: %s", e)
        return None


def create_event(booking):
    service = _get_service()
    if not service:
        return None
    try:
        result = service.events().insert(calendarId=CALENDAR_ID, body=_event_body(booking)).execute()
        _attach_meet(service, result, booking)
        return result.get("id")
    except Exception as e:
        logger.error("Create event error: %s", e)
        return None


def delete_event(event_id):
    service = _get_service()
    if not service or not event_id:
        return
    try:
        service.events().delete(calendarId=CALENDAR_ID, eventId=event_id).execute()
    except Exception as e:
        logger.error("Delete event error: %s", e)


def update_event(event_id, booking):
    """Patch an existing event to match the booking. Falls back to creating
    a new event if the old one is missing. Returns the (possibly new) event id."""
    service = _get_service()
    if not service:
        return event_id
    if not event_id:
        return create_event(booking)
    try:
        result = service.events().update(
            calendarId=CALENDAR_ID, eventId=event_id, body=_event_body(booking)
        ).execute(num_retries=WRITE_RETRIES)
        # conferenceDataVersion 0 keeps the existing Meet; this re-adds its link to the notes.
        _attach_meet(service, result, booking)
        return result.get("id")
    except Exception as e:
        logger.error("Update event error: %s; recreating.", e)
        return create_event(booking)
