"""원본 파일 저장. 모든 업로드 경로(호실 화면·수집함·공유)가 이 모듈을 쓴다.

- 원본은 바꾸지 않고 그대로 저장하고, 이미지면 640px 미리보기(JPEG)를 따로 만든다.
- SHA-256이 같은 파일은 새로 저장하지 않고 기존 기록을 돌려준다.
"""
import hashlib
import io
import uuid
from datetime import datetime

from PIL import Image, ImageOps
from sqlalchemy import select

from ..config import MAX_FILE, UPLOAD
from ..core import add, fail
from ..db import files

IMAGE_MIME = {'JPEG': 'image/jpeg', 'PNG': 'image/png', 'WEBP': 'image/webp'}
EXT = {'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp', 'application/pdf': '.pdf'}


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def find_by_hash(s, digest):
    r = s.execute(select(files).where(files.c.sha256 == digest)).mappings().first()
    return dict(r) if r else None


def parse_captured_at(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).isoformat()
    except ValueError:
        fail('촬영일 형식 오류')


def inspect(raw, allow_pdf=True):
    """파일 형식을 확인하고 (mime, exif 촬영일, 가로, 세로, 미리보기 bytes)를 돌려준다."""
    if raw[:5] == b'%PDF-':
        if not allow_pdf:
            fail('사진은 이미지 파일만 가능합니다.')
        if b'%%EOF' not in raw[-2048:]:  # 머리만 PDF로 꾸민 파일·잘린 파일 거절
            fail('PDF 파일이 손상되었거나 끝까지 올라오지 않았습니다.')
        return 'application/pdf', None, None, None, None
    try:
        with Image.open(io.BytesIO(raw)) as im:
            if im.format not in IMAGE_MIME or im.width * im.height > 50_000_000:
                raise ValueError()
            mime = IMAGE_MIME[im.format]
            exif = im.getexif()
            val = exif.get(36867) or exif.get_ifd(34665).get(36867)
            shot = None
            if val:
                try:
                    shot = datetime.strptime(str(val), '%Y:%m:%d %H:%M:%S').isoformat()
                except ValueError:
                    pass
            pic = ImageOps.exif_transpose(im)
            width, height = pic.width, pic.height
            pic.thumbnail((640, 640))
            buf = io.BytesIO()
            pic.convert('RGB').save(buf, 'JPEG', quality=82)
            return mime, shot, width, height, buf.getvalue()
    except Exception:
        fail('지원하는 이미지(JPG, PNG, WebP) 또는 PDF만 업로드하세요.')


async def read_upload(upload):
    raw = await upload.read(MAX_FILE + 1)
    if not raw or len(raw) > MAX_FILE:
        fail('파일은 20MB 이하만 등록할 수 있습니다.')
    return raw


def store(s, raw, *, user_id, kind='photo', unit_id=None, lease_id=None, title='', category='', purpose='',
          captured_at='', note='', original_name='', doc_type=None):
    """파일을 저장하고 {id, duplicate, key}를 돌려준다.

    호출한 쪽의 트랜잭션 안에서 실행된다. 호출한 쪽은 커밋까지 끝낸 뒤, 그 사이 실패하면
    새로 저장된 파일(duplicate=False)을 remove_stored(key)로 지워야 한다.
    """
    if kind == 'auto':  # 수집함: PDF면 문서, 아니면 사진
        kind = 'document' if raw[:5] == b'%PDF-' else 'photo'
    if kind not in ('photo', 'document'):
        fail('파일 유형을 확인하세요.')
    if len(title) > 200 or len(note) > 20000 or len(category) > 80 or len(purpose) > 80:
        fail('제목 및 설명 길이를 확인하세요.')
    digest = sha256(raw)
    existing = find_by_hash(s, digest)
    if existing:
        return dict(id=existing['id'], duplicate=True, key=None)
    mime, shot, width, height, thumb = inspect(raw, allow_pdf=kind == 'document')
    manual = parse_captured_at(captured_at)
    captured, source = (manual, 'manual') if manual else (shot, 'exif') if shot else (None, 'unknown')
    key = uuid.uuid4().hex
    try:
        (UPLOAD / key).write_bytes(raw)
        if thumb:
            (UPLOAD / (key + '.jpg')).write_bytes(thumb)
        file_id = add(
            s,
            files,
            dict(
                sha256=digest,
                storage_key=key,
                mime=mime,
                size=len(raw),
                original_name=(original_name or '')[:255],
                width=width,
                height=height,
                kind=kind,
                doc_type=doc_type,
                unit_id=unit_id,
                lease_id=lease_id,
                title=title.strip(),
                category=category,
                purpose=purpose,
                captured_at=captured,
                capture_source=source,
                note=note,
                user_id=user_id,
            ),
        )
    except Exception:
        remove_stored(key)
        raise
    return dict(id=file_id, duplicate=False, key=key)


def remove_stored(key):
    (UPLOAD / key).unlink(missing_ok=True)
    (UPLOAD / (key + '.jpg')).unlink(missing_ok=True)
