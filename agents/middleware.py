import logging
import re

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage


logger = logging.getLogger(__name__)

MAX_RESULT_CHARS = 12000
REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
REPOSITORY_TOOL_NAMES = {
    "get_repository_info",
    "get_repository_structure",
    "get_directory_contents",
    "search_repository_code",
}


def get_selected_repository(messages) -> str | None:
    """Read the request's explicit or resolved repository from agent state."""
    for message in messages:
        content = getattr(message, "content", None)
        if not isinstance(content, str):
            continue

        if getattr(message, "name", None) == "resolve_repository_name":
            candidate = content.strip()
            if REPOSITORY_PATTERN.fullmatch(candidate):
                return candidate

        if content.startswith("Selected repository: "):
            candidate = content.splitlines()[0].removeprefix("Selected repository: ")
            if REPOSITORY_PATTERN.fullmatch(candidate):
                return candidate

    return None


def get_question(messages) -> str:
    for message in messages:
        content = getattr(message, "content", None)
        if isinstance(content, str) and content.startswith("Selected repository: "):
            return content.partition("Question: ")[2]
    return ""


class RepositoryIsolationMiddleware(AgentMiddleware):
    """Bind all repository tools to the repository selected for this request."""

    def wrap_tool_call(self, request, handler):
        tool_call = request.tool_call
        tool_name = tool_call["name"]
        arguments = tool_call.get("args", {})
        messages = request.state["messages"]
        selected_repository = get_selected_repository(messages)

        if tool_name == "resolve_repository_name":
            if any(
                getattr(message, "content", "").startswith("Selected repository: ambiguous")
                for message in messages
            ):
                return self._blocked(
                    request,
                    "More than one repository was named. Ask the user to specify one owner/repository.",
                )

            if selected_repository:
                return self._blocked(request, "A repository has already been selected for this request.")

            repository_name = arguments.get("repository_name", "")
            question = get_question(messages)
            if not self._is_named_in_question(repository_name, question):
                return self._blocked(
                    request,
                    "Only a repository name explicitly present in the user's question can be resolved.",
                )
            return handler(request)

        if tool_name not in REPOSITORY_TOOL_NAMES:
            return handler(request)

        if not selected_repository:
            return self._blocked(
                request,
                "No repository has been selected. Ask the user to specify owner/repository.",
            )

        target_repository = self._get_target_repository(tool_name, arguments)
        if (
            not isinstance(target_repository, str)
            or target_repository.casefold() != selected_repository.casefold()
        ):
            return self._blocked(
                request,
                f"Repository isolation blocked this call. The selected repository is {selected_repository}.",
            )

        return handler(request)

    @staticmethod
    def _get_target_repository(tool_name, arguments) -> str | None:
        if tool_name == "search_repository_code":
            return arguments.get("repository")

        owner = arguments.get("owner")
        repo = arguments.get("repo")
        return f"{owner}/{repo}" if owner and repo else None

    @staticmethod
    def _is_named_in_question(repository_name, question) -> bool:
        if not isinstance(repository_name, str) or not repository_name or "/" in repository_name:
            return False

        return bool(
            re.search(
                rf"(?<![A-Za-z0-9_.-]){re.escape(repository_name)}(?![A-Za-z0-9_.-])",
                question,
                re.IGNORECASE,
            )
        )

    @staticmethod
    def _blocked(request, message: str) -> ToolMessage:
        logger.warning("%s", message)
        return ToolMessage(content=message, tool_call_id=request.tool_call["id"])


class ToolCallLoggingMiddleware(AgentMiddleware):
    """Log every agent tool call and its returned data to the application console."""

    def wrap_tool_call(self, request, handler):
        tool_call = request.tool_call
        tool_name = tool_call["name"]
        logger.info(
            "Tool call: name=%s arguments=%s",
            tool_name,
            tool_call.get("args", {}),
        )

        response = handler(request)
        content = response.content if isinstance(response, ToolMessage) else response
        logger.info("Tool result: name=%s data=%s", tool_name, content)
        return response


class SearchLimitMiddleware(AgentMiddleware):
    """Prevent excessive repository-code searches in one agent run."""

    def wrap_tool_call(self, request, handler):
        if request.tool_call["name"] != "search_repository_code":
            return handler(request)

        search_calls = sum(
            1
            for message in request.state["messages"]
            if getattr(message, "tool_calls", None)
            and any(
                call.get("name") == "search_repository_code"
                for call in message.tool_calls
            )
        )

        logger.info(
            "Repository search requested: current_calls=%d max_calls=2",
            search_calls,
        )

        if search_calls >= 2:
            logger.warning(
                "Repository search limit reached: max_calls=2"
            )

            return ToolMessage(
                content=(
                    "You have already performed two repository searches. "
                    "Use the retrieved information to answer the question. "
                    "Do not perform another repository search."
                ),
                tool_call_id=request.tool_call["id"],
            )

        response = handler(request)

        if isinstance(response, ToolMessage) and isinstance(response.content, str):
            if len(response.content) > MAX_RESULT_CHARS:
                response = ToolMessage(
                    content=response.content[:MAX_RESULT_CHARS] + "\n[Result truncated]",
                    tool_call_id=response.tool_call_id,
                    name=getattr(response, "name", None),
                    status=getattr(response, "status", "success"),
                )
        elif isinstance(response, str) and len(response) > MAX_RESULT_CHARS:
            response = response[:MAX_RESULT_CHARS] + "\n[Result truncated]"

        return response
