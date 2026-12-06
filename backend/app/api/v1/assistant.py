import logging
import os
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.ai.providers import IntentProviderUnavailable, classify_intent, classify_keyword_intent
from app.ai.tools import answer_intent
from app.api.deps import CurrentUser, DbSession, require_organization_role
from app.models.auth import AuditLog, Membership, MembershipRole
from app.models.business import AssistantConversation, AssistantMessage

router = APIRouter(prefix="/organizations/{organization_id}/ai", tags=["assistant"])
ReaderRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST, MembershipRole.VIEWER))
MAX_MESSAGES_PER_HOUR = 30
logger = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    conversation_id: uuid.UUID | None = None


class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=160)


def _get_conversation(db, organization_id, user_id, conversation_id):
    conversation = db.scalar(select(AssistantConversation).where(AssistantConversation.organization_id == organization_id, AssistantConversation.user_id == user_id, AssistantConversation.id == conversation_id))
    if conversation is None:
        raise HTTPException(404, "Conversation not found")
    return conversation


@router.get("/conversations")
def list_conversations(organization_id: uuid.UUID, db: DbSession, user: CurrentUser, membership: Membership = ReaderRole, limit: int = Query(default=50, ge=1, le=100), offset: int = Query(default=0, ge=0)):
    del membership
    rows = db.scalars(select(AssistantConversation).where(AssistantConversation.organization_id == organization_id, AssistantConversation.user_id == user.id).order_by(AssistantConversation.created_at.desc()).limit(limit).offset(offset)).all()
    return [{"id": row.id, "title": row.title, "created_at": row.created_at} for row in rows]


@router.post("/conversations", status_code=status.HTTP_201_CREATED)
def create_conversation(organization_id: uuid.UUID, body: ConversationCreate, db: DbSession, user: CurrentUser, membership: Membership = ReaderRole):
    del membership
    conversation = AssistantConversation(organization_id=organization_id, user_id=user.id, title=(body.title or "New conversation").strip()[:160])
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    return {"id": conversation.id, "title": conversation.title, "created_at": conversation.created_at}


@router.get("/conversations/{conversation_id}")
def get_conversation(organization_id: uuid.UUID, conversation_id: uuid.UUID, db: DbSession, user: CurrentUser, membership: Membership = ReaderRole):
    del membership
    conversation = _get_conversation(db, organization_id, user.id, conversation_id)
    messages = db.scalars(select(AssistantMessage).where(AssistantMessage.organization_id == organization_id, AssistantMessage.conversation_id == conversation.id).order_by(AssistantMessage.created_at, AssistantMessage.id)).all()
    return {"id": conversation.id, "title": conversation.title, "created_at": conversation.created_at, "messages": [{"id": item.id, "role": item.role, "content": item.content, "metadata": item.tool_metadata, "created_at": item.created_at} for item in messages]}


@router.get("/conversations/{conversation_id}/messages")
def list_messages(organization_id: uuid.UUID, conversation_id: uuid.UUID, db: DbSession, user: CurrentUser, membership: Membership = ReaderRole, limit: int = Query(default=100, ge=1, le=200), offset: int = Query(default=0, ge=0)):
    del membership
    conversation = _get_conversation(db, organization_id, user.id, conversation_id)
    messages = db.scalars(select(AssistantMessage).where(AssistantMessage.organization_id == organization_id, AssistantMessage.conversation_id == conversation.id).order_by(AssistantMessage.created_at, AssistantMessage.id).limit(limit).offset(offset)).all()
    return [{"id": item.id, "role": item.role, "content": item.content, "metadata": item.tool_metadata, "created_at": item.created_at} for item in messages]


@router.post("/chat")
def chat(organization_id: uuid.UUID, body: ChatRequest, db: DbSession, user: CurrentUser, membership: Membership = ReaderRole):
    del membership
    since = datetime.now(UTC) - timedelta(hours=1)
    recent_count = db.scalar(select(func.count(AssistantMessage.id)).join(AssistantConversation, AssistantConversation.id == AssistantMessage.conversation_id).where(AssistantMessage.organization_id == organization_id, AssistantMessage.role == "user", AssistantMessage.created_at >= since, AssistantConversation.user_id == user.id)) or 0
    if recent_count >= MAX_MESSAGES_PER_HOUR:
        raise HTTPException(429, "Assistant usage limit reached; try again later")
    if body.conversation_id:
        conversation = _get_conversation(db, organization_id, user.id, body.conversation_id)
    else:
        conversation = AssistantConversation(organization_id=organization_id, user_id=user.id, title=body.message.strip()[:160])
        db.add(conversation)
        db.flush()
    message_time = datetime.now(UTC)
    db.add(AssistantMessage(organization_id=organization_id, conversation_id=conversation.id, role="user", content=body.message.strip(), tool_metadata={}, created_at=message_time))
    try:
        intent = classify_intent(body.message)
        provider = "ollama_intent_classifier" if os.environ.get("AI_PROVIDER", "disabled").lower() == "ollama" else "rule_based_intent_classifier"
    except IntentProviderUnavailable:
        logger.warning("Local intent provider unavailable; using rule-based assistant classification")
        intent = classify_keyword_intent(body.message)
        provider = "rule_based_fallback"
    result = answer_intent(db, organization_id, intent)
    assistant_message = AssistantMessage(organization_id=organization_id, conversation_id=conversation.id, role="assistant", content=result["answer"], tool_metadata={"intent": intent.name, "provider": provider, "evidence": result["evidence"]}, created_at=message_time + timedelta(microseconds=1))
    db.add(assistant_message)
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="assistant.answered", target_type="conversation", target_id=str(conversation.id), safe_metadata={"intent": intent.name, "provider": provider}))
    db.commit()
    db.refresh(assistant_message)
    return {"conversation_id": str(conversation.id), "message_id": str(assistant_message.id), "answer": assistant_message.content, "evidence": assistant_message.tool_metadata["evidence"], "intent": intent.name, "provider": provider}
