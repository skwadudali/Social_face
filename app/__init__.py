from pathlib import Path

import click
from flask import Flask, flash, redirect, render_template, request, url_for
from flask_login import LoginManager, current_user, logout_user
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect
from sqlalchemy import text
from werkzeug.exceptions import RequestEntityTooLarge


db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = "auth.login"


def _initialize_database(app):
    inspector = inspect(db.engine)
    if "user" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("user")}
        if "name" not in columns:
            db.drop_all()
        if "is_admin" not in columns:
            db.session.execute(text("ALTER TABLE user ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT 0"))
        if "is_suspended" not in columns:
            db.session.execute(text("ALTER TABLE user ADD COLUMN is_suspended BOOLEAN NOT NULL DEFAULT 0"))
        db.session.commit()
    db.create_all()

    from .models import User

    if User.query.filter_by(is_admin=True).first() is None:
        seeded_admin = User.query.order_by(User.joined_at.asc()).first()
        if seeded_admin is None:
            seeded_admin = User(
                name="Platform Admin",
                username="admin",
                email="admin@socialface.local",
                bio="Operations account for SocialFace administration.",
                is_admin=True,
            )
            seeded_admin.set_password("Admin123!")
            db.session.add(seeded_admin)
        else:
            seeded_admin.is_admin = True
        db.session.commit()


def create_app() -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.update(
        SECRET_KEY="dev-secret-key-change-me",
        SQLALCHEMY_DATABASE_URI="sqlite:///socialface.db",
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        MAX_CONTENT_LENGTH=100 * 1024 * 1024,
        UPLOAD_ROOT=str(Path(app.root_path) / "static" / "uploads"),
        FACE_LOGIN_CONFIDENCE=65,
    )

    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    for folder in ("faces", "posts", "profiles"):
        Path(app.config["UPLOAD_ROOT"], folder).mkdir(parents=True, exist_ok=True)

    db.init_app(app)
    login_manager.init_app(app)

    @app.route("/")
    def index():
        from flask_login import current_user
        from flask import redirect, url_for

        if current_user.is_authenticated:
            return redirect(url_for("social.feed"))
        return render_template("landing.html")

    @app.errorhandler(RequestEntityTooLarge)
    def handle_large_upload(_error):
        flash("The file is too large. Keep uploads under 100 MB.", "error")
        return render_template("upload_too_large.html"), 413

    @app.before_request
    def enforce_suspension():
        allowed_endpoints = {"auth.login", "auth.logout", "auth.face_login", "auth.signup", "static"}
        if current_user.is_authenticated and getattr(current_user, "is_suspended", False):
            if request.endpoint not in allowed_endpoints:
                logout_user()
                flash("Your account has been suspended.", "error")
                return redirect(url_for("auth.login"))

    from . import models  # noqa: F401
    from .admin import admin_bp
    from .auth import auth_bp
    from .social import social_bp

    app.register_blueprint(admin_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(social_bp)

    @app.cli.command("promote-admin")
    @click.argument("identifier")
    def promote_admin_command(identifier):
        """Promote an existing user to admin by username or email."""
        from .models import User

        lookup = identifier.strip().lower()
        user = User.query.filter(
            db.or_(db.func.lower(User.username) == lookup, db.func.lower(User.email) == lookup)
        ).first()

        if user is None:
            raise click.ClickException(f"No user found for '{identifier}'.")

        user.is_admin = True
        user.is_suspended = False
        db.session.commit()
        click.echo(f"Admin access granted to @{user.username} (id={user.id}).")

    @app.cli.command("set-password")
    @click.argument("identifier")
    @click.argument("new_password")
    def set_password_command(identifier, new_password):
        """Set a user's password by username or email."""
        from .models import User

        lookup = identifier.strip().lower()
        user = User.query.filter(
            db.or_(db.func.lower(User.username) == lookup, db.func.lower(User.email) == lookup)
        ).first()

        if user is None:
            raise click.ClickException(f"No user found for '{identifier}'.")

        user.set_password(new_password)
        user.is_suspended = False
        db.session.commit()
        click.echo(f"Password updated for @{user.username} (id={user.id}).")

    with app.app_context():
        _initialize_database(app)

    return app