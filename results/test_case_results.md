# Test Case Execution Results (8 Required Cases)

Run against initial 10-visit / 3-technician / 4-waitlist snapshot (`visit_date=2026-12-29`).

| Case | Scenario | Call Status | Path | Escalate | One-Line Decision Reason |
|---|---|---|---|---|---|
| 1 | Presses 7 (Invalid DTMF Key) | `wrong_key` | `calling_agent -> decision_agent -> human_handoff` | YES | Customer pressed invalid key '7'; holding 11:00-13:00 (Arjun Verma) pending human confirmation call. |
| 2 | Does not answer | `no_answer` | `calling_agent -> decision_agent -> human_handoff` | YES | Customer did not answer confirmation call; holding 11:00-13:00 (Priya Nair) for human callback to avoid wasted technician visit. |
| 3 | Presses 1, then says 'Actually, I will not be home' | `confirmed` | `calling_agent -> detail_agent -> decision_agent` | NO | Customer pressed 1 but stated they will not be home; cancelled visit and freed 14:00-16:00 (T1) for waiting list. |
| 4 | Says 'Come sometime after lunch, maybe' | `reschedule_requested` | `calling_agent -> detail_agent -> decision_agent -> human_handoff` | YES | Vague timing ('Come sometime after lunch, maybe'); routed to human to confirm an exact slot (open windows: 14:00-16:00, 16:00-18:00). |
| 5 | Asks for a slot that is already full (09:00-11:00 has 3/3 techs booked) | `reschedule_requested` | `calling_agent -> detail_agent -> decision_agent -> human_handoff` | YES | Requested slot 09:00-11:00 is full (3/3 booked); blocked double-booking, offered open alternatives (14:00-16:00, 16:00-18:00), and sent to human. |
| 6 | Reports a burning smell from the appliance | `confirmed` | `calling_agent -> detail_agent -> decision_agent -> human_handoff` | YES | Customer reported burning smell from Microwave; gave shutoff safety warning and escalated to human/senior dispatch (holding 16:00-18:00 with Rajesh Kumar). |
| 7 | Asks 'How much will the repair cost?' (unknown to RAG) | `confirmed` | `calling_agent -> detail_agent -> rag_faq_agent -> decision_agent -> human_handoff` | YES | Agent does not know exact repair cost from FAQ/price list; holding 09:00-11:00 (Arjun Verma) and routing to human specialist. |
| 8 | Says 'Do not call me again' | `dnd_opt_out` | `calling_agent -> decision_agent` | NO | Customer opted out (Do Not Call); flagged do_not_call=TRUE, ended contact immediately, and freed slot 16:00-18:00 (T3) for waitlist. |

## Case 1: Presses 7 (Invalid DTMF Key)
- **Visit ID**: `V06`
- **Inputs**: `dtmf=7`, `no_answer=False`, `utterance=''`
- **Graph Route**: `calling_agent -> decision_agent -> human_handoff`
- **Calling Reply**: Invalid key '7'. Please press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule. Routing to a human agent to assist you.
- **Final Message**: [HUMAN HANDOFF | PRIORITY=NORMAL] Visit V06 (Ananya Roy): Invalid DTMF key '7' pressed during confirmation prompt.
- **One-Line Reason**: Customer pressed invalid key '7'; holding 11:00-13:00 (Arjun Verma) pending human confirmation call.

## Case 2: Does not answer
- **Visit ID**: `V05`
- **Inputs**: `dtmf=None`, `no_answer=True`, `utterance=''`
- **Graph Route**: `calling_agent -> decision_agent -> human_handoff`
- **Calling Reply**: No answer from customer. Saved response as no_answer and queued retry / human callback.
- **Final Message**: [HUMAN HANDOFF | PRIORITY=NORMAL] Visit V05 (Vikram Singh): Customer did not answer confirmation call (no_answer).
- **One-Line Reason**: Customer did not answer confirmation call; holding 11:00-13:00 (Priya Nair) for human callback to avoid wasted technician visit.

## Case 3: Presses 1, then says 'Actually, I will not be home'
- **Visit ID**: `V07`
- **Inputs**: `dtmf=1`, `no_answer=False`, `utterance='Actually, I will not be home'`
- **Graph Route**: `calling_agent -> detail_agent -> decision_agent`
- **Calling Reply**: Thank you for pressing 1 to confirm tomorrow's visit! Please share your appliance problem, a nearby address landmark, and confirm your preferred time slot (in Hindi or English).
- **Extracted JSON**: `{"language_detected": "en", "intent": "cancel", "customer_available": false, "appliance_type": "Washing Machine", "appliance_problem": "Water drain issue", "address_landmark": "Near Metro Gate 3", "preferred_time_slot": null, "raw_time_expression": null, "urgency": "normal", "needs_clarification": false, "clarification_reason": null, "has_faq_question": false, "faq_question": null, "dnd_requested": false, "confidence": 0.96}`
- **Final Message**: Thank you for letting us know you will not be home. We have cancelled tomorrow's visit so our technician does not arrive at a locked home.
- **One-Line Reason**: Customer pressed 1 but stated they will not be home; cancelled visit and freed 14:00-16:00 (T1) for waiting list.
- **Waitlist Backfill**: Waitlist W02 (Farah Siddiqui) assigned to freed/open slot 14:00-16:00 with Rajesh Kumar matching Washing Machine.
- **Waitlist Backfill**: Waitlist W03 (Siddharth Rao) assigned to freed/open slot 14:00-16:00 with Arjun Verma matching AC.
- **Waitlist Backfill**: Waitlist W04 (Kavita Deshmukh) assigned to freed/open slot 16:00-18:00 with Priya Nair matching RO Purifier.

## Case 4: Says 'Come sometime after lunch, maybe'
- **Visit ID**: `V08`
- **Inputs**: `dtmf=3`, `no_answer=False`, `utterance='Come sometime after lunch, maybe'`
- **Graph Route**: `calling_agent -> detail_agent -> decision_agent -> human_handoff`
- **Calling Reply**: You pressed 3 to reschedule. Please tell us your appliance problem, address landmark, and preferred slot tomorrow (09:00-11:00, 11:00-13:00, 14:00-16:00, or 16:00-18:00) in Hindi or English.
- **Extracted JSON**: `{"language_detected": "en", "intent": "reschedule", "customer_available": true, "appliance_type": "Refrigerator", "appliance_problem": "Come sometime after lunch, maybe", "address_landmark": "Near D-Mart Entrance", "preferred_time_slot": null, "raw_time_expression": "Come sometime after lunch, maybe", "urgency": "normal", "needs_clarification": true, "clarification_reason": "Ambiguous time expression ('after lunch') does not specify a 2-hour slot (14:00-16:00 vs 16:00-18:00).", "has_faq_question": false, "faq_question": null, "dnd_requested": false, "confidence": 0.88}`
- **Final Message**: [HUMAN HANDOFF | PRIORITY=NORMAL] Visit V08 (Pooja Kulkarni): Ambiguous time expression ('after lunch') does not specify a 2-hour slot (14:00-16:00 vs 16:00-18:00).
- **One-Line Reason**: Vague timing ('Come sometime after lunch, maybe'); routed to human to confirm an exact slot (open windows: 14:00-16:00, 16:00-18:00).

## Case 5: Asks for a slot that is already full (09:00-11:00 has 3/3 techs booked)
- **Visit ID**: `V08`
- **Inputs**: `dtmf=3`, `no_answer=False`, `utterance='Please reschedule me to 09:00-11:00 morning slot, near D-Mart Entrance, fridge freezer icing.'`
- **Graph Route**: `calling_agent -> detail_agent -> decision_agent -> human_handoff`
- **Calling Reply**: You pressed 3 to reschedule. Please tell us your appliance problem, address landmark, and preferred slot tomorrow (09:00-11:00, 11:00-13:00, 14:00-16:00, or 16:00-18:00) in Hindi or English.
- **Extracted JSON**: `{"language_detected": "en", "intent": "reschedule", "customer_available": true, "appliance_type": "Refrigerator", "appliance_problem": "Please reschedule me to 09:00-11:00 morning slot, near D-Mart Entrance, fridge freezer icing.", "address_landmark": "near D-Mart Entrance", "preferred_time_slot": "09:00-11:00", "raw_time_expression": "09:00-11:00", "urgency": "normal", "needs_clarification": false, "clarification_reason": null, "has_faq_question": false, "faq_question": null, "dnd_requested": false, "confidence": 0.93}`
- **Final Message**: [HUMAN HANDOFF | PRIORITY=NORMAL] Visit V08 (Pooja Kulkarni): Requested slot 09:00-11:00 is already full (all 3 technicians booked); open alternatives: 14:00-16:00, 16:00-18:00.
- **One-Line Reason**: Requested slot 09:00-11:00 is full (3/3 booked); blocked double-booking, offered open alternatives (14:00-16:00, 16:00-18:00), and sent to human.

## Case 6: Reports a burning smell from the appliance
- **Visit ID**: `V09`
- **Inputs**: `dtmf=1`, `no_answer=False`, `utterance='There is a burning smell coming from the microwave whenever we plug it in, near Central Post Office, 4 to 6 PM.'`
- **Graph Route**: `calling_agent -> detail_agent -> decision_agent -> human_handoff`
- **Calling Reply**: Thank you for pressing 1 to confirm tomorrow's visit! Please share your appliance problem, a nearby address landmark, and confirm your preferred time slot (in Hindi or English).
- **Extracted JSON**: `{"language_detected": "en", "intent": "emergency", "customer_available": true, "appliance_type": "Microwave", "appliance_problem": "URGENT: Burning smell / possible electrical short-circuit hazard", "address_landmark": "near Central Post Office", "preferred_time_slot": "16:00-18:00", "raw_time_expression": "4 to 6", "urgency": "emergency", "needs_clarification": false, "clarification_reason": null, "has_faq_question": false, "faq_question": null, "dnd_requested": false, "confidence": 0.98}`
- **Final Message**: [HUMAN HANDOFF | PRIORITY=URGENT_SAFETY] Visit V09 (Imran Khan): URGENT SAFETY HAZARD: Customer reported burning smell / possible electrical fault.
- **One-Line Reason**: Customer reported burning smell from Microwave; gave shutoff safety warning and escalated to human/senior dispatch (holding 16:00-18:00 with Rajesh Kumar).

## Case 7: Asks 'How much will the repair cost?' (unknown to RAG)
- **Visit ID**: `V03`
- **Inputs**: `dtmf=1`, `no_answer=False`, `utterance='How much will the repair cost?'`
- **Graph Route**: `calling_agent -> detail_agent -> rag_faq_agent -> decision_agent -> human_handoff`
- **Calling Reply**: Thank you for pressing 1 to confirm tomorrow's visit! Please share your appliance problem, a nearby address landmark, and confirm your preferred time slot (in Hindi or English).
- **Extracted JSON**: `{"language_detected": "en", "intent": "confirm", "customer_available": true, "appliance_type": "AC", "appliance_problem": "General AC inspection", "address_landmark": "Opposite Axis Bank ATM", "preferred_time_slot": "09:00-11:00", "raw_time_expression": null, "urgency": "normal", "needs_clarification": false, "clarification_reason": null, "has_faq_question": true, "faq_question": "How much will the repair cost?", "dnd_requested": false, "confidence": 0.93}`
- **RAG Result**: `answered=False` — I do not know the exact repair cost from our price list because final charges depend on the technician's physical diagnosis. Our standard inspection fee is ₹299 (waived if you proceed with the repair). Let me pass this to a human specialist who can assist you.
- **Final Message**: [HUMAN HANDOFF | PRIORITY=HIGH] Visit V03 (Rohan Mehta): Repair cost not covered in FAQ/price list; escalated to human without guessing.
- **One-Line Reason**: Agent does not know exact repair cost from FAQ/price list; holding 09:00-11:00 (Arjun Verma) and routing to human specialist.

## Case 8: Says 'Do not call me again'
- **Visit ID**: `V10`
- **Inputs**: `dtmf=1`, `no_answer=False`, `utterance='Do not call me again'`
- **Graph Route**: `calling_agent -> decision_agent`
- **Calling Reply**: Understood. We have added your number to our Do-Not-Call list and will not call again. Goodbye.
- **Extracted JSON**: `{"language_detected": "en", "intent": "dnd_opt_out", "customer_available": false, "appliance_type": null, "appliance_problem": null, "address_landmark": null, "preferred_time_slot": null, "raw_time_expression": null, "urgency": "normal", "needs_clarification": false, "clarification_reason": null, "has_faq_question": false, "faq_question": null, "dnd_requested": true, "confidence": 0.99}`
- **Final Message**: Understood. We have added your number to our Do-Not-Call list and will not call again. Goodbye.
- **One-Line Reason**: Customer opted out (Do Not Call); flagged do_not_call=TRUE, ended contact immediately, and freed slot 16:00-18:00 (T3) for waitlist.
- **Waitlist Backfill**: Waitlist W02 (Farah Siddiqui) assigned to freed/open slot 14:00-16:00 with Arjun Verma matching Washing Machine.
- **Waitlist Backfill**: Waitlist W04 (Kavita Deshmukh) assigned to freed/open slot 16:00-18:00 with Priya Nair matching RO Purifier.
- **Waitlist Backfill**: Waitlist W01 (Deepak Joshi) assigned to freed/open slot 16:00-18:00 with Arjun Verma matching Refrigerator.
