"""
Validation, magic-byte inspection, SHA-256 hashing, and safe plain-text
preview helpers for Entity file & image attachments.
"""

import hashlib
import mimetypes
import os
import xml.etree.ElementTree as ET
import zipfile

from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import ValidationError


DANGEROUS_WEB_EXTENSIONS = frozenset({
    '.html', '.htm', '.xhtml', '.shtml',
    '.svg', '.svgz',
    '.js', '.mjs', '.cjs',
    '.swf', '.php', '.jsp', '.asp', '.aspx',
    '.exe', '.dll', '.bat', '.cmd', '.sh', '.ps1', '.msi', '.scr', '.com', '.vbs',
})

IMAGE_EXTENSIONS = frozenset({
    '.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp', '.tif', '.tiff',
})

CANONICAL_MIME_TYPES = {
    '.pdf': 'application/pdf',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.png': 'image/png',
    '.webp': 'image/webp',
    '.gif': 'image/gif',
    '.bmp': 'image/bmp',
    '.tif': 'image/tiff',
    '.tiff': 'image/tiff',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.odt': 'application/vnd.oasis.opendocument.text',
    '.doc': 'application/msword',
    '.rtf': 'application/rtf',
    '.txt': 'text/plain',
    '.csv': 'text/csv',
}

OPEN_WORD_EXTENSIONS = frozenset({'.docx', '.odt'})

_MAX_ARCHIVE_ENTRIES = 2000
_MAX_ARCHIVE_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
_MAX_XML_ENTRY_BYTES = 16 * 1024 * 1024

_HTML_SCRIPT_PREFIXES = (
    b'<html',
    b'<!doctype html',
    b'<script',
    b'<svg',
    b'<?php',
)


def normalize_extension(filename):
    base = os.path.basename(str(filename or '')).strip()
    if not base or '\x00' in base:
        return ''
    return os.path.splitext(base)[1].lower()


def guess_attachment_mime_type(filename_or_path):
    ext = normalize_extension(filename_or_path)
    if ext in CANONICAL_MIME_TYPES:
        return CANONICAL_MIME_TYPES[ext]
    guessed, _encoding = mimetypes.guess_type(str(filename_or_path or ''))
    return guessed or ''


def compute_uploaded_sha256(uploaded_file):
    pos = uploaded_file.tell() if hasattr(uploaded_file, 'tell') else 0
    digest = hashlib.sha256()
    try:
        if hasattr(uploaded_file, 'seek'):
            uploaded_file.seek(0)
        while True:
            chunk = uploaded_file.read(65536)
            if not chunk:
                break
            digest.update(chunk)
        return digest.hexdigest()
    finally:
        if hasattr(uploaded_file, 'seek'):
            uploaded_file.seek(pos)


def _validate_open_word_zip(uploaded_file, ext):
    try:
        with zipfile.ZipFile(uploaded_file, 'r') as zf:
            infos = zf.infolist()
            if not infos or len(infos) > _MAX_ARCHIVE_ENTRIES:
                raise ValidationError(_('Некорректная структура документа архива.'))
            total_uncompressed = sum(max(0, info.file_size) for info in infos)
            if total_uncompressed > _MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise ValidationError(_('Распакованный объём документа превышает безопасный лимит.'))
            names = {info.filename for info in infos}
            if ext == '.docx':
                if '[Content_Types].xml' not in names or 'word/document.xml' not in names:
                    raise ValidationError(_('Файл .docx не содержит корректной структуры Office Open XML.'))
            elif ext == '.odt':
                if 'content.xml' not in names:
                    raise ValidationError(_('Файл .odt не содержит корректной структуры OpenDocument Text.'))
                if 'mimetype' in names:
                    raw_mt = zf.read('mimetype')[:128].decode('ascii', errors='ignore').strip()
                    if raw_mt and not raw_mt.startswith('application/vnd.oasis.opendocument.text'):
                        raise ValidationError(_('Файл .odt имеет несовместимый заголовок OpenDocument.'))
    except zipfile.BadZipFile as exc:
        raise ValidationError(_('Повреждённый или неподдерживаемый контейнер документа Word/ODT.')) from exc


def validate_uploaded_attachment(
    uploaded_file,
    *,
    is_image=False,
    max_bytes=None,
    allowed_extensions=None,
    allow_unsafe_web_types=False,
):
    """
    Validate file name, size, extension policy, and binary magic-byte signatures.
    """
    raw_name = getattr(uploaded_file, 'name', None)
    clean_name = os.path.basename(str(raw_name or '')).strip()
    if not clean_name or '\x00' in str(raw_name or ''):
        raise ValidationError(_('Некорректное имя загружаемого файла.'))

    ext = os.path.splitext(clean_name)[1].lower()
    if not ext:
        raise ValidationError(_('Файл должен иметь явное расширение (например, .pdf, .docx, .jpg, .png).'))

    if not allow_unsafe_web_types and ext in DANGEROUS_WEB_EXTENSIONS:
        raise ValidationError(_('Загрузка активных веб-файлов и исполняемых скриптов запрещена.'))

    if is_image and ext not in IMAGE_EXTENSIONS:
        raise ValidationError(_('Допускаются только файлы изображений.'))

    if allowed_extensions is not None:
        normalized_allowed = {
            item.lower() if str(item).startswith('.') else f'.{str(item).lower()}'
            for item in allowed_extensions
        }
        if ext not in normalized_allowed:
            allowed_label = ', '.join(sorted(normalized_allowed))
            raise ValidationError(
                _('Недопустимый формат файла "%(ext)s". Разрешены: %(allowed)s.')
                % {'ext': ext, 'allowed': allowed_label}
            )

    file_size = getattr(uploaded_file, 'size', None)
    if file_size is not None:
        if file_size <= 0:
            raise ValidationError(_('Пустой файл не может быть прикреплён.'))
        if max_bytes and file_size > int(max_bytes):
            limit_mb = round(int(max_bytes) / (1024 * 1024), 1)
            raise ValidationError(
                _('Размер файла превышает допустимый лимит (%(limit)s МБ).')
                % {'limit': limit_mb}
            )

    pos = uploaded_file.tell() if hasattr(uploaded_file, 'tell') else 0
    try:
        if hasattr(uploaded_file, 'seek'):
            uploaded_file.seek(0)
        header = uploaded_file.read(1024)
        if not header:
            raise ValidationError(_('Пустой файл не может быть прикреплён.'))

        if not allow_unsafe_web_types:
            probe = header.lstrip()[:96].lower()
            if any(probe.startswith(prefix) for prefix in _HTML_SCRIPT_PREFIXES):
                raise ValidationError(_('Содержимое файла содержит активную HTML/SVG/скриптовую разметку.'))

        if ext == '.pdf':
            if b'%PDF-' not in header:
                raise ValidationError(_('Файл с расширением .pdf не имеет сигнатуры PDF (%PDF-).'))
        elif ext in ('.jpg', '.jpeg'):
            if not header.startswith(b'\xff\xd8\xff'):
                raise ValidationError(_('Файл не является корректным изображением JPEG.'))
        elif ext == '.png':
            if not header.startswith(b'\x89PNG\r\n\x1a\n'):
                raise ValidationError(_('Файл не является корректным изображением PNG.'))
        elif ext == '.webp':
            if len(header) < 12 or header[:4] != b'RIFF' or header[8:12] != b'WEBP':
                raise ValidationError(_('Файл не является корректным изображением WEBP.'))
        elif ext == '.gif':
            if not header.startswith((b'GIF87a', b'GIF89a')):
                raise ValidationError(_('Файл не является корректным изображением GIF.'))
        elif ext in OPEN_WORD_EXTENSIONS:
            if not header.startswith(b'PK\x03\x04'):
                raise ValidationError(_('Документ Word/ODT не имеет корректной сигнатуры контейнера.'))
            uploaded_file.seek(0)
            _validate_open_word_zip(uploaded_file, ext)
    finally:
        if hasattr(uploaded_file, 'seek'):
            uploaded_file.seek(pos)

    return {
        'clean_name': clean_name[:255],
        'extension': ext,
        'mime_type': guess_attachment_mime_type(clean_name) or 'application/octet-stream',
    }


def _local_tag(tag):
    if '}' in tag:
        return tag.rsplit('}', 1)[1]
    return tag


def _read_safe_xml_from_zip(zf, entry_name):
    info = zf.getinfo(entry_name)
    if info.file_size > _MAX_XML_ENTRY_BYTES:
        raise ValueError('XML entry exceeds safe preview size')
    raw = zf.read(entry_name)
    if b'<!ENTITY' in raw.upper() or b'<!DOCTYPE' in raw.upper():
        raise ValueError('DTD/ENTITY declarations are refused in document preview')
    return ET.fromstring(raw)


def extract_open_word_preview_text(source, ext, *, max_chars=24000):
    """
    Extract plain-text paragraphs from an open Word document (.docx or .odt)
    using only Python stdlib without external rendering or macro execution.
    """
    ext = (ext or '').lower()
    if not ext.startswith('.'):
        ext = f'.{ext}'
    if ext not in OPEN_WORD_EXTENSIONS:
        return ''

    paragraphs = []
    with zipfile.ZipFile(source, 'r') as zf:
        if ext == '.docx':
            root = _read_safe_xml_from_zip(zf, 'word/document.xml')
            for elem in root.iter():
                if _local_tag(elem.tag) == 'p':
                    parts = []
                    for child in elem.iter():
                        ctag = _local_tag(child.tag)
                        if ctag == 't' and child.text:
                            parts.append(child.text)
                        elif ctag == 'tab':
                            parts.append('\t')
                        elif ctag in ('br', 'cr'):
                            parts.append('\n')
                    line = ''.join(parts).strip()
                    if line:
                        paragraphs.append(line)
        elif ext == '.odt':
            root = _read_safe_xml_from_zip(zf, 'content.xml')
            for elem in root.iter():
                if _local_tag(elem.tag) in ('p', 'h'):
                    line = ''.join(elem.itertext()).strip()
                    if line:
                        paragraphs.append(line)

    joined = '\n\n'.join(paragraphs)
    if len(joined) > max_chars:
        return joined[:max_chars].rstrip() + '\n\n[...предпросмотр сокращён, скачайте оригинал документа...]'
    return joined
