"""Flask extensions, created here and bound to the app in ``create_app``."""

from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect

from app.models import Base

db = SQLAlchemy(model_class=Base)
migrate = Migrate()
csrf = CSRFProtect()
login_manager = LoginManager()
# Counters live in each worker's memory, so the effective limit is "per worker".
# Per-account lockout (see services/users.py) is the cross-worker protection.
limiter = Limiter(key_func=get_remote_address, storage_uri="memory://")
