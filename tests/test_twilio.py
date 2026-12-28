"""Tests for real Twilio calling, TwiML XML generation, webhooks, allowlist safety, and HMAC signatures."""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app.api import (
    TwilioCallRequest,
    api_twilio_call_visit,
    twilio_details_webhook,
    twilio_dtmf_webhook,
    twilio_no_answer_webhook,
    twilio_status_webhook,
    twilio_voice_webhook,
)
from app.telephony.twilio_client import (
    TwilioConfig,
    compute_twilio_signature,
    place_outbound_twilio_call,
    verify_twilio_signature,
)


class _DummyURL:
    def __init__(self, path: str, query: str = "") -> None:
        self.path = path
        self.query = query


class _DummyRequest:
    def __init__(self, form_data: dict[str, str], path: str = "/", query: str = "", headers: dict[str, str] | None = None) -> None:
        self._form = form_data
        self.url = _DummyURL(path=path, query=query)
        self.headers = headers or {}

    async def form(self) -> dict[str, str]:
        return self._form


class TwilioTelephonyTests(unittest.TestCase):
    def test_twilio_signature_verification(self) -> None:
        url = "https://example.ngrok-free.app/webhooks/twilio/dtmf?visit_id=V01"
        params = {"CallSid": "CA123", "Digits": "1"}
        token = "secret_auth_token_123"
        sig = compute_twilio_signature(url, params, token)
        self.assertTrue(verify_twilio_signature(url, params, sig, token))
        self.assertFalse(verify_twilio_signature(url, params, "bad_sig", token))

    def test_allowlist_consent_guard(self) -> None:
        cfg = TwilioConfig(
            account_sid="AC123",
            auth_token="tok",
            from_number="+15005550006",
            public_base_url="https://demo.ngrok-free.app",
            allowed_numbers=("+919999988888",),
            validate_signature=False,
        )
        with self.assertRaises(PermissionError):
            place_outbound_twilio_call(to_number="+919820100001", visit_id="V01", config=cfg)

    def test_twilio_voice_dtmf_details_and_no_answer_webhooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_patch = {
                "AGENT_MODE": "local",
                "SQLITE_PATH": str(Path(tmp) / "twilio_test.db"),
                "LOCAL_DOC_DIR": str(Path(tmp) / "docs"),
                "TWILIO_VALIDATE_SIGNATURE": "false",
            }
            with patch.dict(os.environ, env_patch):
                # 1. /webhooks/twilio/voice returns valid Gather TwiML with 1/2/3 prompt
                voice_resp = asyncio.run(
                    twilio_voice_webhook(_DummyRequest({"CallSid": "CA_VOICE_1"}), visit_id="V02")  # type: ignore[arg-type]
                )
                xml_voice = voice_resp.body.decode("utf-8")
                root = ET.fromstring(xml_voice)
                say_text = "".join(root.itertext())
                self.assertIn("<Gather", xml_voice)
                self.assertIn("Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule.", say_text)

                # 2. Customer presses 1 -> returns Hindi/English Detail Gather TwiML
                dtmf_resp = asyncio.run(
                    twilio_dtmf_webhook(
                        _DummyRequest({"CallSid": "CA_HINDI_1", "Digits": "1"}),  # type: ignore[arg-type]
                        visit_id="V02",
                    )
                )
                xml_dtmf = dtmf_resp.body.decode("utf-8")
                self.assertIn("/webhooks/twilio/details?visit_id=V02", xml_dtmf)

                # 3. Customer speaks Hindi detail -> confirmed and saved
                details_resp = asyncio.run(
                    twilio_details_webhook(
                        _DummyRequest(  # type: ignore[arg-type]
                            {
                                "CallSid": "CA_HINDI_1",
                                "SpeechResult": "मेरी वाशिंग मशीन स्पिन नहीं कर रही है, शिव मंदिर के पास, सुबह 9 से 11 बजे।",
                            }
                        ),
                        visit_id="V02",
                    )
                )
                xml_details = details_resp.body.decode("utf-8")
                ET.fromstring(xml_details)
                self.assertIn("09:00-11:00", xml_details)
                self.assertIn("Washing machine spin cycle not working", xml_details)

                # 4. Customer presses 7 -> reprompts once, second wrong key escalates to human
                bad1 = asyncio.run(
                    twilio_dtmf_webhook(
                        _DummyRequest({"CallSid": "CA_WRONG_1", "Digits": "7"}),  # type: ignore[arg-type]
                        visit_id="V06",
                    )
                )
                self.assertIn("<Gather", bad1.body.decode("utf-8"))
                bad2 = asyncio.run(
                    twilio_dtmf_webhook(
                        _DummyRequest({"CallSid": "CA_WRONG_1", "Digits": "7"}),  # type: ignore[arg-type]
                        visit_id="V06",
                    )
                )
                self.assertIn("human coordinator", bad2.body.decode("utf-8"))

                # 5. Customer reports burning smell -> urgent safety warning spoken back
                asyncio.run(
                    twilio_dtmf_webhook(
                        _DummyRequest({"CallSid": "CA_BURN_1", "Digits": "1"}),  # type: ignore[arg-type]
                        visit_id="V09",
                    )
                )
                burn_resp = asyncio.run(
                    twilio_details_webhook(
                        _DummyRequest(  # type: ignore[arg-type]
                            {
                                "CallSid": "CA_BURN_1",
                                "SpeechResult": "There is a burning smell coming from the microwave",
                            }
                        ),
                        visit_id="V09",
                    )
                )
                self.assertIn("URGENT SAFETY HAZARD", burn_resp.body.decode("utf-8"))

                # 6. No answer status webhook records no_answer
                na_resp = asyncio.run(
                    twilio_no_answer_webhook(
                        _DummyRequest({"CallSid": "CA_NA_1"}),  # type: ignore[arg-type]
                        visit_id="V05",
                    )
                )
                self.assertIn("<Hangup/>", na_resp.body.decode("utf-8"))

                status_ack = asyncio.run(
                    twilio_status_webhook(
                        _DummyRequest({"CallSid": "CA_NA_2", "CallStatus": "no-answer"}),  # type: ignore[arg-type]
                        visit_id="V04",
                    )
                )
                self.assertTrue(status_ack["ok"])

                # 7. Calling unconfigured/non-allowlisted endpoint fails cleanly with 400/403
                with self.assertRaises(HTTPException):
                    api_twilio_call_visit(TwilioCallRequest(visit_id="V01", to_phone="+919820100001"))


if __name__ == "__main__":
    unittest.main()
