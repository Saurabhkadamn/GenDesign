"""Tells the administrator about errors: a list in Settings, and an email when an email service is connected."""
import logging
import os

import httpx

from . import db
from .brand import PRODUCT

log = logging.getLogger("forma.alerts")


async def report(place: str, kind: str):
    """Never raises, and never carries private content: only where it happened and the type of the error."""
    try:
        first = await db.rpc("note_error", {"p_place": place, "p_kind": kind})
    except Exception:
        log.error("alert_not_saved", extra={"place": place, "kind": kind})
        return  # without the database there is no count of sent emails, so none is sent
    key, to, sender = (os.getenv(name) for name in ("RESEND_API_KEY", "FORMA_ALERT_EMAIL", "FORMA_EMAIL_FROM"))
    if not (first and key and to and sender):
        return
    text = f"{place}: {kind}\n\nThe same error is reported at most once an hour. The list is in Settings, and details are in the server log."
    try:
        answer = await db.client().post("https://api.resend.com/emails", headers={"Authorization": f"Bearer {key}"},
                                        json={"from": sender, "to": [to], "subject": f"{PRODUCT}: something went wrong", "text": text})
        if not answer.is_success:
            log.error("alert_not_sent", extra={"status": answer.status_code})
    except httpx.HTTPError:
        log.error("alert_not_sent")
