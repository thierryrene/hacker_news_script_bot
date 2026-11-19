# Plano de evolução do HN FastDigest

A rotina de produção permanece no timer systemd às 08h de Brasília. O desenvolvimento acontece em outro checkout, sem copiar o `.env`, disparar mensagens ou escrever nos bancos de produção. O painel é local e separado do agendamento.

| Fase | Entrega | Critério de aceite |
|---|---|---|
| 1 · Base | Histórico SQLite separado do cache, com origem, estado, horário, duração, modelo, contagens, edição e dados de envio por parte. Distinguir coleta indisponível, ausência real de notícias, edição degradada e falha de entrega. | Uma edição fica disponível antes da primeira postagem. O último envio continua distinguível da última geração. Registros operacionais não contêm tokens, URLs autenticadas ou números de telefone. |
| 2 · Geração | Validar os dados da IA e associar cada resumo pelo ID. Congelar modelo por execução. Pular downloads de comentários usados do cache. Limitar downloads e restringir destinos internos. Preservar credenciais e formato dos canais. | Timeout da fonte é erro. Lista válida vazia tem estado próprio. Resposta fora de ordem é associada pelo ID. Campo inválido ou lote incompleto não corrompe o cache. Um modo de prévia não publica nem altera novidades. |
| 3 · Leitura | Painel privado, responsivo, com Hoje, Histórico, edição detalhada e Configuração. Mostrar próximo horário do timer, último resultado por canal, modelo, tempo, cache e situação das credenciais sem expor seus valores. Busca e filtros por data/tema. | O painel pode iniciar em modo de leitura, funciona com dados vazios e reflete a edição exata. O timer funciona com o painel desligado. O serviço web roda com usuário próprio e acesso restrito. |
| 4 · Controles | Acionar prévia, publicação da edição salva, nova tentativa seletiva e edição de filtros/canais/modelo. Timer, CLI e bot usam a mesma trava da rotina. Ações manuais passam por fila local e registram autor. Salvamento de configuração validado e transacional. | Duplo clique não duplica publicação. Repetir uma falha do WhatsApp não reenvia Telegram. Interrupção após início da transmissão resulta em entrega incerta e exige revisão. Um POST exige autenticação e proteção CSRF. |
| 5 · Operação | Medir estágios, dividir partes longas do Telegram, limitar o encurtador, permitir edição semanal de leitura e recuperar o sistema com backup e rollback. Operar inicialmente em modo sombra e comparar o conteúdo renderizado. | Partes respeitam limite e HTML. A edição semanal reutiliza edições locais e não cria envios. Testes cobrem falhas, retomada e compatibilidade. Após validação com dados isolados, pode-se ativar o painel em leitura e liberar ações separadamente. |

## Organização do trabalho

- Agente de persistência: banco, histórico, resultados, fila, configurações, trava e testes.
- Agente de geração: coleta, cache, validação da IA, captura da configuração e testes.
- Agente de interface: painel, autenticação, CSRF, navegação, histórico, filtros e telas de controle.
- Integração: orquestração, CLI, worker, entregas, testes ponta a ponta e instruções de instalação e rollback.

## Migração e operação

1. Testar em checkout e banco isolados com credenciais fictícias e respostas simuladas. Manter os canais atuais ativos por padrão, a regra de mais de 50 pontos, 15 notícias e o horário do timer.
2. Fazer backup consistente de `data/` e das unidades do systemd. Copiar somente código revisado e migrar adicionando a base operacional. O cache e os marcadores atuais permanecem compatíveis.
3. Validar coleta/prévia localmente e só depois observar uma execução agendada. Publicar no painel apenas eventos e dados editoriais. O histórico começa a partir desta implantação.
4. Instalar o painel em endereço local e acessar por túnel SSH ou proxy autenticado. Começar em leitura, verificar a saúde e liberar o worker e as ações separadamente.
5. Em rollback, parar painel e worker e voltar para a versão anterior do executável e das unidades. Preservar o banco de histórico para diagnóstico. Se uma entrega estiver incerta, verificar o canal antes de repetir.

O WhatsApp precisa de pareamento na Evolution API. Alterar a aplicação não substitui essa ação. Um teste que envia aos destinos reais deve ser tratado como publicação.

## Verificação antes de ativar em produção

| Cenário | Como verificar | Resultado esperado |
|---|---|---|
| Fonte indisponível ou rodada vazia | Simular timeout e, separadamente, uma resposta válida sem itens elegíveis. | Estados distintos. Nenhum canal é chamado. |
| Retorno da IA incompleto ou fora de ordem | Em respostas simuladas, variar ordem e formato e retirar um ID. | Cada resumo fica ligado ao ID correto. A lacuna é visível e não entra no cache como texto válido. |
| Clique repetido e concorrência | Enviar a mesma publicação duas vezes e solicitar execução enquanto a trava está em uso. | Um pedido na fila. A rotina agendada aguarda a operação ativa por até três minutos antes de sinalizar falha. |
| Prévia e publicação | Gerar com destinos simulados, abrir a edição e publicar a partir dela. | Nenhum envio ou avanço do marcador na prévia. O texto publicado é o texto salvo por canal e parte. |
| Falha da Evolution API | Simular instância desconectada, confirmar Telegram e depois repetir o WhatsApp. | Telegram continua confirmado. Só o WhatsApp faz nova tentativa. |
| Interrupção durante envio | Simular resposta incerta ou deixar uma tentativa em andamento e recuperar sob a trava. | A entrega fica incerta. Nenhuma repetição automática. |
| Isolamento do painel | Consultar sem credenciais web, tentar ação em modo leitura e abrir com a base ausente. | Login obrigatório, ação bloqueada e nenhum arquivo criado pelo painel em modo leitura. |
| Reversão | Parar o painel e o worker e conferir o próximo disparo. | O timer segue previsto para as 08h. As edições ficam disponíveis para diagnóstico no banco operacional. |

A implementação foi desenvolvida na branch `feat/local-digest-panel`. Na revisão isolada, foram usados mocks de canais e bancos temporários. O teste com os canais de produção depende de uma ativação separada e, no caso do WhatsApp, de reconexão na Evolution API.
