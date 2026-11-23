"""Opt-in, isolated gateway candidate; never imported by the live service.

No main entry point or service unit is provided. An embedding harness must
provide a configured TLS server context and a deadline-enforcing isolated
transport. This module does not perform direct Firebase access or dispense.
"""
import ipaddress
import re
import ssl

import gateway_proxy as gateway
import gateway_config_prototype as config_handler
import gateway_config_source_prototype as config_source


class CandidateGatewayHandler(gateway.GatewayHandler):
    def _handle(self):
        if self.path != '/v1/device/config':
            # Preserve the production proxy's existing routing and checks.
            return super()._handle()
        if not self.server.enable_config:
            self._respond(gateway._error(404))
            return
        self.connection.settimeout(gateway.CLIENT_TIMEOUT_SECONDS)
        # Same framing protections as the existing handler, with a strict
        # zero-byte body for this read-only GET endpoint.
        lengths = self.headers.get_all('Content-Length') or []
        if self.headers.get_all('Transfer-Encoding') or len(lengths) > 1:
            self._respond(gateway._error(400)); return
        if lengths and (not lengths[0].isdigit() or int(lengths[0]) != 0):
            self._respond(gateway._error(400)); return
        try:
            fetch = config_source.FirebaseConfigSource(
                self.server.config.gateway_key, self.server.config.device_id,
                self.server.transport, self._request_deadline, self._request_operation)
            # handle() checks the key, bearer and GET route before invoking
            # fetch; there is no direct-network fallback when it rejects.
            result = config_handler.handle(self.command, self.path, self.headers, b'',
                self.server.config.gateway_key, self.server.config.device_id, fetch)
            self._respond(gateway.GatewayResponse(result.status, result.body,
                                                   {'Content-Type': 'application/json'}))
        except Exception:
            try:
                self._respond(gateway._error(502))
            except Exception:
                pass

    # Base's do_GET etc. are function aliases, so bind all aliases again here.
    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_PATCH = _handle


class CandidateGatewayServer(gateway.GatewayServer):
    def __init__(self, config, context, transport, *, enable_config=False):
        try:
            address = ipaddress.ip_address(config.bind_address)
            allowed = address.version == 4 and (address.is_loopback or
                any(address in network for network in gateway.PRIVATE_NETWORKS))
            safe_key = isinstance(config.gateway_key, str) and bool(
                re.fullmatch(r'[0-9a-fA-F]{64}', config.gateway_key)) and len(set(config.gateway_key.lower())) >= 8
            valid = (allowed and type(config.port) is int and 0 <= config.port <= 65535
                and gateway._valid_device_id(config.device_id) and safe_key
                and isinstance(context, ssl.SSLContext) and context.minimum_version >= ssl.TLSVersion.TLSv1_2
                and transport is not None and callable(getattr(transport, 'exchange', None))
                and callable(getattr(transport, 'cancel_active', None)) and type(enable_config) is bool)
        except Exception:
            valid = False
        if not valid:
            raise ValueError('unsafe candidate configuration')
        self.config, self.tls_context, self.transport = config, context, transport
        self.enable_config = enable_config
        gateway.HTTPServer.__init__(self, (config.bind_address, config.port), CandidateGatewayHandler)
        self.timeout = .5
