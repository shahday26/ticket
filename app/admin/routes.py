from __future__ import annotations

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select
from werkzeug.wrappers import Response

from app.admin.forms import CreateUserForm, EditUserForm, ResetPasswordForm
from app.auth.decorators import roles_required
from app.extensions import db
from app.models import Role, User
from app.services import users

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.before_request
@roles_required(Role.ADMIN)
def admin_only() -> None:
    """Every route in this blueprint is for admins."""


def _get_user(user_id: int) -> User:
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    return user


@bp.get("/users")
def user_list() -> str:
    all_users = db.session.scalars(select(User).order_by(User.username)).all()
    return render_template("admin/users.html", users=all_users)


@bp.route("/users/new", methods=["GET", "POST"])
def user_new() -> str | Response:
    form = CreateUserForm()
    if form.validate_on_submit():
        try:
            created = users.create_user(
                username=form.username.data or "",
                full_name=form.full_name.data or "",
                role=Role(form.role.data),
                password=form.password.data or "",
            )
        except users.UserError as exc:
            flash(str(exc), "error")
        else:
            flash(
                f"User {created.username} created. They must change the password at first sign-in.",
                "info",
            )
            return redirect(url_for("admin.user_list"))
    return render_template("admin/user_new.html", form=form)


@bp.route("/users/<int:user_id>", methods=["GET", "POST"])
def user_edit(user_id: int) -> str | Response:
    user = _get_user(user_id)
    form = EditUserForm() if request.method == "POST" else EditUserForm(obj=user)
    if form.validate_on_submit():
        try:
            users.update_user(
                user=user,
                actor=current_user._get_current_object(),
                full_name=form.full_name.data or "",
                role=Role(form.role.data),
                is_active=bool(form.is_active.data),
            )
        except users.UserError as exc:
            flash(str(exc), "error")
        else:
            flash("Saved.", "info")
            return redirect(url_for("admin.user_list"))
    if request.method != "POST":
        form.role.data = user.role.value
    return render_template(
        "admin/user_edit.html", form=form, user=user, reset_form=ResetPasswordForm()
    )


@bp.post("/users/<int:user_id>/reset-password")
def user_reset_password(user_id: int) -> Response:
    user = _get_user(user_id)
    form = ResetPasswordForm()
    if form.validate_on_submit():
        try:
            users.set_password(user, form.password.data or "", must_change=True)
        except users.UserError as exc:
            flash(str(exc), "error")
        else:
            flash(
                f"Password reset for {user.username}. They must change it at next sign-in.", "info"
            )
    else:
        flash("Enter the new temporary password.", "error")
    return redirect(url_for("admin.user_edit", user_id=user.id))
