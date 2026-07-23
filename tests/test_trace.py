"""Pin flat ordered trace handling for parallel tool calls."""

import unittest

from app.trace import extract_trace


class Message:
    def __init__(self, parts):
        self.parts = parts


def part(kind, **attributes):
    cls = type(kind, (), {})
    value = cls()
    for name, attribute in attributes.items():
        setattr(value, name, attribute)
    return value


class TraceTests(unittest.TestCase):
    def test_parallel_calls_remain_ordered_and_pair_by_id(self):
        messages = [
            Message(
                [
                    part(
                        "ToolCallPart",
                        tool_name="get_user",
                        args='{"user_id":"u02"}',
                        tool_call_id="call-a",
                    ),
                    part(
                        "ToolCallPart",
                        tool_name="search_policies",
                        args={"query": "production access"},
                        tool_call_id="call-b",
                    ),
                ]
            ),
            Message(
                [
                    part("ToolReturnPart", tool_call_id="call-b", content={"hits": 5}),
                    part("ToolReturnPart", tool_call_id="call-a", content={"id": "u02"}),
                ]
            ),
        ]
        trace = extract_trace(messages)
        self.assertEqual([item["tool"] for item in trace], ["get_user", "search_policies"])
        self.assertEqual(trace[0]["args"], {"user_id": "u02"})
        self.assertEqual(trace[0]["result"], {"id": "u02"})
        self.assertEqual(trace[1]["result"], {"hits": 5})


if __name__ == "__main__":
    unittest.main()
