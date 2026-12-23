"""Use real uploads and codecs, substituting only the paid vision/OCR results."""
import io
import json

from PIL import Image
import pytest

from test_core import env
from scripts.selfcheck_media import MARKERS, upload_media
from server import media
from server.config import settings


def test_synthetic_photo_upload_and_memory_link(env, monkeypatch):
    def observe(session, data, mime):
        image = Image.open(io.BytesIO(data))
        assert mime == 'image/jpeg' and image.format == 'JPEG'
        assert image.size == (640, 360) and not image.getexif()
        return 'PE38-12 CODE 7246. PASSWORD=private-test-value'

    monkeypatch.setattr(media, '_image_observations', observe)
    with monkeypatch.context() as patch:
        patch.setattr(settings, 'openai_api_key', 'mocked')
        identifier, evidence = upload_media(env.client, 'image')
    assert identifier and evidence['vision_ok'] and evidence['marker_seen']
    assert MARKERS['image'] in evidence['analysis_text']
    report = json.dumps(evidence)
    assert identifier not in report and 'private-test-value' not in report and 'base64' not in report
    response = env.client.post('/api/chat', json={'message': 'Модель на шильдике?', 'attachment_ids': [identifier]})
    history = env.client.get('/api/conversations/' + response.json()['conversation_id']).json()
    assert history['messages'][0]['attachments'][0]['id'] == identifier


def test_ocr_and_failed_upload_do_not_count_as_vision(env, monkeypatch):
    monkeypatch.setattr(media, 'extract_pages', lambda path: [(1, 'CODE 7246')])
    identifier, evidence = upload_media(env.client, 'image')
    assert identifier and evidence['marker_seen'] and evidence['engine'] == 'ocr'
    assert evidence['content_processed'] and not evidence['vision_ok']
    identifier, evidence = upload_media(env.client, 'image', 'unknown')
    assert identifier is None and evidence['http_status'] == 404 and not evidence['vision_ok']


def test_clip_generation_failure_returns_safe_diagnostics(env, monkeypatch):
    monkeypatch.setenv('FFMPEG_PATH', str(env.tmp_path / 'missing-ffmpeg'))
    identifier, evidence = upload_media(env.client, 'video')
    assert identifier is None and evidence['processing_error_code'] == 'ffmpeg_configuration'
    assert not evidence['vision_ok'] and 'missing-ffmpeg' not in json.dumps(evidence)


def test_video_upload_checks_later_frames_and_code(env, monkeypatch):
    if set(media.video_tool_status().values()) != {'ready'}:
        pytest.skip('Real FFmpeg and ffprobe required')

    def observe(session, frames):
        first, last = (Image.open(io.BytesIO(data)).getpixel((480, 112))
                       for _, data in (frames[0], frames[-1]))
        assert first[0] > first[1] and last[1] > last[0]
        return 'На последних кадрах PE38-12 CODE 5381.'

    monkeypatch.setattr(settings, 'openai_api_key', 'mocked')
    monkeypatch.setattr(media, '_video_observations', observe)
    identifier, evidence = upload_media(env.client, 'video')
    assert identifier and evidence['vision_ok'] and evidence['analysis_kind'] == 'sampled_video_frames'
    assert len(evidence['sample_times_seconds']) >= 2 and evidence['audio_analyzed'] is False
    assert MARKERS['video'] in evidence['analysis_text']
    monkeypatch.setattr(media, '_video_observations', lambda *_: 'Код 53812')
    _, wrong = upload_media(env.client, 'video')
    assert wrong['content_processed'] and not wrong['marker_seen'] and not wrong['vision_ok']
