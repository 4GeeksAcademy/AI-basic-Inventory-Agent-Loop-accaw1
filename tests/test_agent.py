import csv
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import agent


def assistant_message(content=None, calls=None):
    calls = calls or []
    message = SimpleNamespace(content=content, tool_calls=calls)
    message.model_dump = lambda **_: {
        "role": "assistant",
        "content": content,
        **({"tool_calls": [
            {"id": call.id, "type": "function", "function": {
                "name": call.function.name, "arguments": call.function.arguments
            }} for call in calls
        ]} if calls else {}),
    }
    return message


def call(call_id, name, arguments):
    return SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=json.dumps(arguments)))


class AgentTests(unittest.TestCase):
    def test_multi_step_loop_and_append_only_log(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "conversation_log.csv"
            first = assistant_message(calls=[call("1", "add_product", {
                "name": "Oat milk", "quantity": 3, "unit": "liters", "location": "North"
            })])
            second = assistant_message(calls=[call("2", "inventory_alerts", {})])
            final = assistant_message(content="Oat milk is low at North.")
            client = Mock()
            responses = iter([
                SimpleNamespace(choices=[SimpleNamespace(message=message)])
                for message in (first, second, final, assistant_message(content="Hello again"))
            ])
            snapshots = []

            def complete(**kwargs):
                snapshots.append(deepcopy(kwargs["messages"]))
                return next(responses)

            client.chat.completions.create.side_effect = complete
            history = [{"role": "system", "content": "test"}]
            with patch.object(agent, "LOG_FILE", log), patch.object(
                agent, "api_request", side_effect=['{"id":1}', '[{"id":1,"quantity":3}]']
            ) as request:
                self.assertEqual(agent.respond(client, history, "Add milk and check alerts", "test"), final.content)
                self.assertEqual(agent.respond(client, [{"role": "system", "content": "test"}], "Hello", "test"), "Hello again")
            self.assertEqual(request.call_args_list[0].args[0:2], ("POST", "/inventory"))
            self.assertEqual(request.call_args_list[1].args[0:2], ("GET", "/inventory/alerts"))
            self.assertEqual(history[3]["role"], "tool")
            self.assertEqual(history[3]["content"], '{"id":1}')
            self.assertEqual(snapshots[1][-1]["content"], '{"id":1}')
            self.assertEqual(snapshots[2][-1]["content"], '[{"id":1,"quantity":3}]')
            with log.open(newline="", encoding="utf-8") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual([row["actor"] for row in rows], [
                "user", "agent", "tool", "agent", "tool", "agent", "user", "agent"
            ])
            self.assertTrue(all(row["timestamp"] for row in rows))
            self.assertEqual(rows[1]["tool_call"], "add_product")
            self.assertEqual(rows[4]["tool_call"], "inventory_alerts")

    def test_invalid_tool_arguments_are_reported(self):
        result = json.loads(agent.execute_tool("update_stock", '{"product_id":"bad","delta":1}'))
        self.assertIn("error", result)
        self.assertIn("error", json.loads(agent.execute_tool("missing", "{}")))


if __name__ == "__main__":
    unittest.main()
