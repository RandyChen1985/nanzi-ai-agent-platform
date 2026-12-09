"""部署编排的环境变量注入通道契约（docker compose / k8s）。

## 需求来源

用户问「docker yaml 或 k8s 里面 yaml，有没有把 env.example 里面的变量都注入进去」。

## 核实结论（本文件钉住的就是这份结论）

全量对齐既不可行也没必要：`app/core/config.py` 有 60+ 个字段，其中大部分是**有合理默认值**
（连接池、超时、限流）或**只能从「系统配置」页维护**（LLM / RAGFlow 凭据，加密存库）的，
硬塞进编排文件只会让模板更难读、更容易填错。所以这里只钉「必要项」：

- **必须由编排注入**：没有替代通道、且缺了会改变运行行为或让功能不可配置的键；
- **明确不必注入**：有安全默认值、或走系统配置页、或只属于某一种部署形态（宿主机路径）。

## 这次补的缺口

1. `WORKSPACE_UPLOAD_MAX_MB`：docker 侧一直靠 `env_file: .env` 兜着（可用，但不显眼），
   **k8s 完全没有** —— ConfigMap/Secret 都没有这个键，k8s 部署下把上传上限调成 200MB 以外
   的任何值都做不到（前端还通过 `/api/v1/chat/fs/usage` 读它做预检）。
2. `BROWSER_VIEWER_ALLOWED_ORIGINS`：k8s ConfigMap 有，**两份 compose 都没传** ——
   docker 部署下浏览器人工接管白名单无法配置，只能永远走「与 Host 同源」的回退。
3. `TASK_SCHEDULER_ENABLED`：`docker-compose.yml` 有，`docker-compose.ai-agent.yml` 没有
   —— 多实例部署时那份编排没法关掉副节点的调度器。
4. `USE_ORACLE_THICK_MODE`：`docker-compose.ai-agent.yml` 有，`docker-compose.yml` 没有。
5. SSO / Jira 两组（11 个键）：只认环境变量（`settings.SSO_*` 与 `os.getenv("JIRA_*")`），
   k8s 完全没通道 —— 现在在 ConfigMap/Secret 里给了注释示例，不需要的人不受影响。

## 刻意不注入的（不是遗漏）

| 键 | 理由 |
| --- | --- |
| `PORTAL_SESSION_TOKEN_ENABLED` | 默认 `true` 就是期望行为；关掉是回退旧的不安全形态 |
| `HOST_DATA_DIR` / `HOST_SKILLS_DIR` | 宿主机路径概念，k8s 用 PVC 表达 |
| `WORKSPACE_EXTRACT_MAX_*` | 有默认值且属「压缩炸弹防护」兜底，两套模板都保持注释 |
| `config.py` 里的池/超时/限流等 | 有默认值，按需再填 |
| LLM / RAGFlow 凭据 | 走平台「系统配置」页，加密存库，不进编排文件 |
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILES = (
    ROOT / "docker/docker-compose.yml",
    ROOT / "docker/docker-compose.ai-agent.yml",
)
CONFIGMAP = ROOT / "k8s_deploy/configmap.yaml"
SECRET = ROOT / "k8s_deploy/secret.example.yaml"
DOCKER_ENV_EXAMPLE = ROOT / "docker/env.example"
ROOT_ENV_EXAMPLE = ROOT / "env.example"

#: 必须由**每一种**编排形态注入的键（缺一个就算缺口）。
#: 这些键没有系统配置页入口，也不该指望部署的人自己去翻代码找默认值。
REQUIRED_EVERYWHERE = {
    # 工作空间上传上限：前端要读它做预检，运维必须能调
    "WORKSPACE_UPLOAD_MAX_MB",
    # 浏览器人工接管白名单：只认环境变量
    "BROWSER_VIEWER_ALLOWED_ORIGINS",
    # 多实例部署必须能关掉副节点的调度器
    "TASK_SCHEDULER_ENABLED",
    # 业务时区：与「系统配置」默认值对齐，缺了容器时区会漂
    "PLATFORM_TIMEZONE",
    # 容器时区
    "TZ",
}

#: 只有 k8s 侧需要（Compose 靠 env_file 注入宿主机路径，k8s 用 PVC，不需要）。
#: 保留命名以便未来加 k8s 专属键时一眼看出归属。
K8S_ONLY_OPTIONAL = {
    "USE_ORACLE_THICK_MODE",
}

#: SSO / Jira：可选集成，但必须给出**注入通道说明**（否则要用的人无处可查）。
SSO_KEYS = {
    "SSO_API_URL",
    "SSO_ACCESS_TOKEN",
    "SSO_REQUEST_SYSTEM",
    "SSO_REQUEST_BUSINESS",
    "SSO_TIMEOUT",
    "SSO_LOGIN_DEFAULT_TYPE",
    "SSO_LOGIN_AD",
    "SSO_LOGIN_LOCAL",
}
JIRA_KEYS = {"JIRA_URL", "JIRA_USERNAME", "JIRA_PASSWORD"}


def _compose_env_keys(path: Path) -> tuple[set[str], list[str]]:
    """返回 (environment 里显式列出的键, env_file 列表)。

    只做文本解析而不依赖 PyYAML：本仓库的部署契约测试一向不引第三方依赖，
    且这里要断言的正是「文本里有没有这一行」。两种写法（`- KEY=...` 与 `KEY: ...`）都认。
    """
    source = path.read_text(encoding="utf-8")
    keys = set(re.findall(r"^\s*-\s+([A-Z][A-Z0-9_]*)=", source, re.M))
    keys |= set(re.findall(r"^\s+([A-Z][A-Z0-9_]*):\s", source, re.M))
    env_files = [m.strip() for m in re.findall(r"^\s+-\s+(\.env[^\s]*)\s*$", source, re.M)]
    return keys, env_files


def _k8s_keys(path: Path) -> set[str]:
    """ConfigMap 的 `data:` / Secret 的 `stringData:` 下真正生效的键（行首两空格开头）。

    被注释的键（`# KEY: "..."`）不算注入 —— 那是有意留给「按需开启」的示例。
    """
    keys = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^  ([A-Z][A-Z0-9_]*):", line)
        if match:
            keys.add(match.group(1))
    return keys


def _env_template_keys(path: Path) -> set[str]:
    """模板里**生效**的键（未注释）。"""
    return set(re.findall(r"^([A-Z][A-Z0-9_]*)=", path.read_text(encoding="utf-8"), re.M))


def _env_template_documented_keys(path: Path) -> set[str]:
    """模板里**出现过**的键，注释示例也算。

    为什么要区分：有些键的默认值本身就是正确答案（`USE_ORACLE_THICK_MODE=0` —— 基础镜像
    不挂 Oracle 客户端，写成生效值反而容易被误改），模板里以注释示例出现即可；
    但「k8s 注入了、模板里一个字都没有」仍属缺口，因为它让人查不到这个变量从哪来。
    """
    return set(
        re.findall(r"^#?\s*([A-Z][A-Z0-9_]*)=", path.read_text(encoding="utf-8"), re.M)
    )


# --------------------------------------------------------------------------- #
# 必要项：两套编排都必须有通道
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("compose_file", COMPOSE_FILES, ids=lambda p: p.name)
def test_compose_passes_required_keys(compose_file: Path) -> None:
    keys, env_files = _compose_env_keys(compose_file)

    # env_file 也是合法通道（.env 里的键会全量进容器），但**必要项必须显式列出**：
    # 显式写在 environment 里才看得见「这个值从哪来」，也才能在 .env 缺失时给出默认值。
    missing = REQUIRED_EVERYWHERE - keys
    assert not missing, f"{compose_file.name} 未注入必要项：{sorted(missing)}"
    assert ".env" in env_files, "必须保留 env_file: .env，否则 .env 里新增的键不会进容器"


def test_k8s_configmap_and_secret_cover_required_keys() -> None:
    injected = _k8s_keys(CONFIGMAP) | _k8s_keys(SECRET)

    missing = REQUIRED_EVERYWHERE - injected
    assert not missing, f"k8s ConfigMap/Secret 未注入必要项：{sorted(missing)}"


def test_workspace_upload_limit_is_injectable_in_both_deployments() -> None:
    """用户专门问到的那个键：docker 与 k8s 都必须能改。"""
    for compose_file in COMPOSE_FILES:
        keys, _ = _compose_env_keys(compose_file)
        assert "WORKSPACE_UPLOAD_MAX_MB" in keys, f"{compose_file.name} 缺 WORKSPACE_UPLOAD_MAX_MB"

    configmap = CONFIGMAP.read_text(encoding="utf-8")
    assert "WORKSPACE_UPLOAD_MAX_MB:" in configmap
    # 默认值必须与 app/core/config.py 一致，否则「不配置」和「配置成默认值」行为不同
    assert 'WORKSPACE_UPLOAD_MAX_MB: "200"' in configmap
    assert "WORKSPACE_UPLOAD_MAX_MB: int = 200" in (
        ROOT / "app/core/config.py"
    ).read_text(encoding="utf-8")


def test_env_templates_document_the_required_keys() -> None:
    """模板里没有的键，部署的人根本不知道要填。"""
    for template in (DOCKER_ENV_EXAMPLE, ROOT_ENV_EXAMPLE):
        documented = _env_template_keys(template)
        missing = REQUIRED_EVERYWHERE - documented
        # TZ / PLATFORM_TIMEZONE / BROWSER_VIEWER_ALLOWED_ORIGINS 已在本次补齐；
        # 反过来这条断言也防止「编排加了键、模板没加」。
        assert not missing, f"{template.name} 缺少必要项说明：{sorted(missing)}"


# --------------------------------------------------------------------------- #
# 可选集成：给了通道说明，但不给造错的默认值
# --------------------------------------------------------------------------- #


def test_sso_and_jira_have_a_documented_injection_path_in_k8s() -> None:
    """SSO / Jira 只认环境变量，k8s 必须写明怎么加（注释示例即可，不能真注入占位值）。"""
    configmap = CONFIGMAP.read_text(encoding="utf-8")
    secret = SECRET.read_text(encoding="utf-8")

    for key in SSO_KEYS - {"SSO_ACCESS_TOKEN"} | JIRA_KEYS - {"JIRA_PASSWORD"}:
        assert f"# {key}:" in configmap, f"ConfigMap 里缺少 {key} 的注释示例"

    # 敏感项只出现在 Secret 的注释里，且**不得**出现在 ConfigMap
    for key in ("SSO_ACCESS_TOKEN", "JIRA_PASSWORD"):
        assert f"# {key}:" in secret, f"Secret 里缺少 {key} 的注释示例"
        assert f"{key}:" not in configmap.replace(f"# {key}:", ""), f"{key} 不能写进 ConfigMap"

    # 注释示例不能被当成真注入：这两组不在生效键里
    injected = _k8s_keys(CONFIGMAP) | _k8s_keys(SECRET)
    assert not (SSO_KEYS | JIRA_KEYS) & injected, "SSO/Jira 不应默认注入占位值"


def test_docker_templates_do_not_ship_an_empty_json_list_value() -> None:
    """`ALLOWED_ORIGINS=` 空值会让 Settings 启动失败（List[str] 解析空串即 SettingsError）。

    实测（pydantic-settings）：`error parsing value for field "ALLOWED_ORIGINS"`。
    所以这条要么整行注释、要么写成合法 JSON 数组，绝不能留空值。
    """
    for template in (DOCKER_ENV_EXAMPLE, ROOT_ENV_EXAMPLE):
        for line in template.read_text(encoding="utf-8").splitlines():
            if line.startswith("ALLOWED_ORIGINS="):
                value = line.split("=", 1)[1].strip()
                assert value.startswith("["), (
                    f"{template.name} 的 ALLOWED_ORIGINS 必须是 JSON 数组或整行注释，当前为：{line!r}"
                )


# --------------------------------------------------------------------------- #
# 反向：编排用了、模板没写的键（会让人「看到容器里有这个变量却不知道哪来的」）
# --------------------------------------------------------------------------- #


def test_k8s_extra_keys_are_all_documented_in_env_example() -> None:
    injected = _k8s_keys(CONFIGMAP) | _k8s_keys(SECRET)
    # 注释示例也算「有说明」：`USE_ORACLE_THICK_MODE` 这类默认值本身就是正确答案的键，
    # 模板里写成注释示例才不容易被误改（写成生效值反而诱导人去动它）。
    documented = _env_template_documented_keys(ROOT_ENV_EXAMPLE)
    undocumented = injected - documented
    assert not undocumented, f"这些键 k8s 注入了但 env.example 没有说明：{sorted(undocumented)}"
