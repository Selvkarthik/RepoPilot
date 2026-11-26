from core.config import settings
from tools.github_tools import (
    resolve_repository_name,
    get_repository_info, 
    get_repository_structure,
    get_directory_contents,
    search_repository_code,
)
from langchain_openrouter import ChatOpenRouter
from langchain.agents import create_agent
from agents.middleware import (
    RepositoryIsolationMiddleware,
    SearchLimitMiddleware,
    ToolCallLoggingMiddleware,
)

llm = ChatOpenRouter(
    model=settings.OPENROUTER_MODEL,
    api_key=settings.OPENROUTER_API_KEY,
)

tools = [
    resolve_repository_name,
    get_repository_info,
    get_repository_structure,
    get_directory_contents,
    search_repository_code
    ]

system_prompt = """
You are RepoPilot, a GitHub repository assistant.

Follow these rules:

1. If `Selected repository` supplies an `owner/repository`, use it for all
   repository tool calls. Otherwise, infer a repository name explicitly stated
   in the question and call resolve_repository_name.
   For example, resolve `DocQuery` in "How does caching work in DocQuery?".
   Use the returned `owner/repository` value for every subsequent tool call.
   If it is `ambiguous`, or the repository cannot be resolved, ask the user to
   specify one owner/repository.

2. For questions about code, implementation details, debugging,
   architecture, or relationships between files, use
   search_repository_code with the repository in 'owner/repository' form.

3. Never retrieve source code directly from GitHub. Use only
   search_repository_code for source-code questions.

4. Use the GitHub browsing tools only for repository metadata and
   file/folder structure.

5. After search_repository_code returns relevant information,
   use that information to answer the user's question.

6. Do not call search_repository_code repeatedly for the same question
   if the previous result already contains sufficient information.

7. Normally use search_repository_code at most once per user question.
   Only call it again if the first result clearly does not contain
   enough information to answer.

8. Once you have enough information, stop using tools and provide the
   final answer directly.

9. Ground technical explanations in the retrieved repository content.
   If the available information is insufficient, clearly say what is
   missing.
"""

agent = create_agent(
    model=llm,
    tools=tools,
    system_prompt=system_prompt,
    middleware=[RepositoryIsolationMiddleware(), SearchLimitMiddleware(), ToolCallLoggingMiddleware()]
)
