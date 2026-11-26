"""Host credentials and the private administrative socket protocol."""

import fcntl
import json
import os
from pathlib import Path
import socket
import sys
import tempfile

KEYS = frozenset(('GEMINI_API_KEY', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'OPENROUTER_API_KEY',
                  'TELEGRAM_BOT_TOKEN', 'EVOLUTION_API_KEY'))
MAX_MESSAGE = 8192


def _read(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}


def effective_environment():
    path = os.environ.get('HN_CREDENTIAL_FILE')
    if not path:
        return os.environ
    overrides = _read(Path(path))
    return {**os.environ, **{key: overrides[key] for key in KEYS if key in overrides}}


def _validate(key, value):
    if (key not in KEYS or not isinstance(value, str) or not 1 <= len(value) <= 2048
            or any(not 33 <= ord(char) <= 126 for char in value)):
        raise ValueError('Credencial inválida.')


def replace(path, key, value):
    _validate(key, value)
    directory = path.parent
    with (directory / '.credentials.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        values = _read(path)
        values[key] = value
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                json.dump(values, stream)
                stream.flush()
                os.fsync(stream.fileno())
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)


def send_rotation(path, key, value, actor):
    _validate(key, value)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        client.connect(path)
        client.sendall(json.dumps({'key': key, 'value': value, 'actor': actor}).encode('ascii') + b'\n')
        with client.makefile('rb') as result:
            if result.readline(32) != b'ok\n':
                raise ValueError('O host recusou a troca.')


def main():
    from operations import BusyError, Store

    try:
        message = sys.stdin.buffer.readline(MAX_MESSAGE + 1)
        if not message.endswith(b'\n') or len(message) > MAX_MESSAGE:
            raise ValueError
        data = json.loads(message)
        actor = data['actor']
        if not isinstance(actor, str) or not 1 <= len(actor) <= 200:
            raise ValueError
        with Store().lock():
            replace(Path(os.environ['HN_CREDENTIAL_FILE']), data['key'], data['value'])
    except (OSError, ValueError, KeyError, TypeError, BusyError):
        sys.stdout.write('error\n')
    else:
        print(json.dumps({'credential_rotated': data['key'], 'actor': actor}), file=sys.stderr)
        sys.stdout.write('ok\n')


if __name__ == '__main__':
    main()
