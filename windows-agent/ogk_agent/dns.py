"""Loopback-only UDP/TCP DNS proxy. Hosts and adapter configuration are separate."""

from datetime import datetime, timezone
import ipaddress
import socket
import socketserver
import struct
import subprocess
import threading
import logging
from secrets import token_hex

from dnslib import A, CNAME, DNSError, DNSHeader, DNSRecord, QTYPE, RCODE, RR

from .policy import domain_decision, hostname

PROXY_HEALTH_NAME = "ogk-proxy-health.invalid"
SYSTEM_PATH_PROBE_NAME = "ogk-proxy-path.test"
PROXY_PATH_ADDRESS = "192.0.2.53"
CLOUDFLARE_PEERS = {"1.1.1.1": "2606:4700:4700::1111", "2606:4700:4700::1111": "1.1.1.1"}
log = logging.getLogger("openguard")


def is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def read_exact(stream, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = stream.recv(size - len(data))
        if not chunk:
            raise ConnectionError("Truncated DNS TCP message.")
        data.extend(chunk)
    return bytes(data)


class Resolver:
    def __init__(self, policy_getter, upstream: tuple[str, int], on_query=lambda *args: None,
                 now=lambda: datetime.now(timezone.utc), timeout: float = 2,
                 infrastructure_domains=(), alternate_upstream=None):
        self.policy_getter = policy_getter
        self.upstream = upstream
        self.alternate_upstream = alternate_upstream
        self._network_upstreams = ()
        self._verified_upstream = None
        self._system_probe = None
        self.on_query = on_query
        self.now = now
        self.timeout = timeout
        self.failures = 0
        self.infrastructure_domains = frozenset(hostname(value) for value in infrastructure_domains if not is_ip_literal(value))

    def forward(self, query: DNSRecord, tcp: bool = False) -> DNSRecord:
        # Keep a healthy original resolver sticky without making a public
        # fallback permanent if the original network DNS becomes available.
        network = self._network_upstreams
        preferred = self._verified_upstream
        if preferred in network:
            network = (preferred, *network)
        candidates = tuple(dict.fromkeys((*network, self.upstream, self.alternate_upstream)))
        last_error = None
        for endpoint in candidates:
            if endpoint is None:
                continue
            try:
                reply = self._forward_to(query, endpoint, tcp)
            except (OSError, ValueError, DNSError) as error:
                last_error = error
                continue
            # NXDOMAIN, REFUSED and other valid answers belong to that DNS
            # server. Never retry them with a public server for a nicer answer.
            self._verified_upstream = endpoint
            return reply
        raise last_error or OSError("No DNS upstream available.")

    def set_network_upstreams(self, addresses):
        candidates = []
        for value in addresses:
            try:
                address = ipaddress.ip_address(value)
            except ValueError:
                continue
            mapped = address.ipv4_mapped if address.version == 6 else None
            actual = mapped or address
            if not (actual.is_loopback or actual.is_unspecified or actual.is_multicast):
                candidates.append((str(address), 53))
        self._network_upstreams = tuple(dict.fromkeys(candidates))[:4]
        if self._verified_upstream not in self._network_upstreams:
            self._verified_upstream = None

    def _forward_to(self, query, upstream, tcp):
        address, port = upstream
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        kind = socket.SOCK_STREAM if tcp else socket.SOCK_DGRAM
        wire = query.pack()
        with socket.socket(family, kind) as stream:
            stream.settimeout(self.timeout)
            # Connect UDP too, so only the configured upstream can answer.
            if family == socket.AF_INET6 and "%" in address:
                host, scope = address.rsplit("%", 1)
                index = int(scope) if scope.isdecimal() else socket.if_nametoindex(scope)
                stream.connect((host, port, 0, index))
            else:
                stream.connect((address, port))
            if tcp:
                stream.sendall(struct.pack("!H", len(wire)) + wire)
                size = struct.unpack("!H", read_exact(stream, 2))[0]
                raw = read_exact(stream, size)
            else:
                stream.sendall(wire)
                raw = stream.recv(65535)
        response = DNSRecord.parse(raw)
        if not response.header.qr or response.header.opcode != query.header.opcode or response.header.id != query.header.id or len(response.questions) != 1:
            raise ValueError("Unexpected upstream DNS transaction.")
        if response.q.qname != query.q.qname or response.q.qtype != query.q.qtype or response.q.qclass != query.q.qclass:
            raise ValueError("Upstream DNS question mismatch.")
        if response.header.tc and not tcp:
            return self._forward_to(query, upstream, tcp=True)
        return response

    def _record_query(self, name, allowed, reason, policy):
        try:
            self.on_query(name, allowed, reason, policy)
        except Exception as error:
            log.warning("DNS telemetry unavailable: %s", type(error).__name__)

    def resolve(self, wire: bytes, tcp: bool = False) -> bytes:
        query = DNSRecord.parse(wire)
        reply = query.reply()
        reply.header.ra = 1
        if query.header.qr or query.header.opcode or len(query.questions) != 1:
            reply.header.rcode = RCODE.FORMERR
            return reply.pack()
        name = str(query.q.qname).rstrip(".")
        probe = self._system_probe
        if probe is not None and name.lower() == probe[0] and query.q.qtype == QTYPE.A:
            reply.add_answer(RR(query.q.qname, QTYPE.A, ttl=0, rdata=A(PROXY_PATH_ADDRESS)))
            probe[1].set()
            return reply.pack()
        if (name.lower() in (PROXY_HEALTH_NAME, SYSTEM_PATH_PROBE_NAME)
                or name.lower().endswith(("." + PROXY_HEALTH_NAME, "." + SYSTEM_PATH_PROBE_NAME))):
            reply.header.rcode = RCODE.NXDOMAIN
            return reply.pack()
        policy = self.policy_getter()
        try:
            normalized = hostname(name)
        except ValueError:
            # Local single-label and infrastructure queries are forwarded without recording.
            normalized = None
        infrastructure = normalized in self.infrastructure_domains
        # The trusted, exact backend hostname must remain resolvable after the
        # adapter points here; otherwise the Agent blocks its own heartbeat and
        # cannot receive the next policy. It is not part of child activity.
        decision = domain_decision(policy, normalized, self.now()) if normalized and policy and not infrastructure else None
        if decision and not decision.allowed:
            reply.header.rcode = RCODE.REFUSED
            self._record_query(normalized, False, decision.reason, policy)
            return reply.pack()
        try:
            if decision and decision.safe_search and query.q.qtype in (QTYPE.A, QTYPE.AAAA, QTYPE.CNAME):
                target = decision.safe_search
                reply.add_answer(RR(query.q.qname, QTYPE.CNAME, ttl=60, rdata=CNAME(target)))
                if query.q.qtype != QTYPE.CNAME:
                    upstream = self.forward(DNSRecord.question(target, QTYPE[query.q.qtype]), tcp)
                    reply.header.rcode = upstream.header.rcode
                    for record in upstream.rr:
                        reply.add_answer(record)
            else:
                reply = self.forward(query, tcp)
            if decision and decision.skip_cache:
                # Replies for temporarily allowed rules must not seed a cache
                # beyond this transaction. Preserve EDNS and TSIG metadata.
                for record in (*reply.rr, *reply.ar):
                    if record.rtype not in (QTYPE.OPT, QTYPE.TSIG):
                        record.ttl = 0
            self.failures = 0
            if normalized and not infrastructure:
                self._record_query(normalized, True, decision.reason if decision else "Chưa có chính sách.", policy)
            return reply.pack()
        except (OSError, ValueError, DNSError):
            self.failures += 1
            reply.header.rcode = RCODE.SERVFAIL
            return reply.pack()


class _UDPHandler(socketserver.BaseRequestHandler):
    def handle(self):
        data, stream = self.request
        try:
            response = self.server.resolver.resolve(data)
            # A UDP response exceeding the client's ordinary 512-byte allowance is
            # truncated. The client can retry the same question over TCP.
            if len(response) > 512:
                request = DNSRecord.parse(data)
                truncated = DNSRecord(DNSHeader(id=request.header.id, qr=1, tc=1, ra=1, rd=request.header.rd), q=request.q)
                response = truncated.pack()
            stream.sendto(response, self.client_address)
        except (OSError, ValueError, DNSError, struct.error):
            return


class _TCPHandler(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        try:
            length = struct.unpack("!H", read_exact(self.request, 2))[0]
            if not 12 <= length <= 65535:
                return
            response = self.server.resolver.resolve(read_exact(self.request, length), tcp=True)
            self.request.sendall(struct.pack("!H", len(response)) + response)
        except (OSError, ValueError, DNSError, struct.error):
            return


class _UDPServer(socketserver.ThreadingUDPServer):
    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class _TCPServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class _UDP6Server(_UDPServer):
    address_family = socket.AF_INET6


class _TCP6Server(_TCPServer):
    address_family = socket.AF_INET6


class DNSBindError(OSError):
    """A failed loopback bind with safe details for readiness diagnostics."""

    def __init__(self, family: str, transport: str, error: OSError):
        super().__init__(error.errno, "Could not bind the DNS loopback listener.")
        self.family = family
        self.transport = transport
        self.winerror = getattr(error, "winerror", None)


class DNSProxy:
    def __init__(self, resolver: Resolver, port: int = 53):
        self.resolver = resolver
        self.port = port
        self.servers = []
        self.last_system_probe_status = None
        listeners = (
            (_UDPServer, "127.0.0.1", _UDPHandler, "IPv4", "udp"),
            (_TCPServer, "127.0.0.1", _TCPHandler, "IPv4", "tcp"),
            (_UDP6Server, "::1", _UDPHandler, "IPv6", "udp"),
            (_TCP6Server, "::1", _TCPHandler, "IPv6", "tcp"),
        )
        try:
            for server_type, address, handler, family, transport in listeners:
                try:
                    server = server_type((address, self.port), handler)
                except OSError as error:
                    raise DNSBindError(family, transport, error) from error
                self.servers.append(server)
                self.port = server.server_address[1]
        except BaseException:
            for server in self.servers:
                server.server_close()
            raise
        self.udp, self.tcp = self.servers[:2]
        self.threads: list[threading.Thread] = []
        for server in self.servers:
            server.resolver = resolver

    def start(self):
        for server in self.servers:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            self.threads.append(worker)

    def healthy(self) -> bool:
        return len(self.threads) == len(self.servers) and all(worker.is_alive() for worker in self.threads) and self.resolver.failures < 3

    def probe(self, host: str) -> None:
        """Check all four listeners and their shared upstream."""
        self.probe_listeners()
        self.probe_upstream(host)

    def probe_listeners(self) -> None:
        """Verify actual DNS replies from every loopback transport."""
        try:
            for addr in ("127.0.0.1", "::1"):
                for tcp in (False, True):
                    query = DNSRecord.question(PROXY_HEALTH_NAME)
                    reply = DNSRecord.parse(query.send(addr, self.port, tcp=tcp, ipv6=":" in addr, timeout=1))
                    if (not reply.header.qr or reply.header.id != query.header.id or len(reply.questions) != 1
                            or reply.q != query.q or reply.header.rcode != RCODE.NXDOMAIN):
                        raise RuntimeError("A local DNS listener did not answer its health probe.")
        except DNSError as error:
            raise RuntimeError("Malformed DNS listener response.") from error

    def probe_upstream(self, host: str) -> None:
        """Check that the upstream returns a usable address from this host."""
        # HTTPS to an IP literal needs no DNS. Probe a public name to verify
        # normal DNS service independently of the pinned Agent endpoint.
        lookup = "example.com" if is_ip_literal(host) else host
        try:
            reply = self.resolver.forward(DNSRecord.question(lookup, "A"))
            if reply.header.rcode != RCODE.NOERROR or not any(record.rtype == QTYPE.A for record in reply.rr):
                raise RuntimeError("The DNS upstream did not return a usable address.")
        except DNSError as error:
            raise RuntimeError("Malformed DNS health response.") from error

    def probe_system_path(self) -> bool:
        """Ask the configured Windows resolver, not a specified loopback server."""
        # RFC 6761 permits clients to answer .invalid locally. A .test nonce
        # exercises the configured DNS path and expires with this probe.
        name = f"{token_hex(16)}.{SYSTEM_PATH_PROBE_NAME}"
        received = threading.Event()
        self.resolver._system_probe = (name, received)
        self.last_system_probe_status = None
        try:
            expected_answer = _query_windows_dns(name)
            if not received.is_set():
                self.last_system_probe_status = "not_observed"
                return False
            self.last_system_probe_status = "verified" if expected_answer else "answer_mismatch"
            return expected_answer
        finally:
            self.resolver._system_probe = None

    def close(self):
        for server, worker in zip(self.servers, self.threads):
            if worker.is_alive():
                server.shutdown()
        for server in self.servers:
            server.server_close()
        for worker in self.threads:
            worker.join(timeout=4)
        self.threads.clear()


def _query_windows_dns(name: str) -> bool:
    # A new reserved absolute name defeats cache and global suffix rules. With
    # no -Server argument Resolve-DnsName uses the configured DNS Client path.
    command = (
        "$ErrorActionPreference='Stop'; "
        f"Resolve-DnsName -Name '{name}.' -Type A -DnsOnly -NoHostsFile -QuickTimeout | "
        "ForEach-Object { $_.IPAddress }"
    )
    try:
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                                capture_output=True, text=True, timeout=8,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and result.stdout.strip() == PROXY_PATH_ADDRESS
