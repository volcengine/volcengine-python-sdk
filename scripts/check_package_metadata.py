#!/usr/bin/env python3
"""发布前元数据卡点。

两重校验，任一不过即退出 1：
1. 静态校验根 setup.py：setup() 必须声明 project_urls，且含
   Homepage/Repository/Documentation 三个非空 http(s) 链接及非空 url；
2. 给定构建产物目录时，逐个校验 wheel 的 METADATA 与 sdist 顶层
   PKG-INFO 的 RFC 822 头部，确保每个发版包都带 Summary 与三个非空
   http(s) Project-URL。

CI 用法：python3 scripts/check_package_metadata.py dist/split
"""

import ast
import email
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_URL_LABELS = ("Homepage", "Repository", "Documentation")
ARTIFACT_SUFFIXES = (".whl", ".tar.gz")


def is_http_url(value):
    return isinstance(value, str) and value.strip().startswith(("http://", "https://"))


def check_root_setup():
    """AST 解析根 setup.py，定位 setup(...) 调用的 project_urls 字典。"""
    tree = ast.parse((ROOT / "setup.py").read_text(encoding="utf-8"))
    setup_call = None
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "setup":
            setup_call = node
            break
    if setup_call is None:
        return ["setup.py: setup() call not found"]

    project_urls = None
    for keyword in setup_call.keywords:
        if keyword.arg == "project_urls":
            project_urls = keyword.value
            break
    if not isinstance(project_urls, ast.Dict):
        return ["setup.py: project_urls dict is required in setup()"]

    url_map = {}
    for key, val in zip(project_urls.keys, project_urls.values):
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            url_map[key.value] = (
                val.value if isinstance(val, ast.Constant) else None
            )

    errors = []
    missing = [label for label in REQUIRED_URL_LABELS if label not in url_map]
    if missing:
        errors.append(
            "setup.py: project_urls missing labels: {}".format(", ".join(missing))
        )
    for label in REQUIRED_URL_LABELS:
        if label in url_map and not is_http_url(url_map[label]):
            errors.append(
                "setup.py: project_urls[{!r}] must be a non-empty http(s) URL".format(
                    label
                )
            )

    # url 字段保留（PyPI 旧式 Homepage 回退），不允许为空字符串
    url_keyword = next(
        (kw for kw in setup_call.keywords if kw.arg == "url"), None
    )
    if (
        not isinstance(url_keyword, ast.keyword)
        or not isinstance(url_keyword.value, ast.Constant)
        or not is_http_url(url_keyword.value.value)
    ):
        errors.append("setup.py: non-empty http(s) url= is required alongside project_urls")
    return errors


def parse_metadata_text(text):
    """按 RFC 822 仅解析 METADATA/PKG-INFO 头部，提取 Summary 与 Project-URL 映射。"""
    message = email.message_from_string(text)
    summary = (message.get("Summary") or "").strip()
    urls = {}
    for raw in message.get_all("Project-URL") or []:
        parts = raw.split(",", 1)
        label = parts[0].strip()
        value = parts[1].strip() if len(parts) == 2 else ""
        if label:
            urls[label] = value
    return summary, urls


def check_artifact(path):
    if path.suffix == ".whl" or path.name.endswith(".whl"):
        with zipfile.ZipFile(path) as archive:
            metadata_names = [
                name for name in archive.namelist()
                if name.endswith(".dist-info/METADATA") and name.count("/") == 1
            ]
            if not metadata_names:
                return ["{}: METADATA not found in wheel".format(path.name)]
            text = archive.read(metadata_names[0]).decode("utf-8", "replace")
    elif path.name.endswith(".tar.gz"):
        with tarfile.open(path, "r:gz") as archive:
            pkg_info_members = [
                member for member in archive.getmembers()
                if member.isfile()
                and member.name.count("/") == 1
                and member.name.endswith("/PKG-INFO")
            ]
            if not pkg_info_members:
                return ["{}: top-level PKG-INFO not found in sdist".format(path.name)]
            text = archive.extractfile(pkg_info_members[0]).read().decode(
                "utf-8", "replace"
            )
    else:
        return []

    summary, urls = parse_metadata_text(text)
    errors = []
    if not summary:
        errors.append("{}: missing Summary".format(path.name))
    missing = [label for label in REQUIRED_URL_LABELS if label not in urls]
    if missing:
        errors.append(
            "{}: missing Project-URL labels: {}".format(path.name, ", ".join(missing))
        )
    for label in REQUIRED_URL_LABELS:
        if label in urls and not is_http_url(urls[label]):
            errors.append(
                "{}: invalid Project-URL value for {}: {!r}".format(
                    path.name, label, urls[label]
                )
            )
    return errors


def main(argv):
    errors = check_root_setup()

    artifact_dirs = [Path(item) for item in argv]
    artifacts = []
    for directory in artifact_dirs:
        if not directory.is_absolute():
            directory = ROOT / directory
        if not directory.is_dir():
            errors.append("artifact directory not found: {}".format(directory))
            continue
        found = [
            path for path in directory.iterdir()
            if path.name.endswith(ARTIFACT_SUFFIXES)
        ]
        if not found:
            errors.append("no package artifacts found in directory: {}".format(directory))
            continue
        artifacts.extend(found)

    for artifact in sorted(artifacts):
        errors.extend(check_artifact(artifact))

    if errors:
        print("[metadata-check] FAILED with {} issue(s):".format(len(errors)),
              file=sys.stderr)
        for issue in errors:
            print("  - {}".format(issue), file=sys.stderr)
        return 1

    scope = "root setup.py + {} artifact(s)".format(len(artifacts)) if artifacts \
        else "root setup.py (no artifact directory given)"
    print("[metadata-check] OK: {}".format(scope))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
