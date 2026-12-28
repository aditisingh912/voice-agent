"""Twilio REST outbound call launcher, TwiML XML builders, and X-Twilio-Signature verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from html import escape
from typing import Any

try:
    from twilio.rest import Client as TwilioRestClient

    TWILIO_SDK_AVAILABLE = True
except ImportError:
    TWILIO_SDK_AVAILABLE = False


@dataclass(frozen=True)
class TwilioConfig:
    account_sid: str
    auth_token: str
    from_number: str
    public_base_url: str
    allowed_numbers: tuple[str, ...]
    validate_signature: bool

    @classmethod
    def from_env(cls) -> "TwilioConfig":
        raw_allow = os.getenv("TWILIO_ALLOWED_NUMBERS", "")
        allowed = tuple(n.strip() for n in raw_allow.split(",") if n.strip())
        return cls(
            account_sid=os.getenv("TWILIO_ACCOUNT_SID", "").strip(),
            auth_token=os.getenv("TWILIO_AUTH_TOKEN", "").strip(),
            from_number=os.getenv("TWILIO_FROM_NUMBER", "").strip(),
            public_base_url=os.getenv("PUBLIC_WEBHOOK_BASE_URL", "http://localhost:8000").rstrip("/"),
            allowed_numbers=allowed,
            validate_signature=os.getenv("TWILIO_VALIDATE_SIGNATURE", "false").lower() == "true",
        )

    def is_configured(self) -> bool:
        return bool(self.account_sid and self.auth_token and self.from_number)

    def is_number_allowed(self, phone: str) -> bool:
        """Safety check ensuring outbound calls only reach your own or consented numbers."""
        if not self.allowed_numbers:
            return False
        normalized = phone.strip().replace(" ", "").replace("-", "")
        allowed_norm = {n.replace(" ", "").replace("-", "") for n in self.allowed_numbers}
        return normalized in allowed_norm


def compute_twilio_signature(url: str, params: dict[str, str], auth_token: str) -> str:
    """Compute Twilio X-Twilio-Signature (HMAC-SHA1 base64 over URL + sorted POST params)."""
    data = url + "".join(f"{k}{params[k]}" for k in sorted(params.keys()))
    digest = hmac.new(auth_token.encode("utf-8"), data.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("utf-8")


def verify_twilio_signature(
    url: str,
    params: dict[str, str],
    signature_header: str | None,
    auth_token: str,
) -> bool:
    if not signature_header or not auth_token:
        return False
    expected = compute_twilio_signature(url, params, auth_token)
    return hmac.compare_digest(expected, signature_header.strip())


def build_ivr_twiml(
    visit_id: str,
    customer_name: str,
    appliance_type: str,
    slot_code: str,
    retry_prompt: str | None = None,
) -> str:
    """Build TwiML asking customer to press 1 (confirm), 2 (cancel), or 3 (reschedule)."""
    action_url = escape(f"/webhooks/twilio/dtmf?visit_id={urllib.parse.quote(visit_id)}")
    no_answer_url = escape(f"/webhooks/twilio/no-answer?visit_id={urllib.parse.quote(visit_id)}")
    prompt = retry_prompt or (
        f"Namaste {customer_name}. Calling from SevaFix Home Appliance Care regarding tomorrow's "
        f"{appliance_type} visit between {slot_code}. "
        "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        f'  <Gather input="dtmf speech" numDigits="1" timeout="8" speechTimeout="auto" '
        f'language="en-IN" hints="do not call, cancel, confirm, reschedule" '
        f'action="{action_url}" method="POST">\n'
        f'    <Say voice="Polly.Aditi" language="en-IN">{escape(prompt)}</Say>\n'
        "  </Gather>\n"
        f'  <Redirect method="POST">{no_answer_url}</Redirect>\n'
        "</Response>"
    )


def build_detail_gather_twiml(visit_id: str, prompt_text: str) -> str:
    """Build TwiML gathering free-form Hindi or English speech for Detail Agent."""
    action_url = escape(f"/webhooks/twilio/details?visit_id={urllib.parse.quote(visit_id)}")
    fallback_url = escape(f"/webhooks/twilio/no-answer?visit_id={urllib.parse.quote(visit_id)}&stage=details")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        f'  <Gather input="speech" timeout="7" speechTimeout="auto" language="en-IN" '
        f'action="{action_url}" method="POST">\n'
        f'    <Say voice="Polly.Aditi" language="en-IN">{escape(prompt_text)}</Say>\n'
        "  </Gather>\n"
        f'  <Redirect method="POST">{fallback_url}</Redirect>\n'
        "</Response>"
    )


def build_final_say_twiml(message_text: str) -> str:
    """Build terminal TwiML speaking the agent decision / safety warning and hanging up."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        f'  <Say voice="Polly.Aditi" language="en-IN">{escape(message_text)}</Say>\n'
        "  <Hangup/>\n"
        "</Response>"
    )


def place_outbound_twilio_call(
    to_number: str,
    visit_id: str,
    config: TwilioConfig | None = None,
) -> dict[str, Any]:
    """Trigger a real outbound voice call via Twilio REST API (SDK or stdlib HTTPS fallback)."""
    cfg = config or TwilioConfig.from_env()
    if not cfg.is_configured():
        raise ValueError(
            "Twilio credentials missing. Set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, and TWILIO_FROM_NUMBER."
        )
    if not cfg.is_number_allowed(to_number):
        raise PermissionError(
            f"Dialing {to_number} blocked by consent safety allowlist. Add approved numbers to TWILIO_ALLOWED_NUMBERS."
        )

    voice_url = f"{cfg.public_base_url}/webhooks/twilio/voice?visit_id={urllib.parse.quote(visit_id)}"
    status_url = f"{cfg.public_base_url}/webhooks/twilio/status?visit_id={urllib.parse.quote(visit_id)}"

    if TWILIO_SDK_AVAILABLE:
        client = TwilioRestClient(cfg.account_sid, cfg.auth_token)
        call = client.calls.create(
            to=to_number,
            from_=cfg.from_number,
            url=voice_url,
            method="POST",
            status_callback=status_url,
            status_callback_event=["initiated", "ringing", "answered", "completed"],
            status_callback_method="POST",
            timeout=25,
        )
        return {
            "sid": call.sid,
            "status": call.status,
            "to": to_number,
            "from": cfg.from_number,
            "visit_id": visit_id,
            "voice_url": voice_url,
        }

    # Zero-dependency HTTPS fallback using Twilio REST v2010-04-01
    endpoint = f"https://api.twilio.com/2010-04-01/Accounts/{cfg.account_sid}/Calls.json"
    body = urllib.parse.urlencode(
        [
            ("To", to_number),
            ("From", cfg.from_number),
            ("Url", voice_url),
            ("Method", "POST"),
            ("StatusCallback", status_url),
            ("StatusCallbackMethod", "POST"),
            ("StatusCallbackEvent", "completed"),
            ("Timeout", "25"),
        ]
    ).encode("utf-8")
    creds = base64.b64encode(f"{cfg.account_sid}:{cfg.auth_token}".encode("utf-8")).decode("ascii")
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Authorization": f"Basic {creds}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            return {
                "sid": payload.get("sid"),
                "status": payload.get("status"),
                "to": to_number,
                "from": cfg.from_number,
                "visit_id": visit_id,
                "voice_url": voice_url,
            }
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Twilio API error {exc.code}: {err_text}") from exc
