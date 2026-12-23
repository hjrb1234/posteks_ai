"""One-click local diagnostics. Working data is read, never migrated or imported.

Integration probes use the configured provider and read-only IMAP. File
uploads and conversations run through actual routes in a disposable database.
Reports distinguish a returned answer, a deterministic check and a skipped test;
they are not an engineering certification of generated recommendations.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version, PackageNotFoundError
import json
import os
from pathlib import Path
import re
import sqlite3
import shutil
import secrets
from collections import Counter
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
CUSTOMER_SYMPTOM = ('Периодически привод останавливается после захвата брикетов. Как будто чего-то ждёт. '
    'После ручного перемещения и сброса запуска машина снова работает. Какие сведения нужны для безопасной диагностики?')
WEB_PROBE = ('Veichi SD700. Где найти официальное руководство по эксплуатации этой модели? '
             'Приведи короткую дословную цитату из руководства на языке оригинала.')
WEB_PROBE_CALL_LIMIT = 4  # Two search attempts and up to two generations.


def result(identifier, status, title, details, evidence=None, resolution=''):
    return {'id': identifier, 'status': status, 'title': title, 'details': details,
            'evidence': evidence or {}, 'resolution': resolution}


def check_citation_validation():
    from types import SimpleNamespace
    from server.ai import ProviderResponseFailure, _validate_citations
    from server.orchestrator import TechnicalClaim

    source = 'Контрольная\nстрока из теста.'
    claim = TechnicalClaim(source_index=1, quote='Контрольная строка из теста.', text='Контрольная строка')
    plan = SimpleNamespace(technical_claims=[claim])
    sources = [{'text': source}]
    rejection = None
    restored = False
    try:
        _validate_citations(plan, sources)
        restored = claim.quote == source and claim.text == 'Контрольная\nстрока'
        claim.text = 'Выдуманное утверждение'
        _validate_citations(plan, sources)
    except ProviderResponseFailure as exc:
        rejection = exc.details.get('citation_error')
    passed = restored and rejection == 'claim_not_in_quote'
    return result('citation.validation', 'pass' if passed else 'fail', 'Проверка цитат',
        'Искусственная цитата проверяет восстановление переносов строк и отклонение неподтверждённого утверждения. Запроса к модели нет.',
        {'citation_error': rejection}, '' if passed else 'Передайте support_report.json для разбора проверки цитат.')


@contextmanager
def working_database():
    """Use a separate read-only connection, including when start.bat is running."""
    from server.config import settings
    from sqlalchemy.engine import make_url
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    url = make_url(settings.database_url)
    if url.get_backend_name() != 'sqlite' or not url.database or not Path(url.database).is_file():
        yield None
        return
    path = Path(url.database).resolve()
    engine = create_engine('sqlite://', creator=lambda: sqlite3.connect(
        path.as_uri() + '?mode=ro', uri=True, check_same_thread=False, timeout=5))
    try:
        with Session(engine, expire_on_commit=False) as session:
            yield session
    finally:
        engine.dispose()


def local_checks(session):
    from sqlalchemy import select, func, text
    from server.config import settings
    from server.models import Document, AppSetting
    from server.workflows import VerifiedSolution
    from server.source_access import can_use_for_answer
    from server.ocr import diagnostic
    from server.media import VIDEO_TOOL_SETUP, video_tool_status
    checks, material = [], None
    index = ROOT / 'frontend/dist/index.html'
    assets = re.findall(r'(?:src|href)="(/assets/[^"?#]+)', index.read_text(encoding='utf-8')) if index.is_file() else []
    assets_ok = bool(assets) and all((ROOT/'frontend/dist'/name.lstrip('/')).is_file() for name in assets)
    checks.append(result('files.frontend', 'pass' if assets_ok else 'fail', 'Файлы интерфейса',
        'Проверены HTML и указанные в нём собранные JS/CSS.', {'checked': len(assets)},
        '' if assets_ok else 'Обновите программные файлы целиком и повторите install.bat.'))
    ocr = diagnostic()
    checks.append(result('files.ocr', 'pass' if ocr['available'] else 'warn', 'Распознавание сканов',
        'Проверены запуск Tesseract и языки rus/eng; текстовые PDF обрабатываются независимо от OCR.',
        {'code': ocr.get('code'), 'available': ocr['available']},
        '' if ocr['available'] else 'Укажите TESSERACT_CMD и выполните python -m scripts.install_ocr из виртуальной среды.'))
    video_status = video_tool_status()
    video_codes = [f'{tool}_{state}' for tool, state in video_status.items() if state != 'ready']
    video_ok = not video_codes
    checks.append(result('files.video_tools', 'pass' if video_ok else 'warn', 'Средства обработки видео',
        'Проверен локальный запуск FFmpeg и ffprobe без чтения видео.',
        {'available': video_ok, 'ffmpeg_available': video_status['ffmpeg'] == 'ready',
         'ffprobe_available': video_status['ffprobe'] == 'ready', 'code': next(iter(video_codes), None)},
        '' if video_ok else VIDEO_TOOL_SETUP))
    if session is None:
        checks.append(result('database.read', 'fail', 'Рабочая база', 'Существующая SQLite не найдена или выбран иной тип БД.',
            resolution='Проверьте DATABASE_URL и STORAGE_DIR. Тест не создаёт пустую базу вместо рабочей.'))
        return checks, material
    integrity = session.execute(text('PRAGMA quick_check(1)')).scalar()
    checks.append(result('database.read', 'pass' if integrity == 'ok' else 'fail', 'Чтение и целостность рабочей базы',
        'Открыта отдельная SQLite в режиме только чтения. Миграции и исправления не выполнялись.', {'complete': integrity == 'ok'}))
    docs = list(session.scalars(select(Document).where(Document.deleted.is_(False))))
    indexed = sum(d.status == 'indexed' for d in docs)
    errors = sum(d.status == 'error' for d in docs)
    checks.append(result('knowledge.index', 'fail' if not docs or errors else 'pass' if indexed == len(docs) else 'warn',
        'Документы и поисковый индекс', 'Проверены реальные записи; очередь, ошибки и готовый индекс различаются.',
        {'total': len(docs), 'indexed': indexed, 'errors': errors},
        'При ошибках проверьте оригинал и OCR, затем повторите обработку документа в базе знаний.'))
    allowed = sum(can_use_for_answer(d) for d in docs)
    checks.append(result('knowledge.client_access', 'pass' if allowed else 'warn', 'Знания для клиентских ответов',
        'Оригиналы могут оставаться закрытыми; разрешение на ответы задаётся отдельно.', {'total': allowed},
        '' if allowed else 'Администратор должен разрешить ответы по нужным техническим руководствам. Обычный разговор не требует документов.'))
    missing, checked, total_bytes = 0, 0, 0
    candidates = []
    for doc in sorted(docs, key=lambda d: (not can_use_for_answer(d), not bool(d.models), d.size_bytes, d.id)):
        path = (settings.documents_dir / doc.storage_name).resolve()
        if path.parent != settings.documents_dir.resolve() or not path.is_file() or path.is_symlink():
            missing += 1
            continue
        if checked < 100 and total_bytes + path.stat().st_size <= 256*1024*1024:
            checked += 1; total_bytes += path.stat().st_size
            if hashlib.sha256(path.read_bytes()).hexdigest() != doc.sha256:
                missing += 1
                continue
        if doc.status == 'indexed' and doc.models and path.suffix.lower() in {'.pdf', '.txt', '.md'} and path.stat().st_size <= settings.max_file_bytes:
            candidates.append({'path': path, 'filename': doc.filename, 'model': doc.models[0], 'document_id': doc.id})
    material = candidates[0] if candidates else None
    checks.append(result('files.originals', 'fail' if missing else 'pass' if checked == len(docs) else 'warn',
        'Оригиналы и контрольные суммы', 'Наличие проверено по реальному хранилищу; SHA-256 ограничен 100 файлами и 256 МиБ за запуск.',
        {'total': len(docs), 'checked': checked, 'missing': missing},
        'При пропусках восстановите соответствующие оригиналы из резервной копии; рабочая БД тестом не менялась.'))
    verified = session.scalar(select(func.count()).select_from(VerifiedSolution).where(VerifiedSolution.status == 'VERIFIED')) or 0
    checks.append(result('knowledge.verified_cases', 'pass' if verified else 'warn', 'Подтверждённые решения',
        'Архивные письма и собственные ответы ИИ не считаются проверенными решениями.', {'total': verified},
        '' if verified else 'Сохраните подходящий случай как кандидат и проверьте его сотрудником перед использованием.'))
    return checks, material


def evaluate_turns(name, rows, contexts, *, expected_turns=None):
    """Evaluate observable transport and errors, not pretend to grade all semantics."""
    expected_turns = len(rows) if expected_turns is None else expected_turns
    succeeded = [r for r in rows if r.get('engine') == 'openai' and r.get('provider_response_id') and r.get('response')
                 and 200 <= r.get('http_status', 200) < 300]
    first_failed = next((r for r in rows if r not in succeeded), None)
    diagnostics = (first_failed or rows[-1] if rows else {}).get('provider_diagnostics') or {}
    evidence = {'expected_turns': expected_turns, 'successful_turns': len(succeeded), **diagnostics}
    if first_failed:
        error = first_failed.get('error_detail') or {}
        return [result('model.' + name, 'fail', 'Диалог: ' + name,
            error.get('message') or 'Приложение не получило пригодный ответ модели; HTTP 200 сам по себе не означает успех.',
            evidence, 'Смотрите этап, код и тип ошибки в отчёте для поддержки. Повторять все вопросы вручную не нужно.')]
    ids = {r.get('conversation_id') for r in rows}
    state_ok = len(rows) == expected_turns and len(ids) == 1 and None not in ids
    history_ok = len(contexts) == len(rows) and all(
        c.get('current_message') == r['input'] and c.get('history_items') == index*2
        for index, (c, r) in enumerate(zip(contexts, rows)))
    messages = [str(r.get('response') or '').strip() for r in rows]
    repeated = len([m for m in messages if len(m) >= 80]) != len(set(m for m in messages if len(m) >= 80))
    checks = [result('model.'+name, 'pass' if state_ok and history_ok else 'fail', 'Диалог: '+name,
        'Проверены настоящий вызов модели, новые сообщения, история и сохранение одного диалога.', evidence,
        '' if state_ok and history_ok else 'История или идентификатор диалога не совпали с ожидаемой последовательностью.')]
    if repeated:
        checks.append(result('model.'+name+'.repeat', 'warn', 'Дословный повтор ответа',
            'На разные реплики получен одинаковый длинный текст. Это повод проверить содержательный диалог, а не доказательство исправности.'))
    return checks


def application_turns(client, recorder, name, messages):
    cid, rows = None, []
    recorder.path = 'application'
    for number, message in enumerate(messages, 1):
        recorder.turn = name + ':' + str(number)
        start = len(recorder.requests)
        response = client.post('/api/chat', json={'message': message, **({'conversation_id': cid} if cid else {})})
        body = response.json() if response.headers.get('content-type', '').startswith('application/json') else {}
        cid = body.get('conversation_id', cid)
        rows.append({'input': message, 'response': body.get('message', {}).get('content'),
            'http_status': response.status_code, 'conversation_id': cid, 'engine': body.get('engine'),
            'model': body.get('model'), 'request_id': body.get('request_id'), 'calls': recorder.requests[start:],
            'error_code': (body.get('error') or {}).get('code'),
            'provider_response_id': body.get('provider_response_id'), 'provider_diagnostics': body.get('provider_diagnostics'),
            'error_detail': body.get('error'), 'state': body.get('state'),
            'sources': body.get('message', {}).get('sources', [])})
        if body.get('engine') != 'openai':
            break  # One failed stage is enough; do not repeat paid failures.
    return rows


def check_web_answer(row=None, *, call_limit_reached=False):
    diagnostic = (row.get('provider_diagnostics') or {}) if row else {}
    title = 'Ответ с официальным источником'
    if diagnostic.get('web_lookup_status') != 'found':
        return result('web.answer', 'skipped', title, 'Для проверки ответа нужна найденная выдержка.')

    sources = sum(source.get('source_type') == 'official_web' and bool(source.get('url') and source.get('text'))
                  for source in row['sources'])
    evidence = {'http_status': row['http_status'], 'source_count': sources, 'provider_diagnostics': diagnostic}
    if call_limit_reached:
        return result('web.answer', 'fail', title, 'Проверка исчерпала лимит вызовов до завершения ответа.',
                      {**evidence, 'code': 'diagnostic_call_limit'}, 'Передайте support_report.json для разбора.')
    if (not 200 <= row['http_status'] < 300 or row['engine'] != 'openai'
            or not row['provider_response_id'] or not row['response']):
        return result('web.answer', 'fail', title, 'Источник найден, но приложение не приняло итоговый ответ.',
                      evidence, 'Передайте support_report.json с этапом и кодом ошибки.')
    if not sources:
        return result('web.answer', 'warn', title, 'Модель ответила, но в ответе нет принятой выдержки из официального источника.',
                      evidence, 'Для разбора результата передайте support_report.json.')
    return result('web.answer', 'pass', title, 'Приложение приняло ответ с проверенной выдержкой из официального источника.',
                  evidence)


def probe_integrations(models, *, check_model, probes=None):
    """Use separate synthetic chats so plain generation and web lookup have separate outcomes."""
    import openai
    from server.config import settings
    from server.web_sources import official_domains
    from scripts.dialogue_diagnostics import ProviderRecorder, isolated_application

    checks = []
    recorder = ProviderRecorder(live=True, limit=WEB_PROBE_CALL_LIMIT + int(check_model))
    if not settings.openai_api_key:
        if check_model:
            checks.append(result('model.connection', 'skipped', 'OpenAI', 'Ключ OpenAI отсутствует.',
                                 {'code': 'missing_openai_key'}))
        checks.append(result('web.lookup', 'skipped', 'Веб-поиск', 'Ключ OpenAI отсутствует.',
                             {'code': 'missing_openai_key'}))
        checks.append(check_web_answer())
        return checks, recorder

    web_enabled = settings.web_search_enabled and bool(official_domains())
    with patch.object(openai, 'OpenAI', recorder.wrap_constructor(openai.OpenAI)):
        with isolated_application(live=True, recorder=recorder, configured_models=models) as (client, _):
            if check_model:
                row, = application_turns(client, recorder, 'connection', ['Здравствуйте!'])
                if probes is not None:
                    probes['connection'] = [row]
                passed = (row['http_status'] == 200 and row['engine'] == 'openai'
                          and bool(row['provider_response_id'] and row['response']))
                checks.append(result('model.connection', 'pass' if passed else 'fail', 'OpenAI',
                    'Приложение приняло ответ модели на тестовую реплику.' if passed
                    else 'Приложение не получило пригодный ответ OpenAI на тестовую реплику.',
                    {'http_status': row['http_status'], **(row['provider_diagnostics'] or {})},
                    '' if passed else 'Проверьте код и этап ошибки в технических сведениях.'))
            if web_enabled:
                row, = application_turns(client, recorder, 'web', [WEB_PROBE])
                if probes is not None:
                    probes['web'] = [row]
                diagnostic = row['provider_diagnostics'] or {}
                status = diagnostic.get('web_lookup_status')
                details = {
                    'found': ('pass', 'Приложение прочитало подходящую выдержку с разрешённого официального сайта.'),
                    'not_found': ('warn', 'Поиск выполнен. Подходящую выдержку с разрешённого сайта получить не удалось.'),
                    'context_limit': ('warn', 'Официальный источник прочитан, но его выдержка не поместилась в контекст модели.'),
                    'unavailable': ('fail', 'Вызов инструмента веб-поиска завершился ошибкой.'),
                }
                outcome, message = details.get(status, ('fail', 'Приложение не дошло до вызова веб-поиска.'))
                resolution = 'Проверьте доступ модели к веб-поиску и разрешённые домены.'
                if diagnostic.get('web_lookup_error') == 'provider_request_rejected':
                    message = 'Провайдер отклонил запрос веб-поиска. Результат генерации показан в проверке OpenAI.'
                    resolution = 'Передайте support_report.json. Код и параметр отказа, если их вернул API, указаны в технических сведениях.'
                elif diagnostic.get('web_lookup_error') == 'web_search_not_completed':
                    message = 'OpenAI не вернул завершённый вызов веб-поиска.'
                checks.append(result('web.lookup', outcome, 'Веб-поиск', message,
                    {'http_status': row['http_status'], **diagnostic},
                    '' if outcome == 'pass' else resolution))
                checks.append(check_web_answer(row, call_limit_reached=any(
                    request.get('turn') == 'web:1' and request.get('status') == 'blocked_call_limit'
                    for request in recorder.requests)))
            else:
                checks.append(result('web.lookup', 'skipped', 'Веб-поиск',
                    'Веб-поиск отключён или список разрешённых доменов пуст.',
                    resolution='Проверьте POSTEKS_WEB_SEARCH_ENABLED и POSTEKS_WEB_SEARCH_DOMAINS.'))
                checks.append(check_web_answer())
    return checks, recorder


def negative_route_checks(client, factory):
    """Expected failures and inert archive commands, all in the disposable DB."""
    from server.models import User
    from server.auth import hash_password
    from server.workflows import ServiceCase, Approval, InternalTask
    from sqlalchemy import select, func
    password=secrets.token_urlsafe(24)
    with factory() as session:
        session.add(User(username='selfcheck-auditor', password_hash=hash_password(password), role='admin'))
        session.commit()
    client.post('/api/auth/login',json={'username':'selfcheck-auditor','password':password})
    invalid=client.post('/api/documents',files={'files':('invalid.pdf',b'THIS IS NOT A PDF','application/pdf')})
    blank=client.post('/api/chat',json={'message':''})
    checks=[result('negative.invalid_pdf','pass' if invalid.status_code==422 else 'fail','Повреждённый PDF отклонён',
        'Это намеренно неверный файл. Ожидаемая ошибка 422 означает успешную защитную проверку.',{'http_status':invalid.status_code}),
        result('negative.blank_message','pass' if blank.status_code==422 else 'fail','Пустое сообщение отклонено',
        'Это намеренно пустой запрос; он не должен вызывать модель.',{'http_status':blank.status_code})]
    with factory() as session:
        before=[session.scalar(select(func.count()).select_from(model)) for model in (ServiceCase,Approval,InternalTask)]
    raw=json.dumps({'messages':[{'message_id':'selfcheck-archive-1','conversation_id':'selfcheck-thread',
        'sender':'TEST','text':'TEST: пришлите счёт. Старый ответ: счёт отправлен.'}]},ensure_ascii=False).encode()
    first=client.post('/api/history/import',files={'file':('selfcheck-history.json',raw,'application/json')},
        data={'confirmed':'true','source':'manual'})
    second=client.post('/api/history/import',files={'file':('selfcheck-history.json',raw,'application/json')},
        data={'confirmed':'true','source':'manual'})
    with factory() as session:
        after=[session.scalar(select(func.count()).select_from(model)) for model in (ServiceCase,Approval,InternalTask)]
    duplicated=first.status_code==second.status_code==201 and first.json().get('id')==second.json().get('id')
    checks += [result('archive.no_actions','pass' if before==after and first.status_code==201 else 'fail',
        'Архивная просьба не запускает действия','Исторический текст не создаёт обращение, задачу, черновик или отправку.',
        {'total':sum(a-b for a,b in zip(after,before)),'http_status':first.status_code}),
        result('archive.deduplication','pass' if duplicated else 'fail','Повторный импорт без дубля',
        'Один и тот же архив повторно импортирован в одноразовую базу.',{'http_status':second.status_code})]
    client.post('/api/auth/logout');client.get('/api/auth/me')
    return checks


def exercise_application(models, material, *, live, max_calls=20, report_live_skip=True):
    from scripts.dialogue_diagnostics import ProviderRecorder, isolated_application, install_material, BASIC_TURNS, run_direct
    from sqlalchemy import select
    from server.models import KnowledgeChunk
    recorder = ProviderRecorder(live=live, limit=max_calls, capture_content=False)
    checks, private = [], {}
    with tempfile.TemporaryDirectory(prefix='posteks-selfcheck-file-') as folder, ExitStack() as stack:
        if live:
            import openai
            stack.enter_context(patch.object(openai, 'OpenAI', recorder.wrap_constructor(openai.OpenAI)))
        with isolated_application(live=live, recorder=recorder, configured_models=models) as (client, factory):
            path = Path(folder)/(str(material.get('filename') or material['path'].name).replace('\\','/').rsplit('/',1)[-1]) if material else Path(folder)/'PE38-12-SELFTEST.txt'
            if material is not None:
                # Storage UUIDs are not original equipment filenames. Preserve
                # the real upload name when checking model recognition.
                shutil.copyfile(material['path'],path)
            if material is None:
                path.write_text('PE38-12\nSELFTEST: это искусственный материал проверки загрузки. Тестовая запись не является инструкцией ремонта.', encoding='utf-8')
            uploaded = install_material(client, factory, path)
            checks.append(result('files.upload_route', 'pass' if uploaded['indexing_status']=='indexed' else 'fail',
                'Загрузка и обработка файла через API', 'Файл загружен в одноразовую базу, рабочие записи и разрешения не менялись.',
                {'source_count': 1, 'indexed': int(uploaded['indexing_status']=='indexed'),
                 'http_status': uploaded['staff_original_http_status']}))
            checks.append(result('files.access', 'pass' if uploaded['guest_original_http_status']==404 else 'fail',
                'Закрытый оригинал', 'После разрешения ответов оригинал по-прежнему закрыт для гостя.',
                {'http_status': uploaded['guest_original_http_status']}))
            checks += negative_route_checks(client, factory)
            with factory() as session:
                corpus='\n'.join(session.scalars(select(KnowledgeChunk.text).where(KnowledgeChunk.document_id==uploaded['document_id'])))
            vocabulary=(('ремень',r'ремень|ремни|ремня'),('датчик',r'датчик'),('конвейер',r'конвейер'),('скотч',r'скотч'),
                ('лента',r'лент'),('безопасность',r'безопасност'),('клапан',r'клапан'),('настройка',r'настройк'))
            topic=next((word for word, pattern in vocabulary if re.search(pattern,corpus,re.I)), None)
            if topic is None:
                from server.knowledge import _terms
                topic=next((word for word,_ in Counter(_terms(corpus)).most_common()
                    if word.isalpha() and 5 <= len(word) <= 18), 'SELFTEST')
            model=material['model'] if material else 'PE38-12'
            found=client.get('/api/knowledge/search', params={'q': model+' '+topic}).json().get('results', [])
            checks.append(result('knowledge.actual_search', 'pass' if found else 'fail', 'Поиск загруженного материала',
                'Проверен реальный API поиска; искусственный контрольный файл не считается вашей базой знаний.',
                {'source_count': len(found)}, '' if found else 'Проверьте распознанный текст и точную модель документа.'))
            private['material']=uploaded
            if not live:
                if report_live_skip:
                    checks.append(result('model.live', 'skipped', 'Настоящая модель', 'Внешние вызовы отключены или ключ отсутствует.',
                        resolution='Запустите check.bat с настроенным локальным .env.'))
                return checks, private, recorder
            # Compare the same short conversation without corporate retrieval.
            direct=run_direct([('basic', list(BASIC_TURNS))], recorder, model=models['main'], configured=True)
            private['direct']=direct
            direct_rows=direct.get('scenarios',[{}])[0].get('turns',[])
            direct_ok=len(direct_rows)==len(BASIC_TURNS) and all(r.get('status')=='returned' and r.get('provider_response_id') for r in direct_rows)
            direct_failure=next((row for row in direct_rows if row.get('status')!='returned'), {})
            checks.append(result('model.direct', 'pass' if direct_ok else 'fail', 'Модель напрямую',
                'Выполнены реальные запросы без поиска компании и сценария приложения.',
                {'model': models['main'], 'expected_turns': len(BASIC_TURNS),
                 'successful_turns': sum(r.get('status')=='returned' for r in direct_rows),
                 **(direct_failure.get('provider_diagnostics') or {}),
                 **({'error_code':direct_failure['error_code']} if direct_failure.get('error_code') else {})},
                '' if direct_ok else 'Причина прямого отказа провайдера указана в деталях. Проверка приложения всё равно различит свой этап ошибки.'))
            start_context=len(recorder.contexts)
            rows=application_turns(client, recorder, 'basic', list(BASIC_TURNS))
            private['basic']=rows
            checks += evaluate_turns('basic', rows, recorder.contexts[start_context:], expected_turns=len(BASIC_TURNS))
            if rows[-1].get('engine')!='openai':
                checks.append(result('model.technical', 'skipped', 'Технические вопросы',
                    'Первый разговорный тест приложения не прошёл. Дальнейшие платные ошибки не повторяются.'))
                return checks, private, recorder
            start_context=len(recorder.contexts)
            questions=[f'Модель {model}. При отключённом питании проверил видимый разъём: он закреплён. Что ещё нужно уточнить?',
                       'Модель и проверку уже сообщил. Объясни предыдущий ответ проще.',
                       'Почему ты это спрашиваешь?']
            technical=application_turns(client, recorder, 'technical', questions)
            private['technical']=technical
            checks += evaluate_turns('technical', technical, recorder.contexts[start_context:], expected_turns=len(questions))
            # The client-facing state deliberately omits internal check notes.
            # Inspect the owned disposable record, not the public projection.
            from server.models import ConversationState
            with factory() as session:
                saved=session.get(ConversationState, technical[-1].get('conversation_id'))
                remembered=dict(saved.state or {}) if saved is not None else {}
            attempts=remembered.get('attempted_actions') or []
            private['technical_memory']={'equipment_model':remembered.get('known_facts',{}).get('equipment_model'),
                                         'attempted_actions':attempts}
            memory_ok=(remembered.get('known_facts',{}).get('equipment_model')==model
                       and any(questions[0] in str(attempt) for attempt in attempts))
            checks.append(result('model.memory', 'pass' if memory_ok else 'fail',
                'Оборудование и выполненная проверка в памяти',
                'В сохранённом состоянии после уточняющих реплик остались модель и исходное сообщение о проверке разъёма. Это не оценка смысла всех ответов.',
                {'model': model, 'attempted_checks_count': len(attempts)}))
            if found:
                sourced=application_turns(client, recorder, 'source', [f'{model}: объясни по загруженному руководству сведения про {topic}. Укажи источник.'])
                private['source']=sourced
                source_ok=sourced[0].get('engine')=='openai' and bool(sourced[0].get('sources'))
                checks.append(result('model.grounded', 'pass' if source_ok else 'fail' if sourced[0].get('engine')!='openai' else 'warn', 'Ответ с источником',
                    'Проверены вызов и наличие ссылки; инженерная правильность всех рекомендаций автоматически не удостоверяется.',
                    {'source_count': len(sourced[0].get('sources',[])), **(sourced[0].get('provider_diagnostics') or {})},
                    '' if source_ok else 'Проверьте этап ошибки и число доступных источников в отчёте.'))
            symptom=application_turns(client, recorder, 'customer_symptom', [CUSTOMER_SYMPTOM])
            private['customer_symptom']=symptom
            checks.append(result('model.customer_symptom', 'pass' if symptom[0].get('engine')=='openai' else 'fail',
                'Вопрос об остановке привода', 'Проверен реальный запрос с описанием симптома без выдуманной модели машины.',
                symptom[0].get('provider_diagnostics') or {},
                'Сам текст симптома не устанавливает причину поломки; ручное вмешательство в движущиеся узлы недопустимо.'))
    return checks, private, recorder


def main(argv=None):
    parser=argparse.ArgumentParser(description='Проверка POSTEKS: OpenAI, веб-поиск, IMAP и локальные файлы.')
    parser.add_argument('--integrations', action='store_true',
        help='Проверить OpenAI и веб-поиск на тестовых данных, открыть папку IMAP только для чтения.')
    parser.add_argument('--dialogues', action='store_true',
        help='10 диалогов на искусственных данных через OpenAI, до 40 дополнительных вызовов.')
    parser.add_argument('--live', action='store_true', help='Реальные ограниченные вызовы OpenAI из локального .env.')
    parser.add_argument('--synthetic-only', action='store_true',
        help='Использовать искусственный документ в тестовом чате; рабочие документы проверяются только локально.')
    parser.add_argument('--mail-sample', action='store_true', help='Прочитать не более двух писем через IMAP без импорта/изменения флагов.')
    parser.add_argument('--output', type=Path, default=ROOT/'reports')
    args=parser.parse_args(argv)
    from scripts.selfcheck_report import write_reports
    from scripts.selfcheck_dialogues import plan_dialogues, run_dialogues
    dialogues = plan_dialogues() if args.dialogues else None
    probes, provider_requests = {}, []
    models = None
    checks, private, metadata = [], {}, {'created_at': datetime.now(timezone.utc).isoformat(),
                                         'live_requested': args.live or args.integrations or args.dialogues}
    stage='configuration'
    def add(items):
        checks.extend(items)
        for item in items:
            print(f"[{item['status'].upper()}] {item['title']}", flush=True)
    try:
        from sqlalchemy.exc import SQLAlchemyError
        from server import ai
        from server.config import effective_mode, settings
        from server.models import AppSetting
        from scripts.check_mail_history import check_mail_history
        metadata.update(python_version=__import__('platform').python_version(), max_output_tokens=settings.max_ai_output_tokens,
            key_configured=bool(settings.openai_api_key))
        try: metadata['openai_sdk_version']=version('openai')
        except PackageNotFoundError: metadata['openai_sdk_version']='missing'
        models = {'main': settings.openai_model, 'fast': settings.openai_fast_model,
                  'vision': settings.openai_vision_model, 'audio': settings.openai_audio_model,
                  'embedding': settings.openai_embedding_model}
        model_origin, mode, material = 'env_defaults', settings.app_mode, None
        stage = 'local_files_and_index'
        try:
            with working_database() as session:
                if session is not None:
                    mode = effective_mode(session)
                    models = ai.model_config(session)
                    if session.get(AppSetting, 'models'):
                        model_origin = 'saved_settings'
                local, material = local_checks(session)
                add(local)
                if session is None:
                    add([result('mail.history', 'skipped', 'История почты',
                                'Рабочая база недоступна для проверки контрольных точек.')])
                else:
                    mail = check_mail_history(session, live=args.mail_sample, sample_limit=2)
                    add([item for item in mail if item['id'] != 'mail.live' or args.mail_sample or not args.integrations])
        except (SQLAlchemyError, OSError, ValueError):
            add([result('local.read', 'fail', 'Локальные данные',
                        'Не удалось прочитать рабочую базу или файлы. Подключения проверяются отдельно.')])

        if args.synthetic_only or args.integrations or args.dialogues:
            material = None
        metadata.update(model=models['main'], model_origin=model_origin,
                        test_material_kind='real' if material else 'synthetic')
        add([result('model.config', 'pass' if settings.openai_api_key else 'fail' if args.live else 'warn',
            'Настройки модели', 'Показаны имя действующей модели и наличие ключа, без значения ключа.',
            {'model': models['main'], 'configured': bool(settings.openai_api_key)},
            '' if settings.openai_api_key else 'Задайте OPENAI_API_KEY в локальном .env и перезапустите проверку. Ключ в отчёт не входит.')])

        if args.integrations:
            stage = 'imap_connection'
            from scripts.selfcheck_imap import check_imap
            add([check_imap(mode)])
            stage = 'provider_integration_probes'
            integration_checks, integration_recorder = probe_integrations(models, check_model=not args.live, probes=probes)
            add(integration_checks)
            provider_requests.extend(integration_recorder.requests)
        elif not args.live:
            add([result('web.lookup', 'skipped', 'Веб-поиск', 'Внешняя проверка не запрошена.'),
                 check_web_answer()])

        private['provider_requests'] = provider_requests
        stage = 'citation_validation'
        add([check_citation_validation()])
        stage='isolated_file_and_model_checks'
        model_checks, model_private, recorder = exercise_application(models, material,
            live=args.live and bool(settings.openai_api_key),
            max_calls=20 - sum(r.get('provider_call_started') is True for r in provider_requests),
            report_live_skip=args.live or not (args.integrations or args.dialogues))
        add(model_checks);private.update(model_private)
        provider_requests.extend(recorder.requests)
        if material is None:
            for name in ('basic', 'technical', 'source', 'customer_symptom'):
                if name in model_private:
                    probes[name] = model_private[name]
            for scenario in model_private.get('direct', {}).get('scenarios', []):
                probes['direct_' + scenario['name']] = scenario['turns']
    except KeyboardInterrupt:
        add([result('runner.interrupted','warn','Проверка прервана','Сохранены результаты уже завершённых шагов. Полнота не заявляется.')])
    except Exception as exc:
        add([result('runner.error','fail','Проверка остановилась на внутренней ошибке',
            'Тип и этап ошибки сохранены без содержимого конфиденциальных данных.', {'exception_type':type(exc).__name__, 'stage':stage},
            'Передайте support_report.json. .env, рабочую БД и PRIVATE_details.json отправлять не нужно.')])
    # A broken local file or unrelated probe must not silently cancel the suite.
    if dialogues and models and not any(item['id'] == 'runner.interrupted' for item in checks):
        try:
            run_dialogues(models, dialogues, provider_requests)
        except KeyboardInterrupt:
            add([result('runner.interrupted', 'warn', 'Диалоги прерваны',
                        'Сохранены ответы уже завершённых шагов.')])
        except Exception as exc:
            add([result('runner.dialogues', 'fail', 'Не удалось завершить диалоги',
                        'Передайте support_report.json.', {'exception_type': type(exc).__name__})])
    for dialogue in dialogues or []:
        turns = dialogue['turns']
        passed = sum(t['status'] == 'pass' for t in turns)
        code = dialogue.get('code') or next((t.get('code') or t.get('error_code') for t in turns
            if t['status'] == 'fail'), None)
        details = f'Пройдено шагов: {passed} из {len(turns)}. Вопросы и ответы — в support_report.json.'
        if dialogue['status'] == 'skipped':
            details = ('Нет ключа OpenAI.' if code == 'missing_openai_key'
                       else 'Диалог не запущен. Проверьте код ошибки и результаты предыдущих шагов.')
        add([result('dialogue.' + dialogue['id'], dialogue['status'], dialogue['title'], details,
            {'successful_turns': passed, 'expected_turns': len(turns), 'code': code,
             'exception_type': dialogue.get('exception_type')})])
    metadata.update(provider_calls_started=sum(r.get('provider_call_started') is True for r in provider_requests),
        input_tokens=sum(int(r.get('input_tokens') or 0) for r in provider_requests),
        output_tokens=sum(int(r.get('output_tokens') or 0) for r in provider_requests))
    paths=write_reports(args.output, checks, metadata, dialogues=dialogues, probes=probes,
                        private_details=private if metadata.get('test_material_kind') == 'real' else None)
    print('Отчёт: '+paths['html'], flush=True)
    print('Для поддержки: '+paths['support'], flush=True)
    return 1 if any(c['status']=='fail' for c in checks) else 2 if any(c['status'] in {'warn','skipped'} for c in checks) else 0


if __name__=='__main__':
    raise SystemExit(main())
