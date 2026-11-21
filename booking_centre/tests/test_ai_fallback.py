"""Role-specific fallback for citizen text without protocol fields."""

import unittest
from types import SimpleNamespace

from test_agent import CITIZEN, DESK, Mailbox, load_brain


class CitizenFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_booking_known_then_unclear_request(self):
        mailbox = Mailbox(slots=8)
        requests = []

        async def classify(city, message, task, instruction, labels):
            requests.append(message.text)
            return "ALTERNATIVE"

        mailbox.brain._classify_text = classify
        await mailbox.start()
        await mailbox.citizen("Avete altri orari?")
        self.assertFalse(requests)
        before = len(mailbox.groups())
        await mailbox.citizen("Potreste propormene uno che mi lasci più margine?")
        self.assertEqual(requests, ["Potreste propormene uno che mi lasci più margine?"])
        self.assertEqual(len(mailbox.groups()), before + 1)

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
