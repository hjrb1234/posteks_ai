"""Verify access to the configured mailbox without fetching any messages."""
from contextlib import suppress
import imaplib

from server import mail_sync


_SOCKET_TIMEOUT = 10
_RESOLUTIONS = {
    'invalid_mail_configuration': 'Проверьте MAIL_IMAP_HOST и MAIL_IMAP_PORT в локальном .env.',
    'invalid_folder': 'Проверьте имя входящей папки в MAIL_INBOX_FOLDER или MAIL_MAILBOX.',
    'imap_authentication_failed': 'Проверьте имя пользователя, пароль приложения и разрешение IMAP.',
    'imap_connection_failed': 'Проверьте сеть, адрес и порт IMAP-сервера.',
    'imap_tls_failed': 'Проверьте имя сервера и доверенные сертификаты.',
    'imap_protocol_failed': 'Проверьте разрешение IMAP и доступ к входящей папке.',
    'imap_folder_unavailable': 'Проверьте доступ к входящей папке и её имя в локальном .env.',
    'mail_check_failed': 'Передайте код из support_report.json для разбора.',
}


def _record(status, code, details, *, provider_called=False, resolution=''):
    return {'id': 'mail.connection', 'status': status, 'title': 'Подключение IMAP',
            'details': details, 'resolution': resolution,
            'evidence': {'code': code, 'provider_called': provider_called,
                         'connected': status == 'pass', 'read_only': True}}


def check_imap(mode, *, imap_factory=None):
    """Log in over verified TLS and open the inbox with IMAP EXAMINE."""
    if mode == 'TEST':
        return _record('skipped', 'test_mode', 'В режиме TEST подключение к реальной почте отключено.')
    config = mail_sync.mail_config()
    if not all(config[name] for name in ('host', 'username', 'password')):
        return _record('skipped', 'missing_mail_configuration', 'Обязательные настройки IMAP отсутствуют.',
                       resolution='Заполните MAIL_IMAP_HOST, MAIL_USERNAME и MAIL_APP_PASSWORD в локальном .env.')

    client = None
    connection_attempted = False

    def bounded_factory(*args, **kwargs):
        nonlocal client, connection_attempted
        connection_attempted = True
        kwargs['timeout'] = _SOCKET_TIMEOUT
        client = (imap_factory or imaplib.IMAP4_SSL)(*args, **kwargs)
        return client

    try:
        folder = mail_sync._folder_argument(config['mailbox'])
        authenticated = mail_sync._connect(config, bounded_factory)
        try:
            status, _ = authenticated.select(folder, readonly=True)
            if status != 'OK':
                raise mail_sync.MailFailure('imap_folder_unavailable', '')
        finally:
            mail_sync._logout(authenticated)
        return _record('pass', 'imap_inbox_readable',
                       'Вход подтверждён. Входящая папка открыта только для чтения, без загрузки писем.',
                       provider_called=True)
    except Exception as error:
        code = mail_sync._failure(error).code
        if code not in _RESOLUTIONS:
            code = 'mail_check_failed'
        return _record('fail', code, 'Вход или открытие папки по IMAP не подтверждены.',
                       provider_called=connection_attempted, resolution=_RESOLUTIONS[code])
    finally:
        # imaplib.logout() can raise before closing the socket.
        if client is not None:
            with suppress(AttributeError, OSError):
                client.shutdown()
