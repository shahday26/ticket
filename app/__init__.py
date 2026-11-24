"""Ticketbridge application factory."""

from datetime import timedelta
from pathlib import Path

from flask import Flask, Response, render_template, request
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import Settings, load_settings
from app.extensions import csrf, db, limiter, login_manager, migrate
from app.log_config import configure_logging

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"

# Everything is served from this site: no inline scripts or styles, no framing, no third parties.
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)


def create_app(settings: Settings | None = None) -> Flask:
    settings = settings or load_settings()
    configure_logging(settings.log_level)

    app = Flask(__name__)
    lifetime = timedelta(hours=settings.session_lifetime_hours)
    app.config.update(
        SECRET_KEY=settings.secret_key.get_secret_value(),
        SQLALCHEMY_DATABASE_URI=settings.database_url,
        SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
        SESSION_COOKIE_SECURE=settings.session_cookie_secure,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=lifetime,
        WTF_CSRF_TIME_LIMIT=int(lifetime.total_seconds()),
        RATELIMIT_ENABLED=settings.rate_limit_enabled,
        MAX_CONTENT_LENGTH=1 * 1024 * 1024,
    )

    # Exactly one proxy (nginx) sits in front of the app; trust its X-Forwarded-* headers only.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)  # type: ignore[method-assign]

    db.init_app(app)
    migrate.init_app(app, db, directory=str(MIGRATIONS_DIR), compare_type=True)
    csrf.init_app(app)
    limiter.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"

    from app import cli
    from app.admin.routes import bp as admin_bp
    from app.auth import routes as auth_routes
    from app.health import bp as health_bp
    from app.portal import routes as portal_routes

    app.register_blueprint(health_bp)
    auth_routes.init_app(app)
    portal_routes.register(app)
    app.register_blueprint(admin_bp)
    cli.init_app(app)

    @app.after_request
    def security_headers(response: Response) -> Response:
        response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
        if request.endpoint != "static":
            # Pages show private data: never keep them in a shared or back/forward cache.
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(HTTPException)
    def http_error(error: HTTPException) -> tuple[str, int]:
        code = error.code or 500
        return render_template("error.html", code=code, message=error.name), code

    return app
