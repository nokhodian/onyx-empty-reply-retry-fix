"""A stream that ends with no text and no tool call is retried (issue #20684).

The real LiteLLM Gemini path runs against a local server that imitates Gemini's
streaming endpoint and counts the requests.
"""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from onyx.llm import multi_llm
from onyx.llm.model_request import UserMessage
from onyx.llm.model_response import ModelResponseStream
from onyx.llm.multi_llm import LitellmLLM

Reply = tuple[list[dict[str, Any]], str]  # (parts, finishReason)

EMPTY: Reply = ([], "STOP")
MALFORMED: Reply = ([], "MALFORMED_FUNCTION_CALL")
ANSWER: Reply = ([{"text": "hello"}], "STOP")
THINKING_ONLY: Reply = ([{"text": "hmm", "thought": True}], "STOP")
BLOCKED: Reply = ([], "SAFETY")
# No finishReason, and the connection closes before Content-Length is reached.
TRUNCATED: Reply = ([{"text": "half an ans"}], "")


class FakeGemini:
    def __init__(self) -> None:
        self.replies: list[Reply] = []
        self.requests = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                self.rfile.read(int(self.headers["content-length"]))
                parts, reason = fake.replies[
                    min(fake.requests, len(fake.replies) - 1)
                ]
                fake.requests += 1
                truncated = not reason
                body: dict[str, Any] = {
                    "candidates": [
                        {
                            "content": {"role": "model", "parts": parts},
                            "finishReason": reason,
                            "index": 0,
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 3, "totalTokenCount": 3},
                }
                if truncated:
                    del body["candidates"][0]["finishReason"]
                data = f"data: {json.dumps(body)}\n\n".encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                if truncated:
                    self.send_header("content-length", str(len(data) + 100))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}/v1beta"


@pytest.fixture
def gemini(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeGemini]:
    monkeypatch.setattr(multi_llm, "LLM_FIRST_CHUNK_MAX_RETRIES", 2)
    fake = FakeGemini()
    threading.Thread(target=fake.server.serve_forever, daemon=True).start()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


def _stream(gemini: FakeGemini, *replies: Reply) -> list[ModelResponseStream]:
    gemini.replies = list(replies)
    llm = LitellmLLM(
        api_key="test",
        model_provider="gemini",
        model_name="gemini-2.5-flash",
        max_input_tokens=100_000,
        api_base=gemini.url,
    )
    return list(llm.stream_raw(prompt=[UserMessage(content="hi")]))


def _text(chunks: list[ModelResponseStream]) -> str:
    return "".join(chunk.choice.delta.content or "" for chunk in chunks)


@pytest.mark.parametrize("reply", [EMPTY, MALFORMED], ids=["empty", "malformed"])
def test_empty_reply_uses_all_attempts(gemini: FakeGemini, reply: Reply) -> None:
    chunks = _stream(gemini, reply)

    assert gemini.requests == 3
    # The last attempt still reaches the caller, which reports the empty reply.
    assert [c.choice.finish_reason for c in chunks if c.choice.finish_reason] == [
        "stop"
    ]


def test_retry_recovers_the_answer(gemini: FakeGemini) -> None:
    chunks = _stream(gemini, EMPTY, ANSWER)

    assert gemini.requests == 2
    assert _text(chunks) == "hello"
    # Nothing from the discarded attempt reaches the caller.
    assert len([c for c in chunks if c.choice.finish_reason]) == 1


@pytest.mark.parametrize(
    "reply",
    [ANSWER, THINKING_ONLY, BLOCKED],
    ids=["answer", "thinking-only", "blocked"],
)
def test_reply_is_not_retried(gemini: FakeGemini, reply: Reply) -> None:
    _stream(gemini, reply)

    assert gemini.requests == 1


def test_truncated_retry_is_not_returned_as_complete(gemini: FakeGemini) -> None:
    with pytest.raises(Exception, match="(?i)incomplete|peer closed|connection"):
        _stream(gemini, EMPTY, TRUNCATED)

    assert gemini.requests == 2
