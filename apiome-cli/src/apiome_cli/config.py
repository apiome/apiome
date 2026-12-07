"""CLI configuration model and resolution (file, env, flags)."""

from __future__ import annotations

import ipaddress
import os
import re
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
import typer
from uuid import UUID

from apiome_cli.extract.slug import slugify_project_name
from pydantic import HttpUrl, SecretStr, field_validator
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from apiome_cli.exit_codes import EXIT_USAGE

# No dotenv file is read implicitly: a ``.env`` in a cloned repository must not be able to
# redirect the saved key to another host. A dotenv file is loaded only through ``--env-file``.

API_KEY_ENV_VAR = "APIOME_API_KEY"
API_KEY_HEADER = "X-API-Key"
SESSION_TOKEN_ENV_VAR = "APIOME_SESSION_TOKEN"
SESSION_AUTH_HEADER = "Authorization"

_MISSING_SESSION_TOKEN_MESSAGE = (
    "Session token required for this command. "
    f"Set {SESSION_TOKEN_ENV_VAR} or run `apiome config set session-token --from-file -` "
    "after `POST /auth/login`."
)

APP_CONFIG_DIR_NAME = "apiome"
USER_CONFIG_FILE_NAME = "config.toml"

_MISSING_API_KEY_MESSAGE = (
    "API key required for this command. "
    f"Set {API_KEY_ENV_VAR}."
)

# ``api_key_base_url`` is the server the saved key was issued for; it is file-only (no CLI key).
_CONFIG_FIELD_NAMES = frozenset({"base_url", "tenant_id", "api_key", "api_key_base_url", "session_token"})
_CONFIG_FIELD_ORDER = ("base_url", "tenant_id", "api_key", "api_key_base_url", "session_token")

CONFIG_CLI_KEYS = frozenset({"base-url", "tenant", "api-key", "session-token"})
CLI_KEY_TO_FIELD = {
    "base-url": "base_url",
    "tenant": "tenant_id",
    "api-key": "api_key",
    "session-token": "session_token",
}
FIELD_TO_CLI_KEY = {field: cli_key for cli_key, field in CLI_KEY_TO_FIELD.items()}


_DEFAULT_BASE_URL = "http://localhost:8000"


class ConfigFileError(ValueError):
    """Raised when the user config file exists but cannot be parsed."""


class EnvFileNotFoundError(FileNotFoundError):
    """Raised when ``--env-file`` points at a path that is not a regular file."""


def resolve_env_file_path(path: str) -> Path:
    """Resolve and validate an explicit ``--env-file`` path."""
    resolved = Path(path).expanduser()
    if not resolved.is_file():
        raise EnvFileNotFoundError(resolved)
    return resolved


def user_config_path() -> Path:
    """Return the XDG user config file path for apiome-cli."""
    config_home = os.environ.get("XDG_CONFIG_HOME")
    if config_home:
        base = Path(config_home)
    else:
        base = Path.home() / ".config"
    return base / APP_CONFIG_DIR_NAME / USER_CONFIG_FILE_NAME


def read_user_config_file(path: Path | None = None) -> dict[str, Any]:
    """Return settings stored in the user config file (empty dict if missing)."""
    config_path = path if path is not None else user_config_path()
    return _load_toml_config(config_path)


def mask_api_key(value: str) -> str:
    """Return a masked representation of an API key for display."""
    stripped = value.strip()
    if not stripped:
        return ""
    if len(stripped) <= 4:
        return "****"
    return f"{'*' * (len(stripped) - 4)}{stripped[-4:]}"


_TOML_ESCAPE_MAP: dict[str, str] = {
    "\\": "\\\\",
    '"': '\\"',
    "\b": "\\b",
    "\t": "\\t",
    "\n": "\\n",
    "\f": "\\f",
    "\r": "\\r",
}

_TABLE_HEADER = re.compile(r"^\s*\[")
_KEY_LINE = re.compile(r"^(\s*)([A-Za-z0-9_-]+)(\s*=)")
_CONFIG_DIR_MODE = 0o700
_CONFIG_FILE_MODE = 0o600


def _toml_string(value: str) -> str:
    """Format a string as a TOML double-quoted literal.

    Escapes backslashes, double quotes, and all ASCII control characters
    so the resulting TOML file is always parseable regardless of the input.
    """
    parts: list[str] = []
    for ch in value:
        if ch in _TOML_ESCAPE_MAP:
            parts.append(_TOML_ESCAPE_MAP[ch])
        else:
            code = ord(ch)
            if code < 0x20 or code == 0x7F:
                parts.append(f"\\u{code:04X}")
            else:
                parts.append(ch)
    return '"' + "".join(parts) + '"'


def _wanted_values(values: dict[str, Any]) -> dict[str, str]:
    """Return the non-empty, stripped settings in ``values`` keyed by field name."""
    wanted: dict[str, str] = {}
    for field_name in _CONFIG_FIELD_ORDER:
        value = values.get(field_name)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            wanted[field_name] = text
    return wanted


def merge_config_text(existing: str, values: dict[str, Any]) -> str:
    """Return ``existing`` TOML text with the supported settings set to ``values``.

    Only the lines of the four supported keys (at the top level or in an ``[apiome]`` table, the
    two places the reader looks) are touched: a key in ``values`` is rewritten in place, a key
    absent from it is removed, and a new key is added above the first table. Every other line -
    comments, unknown keys, other tables such as ``[browse]`` - is kept byte for byte.
    """
    wanted = _wanted_values(values)
    pending = dict(wanted)
    out: list[str] = []
    table = ""
    first_table_at: int | None = None
    for line in existing.splitlines():
        if _TABLE_HEADER.match(line):
            table = line.strip().strip("[]").strip()
            if first_table_at is None:
                first_table_at = len(out)
            out.append(line)
            continue
        match = _KEY_LINE.match(line)
        if match and table in ("", "apiome") and match.group(2) in _CONFIG_FIELD_NAMES:
            field_name = match.group(2)
            if field_name in wanted:
                out.append(f"{match.group(1)}{field_name}{match.group(3)} {_toml_string(wanted[field_name])}")
                pending.pop(field_name, None)
            continue  # a key no longer wanted is dropped
        out.append(line)

    added = [f"{name} = {_toml_string(pending[name])}" for name in _CONFIG_FIELD_ORDER if name in pending]
    if added:
        at = first_table_at if first_table_at is not None else len(out)
        if first_table_at is not None:
            added.append("")
        out[at:at] = added
    text = "\n".join(out)
    return text.strip("\n") + "\n" if text.strip() else ""


def _write_private_file_atomically(target: Path, text: str) -> None:
    """Write ``text`` to ``target`` through a 0600 temp file in the same directory.

    The temp file is created with ``O_EXCL`` and mode 0600, flushed to disk, then renamed over
    ``target`` so a crash or Ctrl-C leaves either the old file or the new one, never a torn one.
    """
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _CONFIG_FILE_MODE)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_user_config_file(
    values: dict[str, Any],
    *,
    path: Path | None = None,
) -> None:
    """Persist supported settings keys to the user config TOML file.

    The file holds credentials, so the directory is created 0700 and the file is replaced
    atomically with mode 0600; a file that was group/world accessible is warned about once on
    stderr. Keys, comments and tables the CLI does not know (``[browse] url`` and anything
    hand-added) are preserved. When nothing is left the file is removed.
    """
    config_path = path if path is not None else user_config_path()
    if config_path.is_symlink():
        config_path = config_path.resolve()
    config_path.parent.mkdir(mode=_CONFIG_DIR_MODE, parents=True, exist_ok=True)

    existing = ""
    previous_mode: int | None = None
    if config_path.is_file():
        previous_mode = config_path.stat().st_mode & 0o777
        try:
            existing = config_path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise ConfigFileError(f"Config file {config_path} must be UTF-8: {exc}") from exc

    text = merge_config_text(existing, values)
    if text:
        _write_private_file_atomically(config_path, text)
        if previous_mode is not None and os.name != "nt" and previous_mode & 0o077:
            typer.echo(
                f"Warning: {config_path} was readable by other users (mode {previous_mode:04o}); "
                "it now has mode 0600.",
                err=True,
            )
    elif previous_mode is not None:
        config_path.unlink()


def validate_config_set(field_name: str, value: str) -> str:
    """Validate and normalize a config file value for the given field name."""
    if field_name not in _CONFIG_FIELD_NAMES:
        raise KeyError(field_name)

    if field_name == "base_url":
        settings = CliSettings.model_validate({"base_url": value})
        return settings.base_url_str

    if field_name == "tenant_id":
        settings = CliSettings.model_validate({"tenant_id": value})
        tenant_id = settings.tenant_id
        if tenant_id is None:
            raise ValueError("tenant cannot be empty")
        return tenant_id

    secret = value.strip()
    if not secret:
        raise ValueError(f"{FIELD_TO_CLI_KEY[field_name]} cannot be empty")
    return secret


def resolve_config_cli_key(cli_key: str) -> str:
    """Map a CLI config key (kebab-case) to the internal field name."""
    field_name = CLI_KEY_TO_FIELD.get(cli_key)
    if field_name is None:
        allowed = ", ".join(sorted(CONFIG_CLI_KEYS))
        raise ValueError(f"Unknown config key {cli_key!r}. Expected one of: {allowed}.")
    return field_name


def _load_toml_config(path: Path) -> dict[str, Any]:
    """Load supported settings keys from a TOML config file."""
    if not path.is_file():
        return {}
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ConfigFileError(
            f"Cannot read config file {path}: {exc}",
        ) from exc
    try:
        document = tomllib.loads(raw.decode("utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigFileError(
            f"Invalid TOML in {path}: {exc}",
        ) from exc
    except UnicodeDecodeError as exc:
        raise ConfigFileError(
            f"Config file {path} must be UTF-8: {exc}",
        ) from exc

    values: dict[str, Any] = {}
    for key, value in document.items():
        if key in _CONFIG_FIELD_NAMES and not isinstance(value, dict):
            values[key] = value

    section = document.get("apiome")
    if isinstance(section, dict):
        for key, value in section.items():
            if key in _CONFIG_FIELD_NAMES:
                values[key] = value

    return values


class TomlConfigSettingsSource(PydanticBaseSettingsSource):
    """Load defaults from the XDG user config TOML file."""

    def __init__(
        self,
        settings_cls: type[BaseSettings],
        *,
        config_path: Path | None = None,
    ) -> None:
        super().__init__(settings_cls)
        path = config_path if config_path is not None else user_config_path()
        self._values = _load_toml_config(path)

    def get_field_value(
        self,
        field: FieldInfo,
        field_name: str,
    ) -> tuple[Any, str, bool]:
        return self._values.get(field_name), field_name, False

    def prepare_field_value(
        self,
        field_name: str,
        field: FieldInfo,
        value: Any,
        value_is_complex: bool,
    ) -> Any:
        return value

    def __call__(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        for field_name, field in self.settings_cls.model_fields.items():
            field_value, field_key, value_is_complex = self.get_field_value(
                field,
                field_name,
            )
            field_value = self.prepare_field_value(
                field_name,
                field,
                field_value,
                value_is_complex,
            )
            if field_value is not None:
                data[field_key] = field_value
        return data


class CliSettings(BaseSettings):
    """Runtime settings for the apiome CLI."""

    model_config = SettingsConfigDict(
        env_prefix="APIOME_",
        env_file=None,
        extra="ignore",
    )

    base_url: HttpUrl = HttpUrl(_DEFAULT_BASE_URL)
    tenant_id: str | None = None
    api_key: SecretStr | None = None
    session_token: SecretStr | None = None

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Apply precedence: flags > env > ``--env-file`` > config file > defaults.

        ``dotenv_settings`` is empty unless ``--env-file`` named a file.
        """
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            TomlConfigSettingsSource(settings_cls),
            file_secret_settings,
        )

    @field_validator("tenant_id", mode="before")
    @classmethod
    def normalize_tenant_id(cls, value: Any) -> Any:
        """Accept a tenant UUID or URL slug in configuration."""
        if value is None:
            return value
        text = str(value).strip()
        if not text:
            return None
        try:
            return str(UUID(text))
        except ValueError:
            return slugify_project_name(text)

    @field_validator("base_url", mode="before")
    @classmethod
    def normalize_base_url(cls, value: Any) -> Any:
        """Strip trailing slashes before URL validation."""
        if value is None:
            return value
        text = str(value).strip()
        if not text:
            return value
        return text.rstrip("/")

    @property
    def base_url_str(self) -> str:
        """Normalized base URL string without a trailing slash."""
        return str(self.base_url).rstrip("/")

    def api_key_value(self) -> str | None:
        """Return the API key plaintext when configured."""
        if self.api_key is None:
            return None
        secret = self.api_key.get_secret_value().strip()
        return secret or None

    def session_token_value(self) -> str | None:
        """Return the UI session bearer token plaintext when configured."""
        if self.session_token is None:
            return None
        secret = self.session_token.get_secret_value().strip()
        return secret or None


def _cli_settings_from_sources(*, env_file: str | None = None) -> CliSettings:
    """Load settings from an explicit ``--env-file`` (if any), env, TOML, and defaults."""
    if env_file is None:
        return CliSettings()
    return CliSettings(_env_file=(env_file,))


def load_settings(
    *,
    base_url: str | None = None,
    tenant_id: str | None = None,
    api_key: str | None = None,
    session_token: str | None = None,
    env_file: str | None = None,
    allow_key_origin_change: bool = False,
) -> CliSettings:
    """Load settings from file/env, applying non-None CLI overrides (highest precedence).

    A saved API key is only sent to the server it was issued for: when the resolved key is the
    one in the user config file and the resolved base URL has a different origin, the command
    exits with a usage error unless ``allow_key_origin_change`` (``--yes``) is set.
    """
    settings = _cli_settings_from_sources(env_file=env_file)

    updates: dict[str, Any] = {}
    if base_url is not None:
        updates["base_url"] = base_url
    if tenant_id is not None:
        updates["tenant_id"] = tenant_id
    if api_key is not None:
        updates["api_key"] = SecretStr(api_key)
    if session_token is not None:
        updates["session_token"] = SecretStr(session_token)
    if updates:
        settings = _apply_updates(settings, updates)
    if not allow_key_origin_change:
        _guard_stored_key_origin(settings)
    return settings


def _apply_updates(settings: CliSettings, updates: dict[str, Any]) -> CliSettings:
    """Return ``settings`` with the CLI flag ``updates`` applied."""
    merged = {
        "base_url": settings.base_url_str,
        "tenant_id": settings.tenant_id,
        "api_key": settings.api_key,
        "session_token": settings.session_token,
    }
    merged.update(updates)
    return CliSettings.model_validate(merged)


def url_origin(url: str) -> tuple[str, str, int | None]:
    """Return ``(scheme, host, port)`` of ``url`` with the scheme's default port filled in."""
    parsed = urlsplit(url.strip())
    scheme = (parsed.scheme or "").lower()
    port = parsed.port or {"http": 80, "https": 443}.get(scheme)
    return scheme, (parsed.hostname or "").lower(), port


def is_loopback_host(host: str) -> bool:
    """Return True for ``localhost`` and loopback addresses."""
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def stored_key_origin_url(stored: dict[str, Any]) -> str:
    """Return the base URL the saved key belongs to (recorded, else the saved base URL, else default)."""
    return str(stored.get("api_key_base_url") or stored.get("base_url") or _DEFAULT_BASE_URL).strip()


def require_secure_transport(base_url: str, *, allow_http: bool = False) -> None:
    """Exit with a usage error for plain ``http://`` to a non-loopback host unless ``allow_http``."""
    scheme, host, _port = url_origin(base_url)
    if scheme != "http" or allow_http or is_loopback_host(host):
        return
    typer.echo(
        f"Refusing to use plain http:// for {base_url}: credentials would cross the network "
        "unencrypted. Use https://, or pass --insecure-http to allow it.",
        err=True,
    )
    raise typer.Exit(EXIT_USAGE)


def _guard_stored_key_origin(settings: CliSettings) -> None:
    """Exit with a usage error when the saved key would be sent to a different origin."""
    stored = read_user_config_file()
    saved_key = str(stored.get("api_key") or "").strip()
    if not saved_key or settings.api_key_value() != saved_key:
        return
    issued_for = stored_key_origin_url(stored)
    if url_origin(issued_for) == url_origin(settings.base_url_str):
        return
    typer.echo(
        f"Refusing to send the saved API key to {settings.base_url_str}: it was issued for "
        f"{issued_for.rstrip('/')}. Pass --yes to send it anyway, or run `apiome login` against "
        "that server.",
        err=True,
    )
    raise typer.Exit(EXIT_USAGE)


def require_api_key(settings: CliSettings) -> None:
    """Exit with usage code when a Tier 2 command has no API key configured."""
    if settings.api_key_value() is not None:
        return
    typer.echo(_MISSING_API_KEY_MESSAGE, err=True)
    raise typer.Exit(EXIT_USAGE)


def require_session_token(settings: CliSettings) -> None:
    """Exit with usage code when an auth command has no session token configured."""
    if settings.session_token_value() is not None:
        return
    typer.echo(_MISSING_SESSION_TOKEN_MESSAGE, err=True)
    raise typer.Exit(EXIT_USAGE)
