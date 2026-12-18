import asyncio

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from matin_commander.security.request_limits import RequestBodyLimitMiddleware


def build_limited_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(
        RequestBodyLimitMiddleware,
        max_body_bytes=8,
        small_body_bytes=4,
    )

    @app.post("/echo")
    async def echo(request: Request) -> dict[str, int]:
        return {"bytes": len(await request.body())}

    @app.post("/sessions")
    async def session(request: Request) -> dict[str, int]:
        return {"bytes": len(await request.body())}

    return app


def test_request_body_limit_accepts_boundary_and_rejects_larger_body() -> None:
    client = TestClient(build_limited_app())

    assert client.post("/echo", content=b"12345678").json() == {"bytes": 8}
    response = client.post("/echo", content=b"123456789")

    assert response.status_code == 413
    assert response.json() == {"detail": "Request body is too large"}


def test_authentication_routes_use_the_smaller_body_limit() -> None:
    client = TestClient(build_limited_app())

    response = client.post("/sessions", content=b"12345")

    assert response.status_code == 413


def test_request_body_limit_counts_streamed_chunks_without_content_length() -> None:
    client = TestClient(build_limited_app())

    response = client.post(
        "/echo",
        content=iter((b"1234", b"56789")),
    )

    assert response.status_code == 413


def test_body_request_concurrency_is_bounded() -> None:
    entered = asyncio.Event()
    release = asyncio.Event()

    async def slow_app(_scope, _receive, send) -> None:
        entered.set()
        await release.wait()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    middleware = RequestBodyLimitMiddleware(
        slow_app,
        max_body_bytes=8,
        max_concurrent_body_requests=1,
    )
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/echo",
        "headers": [],
    }

    async def exercise() -> int:
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def discard_send(_message: dict) -> None:
            return None

        async def second_send(message: dict) -> None:
            second_messages.append(message)

        first = asyncio.create_task(middleware(scope, receive, discard_send))
        await entered.wait()

        second_messages = []
        await middleware(scope, receive, second_send)
        release.set()
        await first
        return second_messages[0]["status"]

    assert asyncio.run(exercise()) == 503
