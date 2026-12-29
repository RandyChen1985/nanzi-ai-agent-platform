<template>
  <!-- 面板硬编码了固定几个键并大量使用非空断言：任一键缺失（迁移未执行 / 配置被删）
       都会在渲染期抛 TypeError，把整个参数页打成白屏。先兜住。 -->
  <div
    v-if="missingKeys.length"
    class="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2.5 text-[12px] leading-relaxed text-amber-800"
  >
    登录选项缺少 {{ missingKeys.length }} 项配置：
    <code class="rounded bg-white px-1 font-mono text-[11px]">{{ missingKeys.join('、') }}</code><br>
    请确认数据库迁移已执行（db-prod V249 / db-prod-pg V147）。
  </div>

  <div v-else class="space-y-1">
    <!-- ══ 登录方式 ══ -->
    <section class="py-4 first:pt-1">
      <header class="mb-3 flex flex-wrap items-center gap-2 rounded-r-lg border-l-[3px] border-primary bg-primary/[0.045] py-1.5 pl-2.5 pr-2">
        <h4 class="text-[13px] font-semibold text-gray-800">登录方式</h4>
        <span class="text-[11px] text-gray-400">控制登录页提供哪些入口，以及目录连接参数</span>
      </header>

      <ConfigRow :item="item('hide_login_apikey')">
        <SwitchField
          :item="item('hide_login_apikey')"
          :disabled="disabled"
          :inverted="true"
          @toggle="toggleBool(item('hide_login_apikey'))"
        />
      </ConfigRow>

      <ConfigRow :item="item('yovole_sso_enabled')">
        <SwitchField :item="item('yovole_sso_enabled')" :disabled="disabled" @toggle="toggleBool(item('yovole_sso_enabled'))" />
      </ConfigRow>

      <ConfigRow :item="item('ldap_enabled')">
        <SwitchField :item="item('ldap_enabled')" :disabled="disabled" @toggle="toggleBool(item('ldap_enabled'))" />
      </ConfigRow>

      <!-- LDAP 连接信息：本页只负责「连得上」 -->
      <template v-if="ldapOn">
        <!-- 连接信息：6 项包成一个卡片，与下方「用户过滤器」在视觉上分开 ——
             前者是「怎么连上目录」，后者是「连上之后怎么认人」，两件事。 -->
        <div class="mt-1 rounded-xl border border-gray-200 bg-gray-50/60 px-3 py-1 sm:px-4">
          <p class="flex items-center gap-1.5 pt-2 text-[11.5px] font-semibold text-gray-600">
            连接信息
            <span class="font-normal text-gray-400">连得上目录所需的参数</span>
          </p>
          <div
            v-for="key in CONNECTION_KEYS"
            :key="key"
          >
          <ConfigRow :item="item(key)">
            <!-- 目录服务地址：协议下拉 + 地址框。
                 两种填法都支持 —— 直接粘 `ldaps://ad:636` 整串，或只填 `ad:636` 另选协议。
                 保存前由 normalizeServerUrl() 统一拆成「协议 + 地址」两个键：
                 部分现场的公网入口会拦截请求体里形如 `ldaps://…` 的字面量，
                 拆开后请求体不含该串，而库里读出来的仍是完整 URL。 -->
            <div v-if="key === 'ldap_server_url'" class="flex items-center gap-2">
              <select
                :value="protocolOf(item(key)?.value || '')"
                :disabled="disabled"
                class="shrink-0 rounded-lg border border-gray-300 bg-white px-2 py-1.5 text-[12.5px] outline-none focus:border-primary disabled:bg-gray-100"
                @change="onProtocolChange(item(key), ($event.target as HTMLSelectElement).value)"
              >
                <option value="ldaps">ldaps</option>
                <option value="ldap">ldap</option>
              </select>
              <input
                :value="addressOf(item(key)?.value || '')"
                :disabled="disabled"
                placeholder="ad.example.com:636（也可直接粘贴 ldaps://ad.example.com:636）"
                class="w-full flex-1 rounded-lg border border-gray-300 px-3 py-1.5 text-[12.5px] outline-none transition-all focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
                @input="onServerUrlInput(item(key), $event)"
              />
            </div>
            <input
              v-else-if="key !== 'ldap_tls_verify'"
              :value="item(key)?.value"
              :type="key === 'ldap_bind_password' ? 'password' : 'text'"
              :disabled="disabled"
              :placeholder="PLACEHOLDERS[key] || ''"
              :class="key === 'ldap_timeout' ? 'w-24 text-center' : 'w-full'"
              class="rounded-lg border border-gray-300 px-3 py-1.5 text-[12.5px] outline-none transition-all focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @keypress="key === 'ldap_timeout' && blockNonDigit($event)"
              @focus="key === 'ldap_bind_password' && onSecretFocus(key, $event)"
              @input="onConnectionInput(key, item(key), $event)"
              @blur="key === 'ldap_timeout' ? clampNumber(item(key), 1, 60, 10) : key === 'ldap_bind_password' && onSecretBlur(key, item(key), $event)"
            />
            <SwitchField
              v-else
              :item="item(key)"
              :disabled="disabled"
              @toggle="toggleBool(item(key))"
            />
          </ConfigRow>
          </div>
        </div>

        <!-- 用户过滤器：预览与登录共用同一套范围，所以紧挨着测试/预览 -->
        <!-- 用户过滤器：独立一组（决定「连上之后怎么认人」），用点线框与连接信息区分 -->
        <div class="mt-3 rounded-xl border border-dashed border-primary/30 bg-primary/[0.025] px-3 py-1 sm:px-4">
          <ConfigRow :item="item('ldap_user_filter')">
            <input
              :value="item('ldap_user_filter')?.value"
              type="text"
              :disabled="disabled"
              placeholder="(&(objectClass=user)(sAMAccountName={login}))"
              class="w-full rounded-lg border border-gray-300 px-3 py-1.5 font-mono text-[11.5px] outline-none transition-all focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @input="syncText(item('ldap_user_filter'), $event)"
            />
            <div class="mt-1.5 flex flex-wrap items-center gap-2">
              <button
                type="button"
                class="rounded-lg border border-primary/30 bg-white px-2.5 py-1 text-[11.5px] font-semibold text-primary transition-colors hover:bg-primary/5"
                @click="filterWizardOpen = true"
              >
                用向导配置
              </button>
              <button
                type="button"
                class="rounded-lg border border-gray-300 bg-white px-2.5 py-1 text-[11.5px] font-medium text-gray-700 transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
                :disabled="scopeCounting"
                :title="'按库里已保存的过滤器数人头；改完要先保存再看'"
                @click="refreshScopeCount"
              >
                {{ scopeCounting ? '统计中…' : '试算可登录人数' }}
              </button>
              <span
                v-if="scopeCount"
                class="text-[11.5px] font-semibold"
                :class="scopeCount.mappable === scopeCount.count && !scopeCount.truncated ? 'text-emerald-600' : 'text-amber-600'"
              >
                当前范围 {{ scopeCount.count }} 个对象，其中 {{ scopeCount.mappable }} 个能登录
                <template v-if="scopeCount.mappable < scopeCount.count">
                  （{{ scopeCount.count - scopeCount.mappable }} 个映射不出登录名：字段映射的
                  user_name 指向 {{ scopeCount.search_attr }}，本目录没这个属性）
                </template>
              </span>
              <span v-else-if="scopeCountError" class="text-[11.5px] text-rose-600">{{ scopeCountError }}</span>
              <span class="text-[11px] text-gray-400">
                <strong class="text-gray-600">它同时决定三件事</strong>：登录时按什么条件找人、预览列出哪些人、同步的可建号范围
              </span>
              <button
                type="button"
                class="inline-flex items-center gap-1 text-[11px] font-semibold text-primary hover:text-primary-dark"
                @click="filterHelpOpen = true"
              >
                <span class="inline-flex h-[15px] w-[15px] items-center justify-center rounded-full border border-gray-300 text-[10px] font-bold leading-none text-gray-400">?</span>
                怎么配
              </button>
            </div>
          </ConfigRow>
        </div>

        <!-- 测试入口：四项必填没填齐就不让点 -->
        <div class="mt-1 flex flex-wrap items-center gap-2 border-t border-dashed border-gray-200 pt-3">
          <button
            type="button"
            class="rounded-lg border border-primary/30 bg-white px-3 py-1.5 text-xs font-medium text-primary transition-colors hover:bg-primary/5 disabled:cursor-not-allowed disabled:border-gray-200 disabled:text-gray-400 disabled:hover:bg-white"
            :disabled="!canTest"
            :title="canTest ? '用已保存的配置连接目录，结果在右侧抽屉' : `请先填写：${missingRequiredText}`"
            @click="emit('diagnose', 'test')"
          >
            测试连接
          </button>
          <button
            type="button"
            class="rounded-lg border border-gray-300 bg-white px-3 py-1.5 text-xs font-medium text-gray-700 transition-colors hover:border-primary hover:text-primary disabled:cursor-not-allowed disabled:border-gray-200 disabled:text-gray-400 disabled:hover:border-gray-200 disabled:hover:text-gray-400"
            :disabled="!canTest"
            :title="canTest ? '列出目录里的人，标注是否已开通' : `请先填写：${missingRequiredText}`"
            @click="emit('diagnose', 'preview')"
          >
            预览可登录用户（前 20 条）
          </button>
          <span class="text-[11px] text-gray-400">
            <template v-if="!canTest">
              还需填写：<strong class="text-amber-700">{{ missingRequiredText }}</strong>
            </template>
            <template v-else-if="dirty">当前有未保存改动，测试用的是<strong class="text-amber-700">已保存</strong>的配置</template>
            <template v-else>结果在右侧抽屉，含分步日志与完整响应</template>
          </span>
        </div>

        <!-- 账号策略 + 同步状态摘要。
             原来是纯引导文案「去哪配」，看不出同步到底有没有在跑 ——
             「总开关开着但周期是 off」这种状态最容易让人误以为会自动同步。 -->
        <div
          class="mt-3 rounded-lg border border-dashed px-3 py-2 transition-colors"
          :class="syncStateClass"
        >
          <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
            <strong class="text-[11.5px] text-gray-700">LDAP 用户同步</strong>
            <span class="inline-flex items-center gap-1.5 text-[11px] font-bold" :class="syncStatusTextClass">
              <span class="h-[7px] w-[7px] rounded-full" :class="syncDotClass"></span>
              {{ syncStatusLabel }}
            </span>
            <span
              v-if="syncStatus?.next_run_at"
              class="rounded border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-700"
            >下次：{{ syncStatus.next_run_at }}</span>
            <span
              v-else-if="syncStatus?.state === 'manual'"
              class="rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700"
            >不会自动同步</span>

            <span class="ml-auto flex items-center gap-2">
              <button
                type="button"
                class="text-[11px] font-semibold text-primary transition-colors hover:text-primary-dark"
                @click="goToSync"
              >
                前往设置 →
              </button>
            </span>
          </div>

          <!-- 上次同步结果：只在有记录时显示 -->
          <div v-if="syncStatus?.last" class="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[10.5px] text-gray-500">
            <span>上次同步 <b class="font-semibold text-gray-700">{{ syncStatus.last.created_at }}</b></span>
            <span v-if="!syncStatus.last.error_summary" class="flex flex-wrap gap-x-2">
              <span v-if="syncStatus.last.created" class="text-emerald-600">新建 <b>{{ syncStatus.last.created }}</b></span>
              <span v-if="syncStatus.last.updated" class="text-primary">更新 <b>{{ syncStatus.last.updated }}</b></span>
              <span v-if="syncStatus.last.skipped" class="text-gray-400">跳过 <b>{{ syncStatus.last.skipped }}</b></span>
              <span v-if="syncStatus.last.failed" class="text-rose-600">失败 <b>{{ syncStatus.last.failed }}</b></span>
              <span v-if="!syncStatus.last.created && !syncStatus.last.updated && !syncStatus.last.skipped && !syncStatus.last.failed" class="text-gray-400">无变化</span>
            </span>
            <span v-else class="font-semibold text-rose-600">失败 · {{ shortSyncError }}</span>
          </div>

          <p class="mt-1 text-[10.5px] leading-relaxed text-gray-400">
            账号策略（字段映射 / 初始状态 / 业务角色）在「同步 LDAP 用户」里配
          </p>
        </div>
      </template>

      <p v-else class="mt-1 rounded-lg bg-gray-50 px-3 py-2 text-[11px] text-gray-400">
        打开上方开关后，才会出现目录连接信息
      </p>

      <ConfigRow :item="item('oauth2_enabled')">
        <SwitchField :item="item('oauth2_enabled')" :disabled="disabled" @toggle="toggleBool(item('oauth2_enabled'))" />
      </ConfigRow>

      <template v-if="oauth2On">
        <div class="mt-1 rounded-xl border border-gray-200 bg-gray-50/60 px-3 py-1 sm:px-4">
          <p class="flex items-center gap-1.5 pt-2 text-[11.5px] font-semibold text-gray-600">
            连接与身份映射
            <span class="font-normal text-gray-400">标准授权码 + PKCE，单个身份提供方</span>
          </p>
          <ConfigRow :item="item('oauth2_authorization_endpoint')">
            <input
              :value="item('oauth2_authorization_endpoint')?.value"
              type="text"
              :disabled="disabled"
              :placeholder="PLACEHOLDERS.oauth2_authorization_endpoint"
              class="w-full rounded-lg border border-gray-300 px-3 py-1.5 text-[12.5px] outline-none transition-all focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @input="syncText(item('oauth2_authorization_endpoint'), $event)"
            />
          </ConfigRow>
          <ConfigRow :item="item('oauth2_token_endpoint')">
            <input
              :value="item('oauth2_token_endpoint')?.value"
              type="text"
              :disabled="disabled"
              :placeholder="PLACEHOLDERS.oauth2_token_endpoint"
              class="w-full rounded-lg border border-gray-300 px-3 py-1.5 text-[12.5px] outline-none transition-all focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @input="syncText(item('oauth2_token_endpoint'), $event)"
            />
          </ConfigRow>
          <ConfigRow :item="item('oauth2_userinfo_endpoint')">
            <input
              :value="item('oauth2_userinfo_endpoint')?.value"
              type="text"
              :disabled="disabled"
              :placeholder="PLACEHOLDERS.oauth2_userinfo_endpoint"
              class="w-full rounded-lg border border-gray-300 px-3 py-1.5 text-[12.5px] outline-none transition-all focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @input="syncText(item('oauth2_userinfo_endpoint'), $event)"
            />
          </ConfigRow>
          <ConfigRow :item="item('oauth2_client_id')">
            <input
              :value="item('oauth2_client_id')?.value"
              type="text"
              :disabled="disabled"
              :placeholder="PLACEHOLDERS.oauth2_client_id"
              class="w-full rounded-lg border border-gray-300 px-3 py-1.5 text-[12.5px] outline-none transition-all focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @input="syncText(item('oauth2_client_id'), $event)"
            />
          </ConfigRow>
          <ConfigRow :item="item('oauth2_client_secret')">
            <input
              :value="item('oauth2_client_secret')?.value"
              type="password"
              autocomplete="new-password"
              :disabled="disabled"
              :placeholder="PLACEHOLDERS.oauth2_client_secret"
              class="w-full rounded-lg border border-gray-300 px-3 py-1.5 text-[12.5px] outline-none transition-all focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @focus="onSecretFocus('oauth2_client_secret', $event)"
              @input="onConnectionInput('oauth2_client_secret', item('oauth2_client_secret'), $event)"
              @blur="onSecretBlur('oauth2_client_secret', item('oauth2_client_secret'), $event)"
            />
          </ConfigRow>
          <ConfigRow :item="item('oauth2_scopes')">
            <input
              :value="item('oauth2_scopes')?.value"
              type="text"
              :disabled="disabled"
              :placeholder="PLACEHOLDERS.oauth2_scopes"
              class="w-full rounded-lg border border-gray-300 px-3 py-1.5 text-[12.5px] outline-none transition-all focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @input="syncText(item('oauth2_scopes'), $event)"
            />
          </ConfigRow>
          <ConfigRow :item="item('oauth2_identity_claim')">
            <input
              :value="item('oauth2_identity_claim')?.value"
              type="text"
              :disabled="disabled"
              :placeholder="PLACEHOLDERS.oauth2_identity_claim"
              class="w-full rounded-lg border border-gray-300 px-3 py-1.5 text-[12.5px] outline-none transition-all focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @input="syncText(item('oauth2_identity_claim'), $event)"
            />
          </ConfigRow>
          <ConfigRow :item="item('oauth2_login_claim')">
            <input
              :value="item('oauth2_login_claim')?.value"
              type="text"
              :disabled="disabled"
              :placeholder="PLACEHOLDERS.oauth2_login_claim"
              class="w-full rounded-lg border border-gray-300 px-3 py-1.5 text-[12.5px] outline-none transition-all focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @input="syncText(item('oauth2_login_claim'), $event)"
            />
          </ConfigRow>
          <ConfigRow :item="item('oauth2_name_claim')">
            <input
              :value="item('oauth2_name_claim')?.value"
              type="text"
              :disabled="disabled"
              :placeholder="PLACEHOLDERS.oauth2_name_claim"
              class="w-full rounded-lg border border-gray-300 px-3 py-1.5 text-[12.5px] outline-none transition-all focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @input="syncText(item('oauth2_name_claim'), $event)"
            />
          </ConfigRow>
          <ConfigRow :item="item('oauth2_email_claim')">
            <input
              :value="item('oauth2_email_claim')?.value"
              type="text"
              :disabled="disabled"
              :placeholder="PLACEHOLDERS.oauth2_email_claim"
              class="w-full rounded-lg border border-gray-300 px-3 py-1.5 text-[12.5px] outline-none transition-all focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @input="syncText(item('oauth2_email_claim'), $event)"
            />
          </ConfigRow>
          <ConfigRow :item="item('oauth2_email_verified_claim')">
            <input
              :value="item('oauth2_email_verified_claim')?.value"
              type="text"
              :disabled="disabled"
              :placeholder="PLACEHOLDERS.oauth2_email_verified_claim"
              class="w-full rounded-lg border border-gray-300 px-3 py-1.5 text-[12.5px] outline-none transition-all focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @input="syncText(item('oauth2_email_verified_claim'), $event)"
            />
          </ConfigRow>
          <ConfigRow :item="{ key: 'oauth2_callback_url', value: oauth2CallbackUrl || '' }">
            <div class="flex items-center gap-2">
              <input
                :value="oauth2CallbackUrl || ''"
                type="text"
                readonly
                placeholder="请先在常规设置中配置平台对外访问地址"
                class="w-full flex-1 rounded-lg border border-gray-300 bg-gray-50 px-3 py-1.5 font-mono text-[11.5px] text-gray-600 outline-none"
              />
              <button
                type="button"
                class="shrink-0 rounded-lg border border-primary/30 bg-white px-2.5 py-1 text-[11.5px] font-semibold text-primary transition-colors hover:bg-primary/5 disabled:opacity-50"
                :disabled="!oauth2CallbackUrl"
                @click="copyCallbackUrl"
              >
                {{ callbackCopied ? '已复制' : '复制' }}
              </button>
            </div>
          </ConfigRow>
          <div class="mt-2 flex flex-wrap items-center gap-2 border-t border-dashed border-gray-200 py-2">
            <button
              type="button"
              class="rounded-lg border border-primary/30 bg-white px-3 py-1.5 text-xs font-medium text-primary transition-colors hover:bg-primary/5 disabled:cursor-not-allowed disabled:border-gray-200 disabled:text-gray-400 disabled:hover:bg-white"
              :disabled="disabled || dirty || !oauth2CanTest"
              :title="oauth2TestTitle"
              @click="emit('test-oauth2')"
            >
              用当前配置测试登录
            </button>
            <span class="text-[11px] text-gray-400">
              <template v-if="disabled">只读权限不可测试登录</template>
              <template v-else-if="dirty">请先保存当前配置，再测试登录</template>
              <template v-else-if="!oauth2CanTest">{{ oauth2TestTitle }}</template>
              <template v-else>使用已保存配置发起授权；成功后当前浏览器会切换为该 OAuth2 账号</template>
            </span>
          </div>
        </div>

        <ConfigRow :item="item('oauth2_auto_provision')">
          <SwitchField :item="item('oauth2_auto_provision')" :disabled="disabled" @toggle="toggleBool(item('oauth2_auto_provision'))" />
        </ConfigRow>
        <div v-if="oauth2AutoProvisionOn" class="mt-1 rounded-xl border border-dashed border-primary/30 bg-primary/[0.025] px-3 py-1 sm:px-4">
          <ConfigRow :item="item('oauth2_default_business_roles')">
            <RolePicker
              v-model="oauth2DefaultRoleIds"
              :roles="businessRoles"
              :disabled="disabled"
              :loading="roleLoading"
              :empty-text="roleLoadError || '暂无可用业务角色'"
              loading-text="正在加载角色…"
            />
            <p v-if="roleLoadError" class="mt-1 text-[11px] text-rose-600">{{ roleLoadError }}</p>
          </ConfigRow>
          <ConfigRow :item="item('oauth2_initial_status')">
            <select
              :value="item('oauth2_initial_status')?.value"
              :disabled="disabled"
              class="w-full rounded-lg border border-gray-300 bg-white px-2 py-1.5 text-[12.5px] outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
              @change="syncText(item('oauth2_initial_status'), $event)"
            >
              <option value="enabled">启用（建号后可直接登录）</option>
              <option value="disabled">禁用（需管理员启用后才能登录）</option>
            </select>
          </ConfigRow>
        </div>
      </template>

      <p v-else class="mt-1 rounded-lg bg-gray-50 px-3 py-2 text-[11px] text-gray-400">
        打开上方开关后，才会出现 OAuth2 连接与身份映射
      </p>

      <ConfigRow :item="item('miniprogram_enabled')">
        <SwitchField :item="item('miniprogram_enabled')" :disabled="disabled" @toggle="toggleBool(item('miniprogram_enabled'))" />
      </ConfigRow>
    </section>

    <!-- ══ 注册与密码策略 ══ -->
    <section class="py-4">
      <header class="mb-3 flex flex-wrap items-center gap-2 rounded-r-lg border-l-[3px] border-amber-400 bg-amber-50/70 py-1.5 pl-2.5 pr-2">
        <h4 class="text-[13px] font-semibold text-gray-800">注册与密码策略</h4>
        <span class="text-[11px] text-gray-400">只影响本地账号，目录账号不受此段影响</span>
      </header>

      <ConfigRow :item="item('user_registration_enabled')">
        <SwitchField :item="item('user_registration_enabled')" :disabled="disabled" @toggle="toggleBool(item('user_registration_enabled'))" />
      </ConfigRow>

      <ConfigRow :item="item('password_expire_days')">
        <div class="flex items-center gap-1.5">
          <input
            :value="item('password_expire_days')?.value"
            type="text"
            inputmode="numeric"
            :disabled="disabled"
            class="w-24 rounded-lg border border-gray-300 px-3 py-1.5 text-center text-[12.5px] outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
            @keypress="blockNonDigit($event)"
            @input="filterDigits(item('password_expire_days'), $event)"
            @blur="clampNumber(item('password_expire_days'), 1, 3650, 90)"
          />
          <span class="text-[11px] text-gray-500">天（1-3650）</span>
        </div>
      </ConfigRow>
    </section>

    <!-- ══ 登录日志 ══ -->
    <section class="py-4 last:pb-1">
      <header class="mb-3 flex flex-wrap items-center gap-2 rounded-r-lg border-l-[3px] border-violet-400 bg-violet-50/70 py-1.5 pl-2.5 pr-2">
        <h4 class="text-[13px] font-semibold text-gray-800">登录日志</h4>
        <span class="text-[11px] text-gray-400">查询入口在「用户管理 › 登录日志」</span>
      </header>

      <ConfigRow :item="item('login_log_retention_days')">
        <div class="flex items-center gap-1.5">
          <input
            :value="item('login_log_retention_days')?.value"
            type="text"
            inputmode="numeric"
            :disabled="disabled"
            class="w-24 rounded-lg border border-gray-300 px-3 py-1.5 text-center text-[12.5px] outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-gray-100"
            @keypress="blockNonDigit($event)"
            @input="filterDigits(item('login_log_retention_days'), $event)"
            @blur="clampNumber(item('login_log_retention_days'), 30, 3650, 180)"
          />
          <span class="text-[11px] text-gray-500">天（30-3650）</span>
        </div>
      </ConfigRow>
    </section>
  </div>

  <LdapFilterHelpModal :visible="filterHelpOpen" @close="filterHelpOpen = false" />
  <LdapFilterWizard
    :visible="filterWizardOpen"
    :current="item('ldap_user_filter')?.value || ''"
    :mapped-login-attr="mappedLoginAttr"
    @close="filterWizardOpen = false"
    @apply="onWizardApply"
  />
</template>

<script setup lang="ts">
import { computed, h, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import LdapFilterHelpModal from './LdapFilterHelpModal.vue'
import LdapFilterWizard from './LdapFilterWizard.vue'
import RolePicker from './RolePicker.vue'
import axios from '../../utils/axios'

/**
 * 参数设置 ›「登录选项」分组的专用面板。
 *
 * 只负责「登录页提供哪些入口 + 目录连得上」。
 * 账号策略（字段映射 / 初始状态 / 业务角色 / 定时同步）在
 * 「用户管理 › 同步 LDAP 用户」抽屉里 —— 它们与定时同步同源，
 * 放在一起才不会在参数页与用户页之间来回跳。
 *
 * 分组用色块条区分，不编号：编号会在增删分组时不断变形，而颜色只是视觉分区。
 */
interface ConfigItem {
  key: string
  value: string
  description?: string
  is_secret?: boolean
  readonly?: boolean
}

const props = defineProps<{
  items: ConfigItem[]
  disabled?: boolean
  /** 分组内是否有未保存改动。测试/预览读的是库里已保存的配置，必须提示。 */
  dirty?: boolean
  /** OAuth2 回调地址只读展示；由系统配置页按平台对外地址拼好传入。 */
  oauth2CallbackUrl?: string
  /** 后端 /configs/oauth2/meta 返回的实际可用态；为 false 时禁止发起测试登录。 */
  oauth2LoginAvailable?: boolean | null
}>()
const emit = defineEmits<{
  (e: 'diagnose', mode: 'test' | 'preview'): void
  (e: 'test-oauth2'): void
}>()

const router = useRouter()
const filterHelpOpen = ref(false)
const filterWizardOpen = ref(false)
/** 「当前范围 N 人可登录」：按库里已保存的过滤器统计 */
const scopeCounting = ref(false)
const scopeCount = ref<{
  count: number
  mappable: number
  truncated?: boolean
  search_attr?: string
} | null>(null)
const scopeCountError = ref('')

const businessRoles = ref<Array<{ id: number; name: string; code?: string }>>([])
const callbackCopied = ref(false)
const roleLoading = ref(true)
const roleLoadError = ref('')

async function loadRoles() {
  roleLoading.value = true
  roleLoadError.value = ''
  try {
    const res = await axios.get('/api/portal/roles', { params: { page: 1, size: 100 } })
    const items = Array.isArray(res.data?.items) ? res.data.items : []
    // code=admin 的业务角色会被权限聚合当作系统管理员，不能作为 OAuth2
    // 自动建号默认角色；后端的角色 ID 过滤是最终防线，这里同时避免误选。
    businessRoles.value = items.filter(
      (role: { code?: string }) => String(role?.code || '').trim().toLowerCase() !== 'admin',
    )
  } catch {
    businessRoles.value = []
    roleLoadError.value = '角色列表加载失败，可能缺少角色查看权限；请联系管理员授权后重试'
  } finally {
    roleLoading.value = false
  }
}

const copyCallbackUrl = async () => {
  const value = props.oauth2CallbackUrl || ''
  if (!value) return
  try {
    await navigator.clipboard.writeText(value)
    callbackCopied.value = true
    window.setTimeout(() => { callbackCopied.value = false }, 1500)
  } catch {
    /* 非 https 下剪贴板不可用，用户可手动选中复制 */
  }
}

/** 字段映射里的 user_name 属性，作为向导「登录名比对属性」的默认值。 */
const mappedLoginAttr = computed(() => {
  try {
    const map = JSON.parse(item('ldap_attr_map')?.value || '{}')
    return typeof map.user_name === 'string' && map.user_name.trim() ? map.user_name.trim() : ''
  } catch {
    return ''
  }
})

/**
 * 同步状态摘要：开没开、会不会自己跑、下次几点、上次跑成什么样。
 *
 * 只读配置 + 一条最近日志，不发任何目录请求 —— 打开参数页不该因为目录不可达而卡住。
 */
interface SyncStatus {
  state: 'disabled' | 'manual' | 'scheduled'
  login_enabled: boolean
  sync_enabled: boolean
  schedule: string
  schedule_label: string
  next_run_at: string | null
  last: {
    created_at: string | null
    created: number
    updated: number
    skipped: number
    failed: number
    error_summary: string
  } | null
}
const syncStatus = ref<SyncStatus | null>(null)

const syncStatusLabel = computed(() => {
  const st = syncStatus.value
  if (!st) return ''
  if (st.state === 'scheduled') return st.schedule_label
  if (st.state === 'manual') return '仅手动'
  return '未启用'
})
const syncStatusTextClass = computed(() => {
  const state = syncStatus.value?.state
  if (state === 'scheduled') return 'text-emerald-600'
  if (state === 'manual') return 'text-primary'
  return 'text-gray-400'
})
const syncDotClass = computed(() => {
  const state = syncStatus.value?.state
  if (state === 'scheduled') return 'bg-emerald-500 shadow-[0_0_0_3px_rgba(5,150,105,0.14)]'
  if (state === 'manual') return 'bg-primary shadow-[0_0_0_3px_rgba(37,99,235,0.14)]'
  return 'bg-gray-300'
})
const syncStateClass = computed(() => {
  const state = syncStatus.value?.state
  if (state === 'scheduled') return 'border-emerald-200 bg-emerald-50/40'
  if (state === 'manual') return 'border-primary/25 bg-primary/[0.025]'
  return 'border-gray-200 bg-gray-50/60'
})
/** 整体失败时摘要可能很长，只留冒号前那一段 */
const shortSyncError = computed(
  () => (syncStatus.value?.last?.error_summary || '').split(/[：:]/)[0],
)

async function refreshSyncStatus() {
  try {
    const res = await axios.get('/api/portal/management/ldap-sync-status')
    syncStatus.value = res.data?.data || null
  } catch {
    // 拿不到状态就不显示摘要（不打扰用户，也不阻塞参数页）
    syncStatus.value = null
  }
}

// 面板切进「登录选项」时拉一次；摘要反映的是**库里已保存**的状态，
// 本地改了开关没保存时不该跟着变，所以不 watch 配置值。
onMounted(() => {
  void refreshSyncStatus()
  void loadRoles()
})

async function refreshScopeCount() {
  scopeCounting.value = true
  scopeCountError.value = ''
  scopeCount.value = null
  try {
    const res = await axios.get('/api/portal/auth/ldap/scope-count')
    scopeCount.value = res.data?.data || null
  } catch (e: any) {
    scopeCountError.value =
      (typeof e?.response?.data?.detail === 'string' && e.response.data.detail) ||
      '统计失败，请检查连接配置'
  } finally {
    scopeCounting.value = false
  }
}

/**
 * 向导生成的结果写回两个键：
 *   - ldap_user_filter —— 生成的过滤器
 *   - ldap_attr_map    —— 同步把 user_name 指向同一个目录属性
 *
 * 后者是必须的：过滤器的 `{login}` 条件与字段映射的 user_name 若指向不同属性，
 * 会出现「登录检索得到、但映射取不出登录名」的割裂状态（预览 0 人、同步空转）。
 */
const onWizardApply = (filter: string, loginAttr: string) => {
  const target = item('ldap_user_filter')
  if (target) target.value = filter

  const mapItem = item('ldap_attr_map')
  if (mapItem && loginAttr) {
    let map: Record<string, any> = {}
    try {
      map = JSON.parse(mapItem.value || '{}')
      if (!map || typeof map !== 'object' || Array.isArray(map)) map = {}
    } catch {
      map = {}
    }
    if (map.user_name !== loginAttr) {
      map.user_name = loginAttr
      mapItem.value = JSON.stringify(map)
    }
  }
  filterWizardOpen.value = false
}

const CONNECTION_KEYS = [
  'ldap_server_url',
  'ldap_base_dn',
  'ldap_bind_dn',
  'ldap_bind_password',
  'ldap_tls_verify',
  'ldap_timeout',
]

const PLACEHOLDERS: Record<string, string> = {
  ldap_server_url: 'ldaps://dc.example.com:636',
  ldap_base_dn: 'OU=总部,DC=example,DC=com',
  ldap_bind_dn: 'CN=ldap-reader,CN=ServiceAccounts,DC=...',
  ldap_bind_password: '服务账号密码（保存后回显为掩码）',
  oauth2_authorization_endpoint: 'https://idp.example.com/oauth2/authorize',
  oauth2_token_endpoint: 'https://idp.example.com/oauth2/token',
  oauth2_userinfo_endpoint: 'https://idp.example.com/oauth2/userinfo',
  oauth2_client_id: 'OAuth2 Client ID',
  oauth2_client_secret: 'Client Secret（保存后回显为掩码）',
  oauth2_scopes: 'profile email',
  oauth2_identity_claim: 'sub',
  oauth2_login_claim: 'preferred_username',
  oauth2_name_claim: 'name',
  oauth2_email_claim: 'email',
  oauth2_email_verified_claim: '留空则按邮箱字段自动推导（如 email_verified）',
}

/** 面板必需的键；缺任一项就不渲染（否则非空断言会让整页崩掉）。 */
const REQUIRED_ITEM_KEYS = [
  'ldap_server_protocol',
  'hide_login_apikey',
  'yovole_sso_enabled',
  'ldap_enabled',
  'ldap_server_url',
  'ldap_base_dn',
  'ldap_bind_dn',
  'ldap_bind_password',
  'ldap_tls_verify',
  'ldap_timeout',
  'ldap_user_filter',
  'oauth2_enabled',
  'oauth2_authorization_endpoint',
  'oauth2_token_endpoint',
  'oauth2_userinfo_endpoint',
  'oauth2_client_id',
  'oauth2_client_secret',
  'oauth2_scopes',
  'oauth2_identity_claim',
  'oauth2_login_claim',
  'oauth2_name_claim',
  'oauth2_email_claim',
  'oauth2_email_verified_claim',
  'oauth2_auto_provision',
  'oauth2_default_business_roles',
  'oauth2_initial_status',
  'miniprogram_enabled',
  'user_registration_enabled',
  'password_expire_days',
  'login_log_retention_days',
]

const LABELS: Record<string, string> = {
  hide_login_apikey: '显示 API Key 登录入口',
  yovole_sso_enabled: 'SSO 统一认证',
  ldap_enabled: '启用 LDAP / AD 目录登录',
  ldap_server_url: '目录服务地址',
  ldap_base_dn: '用户与组织根 DN',
  ldap_bind_dn: '连接账号 DN',
  ldap_bind_password: '连接账号密码',
  ldap_tls_verify: '校验服务器证书',
  ldap_timeout: '连接超时',
  ldap_user_filter: '用户过滤器',
  oauth2_enabled: '启用 OAuth2 登录',
  oauth2_authorization_endpoint: '授权端点',
  oauth2_token_endpoint: 'Token 端点',
  oauth2_userinfo_endpoint: 'UserInfo 端点',
  oauth2_client_id: 'Client ID',
  oauth2_client_secret: 'Client Secret',
  oauth2_scopes: '请求的 Scopes',
  oauth2_identity_claim: '唯一身份字段',
  oauth2_login_claim: '登录名字段',
  oauth2_name_claim: '显示名字段',
  oauth2_email_claim: '邮箱字段',
  oauth2_email_verified_claim: '邮箱验证标志字段',
  oauth2_auto_provision: '首次登录自动创建账号',
  oauth2_default_business_roles: '默认业务角色',
  oauth2_initial_status: '自动建号初始状态',
  oauth2_callback_url: '回调地址',
  miniprogram_enabled: '微信小程序微端',
  user_registration_enabled: '允许自助申请账号',
  password_expire_days: '本地密码修改周期',
  login_log_retention_days: '登录日志保留天数',
}

const HINTS: Record<string, string> = {
  hide_login_apikey: '关闭后登录页不再展示该选项卡；脚本与集成场景可开启',
  ldap_tls_verify: '内网自签证书需关闭，否则 TLS 握手直接失败',
  ldap_timeout: '目录不可达时，登录页会在该时间内给出提示而不是一直转圈',
  ldap_bind_password: '框里显示的是掩码；要改就直接输入新密码（会整体替换），不改就别动它',
  ldap_user_filter: '在根 DN 下检索用户的 LDAP filter；{login} 会被替换成登录框输入（已转义）',
  oauth2_enabled: '开启并填写完整后，登录页才会出现 OAuth2 登录页签',
  oauth2_authorization_endpoint: '支持 http/https；请填写身份提供方的授权端点完整 URL',
  oauth2_token_endpoint: '服务端用授权码换 access token 的端点，不经过浏览器',
  oauth2_userinfo_endpoint: '服务端携带 access token 读取用户身份 JSON 的端点',
  oauth2_client_id: '在身份提供方登记的 Client ID',
  oauth2_client_secret: '框里显示的是掩码；要改就直接输入新密钥（整体替换），不改就别动它',
  oauth2_scopes: '多个 scope 用空格分隔；若要用邮箱匹配，请确保能读取邮箱字段',
  oauth2_identity_claim: 'UserInfo JSON 中的字段路径，支持点号；用于绑定外部身份，建议使用稳定且唯一的字段',
  oauth2_login_claim: '首次登录时，先按该字段匹配平台账号名（大小写不敏感）',
  oauth2_name_claim: '自动建号时作为显示名；找不到时退回登录名',
  oauth2_email_claim: '邮箱字段的点号路径（默认 email）',
  oauth2_email_verified_claim: '留空时按最终邮箱字段推导（email → email_verified、contact.email → contact.email_verified）；验证标志为真时该邮箱才参与匹配与自动建号',
  oauth2_auto_provision: '关闭时仅允许已开通的平台账号；打开后首次登录会自动创建账号',
  oauth2_default_business_roles: '只分配平台里真实存在的角色；系统身份固定为普通用户',
  oauth2_initial_status: '选禁用时账号创建并绑定后会处于禁用状态，需管理员启用后才能登录',
  oauth2_callback_url: '请把该地址登记到身份提供方（IdP）的允许回调列表中',
  miniprogram_enabled: '微端自动开户与签票，与登录页的 Tab 无关',
  user_registration_enabled: '开启后登录页出现「申请账号」，提交后为待审核',
}

const SWITCH_TEXT: Record<string, { on: string; off: string }> = {
  // 注意：库里存的是 hide_login_apikey（true=隐藏），界面呈现的是「显示」
  hide_login_apikey: { on: '已开启 · 登录页展示 API Key 选项卡', off: '已关闭 · 登录页不展示' },
  yovole_sso_enabled: { on: '已开启', off: '已关闭' },
  ldap_enabled: { on: '已开启', off: '已关闭' },
  ldap_tls_verify: { on: '已开启 · 校验证书', off: '已关闭 · 跳过校验' },
  oauth2_enabled: { on: '已开启 · 必填项齐全后登录页展示 OAuth2 页签', off: '已关闭' },
  oauth2_auto_provision: { on: '已开启 · 首次登录自动建号', off: '已关闭 · 仅允许已开通账号' },
  miniprogram_enabled: { on: '已开启', off: '已关闭' },
  user_registration_enabled: { on: '已开启 · 登录页展示「申请账号」', off: '已关闭' },
}

const item = (key: string) => props.items.find((x) => x.key === key)
const missingKeys = computed(() => REQUIRED_ITEM_KEYS.filter((key) => !item(key)))

const isOn = (value?: string) => (value || '').trim() === 'true'
const toggleBool = (target?: ConfigItem) => {
  if (!target) return
  target.value = isOn(target.value) ? 'false' : 'true'
}

const labelOf = (key?: string) => (key ? LABELS[key] || key : '')
const hintOf = (key?: string) => (key ? HINTS[key] || '' : '')
const switchTextOf = (key?: string) => SWITCH_TEXT[key || ''] || { on: '已开启', off: '已关闭' }

const ldapOn = computed(() => isOn(item('ldap_enabled')?.value))
const oauth2On = computed(() => isOn(item('oauth2_enabled')?.value))
const oauth2AutoProvisionOn = computed(() => isOn(item('oauth2_auto_provision')?.value))

const OAUTH2_TEST_REQUIRED_KEYS = [
  'oauth2_authorization_endpoint',
  'oauth2_token_endpoint',
  'oauth2_userinfo_endpoint',
  'oauth2_client_id',
  'oauth2_client_secret',
]
const oauth2MissingTestKeys = computed(() =>
  OAUTH2_TEST_REQUIRED_KEYS.filter((key) => !(item(key)?.value || '').trim()),
)
const oauth2ServerUnavailable = computed(() =>
  !props.dirty
  && oauth2On.value
  && Boolean((props.oauth2CallbackUrl || '').trim())
  && oauth2MissingTestKeys.value.length === 0
  && props.oauth2LoginAvailable === false,
)
const oauth2CanTest = computed(() =>
  oauth2On.value
  && Boolean((props.oauth2CallbackUrl || '').trim())
  && oauth2MissingTestKeys.value.length === 0
  && !oauth2ServerUnavailable.value,
)
const oauth2TestTitle = computed(() => {
  if (!oauth2On.value) return '请先开启 OAuth2 登录'
  if (!(props.oauth2CallbackUrl || '').trim()) {
    return '请先配置并保存平台对外访问地址，生成回调地址'
  }
  if (oauth2MissingTestKeys.value.length) {
    return `请先填写并保存：${oauth2MissingTestKeys.value.map((key) => labelOf(key)).join('、')}`
  }
  if (oauth2ServerUnavailable.value) {
    return '已保存的 OAuth2 配置在服务端不可用（例如 Client Secret 无法解密），请重新录入密钥并保存'
  }
  return '使用已保存配置测试 OAuth2 登录'
})

const oauth2DefaultRoleIds = computed<number[]>({
  get() {
    try {
      const parsed = JSON.parse(item('oauth2_default_business_roles')?.value || '[]')
      return Array.isArray(parsed)
        ? parsed.map(Number).filter((n: number) => Number.isInteger(n) && n > 0)
        : []
    } catch {
      return []
    }
  },
  set(value: number[]) {
    const target = item('oauth2_default_business_roles')
    if (target) target.value = JSON.stringify(Array.isArray(value) ? value : [])
  },
})

/** 连接测试的必填项。少一项就不让点 —— 点了只会拿到一句「xxx 未配置」。 */
const REQUIRED_KEYS = ['ldap_server_url', 'ldap_base_dn', 'ldap_bind_dn', 'ldap_bind_password']
const missingRequired = computed(() => REQUIRED_KEYS.filter((key) => !(item(key)?.value || '').trim()))
const canTest = computed(() => missingRequired.value.length === 0)
const missingRequiredText = computed(() => missingRequired.value.map((key) => labelOf(key)).join('、'))

const goToSync = () => {
  void router.push({ name: 'Users' })
}

// ---------------- 文本输入与数字输入 ----------------

/** 普通文本输入：直接回写（不用 v-model，避免 type 变化时被 cast 成非字符串）。 */
const syncText = (target: ConfigItem | undefined, event: Event) => {
  if (!target) return
  target.value = (event.target as HTMLInputElement).value
}

/**
 * 连接信息输入的统一入口。
 *
 * 同一个 input 元素上不能挂两个 @input（编译期直接报 Duplicate attribute），
 * 所以按 key 分派：超时走数字过滤，其余直接回写。
 */
/** 从完整 URL 或裸地址里取协议；取不到时给默认值。 */
const protocolOf = (raw: string): string => {
  const text = (raw || '').trim()
  const match = /^([a-zA-Z][\w+.-]*):\/\//.exec(text)
  const scheme = (match?.[1] || '').toLowerCase()
  return scheme === 'ldap' ? 'ldap' : 'ldaps'
}

/** 去掉协议前缀，只留 `主机:端口`。 */
const addressOf = (raw: string): string => (raw || '').trim().replace(/^[a-zA-Z][\w+.-]*:\/\//, '')

/**
 * 把地址框里的内容归一成「协议 + 地址」两个键。
 *
 * 直接粘整串 `ldaps://ad:636` 时，协议写进 ldap_server_protocol、地址栏只留 `ad:636`。
 * 这样保存请求体里不出现该字面量，同时用户不需要改自己的填写习惯。
 */
const applyServerUrl = (target: ConfigItem | undefined, raw: string) => {
  if (!target) return
  const text = (raw || '').trim()
  // 协议以用户填的为准（填了完整 URL 就以 URL 里的协议为准）
  const protocol = protocolOf(text)
  const address = addressOf(text)
  target.value = address
  const protoItem = item('ldap_server_protocol')
  if (protoItem) protoItem.value = protocol
}

const onServerUrlInput = (target: ConfigItem | undefined, event: Event) => {
  const el = event.target as HTMLInputElement
  // 失焦前先让用户看到自己粘贴的原样，避免边打字边被改写
  applyServerUrl(target, el.value)
}

const onProtocolChange = (target: ConfigItem | undefined, protocol: string) => {
  const protoItem = item('ldap_server_protocol')
  if (protoItem) protoItem.value = protocol
  // 地址框里若残留旧协议，跟着更新
  if (target) applyServerUrl(target, `${protocol}://${addressOf(target.value || '')}`)
}

const onConnectionInput = (key: string, target: ConfigItem | undefined, event: Event) => {
  if (key === 'ldap_timeout') {
    filterDigits(target, event)
    return
  }
  if (key === 'ldap_bind_password' || key === 'oauth2_client_secret') {
    // 回显的是服务端掩码。只剔除「当前字段这次聚焦时记下的那一段掩码」：
    // 合法新密钥里本来就包含 **** 时不能把它一起删掉，也不能跨字段串值。
    const el = event.target as HTMLInputElement
    const backup = secretBackups.get(key) || ''
    if (backup && el.value.startsWith(backup) && el.value !== backup) {
      const cleaned = el.value.slice(backup.length)
      el.value = cleaned
      if (target) target.value = cleaned
      return
    }
  }
  syncText(target, event)
}

/** 掩码框获得焦点时全选，直接输入就是整体替换；按配置键分别记下原掩码，避免跨字段串值。 */
const secretBackups = new Map<string, string>()
const onSecretFocus = (key: string, event: Event) => {
  const el = event.target as HTMLInputElement
  secretBackups.delete(key)
  if (/\*{4,}/.test(el.value)) {
    secretBackups.set(key, el.value)
    el.select()
  }
}

/**
 * 掩码框失焦：如果被清空了就恢复当前字段的原掩码。
 *
 * 后端对「原掩码」判定为未改动并跳过覆盖，但**空串不会被跳过** ——
 * 管理员全选后按退格清空，保存下去就把连接密码存成空，LDAP/OAuth2 立刻不可用。
 */
const onSecretBlur = (key: string, target: ConfigItem | undefined, event: Event) => {
  const el = event.target as HTMLInputElement
  const backup = secretBackups.get(key) || ''
  secretBackups.delete(key)
  if (el.value.trim()) return
  if (!backup) return
  el.value = backup
  if (target) target.value = backup
}

const blockNonDigit = (event: KeyboardEvent) => {
  if (event.key.length === 1 && !/[0-9]/.test(event.key)) event.preventDefault()
}

/**
 * 数字输入只收数字。
 *
 * 刻意用 type="text" + inputmode="numeric" 而不是 type="number"：
 * Vue 的 v-model 在 type="number" 上会把值 cast 成 number，
 * 而 ConfigItem.value 必须是字符串（后端 PUT /configs 的 value: str），
 * 交成数字会让整批保存 422 —— 连带同一次保存里的其它项全部没存进去。
 */
const filterDigits = (target: ConfigItem | undefined, event: Event) => {
  if (!target) return
  const el = event.target as HTMLInputElement
  const digits = el.value.replace(/[^0-9]/g, '')
  if (el.value !== digits) el.value = digits
  target.value = digits
}

/**
 * 数字输入失焦时归一到区间内。
 *
 * `fallback` 用于「用户把框清空了」的情况 —— 绝不能夹到 low：
 * `password_expire_days` 的下限是 1，清空后夹到 1 会让**全平台**账号
 * 次日被迫改密，一次误操作就能造成大面积影响。
 */
const clampNumber = (
  target: ConfigItem | undefined,
  low: number,
  high: number,
  fallback: number,
) => {
  if (!target) return
  const raw = parseInt(String(target.value || '').replace(/[^0-9]/g, ''), 10)
  const safe = Number.isFinite(raw) ? Math.min(high, Math.max(low, raw)) : fallback
  target.value = String(safe)
}

// ---------------- 布局件 ----------------

/**
 * 左列：中文标签 + 后端描述；右列：控件 + 「为什么」补充说明。
 *
 * 标题用中文标签而不是配置键 —— 对管理员来说 `ldap_server_url` 不是文案，
 * 键名留在 title 里供需要时 hover 查看。
 */
const ConfigRow = (props2: any, { slots }: any) =>
  h(
    'div',
    {
      class: 'grid grid-cols-1 gap-2 py-3 md:grid-cols-[260px_minmax(0,1fr)] md:gap-6',
      // 参数搜索靠 config-item-<key> 定位并高亮；面板不挂这个 id 时，
      // 搜到登录分组里的键点进去「不滚动、不高亮」，看起来像搜索坏了。
      id: props2.item ? `config-item-${props2.item.key}` : undefined,
      'data-tour': props2.item ? `config-${props2.item.key}` : undefined,
    },
    [
      h('div', { class: 'min-w-0' }, [
        h(
          'div',
          { class: 'flex items-center gap-1.5', title: props2.item?.key || '' },
          [h('span', { class: 'text-[12.5px] font-semibold text-gray-800' }, labelOf(props2.item?.key))],
        ),
        props2.item?.description
          ? h('p', { class: 'mt-1 text-[11px] leading-relaxed text-gray-400' }, props2.item.description)
          : null,
      ]),
      h('div', { class: 'min-w-0' }, [
        ...(slots.default ? slots.default() : []),
        hintOf(props2.item?.key)
          ? h('p', { class: 'mt-1.5 text-[11px] leading-relaxed text-gray-400' }, hintOf(props2.item?.key))
          : null,
      ]),
    ],
  )

/**
 * 开关。
 *
 * `inverted` 用于「配置键语义与界面语义相反」的项（如 hide_login_apikey：
 * 库里存「隐藏」，界面要表达「显示」）。开关状态取反，toggle 逻辑不用变 ——
 * 两次取反互相抵消，写回库里的仍是同一套语义。
 */
const SwitchField = (props2: any, { emit: emitInner }: any) => {
  const raw = isOn(props2.item?.value)
  // 注意：`<Comp inverted />` 这种无值写法传进来的是空字符串（falsy），
  // 直接 `props2.inverted ? ...` 会让取反静默失效 —— 表现为「界面显示已开启、
  // 库里存的却是隐藏，登录页不展示」，最难对上。这里两种写法都认。
  const inverted = props2.inverted === true || props2.inverted === ''
  const checked = inverted ? !raw : raw
  return h('div', { class: 'flex items-center gap-2' }, [
    h(
      'button',
      {
        type: 'button',
        role: 'switch',
        'aria-checked': checked,
        disabled: props2.disabled,
        onClick: () => emitInner('toggle'),
        class: [
          'relative inline-flex h-6 w-11 shrink-0 items-center rounded-full border-2 border-transparent transition-colors',
          checked ? 'bg-primary' : 'bg-gray-200',
          props2.disabled ? 'cursor-not-allowed opacity-50' : 'cursor-pointer',
        ].join(' '),
      },
      [
        h('span', {
          class: [
            'inline-block h-5 w-5 transform rounded-full bg-white shadow transition-transform',
            checked ? 'translate-x-5' : 'translate-x-0',
          ].join(' '),
        }),
      ],
    ),
    h(
      'span',
      { class: checked ? 'text-xs font-semibold text-emerald-600' : 'text-xs text-gray-500' },
      checked ? switchTextOf(props2.item?.key).on : switchTextOf(props2.item?.key).off,
    ),
  ])
}
</script>
