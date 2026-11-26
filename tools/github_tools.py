from langchain_core.tools import tool

from tools.github_client import github

from rag.repository import CodeRepository

from rag.cache import (
    build_cache_key,
    get_cached_result,
    set_cached_result
)

import logging

logger = logging.getLogger(__name__)


def get_code_retriever(repository: str, k: int = 3):
    """Create a retriever only when code search is requested."""
    from rag.retriever import CodeRetriever

    return CodeRetriever(repository=repository, k=k)


def split_repository_name(repository: str):
    """Validate and split the owner/repository form used by GitHub."""
    owner, separator, repo = repository.partition("/")

    if not separator or not owner or not repo or "/" in repo:
        raise ValueError("Repository must use the 'owner/repository' format.")

    return owner, repo


@tool
def resolve_repository_name(repository_name: str) -> str:
    """Resolve a GitHub repository's short name to its owner/repository name.

    Use this when a user mentions only a repository name, such as "DocQuery",
    rather than an owner/repository value. This returns a result only when the
    configured GitHub user has exactly one accessible repository with that name.
    """
    name = repository_name.strip()
    if not name or "/" in name:
        return "Provide only the repository name, without an owner or slash."

    try:
        repositories = github.get_user().get_repos(
            affiliation="owner,collaborator,organization_member"
        )
        matches = [
            repository
            for repository in repositories
            if repository.name.casefold() == name.casefold()
        ]
    except Exception:
        logger.exception("Unable to resolve repository name: %s", name)
        return "Unable to resolve the repository name from GitHub."

    if not matches:
        return (
            f"No accessible GitHub repository named '{name}' was found. "
            "Ask the user to specify owner/repository."
        )

    if len(matches) > 1:
        return (
            f"More than one accessible repository is named '{name}'. "
            "Ask the user to specify owner/repository."
        )

    return matches[0].full_name


@tool
def get_repository_info(owner:str, repo:str) -> str:
    """Get basic information about a GitHub repository."""

    repository = github.get_repo(f"{owner}/{repo}")

    return (
        f"Name: {repository.full_name}\n"
        f"Description: {repository.description}\n"
        f"Language: {repository.language}\n"
        f"Stars: {repository.stargazers_count}\n"
        f"Forks: {repository.forks_count}\n"
        f"Open Issues: {repository.open_issues_count}\n"
        f"Default Branch: {repository.default_branch}"
    )

@tool
def get_repository_structure(owner:str, repo:str) -> str:
    """Get the file and folder structure of a GitHub repository"""

    repository = github.get_repo(f"{owner}/{repo}")

    contents = repository.get_contents("")

    result = []

    for item in contents:
        result.append(f"{item.type} : {item.path}")

    return "\n".join(result)

@tool
def get_directory_contents(owner:str, repo:str, path:str = "") -> str:
    """Get directory contents. A file path is rejected with guidance."""
    try:
        repository = github.get_repo(f"{owner}/{repo}")
        contents = repository.get_contents(path)
        if not isinstance(contents, list):
            return (
                f"'{path}' is a file, not a directory. "
                "Use search_repository_code to inspect file contents."
            )
        result = []

        for item in contents:
            result.append(f"{item.type} : {item.path}")

        return "\n".join(result)
    except Exception:
        logger.exception("Unable to retrieve directory contents for %s/%s path=%s", owner, repo, path)
        return "Unable to retrieve directory contents."

MAX_SEARCH_OUTPUT_CHARS = 12000


@tool
def search_repository_code(query : str, repository : str) -> str:
    """
    Search the indexed source code of a GitHub repository.

    The repository must use the 'owner/repository' format.
    Repository synchronization is handled separately by the
    background indexing system.
    """

    try:
        db = CodeRepository()

        commit_sha = db.get_repository_commit(repository)

        if not commit_sha:
            return f"Repository {repository} has not been indexed yet."

        cache_key = build_cache_key(
            repository,
            commit_sha,
            query
        )

        cached_result = get_cached_result(cache_key)

        if cached_result is not None:
            logger.info("CACHE HIT: repo=%s query=%s", repository, query)
            return cached_result

        logger.info("CACHE MISS: repo=%s query=%s", repository, query)

        retriever = get_code_retriever(repository, k=3)
        documents = retriever.invoke(query)

    except Exception as err:
        logger.exception(
            "Unable to prepare repository for code search: %s",
            repository,
        )
        raise RuntimeError(
            f"Unable to prepare {repository} for code search: {err}"
        ) from err

    if not documents:
        result = "No relevant code was found in the repository."

        set_cached_result(
            cache_key, result,
        )

        return result

    results = []

    for document in documents:
        results.append(
            f"""
            File: {document.metadata['file_path']}
            Language: {document.metadata['language']}
            Chunk: {document.metadata['chunk_index']}
            {document.page_content}
            """
        )

    result = "\n---\n".join(results)

    if len(result) > MAX_SEARCH_OUTPUT_CHARS:
        result = result[:MAX_SEARCH_OUTPUT_CHARS] + "\n[Result truncated]"

    set_cached_result(cache_key, result)

    return result
