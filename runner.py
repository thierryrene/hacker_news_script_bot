"""Executa o digest e as ações da fila usando a mesma trava."""

import json
import os
import tempfile
import time

import cache
from delivery import destinations, render_edition, send_edition
from operations import BusyError, Store
from runtime_config import CHANNELS, DEFAULTS, configuration, connection_flags, migrate_config, validated_config


def observe_host(store):
    config = configuration(store)
    store.observe_worker({'configured': connection_flags(config=config), 'destinations': destinations(config)})
    if os.environ.get('HN_RADAR_POLICY_PATH'):
        path = os.environ['HN_RADAR_POLICY_PATH']
        policy = {key: value for key, value in config.items() if key.startswith(('radar_', 'schedule_'))}
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), mode='w', encoding='utf-8', delete=False) as stream:
            try:
                json.dump(policy, stream)
                stream.flush()
                os.fchmod(stream.fileno(), 0o640)
                os.replace(stream.name, path)
            finally:
                if os.path.exists(stream.name):
                    os.unlink(stream.name)


def _confirm_destinations(config, fingerprint):
    current = destinations(config)
    if not current['channels'] or fingerprint != current['fingerprint']:
        raise ValueError('Os destinos mudaram ou estão indisponíveis. Confira os canais e confirme novamente.')


def _finish_delivery(store, edition, config, *, channel=None):
    if channel is None:
        store.record_edition_destinations(edition['id'], destinations(config))
    store.set_edition_status(edition['id'], 'publishing')
    status, error = send_edition(store, edition, config, retry_channel=channel)
    latest = store.newest_accepted_edition()
    # Retomar uma edição antiga não reverte a referência de novidade.
    if latest and latest['id'] == edition['id']:
        cache.save_last_run(edition['content']['post_ids'])
    if status == 'completed' and edition['content'].get('degraded'):
        status = 'degraded'
    store.set_edition_status(edition['id'], status)
    return status, error


def _run(store, origin, actor, preview, *, use_cache=True):
    import generation
    import llm

    active = migrate_config(store)
    config = active['config']
    flags = connection_flags(config=config)
    run_id = store.begin_run(origin, actor or origin, config['llm_provider'], config['llm_model'],
                             config_revision=active['revision'])
    print(f'Digest #{run_id}: {origin}, {config["llm_provider"]}/{config["llm_model"]}', flush=True)
    stats = {'configured': flags, 'active_config': config}
    started = time.monotonic()
    status, edition_id, error = 'failed', None, None
    try:
        latest = store.newest_accepted_edition()
        previous_ids = latest['content']['post_ids'] if latest else cache.load_last_run_post_ids()
        content, metrics = generation.generate(config, previous_ids, use_cache=use_cache)
        stats.update(metrics)
        stats['post_count'] = len(content['items'])
        if not content['items']:
            status = 'empty'
        else:
            degraded = bool(stats.get('degraded'))
            content['degraded'] = degraded
            content['config_revision'] = active['revision']
            content['destinations'] = destinations(config)
            content['preview'] = render_edition(
                content, shorten=not preview and config['whatsapp_enabled'] and flags['whatsapp'],
            )
            status = 'draft_degraded' if degraded else 'draft'
            edition_id = store.create_edition(run_id, content, status)
            if not preview:
                edition = {'id': edition_id, 'content': content}
                status, error = _finish_delivery(store, edition, config)
    except generation.SourceUnavailable:
        status, error = 'unavailable', 'Não foi possível consultar o Hacker News.'
    except llm.LLMConfigurationError:
        status, error = 'failed', 'O modelo ou a credencial de IA precisa de revisão.'
    except Exception as unexpected:
        error = f'Falha interna durante o digest ({type(unexpected).__name__}).'
        status = 'failed'
        if edition_id:
            store.set_edition_status(edition_id, 'failed')
    finally:
        stats['total_duration_ms'] = round((time.monotonic() - started) * 1000)
        store.finish_run(run_id, status, stats=stats, error=error)
    print(f'Digest #{run_id}: {status}' + (f' — {error}' if error else ''), flush=True)
    return {'run_id': run_id, 'edition_id': edition_id, 'status': status, 'error': error}


def run_once(*, origin='manual', actor=None, preview=False, use_cache=True, path=None):
    store = Store(path)
    deadline = time.monotonic() + (180 if origin == 'scheduled' else 0)
    while True:
        try:
            with store.lock():
                store.recover_orphans()
                return _run(store, origin, actor, preview, use_cache=use_cache)
        except BusyError:
            if time.monotonic() >= deadline:
                return {'status': 'busy', 'error': 'Já existe uma execução em andamento.'}
            time.sleep(2)


def _job_action(store, job):
    action = job['action']
    args = job.get('args') or {}
    if action == 'preview':
        return _run(store, 'preview', job['actor'], True)
    if action == 'telegram_digest':
        if 'fingerprint' in args:
            _confirm_destinations(configuration(store), args['fingerprint'])
        return _run(store, 'telegram', job['actor'], False)
    if action == 'settings':
        migrate_config(store)
        def validate(values, changes):
            config = validated_config(values)
            flags = connection_flags(config=config)
            if ('llm_provider' in changes or 'llm_model' in changes) and not flags[config['llm_provider']]:
                raise ValueError('A credencial do provedor ainda não está configurada no servidor.')
            if (any(name + suffix in changes for name in CHANNELS for suffix in ('_enabled', '_destination')) and
                    not any(config[name + '_enabled'] and flags[name] for name in CHANNELS)):
                raise ValueError('Ative um canal com credenciais configuradas no servidor.')
            return config

        return store.apply_config_job(job, DEFAULTS, validate)
    if action in ('connection-check', 'test-delivery'):
        from delivery import test_integration

        config = configuration(store)
        if action == 'test-delivery':
            _confirm_destinations(config, args.get('fingerprint'))
        test_integration(args['target'], config, send=action == 'test-delivery')
        return {'status': 'completed', 'integration': args['target']}
    if action == 'scheduled_digest':
        from digest_schedule import execute_reserved
        return execute_reserved(store, job, _run)
    if action not in ('publish', 'retry'):
        raise ValueError('Ação desconhecida.')
    edition = store.get_edition(args['edition_id'])
    if edition is None:
        raise ValueError('Edição não encontrada.')
    if action == 'publish' and not edition['status'].startswith('draft'):
        raise ValueError('Esta edição já saiu do estado de prévia.')
    channel = args.get('channel') if action == 'retry' else None
    config = configuration(store)
    # Old jobs predate the form field. Use the preview projection when it exists.
    saved = (edition['content'].get('delivery_destinations') if channel else None) or edition['content'].get('destinations') or {}
    _confirm_destinations(config, args.get('fingerprint', saved.get('fingerprint')))
    if action == 'retry':
        if channel not in CHANNELS or not (config[channel + '_enabled'] and connection_flags(config=config)[channel]):
            raise ValueError('Canal desabilitado ou sem credenciais.')
        channel_parts = [row for row in store.list_deliveries(edition['id']) if row['channel'] == channel]
        if not any(row['status'] in ('pending', 'failed') for row in channel_parts):
            raise ValueError('O canal não tem partes elegíveis para nova tentativa.')
        if any(row['status'] in ('sending', 'uncertain') for row in channel_parts):
            raise ValueError('O canal tem uma entrega incerta. Confira o destino antes de agir.')
    status, error = _finish_delivery(store, edition, config, channel=channel)
    return {'edition_id': edition['id'], 'status': status, 'error': error}


def process_next(path=None, *, store=None):
    store = store or Store(path)
    try:
        with store.lock():
            store.recover_orphans()
            job = store.claim_job()
            if not job:
                return False
            try:
                result = _job_action(store, job)
            except (KeyError, TypeError, ValueError) as error:
                reason = str(error) if isinstance(error, ValueError) else 'Solicitação inválida.'
                store.finish_job(job['id'], 'failed', error=reason)
            except Exception as error:
                store.finish_job(job['id'], 'failed', error=f'Falha interna ({type(error).__name__}).')
            else:
                status = result['status']
                if status not in ('failed', 'unavailable', 'uncertain'):
                    status = 'completed'
                else:
                    status = 'failed'
                store.finish_job(job['id'], status, result=result, error=result.get('error'))
            observe_host(store)
            return True
    except BusyError:
        return False


def work_forever():
    store = Store()
    migrate_config(store)
    last_observation = None
    while True:
        now = time.monotonic()
        if last_observation is None or now - last_observation >= 15:
            observe_host(store)
            last_observation = now
        if not process_next(store=store):
            time.sleep(2)
