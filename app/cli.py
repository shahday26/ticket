"""Command-line tools, run with ``flask --app app:create_app() <command>``."""

from __future__ import annotations

import click
from flask import Flask

from app.models import Role
from app.services import users


def init_app(app: Flask) -> None:
    @app.cli.command("create-admin")
    @click.option("--username", prompt=True)
    @click.option("--full-name", prompt=True)
    @click.password_option("--password", prompt="Password", help="Prompted if omitted.")
    def create_admin(username: str, full_name: str, password: str) -> None:
        """Create the first admin account (further users are managed in the web UI)."""
        try:
            user = users.create_user(
                username=username,
                full_name=full_name,
                role=Role.ADMIN,
                password=password,
                must_change_password=False,
            )
        except users.UserError as exc:
            raise click.ClickException(str(exc)) from exc
        click.echo(f"Admin '{user.username}' created.")
