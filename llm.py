"""Geração JSON estruturada via múltiplos provedores de LLM."""

import json
import re
import time

import requests

from credential_store import effective_environment
import settings as app_settings


class LLMConfigurationError(RuntimeError):
    """Falha permanente na configuração ou no acesso ao provedor."""


def _json_schema(value):
    if isinstance(value, dict):
        return {key: val.lower() if key == 'type' else _json_schema(val)
                for key, val in value.items()}
    if isinstance(value, list):
        return [_json_schema(entry) for entry in value]
    return value


def _schema_prompt_suffix(schema):
    return (
        '\n\nResponda APENAS com JSON válido, sem markdown, sem texto extra. '
        f'Siga estritamente este schema:\n{json.dumps(_json_schema(schema), ensure_ascii=False)}'
    )


def _strip_json_fences(text):
    cleaned = (text or '').strip()
    if cleaned.startswith('```'):
        cleaned = re.sub(r'^```(?:json)?\s*', '', cleaned)
        cleaned = re.sub(r'\s*```$', '', cleaned)
    return cleaned.strip()


def _generate_gemini(prompt, schema, model):
    try:
        from google import genai
        from google.genai import types
    except ImportError as err:
        raise LLMConfigurationError('SDK do Gemini indisponível.') from err
    api_key = _api_key('GEMINI_API_KEY')
    # O modo JSON com schema exige v1beta; não depender do default do SDK.
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(api_version='v1beta', timeout=120_000),
    )
    response = client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type='application/json',
            response_schema=schema,
        ),
    )
    return (response.text or '').strip()


def _generate_openai_compatible(prompt, schema, model, api_key, base_url, extra_headers=None):
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json',
    }
    if extra_headers:
        headers.update(extra_headers)

    payload = {
        'model': model,
        'messages': [
            {
                'role': 'system',
                'content': 'Você responde somente em JSON válido conforme o schema pedido.',
            },
            {'role': 'user', 'content': prompt + _schema_prompt_suffix(schema)},
        ],
        'response_format': {'type': 'json_object'},
        'temperature': 0.2,
    }
    resp = requests.post(
        f'{base_url.rstrip("/")}/chat/completions',
        headers=headers,
        json=payload,
        timeout=120,
    )
    resp.raise_for_status()
    data = resp.json()
    return data['choices'][0]['message']['content']


def _generate_openrouter(prompt, schema, model):
    api_key = _api_key('OPENROUTER_API_KEY')
    return _generate_openai_compatible(
        prompt,
        schema,
        model,
        api_key,
        'https://openrouter.ai/api/v1',
        extra_headers={
            'HTTP-Referer': 'https://github.com/thierryrene/hacker_news_script_bot',
            'X-Title': 'HN FastDigest',
        },
    )


def _generate_openai(prompt, schema, model):
    api_key = _api_key('OPENAI_API_KEY')
    return _generate_openai_compatible(
        prompt, schema, model, api_key, 'https://api.openai.com/v1',
    )


def _generate_anthropic(prompt, schema, model):
    api_key = _api_key('ANTHROPIC_API_KEY')

    resp = requests.post(
        'https://api.anthropic.com/v1/messages',
        headers={
            'x-api-key': api_key,
            'anthropic-version': '2023-06-01',
            'content-type': 'application/json',
        },
        json={
            'model': model,
            'max_tokens': 8192,
            'system': 'Responda somente com JSON válido conforme o schema pedido.',
            'messages': [
                {'role': 'user', 'content': prompt + _schema_prompt_suffix(schema)},
            ],
            'temperature': 0.2,
        },
        timeout=120,
    )
    resp.raise_for_status()
    data = resp.json()
    parts = data.get('content') or []
    texts = [part.get('text', '') for part in parts if part.get('type') == 'text']
    return ''.join(texts)


_GENERATORS = {
    'gemini': _generate_gemini,
    'openrouter': _generate_openrouter,
    'openai': _generate_openai,
    'anthropic': _generate_anthropic,
}


def _api_key(name):
    key = effective_environment().get(name, '').strip()
    if not key:
        raise LLMConfigurationError(f'Variável {name} não configurada.')
    return key


def _resolve_model(provider, model):
    if not provider or not model:
        cfg = app_settings.load_settings()
        provider = provider or cfg['llm_provider']
        model = model or cfg['llm_model']
    if provider not in _GENERATORS:
        raise LLMConfigurationError('Provedor de LLM não suportado.')
    return provider, model


def generate_raw(prompt, schema, provider=None, model=None):
    provider, model = _resolve_model(provider, model)
    ok, err = app_settings.validate_provider_api_key(provider)
    if not ok:
        raise LLMConfigurationError(err)
    return _GENERATORS[provider](prompt, schema, model)


def _http_status(err):
    if isinstance(err, requests.HTTPError):
        return getattr(err.response, 'status_code', None)
    return getattr(err, 'code', None)  # O SDK Gemini usa APIError.code.


def call_llm_json(prompt, schema, retries=3, base_delay_s=1.0, _generate_fn=None, provider=None, model=None):
    if retries < 1:
        raise ValueError('Ao menos uma tentativa é necessária.')
    if _generate_fn is None:
        provider, model = _resolve_model(provider, model)
    generate = _generate_fn or (lambda p, s: generate_raw(p, s, provider=provider, model=model))
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            text = _strip_json_fences(generate(prompt, schema))
            try:
                return json.loads(text)
            except json.JSONDecodeError as parse_err:
                raise ValueError(f'Resposta não-JSON do LLM: {parse_err}')
        except LLMConfigurationError:
            raise
        except Exception as err:
            status = _http_status(err)
            if isinstance(status, int) and 400 <= status < 500 and status not in (408, 409, 425, 429):
                raise LLMConfigurationError(f'Provedor recusou a requisição (HTTP {status}).') from None
            last_err = err
            if attempt < retries:
                time.sleep(base_delay_s * 2 ** (attempt - 1))
    raise last_err
