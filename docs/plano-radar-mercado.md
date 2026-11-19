# Plano de ação do Radar de Mercado

O Radar acompanha mudanças que aparecem nas discussões do Hacker News e mostra o que merece investigação. A primeira versão cobre IA, infraestrutura e ferramentas para desenvolvedores. Ela roda em paralelo ao digest, apresenta até cinco sinais por semana e mantém a experiência atual como ponto de entrada.

## Limites da primeira versão

- **Digest e canais.** Preservar o timer das 8h de Brasília, seleção de notícias, formato da edição, configurações, cache, destinos e política de reenvio. O Radar não publica em Telegram ou WhatsApp.
- **Painel.** Manter Visão geral como página inicial e preservar Histórico, Semanal, Configuração, Fila e detalhes de edição. Adicionar Radar como aba secundária, atrás de uma configuração de ativação. A leitura semanal do digest continua em Semanal. O resumo semanal do Radar fica na própria aba.
- **Execução.** Usar coletor, agenda, banco e trava próprios. Dar à rotina do digest prioridade sobre CPU e cota do Gemini. Se o Radar falhar, o painel atual continua funcionando e o Radar exibe a data da última atualização.
- **Dados.** Contar histórico a partir da primeira coleta. Identificar períodos sem cobertura e amostras insuficientes. Preservar uma linha do tempo auditável das fontes e avaliações.

## Etapas e critérios de aceite

| Ordem | Entrega | Critério para avançar |
|---|---|---|
| 1 | Medir a duração e o consumo do digest atual, registrar os limites de coleta e configurar o ambiente isolado do Radar. | O timer, os envios, o histórico e o salvamento de configurações passam por verificação de regressão. Desligar o Radar deixa o painel e o digest operacionais. |
| 2 | Coletar notícias novas e Show HN pela API oficial. Registrar ID, publicação, horário de observação, feed, posição, pontuação e comentários. Revisitar itens recentes para medir aceleração. | Uma reexecução da coleta no mesmo intervalo não duplica observações. Valores ausentes ficam distintos de zero. Uma falha de coleta produz uma lacuna explícita no histórico. |
| 3 | Agrupar posts sobre o mesmo tema e distinguir repercussões do mesmo evento de evidências independentes. | Um anúncio reproduzido em cinco links conta como um evento. Três relatos com origem independente seguem acessíveis separadamente. Há como revisar agrupamentos incorretos. |
| 4 | Calcular tração e evidência separadamente e gerar análise estruturada com Gemini. | Cada fato relevante tem uma referência que abre para revisão. Toda hipótese traz contraponto ou indica que falta evidência para construí-lo. Um post viral isolado pode ter tração alta, mas não confirma um sinal. |
| 5 | Exibir a aba privada Radar e montar uma síntese semanal de até cinco sinais. | É possível ver a evolução em 7, 30 e 90 dias, abrir fontes e entender por que um sinal mudou de estado. A lista contém menos de cinco sinais quando a evidência é insuficiente. A publicação de mensagens não faz parte dessa etapa. |
| 6 | Avaliar em paralelo ao digest por três a quatro semanas antes de ampliar a divulgação. | Revisar sinais úteis, repercussões tratadas como tendência e temas relevantes omitidos. Comparar a antecedência do Radar com a primeira aparição no digest e conferir o impacto em execução e cota. |

## Método de análise

**Tração** combina crescimento de pontos e comentários, recorrência em janelas diferentes e diversidade de discussões. Comparar posts com idade semelhante evita favorecer um item antigo só pelo total acumulado. Para cada classificação, mostrar os valores observados e o período de comparação.

**Evidência** considera a origem e a independência das fontes, a presença de dados verificáveis e relatos concretos de uso, migração ou adoção. O registro distingue anúncio oficial, teste independente, relato da comunidade e inferência. URLs repetidas, republicações e comentários sobre o mesmo anúncio contam como repercussão. Queixas de preço, lançamentos, mudanças regulatórias, contratação e incidentes podem orientar hipóteses diferentes, mesmo quando recebem níveis semelhantes de atenção.

A ficha de cada sinal contém fato observado, fontes datadas, entidades envolvidas, quem pode ser afetado, hipótese de mercado, contraponto e o próximo indicador a verificar. O Gemini propõe a síntese e associa afirmações aos IDs de fonte que recebeu. O código valida os IDs, os campos e a presença de evidência antes de exibir a análise. Contagens e janelas vêm dos dados armazenados. A confiança deve cair quando houver uma única origem ou informações conflitantes.

## Experiência no painel

- **Emergentes.** Mostra o que mudou recentemente e por que o assunto entrou no radar.
- **Em acompanhamento.** Mostra uma linha do tempo de tração, fontes independentes e evidências a favor e contra. Disponibiliza filtros de 7, 30 e 90 dias e por tema.
- **Confirmados ou enfraquecidos.** Registra o que confirmou ou contrariou a hipótese original, com data e fontes. A confirmação se refere à hipótese escrita na ficha. Discussões no HN não estabelecem adoção no mercado inteiro.

## Piloto e reversão

Começar com uma frequência moderada, por exemplo uma coleta a cada duas horas, ajustável conforme cobertura e custo. Usar teto de chamadas e evitar geração na janela do digest. A revisão semanal mede proporção de sinais úteis, reincidência de falsos positivos, cobertura e antecedência. Registrar também quando uma notícia importante só apareceu no digest, para medir o que o Radar perdeu.

Se o piloto afetar o horário do digest, a disponibilidade do painel ou a cota do Gemini, desativar a aba e parar o serviço do Radar. Preservar os dados do piloto para diagnóstico e manter a rotina das 8h independente. Novos alertas ou mudanças no formato do digest ficam para uma decisão posterior ao piloto.

Fonte para os feeds e campos de coleta: [API oficial do Hacker News](https://github.com/HackerNews/API).
