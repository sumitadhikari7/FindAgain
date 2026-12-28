import unittest
from asyncio import Event
from unittest.mock import patch

from demo.limits import DemoLimits


class DemoLimitsTests(unittest.IsolatedAsyncioTestCase):
    async def test_stalled_body_releases_the_inference_slot(self):
        calls, events = [], []

        async def target(scope, receive, send):
            calls.append(scope["path"])

        async def receive():
            await Event().wait()

        async def send(event):
            events.append(event)

        guard = DemoLimits(target)
        with patch("demo.limits.ANSWER_BODY_SECONDS", 0.01):
            await guard({"type": "http", "method": "POST", "path": "/api/answer"}, receive, send)
        self.assertEqual(events[0]["status"], 408)
        await guard({"type": "http", "method": "GET", "path": "/api/search"}, receive, send)
        self.assertEqual(calls, ["/api/search"])

    async def test_blocks_mutations_and_oversized_questions(self):
        calls = []

        async def target(scope, receive, send):
            calls.append(await receive())

        guard = DemoLimits(target)
        for method, path, size, expected in (
            ("POST", "/api/files", 0, 403),
            ("PATCH", "/api/files/1", 0, 403),
            ("DELETE", "/api/files/1", 0, 403),
            ("POST", "/api/answer", 4097, 413),
        ):
            events = []

            async def receive():
                return {"type": "http.request", "body": b"x" * size}

            async def send(event):
                events.append(event)

            await guard({"type": "http", "method": method, "path": path}, receive, send)
            self.assertEqual(events[0]["status"], expected)
        self.assertEqual(calls, [])

    async def test_answer_budget_is_applied_before_dispatch(self):
        async def target(scope, receive, send):
            await receive()
            await send({"type": "http.response.start", "status": 200, "headers": []})

        guard = DemoLimits(target)

        async def receive():
            return {"type": "http.request", "body": b'{"q":"example"}'}

        for expected in (200, 200, 200, 200, 429):
            events = []

            async def send(event):
                events.append(event)

            await guard({"type": "http", "method": "POST", "path": "/api/answer"}, receive, send)
            self.assertEqual(events[0]["status"], expected)
