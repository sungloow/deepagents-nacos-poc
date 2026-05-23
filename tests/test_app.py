import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app import (
    build_chat_model,
    build_deep_agent,
    build_effective_thread_id,
    extract_agent_answer,
)
from settings import Settings


class AppHelperTests(unittest.TestCase):
    def test_build_effective_thread_id_includes_skill_generation(self):
        self.assertEqual(
            build_effective_thread_id("demo", 3),
            "demo:skillgen:3",
        )

    def test_build_chat_model_disables_deepseek_thinking_mode(self):
        with patch("app.ChatDeepSeek") as chat_deepseek:
            build_chat_model(Settings(deepagents_model="deepseek-v4-flash"))

        kwargs = chat_deepseek.call_args.kwargs
        self.assertEqual(kwargs["model"], "deepseek-v4-flash")
        self.assertEqual(kwargs["extra_body"], {"thinking": {"type": "disabled"}})

    def test_build_deep_agent_loads_skills_from_local_shell_backend(self):
        with (
            patch("app.build_chat_model", return_value="model"),
            patch("deepagents.backends.LocalShellBackend") as backend_cls,
            patch("deepagents.create_deep_agent", return_value="agent") as create_deep_agent,
        ):
            backend_cls.return_value = "backend"

            agent = build_deep_agent(Settings())

        self.assertEqual(agent, "agent")
        backend_cls.assert_called_once_with(root_dir=".", virtual_mode=True)
        kwargs = create_deep_agent.call_args.kwargs
        self.assertEqual(kwargs["backend"], "backend")
        self.assertEqual(kwargs["skills"], ["/skills/"])

    def test_extract_agent_answer_reads_last_message_dict(self):
        result = {
            "messages": [
                {"role": "user", "content": "hello"},
                {"role": "assistant", "content": "world"},
            ]
        }

        self.assertEqual(extract_agent_answer(result), "world")

    def test_extract_agent_answer_reads_last_message_object(self):
        result = {
            "messages": [
                SimpleNamespace(content="hello"),
                SimpleNamespace(content=[{"type": "text", "text": "world"}]),
            ]
        }

        self.assertEqual(extract_agent_answer(result), "world")


if __name__ == "__main__":
    unittest.main()
