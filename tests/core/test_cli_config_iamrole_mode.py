# coding: utf-8
"""CLI 配置 profile 的 AssumeRole 模式：规范名 iamrole，兼容旧名 ramrolearn。

只使用占位凭证；STS AssumeRole 调用被替换，真实网络访问被屏蔽。
"""
import json
import os
import shutil
import socket
import tempfile
import unittest

from volcenginesdkcore.auth.providers.cli_config_provider import CLIConfigCredentialProvider
from volcenginesdkcore.auth.providers.provider import CredentialValue
from volcenginesdkcore.auth.providers.sts_provider import StsCredentialProvider

ASSUME_ROLE_MODES = ['iamrole', 'ramrolearn']
# 现有实现先 strip() 再 lower()，两种写法都走同一套归一化。
VARIANT_MODES = ['IamRole', 'IAMROLE', ' IAMROLE ', ' iamrole\t', 'RamRoleArn', 'RAMROLEARN', ' ramrolearn\n']
# iamroletrn 从未发布，不作为别名接受。
UNKNOWN_MODES = ['iamroletrn', 'IamRoleTrn', 'iam-role', 'iam_role', 'iamrolex', 'ramrole', 'rolearn', 'assumerole']
REQUIRED_FIELDS = ['access-key', 'secret-key', 'role-name', 'account-id']
DEFAULT_REGION = 'cn-beijing'


class CLIConfigIamRoleModeTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix='cli-config-iamrole-')
        self.addCleanup(shutil.rmtree, self.tmpdir, True)
        self.config_path = os.path.join(self.tmpdir, 'config.json')

        self.network_attempts = []

        def blocked(*args, **kwargs):
            self.network_attempts.append(True)
            raise AssertionError('测试禁止真实网络访问')

        self.replace(socket.socket, 'connect', blocked)
        self.replace(socket, 'create_connection', blocked)
        self.replace(socket, 'getaddrinfo', blocked)

        self.assume_role_calls = []

        def fake_assume_role(provider):
            self.assume_role_calls.append(provider)
            provider.credentials = CredentialValue(
                'placeholder-sts-ak', 'placeholder-sts-sk', 'placeholder-sts-token', 'StsCredentialProvider')
            provider.expired_time = None

        self.replace(StsCredentialProvider, '_assume_role', fake_assume_role)

    def tearDown(self):
        self.assertEqual([], self.network_attempts)

    def replace(self, owner, name, value):
        existed = name in vars(owner)
        original = vars(owner).get(name)
        setattr(owner, name, value)
        if existed:
            self.addCleanup(setattr, owner, name, original)
        else:
            self.addCleanup(delattr, owner, name)

    def provider(self, mode, region='cn-shanghai', drop=None):
        profile = {
            'mode': mode,
            'access-key': 'placeholder-ak',
            'secret-key': 'placeholder-sk',
            'role-name': 'placeholder-role',
            'account-id': '2100000000',
        }
        if region is not None:
            profile['region'] = region
        if drop is not None:
            del profile[drop]
        with open(self.config_path, 'w') as f:
            json.dump({'current': 'other', 'profiles': {'test': profile}}, f)
        return CLIConfigCredentialProvider(profile_name='test', config_path=self.config_path)

    def assert_assume_role(self, mode):
        provider = self.provider(mode)
        credential = provider.get_credentials()

        delegate = provider._delegate
        self.assertIsInstance(delegate, StsCredentialProvider)
        self.assertIsNone(provider._static_cred)
        self.assertEqual('placeholder-ak', delegate.ak)
        self.assertEqual('placeholder-sk', delegate.sk)
        self.assertEqual('placeholder-role', delegate.role_name)
        self.assertEqual('2100000000', delegate.account_id)
        self.assertEqual('cn-shanghai', delegate.region)

        self.assertEqual('placeholder-sts-ak', credential.ak)
        self.assertEqual('placeholder-sts-sk', credential.sk)
        self.assertEqual('placeholder-sts-token', credential.session_token)
        self.assertEqual([delegate], self.assume_role_calls)

        # 凭证未过期时复用委托，不会再次 AssumeRole。
        self.assertIs(credential, provider.get_credentials())
        self.assertEqual(1, len(self.assume_role_calls))
        del self.assume_role_calls[:]

    def missing_field_error(self, mode, field):
        provider = self.provider(mode, drop=field)
        with self.assertRaises(RuntimeError) as caught:
            provider.get_credentials()
        return str(caught.exception)

    def test_iamrole_mode_delegates_to_sts(self):
        self.assert_assume_role('iamrole')

    def test_ramrolearn_mode_is_still_supported(self):
        self.assert_assume_role('ramrolearn')

    def test_case_and_whitespace_variants(self):
        for mode in VARIANT_MODES:
            self.assert_assume_role(mode)

    def test_default_region_when_profile_has_none(self):
        for mode in ASSUME_ROLE_MODES:
            provider = self.provider(mode, region=None)
            provider.get_credentials()
            self.assertEqual(DEFAULT_REGION, provider._delegate.region)

    def test_missing_required_field_reports_iamrole(self):
        expected = {
            'access-key': "CLIConfigCredentialProvider: profile 'test' mode is iamrole but access-key/secret-key is not set.",
            'secret-key': "CLIConfigCredentialProvider: profile 'test' mode is iamrole but access-key/secret-key is not set.",
            'role-name': "CLIConfigCredentialProvider: profile 'test' mode is iamrole but role-name is not set.",
            'account-id': "CLIConfigCredentialProvider: profile 'test' mode is iamrole but account-id is not set.",
        }
        for field in REQUIRED_FIELDS:
            for mode in ASSUME_ROLE_MODES + VARIANT_MODES:
                # 各种写法报完全相同、只提到 iamrole 的错误。
                self.assertEqual(expected[field], self.missing_field_error(mode, field))
        self.assertEqual([], self.assume_role_calls)

    def test_blank_required_field_reports_iamrole(self):
        for mode in ASSUME_ROLE_MODES:
            provider = self.provider(mode)
            with open(self.config_path) as f:
                config = json.load(f)
            config['profiles']['test']['role-name'] = '   '
            with open(self.config_path, 'w') as f:
                json.dump(config, f)
            with self.assertRaises(RuntimeError) as caught:
                provider.get_credentials()
            self.assertEqual(
                "CLIConfigCredentialProvider: profile 'test' mode is iamrole but role-name is not set.",
                str(caught.exception))
        self.assertEqual([], self.assume_role_calls)

    def test_unknown_mode_is_unsupported(self):
        for mode in UNKNOWN_MODES:
            provider = self.provider(mode)
            with self.assertRaises(RuntimeError) as caught:
                provider.get_credentials()
            self.assertEqual(
                'CLIConfigCredentialProvider: unsupported mode: ' + mode.lower().strip(),
                str(caught.exception))
            self.assertIsNone(provider._delegate)
        self.assertEqual([], self.assume_role_calls)


if __name__ == '__main__':
    unittest.main()
