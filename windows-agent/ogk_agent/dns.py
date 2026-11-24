"""Loopback-only UDP/TCP DNS proxy. Hosts and adapter configuration are separate."""

from datetime import datetime, timezone
import socket
import socketserver
import struct
import threading

from dnslib import CNAME, DNSError, DNSHeader, DNSRecord, QTYPE, RCODE, RR

from .policy import domain_decision, hostname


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
                 infrastructure_domains=()):
        self.policy_getter = policy_getter
        self.upstream = upstream
        self.on_query = on_query
        self.now = now
        self.timeout = timeout
        self.failures = 0
        self.infrastructure_domains = frozenset(hostname(value) for value in infrastructure_domains)

    def forward(self, query: DNSRecord, tcp: bool = False) -> DNSRecord:
        raw = query.send(*self.upstream, tcp=tcp, timeout=self.timeout)
        response = DNSRecord.parse(raw)
        if not response.header.qr or response.header.opcode != query.header.opcode or response.header.id != query.header.id or len(response.questions) != 1:
            raise ValueError("Unexpected upstream DNS transaction.")
        if response.q.qname != query.q.qname or response.q.qtype != query.q.qtype or response.q.qclass != query.q.qclass:
            raise ValueError("Upstream DNS question mismatch.")
        if response.header.tc and not tcp:
            return self.forward(query, tcp=True)
        return response

    def resolve(self, wire: bytes, tcp: bool = False) -> bytes:
        query = DNSRecord.parse(wire)
        reply = query.reply()
        reply.header.ra = 1
        if query.header.qr or query.header.opcode or len(query.questions) != 1:
            reply.header.rcode = RCODE.FORMERR
            return reply.pack()
        name = str(query.q.qname).rstrip(".")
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
            self.on_query(normalized, False, decision.reason)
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
            self.failures = 0
            if normalized and not infrastructure:
                self.on_query(normalized, True, decision.reason if decision else "Chưa có chính sách.")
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


class DNSProxy:
    def __init__(self, resolver: Resolver, port: int = 53):
        self.resolver = resolver
        self.udp = _UDPServer(("127.0.0.1", port), _UDPHandler)
        try:
            self.tcp = _TCPServer(("127.0.0.1", self.udp.server_address[1]), _TCPHandler)
        except BaseException:
            self.udp.server_close()
            raise
        self.port = self.udp.server_address[1]
        self.servers = [self.udp, self.tcp]
        try:
            self.servers.append(_UDP6Server(("::1", self.port), _UDPHandler))
            self.servers.append(_TCP6Server(("::1", self.port), _TCPHandler))
        except BaseException:
            for server in self.servers:
                server.server_close()
            raise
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

    def close(self):
        for server in self.servers:
            if self.threads:
                server.shutdown()
            server.server_close()
        for worker in self.threads:
            worker.join(timeout=4)
        self.threads.clear()
