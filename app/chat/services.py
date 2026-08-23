"""1:1 DM 로직. 실시간(Phase5) 이전까지는 단순 REST 폴링 기반."""

from datetime import datetime

from app.extensions import db
from app.chat.models import Conversation, ConversationMember, Message


def get_or_create_dm(user_a, user_b):
    """user_a, user_b 사이의 1:1(is_group=False) 대화방을 찾거나 새로 만든다."""
    if user_a.id == user_b.id:
        return None

    my_conv_ids = {
        m.conversation_id
        for m in ConversationMember.query.filter_by(user_id=user_a.id).all()
    }
    if my_conv_ids:
        other_conv_ids = {
            m.conversation_id
            for m in ConversationMember.query.filter_by(user_id=user_b.id).all()
        }
        shared = my_conv_ids & other_conv_ids
        for conv_id in shared:
            conv = Conversation.query.get(conv_id)
            if conv and not conv.is_group and len(conv.members) == 2:
                return conv

    conv = Conversation(is_group=False)
    db.session.add(conv)
    db.session.flush()
    db.session.add(ConversationMember(conversation_id=conv.id, user_id=user_a.id))
    db.session.add(ConversationMember(conversation_id=conv.id, user_id=user_b.id))
    db.session.commit()
    return conv


def user_conversations(user_id):
    """user_id 가 속한 대화방들을, 최근 메시지 순으로."""
    conv_ids = [
        m.conversation_id
        for m in ConversationMember.query.filter_by(user_id=user_id).all()
    ]
    if not conv_ids:
        return []
    convs = Conversation.query.filter(Conversation.id.in_(conv_ids)).all()
    convs.sort(
        key=lambda c: (c.messages[-1].created_at if c.messages else c.created_at),
        reverse=True,
    )
    return convs


def other_member(conversation, user_id):
    """1:1 대화방에서 상대방 User를 반환한다(그룹방이면 None)."""
    if conversation.is_group:
        return None
    for member in conversation.members:
        if member.user_id != user_id:
            return member.user
    return None


def is_member(conversation, user_id) -> bool:
    return any(m.user_id == user_id for m in conversation.members)


def send_message(conversation, sender, content):
    content = (content or "").strip()
    if not content:
        return None
    message = Message(conversation_id=conversation.id, sender_id=sender.id, content=content)
    db.session.add(message)
    db.session.commit()

    from app.achievements.services import check_and_award

    check_and_award(sender)
    db.session.commit()
    return message


def mark_read(conversation, user_id):
    member = ConversationMember.query.filter_by(
        conversation_id=conversation.id, user_id=user_id
    ).first()
    if member:
        member.last_read_at = datetime.utcnow()
        db.session.commit()


def unread_count(conversation, user_id) -> int:
    member = ConversationMember.query.filter_by(
        conversation_id=conversation.id, user_id=user_id
    ).first()
    if not member:
        return 0
    if not member.last_read_at:
        return len([m for m in conversation.messages if m.sender_id != user_id])
    return len(
        [
            m
            for m in conversation.messages
            if m.sender_id != user_id and m.created_at > member.last_read_at
        ]
    )


def total_unread_count(user_id) -> int:
    return sum(unread_count(conv, user_id) for conv in user_conversations(user_id))
