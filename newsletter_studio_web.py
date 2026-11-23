"""Server-rendered newsletter workspace and authenticated email exports."""
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
from urllib.parse import urlencode
import re
import secrets

from dashboard_assets.feedback import DRAFT, SUCCESS, WARNING, emoji
from dashboard_assets.views import HttpError
from newsletter_studio import (
    BLOCK_TYPES, BRASILIA, KEY, MAX_BLOCKS, STATES, TEMPLATES, StaleEdit, blank_block,
    html_email, mime_email, next_run, review_issues, seed_edition, text_email, validate_edition, validate_series,
)

ID = r'([1-9][0-9]{0,17})'
EDIT = re.compile(rf'/newsletter/edicao/{ID}(?:/(preview|html|txt|eml))?\Z')
SERIES = re.compile(rf'/newsletter/serie/(nova|{ID})\Z')
WEEKDAYS = ('Segunda', 'Terça', 'Quarta', 'Quinta', 'Sexta', 'Sábado', 'Domingo')
STATE_EMOJIS = {'draft': DRAFT, 'review': '🔎', 'ready': SUCCESS}


@dataclass
class Result:
    title: str = 'Newsletter'
    body: str | bytes = ''
    status: int = 200
    content_type: str = 'text/html; charset=utf-8'
    location: str | None = None
    attachment: str | None = None
    iframe: bool = False


def _redirect(path):
    return Result(status=303, location=path)


def _state_badge(state):
    return f'<span class="studio-badge studio-{state}">{emoji(STATE_EMOJIS.get(state))}{STATES[state]}</span>'


def _hidden(name, value):
    return f'<input type="hidden" name="{name}" value="{escape(str(value))}">'


def _auth_fields(csrf):
    return _hidden('csrf', csrf) + _hidden('request_key', secrets.token_hex(16))


def _option(value, label, current):
    selected = ' selected' if value == str(current) else ''
    return f'<option value="{escape(value)}"{selected}>{escape(label)}</option>'


def _input(name, label, value, limit):
    return f'<label>{label}<input name="{name}" value="{escape(str(value))}" maxlength="{limit}"></label>'


def _textarea(name, label, value, limit, rows=4):
    return f'<label>{label}<textarea name="{name}" maxlength="{limit}" rows="{rows}">{escape(str(value))}</textarea></label>'


def _options(values, current):
    return ''.join(_option(value, label, current) for value, label in values)


def _nav():
    return '<nav class="studio-nav" aria-label="Newsletter"><a href="/newsletter">Estúdio</a><a href="/newsletter/pautas">Pautas e dados</a></nav>'


def _button(name, val, label, *, secondary=False):
    style = ' class="button secondary"' if secondary else ''
    return f'<button{style} type="submit" name="{name}" value="{escape(val)}">{escape(label)}</button>'


def workspace(studio, csrf, query):
    series = studio.series()
    page = _id(query.get('pagina', '1'))
    if page > 100000:
        raise ValueError('Página inválida.')
    series_filter = _id(query['serie']) if query.get('serie') else None
    state_filter = query.get('estado') or None
    if state_filter and state_filter not in STATES:
        raise ValueError('Estado editorial inválido.')
    size = 12
    editions = studio.editions(size + 1, offset=(page - 1) * size,
                               series_id=series_filter, state=state_filter)
    has_next = len(editions) > size
    editions = editions[:size]
    def page_link(num, label):
        params = urlencode({'pagina': num, 'serie': series_filter or '', 'estado': state_filter or ''})
        return f'<a class="button secondary" href="/newsletter?{escape(params)}">{label}</a>'
    controls = (page_link(page - 1, 'Anterior') if page > 1 else '') + (page_link(page + 1, 'Próxima') if has_next else '')
    series_options = _option('', 'Todas as séries', series_filter or '') + _options(
        ((str(item['id']), item['config']['name']) for item in series), series_filter)
    state_options = _option('', 'Todos os estados', state_filter or '') + _options(STATES.items(), state_filter)
    filter_form = f"""<form class="studio-schedule-grid" method="get" action="/newsletter">
<label>Série<select name="serie">{series_options}</select></label>
<label>Estado<select name="estado">{state_options}</select></label><button class="button secondary">Filtrar</button></form>"""
    names = {item['id']: item['config']['name'] for item in series}
    rows = []
    for edition in editions:
        number = edition['id']
        label = names.get(edition['series_id']) or 'Avulsa'
        revision_at = datetime.fromisoformat(edition['created_at']).astimezone(BRASILIA).strftime('%d/%m · %H:%M')
        rows.append(f"""<li><div><a class="studio-record-title" href="/newsletter/edicao/{number}">{escape(edition['payload']['subject'] or 'Sem assunto')}</a>
<p>{escape(label)} · revisão {edition['revision']} · {revision_at}</p></div>
{_state_badge(edition['state'])}</li>""")
    series_rows = []
    for item in series:
        config = item['config']
        days = config['days']
        next_ = (next_run(item, datetime.now(timezone.utc)).strftime('%d/%m às %H:%M') + ' · Brasília') if config['enabled'] else 'Pausada'
        series_rows.append(f"""<li><div><a class="studio-record-title" href="/newsletter/serie/{item['id']}">{escape(config['name'])}</a>
<p>{'Diária' if config['cadence'] == 'daily' else 'Semanal'} · últimos {days} dias</p></div><span>{next_}</span></li>""")
    edition_html = '<ul class="studio-records">' + ''.join(rows) + '</ul>' if rows else '<p class="studio-empty">Nenhuma edição nesta seleção.</p>'
    series_html = '<ul class="studio-records">' + ''.join(series_rows) + '</ul>' if series_rows else '<p class="studio-empty">Nenhuma série configurada.</p>'
    return Result('Estúdio de newsletter', f"""{_nav()}
<div class="studio-hero"><div><h2>Da pauta ao email</h2><p>Prepare, revise e exporte edições. As séries geram rascunhos nos horários configurados.</p></div>
<a class="button secondary" href="/newsletter/serie/nova">Nova série</a></div>
<section class="card studio-card"><h2>Criar edição</h2>
<form class="studio-create" method="post" action="/newsletter/criar">{_auth_fields(csrf)}
<label>Partir de<select name="days">{_options((('7','Curadoria de 7 dias'),('14','Curadoria de 14 dias'),('30','Curadoria de 30 dias'),('0','Edição em branco')), '7')}</select></label>
<button>Criar rascunho</button></form></section>
<div class="studio-grid"><section class="card studio-card"><h2>Edições</h2>{filter_form}{edition_html}<div class="studio-actions">{controls}</div></section>
<section class="card studio-card"><h2>Séries</h2>{series_html}</section></div>""")


def series_view(item, csrf, *, error=None):
    config = item['config'] if item else {'name': '', 'prefix': '', 'footer': '', 'cadence': 'weekly',
                                          'weekday': 4, 'hour': '09:30', 'days': 7, 'template': 'briefing', 'enabled': False}
    id = item['id'] if item else 'nova'
    version = _hidden('revision', item['version']) if item else ''
    checked = ' checked' if config['enabled'] else ''
    err = f'<p class="studio-error" role="alert">{emoji(WARNING)}{escape(error)}</p>' if error else ''
    manual = (f'<form method="post" action="/newsletter/criar">{_auth_fields(csrf)}'
              f'{_hidden("series", id)}<button class="button secondary">Criar uma edição agora</button></form>'
              if item and item.get('version') else '')
    return Result('Editar série' if item and item.get('version') else 'Nova série', f"""{_nav()}{err}
<div class="studio-grid"><section class="card studio-card">
<form method="post" class="studio-form" action="/newsletter/serie/{id}">{_auth_fields(csrf)}{version}
{_input('name','Nome da série',config['name'],65)}
{_input('prefix','Prefixo do assunto',config['prefix'],60)}
<label>Estrutura<select name="template">{_options(TEMPLATES.items(), config['template'])}</select></label>
<label>Recorte de conteúdo<select name="days">{_options(((str(n),f'{n} dias') for n in (7,14,30)), config['days'])}</select></label>
<div class="studio-schedule-grid">
<label>Frequência<select name="cadence">{_options((('daily','Diária'),('weekly','Semanal')), config['cadence'])}</select></label>
<label>Dia da semana<select name="weekday">{_options(((str(i),d) for i,d in enumerate(WEEKDAYS)), config['weekday'])}</select></label>
<label>Horário em Brasília<input name="hour" type="time" value="{escape(config['hour'])}" required></label></div>
{_textarea('opening','Abertura padrão',config.get('opening',''),800,2)}
<div class="studio-link-fields">{_input('cta_link','Link da chamada fixa',config.get('cta_link',''),2048)}
{_input('cta_label','Texto da chamada fixa',config.get('cta_label',''),60)}</div>
{_textarea('footer','Rodapé padrão',config['footer'],500,2)}
<label class="checkbox"><input name="enabled" type="checkbox"{checked}> Gerar rascunhos automaticamente</label>
<div><button>Salvar série</button></div></form></section>
<section class="card studio-card"><h2>Como funciona</h2>
<p>O dia da semana é usado na frequência semanal. A estrutura, o recorte, a abertura, a chamada e o rodapé são reaproveitados nos próximos rascunhos.</p>
<p>Você poderá revisar cada edição antes de exportar. A agenda verifica os horários a cada 15 minutos e prepara apenas a edição prevista para o dia.</p>{manual}</section></div>""", 422 if error else 200)


def _block(block, index, count):
    n = index + 1
    controls = ''
    if index:
        controls += _button('intent', f'up:{index}', 'Subir', secondary=True)
    if index + 1 < count:
        controls += _button('intent', f'down:{index}', 'Descer', secondary=True)
    controls += _button('intent', f'remove:{index}', 'Remover', secondary=True)
    return f"""<fieldset class="studio-block" id="bloco-{n}"><legend>Bloco {n}</legend>
<label>Tipo<select name="b{index}_kind">{_options(BLOCK_TYPES.items(), block['kind'])}</select></label>
{_input(f'b{index}_heading','Título',block['heading'],140)}
{_textarea(f'b{index}_body','Conteúdo',block['body'],2400)}
<div class="studio-link-fields">{_input(f'b{index}_link','Endereço do link',block['link'],2048)}
{_input(f'b{index}_label','Texto do link',block['label'],60)}</div>
<div class="studio-actions">{controls}</div></fieldset>"""


def editor_view(edition, revisions, csrf, *, mobile=False, error=None, saved=False, form_payload=None):
    id, revision = edition['id'], edition['revision']
    payload = form_payload if form_payload is not None else edition['payload']
    state = edition['state']
    path = f'/newsletter/edicao/{id}'
    flag = f'<p class="studio-error" role="alert">{emoji(WARNING)}{escape(error)}</p>' if error else (
        f'<p class="notice" role="status">{emoji(SUCCESS)}Revisão salva.</p>' if saved else '')
    blocked = review_issues(payload)
    checklist = (f'<p>{emoji(WARNING)}Pendências da revisão</p><ul>'
                 + ''.join(f'<li>{escape(issue)}</li>' for issue in blocked) + '</ul>' if blocked else
                 f'<p>{emoji(SUCCESS)}Os campos obrigatórios estão preenchidos. Revise o conteúdo e as fontes.</p>')
    blocks = ''.join(_block(b, i, len(payload['blocks'])) for i,b in enumerate(payload['blocks']))
    revisions_html = ''.join(f"""<li>Rev. {r['revision']} · {STATES[r['state']]} ·
<a href="{path}/html?rev={r['revision']}">HTML</a></li>""" for r in revisions)
    downloads = ' '.join(f'<a class="button secondary" href="{path}/{kind}?rev={revision}">{label}</a>'
                         for kind,label in (('html','HTML'),('txt','Texto'),('eml','Email .eml')))
    export = ('<p class="muted">Exportação da revisão pronta.</p>' if state == 'ready'
              else '<p class="muted">Exportação de rascunho. Revise antes de importar no seu provedor.</p>')
    add = (f"""<div class="studio-create"><label>Novo bloco<select name="new_kind">{_options(BLOCK_TYPES.items(), "text")}</select></label>
{_button('intent','add','Adicionar bloco',secondary=True)}</div>""" if len(payload['blocks']) < MAX_BLOCKS else '')
    if not blocks:
        blocks = '<p class="studio-empty">Adicione um bloco para começar a escrever.</p>'
    return Result('Editar newsletter', f"""{_nav()}{flag}
<div class="studio-editor">
<section class="card studio-card"><h2>Conteúdo do email</h2>
<p>{_state_badge(state)} <span class="muted">Revisão {revision}</span></p>
<form method="post" class="studio-form" action="{path}">{_hidden('csrf',csrf)}{_hidden('revision',revision)}{_hidden('count',len(payload['blocks']))}
{_input('subject','Assunto',payload['subject'],120)}
{_input('preheader','Preheader · texto ao lado do assunto na caixa de entrada',payload['preheader'],160)}
{_input('brand','Nome da newsletter',payload['brand'],60)}
<div class="studio-actions">{_button('intent','save_preview','Salvar e atualizar prévia',secondary=True)}
<a href="#previsualizacao">Ir para a prévia salva</a></div>
{blocks}{add}{_textarea('footer','Rodapé',payload['footer'],500,2)}
<div class="studio-actions">
{_button('intent','save','Salvar rascunho')}
{_button('intent','review','Marcar em revisão',secondary=True)}
{_button('intent','ready','Marcar como pronta',secondary=True)}</div></form></section>
<aside class="studio-preview-col">
<section class="card studio-card" id="previsualizacao"><h2>Prévia do email</h2>
<p class="muted">A prévia mostra a última revisão salva.</p>
<nav class="studio-nav" aria-label="Formato da prévia"><a href="{path}?modo=desktop" {'aria-current=true' if not mobile else ''}>Desktop</a>
<a href="{path}?modo=movel" {'aria-current=true' if mobile else ''}>Celular</a></nav>
<p class="studio-inbox"><strong>Assunto:</strong> {escape(edition['payload']['subject'] or 'Sem assunto')}<br>
<strong>Preheader:</strong> {escape(edition['payload']['preheader'] or '—')}</p>
<iframe class="studio-preview{' studio-mobile' if mobile else ''}" title="Email da revisão {revision}"
src="{path}/preview?rev={revision}" sandbox></iframe>
<p><a href="{path}/preview?rev={revision}" target="_blank" rel="noopener noreferrer">Abrir prévia completa</a></p></section>
<section class="card studio-card"><h2>{emoji('📋')}Checklist e exportação</h2>{checklist}{export}
<div class="studio-actions">{downloads}</div>
<details><summary>Histórico de revisões</summary><ul>{revisions_html}</ul></details>
<form method="post" action="/newsletter/duplicar">{_auth_fields(csrf)}{_hidden('edition',id)}
<button class="button secondary">Duplicar como rascunho</button></form></section></aside></div>""", 422 if error else 200, iframe=True)


def _id(value):
    if not re.fullmatch(r'[1-9][0-9]{0,17}', value or ''):
        raise ValueError('Identificador inválido.')
    return int(value)


def _nonce(form):
    value = form.get('request_key', '')
    if not KEY.fullmatch(value):
        raise ValueError('Abra o formulário novamente.')
    return value


def _editor_data(form):
    count = int(form['count'])
    if not 0 <= count <= MAX_BLOCKS:
        raise ValueError('Número de blocos inválido.')
    return {**{k: form.get(k, '') for k in ('subject', 'preheader', 'brand', 'footer')},
            'blocks': [{k: form.get(f'b{i}_{k}', '') for k in blank_block()} for i in range(count)]}


def _modify(payload, intent, form):
    blocks = payload['blocks']
    if intent == 'add':
        if len(blocks) >= MAX_BLOCKS:
            raise ValueError('Limite de blocos alcançado.')
        blocks.append(blank_block(form['new_kind']))
        return len(blocks)
    op, _, raw_index = intent.partition(':')
    if op in ('up','down','remove'):
        index = int(raw_index)
        if not 0 <= index < len(blocks):
            raise ValueError('Bloco inválido.')
        if op == 'remove':
            del blocks[index]
            return min(len(blocks), index + 1)
        destination = index + (-1 if op == 'up' else 1)
        if not 0 <= destination < len(blocks):
            raise ValueError('Posição inválida.')
        blocks.insert(destination, blocks.pop(index))
        return destination + 1
    if intent not in ('save','save_preview','review','ready'):
        raise ValueError('Ação inválida.')
    return 0


def get(studio, path, query, csrf):
    if path == '/newsletter':
        return workspace(studio, csrf, query)
    match = SERIES.fullmatch(path)
    if match:
        item = studio.series(int(match[2])) if match[2] else None
        if match[2] and item is None:
            raise HttpError(404, 'Série não encontrada.')
        return series_view(item, csrf)
    match = EDIT.fullmatch(path)
    if not match:
        raise HttpError(404, 'Página editorial não encontrada.')
    id, kind = int(match[1]), match[2]
    if kind:
        revision = _id(query['rev']) if 'rev' in query else None
        edition = studio.edition(id, revision)
    else:
        edition = studio.edition(id)
    if not edition:
        raise HttpError(404, 'Edição ou revisão não encontrada.')
    if not kind:
        return editor_view(edition, studio.revisions(id), csrf, mobile=query.get('modo') == 'movel', saved=query.get('salva') == '1')
    payload = edition['payload']
    if kind == 'preview':
        return Result(body=html_email(payload), content_type='text/html; charset=utf-8')
    builds = {'html': (html_email,'text/html; charset=utf-8'), 'txt': (text_email,'text/plain; charset=utf-8'),
              'eml': (mime_email,'message/rfc822')}
    generate, mime = builds[kind]
    return Result(body=generate(payload), content_type=mime, attachment=f'newsletter-{id}-r{edition["revision"]}.{kind}')


def post(studio, backend, path, form, csrf, actor):
    if path in ('/newsletter/criar','/newsletter/duplicar'):
        key = _nonce(form)
        series_id = None
        if path.endswith('/duplicar'):
            original = studio.edition(_id(form['edition']))
            if not original:
                raise HttpError(404, 'Edição não encontrada.')
            payload, series_id = original['payload'], original['series_id']
        else:
            item = studio.series(_id(form['series'])) if form.get('series') else None
            if form.get('series') and not item:
                raise HttpError(404, 'Série não encontrada.')
            config = item['config'] if item else None
            series_id = item['id'] if item else None
            days = str(config['days']) if config else form['days']
            if days not in ('0','7','14','30'):
                raise ValueError('Recorte inválido.')
            report = backend.editorial(int(days)) if days != '0' else {}
            payload = seed_edition(report, config)
        id, _ = studio.create(payload, actor, series_id=series_id, request_key=key)
        return _redirect(f'/newsletter/edicao/{id}')
    match = SERIES.fullmatch(path)
    if match:
        id = int(match[2]) if match[2] else None
        try:
            config = validate_series(form)
        except ValueError as err:
            item = studio.series(id) if id else None
            if id and item is None:
                raise HttpError(404, 'Série não encontrada.') from None
            return series_view(item, csrf, error=str(err))
        studio.save_series(config, id=id, revision=_id(form['revision']) if id else None, request_key=_nonce(form))
        return _redirect('/newsletter')
    match = EDIT.fullmatch(path)
    if not match or match[2]:
        raise HttpError(405, 'Ação editorial indisponível.')
    id = int(match[1])
    edition = studio.edition(id)
    if not edition:
        raise HttpError(404, 'Edição não encontrada.')
    raw = _editor_data(form)
    try:
        intent = form['intent']
        payload = validate_edition(raw)
        block = _modify(payload, intent, form)
        payload = validate_edition(payload)
        if intent == 'ready':
            issues = review_issues(payload)
            if issues:
                raise ValueError(issues[0])
        studio.update(id, _id(form['revision']), payload, {'ready':'ready','review':'review'}.get(intent,'draft'), actor)
    except StaleEdit:
        raise
    except ValueError as err:
        return editor_view(edition, studio.revisions(id), csrf, error=str(err), form_payload=raw)
    fragment = '#previsualizacao' if intent == 'save_preview' else f'#bloco-{block}' if block else ''
    return _redirect(f'{path}?salva=1{fragment}')
