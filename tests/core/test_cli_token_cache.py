# coding: utf-8
"""Tests for the shared CLI token cache protocol (sso / console-login).

A local HTTP server stands in for the signin OAuth, SSO OAuth and SSO Portal
endpoints; every test uses its own temporary config directory.
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

try:
    from http.server import BaseHTTPRequestHandler, HTTPServer
except ImportError:  # Python 2
    from BaseHTTPServer import BaseHTTPRequestHandler, HTTPServer

from volcenginesdkcore.auth.providers import cli_config_provider as ccp
from volcenginesdkcore.auth.providers import token_cache_store as store
from volcenginesdkcore.auth.providers.cli_config_provider import (
    CLIConfigCredentialProvider,
    PersistentCLIConfigCredentialProvider,
    login_token_cache_path,
    refresh_cli_credentials,
    remove_token_cache_file,
    save_token_cache_file,
    sso_token_cache_path,
)

SESSION = "trn:iam::1:user/unittest"
START_URL = "https://example.volcengine.com/start"
SSO_SESSION = "my-sso"
REGION = "cn-unittest"


class _Server(object):
    """Mock OAuth / Portal server that counts calls."""

    def __init__(self):
        self.login_calls = 0
        self.sso_calls = 0
        self.portal_calls = 0
        self.login_extra = {}
        self.before_login_response = None
        self.before_sso_response = None
        self.portal_tokens = []
        self.portal_cache_tokens = []
        self.sso_cache_path = None
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _reply(self, obj):
                body = json.dumps(obj).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                if self.path == "/authorize/oauth/token":
                    owner.login_calls += 1
                    if owner.before_login_response:
                        owner.before_login_response()
                    at = json.dumps({
                        "access_key_id": "AK_NEW_%d" % owner.login_calls,
                        "secret_access_key": "SK_NEW",
                        "session_token": "TOKEN_NEW",
                    })
                    resp = {"access_token": at, "expires_in": 900, "token_type": "Bearer"}
                    resp.update(owner.login_extra)
                    self._reply(resp)
                elif self.path == "/oauth/%s/token" % REGION:
                    owner.sso_calls += 1
                    if owner.before_sso_response:
                        owner.before_sso_response()
                    self._reply({"access_token": "SSO_AT_%d" % owner.sso_calls, "expires_in": 900})
                else:
                    self.send_error(404)

            def do_GET(self):
                if self.path.startswith("/portal/%s/federation/credentials" % REGION):
                    owner.portal_calls += 1
                    owner.portal_tokens.append(self.headers.get(ccp._PORTAL_ACCESS_TOKEN_HEADER))
                    try:
                        with open(owner.sso_cache_path) as f:
                            owner.portal_cache_tokens.append(json.load(f).get("access_token"))
                    except IOError:  # logged out meanwhile
                        owner.portal_cache_tokens.append(None)
                    self._reply({"Result": {"RoleCredentials": {
                        "AccessKeyId": "AK_ROLE",
                        "SecretAccessKey": "SK_ROLE",
                        "SessionToken": "TOKEN_ROLE",
                        # Already within the 60s buffer so every retrieval
                        # goes through the token cache again.
                        "Expiration": int(time.time()) + 30,
                    }}})
                else:
                    self.send_error(404)

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever)
        self.thread.daemon = True
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()



class _BeforeRenameHook(object):
    """Runs ``action`` once, at the first os.fsync call.

    The write-back fsyncs its temp file after re-reading the cache under the
    lock and before the rename, so this places a concurrent login / logout
    (which never wait for the lock) inside that window deterministically.
    The same race is reachable without hooks (see the multi-process test).
    """

    def __init__(self, test, action):
        self.action = action
        self.fired = False
        self._fsync = os.fsync
        os.fsync = self._hook
        test.addCleanup(setattr, os, "fsync", self._fsync)

    def _hook(self, fd):
        if not self.fired:
            self.fired = True
            self.action()
        return self._fsync(fd)


_MULTI_PROCESS_WORKER = """
import json, sys
from volcenginesdkcore.auth.providers.cli_config_provider import refresh_cli_credentials
r = refresh_cli_credentials(profile_name=sys.argv[2], config_path=sys.argv[1])
print(json.dumps({"ak": r.credentials.ak, "persisted": r.persisted,
                  "error": None if r.persist_error is None else str(r.persist_error)}))
"""


class _Base(unittest.TestCase):
    def setUp(self):
        self._saved_env = dict(os.environ)
        for key in list(os.environ):
            if key.lower() in ("http_proxy", "https_proxy", "all_proxy") or key in (
                    "VOLCENGINE_CLI_CONFIG_FILE", "VOLCENGINE_PROFILE",
                    ccp._LOGIN_CACHE_DIRECTORY_ENV):
                del os.environ[key]
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"
        self.dir = tempfile.mkdtemp()
        self.server = _Server()
        self.config_path = os.path.join(self.dir, "config.json")
        self.login_cache_dir = os.path.join(self.dir, "login", "cache")
        self.sso_cache_dir = os.path.join(self.dir, "sso", "cache")
        os.makedirs(self.login_cache_dir)
        os.makedirs(self.sso_cache_dir)
        self.login_path = login_token_cache_path(self.login_cache_dir, SESSION)
        self.sso_path = sso_token_cache_path(self.sso_cache_dir, START_URL, SSO_SESSION)
        self.server.sso_cache_path = self.sso_path
        with open(self.config_path, "w") as f:
            json.dump({
                "current": "login",
                "profiles": {
                    "login": {"mode": "console-login", "login-session": SESSION},
                    "sso": {"mode": "sso", "sso-session-name": SSO_SESSION,
                            "account-id": "2100000001", "role-name": "Admin"},
                    "ak": {"mode": "AK", "access-key": "AK_STATIC", "secret-key": "SK_STATIC"},
                },
                "sso-session": {SSO_SESSION: {"start-url": START_URL, "region": REGION}},
            }, f)
        self._saved_templates = (ccp._OAUTH_BASE_URL_TEMPLATE, ccp._PORTAL_BASE_URL_TEMPLATE)
        ccp._OAUTH_BASE_URL_TEMPLATE = self.server.url + "/oauth/{}"
        ccp._PORTAL_BASE_URL_TEMPLATE = self.server.url + "/portal/{}"

    def tearDown(self):
        ccp._OAUTH_BASE_URL_TEMPLATE, ccp._PORTAL_BASE_URL_TEMPLATE = self._saved_templates
        self.server.close()
        os.chmod(self.login_cache_dir, 0o700)
        shutil.rmtree(self.dir, ignore_errors=True)
        os.environ.clear()
        os.environ.update(self._saved_env)

    def write_expired_login_cache(self):
        text = """{
  "login_session": %s,
  "access_token": {"access_key_id": "AK_OLD", "secret_access_key": "SK_OLD", "session_token": "TOKEN_OLD"},
  "refresh_token": "RT0",
  "id_token": "IDT",
  "client_id": "client",
  "scope": "scope",
  "endpoint_url": %s,
  "issued_at": %s,
  "expires_in": 900,
  "token_type": "Bearer",
  "x_unknown": {"n": 12345678901234567890, "f": 1.10000000000000000001}
}""" % (json.dumps(SESSION), json.dumps(self.server.url),
        json.dumps(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))))
        with open(self.login_path, "w") as f:
            f.write(text)
        return text

    def write_expired_sso_cache(self):
        text = json.dumps({
            "start_url": START_URL,
            "session_name": SSO_SESSION,
            "client_id": "cid",
            "client_secret": "csecret",
            "access_token": "SSO_AT_OLD",
            "refresh_token": "SSO_RT0",
            "expires_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600)),
            "x_unknown": 12345678901234567890,
        }, indent=2)
        with open(self.sso_path, "w") as f:
            f.write(text)
        return text

    def read(self, path):
        with open(path) as f:
            return f.read()

    def read_bytes(self, path):
        with open(path, "rb") as f:
            return f.read()

    def assert_only_cache_file(self, path):
        self.assertEqual(sorted(os.listdir(os.path.dirname(path))),
                         [os.path.basename(path)] if os.path.exists(path) else [])

    def lock_path(self, path):
        return path + ".lock"


class ConsoleLoginTokenCacheTest(_Base):
    def test_default_provider_refreshes_in_memory_only(self):
        original = self.write_expired_login_cache()
        for i in range(3):
            cred = CLIConfigCredentialProvider(config_path=self.config_path).get_credentials()
            self.assertEqual(cred.ak, "AK_NEW_%d" % (i + 1))
        self.assertEqual(self.server.login_calls, 3)
        self.assertEqual(self.read(self.login_path), original)
        self.assertEqual(sorted(os.listdir(self.login_cache_dir)), [os.path.basename(self.login_path)])

    def test_default_provider_reuses_token_written_by_other_process(self):
        self.write_expired_login_cache()
        refresh_cli_credentials(config_path=self.config_path)
        cred = CLIConfigCredentialProvider(config_path=self.config_path).get_credentials()
        self.assertEqual(cred.ak, "AK_NEW_1")
        self.assertEqual(self.server.login_calls, 1)

    def test_refresh_persists_and_is_reused(self):
        self.write_expired_login_cache()
        result = refresh_cli_credentials(config_path=self.config_path)
        self.assertEqual(result.credentials.ak, "AK_NEW_1")
        self.assertTrue(result.refreshed)
        self.assertTrue(result.persisted)
        self.assertIsNone(result.persist_error)

        again = refresh_cli_credentials(config_path=self.config_path)
        self.assertEqual(again.credentials.ak, "AK_NEW_1")
        self.assertFalse(again.refreshed)
        self.assertFalse(again.persisted)
        self.assertEqual(self.server.login_calls, 1)

        text = self.read(self.login_path)
        obj = json.loads(text)
        self.assertEqual(obj["id_token"], "IDT")
        self.assertEqual(obj["refresh_token"], "RT0")
        self.assertEqual(obj["scope"], "scope")
        self.assertEqual(obj["access_token"]["access_key_id"], "AK_NEW_1")  # written as JSON
        self.assertEqual(obj["expires_in"], 900)
        # Unknown fields are kept verbatim (no float / big-int round trip).
        self.assertEqual(
            store._split_json_object(text)["x_unknown"],
            '{"n": 12345678901234567890, "f": 1.10000000000000000001}',
        )
        self.assertFalse(os.path.exists(self.lock_path(self.login_path)))
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(self.login_path).st_mode), 0o600)
        self.assertEqual(sorted(os.listdir(self.login_cache_dir)), [os.path.basename(self.login_path)])

    def test_returned_refresh_token_and_id_token_are_written(self):
        self.write_expired_login_cache()
        self.server.login_extra = {"refresh_token": "RT1", "id_token": "IDT1"}
        self.assertTrue(refresh_cli_credentials(config_path=self.config_path).persisted)
        obj = json.loads(self.read(self.login_path))
        self.assertEqual(obj["refresh_token"], "RT1")
        self.assertEqual(obj["id_token"], "IDT1")

    def test_logout_during_refresh_does_not_resurrect_cache(self):
        self.write_expired_login_cache()
        self.server.before_login_response = lambda: remove_token_cache_file(self.login_path)
        provider = PersistentCLIConfigCredentialProvider(config_path=self.config_path)
        self.assertEqual(provider.get_credentials().ak, "AK_NEW_1")
        self.assertFalse(os.path.exists(self.login_path))
        self.assertIsNone(provider.last_persist_error())
        # Renewal must not bypass the logout with the old refresh_token.
        provider._delegate._expiration = time.time() - 3600
        with self.assertRaises(RuntimeError) as ctx:
            provider.get_credentials()
        self.assertIn("ve login", str(ctx.exception))
        self.assertEqual(self.server.login_calls, 1)

    def test_default_provider_errors_after_logout(self):
        self.write_expired_login_cache()
        provider = CLIConfigCredentialProvider(config_path=self.config_path)
        provider.get_credentials()
        remove_token_cache_file(self.login_path)
        provider._delegate._expiration = time.time() - 3600
        with self.assertRaises(RuntimeError) as ctx:
            provider.get_credentials()
        self.assertIn("does not exist", str(ctx.exception))
        self.assertEqual(self.server.login_calls, 1)

    def test_concurrent_update_is_not_overwritten(self):
        self.write_expired_login_cache()
        newer = {
            "login_session": SESSION,
            "access_token": {"access_key_id": "AK_OTHER", "secret_access_key": "S", "session_token": "T"},
            "refresh_token": "RT_OTHER",
            "client_id": "client",
            "endpoint_url": self.server.url,
            "issued_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "expires_in": 900,
        }
        self.server.before_login_response = lambda: save_token_cache_file(self.login_path, newer)
        result = refresh_cli_credentials(config_path=self.config_path)
        self.assertEqual(result.credentials.ak, "AK_NEW_1")
        self.assertFalse(result.persisted)
        self.assertIsNone(result.persist_error)
        self.assertEqual(json.loads(self.read(self.login_path)), newer)

    def test_reformatted_cache_is_still_written_back(self):
        original = self.write_expired_login_cache()
        # Same JSON content, different whitespace: not a concurrent update.
        compact = json.dumps(json.loads(original), separators=(",", ":"))

        def rewrite():
            with open(self.login_path, "w") as f:
                f.write(compact)
        self.server.before_login_response = rewrite
        self.assertTrue(refresh_cli_credentials(config_path=self.config_path).persisted)

    def test_fresh_lock_skips_write_back_and_is_kept(self):
        original = self.write_expired_login_cache()
        lock = self.lock_path(self.login_path)
        with open(lock, "w") as f:
            f.write('{"token":"other"}')
        result = refresh_cli_credentials(config_path=self.config_path)
        self.assertEqual(result.credentials.ak, "AK_NEW_1")
        self.assertFalse(result.persisted)
        self.assertIsNone(result.persist_error)
        self.assertEqual(self.read(self.login_path), original)
        self.assertEqual(self.read(lock), '{"token":"other"}')

    def test_stale_lock_is_removed(self):
        self.write_expired_login_cache()
        lock = self.lock_path(self.login_path)
        with open(lock, "w") as f:
            f.write('{"token":"dead"}')
        old = time.time() - 30
        os.utime(lock, (old, old))
        result = refresh_cli_credentials(config_path=self.config_path)
        self.assertTrue(result.persisted)
        self.assertFalse(os.path.exists(lock))
        self.assertEqual(json.loads(self.read(self.login_path))["access_token"]["access_key_id"], "AK_NEW_1")

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "directory permissions are not enforced")
    def test_unwritable_directory_reports_persist_error(self):
        original = self.write_expired_login_cache()
        os.chmod(self.login_cache_dir, 0o500)
        provider = PersistentCLIConfigCredentialProvider(config_path=self.config_path)
        self.assertEqual(provider.get_credentials().ak, "AK_NEW_1")
        self.assertIsNotNone(provider.last_persist_error())
        self.assertIn("could not be saved", str(provider.last_persist_error()))
        result = refresh_cli_credentials(config_path=self.config_path)
        self.assertEqual(result.credentials.ak, "AK_NEW_2")
        self.assertFalse(result.persisted)
        self.assertIsNotNone(result.persist_error)
        os.chmod(self.login_cache_dir, 0o700)
        self.assertEqual(self.read(self.login_path), original)

    def test_refresh_never_writes_config_json(self):
        before = self.read_bytes(self.config_path)
        self.write_expired_login_cache()
        self.assertTrue(refresh_cli_credentials(config_path=self.config_path).persisted)
        CLIConfigCredentialProvider(config_path=self.config_path).get_credentials()
        self.assertEqual(self.read_bytes(self.config_path), before)
        self.assertEqual(sorted(os.listdir(self.dir)), ["config.json", "login", "sso"])

    def test_logout_after_reread_is_not_resurrected(self):
        self.write_expired_login_cache()
        _BeforeRenameHook(self, lambda: remove_token_cache_file(self.login_path))
        result = refresh_cli_credentials(config_path=self.config_path)
        self.assertEqual(result.credentials.ak, "AK_NEW_1")
        self.assertFalse(result.persisted)
        self.assertIsNone(result.persist_error)
        self.assertFalse(os.path.exists(self.login_path))
        self.assert_only_cache_file(self.login_path)  # no temp / lock left

    def test_login_after_reread_is_not_overwritten(self):
        self.write_expired_login_cache()
        relogin = {"login_session": SESSION, "refresh_token": "RT_RELOGIN", "x": 1}
        _BeforeRenameHook(self, lambda: save_token_cache_file(self.login_path, relogin))
        result = refresh_cli_credentials(config_path=self.config_path)
        self.assertEqual(result.credentials.ak, "AK_NEW_1")
        self.assertFalse(result.persisted)
        self.assertIsNone(result.persist_error)
        self.assertEqual(json.loads(self.read(self.login_path)), relogin)
        self.assert_only_cache_file(self.login_path)

    def test_lock_taken_over_after_reread_skips_write_back(self):
        original = self.write_expired_login_cache()
        lock = self.lock_path(self.login_path)

        def take_over():
            os.remove(lock)
            with open(lock, "w") as f:
                f.write('{"token":"other"}')
        _BeforeRenameHook(self, take_over)
        result = refresh_cli_credentials(config_path=self.config_path)
        self.assertFalse(result.persisted)
        self.assertIsNone(result.persist_error)
        self.assertEqual(self.read(self.login_path), original)
        self.assertEqual(self.read(lock), '{"token":"other"}')  # not ours, kept

    def test_multi_process_refresh_keeps_cache_consistent(self):
        original = self.write_expired_login_cache()
        config_before = self.read_bytes(self.config_path)
        env = dict(os.environ)
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        env["PYTHONPATH"] = root + os.pathsep + env.get("PYTHONPATH", "")
        procs = [subprocess.Popen([sys.executable, "-c", _MULTI_PROCESS_WORKER, self.config_path, "login"],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
                 for _ in range(6)]
        stop = []
        bad_reads = []

        def reader():
            while not stop:
                try:
                    json.loads(self.read(self.login_path))
                except ValueError as e:
                    bad_reads.append(e)
        t = threading.Thread(target=reader)
        t.start()
        try:
            outputs = [p.communicate() for p in procs]
        finally:
            stop.append(True)
            t.join()
        for p, (out, err) in zip(procs, outputs):
            self.assertEqual(p.returncode, 0, err)
            res = json.loads(out.decode("utf-8").strip().splitlines()[-1])
            self.assertTrue(res["ak"].startswith("AK_NEW_"))
            self.assertIsNone(res["error"])
        self.assertEqual(bad_reads, [])
        self.assertGreaterEqual(sum(json.loads(o[0].decode("utf-8").strip().splitlines()[-1])["persisted"]
                                    for o in outputs), 1)
        text = self.read(self.login_path)
        self.assertTrue(json.loads(text)["access_token"]["access_key_id"].startswith("AK_NEW_"))
        self.assertEqual(store._split_json_object(text)["x_unknown"],
                         store._split_json_object(original)["x_unknown"])
        self.assert_only_cache_file(self.login_path)
        self.assertEqual(self.read_bytes(self.config_path), config_before)

    def test_non_token_cache_mode_is_returned_directly(self):
        result = refresh_cli_credentials(profile_name="ak", config_path=self.config_path)
        self.assertEqual(result.credentials.ak, "AK_STATIC")
        self.assertFalse(result.refreshed)
        self.assertFalse(result.persisted)
        self.assertIsNone(result.persist_error)


class SaveRemoveTokenCacheTest(_Base):
    def test_save_removes_lock_and_writes_atomically(self):
        lock = self.lock_path(self.login_path)
        with open(lock, "w") as f:
            f.write('{"token":"other"}')
        save_token_cache_file(self.login_path, '{"a": 1}')
        self.assertFalse(os.path.exists(lock))
        self.assertEqual(json.loads(self.read(self.login_path)), {"a": 1})
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(self.login_path).st_mode), 0o600)
        with self.assertRaises(ValueError):
            save_token_cache_file(self.login_path, "[1]")

    def test_save_creates_directory(self):
        path = os.path.join(self.dir, "new", "cache", "x.json")
        save_token_cache_file(path, {"a": 1})
        self.assertEqual(json.loads(self.read(path)), {"a": 1})
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode), 0o700)

    def test_remove_removes_lock_and_cache(self):
        self.write_expired_login_cache()
        lock = self.lock_path(self.login_path)
        with open(lock, "w") as f:
            f.write('{"token":"other"}')
        remove_token_cache_file(self.login_path)
        self.assertFalse(os.path.exists(lock))
        self.assertFalse(os.path.exists(self.login_path))
        remove_token_cache_file(self.login_path)  # missing is fine


class SsoTokenCacheTest(_Base):
    def test_default_provider_refreshes_in_memory_only(self):
        original = self.write_expired_sso_cache()
        for _ in range(2):
            cred = CLIConfigCredentialProvider(profile_name="sso", config_path=self.config_path).get_credentials()
            self.assertEqual(cred.ak, "AK_ROLE")
        self.assertEqual(self.server.sso_calls, 2)
        self.assertEqual(self.read(self.sso_path), original)
        self.assertFalse(os.path.exists(self.lock_path(self.sso_path)))

    def test_write_back_happens_before_portal_and_is_reused(self):
        self.write_expired_sso_cache()
        result = refresh_cli_credentials(profile_name="sso", config_path=self.config_path)
        self.assertEqual(result.credentials.ak, "AK_ROLE")
        self.assertTrue(result.refreshed)
        self.assertTrue(result.persisted)
        # Portal was called with the new token, which was already on disk.
        self.assertEqual(self.server.portal_tokens, ["SSO_AT_1"])
        self.assertEqual(self.server.portal_cache_tokens, ["SSO_AT_1"])

        provider = CLIConfigCredentialProvider(profile_name="sso", config_path=self.config_path)
        self.assertEqual(provider.get_credentials().ak, "AK_ROLE")
        self.assertEqual(self.server.sso_calls, 1)
        self.assertEqual(self.server.portal_calls, 2)

        text = self.read(self.sso_path)
        obj = json.loads(text)
        self.assertEqual(obj["refresh_token"], "SSO_RT0")
        self.assertEqual(store._split_json_object(text)["x_unknown"], "12345678901234567890")
        self.assertFalse(os.path.exists(self.lock_path(self.sso_path)))

    def test_refresh_never_writes_config_json(self):
        before = self.read_bytes(self.config_path)
        self.write_expired_sso_cache()
        self.assertTrue(refresh_cli_credentials(profile_name="sso", config_path=self.config_path).persisted)
        self.assertEqual(self.read_bytes(self.config_path), before)

    def test_fresh_lock_skips_write_back_and_is_kept(self):
        original = self.write_expired_sso_cache()
        lock = self.lock_path(self.sso_path)
        with open(lock, "w") as f:
            f.write('{"token":"other"}')
        result = refresh_cli_credentials(profile_name="sso", config_path=self.config_path)
        self.assertEqual(result.credentials.ak, "AK_ROLE")
        self.assertTrue(result.refreshed)
        self.assertFalse(result.persisted)
        self.assertIsNone(result.persist_error)
        self.assertEqual(self.read(self.sso_path), original)
        self.assertEqual(self.read(lock), '{"token":"other"}')

    def test_stale_lock_is_removed(self):
        self.write_expired_sso_cache()
        lock = self.lock_path(self.sso_path)
        with open(lock, "w") as f:
            f.write('{"token":"dead"}')
        old = time.time() - 30
        os.utime(lock, (old, old))
        result = refresh_cli_credentials(profile_name="sso", config_path=self.config_path)
        self.assertTrue(result.persisted)
        self.assertFalse(os.path.exists(lock))
        self.assertEqual(json.loads(self.read(self.sso_path))["access_token"], "SSO_AT_1")

    def test_concurrent_update_is_not_overwritten(self):
        self.write_expired_sso_cache()
        newer = json.loads(self.read(self.sso_path))
        newer["access_token"] = "SSO_AT_OTHER"
        newer["refresh_token"] = "SSO_RT_OTHER"

        def other_process_writes():
            with open(self.sso_path, "w") as f:
                json.dump(newer, f)
        self.server.before_sso_response = other_process_writes
        result = refresh_cli_credentials(profile_name="sso", config_path=self.config_path)
        self.assertEqual(result.credentials.ak, "AK_ROLE")
        self.assertTrue(result.refreshed)
        self.assertFalse(result.persisted)
        self.assertIsNone(result.persist_error)
        self.assertEqual(json.loads(self.read(self.sso_path)), newer)

    def test_logout_after_reread_is_not_resurrected(self):
        self.write_expired_sso_cache()
        _BeforeRenameHook(self, lambda: remove_token_cache_file(self.sso_path))
        result = refresh_cli_credentials(profile_name="sso", config_path=self.config_path)
        self.assertEqual(result.credentials.ak, "AK_ROLE")
        self.assertFalse(result.persisted)
        self.assertIsNone(result.persist_error)
        self.assertFalse(os.path.exists(self.sso_path))
        self.assert_only_cache_file(self.sso_path)

    def test_logout_is_not_bypassed(self):
        self.write_expired_sso_cache()
        provider = CLIConfigCredentialProvider(profile_name="sso", config_path=self.config_path)
        provider.get_credentials()
        remove_token_cache_file(self.sso_path)
        with self.assertRaises(RuntimeError) as ctx:
            provider.get_credentials()  # role STS is within its 60s buffer
        self.assertIn("ve sso login", str(ctx.exception))


class JsonObjectSplitTest(unittest.TestCase):
    def test_split_and_format_round_trip(self):
        text = '{ "a" : 1 , "b": {"c": [1, 2.50, "x\\"y"]}, "d": null, "e": "\\u4e2d" }'
        raw = store._split_json_object(text)
        self.assertEqual(list(raw.keys()), ["a", "b", "d", "e"])
        self.assertEqual(raw["b"], '{"c": [1, 2.50, "x\\"y"]}')
        self.assertEqual(json.loads(store._format_json_object(raw)), json.loads(text))
        self.assertEqual(store._split_json_object("{}"), {})
        for bad in ("[]", '{"a": 1} x', '{"a" 1}', '{"a": 1,}', ""):
            self.assertRaises(ValueError, store._split_json_object, bad)

    def test_json_value_equal(self):
        self.assertTrue(store._json_value_equal('{"a": 1, "b": 2}', '{"b":2,"a":1}'))
        self.assertFalse(store._json_value_equal('"x"', '"y"'))
        self.assertFalse(store._json_value_equal('"x"', None))
        self.assertTrue(store._json_value_equal(None, None))


if __name__ == "__main__":
    unittest.main()
