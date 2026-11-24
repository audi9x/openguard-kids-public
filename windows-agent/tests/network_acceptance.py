"""Real socket/nslookup DNS acceptance; never changes Windows adapter settings.

Default: controlled loopback upstream and unprivileged random ports. An explicit
--port53 --authorize-lab-network run binds port53 only if free; it never stops an
existing listener. Optional --public-upstream tests public DNS forwarding.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import argparse
import json
import re
import socket
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dnslib import A, AAAA, DNSRecord, QTYPE, RCODE, RR
from ogk_agent.dns import DNSProxy, Resolver
from ogk_agent.policy import VerifiedPolicy


class ControlledUpstream:
    failures = 0
    def resolve(self, raw, tcp=False):
        query = DNSRecord.parse(raw)
        reply = query.reply()
        if str(query.q.qname) == "truncated.example.org." and not tcp:
            reply.header.tc = 1
        elif query.q.qtype == QTYPE.AAAA:
            reply.add_answer(RR(query.q.qname, QTYPE.AAAA, ttl=60, rdata=AAAA("2001:db8::20")))
        else:
            reply.add_answer(RR(query.q.qname, QTYPE.A, ttl=60, rdata=A("192.0.2.20")))
        return reply.pack()


def make_policy(education):
    now = datetime.now(timezone.utc)
    document = {"timezone": "Asia/Bangkok", "warningsMinutes": [10, 5, 1], "graceSeconds": 60,
                "offlineMaxDays": 7, "expiryMode": "fail-open",
                "time": {"weekdayMinutes": 120, "weekendMinutes": 180, "weeklySlots": [[True] * 48 for _ in range(7)]},
                "web": {"enabled": True, "safeSearch": True, "includeSubdomains": True,
                        "blockedCategories": [], "schoolDomains": education, "approvedDomains": [],
                        "rules": [{"hostname": "filter-test.example.net", "enabled": True}], "classification": []}, "apps": []}
    return VerifiedPolicy({"document": document, "expires_at": (now + timedelta(days=1)).isoformat(),
                           "issued_at": now.isoformat(), "policy_id": str(uuid.uuid4()), "child_id": str(uuid.uuid4()), "version": 1}, {})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port53", action="store_true")
    parser.add_argument("--port", type=int, default=0, help="Optional fixed unprivileged listener port")
    parser.add_argument("--authorize-lab-network", action="store_true")
    parser.add_argument("--public-upstream", help="Explicit IPv4 upstream DNS address; otherwise controlled fixture upstream")
    parser.add_argument("--nslookup", action="store_true")
    parser.add_argument("--output-name", default="network-acceptance-results.json")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_-]+\.json", args.output_name):
        parser.error("Output name must be a JSON filename within the Agent tests directory")
    if (args.port53 or args.port == 53) and not args.authorize_lab_network:
        parser.error("--port53 requires --authorize-lab-network")
    if args.port not in (0, 53) and not 1024 <= args.port <= 65535:
        parser.error("Use a random port, an unprivileged port, or explicitly authorized port53")
    if args.public_upstream:
        __import__("ipaddress").IPv4Address(args.public_upstream)
    source = json.loads((ROOT / "data/domain-classification.json").read_text(encoding="utf-8-sig"))
    education = [item["hostname"] for item in source["entries"] if item["category"] == "education" and not item["synthetic"]][:20]
    if len(education) != 20:
        raise ValueError("Twenty educational public hostname fixtures are required")
    blocked = [f"case{index:02d}.filter-test.example.net" for index in range(50)]
    fixture = {"blocked_neutral_domains": blocked, "education_domains": education,
               "source": "Educational hostnames retain official source references in data/domain-classification.json. Block cases use reserved example.net only."}
    trace = []
    outcomes = []
    notices = []
    checks = []
    nslookup_results = []
    upstream = None
    proxy = None
    class EvidenceResolver(Resolver):
        def resolve(self, wire, tcp=False):
            started = time.time()
            answer = super().resolve(wire, tcp)
            query = DNSRecord.parse(wire)
            reply = DNSRecord.parse(answer)
            trace.append({"at": datetime.fromtimestamp(started, timezone.utc).isoformat(), "transport": "TCP" if tcp else "UDP",
                          "name": str(query.q.qname).rstrip("."), "rcode": RCODE[reply.header.rcode],
                          "query_wire_hex": wire.hex(), "response_wire_hex": answer.hex()})
            return answer
    try:
        if args.public_upstream:
            upstream_address = (args.public_upstream, 53)
        else:
            upstream = DNSProxy(ControlledUpstream(), port=0)
            upstream.start()
            upstream_address = ("127.0.0.1", upstream.port)
        resolver = EvidenceResolver(lambda: make_policy(education), upstream_address,
                                    on_query=lambda name, allowed, reason, policy: notices.append({"name": name, "allowed": allowed, "reason": reason}), timeout=3)
        proxy = DNSProxy(resolver, port=53 if args.port53 else args.port)
        proxy.start()
        def query(name, tcp=False, qtype="A", host="127.0.0.1"):
            raw = DNSRecord.question(name, qtype).send(host, proxy.port, tcp=tcp, timeout=5, ipv6=":" in host)
            return DNSRecord.parse(raw)
        for transport in ("UDP", "TCP"):
            for name in blocked + education:
                answer = query(name, tcp=transport == "TCP")
                expect_block = name in blocked
                passed = answer.header.rcode == RCODE.REFUSED if expect_block else answer.header.rcode in (RCODE.NOERROR, RCODE.NXDOMAIN)
                outcomes.append({"name": name, "transport": transport, "expected": "blocked" if expect_block else "allowed",
                                 "rcode": RCODE[answer.header.rcode], "passed": passed})
        checks.append({"name": "Fifty neutral domains blocked over actual UDP and TCP", "passed": all(row["passed"] for row in outcomes if row["expected"] == "blocked")})
        checks.append({"name": "Twenty education hostnames have no filtering false positives", "passed": all(row["passed"] for row in outcomes if row["expected"] == "allowed")})
        safe_results = []
        for name, target in [("www.google.com", "forcesafesearch.google.com"), ("www.bing.com", "strict.bing.com")]:
            for tcp in (False, True):
                answer = query(name, tcp=tcp)
                safe_results.append(any(record.rtype == QTYPE.CNAME and str(record.rdata).rstrip(".") == target for record in answer.rr))
        checks.append({"name": "SafeSearch DNS CNAME mapping over UDP and TCP", "passed": all(safe_results)})
        checks.append({"name": "IPv6 loopback UDP and TCP listeners", "passed": all(query(education[0], tcp=tcp, host="::1").header.rcode in (RCODE.NOERROR, RCODE.NXDOMAIN) for tcp in (False, True))})
        suffix = query("notfilter-test.example.net")
        emergency = query("tongdai111.vn")
        checks.append({"name": "Boundary suffix and emergency exemption", "passed": suffix.header.rcode != RCODE.REFUSED and emergency.header.rcode != RCODE.REFUSED})
        if not args.public_upstream:
            truncated = query("truncated.example.org")
            checks.append({"name": "Truncated upstream UDP retries TCP", "passed": truncated.header.rcode == RCODE.NOERROR and bool(truncated.rr)})
        if args.nslookup:
            for name, tcp, qtype in [(blocked[0], False, "A"), (blocked[1], True, "A"), (education[0], False, "A"), (education[1], True, "A"), ("www.google.com", False, "A"), ("www.bing.com", True, "A")]:
                before = len(trace)
                command = ["nslookup.exe", "-debug", f"-port={proxy.port}", f"-type={qtype}"]
                if tcp:
                    command.append("-vc")
                command += [name, "127.0.0.1"]
                completed = subprocess.run(command, capture_output=True, text=True, timeout=20, errors="replace")
                observed = [row for row in trace[before:] if row["name"] == name and row["transport"] == ("TCP" if tcp else "UDP")]
                passed = bool(observed) and observed[-1]["rcode"] == ("REFUSED" if name in blocked else "NOERROR")
                nslookup_results.append({"name": name, "transport": "TCP" if tcp else "UDP", "return_code": completed.returncode,
                                         "observed_dns_response": observed[-1]["rcode"] if observed else None,
                                         "stdout": completed.stdout, "stderr": completed.stderr, "passed": passed})
            checks.append({"name": "Windows nslookup actual UDP/TCP blocked, education and SafeSearch probes", "passed": all(row["passed"] for row in nslookup_results)})
        self_health = proxy.healthy()
        checks.append({"name": "Proxy remains healthy after all fixture queries", "passed": self_health})
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        checks.append({"name": "Network harness completion", "passed": False, "error": type(error).__name__})
    finally:
        if proxy:
            proxy.close()
        if upstream:
            upstream.close()
    report = {"checked_at": datetime.now(timezone.utc).isoformat(), "scope": "Actual DNS socket traffic; no adapter DNS change or Windows lock/process termination",
              "listener_port": proxy.port if proxy else None, "upstream": "public explicit" if args.public_upstream else "controlled loopback fixture",
              "public_website_reachability_claimed": False, "host_dns_changed": False,
              "checks": checks, "fixture": fixture, "outcomes": outcomes, "nslookup": nslookup_results,
              "blocked_cases_per_transport": 50, "education_cases_per_transport": 20,
              "wire_trace_kind": "DNS bytes captured by application at loopback socket boundary; not Wireshark/interface capture",
              "wireshark_capture": "not performed", "notifications": notices, "wire_trace": trace}
    output = ROOT / "tests" / args.output_name
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for check in checks:
        print(("PASS " if check["passed"] else "FAIL ") + check["name"])
    print("Evidence: tests/" + args.output_name)
    return 0 if checks and all(item["passed"] for item in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
