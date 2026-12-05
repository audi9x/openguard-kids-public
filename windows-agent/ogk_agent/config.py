"""Validated configuration. Reading configuration never changes the host."""

from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit
import ipaddress
import json
import os
import re
import sys


def loopback_host(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


@dataclass(frozen=True)
class Config:
    supabase_url: str
    anon_key: str
    child_sid: str
    certificate_sha256: str = ""
    ca_file: str | None = None
    insecure_local: bool = False
    dns_upstream: str = "1.1.1.1"
    dns_upstream_port: int = 53
    dns_port: int = 53
    ipc_name: str = "OpenGuardKids"
    companion_url: str = "http://127.0.0.1:5180/child"
    policy_public_key: str = ""

    def __post_init__(self):
        url = urlsplit(self.supabase_url)
        if url.username or url.password or url.query or url.fragment or not url.hostname:
            raise ValueError("Supabase URL must be an origin without credentials or query.")
        if url.path.rstrip("/"):
            raise ValueError("Use the Supabase origin, without an API path.")
        if url.scheme != "https":
            if not (self.insecure_local and url.scheme == "http" and loopback_host(url.hostname)):
                raise ValueError("HTTPS is required; insecure-local permits loopback HTTP only.")
        elif not re.fullmatch(r"[a-fA-F0-9]{64}", self.certificate_sha256):
            raise ValueError("HTTPS requires the independently verified certificate SHA-256 pin.")
        if not self.anon_key or not re.fullmatch(r"S-1-\d+(?:-\d+)+", self.child_sid):
            raise ValueError("A public Supabase key and an enrolled Windows user SID are required.")
        upstream = ipaddress.ip_address(self.dns_upstream)
        if upstream.is_loopback:
            raise ValueError("The upstream DNS address must not recurse into the local proxy.")
        if not all(1 <= value <= 65535 for value in (self.dns_port, self.dns_upstream_port)):
            raise ValueError("DNS ports must be between 1 and 65535.")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", self.ipc_name):
            raise ValueError("Invalid pipe name.")
        if self.policy_public_key:
            from base64 import b64decode
            if len(b64decode(self.policy_public_key, validate=True)) != 32:
                raise ValueError("Policy public key must be an independently verified Ed25519 key.")

    @classmethod
    def read(cls, path: Path):
        return cls(**json.loads(path.read_text(encoding="utf-8")))

    def write(self, path: Path):
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")


def default_data_dir() -> Path:
    return known_folder(35, "ProgramData", r"C:\ProgramData") / "OpenGuardKids"


def known_folder(csidl: int, environment_name: str | None = None, fallback: str | None = None) -> Path:
    """Read Windows' canonical location rather than an inherited user environment."""
    if sys.platform == "win32":
        import ctypes
        value = ctypes.create_unicode_buffer(32768)
        result = ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, value)
        if result != 0 or not value.value:
            raise OSError("Windows could not resolve a protected application folder.")
        return Path(value.value)
    defaults = {28: ("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")), 35: ("ProgramData", r"C:\ProgramData"), 38: ("ProgramFiles", r"C:\Program Files"), 42: ("ProgramFiles(x86)", r"C:\Program Files (x86)")}
    environment_name, fallback = (environment_name, fallback) if environment_name and fallback else defaults[csidl]
    return Path(os.environ.get(environment_name, fallback))


def program_files_dir() -> Path:
    return known_folder(38, "ProgramFiles", r"C:\Program Files")


def installation_dir() -> Path:
    """Frozen executables share a protected installation directory."""
    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent


def frontend_dir() -> Path:
    root = installation_dir()
    return root / "frontend" if getattr(sys, "frozen", False) else root.parent / "dist"


RELEASE_CA = "lan-ca.pem"


def release_ca(source: Path, name: str) -> Path:
    """Accept only a public CA certificate shipped beside the protected release metadata."""
    from cryptography import x509

    if name != RELEASE_CA:
        raise ValueError("Release CA must be the bundled lan-ca.pem.")
    path = source.with_name(RELEASE_CA)
    if path.is_symlink() or path.is_junction() or not path.is_file():
        raise ValueError("Release CA is missing or redirected.")
    pem = path.read_bytes().strip()
    if not re.fullmatch(rb"-----BEGIN CERTIFICATE-----[\r\nA-Za-z0-9+/=]+-----END CERTIFICATE-----", pem):
        raise ValueError("Release CA must contain exactly one public certificate.")
    try:
        constraints = x509.load_pem_x509_certificate(pem).extensions.get_extension_for_class(x509.BasicConstraints)
    except x509.ExtensionNotFound as error:
        raise ValueError("Release certificate is not a CA.") from error
    if not constraints.value.ca:
        raise ValueError("Release certificate is not a CA.")
    return path.resolve()


def public_release(path: Path | None = None) -> dict:
    """Load public build metadata; credentials are never accepted by this format."""
    source = path or (installation_dir() / "public-config.json" if getattr(sys, "frozen", False) else installation_dir() / "release" / "public-config.json")
    value = json.loads(source.read_text(encoding="utf-8"))
    allowed = {"version", "supabase_url", "anon_key", "certificate_sha256", "policy_public_key", "dns_upstream", "ca_file"}
    if not isinstance(value, dict) or not set(value).issubset(allowed):
        raise ValueError("Release configuration contains unsupported fields.")
    if not re.fullmatch(r"\d+\.\d+\.\d+", value.get("version", "")):
        raise ValueError("Release version must use a three-part version number.")
    if not value.get("policy_public_key"):
        raise ValueError("Release configuration must independently pin the policy verification key.")
    if "ca_file" in value:
        value["ca_file"] = str(release_ca(source, value["ca_file"]))
    Config(**{key: item for key, item in value.items() if key != "version"}, child_sid="S-1-5-21-1-1-1-1000")
    key = value["anon_key"]
    if key.startswith("eyJ"):
        from base64 import urlsafe_b64decode
        claims = json.loads(urlsafe_b64decode(key.split(".")[1] + "=="))
        if claims.get("role") != "anon":
            raise ValueError("Only a public anon key may be packaged.")
    elif not key.startswith("sb_publishable_"):
        raise ValueError("Only public Supabase API keys may be packaged.")
    return value
