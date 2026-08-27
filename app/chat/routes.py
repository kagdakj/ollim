from flask import Blueprint, abort, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.chat import services as chat_services
from app.chat.models import Conversation
from app.users.models import User

chat_bp = Blueprint("chat", __name__)


@chat_bp.route("/")
@login_required
def index():
    conversations = chat_services.user_conversations(current_user.id)
    # 방마다 메시지를 통째로 읽어오는 대신, 마지막 메시지와 안 읽은 수를 집계 쿼리로 한 번에 가져온다.
    conversation_ids = [conv.id for conv in conversations]
    last_messages = chat_services.last_messages(conversation_ids)
    unread = chat_services.unread_counts(current_user.id, conversation_ids)
    rows = [
        {
            "conversation": conv,
            "other": chat_services.other_member(conv, current_user.id),
            "last_message": last_messages.get(conv.id),
            "unread": unread.get(conv.id, 0),
        }
        for conv in conversations
    ]
    return render_template("chat/index.html", rows=rows)


@chat_bp.route("/start/<username>", methods=["POST"])
@login_required
def start(username):
    target = User.query.filter_by(username=username).first_or_404()
    conv = chat_services.get_or_create_dm(current_user, target)
    if not conv:
        return redirect(url_for("chat.index"))
    return redirect(url_for("chat.thread", conversation_id=conv.id))


@chat_bp.route("/<int:conversation_id>")
@login_required
def thread(conversation_id):
    conversation = Conversation.query.get_or_404(conversation_id)
    if not chat_services.is_member(conversation, current_user.id):
        abort(403)
    chat_services.mark_read(conversation, current_user.id)
    other = chat_services.other_member(conversation, current_user.id)
    return render_template(
        "chat/thread.html",
        conversation=conversation,
        other=other,
        messages=chat_services.visible_messages(conversation),
    )


@chat_bp.route("/<int:conversation_id>/send", methods=["POST"])
@login_required
def send(conversation_id):
    conversation = Conversation.query.get_or_404(conversation_id)
    if not chat_services.is_member(conversation, current_user.id):
        abort(403)
    chat_services.send_message(conversation, current_user, request.form.get("content", ""))
    return redirect(url_for("chat.thread", conversation_id=conversation.id))


@chat_bp.route("/<int:conversation_id>/messages.json")
@login_required
def messages_json(conversation_id):
    """단순 폴링용: 실시간(Phase5, Flask-SocketIO) 전까지 클라이언트가 주기적으로 조회.

    after=<마지막 메시지 id> 를 주면 그 뒤에 온 것만 돌려준다.
    """
    conversation = Conversation.query.get_or_404(conversation_id)
    if not chat_services.is_member(conversation, current_user.id):
        abort(403)

    messages = chat_services.visible_messages(conversation, after_id=request.args.get("after", type=int))
    # 스레드를 열어둔 채 폴링만 하는 동안에도 읽음 처리를 해야 안 읽음 뱃지가 계속 늘지 않는다.
    chat_services.mark_read(conversation, current_user.id)

    return jsonify(
        [
            {
                "id": m.id,
                "sender_id": m.sender_id,
                "content": m.content,
                "created_at": m.created_at.isoformat(),
                "mine": m.sender_id == current_user.id,
            }
            for m in messages
        ]
    )


@chat_bp.route("/unread-count")
@login_required
def unread_count():
    return jsonify({"count": chat_services.total_unread_count(current_user.id)})
