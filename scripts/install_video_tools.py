"""Install the pinned Gyan FFmpeg tools for the current Windows user."""
import hashlib
import platform
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from server import media


_RELEASE = media.WINDOWS_FFMPEG_VERSION
_ARCHIVE_ROOT = f'ffmpeg-{_RELEASE}-essentials_build'
_ARCHIVE_URL = f'https://github.com/GyanD/codexffmpeg/releases/download/{_RELEASE}/{_ARCHIVE_ROOT}.zip'
# Microsoft WinGet manifest for Gyan.FFmpeg.Essentials 8.1.1.
_ARCHIVE_SHA256 = '6f58ce889f59c311410f7d2b18895b33c03456463486f3b1ebc93d97a0f54541'
_MAX_ARCHIVE_BYTES = 160 * 1024 * 1024
_TOOLS = ('ffmpeg.exe', 'ffprobe.exe')


def _download_archive(path: Path):
    digest = hashlib.sha256()
    total = 0
    with urllib.request.urlopen(_ARCHIVE_URL, timeout=30) as response, path.open('xb') as output:
        while chunk := response.read(1024 * 1024):
            total += len(chunk)
            if total > _MAX_ARCHIVE_BYTES:
                raise media.FFmpegToolError('archive_size', 'Размер архива FFmpeg превысил допустимый.')
            output.write(chunk)
            digest.update(chunk)
    if digest.hexdigest() != _ARCHIVE_SHA256:
        raise media.FFmpegToolError('archive_checksum', 'Не совпал SHA-256 архива FFmpeg.')


def _extract_tools(archive_path: Path, destination: Path):
    with zipfile.ZipFile(archive_path) as archive:
        for name in _TOOLS:
            with archive.open(f'{_ARCHIVE_ROOT}/bin/{name}') as source, (destination / name).open('xb') as target:
                shutil.copyfileobj(source, target)


def _install_tools(destination: Path):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='install-', dir=destination.parent) as temporary:
        staged = Path(temporary)
        archive = staged / 'ffmpeg.zip'
        _download_archive(archive)
        _extract_tools(archive, staged)
        if not all(media.ffmpeg_tool_runs(staged / name) for name in _TOOLS):
            raise media.FFmpegToolError('unusable', 'Проверенный архив получен, но Windows не смогла запустить обе программы.')
        destination.mkdir(exist_ok=True)
        for name in _TOOLS:
            (staged / name).replace(destination / name)


def main():
    status = media.video_tool_status()
    if all(state == 'ready' for state in status.values()):
        print('FFmpeg и ffprobe уже доступны.')
        return 0
    if any(state != 'ready' and media._configured_ffmpeg_tool(tool) for tool, state in status.items()):
        print('Проверьте заданные в .env пути FFMPEG_PATH и FFPROBE_PATH.')
        return 1
    destination = media.windows_ffmpeg_directory()
    if destination is None or platform.machine().lower() not in {'amd64', 'x86_64'}:
        print('Автоматическая установка FFmpeg доступна для Windows x64 с LOCALAPPDATA.')
        return 1
    print(f'Загрузка FFmpeg и ffprobe {_RELEASE}. Проверяем SHA-256 архива перед запуском.')
    try:
        _install_tools(destination)
    except media.FFmpegToolError as exc:
        print(exc)
        return 1
    except (OSError, zipfile.BadZipFile, KeyError) as exc:
        print(f'Не удалось подготовить FFmpeg и ffprobe ({type(exc).__name__}). Проверьте сеть и доступ к LOCALAPPDATA.')
        return 1
    if not all(state == 'ready' for state in media.video_tool_status().values()):
        print('Не удалось запустить FFmpeg и ffprobe после установки.')
        return 1
    print('FFmpeg и ffprobe установлены и запущены для проверки.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
