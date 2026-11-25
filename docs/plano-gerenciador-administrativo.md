# Plano de evolução do gerenciador administrativo do HN FastDigest

**Data de referência** 25/11/2026 · **Estado** proposta para execução posterior · **Primeiro marco** configurar, agendar e pré-visualizar um digest pelo painel.

O administrador deve conseguir alterar o comportamento do serviço sem editar Python, arquivos de ambiente ou unidades do systemd para cada ajuste. Para cada mudança, o painel deve responder a três perguntas: qual valor está ativo, quando o novo valor terá efeito e qual edição o utilizou. A evolução aproveita o painel Python, o SQLite e o worker existentes. A investigação de desempenho ficou para outro ciclo.

## 1. Ponto de partida

| Área | Comportamento observado | Consequência para a adaptação |
|---|---|---|
| Produção | O painel publicado roda no Coolify. Digest, worker, bot e timers rodam no host. Há ainda um painel systemd de acesso local. A imagem web monta o estado operacional e um arquivo próprio de login. | Versionar e testar os dois lados da fila. Documentar a função do painel local e quem pode escrever por ele. |
| Configuração | A configuração efetiva combina padrões, dados legados em JSON e configuração persistida em SQLite. O painel pode usar dados da última execução para exibir estado. Já existem histórico de configuração, fila e trava. | Migrar os valores efetivos e distinguir “aplicado”, “observado na última execução” e “solicitado”. |
| Telegram | O bot aceita comandos de menu, mostra modelo e situação da credencial, troca provedor/modelo e enfileira envio imediato. Autoriza pelo chat privado configurado ou pelos IDs de administradores. A troca de modelo escreve diretamente na configuração. O pedido de envio usa os canais ativos. | Preservar comandos e notificações de resultado. Unificar a escrita e mostrar os destinos antes do envio. Separar permissão administrativa de destino de entrega. |
| Painel | O acesso atual usa HTTP Basic. A página de configuração edita modelo, nota mínima, quantidade e canais. O deploy restringe o catálogo a Gemini. A aplicação implementa prévia, publicação e reenvio, com essas ações desabilitadas no painel publicado. | Migrar o acesso sem perder edição e leitura. Habilitar cada ação após testar a autorização e o worker que a executa. |
| Digest | O gerador coleta posts e comentários, usa IA e cache, cria edição e registra métricas e entregas por canal. Há modelos, instruções editoriais, seções e regras de apresentação em código. | Separar preferências editoriais, limites aceitos pelos provedores e invariantes do transporte. Conservar os resultados das edições antigas. |
| Agenda | O timer do digest está configurado para 08h em America/Sao_Paulo. O painel Coolify calcula o próximo horário separadamente. Na inspeção, o timer aguardava e a unidade da última execução constava como falha. | Registrar a causa a partir do histórico e do journal antes do piloto. Exibir saúde do agendador e resultado da edição como informações distintas. |
| Newsletter e Radar | O Estúdio já possui séries, agenda, revisões e exportação. O Radar possui banco, projeção de leitura, limites de uso da IA, agenda de coleta e avaliação semanal. | Usar as telas e os processos existentes. Cada rotina deve manter seu estado, orçamento e política de execução. |

Referências para a implementação: [configuração](../runtime_config.py), [operações e fila](../operations.py), [worker](../runner.py), [bot](../telegram_menu.py), [inicialização do painel publicado](../deploy/coolify/start.py), [operação do painel e do Estúdio](operacao-painel.md) e [operação do Radar](operacao-radar.md).

## 2. Fase de adaptação

Antes de abrir novas telas, o integrador prepara um inventário por campo com nome, valor efetivo de origem, consumidor, regra de validação, sensibilidade, padrão para instalações novas, momento de aplicação e teste que comprova o efeito. Para credenciais, registrar somente referência e estado. Usar a matriz abaixo para distribuir essa investigação.

| Grupo | Adaptar primeiro | Comportamento a preservar ou validar |
|---|---|---|
| Seleção | Nota mínima, máximo de posts e critérios de coleta. Mapear limites de comentários e conteúdo extraído. | A migração reproduz os critérios atuais. Mostrar a diferença entre uma coleta vazia e uma fonte indisponível. |
| IA e conteúdo | Catálogo de provedores/modelos, modelo ativo, instruções para introdução, posts e comentários, tamanho e seções. | Primeiro importar o catálogo e os textos atuais. Manter o contrato JSON validado pelo gerador. Expor o cadastro de modelos somente para provedores que o serviço já suporta. |
| Cache | Validade e reutilização por conteúdo, modelo e revisão das instruções relevantes. | Mudança editorial produz nova geração nas partes afetadas. Edições já salvas continuam legíveis. |
| Distribuição | Ativação, destino e formato de Telegram e WhatsApp, conexão Evolution e usuários autorizados do bot. | Diferenciar habilitado, credencial presente, conexão testada e entrega aceita. Mostrar destino mascarado quando adequado. |
| Agenda e operação | Dias, horário, fuso, pausa, prévia, envio, reenvio por canal, histórico de tentativas e falhas. | Preservar horário atual, deduplicação e recuperação após reinício. Um resultado incerto exige conciliação antes de repetir o envio. |
| Rotinas complementares | Séries e horários do Estúdio, frequência e janela do Radar, limite de consultas e revisão semanal. | Preservar rascunhos e revisões. A coleta do Radar respeita a janela reservada ao digest mesmo quando o horário principal muda. |

**Contrato proposto.** A web e o bot enviam ao worker alterações dos campos editados com identidade do autor, origem, revisão esperada e identificador da solicitação. O worker valida a revisão e aplica a mudança e seu histórico na mesma transação. Uma solicitação repetida devolve o resultado existente. Uma edição concorrente mostra o conflito e permite recarregar os valores. Cada execução registra a revisão usada ao iniciar. Restaurar uma configuração cria nova revisão auditável.

**Compatibilidade.** Começar com mudanças aditivas de banco e leitores compatíveis. Reproduzir a precedência atual de configurações no primeiro carregamento. A migração precisa poder rodar duas vezes sobre a mesma cópia. Testar instalação vazia, histórico antigo, configuração parcial, provedor ativo fora do catálogo reduzido da web e jobs pendentes no formato atual. Só desativar o caminho de escrita antigo depois de atualizar ambos os painéis, o bot e o worker.

## 3. Entregas e critérios de aceite

### E0 · Consolidar a versão de partida

- Comparar a árvore de desenvolvimento, o código em `/opt/hacker-news`, as unidades instaladas e a imagem do Coolify. Há mudanças locais em geração, operações, bot, testes e documentação. Identificar sua origem e incorporá-las à revisão de integração de forma rastreável antes de criar worktrees.
- Registrar revisão ou hash, versões do esquema, serviços, permissões e caminhos de dados. Obter cópia consistente dos bancos para restauração controlada. Usar dados sanitizados nos testes e destinos simulados.
- **Aceite.** O integrador consegue explicar qual versão executa cada função, reproduzir um digest de teste e distinguir uma falha já existente de uma regressão. O inventário tem um responsável para cada parâmetro.

### E1 · Unificar configuração e adaptar os clientes existentes

- Expandir `runtime_config.py` e o armazenamento atual com migração, validação e revisão. Compartilhar o catálogo entre bot, painel e gerador. A política de modelos permitidos deve ser explícita e representar o modelo já ativo.
- Adaptar a configuração existente do painel, o painel local e o bot ao contrato. O worker confirma aplicação ou rejeição. Atualizar mensagens, inclusive para credencial ausente, conflito de revisão e worker indisponível.
- **Aceite.** Uma alteração pelo bot aparece no painel e vice-versa. Duas alterações feitas sobre a mesma revisão não se sobrescrevem. Reiniciar serviços preserva configuração, autor e solicitações pendentes.

### E2 · Login e operação básica em /admin

- Introduzir login administrativo, sessão com expiração e logout. Definir provisionamento inicial e recuperação de acesso pelo operador do host. Proteger rotas e ações no servidor, inclusive as existentes do Estúdio. Manter proteção CSRF e usar cookie protegido em HTTPS.
- Mostrar configuração ativa, revisão, alterações pendentes e resultado de aplicação. Agrupar seleção, IA, canais, destinos e agenda. Fornecer histórico com autor e diferenças. Definir como o acesso local e os links antigos atravessam a migração.
- Fazer o host calcular e publicar a próxima execução a partir da agenda aplicada. Proposta para o digest: um timer periódico consulta a agenda persistida, reserva cada ocorrência uma única vez e registra execução ou motivo da omissão. Antes do corte, definir a janela de recuperação de ocorrência perdida, o comportamento ao alterar fuso e o efeito de retomar uma agenda pausada. Testar a troca mantendo somente um disparador efetivo.
- Liberar prévia como primeira ação do administrador. Mostrar conteúdo e canais previstos sem enviar mensagens nem avançar o marcador de novidades.
- **Aceite do primeiro marco.** Entrar, mudar modelo, quantidade, canais e horário, conferir a configuração pelo Telegram e gerar prévia. O painel mostra próxima ocorrência no fuso escolhido e a revisão da prévia. Pausa e reinício não geram envios duplicados. Logout invalida a sessão e acesso direto a uma ação exige autorização.

### E3 · Controle editorial e publicação

- Disponibilizar instruções e templates versionados, com limites e variáveis documentadas. Usar conteúdo de exemplo para enxergar a diferença antes de aplicar. Incluir configurações de comentários, seções e validade do cache conforme o inventário.
- Associar a prévia à revisão editorial. Exibir edição e destinos ao publicar. Definir o que acontece se o destino mudar após a prévia e exigir nova confirmação quando o envio apresentado ao administrador mudar.
- Expor o resultado por canal e por tentativa. Reaproveitar as regras do worker para tentar novamente apenas as partes elegíveis. No Telegram, mostrar quais canais receberão o digest antes de confirmar o envio imediato.
- **Aceite.** Uma alteração de instrução aparece em nova prévia mesmo com cache preenchido. Edição antiga conserva seu conteúdo. Falha exclusiva no WhatsApp pode ser tratada sem repetir as partes aceitas pelo Telegram.

### E4 · Integrações, Newsletter e Radar

- Permitir testar conexões e substituir credenciais com acesso administrativo. O serviço responsável no host recebe a atualização por canal protegido e publica o resultado mascarado. Manter o valor de segredos fora da fila comum, do histórico e dos logs. Testar rotação, erro e recuperação do bot após troca de token.
- Administrar destinos e IDs autorizados separadamente. Disponibilizar envio de teste identificado para destino escolhido e registrar quem o solicitou.
- Integrar acesso às séries, revisões e exportações existentes. Expor estado, janela, orçamento e próxima execução do Radar. Registrar para cada controle qual processo o aplicou e quando. Manter separados os dados da newsletter, a base do Radar e o histórico operacional.
- **Aceite.** O administrador identifica uma conexão indisponível, troca a credencial e verifica o resultado. Alterar uma série afeta apenas seus rascunhos. Alterar a janela do Radar não cria uma entrega de digest.

## 4. Distribuição entre agentes

O agente integrador estabelece uma revisão-base comum a partir de E0. Cada agente recebe uma worktree e uma tarefa com entradas, arquivos sob sua responsabilidade, dependências e critério de aceite. Registrar decisões de contrato antes de iniciar consumidores em paralelo.

| Agente | Responsabilidade e arquivos principais | Dependências e entrega para integração |
|---|---|---|
| A · Integração e operação | E0, revisão-base, mapeamento host/Coolify, matriz de compatibilidade, implantação e reversão. Coordena mudanças compartilhadas em arquivos de deploy. | Começa primeiro. Entrega inventário, ambiente de ensaio e ordem de publicação. Integra os demais por marco. |
| B · Configuração e worker | Contrato e migração em `runtime_config.py`, `operations.py`, `runner.py` e catálogo de modelos. | Após E0, publica exemplos de consulta, atualização, conflito e estados do job. É responsável por integrar alterações nesses arquivos, inclusive extensões pedidas por outros agentes. |
| C · Painel e acesso | Login, autorização, sessões, rotas, configuração, estados e ações. Responsável por `dashboard.py`, `dashboard_backend.py` e telas comuns. | Pode iniciar protótipos e testes de sessão após E0. Integra escrita e prévia com o contrato de B. Recebe componentes específicos de Estúdio/Radar de G. |
| D · Telegram e entrega | `telegram_bot.py`, `telegram_menu.py`, adaptadores e testes de entrega. Migra callbacks, status, confirmação e notificações para o contrato compartilhado. | Começa com os exemplos de B. Combina com C a apresentação de destinos e com B a deduplicação. |
| E · Agenda do host | Cálculo de ocorrências, pausa, recuperação, estado observado e testes com relógio controlado. Propõe as unidades de serviço a A. | Depende do esquema de agenda de B. Entrega a C a mesma informação de próxima execução usada pelo host. |
| F · Geração e edição | `generation.py`, `hn_summary.py`, `cache.py`, instruções, templates, compatibilidade com edições antigas. | Define com B as revisões que afetam o cache e entrega a C exemplos de prévia por canal. Atua principalmente em E3. |
| G · Integrações e rotinas | Fluxo de troca de credenciais no host, Estúdio, scheduler da newsletter, Radar e suas projeções. | Entra em E4 com contratos de acesso e agenda estáveis. Encaminha alterações em arquivos comuns a seus responsáveis. |

**Ordem de execução.** E0 → contrato de B → frentes C, D e E em paralelo → integração e aceite do primeiro marco → F e conclusão da publicação em C/D → G e validação das integrações. Com poucos agentes disponíveis, uma pessoa ou agente pode assumir mais de uma frente em ondas. A cada entrega, informar revisão-base, migrações, testes executados, limitações e mudança esperada para o operador.

## 5. Validação, publicação e reversão

1. **Ensaio isolado.** Rodar a suíte existente com `python -m unittest` no ambiente do projeto. Acrescentar regressões para migração repetida, conflito de revisão, job duplicado, acesso após logout, pausa e recuperação da agenda, prévia sem entrega, falha parcial e resultado de envio incerto. Usar relógio controlado, IA simulada e canais de teste.
2. **Teste de ponta a ponta.** Com painel em contêiner e worker em processo separado, migrar uma cópia do estado antigo. Simular trabalhador indisponível, alterar pelo painel, retomar a fila, consultar pelo bot e gerar prévia. Conferir versão aplicada, destinos, próxima execução e histórico. Repetir no caminho inverso, alterando pelo bot.
3. **Publicação gradual.** Registrar imagem, revisão do host e última ocorrência concluída. Fazer backup consistente e validar restauração. Publicar esquema aditivo e consumidor compatível antes dos novos produtores. Ativar login e configurações, depois agenda e prévia. Liberar publicação e reenvio após o piloto. Verificar o primeiro ciclo agendado por edição e canal.
4. **Reversão.** Suspender novas ações, identificar jobs pendentes e entregas em andamento, voltar às versões compatíveis e restaurar um único agendador. Preservar histórico recente de entregas e reconciliar resultados incertos antes de qualquer retomada. Ensaiar a reversão com uma ocorrência já entregue para demonstrar que ela não se repete.

**Conclusão do projeto.** Cada parâmetro do inventário tem um controle administrativo ou uma justificativa documentada para continuar sob responsabilidade do operador. O administrador consegue configurar, revisar, executar e diagnosticar o serviço. O aceite final inclui demonstração pelo painel e pelo bot, verificação de uma ocorrência agendada e recuperação de uma falha parcial de entrega.
