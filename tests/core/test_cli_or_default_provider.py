# coding: utf-8
"""Tests for CLIOrDefaultCredentialProvider profile selection (mirrors the
ve CLI selectInvocationProfile / defaultProfileNameWithSource logic)."""
import json
import os
import shutil
import tempfile
import unittest

from volcenginesdkcore.auth.providers import (
    CLIConfigCredentialProvider,
    CLIOrDefaultCredentialProvider,
    DefaultCredentialProvider,
)

_ENV_PREFIXES = ("VOLCENGINE_", "VOLCSTACK_")


def _ak_profile(ak):
    return {"mode": "AK", "access-key": ak, "secret-key": ak + "-sk"}


class CLIOrDefaultCredentialProviderTest(unittest.TestCase):

    def setUp(self):
        self._saved_env = dict(os.environ)
        for key in list(os.environ):
            if key.startswith(_ENV_PREFIXES):
                del os.environ[key]
        # Keep the default chain away from IMDS.
        os.environ["VOLCENGINE_ECS_METADATA_DISABLED"] = "true"
        self.dir = tempfile.mkdtemp()
        self.config_path = os.path.join(self.dir, "config.json")
        os.environ["VOLCENGINE_CLI_CONFIG_FILE"] = self.config_path

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._saved_env)
        shutil.rmtree(self.dir, ignore_errors=True)

    def _write_config(self, profiles, current=None):
        config = {"profiles": profiles}
        if current is not None:
            config["current"] = current
        with open(self.config_path, "w") as f:
            json.dump(config, f)

    def _assert_profile(self, provider, name, source, ak):
        self.assertEqual(provider.profile_name, name)
        self.assertEqual(provider.source, source)
        self.assertFalse(provider.uses_default_chain)
        self.assertIsInstance(provider._delegate, CLIConfigCredentialProvider)
        creds = provider.get_credentials()
        self.assertEqual(creds.ak, ak)
        self.assertEqual(creds.provider_name, "CLIConfigCredentialProvider")
        self.assertEqual(provider.retrieve().ak, ak)
        self.assertFalse(provider.is_expired())

    def _assert_default_chain(self, provider):
        self.assertIsNone(provider.profile_name)
        self.assertEqual(provider.source, "default-chain")
        self.assertTrue(provider.uses_default_chain)
        self.assertIsInstance(provider._delegate, DefaultCredentialProvider)

    def test_explicit_profile_found(self):
        self._write_config({"a": _ak_profile("AK_A"), "b": _ak_profile("AK_B")}, current="a")
        os.environ["VOLCENGINE_PROFILE"] = "a"
        provider = CLIOrDefaultCredentialProvider(profile_name="  b  ")
        self._assert_profile(provider, "b", "explicit", "AK_B")

    def test_explicit_profile_not_found(self):
        self._write_config({"a": _ak_profile("AK_A")}, current="a")
        with self.assertRaises(RuntimeError) as ctx:
            CLIOrDefaultCredentialProvider(profile_name="missing")
        self.assertIn("profile 'missing' not found in config file.", str(ctx.exception))

    def test_explicit_profile_without_config_file(self):
        with self.assertRaises(RuntimeError) as ctx:
            CLIOrDefaultCredentialProvider(profile_name="a")
        self.assertIn("profile 'a' not found in config file.", str(ctx.exception))

    def test_blank_explicit_profile_is_ignored(self):
        self._write_config({"a": _ak_profile("AK_A")}, current="a")
        provider = CLIOrDefaultCredentialProvider(profile_name="   ")
        self._assert_profile(provider, "a", "current", "AK_A")

    def test_current_before_env(self):
        self._write_config({"a": _ak_profile("AK_A"), "b": _ak_profile("AK_B")}, current="a")
        os.environ["VOLCENGINE_PROFILE"] = "b"
        os.environ["VOLCSTACK_PROFILE"] = "b"
        self._assert_profile(CLIOrDefaultCredentialProvider(), "a", "current", "AK_A")

    def test_env_volcengine_profile_before_volcstack(self):
        self._write_config({"a": _ak_profile("AK_A"), "b": _ak_profile("AK_B")})
        os.environ["VOLCENGINE_PROFILE"] = "a"
        os.environ["VOLCSTACK_PROFILE"] = "b"
        self._assert_profile(CLIOrDefaultCredentialProvider(), "a", "env:VOLCENGINE_PROFILE", "AK_A")

    def test_env_volcstack_profile(self):
        self._write_config({"b": _ak_profile("AK_B")})
        os.environ["VOLCSTACK_PROFILE"] = "b"
        self._assert_profile(CLIOrDefaultCredentialProvider(), "b", "env:VOLCSTACK_PROFILE", "AK_B")

    def test_current_missing_falls_back_to_default_chain(self):
        # current names a missing profile: no error, no fallback to env profile.
        self._write_config({"b": _ak_profile("AK_B")}, current="gone")
        os.environ["VOLCENGINE_PROFILE"] = "b"
        os.environ["VOLCENGINE_ACCESS_KEY"] = "ENV_AK"
        os.environ["VOLCENGINE_SECRET_KEY"] = "ENV_SK"
        provider = CLIOrDefaultCredentialProvider()
        self._assert_default_chain(provider)
        creds = provider.get_credentials()
        self.assertEqual(creds.ak, "ENV_AK")
        self.assertEqual(creds.provider_name, "EnvironmentVariableCredentialProvider")

    def test_env_profile_missing_falls_back_to_default_chain(self):
        self._write_config({"a": _ak_profile("AK_A")})
        os.environ["VOLCENGINE_PROFILE"] = "gone"
        self._assert_default_chain(CLIOrDefaultCredentialProvider())

    def test_env_ak_sk_do_not_override_selected_profile(self):
        self._write_config({"a": _ak_profile("AK_A")}, current="a")
        os.environ["VOLCENGINE_ACCESS_KEY"] = "ENV_AK"
        os.environ["VOLCENGINE_SECRET_KEY"] = "ENV_SK"
        self._assert_profile(CLIOrDefaultCredentialProvider(), "a", "current", "AK_A")

    def test_selected_profile_passed_explicitly_to_delegate(self):
        # CLIConfigCredentialProvider alone would prefer VOLCENGINE_PROFILE
        # over "current"; the selected name must be passed explicitly.
        self._write_config({"a": _ak_profile("AK_A"), "b": _ak_profile("AK_B")}, current="a")
        os.environ["VOLCENGINE_PROFILE"] = "b"
        self._assert_profile(CLIOrDefaultCredentialProvider(), "a", "current", "AK_A")

    def test_disable_default_credentials(self):
        self._write_config({"a": _ak_profile("AK_A")})
        os.environ["VOLCENGINE_DISABLE_DEFAULT_CREDENTIALS"] = "true"
        with self.assertRaises(RuntimeError) as ctx:
            CLIOrDefaultCredentialProvider()
        self.assertIn("VOLCENGINE_DISABLE_DEFAULT_CREDENTIALS=true", str(ctx.exception))

    def test_disable_default_credentials_requires_exact_true(self):
        os.environ["VOLCENGINE_DISABLE_DEFAULT_CREDENTIALS"] = "TRUE"
        self._assert_default_chain(CLIOrDefaultCredentialProvider())

    def test_disable_default_credentials_ignored_when_profile_selected(self):
        self._write_config({"a": _ak_profile("AK_A")}, current="a")
        os.environ["VOLCENGINE_DISABLE_DEFAULT_CREDENTIALS"] = "true"
        self._assert_profile(CLIOrDefaultCredentialProvider(), "a", "current", "AK_A")

    def test_no_config_file_uses_default_chain(self):
        os.environ["VOLCENGINE_PROFILE"] = "a"
        os.environ["VOLCENGINE_ACCESS_KEY"] = "ENV_AK"
        os.environ["VOLCENGINE_SECRET_KEY"] = "ENV_SK"
        provider = CLIOrDefaultCredentialProvider()
        self._assert_default_chain(provider)
        self.assertEqual(provider.get_credentials().ak, "ENV_AK")
        self.assertFalse(os.path.exists(self.config_path))

    def test_malformed_config_uses_default_chain(self):
        with open(self.config_path, "w") as f:
            f.write("{not json")
        self._assert_default_chain(CLIOrDefaultCredentialProvider())
        with self.assertRaises(RuntimeError):
            CLIOrDefaultCredentialProvider(profile_name="a")

    def test_explicit_config_path_overrides_env(self):
        other = os.path.join(self.dir, "other.json")
        with open(other, "w") as f:
            json.dump({"current": "x", "profiles": {"x": _ak_profile("AK_X")}}, f)
        self._write_config({"a": _ak_profile("AK_A")}, current="a")
        provider = CLIOrDefaultCredentialProvider(config_path=other)
        self._assert_profile(provider, "x", "current", "AK_X")

    def test_selection_is_eager_and_writes_no_files(self):
        self._write_config({"a": _ak_profile("AK_A")}, current="a")
        before = sorted(os.listdir(self.dir))
        provider = CLIOrDefaultCredentialProvider()
        # Changing the config afterwards does not change the selected profile.
        self._write_config({"a": _ak_profile("AK_A"), "b": _ak_profile("AK_B")}, current="b")
        self.assertEqual(provider.profile_name, "a")
        provider.get_credentials()
        self.assertEqual(sorted(os.listdir(self.dir)), before)

    def test_read_only_attributes(self):
        provider = CLIOrDefaultCredentialProvider()
        for attr in ("profile_name", "source", "uses_default_chain"):
            with self.assertRaises(AttributeError):
                setattr(provider, attr, "x")


if __name__ == "__main__":
    unittest.main()
