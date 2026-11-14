English | [中文](README.md)

# Volcengine SDK for Python

> Volcengine unified Python SDK, generated from OpenAPI and covering all current cloud services (141 service modules). **New Python projects should use this package (`volcengine-python-sdk`, or the `volcenginesdk-*` split packages).** The legacy `volcengine` package (volc-sdk-python) remains supported for existing integrations.
>
> - Current version: v5.0.58 (see [GitHub Releases](https://github.com/volcengine/volcengine-python-sdk/releases))
> - Install: `pip install volcengine-python-sdk` (for a single service: `pip install volcenginesdk-ecs`, see below)
> - Official docs: [SDK Guide (English)](./docs/0-Overview.md) | [中文](./docs/0-Overview-zh.md)

## Index

* Requirements
* Install
* Usage
* FAQ

### Requirements

* Python version **>= 2.7**.
* If you use Ark Runtime (`arkruntime`), Python **>= 3.7** is required.

### Install

Install via pip:

```sh
pip install volcengine-python-sdk
```

`volcengine-python-sdk` is a compatibility meta-package that installs every
service. To install only one product, install its split distribution, for
example ECS:

```sh
pip install volcenginesdk-ecs
```

The Python import paths do not change, so existing `import volcenginesdkecs`
statements remain valid.

To use Ark Runtime, install the split distribution:

```sh
pip install volcengine-ark-runtime
```

### Usage

#### Detailed Documentation

For detailed SDK documentation (credentials, endpoint, transport, timeout, retry, error handling, debugging), see: [SDK Integration Guide](./docs/0-Overview.md)

#### Configuration Usage

Step 1: initialize and configure global defaults

```python
import volcenginesdkautoscaling
import volcenginesdkcore

configuration = volcenginesdkcore.Configuration()
configuration.client_side_validation = True  # enable client-side validation
configuration.scheme = "https"  # https or http
configuration.debug = False
configuration.logger_file = "sdk.log"

volcenginesdkcore.Configuration.set_default(configuration)
```

Step 2: get the client

```python
def get_client(ak, sk, region):
    configuration = volcenginesdkcore.Configuration()
    configuration.ak = ak
    configuration.sk = sk
    configuration.region = region
    client = volcenginesdkautoscaling.AUTOSCALINGApi(volcenginesdkcore.ApiClient(configuration))
    return client
```

#### Endpoint Configuration

To customize the endpoint:

```python
configuration = volcenginesdkcore.Configuration()
configuration.host = 'ecs.cn-beijing-autodriving.volcengineapi.com'
```

Standard endpoint rules:

| Regional Service | Global Service |
|---|---|
| `{service}.{region}.volcengineapi.com` <br> e.g. `ecs.cn-beijing-autodriving.volcengineapi.com` | `{service}.volcengineapi.com` <br> e.g. `iam.volcengineapi.com` |

Note:

- If the service name contains `_`, it should be converted to `-` in the endpoint. Use lowercase for all characters.

#### Complete Example

```python
from __future__ import print_function
import volcenginesdkecs
import volcenginesdkcore
from pprint import pprint
from volcenginesdkcore.rest import ApiException

if __name__ == '__main__':
    configuration = volcenginesdkcore.Configuration()
    configuration.ak = "Your AK"
    configuration.sk = "Your SK"
    configuration.region = "cn-beijing"
    configuration.client_side_validation = True
    volcenginesdkcore.Configuration.set_default(configuration)

    api_instance = volcenginesdkecs.ECSApi()

    try:
        resp = api_instance.run_instances(
            volcenginesdkecs.RunInstancesRequest(
                instance_name="insname",
                instance_type="ecs.g1.large",
                zone_id="cn-beijing-a",
                network_interfaces=[volcenginesdkecs.NetworkInterfaceForRunInstancesInput(
                    subnet_id="subnet-2d68bh73d858ozfekrm8fj",
                    security_group_ids=["sg-2b3dq7v0ha0w2dx0eg0nhljv"],
                )],
                image_id="image-ybvz29l3da4ox5h0m9",
                volumes=[volcenginesdkecs.VolumeForRunInstancesInput(
                    volume_type="ESSD",
                    size=40,
                )],
                key_pair_name="vtable",
                instance_charge_type="PostPaid"
            ))
        pprint(resp)
    except ApiException as e:
        print("Exception when calling ECSApi->run_instances: %s\n" % e)
```

### FAQ

For common issues when using the SDK, see [FAQ](FAQ.EN.md).

## Security and privacy
This project takes security seriously. 
For vulnerability reporting and supported versions, see [SECURITY.md](SECURITY.md)
