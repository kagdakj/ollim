"""전역 확장(extension) 인스턴스.

앱 팩토리 패턴에서 순환 임포트를 피하기 위해
db / migrate / login_manager 는 여기서 인스턴스만 만들고,
app/__init__.py 의 create_app() 에서 init_app() 으로 실제 바인딩한다.
"""

from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect

db = SQLAlchemy()
migrate = Migrate()
login_manager = LoginManager()
csrf = CSRFProtect()
