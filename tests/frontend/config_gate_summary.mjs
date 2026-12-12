import assert from "node:assert/strict"
import {
  buildGateSummary,
  sectionsToRender,
} from "../../frontend/src/utils/configGateSummary.ts"

const row = (over) => ({
  id: "x",
  title: "分区",
  gateKey: "knowledge_base_enabled",
  gateTitle: "启用知识库",
  gateValueText: "关闭",
  gateWanted: "true",
  reason: "知识库总开关已关闭",
  visibleItemCount: 0,
  itemKeys: [],
  hiddenCount: 3,
  ...over,
})

// ── 1. 知识库关闭：总开关可见 + 4 个分区被挡 → 收成一行，且总开关那张卡必须留下 ──
const FALLBACK_REASON = "这批参数依赖其它设置，当前条件下不生效"
const knowledge = [
  // 真实形状：总开关那张卡**自己没有门控**（gateKey 为空、reason 是兜底句），
  // 汇总条里的「谁在拦」必须取自被挡的分区，不能取这一行。
  row({ id: "总开关", title: "总开关", gateKey: "", gateTitle: "", gateValueText: "", gateWanted: "",
        reason: FALLBACK_REASON, visibleItemCount: 1, itemKeys: ["knowledge_base_enabled"], hiddenCount: 0 }),
  row({ id: "RAGFlow 连接", title: "RAGFlow 连接", hiddenCount: 3 }),
  row({ id: "用户额度", title: "用户额度", hiddenCount: 2 }),
  row({ id: "检索参数", title: "检索参数", hiddenCount: 3 }),
  row({ id: "检索范围确认", title: "检索范围确认", hiddenCount: 3 }),
]
const kSummary = buildGateSummary(knowledge)
assert.notEqual(kSummary, null, "知识库关闭时应触发汇总")
assert.equal(kSummary.total, 11)
assert.equal(kSummary.sections.length, 4)
assert.equal(kSummary.wanted, "true")
assert.equal(kSummary.reason, "知识库总开关已关闭", "汇总条的「谁在拦」不该取成兜底句")
assert.equal(kSummary.gateTitle, "启用知识库")
assert.equal(kSummary.gateValueText, "关闭")
assert.equal(kSummary.gateSwitchVisible, true, "总开关就在页面上，汇总条里不该再给按钮")
assert.deepEqual(
  sectionsToRender(knowledge, kSummary).map((r) => r.id),
  ["总开关"],
  "汇总生效时必须保留装门控开关的分区",
)

// ── 2. 沙箱=宿主机：策略选择器可见 + 5 个分区被挡，期望值互斥 → 汇总但不给按钮 ──
const sandbox = [
  row({ id: "执行策略", title: "执行策略", gateKey: "", gateTitle: "", gateValueText: "", gateWanted: "",
        reason: FALLBACK_REASON, visibleItemCount: 1, itemKeys: ["sandbox_policy"], hiddenCount: 0 }),
  row({ id: "容器通用", title: "容器通用", gateKey: "sandbox_policy", gateValueText: "宿主机本地工作区", gateWanted: "docker", hiddenCount: 3, reason: "当前沙箱策略用不到" }),
  row({ id: "Docker 容器", title: "Docker 容器", gateKey: "sandbox_policy", gateWanted: "docker", hiddenCount: 4, reason: "当前沙箱策略用不到" }),
  row({ id: "Kubernetes Pod", title: "Kubernetes Pod", gateKey: "sandbox_policy", gateWanted: "k8s", hiddenCount: 10, reason: "当前沙箱策略用不到" }),
  row({ id: "E2B 云端", title: "E2B 云端", gateKey: "sandbox_policy", gateWanted: "e2b", hiddenCount: 3, reason: "当前沙箱策略用不到" }),
  row({ id: "SSH 远程主机", title: "SSH 远程主机", gateKey: "sandbox_policy", gateWanted: "ssh", hiddenCount: 7, reason: "当前沙箱策略用不到" }),
]
const sSummary = buildGateSummary(sandbox)
assert.notEqual(sSummary, null, "沙箱=宿主机时应触发汇总")
assert.equal(sSummary.total, 27)
assert.equal(sSummary.wanted, "", "四种策略期望值不同，不能给一个一键按钮")
assert.equal(sSummary.reason, "当前沙箱策略用不到", "同样不能取成兜底句")
assert.equal(sSummary.gateValueText, "宿主机本地工作区")
assert.equal(sSummary.gateSwitchVisible, true)
assert.deepEqual(sectionsToRender(sandbox, sSummary).map((r) => r.id), ["执行策略"])

// ── 3. 邮件关闭：总开关可见 + 2 个分区被挡 → 汇总 ──
const email = [
  row({ id: "总开关", title: "总开关", gateKey: "", gateTitle: "", gateValueText: "", gateWanted: "",
        reason: FALLBACK_REASON, visibleItemCount: 1, itemKeys: ["email_service_enabled"], hiddenCount: 0 }),
  row({ id: "SMTP 服务器", title: "SMTP 服务器", gateKey: "email_service_enabled", gateTitle: "启用邮件服务",
        gateValueText: "关闭", gateWanted: "true", hiddenCount: 7, reason: "邮件服务未开启" }),
  row({ id: "群发节奏", title: "群发节奏", gateKey: "email_service_enabled", gateTitle: "启用邮件服务",
        gateValueText: "关闭", gateWanted: "true", hiddenCount: 2, reason: "邮件服务未开启" }),
]
const eSummary = buildGateSummary(email)
assert.notEqual(eSummary, null)
assert.equal(eSummary.total, 9)
assert.equal(eSummary.reason, "邮件服务未开启")
assert.equal(eSummary.gateValueText, "关闭")
assert.equal(eSummary.wanted, "true")
assert.deepEqual(sectionsToRender(email, eSummary).map((r) => r.id), ["总开关"])

// ── 4. 只有一个分区被挡（图像关闭）→ 不汇总，逐个显示更清楚 ──
const image = [
  row({ id: "总开关", title: "总开关", gateKey: "image_generation_enabled", gateWanted: "1",
        visibleItemCount: 1, itemKeys: ["image_generation_enabled"], hiddenCount: 0 }),
  row({ id: "接入与出图", title: "接入与出图", gateKey: "image_generation_enabled", gateWanted: "1", hiddenCount: 11 }),
]
assert.equal(buildGateSummary(image), null)
assert.equal(sectionsToRender(image, null).length, 2)

// ── 5. 除了门控开关还有别的可编辑项 → 不能收成一行（会把那些项藏起来）──
const mixed = [
  row({ id: "总开关", title: "总开关", visibleItemCount: 2,
        itemKeys: ["knowledge_base_enabled", "knowledge_beta_flag"], hiddenCount: 0 }),
  row({ id: "RAGFlow 连接", title: "RAGFlow 连接", hiddenCount: 3 }),
  row({ id: "检索参数", title: "检索参数", hiddenCount: 3 }),
]
assert.equal(buildGateSummary(mixed), null)

// ── 6. 各分区门控不同 → 不汇总 ──
const differentGates = [
  row({ id: "A", gateKey: "gate_a", hiddenCount: 2 }),
  row({ id: "B", gateKey: "gate_b", hiddenCount: 3 }),
]
assert.equal(buildGateSummary(differentGates), null)

// ── 7. 完全没有门控的隐藏项（schema 未登记）→ 不汇总 ──
assert.equal(buildGateSummary([row({ id: "A", gateKey: "", hiddenCount: 2 }), row({ id: "B", gateKey: "", hiddenCount: 3 })]), null)

console.log("ok")
