"""Environment configuration, logging and optional error tracking."""
import os, logging, hashlib
from dotenv import load_dotenv
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent  # backend/
load_dotenv(ROOT_DIR / '.env')

MONGO_URL = os.environ['MONGO_URL']
DB_NAME = os.environ['DB_NAME']
JWT_SECRET = os.environ['JWT_SECRET']
# These values were once committed to a public repository and must never be used again.
_LEAKED_JWT_SECRETS = {"smart-worklog-ai-secret-change-in-prod-9f8a7b6c5d4e3f2a1"}
if JWT_SECRET in _LEAKED_JWT_SECRETS or len(JWT_SECRET) < 32:
    raise RuntimeError("JWT_SECRET is leaked or too short (min 32 chars). Generate one with: openssl rand -hex 32")
EMERGENT_LLM_KEY = os.environ.get('EMERGENT_LLM_KEY', '')
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
TELEGRAM_BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '')  # MOCKED if empty
# Secret Telegram echoes back in X-Telegram-Bot-Api-Secret-Token. Derived from the bot token when not set explicitly.
TELEGRAM_WEBHOOK_SECRET = os.environ.get('TELEGRAM_WEBHOOK_SECRET') or (
    hashlib.sha256(f"tg-webhook:{TELEGRAM_BOT_TOKEN}".encode()).hexdigest() if TELEGRAM_BOT_TOKEN else "")
MAKE_WEBHOOK_SECRET = os.environ.get('MAKE_WEBHOOK_SECRET', '')  # cron endpoints are disabled when empty
MAKE_DIGEST_WEBHOOK_URL = os.environ.get('MAKE_DIGEST_WEBHOOK_URL', '')
MAKE_WEEKLY_PDF_WEBHOOK_URL = os.environ.get('MAKE_WEEKLY_PDF_WEBHOOK_URL', '')
SCHEDULER_ENABLED = os.environ.get('SCHEDULER_ENABLED', 'false').lower() == 'true'
DIGEST_HOUR_UTC = int(os.environ.get('DIGEST_HOUR_UTC', '18'))
PUBLIC_BASE_URL = os.environ.get('PUBLIC_BASE_URL', '')
APP_NAME = "smart-worklog-ai"


logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger("worklog")

SENTRY_DSN = os.environ.get("SENTRY_DSN", "")
if SENTRY_DSN:  # optional error tracking: pip install sentry-sdk, set SENTRY_DSN
    try:
        import sentry_sdk
        sentry_sdk.init(dsn=SENTRY_DSN, traces_sample_rate=float(os.environ.get("SENTRY_TRACES_RATE", "0")),
                        send_default_pii=False, environment=os.environ.get("APP_ENV", "production"))
        log.info("Sentry error tracking enabled")
    except ImportError:
        log.warning("SENTRY_DSN is set but sentry-sdk is not installed")
