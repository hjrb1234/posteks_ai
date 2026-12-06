import imaplib
import json
import ssl

import pytest

from scripts.selfcheck_imap import check_imap


HOST = 'imap.example.invalid'
USER = 'private@example.invalid'
PASSWORD = 'fake-password-keep-out-of-reports'


@pytest.fixture
def configured_mail(monkeypatch):
    for name in ('IMAP_HOST', 'MAIL_IMAP_HOST', 'IMAP_USER', 'IMAP_USERNAME', 'MAIL_USERNAME',
                 'MAIL_ADDRESS', 'IMAP_PASSWORD', 'MAIL_APP_PASSWORD', 'IMAP_PORT',
                 'MAIL_IMAP_PORT', 'MAIL_INBOX_FOLDER', 'MAIL_MAILBOX'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('IMAP_HOST', HOST)
    monkeypatch.setenv('IMAP_USER', USER)
    monkeypatch.setenv('IMAP_PASSWORD', PASSWORD)
    monkeypatch.setenv('MAIL_IMAP_PORT', '993')
    monkeypatch.setenv('MAIL_MAILBOX', 'Test Folder')


class Mailbox:
    def __init__(self, *, reject_login=False, reject_folder=False, failed_logout=False):
        self.calls = []
        self.reject_login = reject_login
        self.reject_folder = reject_folder
        self.failed_logout = failed_logout

    def connect(self, host, port, *, ssl_context, timeout):
        assert (host, port) == (HOST, 993)
        assert ssl_context.verify_mode == ssl.CERT_REQUIRED and ssl_context.check_hostname
        assert 0 < timeout <= 12
        self.calls.append('connect')
        return self

    def login(self, username, password):
        assert (username, password) == (USER, PASSWORD)
        self.calls.append('login')
        if self.reject_login:
            raise imaplib.IMAP4.error(f'{USER}: {PASSWORD}')
        return 'OK', []

    def select(self, folder, *, readonly):
        assert folder == '"Test Folder"' and readonly is True
        self.calls.append('examine')
        return ('NO', [PASSWORD.encode()]) if self.reject_folder else ('OK', [b'0'])

    def logout(self):
        self.calls.append('logout')
        if self.failed_logout:
            raise TimeoutError(PASSWORD)

    def shutdown(self):
        self.calls.append('shutdown')


@pytest.mark.parametrize(('options', 'status', 'code', 'authenticated'), [
    ({}, 'pass', 'imap_inbox_readable', True),
    ({'reject_login': True}, 'fail', 'imap_authentication_failed', False),
    ({'reject_folder': True}, 'fail', 'imap_folder_unavailable', True),
    ({'failed_logout': True}, 'pass', 'imap_inbox_readable', True),
])
def test_imap_only_checks_login_and_read_only_inbox(configured_mail, options, status, code, authenticated):
    mailbox = Mailbox(**options)
    record = check_imap('SAFE', imap_factory=mailbox.connect)
    assert record['status'] == status
    assert record['evidence']['code'] == code
    assert record['evidence']['provider_called'] is True
    assert mailbox.calls == ['connect', 'login'] + (['examine'] if authenticated else []) + ['logout', 'shutdown']
    report = json.dumps(record)
    assert all(value not in report for value in (HOST, USER, PASSWORD, 'Test Folder'))


@pytest.mark.parametrize(('mode', 'missing_password', 'code'), [
    ('TEST', False, 'test_mode'),
    ('SAFE', True, 'missing_mail_configuration'),
])
def test_imap_skips_without_connecting(configured_mail, monkeypatch, mode, missing_password, code):
    if missing_password:
        monkeypatch.delenv('IMAP_PASSWORD')
    record = check_imap(mode, imap_factory=lambda *a, **kw: pytest.fail('Unexpected IMAP connection'))
    assert record['status'] == 'skipped' and record['evidence']['code'] == code
    assert record['evidence']['provider_called'] is False


@pytest.mark.parametrize(('error', 'code'), [
    (TimeoutError(HOST), 'imap_connection_failed'),
    (ssl.SSLCertVerificationError(HOST), 'imap_tls_failed'),
])
def test_imap_connection_failure_is_sanitized(configured_mail, error, code):
    def fail(*args, **kwargs):
        raise error

    record = check_imap('SAFE', imap_factory=fail)
    assert record['status'] == 'fail' and record['evidence']['code'] == code
    assert record['evidence']['provider_called'] is True
    assert HOST not in json.dumps(record)
