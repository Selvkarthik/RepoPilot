import hashlib
import hmac
import logging
import re
from typing import Optional

from fastapi import FastAPI, HTTPException, Header, Request
from langchain_core.messages import HumanMessage

from agents.agent import agent
from core.config import settings
from core.logging_config import setup_logging
from .models import AskRequest, AskResponse
from workers.repository_worker import sync_repository

setup_logging()
logger = logging.getLogger(__name__)

app = FastAPI(
    title='RepoPilot',
    description='AI engineering assistant for GitHub repositories',
    version='0.1.0'
)

EXPLICIT_REPOSITORY_PATTERN = re.compile(
    r"(?:https?://(?:www\.)?github\.com/)?"
    r"(?P<repository>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?"
    r"(?=$|[\s,.;:!?)/#])",
    re.IGNORECASE,
)


def get_explicit_repositories(question: str) -> list[str]:
    repositories = {}
    for match in EXPLICIT_REPOSITORY_PATTERN.finditer(question):
        repository = match.group("repository")
        repositories.setdefault(repository.casefold(), repository)
    return list(repositories.values())


def get_explicit_repository(question: str) -> str | None:
    """Return the sole owner/repository value that the user explicitly supplied."""
    repositories = get_explicit_repositories(question)
    return repositories[0] if len(repositories) == 1 else None


def has_ambiguous_explicit_repository(question: str) -> bool:
    return len(get_explicit_repositories(question)) > 1

def verify_signature(
        payload : bytes,
        signature : str | None
) -> bool:
    secret = settings.GITHUB_WEBHOOK_SECRET

    if not secret or not signature:
        return False

    expected_signature = (
        "sha256="
        +hmac.new(
            secret.encode('utf-8'),
            payload,
            hashlib.sha256
        ).hexdigest()
    )

    return hmac.compare_digest(
        expected_signature,
        signature
    )

@app.get('/')
def root():
    return {'msg' : 'RepoPilot is running'}

@app.post('/ask', response_model=AskResponse)
def ask_question(request : AskRequest):
    logger.info("Received /ask request: question=%s", request.question)
    try:
        selected_repository = get_explicit_repository(request.question)
        repository_selection = (
            "ambiguous"
            if has_ambiguous_explicit_repository(request.question)
            else selected_repository or "not provided"
        )
        message = HumanMessage(
            content=(
                f"Selected repository: {repository_selection}\n"
                f"Question: {request.question}"
            )
        )
        response = agent.invoke({'messages': [message]})
        answer = response['messages'][-1].content
        logger.info("Answer: %s", answer)
        return AskResponse(answer=answer)

    except Exception:
        logger.exception(
            "Failed to answer question: %s",
            request.question,
        )
        raise HTTPException(
            status_code=502,
            detail="Unable to answer repository question. Please try again later.",
        )

@app.post("/webhooks/github")
async def github_webhook(
    request : Request,
    x_github_event : Optional[str] = Header(default=None),
    x_hub_signature_256 : Optional[str] = Header(default=None)
):
    logger.info("GitHub webhook received: event=%s", x_github_event)
    payload = await request.body()

    if not verify_signature(
        payload, x_hub_signature_256
    ):
        logger.warning("Invalid GitHub webhook signature received.")
        raise HTTPException(
            status_code=401,
            detail='Invalid Webhook signature'
        )
    
    if x_github_event != 'push':
        logger.info("Ignoring non-push event: %s", x_github_event)
        return {
            "status" : 'ignored',
            "reason" : "unsupported_event"
        }

    data = await request.json()

    repository = data.get('repository')

    if not repository:
        raise HTTPException(
            status_code=400,
            detail='Missing repository information.'
        )

    owner = repository.get("owner", {}).get("login")
    repo = repository.get("name")

    if not owner or not repo:
        raise HTTPException(
            status_code=404,
            detail='Invalid repository information.'
        )

    logger.info("Enqueued background sync for %s/%s", owner, repo)
    sync_repository.delay(owner, repo)

    return {
        "status" : "accepted",
        "repository" : f"{owner}/{repo}"
    }
