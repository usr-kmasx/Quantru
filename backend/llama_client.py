"""Connection to the llama-server instance started by Quantru."""
from dataclasses import dataclass, field
from contextlib import contextmanager
from functools import cached_property
import http.client
import io
import json
from pathlib import Path
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request

if __package__:
    from . import llama_options
else:
    import llama_options


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, address, timeout, tls):
        super().__init__('localhost', timeout=timeout)
        self.address = address
        self.tls = tls

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(self.timeout)
            sock.connect(self.address)
            if self.tls is not None:
                sock = self.tls.wrap_socket(sock, server_hostname=self.host)
        except OSError:
            sock.close()
            raise
        self.sock = sock


@dataclass(frozen=True)
class Endpoint:
    base: str
    socket_path: str = ''
    token: str = field(default='', repr=False)
    tls: ssl.SSLContext | None = field(default=None, repr=False)
    model: str = ''
    direct: bool = False

    @cached_property
    def opener(self):
        # The advanced listener is a child process. Its credentials belong on
        # that connection even if the desktop has a global network proxy.
        return urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPSHandler(context=self.tls))

    def open(self, path, data=None, *, timeout):
        if self.model and path not in ('/health', '/models', '/v1/models'):
            if data is None:
                path += '?' + urllib.parse.urlencode({'model': self.model})
            else:
                data = {'model': self.model, **data} if path == '/v1/chat/completions' else {**data, 'model': self.model}
        body = json.dumps(data, ensure_ascii=False).encode() if data is not None else None
        headers = {'Content-Type': 'application/json'} if body is not None else {}
        if self.token:
            headers['Authorization'] = 'Bearer ' + self.token
        url = self.base + path

        if not self.socket_path:
            request = urllib.request.Request(url, data=body, headers=headers) if body is not None or headers else url
            if self.direct:
                return self.opener.open(request,timeout=timeout)
            return urllib.request.urlopen(request, timeout=timeout)

        return self.open_socket(url,body,headers,timeout)

    @contextmanager
    def open_socket(self,url,body,headers,timeout):
        transport = UnixConnection(self.socket_path, timeout, self.tls)
        target = urllib.parse.urlsplit(url)
        try:
            method = 'POST' if body is not None else 'GET'
            path = target.path + ('?' + target.query if target.query else '')
            transport.request(method, path, body=body, headers={**headers, 'Connection': 'close'})
            with transport.getresponse() as response:
                if response.status >= 400:
                    raise urllib.error.HTTPError(url,response.status,response.reason,response.headers,io.BytesIO(response.read()))
                yield response
        finally:
            transport.close()


def endpoint(connection):
    if isinstance(connection, Endpoint):
        return connection
    return Endpoint(f'http://127.0.0.1:{connection}')


def from_overrides(overrides, env, cwd=Path('.')):
    def value(flag, var, default=''):
        return llama_options.value(overrides, flag, env.get(var, default))

    host = value('--host', 'LLAMA_ARG_HOST', '127.0.0.1').split(',')[0].strip()
    prefix = value('--api-prefix', 'LLAMA_ARG_API_PREFIX').rstrip('/')
    port = int(value('--port', 'LLAMA_ARG_PORT', '9931'))
    if not 1 <= port <= 65535:
        raise ValueError('The llama.cpp port must be between 1 and 65535.')
    key = value('--api-key', 'LLAMA_API_KEY')
    key_file = value('--api-key-file', 'LLAMA_ARG_API_KEY_FILE')
    if key_file:
        keys = (cwd / key_file).read_text().splitlines()
        key = next((k.strip() for k in keys if k.strip() and not k.startswith('#')), key)
    token = key.split(',')[0].strip()
    tls = None
    cert = value('--ssl-cert-file', 'LLAMA_ARG_SSL_CERT_FILE')
    if cert and value('--ssl-key-file', 'LLAMA_ARG_SSL_KEY_FILE'):
        tls = ssl.create_default_context(cafile=str(cwd / cert))
    protocol = 'https' if tls else 'http'
    if host.endswith('.sock'):
        return Endpoint(f'{protocol}://localhost{prefix}', str(cwd / host), token, tls, direct=True)
    host = {'0.0.0.0': '127.0.0.1', '::': '::1'}.get(host, host)
    if ':' in host and not host.startswith('['):
        host = f'[{host}]'
    return Endpoint(f'{protocol}://{host}:{port}{prefix}', token=token, tls=tls, direct=True)
