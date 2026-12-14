"""
Runtime safety & contract tests for dual-mode (public / protected / hybrid)
EntityFile and EntityImage attachments, magic-byte & open Word (.docx / .odt)
validation, R2 nested entity scope admission, and authorized streaming.
"""

from datetime import timedelta
import io
import os
import zipfile

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from filer.models import File as FilerFile, Folder
from PIL import Image as PilImage
import pytest
from rest_framework.test import APIClient

from edw_attachments_app.models import AttachmentEntity, DataMart, EntityFile, EntityImage


pytestmark = pytest.mark.django_db


def _sample_pdf_bytes(text='Clinical Inspection CDKL5 c.1897C>T'):
    body = (
        f'%PDF-1.4\n1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n'
        f'% {text}\n%%EOF\n'
    )
    return body.encode('utf-8')


def _sample_png_bytes():
    buf = io.BytesIO()
    img = PilImage.new('RGB', (16, 16), color=(24, 120, 96))
    img.save(buf, format='PNG')
    return buf.getvalue()


def _sample_docx_bytes(paragraphs):
    buf = io.BytesIO()
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )
    w_ns = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    p_xml = ''.join(
        f'<w:p><w:r><w:t>{p}</w:t></w:r></w:p>' for p in paragraphs
    )
    doc_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{w_ns}"><w:body>{p_xml}</w:body></w:document>'
    )
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('[Content_Types].xml', content_types)
        zf.writestr('word/document.xml', doc_xml)
    return buf.getvalue()


def _sample_odt_bytes(paragraphs):
    buf = io.BytesIO()
    t_ns = 'urn:oasis:names:tc:opendocument:xmlns:text:1.0'
    o_ns = 'urn:oasis:names:tc:opendocument:xmlns:office:1.0'
    p_xml = ''.join(f'<text:p>{p}</text:p>' for p in paragraphs)
    content_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<office:document-content xmlns:office="{o_ns}" xmlns:text="{t_ns}">'
        f'<office:body><office:text>{p_xml}</office:text></office:body>'
        f'</office:document-content>'
    )
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('mimetype', 'application/vnd.oasis.opendocument.text')
        zf.writestr('content.xml', content_xml)
    return buf.getvalue()


def test_public_mode_upload_list_and_inline_download(operator):
    entity = AttachmentEntity.objects.create(name='Public Portal Item', active=True)
    pdf_upload = SimpleUploadedFile(
        'catalog_spec.pdf',
        _sample_pdf_bytes(),
        content_type='application/pdf',
    )
    resp = operator.post(
        f'/edw/api/entities/{entity.pk}/files/',
        {'file': pdf_upload, 'category': 'spec'},
        format='multipart',
    )
    assert resp.status_code == 201, resp.content
    payload = resp.json()
    assert payload['is_public'] is True
    assert payload['original_filename'] == 'catalog_spec.pdf'
    assert payload['mime_type'] == 'application/pdf'
    assert payload['file_size'] > 0
    assert payload['file_serial'] != ''
    assert '/media/filer_public/' in payload['file']
    assert payload['download_url'].endswith(f"/edw/api/entities-files/{payload['id']}/download/")

    dl = operator.get(f"/edw/api/entities/{entity.pk}/files/{payload['id']}/download/?inline=1")
    assert dl.status_code == 200
    assert dl['Content-Type'] == 'application/pdf'
    assert dl['X-Content-Type-Options'] == 'nosniff'
    assert dl['Content-Disposition'].startswith('inline;')
    assert b'%PDF-1.4' in b''.join(dl.streaming_content)

    png_upload = SimpleUploadedFile('phenotype.png', _sample_png_bytes(), content_type='image/png')
    img_resp = operator.post(
        f'/edw/api/entities/{entity.pk}/images/',
        {'image': png_upload},
        format='multipart',
    )
    assert img_resp.status_code == 201, img_resp.content
    img_data = img_resp.json()
    assert img_data['is_public'] is True
    assert img_data['mime_type'] == 'image/png'
    assert img_data['file_size'] > 0

    mart = DataMart.objects.create(name='Portal Mart', slug='portal-mart', active=True)
    mart_img = SimpleUploadedFile('mart.png', _sample_png_bytes(), content_type='image/png')
    mart_resp = operator.post(
        f'/edw/api/data-marts/{mart.pk}/images/',
        {'image': mart_img},
        format='multipart',
    )
    assert mart_resp.status_code == 201, mart_resp.content
    assert mart_resp.json()['file_size'] > 0


@override_settings(
    EDW_REST={
        'attachments_access_mode': 'protected',
        'attachments_use_folders': False,
        'attachments_allowed_extensions': ('.pdf', '.jpg', '.jpeg', '.png', '.webp', '.docx', '.odt'),
    }
)
def test_protected_mode_hides_storage_paths_and_streams_with_security_headers(operator):
    Folder.objects.all().delete()
    entity = AttachmentEntity.objects.create(name='Protected Inspection', active=True)
    pdf_bytes = _sample_pdf_bytes('Patient PII synthetic check')
    upload = SimpleUploadedFile('Иванов_осмотр.pdf', pdf_bytes, content_type='application/pdf')

    resp = operator.post(
        f'/edw/api/entities/{entity.pk}/files/',
        {'file': upload, 'category': 'source_document'},
        format='multipart',
    )
    assert resp.status_code == 201, resp.content
    data = resp.json()
    assert data['is_public'] is False
    assert data['file_serial'] == ''
    assert '/media/' not in (data['file'] or '')
    assert '/smedia/' not in (data['file'] or '')
    assert data['file'].endswith(f"/edw/api/entities-files/{data['id']}/download/")
    assert Folder.objects.count() == 0

    ef = EntityFile.objects.select_related('file').get(pk=data['id'])
    assert ef.file.is_public is False
    assert 'Иванов' not in ef.file.file.name

    # Strict Accept header (as sent by PDF viewers) must not trigger DRF 406.
    dl_inline = operator.get(
        f"/edw/api/entities/{entity.pk}/files/{ef.pk}/download/?inline=1",
        HTTP_ACCEPT='application/pdf',
    )
    assert dl_inline.status_code == 200
    assert dl_inline['Cache-Control'] == 'private, no-store'
    assert dl_inline['X-Content-Type-Options'] == 'nosniff'
    assert dl_inline['X-Frame-Options'] == 'SAMEORIGIN'
    assert "default-src 'none'" in dl_inline['Content-Security-Policy']
    assert dl_inline['Content-Disposition'].startswith('inline;')
    assert b''.join(dl_inline.streaming_content) == pdf_bytes

    # Optional Nginx X-Accel-Redirect handoff in protected mode.
    with override_settings(
        EDW_REST={
            'attachments_access_mode': 'protected',
            'protected_files_accel_prefix': '/_internal_attachments',
        }
    ):
        accel = operator.get(f"/edw/api/entities/{entity.pk}/files/{ef.pk}/download/")
        assert accel.status_code == 200
        assert accel['X-Accel-Redirect'].startswith('/_internal_attachments/')
        assert accel['Content-Disposition'].startswith('attachment;')
        assert accel['Cache-Control'] == 'private, no-store'


@override_settings(EDW_REST={'attachments_access_mode': 'hybrid'})
def test_hybrid_mode_delegates_to_entity_hook(operator):
    pub_entity = AttachmentEntity.objects.create(
        name='Open Entity', public_attachments=True, active=True
    )
    priv_entity = AttachmentEntity.objects.create(
        name='Confidential Entity', public_attachments=False, active=True
    )

    r_pub = operator.post(
        f'/edw/api/entities/{pub_entity.pk}/files/',
        {'file': SimpleUploadedFile('open.pdf', _sample_pdf_bytes(), content_type='application/pdf')},
        format='multipart',
    )
    r_priv = operator.post(
        f'/edw/api/entities/{priv_entity.pk}/files/',
        {'file': SimpleUploadedFile('secret.pdf', _sample_pdf_bytes(), content_type='application/pdf')},
        format='multipart',
    )
    assert r_pub.status_code == 201 and r_pub.json()['is_public'] is True
    assert r_priv.status_code == 201 and r_priv.json()['is_public'] is False
    assert r_priv.json()['file_serial'] == ''


def test_entity_queryset_filter_and_nested_r2_scope_enforcement(operator):
    allowed_entity = AttachmentEntity.objects.create(
        name='Domain Alpha', scope_code='alpha', active=True
    )
    foreign_entity = AttachmentEntity.objects.create(
        name='Domain Beta', scope_code='beta', active=True
    )

    # Seed an attachment on the foreign entity before applying the scope filter.
    seed = operator.post(
        f'/edw/api/entities/{foreign_entity.pk}/files/',
        {'file': SimpleUploadedFile('beta.pdf', _sample_pdf_bytes('beta'), content_type='application/pdf')},
        format='multipart',
    )
    assert seed.status_code == 201
    foreign_file_id = seed.json()['id']

    def alpha_only_entities(qs, request=None, view=None):
        return qs.filter(scope_code='alpha')

    with override_settings(
        EDW_REST={
            'attachments_access_mode': 'protected',
            'entity_queryset_filter': alpha_only_entities,
        }
    ):
        # Out-of-scope entity attachment is completely invisible on list, detail, download, and preview.
        list_all = operator.get('/edw/api/entities-files/')
        assert list_all.status_code == 200
        assert list_all.json() == []

        assert operator.get(f'/edw/api/entities/{foreign_entity.pk}/files/').status_code == 404
        assert operator.get(f'/edw/api/entities-files/{foreign_file_id}/download/').status_code == 404
        assert operator.get(f'/edw/api/entities-files/{foreign_file_id}/preview/').status_code == 404

        # R2: Query string cannot override nested URL entity scope.
        q_conflict = operator.get(
            f'/edw/api/entities/{allowed_entity.pk}/files/?entity={foreign_entity.pk}'
        )
        assert q_conflict.status_code == 400

        # R2: Request body cannot override nested URL entity scope.
        b_conflict = operator.post(
            f'/edw/api/entities/{allowed_entity.pk}/files/',
            {
                'entity': foreign_entity.pk,
                'file': SimpleUploadedFile('try.pdf', _sample_pdf_bytes(), content_type='application/pdf'),
            },
            format='multipart',
        )
        assert b_conflict.status_code == 400

        # Top-level endpoint also refuses attaching to an out-of-scope foreign entity.
        top_foreign = operator.post(
            '/edw/api/entities-files/',
            {
                'entity': foreign_entity.pk,
                'file': SimpleUploadedFile('try2.pdf', _sample_pdf_bytes(), content_type='application/pdf'),
            },
            format='multipart',
        )
        assert top_foreign.status_code == 400


@override_settings(
    EDW_REST={
        'attachments_access_mode': 'protected',
        'attachments_allowed_extensions': ('.pdf', '.jpg', '.jpeg', '.png', '.webp', '.docx', '.odt'),
    }
)
def test_open_word_docx_and_odt_upload_attachment_disposition_and_text_preview(operator):
    entity = AttachmentEntity.objects.create(name='Word Inspection', active=True)

    docx_bytes = _sample_docx_bytes([
        'Консультация генетика: подозрение на CDKL5-энцефалопатию.',
        'Рекомендовано ЭЭГ-видеомониторинг и секвенирование.',
    ])
    r_docx = operator.post(
        f'/edw/api/entities/{entity.pk}/files/',
        {'file': SimpleUploadedFile('consultation.docx', docx_bytes)},
        format='multipart',
    )
    assert r_docx.status_code == 201, r_docx.content
    docx_id = r_docx.json()['id']
    assert r_docx.json()['mime_type'] == (
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    )

    # Even when ?inline=1 is passed, Word documents MUST be forced to Content-Disposition: attachment.
    dl_docx = operator.get(f'/edw/api/entities/{entity.pk}/files/{docx_id}/download/?inline=1')
    assert dl_docx.status_code == 200
    assert dl_docx['Content-Disposition'].startswith('attachment;')

    prev_docx = operator.get(f'/edw/api/entities/{entity.pk}/files/{docx_id}/preview/')
    assert prev_docx.status_code == 200
    assert prev_docx.json()['preview_kind'] == 'text'
    assert 'CDKL5-энцефалопатию' in prev_docx.json()['text']

    odt_bytes = _sample_odt_bytes(['Выписка ODT: МРТ головного мозга без очаговой патологии.'])
    r_odt = operator.post(
        f'/edw/api/entities/{entity.pk}/files/',
        {'file': SimpleUploadedFile('summary.odt', odt_bytes)},
        format='multipart',
    )
    assert r_odt.status_code == 201, r_odt.content
    odt_id = r_odt.json()['id']
    assert r_odt.json()['mime_type'] == 'application/vnd.oasis.opendocument.text'
    prev_odt = operator.get(f'/edw/api/entities/{entity.pk}/files/{odt_id}/preview/')
    assert prev_odt.status_code == 200
    assert prev_odt.json()['preview_kind'] == 'text'
    assert 'МРТ головного мозга' in prev_odt.json()['text']


@override_settings(
    EDW_REST={
        'attachments_access_mode': 'protected',
        'attachments_max_upload_bytes': 2048,
        'attachments_allowed_extensions': ('.pdf', '.png', '.docx', '.odt'),
    }
)
def test_dangerous_extensions_disguised_html_bad_magic_bytes_and_oversize_rejected(operator):
    entity = AttachmentEntity.objects.create(name='Validation Entity', active=True)
    url = f'/edw/api/entities/{entity.pk}/files/'

    # 1. Dangerous XSS extensions (.html, .svg)
    assert operator.post(
        url,
        {'file': SimpleUploadedFile('xss.html', b'<html><script>alert(1)</script></html>')},
        format='multipart',
    ).status_code == 400
    assert operator.post(
        url,
        {'file': SimpleUploadedFile('xss.svg', b'<svg onload="alert(1)"/>')},
        format='multipart',
    ).status_code == 400

    # 2. HTML disguised as .pdf
    assert operator.post(
        url,
        {'file': SimpleUploadedFile('disguised.pdf', b'<html><script>alert(1)</script></html>')},
        format='multipart',
    ).status_code == 400

    # 3. Non-ZIP bytes disguised as .docx
    assert operator.post(
        url,
        {'file': SimpleUploadedFile('corrupt.docx', b'not-a-zip-container')},
        format='multipart',
    ).status_code == 400

    # 4. Oversize upload (> 2048 bytes configured in override_settings)
    big_pdf = b'%PDF-1.4\n' + (b'A' * 3000) + b'\n%%EOF'
    assert operator.post(
        url,
        {'file': SimpleUploadedFile('too_large.pdf', big_pdf)},
        format='multipart',
    ).status_code == 400


@override_settings(
    EDW_REST={
        'attachments_access_mode': 'protected',
        'attachments_use_folders': False,
        'attachments_delete_grace_seconds': 900,
        'attachments_cleanup_orphan_files_on_delete': True,
    }
)
def test_delete_grace_window_and_physical_file_cleanup(operator):
    entity = AttachmentEntity.objects.create(name='Grace Delete Entity', active=True)
    second_entity = AttachmentEntity.objects.create(name='Shared Ref Entity', active=True)

    author = User.objects.create_user(username='author-doc', password='pw')
    colleague = User.objects.create_user(username='other-doc', password='pw')

    author_client = APIClient()
    author_client.force_authenticate(user=author)
    colleague_client = APIClient()
    colleague_client.force_authenticate(user=colleague)

    # 1. Author uploads a file and deletes it within the 15-minute grace window:
    # colleague is rejected (403), author succeeds (204), and storage bytes are unlinked.
    r1 = author_client.post(
        f'/edw/api/entities/{entity.pk}/files/',
        {'file': SimpleUploadedFile('wrong_scan.pdf', _sample_pdf_bytes('wrong'), content_type='application/pdf')},
        format='multipart',
    )
    assert r1.status_code == 201, r1.content
    ef1 = EntityFile.objects.select_related('file').get(pk=r1.json()['id'])
    filer_pk1 = ef1.file_id
    abs_path1 = ef1.file.file.path
    assert os.path.exists(abs_path1)

    assert colleague_client.delete(f'/edw/api/entities/{entity.pk}/files/{ef1.pk}/').status_code == 403
    assert os.path.exists(abs_path1)

    del_ok = author_client.delete(f'/edw/api/entities/{entity.pk}/files/{ef1.pk}/')
    assert del_ok.status_code == 204
    assert not EntityFile.objects.filter(pk=ef1.pk).exists()
    assert not FilerFile.objects.filter(pk=filer_pk1).exists()
    assert not os.path.exists(abs_path1)

    # 2. Once the grace window expires (> 900s), the regular owner gets 403,
    # whereas an active superuser (operator) can still delete and wipe storage.
    r2 = author_client.post(
        f'/edw/api/entities/{entity.pk}/files/',
        {'file': SimpleUploadedFile('expired_scan.pdf', _sample_pdf_bytes('expired'), content_type='application/pdf')},
        format='multipart',
    )
    assert r2.status_code == 201
    ef2 = EntityFile.objects.select_related('file').get(pk=r2.json()['id'])
    filer_pk2 = ef2.file_id
    abs_path2 = ef2.file.file.path
    FilerFile.objects.filter(pk=filer_pk2).update(
        uploaded_at=timezone.now() - timedelta(seconds=905)
    )

    assert author_client.delete(f'/edw/api/entities/{entity.pk}/files/{ef2.pk}/').status_code == 403
    assert os.path.exists(abs_path2)

    root_del = operator.delete(f'/edw/api/entities/{entity.pk}/files/{ef2.pk}/')
    assert root_del.status_code == 204
    assert not EntityFile.objects.filter(pk=ef2.pk).exists()
    assert not FilerFile.objects.filter(pk=filer_pk2).exists()
    assert not os.path.exists(abs_path2)

    # 3. Shared filer.File across two EntityFile rows is NOT physically deleted
    # until the final reference is removed.
    r3 = author_client.post(
        f'/edw/api/entities/{entity.pk}/files/',
        {'file': SimpleUploadedFile('shared.pdf', _sample_pdf_bytes('shared'), content_type='application/pdf')},
        format='multipart',
    )
    assert r3.status_code == 201
    ef3_a = EntityFile.objects.select_related('file').get(pk=r3.json()['id'])
    ef3_b = EntityFile.objects.create(entity=second_entity, file=ef3_a.file, order=1)
    shared_filer_pk = ef3_a.file_id
    abs_path3 = ef3_a.file.file.path

    assert author_client.delete(f'/edw/api/entities/{entity.pk}/files/{ef3_a.pk}/').status_code == 204
    assert FilerFile.objects.filter(pk=shared_filer_pk).exists()
    assert os.path.exists(abs_path3)

    assert author_client.delete(f'/edw/api/entities/{second_entity.pk}/files/{ef3_b.pk}/').status_code == 204
    assert not FilerFile.objects.filter(pk=shared_filer_pk).exists()
    assert not os.path.exists(abs_path3)
