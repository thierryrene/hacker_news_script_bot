"""Interface local e restrita para o painel. Nenhuma chamada aos canais."""

from datetime import datetime, timezone
import json
from pathlib import Path
import time
import os
import re
import subprocess

import settings
from dashboard_analytics import build_report
from dashboard_editorial import build_editorial
from operations import Store
from runtime_config import CHANNELS, configuration, validated_config


def _next_run():
    try:
        result = subprocess.run(
            ['systemctl', 'show', 'hacker-news-summary.timer', '-p', 'NextElapseUSecRealtime', '--value'],
            capture_output=True, text=True, timeout=2, check=False,
            env={**os.environ, 'LC_ALL': 'C', 'TZ': 'UTC'},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = result.stdout.strip()
    if result.returncode != 0:
        return None
    try:
        return datetime.strptime(value, '%a %Y-%m-%d %H:%M:%S %Z').replace(
            tzinfo=timezone.utc
        ).isoformat()
    except ValueError:
        return None


class DashboardBackend:
    def __init__(self, allow_actions=False, path=None, timer=None, *, allow_settings=False,
                 gemini_only=False, gemini_models=None, radar_directory=None):
        self.allow_actions = allow_actions
        self.allow_settings = allow_settings or allow_actions
        self.gemini_only = gemini_only
        self.gemini_models = gemini_models
        self.radar_directory = Path(radar_directory) if radar_directory else None
        self.path = path
        self.timer = timer or _next_run

    @property
    def radar_enabled(self):
        return self.radar_directory is not None and (self.radar_directory / 'enabled').is_file()

    def radar(self, days, theme):
        empty = {'generated_at': None, 'signals': [], 'weekly': [], 'coverage': {}}
        if not self.radar_enabled or days not in (7, 30, 90):
            return empty
        try:
            with (self.radar_directory / 'report.json').open('r', encoding='utf-8') as stream:
                raw = stream.read(4 * 1024 * 1024 + 1)
            if len(raw) > 4 * 1024 * 1024:
                return empty
            report = json.loads(raw)
        except (OSError, ValueError):
            return empty

        if not isinstance(report, dict):
            return empty
        start = int(time.time()) - days * 86400
        signals = report.get('signals', [])
        coverage = [row for row in report.get('coverage', []) if row['observed_at'] >= start]
        observed = [row['observed_at'] for row in coverage]
        return {
            'generated_at': report.get('generated_at'),
            'observations': report.get('observations', 0),
            'versions': report.get('versions', []),
            'window_start': start,
            'weekly': report.get('weekly', []),
            'themes': sorted({signal['theme'] for signal in signals}),
            'signals': [
                {**signal, 'timeline': [point for point in signal.get('timeline', []) if point['at'] >= start]}
                for signal in signals
                if signal.get('last_seen', 0) >= start and (not theme or signal['theme'] == theme)
            ],
            'coverage': {
                'checks': len(coverage),
                'successful': sum(row['status'] == 'ok' for row in coverage),
                'partial': sum(row['status'] == 'partial' for row in coverage),
                'failed': sum(row['status'] == 'failed' for row in coverage),
                'first_at': min(observed, default=None), 'last_at': max(observed, default=None),
            },
        }

    def _read(self):
        return Store(self.path, readonly=True)

    def overview(self):
        store = self._read()
        run = store.latest_run()
        editions = store.list_editions(limit=50)
        edition = next((row for row in editions if row['status'] not in (
            'draft', 'draft_degraded', 'publishing',
        )), None)
        edition_deliveries = store.list_deliveries(edition['id']) if edition else []
        stats = (store.latest_run_with_stats() or {}).get('stats') or {}
        cfg = configuration(store, defaults=stats.get('active_config'))
        configured = stats.get('configured', {})
        channels, edition_channels = {}, {}
        deliveries = store.latest_deliveries()
        for channel, label in (('telegram', 'Telegram'), ('whatsapp', 'WhatsApp')):
            latest = [
                row for row in deliveries if row['channel'] == channel
            ]
            statuses = [row['status'] for row in latest]
            accepted = statuses.count('accepted')
            if not cfg[channel + '_enabled']:
                status = 'disabled'
            elif configured.get(channel) is False:
                status = 'unconfigured'
            elif 'uncertain' in statuses or 'sending' in statuses:
                status = 'uncertain'
            elif statuses and accepted == len(statuses):
                status = 'accepted'
            elif accepted:
                status = 'partial'
            elif 'failed' in statuses:
                status = 'failed'
            elif statuses:
                status = 'pending'
            else:
                status = 'not_run'
            channels[channel] = {
                'status': status, 'label': label, 'accepted': accepted, 'total': len(statuses),
                'last_at': max((r.get('updated_at') or '' for r in latest), default=None),
                'error': next((r['error'] for r in latest if r.get('error')), None),
            }
            matching = [row for row in edition_deliveries if row['channel'] == channel]
            part_states = [row['status'] for row in matching]
            part_count = part_states.count('accepted')
            if not part_states:
                edition_status = 'not_run'
            elif any(state in ('sending', 'uncertain') for state in part_states):
                edition_status = 'uncertain'
            elif part_count == len(part_states):
                edition_status = 'accepted'
            elif part_count:
                edition_status = 'partial'
            elif 'failed' in part_states:
                edition_status = 'failed'
            else:
                edition_status = 'pending'
            edition_channels[channel] = {
                'status': edition_status, 'accepted': part_count, 'total': len(part_states),
                'error': next((row['error'] for row in matching if row['error']), None),
            }
        try:
            radar = self.radar(7, '')
            signals = {signal['id']: signal for signal in radar['signals']}
            brief_signal = next((signals[signal_id] for signal_id in radar['weekly'] if signal_id in signals), None)
        except (KeyError, OSError, TypeError, ValueError):
            brief_signal = None
        return {
            'latest_run': run,
            'latest_edition': edition,
            'edition_channels': edition_channels,
            'brief_signal': brief_signal,
            'next_run': self.timer(),
            'channels': channels,
            'jobs': store.list_jobs(limit=5),
        }

    def editorial(self, days):
        return build_editorial(self._read(), days, self.radar(7, ""))

    def analytics(self, days):
        return build_report(self._read(), days)

    def list_editions(self, **filters):
        return self._read().list_editions(include_model=True, **filters)

    def get_edition(self, edition_id):
        store = self._read()
        edition = store.get_edition(int(edition_id))
        if edition:
            edition['deliveries'] = [
                {key: value for key, value in row.items() if key != 'payload'}
                for row in store.list_deliveries(edition['id'])
            ]
            edition['run'] = store.get_run(edition['run_id'])
        return edition

    def list_jobs(self, limit=20):
        return self._read().list_jobs(limit=limit)

    def get_settings_job(self, job_id):
        return self._read().get_settings_job(job_id)

    def _providers(self, config):
        providers = {
            key: {'label': value['label'], 'models': value['models']}
            for key, value in settings.PROVIDERS.items()
        }
        if self.gemini_models is not None:
            catalog = {item['id']: item for item in providers['gemini']['models']}
            offered = [catalog[model] for model in self.gemini_models if model in catalog]
            active = config.get('llm_model') if config.get('llm_provider') == 'gemini' else None
            if active in catalog and active not in self.gemini_models:
                offered.append({**catalog[active], 'label': f"{catalog[active]['label']} · modelo ativo"})
            providers['gemini']['models'] = offered
        return {'gemini': providers['gemini']} if self.gemini_only else providers

    def get_settings(self):
        store = self._read()
        stats = (store.latest_run_with_stats() or {}).get('stats') or {}
        config = configuration(store, defaults=stats.get('active_config'))
        return {
            'config': config,
            'providers': self._providers(config),
            'configured': stats.get('configured', {}),
        }

    def submit(self, action, actor, args):
        if not (self.allow_settings if action == "settings" else self.allow_actions):
            raise PermissionError('O painel está em modo de leitura.')
        request_id = str(args.get('request_id', ''))
        if request_id and not re.fullmatch(r'[A-Za-z0-9_-]{8,80}', request_id):
            raise ValueError('Identificador de solicitação inválido.')
        sanitized = {}
        if action in ('publish', 'retry'):
            try:
                edition_id = int(args['edition_id'])
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError('Edição inválida.') from error
            edition = self.get_edition(edition_id)
            if not edition:
                raise ValueError('Edição não encontrada.')
            sanitized['edition_id'] = edition_id
            if action == 'publish' and not edition['status'].startswith('draft'):
                raise ValueError('Esta edição já foi publicada ou enviada para publicação.')
            if action == 'retry':
                channel = args.get('channel')
                if channel not in CHANNELS:
                    raise ValueError('Canal inválido.')
                sanitized['channel'] = channel
        elif action == 'settings':
            if not isinstance(args.get('config'), dict):
                raise ValueError('Configuração inválida.')
            config = validated_config(args['config'])
            allowed = self.get_settings()['providers'].get(config['llm_provider'], {}).get('models', [])
            if config['llm_model'] not in {model['id'] for model in allowed}:
                raise ValueError('Modelo indisponível neste painel.')
            sanitized['config'] = config
        elif action != 'preview':
            raise ValueError('Ação inválida.')
        dedupe_key = f'{action}:{actor}:{request_id}' if request_id else None
        if action == 'publish':
            dedupe_key = f'publish:{sanitized["edition_id"]}'
        return Store(self.path).enqueue(action, actor, sanitized, dedupe_key=dedupe_key)
