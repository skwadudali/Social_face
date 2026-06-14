from datetime import datetime, timedelta
from functools import wraps
from math import ceil
from pathlib import Path

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, or_
from sqlalchemy.orm import aliased

from . import db
from .models import Comment, ConnectionRequest, FaceProfile, Message, Post, User


admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


def admin_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if not current_user.is_authenticated:
            flash("Sign in to continue.", "error")
            return redirect(url_for("auth.login"))
        if not current_user.is_admin:
            flash("Admin access is required.", "error")
            return redirect(url_for("social.feed"))
        return view(*args, **kwargs)

    return wrapped_view


def _int_arg(name, default, minimum=1):
    try:
        return max(int(request.args.get(name, default)), minimum)
    except (TypeError, ValueError):
        return default


def _paginate(query, endpoint, route_values=None, per_page=12):
    page = _int_arg("page", 1)
    total = query.count()
    pages = max(ceil(total / per_page), 1) if total else 1
    if page > pages:
        page = pages

    items = query.offset((page - 1) * per_page).limit(per_page).all()
    params = request.args.to_dict(flat=True)
    route_values = route_values or {}
    page_links = []
    for page_number in range(1, pages + 1):
        link_params = dict(params)
        link_params["page"] = page_number
        page_links.append(
            {
                "number": page_number,
                "url": url_for(endpoint, **route_values, **link_params),
                "current": page_number == page,
            }
        )

    prev_url = None
    next_url = None
    if page > 1:
        prev_params = dict(params)
        prev_params["page"] = page - 1
        prev_url = url_for(endpoint, **route_values, **prev_params)
    if page < pages:
        next_params = dict(params)
        next_params["page"] = page + 1
        next_url = url_for(endpoint, **route_values, **next_params)

    return {
        "items": items,
        "page": page,
        "pages": pages,
        "total": total,
        "has_prev": page > 1,
        "has_next": page < pages,
        "prev_url": prev_url,
        "next_url": next_url,
        "page_links": page_links,
    }


def _delete_file(file_path):
    if not file_path:
        return
    candidate = Path(file_path)
    if not candidate.is_absolute():
        candidate = Path(current_app.root_path) / "static" / candidate
    try:
        candidate.unlink(missing_ok=True)
    except OSError:
        pass


def _face_static_path(face_profile):
    static_root = Path(current_app.root_path) / "static"
    path = Path(face_profile.image_path)
    try:
        return str(path.relative_to(static_root)).replace("\\", "/")
    except ValueError:
        return None


def _ensure_admin_guard(target_user, desired_admin, desired_suspended=False):
    if not target_user.is_admin:
        return True
    if desired_admin and not desired_suspended:
        return True

    active_admin_count = User.query.filter_by(is_admin=True, is_suspended=False).count()
    if active_admin_count <= 1:
        flash("At least one active admin account must remain available.", "error")
        return False
    return True


def _cleanup_user_assets(user):
    _delete_file(user.profile_image)
    for face in user.faces:
        _delete_file(face.image_path)
    for post in user.posts:
        _delete_file(post.media_filename)


@admin_bp.route("/")
@admin_required
def dashboard():
    today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)

    stats = {
        "total_users": User.query.count(),
        "new_users_today": User.query.filter(User.joined_at >= today_start).count(),
        "total_posts": Post.query.count(),
        "total_comments": Comment.query.count(),
        "total_messages": Message.query.count(),
        "pending_requests": ConnectionRequest.query.filter_by(status="pending").count(),
        "total_faces": FaceProfile.query.count(),
    }

    recent_users = User.query.order_by(User.joined_at.desc()).limit(6).all()
    recent_posts = Post.query.order_by(Post.created_at.desc()).limit(5).all()
    top_posters = (
        db.session.query(User, func.count(Post.id).label("post_count"))
        .outerjoin(Post, Post.user_id == User.id)
        .group_by(User.id)
        .order_by(func.count(Post.id).desc(), User.joined_at.desc())
        .limit(5)
        .all()
    )
    unread_messages = Message.query.filter(Message.read_at.is_(None)).order_by(Message.created_at.desc()).limit(6).all()
    recent_threshold = datetime.utcnow() - timedelta(days=1)

    return render_template(
        "admin/dashboard.html",
        active_section="dashboard",
        stats=stats,
        recent_users=recent_users,
        recent_posts=recent_posts,
        top_posters=top_posters,
        unread_messages=unread_messages,
        recent_threshold=recent_threshold,
    )


@admin_bp.route("/users")
@admin_required
def users():
    search_term = request.args.get("q", "").strip()
    status = request.args.get("status", "all")
    sort = request.args.get("sort", "newest")

    query = User.query
    if search_term:
        like = f"%{search_term}%"
        query = query.filter(or_(User.name.ilike(like), User.username.ilike(like), User.email.ilike(like)))

    if status == "admins":
        query = query.filter_by(is_admin=True)
    elif status == "active":
        query = query.filter_by(is_suspended=False)
    elif status == "suspended":
        query = query.filter_by(is_suspended=True)

    order_map = {
        "newest": User.joined_at.desc(),
        "oldest": User.joined_at.asc(),
        "username": User.username.asc(),
        "email": User.email.asc(),
    }
    query = query.order_by(order_map.get(sort, User.joined_at.desc()))
    pagination = _paginate(query, "admin.users")

    return render_template(
        "admin/users.html",
        active_section="users",
        users=pagination["items"],
        pagination=pagination,
        search_term=search_term,
        status=status,
        sort=sort,
    )


@admin_bp.route("/users/<int:user_id>", methods=["GET", "POST"])
@admin_required
def user_detail(user_id):
    user = User.query.get_or_404(user_id)

    if request.method == "POST":
        desired_admin = request.form.get("is_admin") == "on"
        desired_suspended = request.form.get("is_suspended") == "on"
        username = request.form.get("username", user.username).strip().lower()
        email = request.form.get("email", user.email).strip().lower()
        name = request.form.get("name", user.name).strip()

        if not name or not username or not email:
            flash("Name, username, and email are required.", "error")
        elif User.query.filter(User.username == username, User.id != user.id).first():
            flash("That username is already in use.", "error")
        elif User.query.filter(User.email == email, User.id != user.id).first():
            flash("That email is already in use.", "error")
        elif not _ensure_admin_guard(user, desired_admin, desired_suspended):
            return redirect(url_for("admin.user_detail", user_id=user.id))
        else:
            user.name = name
            user.username = username
            user.email = email
            user.bio = request.form.get("bio", "").strip()
            user.is_admin = desired_admin
            user.is_suspended = desired_suspended
            db.session.commit()
            flash("User updated.", "success")
            return redirect(url_for("admin.user_detail", user_id=user.id))

    activity = {
        "posts": Post.query.filter_by(user_id=user.id).count(),
        "comments": Comment.query.filter_by(user_id=user.id).count(),
        "sent_messages": Message.query.filter_by(sender_id=user.id).count(),
        "received_messages": Message.query.filter_by(receiver_id=user.id).count(),
        "connections": ConnectionRequest.query.filter(
            ConnectionRequest.status == "accepted",
            or_(ConnectionRequest.sender_id == user.id, ConnectionRequest.receiver_id == user.id),
        ).count(),
    }
    recent_posts = Post.query.filter_by(user_id=user.id).order_by(Post.created_at.desc()).limit(5).all()

    return render_template(
        "admin/user_detail.html",
        active_section="users",
        managed_user=user,
        activity=activity,
        recent_posts=recent_posts,
    )


@admin_bp.route("/users/<int:user_id>/toggle-suspension", methods=["POST"])
@admin_required
def toggle_user_suspension(user_id):
    user = User.query.get_or_404(user_id)
    if not _ensure_admin_guard(user, user.is_admin, not user.is_suspended):
        return redirect(request.referrer or url_for("admin.users"))
    user.is_suspended = not user.is_suspended
    db.session.commit()
    flash("User suspension updated.", "success")
    return redirect(request.referrer or url_for("admin.users"))


@admin_bp.route("/users/<int:user_id>/delete", methods=["POST"])
@admin_required
def delete_user(user_id):
    user = User.query.get_or_404(user_id)
    if user.id == current_user.id:
        flash("Use another admin account before deleting this one.", "error")
        return redirect(request.referrer or url_for("admin.users"))
    if not _ensure_admin_guard(user, False, True):
        return redirect(request.referrer or url_for("admin.users"))

    _cleanup_user_assets(user)
    db.session.delete(user)
    db.session.commit()
    flash("User deleted.", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/posts")
@admin_required
def posts():
    search_term = request.args.get("q", "").strip()
    media_filter = request.args.get("media", "all")
    sort = request.args.get("sort", "newest")

    query = Post.query.join(User, Post.user_id == User.id)
    if search_term:
        like = f"%{search_term}%"
        query = query.filter(or_(Post.body.ilike(like), User.username.ilike(like), User.name.ilike(like)))
    if media_filter in {"text", "image", "video"}:
        query = query.filter(Post.media_type == media_filter)

    if sort == "oldest":
        query = query.order_by(Post.created_at.asc())
    else:
        query = query.order_by(Post.created_at.desc())

    pagination = _paginate(query, "admin.posts")
    return render_template(
        "admin/posts.html",
        active_section="posts",
        posts=pagination["items"],
        pagination=pagination,
        search_term=search_term,
        media_filter=media_filter,
        sort=sort,
        recent_threshold=datetime.utcnow() - timedelta(days=1),
    )


@admin_bp.route("/posts/<int:post_id>/delete", methods=["POST"])
@admin_required
def delete_post(post_id):
    post = Post.query.get_or_404(post_id)
    _delete_file(post.media_filename)
    db.session.delete(post)
    db.session.commit()
    flash("Post removed.", "success")
    return redirect(request.referrer or url_for("admin.posts"))


@admin_bp.route("/comments")
@admin_required
def comments():
    search_term = request.args.get("q", "").strip()
    sort = request.args.get("sort", "newest")

    query = Comment.query.join(User, Comment.user_id == User.id)
    if search_term:
        like = f"%{search_term}%"
        query = query.filter(or_(Comment.body.ilike(like), User.username.ilike(like), User.name.ilike(like)))

    query = query.order_by(Comment.created_at.asc() if sort == "oldest" else Comment.created_at.desc())
    pagination = _paginate(query, "admin.comments")
    return render_template(
        "admin/comments.html",
        active_section="comments",
        comments=pagination["items"],
        pagination=pagination,
        search_term=search_term,
        sort=sort,
    )


@admin_bp.route("/comments/<int:comment_id>/delete", methods=["POST"])
@admin_required
def delete_comment(comment_id):
    comment = Comment.query.get_or_404(comment_id)
    db.session.delete(comment)
    db.session.commit()
    flash("Comment removed.", "success")
    return redirect(request.referrer or url_for("admin.comments"))


@admin_bp.route("/requests")
@admin_required
def requests_admin():
    search_term = request.args.get("q", "").strip()
    status = request.args.get("status", "all")
    sort = request.args.get("sort", "newest")

    sender = aliased(User)
    receiver = aliased(User)
    query = ConnectionRequest.query.join(sender, ConnectionRequest.sender_id == sender.id).join(receiver, ConnectionRequest.receiver_id == receiver.id)
    if search_term:
        like = f"%{search_term}%"
        query = query.filter(
            or_(
                sender.username.ilike(like),
                sender.name.ilike(like),
                receiver.username.ilike(like),
                receiver.name.ilike(like),
            )
        )
    if status in {"pending", "accepted", "rejected"}:
        query = query.filter(ConnectionRequest.status == status)

    if sort == "responded":
        query = query.order_by(ConnectionRequest.responded_at.desc(), ConnectionRequest.created_at.desc())
    elif sort == "oldest":
        query = query.order_by(ConnectionRequest.created_at.asc())
    else:
        query = query.order_by(ConnectionRequest.created_at.desc())

    pagination = _paginate(query, "admin.requests_admin")
    return render_template(
        "admin/requests.html",
        active_section="requests",
        requests_list=pagination["items"],
        pagination=pagination,
        search_term=search_term,
        status=status,
        sort=sort,
    )


@admin_bp.route("/requests/<int:request_id>/status", methods=["POST"])
@admin_required
def update_request_status(request_id):
    connection_request = ConnectionRequest.query.get_or_404(request_id)
    status = request.form.get("status", "pending")
    if status not in {"pending", "accepted", "rejected"}:
        flash("Invalid request status.", "error")
        return redirect(request.referrer or url_for("admin.requests_admin"))

    connection_request.status = status
    connection_request.responded_at = datetime.utcnow() if status != "pending" else None
    db.session.commit()
    flash("Connection request updated.", "success")
    return redirect(request.referrer or url_for("admin.requests_admin"))


@admin_bp.route("/messages")
@admin_required
def messages():
    search_term = request.args.get("q", "").strip()
    read_filter = request.args.get("read", "all")
    sort = request.args.get("sort", "newest")
    show_body = request.args.get("show") == "body"

    sender = aliased(User)
    receiver = aliased(User)
    query = Message.query.join(sender, Message.sender_id == sender.id).join(receiver, Message.receiver_id == receiver.id)
    if search_term:
        like = f"%{search_term}%"
        filters = [sender.username.ilike(like), sender.name.ilike(like), receiver.username.ilike(like), receiver.name.ilike(like)]
        if show_body:
            filters.append(Message.body.ilike(like))
        query = query.filter(or_(*filters))

    if read_filter == "read":
        query = query.filter(Message.read_at.is_not(None))
    elif read_filter == "unread":
        query = query.filter(Message.read_at.is_(None))

    query = query.order_by(Message.created_at.asc() if sort == "oldest" else Message.created_at.desc())
    pagination = _paginate(query, "admin.messages")
    return render_template(
        "admin/messages.html",
        active_section="messages",
        messages_list=pagination["items"],
        pagination=pagination,
        search_term=search_term,
        read_filter=read_filter,
        sort=sort,
        show_body=show_body,
    )


@admin_bp.route("/messages/<int:message_id>/delete", methods=["POST"])
@admin_required
def delete_message(message_id):
    message = Message.query.get_or_404(message_id)
    db.session.delete(message)
    db.session.commit()
    flash("Message removed.", "success")
    return redirect(request.referrer or url_for("admin.messages"))


@admin_bp.route("/faces")
@admin_required
def faces():
    search_term = request.args.get("q", "").strip()
    health = request.args.get("health", "all")
    sort = request.args.get("sort", "newest")

    query = FaceProfile.query.join(User, FaceProfile.user_id == User.id)
    if search_term:
        like = f"%{search_term}%"
        query = query.filter(or_(User.username.ilike(like), User.name.ilike(like), FaceProfile.image_path.ilike(like)))

    query = query.order_by(FaceProfile.created_at.asc() if sort == "oldest" else FaceProfile.created_at.desc())
    pagination = _paginate(query, "admin.faces")

    face_items = []
    for face in pagination["items"]:
        preview_path = _face_static_path(face)
        file_exists = Path(face.image_path).exists()
        if health == "missing" and file_exists:
            continue
        if health == "healthy" and not file_exists:
            continue
        face_items.append({"record": face, "preview_path": preview_path, "file_exists": file_exists})

    return render_template(
        "admin/faces.html",
        active_section="faces",
        faces=face_items,
        pagination=pagination,
        search_term=search_term,
        health=health,
        sort=sort,
    )


@admin_bp.route("/faces/<int:face_id>/delete", methods=["POST"])
@admin_required
def delete_face(face_id):
    face = FaceProfile.query.get_or_404(face_id)
    preview_path = _face_static_path(face)
    _delete_file(face.image_path)
    if face.user.profile_image == preview_path:
        face.user.profile_image = None
    db.session.delete(face)
    db.session.commit()
    flash("Face profile removed.", "success")
    return redirect(request.referrer or url_for("admin.faces"))