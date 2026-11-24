from __future__ import annotations

import hmac
import logging
from urllib.parse import urlsplit

from flask import Blueprint, Flask, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_user, logout_user
from werkzeug.wrappers import Response

from app.auth import passwords
from app.auth.forms import ChangePasswordForm, LoginForm
from app.extensions import db, limiter, login_manager
from app.models import User
from app.services import users

bp = Blueprint("auth", __name__)
log = logging.getLogger(__name__)

# Endpoints reachable without signing in.
PUBLIC_ENDPOINTS = {"auth.login", "health.healthz", "health.readyz", "static"}
# Endpoints a user with a temporary password may still use.
PASSWORD_CHANGE_ENDPOINTS = {"auth.change_password", "auth.logout", "static"}

GENERIC_LOGIN_ERROR = "Invalid username or password, or the account is temporarily locked."


@login_manager.user_loader
def load_user(session_id: str) -> User | None:
    user_id, _, fingerprint = session_id.partition(":")
    if not user_id.isdigit():
        return None
    user = db.session.get(User, int(user_id))
    if user is None or not user.is_active:
        return None
    if not hmac.compare_digest(fingerprint, user.password_fingerprint()):
        return None  # password changed since this session was created
    return user


def safe_next_url(target: str | None) -> str:
    """Only follow ``next`` to a path on this site (prevents open redirects)."""
    default = url_for("portal.home")
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return default
    parts = urlsplit(target)
    return default if parts.scheme or parts.netloc else target


def require_login() -> Response | None:
    """Runs before every request: sign-in is required unless the endpoint is public."""
    if request.endpoint is None or request.endpoint in PUBLIC_ENDPOINTS:
        return None
    if not current_user.is_authenticated:
        return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
    if current_user.must_change_password and request.endpoint not in PASSWORD_CHANGE_ENDPOINTS:
        return redirect(url_for("auth.change_password"))
    return None


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def login() -> str | Response:
    if current_user.is_authenticated:
        return redirect(url_for("portal.home"))
    form = LoginForm()
    if form.validate_on_submit():
        result = users.authenticate(form.username.data or "", form.password.data or "")
        if result.user is not None:
            session.clear()  # new session after sign-in (prevents session fixation)
            login_user(result.user)
            session.permanent = True
            log.info("login ok user=%r ip=%s", result.user.username, request.remote_addr)
            return redirect(safe_next_url(request.args.get("next")))
        log.warning("login failed user=%r ip=%s", form.username.data, request.remote_addr)
        flash(GENERIC_LOGIN_ERROR, "error")
    return render_template("auth/login.html", form=form)


@bp.post("/logout")
def logout() -> Response:
    logout_user()
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/account/password", methods=["GET", "POST"])
def change_password() -> str | Response:
    form = ChangePasswordForm()
    user: User = current_user._get_current_object()
    if form.validate_on_submit():
        if not passwords.verify_password(user.password_hash, form.current_password.data or ""):
            flash("The current password is wrong.", "error")
        else:
            try:
                users.set_password(user, form.new_password.data or "", must_change=False)
            except users.UserError as exc:
                flash(str(exc), "error")
            else:
                # The session id depends on the password, so sign in again with the new one.
                session.clear()
                login_user(user)
                session.permanent = True
                log.info("password changed user=%r", user.username)
                flash("Your password was changed.", "info")
                return redirect(url_for("portal.home"))
    return render_template("auth/change_password.html", form=form)


def init_app(app: Flask) -> None:
    app.register_blueprint(bp)
    app.before_request(require_login)
