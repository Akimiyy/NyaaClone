import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from functools import wraps
from pathlib import Path
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

import click
from flask import (Flask, Response, abort, flash, g, jsonify, redirect,
                   render_template, request, session, url_for)
from flask_sqlalchemy import SQLAlchemy
from flask_wtf import CSRFProtect
from sqlalchemy import event, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from database import apply_search, set_sqlite_pragmas, upgrade_database
from legal import bp as legal_bp
from timezones import TIMEZONES, time_tag
from torrent_parser import TorrentError, human_size, parse_torrent
from uploads_manager import UploadsManager

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = Path(os.environ.get("INSTANCE_DIR", BASE_DIR / "instance")).resolve()
UPLOAD_DIR = Path(os.environ.get("UPLOAD_DIR", BASE_DIR / "uploads")).resolve()
DB_PATH = INSTANCE_DIR / "nyaaclone.db"
INSTANCE_DIR.mkdir(parents=True, exist_ok=True)

CATEGORIES = {
    "anime": "Anime",
    "audio": "Audio",
    "literature": "Literature",
    "live-action": "Live Action",
    "pictures": "Pictures",
    "software": "Software",
}
STATUSES = {
    "normal": "Normal",
    "trusted": "Trusted",
    "remake": "Remake",
    "batch": "Batch",
}
ANONYMOUS = "Anonymous"
PER_PAGE = 25
RSS_ITEMS = 75
XML_UNSAFE = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
COMMENT_COOLDOWN = 15
REPORT_COOLDOWN = 60
MAX_REPORTS_PER_ITEM = 20
USERNAME_RE = re.compile(r"[A-Za-z0-9_-]{3,32}")
POW_BITS = max(1, min(int(os.environ.get("POW_BITS", 16)), 28))
POW_LIFETIME = 600
POW_PURPOSES = ("upload", "register")
IP_LOG_DAYS = 30


def load_secret_key():
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    key_file = INSTANCE_DIR / "secret_key"
    if not key_file.exists():
        key_file.write_text(secrets.token_hex(32), encoding="ascii")
        key_file.chmod(0o600)
    return key_file.read_text(encoding="ascii").strip()


app = Flask(__name__, instance_path=str(INSTANCE_DIR))
app.config.update(
    SECRET_KEY=load_secret_key(),
    SQLALCHEMY_DATABASE_URI=os.environ.get(
        "DATABASE_URL", f"sqlite:///{DB_PATH.as_posix()}"
    ),
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",
    WTF_CSRF_TIME_LIMIT=None,
)


# Only enable behind a reverse proxy that sets these headers itself
if os.environ.get("TRUST_PROXY") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

db = SQLAlchemy(app)
csrf = CSRFProtect(app)
storage = UploadsManager(UPLOAD_DIR)
app.register_blueprint(legal_bp)


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(32, collation="NOCASE"), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    is_trusted = db.Column(db.Boolean, nullable=False, default=False)
    is_mod = db.Column(db.Boolean, nullable=False, default=False)
    is_banned = db.Column(db.Boolean, nullable=False, default=False)


class Item(db.Model):
    __tablename__ = "torrent"

    __table_args__ = {"sqlite_autoincrement": True}

    id = db.Column(db.Integer, primary_key=True)
    info_hash = db.Column(db.String(40), unique=True, nullable=False)
    title = db.Column(db.String(255), nullable=False, index=True)
    category = db.Column(db.String(32), nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default="normal", index=True)
    description = db.deferred(db.Column(db.Text, nullable=False, default=""))
    size = db.Column(db.BigInteger, nullable=False)
    files_json = db.deferred(db.Column(db.Text, nullable=False))
    magnet = db.Column(db.Text, nullable=False)
    seeders = db.Column(db.Integer, nullable=False, default=0)
    leechers = db.Column(db.Integer, nullable=False, default=0)
    last_scraped = db.Column(db.DateTime, index=True)
    downloads = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    uploader = db.Column(db.String(32), nullable=False, default=ANONYMOUS)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    user = db.relationship("User")
    comments = db.relationship("Comment", cascade="all, delete-orphan", passive_deletes=True)
    reports = db.relationship("Report", back_populates="item",
                              cascade="all, delete-orphan", passive_deletes=True)


class Comment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    torrent_id = db.Column(db.Integer, db.ForeignKey("torrent.id", ondelete="CASCADE"),
                           nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)

    author = db.relationship("User")


class Report(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey("torrent.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    reason = db.Column(db.String(500), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    item = db.relationship("Item", back_populates="reports")


class IpBan(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ip = db.Column(db.String(45), unique=True, nullable=False)
    reason = db.Column(db.String(200), nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class PostLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(16), nullable=False)
    item_id = db.Column(db.Integer)
    username = db.Column(db.String(32), nullable=False)
    ip = db.Column(db.String(45), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)


class Setting(db.Model):
    key = db.Column(db.String(40), primary_key=True)
    value = db.Column(db.String(200), nullable=False)


class UsedChallenge(db.Model):
    token = db.Column(db.String(160), primary_key=True)
    expires = db.Column(db.Integer, nullable=False, index=True)


with app.app_context():
    event.listen(db.engine, "connect", set_sqlite_pragmas)
    db.create_all()
    FTS_ENABLED = upgrade_database(DB_PATH, Item.__table__, db.engine.dialect)
    db.engine.dispose()


app.add_template_filter(human_size)


def normalize_ip(value):
    try:
        address = ipaddress.ip_address((value or "").strip())
    except ValueError:
        return None
    return str(getattr(address, "ipv4_mapped", None) or address)


def client_ip():
    return normalize_ip(request.remote_addr) or "unknown"


def log_post(kind, item_id=None, username=None):
    cutoff = utcnow() - timedelta(days=IP_LOG_DAYS)
    PostLog.query.filter(PostLog.created_at < cutoff).delete()
    if username is None:
        username = g.user.username if g.user else ANONYMOUS
    db.session.add(PostLog(kind=kind, item_id=item_id, username=username,
                           ip=client_ip()))


def anonymous_uploads_enabled():
    setting = db.session.get(Setting, "anon_uploads")
    return setting is None or setting.value == "1"


def sign_challenge(purpose, payload):
    return hmac.new(app.config["SECRET_KEY"].encode(),
                    f"pow.{purpose}.{payload}".encode(), hashlib.sha256).hexdigest()


def verify_pow(purpose):
    token = request.form.get("pow_challenge", "")
    nonce = request.form.get("pow_nonce", "")
    parts = token.split(".")
    if len(token) > 160 or len(parts) != 3 or not 1 <= len(nonce) <= 20:
        return False

    expires, salt, signature = parts
    expected = sign_challenge(purpose, f"{expires}.{salt}")
    if not hmac.compare_digest(signature.encode(), expected.encode()):
        return False
    if int(expires) < time.time():
        return False

    digest = hashlib.sha256(f"{token}:{nonce}".encode()).digest()
    if int.from_bytes(digest, "big") >> (256 - POW_BITS):
        return False

    # Each solved challenge works once, across all workers
    UsedChallenge.query.filter(UsedChallenge.expires < time.time()).delete()
    db.session.add(UsedChallenge(token=token, expires=int(expires)))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return False
    return True


POW_FAILED = "The anti-spam check failed. Enable JavaScript and submit again."


def find_user(username):
    user = User.query.filter_by(username=username).first()
    if not user:
        raise click.ClickException("No such user.")
    return user


@app.cli.command("trust")
@click.argument("username")
@click.option("--revoke", is_flag=True)
def trust_user(username, revoke):
    user = find_user(username)
    user.is_trusted = not revoke
    old, new = ("trusted", "normal") if revoke else ("normal", "trusted")
    Item.query.filter_by(user_id=user.id, status=old).update({"status": new})
    db.session.commit()
    click.echo(f"{user.username} is {'no longer' if revoke else 'now'} trusted.")


@app.cli.command("promote-mod")
@click.argument("username")
@click.option("--revoke", is_flag=True)
def promote_mod(username, revoke):
    user = find_user(username)
    user.is_mod = not revoke
    db.session.commit()
    click.echo(f"{user.username} is {'no longer' if revoke else 'now'} a moderator.")


@app.cli.command("unban-ip")
@click.argument("address")
def unban_ip_command(address):
    removed = IpBan.query.filter_by(ip=normalize_ip(address)).delete()
    db.session.commit()
    click.echo("Address unbanned." if removed else "That address is not banned.")


@app.template_filter("localtime")
def localtime(value, show_offset=False):
    return time_tag(value, request.cookies.get("tz"), show_offset)


def current_filters():
    search = (request.args.get("q") or request.args.get("term") or "").strip()[:200]
    category = request.args.get("cat") or request.args.get("c")
    status = request.args.get("status")
    return {
        "q": search or None,
        "cat": category if category in CATEGORIES else None,
        "status": status if status in STATUSES else None,
    }


def filtered_items(filters):
    query = Item.query.options(joinedload(Item.user))
    if filters["cat"]:
        query = query.filter(Item.category == filters["cat"])
    if filters["status"]:
        query = query.filter(Item.status == filters["status"])
    if filters["q"]:
        query = apply_search(query, Item, filters["q"], db.session, FTS_ENABLED)
    return query.order_by(Item.id.desc())


def xml_text(value):
    return escape(XML_UNSAFE.sub("", str(value)))


def rss_feed():
    parts = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<rss version="2.0" xmlns:nyaa="https://nyaa.si/xmlns/nyaa">',
        "<channel>",
        "<title>NyaaClone - Torrent Feed</title>",
        "<description>Latest torrents</description>",
        f"<link>{xml_text(url_for('index', _external=True))}</link>",
    ]

    for item in filtered_items(current_filters()).limit(RSS_ITEMS):
        download_url = url_for("download", item_id=item.id, _external=True)
        view_url = url_for("view", item_id=item.id, _external=True)
        published = format_datetime(
            item.created_at.replace(tzinfo=timezone.utc), usegmt=True)
        fields = {
            "seeders": item.seeders,
            "leechers": item.leechers,
            "downloads": item.downloads,
            "infoHash": item.info_hash,
            "category": CATEGORIES.get(item.category, item.category),
            "size": human_size(item.size),
            "trusted": "Yes" if item.status == "trusted" else "No",
            "remake": "Yes" if item.status == "remake" else "No",
        }
        parts += [
            "<item>",
            f"<title>{xml_text(item.title)}</title>",
            f"<link>{xml_text(download_url)}</link>",
            f'<guid isPermaLink="true">{xml_text(view_url)}</guid>',
            f"<pubDate>{published}</pubDate>",
            *[f"<nyaa:{tag}>{xml_text(value)}</nyaa:{tag}>"
              for tag, value in fields.items()],
            "</item>",
        ]

    parts += ["</channel>", "</rss>"]
    return Response("\n".join(parts), content_type="application/rss+xml; charset=utf-8")


@app.context_processor
def template_globals():
    zone = request.cookies.get("tz")
    filters = current_filters()
    user = g.get("user")
    return {
        "categories": CATEGORIES,
        "statuses": STATUSES,
        "filters": filters,
        "rss_url": url_for("index", page="rss", **filters),
        "timezones": TIMEZONES,
        "selected_tz": zone if zone in TIMEZONES else "auto",
        "pending_reports": Report.query.count() if user and user.is_mod else 0,
    }


@app.before_request
def load_user():
    g.user = None
    if request.endpoint == "static":
        return None

    if "user_id" in session:
        user = db.session.get(User, session["user_id"])
        if user and user.is_banned:
            session.clear()
            flash("This account has been banned.", "danger")
        else:
            g.user = user

    is_mod = g.user is not None and g.user.is_mod
    if (request.method == "POST" and not is_mod
            and IpBan.query.filter_by(ip=client_ip()).first()):
        flash("Your IP address has been banned from posting.", "danger")
        return redirect(url_for("index"))
    return None


@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' https://cdn.jsdelivr.net; "
        "style-src 'self' https://cdn.jsdelivr.net; "
        "font-src 'self' https://cdn.jsdelivr.net; "
        "img-src 'self' data:; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    )
    return response


def mod_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("auth", next=request.path))
        if not g.user.is_mod:
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def safe_next(target):
    if not target or not target.startswith("/") or "\\" in target:
        return url_for("index")
    parts = urlsplit(target)
    if parts.scheme or parts.netloc:
        return url_for("index")
    return target


def go_back():
    return redirect(safe_next(request.form.get("next")))


@app.get("/")
def index():
    if request.args.get("page") == "rss":
        return rss_feed()

    page = max(1, min(request.args.get("page", 1, type=int), 1_000_000))
    pagination = filtered_items(current_filters()).paginate(
        page=page, per_page=PER_PAGE, error_out=False)

    ids = [item.id for item in pagination.items]
    comment_counts = dict(
        db.session.query(Comment.torrent_id, func.count(Comment.id))
        .filter(Comment.torrent_id.in_(ids))
        .group_by(Comment.torrent_id)
        .all()
    )
    return render_template("index.html", pagination=pagination,
                           comment_counts=comment_counts)


@app.get("/pow/<purpose>")
def pow_challenge(purpose):
    if purpose not in POW_PURPOSES:
        abort(404)
    if purpose == "upload" and g.user:
        return jsonify(required=False)

    payload = f"{int(time.time()) + POW_LIFETIME}.{secrets.token_hex(16)}"
    response = jsonify(required=True, bits=POW_BITS,
                       challenge=f"{payload}.{sign_challenge(purpose, payload)}")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/auth", methods=["GET", "POST"])
def auth():
    if g.user:
        return redirect(url_for("index"))

    mode = request.values.get("mode", "login")
    if mode not in ("login", "register"):
        mode = "login"
    next_url = request.values.get("next", "")
    username = ""

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = None
        error = None

        if mode == "register":
            if not USERNAME_RE.fullmatch(username):
                error = "Usernames are 3-32 letters, numbers, underscores or hyphens."
            elif username.lower() == ANONYMOUS.lower():
                error = "That username is reserved."
            elif not 8 <= len(password) <= 128:
                error = "Passwords must be 8-128 characters."
            elif password != request.form.get("confirm", ""):
                error = "Passwords do not match."
            elif not verify_pow("register"):
                error = POW_FAILED
            else:
                user = User(username=username,
                            password_hash=generate_password_hash(password))
                db.session.add(user)
                try:
                    log_post("register", username=username)
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    error = "That username is already taken."
        else:
            user = User.query.filter_by(username=username).first()
            if not user or not check_password_hash(user.password_hash, password):
                error = "Invalid username or password."
            elif user.is_banned:
                error = "This account has been banned."

        if error is None:
            session.clear()
            session["user_id"] = user.id
            flash(f"Welcome, {user.username}.", "success")
            return redirect(safe_next(next_url))
        flash(error, "danger")

    return render_template("auth.html", mode=mode, next_url=next_url, username=username)


@app.get("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("index"))


def upload_status():
    if request.form.get("is_remake"):
        return "remake"
    if request.form.get("is_batch"):
        return "batch"
    return "trusted" if g.user and g.user.is_trusted else "normal"


@app.route("/upload", methods=["GET", "POST"])
def upload():
    if g.user is None and not anonymous_uploads_enabled():
        flash("Anonymous uploads are paused. Log in to upload.", "warning")
        return redirect(url_for("auth", next=url_for("upload")))

    if request.method == "GET":
        return render_template("upload.html")

    def fail(message):
        flash(message, "danger")
        return render_template("upload.html"), 400

    file = request.files.get("torrent")
    title = request.form.get("title", "").strip()
    category = request.form.get("category", "")
    description = request.form.get("description", "").strip()

    if not file or not file.filename:
        return fail("Choose a .torrent file.")
    if category not in CATEGORIES:
        return fail("Choose a category.")
    if len(title) > 255 or len(description) > 4000:
        return fail("The title or description is too long.")
    if g.user is None and not verify_pow("upload"):
        return fail(POW_FAILED)

    data = file.read()
    if not data.startswith(b"d"):
        return fail("That is not a valid torrent file.")
    try:
        meta = parse_torrent(data)
    except TorrentError as exc:
        return fail(str(exc))

    def redirect_duplicate():
        existing = Item.query.filter_by(info_hash=meta["info_hash"]).first()
        if existing:
            flash("This torrent has already been uploaded.", "info")
            return redirect(url_for("view", item_id=existing.id))
        return None

    duplicate = redirect_duplicate()
    if duplicate:
        return duplicate

    item = Item(
        info_hash=meta["info_hash"],
        title=title or meta["name"][:255],
        category=category,
        status=upload_status(),
        description=description,
        size=meta["size"],
        files_json=json.dumps(meta["files"], ensure_ascii=False),
        magnet=meta["magnet"],
        uploader=g.user.username if g.user else ANONYMOUS,
        user_id=g.user.id if g.user else None,
    )
    db.session.add(item)
    try:
        db.session.flush()
        log_post("upload", item.id)
        storage.save(item.info_hash, meta["data"])
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return redirect_duplicate() or fail("The upload could not be saved.")
    except OSError:
        db.session.rollback()
        app.logger.exception("Could not store torrent file")
        return fail("The server could not store the file. Please try again.")

    flash("Torrent uploaded.", "success")
    return redirect(url_for("view", item_id=item.id))


@app.route("/view/<int:item_id>", methods=["GET", "POST"])
def view(item_id):
    item = db.get_or_404(Item, item_id)
    draft = ""

    if request.method == "POST":
        if g.user is None:
            flash("Please log in to comment.", "warning")
            return redirect(url_for("auth", next=request.path))

        draft = request.form.get("body", "").strip()
        wait = COMMENT_COOLDOWN - (time.time() - session.get("last_comment", 0))
        if not 1 <= len(draft) <= 1000:
            flash("Comments must be 1-1000 characters.", "danger")
        elif wait > 0:
            flash(f"Please wait {int(wait) + 1} seconds before commenting again.", "warning")
        else:
            db.session.add(Comment(body=draft, torrent_id=item.id, user_id=g.user.id))
            log_post("comment", item.id)
            db.session.commit()
            session["last_comment"] = time.time()
            return redirect(url_for("view", item_id=item.id, _anchor="comments"))

    comments = (Comment.query.options(joinedload(Comment.author))
                .filter_by(torrent_id=item.id).order_by(Comment.id).all())
    files = json.loads(item.files_json)
    return render_template("view.html", item=item, comments=comments, draft=draft,
                           files=files[:1000], file_count=len(files))


@app.post("/view/<int:item_id>/report")
def report(item_id):
    item = db.get_or_404(Item, item_id)
    reason = request.form.get("reason", "").strip()

    if not 3 <= len(reason) <= 500:
        flash("Report reasons must be 3-500 characters.", "danger")
    elif time.time() - session.get("last_report", 0) < REPORT_COOLDOWN:
        flash("Please wait a minute before sending another report.", "warning")
    else:
        if Report.query.filter_by(item_id=item.id).count() < MAX_REPORTS_PER_ITEM:
            db.session.add(Report(item_id=item.id, reason=reason))
            log_post("report", item.id)
            db.session.commit()
        session["last_report"] = time.time()
        flash("Report sent to the moderators.", "success")
    return redirect(url_for("view", item_id=item.id))


@app.get("/download/<int:item_id>.torrent")
def download(item_id):
    item = db.get_or_404(Item, item_id)
    if not storage.path_for(item.info_hash).is_file():
        abort(404)

    info_hash, title = item.info_hash, item.title
    if request.method == "GET":
        Item.query.filter_by(id=item.id).update({Item.downloads: Item.downloads + 1})
        db.session.commit()

    return storage.send_download(info_hash, title)


@app.post("/delete/<int:item_id>")
def delete(item_id):
    item = db.get_or_404(Item, item_id)
    is_owner = g.user is not None and item.user_id == g.user.id
    if not (is_owner or (g.user and g.user.is_mod)):
        abort(403)

    info_hash = item.info_hash
    db.session.delete(item)
    db.session.commit()
    try:
        storage.delete(info_hash)
    except OSError:
        app.logger.exception("Could not remove torrent file %s", info_hash)

    flash("Torrent deleted.", "success")
    return go_back()


@app.get("/mod")
@mod_required
def mod():
    page = max(1, min(request.args.get("page", 1, type=int), 1_000_000))
    reports = (Report.query.options(joinedload(Report.item)).order_by(Report.id)
               .paginate(page=page, per_page=PER_PAGE, error_out=False))
    comments = (Comment.query.options(joinedload(Comment.author))
                .order_by(Comment.id.desc()).limit(20).all())
    banned = User.query.filter_by(is_banned=True).order_by(User.username).all()
    return render_template("mod.html", reports=reports, comments=comments, banned=banned)


@app.get("/mod/antispam")
@mod_required
def antispam():
    return render_template(
        "mod_antispam.html",
        anon_enabled=anonymous_uploads_enabled(),
        bans=IpBan.query.order_by(IpBan.id.desc()).all(),
        posts=PostLog.query.order_by(PostLog.id.desc()).limit(50).all(),
        my_ip=client_ip(),
        log_days=IP_LOG_DAYS,
    )


@app.post("/mod/antispam/anonymous")
@mod_required
def toggle_anonymous():
    enabled = request.form.get("enabled") == "1"
    db.session.merge(Setting(key="anon_uploads", value="1" if enabled else "0"))
    db.session.commit()
    flash(f"Anonymous uploads {'enabled' if enabled else 'paused'}.", "success")
    return redirect(url_for("antispam"))


@app.post("/mod/antispam/ban")
@mod_required
def ban_ip():
    ip = normalize_ip(request.form.get("ip"))
    reason = request.form.get("reason", "").strip()[:200]

    if not ip:
        flash("Enter a valid IP address.", "danger")
    elif ip == client_ip():
        flash("You cannot ban your own IP address.", "warning")
    elif IpBan.query.filter_by(ip=ip).first():
        flash("That address is already banned.", "info")
    else:
        db.session.add(IpBan(ip=ip, reason=reason))
        db.session.commit()
        flash(f"{ip} has been banned.", "success")
    return redirect(url_for("antispam"))


@app.post("/mod/antispam/unban/<int:ban_id>")
@mod_required
def unban_ip(ban_id):
    db.session.delete(db.get_or_404(IpBan, ban_id))
    db.session.commit()
    flash("Address unbanned.", "success")
    return redirect(url_for("antispam"))


@app.post("/mod/report/<int:report_id>/dismiss")
@mod_required
def dismiss_report(report_id):
    db.session.delete(db.get_or_404(Report, report_id))
    db.session.commit()
    flash("Report dismissed.", "success")
    return go_back()


@app.post("/mod/item/<int:item_id>/status")
@mod_required
def set_status(item_id):
    item = db.get_or_404(Item, item_id)
    status = request.form.get("status")
    if status not in STATUSES:
        abort(400)

    if status == "trusted" and item.user_id is None:
        flash("Anonymous uploads cannot be marked as trusted.", "warning")
    else:
        item.status = status
        db.session.commit()
        flash("Status updated.", "success")
    return go_back()


@app.post("/mod/comment/<int:comment_id>/delete")
@mod_required
def delete_comment(comment_id):
    db.session.delete(db.get_or_404(Comment, comment_id))
    db.session.commit()
    flash("Comment deleted.", "success")
    return go_back()


@app.post("/mod/ban")
@mod_required
def ban_user():
    username = request.form.get("username", "").strip()
    banned = request.form.get("action") != "unban"
    user = User.query.filter_by(username=username).first()

    if not user:
        flash("No such user.", "danger")
    elif banned and user.is_mod:
        flash("Moderators cannot be banned.", "warning")
    else:
        user.is_banned = banned
        db.session.commit()
        flash(f"{user.username} has been {'banned' if banned else 'unbanned'}.", "success")
    return go_back()


ERROR_MESSAGES = {
    400: ("Bad request", "The request could not be processed. Reload the page and try again."),
    403: ("Forbidden", "You do not have permission to do that."),
    404: ("Not found", "The page or torrent you are looking for does not exist."),
    405: ("Method not allowed", "That action is not supported here."),
    413: ("File too large", "Uploads are limited to 2 MiB."),
    500: ("Server error", "Something went wrong on our side."),
}


def handle_error(error):
    code = error.code or 500
    if code == 500:
        db.session.rollback()
    title, message = ERROR_MESSAGES[code]
    return render_template("error.html", code=code, title=title, message=message), code


for status_code in ERROR_MESSAGES:
    app.register_error_handler(status_code, handle_error)


if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=5000,
            debug=os.environ.get("FLASK_DEBUG") == "1")