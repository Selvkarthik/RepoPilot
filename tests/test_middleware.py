from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

from langchain_core.messages import ToolMessage
from agents.middleware import (
    MAX_RESULT_CHARS,
    RepositoryIsolationMiddleware,
    SearchLimitMiddleware,
)


class MiddlewareTests(unittest.TestCase):
    def setUp(self):
        self.middleware = SearchLimitMiddleware()

    def _create_request(self, tool_name: str, previous_searches: int = 0):
        messages = []
        for i in range(previous_searches):
            msg = SimpleNamespace(
                tool_calls=[{"name": "search_repository_code", "id": f"call_{i}"}]
            )
            messages.append(msg)

        request = SimpleNamespace(
            tool_call={"name": tool_name, "id": "current_call_id"},
            state={"messages": messages},
        )
        return request

    def test_first_search_is_allowed(self):
        request = self._create_request("search_repository_code", previous_searches=0)
        handler = MagicMock(return_value=ToolMessage(content="results", tool_call_id="current_call_id"))

        response = self.middleware.wrap_tool_call(request, handler)

        handler.assert_called_once_with(request)
        self.assertEqual(response.content, "results")

    def test_second_search_is_allowed(self):
        request = self._create_request("search_repository_code", previous_searches=1)
        handler = MagicMock(return_value=ToolMessage(content="second results", tool_call_id="current_call_id"))

        response = self.middleware.wrap_tool_call(request, handler)

        handler.assert_called_once_with(request)
        self.assertEqual(response.content, "second results")

    def test_third_search_is_blocked(self):
        request = self._create_request("search_repository_code", previous_searches=2)
        handler = MagicMock()

        response = self.middleware.wrap_tool_call(request, handler)

        # Handler should NOT be called because limit was reached
        handler.assert_not_called()
        self.assertIsInstance(response, ToolMessage)
        self.assertIn("already performed two repository searches", response.content)
        self.assertEqual(response.tool_call_id, "current_call_id")

    def test_unrelated_tool_remains_allowed(self):
        request = self._create_request("get_repository_structure", previous_searches=5)
        handler = MagicMock(return_value="dir structure")

        response = self.middleware.wrap_tool_call(request, handler)

        handler.assert_called_once_with(request)
        self.assertEqual(response, "dir structure")

    def test_oversized_tool_output_is_truncated(self):
        request = self._create_request("search_repository_code", previous_searches=0)
        oversized_text = "A" * (MAX_RESULT_CHARS + 500)
        handler = MagicMock(
            return_value=ToolMessage(content=oversized_text, tool_call_id="current_call_id")
        )

        response = self.middleware.wrap_tool_call(request, handler)

        self.assertIn("[Result truncated]", response.content)
        self.assertTrue(len(response.content) <= MAX_RESULT_CHARS + len("\n[Result truncated]"))


class RepositoryIsolationMiddlewareTests(unittest.TestCase):
    def setUp(self):
        self.middleware = RepositoryIsolationMiddleware()

    @staticmethod
    def _request(tool_name, args, messages):
        return SimpleNamespace(
            tool_call={"name": tool_name, "id": "current_call_id", "args": args},
            state={"messages": messages},
        )

    def test_blocks_search_for_a_different_repository(self):
        request = self._request(
            "search_repository_code",
            {"repository": "SiddheshChoubey/DocQuery", "query": "caching"},
            [SimpleNamespace(content="Selected repository: selvkarthik/DocQuery\nQuestion: How does caching work?")],
        )
        handler = MagicMock()

        response = self.middleware.wrap_tool_call(request, handler)

        handler.assert_not_called()
        self.assertIn("Repository isolation blocked", response.content)

    def test_allows_search_for_the_selected_repository(self):
        request = self._request(
            "search_repository_code",
            {"repository": "selvkarthik/DocQuery", "query": "caching"},
            [SimpleNamespace(content="Selected repository: selvkarthik/DocQuery\nQuestion: How does caching work?")],
        )
        handler = MagicMock(return_value="results")

        response = self.middleware.wrap_tool_call(request, handler)

        handler.assert_called_once_with(request)
        self.assertEqual(response, "results")

    def test_blocks_repository_resolution_not_named_in_question(self):
        request = self._request(
            "resolve_repository_name",
            {"repository_name": "OtherProject"},
            [SimpleNamespace(content="Selected repository: not provided\nQuestion: How does caching work in DocQuery?")],
        )
        handler = MagicMock()

        response = self.middleware.wrap_tool_call(request, handler)

        handler.assert_not_called()
        self.assertIn("explicitly present", response.content)

    def test_blocks_repository_tools_until_resolution_succeeds(self):
        request = self._request(
            "get_repository_structure",
            {"owner": "SiddheshChoubey", "repo": "DocQuery"},
            [SimpleNamespace(content="Selected repository: not provided\nQuestion: How does caching work in DocQuery?")],
        )
        handler = MagicMock()

        response = self.middleware.wrap_tool_call(request, handler)

        handler.assert_not_called()
        self.assertIn("No repository has been selected", response.content)


if __name__ == "__main__":
    unittest.main()
