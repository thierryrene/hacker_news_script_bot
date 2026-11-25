# Resumo Hacker News 📰🤖

Este projeto é um pipeline automatizado em **Python** que coleta os posts mais populares do **Hacker News**, gera resumos inteligentes em português utilizando a IA do **Google Gemini** (saída JSON estruturada), cacheia os resultados em SQLite e envia um digest diário para canais do **Telegram** e **WhatsApp**.

## 🚀 Funcionalidades

- **Coleta Inteligente**: Filtra os top stories do Hacker News com pontuação superior a 50 pontos.
- **Extração de Conteúdo**: Lê o conteúdo das páginas dos links e os comentários da comunidade para dar mais contexto à IA.
- **Resumos com IA**: Usa LLM configurável (Gemini, OpenRouter, Claude, OpenAI) com schema JSON estruturado.
- **Menu `/menu` no Telegram** para consultar e alterar o modelo de IA e solicitar o envio do resumo.
- **Cache SQLite**: Evita reprocessar conteúdo idêntico; com TTL configurável.
- **Metadados ricos**: Domínio, contagem de comentários, idade do post, ranking e sinal 🆕/🔄 vs. ontem.
- **Agrupamento por tema**: Posts organizados por tags (IA, Segurança, Startups…).
- **Multi-plataforma**:
  - **Telegram**: Mensagens em HTML.
  - **WhatsApp**: Via Evolution API (conversão automática para markdown e encurtador de links).

---

## 🧱 Stack

Projeto **single-language (Python 3)**:

| Camada          | Ferramenta                               |
| --------------- | ---------------------------------------- |
| HTTP / scraping | `requests` + `beautifulsoup4`            |
| Resumo (LLM)    | `google-genai` (Gemini, structured JSON) |
| Cache           | `sqlite3` da stdlib (acesso direto)      |
| Config          | `python-dotenv`                          |
| Testes          | `unittest` da stdlib                     |

---

## 🧭 Por que Python puro (a verdade do projeto)

A primeira versão era um orquestrador **Node.js** que, só para o cache SQLite, chamava um script Python (`cache_helper.py`) via `execFileSync` — **um processo Python novo a cada leitura/escrita de cache**. Em uma execução isso eram dezenas de spawns de `python3`, exigia Node **e** Python no ambiente e serializava JSON na fronteira entre as duas linguagens.

A justificativa original ("simplicidade e performance") não se sustentava: duas linguagens não são simples, e spawnar um processo por query é o jeito mais lento de falar com SQLite. A migração para Python puro elimina o subprocesso por operação, remove Node/pnpm do CI e deixa **uma linguagem só** para manter.

> Os hashes do cache continuam sendo MD5 utf-8 do conteúdo — idênticos aos da versão Node — então o `data/cache.db` já existente **permanece válido** após a migração.

---

## 🛠️ Instalação

### Pré-requisitos
- [Python 3](https://www.python.org/) (3.10+ recomendado)
- Chave de API do Google Gemini
- Bot do Telegram (ou canal) configurado
- Instância da Evolution API para WhatsApp (opcional)

### Passo a Passo

1. **Instale as dependências**:
   ```bash
   pip install -r requirements.txt
   ```

2. **Configure as variáveis de ambiente**:
   ```bash
   cp .env.example .env
   ```
   Abra o `.env` e preencha com suas credenciais do Telegram, Gemini e Evolution API.

---

## 🏃 Como Executar

```bash
python hn_summary.py
```

### 🤖 Bot de configuração (Telegram)

`/start` apresenta o bot. `/menu` e `/config` abrem o mesmo menu para consultar a configuração, trocar o provedor e o modelo de IA ou usar **Enviar digest agora**.

O menu aceita usuários em `TELEGRAM_ADMIN_IDS` e o chat privado cujo ID corresponde a `TELEGRAM_CHAT_ID`. Se a entrega for para um grupo ou canal, configure os IDs dos administradores e use o menu em conversa privada com o bot.

Para desenvolvimento local, com um token de teste, execute o bot e o worker em terminais separados com o mesmo `HN_OPERATIONS_DB` e `HN_DATA_DIR`:

```bash
python telegram_bot.py
python hn_summary.py --worker
```

O worker processa as solicitações do Telegram pela fila compartilhada com o painel. O bot aceita uma solicitação de envio por vez, informa o ID do job e retoma avisos pendentes após reiniciar. O resumo é entregue aos destinos configurados e o chat de origem recebe o resultado com o mesmo ID.

### ✅ Testes

```bash
python -m unittest
```

### 📅 Automatização no servidor

A instalação dedicada roda o resumo via `systemd`, diariamente às **08:00 em America/Sao_Paulo**. O servidor guarda as credenciais em `/etc/hacker-news/digest.env`, o cache em `/var/lib/hacker-news` e o estado operacional em `/var/lib/hacker-news-ops`. O agendamento do GitHub Actions foi desativado. Veja o [guia da instalação dedicada](docs/operacao-painel.md) para preparar os usuários, os arquivos de ambiente e os diretórios de estado.

Instale o serviço dedicado e o timer a partir do checkout da versão publicada:

```bash
sudo install -m 644 deploy/dedicated/hacker-news-summary.service deploy/hacker-news-summary.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now hacker-news-summary.timer
systemctl list-timers hacker-news-summary.timer
journalctl -u hacker-news-summary.service -n 100 --no-pager
```

Execução manual: `sudo systemctl start hacker-news-summary.service`. O timer recupera uma execução perdida durante desligamento do servidor (`Persistent=true`). Não há reinício automático do digest inteiro, para evitar duplicar mensagens já entregues. O Telegram repete respostas HTTP transitórias; falhas finais de entrega fazem o serviço terminar com erro. O WhatsApp precisa de uma instância conectada na Evolution API.

### Receptor de comandos do Telegram no servidor

A instalação dedicada usa o código em `/opt/hacker-news`. O bot e o worker carregam `/etc/hacker-news/digest.env` e usam o mesmo banco operacional em `/var/lib/hacker-news-ops/operations.db`.

Antes da ativação, confira se o worker está ativo e se o token está livre de outro processo de polling ou webhook. Instale a unidade a partir do checkout da versão publicada:

```bash
sudo systemd-analyze verify deploy/dedicated/hacker-news-telegram.service
sudo install -m 644 deploy/dedicated/hacker-news-telegram.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now hacker-news-telegram.service
systemctl is-active hacker-news-telegram.service hacker-news-worker.service
journalctl -u hacker-news-telegram.service -u hacker-news-worker.service -n 100 --no-pager
systemctl list-timers hacker-news-summary.timer
```

Para validar a instalação:

1. Abra `/start`, `/menu` e `/config` com uma conta autorizada. Confira se outra conta recebe a mensagem de acesso negado.
2. Altere o modelo para um provedor já configurado, compare o valor no painel e restaure as preferências anteriores ao concluir o teste.
3. Em ambiente isolado com destinos de teste, solicite um resumo. Confira o ID informado pelo bot, acompanhe o job no painel e confirme que o resumo foi entregue uma vez aos destinos configurados. Compare o ID com o da mensagem de resultado no chat de origem.
4. Em uma nova solicitação de teste, clique duas vezes durante o processamento e confira que há um único job. Reinicie o receptor com a solicitação pendente e confirme que o worker ainda conclui a operação e que o bot informa o resultado ao administrador.

Se for preciso suspender os comandos, execute `sudo systemctl disable --now hacker-news-telegram.service`. Antes de retomar ou repetir um disparo, confira no painel se o worker ainda tem uma solicitação pendente ou já entregou a edição.

---

## ⚙️ Variáveis de Ambiente

| Variável                 | Obrigatória | Descrição                                    |
| ------------------------ | ----------- | -------------------------------------------- |
| `GEMINI_API_KEY`         | p/ Gemini   | Chave da API do Google Gemini                |
| `OPENROUTER_API_KEY`     | p/ OpenRouter | Chave OpenRouter                           |
| `ANTHROPIC_API_KEY`      | p/ Claude   | Chave Anthropic                              |
| `OPENAI_API_KEY`         | p/ OpenAI   | Chave OpenAI / Codex                         |
| `TELEGRAM_BOT_TOKEN`     | p/ Telegram | Token do bot                                 |
| `TELEGRAM_CHAT_ID`       | p/ Telegram | ID do chat de destino                        |
| `TELEGRAM_ADMIN_IDS`     | p/ admins   | IDs de usuários autorizados, separados por vírgulas |
| `HN_DATA_DIR`            | não         | Diretório do cache e do estado do resumo     |
| `HN_OPERATIONS_DB`      | não         | Caminho do banco compartilhado pelo resumo, worker, painel e bot |
| `CACHE_TTL_DAYS`         | não         | TTL do cache em dias (default 7; `0` desliga)|
| `COMMENT_REFRESH_GROWTH` | não         | Crescimento de comentários que re-resume (default `0.25` = 25%) |
| `EVOLUTION_API_URL`      | p/ WhatsApp | Base URL da Evolution API                    |
| `EVOLUTION_API_KEY`      | p/ WhatsApp | Chave de autenticação                        |
| `EVOLUTION_API_INSTANCE` | p/ WhatsApp | Instância do WhatsApp                        |
| `WHATSAPP_NUMBER`        | p/ WhatsApp | Número ou JID de grupo                       |

O provedor e o modelo ativos ficam no banco operacional compartilhado e podem ser alterados no painel ou via `/menu`. Se `HN_OPERATIONS_DB` estiver ausente, o código usa `operations.db` em `HN_DATA_DIR` ou em `data/` no checkout.

---
*Desenvolvido para facilitar sua leitura diária de notícias tech!*

## Painel local

O HN FastDigest pode guardar edições e resultados de entrega em uma base operacional separada do cache. O painel local permite consultar a edição do dia, histórico, leitura semanal e fila. Leia o [plano de melhorias](docs/plano-melhorias.md) e o [guia de instalação e operação](docs/operacao-painel.md).
