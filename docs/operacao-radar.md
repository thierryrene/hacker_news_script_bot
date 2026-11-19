# Operação do piloto Radar de Mercado

O Radar roda no servidor, em paralelo ao digest das 8h de Brasília. O coletor usa o usuário `hacker-news-radar`, o banco `/var/lib/hacker-news-radar/radar.db` e um limite de três consultas ao Gemini por dia. A análise usa o Gemini só quando há material suficiente e o horário local é posterior à janela reservada ao digest.

A agenda do piloto coleta às horas pares com minuto 20 e pausa no período do digest. A avaliação automática semanal grava as métricas no journal. A aba privada lê a projeção JSON produzida pelo Radar. Ela fica vazia até haver dados suficientes. As fontes do piloto vêm do Hacker News, com origem e condição de evidência explícitas na ficha.

## Revisão semanal

A partir da primeira semana, usar `journalctl -u hacker-news-radar-review.service` e revisar a síntese do Radar. Classificar os sinais revisados como úteis, apenas repercussão ou inconclusivos. Registrar também mudanças relevantes encontradas no digest que o Radar deixou passar. Comparar a antecedência de observação, a cobertura da coleta, os tempos do digest e as partes aceitas por canal. Antecedência é medida por coincidência de IDs de notícias e fica indisponível quando não há interseção. Uma amostra manual inicial com 98,4 s e quatro partes aceitas no Telegram serve como referência, e não como linha de base estatística.

Uma mudança de estado exige fontes e justificativa. Rode o comando apoiado por uma leitura das fontes e informe seus IDs visíveis na ficha. A decisão entra no próximo relatório.

```sh
sudo runuser -u hacker-news-radar -- env PYTHONPATH=/opt/hacker-news/radar:/opt/hacker-news \
  /opt/hacker-news/.venv/bin/python /opt/hacker-news/radar/radar_runner.py \
  --state=/var/lib/hacker-news-radar --output=/var/lib/hacker-news-ops/radar/report.json \
  review ID_DO_SINAL confirmed --source ID_DA_FONTE --reason 'Evidência revisada'
```

Após três a quatro semanas, revisar a utilidade dos sinais e o impacto no digest antes de decidir se vale ampliar cobertura ou criar alertas. O Radar no piloto não tem etapa de envio aos canais.

## Desativação

Para ocultar a aba e suspender a coleta, remova o arquivo marcador `/var/lib/hacker-news-ops/radar/enabled` e desative `hacker-news-radar.timer` e `hacker-news-radar-review.timer`. Se uma coleta estiver em andamento, interrompa apenas `hacker-news-radar.service`. Preserve o banco do piloto e o relatório para diagnóstico. O digest e seus controles continuam no serviço existente.
