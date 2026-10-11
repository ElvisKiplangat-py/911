import os
import json
import smtplib
import traceback
import base64
import time
import hashlib
import hmac
import struct
import re
import ipaddress
from collections import defaultdict
from threading import Lock
from functools import wraps
from email.message import EmailMessage
from base64 import b32encode, b32decode, urlsafe_b64encode
from urllib import error as urllib_error
from urllib import request as urllib_request
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


from flask import (
    Flask, render_template,
    request, redirect,
    url_for, flash, jsonify, g, session, abort
)
from flask_sqlalchemy import SQLAlchemy
from flask_bcrypt import Bcrypt
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import inspect as sqlalchemy_inspect, text as sqlalchemy_text

try:
    from flask_limiter import Limiter
    from flask_limiter.util import get_remote_address
except ImportError:
    Limiter = None
    get_remote_address = lambda: request.remote_addr or "unknown"
from flask_login import (
    LoginManager, UserMixin,
    login_user, logout_user,
    login_required, current_user
)
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
import secrets
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

try:
    NAIROBI_TIMEZONE = ZoneInfo("Africa/Nairobi")
except ZoneInfoNotFoundError:
    # Kenya uses EAT (UTC+3) year round; retain the correct offset in slim images
    # that do not include the system IANA timezone database.
    NAIROBI_TIMEZONE = timezone(timedelta(hours=3), name="EAT")

try:
    from authlib.integrations.flask_client import OAuth
except ImportError:
    OAuth = None

try:
    from xai_sdk import Client
    from xai_sdk.chat import user, system
except ImportError:
    Client = None
    user = None
    system = None

# ----------------- LOAD ENV -----------------
load_dotenv()


def env_first(*keys, default=None):
    for key in keys:
        raw_value = os.getenv(key)
        if raw_value is None:
            continue
        value = raw_value.strip()
        if value:
            return value
    return default


def env_bool(*keys, default=False):
    value = env_first(*keys)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_int(*keys, default=0):
    value = env_first(*keys)
    if value is None:
        return default
    try:
        return int(value.strip())
    except ValueError:
        return default


app_env = env_first("APP_ENV", "FLASK_ENV", default="development").strip().lower()
is_production = app_env == "production"
debug_mode = env_bool("FLASK_DEBUG", default=False)
if is_production:
    debug_mode = False

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-key")
if not app.secret_key:
    raise RuntimeError("SECRET_KEY is required")
if is_production and app.secret_key == "dev-secret-key":
    raise RuntimeError("Set a unique SECRET_KEY before running in production")
if is_production and len(app.secret_key) < 32:
    raise RuntimeError("Use a production SECRET_KEY with at least 32 characters")

# ----------------- DATABASE CONFIG -----------------
def normalize_database_uri(uri):
    if not uri:
        return uri
    # Render provides postgres://, but SQLAlchemy needs postgresql://
    if uri.startswith("postgres://"):
        return "postgresql://" + uri[len("postgres://"):]
    # Railway provides mysql://, but SQLAlchemy needs mysql+pymysql://
    if uri.startswith("mysql://"):
        return "mysql+pymysql://" + uri[len("mysql://"):]
    return uri


# Prioritize full database URLs provided by hosting platforms like Render/Railway

database_uri = normalize_database_uri(
    env_first("DATABASE_URL", "SQLALCHEMY_DATABASE_URI", "MYSQL_PUBLIC_URL", "MYSQL_URL")
)

if not database_uri:
    # Prefer Railway-style keys first because MYSQL_HOST can be "db" from local compose.
    db_user = env_first("MYSQLUSER", "MYSQL_USER")
    db_password = env_first("MYSQLPASSWORD", "MYSQL_PASSWORD")
    db_host = env_first("MYSQLHOST", "MYSQL_HOST")
    db_port = env_first("MYSQLPORT", "MYSQL_PORT", default="3306")
    db_name = env_first("MYSQLDATABASE", "MYSQL_DATABASE")

    if is_production and db_host == "db":
        raise RuntimeError(
            "Invalid database host 'db' for production. "
            "Set SQLALCHEMY_DATABASE_URI, MYSQL_PUBLIC_URL, MYSQL_URL, "
            "or MYSQLHOST to your Railway database host."
        )

    missing = [
        name for name, value in (
            ("MYSQLUSER/MYSQL_USER", db_user),
            ("MYSQLPASSWORD/MYSQL_PASSWORD", db_password),
            ("MYSQLHOST/MYSQL_HOST", db_host),
            ("MYSQLDATABASE/MYSQL_DATABASE", db_name),
        ) if not value
    ]
    if missing:
        if is_production:
            raise RuntimeError(f"Missing database environment variables: {', '.join(missing)}")

        os.makedirs(app.instance_path, exist_ok=True)
        database_uri = f"sqlite:///{os.path.join(app.instance_path, 'app-dev.sqlite')}"
    else:
        database_uri = (
            f"mysql+pymysql://{db_user}:{db_password}@{db_host}:{db_port}/{db_name}"
        )

base_url = env_first("BASE_URL")
if not base_url:
    railway_domain = env_first("RAILWAY_PUBLIC_DOMAIN")
    if railway_domain:
        base_url = railway_domain.strip()
        if not base_url.startswith(("http://", "https://")):
            base_url = f"https://{base_url}"
    else:
        base_url = "http://localhost:5000"
base_url = base_url.rstrip("/")

app.config["SQLALCHEMY_DATABASE_URI"] = database_uri
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
    "pool_pre_ping": True,
    "pool_recycle": 280,
}
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["REMEMBER_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = env_bool("SESSION_COOKIE_SECURE", default=is_production)
app.config["REMEMBER_COOKIE_SECURE"] = env_bool("REMEMBER_COOKIE_SECURE", default=is_production)
app.config["GOOGLE_CLIENT_ID"] = env_first("GOOGLE_CLIENT_ID")
app.config["GOOGLE_CLIENT_SECRET"] = env_first("GOOGLE_CLIENT_SECRET")
app.config["GITHUB_CLIENT_ID"] = env_first("GITHUB_CLIENT_ID")
app.config["GITHUB_CLIENT_SECRET"] = env_first("GITHUB_CLIENT_SECRET")
app.config["MPESA_ENV"] = env_first("MPESA_ENV", default="sandbox").lower()
app.config["MPESA_CONSUMER_KEY"] = env_first("MPESA_CONSUMER_KEY", "DARAJA_CONSUMER_KEY")
app.config["MPESA_CONSUMER_SECRET"] = env_first("MPESA_CONSUMER_SECRET", "DARAJA_CONSUMER_SECRET")
app.config["MPESA_SHORTCODE"] = env_first("MPESA_SHORTCODE", "DARAJA_SHORTCODE", default="174379")
app.config["MPESA_PASSKEY"] = env_first("MPESA_PASSKEY", "DARAJA_PASSKEY")
app.config["MPESA_TRANSACTION_TYPE"] = env_first(
    "MPESA_TRANSACTION_TYPE",
    default="CustomerPayBillOnline",
)
app.config["MPESA_ACCOUNT_REFERENCE"] = env_first(
    "MPESA_ACCOUNT_REFERENCE",
    default="SkyViewAgencyDeposit",
)
app.config["MPESA_TRANSACTION_DESC"] = env_first(
    "MPESA_TRANSACTION_DESC",
    default="Wallet deposit",
)
app.config["MPESA_CALLBACK_URL"] = env_first("MPESA_CALLBACK_URL", "DARAJA_CALLBACK_URL")
app.config["MPESA_CALLBACK_TOKEN"] = env_first("MPESA_CALLBACK_TOKEN")
app.config["MPESA_REQUEST_TIMEOUT"] = env_int("MPESA_REQUEST_TIMEOUT", default=20)
app.config["MPESA_MAX_RETRIES"] = max(1, env_int("MPESA_MAX_RETRIES", default=3))
app.config["MPESA_RETRY_DELAY_SECONDS"] = max(0, env_int("MPESA_RETRY_DELAY_SECONDS", default=1))
app.config["COMPANY_LEGAL_NAME"] = env_first("COMPANY_LEGAL_NAME", default="Sky View Agency")
app.config["COMPANY_REGISTRATION_NUMBER"] = env_first("COMPANY_REGISTRATION_NUMBER", default="Certified by the County Government")
app.config["COMPANY_ADDRESS"] = env_first("COMPANY_ADDRESS", default="P.O BOX 10-20200")
app.config["SUPPORT_EMAIL"] = env_first(
    "SUPPORT_EMAIL",
    "MAIL_DEFAULT_SENDER",
    "MAIL_USERNAME",
    default="mymail9115@proton.me",
)
app.config["SUPPORT_PHONE"] = env_first("SUPPORT_PHONE", default="Contact Referee for support")
app.config["SUPPORT_HOURS"] = env_first("SUPPORT_HOURS", default="Monday to Friday, 9:00 AM - 5:00 PM")
app.config["POLICY_LAST_UPDATED"] = env_first("POLICY_LAST_UPDATED", default="July 8, 2026")
app.config["ADMIN_EMAILS"] = env_first("ADMIN_EMAILS", default="")
app.config["TRUST_CLOUDFLARE_IP_HEADER"] = env_bool("TRUST_CLOUDFLARE_IP_HEADER", default=False)
app.config["RATELIMIT_STORAGE_URI"] = env_first(
    "RATELIMIT_STORAGE_URI",
    "REDIS_URL",
    default="memory://",
)
app.config["ADMIN_SESSION_MAX_AGE"] = 30 * 60


def get_client_ip():
    if app.config["TRUST_CLOUDFLARE_IP_HEADER"]:
        cloudflare_ip = request.headers.get("CF-Connecting-IP", "").strip()
        if cloudflare_ip:
            try:
                return str(ipaddress.ip_address(cloudflare_ip))
            except ValueError:
                pass
    return get_remote_address()


if Limiter is None:
    if is_production:
        raise RuntimeError("Install requirements.txt; Flask-Limiter is required in production")

    class LocalDevelopmentLimiter:
        """Process-local development fallback; production uses Flask-Limiter with Redis."""
        def __init__(self):
            self._events = defaultdict(list)
            self._lock = Lock()

        def limit(self, limit_value, key_func=None, methods=None, deduct_when=None, error_message=None, **kwargs):
            match = re.fullmatch(
                r"\s*(\d+)\s+per\s+(?:(\d+)\s+)?(second|minute|hour|day)s?\s*",
                limit_value,
            )
            if not match:
                raise ValueError(f"Unsupported local development rate limit: {limit_value}")
            count = int(match.group(1))
            window_seconds = int(match.group(2) or 1) * {
                "second": 1,
                "minute": 60,
                "hour": 3600,
                "day": 86400,
            }[match.group(3)]

            def decorate(view):
                @wraps(view)
                def wrapped(*args, **inner_kwargs):
                    if methods and request.method not in methods:
                        return view(*args, **inner_kwargs)
                    domain = (key_func or get_client_ip)()
                    bucket = (view.__module__, view.__name__, limit_value, str(domain))
                    now = time.monotonic()
                    with self._lock:
                        events = [stamp for stamp in self._events[bucket] if now - stamp < window_seconds]
                        if len(events) >= count:
                            self._events[bucket] = events
                            abort(429, description=error_message or "Too many requests")
                        events.append(now)
                        self._events[bucket] = events
                    response = view(*args, **inner_kwargs)
                    if deduct_when and not deduct_when(response):
                        with self._lock:
                            events = self._events[bucket]
                            try:
                                events.remove(now)
                            except ValueError:
                                pass
                    return response
                return wrapped
            return decorate

    limiter = LocalDevelopmentLimiter()
    app.logger.warning("Flask-Limiter is unavailable; using process-local development limits")
else:
    limiter = Limiter(
        key_func=get_client_ip,
        app=app,
        default_limits=[],
        meta_limits=["20 per hour"],
        storage_uri=app.config["RATELIMIT_STORAGE_URI"],
        headers_enabled=True,
    )
    if is_production and app.config["RATELIMIT_STORAGE_URI"].startswith("memory://"):
        raise RuntimeError(
            "Production requires shared rate-limit storage. Configure RATELIMIT_STORAGE_URI with Redis; "
            "in-memory limits do not span workers or instances."
        )

if (
    is_production
    and app.config["MPESA_ENV"] == "production"
    and is_mpesa_credentials_configured := bool(
        app.config["MPESA_CONSUMER_KEY"]
        and app.config["MPESA_CONSUMER_SECRET"]
        and app.config["MPESA_SHORTCODE"]
        and app.config["MPESA_PASSKEY"]
    )
    and not app.config["MPESA_CALLBACK_TOKEN"]
):
    raise RuntimeError(
        "Production M-PESA requires MPESA_CALLBACK_TOKEN to authenticate payment callbacks."
    )


db = SQLAlchemy(app)
bcrypt = Bcrypt(app)
oauth = OAuth(app) if OAuth else None

if oauth:
    if app.config["GOOGLE_CLIENT_ID"] and app.config["GOOGLE_CLIENT_SECRET"]:
        oauth.register(
            name="google",
            client_id=app.config["GOOGLE_CLIENT_ID"],
            client_secret=app.config["GOOGLE_CLIENT_SECRET"],
            authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
            access_token_url="https://oauth2.googleapis.com/token",
            userinfo_endpoint="https://openidconnect.googleapis.com/v1/userinfo",
            jwks_uri="https://www.googleapis.com/oauth2/v3/certs",
            client_kwargs={"scope": "openid email profile"},
        )

    if app.config["GITHUB_CLIENT_ID"] and app.config["GITHUB_CLIENT_SECRET"]:
        oauth.register(
            name="github",
            client_id=app.config["GITHUB_CLIENT_ID"],
            client_secret=app.config["GITHUB_CLIENT_SECRET"],
            access_token_url="https://github.com/login/oauth/access_token",
            authorize_url="https://github.com/login/oauth/authorize",
            api_base_url="https://api.github.com/",
            client_kwargs={"scope": "read:user user:email"},
        )

# Custom Jinja2 filter to format timestamp
@app.template_filter('strftime')
def _jinja2_filter_datetime(timestamp, fmt='%Y-%m-%d %H:%M:%S'):
    if timestamp is None:
        return 'N/A'
    # The filter expects a datetime object from SQLAlchemy, but the original
    # instruction specified a unix timestamp. To be safe, we handle both.
    if not isinstance(timestamp, datetime):
        try:
            timestamp = datetime.fromtimestamp(int(timestamp), tz=timezone.utc)
        except (ValueError, TypeError):
            return timestamp  # Return original value if conversion fails
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(NAIROBI_TIMEZONE).strftime(fmt)


# Add security headers to prevent caching
@app.after_request
def add_security_headers(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


@app.errorhandler(429)
def handle_rate_limit_exceeded(error):
    log_security_event("rate_limit_exceeded", reason=getattr(error, "description", "limit_exceeded"))
    message = "Too many requests. Wait a bit and try again."
    if request.is_json or request.accept_mimetypes.best == "application/json":
        return jsonify({"error": message}), 429
    return message, 429


login_manager = LoginManager(app)
login_manager.login_view = "form2"

serializer = URLSafeTimedSerializer(app.secret_key)


def is_admin_user(user=None):
    user = user or current_user
    if not getattr(user, "is_authenticated", False):
        return False
    if str(session.get("control_center_user_id", "")) != str(user.get_id()):
        return False
    authenticated_at = session.get("control_center_authenticated_at")
    if not authenticated_at or time.time() - float(authenticated_at) > app.config["ADMIN_SESSION_MAX_AGE"]:
        return False
    return UserRole.query.filter_by(user_id=user.id, role_name="admin").first() is not None


def user_has_role(user, role):
    if not user:
        return False
    return UserRole.query.filter_by(user_id=user.id, role_name=role).first() is not None


def set_agent_role(user_id, enabled):
    role = UserRole.query.filter_by(user_id=user_id, role_name="agent").first()
    if enabled and role is None:
        db.session.add(UserRole(user_id=user_id, role_name="agent"))
    elif not enabled and role is not None:
        db.session.delete(role)


def configured_admin_emails():
    return {
        email.strip().lower()
        for email in app.config.get("ADMIN_EMAILS", "").split(",")
        if email.strip()
    }


def grant_configured_admin_role(user):
    if user.email.strip().lower() in configured_admin_emails() and not user_has_role(user, "admin"):
        db.session.add(UserRole(user_id=user.id, role_name="admin"))


def log_security_event(event, email="", reason=""):
    safe_email = re.sub(r"[\r\n\t]", "", (email or "").strip().lower())[:254]
    safe_reason = re.sub(r"[\r\n\t]", "", (reason or "").strip())[:160]
    app.logger.warning(
        "security_event=%s ip=%s email=%s path=%s reason=%s",
        event,
        get_client_ip(),
        safe_email or "-",
        request.path,
        safe_reason or "-",
    )


def admin_mfa_cipher():
    encryption_key = urlsafe_b64encode(hashlib.sha256(app.secret_key.encode("utf-8")).digest())
    return Fernet(encryption_key)


def generate_totp_secret():
    return b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def encrypt_admin_mfa_secret(secret):
    return admin_mfa_cipher().encrypt(secret.encode("ascii")).decode("ascii")


def decrypt_admin_mfa_secret(record):
    try:
        return admin_mfa_cipher().decrypt(record.secret_encrypted.encode("ascii")).decode("ascii")
    except (InvalidToken, UnicodeDecodeError, ValueError):
        log_security_event("mfa_secret_decrypt_failed", reason=f"user_id={record.user_id}")
        return None


def totp_value(secret, counter):
    padded_secret = secret + ("=" * ((8 - len(secret) % 8) % 8))
    key = b32decode(padded_secret, casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{binary % 1_000_000:06d}"


def matching_totp_counter(secret, submitted_code):
    code = (submitted_code or "").strip()
    if not re.fullmatch(r"\d{6}", code):
        return None
    current_counter = int(time.time() // 30)
    for counter in (current_counter - 1, current_counter, current_counter + 1):
        if hmac.compare_digest(totp_value(secret, counter), code):
            return counter
    return None


def consume_totp_counter(user_id, counter):
    changed = AdminMFA.query.filter_by(user_id=user_id).filter(
        AdminMFA.last_counter.is_(None) | (AdminMFA.last_counter < counter)
    ).update({AdminMFA.last_counter: counter}, synchronize_session=False)
    db.session.commit()
    return changed == 1


def login_account_rate_key():
    account = request.form.get("email", "").strip().lower()[:254] or "unknown"
    matched_user = User.query.filter(
        (db.func.lower(User.email) == account)
        | (db.func.lower(User.full_name) == account)
    ).first()
    if matched_user:
        account = f"user:{matched_user.id}"
    return f"login-account:{account}"


def is_login_attempt(response):
    return request.form.get("action", "").strip().lower() == "login"


def control_center_account_rate_key():
    account = request.form.get("email", "").strip().lower()[:254] or "unknown"
    return f"control-center-account:{account}"


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            log_security_event("admin_access_denied", reason="not_authenticated")
            return redirect(url_for("control_center"))
        if not user_has_role(current_user, "admin"):
            log_security_event("admin_access_denied", current_user.email, "missing_admin_role")
            abort(403)
        session_user_id = str(session.get("control_center_user_id", ""))
        authenticated_at = session.get("control_center_authenticated_at")
        if session_user_id != str(current_user.id) or not authenticated_at:
            log_security_event("admin_access_denied", current_user.email, "admin_mfa_required")
            return redirect(url_for("control_center"))
        if time.time() - float(authenticated_at) > app.config["ADMIN_SESSION_MAX_AGE"]:
            expired_email = current_user.email
            logout_user()
            session.clear()
            log_security_event("admin_session_expired", expired_email)
            flash("Your admin session expired. Sign in again to continue.", "warning")
            return redirect(url_for("control_center"))
        return view(*args, **kwargs)
    return wrapped


def get_csrf_token():
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def valid_csrf_request():
    expected = session.get("csrf_token", "")
    data = request.get_json(silent=True) or {}
    submitted = (
        request.form.get("csrf_token", "")
        or data.get("csrf_token", "")
        or request.headers.get("X-CSRF-Token", "")
    )
    return bool(expected and submitted and secrets.compare_digest(expected, submitted))


@app.context_processor
def inject_company_profile():
    admin_access = is_admin_user()
    return {
        "is_admin_user": admin_access,
        "pending_withdrawal_count": (
            WithdrawalRequest.query.filter_by(status="pending").count()
            if admin_access else 0
        ),
        "has_agent_role": user_has_role(current_user, "agent") if current_user.is_authenticated else False,
        "csrf_token": get_csrf_token(),
        "company_profile": {
            "legal_name": app.config["COMPANY_LEGAL_NAME"],
            "registration_number": app.config["COMPANY_REGISTRATION_NUMBER"],
            "address": app.config["COMPANY_ADDRESS"],
            "support_email": app.config["SUPPORT_EMAIL"],
            "support_phone": app.config["SUPPORT_PHONE"],
            "support_hours": app.config["SUPPORT_HOURS"],
            "policy_last_updated": app.config["POLICY_LAST_UPDATED"],
        }
    }

# ----------------- MAIL CONFIG -----------------
app.config["MAIL_SERVER"] = env_first("MAIL_SERVER", default="smtp.gmail.com")
app.config["MAIL_PORT"] = env_int("MAIL_PORT", default=587)
app.config["MAIL_USE_TLS"] = env_bool("MAIL_USE_TLS", default=True)
app.config["MAIL_USE_SSL"] = env_bool("MAIL_USE_SSL", default=False)
app.config["MAIL_USERNAME"] = env_first("MAIL_USERNAME")
app.config["MAIL_PASSWORD"] = env_first("MAIL_PASSWORD")
app.config["MAIL_DEFAULT_SENDER"] = env_first("MAIL_DEFAULT_SENDER", "MAIL_USERNAME")
app.config["MAIL_TIMEOUT"] = env_int("MAIL_TIMEOUT", default=8)
app.config["EMAIL_BACKEND"] = env_first("EMAIL_BACKEND")
app.config["RESEND_API_KEY"] = env_first("RESEND_API_KEY")
app.config["RESEND_API_BASE"] = env_first("RESEND_API_BASE", default="https://api.resend.com")
app.config["RESEND_FROM_EMAIL"] = env_first(
    "RESEND_FROM_EMAIL",
    "MAIL_DEFAULT_SENDER",
    "MAIL_USERNAME",
)

if not app.config["EMAIL_BACKEND"]:
    app.config["EMAIL_BACKEND"] = "resend" if app.config["RESEND_API_KEY"] else "smtp"
else:
    app.config["EMAIL_BACKEND"] = app.config["EMAIL_BACKEND"].strip().lower()

if app.config["MAIL_USE_TLS"] and app.config["MAIL_USE_SSL"]:
    raise RuntimeError("MAIL_USE_TLS and MAIL_USE_SSL cannot both be enabled")


def send_reset_email(recipient_email, reset_link):
    subject = "Password Reset Request"
    text_body = (
        "Hi,\n\n"
        "We received a request to reset your password.\n\n"
        "Use this link within 15 minutes:\n"
        f"{reset_link}\n\n"
        "If you didn't request this, ignore this email."
    )
    html_body = f"""
        <html>
            <body style="font-family: Arial, sans-serif; color: #1f2937;">
                <p>Hi,</p>
                <p>We received a request to reset your password.</p>
                <p>This link is valid for 15 minutes.</p>
                <p style="margin: 24px 0;">
                    <a
                        href="{reset_link}"
                        style="
                            display: inline-block;
                            padding: 12px 24px;
                            background-color: #1d4ed8;
                            color: #ffffff;
                            text-decoration: none;
                            border-radius: 4px;
                            border: 1px solid #1e40af;
                            font-weight: bold;
                        "
                    >
                        Reset Password
                    </a>
                </p>
                <p style="font-size: 14px; color: #4b5563;">
                    If the button does not work, paste this link in your browser:
                    <br>
                    <a href="{reset_link}" style="color: #1d4ed8;">{reset_link}</a>
                </p>
                <p>If you didn't request this, ignore this email.</p>
            </body>
        </html>
    """

    backend = app.config["EMAIL_BACKEND"]
    if backend == "resend":
        send_reset_email_via_resend(recipient_email, subject, text_body, html_body)
        return
    if backend == "smtp":
        send_reset_email_via_smtp(recipient_email, subject, text_body, html_body)
        return
    raise RuntimeError("Unsupported EMAIL_BACKEND. Use 'smtp' or 'resend'.")


def send_reset_email_via_smtp(recipient_email, subject, text_body, html_body):
    sender = app.config["MAIL_DEFAULT_SENDER"] or app.config["MAIL_USERNAME"]
    if not sender:
        raise RuntimeError("MAIL_DEFAULT_SENDER or MAIL_USERNAME is required")

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = recipient_email
    message.set_content(text_body)
    message.add_alternative(html_body, subtype="html")

    if app.config["MAIL_USE_SSL"]:
        with smtplib.SMTP_SSL(
            app.config["MAIL_SERVER"],
            app.config["MAIL_PORT"],
            timeout=app.config["MAIL_TIMEOUT"],
        ) as smtp_conn:
            if app.config["MAIL_USERNAME"] and app.config["MAIL_PASSWORD"]:
                smtp_conn.login(app.config["MAIL_USERNAME"], app.config["MAIL_PASSWORD"])
            smtp_conn.send_message(message)
    else:
        with smtplib.SMTP(
            app.config["MAIL_SERVER"],
            app.config["MAIL_PORT"],
            timeout=app.config["MAIL_TIMEOUT"],
        ) as smtp_conn:
            smtp_conn.ehlo()
            if app.config["MAIL_USE_TLS"]:
                smtp_conn.starttls()
                smtp_conn.ehlo()
            if app.config["MAIL_USERNAME"] and app.config["MAIL_PASSWORD"]:
                smtp_conn.login(app.config["MAIL_USERNAME"], app.config["MAIL_PASSWORD"])
            smtp_conn.send_message(message)


def send_reset_email_via_resend(recipient_email, subject, text_body, html_body):
    api_key = app.config["RESEND_API_KEY"]
    sender = app.config["RESEND_FROM_EMAIL"] or app.config["MAIL_DEFAULT_SENDER"] or app.config["MAIL_USERNAME"]
    if not api_key:
        raise RuntimeError("RESEND_API_KEY is required when EMAIL_BACKEND=resend")
    if not sender:
        raise RuntimeError("RESEND_FROM_EMAIL or MAIL_DEFAULT_SENDER is required")

    payload = {
        "from": sender,
        "to": [recipient_email],
        "subject": subject,
        "text": text_body,
        "html": html_body,
    }
    request_body = json.dumps(payload).encode("utf-8")
    request = urllib_request.Request(
        url=f"{app.config['RESEND_API_BASE'].rstrip('/')}/emails",
        data=request_body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
    )

    try:
        with urllib_request.urlopen(request, timeout=app.config["MAIL_TIMEOUT"]) as response:
            status = getattr(response, "status", response.getcode())
            if status >= 400:
                raise RuntimeError(f"Resend API failed with status {status}")
    except urllib_error.HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Resend API HTTP {exc.code}: {error_body[:240]}") from exc
    except urllib_error.URLError as exc:
        raise RuntimeError(f"Resend API network error: {exc.reason}") from exc


def is_email_service_configured():
    backend = app.config["EMAIL_BACKEND"]
    if backend == "smtp":
        return bool(app.config["MAIL_USERNAME"] and app.config["MAIL_PASSWORD"])
    if backend == "resend":
        sender = app.config["RESEND_FROM_EMAIL"] or app.config["MAIL_DEFAULT_SENDER"] or app.config["MAIL_USERNAME"]
        return bool(app.config["RESEND_API_KEY"] and sender)
    return False

#------------M-PESA CONFIGURATION--------
def mpesa_api_base_url():
    if app.config["MPESA_ENV"] == "production":
        return "https://api.safaricom.co.ke"
    return "https://sandbox.safaricom.co.ke"


def mpesa_callback_url():
    configured_url = app.config["MPESA_CALLBACK_URL"]
    if configured_url:
        return configured_url
    return f"{base_url}{url_for('mpesa_callback')}"


def is_mpesa_configured():
    return bool(
        app.config["MPESA_CONSUMER_KEY"]
        and app.config["MPESA_CONSUMER_SECRET"]
        and app.config["MPESA_SHORTCODE"]
        and app.config["MPESA_PASSKEY"]
    )


def normalize_mpesa_phone(phone):
    digits = "".join(ch for ch in (phone or "").strip() if ch.isdigit())
    if digits.startswith("0") and len(digits) == 10:
        return f"254{digits[1:]}"
    if digits.startswith("254") and len(digits) == 12:
        return digits
    if digits.startswith("7") and len(digits) == 9:
        return f"254{digits}"
    raise ValueError("Enter a Valid phone number like 07XXXXXXXX or 2547XXXXXXXX.")


def mpesa_json_request(url, payload=None, headers=None, method="GET", timeout=None, max_retries=None):
    request_body = None
    request_headers = headers.copy() if headers else {}
    if payload is not None:
        request_body = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"

    req = urllib_request.Request(
        url=url,
        data=request_body,
        method=method,
        headers=request_headers,
    )

    timeout = timeout or app.config["MPESA_REQUEST_TIMEOUT"]
    max_retries = max_retries or app.config["MPESA_MAX_RETRIES"]

    for attempt in range(1, max_retries + 1):
        try:
            with urllib_request.urlopen(req, timeout=timeout) as response:
                body = response.read().decode("utf-8")
                return json.loads(body) if body else {}
        except urllib_error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            try:
                details = json.loads(body)
            except json.JSONDecodeError:
                details = {"error": body}
            raise RuntimeError(details.get("errorMessage") or details.get("error") or str(details)) from exc
        except urllib_error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            if attempt < max_retries:
                app.logger.warning(
                    "M-PESA network request failed on attempt %s/%s: %s",
                    attempt,
                    max_retries,
                    reason,
                )
                if app.config["MPESA_RETRY_DELAY_SECONDS"]:
                    time.sleep(app.config["MPESA_RETRY_DELAY_SECONDS"])
                continue

            raise RuntimeError(
                "M-PESA is temporarily unreachable. Please try again later."
            ) from exc

    raise RuntimeError("M-PESA request failed before completion.")


def get_mpesa_access_token():
    credential = (
        f"{app.config['MPESA_CONSUMER_KEY']}:{app.config['MPESA_CONSUMER_SECRET']}"
    ).encode("utf-8")
    basic_token = base64.b64encode(credential).decode("utf-8")
    response = mpesa_json_request(
        f"{mpesa_api_base_url()}/oauth/v1/generate?grant_type=client_credentials",
        headers={"Authorization": f"Basic {basic_token}"},
    )
    access_token = response.get("access_token")
    if not access_token:
        raise RuntimeError("Safaricom did not return an access token.")
    return access_token


def generate_mpesa_password(timestamp):
    password_input = (
        f"{app.config['MPESA_SHORTCODE']}{app.config['MPESA_PASSKEY']}{timestamp}"
    )
    return base64.b64encode(password_input.encode("utf-8")).decode("utf-8")


def initiate_stk_push(payment):
    timestamp = datetime.now(NAIROBI_TIMEZONE).strftime("%Y%m%d%H%M%S")
    payload = {
        "BusinessShortCode": app.config["MPESA_SHORTCODE"],
        "Password": generate_mpesa_password(timestamp),
        "Timestamp": timestamp,
        "TransactionType": app.config["MPESA_TRANSACTION_TYPE"],
        "Amount": payment.amount,
        "PartyA": payment.phone,
        "PartyB": app.config["MPESA_SHORTCODE"],
        "PhoneNumber": payment.phone,
        "CallBackURL": mpesa_callback_url(),
        "AccountReference": (
            "AGENTFEE" if payment.payment_type == "agent_program_fee"
            else app.config["MPESA_ACCOUNT_REFERENCE"]
        ),
        "TransactionDesc": (
            "Agent fee" if payment.payment_type == "agent_program_fee"
            else app.config["MPESA_TRANSACTION_DESC"]
        ),
    }
    access_token = get_mpesa_access_token()
    return mpesa_json_request(
        f"{mpesa_api_base_url()}/mpesa/stkpush/v1/processrequest",
        payload=payload,
        method="POST",
        headers={"Authorization": f"Bearer {access_token}"},
    )


def payment_to_dict(payment):
    return {
        "id": payment.id,
        "amount": payment.amount,
        "phone": payment.phone,
        "payment_type": payment.payment_type,
        "status": payment.status,
        "receipt": payment.mpesa_receipt_number,
        "message": payment.result_description or payment.response_description,
        "created_at": _jinja2_filter_datetime(payment.created_at, "%Y-%m-%d %H:%M"),
    }



# ----------------- USER MODEL -----------------
class User(db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(128), nullable=False)
    reset_token = db.Column(db.String(100), unique=True, nullable=True)
    keys = db.relationship('APIKey', backref='user', lazy=True, cascade="all, delete-orphan")

    def __init__(self, full_name, email, password_hash):
        self.full_name = full_name
        self.email = email
        self.password_hash = password_hash

    def get_id(self):
        return self.id

    @property
    def is_active(self):
        return True

    @property
    def is_authenticated(self):
        return True

    @property
    def is_anonymous(self):
        return False


class UserRole(db.Model):
    __tablename__ = "user_roles"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role_name = db.Column(db.String(32), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (db.UniqueConstraint("user_id", "role_name", name="uq_user_role"),)


class AdminMFA(db.Model):
    __tablename__ = "admin_mfa"
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    secret_encrypted = db.Column(db.String(512), nullable=False)
    verified_at = db.Column(db.DateTime, nullable=True)
    last_counter = db.Column(db.BigInteger, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class OAuthIdentity(db.Model):
    __tablename__ = "oauth_identities"
    id = db.Column(db.Integer, primary_key=True)
    provider = db.Column(db.String(32), nullable=False)
    provider_user_id = db.Column(db.String(255), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    user = db.relationship("User", backref=db.backref("oauth_identities", lazy=True))
    __table_args__ = (
        db.UniqueConstraint("provider", "provider_user_id", name="uq_oauth_identity_provider_user"),
    )


class APIKey(db.Model):
    __tablename__ = 'api_keys'
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(64), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_used_at = db.Column(db.DateTime, nullable=True)

    def __init__(self, user_id):
        self.user_id = user_id
        self.key = secrets.token_hex(32)


class AnalysisHistory(db.Model):
    __tablename__ = 'analysis_history'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    filename = db.Column(db.String(255), nullable=False)
    result = db.Column(db.JSON, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Payment(db.Model):
    __tablename__ = "payments"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    amount = db.Column(db.Integer, nullable=False)
    payment_type = db.Column(db.String(32), nullable=False, default="wallet_deposit", index=True)
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    merchant_request_id = db.Column(db.String(80), nullable=True, index=True)
    checkout_request_id = db.Column(db.String(80), nullable=True, unique=True, index=True)
    response_code = db.Column(db.String(16), nullable=True)
    response_description = db.Column(db.String(255), nullable=True)
    result_code = db.Column(db.Integer, nullable=True)
    result_description = db.Column(db.String(255), nullable=True)
    mpesa_receipt_number = db.Column(db.String(64), nullable=True)
    raw_request = db.Column(db.JSON, nullable=True)
    raw_callback = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class LoanRequest(db.Model):
    __tablename__ = "loan_requests"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = db.Column(db.Integer, nullable=False)
    purpose = db.Column(db.String(40), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    admin_note = db.Column(db.String(500), nullable=True)
    credit_awarded_at = db.Column(db.DateTime, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship("User", foreign_keys=[user_id], backref=db.backref("loan_requests", lazy=True))
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    __table_args__ = (
        db.Index("idx_loan_requests_status_created_at", "status", "created_at"),
    )


class WithdrawalRequest(db.Model):
    __tablename__ = "withdrawal_requests"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = db.Column(db.Integer, nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    admin_note = db.Column(db.String(500), nullable=True)
    payout_reference = db.Column(db.String(100), nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    processed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship("User", foreign_keys=[user_id], backref=db.backref("withdrawal_requests", lazy=True))
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    __table_args__ = (
        db.Index("idx_withdrawal_requests_status_created_at", "status", "created_at"),
    )


class AgentApplication(db.Model):
    __tablename__ = "agent_applications"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    phone = db.Column(db.String(20), nullable=False)
    location = db.Column(db.String(100), nullable=False)
    network = db.Column(db.String(16), nullable=False)
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    fee_payment_id = db.Column(db.Integer, db.ForeignKey("payments.id", ondelete="SET NULL"), nullable=True)
    fee_paid_at = db.Column(db.DateTime, nullable=True)
    admin_note = db.Column(db.String(500), nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship("User", foreign_keys=[user_id], backref=db.backref("agent_application", uselist=False))
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    fee_payment = db.relationship("Payment", foreign_keys=[fee_payment_id])
    __table_args__ = (
        db.Index("idx_agent_applications_status_created_at", "status", "created_at"),
    )


class AgentAppeal(db.Model):
    __tablename__ = "agent_appeals"
    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(
        db.Integer,
        db.ForeignKey("agent_applications.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    appeal_text = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    review_note = db.Column(db.String(500), nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    submitted_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    reviewed_at = db.Column(db.DateTime, nullable=True)

    application = db.relationship(
        "AgentApplication",
        backref=db.backref("appeals", lazy=True, cascade="all, delete-orphan"),
    )
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    __table_args__ = (
        db.Index("idx_agent_appeals_status_submitted_at", "status", "submitted_at"),
    )


class Referral(db.Model):
    __tablename__ = "referrals"
    id = db.Column(db.Integer, primary_key=True)
    referrer_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    referred_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    referral_code_id = db.Column(db.Integer, db.ForeignKey("api_keys.id", ondelete="SET NULL"), nullable=True)
    qualifying_payment_id = db.Column(db.Integer, db.ForeignKey("payments.id", ondelete="SET NULL"), nullable=True, unique=True)
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    qualified_at = db.Column(db.DateTime, nullable=True)

    referrer = db.relationship("User", foreign_keys=[referrer_user_id], backref=db.backref("sent_referrals", lazy=True))
    referred_user = db.relationship("User", foreign_keys=[referred_user_id], backref=db.backref("received_referral", uselist=False))
    referral_code = db.relationship("APIKey")
    qualifying_payment = db.relationship("Payment")


REFERRAL_REWARD_AMOUNT = 1000


class ReferralReward(db.Model):
    __tablename__ = "referral_rewards"
    id = db.Column(db.Integer, primary_key=True)
    referral_id = db.Column(db.Integer, db.ForeignKey("referrals.id", ondelete="CASCADE"), nullable=False)
    recipient_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    recipient_role = db.Column(db.String(16), nullable=False)
    amount = db.Column(db.Integer, nullable=False, default=REFERRAL_REWARD_AMOUNT)
    source_payment_id = db.Column(db.Integer, db.ForeignKey("payments.id", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    referral = db.relationship("Referral", backref=db.backref("rewards", lazy=True, cascade="all, delete-orphan"))
    recipient = db.relationship("User", foreign_keys=[recipient_user_id])
    source_payment = db.relationship("Payment", foreign_keys=[source_payment_id])
    __table_args__ = (
        db.UniqueConstraint("referral_id", "recipient_role", name="uq_referral_reward_role"),
    )


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def get_oauth_client(provider):
    if provider not in {"google", "github"}:
        return None
    if not oauth:
        return None
    return oauth.create_client(provider)


def oauth_redirect_uri(provider):
    return f"{base_url}{url_for('oauth_callback', provider=provider)}"


def social_password_hash():
    return bcrypt.generate_password_hash(secrets.token_urlsafe(32)).decode("utf-8")


def normalize_referral_code(code):
    return "".join(char for char in (code or "").strip().upper() if char.isalnum())


def find_referral_key(code):
    normalized_code = normalize_referral_code(code)
    if len(normalized_code) != 10:
        return None
    referral_key = APIKey.query.filter(APIKey.key.ilike(f"{normalized_code.lower()}%")).first()
    if not referral_key or not UserRole.query.filter_by(
        user_id=referral_key.user_id,
        role_name="agent",
    ).first():
        return None
    return referral_key


def attach_referral(referred_user, referral_key):
    if (
        not referral_key
        or referral_key.user_id == referred_user.id
        or not user_has_role(referral_key.user, "agent")
    ):
        return None
    if Referral.query.filter_by(referred_user_id=referred_user.id).first():
        return None

    referral = Referral(
        referrer_user_id=referral_key.user_id,
        referred_user_id=referred_user.id,
        referral_code_id=referral_key.id,
    )
    db.session.add(referral)
    referral_key.last_used_at = datetime.utcnow()
    return referral


def award_first_deposit_referral_rewards(payment):
    if payment.payment_type != "wallet_deposit" or payment.status != "paid":
        return False
    referral = (
        Referral.query.filter_by(referred_user_id=payment.user_id)
        .with_for_update()
        .first()
    )
    if not referral or referral.status == "rewarded":
        return False

    referral.status = "rewarded"
    referral.qualifying_payment_id = payment.id
    referral.qualified_at = datetime.utcnow()
    db.session.add_all([
        ReferralReward(
            referral_id=referral.id,
            recipient_user_id=referral.referrer_user_id,
            recipient_role="referrer",
            amount=REFERRAL_REWARD_AMOUNT,
            source_payment_id=payment.id,
        ),
        ReferralReward(
            referral_id=referral.id,
            recipient_user_id=referral.referred_user_id,
            recipient_role="referred",
            amount=REFERRAL_REWARD_AMOUNT,
            source_payment_id=payment.id,
        ),
    ])
    return True


def referral_reward_balance(user_id):
    total = (
        db.session.query(db.func.coalesce(db.func.sum(ReferralReward.amount), 0))
        .filter_by(recipient_user_id=user_id)
        .scalar()
    )
    return int(total or 0)


def get_verified_google_profile(client):
    token = client.authorize_access_token()
    profile = token.get("userinfo") or client.get("userinfo").json()
    email = (profile.get("email") or "").strip().lower()
    if not email or not profile.get("email_verified"):
        raise ValueError("Google did not return a verified email address.")
    return {
        "provider_user_id": str(profile.get("sub", "")),
        "email": email,
        "name": (profile.get("name") or email.split("@")[0]).strip(),
    }


def get_verified_github_profile(client):
    client.authorize_access_token()
    profile = client.get("user").json()
    emails = client.get("user/emails").json()

    email_record = next(
        (
            item for item in emails
            if item.get("primary") and item.get("verified") and item.get("email")
        ),
        None,
    )
    if not email_record:
        email_record = next(
            (
                item for item in emails
                if item.get("verified") and item.get("email")
            ),
            None,
        )

    email = (email_record.get("email") if email_record else "").strip().lower()
    if not email:
        raise ValueError("GitHub did not return a verified email address.")

    return {
        "provider_user_id": str(profile.get("id", "")),
        "email": email,
        "name": (profile.get("name") or profile.get("login") or email.split("@")[0]).strip(),
    }


def login_or_create_social_user(profile, provider, referral_code=""):
    provider_user_id = profile.get("provider_user_id")
    if not provider_user_id:
        raise ValueError(f"{provider.title()} did not return an account identifier.")

    identity = OAuthIdentity.query.filter_by(
        provider=provider,
        provider_user_id=provider_user_id,
    ).first()
    created = False
    if identity:
        user = identity.user
    else:
        # Attach a verified provider identity to an existing account with the same email.
        user = User.query.filter_by(email=profile["email"]).first()
    if not user:
        user = User(
            full_name=profile["name"],
            email=profile["email"],
            password_hash=social_password_hash(),
        )
        db.session.add(user)
        db.session.flush()
        grant_configured_admin_role(user)
        code = find_referral_key(referral_code) if referral_code else None
        if referral_code and not code:
            raise ValueError("That referral code is invalid or expired.")
        if code:
            attach_referral(user, code)
        created = True

    if not identity:
        db.session.add(OAuthIdentity(
            provider=provider,
            provider_user_id=provider_user_id,
            user_id=user.id,
        ))

    db.session.commit()

    login_user(user)
    session.pop("control_center_user_id", None)
    session.pop("control_center_authenticated_at", None)
    session.pop("admin_mfa_setup_user_id", None)
    session.pop("admin_mfa_setup_started_at", None)
    action = "created" if created else "connected"
    flash(f"{provider.title()} account {action}. Welcome, {user.full_name}!", "success")


@app.route("/auth/<provider>")
def oauth_login(provider):
    client = get_oauth_client(provider)
    if not client:
        flash(f"{provider.title()} sign up is not configured yet.", "warning")
        return redirect(url_for("form2"))

    section = request.args.get("section", "register")
    if section not in {"register", "login"}:
        section = "register"
    session["oauth_section"] = section
    session["oauth_referral_code"] = (
        normalize_referral_code(request.args.get("referral_code", ""))
        if section == "register" else ""
    )
    try:
        return client.authorize_redirect(oauth_redirect_uri(provider))
    except Exception as exc:
        app.logger.exception("OAuth redirect failed for %s", provider)
        flash(f"Could not start {provider.title()} sign up: {exc}", "danger")
        return redirect(url_for("form2", next=section))


@app.route("/auth/<provider>/callback")
def oauth_callback(provider):
    client = get_oauth_client(provider)
    if not client:
        flash(f"{provider.title()} sign up is not configured yet.", "warning")
        return redirect(url_for("form2"))

    try:
        if provider == "google":
            profile = get_verified_google_profile(client)
        elif provider == "github":
            profile = get_verified_github_profile(client)
        else:
            flash("Unsupported sign up provider.", "danger")
            return redirect(url_for("form2"))

        login_or_create_social_user(
            profile,
            provider,
            referral_code=session.get("oauth_referral_code", ""),
        )
        session.pop("oauth_section", None)
        session.pop("oauth_referral_code", None)
        return redirect(url_for("dashboard"))
    except Exception as exc:
        app.logger.exception("OAuth callback failed for %s", provider)
        section = session.pop("oauth_section", "register")
        session.pop("oauth_referral_code", None)
        flash(f"Could not complete {provider.title()} sign up: {exc}", "danger")
        return redirect(url_for("form2", next=section))

# ----------------- SINGLE FORM ROUTE -----------------
@app.route("/", methods=["GET", "POST"])
@limiter.limit(
    "10 per 15 minutes",
    key_func=login_account_rate_key,
    methods=["POST"],
    deduct_when=is_login_attempt,
    error_message="Too many login attempts for this account. Please wait and try again.",
)
@limiter.limit(
    "100 per hour",
    key_func=get_client_ip,
    methods=["POST"],
    deduct_when=is_login_attempt,
    error_message="Too many login attempts from this network. Please wait and try again.",
)
def form2():
    if request.method == "POST":
        action = request.form.get("action", "").strip().lower()
        if action not in {"register", "login", "forgot"}:
            flash("Invalid request.", "danger")
            return redirect(url_for("form2"))

        # ----------------- REGISTER -----------------
        if action == "register":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "").strip()
            confirm_password = request.form.get("confirmPassword", "").strip()
            referral_code = normalize_referral_code(request.form.get("referral_code", ""))

            if not name or not email or not password or not confirm_password:
                flash("Name, email, password, and confirm password are required.", "danger")
                return redirect(url_for("form2"))

            if password != confirm_password:
                flash("Passwords do not match.", "danger")
                return redirect(url_for("form2"))

            existing_user = User.query.filter_by(email=email).first()

            if existing_user:
                flash("Account already exists. Please login or reset password.", "warning")
                return redirect(url_for("form2"))

            referral_key = None
            if referral_code:
                referral_key = find_referral_key(referral_code)
                if not referral_key:
                    flash("Referral code is invalid. Please check the code and try again.", "danger")
                    return redirect(url_for("form2", next="register"))

            hashed = bcrypt.generate_password_hash(password).decode("utf-8")
            new_user = User(full_name=name, email=email, password_hash=hashed)
            db.session.add(new_user)
            db.session.flush()
            grant_configured_admin_role(new_user)
            if referral_key:
                attach_referral(new_user, referral_key)
            db.session.commit()

            flash("Account created successfully! Please login.", "success")

        # ----------------- LOGIN -----------------
        elif action == "login":
            identifier = request.form.get("email", "").strip()
            password = request.form.get("password", "").strip()

            if not identifier or not password:
                log_security_event("login_failed", identifier, "missing_credentials")
                flash("Username/email and password are required.", "danger")
                return redirect(url_for("form2"))

            identifier_lower = identifier.lower()
            user = User.query.filter(
                (User.email == identifier_lower) | (User.full_name == identifier)
            ).first()

            if user and bcrypt.check_password_hash(user.password_hash, password):
                login_user(user)
                session.pop("control_center_user_id", None)
                session.pop("control_center_authenticated_at", None)
                session.pop("admin_mfa_setup_user_id", None)
                session.pop("admin_mfa_setup_started_at", None)
                flash(f"Welcome, {user.full_name}!", "success")
                return redirect(url_for("dashboard"))

            log_security_event("login_failed", identifier, "invalid_credentials")
            flash("Invalid credentials", "danger")

        # ----------------- FORGOT PASSWORD -----------------
        elif action == "forgot":
            email = request.form.get("email", "").strip().lower()

            if not email:
                flash("Email is required.", "danger")
                return redirect(url_for("form2"))

            user = User.query.filter_by(email=email).first()

            if not user:
                flash("No account found with this email.", "danger")
                return redirect(url_for("form2"))

            token = serializer.dumps(email, salt="reset-password")
            reset_link = f"{base_url}/reset/{token}"

            if not is_email_service_configured():
                flash("Email service is not configured. Contact support.", "danger")
                return redirect(url_for("form2"))

            user.reset_token = token
            db.session.commit()

            try:
                send_reset_email(email, reset_link)
            except Exception as e:
                app.logger.exception(
                    "Failed to send reset email to %s via %s",
                    email,
                    app.config["EMAIL_BACKEND"],
                )
                try:
                    user.reset_token = None
                    db.session.commit()
                except Exception:
                    app.logger.exception("Failed to clear reset token for %s after mail error", email)

                flash(f"Could not send reset email. The mail server reported an error: {e}", "danger")
                return redirect(url_for("form2"))

            flash("Password reset link sent to your email!", "info")

        return redirect(url_for("form2"))

    section = request.args.get("next", "register")
    if section not in {"register", "login", "forgot"}:
        section = "register"
    return render_template(
        "form2.html",
        section=section,
        referral_code=normalize_referral_code(request.args.get("referral_code", "")),
    )


@app.route("/trust")
def trust_center():
    return render_template("public_info.html", page="trust")


@app.route("/terms")
def terms():
    return render_template("public_info.html", page="terms")


@app.route("/privacy")
def privacy():
    return render_template("public_info.html", page="privacy")


@app.route("/contact")
def contact():
    return render_template("public_info.html", page="contact")


@app.route("/referrals/validate")
def validate_referral_code():
    code = normalize_referral_code(request.args.get("code", ""))
    if not code:
        return jsonify({"valid": False, "message": "Enter a referral code to validate."}), 400

    referral_key = find_referral_key(code)
    if not referral_key:
        return jsonify({"valid": False, "message": "Referral code was not found."}), 404

    return jsonify({
        "valid": True,
        "message": "Referral code is valid.",
        "code": referral_key.key[:10].upper(),
    })


# ----------------- DASHBOARD -----------------
CLAIMABLE_CASHBACK = 5500
DEPOSIT_REQUIREMENT_RATE = 0.40
MINIMUM_LOAN_ACCOUNT_BALANCE = 3500
AGENT_PROGRAM_FEE = 2000
WITHDRAWAL_PACKAGES = (5500, 7500, 10000, 15000, 20000, 25000, 30000, 35000)
WITHDRAWAL_REVIEW_HOURS = 12


def wallet_summary_for_user(user_id):
    paid_total = (
        db.session.query(db.func.coalesce(db.func.sum(Payment.amount), 0))
        .filter(
            Payment.user_id == user_id,
            Payment.payment_type == "wallet_deposit",
            Payment.status == "paid",
        )
        .scalar()
    )
    awarded_loan_total = (
        db.session.query(db.func.coalesce(db.func.sum(LoanRequest.amount), 0))
        .filter(
            LoanRequest.user_id == user_id,
            LoanRequest.status == "approved",
            LoanRequest.credit_awarded_at.isnot(None),
        )
        .scalar()
    )
    withdrawn_total = (
        db.session.query(db.func.coalesce(db.func.sum(WithdrawalRequest.amount), 0))
        .filter(
            WithdrawalRequest.user_id == user_id,
            WithdrawalRequest.status == "paid",
        )
        .scalar()
    )
    reserved_withdrawal_total = (
        db.session.query(db.func.coalesce(db.func.sum(WithdrawalRequest.amount), 0))
        .filter(
            WithdrawalRequest.user_id == user_id,
            WithdrawalRequest.status.in_(("pending", "processing")),
        )
        .scalar()
    )
    account_balance = max(int(paid_total) + int(awarded_loan_total) - int(withdrawn_total), 0)
    available_balance = max(account_balance - int(reserved_withdrawal_total), 0)
    deposit_required = int(CLAIMABLE_CASHBACK * DEPOSIT_REQUIREMENT_RATE)
    amount_needed = max(deposit_required - int(paid_total), 0)
    progress = 100 if deposit_required == 0 else min(100, int((int(paid_total) / deposit_required) * 100))

    return {
        "cashback": CLAIMABLE_CASHBACK,
        "deposit_required": deposit_required,
        "deposit_balance": int(paid_total),
        "loan_credits": int(awarded_loan_total),
        "account_balance": account_balance,
        "available_balance": available_balance,
        "withdrawn_total": int(withdrawn_total),
        "withdrawal_reserved": int(reserved_withdrawal_total),
        "amount_needed": amount_needed,
        "progress": progress,
        "claim_ready": amount_needed == 0,
    }


@app.route("/dashboard")
@login_required
def dashboard():
    recent_payments = (
        Payment.query.filter_by(user_id=current_user.id, payment_type="wallet_deposit")
        .order_by(Payment.created_at.desc())
        .limit(5)
        .all()
    )
    return render_template(
        "dashboard.html",
        current_user=current_user,
        recent_payments=recent_payments,
        wallet=wallet_summary_for_user(current_user.id),
    )


@app.route("/deposit")
@login_required
def deposit():
    payment_attempt = None
    failure_notice = False
    attempt_id = request.args.get("attempt", type=int)

    if attempt_id:
        payment_attempt = Payment.query.filter_by(
            id=attempt_id,
            user_id=current_user.id,
            payment_type="wallet_deposit",
        ).first()
        if payment_attempt and payment_attempt.status == "paid":
            return redirect(url_for("payment_success", payment_id=payment_attempt.id))
        if payment_attempt and payment_attempt.status == "failed":
            payment_attempt = None
            failure_notice = True

    return render_template(
        "deposit.html",
        wallet=wallet_summary_for_user(current_user.id),
        pending_payment=payment_attempt,
        failure_notice=failure_notice,
    )


@app.route("/payments/<int:payment_id>/success")
@login_required
def payment_success(payment_id):
    payment = Payment.query.filter_by(
        id=payment_id,
        user_id=current_user.id,
    ).first_or_404()
    if payment.payment_type != "wallet_deposit":
        return redirect(url_for("agent_program"))
    if payment.status != "paid":
        return redirect(url_for("deposit", attempt=payment.id))
    return render_template("payment_success.html", payment=payment)


@app.route("/wallet/deposits", methods=["POST"])
@login_required
def record_wallet_deposit():
    return start_stk_payment()


def start_stk_payment(payment_type="wallet_deposit", fixed_amount=None):
    if not is_mpesa_configured():
        if payment_type == "agent_program_fee":
            return jsonify({
                "error": "Agent program payments are temporarily unavailable. Please contact support before making a payment."
            }), 503
        return jsonify({
            "error": "M-PESA is not configured. Add MPESA_CONSUMER_KEY, MPESA_CONSUMER_SECRET, MPESA_SHORTCODE, and MPESA_PASSKEY."
        }), 503

    data = request.get_json(silent=True) or request.form

    try:
        phone = normalize_mpesa_phone(data.get("phone"))
        amount = int(fixed_amount if fixed_amount is not None else data.get("amount", 0))
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400

    if fixed_amount is None and amount < 50:
        return jsonify({"error": "Amount must be at least KES 50."}), 400

    if payment_type == "agent_program_fee":
        application = AgentApplication.query.filter_by(user_id=current_user.id).with_for_update().first()
        if not application or application.status != "awaiting_payment" or application.fee_paid_at:
            return jsonify({"error": "Submit your agent application details before paying the program fee."}), 400

        existing_payment = Payment.query.filter_by(
            user_id=current_user.id,
            payment_type="agent_program_fee",
            status="pending",
        ).order_by(Payment.created_at.desc()).first()
        if existing_payment:
            return jsonify({
                "message": "An agent program payment is already awaiting M-PESA confirmation.",
                "payment": payment_to_dict(existing_payment),
            })

    payment = Payment(
        user_id=current_user.id,
        phone=phone,
        amount=amount,
        payment_type=payment_type,
        status="pending",
    )
    db.session.add(payment)
    db.session.commit()

    try:
        response = initiate_stk_push(payment)
    except Exception as exc:
        app.logger.exception("Failed to initiate M-PESA STK Push")
        payment.status = "failed"
        payment.response_description = str(exc)
        db.session.commit()
        return jsonify({"error": str(exc), "payment": payment_to_dict(payment)}), 502

    payment.raw_request = response
    payment.merchant_request_id = response.get("MerchantRequestID")
    payment.checkout_request_id = response.get("CheckoutRequestID")
    payment.response_code = response.get("ResponseCode")
    payment.response_description = response.get("ResponseDescription") or response.get("CustomerMessage")
    if response.get("ResponseCode") != "0":
        payment.status = "failed"
    db.session.commit()

    if payment.status == "failed":
        return jsonify({"error": payment.response_description, "payment": payment_to_dict(payment)}), 400

    return jsonify({
        "message": response.get("CustomerMessage") or "Check your phone and enter your M-PESA PIN.",
        "payment": payment_to_dict(payment),
    })


@app.route("/payments/stk-push", methods=["POST"])
@login_required
def create_stk_payment():
    return start_stk_payment()


def agent_application_rate_key():
    user_id = current_user.get_id() if current_user.is_authenticated else "anonymous"
    return f"agent-application:{user_id}:{get_client_ip()}"


@app.route("/agent-program/fee", methods=["POST"])
@login_required
@limiter.limit("3 per hour", key_func=agent_application_rate_key, methods=["POST"])
@limiter.limit("10 per hour", key_func=get_client_ip, methods=["POST"])
def create_agent_program_fee_payment():
    if not valid_csrf_request():
        return jsonify({"error": "Your session security token expired. Refresh this page and try again."}), 400
    return start_stk_payment(payment_type="agent_program_fee", fixed_amount=AGENT_PROGRAM_FEE)


@app.route("/payments/<int:payment_id>/status")
@login_required
def payment_status(payment_id):
    payment = Payment.query.get_or_404(payment_id)
    if payment.user_id != current_user.id:
        return jsonify({"error": "Payment not found."}), 404
    return jsonify({"payment": payment_to_dict(payment)})


@app.route("/payments/mpesa/callback", methods=["POST"])
def mpesa_callback():
    data = request.get_json(silent=True) or {}

    try:
        stk_callback = data["Body"]["stkCallback"]
        checkout_request_id = stk_callback.get("CheckoutRequestID")
        payment = Payment.query.filter_by(checkout_request_id=checkout_request_id).first()
        if not payment:
            app.logger.warning("M-PESA callback for unknown CheckoutRequestID: %s", checkout_request_id)
            return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"})

        result_code = stk_callback.get("ResultCode")
        if payment.status == "paid" and result_code != 0:
            app.logger.warning(
                "Ignoring non-success callback for already-paid payment %s",
                payment.id,
            )
            return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"})

        payment.result_code = result_code
        payment.result_description = stk_callback.get("ResultDesc")
        payment.raw_callback = data
        payment.status = "paid" if result_code == 0 else "failed"

        for item in stk_callback.get("CallbackMetadata", {}).get("Item", []):
            if item.get("Name") == "MpesaReceiptNumber":
                payment.mpesa_receipt_number = item.get("Value")

        if payment.status == "paid" and payment.payment_type == "wallet_deposit":
            award_first_deposit_referral_rewards(payment)
        elif payment.status == "paid" and payment.payment_type == "agent_program_fee":
            application = AgentApplication.query.filter_by(user_id=payment.user_id).first()
            if application and not application.fee_paid_at:
                application.fee_payment_id = payment.id
                application.fee_paid_at = datetime.utcnow()
                if application.status == "awaiting_payment":
                    application.status = "pending"
                application.admin_note = None

        db.session.commit()
    except Exception:
        db.session.rollback()
        app.logger.exception("Failed to process M-PESA callback")

    return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"})


@app.route("/referral-code", methods=["GET", "POST"])
@login_required
def referral_code():
    has_agent_role = user_has_role(current_user, "agent")
    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)
        if not has_agent_role:
            flash("Referral codes are available to approved Agent Program members.", "warning")
            return redirect(url_for("referral_code"))
        new_key = APIKey.query.filter_by(user_id=current_user.id).order_by(APIKey.created_at.desc()).first()
        if new_key:
            flash("Your referral code is already active. Share it with a new member.", "info")
        else:
            new_key = APIKey(user_id=current_user.id)
            db.session.add(new_key)
            db.session.commit()
            flash(f"Referral code generated: {new_key.key[:10].upper()}", "success")
        return redirect(url_for("referral_code"))

    keys = (
        APIKey.query.filter_by(user_id=current_user.id).order_by(APIKey.created_at.desc()).all()
        if has_agent_role else []
    )
    referrals = (
        Referral.query.filter_by(referrer_user_id=current_user.id)
        .order_by(Referral.created_at.desc())
        .all()
    )
    referral_history = [
        {
            "referral": referral,
            "reward": ReferralReward.query.filter_by(
                referral_id=referral.id,
                recipient_role="referrer",
            ).first(),
        }
        for referral in referrals
    ]
    incoming_referral = Referral.query.filter_by(referred_user_id=current_user.id).first()
    incoming_reward = (
        ReferralReward.query.filter_by(
            referral_id=incoming_referral.id,
            recipient_role="referred",
        ).first()
        if incoming_referral else None
    )
    return render_template(
        "api_keys.html",
        current_user=current_user,
        keys=keys,
        referrals=referrals,
        referral_history=referral_history,
        incoming_referral=incoming_referral,
        incoming_reward=incoming_reward,
        reward_balance=referral_reward_balance(current_user.id),
        qualified_referrals=sum(referral.status == "rewarded" for referral in referrals),
        referral_reward_amount=REFERRAL_REWARD_AMOUNT,
        has_agent_role=has_agent_role,
    )


@app.route("/referral-code/<int:key_id>/delete", methods=["POST"])
@login_required
def delete_referral_code(key_id):
    if not valid_csrf_request():
        abort(400)
    if not user_has_role(current_user, "agent"):
        flash("Only approved agents can manage referral codes.", "warning")
        return redirect(url_for("referral_code"))
    key_to_delete = APIKey.query.get_or_404(key_id)
    if key_to_delete.user_id != current_user.id:
        flash("You do not have permission to remove this referral code.", "danger")
        return redirect(url_for("referral_code"))
    
    if Referral.query.filter_by(referral_code_id=key_to_delete.id).first():
        flash("This code has already been used and is kept active for referral tracking.", "warning")
        return redirect(url_for("referral_code"))

    db.session.delete(key_to_delete)
    db.session.commit()
    flash("Referral code removed.", "success")
    return redirect(url_for("referral_code"))


@app.route("/api-keys", methods=["GET", "POST"])
def legacy_api_keys_redirect():
    return redirect(
        url_for("referral_code"),
        code=301 if request.method == "GET" else 308,
    )


@app.route("/api-keys/<int:key_id>/delete", methods=["POST"])
def legacy_api_key_delete_redirect(key_id):
    return redirect(url_for("delete_referral_code", key_id=key_id), code=308)


try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

# ----------------- CHATBOT ROUTES -----------------

# Initialize a client for model listing, using the OpenAI library
grok_model_client = None
xai_api_key_for_models = env_first("XAI_API_KEY")
if xai_api_key_for_models and OpenAI:
    grok_model_client = OpenAI(
        api_key=xai_api_key_for_models,
        base_url="https://api.x.ai/v1",
        timeout=180,
    )


def get_offline_chat_response(message):
    normalized = message.lower()

    if any(term in normalized for term in ("deposit", "recharge", "top up", "topup")):
        return (
            "Open your wallet dashboard and use Deposit Now to add funds. "
            "Your deposit balance must meet the required amount before cashback can be released."
        )

    if any(term in normalized for term in ("cashback", "claim", "reward", "earning")):
        return (
            "Cashback becomes claimable after your wallet meets the required deposit threshold. "
            "Check the Wallet Overview page for claimable cashback, deposit balance, and amount needed."
        )

    if any(term in normalized for term in ("referral", "refer", "invite", "code")):
        return (
            "Use the Referral Code page to generate your code. Share it with new members and verified activity will count toward referral rewards."
        )

    if any(term in normalized for term in ("login", "register", "account", "password", "reset")):
        return "Use Account Settings for profile details, or the reset password link on the login screen if you cannot access your account."

    return (
        "I can help with deposits, cashback claims, referral codes, withdrawals, and account access. "
        "Tell me which wallet action you are trying to complete."
    )


@app.route("/rewards")
@app.route("/grok-models")
@app.route("/Rewardss")
@login_required
def grok_models():
    return render_template("Rewards.html")


PACKAGE_OPTIONS = {
    "whatsapp-earn": "WhatsApp Earn",
    "authorized-agent": "Authorized Agent",
    "investment-plan": "Investment Plan",
}


@app.route("/packages", methods=["GET", "POST"])
@login_required
def packages():
    if request.method == "POST":
        package_key = request.form.get("package")
        package_name = PACKAGE_OPTIONS.get(package_key)
        if not package_name:
            flash("Choose a valid package before continuing.", "danger")
        else:
            session["selected_package"] = package_name
            flash(f"{package_name} selected. Continue to deposit when ready.", "success")
        return redirect(url_for("packages"))

    return render_template(
        "packages.html",
        selected_package=session.get("selected_package"),
    )


@app.route("/agent-program", methods=["GET", "POST"])
@login_required
@limiter.limit("5 per hour", key_func=agent_application_rate_key, methods=["POST"])
@limiter.limit("30 per hour", key_func=get_client_ip, methods=["POST"])
def agent_program():
    agent_application = AgentApplication.query.filter_by(user_id=current_user.id).first()
    confirmed_payment_id = request.args.get("fee_payment", type=int)
    if (
        request.method == "GET"
        and confirmed_payment_id
        and agent_application
        and agent_application.fee_payment_id == confirmed_payment_id
    ):
        confirmed_payment = Payment.query.filter_by(
            id=confirmed_payment_id,
            user_id=current_user.id,
            payment_type="agent_program_fee",
            status="paid",
        ).first()
        if confirmed_payment:
            flash("KES 2,000 payment confirmed. Your agent application is now in the review queue.", "success")
            return redirect(url_for("agent_program"))

    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)

        phone_input = request.form.get("phone", "").strip()
        location = request.form.get("location", "").strip()
        network = request.form.get("network", "").strip()
        phone = None

        if not phone_input or not location or not network:
            flash("Complete all agent application fields.", "danger")
        elif not re.fullmatch(r"[+0-9()\s-]+", phone_input):
            flash("Enter a valid Kenyan phone number, such as 07XXXXXXXX.", "danger")
        else:
            try:
                phone = normalize_mpesa_phone(phone_input)
            except ValueError as exc:
                flash(str(exc), "danger")

        valid_location = (
            2 <= len(location) <= 100
            and all(character.isalnum() or character in " .,'’/-" for character in location)
        )
        valid_networks = {"1-10", "11-30", "31-plus"}

        if phone and not valid_location:
            flash("Enter a location between 2 and 100 characters using letters, numbers, spaces, or basic punctuation.", "danger")
        elif phone and network not in valid_networks:
            flash("Choose one of the listed monthly referral ranges.", "danger")
        elif phone and valid_location and network in valid_networks:
            if agent_application and agent_application.status in {"approved", "revoked"}:
                message = (
                    "Your agent application is approved. Contact support if your details need to change."
                    if agent_application.status == "approved"
                    else "Your agent program has been revoked. Contact support if you need this decision reviewed."
                )
                flash(message, "warning")
            else:
                was_update = agent_application is not None
                if agent_application is None:
                    agent_application = AgentApplication(user_id=current_user.id)
                    db.session.add(agent_application)
                agent_application.phone = phone
                agent_application.location = location
                agent_application.network = network
                agent_application.status = "pending" if agent_application.fee_paid_at else "awaiting_payment"
                agent_application.admin_note = None
                agent_application.reviewed_by = None
                agent_application.reviewed_at = None
                db.session.commit()
                app.logger.info(
                    "agent_application_submitted user_id=%s application_id=%s updated=%s",
                    current_user.id,
                    agent_application.id,
                    was_update,
                )
                if agent_application.fee_paid_at:
                    flash(
                        "Your updated application has been sent for review within 24 hours." if was_update
                        else "Your agent application has been submitted. We aim to review it within 24 hours.",
                        "success",
                    )
                else:
                    flash("Your details are saved. Pay the KES 2,000 program fee below to submit your application for review.", "info")
        return redirect(url_for("agent_program"))

    appeals = []
    pending_appeal = None
    has_agent_role = user_has_role(current_user, "agent")
    agent_stats = None
    if agent_application:
        appeals = AgentAppeal.query.filter_by(application_id=agent_application.id).order_by(
            AgentAppeal.submitted_at.desc()
        ).all()
        pending_appeal = next((appeal for appeal in appeals if appeal.status == "pending"), None)
    if has_agent_role:
        agent_referrals = Referral.query.filter_by(referrer_user_id=current_user.id)
        agent_stats = {
            "referrals": agent_referrals.count(),
            "qualified": agent_referrals.filter_by(status="rewarded").count(),
            "pending": agent_referrals.filter_by(status="pending").count(),
            "rewards": int(
                db.session.query(db.func.coalesce(db.func.sum(ReferralReward.amount), 0))
                .join(Referral, Referral.id == ReferralReward.referral_id)
                .filter(
                    Referral.referrer_user_id == current_user.id,
                    ReferralReward.recipient_role == "referrer",
                )
                .scalar()
            ),
        }

    latest_fee_payment = (
        Payment.query.filter_by(user_id=current_user.id, payment_type="agent_program_fee")
        .order_by(Payment.created_at.desc())
        .first()
    )

    return render_template(
        "agent_program.html",
        agent_application=agent_application,
        appeals=appeals,
        pending_appeal=pending_appeal,
        has_agent_role=has_agent_role,
        agent_stats=agent_stats,
        agent_program_fee=AGENT_PROGRAM_FEE,
        latest_fee_payment=latest_fee_payment,
    )


def agent_appeal_rate_key():
    user_id = current_user.get_id() if current_user.is_authenticated else "anonymous"
    return f"agent-appeal:{user_id}:{get_client_ip()}"


@app.route("/agent-program/appeal", methods=["POST"])
@login_required
@limiter.limit("3 per day", key_func=agent_appeal_rate_key, methods=["POST"])
@limiter.limit("30 per hour", key_func=get_client_ip, methods=["POST"])
def submit_agent_appeal():
    if not valid_csrf_request():
        abort(400)

    application = AgentApplication.query.filter_by(user_id=current_user.id).first()
    appeal_text = request.form.get("appeal_text", "").strip()

    if not application or application.status != "revoked":
        flash("An appeal is available only for a revoked agent program.", "warning")
    elif len(appeal_text) < 50:
        flash("Please explain your appeal in at least 50 characters.", "danger")
    elif len(appeal_text) > 2000:
        flash("Your appeal must be 2,000 characters or fewer.", "danger")
    elif AgentAppeal.query.filter_by(application_id=application.id, status="pending").first():
        flash("Your appeal is already waiting for review.", "info")
    else:
        appeal = AgentAppeal(application_id=application.id, appeal_text=appeal_text)
        db.session.add(appeal)
        db.session.commit()
        app.logger.info(
            "agent_appeal_submitted user_id=%s application_id=%s appeal_id=%s",
            current_user.id,
            application.id,
            appeal.id,
        )
        flash("Your appeal has been submitted and is pending admin review.", "success")

    return redirect(url_for("agent_program"))


@app.route("/Loans")
@app.route("/loans", methods=["GET", "POST"])
@login_required
def loans():
    wallet = wallet_summary_for_user(current_user.id)
    loan_balance_eligible = wallet["account_balance"] > MINIMUM_LOAN_ACCOUNT_BALANCE
    loan_funding_gap = max(MINIMUM_LOAN_ACCOUNT_BALANCE + 1 - wallet["account_balance"], 0)
    purposes = {
        "business": "Business stock",
        "float": "M-PESA float",
        "emergency": "Emergency expense",
        "other": "Other",
    }
    active_request = (
        LoanRequest.query.filter_by(user_id=current_user.id, status="pending")
        .order_by(LoanRequest.created_at.desc())
        .first()
    )

    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)

        raw_amount = request.form.get("amount", "").strip()
        purpose = request.form.get("purpose", "").strip()
        phone = request.form.get("phone", "").strip()
        try:
            amount = int(raw_amount)
            normalized_phone = normalize_mpesa_phone(phone)
        except (TypeError, ValueError) as exc:
            amount = 0
            normalized_phone = ""
            phone_error = str(exc) if phone else "Enter a contact phone number for this request."
        else:
            phone_error = ""

        if active_request:
            flash("You already have a request waiting for review. You can apply again after it is decided.", "warning")
        elif not loan_balance_eligible:
            flash(
                f"Fund your account until its balance is above KES {MINIMUM_LOAN_ACCOUNT_BALANCE:,}. "
                f"Your current balance is KES {wallet['account_balance']:,}; add at least KES {loan_funding_gap:,} to apply.",
                "warning",
            )
        elif amount < 1000 or amount % 500 != 0 or purpose not in purposes:
            flash("Enter an amount of at least KES 1,000 in KES 500 increments and choose a valid purpose.", "danger")
        elif phone_error:
            flash(phone_error, "danger")
        else:
            loan_request = LoanRequest(
                user_id=current_user.id,
                amount=amount,
                purpose=purpose,
                phone=normalized_phone,
            )
            db.session.add(loan_request)
            db.session.commit()
            flash("Your loan request was submitted. We aim to review it within 24 hours; you can follow its status below.", "success")
        return redirect(url_for("loans"))

    loan_requests = (
        LoanRequest.query.filter_by(user_id=current_user.id)
        .order_by(LoanRequest.created_at.desc())
        .all()
    )
    return render_template(
        "Loans.html",
        wallet=wallet,
        loan_requests=loan_requests,
        active_request=active_request,
        purposes=purposes,
        minimum_loan_account_balance=MINIMUM_LOAN_ACCOUNT_BALANCE,
        loan_balance_eligible=loan_balance_eligible,
        loan_funding_gap=loan_funding_gap,
    )


def withdrawal_request_rate_key():
    user_id = current_user.get_id() if current_user.is_authenticated else "anonymous"
    return f"withdrawal-request:{user_id}:{get_client_ip()}"


@app.route("/withdrawals", methods=["GET", "POST"])
@login_required
@limiter.limit("5 per day", key_func=withdrawal_request_rate_key, methods=["POST"])
@limiter.limit("30 per hour", key_func=get_client_ip, methods=["POST"])
def withdrawals():
    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)

        try:
            amount = int(request.form.get("amount", "0"))
        except (TypeError, ValueError):
            amount = 0
        phone_input = request.form.get("phone", "").strip()
        try:
            phone = normalize_mpesa_phone(phone_input)
            phone_error = ""
        except ValueError as exc:
            phone = ""
            phone_error = str(exc)

        if amount not in WITHDRAWAL_PACKAGES:
            flash("Choose one of the listed withdrawal packages.", "danger")
        elif phone_error:
            flash(phone_error, "danger")
        else:
            # Lock this user's row while checking and reserving funds so parallel requests
            # cannot spend the same available balance twice on databases that support row locks.
            locked_user = User.query.filter_by(id=current_user.id).with_for_update().first()
            wallet = wallet_summary_for_user(current_user.id)
            if not locked_user:
                abort(404)
            if amount > wallet["available_balance"]:
                flash(
                    f"KES {amount:,} is above your available withdrawal balance of KES {wallet['available_balance']:,}.",
                    "warning",
                )
            else:
                withdrawal = WithdrawalRequest(
                    user_id=current_user.id,
                    amount=amount,
                    phone=phone,
                    status="pending",
                )
                db.session.add(withdrawal)
                db.session.commit()
                app.logger.info(
                    "withdrawal_requested request_id=%s user_id=%s amount=%s",
                    withdrawal.id,
                    current_user.id,
                    amount,
                )
                flash(
                    f"Your KES {amount:,} withdrawal request was submitted. We aim to review and process it within 12 hours.",
                    "success",
                )
        return redirect(url_for("withdrawals"))

    withdrawal_requests = (
        WithdrawalRequest.query.filter_by(user_id=current_user.id)
        .order_by(WithdrawalRequest.created_at.desc())
        .limit(50)
        .all()
    )
    deadlines = {
        item.id: item.created_at + timedelta(hours=WITHDRAWAL_REVIEW_HOURS)
        for item in withdrawal_requests
    }
    return render_template(
        "withdrawals.html",
        wallet=wallet_summary_for_user(current_user.id),
        withdrawal_requests=withdrawal_requests,
        withdrawal_packages=WITHDRAWAL_PACKAGES,
        withdrawal_deadlines=deadlines,
        withdrawal_review_hours=WITHDRAWAL_REVIEW_HOURS,
    )


@app.route("/control-center", methods=["GET", "POST"])
@limiter.limit(
    "8 per 15 minutes",
    key_func=control_center_account_rate_key,
    methods=["POST"],
    error_message="Too many admin sign-in attempts for this account. Please wait and try again.",
)
@limiter.limit(
    "30 per 15 minutes",
    key_func=get_client_ip,
    methods=["POST"],
    error_message="Too many admin sign-in attempts from this network. Please wait and try again.",
)
def control_center():
    if request.method == "GET":
        if is_admin_user():
            return redirect(url_for("admin_loans"))
        return render_template("control_center_login.html")

    if not valid_csrf_request():
        abort(400)

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    submitted_code = request.form.get("authenticator_code", "")
    admin_user = User.query.filter_by(email=email).first()
    password_valid = bool(
        admin_user and bcrypt.check_password_hash(admin_user.password_hash, password)
    )
    role_valid = bool(admin_user and user_has_role(admin_user, "admin"))
    if not password_valid or not role_valid:
        reason = "missing_admin_role" if password_valid else "invalid_credentials"
        log_security_event("control_center_login_failed", email, reason)
        flash("Sign-in failed. Check your credentials and admin access.", "danger")
        return render_template("control_center_login.html"), 401

    mfa_record = db.session.get(AdminMFA, admin_user.id)
    mfa_secret = decrypt_admin_mfa_secret(mfa_record) if mfa_record else None
    if not mfa_record:
        mfa_secret = generate_totp_secret()
        mfa_record = AdminMFA(
            user_id=admin_user.id,
            secret_encrypted=encrypt_admin_mfa_secret(mfa_secret),
        )
        db.session.add(mfa_record)
        db.session.commit()
    elif not mfa_secret:
        mfa_secret = generate_totp_secret()
        mfa_record.secret_encrypted = encrypt_admin_mfa_secret(mfa_secret)
        mfa_record.verified_at = None
        mfa_record.last_counter = None
        db.session.commit()

    if not mfa_record.verified_at:
        if current_user.is_authenticated:
            logout_user()
        session.clear()
        session["admin_mfa_setup_user_id"] = admin_user.id
        session["admin_mfa_setup_started_at"] = time.time()
        return redirect(url_for("control_center_setup_mfa"))

    mfa_counter = matching_totp_counter(mfa_secret, submitted_code) if mfa_secret else None
    if (
        not mfa_secret
        or mfa_counter is None
        or not consume_totp_counter(admin_user.id, mfa_counter)
    ):
        log_security_event("control_center_mfa_failed", email, "invalid_or_missing_code")
        flash("Sign-in failed. Check your credentials and authenticator code.", "danger")
        return render_template("control_center_login.html"), 401

    if current_user.is_authenticated:
        logout_user()
    session.clear()
    login_user(admin_user, remember=False, fresh=True)
    session["control_center_user_id"] = admin_user.id
    session["control_center_authenticated_at"] = time.time()
    app.logger.info(
        "security_event=control_center_login_success ip=%s user_id=%s",
        get_client_ip(),
        admin_user.id,
    )
    return redirect(url_for("admin_loans"))


@app.route("/control-center/setup-mfa", methods=["GET", "POST"])
@limiter.limit(
    "10 per 15 minutes",
    key_func=get_client_ip,
    methods=["POST"],
    error_message="Too many authenticator setup attempts. Please wait and try again.",
)
def control_center_setup_mfa():
    setup_user_id = session.get("admin_mfa_setup_user_id")
    setup_started_at = session.get("admin_mfa_setup_started_at", 0)
    if not setup_user_id or time.time() - float(setup_started_at) > 10 * 60:
        session.pop("admin_mfa_setup_user_id", None)
        session.pop("admin_mfa_setup_started_at", None)
        flash("Start admin sign-in again to set up your authenticator.", "warning")
        return redirect(url_for("control_center"))

    admin_user = db.session.get(User, setup_user_id)
    if not admin_user or not user_has_role(admin_user, "admin"):
        session.clear()
        abort(403)

    mfa_record = db.session.get(AdminMFA, admin_user.id)
    if not mfa_record:
        session.clear()
        return redirect(url_for("control_center"))
    if mfa_record.verified_at:
        session.pop("admin_mfa_setup_user_id", None)
        session.pop("admin_mfa_setup_started_at", None)
        return redirect(url_for("control_center"))

    mfa_secret = decrypt_admin_mfa_secret(mfa_record)
    if not mfa_secret:
        mfa_secret = generate_totp_secret()
        mfa_record.secret_encrypted = encrypt_admin_mfa_secret(mfa_secret)
        db.session.commit()
    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)
        mfa_counter = matching_totp_counter(
            mfa_secret,
            request.form.get("authenticator_code", ""),
        )
        if mfa_counter is None or not consume_totp_counter(admin_user.id, mfa_counter):
            log_security_event("control_center_mfa_setup_failed", admin_user.email, "invalid_code")
            flash("That code did not match. Check your authenticator and try again.", "danger")
            return render_template(
                "control_center_mfa_setup.html",
                totp_secret=mfa_secret,
            ), 401
        mfa_record.verified_at = datetime.utcnow()
        db.session.commit()
        session.pop("admin_mfa_setup_user_id", None)
        session.pop("admin_mfa_setup_started_at", None)
        app.logger.info(
            "security_event=control_center_mfa_enabled user_id=%s",
            admin_user.id,
        )
        flash("Authenticator enabled. Sign in again with your password and current code.", "success")
        return redirect(url_for("control_center"))

    return render_template(
        "control_center_mfa_setup.html",
        totp_secret=mfa_secret,
    )


@app.route("/control-center/logout", methods=["POST"])
@limiter.limit("10 per minute", key_func=get_client_ip)
@admin_required
def control_center_logout():
    if not valid_csrf_request():
        abort(400)
    user_id = current_user.id
    logout_user()
    session.clear()
    app.logger.info("security_event=control_center_logout user_id=%s", user_id)
    return redirect(url_for("control_center"))


@app.route("/control-center/loans")
@limiter.limit("120 per hour", key_func=get_client_ip)
@admin_required
def admin_loans():
    selected_status = request.args.get("status", "all").lower()
    valid_statuses = {"all", "pending", "approved", "declined", "revoked"}
    if selected_status not in valid_statuses:
        selected_status = "all"

    query = LoanRequest.query
    if selected_status != "all":
        query = query.filter_by(status=selected_status)

    requests_for_review = query.order_by(
        (LoanRequest.status == "pending").desc(),
        LoanRequest.created_at.desc(),
    ).all()
    counts = {
        "all": LoanRequest.query.count(),
        "pending": LoanRequest.query.filter_by(status="pending").count(),
        "approved": LoanRequest.query.filter_by(status="approved").count(),
        "declined": LoanRequest.query.filter_by(status="declined").count(),
        "revoked": LoanRequest.query.filter_by(status="revoked").count(),
    }
    return render_template(
        "admin_loans.html",
        loan_requests=requests_for_review,
        selected_status=selected_status,
        counts=counts,
    )


@app.route("/control-center/withdrawals")
@limiter.limit("120 per hour", key_func=get_client_ip)
@admin_required
def admin_withdrawals():
    selected_status = request.args.get("status", "all").lower()
    valid_statuses = {"all", "pending", "processing", "paid", "declined"}
    if selected_status not in valid_statuses:
        selected_status = "all"

    query = WithdrawalRequest.query
    if selected_status != "all":
        query = query.filter_by(status=selected_status)
    requests_for_review = query.order_by(
        (WithdrawalRequest.status == "pending").desc(),
        (WithdrawalRequest.status == "processing").desc(),
        WithdrawalRequest.created_at.asc(),
    ).all()
    now = datetime.utcnow()
    counts = {
        "all": WithdrawalRequest.query.count(),
        "pending": WithdrawalRequest.query.filter_by(status="pending").count(),
        "processing": WithdrawalRequest.query.filter_by(status="processing").count(),
        "paid": WithdrawalRequest.query.filter_by(status="paid").count(),
        "declined": WithdrawalRequest.query.filter_by(status="declined").count(),
        "overdue": WithdrawalRequest.query.filter(
            WithdrawalRequest.status.in_(("pending", "processing")),
            WithdrawalRequest.created_at < now - timedelta(hours=WITHDRAWAL_REVIEW_HOURS),
        ).count(),
    }
    deadlines = {
        item.id: item.created_at + timedelta(hours=WITHDRAWAL_REVIEW_HOURS)
        for item in requests_for_review
    }
    return render_template(
        "admin_withdrawals.html",
        withdrawal_requests=requests_for_review,
        selected_status=selected_status,
        counts=counts,
        withdrawal_deadlines=deadlines,
        withdrawal_review_hours=WITHDRAWAL_REVIEW_HOURS,
        now=now,
    )


@app.route("/control-center/withdrawals/<int:withdrawal_id>/review", methods=["POST"])
@limiter.limit("30 per minute", key_func=get_client_ip)
@admin_required
def review_withdrawal_request(withdrawal_id):
    if not valid_csrf_request():
        abort(400)

    withdrawal = WithdrawalRequest.query.filter_by(id=withdrawal_id).with_for_update().first_or_404()
    decision = request.form.get("decision", "").strip().lower()
    admin_note = request.form.get("admin_note", "").strip()
    payout_reference = request.form.get("payout_reference", "").strip()
    selected_status = request.args.get("status", "pending")

    if decision == "processing" and withdrawal.status != "pending":
        flash("Only pending withdrawals can be moved to processing.", "warning")
    elif decision == "paid" and withdrawal.status != "processing":
        flash("Move this withdrawal to processing before marking it paid.", "warning")
    elif (
        decision == "paid"
        and wallet_summary_for_user(withdrawal.user_id)["account_balance"] < withdrawal.amount
    ):
        flash(
            "The member's current account balance no longer covers this payout. "
            "Resolve the balance or decline the request.",
            "warning",
        )
    elif decision == "paid" and not payout_reference:
        flash("Enter the payout receipt or reference before marking this withdrawal paid.", "danger")
    elif decision == "declined" and withdrawal.status not in {"pending", "processing"}:
        flash("Only pending or processing withdrawals can be declined.", "warning")
    elif decision == "declined" and not admin_note:
        flash("Enter a reason before declining this withdrawal.", "danger")
    elif len(admin_note) > 500 or len(payout_reference) > 100:
        flash("The note or payout reference is too long.", "danger")
    elif decision not in {"processing", "paid", "declined"}:
        flash("Choose a valid withdrawal action.", "danger")
    else:
        now = datetime.utcnow()
        previous_status = withdrawal.status
        withdrawal.reviewed_by = current_user.id
        withdrawal.reviewed_at = now
        withdrawal.admin_note = admin_note or None
        if decision == "processing":
            withdrawal.status = "processing"
        elif decision == "paid":
            withdrawal.status = "paid"
            withdrawal.payout_reference = payout_reference
            withdrawal.processed_at = now
        else:
            withdrawal.status = "declined"
        db.session.commit()
        app.logger.info(
            "withdrawal_reviewed request_id=%s reviewer_id=%s previous_status=%s decision=%s amount=%s",
            withdrawal.id,
            current_user.id,
            previous_status,
            decision,
            withdrawal.amount,
        )
        flash(
            f"Withdrawal #{withdrawal.id} marked {decision}.",
            "success",
        )

    return redirect(url_for("admin_withdrawals", status=selected_status))


@app.route("/control-center/agents")
@limiter.limit("120 per hour", key_func=get_client_ip)
@admin_required
def admin_agent_applications():
    selected_status = request.args.get("status", "all").lower()
    valid_statuses = {"all", "awaiting_payment", "pending", "approved", "declined", "revoked", "appeals"}
    if selected_status not in valid_statuses:
        selected_status = "all"

    if selected_status == "appeals":
        applications = []
        appeals_for_review = AgentAppeal.query.filter_by(status="pending").order_by(
            AgentAppeal.submitted_at.asc()
        ).all()
    else:
        query = AgentApplication.query
        if selected_status != "all":
            query = query.filter_by(status=selected_status)
        applications = query.order_by(
            (AgentApplication.status == "pending").desc(),
            AgentApplication.created_at.desc(),
        ).all()
        appeals_for_review = []

    counts = {
        "all": AgentApplication.query.count(),
        "awaiting_payment": AgentApplication.query.filter_by(status="awaiting_payment").count(),
        "pending": AgentApplication.query.filter_by(status="pending").count(),
        "approved": AgentApplication.query.filter_by(status="approved").count(),
        "declined": AgentApplication.query.filter_by(status="declined").count(),
        "revoked": AgentApplication.query.filter_by(status="revoked").count(),
        "appeals": AgentAppeal.query.filter_by(status="pending").count(),
    }
    return render_template(
        "admin_agent_applications.html",
        applications=applications,
        appeals_for_review=appeals_for_review,
        selected_status=selected_status,
        counts=counts,
    )


@app.route("/control-center/agents/<int:application_id>/review", methods=["POST"])
@limiter.limit("30 per minute", key_func=get_client_ip)
@admin_required
def review_agent_application(application_id):
    if not valid_csrf_request():
        abort(400)

    application = AgentApplication.query.get_or_404(application_id)
    decision = request.form.get("decision", "").strip().lower()
    admin_note = request.form.get("admin_note", "").strip()
    selected_status = request.args.get("status", "all")

    if decision not in {"approved", "declined", "revoked"}:
        flash("Choose approve, decline, or revoke to record a decision.", "danger")
    elif decision == "approved" and not application.fee_paid_at:
        flash("The KES 2,000 agent program fee must be confirmed before approval.", "danger")
    elif decision in {"approved", "declined"} and application.status != "pending":
        flash("Only pending agent applications can be approved or declined.", "warning")
    elif decision == "revoked" and application.status not in {"pending", "approved"}:
        flash("Only pending or approved agent applications can be revoked.", "warning")
    elif decision == "revoked" and not admin_note:
        flash("Enter a reason before revoking this agent application.", "danger")
    elif len(admin_note) > 500:
        flash("The review note must be 500 characters or fewer.", "danger")
    else:
        previous_status = application.status
        application.status = decision
        application.admin_note = admin_note or None
        application.reviewed_by = current_user.id
        application.reviewed_at = datetime.utcnow()
        set_agent_role(application.user_id, decision == "approved")
        db.session.commit()
        app.logger.info(
            "agent_application_reviewed application_id=%s reviewer_id=%s previous_status=%s decision=%s",
            application.id,
            current_user.id,
            previous_status,
            decision,
        )
        if decision == "revoked" and previous_status == "approved":
            flash("Agent approval revoked.", "success")
        elif decision == "revoked":
            flash("Agent application revoked.", "success")
        else:
            flash(f"Agent application {decision}.", "success")

    return redirect(url_for("admin_agent_applications", status=selected_status))


@app.route("/control-center/agents/appeals/<int:appeal_id>/review", methods=["POST"])
@limiter.limit("30 per minute", key_func=get_client_ip)
@admin_required
def review_agent_appeal(appeal_id):
    if not valid_csrf_request():
        abort(400)

    appeal = AgentAppeal.query.get_or_404(appeal_id)
    decision = request.form.get("decision", "").strip().lower()
    review_note = request.form.get("review_note", "").strip()

    if decision not in {"approved", "declined"}:
        flash("Choose approve or decline to record an appeal decision.", "danger")
    elif appeal.status != "pending":
        flash("Only pending appeals can be reviewed.", "warning")
    elif appeal.application.status != "revoked":
        flash("This appeal can no longer be reviewed because the agent status has changed.", "warning")
    elif len(review_note) > 500:
        flash("The appeal review note must be 500 characters or fewer.", "danger")
    else:
        appeal.status = decision
        appeal.review_note = review_note or None
        appeal.reviewed_by = current_user.id
        appeal.reviewed_at = datetime.utcnow()
        if decision == "approved":
            appeal.application.status = "approved"
            appeal.application.reviewed_by = current_user.id
            appeal.application.reviewed_at = datetime.utcnow()
            set_agent_role(appeal.application.user_id, True)
        else:
            set_agent_role(appeal.application.user_id, False)
        db.session.commit()
        app.logger.info(
            "agent_appeal_reviewed appeal_id=%s application_id=%s reviewer_id=%s decision=%s",
            appeal.id,
            appeal.application_id,
            current_user.id,
            decision,
        )
        flash(
            "Agent access restored and appeal approved."
            if decision == "approved"
            else "Appeal declined. The agent program remains revoked.",
            "success",
        )

    return redirect(url_for("admin_agent_applications", status="appeals"))


@app.route("/control-center/loans/<int:loan_id>/review", methods=["POST"])
@limiter.limit("30 per minute", key_func=get_client_ip)
@admin_required
def review_loan_request(loan_id):
    if not valid_csrf_request():
        abort(400)

    loan_request = LoanRequest.query.get_or_404(loan_id)
    decision = request.form.get("decision", "").strip().lower()
    admin_note = request.form.get("admin_note", "").strip()

    if decision not in {"approved", "declined", "revoked", "credit"}:
        flash("Choose approve, decline, revoke, or issue a credit to record a decision.", "danger")
    elif decision in {"approved", "declined"} and loan_request.status != "pending":
        flash("Only pending loan requests can be approved or declined.", "warning")
    elif decision == "revoked" and loan_request.status not in {"pending", "approved"}:
        flash("Only pending or approved loan requests can be revoked.", "warning")
    elif decision == "revoked" and not admin_note:
        flash("Enter a reason before revoking this loan request.", "danger")
    elif decision == "credit" and (loan_request.status != "approved" or loan_request.credit_awarded_at is not None):
        flash("Only approved loan requests without an account credit can be credited.", "warning")
    elif len(admin_note) > 500:
        flash("The review note must be 500 characters or fewer.", "danger")
    else:
        previous_status = loan_request.status
        was_credited = loan_request.credit_awarded_at is not None
        if decision in {"approved", "declined", "revoked"}:
            loan_request.status = decision
        if decision in {"approved", "credit"}:
            loan_request.credit_awarded_at = datetime.utcnow()
        loan_request.admin_note = admin_note or None
        loan_request.reviewed_by = current_user.id
        loan_request.reviewed_at = datetime.utcnow()
        db.session.commit()
        app.logger.info(
            "loan_request_reviewed loan_id=%s reviewer_id=%s previous_status=%s decision=%s amount=%s",
            loan_request.id,
            current_user.id,
            previous_status,
            decision,
            loan_request.amount,
        )
        if decision == "approved":
            flash(f"Loan request #{loan_request.id} approved. KES {loan_request.amount:,} has been added to the account balance.", "success")
        elif decision == "credit":
            flash(f"KES {loan_request.amount:,} has been added to the account balance.", "success")
        elif decision == "revoked" and previous_status == "approved" and was_credited:
            flash(f"Loan request #{loan_request.id} revoked. KES {loan_request.amount:,} has been removed from the account balance.", "success")
        else:
            flash(f"Loan request #{loan_request.id} marked {decision}.", "success")

    return redirect(url_for("admin_loans", status=request.args.get("status", "pending")))

@app.route("/support")
@login_required
def support():
    return render_template("support.html")


@app.route("/chatbot")
@login_required
def chatbot():
    return redirect(url_for("support"))

@app.route("/ask", methods=["POST"])
@login_required
def ask():
    data = request.get_json()
    user_message = data.get("message")

    if not user_message:
        return jsonify({"error": "No message provided"}), 400

    try:
        xai_api_key = env_first("XAI_API_KEY")
        if not xai_api_key or not Client:
            return jsonify({
                "response": get_offline_chat_response(user_message),
                "mode": "offline"
            })

        client = Client(api_key=xai_api_key, timeout=180)

        model_name = "grok-1.5-flash"
        app.logger.info(f"Attempting to use Grok model: {model_name}")
        chat = client.chat.create(model=model_name)
        chat.append(system("You are a helpful assistant."))
        chat.append(user(user_message))
        response = chat.sample()
        bot_response = response.content

    except Exception as e:
        print("--- ERROR IN /ask ---")
        print(f"Exception Type: {type(e)}")
        print(f"Exception Details: {e}")
        traceback.print_exc()
        print("---------------------")
        app.logger.error(f"Grok API Error: {e}")
        bot_response = get_offline_chat_response(user_message)

    return jsonify({"response": bot_response})



def account_password_change_rate_key():
    user_id = current_user.get_id() if current_user.is_authenticated else "anonymous"
    return f"password-change:{user_id}:{get_client_ip()}"


@app.route("/account-settings", methods=["GET", "POST"])
@login_required
@limiter.limit("5 per hour", key_func=account_password_change_rate_key, methods=["POST"])
@limiter.limit("20 per hour", key_func=get_client_ip, methods=["POST"])
def account_settings():
    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)

        current_password = request.form.get("current_password", "").strip()
        new_password = request.form.get("new_password", "").strip()

        if not current_password or not new_password:
            flash("Enter your current password and a new password.", "danger")
        elif not bcrypt.check_password_hash(current_user.password_hash, current_password):
            log_security_event("password_change_failed", current_user.email, "incorrect_current_password")
            flash("Your current password is incorrect.", "danger")
        elif bcrypt.check_password_hash(current_user.password_hash, new_password):
            flash("Choose a new password that is different from your current password.", "warning")
        elif (
            len(new_password) < 8
            or not re.search(r"[a-z]", new_password)
            or not re.search(r"[A-Z]", new_password)
            or not re.search(r"\d", new_password)
            or not re.search(r"[^A-Za-z0-9]", new_password)
        ):
            flash("Use at least 8 characters with an uppercase letter, a lowercase letter, a number, and a symbol.", "danger")
        else:
            current_user.password_hash = bcrypt.generate_password_hash(new_password).decode("utf-8")
            db.session.commit()
            app.logger.info("security_event=password_changed user_id=%s", current_user.id)
            flash("Your password has been updated.", "success")

        return redirect(url_for("account_settings"))

    return render_template("account_settings.html")



# ----------------- LOGOUT -----------------
@app.route("/logout")
@login_required
def logout():
    logout_user()
    session.pop("control_center_user_id", None)
    session.pop("control_center_authenticated_at", None)
    session.pop("admin_mfa_setup_user_id", None)
    session.pop("admin_mfa_setup_started_at", None)
    return redirect(url_for("form2"))

# ----------------- RESET PASSWORD -----------------
@app.route("/reset/<token>", methods=["GET", "POST"])
def reset(token):
    try:
        email = serializer.loads(token, salt="reset-password", max_age=900)
    except (SignatureExpired, BadSignature):
        flash("Invalid or expired token", "danger")
        return redirect(url_for("form2"))

    user = User.query.filter_by(email=email, reset_token=token).first()

    if not user:
        flash("Invalid or already-used token", "danger")
        return redirect(url_for("form2"))

    if request.method == "POST":
        password = request.form.get("password", "").strip()
        confirm_password = request.form.get("confirmPassword", "").strip()

        if not password or not confirm_password:
            flash("Both password fields are required.", "danger")
            return redirect(request.url)

        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return redirect(request.url)

        hashed = bcrypt.generate_password_hash(password).decode("utf-8")

        user.password_hash = hashed
        user.reset_token = None
        db.session.commit()

        flash("Password updated successfully!", "success")
        return redirect(url_for("form2"))

    return render_template("reset.html")

# ----------------- RUN -----------------
def upgrade_local_sqlite_loan_credit_column():
    if is_production or db.engine.dialect.name != "sqlite":
        return

    inspector = sqlalchemy_inspect(db.engine)
    if not inspector.has_table("loan_requests"):
        return

    columns = {column["name"] for column in inspector.get_columns("loan_requests")}
    if "credit_awarded_at" not in columns:
        with db.engine.begin() as connection:
            connection.execute(
                sqlalchemy_text("ALTER TABLE loan_requests ADD COLUMN credit_awarded_at DATETIME")
            )
        app.logger.info("Applied local SQLite loan-credit schema update")


def upgrade_local_sqlite_agent_program_fee_columns():
    if is_production or db.engine.dialect.name != "sqlite":
        return

    inspector = sqlalchemy_inspect(db.engine)
    if not inspector.has_table("payments") or not inspector.has_table("agent_applications"):
        return

    payment_columns = {column["name"] for column in inspector.get_columns("payments")}
    application_columns = {column["name"] for column in inspector.get_columns("agent_applications")}
    with db.engine.begin() as connection:
        if "payment_type" not in payment_columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE payments ADD COLUMN payment_type VARCHAR(32) NOT NULL DEFAULT 'wallet_deposit'"
            ))
        connection.execute(sqlalchemy_text(
            "CREATE INDEX IF NOT EXISTS ix_payments_payment_type ON payments (payment_type)"
        ))
        if "fee_payment_id" not in application_columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE agent_applications ADD COLUMN fee_payment_id INTEGER"
            ))
        if "fee_paid_at" not in application_columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE agent_applications ADD COLUMN fee_paid_at DATETIME"
            ))
        connection.execute(sqlalchemy_text(
            "UPDATE agent_applications SET fee_paid_at = created_at "
            "WHERE status = 'pending' AND fee_paid_at IS NULL"
        ))
    app.logger.info("Applied local SQLite agent-program fee schema update")


def initialize_database():
    with app.app_context():
        auto_create_tables = env_bool("AUTO_CREATE_TABLES", default=not is_production)
        try:
            if auto_create_tables:
                db.create_all()
                upgrade_local_sqlite_loan_credit_column()
                upgrade_local_sqlite_agent_program_fee_columns()

            for application in AgentApplication.query.all():
                set_agent_role(application.user_id, application.status == "approved")
            if db.session.new or db.session.deleted:
                db.session.commit()

            configured_emails = configured_admin_emails()
            if configured_emails:
                admin_users = User.query.filter(
                    db.func.lower(User.email).in_(configured_emails)
                ).all()
                for admin_user in admin_users:
                    grant_configured_admin_role(admin_user)
                if admin_users:
                    db.session.commit()
        except Exception:
            db.session.rollback()
            if auto_create_tables:
                raise
            app.logger.exception(
                "Could not provision configured admin roles; apply db-init/upgrade-admin-security.sql"
            )

# Run once when the module is imported (including by Gunicorn)
initialize_database()

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(env_first("PORT", default="5000")),
        debug=debug_mode,
    )
