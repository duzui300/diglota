"""Configuration: where the corpus lives, where the database lives, and the keys.

The API keys are read from the settings panel in the app first, then from the
project's ``.env`` (or an explicit ``DIGLOT_ENV_FILE`` path). Nothing else in
the app reads ``os.environ`` directly -- everything goes through
:class:`Settings`, so there is one place to look when a key is missing.

The panel writes to ``data/settings.json``, and what it writes wins: the ``.env``
is how this *machine* is configured and the panel is how the person using it is,
so when both hold a value the recent, deliberate act in the app is the one that
takes effect. The panel says where each value came from, so there is never a
question of which one is in force.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import sys
import threading
import urllib.parse
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .languages import DEFAULT_PAIR_ID

log = logging.getLogger("diglot")
_SETTINGS_LOCK = threading.Lock()


def _write_private_text(path: Path, text: str) -> None:
    """Create ``path`` exclusively with owner-only 0o600 permissions and write UTF-8 text."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        if os.name == "posix":
            os.fchmod(fd, 0o600)
        handle = os.fdopen(fd, "w", encoding="utf-8")
    except BaseException:
        os.close(fd)
        raise
    with handle:
        handle.write(text)

# The settings the panel owns, in the order it shows them. Anything not listed here
# comes from the environment alone.
PANEL_KEYS = (
    "llm_base_url",
    "llm_api_key",
    "llm_model",
    "lookup_llm_base_url",
    "lookup_llm_api_key",
    "lookup_llm_model",
    "weave_llm_base_url",
    "weave_llm_api_key",
    "weave_llm_model",
    "active_pair",
    "tts_provider",
    "tts_base_url",
    "tts_api_key",
    "tts_model",
    "tts_voices",
)

LLM_ROLES = ("default", "lookup", "weave")
TTS_PROVIDERS = ("browser", "browser_neural", "kokoro", "openedai", "openai", "openai_compat")

def _workspace_root() -> Path:
    """Where the reader's own things live: ``data/``, ``corpus/``, ``.env``.

    Two layouts reach this file. In a checkout it is
    ``<root>/packages/core/app/config.py``, so the root is three parents up. In a
    packaged desktop build the source sits inside the bundle but the reader's
    database must not: ``data/`` belongs next to the executable, where it is
    writable and visible, not inside PyInstaller's extraction directory. The
    frozen check is therefore about *writes*, not about resources -- those are
    found through :data:`BUNDLE_ROOT` instead.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[3]


PROJECT_ROOT = _workspace_root()

# Read-only resources that ship with the app -- the web UI. In a checkout that is
# the repository itself; frozen, PyInstaller has unpacked the same tree under
# ``sys._MEIPASS``. Keeping the two roots apart is what lets an installed copy keep
# its ``data/`` beside the .exe while still finding its own HTML.
BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", PROJECT_ROOT))
UI_DIR = BUNDLE_ROOT / "packages" / "ui" / "static"
STATIC_DIR = UI_DIR
LEXICONS_DIR = BUNDLE_ROOT / "lexicons"

# Where the diglot articles live. ``corpus/`` beside the project by default, so a
# fresh clone has somewhere obvious to put them, and ``DIGLOT_CORPUS`` moves it --
# the corpus is the reader's own shelf of hand-made lessons and is not shipped with
# the app. The app runs perfectly well with none: import a link and it writes a
# lesson of its own.
DEFAULT_CORPUS = PROJECT_ROOT / "corpus"
DEFAULT_DATA = PROJECT_ROOT / "data"

def _parse_allowed_extension_ids(raw: str) -> tuple[str, ...]:
    return tuple(item.strip().lower() for item in (raw or "").split(",") if item.strip())


def _client_url_host(host: str) -> str:
    cleaned = (host or "").strip()
    bare = cleaned[1:-1] if cleaned.startswith("[") and cleaned.endswith("]") else cleaned
    try:
        ip = ipaddress.ip_address(bare)
    except ValueError:
        return cleaned or "127.0.0.1"
    if ip.is_unspecified:
        return "[::1]" if isinstance(ip, ipaddress.IPv6Address) else "127.0.0.1"
    if isinstance(ip, ipaddress.IPv6Address):
        return f"[{ip.compressed}]"
    return str(ip)


def write_server_info(
    path: Path, *, mode: str, host: str, port: int, version: str = "2.1.0"
) -> None:
    """Atomically publish the running server's loopback address for local clients."""
    path.parent.mkdir(parents=True, exist_ok=True)
    url_host_part = _client_url_host(host)
    payload = (
        json.dumps(
            {
                "app": "diglota",
                "version": version,
                "mode": mode,
                "url": f"http://{url_host_part}:{int(port)}",
                "host": host,
                "port": int(port),
                "pid": os.getpid(),
            },
            indent=2,
        )
        + "\n"
    )
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def remove_server_info(path: Path) -> None:
    """Remove ``server.json`` only if this process owns it."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return
    if isinstance(data, dict) and data.get("pid") == os.getpid():
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _env_candidates() -> tuple[Path, ...]:
    paths: list[Path] = []
    explicit = os.environ.get("DIGLOT_ENV_FILE", "").strip()
    if explicit:
        paths.append(Path(explicit))
    paths.append(PROJECT_ROOT / ".env")
    return tuple(paths)


_LOCAL_IPV4_NETWORKS = (
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)
_LOCAL_IPV6_NETWORKS = (
    ipaddress.IPv6Network("::1/128"),
    ipaddress.IPv6Network("fc00::/7"),
)


def validate_base_url(url: str) -> str:
    """Validate that a configured base URL uses http(s) with a host and no query, fragment, or userinfo."""
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    try:
        parsed = urllib.parse.urlparse(cleaned)
        _ = parsed.port
    except ValueError:
        raise ValueError("Base URL must start with http:// or https:// and include a valid host and port.") from None
    if parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        raise ValueError("LLM base URL must start with http:// or https:// and include a host.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Base URL must not contain embedded credentials (username or password).")
    if parsed.query or parsed.fragment or "?" in cleaned or "#" in cleaned:
        raise ValueError("Base URL must not contain query strings or fragments.")
    return cleaned


def url_origin(url: str) -> tuple[str, str, int] | None:
    """Normalized ``(scheme, host, port)`` origin for an HTTP(S) endpoint URL."""
    cleaned = (url or "").strip()
    if not cleaned:
        return None
    try:
        parsed = urllib.parse.urlparse(cleaned)
        port = parsed.port
    except ValueError:
        return None
    scheme = (parsed.scheme or "").strip().lower()
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if scheme not in ("http", "https") or not host:
        return None
    effective_port = port if port is not None else (443 if scheme == "https" else 80)
    return (scheme, host, effective_port)


def url_host(url: str) -> str:
    """Normalized host[:port] identity for an HTTP(S) endpoint URL."""
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    try:
        parsed = urllib.parse.urlparse(cleaned)
    except ValueError:
        return ""
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return ""
    port = parsed.port
    default_port = 443 if parsed.scheme.lower() == "https" else 80
    return f"{host}:{port}" if (port and port != default_port) else host


def is_local_base_url(url: str) -> bool:
    """True for localhost / loopback / RFC 1918 or ULA LAN endpoints where API keys are optional."""
    cleaned = (url or "").strip()
    if not cleaned:
        return False
    try:
        parsed = urllib.parse.urlparse(cleaned)
    except ValueError:
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or "%" in host:
        return False
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        return True
    try:
        ip: ipaddress.IPv4Address | ipaddress.IPv6Address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        return False
    if isinstance(ip, ipaddress.IPv4Address):
        if ip.is_reserved:
            return False
        return any(ip in net for net in _LOCAL_IPV4_NETWORKS)
    return any(ip in net for net in _LOCAL_IPV6_NETWORKS)


def key_hint_for(key: str) -> str:
    """Enough of a key to recognize which one is set, never disclosing the secret."""
    if not key:
        return ""
    return "set" if len(key) <= 8 else f"{key[:3]}…{key[-4:]}"


@dataclass(frozen=True)
class LLMEndpoint:
    """Resolved connection parameters for one LLM role (default, lookup, or weave)."""

    role: str
    base_url: str
    api_key: str = field(repr=False)
    model: str
    inherited: bool
    source: str | None
    local: bool
    ready: bool


@dataclass(frozen=True)
class TTSEndpoint:
    """Resolved connection parameters for the pluggable TTS provider."""

    provider: str
    base_url: str
    api_key: str = field(repr=False)
    model: str
    source: str | None
    local: bool
    ready: bool


def parse_tts_voices(raw: str | dict | None) -> dict[str, dict[str, str]]:
    """Parse per-pair voice overrides from a JSON string or dict."""
    if not raw:
        return {}
    data: object = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except (ValueError, json.JSONDecodeError):
            return {}
    if not isinstance(data, dict):
        return {}
    cleaned: dict[str, dict[str, str]] = {}
    for pair_key, entry in data.items():
        if not isinstance(pair_key, str) or not pair_key.strip() or not isinstance(entry, dict):
            continue
        pair_norm = pair_key.strip().lower()
        roles: dict[str, str] = {}
        for role in ("target", "base"):
            val = entry.get(role)
            if isinstance(val, str) and val.strip():
                roles[role] = val.strip()[:160]
        if roles:
            cleaned[pair_norm] = roles
    return cleaned


def corpus_dir() -> Path:
    """The corpus this machine is configured with.

    For the test suite and the corpus tools, which run against whatever corpus the
    developer has rather than a path written into the code. The tests that need a
    real corpus skip when there is not one, so a fresh clone runs green.
    """
    return Settings.load().corpus_dir


def load_env() -> Path | None:
    """Load the first ``.env`` that exists. Returns the path used, if any.

    ``override=False`` throughout: a variable already set in the real
    environment wins over the file, which is what you want when running tests
    or pointing the app at a different model for one session.
    """
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - dependency is in requirements
        return None
    for path in _env_candidates():
        if path.is_file():
            load_dotenv(path, override=False)
            return path
    load_dotenv(override=False)
    return None


@dataclass
class Settings:
    corpus_dir: Path = field(default_factory=lambda: Path(os.environ.get("DIGLOT_CORPUS", DEFAULT_CORPUS)))
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("DIGLOT_DATA", DEFAULT_DATA)))
    lexicons_dir: Path = field(default_factory=lambda: Path(os.environ.get("DIGLOT_LEXICONS", LEXICONS_DIR)))
    llm_base_url: str = field(default_factory=lambda: os.environ.get("LLM_BASE_URL", "").rstrip("/"))
    # repr=False on all keys: a dataclass printed in a traceback, a log line or a
    # failing test would otherwise put the credential in the output. Nothing should
    # have to remember not to print them.
    llm_api_key: str = field(default_factory=lambda: os.environ.get("LLM_API_KEY", ""), repr=False)
    llm_model: str = field(default_factory=lambda: os.environ.get("LLM_MODEL", ""))
    lookup_llm_base_url: str = field(default_factory=lambda: os.environ.get("LOOKUP_LLM_BASE_URL", "").rstrip("/"))
    lookup_llm_api_key: str = field(default_factory=lambda: os.environ.get("LOOKUP_LLM_API_KEY", ""), repr=False)
    lookup_llm_model: str = field(default_factory=lambda: os.environ.get("LOOKUP_LLM_MODEL", ""))
    weave_llm_base_url: str = field(default_factory=lambda: os.environ.get("WEAVE_LLM_BASE_URL", "").rstrip("/"))
    weave_llm_api_key: str = field(default_factory=lambda: os.environ.get("WEAVE_LLM_API_KEY", ""), repr=False)
    weave_llm_model: str = field(default_factory=lambda: os.environ.get("WEAVE_LLM_MODEL", ""))
    # Outbound web access, for a machine that needs a proxy. **Empty means connect
    # directly**, which is right nearly everywhere -- so it defaults to empty and a
    # machine behind one sets DIGLOT_PROXY. It used to default to this machine's own
    # proxy, which meant a fresh clone failed every fetch with a connection error
    # until the reader worked out why.
    proxy: str = field(default_factory=lambda: os.environ.get("DIGLOT_PROXY", ""))
    active_pair: str = field(default_factory=lambda: os.environ.get("DIGLOT_PAIR", DEFAULT_PAIR_ID).strip().lower() or DEFAULT_PAIR_ID)
    tts_provider: str = field(default_factory=lambda: (os.environ.get("TTS_PROVIDER", "browser").strip().lower() or "browser"))
    tts_base_url: str = field(default_factory=lambda: os.environ.get("TTS_BASE_URL", "").rstrip("/"))
    tts_api_key: str = field(default_factory=lambda: os.environ.get("TTS_API_KEY", ""), repr=False)
    tts_model: str = field(default_factory=lambda: os.environ.get("TTS_MODEL", ""))
    tts_voices: str = field(default_factory=lambda: os.environ.get("TTS_VOICES", ""))
    allowed_extension_ids: tuple[str, ...] = field(
        default_factory=lambda: _parse_allowed_extension_ids(
            os.environ.get("DIGLOT_ALLOWED_EXTENSION_IDS", "")
        )
    )
    env_path: Path | None = None
    # The values the environment gave, kept so clearing a panel setting can put
    # them back: the file is an overlay, and an overlay needs something to sit on.
    _env: dict[str, str] = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        self._env = {key: getattr(self, key) for key in PANEL_KEYS}
        self.allowed_extension_ids = tuple(
            str(item).strip().lower() for item in self.allowed_extension_ids if str(item).strip()
        )

    @classmethod
    def load(cls) -> Settings:
        env_path = load_env()
        settings = cls()
        settings.env_path = env_path
        settings.apply_saved()
        return settings

    # -- the settings panel ------------------------------------------------ #

    @property
    def settings_file(self) -> Path:
        """Where the panel writes. Beside the database, not in the project.

        Both are this reader's own state, and neither belongs in a checkout that
        might be committed or shared -- which is also why the key goes here rather
        than into ``.env``, a file that tends to be copied around.
        """
        return self.data_dir / "settings.json"

    def saved(self) -> dict[str, str]:
        """What the panel has set, ignoring anything else in the file."""
        try:
            data = json.loads(self.settings_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {key: str(data[key]).strip() for key in PANEL_KEYS
                if isinstance(data.get(key), str) and str(data[key]).strip()}

    @staticmethod
    def _origin_mismatch(old_url: str, new_url: str) -> bool:
        old_origin = url_origin(old_url)
        new_origin = url_origin(new_url)
        return bool(old_origin and new_origin and old_origin != new_origin)

    def apply_saved(self) -> None:
        """Put the panel's values on top of the environment's.

        Idempotent and authoritative: every panel key is reset to what the
        environment gave and then overlain with the file, so clearing a setting
        genuinely goes back to the ``.env`` rather than leaving the old value in
        memory for the rest of the session.
        """
        for key in PANEL_KEYS:
            setattr(self, key, self._env.get(key, ""))
        saved = self.saved()
        for key, value in saved.items():
            setattr(self, key, value.rstrip("/") if key.endswith("_base_url") else value)
        for url_key, api_key in (
            ("llm_base_url", "llm_api_key"),
            ("lookup_llm_base_url", "lookup_llm_api_key"),
            ("weave_llm_base_url", "weave_llm_api_key"),
            ("tts_base_url", "tts_api_key"),
        ):
            if url_key in saved and api_key not in saved:
                if self._origin_mismatch(self._env.get(url_key, ""), saved[url_key]):
                    setattr(self, api_key, "")

    def prepare_panel_changes(self, raw_changes: dict[str, Any]) -> dict[str, str]:
        """Validate URLs/providers and clear stale keys on origin changes for panel saves."""
        changes: dict[str, Any] = dict(raw_changes)
        for url_key, key_field, role in (
            ("llm_base_url", "llm_api_key", "default"),
            ("lookup_llm_base_url", "lookup_llm_api_key", "lookup"),
            ("weave_llm_base_url", "weave_llm_api_key", "weave"),
        ):
            if url_key in changes and str(changes[url_key]).strip():
                changes[url_key] = validate_base_url(str(changes[url_key]))
                active_url = getattr(self, url_key, "") or self.resolve_llm(role).base_url
                if key_field not in changes and self._origin_mismatch(active_url, changes[url_key]):
                    changes[key_field] = ""

        if "tts_provider" in changes:
            provider = str(changes["tts_provider"] or "").strip().lower()
            if provider and provider not in TTS_PROVIDERS:
                raise ValueError(
                    f"unknown TTS provider {provider!r} (expected one of: {', '.join(TTS_PROVIDERS)})"
                )
            changes["tts_provider"] = provider
            if provider in ("browser", "browser_neural"):
                changes["tts_base_url"] = ""
                changes["tts_model"] = ""

        if "tts_base_url" in changes and str(changes["tts_base_url"]).strip():
            changes["tts_base_url"] = validate_base_url(str(changes["tts_base_url"]))
            if "tts_api_key" not in changes and self._origin_mismatch(
                self.resolve_tts().base_url, changes["tts_base_url"]
            ):
                changes["tts_api_key"] = ""

        if "tts_voices" in changes:
            parsed_voices = parse_tts_voices(changes["tts_voices"])
            changes["tts_voices"] = json.dumps(parsed_voices, sort_keys=True) if parsed_voices else ""

        return {key: str(value) for key, value in changes.items()}

    def update_saved(self, changes: dict[str, str]) -> dict[str, str]:
        """Set or clear panel values, and write the file.

        An empty string clears a value, which means "go back to the .env" rather
        than "use an empty one" -- the difference matters, because clearing is how
        someone undoes a typo.
        """
        with _SETTINGS_LOCK:
            current = self.saved()
            for key, value in changes.items():
                if key not in PANEL_KEYS:
                    continue
                text = str(value or "").strip()
                if text:
                    current[key] = text
                else:
                    current.pop(key, None)
            self.settings_file.parent.mkdir(parents=True, exist_ok=True)
            if current:
                payload = json.dumps(current, indent=2, sort_keys=True) + "\n"
                tmp = self.settings_file.with_name(
                    f"{self.settings_file.name}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp"
                )
                try:
                    _write_private_text(tmp, payload)
                    os.replace(tmp, self.settings_file)
                except BaseException:
                    tmp.unlink(missing_ok=True)
                    raise
            else:
                self.settings_file.unlink(missing_ok=True)
            # Applied here as well as written: "save these settings" means use them, and
            # a caller that had to remember a second step would eventually forget one.
            self.apply_saved()
        log.info("settings written: %s", ", ".join(sorted(current)) or "(nothing)")
        return current

    def key_hint(self, role: str = "default") -> str:
        """Enough of the key for the reader to recognise which one is set, and no
        more: the browser is never sent key material, only this."""
        if role == "default":
            return key_hint_for(self.llm_api_key)
        return key_hint_for(getattr(self, f"{role}_llm_api_key", ""))

    @property
    def llm_from(self) -> str | None:
        """Where the model settings came from, for the panel to say out loud."""
        if set(self.saved()) & {"llm_api_key", "llm_base_url", "llm_model"}:
            return "app"
        return "env" if (self.llm_api_key or self.llm_base_url or self.llm_model) else None

    def resolve_llm(self, role: str = "default") -> LLMEndpoint:
        """Resolve effective endpoint credentials for ``default``, ``lookup``, or ``weave``.

        Task roles inherit from ``default`` when left blank. If a task specifies
        a different ``base_url`` (e.g. a local Ollama/LM Studio server for word
        lookups while the default points at a cloud API), the default API key is
        never leaked to the other host, and localhost/LAN endpoints do not
        require an API key.
        """
        if role not in LLM_ROLES:
            raise ValueError(f"unknown LLM role: {role!r}")
        if role == "default":
            base_url = self.llm_base_url.rstrip("/")
            api_key = self.llm_api_key
            model = self.llm_model
            local = is_local_base_url(base_url)
            ready = bool(base_url and model and (api_key or local))
            return LLMEndpoint(
                role="default",
                base_url=base_url,
                api_key=api_key,
                model=model,
                inherited=False,
                source=self.llm_from,
                local=local,
                ready=ready,
            )

        prefix = f"{role}_llm_"
        own_url = getattr(self, f"{prefix}base_url").rstrip("/")
        own_key = getattr(self, f"{prefix}api_key")
        own_model = getattr(self, f"{prefix}model")
        has_override = bool(own_url or own_key or own_model)

        if not has_override:
            default = self.resolve_llm("default")
            return LLMEndpoint(
                role=role,
                base_url=default.base_url,
                api_key=default.api_key,
                model=default.model,
                inherited=True,
                source=default.source,
                local=default.local,
                ready=default.ready,
            )

        default_url = self.llm_base_url.rstrip("/")
        base_url = own_url or default_url
        same_endpoint = (not own_url) or (own_url == default_url)
        api_key = own_key or (self.llm_api_key if same_endpoint else "")
        model = own_model or self.llm_model
        local = is_local_base_url(base_url)
        ready = bool(base_url and model and (api_key or local))
        saved_keys = set(self.saved())
        role_keys = {f"{prefix}base_url", f"{prefix}api_key", f"{prefix}model"}
        source = "app" if (saved_keys & role_keys) else "env"
        return LLMEndpoint(
            role=role,
            base_url=base_url,
            api_key=api_key,
            model=model,
            inherited=False,
            source=source,
            local=local,
            ready=ready,
        )

    def role_settings(self, role: str) -> dict[str, object]:
        """Safe, non-secret settings view for ``GET /api/settings``."""
        endpoint = self.resolve_llm(role)
        if role == "default":
            return {
                "base_url": self.llm_base_url,
                "model": self.llm_model,
                "ready": endpoint.ready,
                "local": endpoint.local,
                "key_set": bool(self.llm_api_key),
                "key_hint": key_hint_for(self.llm_api_key),
                "from": self.llm_from,
            }
        prefix = f"{role}_llm_"
        own_url = getattr(self, f"{prefix}base_url")
        own_key = getattr(self, f"{prefix}api_key")
        own_model = getattr(self, f"{prefix}model")
        return {
            "base_url": own_url,
            "model": own_model,
            "effective_base_url": endpoint.base_url,
            "effective_model": endpoint.model,
            "override": not endpoint.inherited,
            "ready": endpoint.ready,
            "local": endpoint.local,
            "key_set": bool(own_key),
            "key_hint": key_hint_for(own_key),
            "effective_key_set": bool(endpoint.api_key),
            "from": None if endpoint.inherited else endpoint.source,
        }

    @property
    def db_path(self) -> Path:
        return self.data_dir / "diglot.db"

    @property
    def server_file(self) -> Path:
        return self.data_dir / "server.json"

    @property
    def library_dir(self) -> Path:
        """Where imported articles are written.

        They are stored as diglot Markdown -- the same format the hand-made
        corpus uses -- so an imported article can be moved into the corpus
        folder and read unchanged, and the parser that reads the corpus is also
        the one that reads everything the app generates.
        """
        return self.data_dir / "library"

    @property
    def user_lexicons_dir(self) -> Path:
        """Optional user-supplied offline lexicon overrides beside the database."""
        return self.data_dir / "lexicons"

    @property
    def tts_cache_dir(self) -> Path:
        """Bounded LRU audio cache for neural TTS synthesis."""
        return self.data_dir / "tts_cache"

    @property
    def tts_from(self) -> str | None:
        if set(self.saved()) & {"tts_provider", "tts_base_url", "tts_api_key", "tts_model", "tts_voices"}:
            return "app"
        if self.tts_base_url or self.tts_api_key or self.tts_model or (self.tts_provider and self.tts_provider != "browser"):
            return "env"
        return None

    def resolve_tts(self) -> TTSEndpoint:
        """Resolve effective connection parameters for the TTS provider."""
        provider = (self.tts_provider or "browser").strip().lower()
        if provider not in TTS_PROVIDERS:
            provider = "browser"
        base_url = self.tts_base_url.rstrip("/")
        api_key = self.tts_api_key
        model = (self.tts_model or "").strip()
        local = is_local_base_url(base_url)
        if provider in ("browser", "browser_neural"):
            local = True
            ready = True
            base_url = ""
            api_key = ""
            model = "onnx-community/Kokoro-82M-v1.0-ONNX" if provider == "browser_neural" else ""
        else:
            ready = bool(base_url and (api_key or local))
        return TTSEndpoint(
            provider=provider,
            base_url=base_url,
            api_key=api_key,
            model=model,
            source=self.tts_from,
            local=local,
            ready=ready,
        )

    def tts_settings(self) -> dict[str, object]:
        """Safe, non-secret TTS settings view for ``GET /api/settings``."""
        endpoint = self.resolve_tts()
        is_non_remote = endpoint.provider in ("browser", "browser_neural")
        return {
            "provider": endpoint.provider,
            "base_url": "" if is_non_remote else self.tts_base_url,
            "model": endpoint.model if is_non_remote else self.tts_model,
            "ready": endpoint.ready,
            "local": endpoint.local,
            "key_set": bool(self.tts_api_key),
            "key_hint": key_hint_for(self.tts_api_key),
            "voices": parse_tts_voices(self.tts_voices),
            "from": endpoint.source,
        }

    @property
    def llm_ready(self) -> bool:
        return self.resolve_llm("default").ready

    @property
    def lookup_llm_ready(self) -> bool:
        return self.resolve_llm("lookup").ready

    @property
    def weave_llm_ready(self) -> bool:
        return self.resolve_llm("weave").ready

    def describe(self) -> dict[str, object]:
        """What the status endpoint reports. Never includes key material."""
        default = self.resolve_llm("default")
        lookup = self.resolve_llm("lookup")
        weave = self.resolve_llm("weave")
        tts = self.resolve_tts()
        return {
            "env_file": str(self.env_path) if self.env_path else None,
            "corpus_dir": str(self.corpus_dir),
            "corpus_present": self.corpus_dir.is_dir(),
            "llm": {
                "ready": default.ready,
                "model": default.model or None,
                "base_url": default.base_url or None,
                "from": self.llm_from,
                "lookup": {
                    "ready": lookup.ready,
                    "model": lookup.model or None,
                    "override": not lookup.inherited,
                },
                "weave": {
                    "ready": weave.ready,
                    "model": weave.model or None,
                    "override": not weave.inherited,
                },
            },
            "tts": {
                "provider": tts.provider,
                "ready": tts.ready,
                "model": tts.model or None,
                "base_url": tts.base_url or None,
                "voices": parse_tts_voices(self.tts_voices),
            },
            "language_pair": self.active_pair,
        }
