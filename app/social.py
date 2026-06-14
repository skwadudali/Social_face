import base64
from datetime import datetime
from pathlib import Path

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename

from . import db
from .face_utils import FaceRegistrationError, normalize_and_save_face
from .models import Comment, ConnectionRequest, FaceProfile, Message, Post, User


social_bp = Blueprint("social", __name__)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv"}


def _save_upload(uploaded_file, folder, filename_stem, allowed_extensions):
	if not uploaded_file or not uploaded_file.filename:
		return None

	filename = secure_filename(uploaded_file.filename)
	extension = Path(filename).suffix.lower()
	if extension not in allowed_extensions:
		return None

	destination = Path(current_app.config["UPLOAD_ROOT"]) / folder / f"{filename_stem}{extension}"
	destination.parent.mkdir(parents=True, exist_ok=True)
	uploaded_file.save(destination)
	return str(destination.relative_to(Path(current_app.root_path) / "static")).replace("\\", "/")


def _connected_users(user):
	requests = ConnectionRequest.query.filter(
		ConnectionRequest.status == "accepted",
		db.or_(ConnectionRequest.sender_id == user.id, ConnectionRequest.receiver_id == user.id),
	).all()

	user_ids = []
	for connection in requests:
		other_id = connection.receiver_id if connection.sender_id == user.id else connection.sender_id
		user_ids.append(other_id)

	if not user_ids:
		return []
	return User.query.filter(User.id.in_(user_ids)).order_by(User.username.asc()).all()


@social_bp.route("/feed", methods=["GET", "POST"])
@login_required
def feed():
	if request.method == "POST":
		body = request.form.get("body", "").strip()
		media = request.files.get("media")
		media_filename = None
		media_type = "text"

		if media and media.filename:
			extension = Path(secure_filename(media.filename)).suffix.lower()
			if extension in IMAGE_EXTENSIONS:
				media_type = "image"
				media_filename = _save_upload(media, "posts", f"post_{current_user.id}_{int(datetime.utcnow().timestamp())}", IMAGE_EXTENSIONS)
			elif extension in VIDEO_EXTENSIONS:
				media_type = "video"
				media_filename = _save_upload(media, "posts", f"post_{current_user.id}_{int(datetime.utcnow().timestamp())}", VIDEO_EXTENSIONS)
			else:
				flash("Upload an image or video file supported by the app.", "error")
				return redirect(url_for("social.feed"))

		if not body and not media_filename:
			flash("Write something or attach media before posting.", "error")
			return redirect(url_for("social.feed"))

		post = Post(user_id=current_user.id, body=body, media_filename=media_filename, media_type=media_type)
		db.session.add(post)
		db.session.commit()
		flash("Post published.", "success")
		return redirect(url_for("social.feed"))

	posts = Post.query.order_by(Post.created_at.desc()).all()
	suggestions = User.query.filter(User.id != current_user.id).order_by(User.username.asc()).limit(8).all()
	return render_template("feed.html", posts=posts, suggestions=suggestions)


@social_bp.route("/posts/<int:post_id>/comment", methods=["POST"])
@login_required
def add_comment(post_id):
	post = Post.query.get_or_404(post_id)
	body = request.form.get("body", "").strip()
	if not body:
		flash("Comment cannot be empty.", "error")
		return redirect(url_for("social.feed"))

	db.session.add(Comment(user_id=current_user.id, post_id=post.id, body=body))
	db.session.commit()
	flash("Comment added.", "success")
	return redirect(url_for("social.feed"))


@social_bp.route("/u/<username>", methods=["GET", "POST"])
@login_required
def profile(username):
	user = User.query.filter_by(username=username).first_or_404()

	if request.method == "POST":
		if user.id != current_user.id:
			flash("You can only edit your own profile.", "error")
			return redirect(url_for("social.profile", username=username))

		user.name = request.form.get("name", user.name).strip() or user.name
		user.bio = request.form.get("bio", user.bio).strip()
		new_password = request.form.get("new_password", "")
		if new_password:
			user.set_password(new_password)

		profile_photo = request.files.get("profile_photo")
		if profile_photo and profile_photo.filename:
			profile_path = _save_upload(profile_photo, "profiles", f"profile_{user.id}", IMAGE_EXTENSIONS)
			if not profile_path:
				flash("Profile photo must be an image.", "error")
				return redirect(url_for("social.profile", username=username))
			user.profile_image = profile_path

		face_photo = request.files.get("face_photo")
		camera_image = request.form.get("camera_image", "")
		if (face_photo and face_photo.filename) or camera_image:
			try:
				if face_photo and face_photo.filename:
					image_bytes = face_photo.read()
				else:
					image_bytes = camera_image.split(",", 1)[1].encode("utf-8")
					image_bytes = base64.b64decode(image_bytes)

				destination = Path(current_app.config["UPLOAD_ROOT"]) / "faces" / f"user_{user.id}.png"
				normalize_and_save_face(image_bytes, destination)
				face_profile = FaceProfile.query.filter_by(user_id=user.id).first()
				if face_profile is None:
					face_profile = FaceProfile(user_id=user.id, image_path=str(destination))
					db.session.add(face_profile)
				else:
					face_profile.image_path = str(destination)

				if not user.profile_image:
					user.profile_image = str(destination.relative_to(Path(current_app.root_path) / "static")).replace("\\", "/")
			except (FaceRegistrationError, ValueError, IndexError, base64.binascii.Error):
				flash("Face re-registration failed. Use a clear front-facing photo.", "error")
				return redirect(url_for("social.profile", username=username))

		db.session.commit()
		flash("Profile updated.", "success")
		return redirect(url_for("social.profile", username=username))

	posts = Post.query.filter_by(user_id=user.id).order_by(Post.created_at.desc()).all()
	return render_template("profile.html", profile_user=user, posts=posts)


@social_bp.route("/requests")
@login_required
def requests_view():
	incoming = ConnectionRequest.query.filter_by(receiver_id=current_user.id, status="pending").order_by(ConnectionRequest.created_at.desc()).all()
	outgoing = ConnectionRequest.query.filter_by(sender_id=current_user.id, status="pending").order_by(ConnectionRequest.created_at.desc()).all()
	connections = _connected_users(current_user)
	suggestions = User.query.filter(User.id != current_user.id).order_by(User.username.asc()).all()
	return render_template(
		"requests.html",
		incoming=incoming,
		outgoing=outgoing,
		connections=connections,
		suggestions=suggestions,
	)


@social_bp.route("/requests/send/<int:user_id>", methods=["POST"])
@login_required
def send_request(user_id):
	if user_id == current_user.id:
		flash("You cannot send a request to yourself.", "error")
		return redirect(request.referrer or url_for("social.requests_view"))

	target = User.query.get_or_404(user_id)
	if current_user.is_connected_with(target.id):
		flash("You are already connected.", "error")
		return redirect(request.referrer or url_for("social.requests_view"))

	if current_user.pending_request_with(target.id):
		flash("A pending request already exists.", "error")
		return redirect(request.referrer or url_for("social.requests_view"))

	db.session.add(ConnectionRequest(sender_id=current_user.id, receiver_id=target.id))
	db.session.commit()
	flash(f"Request sent to @{target.username}.", "success")
	return redirect(request.referrer or url_for("social.requests_view"))


@social_bp.route("/requests/<int:request_id>/accept", methods=["POST"])
@login_required
def accept_request(request_id):
	connection_request = ConnectionRequest.query.get_or_404(request_id)
	if connection_request.receiver_id != current_user.id:
		flash("You cannot accept that request.", "error")
		return redirect(url_for("social.requests_view"))

	connection_request.status = "accepted"
	connection_request.responded_at = datetime.utcnow()
	db.session.commit()
	flash("Request accepted. Messaging is now enabled.", "success")
	return redirect(url_for("social.requests_view"))


@social_bp.route("/requests/<int:request_id>/reject", methods=["POST"])
@login_required
def reject_request(request_id):
	connection_request = ConnectionRequest.query.get_or_404(request_id)
	if connection_request.receiver_id != current_user.id:
		flash("You cannot reject that request.", "error")
		return redirect(url_for("social.requests_view"))

	connection_request.status = "rejected"
	connection_request.responded_at = datetime.utcnow()
	db.session.commit()
	flash("Request rejected.", "success")
	return redirect(url_for("social.requests_view"))


@social_bp.route("/messages", methods=["GET"])
@login_required
def messages():
	connections = _connected_users(current_user)
	return render_template("messages.html", connections=connections, selected_user=None, messages=[])


@social_bp.route("/messages/<username>", methods=["GET", "POST"])
@login_required
def chat(username):
	other_user = User.query.filter_by(username=username).first_or_404()
	if not current_user.is_connected_with(other_user.id):
		flash("Messaging unlocks only after the request is accepted.", "error")
		return redirect(url_for("social.requests_view"))

	if request.method == "POST":
		body = request.form.get("body", "").strip()
		if body:
			db.session.add(Message(sender_id=current_user.id, receiver_id=other_user.id, body=body))
			db.session.commit()
			return redirect(url_for("social.chat", username=other_user.username))
		flash("Message cannot be empty.", "error")

	thread = Message.query.filter(
		db.or_(
			db.and_(Message.sender_id == current_user.id, Message.receiver_id == other_user.id),
			db.and_(Message.sender_id == other_user.id, Message.receiver_id == current_user.id),
		)
	).order_by(Message.created_at.asc()).all()

	for message in thread:
		if message.receiver_id == current_user.id and message.read_at is None:
			message.read_at = datetime.utcnow()
	db.session.commit()

	connections = _connected_users(current_user)
	return render_template("messages.html", connections=connections, selected_user=other_user, messages=thread)