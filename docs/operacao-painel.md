# Operação do painel local

O painel é um processo separado do timer. O código usa Python e SQLite, e a rotina diária continua independente de GitHub e do painel. A instalação de referência está em `deploy/dedicated/`.

## Teste isolado

No checkout de revisão, use um Python 3.11+ com as dependências de `requirements.txt` e execute `python -m unittest`. Os testes simulam as entregas. Use outro diretório em `HN_DATA_DIR` para operar qualquer instância de teste e inicie o painel com `python dashboard.py`. Sem histórico, a tela explica que ainda não houve uma execução. Para usar o painel, forneça `HN_DASHBOARD_USER` e `HN_DASHBOARD_PASSWORD` no ambiente privado do processo.

`python hn_summary.py --preview` consulta HN e o provedor de IA e salva um rascunho local, sem enviar e sem atualizar o marcador de novidades. Pode gravar resumos válidos no cache. `python hn_summary.py` roda uma edição manual com entrega. `--worker` atende ações da fila e `--worker-once` processa uma solicitação, se houver. O worker e o digest precisam usar os mesmos caminhos de estado.

## Instalação com usuários separados

1. Instale uma cópia revisada do código e seu venv em `/opt/hacker-news`, com gravação reservada ao administrador. Crie dois usuários de sistema, `hacker-news` e `hacker-news-web`, e o grupo `hacker-news-ops`. As unidades usam esse grupo para acessar o histórico compartilhado.
2. Crie `/var/lib/hacker-news` como `hacker-news:hacker-news-ops` com modo `0700`. Crie `/var/lib/hacker-news-ops` com o mesmo dono e modo `2770`. O primeiro guarda cache e marcador de novidades. O segundo guarda o histórico, a fila e a trava.
3. Em `/etc/hacker-news`, copie as variáveis do digest para `digest.env` e crie `dashboard.env` a partir do exemplo. Mantenha ambos como `root:root`, modo `0600`, e use uma senha exclusiva do painel. Mantenha `HN_DASHBOARD_ACTIONS=0`.
4. Em uma janela fora das 8h, confirme que nenhum digest está ativo. Faça backup das unidades atuais e do estado existente. Copie `cache.db`, `last_run.json` e `settings.json` para a nova área de estado, se existirem, e ajuste o proprietário. Use o backup online do SQLite ou copie com os processos parados.
5. Instale as unidades de resumo e painel de `deploy/dedicated/`. O serviço de resumo conserva o nome existente para que o timer atual continue a dispará-lo. Execute `systemctl daemon-reload`, valide a próxima execução com `systemctl list-timers hacker-news-summary.timer` e inicie apenas o painel. Confira a geração com `--preview` usando o mesmo usuário e ambiente do digest, ou observe a próxima execução.
6. Acesse por túnel SSH (`ssh -N -L 8796:127.0.0.1:8796 usuario@servidor`) e abra `http://127.0.0.1:8796`. Para acesso sem túnel, use um proxy HTTPS já autenticado e mantenha a aplicação em loopback. As senhas do navegador e as chaves dos canais ficam em arquivos de ambiente separados.

## Liberar e reverter ações

Para permitir prévias e publicações pelo painel, instale a unidade do worker e copie `dashboard-actions.conf` para `/etc/systemd/system/hacker-news-dashboard.service.d/`. Conceda escrita ao grupo no arquivo com `chmod g+w /var/lib/hacker-news-ops/operations.db`. Defina `HN_DASHBOARD_ACTIONS=1`, recarregue o systemd, habilite o worker e reinicie o painel. A aplicação web poderá gravar na base operacional enquanto esse modo estiver ativo, mantendo os dados e credenciais do digest fora do seu alcance.

Primeiro teste uma prévia. Publicar uma prévia entrega aos canais ativos e configurados. Se só o WhatsApp falhar, depois de reconectar a instância use a ação daquele canal. Se alguma parte aparecer como incerta, verifique o canal antes de qualquer decisão manual. A fila não repete entregas já aceitas nem retoma envios com resultado incerto. O WhatsApp pode precisar de novo pareamento na Evolution API.

Para voltar ao modo de leitura, desative o worker, coloque `HN_DASHBOARD_ACTIONS=0`, remova o drop-in de escrita, retire a escrita do grupo com `chmod g-w /var/lib/hacker-news-ops/operations.db` e reinicie o painel. Para voltar à versão anterior do digest, pare o timer, o painel e o worker e aguarde o digest em andamento terminar. Restaure a unidade anterior com seu código, recarregue o systemd e volte a iniciar o timer. Preserve o banco operacional e sincronize o marcador de novidades mais recente, se necessário. Consulte a edição e seus resultados antes de repetir qualquer envio ou restaurar uma cópia antiga.

## Acesso pelo Coolify

O serviço HN FastDigest usa `deploy/coolify/compose.yaml` e publica somente o painel em `hacker-news.thierryrenematos.tec.br`. A porta 8796 fica interna ao Docker. O container lê `/var/lib/hacker-news-ops` e um arquivo separado com o login do painel, A base operacional tem escrita para enfileirar alterações de configuração, e o arquivo de login é montado somente para leitura. O worker no host aplica a configuração sem liberar ações de publicação. O horário mostrado é a próxima ocorrência das 08h de Brasília, conforme o timer instalado no host.

Para reconstruir a imagem, use `docker build -f deploy/coolify/Dockerfile -t hn-fastdigest-dashboard:05c6d7e .` no checkout e reinicie o serviço pelo Coolify. A composição utiliza os IDs do usuário e do grupo desse servidor. Em outro host, ajuste esses IDs e as permissões do arquivo de acesso. A rotina e as credenciais de envio ficam com o systemd no host.

## Estúdio de newsletter

O painel privado usa `/state/newsletter/studio.db` para séries e revisões. No host, o arquivo fica em `/var/lib/hacker-news-ops/newsletter/`, com acesso do usuário `hacker-news-web`. Preserve esse banco ao atualizar o painel. As rotas de pautas e exportação Markdown permanecem disponíveis.

O timer `hacker-news-newsletter.timer` verifica as séries habilitadas a cada 15 minutos em processo separado, sem acesso de rede. Ele lê as edições e o Radar e gera um rascunho por série e horário de Brasília. A série nova começa pausada. Ligue a geração na tela da série quando estiver pronta para usar. A revisão salva é a referência para prévia e exportações HTML, texto e EML.

Para suspender a geração, desative a opção na série ou pare o timer. Para reverter o painel, use a imagem anterior e mantenha o banco com as revisões.
