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
    rows = [
        {
            "conversation": conv,
            "other": chat_services.other_member(conv, current_user.id),
            "last_message": conv.messages[-1] if conv.messages else None,
            "unread": chat_services.unread_count(conv, current_user.id),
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
        "chat/thread.html", conversation=conversation, other=other, messages=conversation.messages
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
    """단순 폴링용: 실시간(Phase5, Flask-SocketIO) 전까지 클라이언트가 주기적으로 조회."""
    conversation = Conversation.query.get_or_404(conversation_id)
    if not chat_services.is_member(conversation, current_user.id):
        abort(403)
    return jsonify(
        [
            {
                "id": m.id,
                "sender_id": m.sender_id,
                "content": m.content,
                "created_at": m.created_at.isoformat(),
                "mine": m.sender_id == current_user.id,
            }
            for m in conversation.messages
        ]
    )


@chat_bp.route("/unread-count")
@login_required
def unread_count():
    return jsonify({"count": chat_services.total_unread_count(current_user.id)})
