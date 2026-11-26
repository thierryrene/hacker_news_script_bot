# Revisão de partida e ensaio administrativo

A árvore de trabalho recebida descendia de ca6a860. O commit d5d3dd7 conserva as doze diferenças recebidas, inclusive o plano e a unidade do Telegram que não estavam rastreados. A autoria individual dessas mudanças não consta do Git. Esta cópia de integração permite comparar, reproduzir e voltar ao estado de partida sem modificar o índice da árvore de desenvolvimento.

## Evidência de 25/11/2026

A suíte original passou com 105 testes usando o Python 3.12 de /opt/hacker-news/.venv, HOME e HN_DATA_DIR temporários, HN_OPERATIONS_DB isolado e ambiente sem credenciais. test_runner e test_generation exercitam geração, prévia, falha da fonte e transporte simulados.

O diretório /opt/hacker-news não tem metadados Git. A comparação de bytes identificou geração (SHA-256 fb70ffcf83d75114…), runner (a5fd6fb004c5618c…), bot (fb221a179ff060cb…) e menu (30cf558395aba2c4…) idênticos à árvore local recebida. O host tem versões diferentes de operations.py (56e469c80ad1c929…), settings.py (bd75bd260d90e290…), dashboard.py (a3bb6a624b27d76e…) e dashboard_backend.py (4321ff7d12c34ab4…). Os módulos do Radar e o scheduler da newsletter conferem nas respectivas subpastas. As unidades dedicadas do resumo, worker, bot e painel, as de newsletter e Radar e os timers conferem com /etc/systemd/system. Há um drop-in network.conf no painel local. A composição declara hn-fastdigest-dashboard:05c6d7e, UID:GID 994:987, /state gravável e login montado somente para leitura. A API Docker e o barramento systemd recusaram a consulta no ambiente de ensaio. O ID da imagem em execução e o estado vivo das unidades exigem verificação pelo operador.

O journal do resumo registrou as edições agendadas 3–7 como parciais, com partes sem confirmação e saída 1, antes deste trabalho. A última usava gemini-3.5-flash-lite. O diagnóstico por canal depende do histórico de entregas. /var/lib/hacker-news e /var/lib/hacker-news-radar têm modo 0700, /var/lib/hacker-news-ops tem modo 2770. O sandbox não tem leitura do conteúdo. A cópia de produção e a verificação da restauração de produção ficam pendentes. Para um backup com o SQLite ativo, o operador deve usar Connection.backup para copiar cada base para diretório privado e fazer integrity_check numa segunda cópia restaurada. Coordenar a pausa de escritores antes de um ponto de restauração comum entre bases. Nunca transportar credenciais para o ensaio.

## Inventário inicial por responsável

| Campos e origem no baseline | Padrão / validação | Consumidor, aplicação e evidência |
|---|---|---|
| B · llm_provider, llm_model | Gemini 2.5 Flash na instalação vazia, par presente em settings.PROVIDERS. JSON legado seguido da última configuração SQLite | Worker ao iniciar execução, bot/painel consultam o catálogo. test_settings e test_runner |
| B · min_score, max_posts | 50, 15. Inteiros 0–10000 e 1–15. Consulta topstories considera 60 candidatos e nota estritamente superior | Coleta da próxima geração. test_generation |
| D · telegram_enabled, whatsapp_enabled | Ambos ativos, ao menos um ativo. Referências TELEGRAM_CHAT_ID e WHATSAPP_NUMBER são destinos restritos | Worker ao preparar entrega, status por parte. test_delivery e test_runner |
| E · dias, hora, fuso, pausa | Todos os dias, 08h00, America/Sao_Paulo, ativo. O timer instalado contém a agenda inicial | Host reserva ocorrência. Próxima execução é estado do agendador |
| F · instrução de abertura, notícias e comentários, templates e seções | Importar texto e ordem de hn_summary. JSON estruturado, limites de transporte e sanitização ficam no código | Gerador na próxima prévia. test_generation e test_hn_summary |
| F · limites de comentários, extração, TTL e crescimento | 5 comentários, 400 caracteres por comentário. CACHE_TTL_DAYS=7, 0 desativa expiração. COMMENT_REFRESH_GROWTH=0.25 | Coleta e cache na geração. test_cache |
| G · credenciais dos provedores, token do bot e conexão Evolution | Somente referência e estado. Chaves de settings.PROVIDERS e runtime_config.CHANNELS. IDs de administradores distintos dos destinos | Host, bot e transportes após aplicar. test_delivery e test_telegram_menu |
| G · séries, revisões, horários e exportação | Agenda por série no Estúdio. Scheduler periódico de 15 minutos | newsletter/studio.db isolado, test_newsletter_studio |
| G · Radar, janela de coleta, orçamento e revisão | Slots de 2h, janela de 90 dias, 3 chamadas/dia e revisão semanal segunda 10h45 | Radar tem SQLite próprio e publica report.json. test_radar_collect e test_radar_integration |
| A/C · login, sessão, permissões, caminhos | Segredo de login fornecido pelo operador, sem valor no inventário. Host monta arquivo de login e estado operacional | Ambos os painéis, validação por rota. test_dashboard |

O esquema inicial é aditivo, definido em operations.SCHEMA, cache.init_db, newsletter_studio e radar_collect.SCHEMA. As bases sintéticas iniciais usam user_version 0. O número correspondente de produção não pôde ser lido.

## Contrato entre frentes

O host materializa o estado com runtime_config.migrate_config(store). Os clientes consultam snapshot(store) com revision e config. request_change(store, changes, actor=..., origin=..., expected_revision=..., request_id=..., restore_revision=...) retorna o id do job. A consulta get_settings_job(id) acompanha fila, execução, conclusão ou rejeição. config_revisions() traz autor, origem e diferenças. model_catalog(config, gemini_only=..., gemini_models=...) inclui o ativo. O host publica dias ISO (1–7), schedule_time HH:MM, schedule_timezone IANA e schedule_paused. Cada execução guarda config_revision.

Foram gerados quatro bancos de ensaio na árvore E0, com configuração SQLite parcial e job de prévia pendente no formato antigo. O backup SQLite e uma segunda restauração passaram por integrity_check e comparação de iterdump em operations.db, cache.db, studio.db e radar.db, todos com user_version 0. O material sintético desta execução está em /tmp/hn-admin-e0/{source,backup,restaurado}. Nenhuma carga de produção participou do ensaio.

## Ativação e reversão sob aprovação do operador

1. Registrar o ID real da imagem, os hashes dos executáveis instalados, o último disparo e o resultado por parte da última edição. Obter backup consistente do estado e testar sua restauração fora dos volumes ativos. Confirmar localmente a causa por canal das entregas parciais.
2. Atualizar o consumidor e materializar o esquema aditivo antes de atualizar os produtores. Conferir revisão, catálogo, usuários e credenciais presentes pelo host. Atualizar ambos os painéis e o bot. O arquivo montado do painel continua de responsabilidade do operador. Trocar o login nesse arquivo e reiniciar o processo recupera o acesso.
3. Para o corte de agenda, suspender o timer existente e aguardar o término da unidade e dos jobs ativos. Preservar os mesmos nomes de timer e serviço. Instalar juntos o novo timer periódico e o serviço que reserva ocorrências no host. Ativar em minuto posterior ao horário já entregue e conferir o ledger. Manter exatamente um timer efetivo. O worker processa a reserva sob a trava do digest. Se o primeiro tick ocorrer fora do minuto da ocorrência, ele registra a omissão. Ticks seguintes recuperam até 60 minutos de atraso. O worker confere a validade de novo ao retirar da fila.
4. A pausa ou uma alteração de agenda invalida a reserva ainda pendente. Retomar só considera horários futuros. A data civil e o instante UTC identificam a reserva. Uma mudança de fuso não abre segunda reserva para uma data já enfileirada. Em transições de horário de verão a hora inexistente é omitida e a hora repetida usa a primeira ocorrência. O painel consulta o instante observado pelo host. Conferir uma prévia antes de habilitar publicação ou reenvio.
5. Para recuar, suspender os produtores e o timer. Concluir a conciliação de partes incertas e identificar jobs que o consumidor antigo desconhece. Manter as tabelas de edições, entregas, tentativas, ocorrências e auditoria. Só religar o timer antigo após passar a última ocorrência já entregue e verificar seu próximo disparo, inclusive o catch-up do Persistent=true. Um rollback de código sobre a base corrente preserva as deduplicações. Restaurar backup anterior a uma entrega real exige conciliação externa antes da retomada.

### Conexões, credenciais e Radar

A fila exibe o resultado de verificações de conexão. O painel habilitado para entregas
também pode solicitar uma mensagem identificada de teste ao destino escolhido.
O worker compara o destino confirmado com a observação atual antes do envio.

Para disponibilizar rotação, instale as unidades `hacker-news-credentials.socket`
e `hacker-news-credentials@.service` e ative o socket. Inclua o volume de
`deploy/coolify/compose.credentials.yaml` no serviço e defina
`HN_CREDENTIAL_SOCKET=/run/hacker-news-admin/credentials.sock` no arquivo de acesso do Coolify.
O socket deve pertencer ao UID do painel (994 neste host). A credencial nova tem
precedência sobre o ambiente do host. O arquivo privado fica em
`/var/lib/hacker-news/credentials.json` e deve integrar o backup protegido.
O worker e o bot carregam o valor atualizado em uso. Use a verificação de conexão
após substituir uma chave. O journal do serviço registra o nome da credencial e o
autor. O serviço adia a substituição se a trava do digest estiver ocupada.

Instale juntos o timer, o serviço do Radar e o worker com
`HN_RADAR_POLICY_PATH`. O worker publica a agenda e a política em
`/var/lib/hacker-news-ops/radar-policy.json`, com leitura pelo grupo operacional.
A opção de pausa e o orçamento afetam a próxima coleta. A avaliação semanal
mantém sua unidade e a Newsletter mantém a agenda de cada série no Estúdio.
