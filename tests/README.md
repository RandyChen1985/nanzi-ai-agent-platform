# 自动化测试指南 (Automated Testing Guide)

本项目使用 `pytest` + `httpx` (AsyncClient) 构建自动化集成测试框架。测试直接针对 FastAPI 应用实例运行，**无需**预先启动 `uvicorn` 服务。

## 1. 快速开始

### 方式一：使用测试脚本（推荐）

```bash
# 在项目根目录执行
./tests/run_tests.sh

# 或者在 tests 目录中执行
cd tests && ./run_tests.sh
```

测试脚本会自动：
- 设置正确的 PYTHONPATH
- 检测 pytest 是否安装
- 运行所有测试

### 方式二：手动执行 pytest

在项目根目录下执行以下命令：

```bash
# 运行所有测试
export PYTHONPATH=$PYTHONPATH:. 
.venv/bin/python -m pytest tests/

# 运行特定模块的测试
.venv/bin/python -m pytest tests/api/v1/test_resources_donghuan.py

# 显示详细输出
.venv/bin/python -m pytest tests/ -v

# 显示测试覆盖率
.venv/bin/python -m pytest tests/ --cov=app
```

## 2. 环境要求

- 确保依赖已安装。推荐开发环境先执行 `./dev.sh`；如果只准备测试环境而不启动服务，需先确保 `uv` 已安装，再执行：
  ```bash
  uv python install 3.11
  uv venv --python 3.11 .venv
  uv pip install --python .venv/bin/python \
    --default-index https://pypi.tuna.tsinghua.edu.cn/simple \
    -r requirements.txt
  ```
- 确保本地数据库（ClickHouse, MySQL, Redis）已启动且配置正确（参考 `.env` 文件）。

## 3. 目录结构

```text
tests/
├── conftest.py          # 测试固件配置 (Fixtures)
│   ├── client           # 异步 HTTP 客户端 (httpx.AsyncClient)
│   └── valid_api_key    # 测试用的合法 API Key
├── run_tests.sh         # 一键测试脚本（自动配置环境）
├── CHECKLIST.md         # 功能交付与自动化覆盖台账（提 PR 前必更新）
├── known_failures.txt   # 已知失败基线（xfail；修好即删）
├── api/
│   ├── portal/          # Portal 管理接口测试
│   └── v1/              # V1 数据接口测试
├── services/ ai/ core/  # 服务、Agent 运行时、中间件等
├── frontend/            # 前端源码契约（test_*_contract.py + *.mjs/*.cjs 探针）
└── README.md            # 本指南
```

## 3.1 写作与交付约定

1. **新功能 / 修缺陷必须带自动化测试**，并按领域放入上表对应目录；前端契约放 `tests/frontend/`，跨模块契约可放 `tests/` 根。
2. **不依赖 DB/Redis** 的单测与契约：文件级加 `pytestmark = pytest.mark.no_infrastructure`。
3. 测试连的是**真实开发库**：禁止无 WHERE 的批量删除 / `TRUNCATE`；造数必须可 teardown。
4. **跑前端契约**务必带 `--confcutdir=tests/frontend`，例如：
   ```bash
   .venv/bin/python -m pytest --confcutdir=tests/frontend tests/frontend/test_xxx_contract.py -q
   ```
5. 交付时在 `CHECKLIST.md` 表头下新增一行（需求 / 做法 / 验证命令与 passed 数 / 状态 / 日期）；PR 注明已更新。
6. 本地需要重建 / 重启 / 实机验收时，Agent **可以**执行 `./dev.sh`；验证结果写进 CHECKLIST。

更完整的 Agent 侧规范见仓库 `.cursor/rules/testing-conventions.mdc`。

## 4. 常见问题

### Q: 为什么会出现 `RuntimeError: Event loop is closed`?
**A**: 这是 `pytest-asyncio` 在 Python 3.13 环境下清理异步资源（如 Redis 连接池）时的一个已知副作用。
如果你的测试摘要显示 `N passed`（例如 `2 passed`），说明业务逻辑测试是**成功**的。该错误发生在测试结束后的清理阶段，不影响代码功能的正确性验证。

### Q: 需要先启动 API 服务吗？
**A**: **不需要**。
测试框架使用 `ASGITransport` 直接与 FastAPI 应用实例交互。测试运行时会自动触发应用的生命周期事件（如初始化数据库连接池），测试结束后自动关闭。
