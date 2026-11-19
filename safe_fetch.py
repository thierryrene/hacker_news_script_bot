"""Download limitado de páginas públicas indicadas pelos posts."""

import http.client
import ipaddress
import socket
import time
from urllib.parse import quote, urljoin, urlsplit

MAX_PAGE_BYTES = 512 * 1024
MAX_REDIRECTS = 3
PAGE_TIMEOUT = 5
REDIRECT_CODES = {301, 302, 303, 307, 308}
NAT64_PREFIX = ipaddress.IPv6Network('64:ff9b::/96')


def public_url_parts(url):
    if not isinstance(url, str) or len(url) > 4096 or any(ord(c) < 32 or c == '\x7f' for c in url):
        raise ValueError('URL inválida')
    parts = urlsplit(url)
    host = parts.hostname
    port = {'http': 80, 'https': 443}.get(parts.scheme)
    if not port or not host or parts.username is not None or parts.password is not None:
        raise ValueError('URL inválida')
    if parts.port not in (None, port) or '\\' in parts.netloc or '%' in parts.netloc:
        raise ValueError('URL inválida')
    host = host.encode('idna').decode('ascii')
    if host.rstrip('.').lower().endswith(('.local', '.localhost')) or host.rstrip('.').lower() == 'localhost':
        raise ValueError('Destino local')
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not _public_address(literal):
            raise ValueError('Destino local ou reservado')
    return parts, host, port


def _public_address(address):
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped:
            return _public_address(address.ipv4_mapped)
        if address.is_site_local or address.sixtofour or address.teredo or address in NAT64_PREFIX:
            return False
    return address.is_global and not address.is_multicast and not address.is_reserved


def _resolve_public(host, port):
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not addresses or any(not _public_address(ipaddress.ip_address(addr[4][0])) for addr in addresses):
        raise ValueError('Destino sem endereço público')
    return addresses


def _remaining(deadline):
    timeout = deadline - time.monotonic()
    if timeout <= 0:
        raise TimeoutError('Tempo limite da página')
    return timeout


def _connect_address(addresses, deadline):
    last_error = None
    for family, socktype, protocol, _, endpoint in addresses:
        sock = socket.socket(family, socktype, protocol)
        try:
            sock.settimeout(_remaining(deadline))
            sock.connect(endpoint)
            return sock
        except OSError as exc:
            sock.close()
            last_error = exc
    raise last_error


def _request(url, user_agent, deadline):
    parts, host, port = public_url_parts(url)
    addresses = _resolve_public(host, port)
    connection_class = http.client.HTTPSConnection if parts.scheme == 'https' else http.client.HTTPConnection
    conn = connection_class(host, port, timeout=_remaining(deadline))
    # O socket usa o endereço já validado, enquanto Host, SNI e TLS usam o hostname.
    conn._create_connection = lambda *_: _connect_address(addresses, deadline)
    path = quote(parts.path or '/', safe="/%:@!$&'()*+,;=-._~")
    if parts.query:
        path += '?' + quote(parts.query, safe="/%?:@!$&'()*+,;=-._~")
    try:
        conn.request('GET', path, headers={'User-Agent': user_agent, 'Accept-Encoding': 'identity'})
        response = conn.getresponse()
        with response:
            if response.status in REDIRECT_CODES:
                location = response.getheader('Location')
                return urljoin(url, location) if location else None, None
            if response.status != 200 or response.headers.get_content_type() not in ('text/html', 'application/xhtml+xml'):
                return None, None
            if response.getheader('Content-Encoding', 'identity').lower() != 'identity':
                return None, None
            if response.length is not None and response.length > MAX_PAGE_BYTES:
                return None, None
            result = bytearray()
            while len(result) <= MAX_PAGE_BYTES:
                _remaining(deadline)
                chunk = response.read1(min(16 * 1024, MAX_PAGE_BYTES + 1 - len(result)))
                if not chunk:
                    return None, bytes(result)
                result.extend(chunk)
            return None, None
    finally:
        conn.close()


def download_html(url, user_agent):
    deadline = time.monotonic() + PAGE_TIMEOUT
    for _ in range(MAX_REDIRECTS + 1):
        url, body = _request(url, user_agent, deadline)
        if not url:
            return body
    return None
