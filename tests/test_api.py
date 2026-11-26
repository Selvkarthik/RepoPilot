from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from tools.github_tools import get_directory_contents, resolve_repository_name


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_root_endpoint(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"msg": "RepoPilot is running"})

    @patch("app.main.agent")
    def test_valid_ask_request(self, mock_agent):
        mock_agent.invoke.return_value = {
            "messages": [SimpleNamespace(content="Authentication uses JWT tokens.")]
        }

        response = self.client.post(
            "/ask",
            json={
                "question": "How does authentication work in DocQuery?",
            },
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["answer"], "Authentication uses JWT tokens.")

    @patch("tools.github_tools.github")
    def test_resolve_repository_name_returns_owner_and_repo(self, mock_github):
        mock_github.get_user.return_value.get_repos.return_value = [
            SimpleNamespace(name="DocQuery", full_name="selvkarthik/DocQuery"),
        ]

        result = resolve_repository_name.invoke({"repository_name": "DocQuery"})

        self.assertEqual(result, "selvkarthik/DocQuery")
        mock_github.get_user.return_value.get_repos.assert_called_once_with(
            affiliation="owner,collaborator,organization_member"
        )

    @patch("tools.github_tools.github")
    def test_resolve_repository_name_rejects_ambiguous_matches(self, mock_github):
        mock_github.get_user.return_value.get_repos.return_value = [
            SimpleNamespace(name="DocQuery", full_name="selvkarthik/DocQuery"),
            SimpleNamespace(name="DocQuery", full_name="company/DocQuery"),
        ]

        result = resolve_repository_name.invoke({"repository_name": "DocQuery"})

        self.assertIn("More than one accessible repository", result)
        self.assertIn("specify owner/repository", result)

    @patch("tools.github_tools.github")
    def test_directory_contents_rejects_file_path(self, mock_github):
        mock_github.get_repo.return_value.get_contents.return_value = SimpleNamespace(
            type="file", path="README.md"
        )

        result = get_directory_contents.invoke(
            {"owner": "selvkarthik", "repo": "DocQuery", "path": "README.md"}
        )

        self.assertIn("is a file, not a directory", result)

    def test_repository_field_rejected(self):
        response = self.client.post(
            "/ask",
            json={
                "repository": "InvalidRepoNoSlash",
                "question": "How does it work?",
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_empty_question_rejected(self):
        # Completely empty string
        response = self.client.post(
            "/ask",
            json={
                "question": "",
            },
        )
        self.assertEqual(response.status_code, 422)

        # Whitespace-only string
        response_whitespace = self.client.post(
            "/ask",
            json={
                "question": "   ",
            },
        )
        self.assertEqual(response_whitespace.status_code, 422)

    def test_oversized_question_rejected(self):
        # Maximum allowed question length is 2000 chars in AskRequest
        oversized = "x" * 2001
        response = self.client.post(
            "/ask",
            json={
                "question": oversized,
            },
        )
        self.assertEqual(response.status_code, 422)

    @patch("app.main.agent")
    def test_expected_error_response_when_agent_fails(self, mock_agent):
        mock_agent.invoke.side_effect = RuntimeError("OpenRouter service unavailable")

        response = self.client.post(
            "/ask",
            json={
                "question": "How does this code work in DocQuery?",
            },
        )

        self.assertEqual(response.status_code, 502)
        self.assertIn("Unable to answer repository question", response.json()["detail"])
        # Verify internal error detail is NOT exposed
        self.assertNotIn("OpenRouter", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
