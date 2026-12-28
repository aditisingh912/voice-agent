"""Comprehensive automated tests for Voice AI Agent flow, 8 cases, RAG, DB constraints, JSONL, and API."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from app.api import (
    SimulateCallRequest,
    api_run_campaign,
    api_run_test_cases,
    api_simulate_call,
    api_test_double_booking,
    bootstrap,
    index,
    integration_page,
)
from app.config import PROJECT_ROOT, Settings
from app.llm.extractor import extract_details_deterministic
from app.models.schemas import ExtractedVisitDetails
from app.rag.knowledge_base import answer_faq_question
from app.runtime import run_10_customer_campaign, run_all_8_test_cases


def _tmp_settings(tmpdir: str) -> Settings:
    base = Settings.from_env()
    return Settings(
        agent_mode="local",
        google_api_key="",
        gemini_model=base.gemini_model,
        langchain_tracing_v2=False,
        langchain_api_key="",
        langchain_project=base.langchain_project,
        langchain_endpoint=base.langchain_endpoint,
        postgres_dsn=base.postgres_dsn,
        mongo_uri=base.mongo_uri,
        mongo_db=base.mongo_db,
        sqlite_path=Path(tmpdir) / "test_ops.db",
        local_doc_dir=Path(tmpdir) / "mongo_docs",
        default_visit_date="2026-12-29",
    )


class VoiceAgentTestSuite(unittest.TestCase):
    def test_all_8_required_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _tmp_settings(tmp)
            cases = {c["case_number"]: c for c in run_all_8_test_cases(settings, force_local=True)}
            self.assertEqual(len(cases), 8)

            # Case 1: Presses 7 -> wrong_key saved, escalated to human
            c1 = cases[1]
            self.assertEqual(c1["call_status"], "wrong_key")
            self.assertTrue(c1["escalate_to_human"])
            self.assertEqual(c1["db_call_responses"][0]["dtmf_key"], "7")

            # Case 2: Does not answer -> no_answer saved, escalated for callback
            c2 = cases[2]
            self.assertEqual(c2["call_status"], "no_answer")
            self.assertTrue(c2["escalate_to_human"])
            self.assertIsNone(c2["db_call_responses"][0]["dtmf_key"])

            # Case 3: Presses 1, then "Actually, I will not be home" -> slot freed + waitlist filled
            c3 = cases[3]
            self.assertEqual(c3["call_status"], "confirmed")
            self.assertTrue(c3["decision"]["slot_freed"])
            self.assertEqual(c3["decision"]["decision_action"], "freed_slot_cancelled")
            self.assertTrue(len(c3["waitlist_backfill"]) >= 1)

            # Case 4: "Come sometime after lunch, maybe" -> vague slot -> human handoff
            c4 = cases[4]
            self.assertTrue(c4["extracted_details"]["needs_clarification"])
            self.assertIsNone(c4["extracted_details"]["preferred_time_slot"])
            self.assertTrue(c4["escalate_to_human"])

            # Case 5: Asks for 09:00-11:00 (already 3/3 full) -> blocks double-booking, escalates
            c5 = cases[5]
            self.assertTrue(c5["escalate_to_human"])
            self.assertIn("full", c5["decision"]["one_line_reason"].lower())

            # Case 6: Burning smell -> urgent safety advice + urgent_safety escalation
            c6 = cases[6]
            self.assertEqual(c6["extracted_details"]["urgency"], "emergency")
            self.assertTrue(c6["escalate_to_human"])
            self.assertEqual(c6["decision"]["human_priority"], "urgent_safety")
            self.assertIn("SAFETY", c6["final_customer_message"].upper())

            # Case 7: "How much will the repair cost?" -> RAG unknown -> human handoff
            c7 = cases[7]
            self.assertIn("rag_faq_agent", c7["agent_sequence"])
            self.assertFalse(c7["rag_result"]["answered"])
            self.assertTrue(c7["escalate_to_human"])

            # Case 8: "Do not call me again" -> DND opt-out, slot freed, no human outbound call
            c8 = cases[8]
            self.assertEqual(c8["call_status"], "dnd_opt_out")
            self.assertTrue(c8["decision"]["slot_freed"])
            self.assertFalse(c8["escalate_to_human"])

    def test_10_customer_campaign_and_no_double_booking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _tmp_settings(tmp)
            res = run_10_customer_campaign(settings, force_local=True)

            self.assertEqual(len(res["visit_runs"]), 10)
            self.assertTrue(res["double_booking_blocked"])
            self.assertEqual(len(res["waitlist_assignments"]), 4)

            # Verify zero technician+slot collisions in final_schedule
            seen_slots: set[tuple[str, str]] = set()
            for row in res["final_schedule"]:
                pair = (row["technician_id"], row["slot_code"])
                self.assertNotIn(pair, seen_slots, f"Duplicate tech slot found: {pair}")
                seen_slots.add(pair)

            # Verify call_responses captured all 10 visits (plus DND detail log)
            recorded_visits = {r["visit_id"] for r in res["call_responses"]}
            self.assertEqual(len(recorded_visits), 10)
            statuses = {r["call_status"] for r in res["call_responses"]}
            self.assertIn("no_answer", statuses)
            self.assertIn("wrong_key", statuses)
            self.assertIn("dnd_opt_out", statuses)

            # Verify MongoDB human handoff query excludes DND and includes burning smell / wrong_key / no_answer / full slot
            handoff_visits = {d["visit_id"] for d in res["human_handoff_cases"]}
            self.assertIn("V05", handoff_visits)
            self.assertIn("V06", handoff_visits)
            self.assertIn("V08", handoff_visits)
            self.assertIn("V09", handoff_visits)
            self.assertNotIn("V10", handoff_visits)

    def test_multilingual_hindi_and_hinglish_extraction(self) -> None:
        hi = extract_details_deterministic(
            utterance="मेरी वाशिंग मशीन स्पिन नहीं कर रही है, शिव मंदिर के पास घर है, सुबह 9 से 11 बजे आ जाइए।",
            appliance_type="Washing Machine",
            current_slot="09:00-11:00",
        )
        self.assertEqual(hi.language_detected, "hi")
        self.assertEqual(hi.preferred_time_slot, "09:00-11:00")
        self.assertIn("शिव मंदिर", hi.address_landmark or "")

        hinglish = extract_details_deterministic(
            utterance="Fridge thanda nahi ho raha hai, Big Bazaar ke samne, sham 4 se 6 baje kar dijiye.",
            appliance_type="Refrigerator",
            current_slot="14:00-16:00",
            call_status="reschedule_requested",
        )
        self.assertEqual(hinglish.language_detected, "hinglish")
        self.assertEqual(hinglish.preferred_time_slot, "16:00-18:00")
        self.assertEqual(hinglish.intent, "reschedule")

    def test_rag_known_vs_unknown_pricing(self) -> None:
        known = answer_faq_question("What is the inspection fee?")
        self.assertTrue(known.answered)
        self.assertFalse(known.requires_human_handoff)
        self.assertIn("299", known.answer_text)

        unknown = answer_faq_question("How much will the repair cost?")
        self.assertFalse(unknown.answered)
        self.assertTrue(unknown.requires_human_handoff)

        unrelated = answer_faq_question("Do you fix automobile gearboxes?")
        self.assertFalse(unrelated.answered)
        self.assertTrue(unrelated.requires_human_handoff)

    def test_10_jsonl_training_samples_valid(self) -> None:
        jsonl_path = PROJECT_ROOT / "training_data" / "hindi_english_extraction.jsonl"
        lines = [line for line in jsonl_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), 10)
        for idx, line in enumerate(lines, start=1):
            obj = json.loads(line)
            msgs = obj["messages"]
            self.assertEqual([m["role"] for m in msgs], ["system", "user", "assistant"], f"Bad roles on line {idx}")
            parsed_target = json.loads(msgs[2]["content"])
            ExtractedVisitDetails.model_validate(parsed_target)

    def test_fastapi_endpoints(self) -> None:
        self.assertTrue(Path(index().path).exists())
        self.assertTrue(Path(integration_page().path).exists())
        boot = bootstrap()
        self.assertEqual(len(boot["initial_visits"]), 10)
        camp = api_run_campaign()
        self.assertTrue(camp["double_booking_blocked"])
        cases = api_run_test_cases()
        self.assertEqual(len(cases["cases"]), 8)
        sim = api_simulate_call(
            SimulateCallRequest(
                visit_id="V02",
                dtmf_input="1",
                customer_utterance="मेरी वाशिंग मशीन स्पिन नहीं कर रही है, शिव मंदिर के पास, सुबह 9 से 11 बजे।",
                reset_before_call=True,
            )
        )
        self.assertEqual(sim["final_state"]["call_status"], "confirmed")
        dbl = api_test_double_booking()
        self.assertFalse(dbl["double_booking_allowed"])


if __name__ == "__main__":
    unittest.main()
