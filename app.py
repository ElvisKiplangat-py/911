import os
import json
import smtplib
import traceback
import base64
import time
from email.message import EmailMessage
from urllib import error as urllib_error
from urllib import request as urllib_request


from flask import (
    Flask, render_template,
    request, redirect,
    url_for, flash, jsonify, g, session
)
from flask_sqlalchemy import SQLAlchemy
from flask_bcrypt import Bcrypt
from flask_login import (
    LoginManager, UserMixin,
    login_user, logout_user,
    login_required, current_user
)
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
import secrets
from datetime import datetime

from dotenv import load_dotenv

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
            timestamp = datetime.fromtimestamp(int(timestamp))
        except (ValueError, TypeError):
            return timestamp  # Return original value if conversion fails
    return timestamp.strftime(fmt)


# Add security headers to prevent caching
@app.after_request
def add_security_headers(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


login_manager = LoginManager(app)
login_manager.login_view = "form2"

serializer = URLSafeTimedSerializer(app.secret_key)


@app.context_processor
def inject_company_profile():
    return {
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
    raise ValueError("Enter a Kenyan phone number like 07XXXXXXXX or 2547XXXXXXXX.")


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
                "M-PESA is temporarily unreachable. Please try sending the prompt again in a few minutes."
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
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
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
        "AccountReference": app.config["MPESA_ACCOUNT_REFERENCE"],
        "TransactionDesc": app.config["MPESA_TRANSACTION_DESC"],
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
        "status": payment.status,
        "receipt": payment.mpesa_receipt_number,
        "message": payment.result_description or payment.response_description,
        "created_at": payment.created_at.strftime("%Y-%m-%d %H:%M"),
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
    if len(normalized_code) < 6:
        return None
    return APIKey.query.filter(APIKey.key.ilike(f"{normalized_code.lower()}%")).first()


def get_verified_google_profile(client):
    token = client.authorize_access_token()
    profile = token.get("userinfo") or client.get("userinfo").json()
    email = (profile.get("email") or "").strip().lower()
    if not email or not profile.get("email_verified"):
        raise ValueError("Google did not return a verified email address.")
    return {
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
        "email": email,
        "name": (profile.get("name") or profile.get("login") or email.split("@")[0]).strip(),
    }


def login_or_create_social_user(profile, provider):
    user = User.query.filter_by(email=profile["email"]).first()
    created = False

    if not user:
        user = User(
            full_name=profile["name"],
            email=profile["email"],
            password_hash=social_password_hash(),
        )
        db.session.add(user)
        db.session.commit()
        created = True

    login_user(user)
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

        login_or_create_social_user(profile, provider)
        session.pop("oauth_section", None)
        return redirect(url_for("dashboard"))
    except Exception as exc:
        app.logger.exception("OAuth callback failed for %s", provider)
        section = session.pop("oauth_section", "register")
        flash(f"Could not complete {provider.title()} sign up: {exc}", "danger")
        return redirect(url_for("form2", next=section))

# ----------------- SINGLE FORM ROUTE -----------------
@app.route("/", methods=["GET", "POST"])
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
            if referral_key:
                referral_key.last_used_at = datetime.utcnow()
            db.session.commit()

            flash("Account created successfully! Please login.", "success")

        # ----------------- LOGIN -----------------
        elif action == "login":
            identifier = request.form.get("email", "").strip()
            password = request.form.get("password", "").strip()

            if not identifier or not password:
                flash("Username/email and password are required.", "danger")
                return redirect(url_for("form2"))

            identifier_lower = identifier.lower()
            user = User.query.filter(
                (User.email == identifier_lower) | (User.full_name == identifier)
            ).first()

            if user and bcrypt.check_password_hash(user.password_hash, password):
                login_user(user)
                flash(f"Welcome, {user.full_name}!", "success")
                return redirect(url_for("dashboard"))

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
    return render_template("form2.html", section=section)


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


def wallet_summary_for_user(user_id):
    paid_total = (
        db.session.query(db.func.coalesce(db.func.sum(Payment.amount), 0))
        .filter(Payment.user_id == user_id, Payment.status == "paid")
        .scalar()
    )
    deposit_required = int(CLAIMABLE_CASHBACK * DEPOSIT_REQUIREMENT_RATE)
    amount_needed = max(deposit_required - int(paid_total), 0)
    progress = 100 if deposit_required == 0 else min(100, int((int(paid_total) / deposit_required) * 100))

    return {
        "cashback": CLAIMABLE_CASHBACK,
        "deposit_required": deposit_required,
        "deposit_balance": int(paid_total),
        "amount_needed": amount_needed,
        "progress": progress,
        "claim_ready": amount_needed == 0,
    }


@app.route("/dashboard")
@login_required
def dashboard():
    recent_payments = (
        Payment.query.filter_by(user_id=current_user.id)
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


@app.route("/wallet/deposits", methods=["POST"])
@login_required
def record_wallet_deposit():
    return start_stk_payment()


def start_stk_payment():
    if not is_mpesa_configured():
        return jsonify({
            "error": "M-PESA is not configured. Add MPESA_CONSUMER_KEY, MPESA_CONSUMER_SECRET, MPESA_SHORTCODE, and MPESA_PASSKEY."
        }), 503

    data = request.get_json(silent=True) or {}

    try:
        phone = normalize_mpesa_phone(data.get("phone"))
        amount = int(data.get("amount", 0))
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400

    if amount < 1:
        return jsonify({"error": "Amount must be at least KES 1."}), 400

    payment = Payment(
        user_id=current_user.id,
        phone=phone,
        amount=amount,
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
        payment.result_code = result_code
        payment.result_description = stk_callback.get("ResultDesc")
        payment.raw_callback = data
        payment.status = "paid" if result_code == 0 else "failed"

        for item in stk_callback.get("CallbackMetadata", {}).get("Item", []):
            if item.get("Name") == "MpesaReceiptNumber":
                payment.mpesa_receipt_number = item.get("Value")

        db.session.commit()
    except Exception:
        app.logger.exception("Failed to process M-PESA callback")

    return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"})


@app.route("/api-keys", methods=["GET", "POST"])
@login_required
def api_keys():
    if request.method == "POST":
        # Reuse the existing key storage as user-facing referral code storage.
        APIKey.query.filter_by(user_id=current_user.id).delete()

        new_key = APIKey(user_id=current_user.id)
        db.session.add(new_key)
        db.session.commit()
        flash(f"Referral code generated: {new_key.key[:10].upper()}", "success")
        return redirect(url_for("api_keys"))

    keys = APIKey.query.filter_by(user_id=current_user.id).order_by(APIKey.created_at.desc()).all()
    return render_template("api_keys.html", current_user=current_user, keys=keys)


@app.route("/api-keys/<int:key_id>/delete", methods=["POST"])
@login_required
def delete_api_key(key_id):
    key_to_delete = APIKey.query.get_or_404(key_id)
    if key_to_delete.user_id != current_user.id:
        flash("You do not have permission to remove this referral code.", "danger")
        return redirect(url_for("api_keys"))
    
    db.session.delete(key_to_delete)
    db.session.commit()
    flash("Referral code removed.", "success")
    return redirect(url_for("api_keys"))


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
def agent_program():
    if request.method == "POST":
        phone = request.form.get("phone", "").strip()
        location = request.form.get("location", "").strip()
        network = request.form.get("network", "").strip()

        if not phone or not location or not network:
            flash("Complete all agent application fields.", "danger")
        else:
            session["agent_application"] = {
                "phone": phone,
                "location": location,
                "network": network,
                "submitted_at": datetime.utcnow().isoformat(),
            }
            flash("Agent application submitted. Support will review your profile.", "success")
        return redirect(url_for("agent_program"))

    return render_template(
        "agent_program.html",
        agent_application=session.get("agent_application"),
    )


@app.route("/Loans")
@app.route("/loans", methods=["GET", "POST"])
@login_required
def loans():
    wallet = wallet_summary_for_user(current_user.id)
    if request.method == "POST":
        raw_amount = request.form.get("amount", "").strip()
        purpose = request.form.get("purpose", "").strip()
        try:
            amount = int(raw_amount)
        except ValueError:
            amount = 0

        if amount < 1000 or not purpose:
            flash("Enter a loan amount of at least KES 1,000 and select a purpose.", "danger")
        else:
            session["loan_request"] = {
                "amount": amount,
                "purpose": purpose,
                "submitted_at": datetime.utcnow().isoformat(),
            }
            flash("Loan request submitted for review. Support will contact you with the next step.", "success")
        return redirect(url_for("loans"))

    return render_template(
        "Loans.html",
        wallet=wallet,
        loan_request=session.get("loan_request"),
    )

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



@app.route("/account-settings")
@login_required
def account_settings():
    return render_template("account_settings.html")



# ----------------- LOGOUT -----------------
@app.route("/logout")
@login_required
def logout():
    logout_user()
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
def initialize_database():
    if env_bool("AUTO_CREATE_TABLES", default=not is_production):
        with app.app_context():
            db.create_all()

# Run once when the module is imported (including by Gunicorn)
initialize_database()

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(env_first("PORT", default="5000")),
        debug=debug_mode,
    )