from html import escape
from urllib.parse import quote

from dashboard_radar_changes import changes_since

LABELS = {"emerging": "Emergente", "watching": "Em acompanhamento",
          "confirmed": "Confirmado", "weakened": "Enfraquecido"}


def visit_view(report, since):
    if not report.get("versions"):
        content = "As versões começam a ser registradas na próxima coleta."
    else:
        changes = changes_since(report["versions"], report.get("signals", []), since)
        if changes is None:
            content = "Marque a leitura para comparar as próximas atualizações neste navegador."
        elif not changes:
            content = "Nenhuma mudança de estado ou fonte nova no recorte desde a última marcação."
        else:
            items = []
            for change in changes:
                parts = []
                if change.get("new"):
                    parts.append("Novo sinal")
                else:
                    count = change["new_sources"]
                    if count:
                        parts.append("1 nova fonte" if count == 1 else f"{count} novas fontes")
                    if change["previous_status"] != change["status"]:
                        parts.append(LABELS.get(change["status"], "Estado atualizado"))
                signal = quote(change["id"], safe="")
                items.append(f'<li><a href="/radar/sinal/{signal}">{escape(change["title"])}</a> · {" · ".join(parts)}</li>')
            content = '<ul>' + ''.join(items) + '</ul>'
    return (f'<section class="card"><h2>Desde a última leitura</h2>{content}'
            '<p><a class="button secondary" href="/radar/visto">Marcar Radar como visto</a></p></section>')
