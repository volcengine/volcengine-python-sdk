# coding=utf-8
import json
import os

from .provider import Provider

_CONFIG_FILE_ENV = "VOLCENGINE_CLI_CONFIG_FILE"
_DEFAULT_CONFIG_PATH = "~/.volcengine/config.json"
# Profile env vars in the order the CLI checks them (after "current").
_PROFILE_ENVS = ("VOLCENGINE_PROFILE", "VOLCSTACK_PROFILE")
_DISABLE_DEFAULT_CREDENTIALS_ENV = "VOLCENGINE_DISABLE_DEFAULT_CREDENTIALS"

SOURCE_EXPLICIT = "explicit"
SOURCE_CURRENT = "current"
SOURCE_DEFAULT_CHAIN = "default-chain"


class CLIOrDefaultCredentialProvider(Provider):
    """Selects credentials the same way the ve CLI does for a command.

    Selection (done once, in the constructor):

    1. ``profile_name`` given (stripped, non-empty): the profile must exist in
       the CLI config file, otherwise RuntimeError
       ``profile '<name>' not found in config file.``; source ``explicit``.
    2. Otherwise the profile name is the config ``current`` field, else
       ``VOLCENGINE_PROFILE``, else ``VOLCSTACK_PROFILE``. If that profile
       exists it is used (source ``current`` / ``env:<VAR>``); if it does not
       exist the default credential chain is used (not an error).
    3. A selected profile is served by ``CLIConfigCredentialProvider`` with
       the profile name passed explicitly, so environment AK/SK never
       override it.
    4. Without a profile: if ``VOLCENGINE_DISABLE_DEFAULT_CREDENTIALS=true``
       RuntimeError, otherwise ``DefaultCredentialProvider``.

    Config path: ``config_path`` > ``VOLCENGINE_CLI_CONFIG_FILE`` >
    ``~/.volcengine/config.json``. A missing, unreadable or malformed config
    file counts as "no config" (the CLI behaves the same); an explicit
    ``profile_name`` then raises because the profile cannot be found.

    Tokens are refreshed in memory only; this provider writes no file.
    """

    PROVIDER_NAME = "CLIOrDefaultCredentialProvider"

    def __init__(self, profile_name=None, config_path=None):
        config_path = (
                config_path
                or os.environ.get(_CONFIG_FILE_ENV)
                or os.path.expanduser(_DEFAULT_CONFIG_PATH)
        )
        self._config_path = config_path
        profiles, current = _load_cli_config(config_path)

        explicit = (profile_name or "").strip()
        if explicit:
            if profiles.get(explicit) is None:
                raise RuntimeError(
                    "{}: profile '{}' not found in config file.".format(
                        self.PROVIDER_NAME, explicit
                    )
                )
            name, source = explicit, SOURCE_EXPLICIT
        else:
            name, source = _default_profile_name_with_source(current)
            if name and profiles.get(name) is None:
                name, source = None, SOURCE_DEFAULT_CHAIN

        if name:
            from .cli_config_provider import CLIConfigCredentialProvider
            self._delegate = CLIConfigCredentialProvider(
                profile_name=name, config_path=config_path
            )
        else:
            if os.environ.get(_DISABLE_DEFAULT_CREDENTIALS_ENV) == "true":
                raise RuntimeError(
                    "{}: no profile configured and default credential chain is "
                    "disabled ({}=true)".format(
                        self.PROVIDER_NAME, _DISABLE_DEFAULT_CREDENTIALS_ENV
                    )
                )
            from .default_provider import DefaultCredentialProvider
            self._delegate = DefaultCredentialProvider()
        self._profile_name = name or None
        self._source = source

    @property
    def profile_name(self):
        """Selected CLI profile name, or None when the default chain is used."""
        return self._profile_name

    @property
    def source(self):
        """Why the credentials were chosen: explicit, current,
        env:VOLCENGINE_PROFILE, env:VOLCSTACK_PROFILE or default-chain."""
        return self._source

    @property
    def uses_default_chain(self):
        return self._profile_name is None

    def retrieve(self):
        return self._delegate.retrieve()

    def is_expired(self):
        return self._delegate.is_expired()

    def refresh(self):
        return self._delegate.refresh()

    def get_credentials(self):
        return self._delegate.get_credentials()


def _default_profile_name_with_source(current):
    if current:
        return current, SOURCE_CURRENT
    for env in _PROFILE_ENVS:
        value = os.environ.get(env)
        if value:
            return value, "env:" + env
    return None, SOURCE_DEFAULT_CHAIN


def _load_cli_config(config_path):
    """Return (profiles, current); ({}, None) when there is no usable config."""
    if not os.path.isfile(config_path):
        return {}, None
    try:
        with open(config_path, "r") as f:
            config = json.load(f)
    except (IOError, OSError, ValueError):
        return {}, None
    if not isinstance(config, dict):
        return {}, None
    profiles = config.get("profiles")
    current = config.get("current")
    if profiles is None:
        profiles = {}
    if not isinstance(profiles, dict):
        return {}, None
    if current is not None and not isinstance(current, _string_types):
        return {}, None
    return profiles, current or None


try:
    _string_types = (str, unicode)  # noqa: F821 (Python 2)
except NameError:
    _string_types = (str,)
