import os
import json
import base64
import calendar
import time
import hashlib
import hmac
import struct
import re
import ipaddress
import html
import uuid
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP, ROUND_UP
from collections import defaultdict
from threading import Lock
from functools import wraps
from base64 import b32encode, b32decode, urlsafe_b64encode
from urllib import error as urllib_error
from urllib import request as urllib_request
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


from flask import (
    Flask, render_template, make_response,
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
from country_data import COUNTRIES, COUNTRY_NAME_BY_CODE

from dotenv import load_dotenv

try:
    NAIROBI_TIMEZONE = ZoneInfo("Africa/Nairobi")
except ZoneInfoNotFoundError:
    # Kenya uses EAT (UTC+3) year round; retain the correct offset in slim images
    # that do not include the system IANA timezone database.
    NAIROBI_TIMEZONE = timezone(timedelta(hours=3), name="EAT")


def utc_now_naive():
    """Return UTC time without tzinfo for the app's existing naive DB columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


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
app.config["WITHDRAWAL_TEST_LOOP_ENABLED"] = env_bool(
    "WITHDRAWAL_TEST_LOOP_ENABLED", default=False
)
app.config["WITHDRAWAL_TEST_LOOP_EMAILS"] = {
    email.strip().lower()
    for email in env_first("WITHDRAWAL_TEST_LOOP_EMAILS", default="").split(",")
    if email.strip()
}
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
    # Railway or other hosts may provide postgres:// or an explicit psycopg 3
    # URL. This app installs psycopg2-binary, so select that driver explicitly
    # instead of relying on SQLAlchemy's default PostgreSQL driver.
    if uri.startswith("postgres://"):
        uri = "postgresql://" + uri[len("postgres://"):]
    if uri.startswith("postgresql+psycopg://"):
        return "postgresql+psycopg2://" + uri[len("postgresql+psycopg://"):]
    if uri.startswith("postgresql://"):
        return "postgresql+psycopg2://" + uri[len("postgresql://"):]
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

if is_production and database_uri.startswith("sqlite:"):
    raise RuntimeError("Production requires a managed PostgreSQL or MySQL database; SQLite is for local use only.")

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
if is_production and not base_url.startswith("https://"):
    raise RuntimeError("Production requires BASE_URL to use the public HTTPS website address.")

app.config["SQLALCHEMY_DATABASE_URI"] = database_uri
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
    "pool_pre_ping": True,
    "pool_recycle": 280,
    "pool_size": max(1, env_int("DB_POOL_SIZE", default=5)),
    "max_overflow": max(0, env_int("DB_MAX_OVERFLOW", default=10)),
    "pool_timeout": max(1, env_int("DB_POOL_TIMEOUT", default=30)),
}
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["REMEMBER_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = env_bool("SESSION_COOKIE_SECURE", default=is_production)
app.config["REMEMBER_COOKIE_SECURE"] = env_bool("REMEMBER_COOKIE_SECURE", default=is_production)
app.config["GOOGLE_CLIENT_ID"] = env_first("GOOGLE_CLIENT_ID")
app.config["GOOGLE_CLIENT_SECRET"] = env_first("GOOGLE_CLIENT_SECRET")
app.config["MPESA_ENV"] = env_first("MPESA_ENV", default="sandbox").lower()
app.config["MPESA_ENABLED"] = env_bool("MPESA_ENABLED", default=not is_production)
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
    default="SkyViewRecharge",
)
app.config["MPESA_TRANSACTION_DESC"] = env_first(
    "MPESA_TRANSACTION_DESC",
    default="Wallet recharge",
)
app.config["MPESA_CALLBACK_URL"] = env_first("MPESA_CALLBACK_URL", "DARAJA_CALLBACK_URL")
app.config["MPESA_CALLBACK_TOKEN"] = env_first("MPESA_CALLBACK_TOKEN")
live_mpesa_credentials_configured = bool(
    app.config["MPESA_ENV"] == "production"
    and app.config["MPESA_CONSUMER_KEY"]
    and app.config["MPESA_CONSUMER_SECRET"]
    and app.config["MPESA_SHORTCODE"]
    and app.config["MPESA_PASSKEY"]
)
if live_mpesa_credentials_configured and not is_production:
    raise RuntimeError("Set APP_ENV=production before configuring live M-PESA credentials.")
if (
    is_production
    and app.config["MPESA_ENABLED"]
    and app.config["MPESA_CALLBACK_URL"]
    and urlsplit(app.config["MPESA_CALLBACK_URL"]).scheme != "https"
):
    raise RuntimeError("Production MPESA_CALLBACK_URL must use HTTPS.")
app.config["MPESA_REQUEST_TIMEOUT"] = env_int("MPESA_REQUEST_TIMEOUT", default=20)
app.config["MPESA_MAX_RETRIES"] = max(1, env_int("MPESA_MAX_RETRIES", default=3))
app.config["PAYPAL_ENV"] = env_first("PAYPAL_ENV", default="live").lower()
app.config["PAYPAL_CLIENT_ID"] = env_first("PAYPAL_CLIENT_ID")
app.config["PAYPAL_CLIENT_SECRET"] = env_first("PAYPAL_CLIENT_SECRET")
app.config["PAYPAL_WEBHOOK_ID"] = env_first("PAYPAL_WEBHOOK_ID")
app.config["PAYPAL_KES_PER_USD"] = env_first("PAYPAL_KES_PER_USD")
app.config["DISPLAY_KES_PER_USD"] = env_first(
    "DISPLAY_KES_PER_USD",
    "CURRENCY_KES_PER_USD",
    "PAYPAL_KES_PER_USD",
)
app.config["PAYPAL_REQUEST_TIMEOUT"] = max(5, env_int("PAYPAL_REQUEST_TIMEOUT", default=20))
if app.config["PAYPAL_ENV"] not in {"sandbox", "live"}:
    raise RuntimeError("PAYPAL_ENV must be either sandbox or live.")
if app.config["PAYPAL_ENV"] == "live" and not is_production:
    raise RuntimeError("Set APP_ENV=production before configuring live PayPal payments.")
app.config["PAYSTACK_ENV"] = env_first("PAYSTACK_ENV", default="test").lower()
app.config["PAYSTACK_SECRET_KEY"] = env_first("PAYSTACK_SECRET_KEY")
app.config["PAYSTACK_USD_ENABLED"] = env_bool("PAYSTACK_USD_ENABLED", default=False)
app.config["PAYSTACK_REQUEST_TIMEOUT"] = max(5, env_int("PAYSTACK_REQUEST_TIMEOUT", default=20))
if app.config["PAYSTACK_ENV"] not in {"test", "live"}:
    raise RuntimeError("PAYSTACK_ENV must be either test or live.")
if app.config["PAYSTACK_ENV"] == "live" and not is_production:
    raise RuntimeError("Set APP_ENV=production before configuring live Paystack payments.")
if app.config["PAYSTACK_SECRET_KEY"]:
    expected_paystack_prefix = "sk_live_" if app.config["PAYSTACK_ENV"] == "live" else "sk_test_"
    if not app.config["PAYSTACK_SECRET_KEY"].startswith(expected_paystack_prefix):
        raise RuntimeError(f"PAYSTACK_SECRET_KEY must be a {app.config['PAYSTACK_ENV']} secret key.")
app.config["MPESA_RETRY_DELAY_SECONDS"] = max(0, env_int("MPESA_RETRY_DELAY_SECONDS", default=1))
app.config["COMPANY_LEGAL_NAME"] = env_first("COMPANY_LEGAL_NAME", default="Sky View Agency")
app.config["COMPANY_REGISTRATION_NUMBER"] = env_first("COMPANY_REGISTRATION_NUMBER", default="Certified by the County Government")
app.config["COMPANY_ADDRESS"] = env_first("COMPANY_ADDRESS", default="P.O BOX 10-20200")
app.config["SUPPORT_EMAIL"] = env_first(
    "SUPPORT_EMAIL",
    default="" if is_production else "mymail9115@proton.me",
)
if is_production and not app.config["SUPPORT_EMAIL"]:
    raise RuntimeError("Set SUPPORT_EMAIL to the public support mailbox before starting production.")
app.config["SUPPORT_PHONE"] = env_first("SUPPORT_PHONE", default="Contact Referee for support")
app.config["SUPPORT_HOURS"] = env_first("SUPPORT_HOURS", default="Monday to Friday, 9:00 AM - 5:00 PM")
app.config["POLICY_LAST_UPDATED"] = env_first("POLICY_LAST_UPDATED", default="July 8, 2026")
app.config["ADMIN_EMAILS"] = env_first("ADMIN_EMAILS", default="")
app.config["TURNSTILE_SITE_KEY"] = env_first("TURNSTILE_SITE_KEY", default="")
app.config["TURNSTILE_SECRET_KEY"] = env_first("TURNSTILE_SECRET_KEY", default="")
turnstile_keys_configured = bool(
    app.config["TURNSTILE_SITE_KEY"] and app.config["TURNSTILE_SECRET_KEY"]
)
if bool(app.config["TURNSTILE_SITE_KEY"]) != bool(app.config["TURNSTILE_SECRET_KEY"]):
    raise RuntimeError("Configure both TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY, or remove both.")
app.config["TURNSTILE_ENABLED"] = env_bool(
    "TURNSTILE_ENABLED",
    default=turnstile_keys_configured,
)
if app.config["TURNSTILE_ENABLED"] and not turnstile_keys_configured:
    raise RuntimeError("TURNSTILE_ENABLED requires both Turnstile keys.")
app.config["TURNSTILE_REQUEST_TIMEOUT"] = max(
    3,
    env_int("TURNSTILE_REQUEST_TIMEOUT", default=8),
)
app.config["TRUST_CLOUDFLARE_IP_HEADER"] = env_bool("TRUST_CLOUDFLARE_IP_HEADER", default=False)
app.config["CLOUDFLARE_ORIGIN_TOKEN"] = env_first("CLOUDFLARE_ORIGIN_TOKEN", default="")
app.config["COUNTRY_LOCATION_ENFORCEMENT"] = env_bool(
    "COUNTRY_LOCATION_ENFORCEMENT",
    default=is_production,
)
app.config["RATELIMIT_STORAGE_URI"] = env_first(
    "RATELIMIT_STORAGE_URI",
    "REDIS_URL",
    default="memory://",
)
app.config["ADMIN_SESSION_MAX_AGE"] = 30 * 60


def get_client_ip():
    if app.config["TRUST_CLOUDFLARE_IP_HEADER"] and trusted_cloudflare_request():
        cloudflare_ip = request.headers.get("CF-Connecting-IP", "").strip()
        if cloudflare_ip:
            try:
                return str(ipaddress.ip_address(cloudflare_ip))
            except ValueError:
                pass
    return get_remote_address()


def trusted_cloudflare_request():
    expected = app.config.get("CLOUDFLARE_ORIGIN_TOKEN", "")
    supplied = request.headers.get("X-SVA-Origin-Token", "")
    return bool(expected and supplied and secrets.compare_digest(expected, supplied))


def detected_country_code():
    """Return Cloudflare's country only when its proxy headers are configured as trusted."""
    if (
        not app.config.get("TRUST_CLOUDFLARE_IP_HEADER")
        or not trusted_cloudflare_request()
    ):
        return None
    country_code = request.headers.get("CF-IPCountry", "").strip().upper()
    return country_code if country_code in COUNTRY_NAME_BY_CODE else None


def validate_country_location(selected_country_code):
    if not app.config.get("COUNTRY_LOCATION_ENFORCEMENT"):
        return None, None
    detected = detected_country_code()
    if not detected:
        return None, (
            "We could not verify your location. Turn off any VPN or proxy and try again. "
            "If the problem continues, contact support."
        )
    if selected_country_code != detected:
        return detected, (
            f"Your network location appears to be {COUNTRY_NAME_BY_CODE[detected]}. "
            "Select that country to create your account. A VPN or proxy can affect this check."
        )
    return detected, None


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
    and app.config["COUNTRY_LOCATION_ENFORCEMENT"]
    and not app.config["TRUST_CLOUDFLARE_IP_HEADER"]
):
    raise RuntimeError(
        "Production country verification requires Cloudflare proxy headers. "
        "Enable Cloudflare IP Geolocation, configure the origin-token transform rule, "
        "then set TRUST_CLOUDFLARE_IP_HEADER=true."
    )
if (
    is_production
    and app.config["COUNTRY_LOCATION_ENFORCEMENT"]
    and len(app.config["CLOUDFLARE_ORIGIN_TOKEN"]) < 32
):
    raise RuntimeError(
        "Production country verification requires CLOUDFLARE_ORIGIN_TOKEN with at least 32 characters. "
        "Set the same value in Railway and a Cloudflare request-header transform rule."
    )
if (
    app.config["MPESA_ENABLED"]
    and (is_production or live_mpesa_credentials_configured)
    and not app.config["MPESA_CALLBACK_TOKEN"]
):
    raise RuntimeError("Production requires MPESA_CALLBACK_TOKEN to authenticate payment callbacks.")
if (
    app.config["MPESA_ENABLED"]
    and (is_production or live_mpesa_credentials_configured)
    and len(app.config["MPESA_CALLBACK_TOKEN"]) < 32
):
    raise RuntimeError("MPESA_CALLBACK_TOKEN must contain at least 32 characters in production.")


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


def current_currency_code(user=None):
    user = user or current_user
    if getattr(user, "is_authenticated", False):
        endpoint = request.endpoint or ""
        if endpoint.startswith("admin_") or endpoint.startswith("control_center"):
            return "KES"
        return "KES" if getattr(user, "country_code", None) == "KE" else "USD"
    return "KES"


def currency_kes_per_usd():
    raw_rate = app.config.get("DISPLAY_KES_PER_USD")
    try:
        rate = Decimal(str(raw_rate))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return rate if rate.is_finite() and rate > 0 else None


def user_currency_amount(value, user=None, rounding=ROUND_HALF_UP):
    """Convert a KES ledger amount into the signed-in member's display currency."""
    try:
        amount = Decimal(str(value or 0))
    except (InvalidOperation, TypeError, ValueError):
        amount = Decimal("0")
    if current_currency_code(user) == "KES":
        return amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    rate = currency_kes_per_usd()
    if rate is None:
        return None
    return (amount / rate).quantize(Decimal("0.01"), rounding=rounding)


@app.template_filter("money")
def format_user_money(value):
    currency = current_currency_code()
    converted = user_currency_amount(value)
    if converted is None:
        return "USD —"
    if currency == "KES":
        return f"KES {converted:,.0f}"
    return f"USD {converted:,.2f}"


@app.template_filter("money_precise")
def format_user_money_precise(value):
    """Format calculated balances to cents, including KES investment accruals."""
    currency = current_currency_code()
    try:
        amount = Decimal(str(value or 0))
    except (InvalidOperation, TypeError, ValueError):
        amount = Decimal("0")

    if currency != "KES":
        rate = currency_kes_per_usd()
        if rate is None:
            return "USD —"
        amount /= rate

    amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{currency} {amount:,.2f}"


def format_loan_limit(value):
    """Display a loan cap without rounding its USD input ceiling above the cap."""
    currency = current_currency_code()
    converted = user_currency_amount(value, rounding=ROUND_DOWN)
    if converted is None:
        return "USD —"
    if currency == "KES":
        return f"KES {converted:,.0f}"
    return f"USD {converted:,.2f}"


def format_loan_deposit_threshold(value):
    """Round USD deposit thresholds and funding gaps up to a cent."""
    currency = current_currency_code()
    converted = user_currency_amount(value, rounding=ROUND_UP)
    if converted is None:
        return "USD —"
    if currency == "KES":
        return f"KES {converted:,.0f}"
    return f"USD {converted:,.2f}"


app.add_template_filter(format_loan_limit, "loan_limit")
app.add_template_filter(format_loan_deposit_threshold, "loan_deposit_threshold")


def parse_user_amount_to_kes(raw_value, *, allow_decimals=False):
    """Parse an amount entered in the member's display currency into ledger KES."""
    currency = current_currency_code()
    pattern = r"\d{1,9}(?:\.\d{1,2})?" if allow_decimals and currency == "USD" else r"\d{1,9}"
    raw_value = str(raw_value or "").strip()
    if not re.fullmatch(pattern, raw_value):
        raise ValueError("Enter a valid amount.")
    amount = Decimal(raw_value)
    if currency == "KES":
        if amount != amount.to_integral_value():
            raise ValueError("Enter a whole KES amount.")
        return int(amount)
    rate = currency_kes_per_usd()
    if rate is None:
        raise ValueError("Currency conversion is temporarily unavailable. Please contact support.")
    converted = int((amount * rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if converted > 999_999_999:
        raise ValueError("That amount is above the maximum supported wallet transaction.")
    return converted


# Add security headers to prevent caching
@app.after_request
def add_security_headers(response):
    static_filename = (request.view_args or {}).get("filename", "")
    is_shared_static_image = (
        request.endpoint == "static"
        and bool(request.args.get("v"))
        and (
            static_filename == "logo.jpeg"
            or static_filename.startswith(("img/pages/", "img/dashboard/"))
        )
    )
    if is_shared_static_image:
        # These versioned images are safe to reuse across full-page navigation.
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        response.headers.pop("Pragma", None)
        response.headers.pop("Expires", None)
    else:
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = "base-uri 'self'; object-src 'none'; frame-ancestors 'none'"
    if is_production:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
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


@app.before_request
def require_cloudflare_origin_and_member_country():
    if (
        is_production
        and app.config["COUNTRY_LOCATION_ENFORCEMENT"]
        and not trusted_cloudflare_request()
    ):
        abort(403)
    if (
        current_user.is_authenticated
        and not current_user.country_code
        and request.endpoint not in {"country_selection", "logout", "static"}
    ):
        return redirect(url_for("country_selection"))

serializer = URLSafeTimedSerializer(app.secret_key)
passport_serializer = URLSafeTimedSerializer(
    app.secret_key,
    salt="skyview-passport-invite-v1",
)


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
    safe_path = request.url_rule.rule if request.url_rule else request.path[:120]
    app.logger.warning(
        "security_event=%s ip=%s email=%s path=%s reason=%s",
        event,
        get_client_ip(),
        safe_email or "-",
        safe_path,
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
        (User.email == account)
        | (User.full_name == request.form.get("email", "").strip()[:100])
    ).first()
    if matched_user:
        account = f"user:{matched_user.id}"
    else:
        account = "unknown:" + hashlib.sha256(account.encode("utf-8")).hexdigest()
    return f"login-account:{account}"


def is_login_attempt(response):
    return request.form.get("action", "").strip().lower() == "login"


def is_registration_attempt(response):
    return request.form.get("action", "").strip().lower() == "register"


def is_forgot_password_attempt(response):
    return request.form.get("action", "").strip().lower() == "forgot"


def is_resend_email_verification_attempt(response):
    return request.form.get("action", "").strip().lower() == "resend_verification"


def hashed_form_value_rate_key(prefix, field):
    value = request.form.get(field, "").strip().lower()[:254] or "unknown"
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return f"{prefix}:{digest}"


def password_reset_rate_key():
    token = (request.view_args or {}).get("token", "")
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return f"password-reset:{digest}"


def email_verification_rate_key():
    token = (request.view_args or {}).get("token", "")
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return f"email-verification:{digest}"


def authenticated_user_rate_key():
    user_id = current_user.get_id() if current_user.is_authenticated else "anonymous"
    return f"user:{user_id}"


def password_policy_error(password):
    if (
        len(password) < 8
        or len(password) > 128
        or not re.search(r"[a-z]", password)
        or not re.search(r"[A-Z]", password)
        or not re.search(r"\d", password)
        or not re.search(r"[^A-Za-z0-9]", password)
    ):
        return "Use 8 to 128 characters with an uppercase letter, a lowercase letter, a number, and a symbol."
    return None


def control_center_account_rate_key():
    account = request.form.get("email", "").strip().lower()[:254] or "unknown"
    digest = hashlib.sha256(account.encode("utf-8")).hexdigest()
    return f"control-center-account:{digest}"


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
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}
    submitted = (
        request.form.get("csrf_token", "")
        or data.get("csrf_token", "")
        or request.headers.get("X-CSRF-Token", "")
    )
    return bool(expected and submitted and secrets.compare_digest(expected, submitted))


def verify_turnstile_response(token):
    """Validate a Turnstile token with Cloudflare before accepting an auth form."""
    if not app.config.get("TURNSTILE_ENABLED"):
        return True
    if not token or len(token) > 2048:
        return False

    payload = urlencode({
        "secret": app.config["TURNSTILE_SECRET_KEY"],
        "response": token,
        "idempotency_key": str(uuid.uuid4()),
    }).encode("utf-8")
    verification_request = urllib_request.Request(
        "https://challenges.cloudflare.com/turnstile/v0/siteverify",
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )

    try:
        with urllib_request.urlopen(
            verification_request,
            timeout=app.config["TURNSTILE_REQUEST_TIMEOUT"],
        ) as response:
            result = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        # Fail closed, but never log the submitted token or secret key.
        app.logger.warning("Turnstile verification request failed: %s", type(exc).__name__)
        return False

    if not isinstance(result, dict) or not result.get("success"):
        error_codes = result.get("error-codes", []) if isinstance(result, dict) else []
        app.logger.info("Turnstile verification rejected auth form codes=%s", error_codes)
        return False

    expected_host = (urlsplit(request.host_url).hostname or "").lower()
    verified_host = str(result.get("hostname", "")).lower()
    return bool(
        expected_host
        and verified_host == expected_host
        and result.get("action") == "account_access"
    )


def presence_rate_key():
    if current_user.is_authenticated:
        return f"presence-session:{presence_session_key()}"
    return get_client_ip()


def presence_session_key():
    session_token = session.get("presence_session_id")
    if not session_token:
        session_token = secrets.token_urlsafe(32)
        session["presence_session_id"] = session_token
    return hashlib.sha256(session_token.encode("utf-8")).hexdigest()


def remove_current_presence_session():
    session_token = session.pop("presence_session_id", None)
    if not session_token:
        return
    session_key = hashlib.sha256(session_token.encode("utf-8")).hexdigest()
    try:
        ActiveSession.query.filter_by(session_key=session_key).delete(synchronize_session=False)
        db.session.commit()
    except Exception:
        db.session.rollback()
        app.logger.exception("Could not remove presence record during logout")


@app.context_processor
def inject_company_profile():
    admin_access = is_admin_user()
    referral_support_contact = None
    sidebar_investment_value = None
    if current_user.is_authenticated:
        incoming_referral = Referral.query.filter_by(referred_user_id=current_user.id).first()
        if incoming_referral:
            referral_support_contact = agent_whatsapp_support_contact(
                incoming_referral.referrer_user_id
            )
        locked_investments = Investment.query.filter_by(
            user_id=current_user.id,
            status="locked",
        ).all()
        if locked_investments:
            sidebar_now = utc_now_naive()
            sidebar_investment_value = sum(
                (accrued_investment_value(item, sidebar_now) for item in locked_investments),
                Decimal("0.00"),
            )
    else:
        referral_key = find_referral_key(request.args.get("referral_code", ""))
        if referral_key:
            referral_support_contact = agent_whatsapp_support_contact(referral_key.user_id)
    return {
        "is_admin_user": admin_access,
        "email_verification_required": app.config["EMAIL_VERIFICATION_REQUIRED"],
        "pending_withdrawal_count": (
            WithdrawalRequest.query.filter_by(status="pending").count()
            if admin_access else 0
        ),
        "pending_deposit_count": (
            Payment.query.filter_by(
                payment_type="wallet_deposit",
                status="pending",
            ).filter(
                Payment.created_at
                > utc_now_naive() - timedelta(minutes=WALLET_DEPOSIT_PENDING_TIMEOUT_MINUTES)
            ).count()
            if admin_access else 0
        ),
        "pending_task_submission_count": (
            TaskSubmission.query.filter_by(status="pending").count()
            if admin_access else 0
        ),
        "has_agent_role": user_has_role(current_user, "agent") if current_user.is_authenticated else False,
        "sidebar_investment_value": sidebar_investment_value,
        "countries": COUNTRIES,
        "current_country_code": (
            current_user.country_code if current_user.is_authenticated else "KE"
        ),
        "currency_code": current_currency_code(),
        "kes_per_usd_display": str(currency_kes_per_usd() or ""),
        "usd_display_ready": currency_kes_per_usd() is not None,
        "referral_support_whatsapp_url": (
            referral_support_contact["url"] if referral_support_contact else None
        ),
        "referral_support_name": (
            referral_support_contact["name"] if referral_support_contact else None
        ),
        "csrf_token": get_csrf_token(),
        "canonical_base_url": base_url,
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

# ----------------- RESEND EMAIL CONFIG -----------------
app.config["RESEND_API_KEY"] = env_first("RESEND_API_KEY")
app.config["RESEND_API_BASE"] = env_first("RESEND_API_BASE", default="https://api.resend.com")
app.config["RESEND_FROM_EMAIL"] = env_first("RESEND_FROM_EMAIL")
app.config["RESEND_REQUEST_TIMEOUT"] = max(5, env_int("RESEND_REQUEST_TIMEOUT", default=20))
local_development = app_env in {"development", "dev", "local"}
app.config["EMAIL_VERIFICATION_REQUIRED"] = is_production or env_bool(
    "EMAIL_VERIFICATION_REQUIRED",
    default=not local_development,
)
app.config["ADMIN_NOTIFICATION_EMAIL"] = env_first(
    "ADMIN_NOTIFICATION_EMAIL",
    "WITHDRAWAL_NOTIFICATION_EMAIL",
    default=app.config["SUPPORT_EMAIL"],
)
PASSWORD_RESET_GENERIC_MESSAGE = (
    "If an account matches that email, we’ll send a password reset link. "
    "Check your inbox and Spam folder."
)


def rotate_email_verification_token(user):
    """Create a one-time, 24-hour email confirmation token for a local account."""
    token = secrets.token_urlsafe(32)
    verification = EmailVerification.query.filter_by(user_id=user.id).first()
    if verification is None:
        verification = EmailVerification(user_id=user.id)
        db.session.add(verification)
    verification.token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    verification.expires_at = utc_now_naive() + timedelta(hours=24)
    verification.verified_at = None
    verification.created_at = utc_now_naive()
    return token


def mark_email_verified(user):
    """Mark an existing pending address verified after a trusted proof of ownership."""
    verification = EmailVerification.query.filter_by(user_id=user.id).first()
    if verification and verification.verified_at is None:
        verification.verified_at = utc_now_naive()
        verification.token_hash = None
        db.session.add(verification)


def send_email_verification(recipient_email, full_name, verification_link):
    safe_name = html.escape(full_name or "there")
    subject = "Confirm your Sky View Agency email"
    text_body = (
        f"Hi {full_name or 'there'},\n\n"
        "Please confirm your email address to finish setting up your Sky View Agency account.\n\n"
        f"Confirm your email within 24 hours: {verification_link}\n\n"
        "If you did not create this account, you can ignore this message."
    )
    html_body = f"""
        <html><body style="font-family:Arial,sans-serif;color:#1f2937;line-height:1.6">
          <h2>Welcome to Sky View Agency</h2>
          <p>Hi {safe_name},</p>
          <p>Please confirm your email address to finish setting up your account.</p>
          <p><a href="{html.escape(verification_link, quote=True)}"
             style="display:inline-block;padding:12px 20px;background:#625cf0;color:#fff;
             text-decoration:none;border-radius:8px;font-weight:bold">Confirm email</a></p>
          <p>This link expires in 24 hours. If you did not create this account, ignore this email.</p>
        </body></html>
    """
    send_email(recipient_email, subject, text_body, html_body)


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

    send_email(recipient_email, subject, text_body, html_body)


def send_email(recipient_email, subject, text_body, html_body):
    send_email_via_resend(recipient_email, subject, text_body, html_body)


def send_email_via_resend(recipient_email, subject, text_body, html_body):
    api_key = app.config["RESEND_API_KEY"]
    sender = app.config["RESEND_FROM_EMAIL"]
    if not api_key:
        raise RuntimeError("RESEND_API_KEY is required")
    if not sender:
        raise RuntimeError("RESEND_FROM_EMAIL is required")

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
            "Accept": "application/json",
            "User-Agent": "SkyViewAgency/1.0 (transactional email)",
        },
    )

    try:
        with urllib_request.urlopen(request, timeout=app.config["RESEND_REQUEST_TIMEOUT"]) as response:
            status = getattr(response, "status", response.getcode())
            if status >= 400:
                raise RuntimeError(f"Resend API failed with status {status}")
    except urllib_error.HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="replace")
        ray_id = exc.headers.get("CF-Ray") if exc.headers else None
        diagnostic = f"Resend API HTTP {exc.code}"
        if ray_id:
            diagnostic += f" (Cloudflare Ray ID {ray_id})"
        if error_body:
            diagnostic += f": {error_body[:240]}"
        raise RuntimeError(diagnostic) from exc
    except urllib_error.URLError as exc:
        raise RuntimeError(f"Resend API network error: {exc.reason}") from exc


def is_email_service_configured():
    return bool(app.config["RESEND_API_KEY"] and app.config["RESEND_FROM_EMAIL"])


def send_withdrawal_notification(withdrawal):
    recipient = app.config["ADMIN_NOTIFICATION_EMAIL"]
    if not recipient:
        app.logger.warning(
            "withdrawal_email_skipped request_id=%s reason=no_recipient",
            withdrawal.id,
        )
        return
    if not is_email_service_configured():
        app.logger.warning(
            "withdrawal_email_skipped request_id=%s reason=email_service_not_configured",
            withdrawal.id,
        )
        return

    requested_at = withdrawal.created_at
    if requested_at.tzinfo is None:
        requested_at = requested_at.replace(tzinfo=timezone.utc)
    requested_at = requested_at.astimezone(NAIROBI_TIMEZONE).strftime("%d %b %Y, %H:%M EAT")
    review_url = f"{base_url}{url_for('admin_withdrawals')}"
    user_name = withdrawal.user.full_name
    payout_method = withdrawal.payout_method or "mpesa"
    payout_destination = withdrawal.payout_details or withdrawal.phone or "Not provided"
    if payout_method == "mpesa" and payout_destination.startswith("254"):
        payout_destination = f"+{payout_destination}"
    payout_label = "M-PESA phone" if payout_method == "mpesa" else "PayPal email"
    payout_amount = Decimal(str(withdrawal.payout_amount or withdrawal.amount))
    payout_amount_text = f"{withdrawal.payout_currency or 'KES'} {payout_amount:,.2f}"
    subject = f"Withdrawal request #{withdrawal.id} — {payout_amount_text}"
    text_body = (
        "A new withdrawal request needs review.\n\n"
        f"Request: #{withdrawal.id}\n"
        f"User: {user_name} (account {withdrawal.user_id})\n"
        f"Wallet amount reserved: KES {withdrawal.amount:,}\n"
        f"Payout amount: {payout_amount_text}\n"
        f"Payout method: {payout_method.title()}\n"
        f"{payout_label}: {payout_destination}\n"
        f"Status: Pending\n"
        f"Requested: {requested_at}\n\n"
        f"Review it in the control center: {review_url}"
    )
    escaped_name = html.escape(user_name)
    escaped_destination = html.escape(payout_destination)
    escaped_url = html.escape(review_url, quote=True)
    html_body = f"""
        <html><body style="font-family:Arial,sans-serif;color:#20243a">
          <h2>New withdrawal request</h2>
          <p>Request <strong>#{withdrawal.id}</strong> is waiting for review.</p>
          <table cellpadding="7" cellspacing="0" style="border-collapse:collapse">
            <tr><td><strong>User</strong></td><td>{escaped_name} (account {withdrawal.user_id})</td></tr>
            <tr><td><strong>Wallet amount reserved</strong></td><td>KES {withdrawal.amount:,}</td></tr>
            <tr><td><strong>Payout amount</strong></td><td>{html.escape(payout_amount_text)}</td></tr>
            <tr><td><strong>Payout method</strong></td><td>{html.escape(payout_method.title())}</td></tr>
            <tr><td><strong>{html.escape(payout_label)}</strong></td><td>{escaped_destination}</td></tr>
            <tr><td><strong>Status</strong></td><td>Pending</td></tr>
            <tr><td><strong>Requested</strong></td><td>{requested_at}</td></tr>
          </table>
          <p><a href="{escaped_url}">Open withdrawal requests in the control center</a></p>
        </body></html>
    """
    send_email(recipient, subject, text_body, html_body)


def send_deposit_notification(payment):
    recipient = app.config["ADMIN_NOTIFICATION_EMAIL"]
    if not recipient:
        app.logger.warning(
            "deposit_email_skipped payment_id=%s reason=no_recipient",
            payment.id,
        )
        return
    if not is_email_service_configured():
        app.logger.warning(
            "deposit_email_skipped payment_id=%s reason=email_service_not_configured",
            payment.id,
        )
        return

    deposited_at = datetime.now(NAIROBI_TIMEZONE).strftime("%d %b %Y, %H:%M EAT")
    user_name = payment.user.full_name
    is_provider_checkout = payment.payment_method in {"paypal", "paystack"}
    provider_label = {
        "paypal": "PayPal",
        "paystack": "Paystack card",
        "mpesa": "M-PESA",
    }.get(payment.payment_method, payment.payment_method.title())
    phone = f"{provider_label} checkout" if is_provider_checkout else (
        f"+{payment.phone}" if payment.phone.startswith("254") else payment.phone
    )
    receipt = payment.provider_reference if is_provider_checkout else payment.mpesa_receipt_number
    receipt = receipt or "Not provided"
    payment_method = provider_label
    subject = f"Wallet recharge received — KES {payment.amount:,} (payment #{payment.id})"
    text_body = (
        "A wallet recharge was confirmed and credited.\n\n"
        f"Payment: #{payment.id}\n"
        f"User: {user_name} (account {payment.user_id})\n"
        f"Amount: KES {payment.amount:,}\n"
        f"Payment method: {payment_method}\n"
        f"Payment contact: {phone}\n"
        f"Provider reference: {receipt}\n"
        f"Confirmed: {deposited_at}"
    )
    escaped_name = html.escape(user_name)
    escaped_phone = html.escape(phone)
    escaped_receipt = html.escape(receipt)
    html_body = f"""
        <html><body style="font-family:Arial,sans-serif;color:#20243a">
          <h2>Wallet recharge received</h2>
          <p>A wallet recharge was confirmed and credited to the member's wallet.</p>
          <table cellpadding="7" cellspacing="0" style="border-collapse:collapse">
            <tr><td><strong>Payment</strong></td><td>#{payment.id}</td></tr>
            <tr><td><strong>User</strong></td><td>{escaped_name} (account {payment.user_id})</td></tr>
            <tr><td><strong>Amount</strong></td><td>KES {payment.amount:,}</td></tr>
            <tr><td><strong>Payment method</strong></td><td>{payment_method}</td></tr>
            <tr><td><strong>Payment contact</strong></td><td>{escaped_phone}</td></tr>
            <tr><td><strong>Provider reference</strong></td><td>{escaped_receipt}</td></tr>
            <tr><td><strong>Confirmed</strong></td><td>{deposited_at}</td></tr>
          </table>
        </body></html>
    """
    send_email(recipient, subject, text_body, html_body)


#------------M-PESA CONFIGURATION--------
def mpesa_api_base_url():
    if app.config["MPESA_ENV"] == "production":
        return "https://api.safaricom.co.ke"
    return "https://sandbox.safaricom.co.ke"


def mpesa_callback_url():
    configured_url = app.config["MPESA_CALLBACK_URL"]
    callback_url = configured_url or f"{base_url}{url_for('mpesa_callback')}"
    callback_token = app.config["MPESA_CALLBACK_TOKEN"]
    if not callback_token:
        return callback_url

    parts = urlsplit(callback_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["callback_token"] = callback_token
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def is_mpesa_configured():
    return bool(
        app.config["MPESA_ENABLED"]
        and app.config["MPESA_CONSUMER_KEY"]
        and app.config["MPESA_CONSUMER_SECRET"]
        and app.config["MPESA_SHORTCODE"]
        and app.config["MPESA_PASSKEY"]
    )


def paypal_api_base_url():
    return (
        "https://api-m.paypal.com"
        if app.config["PAYPAL_ENV"] == "live"
        else "https://api-m.sandbox.paypal.com"
    )


def paypal_kes_per_usd():
    try:
        rate = Decimal(str(app.config.get("PAYPAL_KES_PER_USD") or ""))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return rate if rate.is_finite() and rate > 0 else None


def paypal_credentials_configured():
    return bool(
        app.config.get("PAYPAL_CLIENT_ID")
        and app.config.get("PAYPAL_CLIENT_SECRET")
    )


def is_paypal_configured():
    return bool(
        paypal_credentials_configured()
        and paypal_kes_per_usd()
    )


def is_paystack_configured(user=None):
    # Optional integrations may be unset in the environment. Normalize None
    # (as well as an empty .env value) before checking the key prefix.
    secret_key = app.config.get("PAYSTACK_SECRET_KEY") or ""
    expected_prefix = "sk_live_" if app.config.get("PAYSTACK_ENV") == "live" else "sk_test_"
    if not isinstance(secret_key, str) or not secret_key.startswith(expected_prefix):
        return False
    currency = current_currency_code(user)
    if currency == "USD":
        return bool(app.config.get("PAYSTACK_USD_ENABLED") and currency_kes_per_usd())
    return True


def payment_owner_has_closed_account(payment):
    owner = getattr(payment, "user", None)
    return bool(owner and owner.deleted_at is not None)


def clear_closed_payment_personal_data(payment):
    """Keep the financial ledger, but scrub provider payloads after settlement."""
    if not payment_owner_has_closed_account(payment):
        return
    payment.phone = ""
    payment.response_description = None
    payment.result_description = None
    payment.raw_request = None
    payment.raw_callback = None


def paystack_json_request(method, path, payload=None):
    secret_key = app.config.get("PAYSTACK_SECRET_KEY")
    if not secret_key:
        raise RuntimeError("Card payments are temporarily unavailable. Please contact support.")
    if not re.fullmatch(r"/transaction/(?:initialize|verify/[A-Za-z0-9-]{8,80})", path):
        raise ValueError("Invalid Paystack API path.")
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib_request.Request(
        f"https://api.paystack.co{path}",
        data=body,
        method=method,
        headers={
            "Authorization": f"Bearer {secret_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        },
    )
    try:
        with urllib_request.urlopen(req, timeout=app.config["PAYSTACK_REQUEST_TIMEOUT"]) as response:
            response_body = response.read().decode("utf-8")
        result = json.loads(response_body) if response_body else {}
    except urllib_error.HTTPError as exc:
        provider_type = ""
        provider_code = ""
        provider_message = ""
        try:
            error_body = json.loads(exc.read().decode("utf-8", errors="replace"))
            if isinstance(error_body, dict):
                provider_type = str(error_body.get("type") or "")[:80]
                provider_code = str(error_body.get("code") or "")[:80]
                provider_message = str(error_body.get("message") or "")[:300]
        except (json.JSONDecodeError, UnicodeDecodeError):
            # Some edge-security responses are HTML rather than Paystack JSON.
            pass
        app.logger.warning(
            "Paystack API request failed status=%s type=%s code=%s message=%s",
            exc.code,
            provider_type,
            provider_code,
            provider_message,
        )
        raise RuntimeError("Paystack could not complete this request. Please try again later.") from exc
    except (urllib_error.URLError, json.JSONDecodeError) as exc:
        app.logger.warning("Paystack API request could not be reached or parsed")
        raise RuntimeError("Paystack is temporarily unreachable. Please try again later.") from exc
    if not isinstance(result, dict) or result.get("status") is not True:
        provider_message = result.get("message") if isinstance(result, dict) else ""
        app.logger.warning(
            "Paystack API returned an unsuccessful response message=%s",
            str(provider_message or "")[:240],
        )
        raise RuntimeError("Paystack could not complete this request. Please try again later.")
    data = result.get("data")
    return data if isinstance(data, dict) else {}


def paystack_transaction_matches_payment(transaction, payment):
    if not isinstance(transaction, dict):
        return None
    expected_amount = int(
        (Decimal(str(payment.provider_amount)) * Decimal("100")).to_integral_value()
    )
    reference = transaction.get("reference")
    if (
        transaction.get("status") != "success"
        or str(reference) != str(payment.checkout_request_id)
        or transaction.get("currency") != payment.provider_currency
        or transaction.get("amount") != expected_amount
    ):
        return None
    metadata = transaction.get("metadata")
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except json.JSONDecodeError:
            return None
    if not isinstance(metadata, dict) or str(metadata.get("payment_id")) != str(payment.id):
        return None
    customer = transaction.get("customer")
    if isinstance(customer, dict):
        customer_email = customer.get("email")
        if (
            customer_email
            and not payment_owner_has_closed_account(payment)
            and str(customer_email).strip().lower() != payment.user.email.lower()
        ):
            return None
    transaction_id = transaction.get("id")
    if isinstance(transaction_id, bool) or not isinstance(transaction_id, (int, str)):
        return None
    transaction_id = str(transaction_id)
    if not re.fullmatch(r"\d{1,30}", transaction_id):
        return None
    return transaction_id


def finalize_paystack_transaction(payment, transaction):
    transaction_id = paystack_transaction_matches_payment(transaction, payment)
    if not transaction_id:
        return None, False
    if payment.status == "paid":
        return transaction_id, False
    payment.status = "paid"
    payment.provider_reference = transaction_id
    payment.result_code = 0
    payment.result_description = "Paystack card payment verified."
    payment.raw_callback = {"data": transaction}
    closed_account = payment_owner_has_closed_account(payment)
    if closed_account:
        clear_closed_payment_personal_data(payment)
    else:
        award_first_deposit_referral_rewards(payment)
        award_agent_deposit_commission(payment)
    db.session.commit()
    if not closed_account:
        try:
            send_deposit_notification(payment)
        except Exception:
            app.logger.exception("deposit_email_failed payment_id=%s", payment.id)
    return transaction_id, True


def paypal_amount_for_kes(amount, rate=None):
    rate = rate or paypal_kes_per_usd()
    if not rate or amount <= 0:
        raise ValueError("A valid KES-to-USD conversion rate is required.")
    return (Decimal(amount) / rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def paypal_order_age(order, payment):
    created_at = order.get("create_time") if isinstance(order, dict) else None
    parsed_created_at = None
    if isinstance(created_at, str):
        try:
            parsed_created_at = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        except ValueError:
            parsed_created_at = None
    if parsed_created_at is None:
        parsed_created_at = payment.created_at
    if parsed_created_at is None:
        return None
    if parsed_created_at.tzinfo is None:
        parsed_created_at = parsed_created_at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - parsed_created_at.astimezone(timezone.utc)


def get_paypal_access_token():
    client_id = app.config.get("PAYPAL_CLIENT_ID")
    client_secret = app.config.get("PAYPAL_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise RuntimeError("PayPal payments are temporarily unavailable. Please contact support.")
    credential = f"{client_id}:{client_secret}".encode("utf-8")
    basic_token = base64.b64encode(credential).decode("ascii")
    req = urllib_request.Request(
        f"{paypal_api_base_url()}/v1/oauth2/token",
        data=b"grant_type=client_credentials",
        method="POST",
        headers={
            "Authorization": f"Basic {basic_token}",
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
    )
    try:
        with urllib_request.urlopen(req, timeout=app.config["PAYPAL_REQUEST_TIMEOUT"]) as response:
            body = response.read().decode("utf-8")
        data = json.loads(body) if body else {}
    except urllib_error.HTTPError as exc:
        provider_error = {}
        try:
            provider_error = json.loads(exc.read().decode("utf-8", errors="replace"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            pass
        error_code = str(provider_error.get("error") or "")[:80] if isinstance(provider_error, dict) else ""
        error_description = str(provider_error.get("error_description") or "")[:240] if isinstance(provider_error, dict) else ""
        app.logger.warning(
            "PayPal OAuth request failed status=%s error=%s description=%s",
            exc.code,
            error_code,
            error_description,
        )
        raise RuntimeError("PayPal is temporarily unavailable. Please try again later.") from exc
    except (urllib_error.URLError, json.JSONDecodeError) as exc:
        app.logger.warning("PayPal OAuth request could not be reached or parsed (%s)", type(exc).__name__)
        raise RuntimeError("PayPal is temporarily unavailable. Please try again later.") from exc
    token = data.get("access_token") if isinstance(data, dict) else None
    if not token:
        error_code = str(data.get("error") or "")[:80] if isinstance(data, dict) else ""
        error_description = str(data.get("error_description") or "")[:240] if isinstance(data, dict) else ""
        app.logger.warning(
            "PayPal OAuth response had no access token error=%s description=%s",
            error_code,
            error_description,
        )
        raise RuntimeError("We could not start the PayPal payment. Please try again or contact support.")
    return token


def paypal_json_request(method, path, payload=None, request_id=None):
    if not re.fullmatch(r"/[A-Za-z0-9_./-]+", path):
        raise ValueError("Invalid PayPal API path.")
    token = get_paypal_access_token()
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if request_id:
        headers["PayPal-Request-Id"] = request_id[:108]
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib_request.Request(
        f"{paypal_api_base_url()}{path}",
        data=body,
        method=method,
        headers=headers,
    )
    try:
        with urllib_request.urlopen(req, timeout=app.config["PAYPAL_REQUEST_TIMEOUT"]) as response:
            response_body = response.read().decode("utf-8")
        parsed = json.loads(response_body) if response_body else {}
        return parsed if isinstance(parsed, dict) else {}
    except urllib_error.HTTPError as exc:
        try:
            provider_error = json.loads(exc.read().decode("utf-8", errors="replace"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            provider_error = {}
        debug_id = provider_error.get("debug_id") if isinstance(provider_error, dict) else None
        error_name = provider_error.get("name") if isinstance(provider_error, dict) else None
        error_message = provider_error.get("message") if isinstance(provider_error, dict) else None
        details = provider_error.get("details", []) if isinstance(provider_error, dict) else []
        issue_codes = ",".join(
            str(detail.get("issue", ""))[:80]
            for detail in details[:5]
            if isinstance(detail, dict) and detail.get("issue")
        ) if isinstance(details, list) else ""
        app.logger.warning(
            "PayPal API request failed status=%s debug_id=%s name=%s issues=%s message=%s",
            exc.code,
            str(debug_id or "unknown")[:80],
            str(error_name or "")[:80],
            issue_codes,
            str(error_message or "")[:240],
        )
        raise RuntimeError("PayPal could not complete this request. Please try again or contact support.") from exc
    except (urllib_error.URLError, json.JSONDecodeError) as exc:
        app.logger.warning("PayPal API request could not be reached or parsed")
        raise RuntimeError("PayPal is temporarily unreachable. Please try again later.") from exc


def paypal_capture_matches_payment(order, payment):
    if not isinstance(order, dict) or order.get("id") != payment.checkout_request_id:
        return None
    if order.get("status") != "COMPLETED":
        return None
    expected_value = f"{Decimal(payment.provider_amount):.2f}"
    for unit in order.get("purchase_units", []):
        if not isinstance(unit, dict):
            continue
        local_reference = f"SVA-{payment.id}"
        if not (
            str(unit.get("custom_id")) == str(payment.id)
            or unit.get("invoice_id") == local_reference
        ):
            continue
        amount = unit.get("amount") or {}
        if amount.get("currency_code") != "USD" or amount.get("value") != expected_value:
            continue
        for capture in (unit.get("payments") or {}).get("captures", []):
            capture_amount = capture.get("amount") or {}
            if (
                capture.get("status") == "COMPLETED"
                and capture_amount.get("currency_code") == "USD"
                and capture_amount.get("value") == expected_value
                and capture.get("id")
            ):
                return str(capture["id"])[:80]
    return None


def finalize_paypal_capture(payment, capture_result):
    capture_id = paypal_capture_matches_payment(capture_result, payment)
    if not capture_id:
        return None, False
    if payment.status == "paid":
        return capture_id, False
    payment.status = "paid"
    payment.provider_reference = capture_id
    payment.result_code = 0
    payment.result_description = "PayPal capture completed."
    payment.raw_callback = capture_result
    closed_account = payment_owner_has_closed_account(payment)
    if closed_account:
        clear_closed_payment_personal_data(payment)
    else:
        award_first_deposit_referral_rewards(payment)
        award_agent_deposit_commission(payment)
    db.session.commit()
    if not closed_account:
        try:
            send_deposit_notification(payment)
        except Exception:
            app.logger.exception("deposit_email_failed payment_id=%s", payment.id)
    return capture_id, True


def normalize_mpesa_phone(phone):
    digits = "".join(ch for ch in (phone or "").strip() if ch.isdigit())
    if digits.startswith("0") and len(digits) == 10:
        return f"254{digits[1:]}"
    if digits.startswith("254") and len(digits) == 12:
        return digits
    if digits.startswith("7") and len(digits) == 9:
        return f"254{digits}"
    raise ValueError("Enter a Valid phone number like 07XXXXXXXX or 2547XXXXXXXX.")


def normalize_loan_contact_phone(phone, country_code):
    if country_code == "KE":
        return normalize_mpesa_phone(phone)

    raw_phone = (phone or "").strip()
    if not re.fullmatch(r"\+[0-9().\s-]+", raw_phone):
        raise ValueError("Enter a valid phone number with + and your country calling code.")
    digits = re.sub(r"[^0-9]", "", raw_phone)
    if not 8 <= len(digits) <= 15:
        raise ValueError("Enter a valid phone number with + and your country calling code.")
    return digits


def normalize_agent_contact_phone(phone, country_code):
    if country_code == "KE":
        return normalize_mpesa_phone(phone)
    return normalize_loan_contact_phone(phone, country_code)


def normalize_agent_whatsapp_phone(phone, country_code):
    if country_code == "KE":
        return normalize_kenyan_whatsapp_phone(phone)
    return normalize_loan_contact_phone(phone, country_code)


def normalize_kenyan_whatsapp_phone(phone):
    digits = "".join(ch for ch in (phone or "").strip() if ch.isdigit())
    if digits.startswith("0") and len(digits) == 10 and digits[1] in {"1", "7"}:
        return f"254{digits[1:]}"
    if digits.startswith("254") and len(digits) == 12 and digits[3] in {"1", "7"}:
        return digits
    if len(digits) == 9 and digits[0] in {"1", "7"}:
        return f"254{digits}"
    raise ValueError("Enter a valid Kenyan WhatsApp number, such as 07XXXXXXXX or 01XXXXXXXX.")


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
        "payment_method": payment.payment_method,
        "provider_reference": payment.provider_reference,
        "provider_amount": str(payment.provider_amount) if payment.provider_amount is not None else None,
        "provider_currency": payment.provider_currency,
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
    phone_number = db.Column(db.String(20), nullable=True)
    country_code = db.Column(db.String(2), nullable=True, index=True)
    selected_task_package_key = db.Column(db.String(40), nullable=True)
    reset_token = db.Column(db.String(100), unique=True, nullable=True)
    deleted_at = db.Column(db.DateTime, nullable=True)
    keys = db.relationship('APIKey', backref='user', lazy=True, cascade="all, delete-orphan")
    __table_args__ = (db.Index("idx_users_full_name", "full_name"),)

    def __init__(self, full_name, email, password_hash):
        self.full_name = full_name
        self.email = email
        self.password_hash = password_hash

    def get_id(self):
        return self.id

    @property
    def is_active(self):
        return self.deleted_at is None

    @property
    def is_authenticated(self):
        return True

    @property
    def is_anonymous(self):
        return False


class EmailVerification(db.Model):
    __tablename__ = "email_verifications"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    token_hash = db.Column(db.String(64), nullable=True, unique=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    verified_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)


class ActiveSession(db.Model):
    __tablename__ = "active_sessions"
    session_key = db.Column(db.String(64), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    last_seen_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
    __table_args__ = (
        db.Index("idx_active_sessions_user_seen", "user_id", "last_seen_at"),
        db.Index("idx_active_sessions_last_seen_at", "last_seen_at"),
    )


class UserRole(db.Model):
    __tablename__ = "user_roles"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role_name = db.Column(db.String(32), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
    __table_args__ = (db.UniqueConstraint("user_id", "role_name", name="uq_user_role"),)


class AdminMFA(db.Model):
    __tablename__ = "admin_mfa"
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    secret_encrypted = db.Column(db.String(512), nullable=False)
    verified_at = db.Column(db.DateTime, nullable=True)
    last_counter = db.Column(db.BigInteger, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)


class OAuthIdentity(db.Model):
    __tablename__ = "oauth_identities"
    id = db.Column(db.Integer, primary_key=True)
    provider = db.Column(db.String(32), nullable=False)
    provider_user_id = db.Column(db.String(255), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    user = db.relationship("User", backref=db.backref("oauth_identities", lazy=True))
    __table_args__ = (
        db.UniqueConstraint("provider", "provider_user_id", name="uq_oauth_identity_provider_user"),
    )


class APIKey(db.Model):
    __tablename__ = 'api_keys'
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(64), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=utc_now_naive)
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
    created_at = db.Column(db.DateTime, default=utc_now_naive)


class Payment(db.Model):
    __tablename__ = "payments"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    phone = db.Column(db.String(20), nullable=False)
    amount = db.Column(db.Integer, nullable=False)
    payment_type = db.Column(db.String(32), nullable=False, default="wallet_deposit", index=True)
    payment_method = db.Column(db.String(16), nullable=False, default="mpesa", index=True)
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    merchant_request_id = db.Column(db.String(80), nullable=True, index=True)
    checkout_request_id = db.Column(db.String(80), nullable=True, unique=True, index=True)
    response_code = db.Column(db.String(16), nullable=True)
    response_description = db.Column(db.String(255), nullable=True)
    result_code = db.Column(db.Integer, nullable=True)
    result_description = db.Column(db.String(255), nullable=True)
    mpesa_receipt_number = db.Column(db.String(64), nullable=True)
    provider_reference = db.Column(db.String(80), nullable=True, unique=True, index=True)
    provider_amount = db.Column(db.Numeric(12, 2), nullable=True)
    provider_currency = db.Column(db.String(3), nullable=True)
    exchange_rate = db.Column(db.Numeric(12, 4), nullable=True)
    raw_request = db.Column(db.JSON, nullable=True)
    raw_callback = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now_naive)
    updated_at = db.Column(db.DateTime, default=utc_now_naive, onupdate=utc_now_naive)
    user = db.relationship("User", foreign_keys=[user_id], backref=db.backref("payments", lazy=True))


WALLET_DEPOSIT_PENDING_TIMEOUT_MINUTES = 15
WALLET_DEPOSIT_TIMEOUT_MESSAGE = (
    "No provider confirmation was received within 15 minutes. "
    "If you were charged, contact support with your payment reference."
)


def expire_stale_pending_wallet_deposits(now=None):
    """Mark unconfirmed wallet deposits failed at the shared 15-minute limit."""
    now = now or utc_now_naive()
    cutoff = now - timedelta(minutes=WALLET_DEPOSIT_PENDING_TIMEOUT_MINUTES)
    expired_count = (
        Payment.query.filter(
            Payment.payment_type == "wallet_deposit",
            Payment.status == "pending",
            db.or_(Payment.created_at.is_(None), Payment.created_at <= cutoff),
        )
        .update(
            {
                Payment.status: "failed",
                Payment.result_description: WALLET_DEPOSIT_TIMEOUT_MESSAGE,
                Payment.updated_at: now,
            },
            synchronize_session=False,
        )
    )
    if expired_count:
        db.session.commit()
        app.logger.info(
            "wallet_deposits_expired_after_confirmation_timeout count=%s",
            expired_count,
        )
    return expired_count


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
    loan_term_months = db.Column(db.Integer, nullable=True)
    terms_accepted_at = db.Column(db.DateTime, nullable=True)
    repayment_due_at = db.Column(db.DateTime, nullable=True)
    repaid_at = db.Column(db.DateTime, nullable=True)
    repayment_note = db.Column(db.String(500), nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive, onupdate=utc_now_naive)

    user = db.relationship("User", foreign_keys=[user_id], backref=db.backref("loan_requests", lazy=True))
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    __table_args__ = (
        db.Index("idx_loan_requests_status_created_at", "status", "created_at"),
        db.Index("idx_loan_requests_repayment_due", "status", "repayment_due_at", "repaid_at"),
    )


class WithdrawalRequest(db.Model):
    __tablename__ = "withdrawal_requests"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = db.Column(db.Integer, nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    payout_method = db.Column(db.String(16), nullable=False, default="mpesa")
    payout_details = db.Column(db.String(254), nullable=False, default="")
    payout_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    payout_currency = db.Column(db.String(3), nullable=False, default="KES")
    exchange_rate = db.Column(db.Numeric(12, 4), nullable=True)
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    admin_note = db.Column(db.String(500), nullable=True)
    payout_reference = db.Column(db.String(100), nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    processed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive, onupdate=utc_now_naive)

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
    whatsapp_phone = db.Column(db.String(20), nullable=True)
    whatsapp_contact_consent_at = db.Column(db.DateTime, nullable=True)
    location = db.Column(db.String(100), nullable=False)
    network = db.Column(db.String(16), nullable=False)
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    fee_payment_id = db.Column(db.Integer, db.ForeignKey("payments.id", ondelete="SET NULL"), nullable=True)
    fee_paid_at = db.Column(db.DateTime, nullable=True)
    fee_waived_at = db.Column(db.DateTime, nullable=True)
    fee_waived_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    fee_waiver_note = db.Column(db.String(500), nullable=True)
    fee_waiver_requested_at = db.Column(db.DateTime, nullable=True)
    admin_note = db.Column(db.String(500), nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive, onupdate=utc_now_naive)

    user = db.relationship("User", foreign_keys=[user_id], backref=db.backref("agent_application", uselist=False))
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    fee_waiver_admin = db.relationship("User", foreign_keys=[fee_waived_by])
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
    submitted_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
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
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
    qualified_at = db.Column(db.DateTime, nullable=True)

    referrer = db.relationship("User", foreign_keys=[referrer_user_id], backref=db.backref("sent_referrals", lazy=True))
    referred_user = db.relationship("User", foreign_keys=[referred_user_id], backref=db.backref("received_referral", uselist=False))
    referral_code = db.relationship("APIKey")
    qualifying_payment = db.relationship("Payment")


REFERRAL_REWARD_AMOUNT = 1000
AGENT_DEPOSIT_SHARE_BPS = 8500


class ReferralReward(db.Model):
    __tablename__ = "referral_rewards"
    id = db.Column(db.Integer, primary_key=True)
    referral_id = db.Column(db.Integer, db.ForeignKey("referrals.id", ondelete="CASCADE"), nullable=False)
    recipient_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    recipient_role = db.Column(db.String(16), nullable=False)
    amount = db.Column(db.Integer, nullable=False, default=REFERRAL_REWARD_AMOUNT)
    source_payment_id = db.Column(db.Integer, db.ForeignKey("payments.id", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)

    referral = db.relationship("Referral", backref=db.backref("rewards", lazy=True, cascade="all, delete-orphan"))
    recipient = db.relationship("User", foreign_keys=[recipient_user_id])
    source_payment = db.relationship("Payment", foreign_keys=[source_payment_id])
    __table_args__ = (
        db.UniqueConstraint("referral_id", "recipient_role", name="uq_referral_reward_role"),
        db.Index(
            "idx_referral_rewards_role_created_recipient",
            "recipient_role",
            "created_at",
            "recipient_user_id",
        ),
    )


class AgentDepositCommission(db.Model):
    __tablename__ = "agent_deposit_commissions"
    id = db.Column(db.Integer, primary_key=True)
    referral_id = db.Column(
        db.Integer,
        db.ForeignKey("referrals.id", ondelete="CASCADE"),
        nullable=False,
    )
    recipient_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_payment_id = db.Column(
        db.Integer,
        db.ForeignKey("payments.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    deposit_amount = db.Column(db.Integer, nullable=False)
    cumulative_deposit_amount = db.Column(db.Integer, nullable=False)
    commission_target_amount = db.Column(db.Integer, nullable=False)
    commission_amount = db.Column(db.Integer, nullable=False)
    commission_rate_bps = db.Column(db.Integer, nullable=False, default=AGENT_DEPOSIT_SHARE_BPS)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)

    referral = db.relationship(
        "Referral",
        backref=db.backref("agent_commissions", lazy=True, cascade="all, delete-orphan"),
    )
    recipient = db.relationship("User", foreign_keys=[recipient_user_id])
    source_payment = db.relationship("Payment")
    __table_args__ = (
        db.Index("idx_agent_commissions_recipient_created", "recipient_user_id", "created_at"),
        db.Index("idx_agent_commissions_referral_created", "referral_id", "created_at"),
    )


class PackagePurchase(db.Model):
    __tablename__ = "package_purchases"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    package_key = db.Column(db.String(40), nullable=False)
    package_name = db.Column(db.String(100), nullable=False)
    amount = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)

    user = db.relationship("User", backref=db.backref("package_purchases", lazy=True))
    __table_args__ = (
        db.UniqueConstraint("user_id", "package_key", name="uq_package_purchase_user_package"),
    )


class Investment(db.Model):
    __tablename__ = "investments"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    package_key = db.Column(db.String(40), nullable=False)
    package_name = db.Column(db.String(100), nullable=False)
    principal_amount = db.Column(db.Integer, nullable=False)
    term_key = db.Column(db.String(20), nullable=False)
    term_days = db.Column(db.Integer, nullable=False)
    return_rate_bps = db.Column(db.Integer, nullable=False)
    maturity_amount = db.Column(db.Integer, nullable=False)
    invested_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
    matures_at = db.Column(db.DateTime, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="locked", index=True)
    withdrawn_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)

    user = db.relationship("User", backref=db.backref("investments", lazy=True))
    __table_args__ = (
        db.CheckConstraint("principal_amount > 0", name="ck_investments_principal_positive"),
        db.CheckConstraint("term_days > 0", name="ck_investments_term_positive"),
        db.CheckConstraint("return_rate_bps >= 0", name="ck_investments_return_nonnegative"),
        db.CheckConstraint("maturity_amount >= principal_amount", name="ck_investments_maturity_amount"),
        db.CheckConstraint("status IN ('locked', 'paid')", name="ck_investments_status"),
        db.Index("idx_investments_user_status_maturity", "user_id", "status", "matures_at"),
    )


def accrued_investment_value(investment, now=None):
    """Return principal plus its time-proportional return, rounded to cents."""
    now = now or utc_now_naive()
    principal = Decimal(investment.principal_amount)
    total_return = Decimal(max(investment.maturity_amount - investment.principal_amount, 0))
    duration = investment.matures_at - investment.invested_at
    duration_microseconds = (
        duration.days * 86_400_000_000
        + duration.seconds * 1_000_000
        + duration.microseconds
    )

    if now >= investment.matures_at:
        accrued_return = total_return
    elif now <= investment.invested_at or duration_microseconds <= 0:
        accrued_return = Decimal("0")
    else:
        elapsed = now - investment.invested_at
        elapsed_microseconds = (
            elapsed.days * 86_400_000_000
            + elapsed.seconds * 1_000_000
            + elapsed.microseconds
        )
        elapsed_fraction = Decimal(elapsed_microseconds) / Decimal(duration_microseconds)
        accrued_return = total_return * elapsed_fraction

    return (principal + accrued_return).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class DailyVoucherRedemption(db.Model):
    __tablename__ = "daily_voucher_redemptions"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    redeemed_on = db.Column(db.Date, nullable=False)
    package_purchase_id = db.Column(
        db.Integer,
        db.ForeignKey("package_purchases.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    discount_amount = db.Column(db.Integer, nullable=False)
    qualifying_deposit_amount = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)

    user = db.relationship("User", foreign_keys=[user_id])
    package_purchase = db.relationship("PackagePurchase", foreign_keys=[package_purchase_id])
    __table_args__ = (
        db.UniqueConstraint("user_id", "redeemed_on", name="uq_daily_voucher_user_day"),
        db.CheckConstraint("discount_amount > 0", name="ck_daily_voucher_positive_discount"),
        db.CheckConstraint("qualifying_deposit_amount >= 1000", name="ck_daily_voucher_qualifying_deposit"),
        db.Index("idx_daily_voucher_redemptions_day", "redeemed_on"),
    )


class TaskOffer(db.Model):
    __tablename__ = "task_offers"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(120), nullable=False)
    task_type = db.Column(db.String(24), nullable=False, default="sponsored_visit")
    description = db.Column(db.Text, nullable=False)
    instructions = db.Column(db.Text, nullable=False)
    destination_url = db.Column(db.String(500), nullable=True)
    promo_image_url = db.Column(db.String(500), nullable=True)
    package_key = db.Column(db.String(40), nullable=False, default="whatsapp-earn")
    target_country = db.Column(db.String(3), nullable=False, default="ALL", index=True)
    audience = db.Column(db.String(20), nullable=False, default="all_members")
    reward_amount = db.Column(db.Integer, nullable=False)
    budget_amount = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(16), nullable=False, default="active", index=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive, onupdate=utc_now_naive)

    creator = db.relationship("User", foreign_keys=[created_by])
    __table_args__ = (
        db.Index("idx_task_offers_status_created_at", "status", "created_at"),
    )


class TaskSubmission(db.Model):
    __tablename__ = "task_submissions"
    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(db.Integer, db.ForeignKey("task_offers.id", ondelete="CASCADE"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    proof = db.Column(db.Text, nullable=False)
    proof_url = db.Column(db.String(500), nullable=True)
    claimed_view_count = db.Column(db.Integer, nullable=True)
    verified_view_count = db.Column(db.Integer, nullable=True)
    reward_amount = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(16), nullable=False, default="pending", index=True)
    review_note = db.Column(db.String(500), nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    submitted_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    reward_credited_at = db.Column(db.DateTime, nullable=True)

    task = db.relationship("TaskOffer", backref=db.backref("submissions", lazy=True))
    submitter = db.relationship("User", foreign_keys=[user_id], backref=db.backref("task_submissions", lazy=True))
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    __table_args__ = (
        db.UniqueConstraint("task_id", "user_id", name="uq_task_submission_user_task"),
        db.Index("idx_task_submissions_task_status", "task_id", "status"),
        db.Index("idx_task_submissions_status_submitted_at", "status", "submitted_at"),
    )


@login_manager.user_loader
def load_user(user_id):
    user = db.session.get(User, int(user_id))
    return user if user and user.is_active else None


def get_oauth_client(provider):
    if provider != "google":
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


def make_passport_invite_token(user_id):
    return passport_serializer.dumps({"user_id": int(user_id), "disclosure_version": 2})


def passport_disclosure_version(token):
    if not token:
        return 1
    try:
        payload = passport_serializer.loads(token)
        return max(1, int(payload.get("disclosure_version", 1)))
    except (BadSignature, TypeError, ValueError, AttributeError):
        return 1


def passport_inviter_id_from_token(token):
    if not token:
        return None
    try:
        payload = passport_serializer.loads(token)
        user_id = int(payload.get("user_id"))
    except (BadSignature, TypeError, ValueError, AttributeError):
        return None
    inviter = db.session.get(User, user_id)
    return user_id if inviter and inviter.is_active else None


def passport_stats_for_user(user):
    completed_tasks = TaskSubmission.query.filter_by(
        user_id=user.id,
        status="approved",
    ).filter(TaskSubmission.reward_credited_at.isnot(None)).count()
    invited_members = Referral.query.filter_by(referrer_user_id=user.id).count()
    qualified_invites = Referral.query.filter_by(
        referrer_user_id=user.id,
        status="rewarded",
    ).count()
    is_agent = user_has_role(user, "agent")
    first_name = next(iter((user.full_name or "").strip().split()), "SkyView member")[:32]
    return {
        "display_name": first_name,
        "completed_tasks": completed_tasks,
        "invited_members": invited_members,
        "qualified_invites": qualified_invites,
        "is_agent": is_agent,
        "milestones": [
            label for condition, label in (
                (completed_tasks >= 1, "First task completed"),
                (completed_tasks >= 5, "Five tasks completed"),
                (invited_members >= 1, "First friend invited"),
                (qualified_invites >= 1, "First invited member completed a wallet recharge"),
                (is_agent, "Approved SkyView agent"),
            ) if condition
        ],
    }


def attach_passport_invite(referred_user, inviter_user_id):
    if not inviter_user_id or int(inviter_user_id) == referred_user.id:
        return None
    inviter = db.session.get(User, int(inviter_user_id))
    if (
        not inviter
        or not inviter.is_active
        or Referral.query.filter_by(referred_user_id=referred_user.id).first()
    ):
        return None

    referral = Referral(
        referrer_user_id=inviter.id,
        referred_user_id=referred_user.id,
    )
    db.session.add(referral)
    return referral


def agent_whatsapp_support_contact(user_id):
    application = AgentApplication.query.filter_by(
        user_id=user_id,
        status="approved",
    ).first()
    if (
        not application
        or not application.whatsapp_phone
        or not application.whatsapp_contact_consent_at
        or not user_has_role(application.user, "agent")
    ):
        return None

    try:
        phone = normalize_agent_whatsapp_phone(
            application.whatsapp_phone,
            application.user.country_code,
        )
    except ValueError:
        app.logger.warning(
            "agent_whatsapp_contact_invalid agent_user_id=%s application_id=%s",
            user_id,
            application.id,
        )
        return None

    message = "Hi, I found your Sky View Agency invite and need help with wallet recharges or my account."
    return {
        "phone": phone,
        "url": f"https://wa.me/{phone}?{urlencode({'text': message})}",
        "name": application.user.full_name,
    }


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
    referral_key.last_used_at = utc_now_naive()
    return referral


def award_first_deposit_referral_rewards(payment):
    if payment.payment_type != "wallet_deposit" or payment.status != "paid":
        return False
    referral = (
        Referral.query.filter_by(referred_user_id=payment.user_id)
        .with_for_update()
        .first()
    )
    if not referral or referral.status in {"rewarded", "closed"}:
        return False

    referral.status = "rewarded"
    referral.qualifying_payment_id = payment.id
    referral.qualified_at = utc_now_naive()
    if not referral.referral_code_id or not user_has_role(referral.referrer, "agent"):
        return True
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


def reconcile_referral_agent_commissions(referral, credited_at=None):
    referral = Referral.query.filter_by(id=referral.id).with_for_update().first()
    if (
        not referral
        or referral.status == "closed"
        or not referral.referral_code_id
        or not user_has_role(referral.referrer, "agent")
    ):
        return 0

    paid_deposits = (
        Payment.query.filter_by(
            user_id=referral.referred_user_id,
            payment_type="wallet_deposit",
            status="paid",
        )
        .order_by(
            db.func.coalesce(Payment.updated_at, Payment.created_at).asc(),
            Payment.created_at.asc(),
            Payment.id.asc(),
        )
        .all()
    )
    if not paid_deposits:
        return 0

    initial_agent_reward = ReferralReward.query.filter_by(
        referral_id=referral.id,
        recipient_role="referrer",
    ).first()
    if not initial_agent_reward and referral.status != "rewarded":
        award_first_deposit_referral_rewards(paid_deposits[0])

    initial_reward_amount = int(
        db.session.query(db.func.coalesce(db.func.sum(ReferralReward.amount), 0))
        .filter(
            ReferralReward.referral_id == referral.id,
            ReferralReward.recipient_role == "referrer",
        )
        .scalar()
        or 0
    )
    existing_commissions = {
        commission.source_payment_id: commission
        for commission in AgentDepositCommission.query.filter_by(referral_id=referral.id).all()
    }

    cumulative_deposits = 0
    commission_credited = 0
    created_count = 0
    for deposit in paid_deposits:
        cumulative_deposits += int(deposit.amount)
        target_share = (
            cumulative_deposits * AGENT_DEPOSIT_SHARE_BPS
        ) // 10_000
        remaining_share_target = max(target_share - initial_reward_amount, 0)
        existing = existing_commissions.get(deposit.id)
        if existing:
            commission_credited += int(existing.commission_amount)
            continue

        incremental_commission = max(remaining_share_target - commission_credited, 0)
        db.session.add(AgentDepositCommission(
            referral_id=referral.id,
            recipient_user_id=referral.referrer_user_id,
            source_payment_id=deposit.id,
            deposit_amount=int(deposit.amount),
            cumulative_deposit_amount=cumulative_deposits,
            commission_target_amount=target_share,
            commission_amount=incremental_commission,
            commission_rate_bps=AGENT_DEPOSIT_SHARE_BPS,
            created_at=(credited_at or deposit.updated_at or deposit.created_at or utc_now_naive()),
        ))
        commission_credited += incremental_commission
        created_count += 1

    return created_count


def award_agent_deposit_commission(payment):
    if payment.payment_type != "wallet_deposit" or payment.status != "paid":
        return 0
    if AgentDepositCommission.query.filter_by(source_payment_id=payment.id).first():
        return 0
    referral = Referral.query.filter_by(referred_user_id=payment.user_id).first()
    if not referral:
        return 0
    return reconcile_referral_agent_commissions(referral, credited_at=utc_now_naive())


def reconcile_existing_agent_deposit_commissions():
    if AgentDepositCommission.query.first():
        return

    referral_ids = [
        row[0]
        for row in (
            db.session.query(Referral.id)
            .join(Payment, Payment.user_id == Referral.referred_user_id)
            .filter(
                Payment.payment_type == "wallet_deposit",
                Payment.status == "paid",
            )
            .distinct()
            .all()
        )
    ]
    for referral_id in referral_ids:
        referral = Referral.query.filter_by(id=referral_id).with_for_update().first()
        if referral:
            reconcile_referral_agent_commissions(referral)


def referral_reward_balance(user_id):
    total = (
        db.session.query(db.func.coalesce(db.func.sum(ReferralReward.amount), 0))
        .filter_by(recipient_user_id=user_id)
        .scalar()
    )
    return int(total or 0)


def agent_deposit_commission_balance(user_id):
    total = (
        db.session.query(db.func.coalesce(db.func.sum(AgentDepositCommission.commission_amount), 0))
        .filter_by(recipient_user_id=user_id)
        .scalar()
    )
    return int(total or 0)


def qualifying_agent_referrals_query(agent_user_id=None):
    has_qualifying_client_activity = db.or_(
        db.exists().where(PackagePurchase.user_id == Referral.referred_user_id),
        db.exists().where(Investment.user_id == Referral.referred_user_id),
        db.exists().where(LoanRequest.user_id == Referral.referred_user_id),
        db.exists().where(AgentApplication.user_id == Referral.referred_user_id),
    )
    query = Referral.query.filter(
        Referral.referral_code_id.isnot(None),
        has_qualifying_client_activity,
    )
    if agent_user_id is not None:
        query = query.filter(Referral.referrer_user_id == agent_user_id)
    return query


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


def login_or_create_social_user(
    profile,
    provider,
    referral_code="",
    passport_inviter_id=None,
    signup_phone=None,
    signup_country_code=None,
    allow_create=True,
):
    provider_user_id = profile.get("provider_user_id")
    if not provider_user_id:
        raise ValueError(f"{provider.title()} did not return an account identifier.")

    identity = OAuthIdentity.query.filter_by(
        provider=provider,
        provider_user_id=provider_user_id,
    ).first()
    if identity:
        user = identity.user
    else:
        # Attach a verified provider identity to an existing account with the same email.
        user = User.query.filter_by(email=profile["email"]).first()
    if not user:
        if not allow_create:
            raise ValueError("No account was found for this Google address. Choose Register to create one.")
        if not signup_phone or signup_country_code not in COUNTRY_NAME_BY_CODE:
            raise ValueError("Enter your phone number and country on the registration page before creating an account.")
        user = User(
            full_name=profile["name"],
            email=profile["email"],
            password_hash=social_password_hash(),
        )
        user.phone_number = signup_phone
        user.country_code = signup_country_code
        db.session.add(user)
        db.session.flush()
        grant_configured_admin_role(user)
        code = find_referral_key(referral_code) if referral_code else None
        if referral_code and not code:
            raise ValueError("That referral code is invalid or expired.")
        if code:
            attach_referral(user, code)
        elif passport_inviter_id:
            attach_passport_invite(user, passport_inviter_id)
    if not identity:
        db.session.add(OAuthIdentity(
            provider=provider,
            provider_user_id=provider_user_id,
            user_id=user.id,
        ))

    mark_email_verified(user)
    db.session.commit()

    login_user(user)
    session.pop("control_center_user_id", None)
    session.pop("control_center_authenticated_at", None)
    session.pop("admin_mfa_setup_user_id", None)
    session.pop("admin_mfa_setup_started_at", None)
    return user


@app.route("/auth/<provider>", methods=["GET", "POST"])
def oauth_login(provider):
    source = request.form if request.method == "POST" else request.args
    session.pop("oauth_signup_phone", None)
    session.pop("oauth_signup_country_code", None)
    section = source.get("section", "register")
    if section not in {"register", "login"}:
        section = "register"
    referral_code = normalize_referral_code(source.get("referral_code", ""))

    signup_phone = None
    signup_country_code = None
    if request.method == "POST" and not valid_csrf_request():
        abort(400)
    if section == "register":
        if request.method != "POST":
            flash("Enter your phone number and country before creating an account with Google.", "warning")
            return redirect(url_for("form2", next="register"))
        signup_country_code = request.form.get("country_code", "").strip().upper()
        if signup_country_code not in COUNTRY_NAME_BY_CODE:
            flash("Choose your country before creating an account.", "danger")
            return redirect(url_for("form2", next="register"))
        _, country_error = validate_country_location(signup_country_code)
        if country_error:
            detected_country = detected_country_code()
            flash(country_error, "danger")
            return redirect(url_for(
                "form2",
                next="register",
                country_code=detected_country or signup_country_code,
            ))
        try:
            signup_phone = normalize_loan_contact_phone(
                request.form.get("phone", ""), signup_country_code
            )
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for(
                "form2", next="register", country_code=signup_country_code
            ))

    if app.config.get("TURNSTILE_ENABLED"):
        if request.method != "POST":
            flash("Complete the security check on the sign-in page first.", "warning")
            return redirect(url_for("form2", next=section))
        if not valid_csrf_request():
            abort(400)
        if not verify_turnstile_response(
            request.form.get("cf-turnstile-response", "").strip()
        ):
            flash("Please complete the security check and try again.", "warning")
            return redirect(url_for("form2", next=section, referral_code=referral_code))

    client = get_oauth_client(provider)
    if not client:
        flash("Google sign-in is temporarily unavailable. Please try again or use email and password.", "warning")
        return redirect(url_for("form2", next=section))

    session["oauth_section"] = section
    session["oauth_referral_code"] = (
        referral_code if section == "register" else ""
    )
    passport_token = (
        source.get("passport_invite", "").strip()
        or session.get("passport_invite_token", "")
        if section == "register" else ""
    )
    session["oauth_passport_inviter_id"] = passport_inviter_id_from_token(passport_token)
    session["oauth_signup_phone"] = signup_phone or ""
    session["oauth_signup_country_code"] = signup_country_code or ""
    try:
        return client.authorize_redirect(oauth_redirect_uri(provider))
    except Exception as exc:
        app.logger.exception("OAuth redirect failed for %s", provider)
        session.pop("oauth_signup_phone", None)
        session.pop("oauth_signup_country_code", None)
        flash("We couldn’t start Google sign-in. Please try again or contact support.", "danger")
        return redirect(url_for("form2", next=section))


@app.route("/auth/<provider>/callback")
def oauth_callback(provider):
    client = get_oauth_client(provider)
    if not client:
        session.pop("oauth_signup_phone", None)
        session.pop("oauth_signup_country_code", None)
        flash("Google sign-in is temporarily unavailable. Please try again or use email and password.", "warning")
        return redirect(url_for("form2"))

    try:
        if provider != "google":
            session.pop("oauth_signup_phone", None)
            session.pop("oauth_signup_country_code", None)
            flash("Unsupported sign up provider.", "danger")
            return redirect(url_for("form2"))
        profile = get_verified_google_profile(client)

        user = login_or_create_social_user(
            profile,
            provider,
            referral_code=session.get("oauth_referral_code", ""),
            passport_inviter_id=session.get("oauth_passport_inviter_id"),
            signup_phone=session.get("oauth_signup_phone"),
            signup_country_code=session.get("oauth_signup_country_code"),
            allow_create=session.get("oauth_section") == "register",
        )
        session.pop("oauth_section", None)
        session.pop("oauth_referral_code", None)
        session.pop("oauth_passport_inviter_id", None)
        session.pop("oauth_signup_phone", None)
        session.pop("oauth_signup_country_code", None)
        session.pop("passport_invite_token", None)
        session.pop("invite_referral_code", None)
        return redirect(
            url_for("country_selection")
            if not user.country_code
            else url_for("dashboard")
        )
    except Exception as exc:
        app.logger.exception("OAuth callback failed for %s", provider)
        section = session.pop("oauth_section", "register")
        session.pop("oauth_referral_code", None)
        session.pop("oauth_passport_inviter_id", None)
        session.pop("oauth_signup_phone", None)
        session.pop("oauth_signup_country_code", None)
        session.pop("invite_referral_code", None)
        flash("We couldn’t complete Google sign-in. Please try again or contact support.", "danger")
        return redirect(url_for("form2", next=section))

@app.route("/favicon.ico")
def favicon():
    return redirect(url_for("static", filename="favicon.png"))


@app.route("/robots.txt")
def robots_txt():
    blocked_paths = (
        "/account-settings",
        "/agent-program",
        "/api-keys",
        "/ask",
        "/auth/",
        "/chatbot",
        "/control-center",
        "/country-selection",
        "/dashboard",
        "/deposit",
        "/recharge",
        "/grok-models",
        "/Loans",
        "/loans",
        "/packages",
        "/payments/",
        "/presence/",
        "/referral-code",
        "/referrals/validate",
        "/rewards",
        "/reset/",
        "/Rewardss",
        "/support",
        "/tasks",
        "/wallet",
        "/withdrawals",
        "/logout",
    )
    lines = ["User-agent: *", "Allow: /"]
    lines.extend(f"Disallow: {path}" for path in blocked_paths)
    lines.append(f"Sitemap: {base_url}/sitemap.xml")
    response = app.response_class("\n".join(lines) + "\n", mimetype="text/plain")
    response.headers["Cache-Control"] = "public, max-age=3600"
    return response


@app.route("/sitemap.xml")
def sitemap_xml():
    public_endpoints = ("form2", "trust_center", "terms", "privacy", "contact")
    urls = [f"{base_url}{url_for(endpoint)}" for endpoint in public_endpoints]
    xml_lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    xml_lines.extend(
        f"  <url><loc>{html.escape(page_url, quote=True)}</loc></url>"
        for page_url in urls
    )
    xml_lines.append("</urlset>")
    response = app.response_class("\n".join(xml_lines) + "\n", mimetype="application/xml")
    response.headers["Cache-Control"] = "public, max-age=3600"
    return response


# ----------------- REFERRAL INVITE ROUTE -----------------
@app.get("/invite/<code>")
def referral_invite(code):
    referral_key = find_referral_key(code)
    if not referral_key:
        flash("This invite link is no longer available. You can still create an account.", "warning")
        return redirect(url_for("form2", next="register"))

    session["invite_referral_code"] = referral_key.key[:10].upper()
    session.pop("passport_invite_token", None)
    return redirect(url_for("form2"))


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
@limiter.limit(
    "5 per hour",
    key_func=lambda: hashed_form_value_rate_key("register-account", "email"),
    methods=["POST"],
    deduct_when=is_registration_attempt,
    error_message="Too many account creation attempts. Please wait and try again.",
)
@limiter.limit(
    "30 per hour",
    key_func=get_client_ip,
    methods=["POST"],
    deduct_when=is_registration_attempt,
)
@limiter.limit(
    "3 per hour",
    key_func=lambda: hashed_form_value_rate_key("password-reset-request", "email"),
    methods=["POST"],
    deduct_when=is_forgot_password_attempt,
    error_message="Too many password reset requests for this address. Please wait and try again.",
)
@limiter.limit(
    "10 per hour",
    key_func=get_client_ip,
    methods=["POST"],
    deduct_when=is_forgot_password_attempt,
)
@limiter.limit(
    "3 per hour",
    key_func=lambda: hashed_form_value_rate_key("email-verification-resend", "email"),
    methods=["POST"],
    deduct_when=is_resend_email_verification_attempt,
    error_message="Too many confirmation email requests for this address. Please wait and try again.",
)
@limiter.limit(
    "10 per hour",
    key_func=get_client_ip,
    methods=["POST"],
    deduct_when=is_resend_email_verification_attempt,
)
def form2():
    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)
        action = request.form.get("action", "").strip().lower()
        if action not in {"register", "login", "forgot", "resend_verification"}:
            flash("Invalid request.", "danger")
            return redirect(url_for("form2"))

        if app.config.get("TURNSTILE_ENABLED") and not verify_turnstile_response(
            request.form.get("cf-turnstile-response", "").strip()
        ):
            flash("Please complete the security check and try again.", "warning")
            return redirect(url_for(
                "form2",
                next="login" if action == "resend_verification" else action,
            ))

        if action == "resend_verification":
            if not app.config["EMAIL_VERIFICATION_REQUIRED"]:
                flash("You can sign in without email confirmation during local development.", "info")
                return redirect(url_for("form2", next="login"))
            email = request.form.get("email", "").strip().lower()
            user = User.query.filter_by(email=email).first() if email else None
            verification = (
                EmailVerification.query.filter_by(user_id=user.id).first()
                if user else None
            )
            if user and verification and verification.verified_at is None:
                token = rotate_email_verification_token(user)
                db.session.commit()
                try:
                    if not is_email_service_configured():
                        raise RuntimeError("Transactional email is not configured")
                    send_email_verification(
                        user.email,
                        user.full_name,
                        f"{base_url}{url_for('confirm_email', token=token)}",
                    )
                except Exception:
                    app.logger.exception(
                        "Email confirmation resend failed user_id=%s", user.id
                    )
            flash(
                "If this email belongs to an account that still needs confirmation, "
                "we’ll send a fresh link. Check your inbox and Spam folder; if it "
                "doesn’t arrive, contact support.",
                "success",
            )
            return redirect(url_for("form2", next="login"))

        # ----------------- REGISTER -----------------
        if action == "register":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "").strip()
            confirm_password = request.form.get("confirmPassword", "").strip()
            referral_code = normalize_referral_code(request.form.get("referral_code", ""))
            passport_inviter_id = passport_inviter_id_from_token(
                session.get("passport_invite_token", "")
            )
            country_code = request.form.get("country_code", "").strip().upper()
            phone = request.form.get("phone", "").strip()

            if country_code not in COUNTRY_NAME_BY_CODE:
                flash("Choose your country before creating an account.", "danger")
                return redirect(url_for("form2", next="register"))

            detected_country, country_error = validate_country_location(country_code)
            if country_error:
                reason = (
                    f"selected={country_code},detected={detected_country}"
                    if detected_country else "location_unavailable"
                )
                log_security_event("registration_country_check_failed", reason=reason)
                flash(country_error, "danger")
                return redirect(
                    url_for("form2", next="register", country_code=detected_country)
                    if detected_country else url_for("form2", next="register")
                )

            try:
                normalized_phone = normalize_loan_contact_phone(phone, country_code)
            except ValueError as exc:
                flash(str(exc), "danger")
                return redirect(url_for(
                    "form2", next="register", country_code=country_code
                ))

            if not name or not email or not password or not confirm_password:
                flash("Name, email, phone number, password, and confirm password are required.", "danger")
                return redirect(url_for(
                    "form2", next="register", country_code=country_code
                ))

            if password != confirm_password:
                flash("Passwords do not match.", "danger")
                return redirect(url_for("form2"))

            password_error = password_policy_error(password)
            if password_error:
                flash(password_error, "danger")
                return redirect(url_for("form2", next="register"))

            if len(name) > 100 or len(email) > 100:
                flash("Name and email must be no longer than 100 characters.", "danger")
                return redirect(url_for("form2", next="register"))

            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                flash("Enter a valid email address.", "danger")
                return redirect(url_for("form2", next="register"))

            existing_user = User.query.filter_by(email=email).first()

            if existing_user:
                flash("We could not create an account with those details. If you already registered, sign in or reset your password.", "warning")
                return redirect(url_for("form2"))

            referral_key = None
            if referral_code:
                referral_key = find_referral_key(referral_code)
                if not referral_key:
                    flash("Referral code is invalid. Please check the code and try again.", "danger")
                    return redirect(url_for("form2", next="register"))

            hashed = bcrypt.generate_password_hash(password).decode("utf-8")
            new_user = User(full_name=name, email=email, password_hash=hashed)
            new_user.phone_number = normalized_phone
            new_user.country_code = country_code
            db.session.add(new_user)
            db.session.flush()
            grant_configured_admin_role(new_user)
            if referral_key:
                attach_referral(new_user, referral_key)
            elif passport_inviter_id:
                attach_passport_invite(new_user, passport_inviter_id)
            verification_token = None
            if app.config["EMAIL_VERIFICATION_REQUIRED"]:
                verification_token = rotate_email_verification_token(new_user)
            db.session.commit()
            session.pop("passport_invite_token", None)
            session.pop("invite_referral_code", None)

            if verification_token:
                try:
                    if not is_email_service_configured():
                        raise RuntimeError("Transactional email is not configured")
                    send_email_verification(
                        new_user.email,
                        new_user.full_name,
                        f"{base_url}{url_for('confirm_email', token=verification_token)}",
                    )
                except Exception:
                    app.logger.exception(
                        "Email confirmation delivery failed user_id=%s", new_user.id
                    )
                flash(
                    "Account created. Confirm your email before signing in. Check your "
                    "inbox and Spam folder; if the link doesn’t arrive, request a new "
                    "confirmation link from the login screen.",
                    "success",
                )
            else:
                flash("Account created. You can now sign in.", "success")
            return redirect(url_for("form2", next="login", country_code=country_code))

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
                verification = EmailVerification.query.filter_by(user_id=user.id).first()
                if (
                    app.config["EMAIL_VERIFICATION_REQUIRED"]
                    and verification
                    and verification.verified_at is None
                ):
                    flash(
                        "Confirm your email before signing in. Check your inbox, or "
                        "request a new confirmation link below.",
                        "warning",
                    )
                    return redirect(url_for("form2", next="login"))
                login_user(user)
                session.pop("control_center_user_id", None)
                session.pop("control_center_authenticated_at", None)
                session.pop("admin_mfa_setup_user_id", None)
                session.pop("admin_mfa_setup_started_at", None)
                session.pop("passport_invite_token", None)
                session.pop("invite_referral_code", None)
                return redirect(url_for("dashboard"))

            log_security_event("login_failed", identifier, "invalid_credentials")
            flash("Invalid credentials", "danger")
            return redirect(url_for("form2", next="login"))

        # ----------------- FORGOT PASSWORD -----------------
        elif action == "forgot":
            email = request.form.get("email", "").strip().lower()

            if not email:
                flash("Enter the email address associated with your account.", "danger")
                return redirect(url_for("form2", next="forgot"))

            user = User.query.filter_by(email=email).first()

            if not user:
                app.logger.warning(
                    "Password reset email not sent: no local account matched the submitted address"
                )
                flash(PASSWORD_RESET_GENERIC_MESSAGE, "success")
                return redirect(url_for("form2", next="forgot"))

            token = serializer.dumps(email, salt="reset-password")
            reset_link = f"{base_url}/reset/{token}"

            if not is_email_service_configured():
                app.logger.error(
                    "Password reset email was not sent: Resend is not configured",
                )
                flash(PASSWORD_RESET_GENERIC_MESSAGE, "success")
                return redirect(url_for("form2", next="forgot"))

            user.reset_token = token
            db.session.commit()

            try:
                send_reset_email(email, reset_link)
            except Exception:
                app.logger.exception(
                    "Password reset email delivery failed via Resend",
                )
                try:
                    user.reset_token = None
                    db.session.commit()
                except Exception:
                    app.logger.exception("Failed to clear reset token after mail error")

                flash(PASSWORD_RESET_GENERIC_MESSAGE, "success")
                return redirect(url_for("form2", next="forgot"))

            flash(PASSWORD_RESET_GENERIC_MESSAGE, "success")
            return redirect(url_for("form2", next="forgot"))

        return redirect(url_for("form2"))

    section = request.args.get("next", "register")
    if section not in {"register", "login", "forgot"}:
        section = "register"
    query_referral_code = request.args.get("referral_code", "").strip()
    referral_code = normalize_referral_code(
        query_referral_code or session.get("invite_referral_code", "")
    )
    if not query_referral_code and referral_code and not find_referral_key(referral_code):
        referral_code = ""
        session.pop("invite_referral_code", None)
    passport_token = request.args.get("passport_invite", "").strip()
    if passport_token:
        if passport_inviter_id_from_token(passport_token):
            session["passport_invite_token"] = passport_token
            if not query_referral_code:
                referral_code = ""
                session.pop("invite_referral_code", None)
        else:
            session.pop("passport_invite_token", None)
    selected_country_code = request.args.get("country_code", "").strip().upper()
    if selected_country_code not in COUNTRY_NAME_BY_CODE:
        selected_country_code = ""
    visitor_country = detected_country_code()
    detected_country = (
        visitor_country
        if app.config.get("COUNTRY_LOCATION_ENFORCEMENT") else None
    )
    if detected_country:
        selected_country_code = detected_country
    referral_key = find_referral_key(referral_code) if referral_code else None
    referral_support_contact = (
        agent_whatsapp_support_contact(referral_key.user_id) if referral_key else None
    )
    return render_template(
        "form2.html",
        section=section,
        selected_country_code=selected_country_code,
        detected_country_code=detected_country,
        visitor_country_code=visitor_country,
        detected_country_name=COUNTRY_NAME_BY_CODE.get(detected_country, "") if detected_country else "",
        country_location_enforcement=app.config.get("COUNTRY_LOCATION_ENFORCEMENT"),
        turnstile_enabled=app.config.get("TURNSTILE_ENABLED"),
        turnstile_site_key=app.config.get("TURNSTILE_SITE_KEY"),
        referral_code=referral_code,
        has_invitation=bool(referral_code or session.get("passport_invite_token")),
        passport_invite_token=session.get("passport_invite_token", ""),
        referral_support_whatsapp_url=(
            referral_support_contact["url"] if referral_support_contact else None
        ),
        referral_support_name=(
            referral_support_contact["name"] if referral_support_contact else None
        ),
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
MINIMUM_WALLET_DEPOSIT = 500
TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET = 2200
TASK_OFFER_AVAILABLE_DAYS = 5
WHATSAPP_VIEW_REWARD = 100
LOAN_DEPOSIT_BANDS = (
    {"deposit_minimum": 7000, "maximum_loan": 15500, "repayment_months": 2},
    {"deposit_minimum": 10000, "maximum_loan": 20000, "repayment_months": 3},
    {"deposit_minimum": 15000, "maximum_loan": 30000, "repayment_months": 5},
)
MINIMUM_LOAN_DEPOSIT = LOAN_DEPOSIT_BANDS[0]["deposit_minimum"]
AGENT_PROGRAM_FEE = 5000
WITHDRAWAL_PACKAGES = (5500, 7500, 10000, 15000, 20000, 25000, 30000, 35000)
WITHDRAWAL_REVIEW_HOURS = 12


def qualifying_loan_balance_for_wallet(wallet):
    """Count only successful deposits still covered by available wallet funds."""
    return min(int(wallet["deposit_balance"]), int(wallet["available_balance"]))


def maximum_loan_for_deposit_balance(deposit_balance):
    """Return the highest loan cap unlocked by the member's qualifying deposits."""
    for band in reversed(LOAN_DEPOSIT_BANDS):
        if deposit_balance >= band["deposit_minimum"]:
            return band["maximum_loan"]
    return 0


def loan_repayment_term_months(deposit_balance):
    """Return the repayment term for the qualifying wallet-recharge band."""
    for band in reversed(LOAN_DEPOSIT_BANDS):
        if deposit_balance >= band["deposit_minimum"]:
            return band["repayment_months"]
    return None


def add_calendar_months(value, months):
    """Add calendar months while clamping month-end dates (for example Jan 31)."""
    month_index = value.month - 1 + int(months)
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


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
    referral_credit_total = referral_reward_balance(user_id)
    agent_commission_total = agent_deposit_commission_balance(user_id)
    task_credit_query = (
        db.session.query(db.func.coalesce(db.func.sum(TaskSubmission.reward_amount), 0))
        .select_from(TaskSubmission)
        .join(TaskOffer, TaskOffer.id == TaskSubmission.task_id)
        .filter(
            TaskSubmission.user_id == user_id,
            TaskSubmission.reward_credited_at.isnot(None),
        )
    )
    task_entitlement_exists = db.exists().where(
        db.and_(
            PackagePurchase.user_id == TaskSubmission.user_id,
            db.or_(
                PackagePurchase.package_key == TaskOffer.package_key,
                PackagePurchase.package_key == ALL_INCLUSIVE_PACKAGE_KEY,
            ),
        )
    )
    task_credit_total = task_credit_query.filter(task_entitlement_exists).scalar()
    locked_task_credit_total = task_credit_query.filter(~task_entitlement_exists).scalar()
    all_task_credit_total = int(task_credit_total or 0) + int(locked_task_credit_total or 0)
    package_spend_total = (
        db.session.query(db.func.coalesce(db.func.sum(PackagePurchase.amount), 0))
        .filter_by(user_id=user_id)
        .scalar()
    )
    investment_principal_locked = (
        db.session.query(db.func.coalesce(db.func.sum(Investment.principal_amount), 0))
        .filter(
            Investment.user_id == user_id,
            Investment.status == "locked",
        )
        .scalar()
    )
    investment_maturity_credits = (
        db.session.query(db.func.coalesce(db.func.sum(Investment.maturity_amount), 0))
        .filter(
            Investment.user_id == user_id,
            Investment.status == "paid",
        )
        .scalar()
    )
    account_balance = max(
        int(paid_total)
        + int(awarded_loan_total)
        + int(referral_credit_total)
        + int(agent_commission_total)
        + int(task_credit_total or 0)
        + int(locked_task_credit_total or 0)
        + int(investment_maturity_credits or 0)
        - int(withdrawn_total)
        - int(package_spend_total)
        - int(investment_principal_locked or 0),
        0,
    )
    available_balance = max(
        account_balance
        - int(locked_task_credit_total or 0)
        - int(reserved_withdrawal_total),
        0,
    )
    deposit_required = int(CLAIMABLE_CASHBACK * DEPOSIT_REQUIREMENT_RATE)
    amount_needed = max(deposit_required - int(paid_total), 0)
    progress = 100 if deposit_required == 0 else min(100, int((int(paid_total) / deposit_required) * 100))

    return {
        "cashback": CLAIMABLE_CASHBACK,
        "deposit_required": deposit_required,
        "deposit_balance": int(paid_total),
        "loan_credits": int(awarded_loan_total),
        "referral_credits": int(referral_credit_total),
        "agent_deposit_commission_credits": int(agent_commission_total),
        "task_credits": int(task_credit_total or 0),
        "task_credits_earned": all_task_credit_total,
        "task_credits_locked": int(locked_task_credit_total or 0),
        "investment_principal_locked": int(investment_principal_locked or 0),
        "investment_maturity_credits": int(investment_maturity_credits or 0),
        "package_spend": int(package_spend_total),
        "account_balance": account_balance,
        "available_balance": available_balance,
        # Task rewards never pay the package activation fee. The full fee must
        # come from the member's available wallet balance.
        "pass_purchase_balance": int(available_balance),
        "withdrawn_total": int(withdrawn_total),
        "withdrawal_reserved": int(reserved_withdrawal_total),
        "amount_needed": amount_needed,
        "progress": progress,
        "claim_ready": amount_needed == 0,
    }


@app.route("/dashboard")
@login_required
def dashboard():
    expire_stale_pending_wallet_deposits()
    recent_payments = (
        Payment.query.filter_by(user_id=current_user.id, payment_type="wallet_deposit")
        .order_by(Payment.created_at.desc())
        .limit(5)
        .all()
    )
    recent_withdrawals = (
        WithdrawalRequest.query.filter_by(user_id=current_user.id)
        .filter(WithdrawalRequest.status.in_(("pending", "processing", "paid")))
        .order_by(WithdrawalRequest.created_at.desc())
        .limit(8)
        .all()
    )
    withdrawal_status_labels = {
        "pending": "Pending",
        "processing": "Processing",
        "paid": "Withdrawn successfully",
    }
    dashboard_activity = []
    for withdrawal in recent_withdrawals:
        if withdrawal.payout_method == "paypal":
            payout_email = withdrawal.payout_details or ""
            email_name, separator, email_domain = payout_email.partition("@")
            masked_destination = (
                f"{email_name[:1]}***@{email_domain}"
                if separator and email_name and email_domain
                else "PayPal email hidden"
            )
        else:
            phone_digits = "".join(character for character in (withdrawal.payout_details or withdrawal.phone) if character.isdigit())
            masked_destination = (
                f"{phone_digits[:3]} **** {phone_digits[-3:]}"
                if len(phone_digits) >= 7 else "Phone hidden"
            )
        dashboard_activity.append({
            "kind": "Withdrawal",
            "destination": masked_destination,
            "amount": withdrawal.amount,
            "payout_amount": withdrawal.payout_amount,
            "payout_currency": withdrawal.payout_currency or "KES",
            "status": withdrawal.status,
            "status_label": withdrawal_status_labels.get(withdrawal.status, withdrawal.status.title()),
            "created_at": withdrawal.created_at,
            "time_label": None,
            "is_sample": False,
        })
    payment_status_labels = {
        "paid": "Deposit confirmed",
        "pending": "Deposit pending",
        "failed": "Deposit failed",
    }
    for payment in recent_payments:
        phone_digits = "".join(character for character in (payment.phone or "") if character.isdigit())
        if payment.payment_method == "mpesa":
            destination = (
                f"{phone_digits[:3]} **** {phone_digits[-3:]}"
                if len(phone_digits) >= 7 else "M-PESA"
            )
        else:
            destination = {
                "paypal": "PayPal",
                "paystack": "Card payment",
            }.get(payment.payment_method, "Payment")
        dashboard_activity.append({
            "kind": "Deposit",
            "destination": destination,
            "amount": payment.amount,
            "payout_amount": None,
            "payout_currency": "KES",
            "status": payment.status if payment.status in payment_status_labels else "other",
            "status_label": payment_status_labels.get(
                payment.status,
                f"Deposit {str(payment.status or 'status updated').replace('_', ' ')}",
            ),
            "created_at": payment.created_at,
            "time_label": None,
            "is_sample": False,
        })
    dashboard_activity.sort(key=lambda activity: activity["created_at"] or datetime.min, reverse=True)

    sample_dashboard_activity = [
        {"kind": "Withdrawal", "phone": "071 **** 248", "email": "j***@gmail.com", "amount": WITHDRAWAL_PACKAGES[0], "status": "pending", "status_label": "Pending", "time_label": "Just now"},
        {"kind": "Withdrawal", "phone": "072 **** 631", "email": "a***@outlook.com", "amount": WITHDRAWAL_PACKAGES[1], "status": "paid", "status_label": "Withdrawn successfully", "time_label": "2 min ago"},
        {"kind": "Withdrawal", "phone": "074 **** 905", "email": "m***@gmail.com", "amount": WITHDRAWAL_PACKAGES[2], "status": "paid", "status_label": "Withdrawn successfully", "time_label": "4 min ago"},
        {"kind": "Withdrawal", "phone": "075 **** 117", "email": "s***@yahoo.com", "amount": WITHDRAWAL_PACKAGES[3], "status": "processing", "status_label": "Processing", "time_label": "6 min ago"},
        {"kind": "Withdrawal", "phone": "079 **** 482", "email": "k***@gmail.com", "amount": WITHDRAWAL_PACKAGES[4], "status": "pending", "status_label": "Pending", "time_label": "8 min ago"},
        {"kind": "Deposit", "phone": "071 **** 316", "email": "j***@gmail.com", "amount": 500, "status": "paid", "status_label": "Deposit confirmed", "time_label": "1 min ago"},
        {"kind": "Deposit", "phone": "072 **** 804", "email": "a***@outlook.com", "amount": 1000, "status": "paid", "status_label": "Deposit confirmed", "time_label": "3 min ago"},
        {"kind": "Deposit", "phone": "074 **** 029", "email": "m***@gmail.com", "amount": 2200, "status": "paid", "status_label": "Deposit confirmed", "time_label": "5 min ago"},
        {"kind": "Deposit", "phone": "075 **** 671", "email": "s***@yahoo.com", "amount": 5000, "status": "pending", "status_label": "Deposit pending", "time_label": "7 min ago"},
        {"kind": "Deposit", "phone": "079 **** 435", "email": "k***@gmail.com", "amount": 2000, "status": "paid", "status_label": "Deposit confirmed", "time_label": "9 min ago"},
    ]
    sample_rng = secrets.SystemRandom()
    sample_rng.shuffle(sample_dashboard_activity)
    for sample_activity in sample_dashboard_activity:
        sample_entry = {
            **sample_activity,
            "is_sample": True,
            "created_at": None,
            "payout_amount": None,
            "payout_currency": "KES",
        }
        dashboard_activity.insert(sample_rng.randrange(len(dashboard_activity) + 1), sample_entry)

    package_catalog = {
        **PACKAGE_OPTIONS,
        **WHATSAPP_EARN_PACKAGES,
        ALL_INCLUSIVE_PACKAGE_KEY: ALL_INCLUSIVE_PACKAGE,
    }
    package_purchases = sorted(
        package_purchases_for_user(current_user.id),
        key=lambda purchase: purchase.created_at or datetime.min,
        reverse=True,
    )
    has_all_inclusive_purchase = any(
        purchase.package_key == ALL_INCLUSIVE_PACKAGE_KEY
        for purchase in package_purchases
    )
    purchased_packages = []
    for purchase in package_purchases:
        package = package_catalog.get(purchase.package_key, {})
        if purchase.package_key == ALL_INCLUSIVE_PACKAGE_KEY:
            package_type = "Full access"
        elif purchase.package_key in WHATSAPP_EARN_PACKAGES:
            package_type = "WhatsApp"
        else:
            package_type = "Task pass"
        purchased_packages.append({
            "name": package.get("name") or purchase.package_name,
            "type": package_type,
        })

    agent_application = AgentApplication.query.filter_by(user_id=current_user.id).first()
    agent_access = user_has_role(current_user, "agent")
    if agent_access:
        agent_status = "Agent access active"
        agent_status_detail = "Your agent features are ready to use."
    elif not agent_application:
        agent_status = "Not applied yet"
        agent_status_detail = "Review the program requirements and application steps."
    elif (
        agent_application.status == "awaiting_payment"
        and has_all_inclusive_purchase
    ):
        agent_status = "Application under review"
        agent_status_detail = "All-Inclusive covers the program fee; administrator approval is still required."
    else:
        agent_application_status = {
            "awaiting_payment": ("Activation needed", "Continue your application to complete its activation step."),
            "pending": ("Under review", "Your application is waiting for an administrator’s decision."),
            "declined": ("Application declined", "Open the program page to review the available next steps."),
            "revoked": ("Access paused", "Open the program page for information about your access."),
        }
        agent_status, agent_status_detail = agent_application_status.get(
            agent_application.status,
            ("Application in progress", "Open the program page to see your current application details."),
        )

    return render_template(
        "dashboard.html",
        current_user=current_user,
        recent_payments=recent_payments,
        dashboard_activity=dashboard_activity,
        purchased_packages=purchased_packages,
        agent_status=agent_status,
        agent_status_detail=agent_status_detail,
    )


def investment_task_package_access_for_user(user_id):
    qualifying_package_keys = [*PACKAGE_OPTIONS, ALL_INCLUSIVE_PACKAGE_KEY]
    return PackagePurchase.query.filter(
        PackagePurchase.user_id == user_id,
        PackagePurchase.package_key.in_(qualifying_package_keys),
    ).first() is not None


def investment_agent_program_access_for_user(user_id):
    user = db.session.get(User, user_id)
    return user_has_role(user, "agent")


def investment_withdrawable_balance_for_user(user_id):
    """Return the unspent matured-investment amount available for cash withdrawal."""
    if (
        not investment_task_package_access_for_user(user_id)
        or not investment_agent_program_access_for_user(user_id)
    ):
        return 0

    events = []
    released_investments = Investment.query.filter(
        Investment.user_id == user_id,
        Investment.status == "paid",
        Investment.withdrawn_at.isnot(None),
    ).with_entities(Investment.withdrawn_at, Investment.maturity_amount).all()
    if not released_investments:
        return 0
    for released_at, amount in released_investments:
        events.append((released_at, 0, int(amount)))

    package_spends = PackagePurchase.query.filter_by(user_id=user_id).with_entities(
        PackagePurchase.created_at,
        PackagePurchase.amount,
    ).all()
    for spent_at, amount in package_spends:
        events.append((spent_at, 1, int(amount)))

    cash_withdrawals = WithdrawalRequest.query.filter(
        WithdrawalRequest.user_id == user_id,
        WithdrawalRequest.status.in_(("pending", "processing", "paid")),
    ).with_entities(WithdrawalRequest.created_at, WithdrawalRequest.amount).all()
    for spent_at, amount in cash_withdrawals:
        events.append((spent_at, 1, int(amount)))

    events.sort(key=lambda event: (event[0] or datetime.min, event[1]))
    investment_funds = 0
    for _event_at, event_type, amount in events:
        if event_type == 0:
            investment_funds += amount
        else:
            investment_funds = max(investment_funds - amount, 0)

    return min(investment_funds, wallet_summary_for_user(user_id)["available_balance"])


def investment_amount_can_skip_task_recharge_gate(user_id, amount):
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return False
    return amount > 0 and amount <= investment_withdrawable_balance_for_user(user_id)


def investment_claim_resume_redirect(user_id):
    investment_id = session.get("investment_withdrawal_resume_id")
    if not investment_id:
        return None
    try:
        investment_id = int(investment_id)
    except (TypeError, ValueError):
        session.pop("investment_withdrawal_resume_id", None)
        return None
    investment = Investment.query.filter_by(
        id=investment_id,
        user_id=user_id,
        status="locked",
    ).first()
    if not investment:
        session.pop("investment_withdrawal_resume_id", None)
        return None
    if investment.matures_at <= utc_now_naive():
        if not investment_task_package_access_for_user(user_id):
            return redirect(url_for(
                "packages",
                investment_withdrawal=investment.id,
                _anchor="task-center",
            ))
        if not investment_agent_program_access_for_user(user_id):
            return redirect(url_for(
                "agent_program",
                investment_withdrawal=investment.id,
            ))
        session.pop("investment_withdrawal_resume_id", None)
        flash(
            "Your task package and Agent Program are active. The matured investment is ready for release from Investments.",
            "success",
        )
        return redirect(url_for("investments", claim_investment=investment.id))
    return None


WITHDRAWAL_TEST_LOOP_STEPS = (
    ("Agent Program application", "Simulate submitting and completing the Agent Program step."),
    ("Packages & Tasks", "Simulate purchasing a task package."),
    ("WhatsApp Earn", "Simulate purchasing a WhatsApp Earn package."),
    ("All-Inclusive", "Simulate purchasing the All-Inclusive package."),
    ("Investment", "Simulate purchasing an investment package."),
    ("Loan application", "Simulate submitting a loan application."),
)


def withdrawal_test_loop_enabled_for(user=None):
    if not app.config.get("WITHDRAWAL_TEST_LOOP_ENABLED"):
        return False
    if not is_production:
        return True
    if not user or not getattr(user, "is_authenticated", False):
        return False
    allowed_emails = app.config.get("WITHDRAWAL_TEST_LOOP_EMAILS", set())
    return (getattr(user, "email", "") or "").strip().lower() in allowed_emails


def start_withdrawal_test_loop(investment):
    if not withdrawal_test_loop_enabled_for(current_user):
        return None
    session["withdrawal_test_loop_active"] = True
    session["withdrawal_test_loop_investment_id"] = investment.id if investment else None
    session["withdrawal_test_loop_step"] = 0
    session["withdrawal_test_loop_cycle"] = 1
    return redirect(url_for("withdrawal_test_loop"))


@app.route("/testing/withdrawal-loop/start", methods=["POST"])
@login_required
def start_withdrawal_test_loop_route():
    if not withdrawal_test_loop_enabled_for(current_user):
        abort(404)
    if not valid_csrf_request():
        abort(400)
    return start_withdrawal_test_loop(None)


@app.route("/testing/withdrawal-loop", methods=["GET", "POST"])
@login_required
def withdrawal_test_loop():
    if not withdrawal_test_loop_enabled_for(current_user):
        abort(404)
    if session.get("withdrawal_test_loop_active") is not True:
        abort(404)

    investment_id = session.get("withdrawal_test_loop_investment_id")
    investment = None
    if investment_id:
        investment = Investment.query.filter_by(
            id=investment_id,
            user_id=current_user.id,
            status="locked",
        ).first()
    if investment_id and (not investment or investment.matures_at > utc_now_naive()):
        for key in (
            "withdrawal_test_loop_active",
            "withdrawal_test_loop_investment_id",
            "withdrawal_test_loop_step",
            "withdrawal_test_loop_cycle",
        ):
            session.pop(key, None)
        abort(404)

    try:
        step_index = int(session.get("withdrawal_test_loop_step", 0))
        cycle_number = max(int(session.get("withdrawal_test_loop_cycle", 1)), 1)
    except (TypeError, ValueError):
        step_index, cycle_number = 0, 1
    step_index %= len(WITHDRAWAL_TEST_LOOP_STEPS)

    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)
        action = request.form.get("action", "").strip()
        if action == "exit":
            for key in (
                "withdrawal_test_loop_active",
                "withdrawal_test_loop_investment_id",
                "withdrawal_test_loop_step",
                "withdrawal_test_loop_cycle",
            ):
                session.pop(key, None)
            return redirect(url_for("investments"))
        if action != "complete_step":
            abort(400)

        step_index += 1
        if step_index >= len(WITHDRAWAL_TEST_LOOP_STEPS):
            step_index = 0
            cycle_number += 1
        session["withdrawal_test_loop_step"] = step_index
        session["withdrawal_test_loop_cycle"] = cycle_number
        return redirect(url_for("withdrawal_test_loop"))

    return render_template(
        "withdrawal_test_loop.html",
        investment=investment,
        steps=WITHDRAWAL_TEST_LOOP_STEPS,
        step_index=step_index,
        cycle_number=cycle_number,
        csrf_token=get_csrf_token(),
    )


@app.route("/investments", methods=["GET", "POST"])
@login_required
@limiter.limit("20 per hour", key_func=authenticated_user_rate_key, methods=["POST"])
def investments():
    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)
        action = request.form.get("action", "").strip()
        locked_user = User.query.filter_by(id=current_user.id).with_for_update().first()
        if not locked_user or not locked_user.is_active:
            abort(404)

        if action == "buy_investment":
            package_key = request.form.get("package", "").strip()
            term_key = request.form.get("term", "").strip()
            package = INVESTMENT_PACKAGES.get(package_key)
            term = INVESTMENT_TERMS.get(term_key)
            if not package or not term:
                flash("Choose a valid investment package and lock period.", "danger")
                return redirect(url_for("investments"))
            if request.form.get("confirm_purchase") != "yes":
                flash("Investment was not confirmed. No funds were moved.", "warning")
                return redirect(url_for("investments"))
            if locked_user.country_code != "KE" and currency_kes_per_usd() is None:
                flash("Currency conversion is temporarily unavailable. Contact support before investing.", "warning")
                return redirect(url_for("investments"))

            wallet = wallet_summary_for_user(locked_user.id)
            if package["price"] > wallet["available_balance"]:
                session.pop("all_inclusive_purchase_resume", None)
                session.pop("whatsapp_purchase_resume_package", None)
                session.pop("task_purchase_resume_package", None)
                session["investment_purchase_resume"] = {
                    "package_key": package_key,
                    "term_key": term_key,
                }
                flash(
                    f"Your available wallet funds are below the {format_user_money(package['price'])} "
                    f"{package['name']} price. Recharge your wallet, then return to choose this investment. "
                    "The investment amount stays editable on the recharge page.",
                    "warning",
                )
                return redirect(url_for(
                    "recharge",
                    resume_investment_package=package_key,
                    resume_investment_term=term_key,
                ))

            invested_at = utc_now_naive()
            return_amount = (
                package["price"] * term["return_bps"] + 5000
            ) // 10000
            investment = Investment(
                user_id=locked_user.id,
                package_key=package_key,
                package_name=package["name"],
                principal_amount=package["price"],
                term_key=term_key,
                term_days=term["days"],
                return_rate_bps=term["return_bps"],
                maturity_amount=package["price"] + return_amount,
                invested_at=invested_at,
                matures_at=invested_at + timedelta(days=term["days"]),
                status="locked",
            )
            db.session.add(investment)
            db.session.commit()
            session.pop("investment_purchase_resume", None)
            app.logger.info(
                "investment_created investment_id=%s user_id=%s package=%s term=%s principal=%s maturity_amount=%s",
                investment.id,
                locked_user.id,
                package_key,
                term_key,
                investment.principal_amount,
                investment.maturity_amount,
            )
            flash(
                f"{package['name']} is locked for {term['name']}. At maturity, "
                f"{format_user_money(investment.maturity_amount)} will be eligible for release to your wallet.",
                "success",
            )
            return redirect(url_for("investments"))

        if action == "claim_investment":
            try:
                investment_id = int(request.form.get("investment_id", "0"))
            except (TypeError, ValueError):
                investment_id = 0
            investment = Investment.query.filter_by(
                id=investment_id,
                user_id=locked_user.id,
            ).with_for_update().first()
            if not investment:
                abort(404)
            if investment.status == "paid":
                flash("This investment has already been released to your wallet.", "info")
                return redirect(url_for("investments"))
            if investment.matures_at > utc_now_naive():
                flash("This investment is still locked until its maturity date.", "warning")
                return redirect(url_for("investments"))
            test_loop_redirect = start_withdrawal_test_loop(investment)
            if test_loop_redirect:
                return test_loop_redirect
            if not investment_task_package_access_for_user(locked_user.id):
                session["investment_withdrawal_resume_id"] = investment.id
                flash(
                    "Your investment has matured. First buy a regular task package or All-Inclusive, then activate the Agent Program to unlock release to your wallet.",
                    "warning",
                )
                return redirect(url_for(
                    "packages",
                    investment_withdrawal=investment.id,
                    _anchor="task-center",
                ))
            if not investment_agent_program_access_for_user(locked_user.id):
                session["investment_withdrawal_resume_id"] = investment.id
                flash(
                    "Your task package is already purchased. Activate the Agent Program and receive approval before releasing this matured investment.",
                    "warning",
                )
                return redirect(url_for(
                    "agent_program",
                    investment_withdrawal=investment.id,
                ))

            investment.status = "paid"
            investment.withdrawn_at = utc_now_naive()
            db.session.commit()
            session.pop("investment_withdrawal_resume_id", None)
            app.logger.info(
                "investment_released investment_id=%s user_id=%s amount=%s",
                investment.id,
                locked_user.id,
                investment.maturity_amount,
            )
            flash(
                f"{format_user_money(investment.maturity_amount)} has been released to your wallet. "
                "You can submit a separate cash withdrawal request from Withdrawals.",
                "success",
            )
            return redirect(url_for("investments"))

        abort(400)

    requested_package_key = request.args.get("resume_package", "").strip()
    requested_term_key = request.args.get("term", "").strip()
    if (
        requested_package_key in INVESTMENT_PACKAGES
        and requested_term_key in INVESTMENT_TERMS
    ):
        session["investment_purchase_resume"] = {
            "package_key": requested_package_key,
            "term_key": requested_term_key,
        }
    investment_purchase_resume = session.get("investment_purchase_resume")
    if not isinstance(investment_purchase_resume, dict) or (
        investment_purchase_resume.get("package_key") not in INVESTMENT_PACKAGES
        or investment_purchase_resume.get("term_key") not in INVESTMENT_TERMS
    ):
        session.pop("investment_purchase_resume", None)
        investment_purchase_resume = None

    investment_packages = []
    for package_key, package in INVESTMENT_PACKAGES.items():
        terms = []
        for term_key, term in INVESTMENT_TERMS.items():
            return_amount = (package["price"] * term["return_bps"] + 5000) // 10000
            terms.append({
                "key": term_key,
                "name": term["name"],
                "days": term["days"],
                "return_bps": term["return_bps"],
                "return_label": term["return_label"],
                "return_amount": return_amount,
                "maturity_amount": package["price"] + return_amount,
            })
        investment_packages.append({
            "key": package_key,
            "name": package["name"],
            "price": package["price"],
            "terms": terms,
        })

    now = utc_now_naive()
    member_investments = Investment.query.filter_by(
        user_id=current_user.id,
    ).order_by(Investment.created_at.desc(), Investment.id.desc()).all()
    investment_rows = []
    for item in member_investments:
        current_value = (
            accrued_investment_value(item, now)
            if item.status == "locked"
            else Decimal(item.maturity_amount)
        )
        investment_rows.append({
            "investment": item,
            "term": INVESTMENT_TERMS.get(item.term_key, {"name": f"{item.term_days} days"}),
            "matured": item.matures_at <= now,
            "return_amount": item.maturity_amount - item.principal_amount,
            "current_value": current_value,
            "accrued_return": (
                current_value - Decimal(item.principal_amount) if item.status == "locked"
                else Decimal(item.maturity_amount - item.principal_amount)
            ),
        })
    current_investment_value = sum(
        (
            row["current_value"]
            for row in investment_rows
            if row["investment"].status == "locked"
        ),
        Decimal("0.00"),
    )
    has_task_package_access = investment_task_package_access_for_user(current_user.id)
    has_agent_program_access = investment_agent_program_access_for_user(current_user.id)
    claim_dialog_investment = None
    requested_claim_id = request.args.get("claim_investment", type=int)
    if requested_claim_id:
        requested_claim = Investment.query.filter_by(
            id=requested_claim_id,
            user_id=current_user.id,
            status="locked",
        ).first()
        if requested_claim and requested_claim.matures_at <= now:
            test_loop_redirect = start_withdrawal_test_loop(requested_claim)
            if test_loop_redirect:
                return test_loop_redirect
            if not has_task_package_access:
                session["investment_withdrawal_resume_id"] = requested_claim.id
                flash("Buy a task package first, then activate the Agent Program before releasing your matured investment.", "warning")
                return redirect(url_for(
                    "packages",
                    investment_withdrawal=requested_claim.id,
                    _anchor="task-center",
                ))
            if not has_agent_program_access:
                session["investment_withdrawal_resume_id"] = requested_claim.id
                flash("Your task package is active. Activate the Agent Program and receive approval before releasing your matured investment.", "warning")
                return redirect(url_for(
                    "agent_program",
                    investment_withdrawal=requested_claim.id,
                ))
            if has_task_package_access and has_agent_program_access:
                claim_dialog_investment = requested_claim

    return render_template(
        "investments.html",
        investment_packages=investment_packages,
        investment_rows=investment_rows,
        investment_now=now,
        wallet=wallet_summary_for_user(current_user.id),
        current_investment_value=current_investment_value,
        has_task_package_access=has_task_package_access,
        has_agent_program_access=has_agent_program_access,
        investment_purchase_resume=investment_purchase_resume,
        claim_dialog_investment=claim_dialog_investment,
        withdrawal_test_loop_enabled=withdrawal_test_loop_enabled_for(current_user),
    )


@app.route("/deposit")
def legacy_deposit_redirect():
    return redirect(url_for("recharge", **request.args.to_dict()), code=301)


@app.route("/recharge", endpoint="recharge")
@login_required
def deposit():
    expire_stale_pending_wallet_deposits()
    payment_attempt = None
    failure_notice = False
    failure_message = None
    requested_investment_package = request.args.get("resume_investment_package", "").strip()
    requested_investment_term = request.args.get("resume_investment_term", "").strip()
    if (
        requested_investment_package in INVESTMENT_PACKAGES
        and requested_investment_term in INVESTMENT_TERMS
    ):
        session.pop("all_inclusive_purchase_resume", None)
        session.pop("whatsapp_purchase_resume_package", None)
        session.pop("task_purchase_resume_package", None)
        session["investment_purchase_resume"] = {
            "package_key": requested_investment_package,
            "term_key": requested_investment_term,
        }
    if request.args.get("resume_all_inclusive") == "1":
        session.pop("investment_purchase_resume", None)
        session.pop("whatsapp_purchase_resume_package", None)
        session.pop("task_purchase_resume_package", None)
        session["all_inclusive_purchase_resume"] = True
    requested_whatsapp_package = request.args.get("resume_whatsapp_package", "").strip()
    if requested_whatsapp_package in WHATSAPP_EARN_PACKAGES:
        session.pop("investment_purchase_resume", None)
        session.pop("all_inclusive_purchase_resume", None)
        session.pop("task_purchase_resume_package", None)
        session["whatsapp_purchase_resume_package"] = requested_whatsapp_package
    requested_task_package = request.args.get("resume_task_package", "").strip()
    if requested_task_package in PACKAGE_OPTIONS:
        session.pop("investment_purchase_resume", None)
        session.pop("all_inclusive_purchase_resume", None)
        session.pop("whatsapp_purchase_resume_package", None)
        session["task_purchase_resume_package"] = requested_task_package
    resume_whatsapp_package_key = session.get("whatsapp_purchase_resume_package")
    if resume_whatsapp_package_key not in WHATSAPP_EARN_PACKAGES:
        session.pop("whatsapp_purchase_resume_package", None)
        resume_whatsapp_package_key = None
    resume_task_package_key = session.get("task_purchase_resume_package")
    if resume_task_package_key not in PACKAGE_OPTIONS:
        session.pop("task_purchase_resume_package", None)
        resume_task_package_key = None
    investment_purchase_resume = session.get("investment_purchase_resume")
    if not isinstance(investment_purchase_resume, dict) or (
        investment_purchase_resume.get("package_key") not in INVESTMENT_PACKAGES
        or investment_purchase_resume.get("term_key") not in INVESTMENT_TERMS
    ):
        session.pop("investment_purchase_resume", None)
        investment_purchase_resume = None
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
            failure_message = (
                payment_attempt.result_description
                or payment_attempt.response_description
                or "No funds were added. You can choose a payment method and try again."
            )
            payment_attempt = None
            failure_notice = True

    wallet = wallet_summary_for_user(current_user.id)
    confirmed_packages = PackagePurchase.query.filter_by(user_id=current_user.id).order_by(
        PackagePurchase.created_at.desc(), PackagePurchase.id.desc()
    ).all()
    suggested_deposit_amount = max(
        MINIMUM_WALLET_DEPOSIT,
        wallet["amount_needed"] if wallet["amount_needed"] > 0 else MINIMUM_WALLET_DEPOSIT,
    )
    resume_all_inclusive = bool(session.get("all_inclusive_purchase_resume"))
    resume_task_package = (
        PACKAGE_OPTIONS.get(resume_task_package_key)
        if resume_task_package_key else None
    )
    resume_investment_package_key = (
        investment_purchase_resume.get("package_key")
        if investment_purchase_resume else None
    )
    resume_investment_term_key = (
        investment_purchase_resume.get("term_key")
        if investment_purchase_resume else None
    )
    resume_investment_package = (
        INVESTMENT_PACKAGES.get(resume_investment_package_key)
        if resume_investment_package_key else None
    )
    resume_investment_term = (
        INVESTMENT_TERMS.get(resume_investment_term_key)
        if resume_investment_term_key else None
    )
    # A direct visit starts at zero; package purchase redirects replace this
    # with the selected package price below.
    recharge_amount_prefill = 0
    if resume_all_inclusive:
        recharge_amount_prefill = ALL_INCLUSIVE_PACKAGE["price"]
    elif resume_whatsapp_package_key:
        recharge_amount_prefill = WHATSAPP_EARN_PACKAGES[resume_whatsapp_package_key]["price"]
    elif resume_task_package:
        recharge_amount_prefill = resume_task_package["price"]
    elif resume_investment_package:
        recharge_amount_prefill = resume_investment_package["price"]
    return render_template(
        "deposit.html",
        wallet=wallet,
        confirmed_packages=confirmed_packages,
        pending_payment=payment_attempt,
        failure_notice=failure_notice,
        failure_message=failure_message,
        minimum_deposit=MINIMUM_WALLET_DEPOSIT,
        minimum_deposit_display=user_currency_amount(MINIMUM_WALLET_DEPOSIT),
        paypal_configured=is_paypal_configured(),
        paypal_kes_per_usd=str(paypal_kes_per_usd() or ""),
        paystack_configured=is_paystack_configured(),
        mpesa_configured=is_mpesa_configured(),
        suggested_deposit_amount=suggested_deposit_amount,
        suggested_deposit_display=user_currency_amount(suggested_deposit_amount),
        recharge_amount_prefill_display=user_currency_amount(recharge_amount_prefill),
        resume_whatsapp_package=(
            WHATSAPP_EARN_PACKAGES.get(resume_whatsapp_package_key)
            if resume_whatsapp_package_key else None
        ),
        resume_whatsapp_package_key=resume_whatsapp_package_key,
        resume_task_package=resume_task_package,
        resume_task_package_key=resume_task_package_key,
        resume_investment_package=resume_investment_package,
        resume_investment_package_key=resume_investment_package_key,
        resume_investment_term=resume_investment_term,
        resume_investment_term_key=resume_investment_term_key,
        investment_package_funds_needed=max(
            resume_investment_package["price"] - wallet["pass_purchase_balance"],
            0,
        ) if resume_investment_package else 0,
        whatsapp_package_funds_needed=(
            max(
                WHATSAPP_EARN_PACKAGES[resume_whatsapp_package_key]["price"]
                - wallet["pass_purchase_balance"],
                0,
            )
            if resume_whatsapp_package_key else 0
        ),
        resume_all_inclusive=resume_all_inclusive,
        all_inclusive_funds_needed=max(
            ALL_INCLUSIVE_PACKAGE["price"] - wallet["pass_purchase_balance"],
            0,
        ) if session.get("all_inclusive_purchase_resume") else 0,
        task_package_funds_needed=(
            max(
                resume_task_package["price"] - wallet["pass_purchase_balance"],
                0,
            )
            if resume_task_package else 0
        ),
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
        return redirect(url_for("recharge", attempt=payment.id))
    resume_whatsapp_package_key = session.get("whatsapp_purchase_resume_package")
    if resume_whatsapp_package_key not in WHATSAPP_EARN_PACKAGES:
        resume_whatsapp_package_key = None
    resume_task_package_key = session.get("task_purchase_resume_package")
    if resume_task_package_key not in PACKAGE_OPTIONS:
        resume_task_package_key = None
    resume_all_inclusive = bool(session.get("all_inclusive_purchase_resume"))
    investment_purchase_resume = session.get("investment_purchase_resume")
    if not isinstance(investment_purchase_resume, dict) or (
        investment_purchase_resume.get("package_key") not in INVESTMENT_PACKAGES
        or investment_purchase_resume.get("term_key") not in INVESTMENT_TERMS
    ):
        investment_purchase_resume = None
    resume_investment_package_key = (
        investment_purchase_resume.get("package_key") if investment_purchase_resume else None
    )
    resume_investment_term_key = (
        investment_purchase_resume.get("term_key") if investment_purchase_resume else None
    )
    return render_template(
        "payment_success.html",
        payment=payment,
        resume_all_inclusive=resume_all_inclusive,
        resume_whatsapp_package=(
            WHATSAPP_EARN_PACKAGES.get(resume_whatsapp_package_key)
            if resume_whatsapp_package_key else None
        ),
        resume_whatsapp_package_key=resume_whatsapp_package_key,
        resume_task_package=PACKAGE_OPTIONS.get(resume_task_package_key),
        resume_task_package_key=resume_task_package_key,
        resume_investment_package=(
            INVESTMENT_PACKAGES.get(resume_investment_package_key)
            if resume_investment_package_key else None
        ),
        resume_investment_package_key=resume_investment_package_key,
        resume_investment_term=(
            INVESTMENT_TERMS.get(resume_investment_term_key)
            if resume_investment_term_key else None
        ),
        resume_investment_term_key=resume_investment_term_key,
    )


@app.route("/payments/paystack/initialize", methods=["POST"])
@login_required
@limiter.limit("5 per hour", key_func=authenticated_user_rate_key, methods=["POST"])
@limiter.limit("20 per hour", key_func=get_client_ip, methods=["POST"])
def initialize_paystack_payment():
    if not valid_csrf_request():
        return jsonify({"error": "Your session security token expired. Refresh this page and try again."}), 400
    expire_stale_pending_wallet_deposits()
    if not is_paystack_configured():
        if current_currency_code() == "USD" and not app.config.get("PAYSTACK_USD_ENABLED"):
            message = "Card checkout is temporarily unavailable for this account. Choose PayPal or contact support."
        elif current_currency_code() == "USD" and not currency_kes_per_usd():
            message = "Currency conversion is temporarily unavailable. Contact support before using card payments."
        else:
            message = "Card checkout is temporarily unavailable for this currency. Contact support."
        return jsonify({"error": message}), 503

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Enter a valid wallet recharge amount."}), 400
    raw_amount = data.get("amount")
    if isinstance(raw_amount, bool):
        return jsonify({"error": "Enter a valid wallet recharge amount."}), 400
    try:
        amount_kes = parse_user_amount_to_kes(raw_amount, allow_decimals=True)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if amount_kes < MINIMUM_WALLET_DEPOSIT:
        return jsonify({"error": f"Minimum wallet recharge is {format_user_money(MINIMUM_WALLET_DEPOSIT)}."}), 400

    currency = current_currency_code()
    rate = currency_kes_per_usd() if currency == "USD" else None
    try:
        provider_amount = (
            Decimal(str(raw_amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if currency == "USD"
            else Decimal(amount_kes)
        )
    except (InvalidOperation, TypeError, ValueError):
        return jsonify({"error": "Enter a valid wallet recharge amount."}), 400
    if provider_amount <= 0:
        return jsonify({"error": "Enter a valid wallet recharge amount."}), 400
    amount_minor = int((provider_amount * Decimal("100")).to_integral_value())
    if amount_minor <= 0 or amount_minor > 99_999_999_999:
        return jsonify({"error": "This amount is outside Paystack’s supported range."}), 400

    locked_user = User.query.filter_by(id=current_user.id).with_for_update().first()
    if not locked_user or not locked_user.is_active:
        return jsonify({"error": "This account is closed."}), 403
    existing_payment = Payment.query.filter_by(
        user_id=current_user.id,
        payment_type="wallet_deposit",
        payment_method="paystack",
        status="pending",
    ).order_by(Payment.created_at.desc()).first()
    if existing_payment:
        stored_url = (existing_payment.raw_request or {}).get("authorization_url")
        stored_url_is_valid = (
            isinstance(stored_url, str)
            and urlsplit(stored_url).scheme == "https"
            and urlsplit(stored_url).hostname == "checkout.paystack.com"
        )
        same_amount = (
            existing_payment.provider_currency == currency
            and Decimal(str(existing_payment.provider_amount)) == provider_amount
        )
        if stored_url_is_valid and same_amount:
            return jsonify({
                "payment_id": existing_payment.id,
                "authorization_url": stored_url,
                "message": "Resuming your existing Paystack checkout.",
            })
        if stored_url_is_valid and not same_amount:
            return jsonify({
                "error": (
                    "You already have a pending card checkout for "
                    f"{existing_payment.provider_currency} "
                    f"{Decimal(str(existing_payment.provider_amount)):,.2f}. "
                    "Finish or cancel that checkout before starting a different amount."
                ),
                "pending": True,
            }), 409
        return jsonify({
            "error": "A Paystack checkout is already being prepared. Wait a moment, then try again.",
            "pending": True,
        }), 409

    payment = Payment(
        user_id=current_user.id,
        phone="Paystack card",
        amount=amount_kes,
        payment_type="wallet_deposit",
        payment_method="paystack",
        status="pending",
        provider_amount=provider_amount,
        provider_currency=currency,
        exchange_rate=rate,
    )
    db.session.add(payment)
    db.session.flush()
    payment.checkout_request_id = f"SVA-{payment.id}-{secrets.token_hex(12)}"
    db.session.commit()

    try:
        callback_origin = base_url if is_production else request.url_root.rstrip("/")
        response = paystack_json_request(
            "POST",
            "/transaction/initialize",
            {
                "email": current_user.email,
                "amount": str(amount_minor),
                "currency": currency,
                "reference": payment.checkout_request_id,
                "callback_url": f"{callback_origin}{url_for('paystack_return', payment_id=payment.id)}",
                "channels": ["card"],
                "metadata": json.dumps({
                    "payment_id": payment.id,
                    "user_id": current_user.id,
                    "wallet_amount_kes": amount_kes,
                }),
            },
        )
        authorization_url = response.get("authorization_url")
        returned_reference = response.get("reference")
        parsed_url = urlsplit(authorization_url) if isinstance(authorization_url, str) else None
        if (
            not parsed_url
            or parsed_url.scheme != "https"
            or parsed_url.hostname != "checkout.paystack.com"
            or returned_reference != payment.checkout_request_id
        ):
            raise RuntimeError("Paystack returned an invalid checkout link.")
        payment.raw_request = response
        payment.response_description = "Paystack card checkout initialized."
        db.session.commit()
        return jsonify({
            "payment_id": payment.id,
            "authorization_url": authorization_url,
            "message": "Secure card checkout is ready. Paystack will collect your card details.",
        })
    except Exception as exc:
        db.session.rollback()
        payment = db.session.get(Payment, payment.id)
        if payment and payment.status != "paid":
            payment.status = "failed"
            payment.response_description = str(exc)[:255]
            db.session.commit()
        diagnostic = str(exc)[:240] if isinstance(exc, RuntimeError) else type(exc).__name__
        app.logger.warning(
            "Paystack checkout initialization failed payment_id=%s reason=%s",
            payment.id if payment else "unknown",
            diagnostic,
        )
        message = str(exc) if isinstance(exc, RuntimeError) else "Could not start card checkout. Please try again."
        return jsonify({"error": message}), 502


@app.route("/payments/paystack/return")
@login_required
def paystack_return():
    expire_stale_pending_wallet_deposits()
    payment = Payment.query.filter_by(
        id=request.args.get("payment_id", type=int),
        user_id=current_user.id,
        payment_type="wallet_deposit",
        payment_method="paystack",
    ).first_or_404()
    reference = request.args.get("reference", "")
    if (
        not payment.checkout_request_id
        or not re.fullmatch(r"[A-Za-z0-9-]{8,80}", reference)
        or not secrets.compare_digest(payment.checkout_request_id, reference)
    ):
        abort(400)
    if payment.status == "paid":
        return redirect(url_for("payment_success", payment_id=payment.id))
    return render_template(
        "paystack_return.html",
        payment=payment,
        reference=reference,
        csrf_token=get_csrf_token(),
        verify_url=url_for("verify_paystack_payment"),
        payment_timeout_at=(
            (payment.created_at + timedelta(minutes=WALLET_DEPOSIT_PENDING_TIMEOUT_MINUTES)).isoformat() + "Z"
            if payment.created_at else utc_now_naive().isoformat() + "Z"
        ),
    )


@app.route("/payments/paystack/verify", methods=["POST"])
@login_required
@limiter.limit("20 per hour", key_func=authenticated_user_rate_key, methods=["POST"])
@limiter.limit("60 per hour", key_func=get_client_ip, methods=["POST"])
def verify_paystack_payment():
    if not valid_csrf_request():
        return jsonify({"error": "Your session security token expired. Refresh the page and try again."}), 400
    expire_stale_pending_wallet_deposits()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid payment check."}), 400
    payment = Payment.query.filter_by(
        id=data.get("payment_id"),
        user_id=current_user.id,
        payment_type="wallet_deposit",
        payment_method="paystack",
    ).with_for_update().first()
    if not payment:
        return jsonify({"error": "Payment not found."}), 404
    reference = data.get("reference", "")
    if (
        not isinstance(reference, str)
        or not payment.checkout_request_id
        or not secrets.compare_digest(payment.checkout_request_id, reference)
    ):
        return jsonify({"error": "Paystack reference does not match this wallet recharge."}), 400
    if payment.status == "paid":
        return jsonify({"status": "paid", "redirect_url": url_for("payment_success", payment_id=payment.id)})
    if not app.config.get("PAYSTACK_SECRET_KEY"):
        if payment.status == "failed":
            return jsonify({
                "status": "failed",
                "redirect_url": url_for("recharge", attempt=payment.id),
                "message": payment.result_description or WALLET_DEPOSIT_TIMEOUT_MESSAGE,
            })
        return jsonify({"error": "Card payment confirmation is temporarily unavailable. Please contact support."}), 503

    try:
        transaction = paystack_json_request("GET", f"/transaction/verify/{reference}")
    except RuntimeError as exc:
        if payment.status == "failed":
            return jsonify({
                "status": "failed",
                "redirect_url": url_for("recharge", attempt=payment.id),
                "message": payment.result_description or WALLET_DEPOSIT_TIMEOUT_MESSAGE,
            })
        return jsonify({"status": "pending", "message": str(exc)}), 502

    transaction_id = paystack_transaction_matches_payment(transaction, payment)
    if transaction_id:
        finalize_paystack_transaction(payment, transaction)
        return jsonify({"status": "paid", "redirect_url": url_for("payment_success", payment_id=payment.id)})

    if transaction.get("status") in {"abandoned", "failed", "reversed"} and payment.status != "paid":
        payment.status = "failed"
        payment.result_description = "Paystack card checkout was not completed. No wallet credit was applied."
        payment.raw_callback = {"data": transaction}
        db.session.commit()
        return jsonify({
            "status": "failed",
            "redirect_url": url_for("recharge", attempt=payment.id),
            "message": payment.result_description,
        })

    if transaction.get("status") == "success":
        log_security_event("paystack_transaction_mismatch", str(payment.id), "amount_currency_or_metadata_mismatch")
        return jsonify({
            "status": "review",
            "message": "Paystack reported a payment, but its details did not match this wallet recharge. Your wallet has not been credited; contact support.",
        }), 409
    if payment.status == "failed":
        return jsonify({
            "status": "failed",
            "redirect_url": url_for("recharge", attempt=payment.id),
            "message": payment.result_description or WALLET_DEPOSIT_TIMEOUT_MESSAGE,
        })
    return jsonify({"status": "pending", "message": "Paystack is still confirming the payment."}), 202


@app.route("/payments/paystack/webhook", methods=["POST"])
@limiter.limit("120 per minute", key_func=get_client_ip, methods=["POST"])
def paystack_webhook():
    secret_key = app.config.get("PAYSTACK_SECRET_KEY")
    if not secret_key:
        return jsonify({"error": "Paystack webhook is not configured."}), 503
    raw_body = request.get_data(cache=True)
    supplied_signature = request.headers.get("x-paystack-signature", "")
    expected_signature = hmac.new(secret_key.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
    if not supplied_signature or not hmac.compare_digest(expected_signature, supplied_signature):
        log_security_event("paystack_webhook_rejected", reason="signature_verification_failed")
        return jsonify({"error": "Paystack webhook signature verification failed."}), 400
    event = request.get_json(silent=True)
    if not isinstance(event, dict):
        return jsonify({"error": "Invalid Paystack event."}), 400
    if event.get("event") != "charge.success":
        return jsonify({"received": True})
    event_data = event.get("data") if isinstance(event.get("data"), dict) else {}
    reference = event_data.get("reference")
    if not isinstance(reference, str) or not re.fullmatch(r"[A-Za-z0-9-]{8,80}", reference):
        app.logger.warning("Paystack webhook did not include a valid transaction reference")
        return jsonify({"received": True})
    try:
        payment = Payment.query.filter_by(
            checkout_request_id=reference,
            payment_type="wallet_deposit",
            payment_method="paystack",
        ).with_for_update().first()
        if not payment or payment.status == "paid":
            return jsonify({"received": True})
        transaction = paystack_json_request("GET", f"/transaction/verify/{reference}")
        transaction_id = paystack_transaction_matches_payment(transaction, payment)
        if not transaction_id:
            log_security_event("paystack_transaction_mismatch", str(payment.id), "webhook_verification_mismatch")
            db.session.rollback()
            return jsonify({"error": "Verified transaction did not match the wallet recharge."}), 409
        finalize_paystack_transaction(payment, transaction)
        return jsonify({"received": True})
    except RuntimeError:
        db.session.rollback()
        app.logger.exception("Paystack webhook verification failed")
        return jsonify({"error": "Paystack webhook verification failed."}), 500


@app.route("/wallet/deposits", methods=["POST"])
@login_required
@limiter.limit("5 per hour", key_func=authenticated_user_rate_key, methods=["POST"])
@limiter.limit("20 per hour", key_func=get_client_ip, methods=["POST"])
def record_wallet_deposit():
    if not valid_csrf_request():
        return jsonify({"error": "Your session security token expired. Refresh this page and try again."}), 400
    if current_user.country_code != "KE":
        return jsonify({"error": "M-PESA wallet recharges are available only for accounts registered in Kenya. Choose PayPal instead."}), 400
    return start_stk_payment()


@app.route("/payments/paypal/order", methods=["POST"])
@login_required
@limiter.limit("5 per hour", key_func=authenticated_user_rate_key, methods=["POST"])
@limiter.limit("20 per hour", key_func=get_client_ip, methods=["POST"])
def create_paypal_order():
    if not valid_csrf_request():
        return jsonify({"error": "Your session security token expired. Refresh this page and try again."}), 400
    expire_stale_pending_wallet_deposits()
    if current_user.country_code == "KE":
        return jsonify({"error": "PayPal wallet recharges are not available for Kenyan accounts. Please use M-PESA."}), 403
    if not is_paypal_configured():
        return jsonify({
            "error": (
                "PayPal recharges are temporarily unavailable. Choose another payment method or contact support."
                if current_user.country_code != "KE"
                else "PayPal recharges are temporarily unavailable. Use M-PESA for now or contact support."
            )
        }), 503

    form_submission = not request.is_json
    data = request.get_json(silent=True)
    if not isinstance(data, dict) and request.form:
        data = request.form
    if not isinstance(data, dict):
        return jsonify({"error": "Enter a valid wallet recharge amount."}), 400
    raw_amount = data.get("amount")
    if isinstance(raw_amount, bool):
        return jsonify({"error": "Enter a valid wallet recharge amount."}), 400
    try:
        amount = parse_user_amount_to_kes(raw_amount, allow_decimals=True)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if amount < MINIMUM_WALLET_DEPOSIT:
        return jsonify({"error": f"Minimum wallet recharge is {format_user_money(MINIMUM_WALLET_DEPOSIT)}."}), 400

    rate = paypal_kes_per_usd()
    try:
        provider_amount = paypal_amount_for_kes(amount, rate)
    except ValueError:
        return jsonify({
            "error": (
                "PayPal’s KES to USD quote is unavailable. Contact support."
                if current_user.country_code != "KE"
                else "PayPal’s KES to USD quote is unavailable. Use M-PESA for now."
            )
        }), 503
    if provider_amount <= 0:
        return jsonify({"error": "This amount is too small for PayPal checkout."}), 400

    # Serialize checkout creation per account so two rapid requests cannot create
    # two simultaneous pending orders for the same wallet.
    locked_user = User.query.filter_by(id=current_user.id).with_for_update().first()
    if not locked_user or not locked_user.is_active:
        return jsonify({"error": "This account is closed."}), 403
    existing_payment = Payment.query.filter_by(
        user_id=current_user.id,
        payment_type="wallet_deposit",
        payment_method="paypal",
        status="pending",
    ).order_by(Payment.created_at.desc()).first()
    if existing_payment:
        stored_response = existing_payment.raw_request if isinstance(existing_payment.raw_request, dict) else {}
        stored_links = stored_response.get("links") or []
        stored_approval_url = next((
            link.get("href") for link in stored_links
            if isinstance(link, dict)
            and link.get("rel") in {"approve", "payer-action"}
            and isinstance(link.get("href"), str)
            and link["href"].startswith("https://")
        ), None)
        existing_order = None
        order_not_found = False
        if existing_payment.checkout_request_id:
            try:
                existing_order = paypal_json_request(
                    "GET",
                    f"/v2/checkout/orders/{existing_payment.checkout_request_id}",
                )
            except RuntimeError as exc:
                provider_error = exc.__cause__
                if isinstance(provider_error, urllib_error.HTTPError) and provider_error.code == 404:
                    order_not_found = True
                else:
                    return jsonify({
                        "error": "We could not confirm the status of your existing PayPal checkout. Please wait and try again, or contact support before starting another payment.",
                        "pending": True,
                    }), 502

        if order_not_found:
            existing_payment.status = "failed"
            existing_payment.response_description = "PayPal could not find the old checkout order. No wallet credit was applied."
            db.session.commit()
        elif existing_order:
            if existing_order.get("id") != existing_payment.checkout_request_id:
                app.logger.error("PayPal existing order id mismatch payment_id=%s", existing_payment.id)
                return jsonify({
                    "error": "PayPal returned a different order than the one saved for this wallet recharge. Contact support before paying again.",
                    "pending": True,
                }), 409
            order_status = existing_order.get("status")
            if order_status == "COMPLETED":
                capture_id, _ = finalize_paypal_capture(existing_payment, existing_order)
                if not capture_id:
                    app.logger.error("PayPal existing order validation failed payment_id=%s", existing_payment.id)
                    return jsonify({
                        "error": "PayPal reports this order as completed, but its details do not match the wallet recharge. Contact support before paying again.",
                        "pending": True,
                    }), 409
                if form_submission:
                    return redirect(url_for("payment_success", payment_id=existing_payment.id), code=303)
                return jsonify({
                    "success": True,
                    "payment_id": existing_payment.id,
                    "redirect_url": url_for("payment_success", payment_id=existing_payment.id),
                    "message": "Your existing PayPal payment has been confirmed.",
                })

            if order_status == "APPROVED":
                try:
                    capture_result = paypal_json_request(
                        "POST",
                        f"/v2/checkout/orders/{existing_payment.checkout_request_id}/capture",
                        {},
                        request_id=f"sva-paypal-capture-{existing_payment.id}",
                    )
                except RuntimeError:
                    return jsonify({
                        "error": "PayPal has approved the existing payment and is still processing it. Do not pay again; check again shortly or contact support.",
                        "pending": True,
                    }), 502
                capture_id, _ = finalize_paypal_capture(existing_payment, capture_result)
                if capture_id:
                    if form_submission:
                        return redirect(url_for("payment_success", payment_id=existing_payment.id), code=303)
                    return jsonify({
                        "success": True,
                        "payment_id": existing_payment.id,
                        "redirect_url": url_for("payment_success", payment_id=existing_payment.id),
                        "message": "Your existing PayPal payment has been confirmed.",
                    })
                if capture_result.get("status") in {"PENDING", "APPROVED", "CREATED"}:
                    return jsonify({
                        "error": "PayPal is still processing the approved payment. Do not pay again; check again shortly.",
                        "pending": True,
                    }), 202
                if capture_result.get("status") in {"DECLINED", "VOIDED"}:
                    existing_payment.status = "failed"
                    existing_payment.response_description = "PayPal did not capture the approved order. No wallet credit was applied."
                    db.session.commit()
                    order_status = "VOIDED"
                else:
                    return jsonify({
                        "error": "PayPal has not confirmed the approved payment. Contact support before starting another payment.",
                        "pending": True,
                    }), 409

            # PayPal's standard order window is three hours. Reuse an approval
            # link only after checking the provider's current order status.
            order_age = paypal_order_age(existing_order, existing_payment)
            if order_status == "VOIDED" or (
                order_status in {"CREATED", "PAYER_ACTION_REQUIRED"}
                and order_age is not None
                and order_age >= timedelta(hours=3)
            ):
                existing_payment.status = "failed"
                existing_payment.response_description = "PayPal checkout expired before payment completed. No wallet credit was applied."
                db.session.commit()
                app.logger.info(
                    "PayPal stale checkout closed payment_id=%s status=%s age_seconds=%s",
                    existing_payment.id,
                    order_status,
                    int(order_age.total_seconds()) if order_age is not None else "unknown",
                )
            elif order_status in {"CREATED", "PAYER_ACTION_REQUIRED"}:
                existing_approval_url = next((
                    link.get("href") for link in (existing_order.get("links") or [])
                    if isinstance(link, dict)
                    and link.get("rel") in {"approve", "payer-action"}
                    and isinstance(link.get("href"), str)
                    and link["href"].startswith("https://")
                ), None) or stored_approval_url
                if existing_approval_url:
                    if form_submission:
                        return redirect(existing_approval_url, code=303)
                    return jsonify({
                        "payment_id": existing_payment.id,
                        "approval_url": existing_approval_url,
                        "amount_kes": existing_payment.amount,
                        "amount_usd": f"{Decimal(existing_payment.provider_amount):.2f}",
                        "currency": existing_payment.provider_currency,
                        "message": "Resuming your active PayPal checkout.",
                    })
                return jsonify({
                    "error": "Your PayPal order is still active but has no checkout link. Contact support before paying again.",
                    "pending": True,
                }), 409
            else:
                return jsonify({
                    "error": "PayPal returned an unexpected status for your existing checkout. Contact support before paying again.",
                    "pending": True,
                }), 409
        elif existing_payment.checkout_request_id:
            return jsonify({
                "error": "We could not read the status of your existing PayPal order. Please contact support before starting another payment.",
                "pending": True,
            }), 502
        else:
            preparation_age = paypal_order_age({}, existing_payment)
            if preparation_age is not None and preparation_age >= timedelta(hours=3):
                existing_payment.status = "failed"
                existing_payment.response_description = "PayPal checkout preparation expired before an order was saved. No wallet credit was applied."
                db.session.commit()
            else:
                return jsonify({
                    "error": "A PayPal checkout is still being prepared for your account. Wait a moment, then try again.",
                    "pending": True,
                }), 409

    payment = Payment(
        user_id=current_user.id,
        phone="PayPal",
        amount=amount,
        payment_type="wallet_deposit",
        payment_method="paypal",
        status="pending",
        provider_amount=provider_amount,
        provider_currency="USD",
        exchange_rate=rate,
    )
    db.session.add(payment)
    db.session.commit()

    try:
        callback_origin = base_url if is_production else request.url_root.rstrip("/")
        order_payload = {
            "intent": "CAPTURE",
            "purchase_units": [{
                "reference_id": f"SVA-{payment.id}",
                "custom_id": str(payment.id),
                "invoice_id": f"SVA-{payment.id}",
                "description": f"Sky View Agency wallet recharge KES {amount:,}",
                "amount": {
                    "currency_code": "USD",
                    "value": f"{provider_amount:.2f}",
                },
            }],
            "payment_source": {
                "paypal": {
                    "experience_context": {
                        "brand_name": "Sky View Agency",
                        "shipping_preference": "NO_SHIPPING",
                        "user_action": "PAY_NOW",
                        "return_url": f"{callback_origin}{url_for('paypal_return', payment_id=payment.id)}",
                        "cancel_url": f"{callback_origin}{url_for('paypal_cancel', payment_id=payment.id)}",
                    },
                },
            },
        }
        response = paypal_json_request(
            "POST",
            "/v2/checkout/orders",
            order_payload,
            request_id=f"sva-paypal-order-{payment.id}",
        )
        order_id = response.get("id")
        if not isinstance(order_id, str) or not re.fullmatch(r"[A-Z0-9-]{5,80}", order_id):
            raise RuntimeError("PayPal returned an invalid order reference.")
        approval_url = next((
            link.get("href") for link in response.get("links", [])
            if isinstance(link, dict)
            and link.get("rel") in {"approve", "payer-action"}
            and isinstance(link.get("href"), str)
            and link["href"].startswith("https://")
        ), None)
        if not approval_url:
            raise RuntimeError("PayPal did not provide a checkout link. Please try again.")
        payment.checkout_request_id = order_id
        payment.raw_request = response
        payment.response_description = "PayPal checkout order created."
        db.session.commit()
        if form_submission:
            return redirect(approval_url, code=303)
        return jsonify({
            "payment_id": payment.id,
            "approval_url": approval_url,
            "amount_kes": payment.amount,
            "amount_usd": f"{provider_amount:.2f}",
            "currency": "USD",
            "message": "PayPal checkout is ready. Review the USD amount before approving."
        })
    except Exception as exc:
        db.session.rollback()
        payment = db.session.get(Payment, payment.id)
        if payment and payment.status != "paid":
            payment.status = "failed"
            payment.response_description = str(exc)[:255]
            db.session.commit()
        diagnostic = str(exc)[:240] if isinstance(exc, RuntimeError) else type(exc).__name__
        app.logger.warning(
            "PayPal order creation failed payment_id=%s reason=%s",
            payment.id if payment else "unknown",
            diagnostic,
        )
        message = str(exc) if isinstance(exc, RuntimeError) else "Could not start PayPal checkout. Please try again."
        return jsonify({"error": message}), 502


@app.route("/payments/paypal/return")
@login_required
def paypal_return():
    expire_stale_pending_wallet_deposits()
    payment_id = request.args.get("payment_id", type=int)
    payment = Payment.query.filter_by(
        id=payment_id,
        user_id=current_user.id,
        payment_type="wallet_deposit",
        payment_method="paypal",
    ).first_or_404()
    order_id = request.args.get("token", "")
    if not payment.checkout_request_id or not secrets.compare_digest(payment.checkout_request_id, order_id):
        abort(400)
    if payment.status == "paid":
        return redirect(url_for("payment_success", payment_id=payment.id))
    return render_template(
        "paypal_return.html",
        payment=payment,
        csrf_token=get_csrf_token(),
        capture_url=url_for("capture_paypal_order"),
        payment_timeout_at=(
            (payment.created_at + timedelta(minutes=WALLET_DEPOSIT_PENDING_TIMEOUT_MINUTES)).isoformat() + "Z"
            if payment.created_at else utc_now_naive().isoformat() + "Z"
        ),
    )


@app.route("/payments/paypal/cancel")
@login_required
def paypal_cancel():
    payment = Payment.query.filter_by(
        id=request.args.get("payment_id", type=int),
        user_id=current_user.id,
        payment_type="wallet_deposit",
        payment_method="paypal",
    ).first_or_404()
    supplied_order_id = request.args.get("token", "")
    if supplied_order_id and payment.checkout_request_id and not secrets.compare_digest(
        payment.checkout_request_id, supplied_order_id
    ):
        abort(400)
    if payment.status == "pending":
        payment.status = "failed"
        payment.response_description = "PayPal checkout was cancelled. No wallet credit was applied."
        db.session.commit()
    return redirect(url_for("recharge", attempt=payment.id))


@app.route("/payments/paypal/capture", methods=["POST"])
@login_required
@limiter.limit("10 per hour", key_func=authenticated_user_rate_key, methods=["POST"])
@limiter.limit("30 per hour", key_func=get_client_ip, methods=["POST"])
def capture_paypal_order():
    if not valid_csrf_request():
        return jsonify({"error": "Your session security token expired. Refresh this page and try again."}), 400
    expire_stale_pending_wallet_deposits()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid PayPal confirmation request."}), 400
    payment = Payment.query.filter_by(
        id=data.get("payment_id"),
        user_id=current_user.id,
        payment_type="wallet_deposit",
        payment_method="paypal",
    ).with_for_update().first()
    if not payment:
        return jsonify({"error": "Payment not found."}), 404
    order_id = data.get("order_id", "")
    if (
        not isinstance(order_id, str)
        or not payment.checkout_request_id
        or not secrets.compare_digest(payment.checkout_request_id, order_id)
    ):
        return jsonify({"error": "PayPal order does not match this wallet recharge."}), 400
    if payment.status == "paid":
        return jsonify({"success": True, "payment_id": payment.id, "message": "This wallet recharge is already confirmed."})
    if not paypal_credentials_configured():
        if payment.status == "failed":
            return jsonify({
                "status": "failed",
                "message": payment.result_description or WALLET_DEPOSIT_TIMEOUT_MESSAGE,
            }), 400
        return jsonify({"error": "PayPal verification is temporarily unavailable. Contact support before retrying."}), 503

    try:
        capture_result = paypal_json_request(
            "POST",
            f"/v2/checkout/orders/{order_id}/capture",
            {},
            request_id=f"sva-paypal-capture-{payment.id}",
        )
    except RuntimeError as exc:
        db.session.rollback()
        refreshed_payment = db.session.get(Payment, data.get("payment_id"))
        if refreshed_payment and refreshed_payment.status == "failed":
            return jsonify({
                "status": "failed",
                "message": refreshed_payment.result_description or WALLET_DEPOSIT_TIMEOUT_MESSAGE,
            }), 400
        return jsonify({"error": str(exc), "pending": True}), 502

    if capture_result.get("status") != "COMPLETED":
        if capture_result.get("status") in {"PENDING", "APPROVED", "CREATED"}:
            if payment.status == "failed":
                return jsonify({
                    "status": "failed",
                    "message": payment.result_description or WALLET_DEPOSIT_TIMEOUT_MESSAGE,
                }), 400
            payment.status = "pending"
            payment.response_description = "PayPal is still processing this payment."
            db.session.commit()
            return jsonify({"pending": True, "message": payment.response_description}), 202
        payment.status = "failed"
        payment.response_description = "PayPal did not complete this payment. No wallet credit was applied."
        payment.raw_callback = capture_result
        db.session.commit()
        return jsonify({"error": payment.response_description}), 400

    capture_id = paypal_capture_matches_payment(capture_result, payment)
    if not capture_id:
        app.logger.error("PayPal capture validation failed payment_id=%s", payment.id)
        db.session.rollback()
        return jsonify({
            "error": "PayPal reported a completed payment, but its details did not match this wallet recharge. Contact support with your payment reference.",
            "pending": True,
        }), 409

    capture_id, _ = finalize_paypal_capture(payment, capture_result)
    return jsonify({"success": True, "payment_id": payment.id, "message": "PayPal payment confirmed."})


@app.route("/payments/paypal/webhook", methods=["POST"])
@limiter.limit("120 per minute", key_func=get_client_ip, methods=["POST"])
def paypal_webhook():
    webhook_id = app.config.get("PAYPAL_WEBHOOK_ID")
    if not webhook_id or not paypal_credentials_configured():
        return jsonify({"error": "PayPal webhook is not configured."}), 503
    event = request.get_json(silent=True)
    if not isinstance(event, dict):
        return jsonify({"error": "Invalid webhook event."}), 400
    signature_fields = {
        "auth_algo": request.headers.get("PAYPAL-AUTH-ALGO"),
        "cert_url": request.headers.get("PAYPAL-CERT-URL"),
        "transmission_id": request.headers.get("PAYPAL-TRANSMISSION-ID"),
        "transmission_sig": request.headers.get("PAYPAL-TRANSMISSION-SIG"),
        "transmission_time": request.headers.get("PAYPAL-TRANSMISSION-TIME"),
        "webhook_id": webhook_id,
        "webhook_event": event,
    }
    if not all(signature_fields[key] for key in (
        "auth_algo", "cert_url", "transmission_id", "transmission_sig", "transmission_time"
    )):
        log_security_event("paypal_webhook_rejected", reason="missing_signature_headers")
        return jsonify({"error": "Missing PayPal signature headers."}), 400

    try:
        verification = paypal_json_request(
            "POST",
            "/v1/notifications/verify-webhook-signature",
            signature_fields,
        )
        if verification.get("verification_status") != "SUCCESS":
            log_security_event("paypal_webhook_rejected", reason="signature_verification_failed")
            return jsonify({"error": "PayPal webhook signature verification failed."}), 400

        event_type = event.get("event_type")
        resource = event.get("resource") if isinstance(event.get("resource"), dict) else {}
        order_id = None
        should_capture = event_type == "CHECKOUT.ORDER.APPROVED"
        if should_capture:
            order_id = resource.get("id")
        elif event_type == "PAYMENT.CAPTURE.COMPLETED":
            supplementary = resource.get("supplementary_data") or {}
            related_ids = supplementary.get("related_ids") or {}
            order_id = related_ids.get("order_id")
        else:
            return jsonify({"received": True})

        if not isinstance(order_id, str) or not re.fullmatch(r"[A-Z0-9-]{5,80}", order_id):
            app.logger.warning("PayPal webhook event had no valid order reference")
            return jsonify({"received": True})
        payment = Payment.query.filter_by(
            checkout_request_id=order_id,
            payment_type="wallet_deposit",
            payment_method="paypal",
        ).with_for_update().first()
        if not payment or payment.status == "paid":
            return jsonify({"received": True})

        if should_capture:
            capture_result = paypal_json_request(
                "POST",
                f"/v2/checkout/orders/{order_id}/capture",
                {},
                request_id=f"sva-paypal-capture-{payment.id}",
            )
        else:
            capture_result = paypal_json_request("GET", f"/v2/checkout/orders/{order_id}")
        if capture_result.get("status") == "COMPLETED":
            capture_id, _ = finalize_paypal_capture(payment, capture_result)
            if not capture_id:
                app.logger.error("PayPal webhook capture validation failed payment_id=%s", payment.id)
                db.session.rollback()
                return jsonify({"error": "Completed capture did not match the wallet recharge."}), 409
        return jsonify({"received": True})
    except RuntimeError:
        db.session.rollback()
        app.logger.exception("PayPal webhook processing failed")
        return jsonify({"error": "PayPal webhook processing failed."}), 500


def start_stk_payment(payment_type="wallet_deposit", fixed_amount=None):
    if payment_type == "wallet_deposit":
        expire_stale_pending_wallet_deposits()
    # Coordinate payment creation with account closure, which takes this same
    # user-row lock before checking for outstanding transactions.
    locked_user = User.query.filter_by(id=current_user.id).with_for_update().first()
    if not locked_user or not locked_user.is_active:
        return jsonify({"error": "This account is closed."}), 403

    if payment_type == "agent_program_fee" and current_user.country_code != "KE":
        return jsonify({
            "error": "Agent Program payments currently require a Kenyan M-PESA account."
        }), 400
    if not app.config["MPESA_ENABLED"]:
        return jsonify({"error": "M-PESA payments are temporarily unavailable."}), 503
    if not is_mpesa_configured():
        if payment_type == "agent_program_fee":
            return jsonify({
                "error": "Agent program payments are temporarily unavailable. Please contact support before making a payment."
            }), 503
        return jsonify({
            "error": "M-PESA recharges are temporarily unavailable. Please choose another payment method or contact support."
        }), 503

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = request.form

    try:
        phone = normalize_mpesa_phone(data.get("phone"))
        amount = int(fixed_amount if fixed_amount is not None else data.get("amount", 0))
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400

    if fixed_amount is None and amount < MINIMUM_WALLET_DEPOSIT:
        return jsonify({"error": f"Amount must be at least KES {MINIMUM_WALLET_DEPOSIT:,}."}), 400

    if payment_type == "agent_program_fee":
        application = AgentApplication.query.filter_by(user_id=current_user.id).with_for_update().first()
        if (
            not application
            or application.status != "awaiting_payment"
            or application.fee_paid_at
            or application.fee_waived_at
        ):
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
        payment_method="mpesa",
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
@limiter.limit("5 per hour", key_func=authenticated_user_rate_key, methods=["POST"])
@limiter.limit("20 per hour", key_func=get_client_ip, methods=["POST"])
def create_stk_payment():
    if not valid_csrf_request():
        return jsonify({"error": "Your session security token expired. Refresh this page and try again."}), 400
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
    application = AgentApplication.query.filter_by(user_id=current_user.id).first()
    if all_inclusive_purchase_for_user(current_user.id):
        return jsonify({"error": "All-Inclusive covers the Agent Program fee. Submit your Agent application for review instead."}), 409
    if not application or application.status != "awaiting_payment":
        return jsonify({"error": "Submit an Agent Program application before paying its fee."}), 409
    if application.fee_paid_at or application.fee_waived_at:
        return jsonify({"error": "The Agent Program fee is already paid or covered."}), 409
    return start_stk_payment(payment_type="agent_program_fee", fixed_amount=AGENT_PROGRAM_FEE)


@app.route("/payments/<int:payment_id>/status")
@login_required
@limiter.limit("60 per minute", key_func=authenticated_user_rate_key)
def payment_status(payment_id):
    expire_stale_pending_wallet_deposits()
    payment = Payment.query.get_or_404(payment_id)
    if payment.user_id != current_user.id:
        return jsonify({"error": "Payment not found."}), 404
    return jsonify({"payment": payment_to_dict(payment)})


@app.route("/payments/mpesa/callback", methods=["POST"])
def mpesa_callback():
    if not app.config["MPESA_ENABLED"]:
        return jsonify({"ResultCode": 1, "ResultDesc": "M-PESA callbacks are disabled"}), 503
    callback_token = app.config["MPESA_CALLBACK_TOKEN"]
    supplied_token = request.args.get("callback_token", "")
    if callback_token and not secrets.compare_digest(callback_token, supplied_token):
        log_security_event("mpesa_callback_rejected", reason="invalid_callback_token")
        return jsonify({"ResultCode": 1, "ResultDesc": "Unauthorized"}), 403

    data = request.get_json(silent=True)
    body = data.get("Body") if isinstance(data, dict) else None
    stk_callback = body.get("stkCallback") if isinstance(body, dict) else None
    if not isinstance(stk_callback, dict):
        app.logger.warning("M-PESA callback rejected because its payload shape was invalid")
        return jsonify({"ResultCode": 1, "ResultDesc": "Invalid callback body"}), 400

    checkout_request_id = stk_callback.get("CheckoutRequestID")
    result_code = stk_callback.get("ResultCode")
    if not isinstance(checkout_request_id, str) or not checkout_request_id or type(result_code) is not int:
        app.logger.warning("M-PESA callback rejected because its transaction fields were invalid")
        return jsonify({"ResultCode": 1, "ResultDesc": "Invalid transaction fields"}), 400

    try:
        payment_lookup = Payment.query.filter_by(checkout_request_id=checkout_request_id).first()
        if not payment_lookup:
            app.logger.warning("M-PESA callback received for an unknown checkout request")
            return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"})
        fee_application = None
        if payment_lookup.payment_type == "agent_program_fee":
            fee_application = AgentApplication.query.filter_by(
                user_id=payment_lookup.user_id
            ).with_for_update().first()
        payment = Payment.query.filter_by(
            checkout_request_id=checkout_request_id
        ).with_for_update().first()
        if not payment:
            app.logger.warning("M-PESA callback payment disappeared while being processed")
            return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"})
        if payment.payment_method != "mpesa":
            app.logger.warning("M-PESA callback ignored for non-M-PESA payment id=%s", payment.id)
            return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"})

        metadata = stk_callback.get("CallbackMetadata")
        items = metadata.get("Item", []) if isinstance(metadata, dict) else []
        items = items if isinstance(items, list) else []
        metadata_values = {
            item.get("Name"): item.get("Value")
            for item in items
            if isinstance(item, dict) and isinstance(item.get("Name"), str)
        }

        if result_code == 0:
            try:
                callback_amount = int(metadata_values["Amount"])
                callback_phone = normalize_mpesa_phone(str(metadata_values["PhoneNumber"]))
            except (KeyError, TypeError, ValueError):
                callback_amount = None
                callback_phone = None

            if callback_amount != payment.amount or callback_phone != payment.phone:
                if payment.status == "paid":
                    app.logger.warning("M-PESA callback mismatch ignored for paid payment id=%s", payment.id)
                    return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"})
                payment.status = "failed"
                payment.result_code = result_code
                payment.result_description = "Payment callback details did not match the request."
                payment.raw_callback = data
                clear_closed_payment_personal_data(payment)
                db.session.commit()
                app.logger.warning("M-PESA callback did not match payment id=%s", payment.id)
                return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"})

        if payment.status == "paid" and result_code != 0:
            app.logger.warning(
                "Ignoring non-success callback for already-paid payment %s",
                payment.id,
            )
            return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"})

        was_paid = payment.status == "paid"
        payment.result_code = result_code
        result_description = stk_callback.get("ResultDesc")
        payment.result_description = str(result_description)[:255] if result_description is not None else ""
        payment.raw_callback = data
        payment.status = "paid" if result_code == 0 else "failed"

        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("Name") == "MpesaReceiptNumber":
                receipt = item.get("Value")
                payment.mpesa_receipt_number = str(receipt)[:64] if receipt is not None else None

        closed_account = payment_owner_has_closed_account(payment)
        if closed_account:
            clear_closed_payment_personal_data(payment)
        elif payment.status == "paid" and payment.payment_type == "wallet_deposit":
            award_first_deposit_referral_rewards(payment)
            award_agent_deposit_commission(payment)
        elif payment.status == "paid" and payment.payment_type == "agent_program_fee":
            application = fee_application
            if application and application.fee_waived_at:
                app.logger.warning(
                    "agent_fee_payment_completed_after_waiver payment_id=%s application_id=%s",
                    payment.id,
                    application.id,
                )
            elif application and not application.fee_paid_at:
                application.fee_payment_id = payment.id
                application.fee_paid_at = utc_now_naive()
                if application.status == "awaiting_payment":
                    application.status = "pending"
                application.admin_note = None

        should_notify_deposit = (
            not was_paid
            and payment.status == "paid"
            and payment.payment_type == "wallet_deposit"
            and not closed_account
        )
        db.session.commit()
        if should_notify_deposit:
            try:
                send_deposit_notification(payment)
            except Exception:
                app.logger.exception(
                    "deposit_email_failed payment_id=%s",
                    payment.id,
                )
    except Exception:
        db.session.rollback()
        app.logger.exception("Failed to process M-PESA callback")

    return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"})


@app.route("/passport", methods=["GET", "POST"])
@login_required
def passport():
    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)
        if request.form.get("share_consent") != "yes":
            flash("Confirm the public-card disclosure before creating a share link.", "warning")
            return redirect(url_for("passport"))
        token = make_passport_invite_token(current_user.id)
        return redirect(url_for("passport", share=token))

    stats = passport_stats_for_user(current_user)
    agent_application = AgentApplication.query.filter_by(user_id=current_user.id).first()
    agent_program_active = user_has_role(current_user, "agent")
    if agent_program_active:
        agent_program_detail = "Your Agent Program access is active."
    elif not agent_application:
        agent_program_detail = "You have not applied to the Agent Program yet."
    else:
        agent_program_detail = {
            "awaiting_payment": "Complete the activation step to submit your application for review.",
            "pending": "Your application is waiting for an administrator’s decision.",
            "declined": "Your application was not approved.",
            "revoked": "Your Agent Program access is currently paused.",
            "approved": "Your application is approved, but Agent Program access is not currently active.",
        }.get(agent_application.status, "Your application is in progress.")
    credited_loans = LoanRequest.query.filter(
        LoanRequest.user_id == current_user.id,
        LoanRequest.status == "approved",
        LoanRequest.credit_awarded_at.isnot(None),
    )
    loans_granted_total = int(
        db.session.query(db.func.coalesce(db.func.sum(LoanRequest.amount), 0))
        .filter(
            LoanRequest.user_id == current_user.id,
            LoanRequest.status == "approved",
            LoanRequest.credit_awarded_at.isnot(None),
        )
        .scalar()
        or 0
    )
    loans_granted_count = credited_loans.count()
    task_earnings = int(
        db.session.query(db.func.coalesce(db.func.sum(TaskSubmission.reward_amount), 0))
        .filter(
            TaskSubmission.user_id == current_user.id,
            TaskSubmission.status == "approved",
            TaskSubmission.reward_credited_at.isnot(None),
        )
        .scalar()
        or 0
    )
    total_earnings = (
        loans_granted_total
        + task_earnings
        + referral_reward_balance(current_user.id)
        + agent_deposit_commission_balance(current_user.id)
    )
    share_token = request.args.get("share", "").strip()
    share_url = None
    legacy_share_needs_consent = False
    if share_token and passport_inviter_id_from_token(share_token) == current_user.id:
        if passport_disclosure_version(share_token) >= 2:
            share_url = f"{base_url}{url_for('passport_share', token=share_token)}"
        else:
            legacy_share_needs_consent = True
    country_count = int(
        db.session.query(db.func.count(db.distinct(User.country_code)))
        .filter(User.country_code.isnot(None), User.country_code != "")
        .scalar()
        or 0
    )
    share_text = urlencode({
        "text": f"Take a look at my SkyView Passport and explore Sky View Agency: {share_url}"
    }) if share_url else ""
    return render_template(
        "passport.html",
        passport=stats,
        agent_program_active=agent_program_active,
        agent_program_detail=agent_program_detail,
        loans_granted_total=loans_granted_total,
        loans_granted_count=loans_granted_count,
        total_earnings=total_earnings,
        legacy_share_needs_consent=legacy_share_needs_consent,
        share_url=share_url,
        whatsapp_share_url=f"https://wa.me/?{share_text}" if share_url else None,
        country_count=country_count,
    )


@app.route("/passport/share/<token>")
@limiter.limit("120 per hour", key_func=get_client_ip)
def passport_share(token):
    inviter_id = passport_inviter_id_from_token(token)
    if not inviter_id:
        abort(404)
    inviter = db.session.get(User, inviter_id)
    if not inviter:
        abort(404)
    stats = passport_stats_for_user(inviter)
    disclosure_version = passport_disclosure_version(token)
    agent_program_active = user_has_role(inviter, "agent") if disclosure_version >= 2 else None
    loans_granted_total = 0
    loans_granted_count = 0
    if disclosure_version >= 2:
        credited_loans = LoanRequest.query.filter(
            LoanRequest.user_id == inviter.id,
            LoanRequest.status == "approved",
            LoanRequest.credit_awarded_at.isnot(None),
        )
        loans_granted_total = int(
            db.session.query(db.func.coalesce(db.func.sum(LoanRequest.amount), 0))
            .filter(
                LoanRequest.user_id == inviter.id,
                LoanRequest.status == "approved",
                LoanRequest.credit_awarded_at.isnot(None),
            )
            .scalar()
            or 0
        )
        loans_granted_count = credited_loans.count()
    invite_url = f"{base_url}{url_for('form2', passport_invite=token, next='register')}"
    country_count = int(
        db.session.query(db.func.count(db.distinct(User.country_code)))
        .filter(User.country_code.isnot(None), User.country_code != "")
        .scalar()
        or 0
    )
    response = make_response(render_template(
        "passport_public.html",
        passport=stats,
        disclosure_version=disclosure_version,
        agent_program_active=agent_program_active,
        loans_granted_total=loans_granted_total,
        loans_granted_count=loans_granted_count,
        loans_granted_display=f"KES {loans_granted_total:,}",
        invite_url=invite_url,
        country_count=country_count,
    ))
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return response


@app.route("/referral-code", methods=["GET", "POST"])
@login_required
def referral_code():
    has_agent_role = user_has_role(current_user, "agent")
    if not has_agent_role:
        flash("Referral Rewards are available to approved agents.", "warning")
        return redirect(url_for("agent_program"))
    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)
        new_key = APIKey.query.filter_by(user_id=current_user.id).order_by(APIKey.created_at.desc()).first()
        if new_key:
            flash("Your referral code is already active. Share it with a new member.", "info")
        else:
            new_key = APIKey(user_id=current_user.id)
            db.session.add(new_key)
            db.session.commit()
            flash(f"Referral code generated: {new_key.key[:10].upper()}", "success")
        return redirect(url_for("referral_code"))

    keys = APIKey.query.filter_by(user_id=current_user.id).order_by(APIKey.created_at.desc()).all()
    referrals = (
        Referral.query.filter_by(referrer_user_id=current_user.id)
        .order_by(Referral.created_at.desc())
        .all()
    )
    referral_ids = [referral.id for referral in referrals]
    referred_user_ids = [referral.referred_user_id for referral in referrals]
    referral_bonus_by_id = {
        reward.referral_id: reward
        for reward in ReferralReward.query.filter(
            ReferralReward.referral_id.in_(referral_ids or [-1]),
            ReferralReward.recipient_role == "referrer",
        ).all()
    }
    agent_bonus_total = sum(int(reward.amount) for reward in referral_bonus_by_id.values())
    deposit_totals_by_user = {
        row.user_id: int(row.deposit_total)
        for row in (
            db.session.query(
                Payment.user_id,
                db.func.sum(Payment.amount).label("deposit_total"),
            )
            .filter(
                Payment.user_id.in_(referred_user_ids or [-1]),
                Payment.payment_type == "wallet_deposit",
                Payment.status == "paid",
            )
            .group_by(Payment.user_id)
            .all()
        )
    }
    commissions_by_referral = {
        row.referral_id: int(row.amount)
        for row in (
            db.session.query(
                AgentDepositCommission.referral_id,
                db.func.sum(AgentDepositCommission.commission_amount).label("amount"),
            )
            .filter(AgentDepositCommission.referral_id.in_(referral_ids or [-1]))
            .group_by(AgentDepositCommission.referral_id)
            .all()
        )
    }
    agent_deposit_share_total = agent_deposit_commission_balance(current_user.id)
    referral_history = [
        {
            "referral": referral,
            "reward": referral_bonus_by_id.get(referral.id),
            "reward_eligible": bool(
                referral.referral_code_id and user_has_role(referral.referrer, "agent")
            ),
            "deposit_total": deposit_totals_by_user.get(referral.referred_user_id, 0),
            "deposit_share": commissions_by_referral.get(referral.id, 0),
            "total_agent_credits": (
                (referral_bonus_by_id[referral.id].amount if referral.id in referral_bonus_by_id else 0)
                + commissions_by_referral.get(referral.id, 0)
            ),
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
    incoming_referral_agent = bool(
        incoming_referral
        and incoming_referral.referral_code_id
        and user_has_role(incoming_referral.referrer, "agent")
    )
    agent_support_contact = (
        agent_whatsapp_support_contact(current_user.id) if has_agent_role else None
    )
    active_code = keys[0].key[:10].upper() if keys else None
    invite_link = (
        f"{base_url}{url_for('referral_invite', code=active_code)}"
        if active_code and agent_support_contact else None
    )
    return render_template(
        "api_keys.html",
        current_user=current_user,
        keys=keys,
        referrals=referrals,
        referral_history=referral_history,
        incoming_referral=incoming_referral,
        incoming_reward=incoming_reward,
        incoming_referral_agent=incoming_referral_agent,
        reward_balance=referral_reward_balance(current_user.id),
        agent_deposit_commission_balance=agent_deposit_share_total,
        qualified_referrals=sum(referral.status == "rewarded" for referral in referrals),
        agent_bonus_balance=agent_bonus_total,
        total_agent_credits=agent_bonus_total + agent_deposit_share_total,
        referral_reward_amount=REFERRAL_REWARD_AMOUNT,
        has_agent_role=has_agent_role,
        invite_link=invite_link,
        agent_support_contact=agent_support_contact,
    )


@app.route("/agent-earnings")
@login_required
@limiter.limit("120 per hour", key_func=get_client_ip)
def agent_earnings():
    if not user_has_role(current_user, "agent"):
        flash("Agent earnings are available to approved agents.", "warning")
        return redirect(url_for("agent_program"))

    today_in_nairobi = datetime.now(NAIROBI_TIMEZONE).date()
    current_week_start = today_in_nairobi - timedelta(days=today_in_nairobi.weekday())
    requested_week = request.args.get("week", "")
    try:
        requested_date = datetime.strptime(requested_week, "%Y-%m-%d").date()
        selected_week_start = requested_date - timedelta(days=requested_date.weekday())
    except ValueError:
        selected_week_start = current_week_start
    if selected_week_start > current_week_start:
        selected_week_start = current_week_start

    selected_week_end = selected_week_start + timedelta(days=7)
    start_local = datetime.combine(selected_week_start, datetime.min.time()).replace(
        tzinfo=NAIROBI_TIMEZONE
    )
    end_local = datetime.combine(selected_week_end, datetime.min.time()).replace(
        tzinfo=NAIROBI_TIMEZONE
    )
    start_utc = start_local.astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = end_local.astimezone(timezone.utc).replace(tzinfo=None)

    qualified_referrals = (
        qualifying_agent_referrals_query(current_user.id)
        .with_entities(Referral.id, Referral.referred_user_id)
        .all()
    )
    qualified_referral_ids = [row.id for row in qualified_referrals]
    qualified_referred_user_ids = [row.referred_user_id for row in qualified_referrals]

    bonus_count, bonus_amount = (
        db.session.query(
            db.func.count(ReferralReward.id),
            db.func.coalesce(db.func.sum(ReferralReward.amount), 0),
        )
        .filter(
            ReferralReward.referral_id.in_(qualified_referral_ids or [-1]),
            ReferralReward.recipient_role == "referrer",
            ReferralReward.created_at >= start_utc,
            ReferralReward.created_at < end_utc,
        )
        .one()
    )

    recharge_transaction_count = (
        db.session.query(db.func.count(Payment.id))
        .filter(
            Payment.user_id.in_(qualified_referred_user_ids or [-1]),
            Payment.payment_type == "wallet_deposit",
            Payment.status == "paid",
            db.func.coalesce(Payment.updated_at, Payment.created_at) >= start_utc,
            db.func.coalesce(Payment.updated_at, Payment.created_at) < end_utc,
        )
        .scalar()
        or 0
    )
    package_spend = (
        db.session.query(db.func.coalesce(db.func.sum(PackagePurchase.amount), 0))
        .filter(
            PackagePurchase.user_id.in_(qualified_referred_user_ids or [-1]),
            PackagePurchase.created_at >= start_utc,
            PackagePurchase.created_at < end_utc,
        )
        .scalar()
        or 0
    )
    investment_spend = (
        db.session.query(db.func.coalesce(db.func.sum(Investment.principal_amount), 0))
        .filter(
            Investment.user_id.in_(qualified_referred_user_ids or [-1]),
            Investment.created_at >= start_utc,
            Investment.created_at < end_utc,
        )
        .scalar()
        or 0
    )

    bonus_count = int(bonus_count or 0)
    bonus_amount = int(bonus_amount or 0)
    wallet_spend_amount = int(package_spend) + int(investment_spend)
    spend_share_amount = (
        wallet_spend_amount * AGENT_DEPOSIT_SHARE_BPS
    ) // 10_000
    total_earnings = bonus_amount + spend_share_amount
    week_label = (
        f"{start_local.strftime('%d %b')} – "
        f"{(end_local - timedelta(days=1)).strftime('%d %b %Y')} EAT"
    )

    return render_template(
        "agent_earnings.html",
        has_qualifying_client_activity=bool(qualified_referrals),
        bonus_count=bonus_count,
        bonus_amount=bonus_amount,
        recharge_transaction_count=int(recharge_transaction_count),
        spend_share_amount=spend_share_amount,
        total_earnings=total_earnings,
        selected_week_start=selected_week_start.isoformat(),
        previous_week_start=(selected_week_start - timedelta(days=7)).isoformat(),
        next_week_start=(selected_week_start + timedelta(days=7)).isoformat(),
        has_next_week=selected_week_start < current_week_start,
        week_label=week_label,
    )


@app.route("/referral-code/<int:key_id>/delete", methods=["POST"])
@login_required
def delete_referral_code(key_id):
    if not valid_csrf_request():
        abort(400)
    if not user_has_role(current_user, "agent"):
        flash("Referral Rewards are available to approved agents.", "warning")
        return redirect(url_for("agent_program"))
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

SUPPORT_CHAT_MENU = (
    {"key": "deposits", "label": "Wallet recharges"},
    {"key": "withdrawals", "label": "Withdrawals"},
    {"key": "packages", "label": "Packages & tasks"},
    {"key": "wallet", "label": "Wallet & cashback"},
    {"key": "referrals", "label": "Referrals & agents"},
    {"key": "loans", "label": "Loans"},
    {"key": "account", "label": "Login & account"},
    {"key": "contact", "label": "Contact support"},
)
SUPPORT_CHAT_MENU_BY_KEY = {item["key"]: item for item in SUPPORT_CHAT_MENU}

SUPPORT_GUIDED_RESPONSES = {
    "deposits": (
        "To recharge your wallet:\n"
        "1. Open Grow Wallet and choose a payment method shown for your country.\n"
        "2. Follow the selected provider’s checkout instructions. Your wallet is credited after the provider confirms payment.\n"
        "If payment is confirmed but your balance has not updated, contact support directly with the provider, amount, approximate time, and payment reference. Do not post payment details here."
    ),
    "withdrawals": (
        "Open Withdrawals and choose one of the listed amounts. Kenyan accounts use an M-PESA phone number; accounts outside Kenya use the email linked to a PayPal account.\n"
        f"Purchase the matching task pass or All-Inclusive before submitting regular tasks."
    ),
    "packages": (
        "Open Packages & Tasks and purchase a regular task pass before viewing or submitting matching tasks. All-Inclusive unlocks all regular task passes and WhatsApp tiers and covers the Agent Program fee.\n"
        f"The regular task pass rates are KES 2,000 for Starter (KES 100), KES 5,000 for Growth (KES 250), and KES 7,000 for Pro (KES 350). Complete a listed task and wait for approval; at most one regular task reward is credited per day, with automatic daily credit. WhatsApp campaigns are on the separate WhatsApp Earn page, pay KES {WHATSAPP_VIEW_REWARD} per verified view within campaign budget, and require approved Agent access before withdrawal."
    ),
    "wallet": (
        "Open Dashboard to see your recent withdrawal activity and account updates. Use Grow Wallet to make a recharge when you choose."
    ),
    "referrals": (
        "The Agent Program is reviewed by an administrator. Only approved agents can create and share referral codes. Referral rewards are credited after an invited member makes their first successful wallet recharge.\n"
        "Open Agent Program to check your application, and Referral Rewards if you already have agent access."
    ),
    "loans": (
        "Open Loans to see your current request cap. The KES wallet recharge bands are: KES 7,000 supports requests up to KES 15,500; KES 10,000 supports up to KES 20,000; and KES 15,000 or more supports up to KES 30,000. USD accounts see converted amounts using the configured exchange rate.\n"
        "Repayment is due within 2 months for the KES 7,000 band, 3 months for the KES 10,000 band, or 5 months for the KES 15,000+ band, starting when the loan credit is issued. Late repayment may lead to a review and restrictions on company services or future financial options; another loan request is blocked while a credited loan is overdue. Only successful wallet recharges, limited by your available wallet balance, count toward a band. Other wallet credits do not count. Your application status and any review note appear on the Loans page."
    ),
    "account": (
        "Use the login page’s Forgot password link to request a reset email. Check your inbox and spam folder. Use Account Settings to manage the profile options available to you.\n"
        "Never share your password, reset link, authenticator code, or one-time code in chat."
    ),
    "contact": (
        "Use the Contact details link above for the official support email address and support hours. For a payment issue, contact support directly with the provider, amount, approximate time, and payment reference.\n"
        "Never send a password, M-PESA PIN, card CVV, or one-time code."
    ),
    "menu": (
        "I can help with Sky View Agency website topics. Choose a topic from the menu above: wallet recharges, withdrawals, packages and tasks, wallet and cashback, referrals and agents, loans, login and account, or contact support."
    ),
    "sensitive": (
        "For your security, I did not send that message to Gemini because it appears to contain private contact, payment, or account information. Please remove those details and ask again. For payment-specific help, contact support directly."
    ),
}

SUPPORT_TOPIC_ACTIONS = {
    "deposits": ("recharge", "Open Recharge Wallet"),
    "withdrawals": ("withdrawals", "Open Withdrawals"),
    "packages": ("packages", "Open Packages & Tasks"),
    "wallet": ("dashboard", "Open Dashboard"),
    "referrals": ("agent_program", "Open Agent Program"),
    "loans": ("loans", "Open Loans"),
    "account": ("account_settings", "Open Account Settings"),
    "contact": ("contact", "Open Contact details"),
}

SUPPORT_FOLLOW_UP_TOPICS = {
    "deposits": ("wallet", "withdrawals", "contact"),
    "withdrawals": ("deposits", "wallet", "contact"),
    "packages": ("wallet", "referrals", "contact"),
    "wallet": ("deposits", "loans", "contact"),
    "referrals": ("packages", "wallet", "contact"),
    "loans": ("wallet", "deposits", "contact"),
    "account": ("contact", "deposits"),
    "contact": ("deposits", "account"),
}


def support_follow_up_replies(topic):
    topic_keys = SUPPORT_FOLLOW_UP_TOPICS.get(topic, ("deposits", "account", "contact"))
    return [
        {"topic": key, "label": SUPPORT_CHAT_MENU_BY_KEY[key]["label"]}
        for key in topic_keys
        if key in SUPPORT_CHAT_MENU_BY_KEY
    ]


def support_guided_responses_for_country(country_code):
    responses = dict(SUPPORT_GUIDED_RESPONSES)
    if country_code != "KE" and currency_kes_per_usd() is None:
        responses["loans"] = (
            "Open Loans to see your wallet recharge band and maximum request in USD. The USD conversion is "
            "currently unavailable, so loan amounts cannot be displayed until the exchange rate is restored. "
            "Repayment is due within 2 months for the KES 7,000 band, 3 months for the KES 10,000 band, or 5 months for the KES 15,000+ band, starting when the loan credit is issued. Late repayment may lead to a review and restrictions on company services or future financial options; another loan request is blocked while a credited loan is overdue. Only successful wallet recharges, limited by your available wallet balance, count toward a band."
        )
    else:
        responses["loans"] = (
            "Open Loans to see your current request cap. Wallet recharge balances of "
            f"{format_loan_deposit_threshold(7000)} to below {format_loan_deposit_threshold(10000)} "
            f"support requests up to {format_loan_limit(15500)}; from "
            f"{format_loan_deposit_threshold(10000)} to below {format_loan_deposit_threshold(15000)} "
            f"supports up to {format_loan_limit(20000)}; and from "
            f"{format_loan_deposit_threshold(15000)} or more supports up to {format_loan_limit(30000)}. "
            "Repayment is due within 2 months for the KES 7,000 band, 3 months for the KES 10,000 band, or 5 months for the KES 15,000+ band, starting when the loan credit is issued. Late repayment may lead to a review and restrictions on company services or future financial options; another loan request is blocked while a credited loan is overdue. "
            "Only successful wallet recharges, limited by your available wallet balance, count toward a band. "
            "Other wallet credits do not count. Your status and review note appear on the Loans page."
        )
    if country_code != "KE":
        responses["withdrawals"] = (
            "Open Withdrawals and choose one of the listed amounts. Enter the email linked to your PayPal account. "
            f"Purchase a matching task pass or All-Inclusive before submitting regular tasks. Before withdrawing task earnings, make successful wallet recharges totaling {format_user_money(TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET)} after package purchase; installments are allowed and only confirmed recharges count. WhatsApp status campaigns pay KES {WHATSAPP_VIEW_REWARD:,} per manually verified view, subject to funded budget, and require approved Agent access before withdrawal. All-Inclusive covers the Agent Program fee; otherwise members outside Kenya may request a manual fee waiver. "
            "An administrator reviews each request and pending funds are reserved."
        )
        responses["contact"] = responses["contact"].replace("M-PESA PIN", "payment PIN")
    return responses

SUPPORT_GEMINI_SYSTEM_INSTRUCTION = """
You are the Sky View Agency website support assistant. Answer only questions about using this website and its services. You cannot access a member’s account, transactions, application status, or payment provider records. Never claim that you checked a user’s account or a specific payment, loan, task, referral, or withdrawal status.

Website facts: members use Grow Wallet to make optional wallet recharges through a payment method shown for their country; wallets are credited after provider confirmation. The current dashboard target is a progress indicator and does not guarantee a cashback payout; direct members to Contact Support to confirm any claim process. Loan request limits use successful wallet recharges, capped by the available wallet balance: KES 7,000 supports up to KES 15,500; KES 10,000 supports up to KES 20,000; and KES 15,000 or more supports up to KES 30,000. Other wallet credits do not count toward the qualifying balance. When answering loan questions, direct members to the Loans page for the maximum displayed in their account currency; do not invent or calculate a USD equivalent. Loan requests are reviewed in the Control Center and their status appears on the Loans page. All-Inclusive costs KES 20,000 and unlocks all three regular task passes and all WhatsApp tiers, and covers the Agent Program fee. It does not change loan eligibility bands, limits, or review. Withdrawal instructions depend on the member’s country and the options shown on the Withdrawals page; an administrator reviews requests and pending funds are reserved. Task listings are available for five days from publication or reactivation. Members must purchase the matching regular task pass or All-Inclusive before viewing and submitting regular tasks. Current regular pass fees and daily rewards are Starter KES 2,000/KES 100, Growth KES 5,000/KES 250, and Pro KES 7,000/KES 350. A member must complete and submit listed work for manual review; at most one regular task reward is credited for each Nairobi day, and there is no automatic daily credit. WhatsApp campaigns appear on the separate WhatsApp Earn page and require a WhatsApp tier or All-Inclusive purchase. WhatsApp status campaigns pay KES 100 per manually verified view, subject to campaign funding and tier cadence limits. Withdrawing approved WhatsApp campaign earnings requires approved Agent access. Before withdrawing regular task earnings, successful wallet recharges totaling KES 2,200 are required after package purchase; members may recharge in installments, only confirmed recharges count, and recharges made before purchase do not count. All-Inclusive covers the Agent Program fee, but the member still applies and requires admin approval. Without All-Inclusive, members outside Kenya may request a manual fee waiver; waiver approval only advances the Agent application and does not grant Agent access. Other task earnings do not require Agent access or referrals. Task pass prices and all withdrawal requirements must be shown before members pay. Only approved agents can share referral codes; referral rewards require the invited member’s first successful wallet recharge. Password reset starts from the login page; profile options are in Account Settings.

Loan repayment terms: the KES 7,000 qualifying recharge band has a 2-month term, the KES 10,000 band has a 3-month term, and the KES 15,000-or-more band has a 5-month term. The deadline starts when the approved loan credit is issued. Late repayment may lead to an account review and restrictions on company services or future financial options. A new loan application is blocked while a credited loan is overdue. Existing requests made before these terms were introduced have no retroactive deadline.

For investment withdrawals, explain that maturity alone does not release the funds: the member must first purchase a regular task pass or All-Inclusive, then complete the Agent Program fee/application requirements and receive admin approval. All-Inclusive covers the Agent Program fee but does not replace the application or approval.

Keep answers brief and practical, with numbered steps when useful. If the question is unrelated or asks for private account/payment status, explain the limitation and direct the user to the menu or Contact details. Never request or repeat passwords, reset links, authenticator codes, one-time codes, M-PESA PINs, card numbers, or CVVs. Do not claim to have verified an application or promise a specific processing time.
""".strip()

# Initialize a client for model listing, using the OpenAI library
grok_model_client = None
xai_api_key_for_models = env_first("XAI_API_KEY")
if xai_api_key_for_models and OpenAI:
    grok_model_client = OpenAI(
        api_key=xai_api_key_for_models,
        base_url="https://api.x.ai/v1",
        timeout=180,
    )


def infer_support_topic(message):
    normalized = message.lower()
    topic_terms = (
        ("withdrawals", ("withdraw", "payout", "cash out")),
        ("deposits", ("deposit", "recharge", "top up", "topup", "paystack", "paypal", "m-pesa", "mpesa")),
        ("packages", ("package", "task", "pass", "submission")),
        ("wallet", ("wallet", "cashback", "cash back", "claim", "balance")),
        ("referrals", ("referral", "refer", "invite", "agent")),
        ("loans", ("loan", "borrow")),
        ("account", ("login", "log in", "register", "account", "password", "reset")),
        ("contact", ("support", "contact", "email", "help")),
    )
    for topic, terms in topic_terms:
        if any(term in normalized for term in terms):
            return topic
    return None


def support_message_contains_private_data(message):
    if re.search(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", message, re.IGNORECASE):
        return True

    phone_candidates = re.findall(r"(?<!\w)\+?\d[\d\s().-]{7,}\d(?!\w)", message)
    if any(9 <= sum(character.isdigit() for character in candidate) <= 15 for candidate in phone_candidates):
        return True

    if re.search(
        r"\b(?:pin|cvv|cvc|otp|one[- ]time code|password)\s*(?:is|=|:)\s*\S+",
        message,
        re.IGNORECASE,
    ):
        return True
    if re.search(r"\b(?:pin|cvv|cvc|otp)\s+\d{3,8}\b", message, re.IGNORECASE):
        return True
    if re.search(
        r"\b(?:m-?pesa|payment|transaction|receipt)\s+(?:code|reference|ref|id)\s*(?:is|=|:|#)?\s*[A-Z0-9-]{8,}\b",
        message,
        re.IGNORECASE,
    ):
        return True
    return False


def get_offline_chat_response(message, topic=None):
    selected_topic = topic if topic in SUPPORT_CHAT_MENU_BY_KEY else infer_support_topic(message)
    responses = support_guided_responses_for_country(
        current_user.country_code if current_user.is_authenticated else None
    )
    return responses.get(selected_topic or "menu", responses["menu"])


def gemini_support_reply(message, topic=None):
    api_key = env_first("GEMINI_API_KEY")
    if not api_key:
        return None

    try:
        from google import genai
        from google.genai import types
    except ImportError:
        app.logger.warning("Gemini support unavailable: google-genai SDK is not installed in this environment")
        return None

    model = env_first("GEMINI_MODEL", default="gemini-3.8-flash")
    selected_topic = SUPPORT_CHAT_MENU_BY_KEY.get(topic)
    prompt = message
    if selected_topic:
        prompt = f"Selected support topic: {selected_topic['label']}\nMember question: {message}"
    support_email = app.config.get("SUPPORT_EMAIL", "")
    support_hours = app.config.get("SUPPORT_HOURS", "")
    system_instruction = SUPPORT_GEMINI_SYSTEM_INSTRUCTION
    if current_user.country_code != "KE":
        system_instruction = system_instruction.replace("M-PESA PINs", "payment PINs")
    if support_email or support_hours:
        system_instruction += (
            f"\nOfficial support contact: {support_email or 'Use the Contact details link on the page.'}"
            f"\nSupport hours: {support_hours or 'See the Contact details page.'}"
        )
    if current_user.country_code == "KE":
        system_instruction += "\nThis member is in Kenya. For withdrawals, explain that the form requests a Kenyan M-PESA phone number."
    else:
        system_instruction += "\nThis member is outside Kenya. Do not mention Kenya, M-PESA, or +254. For withdrawals, explain that the form requests the email linked to the member’s PayPal account."

    try:
        with genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=10_000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        ) as client:
            interaction = client.interactions.create(
                model=model,
                input=prompt,
                system_instruction=system_instruction,
                store=False,
                timeout=10,
            )
        response = getattr(interaction, "output_text", "")
        if isinstance(response, str) and response.strip():
            return response.strip()[:2400]
        app.logger.warning("Gemini support returned an empty response model=%s", model[:100])
    except Exception as exc:
        status = getattr(exc, "code", None) or getattr(exc, "status_code", None) or "unknown"
        app.logger.warning(
            "Gemini support request failed model=%s error_type=%s status=%s topic=%s",
            model[:100],
            type(exc).__name__,
            str(status)[:40],
            topic if topic in SUPPORT_CHAT_MENU_BY_KEY else "free_text",
        )
    return None


@app.route("/rewards")
@app.route("/grok-models")
@app.route("/Rewardss")
@login_required
def grok_models():
    return render_template(
        "Rewards.html",
        packages=PACKAGE_OPTIONS,
        agent_program_fee=AGENT_PROGRAM_FEE,
        referral_reward_amount=REFERRAL_REWARD_AMOUNT,
        minimum_wallet_deposit=MINIMUM_WALLET_DEPOSIT,
        task_withdrawal_wallet_activation_target=TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET,
        whatsapp_view_reward=WHATSAPP_VIEW_REWARD,
    )


PACKAGE_OPTIONS = {
    "whatsapp-earn": {
        "name": "Starter Task Pass", "price": 2000, "reward": 100,
        "label": "KES 100 per approved task per day",
    },
    "authorized-agent": {
        "name": "Growth Task Pass", "price": 5000, "reward": 250,
        "label": "KES 250 per approved task per day",
    },
    "investment-plan": {
        "name": "Pro Task Pass", "price": 7000, "reward": 350,
        "label": "KES 350 per approved task per day",
    },
}

INVESTMENT_PACKAGES = {
    "investment-starter": {"name": "Investment Starter", "price": 5000},
    "investment-growth": {"name": "Investment Growth", "price": 12000},
    "investment-prime": {"name": "Investment Prime", "price": 30000},
}

INVESTMENT_TERMS = {
    "one-week": {"name": "1 week", "days": 7, "return_bps": 2500, "return_label": "25% profit"},
    "two-weeks": {"name": "2 weeks", "days": 14, "return_bps": 4500, "return_label": "45% profit"},
    "one-month": {"name": "1 month", "days": 30, "return_bps": 5000, "return_label": "50% cashback"},
}

WHATSAPP_EARN_PACKAGES = {
    "whatsapp-dominance": {
        "name": "Dominance",
        "price": 7000,
        "posts_per_week": 7,
        "posts_per_day": 1,
        "summary": "Post one published campaign each day, up to seven times per week.",
    },
    "whatsapp-compliance": {
        "name": "Compliance",
        "price": 4000,
        "posts_per_week": 4,
        "posts_per_day": None,
        "summary": "Post up to four published campaigns per week.",
    },
    "whatsapp-quantum": {
        "name": "Quantum",
        "price": 2000,
        "posts_per_week": 2,
        "posts_per_day": None,
        "summary": "Post up to two published campaigns per week.",
    },
}

ALL_INCLUSIVE_PACKAGE_KEY = "all-inclusive"
ALL_INCLUSIVE_PACKAGE = {
    "name": "All-Inclusive",
    "price": 20000,
}

DAILY_VOUCHER_MINIMUM_DEPOSIT = 1000
DAILY_VOUCHER_DISCOUNT_BPS = 200
DAILY_VOUCHER_MAX_DISCOUNT = 300


def daily_voucher_discount(package_price):
    """Return the fixed, non-cash package discount for today's voucher."""
    return min(
        int(package_price) * DAILY_VOUCHER_DISCOUNT_BPS // 10000,
        DAILY_VOUCHER_MAX_DISCOUNT,
    )


def daily_voucher_state_for_user(user_id):
    """Offer one package discount after a same-day, confirmed wallet recharge."""
    today = datetime.now(NAIROBI_TIMEZONE).date()
    try:
        voucher_table_ready = sqlalchemy_inspect(db.engine).has_table("daily_voucher_redemptions")
    except Exception:
        app.logger.exception("Could not check daily voucher storage readiness")
        voucher_table_ready = False
    if not voucher_table_ready:
        return {
            "ready": False,
            "eligible": False,
            "redeemed": False,
            "deposit_total": 0,
            "minimum_deposit": DAILY_VOUCHER_MINIMUM_DEPOSIT,
            "discount_percent": DAILY_VOUCHER_DISCOUNT_BPS // 100,
            "max_discount": DAILY_VOUCHER_MAX_DISCOUNT,
            "message": "Daily vouchers are being set up. Check back soon.",
            "redeemed_on": today,
        }
    tomorrow = today + timedelta(days=1)
    start_local = datetime.combine(today, datetime.min.time()).replace(tzinfo=NAIROBI_TIMEZONE)
    end_local = datetime.combine(tomorrow, datetime.min.time()).replace(tzinfo=NAIROBI_TIMEZONE)
    start_utc = start_local.astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = end_local.astimezone(timezone.utc).replace(tzinfo=None)

    deposited_today = int(
        db.session.query(db.func.coalesce(db.func.sum(Payment.amount), 0))
        .filter(
            Payment.user_id == user_id,
            Payment.payment_type == "wallet_deposit",
            Payment.status == "paid",
            db.func.coalesce(Payment.updated_at, Payment.created_at) >= start_utc,
            db.func.coalesce(Payment.updated_at, Payment.created_at) < end_utc,
        )
        .scalar()
        or 0
    )
    redemption = DailyVoucherRedemption.query.filter_by(
        user_id=user_id,
        redeemed_on=today,
    ).first()
    eligible = deposited_today >= DAILY_VOUCHER_MINIMUM_DEPOSIT and redemption is None
    if redemption:
        message = "Today's voucher has already been used. A new offer is available tomorrow."
    elif deposited_today < DAILY_VOUCHER_MINIMUM_DEPOSIT:
        message = (
            f"Make confirmed wallet recharges totaling {format_user_money(DAILY_VOUCHER_MINIMUM_DEPOSIT)} today "
            "to unlock today's voucher."
        )
    else:
        message = "Today's voucher is ready to use on one task pass."

    return {
        "ready": True,
        "eligible": eligible,
        "redeemed": redemption is not None,
        "deposit_total": deposited_today,
        "minimum_deposit": DAILY_VOUCHER_MINIMUM_DEPOSIT,
        "discount_percent": DAILY_VOUCHER_DISCOUNT_BPS // 100,
        "max_discount": DAILY_VOUCHER_MAX_DISCOUNT,
        "message": message,
        "redeemed_on": today,
    }


def task_withdrawal_gate_for_user(user_id):
    """Gate task withdrawals only when approved task earnings are involved."""
    user = db.session.get(User, user_id)
    package_key = user.selected_task_package_key if user else None
    approved_tasks_query = TaskSubmission.query.join(
        TaskOffer, TaskOffer.id == TaskSubmission.task_id
    ).filter(
        TaskSubmission.user_id == user_id,
        TaskSubmission.reward_credited_at.isnot(None),
    )
    if package_key:
        approved_tasks_query = approved_tasks_query.filter(TaskOffer.package_key == package_key)
    approved_task = approved_tasks_query.order_by(
        TaskSubmission.reward_credited_at.asc(), TaskSubmission.id.asc()
    ).first()
    if not approved_task:
        approved_task = (
            TaskSubmission.query.join(TaskOffer, TaskOffer.id == TaskSubmission.task_id)
            .filter(
                TaskSubmission.user_id == user_id,
                TaskSubmission.reward_credited_at.isnot(None),
            )
            .order_by(TaskSubmission.reward_credited_at.asc(), TaskSubmission.id.asc())
            .first()
        )
    if approved_task and (not package_key or approved_task.task.package_key != package_key):
        package_key = approved_task.task.package_key
    package = (
        PACKAGE_OPTIONS.get(package_key)
        or WHATSAPP_EARN_PACKAGES.get(package_key)
    )
    if not approved_task or not package_key or not package:
        return {"required": False, "state": None, "package_key": package_key, "package": package}

    purchases = package_purchases_for_user(user_id)
    all_inclusive_purchase = all_inclusive_purchase_for_user(user_id, purchases)
    if all_inclusive_purchase:
        package_key = ALL_INCLUSIVE_PACKAGE_KEY
        package = ALL_INCLUSIVE_PACKAGE
        purchase = all_inclusive_purchase
    else:
        purchase = next(
            (
                item for item in purchases
                if item.package_key == package_key
            ),
            None,
        )
    if not purchase:
        return {
            "required": True,
            "state": "activate",
            "package_key": package_key,
            "package": package,
            "purchase": None,
            "recharge_target": TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET,
            "recharge_total": 0,
            "recharge_remaining": TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET,
        }

    post_activation_recharge_total = db.session.query(
        db.func.coalesce(db.func.sum(Payment.amount), 0)
    ).filter(
        Payment.user_id == user_id,
        Payment.payment_type == "wallet_deposit",
        Payment.status == "paid",
        db.func.coalesce(Payment.updated_at, Payment.created_at) >= purchase.created_at,
    ).scalar()
    post_activation_recharge_total = int(post_activation_recharge_total or 0)
    recharge_remaining = max(
        TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET - post_activation_recharge_total,
        0,
    )
    if recharge_remaining:
        return {
            "required": True,
            "state": "recharge",
            "package_key": package_key,
            "package": package,
            "purchase": purchase,
            "recharge_target": TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET,
            "recharge_total": post_activation_recharge_total,
            "recharge_remaining": recharge_remaining,
        }
    return {
        "required": False,
        "state": None,
        "package_key": package_key,
        "package": package,
        "purchase": purchase,
        "recharge_target": TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET,
        "recharge_total": post_activation_recharge_total,
        "recharge_remaining": 0,
    }


def whatsapp_agent_withdrawal_gate_for_user(user_id):
    """Require approved Agent access before withdrawing credited WhatsApp campaign rewards."""
    credited_whatsapp_reward = (
        TaskSubmission.query.join(TaskOffer, TaskOffer.id == TaskSubmission.task_id)
        .filter(
            TaskSubmission.user_id == user_id,
            TaskSubmission.reward_credited_at.isnot(None),
            TaskOffer.task_type == "whatsapp_views",
        )
        .first()
    )
    user = db.session.get(User, user_id)
    required = bool(
        credited_whatsapp_reward
        and user
        and user.is_active
        and not user_has_role(user, "agent")
    )
    all_inclusive_purchase = (
        all_inclusive_purchase_for_user(user_id)
        if required
        else None
    )
    return {
        "required": required,
        "application": AgentApplication.query.filter_by(user_id=user_id).first() if required else None,
        "country_code": user.country_code if user else None,
        "agent_fee_included": all_inclusive_purchase is not None,
    }


def redirect_for_whatsapp_agent_withdrawal_gate(gate):
    if not gate["required"]:
        return None
    country_code = gate.get("country_code")
    if gate.get("agent_fee_included"):
        message = (
            "Your All-Inclusive purchase covers the Agent Program fee. Submit your application and receive admin approval "
            "before withdrawing WhatsApp campaign earnings."
        )
    elif country_code == "KE":
        message = (
            f"To withdraw approved WhatsApp campaign earnings, first apply for Agent access, pay the "
            f"{format_user_money(AGENT_PROGRAM_FEE)} Agent Program fee, and receive admin approval. "
            "After approval, the selected task pass and wallet activation steps still apply."
        )
    else:
        message = (
            f"To withdraw approved WhatsApp campaign earnings, first apply for Agent access and receive admin approval. "
            f"You can request a manual waiver of the {format_user_money(AGENT_PROGRAM_FEE)} fee because M-PESA is not available for your country. "
            "After approval, the selected task pass and wallet activation steps still apply."
        )
    flash(message, "warning")
    return redirect(url_for("agent_program", whatsapp_withdrawal="1"))


def redirect_for_task_withdrawal_gate(gate):
    if not gate["required"]:
        return None
    if gate["state"] == "activate":
        flash(
            f"Your approved task earnings are in your wallet balance but locked for withdrawal and do not reduce the listed pass fee. Pay the "
            f"{format_user_money(gate['package']['price'])} {gate['package']['name']} activation fee from available wallet funds to continue; an eligible daily voucher may provide a separate discount. "
            f"Then make successful wallet recharges totaling {format_user_money(TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET)} after pass activation. You may recharge in installments; only confirmed recharges count. Non-WhatsApp task earnings do not require Agent access.",
            "warning",
        )
        package_key = gate["package_key"]
        destination = (
            "whatsapp_earn"
            if package_key in WHATSAPP_EARN_PACKAGES
            else "all_inclusive"
            if package_key == ALL_INCLUSIVE_PACKAGE_KEY
            else "packages"
        )
        return redirect(url_for(
            destination,
            activate_for_withdrawal="1",
            _anchor=f"pass-{package_key}" if destination == "packages" else None,
        ))
    flash(
        f"Your pass is active. Make successful wallet recharges totaling "
        f"{format_user_money(gate['recharge_target'])} after activation before requesting a withdrawal. "
        f"Confirmed so far: {format_user_money(gate['recharge_total'])}; remaining: {format_user_money(gate['recharge_remaining'])}. You may recharge in installments. "
        "Recharges made before activation do not count. Non-WhatsApp task earnings do not require Agent access.",
        "warning",
    )
    return redirect(url_for("recharge"))


def record_wallet_package_purchase(locked_user, package_key, package):
    if (
        package_key != ALL_INCLUSIVE_PACKAGE_KEY
        and all_inclusive_purchase_for_user(locked_user.id)
    ):
        return None, "included"
    existing = PackagePurchase.query.filter_by(
        user_id=locked_user.id,
        package_key=package_key,
    ).first()
    if existing:
        return existing, "already_owned"
    if locked_user.country_code != "KE" and currency_kes_per_usd() is None:
        return None, "currency_unavailable"

    wallet = wallet_summary_for_user(locked_user.id)
    amount = int(package["price"])
    if amount > wallet["pass_purchase_balance"]:
        return None, "insufficient_balance"

    purchase = PackagePurchase(
        user_id=locked_user.id,
        package_key=package_key,
        package_name=package["name"],
        amount=amount,
    )
    db.session.add(purchase)
    db.session.commit()
    app.logger.info(
        "package_purchased purchase_id=%s user_id=%s package=%s amount=%s",
        purchase.id,
        locked_user.id,
        package_key,
        amount,
    )
    return purchase, "purchased"


def package_purchase_failure_message(status, package):
    if status == "included":
        return "This package is already included in your All-Inclusive access. No additional charge was made."
    if status == "currency_unavailable":
        return "Currency display is temporarily unavailable. Contact support before purchasing this package."
    if status == "insufficient_balance":
        return (
            f"Your available wallet funds are below the full {format_user_money(package['price'])} price. "
            "Recharge your wallet, then return here to purchase."
        )
    return "This package could not be purchased. Please try again or contact support."


@app.route("/all-inclusive", methods=["GET", "POST"])
@login_required
@limiter.limit("10 per hour", key_func=authenticated_user_rate_key, methods=["POST"])
def all_inclusive():
    if request.args.get("resume_purchase") == "1":
        session.pop("investment_purchase_resume", None)
        session.pop("whatsapp_purchase_resume_package", None)
        session.pop("task_purchase_resume_package", None)
        session["all_inclusive_purchase_resume"] = True

    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)
        if request.form.get("confirm_purchase") != "yes":
            flash("Purchase was not confirmed. No funds were deducted.", "warning")
            return redirect(url_for("all_inclusive"))
        locked_user = User.query.filter_by(id=current_user.id).with_for_update().first()
        if not locked_user or not locked_user.is_active:
            abort(404)
        purchase, status = record_wallet_package_purchase(
            locked_user,
            ALL_INCLUSIVE_PACKAGE_KEY,
            ALL_INCLUSIVE_PACKAGE,
        )
        if status == "insufficient_balance":
            session.pop("investment_purchase_resume", None)
            session.pop("whatsapp_purchase_resume_package", None)
            session.pop("task_purchase_resume_package", None)
            session["all_inclusive_purchase_resume"] = True
            return redirect(url_for("recharge", resume_all_inclusive="1"))
        if status == "already_owned":
            session.pop("investment_purchase_resume", None)
            session.pop("all_inclusive_purchase_resume", None)
            session.pop("whatsapp_purchase_resume_package", None)
            session.pop("task_purchase_resume_package", None)
            flash("All-Inclusive is already active on your account.", "info")
        elif status != "purchased":
            flash(package_purchase_failure_message(status, ALL_INCLUSIVE_PACKAGE), "warning")
        else:
            session.pop("investment_purchase_resume", None)
            session.pop("all_inclusive_purchase_resume", None)
            session.pop("whatsapp_purchase_resume_package", None)
            session.pop("task_purchase_resume_package", None)
            existing_application = AgentApplication.query.filter_by(
                user_id=locked_user.id
            ).with_for_update().first()
            if (
                existing_application
                and existing_application.status == "awaiting_payment"
                and not existing_application.fee_paid_at
                and not existing_application.fee_waived_at
            ):
                existing_application.fee_waived_at = purchase.created_at or utc_now_naive()
                existing_application.fee_waiver_note = "Included in All-Inclusive package purchase."
                existing_application.status = "pending"
                db.session.commit()
            flash(
                "All-Inclusive is active. It unlocks all task and WhatsApp packages and covers the Agent Program fee. "
                "Agent and loan applications still require their normal reviews and eligibility checks.",
                "success",
            )
        resume_redirect = investment_claim_resume_redirect(locked_user.id)
        if resume_redirect:
            return resume_redirect
        return redirect(url_for("all_inclusive"))

    purchases = package_purchases_for_user(current_user.id)
    purchase = all_inclusive_purchase_for_user(current_user.id, purchases)
    if purchase:
        session.pop("all_inclusive_purchase_resume", None)
    resume_all_inclusive = bool(
        session.get("all_inclusive_purchase_resume") and not purchase
    )
    wallet = wallet_summary_for_user(current_user.id)
    return render_template(
        "all_inclusive.html",
        package=ALL_INCLUSIVE_PACKAGE,
        purchase=purchase,
        wallet=wallet,
        resume_all_inclusive=resume_all_inclusive,
        all_inclusive_funds_needed=max(
            ALL_INCLUSIVE_PACKAGE["price"] - wallet["pass_purchase_balance"],
            0,
        ) if resume_all_inclusive else 0,
        task_withdrawal_wallet_activation_target=TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET,
        loan_deposit_bands=LOAN_DEPOSIT_BANDS,
        agent_program_fee=AGENT_PROGRAM_FEE,
    )


@app.route("/whatsapp-earn", methods=["GET", "POST"])
@login_required
@limiter.limit("20 per hour", key_func=authenticated_user_rate_key, methods=["POST"])
def whatsapp_earn():
    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)
        if request.form.get("action") != "purchase_whatsapp_package":
            abort(400)
        if request.form.get("confirm_purchase") != "yes":
            flash("Purchase was not confirmed. No funds were deducted.", "warning")
            return redirect(url_for("whatsapp_earn"))
        package_key = request.form.get("package", "").strip()
        package = WHATSAPP_EARN_PACKAGES.get(package_key)
        if not package:
            abort(400)
        locked_user = User.query.filter_by(id=current_user.id).with_for_update().first()
        if not locked_user or not locked_user.is_active:
            abort(404)
        _purchase, status = record_wallet_package_purchase(
            locked_user,
            package_key,
            package,
        )
        if status == "insufficient_balance":
            session.pop("investment_purchase_resume", None)
            session.pop("all_inclusive_purchase_resume", None)
            session.pop("task_purchase_resume_package", None)
            session["whatsapp_purchase_resume_package"] = package_key
            flash(
                f"Recharge your wallet with at least "
                f"{format_user_money(max(package['price'] - wallet_summary_for_user(locked_user.id)['pass_purchase_balance'], 0))} "
                f"more, then return to complete your {package['name']} purchase.",
                "warning",
            )
            return redirect(url_for("recharge", resume_whatsapp_package=package_key))
        if session.get("whatsapp_purchase_resume_package") == package_key:
            session.pop("whatsapp_purchase_resume_package", None)
        session.pop("investment_purchase_resume", None)
        session.pop("all_inclusive_purchase_resume", None)
        session.pop("task_purchase_resume_package", None)
        if status == "included":
            flash(package_purchase_failure_message(status, package), "info")
        elif status == "already_owned":
            flash(f"{package['name']} is already active on your account.", "info")
        elif status != "purchased":
            flash(package_purchase_failure_message(status, package), "warning")
        else:
            flash(
                f"{package['name']} is active. Published WhatsApp campaigns for this package are now available. "
                "Campaign views are manually reviewed and remain limited by each task's funded budget.",
                "success",
            )
        return redirect(url_for("whatsapp_earn"))

    requested_resume_package = request.args.get("resume_package", "").strip()
    if requested_resume_package in WHATSAPP_EARN_PACKAGES:
        session["whatsapp_purchase_resume_package"] = requested_resume_package
    resume_whatsapp_package_key = session.get("whatsapp_purchase_resume_package")
    if resume_whatsapp_package_key not in WHATSAPP_EARN_PACKAGES:
        session.pop("whatsapp_purchase_resume_package", None)
        resume_whatsapp_package_key = None
    wallet = wallet_summary_for_user(current_user.id)
    resume_whatsapp_package_ready = bool(
        resume_whatsapp_package_key
        and wallet["pass_purchase_balance"]
        >= WHATSAPP_EARN_PACKAGES[resume_whatsapp_package_key]["price"]
    )

    purchases = package_purchases_for_user(current_user.id)
    purchased_keys = purchased_package_keys_for_user(current_user.id, purchases)
    all_inclusive_purchase = all_inclusive_purchase_for_user(current_user.id, purchases)
    active_whatsapp_package_keys = (
        set(WHATSAPP_EARN_PACKAGES)
        if all_inclusive_purchase
        else purchased_keys.intersection(WHATSAPP_EARN_PACKAGES)
    )
    has_agent_role = user_has_role(current_user, "agent")
    task_submissions = {
        submission.task_id: submission
        for submission in TaskSubmission.query.filter_by(user_id=current_user.id).all()
    }
    offers = TaskOffer.query.filter(
        db.or_(
            TaskOffer.status == "active",
            TaskOffer.id.in_(list(task_submissions)) if task_submissions else db.false(),
        ),
        TaskOffer.task_type == "whatsapp_views",
    ).order_by(TaskOffer.created_at.desc()).all()
    now = utc_now_naive()
    task_offers = [
        offer for offer in offers
        if offer.package_key in active_whatsapp_package_keys
        and offer.target_country in {"ALL", current_user.country_code}
        and (offer.audience != "agents_only" or has_agent_role)
        and (
            task_submissions.get(offer.id)
            or (task_offer_is_available(offer, now) and task_offer_capacity(offer)["remaining"] > 0)
        )
    ]
    quotas = {
        package_key: whatsapp_package_submission_quota(current_user.id, package_key)
        for package_key in active_whatsapp_package_keys
    }
    return render_template(
        "whatsapp_earn.html",
        packages=WHATSAPP_EARN_PACKAGES,
        task_package_catalog={**PACKAGE_OPTIONS, **WHATSAPP_EARN_PACKAGES},
        all_inclusive_purchase=all_inclusive_purchase,
        active_package_keys=active_whatsapp_package_keys,
        wallet=wallet,
        task_offers=task_offers,
        task_submissions=task_submissions,
        task_capacities={offer.id: task_offer_capacity(offer) for offer in task_offers},
        task_offer_deadlines={offer.id: task_offer_deadline(offer) for offer in task_offers},
        task_offer_availability={offer.id: task_offer_is_available(offer, now) for offer in task_offers},
        task_quotas=quotas,
        task_offer_available_days=TASK_OFFER_AVAILABLE_DAYS,
        task_types=TASK_TYPES,
        whatsapp_view_reward=WHATSAPP_VIEW_REWARD,
        has_agent_role=has_agent_role,
        withdrawal_gate=task_withdrawal_gate_for_user(current_user.id),
        agent_program_fee=AGENT_PROGRAM_FEE,
        task_withdrawal_wallet_activation_target=TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET,
        countries=COUNTRIES,
        resume_whatsapp_package_key=resume_whatsapp_package_key,
        resume_whatsapp_package_ready=resume_whatsapp_package_ready,
    )


@app.route("/packages", methods=["GET", "POST"])
@login_required
@limiter.limit("30 per hour", key_func=authenticated_user_rate_key, methods=["POST"])
def packages():
    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)
        package_key = request.form.get("package", "").strip()
        package = PACKAGE_OPTIONS.get(package_key)
        action = request.form.get("action", "buy_package")
        locked_user = User.query.filter_by(id=current_user.id).with_for_update().first()
        if not locked_user or not locked_user.is_active:
            abort(404)

        if action == "select_task_package":
            if not package:
                flash("Choose one of the listed task brackets.", "danger")
            else:
                existing_purchases = {
                    item.package_key
                    for item in PackagePurchase.query.filter_by(user_id=current_user.id).all()
                }
                has_all_inclusive = ALL_INCLUSIVE_PACKAGE_KEY in existing_purchases
                existing_submissions = (
                    db.session.query(TaskOffer.package_key)
                    .join(TaskSubmission, TaskSubmission.task_id == TaskOffer.id)
                    .filter(TaskOffer.task_type != "whatsapp_views")
                    .filter(TaskSubmission.user_id == current_user.id)
                    .distinct()
                    .all()
                )
                participated_keys = {row[0] for row in existing_submissions}
                regular_purchases = existing_purchases.intersection(PACKAGE_OPTIONS)
                selection_locked = bool(regular_purchases or participated_keys) and not has_all_inclusive
                allowed_legacy_choices = regular_purchases or participated_keys
                current_key = locked_user.selected_task_package_key
                if has_all_inclusive:
                    locked_user.selected_task_package_key = package_key
                    db.session.commit()
                    flash(f"{package['name']} selected. All-Inclusive gives you access to every regular task bracket.", "success")
                elif selection_locked and current_key and current_key != package_key:
                    flash("Your task bracket is locked after starting a task or purchasing a pass.", "warning")
                elif selection_locked and not current_key and allowed_legacy_choices and package_key not in allowed_legacy_choices:
                    flash("Choose a bracket where you already purchased a pass or submitted work.", "warning")
                elif current_key == package_key:
                    flash(f"{package['name']} is already your selected task bracket.", "info")
                else:
                    locked_user.selected_task_package_key = package_key
                    session.pop("task_purchase_resume_package", None)
                    db.session.commit()
                    app.logger.info(
                        "task_package_selected user_id=%s package=%s",
                        current_user.id,
                        package_key,
                    )
                    flash(
                        f"{package['name']} selected. Purchase its pass to unlock the matching tasks.",
                        "success",
                    )
            return redirect(url_for("packages", _anchor="task-center"))

        if not package:
            flash("Choose a valid package before continuing.", "danger")
            return redirect(url_for("packages"))

        def package_purchase_redirect():
            gate = task_withdrawal_gate_for_user(locked_user.id)
            if (
                locked_user.selected_task_package_key == package_key
                and gate.get("required")
                and gate.get("state") == "activate"
            ):
                return redirect(url_for(
                    "packages",
                    activate_for_withdrawal="1",
                    _anchor=f"pass-{package_key}",
                ))
            return redirect(url_for("packages", _anchor="task-center"))

        if current_user.country_code != "KE" and currency_kes_per_usd() is None:
            flash("USD display is temporarily unavailable. Contact support before buying a task pass.", "warning")
            return package_purchase_redirect()
        if request.form.get("confirm_purchase") != "yes":
            flash("Purchase was not confirmed. No funds were deducted.", "warning")
            return package_purchase_redirect()
        if locked_user.selected_task_package_key != package_key:
            flash("Choose one task bracket first. You can only purchase its matching pass.", "warning")
            return package_purchase_redirect()

        current_purchases = package_purchases_for_user(locked_user.id)
        current_purchase_keys = purchased_package_keys_for_user(locked_user.id, current_purchases)
        if ALL_INCLUSIVE_PACKAGE_KEY in current_purchase_keys:
            flash("All-Inclusive already unlocks every regular task bracket on your account.", "info")
            return package_purchase_redirect()
        if current_purchase_keys.intersection(PACKAGE_OPTIONS) - {package_key}:
            flash("Your account already has a different regular task pass. All-Inclusive is available if you need access to every bracket.", "warning")
            return package_purchase_redirect()

        existing = PackagePurchase.query.filter_by(
            user_id=current_user.id,
            package_key=package_key,
        ).first()
        if existing:
            flash(f"{package['name']} is already active on your account.", "info")
        else:
            voucher_requested = request.form.get("use_daily_voucher") == "yes"
            voucher_state = daily_voucher_state_for_user(current_user.id) if voucher_requested else None
            if voucher_requested and not voucher_state["eligible"]:
                flash(voucher_state["message"], "warning")
                return package_purchase_redirect()

            voucher_discount = daily_voucher_discount(package["price"]) if voucher_requested else 0
            purchase_amount = package["price"] - voucher_discount
            if voucher_requested and datetime.now(NAIROBI_TIMEZONE).date() != voucher_state["redeemed_on"]:
                flash("Today's voucher has expired. Check back for tomorrow's offer.", "warning")
                return package_purchase_redirect()
            wallet = wallet_summary_for_user(current_user.id)
            if purchase_amount > wallet["pass_purchase_balance"]:
                session.pop("all_inclusive_purchase_resume", None)
                session.pop("whatsapp_purchase_resume_package", None)
                session["task_purchase_resume_package"] = package_key
                flash(
                    f"You have {format_user_money(wallet['pass_purchase_balance'])} in available wallet funds. "
                    f"{package['name']} requires {format_user_money(purchase_amount)} from available funds"
                    f"{' with today’s voucher discount' if voucher_discount else ''}. Task earnings do not reduce the pass fee. "
                    f"Continue to recharge; the amount field starts at the full listed pass price of {format_user_money(package['price'])} and can be edited. "
                    "After the recharge is confirmed, return here to activate the pass.",
                    "warning",
                )
                return redirect(url_for("recharge", resume_task_package=package_key))

            purchase = PackagePurchase(
                user_id=current_user.id,
                package_key=package_key,
                package_name=package["name"],
                amount=purchase_amount,
            )
            db.session.add(purchase)
            if voucher_discount:
                db.session.flush()
                db.session.add(DailyVoucherRedemption(
                    user_id=current_user.id,
                    redeemed_on=voucher_state["redeemed_on"],
                    package_purchase_id=purchase.id,
                    discount_amount=voucher_discount,
                    qualifying_deposit_amount=voucher_state["deposit_total"],
                ))
            db.session.commit()
            session.pop("investment_purchase_resume", None)
            session.pop("all_inclusive_purchase_resume", None)
            session.pop("whatsapp_purchase_resume_package", None)
            session.pop("task_purchase_resume_package", None)
            app.logger.info(
                "package_purchased purchase_id=%s user_id=%s package=%s amount=%s voucher_discount=%s",
                purchase.id,
                current_user.id,
                package_key,
                purchase_amount,
                voucher_discount,
            )
            if voucher_discount:
                flash(
                    f"{package['name']} is active. Today's voucher saved you "
                    f"{format_user_money(voucher_discount)}; {format_user_money(purchase_amount)} was deducted. "
                    f"For regular task earnings, make successful wallet recharges totaling {format_user_money(TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET)} after activation before cashing out those rewards. You may recharge in installments. WhatsApp campaign rewards also require approved Agent access before withdrawal.",
                    "success",
                )
            else:
                flash(
                    f"{package['name']} is active. {format_user_money(purchase_amount)} was deducted. "
                    f"For regular task earnings, make successful wallet recharges totaling {format_user_money(TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET)} after activation before cashing out those rewards. You may recharge in installments. WhatsApp campaign rewards also require approved Agent access before withdrawal.",
                    "success",
                )
        resume_redirect = investment_claim_resume_redirect(locked_user.id)
        if resume_redirect:
            return resume_redirect
        return redirect(url_for("packages", _anchor="task-center"))

    requested_resume_package = request.args.get("resume_package", "").strip()
    if requested_resume_package in PACKAGE_OPTIONS:
        session.pop("investment_purchase_resume", None)
        session.pop("all_inclusive_purchase_resume", None)
        session.pop("whatsapp_purchase_resume_package", None)
        session["task_purchase_resume_package"] = requested_resume_package

    purchases = PackagePurchase.query.filter_by(user_id=current_user.id).order_by(
        PackagePurchase.created_at.desc()
    ).all()
    actual_purchase_keys = {purchase.package_key for purchase in purchases}
    all_inclusive_purchase = all_inclusive_purchase_for_user(current_user.id, purchases)
    has_all_inclusive = all_inclusive_purchase is not None
    purchased_package_keys = (
        set(PACKAGE_OPTIONS)
        if has_all_inclusive
        else actual_purchase_keys.intersection(PACKAGE_OPTIONS)
    )
    task_submissions = {
        submission.task_id: submission
        for submission in TaskSubmission.query.filter_by(user_id=current_user.id).all()
    }
    selected_package_key = current_user.selected_task_package_key
    resume_task_package_key = session.get("task_purchase_resume_package")
    if (
        resume_task_package_key not in PACKAGE_OPTIONS
        or has_all_inclusive
        or resume_task_package_key in actual_purchase_keys
        or resume_task_package_key != selected_package_key
    ):
        session.pop("task_purchase_resume_package", None)
        resume_task_package_key = None
    has_agent_role = user_has_role(current_user, "agent")
    task_offer_now = utc_now_naive()
    task_offers = [
        offer
        for offer in TaskOffer.query.filter(
            db.or_(
                TaskOffer.status == "active",
                TaskOffer.id.in_(list(task_submissions.keys())) if task_submissions else db.false(),
            )
        ).order_by(TaskOffer.created_at.desc()).all()
        if offer.task_type != "whatsapp_views"
        and (
            task_submissions.get(offer.id)
            and (offer.audience != "agents_only" or has_agent_role)
        or (
            offer.status == "active"
            and offer.package_key in purchased_package_keys
            and (has_all_inclusive or not selected_package_key or offer.package_key == selected_package_key)
            and task_offer_is_available(offer, task_offer_now)
            and offer.target_country in {"ALL", current_user.country_code}
            and (offer.audience != "agents_only" or has_agent_role)
            and task_offer_capacity(offer)["remaining"] > 0
        ))
    ]
    task_capacities = {offer.id: task_offer_capacity(offer) for offer in task_offers}
    task_offer_deadlines = {
        offer.id: task_offer_deadline(offer)
        for offer in task_offers
    }
    task_offer_availability = {
        offer.id: task_offer_is_available(offer, task_offer_now)
        for offer in task_offers
    }
    daily_regular_activity = regular_task_activity_for_eat_day(
        current_user.id, now=task_offer_now
    )
    has_submissions = bool(task_submissions)
    regular_submissions = any(
        submission.task and submission.task.task_type != "whatsapp_views"
        for submission in task_submissions.values()
    )
    task_package_selection_locked = (has_submissions and regular_submissions) or bool(
        actual_purchase_keys.intersection(PACKAGE_OPTIONS)
    )
    if has_all_inclusive:
        task_package_selection_locked = False
    if task_package_selection_locked:
        selectable_task_package_keys = actual_purchase_keys.intersection(PACKAGE_OPTIONS) | {
            offer.package_key
            for offer in TaskOffer.query.join(TaskSubmission, TaskSubmission.task_id == TaskOffer.id)
            .filter(TaskSubmission.user_id == current_user.id, TaskOffer.task_type != "whatsapp_views").all()
        }
    else:
        selectable_task_package_keys = set(PACKAGE_OPTIONS)
    withdrawal_gate = task_withdrawal_gate_for_user(current_user.id)
    investment_package_gate = None
    requested_investment_withdrawal_id = request.args.get("investment_withdrawal", type=int)
    if requested_investment_withdrawal_id:
        gate_investment = Investment.query.filter_by(
            id=requested_investment_withdrawal_id,
            user_id=current_user.id,
            status="locked",
        ).first()
        if gate_investment and gate_investment.matures_at <= task_offer_now:
            if investment_task_package_access_for_user(current_user.id):
                session["investment_withdrawal_resume_id"] = gate_investment.id
                if investment_agent_program_access_for_user(current_user.id):
                    return redirect(url_for("investments", claim_investment=gate_investment.id))
                return redirect(url_for(
                    "agent_program",
                    investment_withdrawal=gate_investment.id,
                ))
            session["investment_withdrawal_resume_id"] = gate_investment.id
            investment_package_gate = gate_investment
    return render_template(
        "packages.html",
        packages=PACKAGE_OPTIONS,
        purchases=purchases,
        purchased_package_keys=purchased_package_keys,
        actual_purchase_keys=actual_purchase_keys,
        all_inclusive_purchase=all_inclusive_purchase,
        has_all_inclusive=has_all_inclusive,
        selected_task_package_key=selected_package_key,
        resume_task_package_key=resume_task_package_key,
        selectable_task_package_keys=selectable_task_package_keys,
        task_package_selection_locked=task_package_selection_locked,
        agent_program_fee=AGENT_PROGRAM_FEE,
        wallet=wallet_summary_for_user(current_user.id),
        daily_voucher=daily_voucher_state_for_user(current_user.id),
        daily_voucher_discounts={
            key: daily_voucher_discount(package["price"])
            for key, package in PACKAGE_OPTIONS.items()
        },
        minimum_wallet_deposit=MINIMUM_WALLET_DEPOSIT,
        task_offers=task_offers,
        task_capacities=task_capacities,
        task_submissions=task_submissions,
        task_offer_deadlines=task_offer_deadlines,
        task_offer_availability=task_offer_availability,
        task_offer_reward_amounts={
            offer.id: task_offer_reward_amount(offer) for offer in task_offers
        },
        daily_regular_activity=daily_regular_activity,
        task_offer_available_days=TASK_OFFER_AVAILABLE_DAYS,
        task_types=TASK_TYPES,
        whatsapp_view_reward=WHATSAPP_VIEW_REWARD,
        has_agent_role=has_agent_role,
        withdrawal_gate=withdrawal_gate,
        investment_package_gate=investment_package_gate,
        activation_requested=(
            request.args.get("activate_for_withdrawal") == "1"
            and withdrawal_gate.get("required")
            and withdrawal_gate.get("state") == "activate"
        ),
        task_withdrawal_wallet_activation_target=TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET,
    )


@app.route("/tasks")
@login_required
def tasks():
    return redirect(url_for("packages", _anchor="task-center"))


def task_offer_deadline(offer):
    created_at = offer.created_at or utc_now_naive()
    return created_at + timedelta(days=TASK_OFFER_AVAILABLE_DAYS)


def task_offer_is_available(offer, now=None):
    now = now or utc_now_naive()
    return offer.status == "active" and task_offer_deadline(offer) > now


def task_offer_reward_amount(offer):
    """Return an offer's payout rate; database migrations update existing offers."""
    if offer.task_type == "whatsapp_views":
        return WHATSAPP_VIEW_REWARD
    return int(offer.reward_amount or 0)


def eat_day_utc_bounds(now=None):
    """Return UTC-naive database bounds for the Nairobi calendar day."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local_date = now.astimezone(NAIROBI_TIMEZONE).date()
    start_local = datetime.combine(local_date, datetime.min.time()).replace(
        tzinfo=NAIROBI_TIMEZONE
    )
    end_local = datetime.combine(
        local_date + timedelta(days=1), datetime.min.time()
    ).replace(tzinfo=NAIROBI_TIMEZONE)
    return (
        start_local.astimezone(timezone.utc).replace(tzinfo=None),
        end_local.astimezone(timezone.utc).replace(tzinfo=None),
    )


def regular_task_submission_for_eat_day(
    user_id, now=None, exclude_submission_id=None, statuses=("pending", "approved")
):
    """Find a regular task submission that uses this member's daily reward slot."""
    start_utc, end_utc = eat_day_utc_bounds(now)
    query = (
        TaskSubmission.query.join(TaskOffer, TaskOffer.id == TaskSubmission.task_id)
        .filter(
            TaskSubmission.user_id == user_id,
            TaskSubmission.status.in_(statuses),
            TaskSubmission.submitted_at >= start_utc,
            TaskSubmission.submitted_at < end_utc,
            TaskOffer.task_type != "whatsapp_views",
        )
    )
    if exclude_submission_id is not None:
        query = query.filter(TaskSubmission.id != exclude_submission_id)
    return query.order_by(TaskSubmission.submitted_at.asc()).first()


def regular_task_reward_credited_for_eat_day(
    user_id, now=None, exclude_submission_id=None
):
    """Find a regular task reward already credited during this Nairobi day."""
    start_utc, end_utc = eat_day_utc_bounds(now)
    query = (
        TaskSubmission.query.join(TaskOffer, TaskOffer.id == TaskSubmission.task_id)
        .filter(
            TaskSubmission.user_id == user_id,
            TaskSubmission.status == "approved",
            TaskSubmission.reward_credited_at >= start_utc,
            TaskSubmission.reward_credited_at < end_utc,
            TaskOffer.task_type != "whatsapp_views",
        )
    )
    if exclude_submission_id is not None:
        query = query.filter(TaskSubmission.id != exclude_submission_id)
    return query.order_by(TaskSubmission.reward_credited_at.asc()).first()


def regular_task_activity_for_eat_day(user_id, now=None):
    """Return today's task submission or a regular reward already credited today."""
    return regular_task_submission_for_eat_day(user_id, now=now) or (
        regular_task_reward_credited_for_eat_day(user_id, now=now)
    )


def task_offer_capacity(offer):
    submitted_slots, reserved_amount = (
        db.session.query(
            db.func.count(TaskSubmission.id),
            db.func.coalesce(db.func.sum(TaskSubmission.reward_amount), 0),
        )
        .filter(
            TaskSubmission.task_id == offer.id,
            TaskSubmission.status.in_(("pending", "approved")),
        )
        .one()
    )
    submitted_slots = int(submitted_slots)
    reserved_amount = int(reserved_amount)
    remaining_budget = max(int(offer.budget_amount) - reserved_amount, 0)
    is_whatsapp_task = offer.task_type == "whatsapp_views"
    reward_unit = task_offer_reward_amount(offer)
    total_slots = offer.budget_amount // reward_unit if reward_unit else 0
    return {
        "total": total_slots,
        "used": reserved_amount // reward_unit if is_whatsapp_task and reward_unit else submitted_slots,
        "remaining": remaining_budget // reward_unit if reward_unit else 0,
        "spent": reserved_amount,
        "budget": offer.budget_amount,
        "remaining_budget": remaining_budget,
    }


@app.route("/tasks/<int:task_id>/submit", methods=["POST"])
@login_required
@limiter.limit("15 per hour", key_func=authenticated_user_rate_key, methods=["POST"])
def submit_task(task_id):
    if not valid_csrf_request():
        abort(400)
    locked_user = User.query.filter_by(id=current_user.id).with_for_update().first()
    if not locked_user or not locked_user.is_active:
        abort(403)
    offer = TaskOffer.query.filter_by(id=task_id, status="active").with_for_update().first()
    proof = request.form.get("proof", "").strip()
    proof_url = request.form.get("proof_url", "").strip()
    is_whatsapp_task = bool(offer and offer.task_type == "whatsapp_views")
    try:
        claimed_view_count = int(request.form.get("claimed_view_count", "0")) if is_whatsapp_task else None
    except (TypeError, ValueError):
        claimed_view_count = 0
    proof_url_parts = urlsplit(proof_url) if proof_url else None
    proof_url_is_valid = bool(
        proof_url_parts
        and proof_url_parts.scheme == "https"
        and proof_url_parts.netloc
        and not proof_url_parts.username
        and not proof_url_parts.password
    )
    capacity = task_offer_capacity(offer) if offer else None
    package_keys = purchased_package_keys_for_user(locked_user.id) if locked_user else set()
    has_all_inclusive = ALL_INCLUSIVE_PACKAGE_KEY in package_keys
    has_package_access = bool(
        offer and user_has_package_access(locked_user.id, offer.package_key, package_keys)
    )
    whatsapp_quota = (
        whatsapp_package_submission_quota(locked_user.id, offer.package_key)
        if offer and is_whatsapp_task and offer.package_key in WHATSAPP_EARN_PACKAGES
        else None
    )
    daily_regular_activity = (
        regular_task_activity_for_eat_day(locked_user.id)
        if offer and not is_whatsapp_task
        else None
    )
    if not offer:
        flash("This task is no longer available.", "warning")
    elif not task_offer_is_available(offer):
        flash("This task's 5-day listing period has ended. Choose a currently available task.", "warning")
    elif is_whatsapp_task and offer.package_key not in WHATSAPP_EARN_PACKAGES:
        flash("This WhatsApp campaign is not assigned to an active WhatsApp tier.", "warning")
    elif offer.audience == "agents_only" and not user_has_role(locked_user, "agent"):
        flash("This task is reserved for approved Agents.", "warning")
    elif current_user.country_code != "KE" and currency_kes_per_usd() is None:
        flash("Currency conversion is temporarily unavailable. Contact support before submitting work.", "warning")
    elif offer.target_country not in {"ALL", current_user.country_code}:
        flash("This task is not available in your selected country.", "warning")
    elif not has_package_access:
        if is_whatsapp_task:
            flash("Purchase the matching WhatsApp package or All-Inclusive to unlock this campaign.", "warning")
        else:
            flash("Purchase the matching task pass or All-Inclusive to unlock this task.", "warning")
    elif not is_whatsapp_task and not has_all_inclusive and not locked_user.selected_task_package_key:
        flash("Choose your purchased task bracket before submitting work.", "warning")
    elif not is_whatsapp_task and not has_all_inclusive and locked_user.selected_task_package_key != offer.package_key:
        flash("This task is outside your selected package bracket. All-Inclusive unlocks every bracket.", "warning")
    elif whatsapp_quota is not None and not whatsapp_quota["allowed"]:
        quota_limits = f"{whatsapp_quota['weekly_limit']} per week"
        if whatsapp_quota["daily_limit"]:
            quota_limits += f", {whatsapp_quota['daily_limit']} per day"
        flash(
            f"You have reached this package's posting limit ({quota_limits}).",
            "warning",
        )
    elif is_whatsapp_task and (
        claimed_view_count is None
        or claimed_view_count < 1
        or claimed_view_count > 100000
    ):
        flash("Enter a view count from 1 to 100,000.", "danger")
    elif is_whatsapp_task and not proof_url_is_valid:
        flash("Add an HTTPS link to a screenshot of the WhatsApp status view count.", "danger")
    elif is_whatsapp_task and claimed_view_count * WHATSAPP_VIEW_REWARD > capacity["remaining_budget"]:
        flash(
            f"This task has room for up to {capacity['remaining']} more funded views. Reduce your claim or choose another task.",
            "warning",
        )
    elif len(proof) < 10:
        flash("Add at least 10 characters of completion details or proof.", "danger")
    elif len(proof) > 3000:
        flash("Proof must be 3,000 characters or fewer.", "danger")
    elif TaskSubmission.query.filter_by(task_id=offer.id, user_id=current_user.id).first():
        flash("You have already submitted this task. Check its review status below.", "info")
    elif not is_whatsapp_task and daily_regular_activity:
        flash(
            "You have already submitted a regular task or received a regular task reward today. Only one regular task reward can be credited per Nairobi day; WhatsApp campaigns have separate limits.",
            "info",
        )
    elif not capacity["remaining"]:
        flash(
            "This task's funded view budget has been fully allocated."
            if is_whatsapp_task
            else "This task's reward budget has been fully allocated.",
            "warning",
        )
    else:
        submission = TaskSubmission(
            task_id=offer.id,
            user_id=current_user.id,
            proof=proof,
            proof_url=proof_url if is_whatsapp_task else None,
            claimed_view_count=claimed_view_count,
            reward_amount=(
                claimed_view_count * WHATSAPP_VIEW_REWARD
                if is_whatsapp_task
                else task_offer_reward_amount(offer)
            ),
        )
        db.session.add(submission)
        db.session.commit()
        app.logger.info(
            "task_submitted submission_id=%s task_id=%s user_id=%s",
            submission.id,
            offer.id,
            current_user.id,
        )
        if is_whatsapp_task:
            flash(
                f"Your claim for {claimed_view_count:,} WhatsApp status views is waiting for manual review. Approved views earn KES {WHATSAPP_VIEW_REWARD:,} each, subject to the task's funded budget. WhatsApp campaign earnings require approved Agent access before withdrawal. The matching WhatsApp package or All-Inclusive purchase and the wallet recharge step also apply.",
                "success",
            )
        else:
            flash(
                f"Task submitted for review. If approved, {format_user_money(task_offer_reward_amount(offer))} will appear in your wallet balance. Each member can receive at most one regular task reward per Nairobi day. The matching task pass or All-Inclusive must be active before you can submit tasks; after earning, confirmed wallet recharges totaling {format_user_money(TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET)} are required before withdrawal. Installments are allowed. Non-WhatsApp task earnings do not require Agent access.",
                "success",
            )
    return redirect(url_for("whatsapp_earn" if is_whatsapp_task else "packages", _anchor="task-center"))


@app.route("/agent-program", methods=["GET", "POST"])
@login_required
@limiter.limit("5 per hour", key_func=agent_application_rate_key, methods=["POST"])
@limiter.limit("30 per hour", key_func=get_client_ip, methods=["POST"])
def agent_program():
    agent_application = AgentApplication.query.filter_by(user_id=current_user.id).first()
    all_inclusive_purchase = all_inclusive_purchase_for_user(current_user.id)
    agent_fee_included = all_inclusive_purchase is not None
    if (
        request.method == "GET"
        and agent_fee_included
        and agent_application
        and agent_application.status == "awaiting_payment"
        and not agent_application.fee_paid_at
        and not agent_application.fee_waived_at
    ):
        agent_application.fee_waived_at = all_inclusive_purchase.created_at or utc_now_naive()
        agent_application.fee_waiver_note = "Included in All-Inclusive package purchase."
        agent_application.status = "pending"
        db.session.commit()
    has_agent_role = user_has_role(current_user, "agent")
    investment_withdrawal_gate = None
    if request.method == "GET":
        requested_investment_id = request.args.get("investment_withdrawal", type=int)
        if requested_investment_id:
            requested_investment = Investment.query.filter_by(
                id=requested_investment_id,
                user_id=current_user.id,
                status="locked",
            ).first()
            if requested_investment and requested_investment.matures_at <= utc_now_naive():
                session["investment_withdrawal_resume_id"] = requested_investment.id

        resume_investment_id = session.get("investment_withdrawal_resume_id")
        try:
            resume_investment_id = int(resume_investment_id)
        except (TypeError, ValueError):
            resume_investment_id = None
            session.pop("investment_withdrawal_resume_id", None)
        resume_investment = (
            Investment.query.filter_by(
                id=resume_investment_id,
                user_id=current_user.id,
                status="locked",
            ).first()
            if resume_investment_id
            else None
        )
        if not resume_investment or resume_investment.matures_at > utc_now_naive():
            session.pop("investment_withdrawal_resume_id", None)
        elif not investment_task_package_access_for_user(current_user.id):
            return redirect(url_for(
                "packages",
                investment_withdrawal=resume_investment.id,
                _anchor="task-center",
            ))
        elif has_agent_role:
            session.pop("investment_withdrawal_resume_id", None)
            flash(
                "Your task package and Agent Program are active. The matured investment is ready for release.",
                "success",
            )
            return redirect(url_for("investments", claim_investment=resume_investment.id))
        else:
            investment_withdrawal_gate = resume_investment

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
            flash(f"{format_user_money(AGENT_PROGRAM_FEE)} payment confirmed. Your agent application is now in the review queue.", "success")
            return redirect(url_for("agent_program"))

    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)

        locked_user = User.query.filter_by(id=current_user.id).with_for_update().first()
        if not locked_user or not locked_user.is_active:
            abort(403)
        agent_application = AgentApplication.query.filter_by(user_id=locked_user.id).first()

        action = request.form.get("action", "apply").strip().lower()
        if action == "request_fee_waiver":
            agent_application = AgentApplication.query.filter_by(
                user_id=locked_user.id
            ).with_for_update().first()
            if locked_user.country_code == "KE":
                flash("Manual fee-waiver requests are available to members outside Kenya. Kenyan members can use the listed M-PESA payment option.", "warning")
            elif not agent_application or agent_application.status != "awaiting_payment":
                flash("Submit your Agent Program application before requesting a fee-waiver review.", "warning")
            elif agent_fee_included or agent_application.fee_paid_at or agent_application.fee_waived_at:
                flash("This Agent Program application already has a paid or waived fee.", "info")
            elif agent_application.fee_waiver_requested_at:
                flash("Your manual fee-waiver request is already waiting for review.", "info")
            else:
                agent_application.fee_waiver_requested_at = utc_now_naive()
                db.session.commit()
                app.logger.info(
                    "agent_fee_waiver_requested user_id=%s application_id=%s country=%s",
                    locked_user.id,
                    agent_application.id,
                    locked_user.country_code,
                )
                flash("Your manual Agent Program fee-waiver request has been sent for review. This request does not grant Agent access; your application must also be approved.", "success")
            return redirect(url_for("agent_program", whatsapp_withdrawal=request.args.get("whatsapp_withdrawal")))

        if action == "update_whatsapp":
            whatsapp_input = request.form.get("whatsapp_phone", "").strip()
            consent_given = request.form.get("whatsapp_contact_consent") == "yes"
            if not agent_application or agent_application.status not in {"approved", "revoked"}:
                flash("WhatsApp support details can only be changed from an existing agent application.", "warning")
            elif not whatsapp_input or not consent_given:
                flash("Enter your WhatsApp number and confirm that referred members may contact you.", "danger")
            elif not re.fullmatch(r"[+0-9()\s-]+", whatsapp_input):
                flash("Enter a valid WhatsApp number with your country code.", "danger")
            else:
                try:
                    whatsapp_phone = normalize_agent_whatsapp_phone(
                        whatsapp_input,
                        locked_user.country_code,
                    )
                except ValueError as exc:
                    flash(str(exc), "danger")
                else:
                    agent_application.whatsapp_phone = whatsapp_phone
                    agent_application.whatsapp_contact_consent_at = utc_now_naive()
                    db.session.commit()
                    app.logger.info(
                        "agent_whatsapp_contact_updated user_id=%s application_id=%s",
                        current_user.id,
                        agent_application.id,
                    )
                    flash("Your WhatsApp support number is saved for your invite link.", "success")
            return redirect(url_for("agent_program"))

        if action == "remove_whatsapp":
            if agent_application and agent_application.status in {"approved", "revoked"}:
                agent_application.whatsapp_phone = None
                agent_application.whatsapp_contact_consent_at = None
                db.session.commit()
                app.logger.info(
                    "agent_whatsapp_contact_removed user_id=%s application_id=%s",
                    current_user.id,
                    agent_application.id,
                )
                flash("Your WhatsApp number has been removed from your invite link.", "success")
            else:
                flash("There is no active agent support number to remove.", "warning")
            return redirect(url_for("agent_program"))

        phone_input = request.form.get("phone", "").strip()
        whatsapp_input = request.form.get("whatsapp_phone", "").strip()
        location = request.form.get("location", "").strip()
        network = request.form.get("network", "").strip()
        consent_given = request.form.get("whatsapp_contact_consent") == "yes"
        phone = None
        whatsapp_phone = None

        if not phone_input or not whatsapp_input or not location or not network or not consent_given:
            flash("Enter your details and confirm that people joining through your invite may contact you on WhatsApp.", "danger")
        elif not re.fullmatch(r"[+0-9()\s-]+", phone_input):
            flash("Enter a valid phone number with your country code.", "danger")
        else:
            try:
                phone = normalize_agent_contact_phone(
                    phone_input,
                    locked_user.country_code,
                )
            except ValueError as exc:
                flash(str(exc), "danger")
            if not re.fullmatch(r"[+0-9()\s-]+", whatsapp_input):
                phone = None
                flash("Enter a valid WhatsApp number with your country code.", "danger")
            else:
                try:
                    whatsapp_phone = normalize_agent_whatsapp_phone(
                        whatsapp_input,
                        locked_user.country_code,
                    )
                except ValueError as exc:
                    phone = None
                    flash(str(exc), "danger")

        valid_location = (
            2 <= len(location) <= 100
            and all(character.isalnum() or character in " .,'’/-" for character in location)
        )
        valid_networks = {"1-10", "11-30", "31-plus"}

        if phone and whatsapp_phone and not valid_location:
            flash("Enter a location between 2 and 100 characters using letters, numbers, spaces, or basic punctuation.", "danger")
        elif phone and whatsapp_phone and network not in valid_networks:
            flash("Choose one of the listed monthly referral ranges.", "danger")
        elif phone and whatsapp_phone and valid_location and network in valid_networks:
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
                agent_application.whatsapp_phone = whatsapp_phone
                agent_application.whatsapp_contact_consent_at = utc_now_naive()
                agent_application.location = location
                agent_application.network = network
                if agent_fee_included and not agent_application.fee_paid_at and not agent_application.fee_waived_at:
                    agent_application.fee_waived_at = all_inclusive_purchase.created_at or utc_now_naive()
                    agent_application.fee_waiver_note = "Included in All-Inclusive package purchase."
                agent_application.status = (
                    "pending"
                    if agent_application.fee_paid_at or agent_application.fee_waived_at
                    else "awaiting_payment"
                )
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
                if agent_application.fee_waived_at:
                    flash(
                        "Your updated application has been sent for review within 24 hours."
                        if was_update
                        else "Your agent application has been submitted for review.",
                        "success",
                    )
                elif agent_application.fee_paid_at:
                    flash(
                        "Your updated application has been sent for review within 24 hours." if was_update
                        else "Your agent application has been submitted. We aim to review it within 24 hours.",
                        "success",
                    )
                else:
                    flash(f"Your details are saved. Pay the {format_user_money(AGENT_PROGRAM_FEE)} program fee below to submit your application for review.", "info")
        return redirect(url_for("agent_program"))

    appeals = []
    pending_appeal = None
    agent_stats = None
    if agent_application:
        appeals = AgentAppeal.query.filter_by(application_id=agent_application.id).order_by(
            AgentAppeal.submitted_at.desc()
        ).all()
        pending_appeal = next((appeal for appeal in appeals if appeal.status == "pending"), None)
    if has_agent_role:
        agent_referrals = Referral.query.filter_by(referrer_user_id=current_user.id)
        agent_bonus_total = int(
            db.session.query(db.func.coalesce(db.func.sum(ReferralReward.amount), 0))
            .join(Referral, Referral.id == ReferralReward.referral_id)
            .filter(
                Referral.referrer_user_id == current_user.id,
                ReferralReward.recipient_role == "referrer",
            )
            .scalar()
            or 0
        )
        agent_deposit_share_total = agent_deposit_commission_balance(current_user.id)
        agent_stats = {
            "referrals": agent_referrals.count(),
            "qualified": agent_referrals.filter_by(status="rewarded").count(),
            "pending": agent_referrals.filter_by(status="pending").count(),
            "bonuses": agent_bonus_total,
            "deposit_share": agent_deposit_share_total,
            "total_earnings": agent_bonus_total + agent_deposit_share_total,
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
        agent_fee_included=agent_fee_included,
        all_inclusive_purchase=all_inclusive_purchase,
        latest_fee_payment=latest_fee_payment,
        mpesa_configured=is_mpesa_configured(),
        whatsapp_withdrawal_required=request.args.get("whatsapp_withdrawal") == "1",
        investment_withdrawal_gate=investment_withdrawal_gate,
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
    qualifying_loan_deposit_balance = qualifying_loan_balance_for_wallet(wallet)
    current_loan_limit = maximum_loan_for_deposit_balance(qualifying_loan_deposit_balance)
    next_loan_band = next(
        (
            band for band in LOAN_DEPOSIT_BANDS
            if qualifying_loan_deposit_balance < band["deposit_minimum"]
        ),
        None,
    )
    next_loan_band_gap = (
        next_loan_band["deposit_minimum"] - qualifying_loan_deposit_balance
        if next_loan_band
        else 0
    )
    loan_deposit_eligible = current_loan_limit > 0
    loan_funding_gap = max(
        MINIMUM_LOAN_DEPOSIT - qualifying_loan_deposit_balance,
        0,
    )
    purposes = {
        "business": "Business stock",
        "float": "M-PESA float" if current_user.country_code == "KE" else "Business float",
        "emergency": "Emergency expense",
        "other": "Other",
    }
    active_request = (
        LoanRequest.query.filter_by(user_id=current_user.id, status="pending")
        .order_by(LoanRequest.created_at.desc())
        .first()
    )
    loan_now = utc_now_naive()
    overdue_loan = LoanRequest.query.filter(
        LoanRequest.user_id == current_user.id,
        LoanRequest.status == "approved",
        LoanRequest.credit_awarded_at.isnot(None),
        LoanRequest.repayment_due_at.isnot(None),
        LoanRequest.repayment_due_at <= loan_now,
        LoanRequest.repaid_at.is_(None),
    ).order_by(LoanRequest.repayment_due_at.asc()).first()
    repayment_months = loan_repayment_term_months(qualifying_loan_deposit_balance)

    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)

        # Serialize loan submissions with other wallet actions so concurrent
        # requests cannot use a stale balance or create duplicate pending loans.
        locked_user = User.query.filter_by(id=current_user.id).with_for_update().first()
        if locked_user is None or not locked_user.is_active:
            abort(404)
        wallet = wallet_summary_for_user(locked_user.id)
        qualifying_loan_deposit_balance = qualifying_loan_balance_for_wallet(wallet)
        current_loan_limit = maximum_loan_for_deposit_balance(qualifying_loan_deposit_balance)
        next_loan_band = next(
            (
                band for band in LOAN_DEPOSIT_BANDS
                if qualifying_loan_deposit_balance < band["deposit_minimum"]
            ),
            None,
        )
        next_loan_band_gap = (
            next_loan_band["deposit_minimum"] - qualifying_loan_deposit_balance
            if next_loan_band
            else 0
        )
        loan_deposit_eligible = current_loan_limit > 0
        loan_funding_gap = max(
            MINIMUM_LOAN_DEPOSIT - qualifying_loan_deposit_balance,
            0,
        )
        active_request = (
            LoanRequest.query.filter_by(user_id=locked_user.id, status="pending")
            .order_by(LoanRequest.created_at.desc())
            .with_for_update()
            .first()
        )
        loan_now = utc_now_naive()
        overdue_loan = LoanRequest.query.filter(
            LoanRequest.user_id == locked_user.id,
            LoanRequest.status == "approved",
            LoanRequest.credit_awarded_at.isnot(None),
            LoanRequest.repayment_due_at.isnot(None),
            LoanRequest.repayment_due_at <= loan_now,
            LoanRequest.repaid_at.is_(None),
        ).order_by(LoanRequest.repayment_due_at.asc()).with_for_update().first()
        repayment_months = loan_repayment_term_months(qualifying_loan_deposit_balance)

        raw_amount = request.form.get("amount", "").strip()
        purpose = request.form.get("purpose", "").strip()
        phone = request.form.get("phone", "").strip()
        repayment_terms_accepted = request.form.get("repayment_terms_accepted") == "yes"
        try:
            amount = parse_user_amount_to_kes(raw_amount, allow_decimals=True)
            normalized_phone = normalize_loan_contact_phone(phone, current_user.country_code)
        except (TypeError, ValueError) as exc:
            amount = 0
            normalized_phone = ""
            phone_error = str(exc) if phone else "Enter a contact phone number for this request."
        else:
            phone_error = ""

        if overdue_loan:
            flash(
                f"Loan #{overdue_loan.id} is overdue. Record repayment and contact support before requesting another loan. "
                "Late repayment may also lead to restrictions on company services and future financial options.",
                "warning",
            )
        elif active_request:
            flash("You already have a request waiting for review. You can apply again after it is decided.", "warning")
        elif not loan_deposit_eligible:
            flash(
                f"Make successful wallet recharges totaling at least {format_user_money(MINIMUM_LOAN_DEPOSIT)}. "
                f"Your qualifying amount is {format_user_money(qualifying_loan_deposit_balance)} "
                f"(confirmed wallet recharges {format_user_money(wallet['deposit_balance'])}, available balance {format_user_money(wallet['available_balance'])}); "
                f"you need {format_loan_deposit_threshold(loan_funding_gap)} more to apply.",
                "warning",
            )
        elif amount < 1000 or (current_user.country_code == "KE" and amount % 500 != 0) or purpose not in purposes:
            increment_note = " in KES 500 increments" if current_user.country_code == "KE" else ""
            flash(f"Enter a request of at least {format_user_money(1000)}{increment_note} and choose a valid purpose.", "danger")
        elif amount > current_loan_limit:
            flash(
                f"Your current qualifying wallet-recharge balance supports a maximum request of "
                f"{format_loan_limit(current_loan_limit)}. Add and retain enough successful wallet recharges "
                "to qualify for the next wallet-recharge band before requesting more.",
                "warning",
            )
        elif phone_error:
            flash(phone_error, "danger")
        elif not repayment_terms_accepted:
            flash("Review and accept the repayment deadline and late-payment terms before submitting your request.", "warning")
        elif not repayment_months:
            flash("Your qualifying wallet-recharge band does not have an available repayment term. Contact support.", "warning")
        else:
            accepted_at = utc_now_naive()
            loan_request = LoanRequest(
                user_id=current_user.id,
                amount=amount,
                purpose=purpose,
                phone=normalized_phone,
                loan_term_months=repayment_months,
                terms_accepted_at=accepted_at,
            )
            db.session.add(loan_request)
            db.session.commit()
            flash("Your loan request was submitted for review. You can follow its status below.", "success")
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
        minimum_loan_deposit=MINIMUM_LOAN_DEPOSIT,
        loan_deposit_bands=LOAN_DEPOSIT_BANDS,
        loan_deposit_eligible=loan_deposit_eligible,
        overdue_loan=overdue_loan,
        loan_now=loan_now,
        repayment_months=repayment_months,
        qualifying_loan_deposit_balance=qualifying_loan_deposit_balance,
        current_loan_limit=current_loan_limit,
        current_loan_limit_display=user_currency_amount(current_loan_limit, rounding=ROUND_DOWN),
        next_loan_band=next_loan_band,
        next_loan_band_gap=next_loan_band_gap,
        loan_funding_gap=loan_funding_gap,
        loan_amount_default_display=user_currency_amount(1000, rounding=ROUND_UP),
        loan_minimum_display=user_currency_amount(1000, rounding=ROUND_UP),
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
            requested_withdrawal_amount = int(request.form.get("amount", "0"))
        except (TypeError, ValueError):
            requested_withdrawal_amount = 0
        investment_withdrawal_allowed = investment_amount_can_skip_task_recharge_gate(
            current_user.id,
            requested_withdrawal_amount,
        )
        if not investment_withdrawal_allowed:
            gate_redirect = redirect_for_whatsapp_agent_withdrawal_gate(
                whatsapp_agent_withdrawal_gate_for_user(current_user.id)
            )
            if gate_redirect:
                return gate_redirect
            gate_redirect = redirect_for_task_withdrawal_gate(task_withdrawal_gate_for_user(current_user.id))
            if gate_redirect:
                return gate_redirect
        payout_method = "mpesa" if current_user.country_code == "KE" else "paypal"
        rate = currency_kes_per_usd() if payout_method == "paypal" else None
        if payout_method == "paypal" and rate is None:
            flash("Currency conversion is temporarily unavailable. Your withdrawal was not submitted. Please contact support.", "warning")
            return redirect(url_for("withdrawals"))

        try:
            amount = int(request.form.get("amount", "0"))
        except (TypeError, ValueError):
            amount = 0
        payout_error = ""
        if payout_method == "mpesa":
            phone_input = request.form.get("phone", "").strip()
            try:
                payout_details = normalize_mpesa_phone(phone_input)
            except ValueError as exc:
                payout_details = ""
                payout_error = str(exc)
            payout_currency = "KES"
            payout_amount = Decimal(amount) if amount > 0 else Decimal("0")
            stored_rate = None
        else:
            payout_details = request.form.get("paypal_email", "").strip().lower()
            local_part, separator, domain = payout_details.rpartition("@")
            valid_email = bool(
                separator
                and local_part
                and "@" not in local_part
                and len(local_part) <= 64
                and len(payout_details) <= 254
                and not any(character.isspace() for character in payout_details)
                and "." in domain
                and not domain.startswith(".")
                and not domain.endswith(".")
            )
            if not valid_email:
                payout_error = "Enter a valid PayPal account email address."
            payout_currency = "USD"
            stored_rate = rate.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) if rate else None
            payout_amount = (
                (Decimal(amount) / stored_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                if amount > 0 and stored_rate
                else Decimal("0")
            )

        if amount not in WITHDRAWAL_PACKAGES:
            flash("Choose one of the listed withdrawal packages.", "danger")
        elif payout_error:
            flash(payout_error, "danger")
        else:
            # Lock this user's row while checking and reserving funds so parallel requests
            # cannot spend the same available balance twice on databases that support row locks.
            locked_user = User.query.filter_by(id=current_user.id).with_for_update().first()
            if not locked_user or not locked_user.is_active:
                abort(404)
            investment_withdrawal_allowed = investment_amount_can_skip_task_recharge_gate(
                current_user.id,
                amount,
            )
            if not investment_withdrawal_allowed:
                gate_redirect = redirect_for_whatsapp_agent_withdrawal_gate(
                    whatsapp_agent_withdrawal_gate_for_user(current_user.id)
                )
                if gate_redirect:
                    return gate_redirect
                gate_redirect = redirect_for_task_withdrawal_gate(task_withdrawal_gate_for_user(current_user.id))
                if gate_redirect:
                    return gate_redirect
            wallet = wallet_summary_for_user(current_user.id)
            if amount > wallet["available_balance"]:
                flash(
                    f"{format_user_money(amount)} is above your available withdrawal balance of {format_user_money(wallet['available_balance'])}.",
                    "warning",
                )
            else:
                withdrawal = WithdrawalRequest(
                    user_id=current_user.id,
                    amount=amount,
                    phone=payout_details if payout_method == "mpesa" else "PayPal",
                    payout_method=payout_method,
                    payout_details=payout_details,
                    payout_amount=payout_amount,
                    payout_currency=payout_currency,
                    exchange_rate=stored_rate,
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
                try:
                    send_withdrawal_notification(withdrawal)
                except Exception:
                    # The request is already committed. A temporary email failure must
                    # not make the user repeat the withdrawal submission.
                    app.logger.exception(
                        "withdrawal_email_failed request_id=%s",
                        withdrawal.id,
                    )
                flash(
                    f"Your {format_user_money(amount)} withdrawal request was submitted. We aim to review and process it within 12 hours.",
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
    withdrawal_gate = task_withdrawal_gate_for_user(current_user.id)
    whatsapp_agent_gate = whatsapp_agent_withdrawal_gate_for_user(current_user.id)
    wallet = wallet_summary_for_user(current_user.id)
    return render_template(
        "withdrawals.html",
        wallet=wallet,
        withdrawal_requests=withdrawal_requests,
        withdrawal_packages=WITHDRAWAL_PACKAGES,
        withdrawal_deadlines=deadlines,
        withdrawal_review_hours=WITHDRAWAL_REVIEW_HOURS,
        withdrawal_gate=withdrawal_gate,
        whatsapp_agent_gate=whatsapp_agent_gate,
        investment_withdrawable_balance=investment_withdrawable_balance_for_user(current_user.id),
        agent_program_fee=AGENT_PROGRAM_FEE,
        minimum_wallet_deposit=MINIMUM_WALLET_DEPOSIT,
        task_withdrawal_wallet_activation_target=TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET,
        payout_method="mpesa" if current_user.country_code == "KE" else "paypal",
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
            expire_stale_pending_wallet_deposits()
            active_members = active_members_snapshot()
            overview_counts = {
                "active_members": active_members["count"],
                "members": User.query.count(),
                "pending_loans": LoanRequest.query.filter_by(status="pending").count(),
                "pending_withdrawals": WithdrawalRequest.query.filter_by(status="pending").count(),
                "pending_deposits": Payment.query.filter_by(
                    payment_type="wallet_deposit",
                    status="pending",
                ).count(),
                "pending_tasks": TaskSubmission.query.filter_by(status="pending").count(),
            }
            return render_template(
                "admin_overview.html",
                overview_counts=overview_counts,
            )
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
    return redirect(url_for("control_center"))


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
        mfa_record.verified_at = utc_now_naive()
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
    remove_current_presence_session()
    logout_user()
    session.clear()
    app.logger.info("security_event=control_center_logout user_id=%s", user_id)
    return redirect(url_for("control_center"))


@app.route("/presence/heartbeat", methods=["POST"])
@limiter.limit("180 per hour", key_func=presence_rate_key)
@login_required
def presence_heartbeat():
    if not valid_csrf_request():
        abort(400)

    now = utc_now_naive()
    key = presence_session_key()
    active_session = db.session.get(ActiveSession, key)
    if active_session is None:
        active_session = ActiveSession(
            session_key=key,
            user_id=current_user.id,
            last_seen_at=now,
        )
        db.session.add(active_session)
    else:
        active_session.user_id = current_user.id
        active_session.last_seen_at = now
    db.session.commit()
    return "", 204


def active_members_snapshot():
    now = utc_now_naive()
    active_since = now - timedelta(minutes=3)
    latest_activity = (
        db.session.query(
            ActiveSession.user_id.label("user_id"),
            db.func.max(ActiveSession.last_seen_at).label("last_seen_at"),
        )
        .filter(ActiveSession.last_seen_at >= active_since)
        .group_by(ActiveSession.user_id)
        .subquery()
    )
    rows = (
        db.session.query(User, latest_activity.c.last_seen_at)
        .join(latest_activity, latest_activity.c.user_id == User.id)
        .order_by(latest_activity.c.last_seen_at.desc(), User.full_name.asc())
        .all()
    )

    user_ids = [user.id for user, _ in rows]
    roles_by_user = defaultdict(set)
    if user_ids:
        for user_role in UserRole.query.filter(UserRole.user_id.in_(user_ids)).all():
            roles_by_user[user_role.user_id].add(user_role.role_name)

    role_order = (("admin", "Admin"), ("agent", "Agent"))
    members = []
    for user, last_seen_at in rows:
        role_names = [label for role, label in role_order if role in roles_by_user[user.id]]
        members.append({
            "name": user.full_name,
            "email": user.email,
            "role": " · ".join(role_names) if role_names else "Member",
            "last_seen": _jinja2_filter_datetime(last_seen_at, "%d %b %Y, %H:%M:%S EAT"),
        })

    return {
        "members": members,
        "count": len(members),
        "updated_at": datetime.now(NAIROBI_TIMEZONE).strftime("%d %b %Y, %H:%M:%S EAT"),
    }


@app.route("/control-center/active-members")
@limiter.limit("300 per hour", key_func=get_client_ip)
@admin_required
def admin_active_members():
    snapshot = active_members_snapshot()
    if request.args.get("format") == "json":
        return jsonify(snapshot)
    return render_template("admin_active_members.html", **snapshot)


@app.route("/control-center/agent-earnings")
@limiter.limit("120 per hour", key_func=get_client_ip)
@admin_required
def admin_agent_earnings():
    today_in_nairobi = datetime.now(NAIROBI_TIMEZONE).date()
    current_week_start = today_in_nairobi - timedelta(days=today_in_nairobi.weekday())
    requested_week = request.args.get("week", "")
    try:
        requested_date = datetime.strptime(requested_week, "%Y-%m-%d").date()
        selected_week_start = requested_date - timedelta(days=requested_date.weekday())
    except ValueError:
        selected_week_start = current_week_start
    if selected_week_start > current_week_start:
        selected_week_start = current_week_start

    selected_week_end = selected_week_start + timedelta(days=7)
    start_local = datetime.combine(selected_week_start, datetime.min.time()).replace(
        tzinfo=NAIROBI_TIMEZONE
    )
    end_local = datetime.combine(selected_week_end, datetime.min.time()).replace(
        tzinfo=NAIROBI_TIMEZONE
    )
    start_utc = start_local.astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = end_local.astimezone(timezone.utc).replace(tzinfo=None)

    qualified_referral_ids = qualifying_agent_referrals_query().with_entities(
        Referral.id
    ).subquery()
    agent_rows = (
        db.session.query(
            User.id,
            User.full_name,
            User.email,
        )
        .join(Referral, Referral.referrer_user_id == User.id)
        .filter(Referral.id.in_(qualified_referral_ids))
        .distinct()
        .all()
    )
    earnings_by_agent = {
        row.id: {
            "user_id": row.id,
            "name": row.full_name,
            "email": row.email,
            "bonus_count": 0,
            "bonus_amount": 0,
            "deposit_count": 0,
            "wallet_spend": 0,
            "deposit_share": 0,
        }
        for row in agent_rows
    }

    bonus_rows = (
        db.session.query(
            Referral.referrer_user_id.label("agent_id"),
            db.func.count(ReferralReward.id).label("bonus_count"),
            db.func.coalesce(db.func.sum(ReferralReward.amount), 0).label("bonus_amount"),
        )
        .join(ReferralReward, ReferralReward.referral_id == Referral.id)
        .filter(
            Referral.id.in_(qualified_referral_ids),
            ReferralReward.recipient_role == "referrer",
            ReferralReward.created_at >= start_utc,
            ReferralReward.created_at < end_utc,
        )
        .group_by(Referral.referrer_user_id)
        .all()
    )
    for row in bonus_rows:
        agent = earnings_by_agent[row.agent_id]
        agent["bonus_count"] = int(row.bonus_count)
        agent["bonus_amount"] = int(row.bonus_amount)

    recharge_rows = (
        db.session.query(
            Referral.referrer_user_id.label("agent_id"),
            db.func.count(Payment.id).label("deposit_count"),
        )
        .join(Referral, Referral.referred_user_id == Payment.user_id)
        .filter(
            Referral.id.in_(qualified_referral_ids),
            Payment.payment_type == "wallet_deposit",
            Payment.status == "paid",
            db.func.coalesce(Payment.updated_at, Payment.created_at) >= start_utc,
            db.func.coalesce(Payment.updated_at, Payment.created_at) < end_utc,
        )
        .group_by(Referral.referrer_user_id)
        .all()
    )
    for row in recharge_rows:
        agent = earnings_by_agent[row.agent_id]
        agent["deposit_count"] = int(row.deposit_count)

    package_spend_rows = (
        db.session.query(
            Referral.referrer_user_id.label("agent_id"),
            db.func.coalesce(db.func.sum(PackagePurchase.amount), 0).label("spend"),
        )
        .join(Referral, Referral.referred_user_id == PackagePurchase.user_id)
        .filter(
            Referral.id.in_(qualified_referral_ids),
            PackagePurchase.created_at >= start_utc,
            PackagePurchase.created_at < end_utc,
        )
        .group_by(Referral.referrer_user_id)
        .all()
    )
    for row in package_spend_rows:
        earnings_by_agent[row.agent_id]["wallet_spend"] += int(row.spend)

    investment_spend_rows = (
        db.session.query(
            Referral.referrer_user_id.label("agent_id"),
            db.func.coalesce(db.func.sum(Investment.principal_amount), 0).label("spend"),
        )
        .join(Referral, Referral.referred_user_id == Investment.user_id)
        .filter(
            Referral.id.in_(qualified_referral_ids),
            Investment.created_at >= start_utc,
            Investment.created_at < end_utc,
        )
        .group_by(Referral.referrer_user_id)
        .all()
    )
    for row in investment_spend_rows:
        earnings_by_agent[row.agent_id]["wallet_spend"] += int(row.spend)

    for agent in earnings_by_agent.values():
        agent["deposit_share"] = (
            agent["wallet_spend"] * AGENT_DEPOSIT_SHARE_BPS
        ) // 10_000

    agent_earnings = sorted(
        earnings_by_agent.values(),
        key=lambda agent: (-(agent["bonus_amount"] + agent["deposit_share"]), agent["name"].lower()),
    )
    for agent in agent_earnings:
        agent["amount_earned"] = agent["bonus_amount"] + agent["deposit_share"]
    initial_bonus_total = sum(item["bonus_amount"] for item in agent_earnings)
    deposit_share_total = sum(item["deposit_share"] for item in agent_earnings)
    total_earned = initial_bonus_total + deposit_share_total
    reward_count = sum(item["bonus_count"] for item in agent_earnings)
    deposit_count = sum(item["deposit_count"] for item in agent_earnings)
    week_label = (
        f"{start_local.strftime('%d %b')} – "
        f"{(end_local - timedelta(days=1)).strftime('%d %b %Y')} EAT"
    )

    return render_template(
        "admin_agent_earnings.html",
        agent_earnings=agent_earnings,
        initial_bonus_total=initial_bonus_total,
        deposit_share_total=deposit_share_total,
        total_earned=total_earned,
        reward_count=reward_count,
        deposit_count=deposit_count,
        selected_week_start=selected_week_start.isoformat(),
        previous_week_start=(selected_week_start - timedelta(days=7)).isoformat(),
        next_week_start=(selected_week_start + timedelta(days=7)).isoformat(),
        has_next_week=selected_week_start < current_week_start,
        week_label=week_label,
    )


@app.route("/control-center/loans")
@limiter.limit("120 per hour", key_func=get_client_ip)
@admin_required
def admin_loans():
    selected_status = request.args.get("status", "all").lower()
    valid_statuses = {"all", "pending", "approved", "overdue", "declined", "revoked"}
    if selected_status not in valid_statuses:
        selected_status = "all"

    query = LoanRequest.query
    if selected_status == "overdue":
        query = query.filter(
            LoanRequest.status == "approved",
            LoanRequest.credit_awarded_at.isnot(None),
            LoanRequest.repayment_due_at.isnot(None),
            LoanRequest.repayment_due_at <= utc_now_naive(),
            LoanRequest.repaid_at.is_(None),
        )
    elif selected_status != "all":
        query = query.filter_by(status=selected_status)

    requests_for_review = query.order_by(
        (LoanRequest.status == "pending").desc(),
        LoanRequest.created_at.desc(),
    ).all()
    counts = {
        "all": LoanRequest.query.count(),
        "pending": LoanRequest.query.filter_by(status="pending").count(),
        "approved": LoanRequest.query.filter_by(status="approved").count(),
        "overdue": LoanRequest.query.filter(
            LoanRequest.status == "approved",
            LoanRequest.credit_awarded_at.isnot(None),
            LoanRequest.repayment_due_at.isnot(None),
            LoanRequest.repayment_due_at <= utc_now_naive(),
            LoanRequest.repaid_at.is_(None),
        ).count(),
        "declined": LoanRequest.query.filter_by(status="declined").count(),
        "revoked": LoanRequest.query.filter_by(status="revoked").count(),
    }
    return render_template(
        "admin_loans.html",
        loan_requests=requests_for_review,
        selected_status=selected_status,
        counts=counts,
        loan_now=utc_now_naive(),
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
    now = utc_now_naive()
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


@app.route("/control-center/deposits")
def legacy_admin_deposits_redirect():
    return redirect(url_for("admin_deposits", **request.args.to_dict()), code=301)


@app.route("/control-center/recharges")
@limiter.limit("120 per hour", key_func=get_client_ip)
@admin_required
def admin_deposits():
    expire_stale_pending_wallet_deposits()
    selected_status = request.args.get("status", "all").strip().lower()
    if selected_status not in {"all", "paid", "pending", "failed"}:
        selected_status = "all"

    selected_method = request.args.get("method", "all").strip().lower()
    if selected_method not in {"all", "mpesa", "paypal", "paystack"}:
        selected_method = "all"

    deposit_query = Payment.query.filter_by(payment_type="wallet_deposit")
    status_counts = {
        row.status: int(row.count)
        for row in (
            db.session.query(Payment.status, db.func.count(Payment.id).label("count"))
            .filter(Payment.payment_type == "wallet_deposit")
            .group_by(Payment.status)
            .all()
        )
    }
    counts = {
        "all": sum(status_counts.values()),
        "paid": status_counts.get("paid", 0),
        "pending": status_counts.get("pending", 0),
        "failed": status_counts.get("failed", 0),
    }
    paid_total = int(
        db.session.query(db.func.coalesce(db.func.sum(Payment.amount), 0))
        .filter_by(payment_type="wallet_deposit", status="paid")
        .scalar()
        or 0
    )

    if selected_status != "all":
        deposit_query = deposit_query.filter_by(status=selected_status)
    if selected_method != "all":
        deposit_query = deposit_query.filter_by(payment_method=selected_method)

    total_rows = deposit_query.count()
    per_page = 50
    page = max(1, request.args.get("page", 1, type=int) or 1)
    page_count = max(1, (total_rows + per_page - 1) // per_page)
    page = min(page, page_count)
    deposits = (
        db.session.query(Payment, User.email)
        .join(User, User.id == Payment.user_id)
        .filter(Payment.id.in_(
            deposit_query.with_entities(Payment.id)
            .order_by(Payment.created_at.desc(), Payment.id.desc())
            .offset((page - 1) * per_page)
            .limit(per_page)
        ))
        .order_by(Payment.created_at.desc(), Payment.id.desc())
        .all()
    )
    deposit_phones = {
        payment.id: (
            payment.phone
            if payment.payment_method == "mpesa" and payment.phone
            else "Not collected"
        )
        for payment, _email in deposits
    }

    return render_template(
        "admin_deposits.html",
        deposits=deposits,
        deposit_phones=deposit_phones,
        selected_status=selected_status,
        selected_method=selected_method,
        counts=counts,
        paid_total=paid_total,
        total_rows=total_rows,
        page=page,
        page_count=page_count,
        per_page=per_page,
        pending_timeout_ms=WALLET_DEPOSIT_PENDING_TIMEOUT_MINUTES * 60 * 1000,
    )


TASK_TYPES = {
    "sponsored_visit": "Sponsored visit",
    "survey": "Survey",
    "other": "Other task",
    "whatsapp_views": "WhatsApp status views",
}
TASK_AUDIENCES = {
    "all_members": "Everyone",
    "agents_only": "Only Agents",
}


def package_purchases_for_user(user_id):
    return PackagePurchase.query.filter_by(user_id=user_id).all()


def purchased_package_keys_for_user(user_id, purchases=None):
    purchases = purchases if purchases is not None else package_purchases_for_user(user_id)
    return {purchase.package_key for purchase in purchases}


def all_inclusive_purchase_for_user(user_id, purchases=None):
    purchases = purchases if purchases is not None else package_purchases_for_user(user_id)
    return next(
        (purchase for purchase in purchases if purchase.package_key == ALL_INCLUSIVE_PACKAGE_KEY),
        None,
    )


def user_has_package_access(user_id, package_key, purchased_keys=None):
    purchased_keys = purchased_keys if purchased_keys is not None else purchased_package_keys_for_user(user_id)
    return package_key in purchased_keys or ALL_INCLUSIVE_PACKAGE_KEY in purchased_keys


def whatsapp_package_submission_quota(user_id, package_key, now=None):
    package = WHATSAPP_EARN_PACKAGES.get(package_key)
    if not package:
        return {"allowed": False, "weekly_used": 0, "weekly_limit": 0, "daily_used": 0}

    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local_now = now.astimezone(NAIROBI_TIMEZONE)
    local_day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    local_week_start = local_day_start - timedelta(days=local_day_start.weekday())
    day_start_utc = local_day_start.astimezone(timezone.utc).replace(tzinfo=None)
    week_start_utc = local_week_start.astimezone(timezone.utc).replace(tzinfo=None)

    submission_query = (
        db.session.query(TaskSubmission)
        .join(TaskOffer, TaskOffer.id == TaskSubmission.task_id)
        .filter(
            TaskSubmission.user_id == user_id,
            TaskSubmission.status.in_(("pending", "approved")),
            TaskOffer.task_type == "whatsapp_views",
            TaskOffer.package_key == package_key,
        )
    )
    weekly_used = int(
        submission_query.filter(TaskSubmission.submitted_at >= week_start_utc).count()
    )
    daily_used = int(
        submission_query.filter(TaskSubmission.submitted_at >= day_start_utc).count()
    )
    daily_limit = package.get("posts_per_day")
    allowed = weekly_used < package["posts_per_week"] and (
        daily_limit is None or daily_used < daily_limit
    )
    return {
        "allowed": allowed,
        "weekly_used": weekly_used,
        "weekly_limit": package["posts_per_week"],
        "daily_used": daily_used,
        "daily_limit": daily_limit,
    }


@app.route("/control-center/tasks", methods=["GET", "POST"])
@limiter.limit("30 per hour", key_func=get_client_ip, methods=["POST"])
@admin_required
def admin_tasks():
    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)
        title = request.form.get("title", "").strip()
        task_type = request.form.get("task_type", "").strip()
        package_key = request.form.get("package_key", "").strip()
        description = request.form.get("description", "").strip()
        instructions = request.form.get("instructions", "").strip()
        destination_url = request.form.get("destination_url", "").strip()
        promo_image_url = request.form.get("promo_image_url", "").strip()
        target_country = request.form.get("target_country", "ALL").strip().upper()
        audience = request.form.get("audience", "all_members").strip()
        is_whatsapp_task = task_type == "whatsapp_views"
        task_package_catalog = WHATSAPP_EARN_PACKAGES if is_whatsapp_task else PACKAGE_OPTIONS
        package = task_package_catalog.get(package_key)
        reward_amount = WHATSAPP_VIEW_REWARD if is_whatsapp_task else (package["reward"] if package else 0)
        try:
            budget_amount = int(request.form.get("budget_amount", "0"))
        except (TypeError, ValueError):
            budget_amount = 0

        url_parts = urlsplit(destination_url) if destination_url else None
        url_is_valid = not destination_url or bool(
            url_parts
            and url_parts.scheme in {"http", "https"}
            and url_parts.netloc
            and not url_parts.username
            and not url_parts.password
        )
        image_parts = urlsplit(promo_image_url) if promo_image_url else None
        image_url_is_valid = not promo_image_url or bool(
            image_parts
            and image_parts.scheme == "https"
            and image_parts.netloc
            and not image_parts.username
            and not image_parts.password
        )
        if not 4 <= len(title) <= 120:
            flash("Task title must be 4 to 120 characters.", "danger")
        elif task_type not in TASK_TYPES:
            flash("Choose a valid task type.", "danger")
        elif audience not in TASK_AUDIENCES:
            flash("Choose whether this task is for everyone or approved agents only.", "danger")
        elif not package:
            flash(
                "Choose a WhatsApp package tier for this campaign."
                if is_whatsapp_task
                else "Choose a valid regular task pass bracket.",
                "danger",
            )
        elif target_country != "ALL" and target_country not in COUNTRY_NAME_BY_CODE:
            flash("Choose a valid task country.", "danger")
        elif not 20 <= len(description) <= 3000:
            flash("Task description must be 20 to 3,000 characters.", "danger")
        elif not 10 <= len(instructions) <= 3000:
            flash("Completion instructions must be 10 to 3,000 characters.", "danger")
        elif not 1 <= reward_amount <= 100000:
            flash("Set a reward between KES 1 and KES 100,000.", "danger")
        elif not reward_amount <= budget_amount <= 10000000:
            flash(
                "The task budget must cover at least one KES 100 view for WhatsApp tasks and cannot exceed KES 10,000,000."
                if is_whatsapp_task
                else "The task budget must cover at least one reward and cannot exceed KES 10,000,000.",
                "danger",
            )
        elif len(destination_url) > 500 or not url_is_valid:
            flash("Use a valid HTTP or HTTPS task link, up to 500 characters.", "danger")
        elif len(promo_image_url) > 500 or not image_url_is_valid:
            flash("Use a valid HTTPS image URL, up to 500 characters.", "danger")
        elif is_whatsapp_task and not destination_url:
            flash("WhatsApp status tasks need a public company profile or website link.", "danger")
        elif is_whatsapp_task and not promo_image_url:
            flash("WhatsApp status tasks need a public HTTPS image URL for members to post.", "danger")
        else:
            offer = TaskOffer(
                title=title,
                task_type=task_type,
                description=description,
                instructions=instructions,
                destination_url=destination_url or None,
                promo_image_url=promo_image_url or None,
                package_key=package_key,
                target_country=target_country,
                audience=audience,
                reward_amount=reward_amount,
                budget_amount=budget_amount,
                status="active",
                created_by=current_user.id,
            )
            db.session.add(offer)
            db.session.commit()
            app.logger.info(
                "task_offer_created task_id=%s admin_user_id=%s package=%s target_country=%s audience=%s reward=%s type=%s",
                offer.id,
                current_user.id,
                package_key,
                target_country,
                audience,
                reward_amount,
                task_type,
            )
            flash(
                (
                    f"WhatsApp views task published for {package['name']} ({TASK_AUDIENCES[audience]}; {'all countries' if target_country == 'ALL' else COUNTRY_NAME_BY_CODE[target_country]}). Each verified view pays KES {WHATSAPP_VIEW_REWARD:,}, within the funded budget."
                    if is_whatsapp_task
                    else f"Task published for {package['name']} ({TASK_AUDIENCES[audience]}; {'all countries' if target_country == 'ALL' else COUNTRY_NAME_BY_CODE[target_country]}). Each approved task pays KES {reward_amount:,}; a member can receive at most one regular task reward per Nairobi day."
                ),
                "success",
            )
            return redirect(url_for("admin_tasks"))

    selected_status = request.args.get("status", "pending").lower()
    valid_statuses = {"all", "pending", "approved", "declined"}
    if selected_status not in valid_statuses:
        selected_status = "pending"
    submission_query = TaskSubmission.query
    if selected_status != "all":
        submission_query = submission_query.filter_by(status=selected_status)
    submissions = submission_query.order_by(
        (TaskSubmission.status == "pending").desc(),
        TaskSubmission.submitted_at.asc(),
    ).limit(200).all()
    tasks = TaskOffer.query.order_by(TaskOffer.created_at.desc()).all()
    counts = {
        status: TaskSubmission.query.filter_by(status=status).count()
        for status in ("pending", "approved", "declined")
    }
    counts["all"] = TaskSubmission.query.count()
    task_capacities = {task.id: task_offer_capacity(task) for task in tasks}
    task_offer_now = utc_now_naive()
    task_package_catalog = {**PACKAGE_OPTIONS, **WHATSAPP_EARN_PACKAGES}
    return render_template(
        "admin_tasks.html",
        tasks=tasks,
        submissions=submissions,
        selected_status=selected_status,
        counts=counts,
        task_types=TASK_TYPES,
        task_audiences=TASK_AUDIENCES,
        whatsapp_view_reward=WHATSAPP_VIEW_REWARD,
        packages=PACKAGE_OPTIONS,
        whatsapp_packages=WHATSAPP_EARN_PACKAGES,
        task_package_catalog=task_package_catalog,
        countries=COUNTRIES,
        task_capacities=task_capacities,
        task_offer_reward_amounts={
            task.id: task_offer_reward_amount(task) for task in tasks
        },
        minimum_wallet_deposit=MINIMUM_WALLET_DEPOSIT,
        task_withdrawal_wallet_activation_target=TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET,
        task_offer_deadlines={task.id: task_offer_deadline(task) for task in tasks},
        task_offer_availability={
            task.id: task_offer_is_available(task, task_offer_now)
            for task in tasks
        },
    )


@app.route("/control-center/tasks/<int:task_id>/status", methods=["POST"])
@limiter.limit("30 per minute", key_func=get_client_ip)
@admin_required
def update_task_offer_status(task_id):
    if not valid_csrf_request():
        abort(400)
    offer = db.session.get(TaskOffer, task_id)
    if not offer:
        abort(404)
    decision = request.form.get("status", "")
    if decision not in {"active", "paused"}:
        flash("Choose a valid task status.", "danger")
    else:
        was_inactive = offer.status != "active"
        offer.status = decision
        if decision == "active" and was_inactive:
            offer.created_at = utc_now_naive()
        offer.updated_at = utc_now_naive()
        db.session.commit()
        flash(f"{offer.title} is now {decision}.", "success")
    return redirect(url_for("admin_tasks"))


@app.route("/control-center/tasks/submissions/<int:submission_id>/review", methods=["POST"])
@limiter.limit("60 per hour", key_func=get_client_ip)
@admin_required
def review_task_submission(submission_id):
    if not valid_csrf_request():
        abort(400)
    submission_lookup = db.session.get(TaskSubmission, submission_id)
    if not submission_lookup:
        abort(404)
    locked_user = User.query.filter_by(id=submission_lookup.user_id).with_for_update().first()
    if not locked_user:
        abort(404)
    submission = db.session.get(TaskSubmission, submission_id, with_for_update=True)
    if not submission:
        abort(404)
    offer = TaskOffer.query.filter_by(id=submission.task_id).with_for_update().first()
    if not offer:
        abort(404)
    decision = request.form.get("decision", "").strip()
    review_note = request.form.get("review_note", "").strip()
    verified_view_count = None
    if offer.task_type == "whatsapp_views" and decision == "approved":
        try:
            verified_view_count = int(request.form.get("verified_view_count", "0"))
        except (TypeError, ValueError):
            verified_view_count = 0
    if submission.status != "pending":
        flash("This task submission has already been reviewed.", "warning")
    elif decision not in {"approved", "declined"}:
        flash("Choose approve or decline for this submission.", "danger")
    elif decision == "declined" and not 10 <= len(review_note) <= 500:
        flash("Add a decline reason between 10 and 500 characters.", "danger")
    elif len(review_note) > 500:
        flash("Review notes must be 500 characters or fewer.", "danger")
    elif (
        offer.task_type == "whatsapp_views"
        and decision == "approved"
        and (
            not submission.claimed_view_count
            or submission.claimed_view_count < 1
            or submission.reward_amount != submission.claimed_view_count * WHATSAPP_VIEW_REWARD
            or verified_view_count < 1
            or verified_view_count > submission.claimed_view_count
        )
    ):
        flash(
            f"Enter a verified view count from 1 to the member's claimed count ({submission.claimed_view_count or 0}).",
            "danger",
        )
    elif (
        offer.task_type != "whatsapp_views"
        and decision == "approved"
        and regular_task_submission_for_eat_day(
            submission.user_id,
            now=submission.submitted_at,
            exclude_submission_id=submission.id,
            statuses=("approved",),
        )
    ):
        flash(
            "Another regular task reward has already been approved for this member on the submission's Nairobi day. Decline this duplicate-day submission or review it against the daily limit.",
            "warning",
        )
    elif (
        offer.task_type != "whatsapp_views"
        and decision == "approved"
        and regular_task_reward_credited_for_eat_day(
            submission.user_id,
            now=utc_now_naive(),
            exclude_submission_id=submission.id,
        )
    ):
        flash(
            "This member already received a regular task reward today. Only one regular task reward can be credited per Nairobi day; review this submission on a later day or decline it.",
            "warning",
        )
    elif not locked_user.is_active:
        flash("This member account is closed. The task cannot be reviewed or credited.", "warning")
    else:
        if offer.task_type == "whatsapp_views" and decision == "approved":
            submission.verified_view_count = verified_view_count
            submission.reward_amount = verified_view_count * WHATSAPP_VIEW_REWARD
        elif offer.task_type != "whatsapp_views" and decision == "approved":
            submission.reward_amount = task_offer_reward_amount(offer)
        submission.status = decision
        submission.review_note = review_note or None
        submission.reviewed_by = current_user.id
        submission.reviewed_at = utc_now_naive()
        if decision == "approved":
            submission.reward_credited_at = submission.reviewed_at
        db.session.commit()
        app.logger.info(
            "task_submission_reviewed submission_id=%s task_id=%s user_id=%s admin_user_id=%s decision=%s amount=%s",
            submission.id,
            submission.task_id,
            submission.user_id,
            current_user.id,
            decision,
            submission.reward_amount if decision == "approved" else 0,
        )
        if decision == "approved" and offer.task_type == "whatsapp_views":
            flash(
                f"{verified_view_count:,} WhatsApp status views approved at KES {WHATSAPP_VIEW_REWARD:,} each; KES {submission.reward_amount:,} credited to {locked_user.full_name}'s wallet.",
                "success",
            )
        elif decision == "approved":
            flash(
                f"Submission approved and KES {submission.reward_amount:,} credited to {locked_user.full_name}'s wallet.",
                "success",
            )
        else:
            flash("Submission declined and the reason was sent to the member.", "info")
    return redirect(url_for("admin_tasks"))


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
        now = utc_now_naive()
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
        agent_program_fee=AGENT_PROGRAM_FEE,
    )


@app.route("/control-center/agents/<int:application_id>/review", methods=["POST"])
@limiter.limit("30 per minute", key_func=get_client_ip)
@admin_required
def review_agent_application(application_id):
    if not valid_csrf_request():
        abort(400)

    application_lookup = AgentApplication.query.get_or_404(application_id)
    application_user = User.query.filter_by(id=application_lookup.user_id).with_for_update().first()
    application = AgentApplication.query.filter_by(id=application_id).with_for_update().first_or_404()
    decision = request.form.get("decision", "").strip().lower()
    admin_note = request.form.get("admin_note", "").strip()
    selected_status = request.args.get("status", "all")

    if not application_user or not application_user.is_active:
        flash("This member account is closed, so its agent access cannot be changed.", "warning")
    elif decision not in {"approved", "declined", "revoked"}:
        flash("Choose approve, decline, or revoke to record a decision.", "danger")
    elif decision == "approved" and not (application.fee_paid_at or application.fee_waived_at):
        flash(f"The {format_user_money(AGENT_PROGRAM_FEE)} agent program fee must be paid or explicitly waived before approval.", "danger")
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
        application.reviewed_at = utc_now_naive()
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


@app.route("/control-center/agents/<int:application_id>/waive-fee", methods=["POST"])
@limiter.limit("20 per hour", key_func=get_client_ip)
@admin_required
def waive_agent_application_fee(application_id):
    if not valid_csrf_request():
        abort(400)

    application_lookup = AgentApplication.query.get_or_404(application_id)
    application_user = User.query.filter_by(id=application_lookup.user_id).with_for_update().first()
    application = AgentApplication.query.filter_by(id=application_id).with_for_update().first_or_404()
    waiver_note = request.form.get("fee_waiver_note", "").strip()
    selected_status = request.args.get("status", "all")
    if selected_status not in {"all", "awaiting_payment", "pending", "approved", "declined", "revoked", "appeals"}:
        selected_status = "all"

    if not application_user or not application_user.is_active:
        flash("This member account is closed, so its agent fee cannot be changed.", "warning")
    elif application.status != "awaiting_payment":
        flash("Only applications awaiting payment can receive a fee waiver.", "warning")
    elif application.fee_paid_at or application.fee_waived_at:
        flash("This application already has a paid or waived program fee.", "warning")
    elif len(waiver_note) < 3 or len(waiver_note) > 500:
        flash("Add a fee-waiver reason between 3 and 500 characters.", "danger")
    elif Payment.query.filter_by(
        user_id=application.user_id,
        payment_type="agent_program_fee",
        status="pending",
    ).first():
        flash("This applicant has an M-PESA fee payment awaiting confirmation. Resolve it before waiving the fee.", "warning")
    else:
        application.fee_waived_at = utc_now_naive()
        application.fee_waived_by = current_user.id
        application.fee_waiver_note = waiver_note
        application.status = "pending"
        application.admin_note = None
        db.session.commit()
        app.logger.info(
            "agent_application_fee_waived application_id=%s admin_id=%s",
            application.id,
            current_user.id,
        )
        flash("Agent program fee waived. Review the application and approve it to grant Agent access.", "success")

    return redirect(url_for("admin_agent_applications", status=selected_status))


@app.route("/control-center/agents/appeals/<int:appeal_id>/review", methods=["POST"])
@limiter.limit("30 per minute", key_func=get_client_ip)
@admin_required
def review_agent_appeal(appeal_id):
    if not valid_csrf_request():
        abort(400)

    appeal_lookup = AgentAppeal.query.get_or_404(appeal_id)
    appeal_user_id = appeal_lookup.application.user_id
    appeal_user = User.query.filter_by(id=appeal_user_id).with_for_update().first()
    appeal = AgentAppeal.query.filter_by(id=appeal_id).with_for_update().first_or_404()
    decision = request.form.get("decision", "").strip().lower()
    review_note = request.form.get("review_note", "").strip()

    if not appeal_user or not appeal_user.is_active:
        flash("This member account is closed, so its appeal cannot change account access.", "warning")
    elif decision not in {"approved", "declined"}:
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
        appeal.reviewed_at = utc_now_naive()
        if decision == "approved":
            appeal.application.status = "approved"
            appeal.application.reviewed_by = current_user.id
            appeal.application.reviewed_at = utc_now_naive()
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
    # Lock the member before the request, matching the lock order used when
    # members submit loan requests and preventing approval against stale funds.
    loan_user = User.query.filter_by(id=loan_request.user_id).with_for_update().first()
    loan_request = LoanRequest.query.filter_by(id=loan_id).with_for_update().first_or_404()
    decision = request.form.get("decision", "").strip().lower()
    admin_note = request.form.get("admin_note", "").strip()
    current_loan_limit = 0
    current_qualifying_deposits = 0
    if decision in {"approved", "credit"} and loan_user is not None:
        current_wallet = wallet_summary_for_user(loan_user.id)
        current_qualifying_deposits = qualifying_loan_balance_for_wallet(current_wallet)
        current_loan_limit = maximum_loan_for_deposit_balance(current_qualifying_deposits)

    if decision not in {"approved", "declined", "revoked", "credit"}:
        flash("Choose approve, decline, revoke, or issue a credit to record a decision.", "danger")
    elif decision in {"approved", "declined"} and loan_request.status != "pending":
        flash("Only pending loan requests can be approved or declined.", "warning")
    elif decision == "revoked" and loan_request.status not in {"pending", "approved"}:
        flash("Only pending or approved loan requests can be revoked.", "warning")
    elif decision == "revoked" and not admin_note:
        flash("Enter a reason before revoking this loan request.", "danger")
    elif decision == "revoked" and loan_request.repaid_at is not None:
        flash("A repaid loan cannot be revoked or have its credit removed.", "warning")
    elif decision == "credit" and (loan_request.status != "approved" or loan_request.credit_awarded_at is not None):
        flash("Only approved loan requests without an account credit can be credited.", "warning")
    elif decision in {"approved", "credit"} and loan_user is None:
        flash("The member account for this loan request is unavailable.", "warning")
    elif decision in {"approved", "credit"} and loan_request.amount > current_loan_limit:
        db.session.rollback()
        flash(
                f"This request exceeds the member's current wallet-recharge band. Their qualifying "
            f"wallet-recharge balance is {format_user_money(current_qualifying_deposits)}, which supports "
            f"a maximum loan request of {format_loan_limit(current_loan_limit)}. "
            "The member must qualify for a higher band before this request can be approved or credited.",
            "warning",
        )
    elif len(admin_note) > 500:
        flash("The review note must be 500 characters or fewer.", "danger")
    else:
        previous_status = loan_request.status
        was_credited = loan_request.credit_awarded_at is not None
        if decision in {"approved", "declined", "revoked"}:
            loan_request.status = decision
        if decision in {"approved", "credit"}:
            credit_time = utc_now_naive()
            if not was_credited:
                loan_request.credit_awarded_at = credit_time
                if loan_request.loan_term_months:
                    loan_request.repayment_due_at = add_calendar_months(
                        credit_time,
                        loan_request.loan_term_months,
                    )
        loan_request.admin_note = admin_note or None
        loan_request.reviewed_by = current_user.id
        loan_request.reviewed_at = utc_now_naive()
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


@app.route("/control-center/loans/<int:loan_id>/repayment", methods=["POST"])
@limiter.limit("30 per minute", key_func=get_client_ip)
@admin_required
def record_loan_repayment(loan_id):
    if not valid_csrf_request():
        abort(400)

    loan_request = LoanRequest.query.filter_by(id=loan_id).with_for_update().first_or_404()
    repayment_note = request.form.get("repayment_note", "").strip()
    selected_status = request.args.get("status", "all")
    if loan_request.status != "approved" or loan_request.credit_awarded_at is None:
        flash("Only approved and credited loans can be marked as repaid.", "warning")
    elif loan_request.repaid_at is not None:
        flash("Repayment has already been recorded for this loan.", "warning")
    elif not repayment_note or len(repayment_note) > 500:
        flash("Enter the repayment receipt or a short note confirming how it was received.", "danger")
    else:
        loan_request.repaid_at = utc_now_naive()
        loan_request.repayment_note = repayment_note
        db.session.commit()
        app.logger.info(
            "loan_repayment_recorded loan_id=%s reviewer_id=%s member_id=%s",
            loan_request.id,
            current_user.id,
            loan_request.user_id,
        )
        flash(f"Repayment recorded for loan #{loan_request.id}.", "success")

    return redirect(url_for("admin_loans", status=selected_status))

@app.route("/support")
@login_required
def support():
    is_kenyan = current_user.country_code == "KE"
    return render_template(
        "support.html",
        support_chat_menu=SUPPORT_CHAT_MENU,
        support_guided_responses=support_guided_responses_for_country(current_user.country_code),
        support_ai_enabled=bool(env_first("GEMINI_API_KEY")),
        support_is_kenyan=is_kenyan,
        task_withdrawal_wallet_activation_target=TASK_WITHDRAWAL_WALLET_ACTIVATION_TARGET,
        whatsapp_view_reward=WHATSAPP_VIEW_REWARD,
        packages=PACKAGE_OPTIONS,
    )


@app.route("/chatbot")
@login_required
def chatbot():
    return redirect(url_for("support"))

@app.route("/ask", methods=["POST"])
@login_required
@limiter.limit("5 per minute", key_func=authenticated_user_rate_key, methods=["POST"])
@limiter.limit("60 per hour", key_func=get_client_ip, methods=["POST"])
def ask():
    if not valid_csrf_request():
        return jsonify({"error": "Your session security token expired. Refresh this page and try again."}), 400

    data = request.get_json(silent=True)
    user_message = data.get("message") if isinstance(data, dict) else None
    if not isinstance(user_message, str):
        return jsonify({"error": "Send a text message."}), 400
    user_message = user_message.strip()

    if not user_message:
        return jsonify({"error": "No message provided"}), 400
    if len(user_message) > 4000:
        return jsonify({"error": "Message must be 4,000 characters or fewer."}), 413
    topic = data.get("topic") if isinstance(data.get("topic"), str) else None
    if topic not in SUPPORT_CHAT_MENU_BY_KEY:
        topic = None

    if support_message_contains_private_data(user_message):
        bot_response = SUPPORT_GUIDED_RESPONSES["sensitive"]
        provider = "guided"
        action = {"label": "Open Contact details", "href": url_for("contact")}
        quick_replies = support_follow_up_replies("contact")
    else:
        bot_response = gemini_support_reply(user_message, topic=topic)
        provider = "gemini" if bot_response else "guided"
        if not bot_response:
            bot_response = get_offline_chat_response(user_message, topic=topic)
        response_topic = topic or infer_support_topic(user_message)
        action = None
        action_config = SUPPORT_TOPIC_ACTIONS.get(response_topic)
        if action_config:
            endpoint, label = action_config
            action = {"label": label, "href": url_for(endpoint)}
        quick_replies = support_follow_up_replies(response_topic)

    return jsonify({
        "response": bot_response,
        "provider": provider,
        "action": action,
        "quick_replies": quick_replies,
    })



def account_password_change_rate_key():
    user_id = current_user.get_id() if current_user.is_authenticated else "anonymous"
    return f"password-change:{user_id}:{get_client_ip()}"


def account_closure_block_reason(user):
    pending_withdrawal = (
        WithdrawalRequest.query.filter(
            WithdrawalRequest.user_id == user.id,
            WithdrawalRequest.status.in_(("pending", "processing")),
        )
        .with_for_update()
        .first()
    )
    if pending_withdrawal:
        return "A withdrawal is still being processed. Contact support after it is resolved."

    open_loan = (
        LoanRequest.query.filter(
            LoanRequest.user_id == user.id,
            LoanRequest.status.in_(("pending", "approved")),
        )
        .with_for_update()
        .first()
    )
    if open_loan:
        return "A loan request or approved loan is still open. Contact support to resolve it before closing your account."

    open_agent_application = AgentApplication.query.filter(
        AgentApplication.user_id == user.id,
        AgentApplication.status.in_(("awaiting_payment", "pending")),
    ).with_for_update().first()
    if open_agent_application:
        return "Your agent application is still being processed. Contact support before closing your account."

    pending_task = TaskSubmission.query.filter_by(
        user_id=user.id,
        status="pending",
    ).with_for_update().first()
    if pending_task:
        return "A task submission is still awaiting review. Wait for the review or contact support before closing your account."

    return None


@app.route("/account-settings/close", methods=["POST"])
@login_required
@limiter.limit("3 per hour", key_func=account_password_change_rate_key, methods=["POST"])
@limiter.limit("10 per hour", key_func=get_client_ip, methods=["POST"])
def close_account():
    if not valid_csrf_request():
        abort(400)
    expire_stale_pending_wallet_deposits()

    current_password = request.form.get("current_password", "")
    confirmation = request.form.get("confirmation", "").strip()
    if not current_password or not bcrypt.check_password_hash(current_user.password_hash, current_password):
        log_security_event("account_closure_failed", current_user.email, "invalid_password")
        flash("Your password was not accepted. Your account is still open.", "danger")
        return redirect(url_for("account_settings"))
    if confirmation != "DELETE":
        flash('Type DELETE exactly to confirm account closure.', "danger")
        return redirect(url_for("account_settings"))

    user_id = current_user.id
    locked_user = User.query.filter_by(id=user_id).with_for_update().first()
    if not locked_user or not locked_user.is_active:
        logout_user()
        session.clear()
        session["_remember"] = "clear"
        return redirect(url_for("form2", next="login"))

    # Payment callbacks lock the payment before touching referral rows. Lock
    # outstanding payments here so deletion waits for any callback already in
    # progress. Pending provider checkouts remain in the de-identified ledger
    # and may still be reconciled by a later verified callback.
    Payment.query.filter_by(user_id=user_id, status="pending").with_for_update().all()

    # Close pending referral opportunities under row locks before the final
    # closure checks. A simultaneous referred-member deposit either finishes
    # first and remains in the de-identified ledger, or sees a closed referral.
    Referral.query.filter(
        db.or_(
            Referral.referrer_user_id == user_id,
            db.and_(Referral.referred_user_id == user_id, Referral.status != "rewarded"),
        )
    ).update({Referral.status: "closed"}, synchronize_session=False)

    blocker = account_closure_block_reason(locked_user)
    if blocker:
        db.session.rollback()
        flash(blocker, "warning")
        return redirect(url_for("account_settings"))

    closed_at = utc_now_naive()
    try:
        # Preserve financial ledgers and their internal account links, while
        # removing profile data and credentials that directly identify the user.
        Payment.query.filter_by(user_id=user_id).filter(
            db.or_(Payment.status != "pending", Payment.payment_method != "mpesa")
        ).update({
            Payment.phone: "",
            Payment.response_description: None,
            Payment.result_description: None,
            Payment.raw_request: None,
            Payment.raw_callback: None,
        }, synchronize_session=False)
        # Safaricom's verified STK callback validates the phone and amount.
        # Retain only the phone for a still-pending M-PESA attempt until that
        # callback arrives; the callback scrubs it as soon as the attempt is
        # settled. All other identity fields are removed below.
        Payment.query.filter_by(
            user_id=user_id,
            status="pending",
            payment_method="mpesa",
        ).update({
            Payment.response_description: None,
            Payment.result_description: None,
            Payment.raw_request: None,
            Payment.raw_callback: None,
        }, synchronize_session=False)
        WithdrawalRequest.query.filter_by(user_id=user_id).update({
            WithdrawalRequest.phone: "",
            WithdrawalRequest.payout_details: "",
            WithdrawalRequest.admin_note: None,
        }, synchronize_session=False)
        LoanRequest.query.filter_by(user_id=user_id).update({
            LoanRequest.phone: "",
            LoanRequest.purpose: "closed",
            LoanRequest.admin_note: None,
        }, synchronize_session=False)
        TaskSubmission.query.filter_by(user_id=user_id).update({
            TaskSubmission.proof: "[removed on account closure]",
            TaskSubmission.review_note: None,
        }, synchronize_session=False)

        application_ids = [row.id for row in AgentApplication.query.filter_by(user_id=user_id).all()]
        if application_ids:
            AgentAppeal.query.filter(
                AgentAppeal.application_id.in_(application_ids)
            ).delete(synchronize_session=False)
            AgentApplication.query.filter(
                AgentApplication.id.in_(application_ids)
            ).update({
                AgentApplication.phone: "",
                AgentApplication.whatsapp_phone: None,
                AgentApplication.whatsapp_contact_consent_at: None,
                AgentApplication.location: "",
                AgentApplication.admin_note: None,
                AgentApplication.fee_waiver_note: None,
            }, synchronize_session=False)

        # Remove API credentials, authentication links, and private user content.
        api_key_ids = [key_id for (key_id,) in db.session.query(APIKey.id).filter_by(user_id=user_id).all()]
        if api_key_ids:
            Referral.query.filter(Referral.referral_code_id.in_(api_key_ids)).update(
                {Referral.referral_code_id: None}, synchronize_session=False
            )
        EmailVerification.query.filter_by(user_id=user_id).delete(synchronize_session=False)
        ActiveSession.query.filter_by(user_id=user_id).delete(synchronize_session=False)
        UserRole.query.filter_by(user_id=user_id).delete(synchronize_session=False)
        AdminMFA.query.filter_by(user_id=user_id).delete(synchronize_session=False)
        OAuthIdentity.query.filter_by(user_id=user_id).delete(synchronize_session=False)
        APIKey.query.filter_by(user_id=user_id).delete(synchronize_session=False)
        AnalysisHistory.query.filter_by(user_id=user_id).delete(synchronize_session=False)

        # Drop this account's identity from staff/reviewer attribution columns.
        WithdrawalRequest.query.filter_by(reviewed_by=user_id).update(
            {WithdrawalRequest.reviewed_by: None}, synchronize_session=False
        )
        LoanRequest.query.filter_by(reviewed_by=user_id).update(
            {LoanRequest.reviewed_by: None}, synchronize_session=False
        )
        AgentApplication.query.filter(
            db.or_(AgentApplication.reviewed_by == user_id, AgentApplication.fee_waived_by == user_id)
        ).update({
            AgentApplication.reviewed_by: None,
            AgentApplication.fee_waived_by: None,
        }, synchronize_session=False)
        AgentAppeal.query.filter_by(reviewed_by=user_id).update(
            {AgentAppeal.reviewed_by: None}, synchronize_session=False
        )
        TaskSubmission.query.filter_by(reviewed_by=user_id).update(
            {TaskSubmission.reviewed_by: None}, synchronize_session=False
        )
        TaskOffer.query.filter_by(created_by=user_id).update(
            {TaskOffer.created_by: None}, synchronize_session=False
        )

        locked_user.full_name = f"Closed member {user_id}"
        locked_user.email = f"closed-{user_id}@deleted.invalid"
        locked_user.password_hash = social_password_hash()
        locked_user.phone_number = None
        locked_user.country_code = None
        locked_user.reset_token = None
        locked_user.deleted_at = closed_at
        db.session.commit()
    except Exception:
        db.session.rollback()
        app.logger.exception("account_closure_failed user_id=%s", user_id)
        flash("We could not close your account right now. Please try again or contact support.", "danger")
        return redirect(url_for("account_settings"))

    logout_user()
    session.clear()
    session["_remember"] = "clear"
    app.logger.info("account_closed user_id=%s", user_id)
    flash(
        "Your account has been closed. Financial and transaction records may be retained in de-identified form where needed for accounting, disputes, outstanding obligations, or legal requirements.",
        "success",
    )
    return redirect(url_for("form2", next="login"))


@app.route("/account-settings", methods=["GET", "POST"])
@login_required
@limiter.limit("5 per hour", key_func=account_password_change_rate_key, methods=["POST"])
@limiter.limit("20 per hour", key_func=get_client_ip, methods=["POST"])
def account_settings():
    expire_stale_pending_wallet_deposits()
    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)

        action = request.form.get("action", "password").strip().lower()
        if action != "password":
            flash("Only password changes are available in account settings.", "danger")
            return redirect(url_for("account_settings"))

        current_password = request.form.get("current_password", "").strip()
        new_password = request.form.get("new_password", "").strip()

        if not current_password or not new_password:
            flash("Enter your current password and a new password.", "danger")
        elif not bcrypt.check_password_hash(current_user.password_hash, current_password):
            log_security_event("password_change_failed", current_user.email, "incorrect_current_password")
            flash("Your current password is incorrect.", "danger")
        elif bcrypt.check_password_hash(current_user.password_hash, new_password):
            flash("Choose a new password that is different from your current password.", "warning")
        elif password_policy_error(new_password):
            flash(password_policy_error(new_password), "danger")
        else:
            current_user.password_hash = bcrypt.generate_password_hash(new_password).decode("utf-8")
            db.session.commit()
            app.logger.info("security_event=password_changed user_id=%s", current_user.id)
            flash("Your password has been updated.", "success")

        return redirect(url_for("account_settings"))

    return render_template("account_settings.html")


@app.route("/country-selection", methods=["GET", "POST"])
@login_required
def country_selection():
    if current_user.country_code:
        return redirect(url_for("dashboard"))

    detected_country = (
        detected_country_code()
        if app.config.get("COUNTRY_LOCATION_ENFORCEMENT") else None
    )
    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)
        country_code = request.form.get("country_code", "").strip().upper()
        if country_code not in COUNTRY_NAME_BY_CODE:
            flash("Choose a valid country to continue.", "danger")
        else:
            detected_country, country_error = validate_country_location(country_code)
            if country_error:
                reason = (
                    f"selected={country_code},detected={detected_country}"
                    if detected_country else "location_unavailable"
                )
                log_security_event("country_selection_check_failed", reason=reason)
                flash(country_error, "danger")
            else:
                current_user.country_code = country_code
                db.session.commit()
                flash(
                    f"Country saved. Your display currency is {current_currency_code()}.",
                    "success",
                )
                return redirect(url_for("dashboard"))
    return render_template(
        "country_selection.html",
        country_location_enforcement=app.config.get("COUNTRY_LOCATION_ENFORCEMENT"),
        detected_country_code=detected_country,
        detected_country_name=COUNTRY_NAME_BY_CODE.get(detected_country, "") if detected_country else "",
    )



# ----------------- LOGOUT -----------------
@app.route("/logout", methods=["POST"])
@login_required
@limiter.limit("20 per hour", key_func=get_client_ip, methods=["POST"])
def logout():
    if not valid_csrf_request():
        abort(400)
    remove_current_presence_session()
    logout_user()
    session.pop("control_center_user_id", None)
    session.pop("control_center_authenticated_at", None)
    session.pop("admin_mfa_setup_user_id", None)
    session.pop("admin_mfa_setup_started_at", None)
    session.pop("passport_invite_token", None)
    # Flash messages are page-local. Do not carry notices from the previous
    # authenticated session into the next sign-in screen.
    session.pop("_flashes", None)
    return redirect(url_for("form2"))

# ----------------- EMAIL CONFIRMATION -----------------
@app.route("/confirm-email/<token>", methods=["GET", "POST"])
@limiter.limit("5 per hour", key_func=email_verification_rate_key, methods=["POST"])
@limiter.limit("20 per hour", key_func=get_client_ip, methods=["POST"])
def confirm_email(token):
    if request.method == "POST":
        if not valid_csrf_request():
            abort(400)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        verification = EmailVerification.query.filter_by(token_hash=token_hash).first()
        now = utc_now_naive()
        if (
            not verification
            or verification.verified_at is not None
            or verification.expires_at <= now
        ):
            flash(
                "That confirmation link is invalid or expired. Sign in and request a fresh email confirmation link.",
                "warning",
            )
            return redirect(url_for("form2", next="login"))

        verification.verified_at = now
        verification.token_hash = None
        db.session.commit()
        flash("Email confirmed. You can now sign in.", "success")
        return redirect(url_for("form2", next="login"))

    response = make_response(render_template("email_confirmation.html"))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


# ----------------- RESET PASSWORD -----------------
@app.route("/reset/<token>", methods=["GET", "POST"])
@limiter.limit("5 per hour", key_func=password_reset_rate_key, methods=["POST"])
@limiter.limit("20 per hour", key_func=get_client_ip, methods=["POST"])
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
        if not valid_csrf_request():
            abort(400)
        password = request.form.get("password", "").strip()
        confirm_password = request.form.get("confirmPassword", "").strip()

        if not password or not confirm_password:
            flash("Both password fields are required.", "danger")
            return redirect(url_for("reset", token=token))

        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return redirect(url_for("reset", token=token))

        password_error = password_policy_error(password)
        if password_error:
            flash(password_error, "danger")
            return redirect(url_for("reset", token=token))

        hashed = bcrypt.generate_password_hash(password).decode("utf-8")

        user.password_hash = hashed
        user.reset_token = None
        mark_email_verified(user)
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


def upgrade_local_sqlite_loan_repayment_columns():
    if is_production or db.engine.dialect.name != "sqlite":
        return

    inspector = sqlalchemy_inspect(db.engine)
    if not inspector.has_table("loan_requests"):
        return

    columns = {column["name"] for column in inspector.get_columns("loan_requests")}
    definitions = {
        "loan_term_months": "INTEGER",
        "terms_accepted_at": "DATETIME",
        "repayment_due_at": "DATETIME",
        "repaid_at": "DATETIME",
        "repayment_note": "VARCHAR(500)",
    }
    with db.engine.begin() as connection:
        for column_name, sql_type in definitions.items():
            if column_name not in columns:
                connection.execute(sqlalchemy_text(
                    f"ALTER TABLE loan_requests ADD COLUMN {column_name} {sql_type}"
                ))
        connection.execute(sqlalchemy_text(
            "CREATE INDEX IF NOT EXISTS idx_loan_requests_repayment_due "
            "ON loan_requests (status, repayment_due_at, repaid_at)"
        ))
    app.logger.info("Applied local SQLite loan-repayment schema update")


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


def upgrade_local_sqlite_agent_fee_waiver_columns():
    if is_production or db.engine.dialect.name != "sqlite":
        return

    inspector = sqlalchemy_inspect(db.engine)
    if not inspector.has_table("agent_applications"):
        return

    columns = {column["name"] for column in inspector.get_columns("agent_applications")}
    with db.engine.begin() as connection:
        if "fee_waived_at" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE agent_applications ADD COLUMN fee_waived_at DATETIME"
            ))
        if "fee_waived_by" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE agent_applications ADD COLUMN fee_waived_by INTEGER"
            ))
        if "fee_waiver_note" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE agent_applications ADD COLUMN fee_waiver_note VARCHAR(500)"
            ))
    app.logger.info("Applied local SQLite agent fee-waiver schema update")


def upgrade_local_sqlite_agent_whatsapp_columns():
    if is_production or db.engine.dialect.name != "sqlite":
        return

    inspector = sqlalchemy_inspect(db.engine)
    if not inspector.has_table("agent_applications"):
        return

    columns = {column["name"] for column in inspector.get_columns("agent_applications")}
    with db.engine.begin() as connection:
        if "whatsapp_phone" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE agent_applications ADD COLUMN whatsapp_phone VARCHAR(20)"
            ))
        if "whatsapp_contact_consent_at" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE agent_applications ADD COLUMN whatsapp_contact_consent_at DATETIME"
            ))
    app.logger.info("Applied local SQLite agent WhatsApp contact schema update")


def upgrade_local_sqlite_package_task_rewards():
    if is_production or db.engine.dialect.name != "sqlite":
        return

    inspector = sqlalchemy_inspect(db.engine)
    if not inspector.has_table("task_offers") or not inspector.has_table("task_submissions"):
        return

    offer_columns = {column["name"] for column in inspector.get_columns("task_offers")}
    submission_columns = {column["name"] for column in inspector.get_columns("task_submissions")}
    added_package_key = "package_key" not in offer_columns
    with db.engine.begin() as connection:
        if added_package_key:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE task_offers ADD COLUMN package_key VARCHAR(40) "
                "NOT NULL DEFAULT 'whatsapp-earn'"
            ))
        if "reward_amount" not in submission_columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE task_submissions ADD COLUMN reward_amount INTEGER NOT NULL DEFAULT 0"
            ))
        connection.execute(sqlalchemy_text(
            "UPDATE task_submissions SET reward_amount = ("
            "SELECT task_offers.reward_amount FROM task_offers "
            "WHERE task_offers.id = task_submissions.task_id"
            ") WHERE reward_amount = 0"
        ))
        connection.execute(sqlalchemy_text(
            "CREATE INDEX IF NOT EXISTS idx_task_submissions_task_status "
            "ON task_submissions (task_id, status)"
        ))
        if added_package_key:
            connection.execute(sqlalchemy_text(
                "UPDATE task_offers SET reward_amount = 450 WHERE package_key = 'whatsapp-earn'"
            ))
    app.logger.info("Applied local SQLite package task reward schema update")


def upgrade_local_sqlite_task_pass_daily_rewards():
    if is_production or db.engine.dialect.name != "sqlite":
        return

    inspector = sqlalchemy_inspect(db.engine)
    if not inspector.has_table("task_offers") or not inspector.has_table("task_submissions"):
        return
    offer_columns = {column["name"] for column in inspector.get_columns("task_offers")}
    submission_columns = {
        column["name"] for column in inspector.get_columns("task_submissions")
    }
    if not {"task_type", "package_key", "reward_amount"}.issubset(offer_columns):
        return
    if not {"task_id", "status", "reward_amount", "user_id", "submitted_at"}.issubset(
        submission_columns
    ):
        return

    package_rewards = {
        "whatsapp-earn": 100,
        "authorized-agent": 250,
        "investment-plan": 350,
    }
    with db.engine.begin() as connection:
        for package_key, reward_amount in package_rewards.items():
            connection.execute(
                sqlalchemy_text(
                    "UPDATE task_offers SET reward_amount = :reward "
                    "WHERE task_type != 'whatsapp_views' AND package_key = :package"
                ),
                {"reward": reward_amount, "package": package_key},
            )
            connection.execute(
                sqlalchemy_text(
                    "UPDATE task_submissions SET reward_amount = :reward "
                    "WHERE status = 'pending' AND task_id IN ("
                    "SELECT id FROM task_offers WHERE task_type != 'whatsapp_views' "
                    "AND package_key = :package)"
                ),
                {"reward": reward_amount, "package": package_key},
            )
        connection.execute(sqlalchemy_text(
            "CREATE INDEX IF NOT EXISTS idx_task_submissions_user_status_submitted "
            "ON task_submissions (user_id, status, submitted_at)"
        ))
    app.logger.info("Applied local SQLite task-pass daily reward update")


def upgrade_local_sqlite_agent_earnings_index():
    if is_production or db.engine.dialect.name != "sqlite":
        return

    inspector = sqlalchemy_inspect(db.engine)
    if not inspector.has_table("referral_rewards"):
        return
    index_names = {index["name"] for index in inspector.get_indexes("referral_rewards")}
    if "idx_referral_rewards_role_created_recipient" in index_names:
        return

    with db.engine.begin() as connection:
        connection.execute(sqlalchemy_text(
            "CREATE INDEX idx_referral_rewards_role_created_recipient "
            "ON referral_rewards (recipient_role, created_at, recipient_user_id)"
        ))
    app.logger.info("Applied local SQLite agent earnings report index")


def upgrade_local_sqlite_paypal_payment_columns():
    if is_production or db.engine.dialect.name != "sqlite":
        return

    inspector = sqlalchemy_inspect(db.engine)
    if not inspector.has_table("payments"):
        return
    columns = {column["name"] for column in inspector.get_columns("payments")}
    with db.engine.begin() as connection:
        if "payment_method" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE payments ADD COLUMN payment_method VARCHAR(16) "
                "NOT NULL DEFAULT 'mpesa'"
            ))
        if "provider_reference" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE payments ADD COLUMN provider_reference VARCHAR(80)"
            ))
        if "provider_amount" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE payments ADD COLUMN provider_amount NUMERIC(12, 2)"
            ))
        if "provider_currency" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE payments ADD COLUMN provider_currency VARCHAR(3)"
            ))
        if "exchange_rate" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE payments ADD COLUMN exchange_rate NUMERIC(12, 4)"
            ))
        connection.execute(sqlalchemy_text(
            "CREATE INDEX IF NOT EXISTS ix_payments_payment_method ON payments (payment_method)"
        ))
        connection.execute(sqlalchemy_text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_payments_provider_reference "
            "ON payments (provider_reference)"
        ))
    app.logger.info("Applied local SQLite PayPal payment schema update")


def upgrade_local_sqlite_country_and_task_target_columns():
    if is_production or db.engine.dialect.name != "sqlite":
        return

    inspector = sqlalchemy_inspect(db.engine)
    with db.engine.begin() as connection:
        if inspector.has_table("users"):
            user_columns = {column["name"] for column in inspector.get_columns("users")}
            if "country_code" not in user_columns:
                connection.execute(sqlalchemy_text(
                    "ALTER TABLE users ADD COLUMN country_code VARCHAR(2)"
                ))
                connection.execute(sqlalchemy_text(
                    "CREATE INDEX IF NOT EXISTS ix_users_country_code ON users (country_code)"
                ))
        if inspector.has_table("task_offers"):
            task_columns = {column["name"] for column in inspector.get_columns("task_offers")}
            if "target_country" not in task_columns:
                connection.execute(sqlalchemy_text(
                    "ALTER TABLE task_offers ADD COLUMN target_country VARCHAR(3) "
                    "NOT NULL DEFAULT 'ALL'"
                ))
                connection.execute(sqlalchemy_text(
                    "CREATE INDEX IF NOT EXISTS ix_task_offers_target_country "
                    "ON task_offers (target_country)"
                ))
    app.logger.info("Applied local SQLite country and task targeting schema update")


def upgrade_local_sqlite_selected_task_package_column():
    if is_production or db.engine.dialect.name != "sqlite":
        return

    inspector = sqlalchemy_inspect(db.engine)
    if not inspector.has_table("users"):
        return
    columns = {column["name"] for column in inspector.get_columns("users")}
    if "selected_task_package_key" in columns:
        return

    with db.engine.begin() as connection:
        connection.execute(sqlalchemy_text(
            "ALTER TABLE users ADD COLUMN selected_task_package_key VARCHAR(40)"
        ))
    app.logger.info("Applied local SQLite selected-task-package schema update")


def upgrade_local_sqlite_user_phone_column():
    if is_production or db.engine.dialect.name != "sqlite":
        return

    inspector = sqlalchemy_inspect(db.engine)
    if not inspector.has_table("users"):
        return
    columns = {column["name"] for column in inspector.get_columns("users")}
    if "phone_number" in columns:
        return

    with db.engine.begin() as connection:
        connection.execute(sqlalchemy_text(
            "ALTER TABLE users ADD COLUMN phone_number VARCHAR(20)"
        ))
    app.logger.info("Applied local SQLite user phone schema update")


def upgrade_local_sqlite_whatsapp_task_columns():
    if is_production or db.engine.dialect.name != "sqlite":
        return

    inspector = sqlalchemy_inspect(db.engine)
    table_columns = {
        table_name: (
            {column["name"] for column in inspector.get_columns(table_name)}
            if inspector.has_table(table_name)
            else set()
        )
        for table_name in ("agent_applications", "task_offers", "task_submissions")
    }
    statements = {
        "agent_applications": {
            "fee_waiver_requested_at": "ALTER TABLE agent_applications ADD COLUMN fee_waiver_requested_at DATETIME",
        },
        "task_offers": {
            "promo_image_url": "ALTER TABLE task_offers ADD COLUMN promo_image_url VARCHAR(500)",
            "audience": (
                "ALTER TABLE task_offers ADD COLUMN audience VARCHAR(20) "
                "NOT NULL DEFAULT 'all_members'"
            ),
        },
        "task_submissions": {
            "proof_url": "ALTER TABLE task_submissions ADD COLUMN proof_url VARCHAR(500)",
            "claimed_view_count": "ALTER TABLE task_submissions ADD COLUMN claimed_view_count INTEGER",
            "verified_view_count": "ALTER TABLE task_submissions ADD COLUMN verified_view_count INTEGER",
        },
    }
    changed = False
    with db.engine.begin() as connection:
        for table_name, column_statements in statements.items():
            if not table_columns[table_name]:
                continue
            for column_name, statement in column_statements.items():
                if column_name not in table_columns[table_name]:
                    connection.execute(sqlalchemy_text(statement))
                    changed = True
        if table_columns["task_offers"]:
            connection.execute(sqlalchemy_text(
                "UPDATE task_offers SET package_key = CASE package_key "
                "WHEN 'whatsapp-earn' THEN 'whatsapp-quantum' "
                "WHEN 'authorized-agent' THEN 'whatsapp-compliance' "
                "WHEN 'investment-plan' THEN 'whatsapp-dominance' END "
                "WHERE task_type = 'whatsapp_views' AND package_key IN "
                "('whatsapp-earn', 'authorized-agent', 'investment-plan')"
            ))
    if changed:
        app.logger.info("Applied local SQLite WhatsApp task and fee-waiver schema update")


def upgrade_local_sqlite_withdrawal_payout_fields():
    if is_production or db.engine.dialect.name != "sqlite":
        return

    inspector = sqlalchemy_inspect(db.engine)
    if not inspector.has_table("withdrawal_requests"):
        return

    columns = {column["name"] for column in inspector.get_columns("withdrawal_requests")}
    with db.engine.begin() as connection:
        if "payout_method" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE withdrawal_requests ADD COLUMN payout_method VARCHAR(16) "
                "NOT NULL DEFAULT 'mpesa'"
            ))
        if "payout_details" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE withdrawal_requests ADD COLUMN payout_details VARCHAR(254) "
                "NOT NULL DEFAULT ''"
            ))
        if "payout_amount" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE withdrawal_requests ADD COLUMN payout_amount NUMERIC(12, 2) "
                "NOT NULL DEFAULT 0"
            ))
        if "payout_currency" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE withdrawal_requests ADD COLUMN payout_currency VARCHAR(3) "
                "NOT NULL DEFAULT 'KES'"
            ))
        if "exchange_rate" not in columns:
            connection.execute(sqlalchemy_text(
                "ALTER TABLE withdrawal_requests ADD COLUMN exchange_rate NUMERIC(12, 4)"
            ))
        connection.execute(sqlalchemy_text(
            "UPDATE withdrawal_requests SET payout_details = phone "
            "WHERE payout_details = ''"
        ))
        connection.execute(sqlalchemy_text(
            "UPDATE withdrawal_requests SET payout_amount = amount "
            "WHERE payout_amount = 0"
        ))
    app.logger.info("Applied local SQLite withdrawal payout schema update")


def reconcile_agent_roles():
    mismatches = (
        db.session.query(AgentApplication.user_id, AgentApplication.status, UserRole)
        .outerjoin(
            UserRole,
            db.and_(
                UserRole.user_id == AgentApplication.user_id,
                UserRole.role_name == "agent",
            ),
        )
        .filter(
            db.or_(
                db.and_(AgentApplication.status == "approved", UserRole.id.is_(None)),
                db.and_(AgentApplication.status != "approved", UserRole.id.isnot(None)),
            )
        )
        .all()
    )
    for user_id, status, role in mismatches:
        if status == "approved" and role is None:
            db.session.add(UserRole(user_id=user_id, role_name="agent"))
        elif role is not None:
            db.session.delete(role)


def initialize_database():
    with app.app_context():
        auto_create_tables = env_bool("AUTO_CREATE_TABLES", default=not is_production)
        try:
            if auto_create_tables:
                db.create_all()
                upgrade_local_sqlite_loan_credit_column()
                upgrade_local_sqlite_loan_repayment_columns()
                upgrade_local_sqlite_agent_program_fee_columns()
                upgrade_local_sqlite_agent_fee_waiver_columns()
                upgrade_local_sqlite_agent_whatsapp_columns()
                upgrade_local_sqlite_package_task_rewards()
                upgrade_local_sqlite_task_pass_daily_rewards()
                upgrade_local_sqlite_agent_earnings_index()
                upgrade_local_sqlite_paypal_payment_columns()
                upgrade_local_sqlite_country_and_task_target_columns()
                upgrade_local_sqlite_selected_task_package_column()
                upgrade_local_sqlite_user_phone_column()
                upgrade_local_sqlite_whatsapp_task_columns()
                upgrade_local_sqlite_withdrawal_payout_fields()

            reconcile_agent_roles()
            reconcile_existing_agent_deposit_commissions()
            if db.session.new or db.session.dirty or db.session.deleted:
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
                "Database initialization failed; verify all required db-init migrations are applied"
            )

# Run once when the module is imported (including by Gunicorn)
initialize_database()

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(env_first("PORT", default="5000")),
        debug=debug_mode,
    )
