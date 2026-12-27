import re
from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException

from app.api.accounts import DB, Identity
from app.models import GenieConversation, GenieConversationTurn

router = APIRouter(prefix="/api/conversations", tags=["conversations"])
SENSITIVE = re.compile(r"token|password|authorization|secret|api[_-]?key|confirmation", re.I)


def safe_json(value, depth=0):
    if depth > 12:
        return "[nested data omitted]"
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        return [safe_json(item, depth + 1) for item in value]
    if isinstance(value, dict):
        return {key: safe_json(item, depth + 1) for key, item in value.items() if not SENSITIVE.search(str(key))}
    return str(value)


def owned(db, user_id, conversation_id):
    conversation = db.scalar(
        sa.select(GenieConversation).where(
            GenieConversation.id == conversation_id, GenieConversation.user_id == user_id
        )
    )
    if conversation is None:
        raise HTTPException(status_code=404, detail={"error": {"code": "conversation_not_found"}})
    return conversation


@router.post("", status_code=201)
def create(db: DB, user: Identity):
    conversation = GenieConversation(user_id=user.id)
    db.add(conversation)
    db.commit()
    return {"id": str(conversation.id), "updatedAt": conversation.updated_at.timestamp() * 1000}


@router.get("")
def list_conversations(db: DB, user: Identity):
    rows = db.execute(
        sa.select(GenieConversation, sa.func.count(GenieConversationTurn.id))
        .outerjoin(GenieConversationTurn, GenieConversationTurn.conversation_id == GenieConversation.id)
        .where(GenieConversation.user_id == user.id)
        .group_by(GenieConversation.id)
        .order_by(GenieConversation.updated_at.desc())
    ).all()
    return [{"id": str(conversation.id), "updatedAt": conversation.updated_at.timestamp() * 1000, "messageCount": count * 2} for conversation, count in rows]


@router.get("/{conversation_id}")
def get_history(conversation_id: UUID, db: DB, user: Identity):
    owned(db, user.id, conversation_id)
    turns = db.scalars(
        sa.select(GenieConversationTurn).where(GenieConversationTurn.conversation_id == conversation_id).order_by(GenieConversationTurn.sequence)
    ).all()
    return {"conversationId": str(conversation_id), "messages": [message for turn in turns for message in turn.messages]}


@router.post("/{conversation_id}/turns")
def append_turn(conversation_id: UUID, body: dict, db: DB, user: Identity):
    owned(db, user.id, conversation_id)
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages or len(messages) > 64:
        raise HTTPException(status_code=422, detail={"error": {"code": "invalid_conversation_turn"}})
    cleaned = safe_json(messages)
    last = db.scalar(sa.select(sa.func.max(GenieConversationTurn.sequence)).where(GenieConversationTurn.conversation_id == conversation_id))
    db.add(GenieConversationTurn(conversation_id=conversation_id, sequence=(last or 0) + 1, messages=cleaned))
    db.execute(sa.update(GenieConversation).where(GenieConversation.id == conversation_id).values(updated_at=sa.func.now()))
    db.commit()
    return {"saved": True}
