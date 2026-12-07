"""A recent first poll is distinct from an explicit, resumable year import."""
from datetime import datetime, timedelta, timezone
import imaplib
import ssl
import threading

import pytest
from sqlalchemy import select

from scripts.check_mail_history import check_mail_history
from scripts.selfcheck_report import safe_support_payload
from test_mail_sync import mail_app, MockIMAPServer, make_eml, run_sync


def status(context):
    with context.factory() as session:
        return context.sync.get_mail_status(session)


def test_recent_default_does_not_claim_a_year_is_loaded(mail_app):
    before = status(mail_app)
    assert before['import_window']['initial_days'] == 7
    assert before['import_window']['recommended_history_days'] == 365
    assert before['history']['status'] == 'not_started' and not before['history']['completed']
    server = MockIMAPServer({1: make_eml('<old@tests.invalid>'), 2: make_eml('<new@tests.invalid>')})
    server.internal_dates[('INBOX', 1)] = (datetime.now(timezone.utc) - timedelta(days=200)).date()
    run_sync(mail_app, server, kind='new')
    after = status(mail_app)
    assert after['stored_messages'] == 1
    assert after['history']['status'] == 'not_started' and not after['history']['completed']
    assert server.fetched_uids() == [2]


def test_one_year_job_reports_all_batches_duplicates_and_persistent_coverage(mail_app):
    server = MockIMAPServer({uid: make_eml(f'<year-{uid}@tests.invalid>') for uid in [1, 2, 3]})
    server.internal_dates[('INBOX', 1)] = (datetime.now(timezone.utc) - timedelta(days=200)).date()
    run_sync(mail_app, server, kind='new')
    first = run_sync(mail_app, server, kind='history', days=365, batch_size=1)
    history = status(mail_app)['history']
    assert history['run_id'] == first['id'] and history['days'] == 365
    assert history['processed'] == 1 and history['eligible_in_run'] == 3
    assert history['remaining'] == 2 and history['has_more']
    assert history['mailbox_messages'] == 3 and not history['completed']
    run_sync(mail_app, server, kind='history', days=365, batch_size=1, run_id=first['id'])
    run_sync(mail_app, server, kind='history', days=365, batch_size=1, run_id=first['id'])
    final = status(mail_app)
    assert final['stored_messages'] == 3
    assert final['history']['processed'] == final['history']['eligible_in_run'] == 3
    assert final['history']['remaining'] == 0 and final['history']['completed']
    assert final['history']['imported'] == 1 and final['history']['duplicates'] == 2
    with mail_app.factory() as session:
        for _ in range(25):
            session.add(mail_app.models.MailSyncRun(account_key=mail_app.sync.account_key(), kind='new', status='completed'))
        session.commit()
    # A history job must not disappear when it falls outside the 20-row log.
    assert status(mail_app)['history']['run_id'] == first['id']
    assert status(mail_app)['history']['completed']


def test_history_progress_survives_mid_batch_network_failure_and_retry(mail_app, monkeypatch):
    delays = []
    monkeypatch.setattr(mail_app.sync, 'sleep', delays.append)
    server = MockIMAPServer({uid: make_eml(f'<retry-year-{uid}@tests.invalid>') for uid in range(1, 6)})
    server.fail_once.update(('INBOX', uid) for uid in range(2, 6))
    failed = run_sync(mail_app, server, kind='history', batch_size=100)
    assert failed['status'] == 'failed'
    assert delays == [5, 15, 30]
    assert server.connections == 4  # Three reconnects in this batch, shared across UIDs.
    progress = status(mail_app)['history']
    assert progress['processed'] == 4 and progress['remaining'] == 1
    inbox_progress = next(folder for folder in progress['folders'] if folder['kind'] == 'inbox')
    assert inbox_progress['history_last_uid'] == 4
    assert inbox_progress['failure_detail'] == {'uid': 5, 'stage': 'size', 'transport_error_type': 'OSError'}
    with mail_app.factory() as session:
        report = safe_support_payload(check_mail_history(session), {})
    summary = next(check['evidence'] for check in report['checks'] if check['id'] == 'mail.history')
    assert (summary['code'], summary['uid'], summary['stage'], summary['folder_kind']) == (
        'imap_connection_failed', 5, 'size', 'inbox',
    )
    assert 'simulated temporary connection loss' not in str(report)
    completed = run_sync(mail_app, server, kind='history', batch_size=100, run_id=failed['id'])
    assert completed['status'] == 'completed' and completed['errors'] == 0
    history = status(mail_app)['history']
    assert history['completed'] and history['processed'] == 5
    assert server.fetched_uids() == [1, 2, 3, 4, 5]
    assert history['folders'][0]['failed_attempts'] == 1 or history['folders'][1]['failed_attempts'] == 1


class InterruptedSentServer(MockIMAPServer):
    def __init__(self, error, *, before_reconnect=None):
        super().__init__(inbox={1: make_eml('<inbox@tests.invalid>')},
                         sent={1434: make_eml('<sent@tests.invalid>')})
        self.error = error
        self.before_reconnect = before_reconnect
        self.clients = []
        self.aborted_session_closed = False

    def factory(self, *args, **kwargs):
        if self.connections:
            assert self.aborted_session_closed
            if self.before_reconnect:
                self.before_reconnect()
        client = super().factory(*args, **kwargs)
        self.clients.append(client)
        if self.connections == 1:
            uid_command = client.uid

            def fail_sent_size(command, *arguments):
                if command == 'fetch' and client.folder == 'Sent' and arguments[0] == '1434':
                    self.calls.append(('sent_fetch_failed',))
                    raise self.error
                return uid_command(command, *arguments)

            def shutdown():
                self.aborted_session_closed = True

            client.uid = fail_sent_size
            client.shutdown = shutdown
        return client


def test_history_reconnects_after_imap_abort_and_resumes_same_sent_uid(mail_app, monkeypatch):
    server = InterruptedSentServer(imaplib.IMAP4.abort('synthetic socket loss'))
    active_clients = []
    server.on_fetch = lambda folder, uid: active_clients.append(mail_app.sync._worker_client)
    stop = threading.Event()
    waits = []
    monkeypatch.setattr(stop, 'wait', waits.append)

    result = run_sync(mail_app, server, kind='history', stop_event=stop)

    assert result['status'] == 'completed' and result['imported'] == 2 and result['errors'] == 0
    assert waits == [5]
    assert server.connections == 2 and server.fetched_uids() == [1]
    assert server.fetched_uids('Sent') == [1434]
    assert [('select', 'Sent', True)] * 2 == [call for call in server.calls if call[:2] == ('select', 'Sent')]
    assert active_clients == server.clients
    assert server.aborted_session_closed and mail_app.sync._worker_client is None


def test_history_reconnect_rejects_changed_uidvalidity(mail_app, monkeypatch):
    monkeypatch.setattr(mail_app.sync, 'sleep', lambda delay: None)
    server = InterruptedSentServer(imaplib.IMAP4.abort('synthetic socket loss'))
    def change_mailbox_epoch():
        server.validity['Sent'] += 1
    server.before_reconnect = change_mailbox_epoch

    result = run_sync(mail_app, server, kind='history')

    assert result['status'] == 'failed' and result['error_code'] == 'imap_uidvalidity_changed'
    assert server.connections == 2 and server.fetched_uids('Sent') == []
    history = status(mail_app)['history']
    sent = next(folder for folder in history['folders'] if folder['kind'] == 'sent')
    assert sent['history_last_uid'] == 0 and sent['remaining_in_search'] == 1


def test_worker_stops_during_reconnect_before_repeating_fetch(mail_app, monkeypatch):
    stop = threading.Event()
    monkeypatch.setattr(stop, 'wait', lambda delay: None)
    server = InterruptedSentServer(imaplib.IMAP4.abort('synthetic socket loss'), before_reconnect=stop.set)

    result = run_sync(mail_app, server, kind='history', stop_event=stop)

    assert result['status'] == 'queued' and result['imported'] == 1
    assert server.connections == 2 and server.fetched_uids('Sent') == []
    assert mail_app.sync._worker_client is None


def test_worker_stops_during_retry_delay_before_opening_connection(mail_app, monkeypatch):
    stop = threading.Event()
    monkeypatch.setattr(stop, 'wait', lambda delay: stop.set())
    server = InterruptedSentServer(imaplib.IMAP4.abort('synthetic socket loss'))

    result = run_sync(mail_app, server, kind='history', stop_event=stop)

    assert result['status'] == 'queued' and result['imported'] == 1
    assert server.connections == 1 and server.fetched_uids('Sent') == []
    assert server.aborted_session_closed and mail_app.sync._worker_client is None


def test_history_caps_each_folder_batch_and_keeps_requested_size(mail_app):
    server = MockIMAPServer(
        inbox={uid: make_eml(f'<history-in-{uid}@tests.invalid>') for uid in range(1, 27)},
        sent={uid: make_eml(f'<history-sent-{uid}@tests.invalid>') for uid in range(100, 126)},
    )
    first = run_sync(mail_app, server, kind='history', batch_size=100)

    assert first['batch_size'] == 100 and first['imported'] == 50 and first['has_more']
    assert len(server.fetched_uids()) == len(server.fetched_uids('Sent')) == 25
    final = run_sync(mail_app, server, kind='history', batch_size=100, run_id=first['id'])
    assert final['imported'] == 52 and not final['has_more']
    assert server.fetched_uids() == list(range(1, 27))
    assert server.fetched_uids('Sent') == list(range(100, 126))
    assert status(mail_app)['history']['completed']


class BatchSetupFailureServer(MockIMAPServer):
    def __init__(self, stage):
        super().__init__(inbox={uid: make_eml(f'<setup-retry-{uid}@tests.invalid>') for uid in range(1, 4)})
        self.stage = stage
        self.failures = []

    def factory(self, *args, **kwargs):
        client = super().factory(*args, **kwargs)
        if not self.failures:
            return client
        error = self.failures.pop(0)
        if self.stage == 'connect':
            raise error
        method = 'uid' if self.stage == 'search' else self.stage
        operation = getattr(client, method)

        def fail_preparation(*args, **kwargs):
            if self.stage == 'search' and args[0] != 'search':
                return operation(*args, **kwargs)
            raise error

        setattr(client, method, fail_preparation)
        return client


@pytest.mark.parametrize('stage', ['connect', 'login', 'list', 'select', 'search'])
def test_history_retries_setup_disconnects_at_next_batch_without_duplicates(mail_app, monkeypatch, stage):
    delays = []
    monkeypatch.setattr(mail_app.sync, 'sleep', delays.append)
    server = BatchSetupFailureServer(stage)
    first = run_sync(mail_app, server, kind='history', batch_size=1)
    assert first['status'] == 'completed' and first['has_more'] and first['imported'] == 1
    server.failures = [imaplib.IMAP4.abort('synthetic setup disconnect') for _ in range(2)]

    final = run_sync(mail_app, server, kind='history', batch_size=2, run_id=first['id'])

    assert final['status'] == 'completed' and final['imported'] == 3 and not final['has_more']
    assert delays == [5, 15] and server.connections == 4
    assert server.fetched_uids() == [1, 2, 3]
    assert status(mail_app)['history']['completed']


@pytest.mark.parametrize(('stage', 'command', 'folder'), [
    ('list', 'LIST', None), ('select', 'EXAMINE', 'inbox'), ('search', 'UID', 'inbox'),
])
def test_batch_setup_bad_keeps_progress_and_exports_stage_without_uid(mail_app, stage, command, folder):
    server = BatchSetupFailureServer(stage)
    first = run_sync(mail_app, server, kind='history', batch_size=1)
    server.failures = [imaplib.IMAP4.error(
        f"{command} command error: BAD [b'[CLIENTBUG] private@example.invalid']"
    )]

    failed = run_sync(mail_app, server, kind='history', batch_size=2, run_id=first['id'])

    assert failed['status'] == 'failed' and failed['error_code'] == 'imap_protocol_failed'
    assert server.connections == 2 and server.fetched_uids() == [1]
    assert len(failed['progress']) == 2 and all(part.get('folder') for part in failed['progress'])
    with mail_app.factory() as session:
        report = safe_support_payload(check_mail_history(session), {})
    summary = next(check['evidence'] for check in report['checks'] if check['id'] == 'mail.history')
    assert summary['code'] == 'imap_protocol_failed' and summary['stage'] == stage
    assert summary['transport_error_type'] == 'IMAP4.error' and summary['imap_status'] == 'BAD'
    assert summary['response_code'] == 'CLIENTBUG' and summary.get('folder_kind') == folder
    assert 'uid' not in summary and 'private@example.invalid' not in str(report)
    assert summary['remaining_in_search'] == 2 and summary['stored_messages'] == 1


def test_history_stops_after_setup_reconnect_budget_is_exhausted(mail_app, monkeypatch):
    delays = []
    monkeypatch.setattr(mail_app.sync, 'sleep', delays.append)
    server = BatchSetupFailureServer('connect')
    first = run_sync(mail_app, server, kind='history', batch_size=1)
    server.failures = [imaplib.IMAP4.abort('synthetic setup disconnect') for _ in range(5)]

    failed = run_sync(mail_app, server, kind='history', batch_size=2, run_id=first['id'])

    assert failed['status'] == 'failed' and failed['error_code'] == 'imap_connection_failed'
    assert delays == [5, 15, 30] and len(server.failures) == 1
    assert failed['failure_detail'] == {'stage': 'connect', 'transport_error_type': 'IMAP4.abort'}
    assert failed['imported'] == 1 and server.fetched_uids() == [1]


@pytest.mark.parametrize(('error', 'code'), [
    (imaplib.IMAP4.error('Unexpected command response'), 'imap_protocol_failed'),
    (imaplib.IMAP4.abort('[AUTHENTICATIONFAILED] Authentication expired'), 'imap_connection_failed'),
    (imaplib.IMAP4.abort('[LIMIT] Too many requests'), 'imap_connection_failed'),
    (ssl.SSLError('Synthetic TLS error'), 'imap_tls_failed'),
])
def test_history_does_not_reconnect_after_fatal_fetch_errors(mail_app, error, code):
    server = InterruptedSentServer(error)

    result = run_sync(mail_app, server, kind='history')

    assert result['status'] == 'failed' and result['error_code'] == code
    assert server.connections == 1 and server.fetched_uids('Sent') == []


def test_scanned_history_with_skipped_mail_is_not_labelled_complete(mail_app):
    server = MockIMAPServer({1: b'oversized', 2: make_eml('<after-skip@tests.invalid>')})
    server.size_overrides[('INBOX', 1)] = 100 * 1024 * 1024
    run_sync(mail_app, server, kind='history')
    history = status(mail_app)['history']
    assert history['scanned_complete'] and not history['completed']
    assert history['status'] == 'partial' and history['errors'] == 1
    assert history['processed'] == history['eligible_in_run'] == 2
    run_sync(mail_app, server, kind='history')
    repeated = status(mail_app)['history']
    assert repeated['job_errors'] == 0 and repeated['unresolved_skips'] == 1
    assert not repeated['completed'] and repeated['status'] == 'partial'
    assert repeated['unresolved'][0]['uid'] == 1


def test_worker_drains_one_year_job_across_more_than_one_batch(mail_app, monkeypatch):
    server = MockIMAPServer({uid: make_eml(f'<worker-year-{uid}@tests.invalid>') for uid in [1, 2, 3]})
    monkeypatch.setattr(mail_app.sync.imaplib, 'IMAP4_SSL', server.factory)
    with mail_app.factory() as session:
        queued = mail_app.sync.queue_sync(session, kind='history', days=365, batch_size=1)
    class StopWhenFinished:
        stopped = False
        iterations = 0
        def is_set(self):
            return self.stopped
        def wait(self, seconds):
            self.iterations += 1
            with mail_app.factory() as session:
                run = session.get(mail_app.models.MailSyncRun, queued['id'])
                self.stopped = bool(run.status == 'completed' and not run.has_more)
            self.stopped = self.stopped or self.iterations >= 5
            return self.stopped
    signal = StopWhenFinished()
    mail_app.sync._worker_loop(signal)
    with mail_app.factory() as session:
        run = session.get(mail_app.models.MailSyncRun, queued['id'])
        assert run.status == 'completed' and run.imported == 3 and not run.has_more
        assert session.query(mail_app.models.MailSyncRun).count() == 1
    assert signal.iterations == 3 and server.fetched_uids() == [1, 2, 3]
    assert status(mail_app)['history']['completed']
