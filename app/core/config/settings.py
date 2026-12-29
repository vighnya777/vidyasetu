import os
from datetime import timedelta
from dotenv import load_dotenv

load_dotenv()

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "vidyasetu-dev-secret-change-in-prod")
    _raw_db_url = os.environ.get(
        "DATABASE_URL", f"sqlite:///{os.path.join(ROOT_DIR, 'vidyasetu.db')}"
    ).strip()
    SQLALCHEMY_DATABASE_URI = (
        _raw_db_url.replace("postgres://", "postgresql://", 1)
        if _raw_db_url.startswith("postgres://")
        else _raw_db_url
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = (
        {"pool_pre_ping": True, "pool_recycle": 240, "pool_size": 5, "max_overflow": 10, "pool_timeout": 20, "connect_args": {"connect_timeout": 10}}
        if SQLALCHEMY_DATABASE_URI.startswith("postgresql://")
        else {}
    )

    UPLOAD_FOLDER = os.path.join(ROOT_DIR, "uploads")
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024
    ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "xlsx"}

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "1") == "1"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)

    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600
    WTF_CSRF_SSL_STRICT = False
    SEND_FILE_MAX_AGE_DEFAULT = 2592000  # 30-day cache for versioned static assets

    # Private Loopback WhatsApp Gateway
    WHATSAPP_GATEWAY_URL = (
        os.environ.get("WHATSAPP_GATEWAY_URL")
        or os.environ.get("BERRY_WHATSAPP_URL")
        or ""
    ).strip().rstrip("/")
    WHATSAPP_GATEWAY_API_KEY = (
        os.environ.get("WHATSAPP_GATEWAY_API_KEY")
        or os.environ.get("BERRY_WHATSAPP_API_KEY")
        or ""
    ).strip()
    WHATSAPP_GATEWAY_MODE = (os.environ.get("WHATSAPP_GATEWAY_MODE") or "auto").strip().lower()
    WHATSAPP_GATEWAY_SEND_PATH = (os.environ.get("WHATSAPP_GATEWAY_SEND_PATH") or "").strip()

    # MailSetu Transactional Email API (Primary)
    MAILSETU_API_URL = os.environ.get(
        "MAILSETU_API_URL",
        "https://equivalent-alisa-spideyofficial777-c749c4c7.apps.mistral.run",
    ).strip().rstrip("/")
    MAILSETU_API_KEY = os.environ.get("MAILSETU_API_KEY", "").strip()
    MAILSETU_SEND_MODE = os.environ.get("MAILSETU_SEND_MODE", "platform").strip().lower()
    MAILSETU_SMTP_ID = os.environ.get("MAILSETU_SMTP_ID", "").strip()
    MAILSETU_FROM_EMAIL = os.environ.get("MAILSETU_FROM_EMAIL", "").strip()

    # Self-Hosted UPI Payment Gateway (UPI Auto-Verify) + Direct UPI Fallback
    _raw_upi_url = (
        os.environ.get("UPI_GATEWAY_BASE_URL")
        or os.environ.get("UPI_GATEWAY_URL")
        or ""
    ).strip().rstrip("/")
    for _sfx in ("/docs", "/openapi.json", "/api"):
        if _raw_upi_url.lower().endswith(_sfx):
            _raw_upi_url = _raw_upi_url[: -len(_sfx)].rstrip("/")
    UPI_GATEWAY_BASE_URL = _raw_upi_url
    UPI_GATEWAY_API_KEY = (
        os.environ.get("UPI_GATEWAY_API_KEY")
        or os.environ.get("UPI_API_KEY")
        or ""
    ).strip()
    UPI_GATEWAY_API_SECRET = os.environ.get("UPI_GATEWAY_API_SECRET", "").strip()
    UPI_GATEWAY_WEBHOOK_SECRET = (
        os.environ.get("UPI_GATEWAY_WEBHOOK_SECRET")
        or os.environ.get("UPI_WEBHOOK_SECRET")
        or ""
    ).strip()
    UPI_MERCHANT_VPA = (
        os.environ.get("UPI_MERCHANT_VPA")
        or os.environ.get("UPI_VPA")
        or ""
    ).strip()
    UPI_MERCHANT_NAME = os.environ.get("UPI_MERCHANT_NAME", "").strip()
    UPI_ORDER_EXPIRY_MINUTES = int(os.environ.get("UPI_ORDER_EXPIRY_MINUTES", "15") or 15)

    # Optional Direct SMTP Fallback & SMS
    SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "587") or 587)
    SMTP_USER = os.environ.get("SMTP_USER", "").strip()
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "").strip()
    SMTP_FROM_EMAIL = os.environ.get("SMTP_FROM_EMAIL", "").strip()

    SMS_PROVIDER = os.environ.get("SMS_PROVIDER", "").strip()
    SMS_API_KEY = os.environ.get("SMS_API_KEY", "").strip()
    SMS_SENDER_ID = os.environ.get("SMS_SENDER_ID", "").strip()

    ENABLE_SCHEDULER = os.environ.get("ENABLE_SCHEDULER", "1") == "1"

    @classmethod
    def whatsapp_live(cls):
        return bool(cls.WHATSAPP_GATEWAY_URL and cls.WHATSAPP_GATEWAY_API_KEY)

    @classmethod
    def mailsetu_live(cls):
        return bool(cls.MAILSETU_API_URL and cls.MAILSETU_API_KEY)

    @classmethod
    def upi_gateway_live(cls):
        return bool(cls.UPI_GATEWAY_BASE_URL and cls.UPI_GATEWAY_API_KEY)

    @classmethod
    def smtp_live(cls):
        return bool(cls.SMTP_HOST and cls.SMTP_USER and cls.SMTP_PASSWORD)

    @classmethod
    def sms_live(cls):
        return bool(cls.SMS_PROVIDER and cls.SMS_API_KEY)
