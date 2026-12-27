"""Web Push to the admin's installed app. Payloads carry no names or health
details: they show on a lock screen. Without VAPID keys this does nothing."""
import json
import logging
import os

from pywebpush import WebPushException, webpush

from models import PushSubscription, db

logger = logging.getLogger("ibnutricao.push")

VAPID_PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY", "")
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY", "")
VAPID_SUBJECT = os.environ.get("VAPID_SUBJECT", "mailto:inesbandarranutricao@gmail.com")

_WEEKDAYS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
_MONTHS = ["", "jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]


def enabled():
    return bool(VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY)


def when(booking):
    d = booking.slot_date
    return f"{_WEEKDAYS[d.weekday()]} {d.day} {_MONTHS[d.month]} · {booking.slot_time.strftime('%H:%M')}"


def notify_admin(title, booking):
    """Push `title` for `booking` to every subscribed browser; never raises."""
    if not enabled():
        return
    payload = json.dumps({"title": title, "body": when(booking), "tag": booking.reference,
                          "url": f"/admin?ref={booking.reference}"})
    gone = []
    for sub in PushSubscription.query.all():
        try:
            webpush({"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}}, payload,
                    vapid_private_key=VAPID_PRIVATE_KEY, vapid_claims={"sub": VAPID_SUBJECT},
                    timeout=10, ttl=86400)
        except WebPushException as e:
            # 404/410: the browser dropped the subscription (app removed, permission revoked).
            if e.response is not None and e.response.status_code in (404, 410):
                gone.append(sub)
            else:
                logger.warning("Push failed: %s", e)
        except Exception as e:
            logger.warning("Push failed: %s", e)
    if gone:
        for sub in gone:
            db.session.delete(sub)
        db.session.commit()
