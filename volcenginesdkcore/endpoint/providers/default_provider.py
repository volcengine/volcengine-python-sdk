# coding=utf-8
import os
import warnings

from volcenginesdkcore.endpoint.endpoint_provider import EndpointProvider, ResolvedEndpoint
from volcenginesdkcore.endpoint.validation import validate_service_and_region
from volcenginesdkcore.observability.debugger import sdk_core_logger

open_prefix = 'open'
endpoint_suffix = '.volcengineapi.com'
dualstack_endpoint_suffix = '.volcengine-api.com'
fallback_endpoint = open_prefix + endpoint_suffix
region_code_cn_beijing_auto_driving = "cn-beijing-autodriving"
region_code_cn_shanghai_auto_driving = "cn-shanghai-autodriving"
region_code_cn_beijing_selfdrive = "cn-beijing-selfdrive"
region_code_ap_southeast2 = "ap-southeast-2"
region_code_ap_southeast3 = "ap-southeast-3"


class ServiceEndpointInfo:
    def __init__(self, service, is_global, global_endpoint,
                 region_endpoint_map, fallback_endpoint=fallback_endpoint):
        self.service = service
        self.is_global = is_global
        self.global_endpoint = global_endpoint
        self.region_endpoint_map = region_endpoint_map
        self.fallback_endpoint = fallback_endpoint

    @property
    def __standardize_domain_service_code(self):
        return self.service.lower().replace('_', '-')

    def get_endpoint_for(self, region, suffix=endpoint_suffix):
        validate_service_and_region(self.service, region)
        sdk_core_logger.debug_endpoint(
            "get_endpoint_for start: service=%s, region=%s, suffix=%s",
            self.service, region, suffix
        )
        if self.is_global:
            if self.global_endpoint:
                sdk_core_logger.debug_endpoint(
                    "use global endpoint: service=%s, endpoint=%s",
                    self.service, self.global_endpoint
                )
                return self.global_endpoint

            endpoint = self.__standardize_domain_service_code + suffix
            sdk_core_logger.debug_endpoint(
                "build global endpoint from service code: %s", endpoint
            )
            return endpoint
        if region in self.region_endpoint_map:
            endpoint = self.region_endpoint_map[region]
            sdk_core_logger.debug_endpoint(
                "use region endpoint from map: service=%s, region=%s, endpoint=%s",
                self.service, region, endpoint
            )
            return endpoint

        endpoint = self.__standardize_domain_service_code + '.' + region + suffix
        sdk_core_logger.debug_endpoint(
            "build region endpoint by default rule: %s", endpoint
        )
        return endpoint


default_endpoint = {
    'ecs': ServiceEndpointInfo(
        service='ecs',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'billing': ServiceEndpointInfo(
        service='billing',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'advdefence': ServiceEndpointInfo(
        service='advdefence',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'alb': ServiceEndpointInfo(
        service='alb',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'auto_scaling': ServiceEndpointInfo(
        service='auto_scaling',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'bio': ServiceEndpointInfo(
        service='bio',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'vedbm': ServiceEndpointInfo(
        service='vedbm',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'pca': ServiceEndpointInfo(
        service='pca',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'cloud_trail': ServiceEndpointInfo(
        service='cloud_trail',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'nta': ServiceEndpointInfo(
        service='nta',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'kms': ServiceEndpointInfo(
        service='kms',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'tis': ServiceEndpointInfo(
        service='tis',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'vei_api': ServiceEndpointInfo(
        service='vei_api',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'rocketmq': ServiceEndpointInfo(
        service='rocketmq',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'emr': ServiceEndpointInfo(
        service='emr',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'iam': ServiceEndpointInfo(
        service='iam',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'volc_observe': ServiceEndpointInfo(
        service='volc_observe',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'vmp': ServiceEndpointInfo(
        service='vmp',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'cen': ServiceEndpointInfo(
        service='cen',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'escloud': ServiceEndpointInfo(
        service='escloud',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'ml_platform': ServiceEndpointInfo(
        service='ml_platform',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'vepfs': ServiceEndpointInfo(
        service='vepfs',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'redis': ServiceEndpointInfo(
        service='redis',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'filenas': ServiceEndpointInfo(
        service='filenas',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'vefaas': ServiceEndpointInfo(
        service='vefaas',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'vpn': ServiceEndpointInfo(
        service='vpn',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'vod': ServiceEndpointInfo(
        service='vod',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'fw_center': ServiceEndpointInfo(
        service='fw_center',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'privatelink': ServiceEndpointInfo(
        service='privatelink',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'rds_mssql': ServiceEndpointInfo(
        service='rds_mssql',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'waf': ServiceEndpointInfo(
        service='waf',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'mongodb': ServiceEndpointInfo(
        service='mongodb',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'smc': ServiceEndpointInfo(
        service='smc',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'rds_mysql': ServiceEndpointInfo(
        service='rds_mysql',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'seccenter': ServiceEndpointInfo(
        service='seccenter',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'mcdn': ServiceEndpointInfo(
        service='mcdn',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'dataleap': ServiceEndpointInfo(
        service='dataleap',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'edx': ServiceEndpointInfo(
        service='edx',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'natgateway': ServiceEndpointInfo(
        service='natgateway',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'rabbitmq': ServiceEndpointInfo(
        service='rabbitmq',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'httpdns': ServiceEndpointInfo(
        service='httpdns',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'translate': ServiceEndpointInfo(
        service='translate',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'cr': ServiceEndpointInfo(
        service='cr',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'spark': ServiceEndpointInfo(
        service='spark',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'cdn': ServiceEndpointInfo(
        service='cdn',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'clb': ServiceEndpointInfo(
        service='clb',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'cv': ServiceEndpointInfo(
        service='cv',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'tag': ServiceEndpointInfo(
        service='tag',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'vke': ServiceEndpointInfo(
        service='vke',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'mcs': ServiceEndpointInfo(
        service='mcs',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'flink': ServiceEndpointInfo(
        service='flink',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'kafka': ServiceEndpointInfo(
        service='kafka',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'rds_postgresql': ServiceEndpointInfo(
        service='rds_postgresql',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'sts': ServiceEndpointInfo(
        service='sts',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'ark': ServiceEndpointInfo(
        service='ark',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'transitrouter': ServiceEndpointInfo(
        service='transitrouter',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'cloud_detect': ServiceEndpointInfo(
        service='cloud_detect',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'vpc': ServiceEndpointInfo(
        service='vpc',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'certificate_service': ServiceEndpointInfo(
        service='certificate_service',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'dms': ServiceEndpointInfo(
        service='dms',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'dns': ServiceEndpointInfo(
        service='dns',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'directconnect': ServiceEndpointInfo(
        service='directconnect',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'storage_ebs': ServiceEndpointInfo(
        service='storage_ebs',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'quota': ServiceEndpointInfo(
        service='quota',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'fasttrack': ServiceEndpointInfo(
        service='fasttrack',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'acep': ServiceEndpointInfo(
        service='acep',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'private_zone': ServiceEndpointInfo(
        service='private_zone',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'sqs': ServiceEndpointInfo(
        service='sqs',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'resourcecenter': ServiceEndpointInfo(
        service='resourcecenter',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'cfs': ServiceEndpointInfo(
        service='cfs',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'cloudidentity': ServiceEndpointInfo(
        service='cloudidentity',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'livesaas': ServiceEndpointInfo(
        service='livesaas',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'insight': ServiceEndpointInfo(
        service='insight',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'aidap': ServiceEndpointInfo(
        service='aidap',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'gtm': ServiceEndpointInfo(
        service='gtm',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'cloudmonitor': ServiceEndpointInfo(
        service='cloudmonitor',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),

    'cbr': ServiceEndpointInfo(
        service='cbr',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),

    'arkclaw': ServiceEndpointInfo(
        service='arkclaw',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),

    'i18n_openapi': ServiceEndpointInfo(
        service='i18n_openapi',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'config': ServiceEndpointInfo(
        service='config',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'organization': ServiceEndpointInfo(
        service='organization',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'milvus': ServiceEndpointInfo(
        service='milvus',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'dramart': ServiceEndpointInfo(
        service='dramart',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'partner': ServiceEndpointInfo(
        service='partner',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'na': ServiceEndpointInfo(
        service='na',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'clawsentry': ServiceEndpointInfo(
        service='clawsentry',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'ga': ServiceEndpointInfo(
        service='ga',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'cpaas': ServiceEndpointInfo(
        service='cpaas',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'efs': ServiceEndpointInfo(
        service='efs',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'veenedge': ServiceEndpointInfo(
        service='veenedge',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'cloudcontrol': ServiceEndpointInfo(
        service='cloudcontrol',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'vikingdb': ServiceEndpointInfo(
        service='vikingdb',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'apig': ServiceEndpointInfo(
        service='apig',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'volcsms': ServiceEndpointInfo(
        service='volcsms',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'id': ServiceEndpointInfo(
        service='id',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'tidb': ServiceEndpointInfo(
        service='tidb',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'origin_defence': ServiceEndpointInfo(
        service='origin_defence',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'inframanager': ServiceEndpointInfo(
        service='inframanager',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'dbw': ServiceEndpointInfo(
        service='dbw',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'speech_saas_prod': ServiceEndpointInfo(
        service='speech_saas_prod',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'mse': ServiceEndpointInfo(
        service='mse',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'bytehouse': ServiceEndpointInfo(
        service='bytehouse',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'live': ServiceEndpointInfo(
        service='live',
        is_global=True,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'sandbox': ServiceEndpointInfo(
        service='sandbox',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'audio_drama': ServiceEndpointInfo(
        service='audio_drama',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'cp': ServiceEndpointInfo(
        service='cp',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
    'agentkit': ServiceEndpointInfo(
        service='agentkit',
        is_global=False,
        global_endpoint='',
        region_endpoint_map={},
    ),
}

bootstrap_region = {
    region_code_cn_beijing_auto_driving: {},
    region_code_ap_southeast2: {},
    region_code_ap_southeast3: {},
    region_code_cn_shanghai_auto_driving: {},
    region_code_cn_beijing_selfdrive: {},
}


class DefaultEndpointProvider(EndpointProvider):

    def __init__(self, custom_endpoints=None):
        self.custom_endpoints = custom_endpoints or {}

    def get_default_endpoint(self, service, region, suffix=endpoint_suffix):
        validate_service_and_region(service, region)
        sdk_core_logger.debug_endpoint(
            "get_default_endpoint: service=%s, region=%s, suffix=%s",
            service, region, suffix
        )
        if service in default_endpoint:
            e = default_endpoint[service]
            endpoint = e.get_endpoint_for(region, suffix)
            sdk_core_logger.debug_endpoint(
                "resolved default endpoint: service=%s, endpoint=%s",
                service, endpoint
            )
            return endpoint
        sdk_core_logger.debug_endpoint(
            "service not found in default_endpoint, use fallback=%s", fallback_endpoint
        )
        return fallback_endpoint

    def __in_bootstrap_region_list(self, region, custom_bootstrap_region):
        region_code = region.strip()
        bs_region_list_path = os.getenv('VOLC_BOOTSTRAP_REGION_LIST_CONF')
        if bs_region_list_path:
            try:
                with open(bs_region_list_path, 'r') as f:
                    content = f.read()
                    lines = content.split('\n')
                    for line in lines:
                        line = line.strip()
                        if not line:
                            continue
                        if line == region_code:
                            return True
            except Exception as e:
                warnings.warn(
                    'failed to read bootstrap region list from file ' + bs_region_list_path + ': ' + str(e),
                    Warning,
                    stacklevel=2
                )

        if bootstrap_region:
            if region_code in bootstrap_region:
                return True

        if custom_bootstrap_region:
            return region_code in custom_bootstrap_region

        return False

    @staticmethod
    def __has_enabled_dualstack(use_dual_stack):
        if use_dual_stack is None:
            return os.getenv("VOLC_ENABLE_DUALSTACK") == 'true'
        return use_dual_stack

    def endpoint_for(self, service, region, custom_bootstrap_region=None, use_dual_stack=None, **kwargs):
        validate_service_and_region(service, region)
        sdk_core_logger.debug_endpoint(
            "endpoint_for called: service=%s, region=%s, custom_bootstrap_region=%s, use_dual_stack=%s",
            service, region, custom_bootstrap_region, use_dual_stack
        )
        if service in self.custom_endpoints:
            conf = self.custom_endpoints[service]
            host = conf.get_endpoint_for(region)
            sdk_core_logger.debug_endpoint(
                "use custom endpoint: service=%s, region=%s, host=%s",
                service, region, host
            )
            return ResolvedEndpoint(host)

        if custom_bootstrap_region is None:
            custom_bootstrap_region = {}

        if not self.__in_bootstrap_region_list(region, custom_bootstrap_region):
            sdk_core_logger.debug_endpoint(
                "region=%s not in bootstrap list, fallback=%s",
                region, fallback_endpoint
            )
            return ResolvedEndpoint(fallback_endpoint)

        suffix = dualstack_endpoint_suffix if self.__has_enabled_dualstack(use_dual_stack) else endpoint_suffix
        host = self.get_default_endpoint(service=service, region=region, suffix=suffix)

        sdk_core_logger.debug_endpoint(
            "final resolved endpoint: service=%s, region=%s, host=%s",
            service, region, host
        )
        return ResolvedEndpoint(host)


class HostEndpointProvider(EndpointProvider):
    def __init__(self, host):
        self.host = host

    def endpoint_for(self, service, region, **kwargs):
        sdk_core_logger.debug_endpoint(
            "HostEndpointProvider.endpoint_for: service=%s, region=%s, host=%s",
            service, region, self.host
        )
        return ResolvedEndpoint(self.host)
