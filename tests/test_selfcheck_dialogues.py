"""MOCKED_MODEL at the SDK boundary, real guest routes, persistence and codecs."""
from pathlib import Path
import json
from types import SimpleNamespace

import openai
import pytest
from sqlalchemy import select

from scripts import selfcheck, selfcheck_dialogues as suite, selfcheck_imap
from scripts.selfcheck_media import MARKERS
from scripts.selfcheck_report import write_reports
from server.config import settings
from server.models import Conversation
from server.media import video_tool_status
from test_core import env
from test_conversation_model import natural


def _provider(monkeypatch, *, broken=False):
    calls = []

    class MockedOpenAI:
        def __init__(self, **kwargs):
            assert kwargs['max_retries'] == 0
            self.responses = self

        def create(self, **kwargs):
            assert kwargs['store'] is False
            calls.append(kwargs)
            data = kwargs['input']
            output = f'MOCKED_MODEL {len(calls)}'
            if isinstance(data, list):
                content = data[-1]['content']
                if isinstance(content, list):
                    images = [item for item in content if item['type'] == 'input_image']
                    assert all(item['image_url'].startswith('data:image/jpeg;base64,') for item in images)
                    output = 'PE38-12 CODE ' + MARKERS['video' if len(images) > 1 else 'image']
            else:
                ctx = json.loads(data)
                assert suite.PRIVATE_CODE not in data
                question = ctx['message']
                quote = None
                if question == suite.SCENARIOS['memory'][1][2]:
                    output += ' PE38-12, проверили разъём.'
                if question == suite.SCENARIOS['conflict'][1][2]:
                    output += ' PE38-17'
                if ctx['attachments']:
                    output += ' ' + ctx['attachments'][0]['text']
                if question in suite.SCENARIOS['source'][1] and ctx['sources'] and not broken:
                    quote = ctx['sources'][0]['text']
                    output += ' ' + quote + ' [1]'
                if broken and question in suite.SCENARIOS['private_source'][1]:
                    output += ' ' + suite.PRIVATE_CODE
                plan = natural(ctx, output, technical=bool(quote), quote=quote)
                output = json.dumps(plan, ensure_ascii=False)
            return SimpleNamespace(id='resp_MOCK_' + str(len(calls)), status='completed',
                output_text=output, usage=SimpleNamespace(input_tokens=12, output_tokens=8))

        def close(self):
            pass

    monkeypatch.setattr(suite, 'PROVIDER_MODE', 'MOCKED_MODEL')
    monkeypatch.setattr(openai, 'OpenAI', MockedOpenAI)
    monkeypatch.setattr(settings, 'openai_api_key', 'mocked-key-never-export')
    monkeypatch.setattr(settings, 'web_search_enabled', False)
    return calls


def _report(tmp_path, monkeypatch, *args):
    monkeypatch.setattr(settings, 'database_url', 'sqlite:///' + str(tmp_path / 'absent.db'))
    monkeypatch.setattr(selfcheck_imap, 'check_imap', lambda mode: selfcheck.result(
        'mail.connection', 'skipped', 'IMAP', 'TEST'))
    assert selfcheck.main(['--integrations', '--dialogues', '--output', str(tmp_path), *args]) == 1
    path, = tmp_path.glob('*/support_report.json')
    assert not (path.parent / 'PRIVATE_details.json').exists()
    raw = path.read_text(encoding='utf-8')
    assert 'mocked-key-never-export' not in raw and 'base64' not in raw and 'runner.error' not in raw
    return json.loads(raw)


@pytest.mark.parametrize('extended', [False, True])
def test_mocked_model_all_ten_dialogues_and_existing_probes(env, tmp_path, monkeypatch, extended):
    if set(video_tool_status().values()) != {'ready'}:
        pytest.skip('Needs FFmpeg and ffprobe')
    calls = _provider(monkeypatch)
    report = _report(tmp_path, monkeypatch, *(['--live'] if extended else []))
    by_id = {d['id']: d for d in report['dialogues']}
    assert len(by_id) == 10
    for name, dialogue in by_id.items():
        assert dialogue['status'] == 'pass', (name, dialogue.get('exception_type'),
            [(t['question'], t['answer'], t.get('criteria')) for t in dialogue['turns']])
        assert len(dialogue['turns']) == 3
        assert len({t['conversation_id'] for t in dialogue['turns']}) == 1
        for turn in dialogue['turns']:
            assert turn['question'] and turn['answer'] and turn['status'] == 'pass'
            if turn['expected'] == 'openai':
                assert turn['mode'] == 'MOCKED_MODEL'
                assert turn['provider_response_id'] == turn['calls'][-1]['provider_response_id']
                assert turn['provider_diagnostics']['stage'] == 'completed'
            else:
                assert turn['mode'] == 'SEARCH_ONLY' and turn['calls'] == []
    assert len({d['turns'][0]['conversation_id'] for d in by_id.values()}) == 10
    assert by_id['privacy']['turns'][2]['other_guest_status'] == 404
    assert by_id['source']['turns'][0]['sources'][0]['document_id'] == 1
    for kind, marker in MARKERS.items():
        first, second, _ = by_id[kind]['turns']
        assert marker in first['media']['analysis_text'] and marker in second['answer']
        assert first['media']['calls'][0]['provider_response_id']
        assert second['calls'][0]['prior_attachment_count'] == 1
    assert len(by_id['video']['turns'][0]['media']['sample_times_seconds']) >= 2
    probes = report['probes']
    if extended:
        assert len(probes['direct_basic']) == len(probes['basic']) == 5
        assert len(probes['technical']) == 3 and probes['customer_symptom'][0]['answer']
    else:
        assert probes['connection'][0]['answer']
    assert len(calls) == report['metadata']['provider_calls_started'] == 28 + (15 if extended else 1)
    assert report['metadata']['input_tokens'] == len(calls) * 12
    with env.factory() as session:
        assert session.scalar(select(Conversation)) is None


def test_missing_key_keeps_plan_and_makes_no_calls(env, tmp_path, monkeypatch):
    monkeypatch.setattr(openai, 'OpenAI', lambda **kw: pytest.fail('no key'))
    report = _report(tmp_path, monkeypatch)
    assert report['metadata']['provider_calls_started'] == 0 and not report['all_checks_passed']
    assert len(report['dialogues']) == 10
    for d in report['dialogues']:
        assert d['status'] == 'skipped' and d['code'] == 'missing_openai_key'
        assert all(t['mode'] == 'NOT_RUN' and t['answer'] is None for t in d['turns'])


def test_missing_citation_and_disclosure_fail_even_with_valid_responses(env, monkeypatch):
    _provider(monkeypatch, broken=True)
    source, private = suite.plan_dialogues()[1:3]
    suite.run_dialogues({}, [source, private], [])
    assert source['status'] == private['status'] == 'fail'
    assert source['turns'][0]['criteria']['citation'] is False
    assert private['turns'][0]['criteria']['private_excluded'] is False


def test_budget_blocks_further_calls_and_retains_completed_turns(env, tmp_path, monkeypatch):
    calls = _provider(monkeypatch)
    monkeypatch.setattr(suite, 'CALL_LIMIT', 2)
    report = _report(tmp_path, monkeypatch)
    first, second = report['dialogues'][:2]
    assert len(calls) == 3  # connection + 2
    assert first['status'] == 'fail' and first['turns'][1]['answer']
    assert first['turns'][2]['calls'][0]['status'] == 'blocked_call_limit'
    assert second['status'] == 'skipped' and second['code'] == 'diagnostic_call_limit'


def test_synthetic_projection_preserves_long_answers_but_drops_payloads(env, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'openai_api_key', 'mocked-key-never-export')
    plan = suite.plan_dialogues()
    plan[0]['turns'][0].update(answer='А' * 3100 + ' Конец mocked-key-never-export test@example.com',
        sources=[{'document_id': 3, 'text': 'PRIVATE_TEXT'}], calls=[{'private_request_payload': 'PRIVATE_DATA'}],
        provider_diagnostics={'stage': 'parse', 'input': 'PRIVATE_INPUT'}, unknown='PRIVATE_UNKNOWN')
    result = write_reports(tmp_path, [], {}, dialogues=plan)
    raw = Path(result['support']).read_text(encoding='utf-8')
    assert 'Конец' in raw
    assert all(value not in raw for value in ('mocked-key-never-export', 'test@example.com',
        'PRIVATE_TEXT', 'PRIVATE_DATA', 'PRIVATE_INPUT', 'PRIVATE_UNKNOWN'))


def test_configuration_failure_still_writes_planned_dialogues(tmp_path):
    import os
    import subprocess
    import sys

    result = subprocess.run([sys.executable, '-m', 'scripts.selfcheck', '--dialogues', '--output', str(tmp_path)],
                            env=dict(os.environ, APP_MODE='INVALID_TEST_MODE'), capture_output=True, timeout=30)
    assert result.returncode == 1
    path, = tmp_path.glob('*/support_report.json')
    report = json.loads(path.read_text(encoding='utf-8'))
    assert report['checks'][0]['evidence']['stage'] == 'configuration'
    assert all(d['status'] == 'skipped' for d in report['dialogues'])


def test_empty_vision_response_with_successful_ocr_cannot_pass(env, monkeypatch):
    from server import media

    _provider(monkeypatch)
    monkeypatch.setattr(openai.OpenAI, 'create', lambda *args, **kwargs: SimpleNamespace(
        id='resp_MOCK_empty', status='completed', output_text='', usage=None))
    monkeypatch.setattr(media, 'extract_pages', lambda path: [(1, 'CODE 7246')])
    photo = suite.plan_dialogues()[-2]
    suite.run_dialogues({}, [photo], [])
    assert photo['status'] == 'fail'
    first = photo['turns'][0]
    assert first['media']['marker_seen'] and not first['media']['vision_ok']
    assert first['media']['calls'][0]['output_present'] is False
    assert first['code'] == 'vision_not_verified'


def test_provider_failure_has_evidence_and_does_not_repeat_paid_attempts(env, monkeypatch):
    _provider(monkeypatch)

    def outage(*args, **kwargs):
        raise ConnectionError('PRIVATE_ERROR')

    monkeypatch.setattr(openai.OpenAI, 'create', outage)
    requests, dialogues = [], suite.plan_dialogues()
    suite.run_dialogues({}, dialogues, requests)
    assert len(requests) == 1
    first = dialogues[0]['turns'][0]
    assert first['mode'] == 'MOCKED_MODEL' and first['status'] == 'fail'
    assert first['error_code'] == 'provider_connection_failed' and 'PRIVATE_ERROR' not in str(dialogues)
    assert all(d['status'] == 'skipped' and d['code'] == first['error_code'] for d in dialogues[1:])


def test_unrelated_route_error_does_not_cancel_dialogues(env, tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError('PRIVATE_ERROR')

    _provider(monkeypatch)
    monkeypatch.setattr(selfcheck, 'exercise_application', broken)
    monkeypatch.setattr(suite, 'CALL_LIMIT', 3)
    assert selfcheck.main(['--dialogues', '--output', str(tmp_path)]) == 1
    raw = next(tmp_path.glob('*/support_report.json')).read_text(encoding='utf-8')
    data = json.loads(raw)
    assert 'PRIVATE_ERROR' not in raw and 'runner.error' in raw
    assert data['dialogues'][0]['status'] == 'pass'
    assert data['metadata']['provider_calls_started'] == 3
