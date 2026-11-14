#!/usr/bin/env python3
"""发布前元数据卡点。

两重校验，任一不过即退出 1：
1. 静态校验根 setup.py：setup() 必须声明 project_urls，且含
   Homepage/Repository/Documentation 三个结构化链接；
2. 给定构建产物目录时，逐个校验 wheel 的 METADATA 与 sdist 的
   PKG-INFO，确保每个发版包都带 Summary 与三个 Project-URL。

CI 用法：python3 scripts/check_package_metadata.py dist/split
"""

import ast
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_URL_LABELS = ("Homepage", "Repository", "Documentation")
ARTIFACT_SUFFIXES = (".whl", ".tar.gz")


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

    labels = {key.value for key in project_urls.keys if isinstance(key, ast.Constant)}
    missing = [label for label in REQUIRED_URL_LABELS if label not in labels]
    if missing:
        return ["setup.py: project_urls missing labels: {}".format(", ".join(missing))]

    # url 字段保留（PyPI 旧式 Homepage 回退），不允许为空字符串
    url_keyword = next(
        (kw for kw in setup_call.keywords if kw.arg == "url"), None
    )
    if not isinstance(url_keyword, ast.keyword) or not isinstance(
        url_keyword.value, ast.Constant
    ) or not url_keyword.value.value:
        return ["setup.py: non-empty url= is required alongside project_urls"]
    return []


def parse_metadata_text(text):
    """从 METADATA/PKG-INFO 文本提取 Summary 与 Project-URL 标签集合。"""
    summary = None
    labels = set()
    for line in text.splitlines():
        if line.startswith("Summary:") and summary is None:
            summary = line.split(":", 1)[1].strip()
        elif line.startswith("Project-URL:"):
            payload = line.split(":", 1)[1].strip()
            labels.add(payload.split(",", 1)[0].strip())
    return summary, labels


def check_artifact(path):
    if path.suffix == ".whl" or path.name.endswith(".whl"):
        with zipfile.ZipFile(path) as archive:
            metadata_names = [
                name for name in archive.namelist()
                if name.endswith(".dist-info/METADATA")
            ]
            if not metadata_names:
                return ["{}: METADATA not found in wheel".format(path.name)]
            text = archive.read(metadata_names[0]).decode("utf-8", "replace")
    elif path.name.endswith(".tar.gz"):
        with tarfile.open(path, "r:gz") as archive:
            pkg_info_members = [
                member for member in archive.getmembers()
                if member.name.endswith("/PKG-INFO")
            ]
            if not pkg_info_members:
                return ["{}: PKG-INFO not found in sdist".format(path.name)]
            text = archive.extractfile(pkg_info_members[0]).read().decode(
                "utf-8", "replace"
            )
    else:
        return []

    summary, labels = parse_metadata_text(text)
    errors = []
    if not summary:
        errors.append("{}: missing Summary".format(path.name))
    missing = [label for label in REQUIRED_URL_LABELS if label not in labels]
    if missing:
        errors.append(
            "{}: missing Project-URL labels: {}".format(path.name, ", ".join(missing))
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
        artifacts.extend(
            path for path in directory.iterdir()
            if path.name.endswith(ARTIFACT_SUFFIXES)
        )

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
