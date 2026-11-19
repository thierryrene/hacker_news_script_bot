# Resumo Hacker News 📰🤖

Este projeto é um pipeline automatizado em **Python** que coleta os posts mais populares do **Hacker News**, gera resumos inteligentes em português utilizando a IA do **Google Gemini** (saída JSON estruturada), cacheia os resultados em SQLite e envia um digest diário para canais do **Telegram** e **WhatsApp**.

## 🚀 Funcionalidades

- **Coleta Inteligente**: Filtra os top stories do Hacker News com pontuação superior a 50 pontos.
- **Extração de Conteúdo**: Lê o conteúdo das páginas dos links e os comentários da comunidade para dar mais contexto à IA.
- **Resumos com IA**: Usa LLM configurável (Gemini, OpenRouter, Claude, OpenAI) com schema JSON estruturado.
- **Menu `/menu` no Telegram**: Troca de provedor/modelo via botões inline, sem editar código.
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

Para ajustar modelo e disparar digest manualmente via `/menu`:

```bash
python telegram_bot.py
```

Comandos: `/menu`, `/config`, `/start`. Apenas `TELEGRAM_CHAT_ID` ou IDs em `TELEGRAM_ADMIN_IDS` podem usar.

### ✅ Testes

```bash
python -m unittest
```

### 📅 Automatização no servidor

A rotina roda neste servidor com `systemd`, diariamente às **08:00 em America/Sao_Paulo**. O agendamento do GitHub Actions foi desativado. Credenciais ficam no `.env` local com permissão `600`; cache e estado ficam em `data/`, sem commits automáticos.

Unidades versionadas em `deploy/` (caminho de instalação: `/root/hacker_news_script_bot`):

```bash
sudo install -m 644 deploy/hacker-news-summary.service deploy/hacker-news-summary.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now hacker-news-summary.timer
systemctl list-timers hacker-news-summary.timer
journalctl -u hacker-news-summary.service -n 100 --no-pager
```

Execução manual: `sudo systemctl start hacker-news-summary.service`. O timer recupera uma execução perdida durante desligamento do servidor (`Persistent=true`). Não há reinício automático do digest inteiro, para evitar duplicar mensagens já entregues. O Telegram repete respostas HTTP transitórias; falhas finais de entrega fazem o serviço terminar com erro. O WhatsApp precisa de uma instância conectada na Evolution API.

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
| `TELEGRAM_ADMIN_IDS`     | não         | IDs autorizados no `/menu` (vírgula)         |
| `CACHE_TTL_DAYS`         | não         | TTL do cache em dias (default 7; `0` desliga)|
| `COMMENT_REFRESH_GROWTH` | não         | Crescimento de comentários que re-resume (default `0.25` = 25%) |
| `EVOLUTION_API_URL`      | p/ WhatsApp | Base URL da Evolution API                    |
| `EVOLUTION_API_KEY`      | p/ WhatsApp | Chave de autenticação                        |
| `EVOLUTION_API_INSTANCE` | p/ WhatsApp | Instância do WhatsApp                        |
| `WHATSAPP_NUMBER`        | p/ WhatsApp | Número ou JID de grupo                       |

O provedor e modelo ativos ficam em `data/settings.json` (alterável via `/menu` ou manualmente).

---
*Desenvolvido para facilitar sua leitura diária de notícias tech!*

## Painel local

O HN FastDigest pode guardar edições e resultados de entrega em uma base operacional separada do cache. O painel local permite consultar a edição do dia, histórico, leitura semanal e fila. Leia o [plano de melhorias](docs/plano-melhorias.md) e o [guia de instalação e operação](docs/operacao-painel.md).
