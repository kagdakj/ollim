from flask import Blueprint, render_template
from flask_login import login_required

chat_bp = Blueprint("chat", __name__)


@chat_bp.route("/")
@login_required
def index():
    # TODO(Phase5): 대화 목록 + Flask-SocketIO 실시간 메시지.
    return render_template("chat/index.html")
