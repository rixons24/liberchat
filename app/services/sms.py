"""
Text message delivery. Swapping provider means changing this file only.
"""

import asyncio
import logging

from app.config import settings

log = logging.getLogger("liberchat.sms")


class SmsError(Exception):
    """The provider refused or could not take the message."""


def is_configured() -> bool:
    return bool(settings.twilio_account_sid and settings.twilio_auth_token and settings.twilio_phone_number)


def _send_with_twilio(to: str, body: str) -> None:
    from twilio.rest import Client

    client = Client(settings.twilio_account_sid, settings.twilio_auth_token)
    client.messages.create(to=to, from_=settings.twilio_phone_number, body=body)


async def send(to: str, body: str) -> None:
    if not is_configured():
        # flush so it shows up in the host's log viewer straight away
        print(f"[TEST MODE - no SMS provider] To number ending {to[-4:]}: {body}", flush=True)
        return
    try:
        # The Twilio client blocks, so keep it off the event loop.
        await asyncio.to_thread(_send_with_twilio, to, body)
    except Exception as exc:
        log.error("SMS to number ending %s failed: %s", to[-4:], exc)
        raise SmsError("We couldn't send the text message. Please try again later.") from exc
