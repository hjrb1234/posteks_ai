"""Generate isolated test labels and upload them through the guest attachment route."""
from __future__ import annotations

import io
from pathlib import Path
import re
import subprocess
import tempfile

from PIL import Image, ImageDraw, ImageFont

from scripts.selfcheck_report import _prose
from server import media


# The expected digits are only in the pixels, never in the filename or prompt.
MARKERS = {'image': '7246', 'video': '5381'}


def _label(code: str, light: str) -> bytes:
    image = Image.new('RGB', (640, 360), '#293440')
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((24, 24, 616, 336), radius=16, fill='#fafafa')
    draw.ellipse((290, 44, 350, 104), fill=light, outline='black', width=3)
    for y, line in ((155, 'PE38-12'), (250, f'CODE {code}')):
        draw.text((320, y), line, font=ImageFont.load_default(size=70), anchor='mm', fill='black')
    buffer = io.BytesIO()
    image.save(buffer, 'JPEG', quality=95)
    return buffer.getvalue()


def _clip() -> bytes:
    # Later frames reveal the code. A thumbnail alone cannot pass this check.
    frames = [_label('----', 'red'), _label(MARKERS['video'], 'orange'), _label(MARKERS['video'], 'green')]
    with tempfile.TemporaryDirectory(prefix='posteks-test-video-') as directory:
        path = Path(directory) / 'panel.mp4'
        subprocess.run([media._ffmpeg_binary('ffmpeg'), '-v', 'error', '-nostdin',
                        '-f', 'mjpeg', '-framerate', '5', '-i', 'pipe:0', '-an',
                        '-c:v', 'mpeg4', '-q:v', '2', '-pix_fmt', 'yuv420p', str(path)],
                       input=b''.join(frame * 5 for frame in frames), stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True, timeout=15)
        return path.read_bytes()


def upload_media(client, kind: str, conversation_id: str | None = None) -> tuple[str | None, dict]:
    """Return a private ID for /api/chat and separate, shareable synthetic evidence.

    HTTP and processing status, engine, extracted text, sampling details and
    marker recognition are independent. Verify the provider call separately.
    """
    marker = MARKERS[kind]
    evidence = {'kind': kind, 'http_status': None, 'processing_status': 'failed',
                'received': False, 'content_processed': False, 'analysis_text': '',
                'marker_seen': False, 'vision_ok': False}
    try:
        file = (('plate.jpg', _label(marker, 'green'), 'image/jpeg') if kind == 'image'
                else ('panel.mp4', _clip(), 'video/mp4'))
    except media.FFmpegToolError as exc:
        return None, {**evidence, 'processing_error_code': 'ffmpeg_' + exc.reason}
    except (OSError, subprocess.SubprocessError) as exc:
        return None, {**evidence, 'processing_error_code': 'fixture_' + type(exc).__name__}

    response = client.post('/api/attachments', files={'file': file},
                           data={'conversation_id': conversation_id} if conversation_id else {})
    evidence['http_status'] = response.status_code
    if response.status_code != 200:
        return None, {**evidence, 'processing_error_code': 'upload_failed'}
    result = response.json()
    evidence.update({key: result.get(key) for key in ('received', 'processing_status', 'processing_error_code',
                                                     'content_processed', 'engine', 'analysis_kind')})
    text = _prose(result.get('analysis_text'), 12000)
    seen = bool(re.search(rf'(?<!\d){marker}(?!\d)', text))
    ok = (result.get('kind') == kind and result.get('received') is True and result.get('content_processed') is True
          and result.get('processing_status') == 'processed' and result.get('engine') == 'openai_vision' and seen)
    if kind == 'video':
        video = result.get('video') or {}
        samples = video.get('sample_times_seconds') or []
        evidence.update(sample_times_seconds=samples, audio_analyzed=video.get('audio_analyzed'))
        ok = (ok and result.get('analysis_kind') == 'sampled_video_frames'
              and len(samples) >= 2 and video.get('audio_analyzed') is False)
    evidence.update(analysis_text=text, marker_seen=seen, vision_ok=ok)
    return result.get('id'), evidence
