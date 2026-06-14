import base64
from pathlib import Path

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.utils import secure_filename

from . import db
from .face_utils import FaceRegistrationError, identify_face, normalize_and_save_face
from .models import FaceProfile, User


auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


def _allowed_photo(filename):
	return Path(filename).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}


def _extract_image_payload():
	uploaded = request.files.get("face_photo")
	if uploaded and uploaded.filename:
		if not _allowed_photo(uploaded.filename):
			raise FaceRegistrationError("Upload a PNG, JPG, JPEG, or WEBP image.")
		return uploaded.read(), Path(secure_filename(uploaded.filename)).suffix.lower() or ".png"

	camera_data = request.form.get("camera_image", "")
	if not camera_data:
		raise FaceRegistrationError("Provide a face image from upload or webcam capture.")

	try:
		_, encoded = camera_data.split(",", 1)
		return base64.b64decode(encoded), ".png"
	except (ValueError, base64.binascii.Error) as error:
		raise FaceRegistrationError("The webcam image could not be processed.") from error


@auth_bp.route("/signup", methods=["GET", "POST"])
def signup():
	if current_user.is_authenticated:
		return redirect(url_for("social.feed"))

	if request.method == "POST":
		name = request.form.get("name", "").strip()
		username = request.form.get("username", "").strip().lower()
		email = request.form.get("email", "").strip().lower()
		password = request.form.get("password", "")
		bio = request.form.get("bio", "").strip()

		if not all([name, username, email, password]):
			flash("Name, username, email, and password are required.", "error")
			return render_template("signup.html")

		if User.query.filter_by(email=email).first():
			flash("That email is already registered.", "error")
			return render_template("signup.html")
		if User.query.filter_by(username=username).first():
			flash("That username is already taken.", "error")
			return render_template("signup.html")

		try:
			image_bytes, extension = _extract_image_payload()
		except FaceRegistrationError as error:
			flash(str(error), "error")
			return render_template("signup.html")

		user = User(name=name, username=username, email=email, bio=bio)
		user.set_password(password)
		db.session.add(user)
		db.session.flush()

		faces_dir = Path(current_app.config["UPLOAD_ROOT"]) / "faces"
		normalized_path = faces_dir / f"user_{user.id}{extension}"

		try:
			normalize_and_save_face(image_bytes, normalized_path)
		except FaceRegistrationError as error:
			db.session.rollback()
			flash(str(error), "error")
			return render_template("signup.html")

		relative_face_path = normalized_path.relative_to(Path(current_app.root_path) / "static")
		user.profile_image = str(relative_face_path).replace("\\", "/")
		db.session.add(FaceProfile(user_id=user.id, image_path=str(normalized_path)))
		db.session.commit()
		login_user(user)
		flash("Account created. Your face profile is now enabled.", "success")
		return redirect(url_for("social.feed"))

	return render_template("signup.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
	if current_user.is_authenticated:
		return redirect(url_for("social.feed"))

	if request.method == "POST":
		email = request.form.get("email", "").strip().lower()
		password = request.form.get("password", "")
		user = User.query.filter_by(email=email).first()

		if user and user.check_password(password):
			if user.is_suspended:
				flash("Your account has been suspended.", "error")
				return render_template("login.html")
			login_user(user)
			flash("Welcome back.", "success")
			return redirect(url_for("social.feed"))

		flash("Invalid email or password.", "error")

	return render_template("login.html")


@auth_bp.route("/face-login", methods=["GET", "POST"])
def face_login():
	if current_user.is_authenticated:
		return redirect(url_for("social.feed"))

	if request.method == "POST":
		try:
			image_bytes, _ = _extract_image_payload()
			user, confidence = identify_face(image_bytes, current_app.config["FACE_LOGIN_CONFIDENCE"])
		except FaceRegistrationError as error:
			flash(str(error), "error")
			return render_template("face_login.html")

		if user is None:
			flash(f"Face not recognized. Confidence was {confidence:.2f}.", "error")
			return render_template("face_login.html")
		if user.is_suspended:
			flash("Your account has been suspended.", "error")
			return render_template("face_login.html")

		login_user(user)
		flash(f"Face login successful for @{user.username}.", "success")
		return redirect(url_for("social.feed"))

	return render_template("face_login.html")


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
	logout_user()
	flash("You have been logged out.", "success")
	return redirect(url_for("auth.login"))