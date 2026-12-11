"""환경 설정값. 비밀값은 .env에만 두고 Git에 올리지 않는다."""
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

APP_VERSION = '0.6.0'
ROOT = Path(__file__).parent
UPLOAD = Path(os.getenv('UPLOAD_DIR', 'private_uploads')).resolve()
UPLOAD.mkdir(parents=True, exist_ok=True)
SECURE = os.getenv('COOKIE_SECURE', 'true').lower() == 'true'
ORIGIN = os.getenv('PUBLIC_ORIGIN', '').rstrip('/')
MAX_FILE = 20 * 1024 * 1024
KST = ZoneInfo('Asia/Seoul')


def TODAY():
    return datetime.now(KST).date()
