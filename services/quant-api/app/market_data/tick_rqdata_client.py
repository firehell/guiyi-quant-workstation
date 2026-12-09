"""Use the pinned RQData LiveMarketDataClient with verified WebSocket transport."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
from ssl import create_default_context, get_default_verify_paths
import stat
from sys import platform
from urllib.parse import urlsplit
from uuid import uuid4

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from app.market_data.rqdata_adapter import RQDataClient

_LOCKED_VERSION = "3.5.6.1"
_LOGGER = logging.getLogger(__name__)
_TICK_CHANNEL = re.compile(r'tick_[A-Z]{1,3}[0-9]{3,4}')
_MACOS_CA_BUNDLE = Path("/etc/ssl/cert.pem")


def _verified_tls_context():
    context = create_default_context()
    if context.cert_store_stats()["x509_ca"] or get_default_verify_paths().capath:
        return context
    if platform == "darwin" and not os.environ.keys() & {"SSL_CERT_FILE", "SSL_CERT_DIR"}:
        try:
            info = _MACOS_CA_BUNDLE.stat()
            if info.st_uid == 0 and stat.S_ISREG(info.st_mode) and not info.st_mode & 0o022:
                context.load_verify_locations(cafile=str(_MACOS_CA_BUNDLE))
        except OSError:
            raise ValueError("TICK_RQDATA_CA_TRUST_UNAVAILABLE") from None
    if not context.cert_store_stats()["x509_ca"]:
        raise ValueError("TICK_RQDATA_CA_TRUST_UNAVAILABLE")
    return context


class _ObservedConnection:
    def __init__(self, socket, *, client_id: str, generation: int):
        self._socket = socket
        self.tick_transport_generation = generation
        self._fields = {'client_id': client_id, 'connection_generation': generation}
        self._receive_failed = False

    def __getattr__(self, name):
        return getattr(self._socket, name)

    def recv(self, *args, **kwargs):
        try:
            raw = self._socket.recv(*args, **kwargs)
        except Exception as exc:
            if not self._receive_failed:
                self._receive_failed = True
                received = exc.rcvd if isinstance(exc, ConnectionClosed) else None
                _LOGGER.warning('TICK_TRANSPORT_RECEIVE_FAILED', extra={'diagnostic_fields': {
                    **self._fields, 'error_type': type(exc).__name__,
                    'close_code': received.code if received else None,
                }})
            raise
        marker = b'subscribe_reply' if isinstance(raw, bytes) else 'subscribe_reply'
        if isinstance(raw, (bytes, str)) and marker in raw:
            self._record_subscription_reply(raw)
        return raw

    def _record_subscription_reply(self, raw):
        try:
            event = json.loads(raw)
        except (ValueError, UnicodeError):
            return
        if not isinstance(event, dict) or event.get('action') != 'subscribe_reply':
            return
        channels = event.get('subscribed')
        if not isinstance(channels, list):
            return
        contracts = sorted({channel[5:] for channel in channels
                            if isinstance(channel, str) and _TICK_CHANNEL.fullmatch(channel)})
        _LOGGER.info('TICK_SUBSCRIPTION_CONFIRMED', extra={'diagnostic_fields': {
            **self._fields, 'contracts': contracts, 'count': len(contracts),
        }})



def create_tick_client(provider: RQDataClient):
    if provider.client_version != _LOCKED_VERSION:
        raise ValueError("TICK_RQDATA_VERSION_UNPROVED")
    client_class = provider.api.LiveMarketDataClient

    class VerifiedConnection(client_class):
        # The pinned SDK retries certificate errors without verification.
        # Keep its authentication, subscriptions, receive and reconnect logic
        # and enforce verified TLS at that smallest transport seam.
        def __init__(self):
            self.tick_client_id = uuid4().hex
            self._tick_connection_attempt = 0
            self._tick_generation = 0
            super().__init__()

        def _connect_and_login(self, login_data) -> None:
            self._tick_connection_attempt += 1
            fields = {'client_id': self.tick_client_id, 'attempt': self._tick_connection_attempt}
            reconnect = self._tick_generation > 0
            if reconnect:
                _LOGGER.info('TICK_RECONNECT_ATTEMPT', extra={'diagnostic_fields': fields})
            connection = None
            try:
                url = urlsplit(self._ws_server_uri)
                if url.scheme != 'wss' or not url.hostname or url.username or url.password:
                    raise ValueError('TICK_RQDATA_TRANSPORT_INVALID')
                connection = connect(
                    self._ws_server_uri, proxy=self._proxy_url, ssl=_verified_tls_context(),
                    open_timeout=5, close_timeout=2,
                )
                connection.send(json.dumps(login_data).encode('utf-8'))
                response = json.loads(connection.recv(timeout=3, decode=False))
                if type(response) is not dict:
                    raise ValueError('TICK_RQDATA_AUTH_INVALID')
            except BaseException as exc:
                _LOGGER.warning('TICK_TRANSPORT_CONNECT_FAILED', extra={'diagnostic_fields': {
                    **fields, 'reconnect': reconnect, 'error_type': type(exc).__name__,
                }})
                if connection is not None:
                    connection.close()
                raise
            self._tick_generation += 1
            self._client = _ObservedConnection(connection, client_id=self.tick_client_id,
                                               generation=self._tick_generation)
            self._info = response
            _LOGGER.info('TICK_TRANSPORT_RECONNECTED' if reconnect else 'TICK_TRANSPORT_CONNECTED',
                         extra={'diagnostic_fields': {**fields, 'connection_generation': self._tick_generation}})

    return VerifiedConnection()
