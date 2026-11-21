"""Role-specific fallback for citizen text without protocol fields."""

import unittest
from types import SimpleNamespace

from test_agent import CITIZEN, DESK, LEDGER, Mailbox, PushCity, load_brain


class CitizenFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_booking_structured_then_free_text_request(self):
        mailbox = Mailbox(slots=8)
        requests = []

        async def classify(city, message, task, instruction, labels):
            requests.append(message.text)
            return "NONE" if len(requests) == 1 else "ALTERNATIVE"

        mailbox.brain._classify_text = classify
        await mailbox.start()
        self.assertFalse(requests)
        await mailbox.citizen("Avete altri orari?")
        self.assertEqual(len(mailbox.groups()), 2)
        question = "Potreste propormene uno che mi lasci più margine?"
        await mailbox.citizen(question)
        self.assertEqual(requests, ["Avete altri orari?", question])
        self.assertEqual(len(mailbox.groups()), 3)

    async def test_role_models_when_sdk_exposes_selection_and_validates_result(self):
        mailbox = Mailbox()
        message = mailbox.add(CITIZEN, DESK, "Troviamo una soluzione? prescription_number=RX-PRIVATE")
        calls = []

        async def llm(prompt, *, model):
            calls.append(model)
            self.assertNotIn("RX-PRIVATE", prompt[-1]["content"])
            return {"content": "confirm offer_id=O" if model == "city-qwen" else "ALTERNATIVE"}

        city = SimpleNamespace(agent_id=DESK, llm=llm)
        classify = load_brain()._classify_text
        result = await classify(city, message, "test", "Choose the label.", {"ALTERNATIVE", "NONE"})
        self.assertEqual(result, "ALTERNATIVE")
        self.assertEqual(calls, ["city-qwen", "city-gemma"])

    async def test_structured_consent_and_refusal_bypass_model(self):
        mailbox = Mailbox(slots=0)
        mailbox.remote = True
        mailbox.p2 = True

        async def classify(*args):
            self.fail("The intake, selection and pending consent must use the protocol")

        mailbox.brain._classify_text = classify
        await mailbox.start()
        await mailbox.confirm_latest()
        await mailbox.citizen("Preferisco non condividere i dati.")
        self.assertFalse(any(
            row.recipient == "agent:partner" and row.text.startswith("confirm ")
            for row in mailbox.rows
        ))

    async def test_model_can_ask_about_possible_emergency_before_booking(self):
        relay = PushCity()
        relay.llm_reply = "POSSIBLE_EMERGENCY"
        relay.agent(DESK, "booking_centre")
        case = "need:possible"
        await relay.dispatch(relay.add(CITIZEN, DESK, case, "Ho una sensazione molto strana, non so spiegarla."))
        await relay.settle()
        questions = [row.text for row in relay.rows if row.sender == DESK and row.recipient == CITIZEN]
        self.assertEqual(len(questions), 1)
        self.assertIn("dolore al torace", questions[0])
        await relay.dispatch(relay.add(CITIZEN, DESK, case, "Sì, confermo."))
        await relay.settle()
        self.assertTrue(any(row.text.startswith("escalate.emergency ") for row in relay.rows))
        self.assertEqual(len(relay.llm_calls), 1)
        self.assertFalse(any(
            row.recipient == LEDGER and row.text.startswith(("hold ", "commit "))
            for row in relay.rows
        ))

    async def test_unrecognized_facility_request_gets_clarification(self):
        relay = PushCity()
        facility = "agent:hospital"
        relay.agent(facility, "hospital")
        await relay.dispatch(relay.add(CITIZEN, facility, "need:unknown", "Mi servirebbe una mano, grazie."))
        self.assertEqual(len(relay.llm_calls), 1)
        answers = [row.text for row in relay.rows if row.sender == facility and row.recipient == CITIZEN]
        self.assertEqual(len(answers), 1)
        self.assertIn("aiuto con il check-in", answers[0])

    async def test_model_cannot_replay_a_cancelled_receipt(self):
        mailbox = Mailbox()

        async def classify(*args):
            return "RECEIPT"

        mailbox.brain._classify_text = classify
        mailbox.add(DESK, CITIZEN, "booking.receipt booking_id=BK-old ledger_ref=LR-old")
        mailbox.add(DESK, CITIZEN, "cancel booking_id=BK-old")
        await mailbox.citizen("Mi rimanda quel foglio?")
        receipts = [row for row in mailbox.rows if row.sender == DESK and row.text.startswith("booking.receipt ")]
        self.assertEqual(len(receipts), 1)
        self.assertIn("non ho ancora una ricevuta", mailbox.rows[-1].text)

    async def test_known_emergency_precedes_model(self):
        relay = PushCity()
        specialist = "agent:spec"
        relay.agent(specialist, "specialist_care")
        await relay.dispatch(relay.add(
            CITIZEN, specialist, "need:red-flag", "Faccio fatica a respirare e sto male.",
        ))
        self.assertFalse(relay.llm_calls)
        self.assertTrue(any(row.text.startswith("escalate.emergency ") for row in relay.rows))

    async def test_checkin_intent_uses_existing_receipt_without_writing(self):
        relay = PushCity()
        facility = "agent:hospital"
        relay.llm_reply = "CHECKIN"
        relay.agent(facility, "hospital")
        case = "need:arrived"
        relay.add(LEDGER, facility, case, "committed booking_id=BK-1 ledger_ref=LR-1 hold_id=H-1")
        await relay.dispatch(relay.add(CITIZEN, facility, case, "Sono qui all'ingresso. Come procedo?"))
        self.assertEqual(len(relay.llm_calls), 1)
        receipt, = [row for row in relay.rows if row.sender == facility and row.recipient == CITIZEN]
        self.assertIn("booking_id=BK-1 ledger_ref=LR-1", receipt.text)
        self.assertFalse(any(row.sender == facility and row.recipient == LEDGER for row in relay.rows))
