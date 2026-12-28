import unittest
from asyncio import Event, create_task
from unittest.mock import patch

from demo.limits import DemoLimits


class DemoLimitsTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_client_cannot_consume_the_whole_request_budget(self):
        async def target(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})

        guard = DemoLimits(target)
        for address, expected in [("192.0.2.1", 200)] * 45 + [
            ("192.0.2.1", 429), ("192.0.2.2", 200),
        ]:
            events = []

            async def send(event):
                events.append(event)

            await guard(
                {"type": "http", "method": "GET", "path": "/api/files", "client": (address, 0)},
                None, send,
            )
            self.assertEqual(events[0]["status"], expected)

    async def test_expensive_requests_share_one_slot_while_listing_stays_available(self):
        started, release = Event(), Event()

        async def target(scope, receive, send):
            if scope["path"] == "/api/search":
                started.set()
                await release.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})

        async def status(guard, path):
            events = []

            async def receive():
                raise AssertionError("GET should not read a request body")

            async def send(event):
                events.append(event)

            await guard({"type": "http", "method": "GET", "path": path}, receive, send)
            return events[0]["status"]

        demo = DemoLimits(target)
        search = create_task(status(demo, "/api/search"))
        try:
            await started.wait()
            self.assertEqual(await status(demo, "/api/files/1/pages/1"), 429)
            self.assertEqual(await status(demo, "/api/files"), 200)
        finally:
            release.set()
            self.assertEqual(await search, 200)
        self.assertEqual(await status(demo, "/api/files/1/pages/1"), 200)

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
