from asyncio import TimeoutError, wait_for
from collections import deque
from time import monotonic

from fastapi.responses import JSONResponse


ANSWER_BODY_SECONDS = 5


class DemoLimits:
    """Bound server-wide API work before dispatching to the demo catalog."""

    def __init__(self, target):
        self.target = target
        self.requests = deque()
        self.answers = deque()
        self.clients = {}
        self.inference_active = False

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.target(scope, receive, send)
            return
        path, method = scope["path"], scope["method"]
        answering = path == "/api/answer" and method == "POST"
        if method not in {"GET", "HEAD"} and not answering:
            await JSONResponse({"detail": "The demo library is read-only."}, status_code=403)(scope, receive, send)
            return
        if not path.startswith("/api/"):
            await self.target(scope, receive, send)
            return

        now = monotonic()
        client = (scope.get("client") or ("unknown",))[0]
        for address, requests in list(self.clients.items()):
            while requests and now - requests[0] >= 60:
                requests.popleft()
            if not requests:
                del self.clients[address]
        for window in (self.requests, self.answers):
            while window and now - window[0] >= 60:
                window.popleft()
        expensive = path in {"/api/search", "/api/answer"} or "/pages/" in path
        if (len(self.requests) >= 90 or len(self.clients.get(client, ())) >= 45
                or (answering and len(self.answers) >= 4) or (expensive and self.inference_active)):
            await JSONResponse({"detail": "The demo is busy. Try again shortly."}, status_code=429,
                               headers={"Retry-After": "10"})(scope, receive, send)
            return

        self.requests.append(now)
        self.clients.setdefault(client, deque()).append(now)
        if answering:
            self.answers.append(now)
        if expensive:
            self.inference_active = True
        try:
            if answering:
                body = bytearray()
                deadline = monotonic() + ANSWER_BODY_SECONDS
                while True:
                    try:
                        message = await wait_for(receive(), deadline - monotonic())
                    except TimeoutError:
                        await JSONResponse({"detail": "The question upload took too long."},
                                           status_code=408)(scope, receive, send)
                        return
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    if len(body) + len(chunk) > 4096:
                        await JSONResponse({"detail": "The question payload is too large."},
                                           status_code=413)(scope, receive, send)
                        return
                    body.extend(chunk)
                    if not message.get("more_body"):
                        break

                async def replay():
                    return {"type": "http.request", "body": bytes(body), "more_body": False}

                await self.target(scope, replay, send)
            else:
                await self.target(scope, receive, send)
        finally:
            if expensive:
                self.inference_active = False
