<script setup>
import { ref, computed, onMounted } from 'vue'
import { useConfigStore } from '../stores/config'

const configStore = useConfigStore()
const editingKey = ref(null)
const editValue = ref('')

const searchQuery = ref('')
const selectedGroup = ref('全部')

// Config categories and descriptions
const configDescriptions = {
  // ===== 云盘 / 网盘 =====
  quark_cookie: '夸克网盘登录 Cookie。\n作用：解析夸克分享、获取直链、转存和转码。\n获取：浏览器登录 pan.quark.cn → F12 → Network → 任意请求的 Request Headers 里复制完整 Cookie。\n注意：等同于账号凭据，泄露后他人可直接使用你的网盘；过期后需重新获取。',
  quark_token_cookie: '夸克网盘 Token Cookie（可选）。\n一般无需填写；少数接口在 Cookie 之外还需要 token 时才使用。',
  uc_cookie: 'UC 网盘登录 Cookie。\n作用：解析 UC 分享、获取直链/转存。',
  uc_token_cookie: 'UC 网盘 Token Cookie（可选）。\n一般无需填写。',
  ali_token: '阿里云盘 access_token。\n作用：解析阿里云盘分享。\n注意：有有效期，过期后需用 ali_refresh_token 刷新或重新获取。',
  ali_refresh_token: '阿里云盘 refresh_token。\n作用：自动续期 access_token，建议与 ali_token 同时配置。',
  baidu_cookie: '百度网盘 Cookie（BDUSS、STOKEN 等）。\n作用：解析百度网盘分享。\n注意：百度风控较严，频繁请求容易触发验证。',
  pikpak_token: 'PikPak 账号 Token。\n作用：解析 PikPak 分享。',
  xun_username: '迅雷账号（手机号/邮箱）。\n作用：自动登录并获取 xun_auth。',
  xun_password: '迅雷账号密码。\n作用：自动登录并获取 xun_auth。',
  xun_auth: '迅雷登录后的认证令牌。\n通常由账号密码自动获取，也可手动填写；过期后需重新登录。',
  xun_user_id: '迅雷用户 ID（通常自动获取）。',
  device_id: '迅雷设备 ID（通常自动获取，用于风控识别）。',
  xun_refresh_token: '迅雷刷新令牌（通常自动获取，用于续期）。',
  yun_account: '移动云盘账号。',
  yun_cookie: '移动云盘 Cookie。\n作用：解析移动云盘分享。',
  cloud_account: '通用云盘账号（部分源使用）。',
  cloud_password: '通用云盘密码（部分源使用）。',
  cloud_cookie: '通用云盘 Cookie（部分源使用）。',
  pan_passport: '通用网盘账号（部分源使用）。',
  pan_password: '通用网盘密码（部分源使用）。',
  pan_auth: '通用网盘认证令牌（部分源使用）。',

  // ===== 视频平台 =====
  bili_cookie: 'Bilibili 登录 Cookie（SESSDATA 等）。\n作用：解析 B 站高清/会员资源；不填通常只能取公开清晰度。',

  // ===== AI 服务 =====
  spark_ai_authKey: '讯飞星火 AI 的 authKey。\n作用：AI 相关能力（名称匹配、摘要等）。',
  deepseek_apiKey: 'DeepSeek API Key。\n作用：选择 now_ai=2 时使用。',
  kimi_apiKey: 'Kimi（月之暗面）API Key。\n作用：选择 now_ai=3 时使用。',
  now_ai: '当前使用的 AI 服务。\n取值：1=讯飞星火，2=DeepSeek，3=Kimi。',
  sparkBotObject: '讯飞星火机器人配置对象（JSON）。\n一般保持默认 {}；需要时填写 appId/apiKey/apiSecret 等字段。',

  // ===== 代理设置 =====
  enable_media_proxy: '【视频流代理总开关】\n1=开启（默认）：/mediaProxy 会把视频字节从上游中转给播放器，兼容性最好，但会消耗本服务器的出口带宽（看一次 ≈ 文件大小 × 人数）。\n0=关闭：/mediaProxy 直接返回 403，同时播放接口会自动剔除所有 /mediaProxy 代理线路，只保留直链/本地代理线路。\n适用：想节省服务器流量费，或只让播放器走直链。\n注意：关闭后，必须依赖 Cookie/防盗链头的线路（如夸克直链）在浏览器里可能播不了，请改用支持自定义 Header 的原生播放器。',
  play_proxy_mode: '播放代理的转发模式（注意：这不是开关）。\n1=内存加速（默认）：边下边发，适合大多数场景。\n2=磁盘分块加速：先落盘分块再发送，适合大文件/网络抖动。\n要关闭代理请改 enable_media_proxy，不要改这里。',
  play_local_proxy_type: '客户端“本地代理”的类型。\n1=不夜代理（默认，127.0.0.1:5575）。\n2=mediaGo（127.0.0.1:7777）。\n说明：这是运行在用户设备上的第三方代理，不是本服务器；远程用户没安装时该线路必然不可用。',
  enable_system_proxy: '是否启用系统级出站代理。\n1=启用（默认），0=禁用。\n作用：源抓取网页时是否读取系统代理/DoH 配置，与视频播放代理无关。',
  PROXY_AUTH: '代理播放授权码。\n用于 /m3u8-proxy、/unified-proxy、/file-proxy 等需要 auth 参数的代理接口，请求需带 ?auth=此值。\n默认 drpys，建议改成随机长字符串。\n注意：/mediaProxy 不受此值控制，它由 enable_media_proxy 控制。',
  enable_doh: '是否启用 DoH（DNS over HTTPS）。\n0=禁用（默认），1=启用。\n作用：规避 DNS 污染；启用后可能略增延迟。',
  allow_forward: '是否允许 /req/* 通用转发接口。\n0=禁用（默认），1=允许。\n风险：开启后任何人都能借服务器转发请求，可能被滥用，非必要勿开。',
  allow_ftp_cache_clear: '是否允许通过接口清理 FTP 缓存。\n0=禁用（默认），1=允许。',
  allow_webdav_cache_clear: '是否允许通过接口清理 WebDAV 缓存。\n0=禁用（默认），1=允许。',
  unified_proxy_self_redirect: '全能代理遇到“指向本服务自身”的链接时的处理方式。\n0=回环转发（默认，兼容不跟随 302 的客户端）。\n1=302 重定向（少一次转发，但要求客户端跟随跳转）。',

  // ===== 引擎设置 =====
  enable_dr2: '是否启用 DR2 引擎。\n1=启用，0=禁用。',
  enable_py: 'Python 引擎开关。\n0=禁用，1=启用，2=自动（检测到 Python 环境才启用）。',
  enable_php: 'PHP 引擎开关。\n1=启用，0=禁用。',
  enable_cat: 'CatVod 引擎开关。\n0=禁用，1=启用，2=自动。',
  enable_old_config: '是否兼容旧版配置格式。\n0=否（默认），1=是。\n仅在迁移老配置时临时开启。',
  enable_self_jx: '是否启用自建解析（jx 目录下的解析脚本）。\n0=否，1=是。',

  // ===== 仓库配置 =====
  HOUSE_TOKEN: 'DS 源仓库认证 Token（JWT，对应 Bearer 后的部分）。\n作用：从远程源仓库拉取/同步源。',
  HOUSER_URL: 'DS 源仓库地址。\n默认 http://183.87.133.60:5678/ ，可改为自建仓库。',

  // ===== MCP 认证 =====
  MCP_TOKEN: 'MCP 远程服务认证 Token。\nSSE/HTTP 模式下客户端需携带 Authorization: Bearer <此值>。',

  // ===== 直播 / EPG =====
  LIVE_URL: '直播源地址（M3U/TXT）。\n作用：提供直播频道列表。',
  EPG_URL: 'EPG 节目单地址（XMLTV）。\n作用：提供直播节目预告。',
  LOGO_URL: '频道 Logo 地址模板或前缀。',

  // ===== 其他设置 =====
  thread: '源内并发线程数（爬虫/分块并发）。\n建议 4~8；过大容易触发站点风控，也会增加服务器负载。',
  api_pwd: 'API 访问密码。\n调用 /api、/config 等接口时需带 ?pwd=此值；留空表示不校验（危险，建议设置）。',
  link_url: '链接推送目标 URL（配合 enable_link_push 使用）。',
  enable_link_data: '是否启用链接数据。0=否，1=是。',
  enable_link_push: '是否启用链接推送。0=否，1=是。',
  enable_link_jar: '是否启用 JAR 链接。0=否，1=是。',
  mg_hz: 'MG（芒果）相关刷新/请求频率参数，默认 4。',
  show_curl: '调试：是否在日志中显示等价 cURL。0=否，1=是。',
  show_req: '调试：是否显示请求详情。0=否，1=是。',
  enable_rule_name: '是否在结果中显示规则/源名称。0=否，1=是。',
  hide_adult: '是否隐藏成人内容。0=显示，1=隐藏（默认）。',
  cat_sub_code: 'CatVod 订阅代码，默认 all。',
  must_sub_code: '是否强制校验订阅代码。0=否，1=是。',
}

const groups = {
  '云盘配置': ['quark_cookie', 'quark_token_cookie', 'uc_cookie', 'uc_token_cookie', 'ali_token', 'ali_refresh_token', 'pikpak_token', 'cloud_account', 'cloud_password', 'cloud_cookie', 'yun_account', 'yun_cookie', 'pan_passport', 'pan_password', 'pan_auth', 'xun_username', 'xun_password', 'xun_auth', 'xun_user_id', 'device_id', 'xun_refresh_token'],
  '视频平台': ['bili_cookie', 'baidu_cookie'],
  'AI 服务': ['spark_ai_authKey', 'deepseek_apiKey', 'kimi_apiKey', 'now_ai', 'sparkBotObject'],
  '代理设置': ['enable_media_proxy', 'play_proxy_mode', 'play_local_proxy_type', 'enable_system_proxy', 'PROXY_AUTH', 'enable_doh', 'allow_forward', 'unified_proxy_self_redirect', 'allow_ftp_cache_clear', 'allow_webdav_cache_clear'],
  '引擎设置': ['enable_dr2', 'enable_py', 'enable_php', 'enable_cat', 'enable_old_config', 'enable_self_jx'],
  '仓库配置': ['HOUSE_TOKEN', 'HOUSER_URL'],
  'MCP 认证': ['MCP_TOKEN'],
  '直播配置': ['LIVE_URL', 'EPG_URL', 'LOGO_URL'],
  '其他设置': ['thread', 'api_pwd', 'link_url', 'enable_link_data', 'enable_link_push', 'enable_link_jar', 'mg_hz', 'show_curl', 'show_req', 'enable_rule_name', 'hide_adult', 'cat_sub_code', 'must_sub_code']
}

// All groups including "未分类配置" if any
const allGroups = computed(() => {
  const result = { ...groups }
  if (configStore.config) {
    const categorizedKeys = new Set(Object.values(groups).flat())
    const uncategorized = Object.keys(configStore.config).filter(k => !categorizedKeys.has(k))
    if (uncategorized.length > 0) {
      result['未分类配置'] = uncategorized
    }
  }
  return result
})

const groupNames = computed(() => ['全部', ...Object.keys(allGroups.value)])

const filteredConfigs = computed(() => {
  if (!configStore.config) return {}
  
  const result = {}
  const query = searchQuery.value.toLowerCase().trim()
  
  for (const [groupName, keys] of Object.entries(allGroups.value)) {
    if (selectedGroup.value !== '全部' && selectedGroup.value !== groupName) {
      continue
    }
    
    const groupResult = {}
    for (const key of keys) {
      if (configStore.config) {
        const value = key in configStore.config ? String(configStore.config[key]) : ''
        const desc = configDescriptions[key] || ''
        
        if (!query || key.toLowerCase().includes(query) || desc.toLowerCase().includes(query)) {
          groupResult[key] = key in configStore.config ? configStore.config[key] : ''
        }
      }
    }
    
    if (Object.keys(groupResult).length > 0) {
      result[groupName] = groupResult
    }
  }
  return result
})

const hasFilteredResults = computed(() => Object.keys(filteredConfigs.value).length > 0)

onMounted(() => {
  configStore.fetchConfig()
})

const startEdit = (key, value) => {
  editingKey.value = key
  editValue.value = typeof value === 'object' ? JSON.stringify(value, null, 2) : value
}

const cancelEdit = () => {
  editingKey.value = null
  editValue.value = ''
}

const saveEdit = async (key) => {
  try {
    await configStore.updateConfig(key, editValue.value)
    editingKey.value = null
    editValue.value = ''
  } catch (e) {
    alert('保存失败: ' + e.message)
  }
}

const maskSensitive = (key, value) => {
  if (!value) return value
  const sensitiveKeys = ['cookie', 'token', 'password', 'authKey', 'apiKey', 'auth']
  const isSensitive = sensitiveKeys.some(s => key.toLowerCase().includes(s))

  if (isSensitive && typeof value === 'string' && value.length > 8) {
    return value.substring(0, 4) + '****' + value.substring(value.length - 4)
  }
  return value
}

const getTypeIcon = (value) => {
  if (value === '0' || value === '1') return '🔢'
  if (typeof value === 'object') return '📦'
  return '📝'
}

const formatDisplayValue = (value) => {
  if (typeof value === 'object') {
    return JSON.stringify(value)
  }
  return String(value)
}
</script>

<template>
  <div class="config-page">
    <!-- Sticky Header Section -->
    <div class="config-header">
      <!-- Header -->
      <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 class="text-xl font-semibold">环境变量配置</h2>
          <p class="text-sm text-gray-500 dark:text-gray-400 mt-1">
            管理 drpy-node 的环境变量和配置项 · 修改后立即生效
          </p>
          <p class="text-xs text-amber-600 dark:text-amber-400 mt-1">
            想关闭视频代理（省服务器流量）：把「代理设置」里的 <code class="font-mono">enable_media_proxy</code> 改为 <code class="font-mono">0</code>。
          </p>
        </div>
        <div class="flex flex-col sm:flex-row items-center gap-3">
          <!-- 搜索框 -->
          <div class="relative w-full sm:w-64">
            <div class="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none">
              <svg class="h-4 w-4 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
              </svg>
            </div>
            <input
              v-model="searchQuery"
              type="text"
              class="input pl-10 pr-8 w-full"
              placeholder="搜索变量名或描述..."
            >
            <button 
              v-if="searchQuery" 
              @click="searchQuery = ''"
              class="absolute right-2 top-1/2 transform -translate-y-1/2 text-gray-400 hover:text-gray-600 dark:hover:text-gray-300 p-1"
            >
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>
          <button
            @click="configStore.fetchConfig()"
            :disabled="configStore.loading"
            class="btn btn-secondary whitespace-nowrap shrink-0 w-full sm:w-auto justify-center"
          >
            <svg v-if="configStore.loading" class="w-4 h-4 mr-2 animate-spin" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
            </svg>
            <svg v-else class="w-4 h-4 mr-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
            </svg>
            刷新
          </button>
        </div>
      </div>
      
      <!-- 分类 Tab 栏 -->
      <div class="mt-4 flex overflow-x-auto hide-scrollbar gap-2 pb-1">
        <button
          v-for="group in groupNames"
          :key="group"
          @click="selectedGroup = group"
          class="px-4 py-2 rounded-lg text-sm font-medium whitespace-nowrap transition-colors"
          :class="selectedGroup === group ? 'bg-primary-100 text-primary-700 dark:bg-primary-900/30 dark:text-primary-400' : 'bg-white dark:bg-gray-800 text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-700 border border-gray-200 dark:border-gray-700'"
        >
          {{ group }}
        </button>
      </div>
    </div>

    <!-- Scrollable Content -->
    <div class="config-content">
      <!-- Loading state -->
      <div v-if="configStore.loading && !configStore.config" class="flex justify-center py-12">
        <div class="animate-spin rounded-full h-12 w-12 border-b-2 border-primary-600"></div>
      </div>

      <!-- Error state -->
      <div v-else-if="configStore.error" class="card p-6 border-red-200 dark:border-red-800">
        <p class="text-red-600 dark:text-red-400">加载配置失败: {{ configStore.error }}</p>
      </div>
      
      <!-- No Results State -->
      <div v-else-if="!hasFilteredResults" class="card p-12 flex flex-col items-center justify-center text-gray-500 dark:text-gray-400">
        <svg class="w-12 h-12 mb-4 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M9.172 16.172a4 4 0 015.656 0M9 10h.01M15 10h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
        </svg>
        <p class="text-lg font-medium text-gray-900 dark:text-gray-100">未找到匹配的配置项</p>
        <p class="mt-1">请尝试更换搜索词或选择其他分类</p>
        <button v-if="searchQuery || selectedGroup !== '全部'" @click="searchQuery = ''; selectedGroup = '全部'" class="mt-4 text-primary-600 hover:text-primary-700 font-medium">
          清除筛选
        </button>
      </div>

      <!-- Config groups -->
      <div v-else class="space-y-6 pb-6">
        <div v-for="(configs, groupName) in filteredConfigs" :key="groupName" class="card overflow-hidden shadow-sm">
          <div class="px-4 sm:px-6 py-3 sm:py-4 bg-gray-50 dark:bg-gray-700/50 border-b border-gray-200 dark:border-gray-700 flex items-center justify-between">
            <h3 class="font-semibold text-gray-900 dark:text-gray-100 flex items-center gap-2">
              <span class="w-1.5 h-4 bg-primary-500 rounded-full"></span>
              {{ groupName }}
            </h3>
            <span class="text-xs font-medium bg-gray-200 dark:bg-gray-600 text-gray-600 dark:text-gray-300 px-2 py-0.5 rounded-full">
              {{ Object.keys(configs).length }} 项
            </span>
          </div>

          <div class="divide-y divide-gray-100 dark:divide-gray-800">
            <div
              v-for="(value, key) in configs"
              :key="key"
              class="p-4 sm:p-5 hover:bg-gray-50 dark:hover:bg-gray-700/30 transition-colors group"
            >
              <div class="flex flex-col sm:flex-row sm:items-start gap-4">
                <div class="flex-1 min-w-0">
                  <div class="flex items-center gap-2 mb-1">
                    <span class="text-base sm:text-lg opacity-80" title="数据类型">{{ getTypeIcon(value) }}</span>
                    <h4 class="font-mono text-sm sm:text-base font-bold text-gray-900 dark:text-gray-100 break-all">{{ key }}</h4>
                  </div>
                  
                  <p v-if="configDescriptions[key]" class="text-xs sm:text-sm text-gray-500 dark:text-gray-400 mb-3 pl-6 sm:pl-7 whitespace-pre-line leading-relaxed">
                    {{ configDescriptions[key] }}
                  </p>

                  <!-- Display value -->
                  <div v-if="editingKey !== key" class="pl-6 sm:pl-7 mt-2">
                    <div class="relative bg-gray-100 dark:bg-gray-800 rounded-md border border-gray-200 dark:border-gray-700 overflow-hidden group-hover:border-primary-300 dark:group-hover:border-primary-700 transition-colors">
                      <code class="block p-3 text-xs sm:text-sm font-mono text-gray-800 dark:text-gray-200 break-all whitespace-pre-wrap max-h-32 overflow-y-auto custom-scrollbar">
                        {{ maskSensitive(key, formatDisplayValue(value)) || ' ' }}
                      </code>
                    </div>
                  </div>

                  <!-- Edit form -->
                  <div v-else class="pl-0 sm:pl-7 mt-3">
                    <div class="bg-primary-50 dark:bg-primary-900/10 p-3 sm:p-4 rounded-lg border border-primary-200 dark:border-primary-800">
                      <label class="block text-xs font-medium text-primary-700 dark:text-primary-400 mb-2">编辑 {{ key }}</label>
                      <textarea
                        v-model="editValue"
                        class="input min-h-[120px] font-mono text-sm w-full resize-y focus:ring-2 focus:ring-primary-500"
                        :placeholder="'输入 ' + key + ' 的值'"
                      />
                      <div class="flex flex-wrap gap-3 mt-4">
                        <button @click="saveEdit(key)" class="btn btn-primary text-sm flex-1 sm:flex-none justify-center">
                          <svg class="w-4 h-4 mr-1.5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"></path></svg>
                          保存更改
                        </button>
                        <button @click="cancelEdit" class="btn btn-secondary text-sm flex-1 sm:flex-none justify-center">
                          取消编辑
                        </button>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- Actions (Desktop right-aligned, Mobile bottom) -->
                <div v-if="editingKey !== key" class="flex sm:flex-col gap-2 pl-6 sm:pl-0 mt-2 sm:mt-0 opacity-100 sm:opacity-0 sm:group-hover:opacity-100 transition-opacity">
                  <button
                    @click="startEdit(key, value)"
                    class="flex items-center gap-1.5 px-3 py-1.5 sm:p-2 rounded-md bg-white sm:bg-transparent border border-gray-300 sm:border-transparent text-gray-700 dark:text-gray-300 hover:bg-primary-50 dark:hover:bg-gray-700 hover:text-primary-600 dark:hover:text-primary-400 transition-colors shadow-sm sm:shadow-none text-sm font-medium"
                    title="编辑此项"
                  >
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z" />
                    </svg>
                    <span class="sm:hidden">编辑</span>
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.config-page {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 8rem - 4rem);
  min-height: 500px;
}

.config-header {
  flex-shrink: 0;
  padding-bottom: 1rem;
}

.config-content {
  flex: 1;
  overflow-y: auto;
  min-height: 0;
}

/* 隐藏滚动条但保留滚动功能 */
.hide-scrollbar {
  -ms-overflow-style: none;  /* IE and Edge */
  scrollbar-width: none;  /* Firefox */
}
.hide-scrollbar::-webkit-scrollbar {
  display: none; /* Chrome, Safari and Opera */
}

/* 自定义代码块滚动条 */
.custom-scrollbar::-webkit-scrollbar {
  width: 6px;
  height: 6px;
}
.custom-scrollbar::-webkit-scrollbar-track {
  background: transparent;
}
.custom-scrollbar::-webkit-scrollbar-thumb {
  background: rgba(156, 163, 175, 0.5);
  border-radius: 3px;
}
.custom-scrollbar::-webkit-scrollbar-thumb:hover {
  background: rgba(107, 114, 128, 0.8);
}
</style>