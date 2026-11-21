"""Offline Inter-ASST routing regressions for the MACH City brain."""

import asyncio
import unittest
from types import SimpleNamespace

from city_sdk.city import LEDGER, Message, Peer

from test_agent import load_brain, role_brain, slot


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_ring_discovery_overlaps_index_and_ledger(self):
        brain = load_brain()
        world_started = asyncio.Event()
        index_started = asyncio.Event()
        need_id = "need:ring"

        async def routing(*args, **kwargs):
            world_started.set()
            await index_started.wait()
            return Message(
                "chat", LEDGER, "world", need_id=need_id, recipient="agent:desk",
                body={"text": "world partner_agent_id=agent:ring partner_district=7"},
            )

        async def peers(*args):
            index_started.set()
            await world_started.wait()
            return [Peer("agent:not-ring", district=7), Peer("agent:ring", district=7)]

        brain._ledger_data = routing
        brain._peers_for = peers
        city = SimpleNamespace(agent_id="agent:desk")
        selected = await asyncio.wait_for(brain._partners(city, [], need_id, "VIS-FIS"), timeout=0.5)
        self.assertEqual(selected, ["agent:ring"])

    async def test_inbound_search_recovers_single_urgent_slot_beyond_page_eight(self):
        brain = load_brain(role_brain("hospital"))
        agent = "agent:local"
        need_id = "need:world"
        attempts = []

        def ledger(text, identity):
            return Message("chat", LEDGER, identity, need_id=need_id, recipient=agent, body={"text": text})

        async def page(city, message, chat, procedure, page, *, refresh=False, day=None):
            attempts.append((page, day))
            text = f"world page={page}/{1 if day else 20} procedure=VIS-FIS"
            valid_slot = slot("LAST", "asst-brera-h1", date="2026-11-23T16:00:00Z", extra="doctor_lang=it")
            if page == 9 or day == "2026-11-23":
                text += "\n" + valid_slot
            return ledger(text, f"page-{day}-{page}")

        async def available(city, message, chat, procedure):
            return [ledger("agenda agenda_now=2026-11-23T09:00:00Z", "agenda"),
                    await page(city, message, chat, procedure, 1)]

        brain._availability = available
        brain._availability_page = page
        request = Message(
            "chat", "agent:desk", "request", need_id=need_id, recipient=agent,
            body={"text": "need.request service_type=hospital.physiatry procedure=VIS-FIS priority=U request_id=search-1"},
        )
        answer = await brain._answer_partner_search(
            SimpleNamespace(agent_id=agent), request, [request], procedure_supported="VIS-FIS",
        )
        self.assertTrue(answer.startswith("offer "))
        self.assertIn("slot_id=LAST", answer.split())
        self.assertIn("request_id=search-1", answer.split())
        self.assertEqual(attempts, [(1, None), (1, "2026-11-23")])

    async def test_confirmation_reads_activation_without_reusing_an_old_negative_p2(self):
        brain = load_brain()
        brain._PULL_PAUSE = 0.001
        status = "none"
        queries = []
        replies = []

        async def say(to, value):
            self.assertEqual((to, value), (LEDGER, "rules"))
            queries.append(city.inbound.need_id)
            replies.append(Message(
                "chat", LEDGER, f"response-{len(queries)}", need_id=city.inbound.need_id,
                recipient="agent:desk", body={"text": f"rules active_rules={status}"},
            ))

        async def history(*, need_id):
            return [reply for reply in replies if reply.need_id == need_id]

        city = SimpleNamespace(agent_id="agent:desk", say=say, history=history)

        async def read(case):
            city.inbound = Message("chat", "citizen:1", case, need_id=case, recipient="agent:desk")
            return await brain._read_p2(city, city.inbound, [])

        self.assertIs(await read("need:before"), False)
        status = "P2"
        self.assertIs(await read("need:after"), True)
        self.assertEqual(queries, ["need:before", "need:after"])


if __name__ == "__main__":
    unittest.main()
