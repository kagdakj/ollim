"""1:1 DM 로직. 실시간(Phase5) 이전까지는 단순 REST 폴링 기반."""

from datetime import datetime

from sqlalchemy import func, or_ as db_or
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.chat.models import Conversation, ConversationMember, Message


def _find_dm(user_a_id, user_b_id):
    """두 사람만 들어 있는 1:1 방을 찾는다(없으면 None)."""
    my_conv_ids = {
        m.conversation_id
        for m in ConversationMember.query.filter_by(user_id=user_a_id).all()
    }
    if not my_conv_ids:
        return None

    other_conv_ids = {
        m.conversation_id
        for m in ConversationMember.query.filter_by(user_id=user_b_id).all()
    }
    for conv_id in my_conv_ids & other_conv_ids:
        conv = Conversation.query.get(conv_id)
        if conv and not conv.is_group and len(conv.members) == 2:
            return conv
    return None


def get_or_create_dm(user_a, user_b):
    """user_a, user_b 사이의 1:1(is_group=False) 대화방을 찾거나 새로 만든다."""
    if user_a.id == user_b.id:
        return None

    existing = _find_dm(user_a.id, user_b.id)
    if existing:
        return existing

    conv = Conversation(is_group=False)
    db.session.add(conv)
    db.session.flush()
    db.session.add(ConversationMember(conversation_id=conv.id, user_id=user_a.id))
    db.session.add(ConversationMember(conversation_id=conv.id, user_id=user_b.id))
    try:
        db.session.commit()
    except IntegrityError:
        # 같은 쌍에 대해 동시에 두 요청이 들어오면 방이 둘로 갈라지고 메시지가 나뉜다.
        # 근본 해결(유니크 제약)은 마이그레이션이 필요하니, 여기서는 최소한
        # 터지지 않고 먼저 만들어진 방을 쓰게 한다.
        db.session.rollback()
        return _find_dm(user_a.id, user_b.id)
    return conv


def user_conversations(user_id):
    """user_id 가 속한 대화방들을, 최근 메시지 순으로."""
    last_at = (
        db.session.query(
            Message.conversation_id.label("conversation_id"),
            func.max(Message.created_at).label("last_at"),
        )
        .filter(Message.is_deleted.is_(False))
        .group_by(Message.conversation_id)
        .subquery()
    )
    # 정렬을 파이썬에서 하면(conv.messages[-1]) 방마다 메시지를 전부 읽어와야 한다.
    return (
        Conversation.query.join(
            ConversationMember, ConversationMember.conversation_id == Conversation.id
        )
        .outerjoin(last_at, last_at.c.conversation_id == Conversation.id)
        .filter(ConversationMember.user_id == user_id)
        .options(selectinload(Conversation.members).joinedload(ConversationMember.user))
        .order_by(func.coalesce(last_at.c.last_at, Conversation.created_at).desc())
        .all()
    )


def last_messages(conversation_ids):
    """대화방별 마지막 메시지 {conversation_id: Message}."""
    if not conversation_ids:
        return {}

    newest_ids = [
        row[0]
        for row in db.session.query(func.max(Message.id))
        .filter(Message.conversation_id.in_(conversation_ids), Message.is_deleted.is_(False))
        .group_by(Message.conversation_id)
        .all()
    ]
    if not newest_ids:
        return {}
    return {m.conversation_id: m for m in Message.query.filter(Message.id.in_(newest_ids)).all()}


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


def visible_messages(conversation, after_id=None):
    """스레드/폴링에 내보낼 메시지. 삭제된 메시지는 어느 쪽으로도 다시 나가면 안 된다."""
    query = Message.query.filter(
        Message.conversation_id == conversation.id, Message.is_deleted.is_(False)
    )
    if after_id:
        query = query.filter(Message.id > after_id)
    return query.order_by(Message.created_at, Message.id).all()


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


def _unread_filters(user_id):
    """안 읽음의 정의를 한 군데에만 둔다: 남이 보냈고, 안 지워졌고, 내가 마지막으로 읽은 뒤에 온 것."""
    return (
        Message.sender_id != user_id,
        Message.is_deleted.is_(False),
        db_or(
            ConversationMember.last_read_at.is_(None),
            Message.created_at > ConversationMember.last_read_at,
        ),
    )


def unread_counts(user_id, conversation_ids):
    """대화방별 안 읽은 개수 {conversation_id: count}. 0 인 방은 아예 담기지 않는다."""
    if not conversation_ids:
        return {}

    rows = (
        db.session.query(Message.conversation_id, func.count(Message.id))
        .join(ConversationMember, ConversationMember.conversation_id == Message.conversation_id)
        .filter(
            ConversationMember.user_id == user_id,
            Message.conversation_id.in_(conversation_ids),
            *_unread_filters(user_id),
        )
        .group_by(Message.conversation_id)
        .all()
    )
    return dict(rows)


def unread_count(conversation, user_id) -> int:
    return (
        db.session.query(func.count(Message.id))
        .join(ConversationMember, ConversationMember.conversation_id == Message.conversation_id)
        .filter(
            ConversationMember.user_id == user_id,
            Message.conversation_id == conversation.id,
            *_unread_filters(user_id),
        )
        .scalar()
        or 0
    )


def total_unread_count(user_id) -> int:
    """컨텍스트 프로세서에서 사이트 전체 페이지를 그릴 때마다 불린다.

    대화방 수만큼 쿼리가 늘어나면 안 되므로, 집계 한 방으로 끝낸다.
    """
    return (
        db.session.query(func.count(Message.id))
        .join(ConversationMember, ConversationMember.conversation_id == Message.conversation_id)
        .filter(ConversationMember.user_id == user_id, *_unread_filters(user_id))
        .scalar()
        or 0
    )
