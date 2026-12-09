<template>
  <Teleport to="body">
    <div
      v-if="visible"
      class="fixed inset-0 z-[100] flex items-center justify-center bg-black/40 p-4"
      @click.self="emit('close')"
    >
      <div class="flex max-h-[86vh] w-full max-w-[680px] flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
        <header class="flex items-start gap-3 border-b border-gray-100 px-5 py-4">
          <div class="min-w-0 flex-1">
            <h3 class="text-[15px] font-bold text-gray-900">用户过滤器怎么配</h3>
            <p class="mt-1 text-[11px] text-gray-400">LDAP 检索条件的写法、常用示例与常见错误</p>
          </div>
          <button
            type="button"
            class="shrink-0 rounded-lg px-2 py-1 text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600"
            @click="emit('close')"
          >
            ✕
          </button>
        </header>

        <div class="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4">
          <!-- 它是什么 -->
          <section>
            <h4 class="help-h">它是什么</h4>
            <p class="text-[12px] leading-relaxed text-gray-600">
              一段 <strong>LDAP 检索条件</strong>，决定「在根 DN 底下，按什么条件把一个人找出来」。
              它同时作用于三处：<strong>登录时找人</strong>、<strong>预览列出谁</strong>、<strong>同步建号的范围</strong>。
            </p>
          </section>

          <!-- 结构 -->
          <section>
            <h4 class="help-h">结构：与 / 或 / 非</h4>
            <div class="overflow-x-auto rounded-lg border border-gray-200">
              <table class="w-full min-w-[420px] text-[11.5px]">
                <thead class="bg-gray-50 text-gray-500">
                  <tr>
                    <th class="w-20 px-3 py-2 text-left font-medium">符号</th>
                    <th class="w-24 px-3 py-2 text-left font-medium">含义</th>
                    <th class="px-3 py-2 text-left font-medium">写法</th>
                  </tr>
                </thead>
                <tbody class="text-gray-700">
                  <tr class="border-t border-gray-100">
                    <td class="px-3 py-2"><code class="font-mono">&amp;</code></td>
                    <td class="px-3 py-2">且（AND）</td>
                    <td class="px-3 py-2"><code class="font-mono text-[11px]">(&amp;(条件A)(条件B))</code></td>
                  </tr>
                  <tr class="border-t border-gray-100">
                    <td class="px-3 py-2"><code class="font-mono">|</code></td>
                    <td class="px-3 py-2">或（OR）</td>
                    <td class="px-3 py-2"><code class="font-mono text-[11px]">(|(条件A)(条件B))</code></td>
                  </tr>
                  <tr class="border-t border-gray-100">
                    <td class="px-3 py-2"><code class="font-mono">!</code></td>
                    <td class="px-3 py-2">非（NOT）</td>
                    <td class="px-3 py-2"><code class="font-mono text-[11px]">(!(条件A))</code></td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p class="mt-2 text-[11px] leading-relaxed text-gray-400">
              每个条件都是一个括号包起来的 <code class="font-mono">(属性=值)</code>，能返回「真/假」的完整表达式才能用。
            </p>
          </section>

          <!-- {login} -->
          <section>
            <h4 class="help-h"><code class="font-mono">{login}</code> 占位符</h4>
            <div class="code-block">
              (&amp;(objectClass=user)(sAMAccountName=<span class="text-violet-300">{login}</span>))
            </div>
            <ul class="help-list">
              <li>登录时被替换成用户在登录框输入的值（已转义，防注入）。</li>
              <li><strong>不写它也能用</strong>：代码会自动补一条 <code class="font-mono">(对应属性=登录名)</code>，避免「配漏了就搜出全表」。</li>
              <li>它比对的属性，就是字段映射里 <code class="font-mono">user_name</code> 选的那个 —— 两处保持一致即可。</li>
            </ul>
          </section>

          <!-- 常用示例 -->
          <section>
            <h4 class="help-h">常用写法（可直接复制）</h4>

            <div v-for="(ex, i) in EXAMPLES" :key="i" class="mt-3">
              <p class="text-[11.5px] font-semibold text-gray-700">{{ ex.title }}</p>
              <div class="code-block">{{ ex.code }}</div>
              <p class="mt-1.5 text-[11px] leading-relaxed text-gray-500">{{ ex.note }}</p>
            </div>
          </section>

          <!-- 常见错误 -->
          <section>
            <h4 class="help-h">常见错误与后果</h4>
            <div class="overflow-x-auto rounded-lg border border-gray-200">
              <table class="w-full min-w-[480px] text-[11.5px]">
                <thead class="bg-gray-50 text-gray-500">
                  <tr>
                    <th class="px-3 py-2 text-left font-medium">写错了会怎样</th>
                    <th class="px-3 py-2 text-left font-medium">表现</th>
                  </tr>
                </thead>
                <tbody class="text-gray-600">
                  <tr v-for="(row, i) in PITFALLS" :key="i" class="border-t border-gray-100">
                    <td class="px-3 py-2">{{ row.what }}</td>
                    <td class="px-3 py-2 text-gray-500">{{ row.result }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <!-- 怎么验证 -->
          <section>
            <h4 class="help-h">改完怎么验证</h4>
            <ol class="help-list list-decimal pl-4">
              <li>点<strong>「预览可登录用户」</strong> —— 列出的人数就是这套条件下「能登录的人」。改窄了人数会明显变少。</li>
              <li>挑一个真实账号用「LDAP 登录」Tab 走一次；同时确认范围外的人登不进来。</li>
              <li>
                不想动界面时也可以在服务器上验：
                <div class="code-block mt-1.5">
                  ldapsearch -H ldaps://dc.example.com:636 \<br />
                  &nbsp;&nbsp;-D "CN=ldap-reader,CN=ServiceAccounts,DC=example,DC=com" -W \<br />
                  &nbsp;&nbsp;-b "OU=总部,DC=example,DC=com" \<br />
                  &nbsp;&nbsp;"(&amp;(objectClass=user)(sAMAccountName=chenxiaolong))" cn
                </div>
              </li>
            </ol>
          </section>

          <div class="rounded-lg border-l-[3px] border-amber-400 bg-amber-50 px-3 py-2.5">
            <p class="text-[11px] leading-relaxed text-amber-800">
              <strong>这个字段同时影响登录与同步</strong>：改窄之后，范围外的人既登不进来、也不会被同步建号。
              改完务必先点预览确认人数，再保存。
            </p>
          </div>
        </div>

        <footer class="flex justify-end border-t border-gray-100 bg-gray-50 px-5 py-3">
          <button
            type="button"
            class="rounded-lg bg-primary px-4 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-primary-dark"
            @click="emit('close')"
          >
            知道了
          </button>
        </footer>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
/**
 * 「用户过滤器」的配置说明。
 *
 * 单独做成弹层而不是一段提示文字：这个字段配错了只会得到「用户名或密码错误」，
 * 看不出是过滤器的问题 —— 必须把常见写法和踩坑点摆出来，否则管理员只能猜。
 */
defineProps<{ visible: boolean }>()
const emit = defineEmits<{ (e: 'close'): void }>()

const EXAMPLES = [
  {
    title: '① AD 标准用户（推荐起点）',
    code: '(&(objectClass=user)(objectCategory=person)(sAMAccountName={login}))',
    note: 'objectCategory=person 把「用户」和「计算机/组」区分开 —— 少了它，机器账户也会被当成用户。',
  },
  {
    title: '② 排除已停用账号',
    code: '(&(objectClass=user)(objectCategory=person)\n  (!(userAccountControl:1.2.840.113556.1.4.803:=2))\n  (sAMAccountName={login}))',
    note: '1.2.840.113556.1.4.803:=2 是 AD 的「账户已禁用」位。也可以不加 —— 平台登录时会读 userAccountControl 拦住停用账号，加在过滤器里只是让范围更干净。',
  },
  {
    title: '③ 只允许某个部门 / 某个组',
    code: '部门： (&(objectClass=user)(department=研发部)(sAMAccountName={login}))\n安全组：(&(objectClass=user)(memberOf=CN=AI平台用户,OU=Groups,DC=example,DC=com)(sAMAccountName={login}))',
    note: '限定 OU 不是靠过滤器，而是把「用户与组织根 DN」改到那个 OU 上 —— 检索范围由根 DN 决定。',
  },
  {
    title: '④ OpenLDAP / 其他目录',
    code: '(&(objectClass=inetOrgPerson)(uid={login}))',
    note: '非 AD 目录没有 sAMAccountName，通常用 uid 或 cn；对应的 user_name 映射也要一起换。',
  },
]

const PITFALLS = [
  { what: '括号不配对、属性名拼错', result: '登录返回「服务暂时不可用」（配置错误），日志里是 bad_config' },
  { what: '属性名拼成了另一个真实属性', result: '条件永远为假 → 谁都搜不到 → 报「用户名或密码错误」，最难查' },
  { what: '误用 cn 或 mail 当账号名', result: '重名时检索到多条 → filter_ambiguous（提示查询条件不唯一）' },
  { what: '去掉 objectClass=user', result: '计算机、组、联系人也被当用户 → 同步建出一批垃圾账号' },
  { what: '把 & 与 | 弄反', result: '范围变得比预期宽得多，等于放开登录' },
]
</script>

<style scoped>
.help-h {
  margin: 0 0 8px;
  border-left: 3px solid #2563eb;
  padding-left: 8px;
  font-size: 12.5px;
  font-weight: 700;
  color: #1f2937;
}
.help-list {
  margin: 8px 0 0;
  padding-left: 16px;
  font-size: 11.5px;
  line-height: 1.85;
  color: #4b5563;
  list-style: disc;
}
.help-list li {
  margin-bottom: 3px;
}
.code-block {
  margin-top: 8px;
  padding: 9px 11px;
  border-radius: 8px;
  background: #0f172a;
  color: #e2e8f0;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11.5px;
  line-height: 1.75;
  white-space: pre-wrap;
  word-break: break-all;
}
</style>
