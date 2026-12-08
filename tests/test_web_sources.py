import json
from time import monotonic
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from test_conversation_model import natural, post, strict
from test_core import env
from server import web_sources


MANUAL_URL = 'https://www.veichi.com/docs/sd700.pdf'
EXCERPT = 'Er.810 — synthetic alarm description for this test.'


def context(sources=None):
    return {
        'message': 'Модель Veichi SD700. ЭНКОДЕР. PRIVATE_CLIENT_MARKER',
        'state': {'known_facts': {}, 'goal': 'Ошибка энкодера Er.810'},
        'current_turn': {'component_model': 'Veichi SD700', 'alarm_code': 'Er.810', 'web_lookup_allowed': True},
        'sources': sources or [],
    }


def test_search_uses_only_fixed_public_fields_and_prefers_matching_local_source():
    query = web_sources.manual_query(context([{'model': 'PE38-12', 'text': EXCERPT}]))
    assert query.search == 'VEICHI SD700 Er.810 encoder alarm troubleshooting'
    assert web_sources.manual_query(context([{'model': 'VEICHI SD700', 'text': EXCERPT}])) is None
    assert web_sources.manual_query(context([{'model': 'VEICHI SD7000', 'text': EXCERPT}])) == query
    assert web_sources.manual_query(context([{'model': 'VEICHI SD700', 'text': 'Synthetic index.'}])) == query


def test_external_urls_redirect_and_extract_only_allowed_document():
    domains = ('veichi.com',)
    visited = []

    def handle(request):
        visited.append(str(request.url))
        return httpx.Response(302, headers={'location': 'https://veichi.com.evil.invalid/sd700'})

    query = web_sources.manual_query(context())
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        assert web_sources._get_document(client, MANUAL_URL, domains, monotonic() + 5) is None
    assert visited == [MANUAL_URL]
    assert web_sources.official_url('https://veichi.com@localhost/sd700', domains) is None
    assert web_sources.official_url('https://veichi.com:8443/sd700', domains) is None
    assert web_sources._sources_from_document('https://veichi.com/manual?model=SD700', EXCERPT, query, monotonic() + 5) == []
    assert web_sources._sources_from_document(MANUAL_URL, EXCERPT, query, monotonic() + 5)[0]['text'] == EXCERPT


def test_pdf_evidence_keeps_the_original_page():
    import pymupdf

    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 80), 'VEICHI SD700 test manual')
        pdf.new_page().insert_text((72, 80), 'Er.810. Synthetic alarm, no service action.')
        content = pdf.tobytes()
    query = web_sources.manual_query(context())
    sources = web_sources._sources_from_document('https://veichi.com/manual.pdf', content, query, monotonic() + 5)
    assert len(sources) == 1
    assert sources[0]['page'] == 2
    assert sources[0]['text'] == 'Er.810. Synthetic alarm, no service action.'


@pytest.mark.parametrize('reject_primary', [False, True])
def test_web_source_is_grounded_and_survives_public_history(strict, monkeypatch, reject_primary):
    import openai
    from server.config import settings
    from server.models import AIUsage

    monkeypatch.setattr(settings, 'web_search_enabled', True)
    monkeypatch.setattr(settings, 'web_search_domains', 'veichi.com')
    calls = []

    class SDK:
        def __init__(self, **kwargs):
            self.responses = self

        def create(self, **kwargs):
            calls.append(kwargs)
            usage = SimpleNamespace(input_tokens=10, output_tokens=15)
            if kwargs.get('tools'):
                if reject_primary and len(calls) == 1:
                    response = httpx.Response(400, request=httpx.Request('POST', 'https://api.openai.com/v1/responses'),
                                              headers={'x-request-id': 'req_TEST_TOOLS_REJECTED'})
                    raise openai.BadRequestError('TEST: tools rejected', response=response, body={'param': 'tools'})
                return SimpleNamespace(usage=usage, output=[{
                    'type': 'web_search_call', 'status': 'completed',
                }, {
                    'type': 'message', 'content': [{'annotations': [
                        {'type': 'url_citation', 'url': MANUAL_URL},
                        {'type': 'url_citation', 'url': 'https://bad.invalid/foo'},
                    ]}],
                }])
            body = json.loads(kwargs['input'])
            assert body['web_lookup_status'] == 'found'
            assert body['sources'][0]['url'] == MANUAL_URL
            reply = natural(body, 'Описание диагностического сообщения приведено в руководстве [1].',
                            technical=True, quote=EXCERPT)
            return SimpleNamespace(status='completed', id='resp_web_fixture', output=[],
                                   output_text=json.dumps(reply), usage=usage)

        def close(self):
            pass

    def document(_client, url, _domains, _deadline):
        assert url == MANUAL_URL
        return url, EXCERPT

    monkeypatch.setattr(openai, 'OpenAI', SDK)
    monkeypatch.setattr(web_sources, '_get_document', document)
    answer = post(strict.client, 'Veichi SD700. Ошибка Er.810, нужна инструкция по энкодеру. PRIVATE_CLIENT_MARKER')
    assert answer['engine'] == 'openai'
    assert answer['message']['sources'][0]['source_type'] == 'official_web'
    assert answer['message']['sources'][0]['url'] == MANUAL_URL
    assert answer['usage'] == {'input_tokens': 20, 'output_tokens': 30}
    search_calls, generation = calls[:-1], calls[-1]
    assert len(search_calls) == (2 if reject_primary else 1)
    for call in search_calls:
        assert call['input'] == 'VEICHI SD700 Er.810 encoder alarm troubleshooting'
        assert 'PRIVATE_CLIENT_MARKER' not in json.dumps(call)
        assert call['tools'][0]['filters'] == {'allowed_domains': ['veichi.com']}
        assert call['store'] is False
    assert generation['model'] == search_calls[0]['model']
    if reject_primary:
        retry = search_calls[1]
        assert retry['model'] == 'gpt-5-mini'
        assert retry['reasoning'] == {'effort': 'low'} and retry['tool_choice'] == 'auto'
        diagnostic = answer['provider_diagnostics']
        assert diagnostic['web_lookup_model'] == retry['model']
        assert diagnostic['web_lookup_retry']['provider_error_param'] == 'tools'
        with strict.factory() as session:
            assert session.scalars(select(AIUsage.model).order_by(AIUsage.id)).all() == [
                retry['model'], generation['model'],
            ]
    history = strict.client.get('/api/conversations/' + answer['conversation_id']).json()['messages']
    assert history[-1]['sources'][0]['url'] == MANUAL_URL


def test_rejected_web_citation_keeps_safe_followup_and_public_reference(strict, monkeypatch):
    import openai
    from server.config import settings

    monkeypatch.setattr(settings, 'web_search_enabled', True)
    monkeypatch.setattr(settings, 'web_search_domains', 'veichi.com')
    calls = []

    class SDK:
        def __init__(self, **kwargs):
            self.responses = self

        def create(self, **kwargs):
            calls.append(kwargs)
            usage = SimpleNamespace(input_tokens=10, output_tokens=15)
            if kwargs.get('tools'):
                return SimpleNamespace(usage=usage, output=[{
                    'type': 'web_search_call', 'status': 'completed', 'action': {'sources': [{'url': MANUAL_URL}]},
                }])
            body = json.loads(kwargs['input'])
            assert body['sources'][0]['text'] == EXCERPT
            reply = natural(body, 'REJECTED_MODEL_TEXT [1]', technical=True, quote='UNVERIFIED_QUOTE')
            return SimpleNamespace(status='completed', id='resp_web_fixture', output=[],
                                   output_text=json.dumps(reply), usage=usage)

    monkeypatch.setattr(openai, 'OpenAI', SDK)
    monkeypatch.setattr(web_sources, '_get_document', lambda *_: (MANUAL_URL, EXCERPT))
    answer = post(strict.client, 'Во время рабочего цикла VEICHI SD700 показал Er.810. Нужна инструкция по энкодеру.')

    assert len(calls) == 3 and calls[1]['input'] == calls[2]['input']
    assert answer['engine'] == 'search_only'
    assert answer['provider_diagnostics']['citation_error'] == 'quote_not_in_source'
    assert answer['provider_diagnostics']['citation_retry']['citation_error'] == 'quote_not_in_source'
    content = answer['message']['content']
    assert 'Er.810 появился во время рабочего цикла' in content
    assert 'Передайте специалисту' in content
    assert 'REJECTED_MODEL_TEXT' not in content and 'UNVERIFIED_QUOTE' not in content
    assert 'при включении' not in content
    assert len(answer['message']['sources']) == 1
    source = answer['message']['sources'][0]
    assert source['url'] == MANUAL_URL and 'text' not in source and 'excerpt' not in source
    history = strict.client.get('/api/conversations/' + answer['conversation_id']).json()['messages']
    assert history[-1]['content'] == content
    assert history[-1]['sources'] == [source]
