"""Private editorial workspace."""
from html import escape

from dashboard_editorial import WINDOWS, markdown_draft
from dashboard_assets.radar import signal_href


def editorial_view(report, version=None):
    days = report['days']
    download = f"/newsletter.md?dias={days}" + (f"&amp;versao={version}" if version else "")
    ranges = ''.join(
        f'<a href="/newsletter?dias={n}"{" aria-current=true" if n == days else ""}>{n} dias</a>'
        for n in WINDOWS
    )
    start, end = report['start'], report['end']
    if not report['posts']:
        return f"""<div class="report-period" aria-label="Período editorial">{ranges}</div>
<p class="insight-empty">Não há notícias em edições finalizadas neste período.</p>"""

    if report['comparable']:
        comparison = (f"Comparação com os {days} dias anteriores "
                      f"({report['older_posts']} notícias em {report['older_editions']} edições).")
    else:
        comparison = "A janela anterior ainda tem pouca cobertura. Os temas aparecem por recorrência."
    topics = []
    for item in report['topics']:
        value = (f"<span>{item['delta']:+d} p.p.</span>" if item['delta'] is not None else '')
        topics.append(f"<li><strong>{escape(item['name'])}</strong><span>{item['count']} notícias</span>{value}</li>")
    topic_rows = ''.join(topics) or '<li>Nenhum tema apareceu em duas notícias distintas.</li>'
    top = report['growing'] or next(iter(report['topics']), None)
    suggestion = (
        f"<h2>{escape(top['name'])}</h2><p>Apareceu em <strong>{top['count']} de {report['posts']} notícias "
        "únicas</strong> no período.</p>" if top else
        '<h2>Leituras em destaque</h2><p>Use os artigos selecionados para montar a primeira pauta.</p>'
    )

    if report['growing']:
        suggestion += f"<p>A participação cresceu <strong>{report['growing']['delta']} pontos percentuais</strong> ante a janela anterior.</p>"

    readings = ''.join(f"""<li>
<h3>{escape(post.get('title') or 'Sem título')}</h3>
<p>{escape(post.get('summary') or 'Resumo em revisão.')}</p>
<div class="meta"><span>{post.get('score') or 0} pontos observados</span>
<a href="/edicao/{post['edition_id']}">Edição do digest</a>
<a href="https://news.ycombinator.com/item?id={post['id']}" rel="noopener noreferrer">Discussão no HN</a></div>
</li>""" for post in report['headlines'])
    signal = report['signal']
    observation = (
        f"""<section class="card report-card"><h2>Sinal em observação</h2>
<h3>{escape(signal['title'])}</h3><p>{escape(signal.get('hypothesis') or '')}</p>
<p class="muted">{escape(signal.get('evidence') or 'Evidência em avaliação')}</p>
<a href="{signal_href(signal)}">Conferir fontes no Radar</a></section>""" if signal else ''
    )
    return f"""<nav class="studio-nav" aria-label="Newsletter"><a href="/newsletter">Voltar ao estúdio</a></nav><div class="insights editorial">
<div class="report-heading"><p>{start:%d/%m/%Y} a {end:%d/%m/%Y} · {report['editions']} edições · {report['posts']} notícias únicas</p>
<nav class="report-period" aria-label="Período editorial">{ranges}</nav></div>
<section class="card editorial-lead"><p class="editorial-label">Pauta sugerida</p>{suggestion}</section>
<div class="report-grid content-report">
<section class="card report-card"><h2>Temas no período</h2><p class="report-caption">{comparison}
Cada notícia conta uma vez por tema. A variação usa a participação no período.</p>
<ul class="editorial-topics">{topic_rows}</ul></section>
{observation}
</div>
<section class="card report-card"><h2>Leituras para a newsletter</h2>
<p class="report-caption">Seleção por pontuação observada, com espaço para a pauta sugerida e outros temas quando há cobertura.</p>
<ol class="editorial-readings">{readings}</ol></section>
<section class="card report-card"><div class="report-heading"><div><h2>Rascunho da newsletter</h2>
<p class="muted">Revise o texto, os números e as fontes antes de publicar.</p></div>
<a class="button" href="{download}" download>Baixar Markdown</a></div>
<label for="editorial-draft">Texto do rascunho</label>
<textarea id="editorial-draft" rows="13" readonly>{escape(markdown_draft(report))}</textarea></section>
</div>"""
