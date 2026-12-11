"""工作空间上传进度与状态反馈的契约。

用户诉求：上传（尤其是大文件）不能没有任何进度反馈。
实测结论：`onUploadProgress` 的事件粒度不可依赖——5MB 文件只触发 1 次（0%→100%）、
60MB 只触发 2 次且 114ms 就结束。因此界面节奏必须由定时器驱动，并显式区分
「传输中」与「服务端写入中」，否则进度条会在 100% 处无解释地滞留。
"""

import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.no_infrastructure


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_upload_queue_behaviour_via_node():
    """并发上限、速率窗口、取消释放槽位等时序语义只能靠运行时回放验证。"""
    script = Path("tests/frontend/workspace_upload_queue.mjs")
    assert script.exists(), "上传队列行为测试脚本缺失"
    proc = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(script)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "工作空间上传队列行为测试全部通过" in proc.stdout


def test_queue_engine_is_dependency_free():
    """队列引擎必须保持零运行时依赖，否则 Node 无法直接加载它做行为测试。"""
    source = _source("frontend/src/utils/workspaceUploadQueue.ts")

    assert "from 'axios'" not in source
    assert "@/utils/axios" not in source
    assert ".vue" not in source
    # committing 是「服务端写入中」阶段的载体，缺了它就只能停在 100%
    for status in ("'queued'", "'transferring'", "'committing'", "'done'", "'failed'", "'canceled'"):
        assert status in source, f"上传状态机缺少 {status}"
    assert "DEFAULT_UPLOAD_CONCURRENCY = 3" in source
    assert "UPLOAD_PROGRESS_REFRESH_MS = 400" in source


def test_upload_transport_passes_progress_and_signal():
    """传输层必须接上进度回调与取消信号，否则引擎拿不到任何进度来源。"""
    source = _source("frontend/src/utils/workspaceFilePreview.ts")

    assert "onUploadProgress" in source, "上传未接进度回调"
    assert "signal" in source, "上传未接取消信号"
    assert "onCommit" in source, "传输层需在请求体发完后通知引擎切换到「服务端写入中」"
    # 大文件落盘可能远超默认 60s，传输层必须显式解除超时，否则大文件必然被中断
    assert "timeout: 0" in source, "上传仍受默认 60s 超时限制"


def test_queue_reads_stored_name_from_response():
    """落盘名由队列引擎从响应中读取并回填，UI 才能解释重名后缀。"""
    source = _source("frontend/src/utils/workspaceUploadQueue.ts")

    assert "stored_name" in source, "队列未读取服务端返回的落盘名"
    assert "storedName" in source, "队列未把落盘名落到任务上"


def test_drawer_wires_queue_and_renders_committing_state():
    drawer = _source("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")

    assert "createWorkspaceUploadQueue" not in drawer, "队列实例应由 composable 持有，不宜在抽屉内直接创建"
    assert "useWorkspaceUploadQueue" in drawer, "抽屉未接上传队列"
    assert "服务端写入中" in drawer, "缺少服务端写入阶段的可见文案"
    # 批量上传不能每个文件都刷一次目录，否则会互相打断滚动位置
    assert "aggregate.active" in drawer, "未按队列活动状态收敛目录刷新"
    # 串行等待式上传必须已被队列取代
    assert "await uploadToWorkspaceDir(" not in drawer, "仍存在串行 await 上传，未接入队列"


def test_upload_panel_keeps_a_single_floating_host():
    """进度面板只有一个宿主：右下角浮层。

    曾经并存两套（A 浮层 + C 内联吸顶），按「当前目录是否等于上传落点」自动切换。
    实际用下来位置不稳定比位置不理想更糟：用户在列表上方看到它，点进子目录它就跳到
    右下角，再点回来又跳回去，反而更容易找不到进度。这里钉死只有一种宿主。
    """
    panel = _source("frontend/src/components/workspace/WorkspaceUploadPanel.vue")
    page = _source("frontend/src/views/WorkspaceManage.vue")

    assert "fixed right-3" in panel, "浮层宿主应固定在右下角"
    # 只看宿主那一行：分组头自己用 sticky 贴住面板内的滚动区，与宿主无关
    host_block = panel[panel.index("const hostClass"): panel.index("const hostClass") + 400]
    assert "fixed" in host_block, "宿主必须是固定定位"
    assert "sticky" not in host_block, "不应再有吸顶内联宿主"
    assert "'inline'" not in panel and '"inline"' not in panel, "内联宿主已经移除"
    assert "mode?: 'inline' | 'floating'" not in panel, "mode 分支已经移除"
    assert "uploadPanelMode" not in page, "页面不再按当前目录切换宿主"
    assert ':mode="' not in page, "面板不再接收 mode"
    # 移动端底部批量条升起时，浮层要让位
    assert ':lifted="uploadSelectionActive"' in page, "未处理与移动端批量操作条的遮挡"


def test_upload_queue_composable_bridges_vue_and_engine():
    source = _source("frontend/src/composables/useWorkspaceUploadQueue.ts")

    assert "createWorkspaceUploadQueue" in source
    assert "uploadToWorkspaceDir" in source
    assert "onBeforeUnmount" in source, "队列实例必须随组件卸载销毁，否则定时器与请求会泄漏"
    assert "destroy()" in source


def test_auto_dismiss_only_when_every_upload_succeeded():
    """上传完成后浮层自动消失，但只允许发生在「全部成功」时。

    抽屉是常驻挂载的（父组件用 v-model 而非 v-if），不自动清除的话，一个成功的
    浮层会跟着用户跨目录、跨会话一直占位；反之若失败条目被自动清掉，用户就没机会
    重试，「已取消，可能已保存」的提示也会一起消失。两侧代价都不低，所以钉死判定条件。
    """
    engine = _source("frontend/src/utils/workspaceUploadQueue.ts")
    drawer = _source("frontend/src/components/embed/WorkspaceBrowserDrawer.vue")

    assert "shouldAutoDismissUploads" in engine, "缺少「是否可自动清除面板」的判定"
    # 三种否决条件缺一不可：仍在途、有失败、有取消
    assert "!aggregate.active" in engine
    assert "aggregate.failed === 0" in engine
    assert "aggregate.canceled === 0" in engine
    assert "aggregate.done > 0" in engine, "空队列也应否决，避免清除动作空转"

    assert "shouldAutoDismissUploads" in drawer, "抽屉未接自动清除判定"
    assert "UPLOAD_PANEL_AUTO_DISMISS_MS" in drawer, "缺少自动清除延时"
    assert "clearTimeout(uploadAutoDismissTimer)" in drawer, "自动清除定时器没有取消路径"
    # 新一轮上传必须撤销尚未到期的清除，否则刚入队的新任务会被顺手清掉
    assert "cancelUploadAutoDismiss()" in drawer
    # 手动清除也要撤销，否则清空后会再触发一次空清除
    assert '@click="clearFinishedUploads()"' in drawer, "手动清除未走统一入口"
    # 淡出过渡：直接移除 DOM 会让面板「啪」地消失，最后一条状态来不及被看见
    assert 'leave-to-class="opacity-0"' in drawer, "自动清除缺少淡出过渡"

    # 组件卸载时必须撤销定时器，否则卸载后仍会触发一次清除
    unmount_at = drawer.index("onUnmounted(() => {")
    assert "cancelUploadAutoDismiss()" in drawer[unmount_at : unmount_at + 300], (
        "onUnmounted 未清理自动清除定时器"
    )

    # 入队处必须再同步撤销一次。只靠 active 的 watcher 不够：若新任务在同一 tick 内
    # 就进入终态（超限被立即判失败），active 会 true→false 一闪而过，watcher 只看到
    # 最终值 false 便直接返回，上一轮的定时器就会在 3 秒后清掉这一批失败条目。
    handle_at = drawer.index("const handleUploadFiles")
    assert "cancelUploadAutoDismiss()" in drawer[handle_at : handle_at + 700], (
        "入队时未同步撤销待执行的自动清除"
    )


def test_backend_streams_chunks_and_reads_limit_from_config():
    """后端必须分块落盘，并且上限来自配置而非硬编码常量。"""
    source = _source("app/api/v1/endpoints/fs.py")

    assert "UPLOAD_CHUNK_BYTES" in source, "上传未分块，大文件会造成等量内存峰值"
    assert "while True:" in source and "await file.read(UPLOAD_CHUNK_BYTES)" in source
    # 一次性读满整个文件的老实现必须消失
    assert "await file.read(MAX_UPLOAD_BYTES + 1)" not in source
    # 上限读取已下沉到核心层（工作区写入与「复制到团队空间」共用一份），断言跟着搬
    assert "WORKSPACE_UPLOAD_MAX_MB" in _source("app/core/upload_limits.py"), "上传上限未接入配置"
    assert "413" in source, "超限应返回 413（413 语义为载荷过大），而非笼统的 400"
    # 超限即中止并清理半截文件
    assert "os.remove(target)" in source, "超限/失败未清理半截文件"


def test_upload_limit_default_is_configurable():
    config = _source("app/core/config.py")
    assert "WORKSPACE_UPLOAD_MAX_MB: int = 200" in config, "上传上限默认值未按设计设为 200MB"


def test_task_row_reports_failure_instead_of_nan_progress():
    """失败/取消的任务必须说出发生了什么，而不是显示 NaN%。

    真实缺陷（vue-tsc 抓到的）：模板判的是 `task.status === 'error'`，而
    `WorkspaceUploadStatus` 只有 `failed`；进度读的是 `task.progress`，类型里叫
    `percent`。两个字段名都对不上的结果——上传失败时那一行既不变红、也不显示
    `task.error`，而是落到 `Math.round(undefined * 100)` 显示 **NaN%**，
    用户看不出是失败还是卡住。`canceled` 同理，原本也会显示一个进度百分比。
    """
    # 行渲染已收敛到公共面板组件（主页面吸顶 + 抽屉浮层共用同一份），断言跟着搬
    source = _source("frontend/src/components/workspace/WorkspaceUploadPanel.vue")

    assert "task.status === 'error'" not in source, "状态字面量必须是 'failed'"
    assert "task.progress" not in source, "进度字段是 percent"
    assert "task.status === 'failed' ? 'text-red-600" in source, "失败态要标红"
    assert "task.error || '失败'" in source, "失败态要显示后端给的原因"
    assert "task.status === 'canceled' ? '已取消'" in source, "取消态不该显示进度百分比"
    assert "task.status === 'committing' ? '写入中…'" in source, "服务端落盘态应提示写入中"
    assert "Math.round(task.percent * 100)" not in source, "percent 已是 0-100，禁止再乘 100（会显示 5000%）"
    assert "${Math.round(task.percent)}%" in source
