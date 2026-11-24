from __future__ import annotations

from flask_wtf import FlaskForm
from wtforms import SelectField, SubmitField, TextAreaField
from wtforms.validators import Length, Optional

from app.services.tickets import MAX_COMMENT


class StatusForm(FlaskForm):  # type: ignore[misc]
    status = SelectField("New status")
    comment = TextAreaField("Comment", validators=[Optional(), Length(max=MAX_COMMENT)])
    submit = SubmitField("Update ticket")


class AssignForm(FlaskForm):  # type: ignore[misc]
    assignee = SelectField("Assigned to")
    submit = SubmitField("Assign")


class CommentForm(FlaskForm):  # type: ignore[misc]
    text = TextAreaField("Add a comment", validators=[Length(max=MAX_COMMENT)])
    submit = SubmitField("Comment")


class CancelForm(FlaskForm):  # type: ignore[misc]
    comment = TextAreaField("Reason (optional)", validators=[Optional(), Length(max=MAX_COMMENT)])
    submit = SubmitField("Cancel this request")


class QueueFilterForm(FlaskForm):  # type: ignore[misc]
    """GET form: filters are in the URL, so no CSRF token."""

    class Meta:
        csrf = False
