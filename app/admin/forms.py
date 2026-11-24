from __future__ import annotations

from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, SelectField, StringField, SubmitField
from wtforms.fields import SelectChoice
from wtforms.validators import DataRequired, Length

from app.auth.passwords import MAX_LENGTH
from app.models import Role

ROLE_CHOICES = [SelectChoice(r.value, r.value) for r in Role]


class CreateUserForm(FlaskForm):  # type: ignore[misc]
    username = StringField("Username", validators=[DataRequired(), Length(max=64)])
    full_name = StringField("Full name", validators=[DataRequired(), Length(max=128)])
    role = SelectField("Role", choices=ROLE_CHOICES)
    password = PasswordField(
        "Temporary password", validators=[DataRequired(), Length(max=MAX_LENGTH + 1)]
    )
    submit = SubmitField("Create user")


class EditUserForm(FlaskForm):  # type: ignore[misc]
    full_name = StringField("Full name", validators=[DataRequired(), Length(max=128)])
    role = SelectField("Role", choices=ROLE_CHOICES)
    is_active = BooleanField("Active")
    submit = SubmitField("Save")


class ResetPasswordForm(FlaskForm):  # type: ignore[misc]
    password = PasswordField(
        "New temporary password", validators=[DataRequired(), Length(max=MAX_LENGTH + 1)]
    )
    submit = SubmitField("Reset password")
