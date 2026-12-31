import unittest
from unittest.mock import Mock

import httpx

from volcenginesdkarkruntime._streaming import AsyncStream, SSEDecoder, Stream


def make_stream_args():
    client = Mock()
    client._make_sse_decoder.return_value = SSEDecoder()
    client._process_response_data.side_effect = lambda data, **kwargs: data
    response = httpx.Response(
        200,
        content=(
            b'id: 1\ndata: {"text":"one"}\n\n'
            b": heartbeat\n\n"
            b"retry: 5000\n\n"
            b'data: {"text":"two"}\n\n'
            b"data: [DONE]\n\n"
        ),
    )
    return dict(cast_to=dict, response=response, client=client)


class TestStreaming(unittest.TestCase):
    def test_heartbeat_after_id_does_not_interrupt_stream(self):
        stream = Stream(**make_stream_args())
        self.assertEqual(list(stream), [{"text": "one"}, {"text": "two"}])

    def test_control_blocks_preserve_id_and_reset_event_type(self):
        chunks = iter([b"id: 42\r\n\r\n", b"event: stale\r\n\r\n", b"data:\r\n\r\n"])
        events = list(SSEDecoder().iter_bytes(chunks))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].id, "42")
        self.assertIsNone(events[0].event)
        self.assertEqual(events[0].data, "")


class TestAsyncStreaming(unittest.IsolatedAsyncioTestCase):
    async def test_heartbeat_after_id_does_not_interrupt_stream(self):
        stream = AsyncStream(**make_stream_args())
        self.assertEqual([item async for item in stream], [{"text": "one"}, {"text": "two"}])
