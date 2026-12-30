import asyncio
import json
import unittest

import httpx

from volcenginesdkarkruntime._exceptions import ArkAPIError
from volcenginesdkarkruntime._streaming import AsyncStream, SSEDecoder, Stream


class Client:
    @staticmethod
    def _make_sse_decoder():
        return SSEDecoder()

    @staticmethod
    def _process_response_data(*, data, **kwargs):
        return data


class Body(httpx.SyncByteStream, httpx.AsyncByteStream):
    def __init__(self, frame):
        self.frame = frame
        self.closed = 0

    def __iter__(self):
        yield self.frame
        yield b"data: [DONE]\n\n"

    async def __aiter__(self):
        for chunk in self:
            yield chunk

    def close(self):
        self.closed += 1

    async def aclose(self):
        self.closed += 1


def response_for(body):
    return httpx.Response(
        200,
        request=httpx.Request("POST", "https://example.com/chat/completions"),
        stream=body,
    )


ERRORS = [
    (b'data: {"error":{"message":"rate limited"}}\n\n', ArkAPIError),
    (b'data: {broken\n\n', json.JSONDecodeError),
]


class TestStreamCleanup(unittest.TestCase):
    def test_failure_releases_response_before_propagating(self):
        for frame, error in ERRORS:
            with self.subTest(error=error):
                body = Body(frame)
                response = response_for(body)
                stream = Stream(cast_to=dict, response=response, client=Client())
                with self.assertRaises(error):
                    next(stream)
                self.assertTrue(response.is_closed)
                self.assertEqual(body.closed, 1)

    def test_async_failure_releases_response_before_propagating(self):
        async def check(frame, error):
            body = Body(frame)
            response = response_for(body)
            stream = AsyncStream(cast_to=dict, response=response, client=Client())
            with self.assertRaises(error):
                await stream.__anext__()
            self.assertTrue(response.is_closed)
            self.assertEqual(body.closed, 1)

        for frame, error in ERRORS:
            with self.subTest(error=error):
                asyncio.run(check(frame, error))

    def test_cancelling_pending_read_releases_response(self):
        async def check():
            started = asyncio.Event()

            class WaitingBody(Body):
                async def __aiter__(self):
                    started.set()
                    await asyncio.Event().wait()
                    yield self.frame

            body = WaitingBody(b"")
            response = response_for(body)
            stream = AsyncStream(cast_to=dict, response=response, client=Client())
            read = asyncio.create_task(stream.__anext__())
            await asyncio.wait_for(started.wait(), timeout=5)
            read.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await read
            self.assertTrue(response.is_closed)
            self.assertEqual(body.closed, 1)

        asyncio.run(check())

    def test_normal_completion_closes_once(self):
        body = Body(b'data: {"id":1}\n\n')
        stream = Stream(cast_to=dict, response=response_for(body), client=Client())
        with stream:
            self.assertEqual(list(stream), [{"id": 1}])
        self.assertEqual(body.closed, 1)
