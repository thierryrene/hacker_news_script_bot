# Plano de ação de UX e UI do HN FastDigest

A experiência deve responder rapidamente a três perguntas: **o que vale ler hoje, o que mudou no Radar e como foi a entrega?** A área Newsletter passa a organizar a preparação editorial com os dados que já existem. A Visão geral continua sendo a entrada. O trabalho em interface não muda a geração, a entrega, o agendamento do digest das 8h de Brasília nem o piloto do Radar.

## Ponto de partida

A auditoria autenticada em produção cobriu as sete telas existentes na ocasião, em Chromium a 1.366, 390 e 320 px. A área Newsletter foi publicada depois e já foi verificada nessas três larguras.

| Evidência da auditoria | Consequência para o plano |
|---|---|
| Em 390 px, **Abrir edição** estava a cerca de 2.850 px do topo. A taxa agregada de aceitação não mostrava qual canal falhou na edição mais recente. | Subir edição, horário e resultado por canal. Manter os indicadores históricos numa seção própria. |
| Em 320 px, o documento de Histórico atingiu 418 px de largura e o da Edição, 438 px. | Corrigir o transbordamento da página e preservar todas as informações das tabelas. |
| O Radar mostrou 399 entradas de fonte já abertas para 11 sinais. A Leitura semanal apresentou 58 notícias numa lista contínua. | Dar prioridade à varredura e carregar o detalhe completo conforme a pessoa decide investigar. |
| O Histórico mostrava modelo com “—” nas cinco edições, apesar do registro nas execuções. A Configuração redireciona para a Fila após Salvar. | Usar o modelo da execução da edição e devolver o resultado do salvamento no contexto do formulário. |

Esses números são uma referência da auditoria, não metas de volume. O teste de aceitação deve repetir os cenários com edições atuais, histórico mais longo e dados ausentes ou parciais.

## Fases e critérios para liberar

| Fase | Entrega | Critério de aceite |
|---|---|---|
| **1 · Fundamentos e primeiro olhar** | Corrigir responsividade. Subir edição mais recente, horário previsto e entregas para o topo. Separar situação atual de indicadores históricos. Padronizar tipografia, espaços, botões, foco e estados. | **Abrir edição** fica visível sem rolar a 390 × 844 px e exige um clique. É possível identificar qual canal falhou pelo topo. A 320 px o documento não rola na horizontal e nenhuma coluna necessária desaparece. |
| **2 · Leitura e operação** | Reorganizar Edição, Histórico e Leitura da semana. Melhorar navegação e feedback de configuração. | A pessoa encontra conteúdo, versão por canal e entregas sem percorrer todos os artigos. O Histórico usa o modelo da execução, não o modelo atual. O resultado de um salvamento aparece na própria Configuração, e o registro continua na Fila. |
| **3 · Radar e Newsletter** | Compactar o índice do Radar, criar fichas com links estáveis e ligar evidências ao fluxo editorial da Newsletter. | A fonte de um sinal é alcançável em até duas ações a partir do cartão. A lista completa de fontes não está no HTML do índice. O Markdown baixado corresponde ao que foi apresentado para revisão. |
| **4 · Propostas a testar** | Experimentar Hoje em 90 segundos, comparação entre sinais e, quando houver histórico suficiente, mudanças desde a última visita. | O teste de uso mostra se as propostas ajudam a entender o dia, comparar hipóteses e decidir o que ler ou investigar. Cada recurso pode ser desativado separadamente. |

## Desenvolvimento por fluxo

### Visão geral e navegação

- Criar um bloco **Última edição** com data, número de notícias, breve resumo e ação primária **Abrir edição**. Na mesma área, consultar as entregas pelo ID dessa edição e mostrar o resultado por canal, por exemplo “Telegram 6/6 partes aceitas” e “WhatsApp desconectado”. Manter a última edição disponível para leitura em destaque quando houver uma prévia ou execução em andamento. Distinguir horário previsto da execução observada e aceitação da API de leitura pelo destinatário.
- Manter os filtros de 7, 30 e 90 dias, gráficos e ranking em **Indicadores do período**. Conservar denominadores e alternativas textuais. Dados operacionais como cache e duração ficam no bloco **Operação**, com acesso pela página.
- No desktop, manter as rotas atuais visíveis. No celular, testar os grupos **Edições** (Histórico e Leitura da semana) e **Operação** (Configuração e Fila), com Visão geral, Radar e Newsletter identificáveis. Todas as áreas existentes devem continuar alcançáveis em até duas ações a partir da entrada. Preservar URLs e filtros em links e ao voltar de uma ficha.

### Edição, Histórico e Leitura da semana

- Dividir o cabeçalho da Edição em **conteúdo** e **entregas**. Explicar “Parcial” indicando a parte ou o canal correspondente. Adicionar atalhos para Notícias, Texto por canal, Entregas e Execução. Manter o texto original acessível.
- No Histórico, recuperar o modelo usando a execução que gerou a edição. Aplicar filtros de data à meia-noite de Brasília, com teste para registros próximos da virada do dia. Em tela estreita, usar cartão ou linha empilhada com data, conteúdo, canais e modelo. Aplicar a mesma abordagem à Fila quando as colunas couberem melhor em blocos. Tabelas que exigem duas dimensões devem rolar dentro do próprio contêiner.
- Renomear o rótulo **Semanal** para **Leitura da semana**, mantendo `/semanal`. Organizar destaques por tema, permitir filtrar e acessar a lista completa com vínculo à edição de origem. Manter a deduplicação de notícias.
- Após salvar configuração, indicar **Recebida**, **Aplicada** ou **Recusada** perto do formulário. Mostrar a configuração efetiva após a confirmação e oferecer um motivo legível quando o worker recusar. Usar o identificador da solicitação para acompanhar o resultado. Validar em fila isolada, com respostas lentas, falhas, atualização da tela e duplo clique sem novo enfileiramento. Manter permissões e rastreabilidade da Fila.

### Radar e área Newsletter

- No Radar, cada cartão mostra **o que mudou**, a hipótese em uma frase, tração, evidência e contagem de fontes. As fichas usam o ID estável do sinal e preservam a seleção de 7, 30 ou 90 dias e o tema ao voltar. O backend atual recorta a linha do tempo, enquanto pontuação e fontes vêm do relatório agregado. Recalcular os números para o período selecionado ou identificar o escopo junto ao número. Evidências mais antigas podem continuar relevantes e devem indicar que estão fora do recorte.
- Na ficha, separar referências que sustentam fatos, contrapontos e próximos pontos a verificar. Mostrar data, tipo de fonte e links distintos para **Discussão no HN** e **Fonte original**, quando disponíveis. Listas longas de fontes devem aparecer sob demanda. Acessar uma citação por teclado deve levar ao registro correspondente.
- Na Newsletter, ordenar a tela em **Pauta sugerida**, **Leituras e sinal**, **Revisão e exportação**. Explicar recorrência, variação e cobertura insuficiente no ponto em que o número aparece. Indicar quando um sinal provém da síntese semanal do Radar e não do mesmo período das edições. Preservar filtros de 7, 14 e 30 dias, links e exportação Markdown. Validar que prévia e exportação no mesmo recorte usam a mesma composição. Para preservar a versão exata quando o Radar atualizar entre os cliques, acrescentar uma versão congelada para exportação. Este fluxo prepara o material e mantém a decisão de publicação com o editor.

### Experimentos

1. **Hoje em 90 segundos.** Reaproveitar a edição salva para mostrar até três leituras e incorporar um sinal recente do Radar com o motivo do destaque. Começar com os dados já disponíveis. O teste é a pessoa conseguir explicar a pauta do dia e escolher o que abrir em até 90 segundos.
2. **Mesa de evidências.** Comparar dois sinais no mesmo recorte, exibindo tração, qualidade e quantidade de fontes, contrapontos e o próximo dado a verificar. Guardar a seleção na URL. Empilhar por critério no celular. O teste é conseguir justificar qual sinal merece acompanhamento usando as fontes.
3. **Desde a última visita.** Introduzir versões de sinais antes de informar o que mudou. Comparar novas fontes, artigos e mudanças de estado por IDs estáveis. Usar uma marca local de leitura no navegador. Sem histórico comparável, mostrar só o estado atual. Testar duplicatas, correções e primeira visita.

## Validação, implantação e reversão

- Usar três frentes de trabalho: navegação e leitura, Radar e Newsletter, acessibilidade e validação. A integração cuida dos contratos de dados, compatibilidade de rotas e publicação em etapas após o aceite.
- Preparar uma versão paralela com dados de teste representativos e os atos de envio bloqueados. Usar dados somente leitura na navegação e um banco descartável com worker isolado para testar gravações. Staging não monta o estado de produção. Cobrir estados sem dados, prévia, parcial, erro, em andamento, títulos longos e análise desatualizada. Repetir os fluxos com o CDN bloqueado. Conferir desktop e 320, 390 e 768 px, zoom de 400%, teclado, foco desobstruído, contraste, rótulos e leitura das alternativas aos gráficos. Meta de toque para ações principais: 44 × 44 px. [WCAG 2.2 sobre tamanho de alvo](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html)
- Verificar login, rotas salvas, filtros, exportação, integridade dos dados e fluxo de configuração. Comparar o mesmo conjunto de dados antes e depois. Na amostra de 11 sinais, usar como meta reduzir pelo menos à metade o HTML inicial e mostrar até três referências por cartão, com todas as fontes na ficha. Usar snapshots visuais e medir as quatro tarefas básicas: abrir edição, localizar o canal com problema, encontrar uma fonte e confirmar uma configuração.
- Fazer uma rodada curta de uso com quem lê ou opera o painel. Registrar sucesso, tempo, número de ações e interpretações incorretas. Usar dados de teste para simular a troca de configuração e evitar afetar a próxima edição real.
- Publicar cada fase no Coolify separadamente, com identificadores imutáveis para a imagem candidata e a anterior. Não abrir portas adicionais. Ativar recursos experimentais por configuração. Após cada atualização, validar HTTPS, autenticação, telas legadas e temporizadores. Em caso de regressão, desativar o recurso ou reverter só a imagem do painel. Preservar os bancos, o timer do digest, o piloto do Radar e os envios atuais.

O primeiro lote é a **Fase 1**, porque corrige o acesso móvel e melhora as tarefas mais frequentes com o menor impacto sobre os dados e a operação.
