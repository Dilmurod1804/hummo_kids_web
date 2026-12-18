import os
from datetime import timedelta
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from .env file
load_dotenv(BASE_DIR / '.env')

def env_bool(key, default=False):
    val = os.environ.get(key)
    if val is None:
        return default
    return str(val).lower() in ('true', '1', 't', 'yes', 'y')

def env_list(key, default=None):
    val = os.environ.get(key)
    if val is None:
        return default or []
    return [item.strip() for item in val.split(',') if item.strip()]

def env_float(key, default=0.0):
    val = os.environ.get(key)
    if val is None:
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default

# Core Security & Debug from .env
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', 'django-insecure-humokids-production-secret-key-2026')
DEBUG = env_bool('DEBUG', True)
ALLOWED_HOSTS = env_list('ALLOWED_HOSTS', ['127.0.0.1', 'localhost', '0.0.0.0', '*'])

# CSRF Trusted Origins (Django 4.0+ requires origin matching for POST requests)
CSRF_TRUSTED_ORIGINS = env_list('CSRF_TRUSTED_ORIGINS', [
    'http://127.0.0.1:8000',
    'http://localhost:8000',
    'http://127.0.0.1',
    'http://localhost',
    'http://0.0.0.0:8000',
])
# Automatically trust origins corresponding to non-wildcard ALLOWED_HOSTS
for _h in ALLOWED_HOSTS:
    if _h and _h != '*':
        if not _h.startswith(('http://', 'https://')):
            for _proto in ('http://', 'https://'):
                _orig = f"{_proto}{_h}"
                if _orig not in CSRF_TRUSTED_ORIGINS:
                    CSRF_TRUSTED_ORIGINS.append(_orig)
                _orig_port = f"{_proto}{_h}:8000"
                if _orig_port not in CSRF_TRUSTED_ORIGINS:
                    CSRF_TRUSTED_ORIGINS.append(_orig_port)
        elif _h not in CSRF_TRUSTED_ORIGINS:
            CSRF_TRUSTED_ORIGINS.append(_h)

# HTTPS and Cookie Security Settings
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_SECURE = True
else:
    CSRF_COOKIE_SECURE = False
    SESSION_COOKIE_SECURE = False


INSTALLED_APPS = [
    'daphne',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    
    # Third party apps
    'channels',
    'corsheaders',
    'rest_framework',
    'rest_framework_simplejwt',
    'rest_framework_simplejwt.token_blacklist',
    'drf_spectacular',
    'django_filters',
    
    # Local apps
    'kindergarten.apps.KindergartenConfig',
    'api.apps.ApiConfig',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'humokids.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.template.context_processors.csrf',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'kindergarten.context_processors.kindergarten_context',
            ],
        },
    },
]

WSGI_APPLICATION = 'humokids.wsgi.application'
ASGI_APPLICATION = 'humokids.asgi.application'

# Database Configuration (PostgreSQL / SQLite configured via .env)
DB_ENGINE = os.environ.get('DB_ENGINE', 'sqlite').lower()

if DB_ENGINE in ['postgresql', 'postgres']:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ.get('DB_NAME', 'humokids_db'),
            'USER': os.environ.get('DB_USER', 'postgres'),
            'PASSWORD': os.environ.get('DB_PASSWORD', 'postgres'),
            'HOST': os.environ.get('DB_HOST', '127.0.0.1'),
            'PORT': os.environ.get('DB_PORT', '5432'),
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

# Custom User Model
AUTH_USER_MODEL = 'kindergarten.User'
AUTHENTICATION_BACKENDS = ['kindergarten.backends.RoleBasedAuthBackend']

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 4}},
]

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Tashkent'
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

# Media files (Face snapshots, avatars, receipts)
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Channel Layers for Real-time Chat
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels.layers.InMemoryChannelLayer"
    }
}

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = 'dashboard'
LOGOUT_REDIRECT_URL = 'login'

# Kindergarten Default Environment Values (Managed in .env file)
KINDERGARTEN_NAME = os.environ.get('KINDERGARTEN_NAME', "Humo Kids International Kindergarten")
KINDERGARTEN_ADDRESS = os.environ.get('KINDERGARTEN_ADDRESS', "Toshkent sh., Chilonzor tumani, 5-mavze, 18-uy")
KINDERGARTEN_LAT = env_float('KINDERGARTEN_LAT', 41.311081)
KINDERGARTEN_LON = env_float('KINDERGARTEN_LON', 69.240562)
GEOFENCE_RADIUS_METERS = env_float('GEOFENCE_RADIUS_METERS', 50.0)
DEFAULT_MONTHLY_FEE = env_float('DEFAULT_MONTHLY_FEE', 2500000.00)
DAILY_MEAL_RATE = env_float('DAILY_MEAL_RATE', 25000.00)
CURRENCY_SYMBOL = os.environ.get('CURRENCY_SYMBOL', "UZS")

# Eskiz.uz SMS API Settings (Managed in .env file)
ESKIZ_EMAIL = os.environ.get('ESKIZ_EMAIL', '').strip()
ESKIZ_PASSWORD = os.environ.get('ESKIZ_PASSWORD', '').strip()
ESKIZ_FROM = os.environ.get('ESKIZ_FROM', '4546').strip()
ESKIZ_BASE_URL = os.environ.get('ESKIZ_BASE_URL', 'https://notify.eskiz.uz/api').rstrip('/')
ESKIZ_TOKEN_CACHE_TIMEOUT = int(os.environ.get('ESKIZ_TOKEN_CACHE_TIMEOUT', 60 * 60 * 24 * 25))  # 25 kun
ESKIZ_TIMEOUT_SECONDS = int(os.environ.get('ESKIZ_TIMEOUT_SECONDS', 15))

# ==============================================================================
# Mobile REST API (DRF, SimpleJWT, Swagger / OpenAPI, CORS)
# Mavjud web saytga (kindergarten) ta'sir qilmaydi
# ==============================================================================
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'DEFAULT_FILTER_BACKENDS': (
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ),
    'DEFAULT_PAGINATION_CLASS': 'api.pagination.OptionalPageNumberPagination',
    'PAGE_SIZE': 20,
    'DATETIME_FORMAT': '%Y-%m-%dT%H:%M:%S%z',
    'DATE_FORMAT': '%Y-%m-%d',
}

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(hours=int(os.environ.get('JWT_ACCESS_TOKEN_HOURS', 24))),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=int(os.environ.get('JWT_REFRESH_TOKEN_DAYS', 30))),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
    'UPDATE_LAST_LOGIN': True,
    'ALGORITHM': 'HS256',
    'AUTH_HEADER_TYPES': ('Bearer',),
    'USER_ID_FIELD': 'id',
    'USER_ID_CLAIM': 'user_id',
}

SPECTACULAR_SETTINGS = {
    'TITLE': 'Humo Kids Mobile REST API',
    'DESCRIPTION': (
        "Humo Kids bog'cha boshqaruv tizimi va Flutter mobil ilovasi uchun "
        "yagona REST API (/api/v1/). Eskiz.uz OTP, PIN/Face ID xavfsizlik, "
        "farzandlar, davomat, moliya, to'lovlar, chat va bildirishnomalar."
    ),
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
    'COMPONENT_SPLIT_REQUEST': True,
    'AUTHENTICATION_WHITELIST': [],
    'SECURITY': [],
    'SWAGGER_UI_SETTINGS': {
        'displayRequestDuration': True,
    },
}

CORS_ALLOWED_ORIGINS = env_list('CORS_ALLOWED_ORIGINS', [])
CORS_ALLOW_ALL_ORIGINS = env_bool('CORS_ALLOW_ALL_ORIGINS', DEBUG or not CORS_ALLOWED_ORIGINS)
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_HEADERS = [
    'accept',
    'accept-encoding',
    'authorization',
    'content-type',
    'dnt',
    'origin',
    'user-agent',
    'x-csrftoken',
    'x-requested-with',
    'x-client-platform',
]

# OTP sozlamalari
MOBILE_OTP_LENGTH = int(os.environ.get('MOBILE_OTP_LENGTH', 4))
MOBILE_OTP_TTL_SECONDS = int(os.environ.get('MOBILE_OTP_TTL_SECONDS', 300))       # 5 daqiqa
MOBILE_OTP_COOLDOWN_SECONDS = int(os.environ.get('MOBILE_OTP_COOLDOWN_SECONDS', 45))  # Flutter timer: 45s
MOBILE_OTP_MAX_ATTEMPTS = int(os.environ.get('MOBILE_OTP_MAX_ATTEMPTS', 5))
ESKIZ_OTP_TEMPLATE = os.environ.get(
    'ESKIZ_OTP_TEMPLATE',
    "Humo Kids ilovasiga kirish uchun tasdiqlash kodi: {code}. Kodni hech kimga bermang!"
).strip()

# Firebase Cloud Messaging (FCM Push Bildirishnomalar)
FIREBASE_CREDENTIALS_FILE = os.environ.get('FIREBASE_CREDENTIALS_FILE', '').strip()

# Payme & Click Onlayn To'lov Shlyuzlari
PAYME_MERCHANT_ID = os.environ.get('PAYME_MERCHANT_ID', '').strip()
PAYME_SECRET_KEY = os.environ.get('PAYME_SECRET_KEY', '').strip()
PAYME_TEST_MODE = env_bool('PAYME_TEST_MODE', DEBUG)
PAYME_CHECKOUT_URL = os.environ.get(
    'PAYME_CHECKOUT_URL',
    'https://test.paycom.uz' if PAYME_TEST_MODE else 'https://checkout.paycom.uz',
).rstrip('/')

CLICK_MERCHANT_ID = os.environ.get('CLICK_MERCHANT_ID', '').strip()
CLICK_SERVICE_ID = os.environ.get('CLICK_SERVICE_ID', '').strip()
CLICK_SECRET_KEY = os.environ.get('CLICK_SECRET_KEY', '').strip()
CLICK_MERCHANT_USER_ID = os.environ.get('CLICK_MERCHANT_USER_ID', '').strip()



