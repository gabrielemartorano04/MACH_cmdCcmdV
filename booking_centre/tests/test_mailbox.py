"""Tests for City mailbox wakeups; no external systems."""
import asyncio
import importlib.util
import os
import unittest
from functools import partial
from pathlib import Path
from types import SimpleNamespace

from city_sdk.city import LEDGER, Message
from httpx import ReadTimeout


BRAIN_FILE = Path(os.environ.get(
    "MACH_BRAIN",
    "/Users/lucalorusso/Documents/ChatGPT/mach/MACH_cmdCcmdV/family_counseling/agent/agent.py",
))


class MailboxWaitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("mailbox_brain", BRAIN_FILE)
        self.brain = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.brain)
        self.agent = "agent:facility"
        self.reply = Message(
            "chat", LEDGER, "reply-1", need_id="need:1", recipient=self.agent,
            body={"text": "held slot_id=S1 hold_id=H1"},
        )

    async def test_push_wins_while_scoped_history_is_in_flight(self):
        reading = asyncio.Event()
        read_cancelled = asyncio.Event()

        async def history(*, need_id):
            self.assertEqual(need_id, "need:1")
            reading.set()
            try:
                await asyncio.Event().wait()
            finally:
                read_cancelled.set()

        city = SimpleNamespace(agent_id=self.agent, history=history)
        waiting = asyncio.create_task(self.brain._await_line(
            city, "need:1", [], "held", "slot_id=S1", op="hold",
        ))
        await asyncio.wait_for(reading.wait(), timeout=1)
        self.assertTrue(self.brain._wake_waiters(city, self.reply))
        result = await asyncio.wait_for(waiting, timeout=0.25)
        self.assertEqual(result[0], self.reply)
        self.assertTrue(read_cancelled.is_set())
        self.assertFalse(self.brain._NEED_EVENTS)

    async def test_push_carries_context_of_accepted_send_without_history(self):
        inbound = Message("chat", "agent:desk", "confirm-1", need_id="need:1", conversation_id="C", recipient=self.agent)

        async def history(**kwargs):
            self.fail("an immediate correlated push does not need history")

        async def say(recipient, payload):
            self.assertEqual(recipient, LEDGER)
            self.assertIn("consent_ref=C1", payload)
            # The push can precede the return of the Relay acknowledgement.
            self.assertTrue(self.brain._wake_waiters(city, self.reply))
            return "hold-posted"

        city = SimpleNamespace(agent_id=self.agent, history=history, say=say, inbound=inbound)
        result = await self.brain._await_line(
            city, "need:1", [inbound], "held", "slot_id=S1", op="hold",
            send=partial(self.brain._say, city, LEDGER, "hold slot_id=S1 consent_ref=C1"),
        )
        reply, rows = result
        self.assertEqual(reply, self.reply)
        self.assertEqual([row.msg_id for row in rows], ["confirm-1", "hold-posted", "reply-1"])
        self.assertEqual(rows[1].conversation_id, "C")
        self.assertIn("consent_ref=C1", rows[1].text)

    async def test_late_history_only_reply_does_not_resend_the_command(self):
        reads = sends = 0

        async def history(*, need_id):
            nonlocal reads
            self.assertEqual(need_id, "need:1")
            reads += 1
            return [self.reply] if reads == 2 else []

        async def send():
            nonlocal sends
            sends += 1
            return True

        city = SimpleNamespace(agent_id=self.agent, history=history)
        rows = await self.brain._until(
            city, "need:1", [], lambda messages: self.reply in messages,
            accept=lambda message: message == self.reply, timeout=0.2, send=send,
        )
        self.assertIn(self.reply, rows)
        self.assertEqual((sends, reads), (1, 2))

    async def test_snapshot_timeout_does_not_drop_a_resumable_booking(self):
        calls = []
        first_attempt = True

        async def history(*, need_id):
            nonlocal first_attempt
            if need_id == "need:a" and first_attempt:
                first_attempt = False
                raise ReadTimeout("mock history timeout")
            return []

        async def advance_alone(city, message, chat, key, *, fixed):
            calls.append(key)

        self.brain._advance_alone = advance_alone
        city = SimpleNamespace(agent_id=self.agent, history=history)
        for need_id in ("need:a", "need:b"):
            message = Message("chat", "citizen:test", need_id, need_id=need_id, recipient=self.agent)
            work = self.brain._BookingWork(city, message)
            read = self.brain._BookingRead(need_id, lambda row: True, ttl=3)
            read.ready.set()
            work.waiting.add(read)
            self.brain._BOOKING_DEFERRED[self.agent, need_id] = work

        with self.assertRaises(ReadTimeout):
            await self.brain._resume_bookings(self.agent)
        self.assertEqual(calls, ["need:b"])
        self.assertIn((self.agent, "need:a"), self.brain._BOOKING_DEFERRED)

        await self.brain._resume_bookings(self.agent)
        self.assertEqual(calls, ["need:b", "need:a"])
        self.assertFalse(self.brain._BOOKING_DEFERRED)


if __name__ == "__main__":
    unittest.main()
