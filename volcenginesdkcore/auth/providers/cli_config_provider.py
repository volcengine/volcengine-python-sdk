# coding=utf-8
import calendar
import errno
import hashlib
import io
import json
import os
import threading
import time

import dateutil.parser
import six

from .provider import Provider, CredentialValue
from .token_cache_store import (  # noqa: F401 (login / logout writers are re-exported)
    _persist_refreshed_token,
    _split_json_object,
    remove_token_cache_file,
    save_token_cache_file,
)

_DEFAULT_REGION = "cn-beijing"
_OAUTH_BASE_URL_TEMPLATE = "https://cloudidentity-oauth.{}.volces.com"
_PORTAL_BASE_URL_TEMPLATE = "https://cloudidentity-portal.{}.volces.com"
_PORTAL_ACCESS_TOKEN_HEADER = "x-bd-cloudidentity-bearer-token"
_HTTP_TIMEOUT = 30
_HTTP_MAX_RETRIES = 3
_HTTP_RETRY_INTERVAL = 1
_LOGIN_CACHE_DIRECTORY_ENV = "VOLCENGINE_LOGIN_CACHE_DIRECTORY"
_DEFAULT_CONSOLE_LOGIN_ENDPOINT = "https://signin.volcengine.com"
_CONSOLE_LOGIN_TOKEN_PATH = "/authorize/oauth/token"
# Fields compared before writing back to detect that another process has
# already refreshed or re-logged in (shared token cache protocol).
_CONSOLE_LOGIN_BASELINE_KEYS = (
    "login_session", "client_id", "endpoint_url",
    "access_token", "refresh_token", "issued_at", "expires_in",
)
_SSO_BASELINE_KEYS = (
    "start_url", "session_name", "client_id", "client_secret",
    "access_token", "refresh_token", "expires_at",
)

# Profile modes that assume an IAM role via STS AssumeRole. "iamrole" is the
# canonical name; "ramrolearn" is the legacy name, still accepted for
# compatibility with identical behavior. Matched after strip() + lower().
_IAM_ROLE_MODES = ("iamrole", "ramrolearn")


class CLIConfigCredentialProvider(Provider):
    """Reads credentials from the Volcengine CLI config.json file.

    Default path: ~/.volcengine/config.json
    Override with env var: VOLCENGINE_CLI_CONFIG_FILE
    Profile selection:
      constructor profile_name > VOLCENGINE_PROFILE env var > "current" field in JSON > "default"

    Supports mode field in profile:
      - "AK" or "" or None (default): read access-key/secret-key/session-token
      - "StsToken": same as AK but session-token is required
      - "iamrole": delegate to StsCredentialProvider
      - "OIDC": delegate to StsOidcCredentialProvider
      - "EcsRole": delegate to EcsRoleCredentialProvider
      - "sso": delegate to SsoCredentialProvider (OAuth refresh in memory only;
        the cache file is never written)
      - "console-login": read CLI console-login cache; OAuth refresh in memory
        only (the cache file is never written)
      - Other modes: raise RuntimeError (unsupported)

    Use PersistentCLIConfigCredentialProvider or refresh_cli_credentials to
    write refreshed sso / console-login tokens back to the CLI token cache.
    """

    PROVIDER_NAME = "CLIConfigCredentialProvider"
    # _persist makes sso / console-login delegates write refreshed tokens back
    # to the shared token cache (PersistentCLIConfigCredentialProvider).
    _persist = False

    def __init__(self, profile_name=None, config_path=None):
        self._profile_name = profile_name
        self._config_path = config_path
        self._delegate = None
        self._static_cred = None
        self._initialized = False
        self._init_lock = threading.Lock()
        self._resolved_config_path = None

    def _init_delegate(self):
        self._delegate = None
        self._static_cred = None

        profile, profile_name, config = self._load_profile()
        raw_mode = profile.get("mode", "") or ""
        mode = raw_mode.lower().strip()

        if mode in ("ak", ""):
            self._static_cred = self._read_ak_mode(profile, profile_name)
        elif mode in _IAM_ROLE_MODES:
            self._static_cred = None
            self._delegate = self._create_ram_role_arn_delegate(profile, profile_name)
        elif mode == "oidc":
            self._static_cred = None
            self._delegate = self._create_oidc_delegate(profile, profile_name)
        elif mode == "ecsrole":
            self._static_cred = None
            self._delegate = self._create_ecs_role_delegate(profile, profile_name)
        elif mode == "sso":
            self._static_cred = None
            self._delegate = self._create_sso_delegate(profile, profile_name, config)
        elif mode == "console-login":
            self._static_cred = None
            self._delegate = self._create_console_login_delegate(profile, profile_name)
        else:
            raise RuntimeError(
                "{}: unsupported mode: {}".format(self.PROVIDER_NAME, mode)
            )

    def _load_profile(self):
        config_path = (
                self._config_path
                or os.environ.get("VOLCENGINE_CLI_CONFIG_FILE")
                or os.path.expanduser("~/.volcengine/config.json")
        )
        self._resolved_config_path = config_path

        if not os.path.isfile(config_path):
            raise RuntimeError(
                "{}: config file not found at '{}'.".format(self.PROVIDER_NAME, config_path)
            )

        with open(config_path, 'r') as f:
            try:
                config = json.load(f)
            except ValueError as e:
                raise RuntimeError(
                    "{}: failed to parse config file '{}': {}".format(
                        self.PROVIDER_NAME, config_path, e
                    )
                )

        profile_name = (self._profile_name
                        or os.environ.get("VOLCENGINE_PROFILE")
                        or config.get("current"))

        if not profile_name:
            profile_name = "default"

        profiles = config.get("profiles", {})
        profile = profiles.get(profile_name)

        if profile is None:
            raise RuntimeError(
                "{}: profile '{}' not found in config file.".format(
                    self.PROVIDER_NAME, profile_name
                )
            )

        return profile, profile_name, config

    def retrieve(self):
        return self.get_credentials()

    def is_expired(self):
        if not self._initialized:
            return True
        if self._delegate is not None:
            return self._delegate.is_expired()
        return False

    def refresh(self):
        if self._delegate is not None:
            return self._delegate.refresh()
        return

    def get_credentials(self):
        if not self._initialized:
            with self._init_lock:
                if not self._initialized:
                    self._init_delegate()
                    self._initialized = True
        if self._delegate is not None:
            return self._delegate.get_credentials()
        return self._static_cred

    def _read_ak_mode(self, profile, profile_name):
        ak = profile.get("access-key", "").strip()
        sk = profile.get("secret-key", "").strip()

        if not ak or not sk:
            raise RuntimeError(
                "{}: profile '{}' does not contain valid access-key and secret-key.".format(
                    self.PROVIDER_NAME, profile_name
                )
            )

        session_token = profile.get("session-token", "").strip() or None

        return CredentialValue(
            ak=ak,
            sk=sk,
            session_token=session_token,
            provider_name=self.PROVIDER_NAME,
        )

    def _create_ram_role_arn_delegate(self, profile, profile_name):
        from .sts_provider import StsCredentialProvider

        ak = profile.get("access-key", "").strip()
        sk = profile.get("secret-key", "").strip()
        role_name = profile.get("role-name", "").strip()
        account_id = profile.get("account-id", "").strip()

        if not ak or not sk:
            raise RuntimeError(
                "{}: profile '{}' mode is iamrole but access-key/secret-key is not set.".format(
                    self.PROVIDER_NAME, profile_name
                )
            )
        if not role_name:
            raise RuntimeError(
                "{}: profile '{}' mode is iamrole but role-name is not set.".format(
                    self.PROVIDER_NAME, profile_name
                )
            )
        if not account_id:
            raise RuntimeError(
                "{}: profile '{}' mode is iamrole but account-id is not set.".format(
                    self.PROVIDER_NAME, profile_name
                )
            )

        kwargs = dict(ak=ak, sk=sk, role_name=role_name, account_id=account_id)
        region = (profile.get("region") or "").strip()
        if region:
            kwargs["region"] = region
        return StsCredentialProvider(**kwargs)

    def _create_oidc_delegate(self, profile, profile_name):
        from .sts_oidc_provider import StsOidcCredentialProvider

        role_trn = (profile.get("role-trn") or "").strip()
        oidc_token_file = (profile.get("oidc-token-file") or "").strip()
        policy = (profile.get("policy") or "").strip() or None

        if not role_trn:
            raise RuntimeError(
                "{}: profile '{}' mode is OIDC but role-trn is not set.".format(
                    self.PROVIDER_NAME, profile_name
                )
            )
        if not oidc_token_file:
            raise RuntimeError(
                "{}: profile '{}' mode is OIDC but oidc-token-file is not set.".format(
                    self.PROVIDER_NAME, profile_name
                )
            )

        kwargs = dict(role_trn=role_trn, oidc_token_file=oidc_token_file, policy=policy)
        region = (profile.get("region") or "").strip()
        if region:
            kwargs["region"] = region
        return StsOidcCredentialProvider(**kwargs)

    def _create_ecs_role_delegate(self, profile, profile_name):
        from .ecs_role_provider import EcsRoleCredentialProvider

        role_name = profile.get("role-name", "").strip()

        if not role_name:
            raise RuntimeError(
                "{}: profile '{}' mode is EcsRole but role-name is not set.".format(
                    self.PROVIDER_NAME, profile_name
                )
            )

        return EcsRoleCredentialProvider(role_name=role_name)

    def _create_sso_delegate(self, profile, profile_name, config):
        session_name = (profile.get("sso-session-name") or "").strip()
        if not session_name:
            raise RuntimeError(
                "{}: profile '{}' mode is sso but sso-session-name is not set.".format(
                    self.PROVIDER_NAME, profile_name
                )
            )

        sso_sessions = config.get("sso-session", {}) or {}
        session = sso_sessions.get(session_name)
        if session is None:
            raise RuntimeError(
                "{}: sso-session '{}' not found in config file.".format(
                    self.PROVIDER_NAME, session_name
                )
            )

        start_url = (session.get("start-url") or "").strip()
        if not start_url:
            raise RuntimeError(
                "{}: sso-session '{}' does not contain start-url.".format(
                    self.PROVIDER_NAME, session_name
                )
            )

        region = (session.get("region") or "").strip() or _DEFAULT_REGION

        account_id = (profile.get("account-id") or "").strip()
        if not account_id:
            raise RuntimeError(
                "{}: profile '{}' mode is sso but account-id is not set.".format(
                    self.PROVIDER_NAME, profile_name
                )
            )

        role_name = (profile.get("role-name") or "").strip()
        if not role_name:
            raise RuntimeError(
                "{}: profile '{}' mode is sso but role-name is not set.".format(
                    self.PROVIDER_NAME, profile_name
                )
            )

        config_path = self._resolved_config_path or (
                self._config_path
                or os.environ.get("VOLCENGINE_CLI_CONFIG_FILE")
                or os.path.expanduser("~/.volcengine/config.json")
        )
        cache_dir = os.path.join(os.path.dirname(config_path), "sso", "cache")

        return SsoCredentialProvider(
            profile=profile,
            start_url=start_url,
            session_name=session_name,
            region=region,
            account_id=account_id,
            role_name=role_name,
            cache_dir=cache_dir,
            persist=self._persist,
        )

    def _create_console_login_delegate(self, profile, profile_name):
        login_session = (profile.get("login-session") or "").strip()
        if not login_session:
            raise RuntimeError(
                "{}: profile '{}' mode is console-login but login-session is not set; run 've login' first.".format(
                    self.PROVIDER_NAME, profile_name
                )
            )

        config_path = self._resolved_config_path or (
                self._config_path
                or os.environ.get("VOLCENGINE_CLI_CONFIG_FILE")
                or os.path.expanduser("~/.volcengine/config.json")
        )
        cache_dir = (
                os.environ.get(_LOGIN_CACHE_DIRECTORY_ENV)
                or os.path.join(os.path.dirname(config_path), "login", "cache")
        )
        return ConsoleLoginCredentialProvider(
            login_session=login_session,
            cache_dir=cache_dir,
            persist=self._persist,
        )

    def _last_refresh_outcome(self):
        delegate = self._delegate
        if isinstance(delegate, (ConsoleLoginCredentialProvider, SsoCredentialProvider)):
            with delegate._lock:
                return delegate._last_outcome
        return _RefreshOutcome()


class PersistentCLIConfigCredentialProvider(CLIConfigCredentialProvider):
    """Same as CLIConfigCredentialProvider, but sso / console-login token
    renewals are written back to the CLI token cache per the shared token
    cache protocol (see token_cache_store.py).

    Intended for callers that reuse one credential object for a long time
    (e.g. long-running command-line tools): the first retrieval and every
    later renewal are written back, so ve and other processes reuse them.
    """

    _persist = True

    def last_persist_error(self):
        """Return why the latest renewal could not be written back, or None.

        None also when nothing was written because another process held the
        lock, the cache was deleted or already updated by another process, or
        the profile mode does not use a token cache.
        """
        return self._last_refresh_outcome().persist_error


class CLIRefreshResult(object):
    """Result of refresh_cli_credentials.

    Attributes:
      credentials: usable CredentialValue.
      refreshed: True if the OAuth refresh was called (False when the cached
        token was still valid or the mode does not use a token cache).
      persisted: True if the refreshed token was written back to the cache.
      persist_error: why writing back failed (e.g. read-only directory, disk
        full). The credentials are still usable. None when another process
        held the lock, the cache was deleted (logged out) or already updated
        by another process.
    """

    def __init__(self, credentials, refreshed=False, persisted=False, persist_error=None):
        self.credentials = credentials
        self.refreshed = refreshed
        self.persisted = persisted
        self.persist_error = persist_error


class _RefreshOutcome(object):
    """Refresh / write-back result of the latest delegate refresh."""

    def __init__(self):
        self.refreshed = False
        self.persisted = False
        self.persist_error = None


def refresh_cli_credentials(profile_name=None, config_path=None):
    """Resolve the CLI profile credentials, refreshing and writing back.

    For console-login and sso modes an expired token is refreshed with the
    cached refresh_token and written back to the token cache per the shared
    token cache protocol, so ve and other processes reuse it. Other modes do
    not use a token cache and just return the credentials.

    profile_name / config_path have the same meaning as in
    CLIConfigCredentialProvider, whose default behavior only refreshes in
    memory. Returns CLIRefreshResult; raises RuntimeError if no credentials
    can be obtained.
    """
    provider = PersistentCLIConfigCredentialProvider(
        profile_name=profile_name, config_path=config_path
    )
    credentials = provider.get_credentials()
    outcome = provider._last_refresh_outcome()
    return CLIRefreshResult(
        credentials=credentials,
        refreshed=outcome.refreshed,
        persisted=outcome.persisted,
        persist_error=outcome.persist_error,
    )


def login_token_cache_path(cache_dir, login_session):
    """Return the console-login cache path for login_session, matching ve:
    <cache_dir>/sha1(login_session).json."""
    return os.path.join(cache_dir, _login_cache_filename(login_session))


def sso_token_cache_path(cache_dir, start_url, session_name):
    """Return the SSO token cache path for (start_url, session_name), matching ve."""
    return os.path.join(cache_dir, _token_cache_filename(start_url, session_name))


def _unix_timestamp_to_epoch(ts):
    """Convert a Unix timestamp (seconds, milliseconds, microseconds, or
    nanoseconds) to seconds since epoch as a float."""
    if ts >= 1e18:
        return ts / 1e9
    elif ts >= 1e15:
        return ts / 1e6
    elif ts >= 1e12:
        return ts / 1e3
    else:
        return float(ts)


def _token_cache_filename(start_url, session_name):
    """Compute the SHA-1 cache filename, matching the Go SDK convention."""
    payload = json.dumps({"start_url": start_url, "session_name": session_name},
                         separators=(',', ':'), sort_keys=False)
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()
    return "{}.json".format(digest)


def _login_cache_filename(login_session):
    return "{}.json".format(hashlib.sha1(login_session.encode("utf-8")).hexdigest())


def _parse_rfc3339(value):
    """Parse an RFC 3339 timestamp string into a datetime.

    Uses python-dateutil (already a project dependency) for Py2/Py3
    compatibility; handles trailing 'Z' and explicit timezone offsets
    (e.g. '+08:00') uniformly.
    """
    value = value.strip()
    if not value:
        raise ValueError("expires_at is empty")
    try:
        return dateutil.parser.parse(value)
    except (ValueError, OverflowError, TypeError) as e:
        raise ValueError("cannot parse expires_at: {}: {}".format(value, e))


def _rfc3339_to_epoch(value):
    exp_dt = _parse_rfc3339(value)
    if exp_dt.tzinfo:
        utc_dt = exp_dt - exp_dt.utcoffset()
        return calendar.timegm(utc_dt.timetuple())
    return calendar.timegm(exp_dt.timetuple())


def _console_login_cache_expiration(token_cache, cache_path, provider_name):
    _raw_ia = token_cache.get("issued_at")
    issued_at = _raw_ia.strip() if isinstance(_raw_ia, six.string_types) else ""
    if not issued_at:
        raise RuntimeError(
            "{}: console-login token cache '{}' does not contain issued_at.".format(
                provider_name, cache_path
            )
        )
    expires_in = token_cache.get("expires_in", 0)
    try:
        expires_in = int(expires_in)
    except (TypeError, ValueError):
        expires_in = 0
    if expires_in <= 0:
        raise RuntimeError(
            "{}: console-login token cache '{}' does not contain valid expires_in.".format(
                provider_name, cache_path
            )
        )
    try:
        issued_at_epoch = _rfc3339_to_epoch(issued_at)
    except ValueError as e:
        raise RuntimeError(
            "{}: failed to parse console-login issued_at in '{}': {}".format(
                provider_name, cache_path, e
            )
        )
    return issued_at_epoch + expires_in


def _parse_console_login_access_token(access_token, cache_path, provider_name):
    if isinstance(access_token, dict):
        sts_creds = access_token
    elif isinstance(access_token, six.string_types):
        try:
            sts_creds = json.loads(access_token)
        except ValueError as e:
            raise RuntimeError(
                "{}: failed to parse console-login access_token in '{}': {}".format(
                    provider_name, cache_path, e
                )
            )
    else:
        raise RuntimeError(
            "{}: console-login token cache '{}' does not contain valid access_token.".format(
                provider_name, cache_path
            )
        )

    if not isinstance(sts_creds, dict):
        raise RuntimeError(
            "{}: console-login access_token in '{}' is not an object.".format(
                provider_name, cache_path
            )
        )

    _raw_ak = sts_creds.get("access_key_id")
    ak = _raw_ak.strip() if isinstance(_raw_ak, six.string_types) else ""
    _raw_sk = sts_creds.get("secret_access_key")
    sk = _raw_sk.strip() if isinstance(_raw_sk, six.string_types) else ""
    _raw_tok = sts_creds.get("session_token")
    token = _raw_tok.strip() if isinstance(_raw_tok, six.string_types) else ""
    if not ak or not sk or not token:
        raise RuntimeError(
            "{}: console-login access_token in '{}' is missing STS credential fields.".format(
                provider_name, cache_path
            )
        )

    return {
        "access_key_id": ak,
        "secret_access_key": sk,
        "session_token": token,
    }


def _read_token_cache(path):
    """Read a token cache file; returns (dict, raw) where raw maps each key to
    its verbatim JSON value text (used for write-back). Raises IOError/OSError
    on read errors and ValueError if the content is not a JSON object."""
    with io.open(path, "r", encoding="utf-8") as f:
        text = f.read()
    cache = json.loads(text)
    if not isinstance(cache, dict):
        raise ValueError("content is not a JSON object")
    return cache, _split_json_object(text)


def _console_login_access_token_json(access_token):
    """Store access_token like ve cli: verbatim if it is JSON, else as a JSON string."""
    try:
        json.loads(access_token)
        return access_token
    except ValueError:
        return json.dumps(access_token)


def _set_if_not_empty(patch, key, value):
    if isinstance(value, six.string_types) and value.strip():
        patch[key] = json.dumps(value)


class ConsoleLoginCredentialProvider(Provider):
    """Reads and refreshes STS credentials for the CLI 've login' flow.

    Contract:
      - The login cache is re-read from disk on every refresh and the
        refresh_token is never kept in memory; once the cache is deleted
        (ve logout) refreshing fails instead of reusing an old refresh_token.
      - A cached access_token that is still valid (e.g. written back by another
        process) is used directly.
      - Otherwise the cached refresh_token is exchanged at
        signin.volcengine.com/authorize/oauth/token. By default the result is
        kept in memory only; with persist=True it is also written back per the
        shared token cache protocol (token_cache_store.py). A failed write-back
        never affects the returned credentials.
    """

    PROVIDER_NAME = "ConsoleLoginCredentialProvider"

    def __init__(self, login_session, cache_dir, persist=False):
        self._login_session = login_session
        self._cache_dir = cache_dir
        self._persist = persist
        # _last_outcome records the result of the latest refresh / write-back.
        self._last_outcome = _RefreshOutcome()

        self._credentials = None
        self._expiration = None  # epoch seconds
        self._lock = threading.Lock()

    def retrieve(self):
        return self.get_credentials()

    def is_expired(self):
        if self._credentials is None:
            return True
        if self._expiration is not None:
            return time.time() >= self._expiration - 60
        return False

    def refresh(self):
        with self._lock:
            if self.is_expired():
                self._do_refresh()

    def get_credentials(self):
        self.refresh()
        return self._credentials

    def _do_refresh(self):
        self._last_outcome = _RefreshOutcome()
        cache_path = login_token_cache_path(self._cache_dir, self._login_session)
        cache, raw = self._load_cache_from_disk(cache_path)

        # Fast path: the cached access_token is still within its TTL.
        if self._try_apply_from_cache(cache, cache_path):
            return

        # Slow path: exchange the cached refresh_token.
        issued_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        payload = self._request_refresh(cache)

        _raw_access = payload.get("access_token")
        new_access = _raw_access.strip() if isinstance(_raw_access, six.string_types) else ""
        try:
            new_expires = int(payload.get("expires_in", 0))
        except (TypeError, ValueError) as e:
            raise RuntimeError(
                "{}: console-login refresh response has invalid expires_in: {}".format(
                    self.PROVIDER_NAME, e
                )
            )
        if not new_access or new_expires <= 0:
            raise RuntimeError(
                "{}: console-login refresh response missing access_token or expires_in".format(
                    self.PROVIDER_NAME
                )
            )

        refreshed = dict(cache)
        refreshed["access_token"] = new_access
        refreshed["issued_at"] = issued_at
        refreshed["expires_in"] = new_expires
        if not self._try_apply_from_cache(refreshed, cache_path):
            raise RuntimeError(
                "{}: console-login refresh succeeded but the new access_token "
                "could not be parsed into STS credentials".format(self.PROVIDER_NAME)
            )
        self._last_outcome.refreshed = True
        if not self._persist:
            return

        patch = {
            "access_token": _console_login_access_token_json(new_access),
            "issued_at": json.dumps(issued_at),
            "expires_in": json.dumps(new_expires),
        }
        # refresh_token etc. are only updated when the server returns a value
        # (aligned with ve cli).
        for key in ("refresh_token", "token_type", "id_token", "scope"):
            _set_if_not_empty(patch, key, payload.get(key))
        self._last_outcome.persisted, self._last_outcome.persist_error = _persist_refreshed_token(
            cache_path, raw, _CONSOLE_LOGIN_BASELINE_KEYS, patch, self.PROVIDER_NAME
        )

    def _load_cache_from_disk(self, cache_path):
        try:
            return _read_token_cache(cache_path)
        except (IOError, OSError) as e:
            if e.errno == errno.ENOENT:
                raise RuntimeError(
                    "{}: console-login token cache file '{}' does not exist; "
                    "please run 've login' to re-authenticate.".format(
                        self.PROVIDER_NAME, cache_path
                    )
                )
            raise RuntimeError(
                "{}: failed to read console-login token cache '{}': {}; "
                "please run 've login' to re-authenticate.".format(
                    self.PROVIDER_NAME, cache_path, e
                )
            )
        except ValueError as e:
            raise RuntimeError(
                "{}: failed to parse console-login token cache '{}': {}; "
                "please run 've login' to re-authenticate.".format(
                    self.PROVIDER_NAME, cache_path, e
                )
            )

    def _try_apply_from_cache(self, cache, cache_path):
        """Try to apply cache.access_token as live STS without calling OAuth.

        Returns True iff the cache contains a non-expired access_token that
        parses into STS credentials. Returns False on any expiry/parse miss
        so the caller can fall through to OAuth refresh."""
        try:
            exp_epoch = _console_login_cache_expiration(
                cache, cache_path, self.PROVIDER_NAME
            )
        except RuntimeError:
            return False
        if time.time() >= exp_epoch - 60:
            return False
        try:
            sts_creds = _parse_console_login_access_token(
                cache.get("access_token"), cache_path, self.PROVIDER_NAME
            )
        except RuntimeError:
            return False
        self._credentials = CredentialValue(
            ak=sts_creds["access_key_id"],
            sk=sts_creds["secret_access_key"],
            session_token=sts_creds["session_token"],
            provider_name=self.PROVIDER_NAME,
        )
        self._expiration = exp_epoch
        return True

    def _request_refresh(self, cache):
        """Call the OAuth refresh_token grant and return the response dict.

        HTTP 400 invalid_grant means the refresh_token is no longer usable and
        the user must run 've login' again."""
        _raw_rt = cache.get("refresh_token")
        refresh_token = _raw_rt.strip() if isinstance(_raw_rt, six.string_types) else ""
        if not refresh_token:
            raise RuntimeError(
                "{}: console-login cache has expired and lacks refresh_token; please run 've login' first.".format(
                    self.PROVIDER_NAME
                )
            )
        _raw_cid = cache.get("client_id")
        client_id = _raw_cid.strip() if isinstance(_raw_cid, six.string_types) else ""
        if not client_id:
            raise RuntimeError(
                "{}: console-login cache lacks client_id; please run 've login' to regenerate.".format(
                    self.PROVIDER_NAME
                )
            )
        _raw_ep = cache.get("endpoint_url")
        endpoint = (_raw_ep.strip() if isinstance(_raw_ep, six.string_types) else "") or _DEFAULT_CONSOLE_LOGIN_ENDPOINT
        _raw_scope = cache.get("scope")
        scope = _raw_scope.strip() if isinstance(_raw_scope, six.string_types) else ""
        url = "{}{}".format(endpoint.rstrip("/"), _CONSOLE_LOGIN_TOKEN_PATH)
        body = {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": refresh_token,
        }
        if scope:
            body["scope"] = scope
        try:
            from urllib.parse import urlencode
        except ImportError:
            from urllib import urlencode
        encoded = urlencode(body)
        encoded_bytes = encoded.encode("utf-8")
        # Py3: urllib.request + urllib.error; Py2: urllib2 exposes everything.
        try:
            import urllib.request as _urlreq
            import urllib.error as _urlerr
        except ImportError:
            import urllib2 as _urlreq  # noqa: F401
            _urlerr = _urlreq
        # Providing data= implies POST on both Py2 and Py3 without needing
        # the method= kwarg (which urllib2.Request does not accept).
        req = _urlreq.Request(
            url, encoded_bytes,
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            resp = _urlreq.urlopen(req, timeout=_HTTP_TIMEOUT)
            try:
                resp_bytes = resp.read()
            finally:
                resp.close()
        except _urlerr.HTTPError as e:
            err_body = e.read().decode("utf-8", "replace") if hasattr(e, "read") else ""
            err_code = ""
            try:
                err_code = (json.loads(err_body or "{}").get("error") or "")
            except ValueError:
                pass
            if e.code == 400 and err_code == "invalid_grant":
                raise RuntimeError(
                    "{}: console-login refresh token has been rejected by signin service "
                    "(invalid_grant); please run 've login' to re-authenticate. "
                    "underlying error: {}".format(self.PROVIDER_NAME, err_body)
                )
            raise RuntimeError(
                "{}: console-login refresh failed with HTTP {}: {}".format(
                    self.PROVIDER_NAME, e.code, err_body
                )
            )
        except Exception as e:
            raise RuntimeError(
                "{}: console-login refresh request failed: {}".format(self.PROVIDER_NAME, e)
            )

        try:
            payload = json.loads(resp_bytes)
        except ValueError as e:
            raise RuntimeError(
                "{}: console-login refresh response not JSON: {}".format(self.PROVIDER_NAME, e)
            )

        if not isinstance(payload, dict):
            raise RuntimeError(
                "{}: console-login refresh response is not a JSON object.".format(
                    self.PROVIDER_NAME
                )
            )

        return payload


class SsoCredentialProvider(Provider):
    """Obtains temporary credentials via the Volcengine SSO flow.

    Contract:
      - The SSO token cache is re-read from disk on every refresh, so tokens
        refreshed by ve or other processes are reused; once the cache is
        deleted (ve sso logout) refreshing fails instead of reusing an old
        refresh_token.
      - If the cached access_token is still valid it is used directly;
        otherwise it is refreshed with the cached refresh_token. With
        persist=True the new token is written back per the shared token cache
        protocol (token_cache_store.py) before Portal GetRoleCredentials is
        called. Role STS credentials are kept in memory only.
    """

    PROVIDER_NAME = "SsoCredentialProvider"

    def __init__(self, profile, start_url, session_name, region,
                 account_id, role_name, cache_dir, persist=False):
        self._profile = profile
        self._start_url = start_url
        self._session_name = session_name
        self._region = region
        self._account_id = account_id
        self._role_name = role_name
        self._cache_dir = cache_dir
        self._persist = persist
        # _last_outcome records the result of the latest refresh / write-back.
        self._last_outcome = _RefreshOutcome()

        self._credentials = None
        self._expiration = None  # epoch seconds
        self._lock = threading.Lock()

    def retrieve(self):
        return self.get_credentials()

    def is_expired(self):
        if self._credentials is None:
            return True
        if self._expiration is not None:
            return time.time() >= self._expiration - 60
        return False

    def refresh(self):
        with self._lock:
            if self.is_expired():
                self._do_refresh()

    def get_credentials(self):
        self.refresh()
        return self._credentials

    def _do_refresh(self):
        self._last_outcome = _RefreshOutcome()
        # Fast path: if profile has cached STS credentials that are still valid
        cred = self._try_cached_sts_credentials()
        if cred is not None:
            self._credentials = cred
            return

        token_path = sso_token_cache_path(
            self._cache_dir, self._start_url, self._session_name
        )

        # Always reload the token cache from disk; a deleted cache (after
        # 've sso logout') is an error and no in-memory refresh_token is reused.
        try:
            token_cache, raw = _read_token_cache(token_path)
        except (IOError, OSError) as e:
            if e.errno == errno.ENOENT:
                raise RuntimeError(
                    "{}: SSO token cache file not found at '{}'; "
                    "please run 've sso login' to re-authenticate.".format(
                        self.PROVIDER_NAME, token_path
                    )
                )
            raise RuntimeError(
                "{}: failed to read SSO token cache '{}': {}; "
                "please run 've sso login' to re-authenticate.".format(
                    self.PROVIDER_NAME, token_path, e
                )
            )
        except ValueError as e:
            raise RuntimeError(
                "{}: failed to parse SSO token cache '{}': {}; "
                "please run 've sso login' to re-authenticate.".format(
                    self.PROVIDER_NAME, token_path, e
                )
            )

        _raw_at = token_cache.get("access_token")
        access_token = _raw_at.strip() if isinstance(_raw_at, six.string_types) else ""
        if not access_token:
            raise RuntimeError(
                "{}: SSO token cache '{}' does not contain access_token; "
                "please run 've sso login' to re-authenticate.".format(
                    self.PROVIDER_NAME, token_path
                )
            )

        # Check if access token is expired (60 second expiry buffer)
        _raw_ea = token_cache.get("expires_at")
        expires_at = _raw_ea.strip() if isinstance(_raw_ea, six.string_types) else ""
        token_expired = False
        if expires_at:
            try:
                exp_epoch = _rfc3339_to_epoch(expires_at)
                token_expired = time.time() >= exp_epoch - 60
            except ValueError as e:
                raise RuntimeError(
                    "{}: failed to parse expires_at in '{}': {}; "
                    "please run 've sso login' to re-authenticate.".format(
                        self.PROVIDER_NAME, token_path, e
                    )
                )

        if token_expired:
            access_token, patch = self._refresh_access_token(token_cache, token_path)
            self._last_outcome.refreshed = True
            if self._persist:
                self._last_outcome.persisted, self._last_outcome.persist_error = _persist_refreshed_token(
                    token_path, raw, _SSO_BASELINE_KEYS, patch, self.PROVIDER_NAME
                )

        # Get role credentials from portal
        self._fetch_role_credentials(access_token)

    def _try_cached_sts_credentials(self):
        """Return CredentialValue from profile's cached STS creds if still valid."""
        sts_expiration = self._profile.get("sts-expiration", 0)
        if not sts_expiration or sts_expiration <= 0:
            return None

        exp_epoch = _unix_timestamp_to_epoch(sts_expiration)
        if time.time() >= exp_epoch:
            return None

        ak = (self._profile.get("access-key") or "").strip()
        sk = (self._profile.get("secret-key") or "").strip()
        if not ak or not sk:
            return None

        session_token = (self._profile.get("session-token") or "").strip() or None

        self._expiration = exp_epoch
        return CredentialValue(
            ak=ak,
            sk=sk,
            session_token=session_token,
            provider_name=self.PROVIDER_NAME,
        )

    def _refresh_access_token(self, token_cache, token_path):
        """Refresh the SSO access token using the OAuth token endpoint.

        Returns (new_access_token, patch) where patch maps the refreshed cache
        fields to raw JSON values for an optional write-back.
        """
        from volcenginesdkcore.endpoint.validation import validate_region
        validate_region(self._region)
        _raw_sso_rt = token_cache.get("refresh_token")
        refresh_token = _raw_sso_rt.strip() if isinstance(_raw_sso_rt, six.string_types) else ""
        if not refresh_token:
            raise RuntimeError(
                "{}: SSO token cache '{}' does not contain refresh_token; "
                "please run 've sso login' to re-authenticate.".format(
                    self.PROVIDER_NAME, token_path
                )
            )

        # Check if refresh token itself is expired
        client_secret_expires_at = token_cache.get("client_secret_expires_at", 0)
        if client_secret_expires_at and client_secret_expires_at > 0:
            exp_epoch = _unix_timestamp_to_epoch(client_secret_expires_at)
            if time.time() >= exp_epoch:
                raise RuntimeError(
                    "{}: refresh token in '{}' has expired; "
                    "please run 've sso login' to re-authenticate.".format(
                        self.PROVIDER_NAME, token_path
                    )
                )

        _raw_cid = token_cache.get("client_id")
        client_id = _raw_cid.strip() if isinstance(_raw_cid, six.string_types) else ""
        _raw_cs = token_cache.get("client_secret")
        client_secret = _raw_cs.strip() if isinstance(_raw_cs, six.string_types) else ""
        if not client_id or not client_secret:
            raise RuntimeError(
                "{}: SSO token cache '{}' does not contain client_id/client_secret; "
                "please run 've sso login' to re-authenticate.".format(
                    self.PROVIDER_NAME, token_path
                )
            )

        oauth_url = "{}/token".format(
            _OAUTH_BASE_URL_TEMPLATE.format(self._region)
        )

        # Late imports to avoid circular deps (auth.providers is imported
        # indirectly by volcenginesdkcore/__init__.py).
        from volcenginesdkcore import ApiClient, Configuration
        # Pass a dict body; RESTClient auto-serializes with Content-Type:
        # application/json (see volcenginesdkcore/rest.py). Do NOT json.dumps
        # here or it will be double-encoded.
        try:
            resp_body = ApiClient(Configuration())._do_http_request(
                oauth_url,
                method="POST",
                data={
                    "grant_type": "refresh_token",
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh_token,
                },
                headers={"Content-Type": "application/json"},
                timeout=_HTTP_TIMEOUT,
                max_retries=_HTTP_MAX_RETRIES,
                retry_interval=_HTTP_RETRY_INTERVAL,
                request_name="OAuth token refresh",
                # OAuth refresh_token grants may rotate the refresh token on use;
                # replaying a successful-but-response-lost POST would invalidate
                # the local refresh_token. Fail fast on 5xx instead.
                retry_on_5xx=False,
                provider_name=self.PROVIDER_NAME,
            )
        except RuntimeError as e:
            raise RuntimeError(
                "{}: SSO OAuth token refresh failed; "
                "please run 've sso login' to re-authenticate. "
                "underlying error: {}".format(self.PROVIDER_NAME, e)
            )

        try:
            resp_data = json.loads(resp_body)
        except ValueError as e:
            raise RuntimeError(
                "{}: failed to parse OAuth token response: {}; "
                "please run 've sso login' to re-authenticate.".format(
                    self.PROVIDER_NAME, e
                )
            )

        if not isinstance(resp_data, dict):
            raise RuntimeError(
                "{}: OAuth token response is not a JSON object; "
                "please run 've sso login' to re-authenticate.".format(
                    self.PROVIDER_NAME
                )
            )

        _raw_access_token = resp_data.get("access_token")
        new_access_token = _raw_access_token.strip() if isinstance(_raw_access_token, six.string_types) else ""
        if not new_access_token:
            raise RuntimeError(
                "{}: OAuth token response did not contain access_token; "
                "please run 've sso login' to re-authenticate.".format(
                    self.PROVIDER_NAME
                )
            )

        try:
            expires_in = int(resp_data.get("expires_in", 0))
        except (TypeError, ValueError) as e:
            raise RuntimeError(
                "{}: OAuth token response has invalid expires_in: {}; "
                "please run 've sso login' to re-authenticate.".format(
                    self.PROVIDER_NAME, e
                )
            )
        if expires_in <= 0:
            raise RuntimeError(
                "{}: OAuth token response did not contain valid expires_in; "
                "please run 've sso login' to re-authenticate.".format(
                    self.PROVIDER_NAME
                )
            )

        # The cache is only patched when written back; refresh_token is kept
        # unless the server returns a new one.
        patch = {
            "access_token": json.dumps(new_access_token),
            "expires_at": json.dumps(time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + expires_in)
            )),
        }
        _set_if_not_empty(patch, "refresh_token", resp_data.get("refresh_token"))
        return new_access_token, patch

    def _fetch_role_credentials(self, access_token):
        """Exchange an SSO access token for temporary role credentials."""
        from volcenginesdkcore.endpoint.validation import validate_region
        validate_region(self._region)
        try:
            from urllib.parse import urlencode
        except ImportError:
            from urllib import urlencode

        portal_url = "{}/federation/credentials?{}".format(
            _PORTAL_BASE_URL_TEMPLATE.format(self._region),
            urlencode({"account_id": self._account_id, "role_name": self._role_name}),
        )

        # Late imports to avoid circular deps (auth.providers is imported
        # indirectly by volcenginesdkcore/__init__.py).
        from volcenginesdkcore import ApiClient, Configuration
        resp_body = ApiClient(Configuration())._do_http_request(
            portal_url,
            method="GET",
            headers={
                "Accept": "application/json",
                _PORTAL_ACCESS_TOKEN_HEADER: access_token,
            },
            timeout=_HTTP_TIMEOUT,
            max_retries=_HTTP_MAX_RETRIES,
            retry_interval=_HTTP_RETRY_INTERVAL,
            request_name="Portal GetRoleCredentials",
            provider_name=self.PROVIDER_NAME,
        )

        try:
            resp_data = json.loads(resp_body)
        except ValueError as e:
            raise RuntimeError(
                "{}: failed to parse Portal response: {}".format(
                    self.PROVIDER_NAME, e
                )
            )

        result = resp_data.get("Result") or resp_data.get("result") or {}
        role_creds = result.get("RoleCredentials") or result.get("roleCredentials") or {}

        _raw_ak = role_creds.get("AccessKeyId")
        ak = _raw_ak.strip() if isinstance(_raw_ak, six.string_types) else ""
        _raw_sk = role_creds.get("SecretAccessKey")
        sk = _raw_sk.strip() if isinstance(_raw_sk, six.string_types) else ""
        _raw_tok = role_creds.get("sessionToken") or role_creds.get("SessionToken")
        token = _raw_tok.strip() if isinstance(_raw_tok, six.string_types) else ""

        if not ak or not sk:
            # Check ResponseMetadata for error
            meta = resp_data.get("ResponseMetadata", {})
            err = meta.get("Error", {})
            if err:
                raise RuntimeError(
                    "{}: Portal API error: {} - {}".format(
                        self.PROVIDER_NAME,
                        err.get("Code", ""),
                        err.get("Message", ""),
                    )
                )
            raise RuntimeError(
                "{}: Portal response missing AccessKeyId/SecretAccessKey.".format(
                    self.PROVIDER_NAME
                )
            )

        expiration = role_creds.get("Expiration", 0)
        if expiration and expiration > 0:
            self._expiration = _unix_timestamp_to_epoch(expiration)
        else:
            self._expiration = None

        self._credentials = CredentialValue(
            ak=ak,
            sk=sk,
            session_token=token or None,
            provider_name=self.PROVIDER_NAME,
        )
