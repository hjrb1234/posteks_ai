import hashlib
import io
from pathlib import Path
import zipfile

import pytest

from scripts import install_video_tools as installer
from server import media


@pytest.fixture
def windows_video_tools(tmp_path, monkeypatch):
    monkeypatch.setattr(media, '_IS_WINDOWS', True)
    monkeypatch.setattr(installer.platform, 'machine', lambda: 'AMD64')
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    for name in ('FFMPEG_PATH', 'FFPROBE_PATH', 'PROGRAMFILES', 'SystemDrive'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(media.shutil, 'which', lambda path: path if Path(path).is_file() else None)
    monkeypatch.setattr(media, 'ffmpeg_tool_runs', lambda path: Path(path).read_bytes() == b'executable fixture')
    return media.windows_ffmpeg_directory()


def _fake_archive():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name in ('ffmpeg.exe', 'ffprobe.exe'):
            archive.writestr(f'{installer._ARCHIVE_ROOT}/bin/{name}', b'executable fixture')
        archive.writestr('../unexpected.exe', b'not extracted')
    return buffer.getvalue()


def test_installer_verifies_archive_and_reuses_working_pair(windows_video_tools, monkeypatch):
    source = _fake_archive()
    requests = []

    def download(url, *, timeout):
        requests.append((url, timeout))
        return io.BytesIO(source)

    monkeypatch.setattr(installer, '_ARCHIVE_SHA256', hashlib.sha256(source).hexdigest())
    monkeypatch.setattr(installer.urllib.request, 'urlopen', download)
    assert installer.main() == 0
    assert installer.main() == 0
    assert [url for url, _ in requests] == [installer._ARCHIVE_URL]
    assert sorted(path.name for path in windows_video_tools.iterdir()) == ['ffmpeg.exe', 'ffprobe.exe']
    assert not list(windows_video_tools.parent.rglob('unexpected.exe'))


def test_wrong_checksum_does_not_replace_or_run_tools(windows_video_tools, monkeypatch):
    monkeypatch.setattr(installer.urllib.request, 'urlopen', lambda *args, **kwargs: io.BytesIO(_fake_archive()))
    monkeypatch.setattr(media, 'ffmpeg_tool_runs', lambda _: pytest.fail('Unverified tool executed'))
    assert installer.main() == 1
    assert not windows_video_tools.exists()


def test_broken_explicit_path_is_reported_without_installing(windows_video_tools, monkeypatch):
    monkeypatch.setenv('FFMPEG_PATH', str(windows_video_tools / 'custom-ffmpeg.exe'))
    monkeypatch.setattr(installer.urllib.request, 'urlopen', lambda *args, **kwargs: pytest.fail('Unexpected download'))
    assert installer.main() == 1
