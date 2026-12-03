/*
@header({
  searchable: 1,
  filterable: 0,
  quickSearch: 1,
  title: '盘搜[盘]',
  author: 'chng',
  '类型': '影视',
  lang: 'ds'
})
*/

// ==================== 配置（可自行修改） ====================
// 自建盘搜（Pansou，https://github.com/fish2018/pansou）地址与账号。
// 需要在 pansou 服务端开启鉴权；未开启时把账号密码留空即可匿名搜索。
const PANSOU_HOST = 'https://pansou.chng.fun';
const PANSOU_USER = 'admin';
const PANSOU_PASS = 'xiguifei4tong';

// 默认搜索的网盘类型与优先顺序（越靠前越优先展示）。
// 只保留 push_agent（源「推送」）能解析的类型，保证点开能出直链；
// 115/光雅/PikPak/磁力/电驴等 push_agent 解析不了，故不列入。
const PAN_TYPES = '夸克网盘,百度网盘,UC网盘,阿里云盘,天翼云盘,移动云盘,123云盘,迅雷云盘';
const MAX_RESULTS = 15;     // 每个网盘类型最多取多少条
const PAN_ORDER = 'desc';   // asc: 旧→新, desc: 新→旧
const SEARCH_MATCH = false; // true 时只保留标题里含关键词的条目
const REQ_TIMEOUT = 20000;  // 盘搜聚合渠道较慢，单独放宽超时

// 分享链接有效性检测：返回前调用 pansou /api/check/links，剔除已确认失效（bad）的链接。
// 检测是「尽力而为 + 有时间预算」的：超时或异常一律放行原链接（fail-open），
// 避免个别慢网盘把整个搜索拖垮（GoddamnCool 对 drpys 搜索有约 20s 超时）。
// 只保留能确认有效的链接：bad（已失效）与 uncertain（服务端无法判定）都剔除。
// 实测 uncertain 对百度/UC 基本等于失效，但 123 盘的有效链也会被标 uncertain
// （push_agent 实际能解析出文件），故启用 123 盘时会误杀其有效链接；
// 如需宽松，把 CHECK_DROP_STATES 改回 ['bad']。
const CHECK_LINKS = true;           // 是否在返回前检测；extend 传 {"check_links":false} 可关
const CHECK_BATCH = 10;             // 每次向 pansou 提交多少条（服务端会并发检测）
const CHECK_BUDGET_MS = 12000;      // 整个检测阶段的时间预算，用尽即放行剩余链接
const CHECK_TIMEOUT_MS = 12000;     // 单次检测请求的超时
const CHECK_DROP_STATES = ['bad', 'uncertain'];  // 命中这些状态的链接会被剔除
// pansou /api/check/links 支持的网盘类型；不在其中的类型跳过检测、直接放行。
const CHECK_SUPPORTED = ['baidu', 'aliyun', 'quark', 'tianyi', 'uc', 'mobile', '115', 'xunlei', '123'];

const PAN_UA = 'Mozilla/5.0 (Linux; Android 11; Pixel 5) AppleWebKit/537.36 '
    + '(KHTML, like Gecko) Chrome/90.0.4430.91 Mobile Safari/537.36';

// pansou 返回的 merged_by_type 键 → 网盘名 / 链接特征。
// 二级只拿到一个分享链接，靠 URL 特征反推网盘名（用于展示线路名）。
const DISKS = [
    {key: 'quark',   name: '夸克网盘', re: /pan\.quark\.cn/},
    {key: 'baidu',   name: '百度网盘', re: /pan\.baidu\.com/},
    {key: 'uc',      name: 'UC网盘',   re: /drive\.uc\.cn/},
    {key: 'aliyun',  name: '阿里云盘', re: /ali(?:yundrive|pan)\.com/},
    {key: 'tianyi',  name: '天翼云盘', re: /cloud\.189\.cn/},
    {key: 'mobile',  name: '移动云盘', re: /(?:yun\.|caiyun\.)?139\.com/},
    {key: '123',     name: '123云盘',  re: /123(?:684|865|912|592|pan)?\.(?:com|cn)/},
    {key: '115',     name: '115网盘',  re: /115(?:cdn)?\.com/},
    {key: 'xunlei',  name: '迅雷云盘', re: /pan\.xunlei\.com/},
    {key: 'guangya', name: '光雅网盘', re: /guangyapan\.com/},
    {key: 'pikpak',  name: 'PikPak',  re: /(?:mypikpak\.com|pikpak)/},
    {key: 'magnet',  name: '磁力链接', re: /^magnet:\?/},
    {key: 'ed2k',    name: '电驴链接', re: /^ed2k:\/\//},
];

const keyToName = {};
const nameToKey = {};
DISKS.forEach(d => {
    keyToName[d.key] = d.name;
    nameToKey[d.name] = d.key;
});

var rule = {
    类型: '影视',
    title: '盘搜[盘]',
    author: 'chng',
    host: PANSOU_HOST,
    url: '/api/search',
    searchUrl: '/api/search?kw=**',
    headers: {'User-Agent': PAN_UA, 'Content-Type': 'application/json'},
    timeout: REQ_TIMEOUT,
    searchable: 1, quickSearch: 1, filterable: 0,
    play_parse: true, limit: 10,

    // 预处理在 init 阶段调用一次（每套 env 一次），把默认参数解析成 _opt。
    // 客户端可在地址里带 &extend={"pan_types":"夸克网盘,百度网盘","max_results":10,
    // "pan_order":"asc","search_match":true} 覆盖；不带则用上面的常量默认值。
    预处理: function (env) {
        const opt = {
            types: String(PAN_TYPES).split(',').map(s => s.trim()).filter(Boolean),
            maxResults: MAX_RESULTS,
            order: PAN_ORDER,
            match: SEARCH_MATCH,
            check: CHECK_LINKS,
            checkBatch: CHECK_BATCH,
            checkBudget: CHECK_BUDGET_MS,
        };
        const raw = env && env.ext;
        if (raw) {
            let cfg = {};
            try {
                cfg = typeof raw === 'string' ? JSON.parse(raw) : raw;
            } catch (e) {
                cfg = {};
            }
            if (cfg && typeof cfg === 'object') {
                if (cfg.pan_types != null) {
                    opt.types = (Array.isArray(cfg.pan_types) ? cfg.pan_types : String(cfg.pan_types).split(','))
                        .map(s => String(s).trim()).filter(Boolean);
                }
                const mr = parseInt(cfg.max_results || cfg.max_results_per_pan, 10);
                if (mr > 0) opt.maxResults = mr;
                if (cfg.pan_order === 'asc' || cfg.pan_order === 'desc') opt.order = cfg.pan_order;
                if (cfg.search_match != null) opt.match = !!cfg.search_match;
                if (cfg.check_links != null) opt.check = !!cfg.check_links;
                const cb = parseInt(cfg.check_batch, 10);
                if (cb > 0) opt.checkBatch = cb;
                const cbud = parseInt(cfg.check_budget_ms, 10);
                if (cbud > 0) opt.checkBudget = cbud;
                const ct = parseInt(cfg.check_timeout_ms, 10);
                if (ct > 0) opt.checkTimeout = ct;
            }
        }
        this._opt = opt;
    },

    // ==================== 工具 ====================
    // 去掉部分渠道拼在链接尾部的访问码/说明（如「（访问码：xxxx）」「 提取码:XXXX」），
    // 否则会把中文噪声带进分享链接导致 push_agent 解析失败。
    _cleanUrl: function (raw) {
        let u = String(raw || '').trim();
        u = u.split(/[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef\s]/)[0];
        u = u.replace(/&amp;/g, '&');
        return u.replace(/[?&,，。、;；]+$/, '');
    },

    // 登录换 JWT；token 缓存在 rule._token，过期自动续期
    _login: async function () {
        const now = Math.floor(Date.now() / 1000);
        if (this._token && now < (this._tokenExp || 0) - 60) return this._token;
        if (!PANSOU_USER || !PANSOU_PASS) return '';
        try {
            const res = await req(`${this.host}/api/auth/login`, {
                method: 'POST',
                headers: {'Content-Type': 'application/json', 'User-Agent': PAN_UA},
                body: JSON.stringify({username: PANSOU_USER, password: PANSOU_PASS}),
                timeout: REQ_TIMEOUT,
            });
            const data = JSON.parse((res && res.content) || '{}');
            if (data && data.token) {
                this._token = data.token;
                this._tokenExp = Number(data.expires_at) || (now + 3600);
            } else {
                log('[盘搜] 登录返回异常: ' + JSON.stringify(data).slice(0, 200));
            }
        } catch (e) {
            log('[盘搜] 登录失败: ' + e.message);
        }
        return this._token || '';
    },

    _search: async function (wd, token) {
        const headers = {'User-Agent': PAN_UA, 'Accept': 'application/json'};
        if (token) headers['Authorization'] = 'Bearer ' + token;
        const res = await req(`${this.host}/api/search?kw=${encodeURIComponent(wd)}`, {
            headers: headers,
            timeout: REQ_TIMEOUT,
        });
        try {
            return JSON.parse((res && res.content) || '{}');
        } catch (e) {
            return null;
        }
    },

    _diskName: function (url) {
        for (const d of DISKS) {
            if (d.re.test(url)) return d.name;
        }
        return '网盘';
    },

    // 返回前批量检测分享链接有效性；返回应剔除的 url 集合（Set）。
    // 任何请求/解析异常都放弃检测并返回已得结果（fail-open，不误杀），
    // 由调用方决定是否过滤。仅 pansou 支持的网盘类型参与检测。
    _checkLinks: async function (list, token, opt) {
        const supported = new Set(CHECK_SUPPORTED);
        const batchSize = Math.max(1, parseInt(opt && opt.checkBatch, 10) || CHECK_BATCH);
        const budget = Math.max(1000, parseInt(opt && opt.checkBudget, 10) || CHECK_BUDGET_MS);
        const timeout = Math.max(1000, parseInt(opt && opt.checkTimeout, 10) || CHECK_TIMEOUT_MS);
        // 只检测受支持的网盘类型，并按 url 去重（同一链接可能来自多个渠道）。
        const seen = new Set();
        const todo = [];
        for (const it of list) {
            if (!supported.has(it._key) || seen.has(it.url)) continue;
            seen.add(it.url);
            todo.push(it);
        }
        if (!todo.length) return null;
        const headers = {'User-Agent': PAN_UA, 'Content-Type': 'application/json'};
        if (token) headers['Authorization'] = 'Bearer ' + token;
        const dropped = new Set();
        const deadline = Date.now() + budget;
        let checked = 0;
        for (let i = 0; i < todo.length; i += batchSize) {
            const remain = deadline - Date.now();
            if (remain <= 500) break;  // 预算耗尽：剩余链接原样放行
            const batch = todo.slice(i, i + batchSize);
            let data = null;
            try {
                const res = await req(`${this.host}/api/check/links`, {
                    method: 'POST',
                    headers: headers,
                    body: JSON.stringify({
                        items: batch.map(it => {
                            const item = {disk_type: it._key, url: it.url};
                            if (it._pwd) item.password = it._pwd;
                            return item;
                        }),
                        view_token: 'drpys-' + Date.now(),
                    }),
                    timeout: Math.min(timeout, remain),
                });
                data = JSON.parse((res && res.content) || '{}');
            } catch (e) {
                log('[盘搜] 链接有效性检测请求失败，本次跳过: ' + e.message);
                break;
            }
            if (!data || !Array.isArray(data.results)) {
                log('[盘搜] 链接有效性检测返回异常: '
                    + JSON.stringify(data && (data.error || data.message || data.code)));
                break;
            }
            for (const r of data.results) {
                if (r && CHECK_DROP_STATES.includes(r.state)) dropped.add(r.url);
            }
            checked += data.results.length;
        }
        log(`[盘搜] 有效性检测：已检测 ${checked}/${todo.length} 条，剔除失效 ${dropped.size} 条`);
        return dropped;
    },

    // 分享链接 → push:// 播放 id；# 会破坏 vod_play_url 的 # 分隔（移动云盘
    // 分享链接就带 #/w/i/...），转义成 %23，push_agent 收到后会还原。
    _toPush: function (url) {
        return 'push://' + String(url).replace(/#/g, '%23');
    },

    // ==================== 引擎方法 ====================
    推荐: async function () {
        return [{
            vod_id: 'only_search',
            vod_name: '盘搜·纯搜索源',
            vod_remarks: '输入片名直接搜索',
            vod_tag: 'action',
            vod_pic: '',
        }];
    },

    二级: async function () {
        let url = String(this.orId || '').trim();
        if (url.startsWith('push://')) url = url.slice(7);
        try {
            url = decodeURIComponent(url);
        } catch (e) {
        }
        url = this._cleanUrl(url);
        const disk = this._diskName(url);
        return {
            vod_id: this.orId || url,
            vod_name: `${disk}资源`,
            vod_pic: '',
            vod_content: `盘搜分享资源\n链接: ${url}`,
            vod_play_from: disk,
            vod_play_url: `点我播放$${this._toPush(url)}`,
        };
    },

    搜索: async function (wd) {
        const opt = this._opt || {
            types: String(PAN_TYPES).split(',').map(s => s.trim()).filter(Boolean),
            maxResults: MAX_RESULTS,
            order: PAN_ORDER,
            match: SEARCH_MATCH,
            check: CHECK_LINKS,
            checkBatch: CHECK_BATCH,
            checkBudget: CHECK_BUDGET_MS,
        };
        const keys = opt.types.map(n => nameToKey[n] || n);
        const keyword = String(wd || '').trim();
        if (!keyword) return [];

        let token = await this._login();
        let data = await this._search(keyword, token);
        // token 失效（过期/重启）时重登一次再试；登录失败则降级为匿名请求
        if (data && ['AUTH_TOKEN_MISSING', 'AUTH_TOKEN_INVALID', 'AUTH_TOKEN_INVALID_FORMAT'].includes(data.code)) {
            this._token = '';
            this._tokenExp = 0;
            token = await this._login();
            data = await this._search(keyword, token);
        }
        if (!data || data.code !== 0 || !data.data) {
            log('[盘搜] 搜索失败: ' + JSON.stringify(data && (data.error || data.message || data.code)));
            return [];
        }

        const mbt = data.data.merged_by_type || {};
        const items = [];
        for (const [type, rows] of Object.entries(mbt)) {
            if (!keys.includes(type)) continue;
            const name = keyToName[type] || '其他网盘';
            for (const row of (rows || []).slice(0, opt.maxResults)) {
                const url = this._cleanUrl(row.url);
                if (!url || !/^(https?:|magnet:|ed2k:)/.test(url)) continue;
                const dt = new Date(row.datetime);
                const ts = isNaN(dt.getTime()) ? 0 : dt.getTime();
                const date = ts
                    ? `${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`
                    : '--';
                items.push({
                    title: String(row.note || name + '资源').trim(),
                    img: (row.images && row.images[0]) || '',
                    desc: `${name}·${date}·${row.source || '盘搜'}`,
                    url: url,
                    _key: type,
                    _time: ts,
                    _pwd: String(row.password || '').trim(),
                });
            }
        }

        items.sort((a, b) => {
            const ai = keys.indexOf(a._key);
            const bi = keys.indexOf(b._key);
            if (ai !== bi) return (ai === -1 ? 999 : ai) - (bi === -1 ? 999 : bi);
            return opt.order === 'asc' ? a._time - b._time : b._time - a._time;
        });

        const filtered = items
            .filter(it => !opt.match || it.title.includes(keyword));

        // 返回前做一次有效性检测：只剔除已确认失效（bad）的链接。
        // 检测带时间预算且在异常时 fail-open，故即使检测没跑完/失败，
        // 也只是少剔除几条，不会把结果清空。
        let kept = filtered;
        if (opt.check !== false && filtered.length) {
            const dropped = await this._checkLinks(filtered, token, opt);
            if (dropped && dropped.size) {
                kept = filtered.filter(it => !dropped.has(it.url));
            }
        }
        const list = kept.map(it => ({title: it.title, img: it.img, desc: it.desc, url: it.url}));
        return setResult(list);
    },

    lazy: async function (flag, id) {
        // id 形如 push://<分享链接>，原样交给 push_agent 解析
        // （push_agent 会 decodeURIComponent，能还原我们转义的 %23）
        return {url: String(id || ''), header: {}};
    },

    action: function (action) {
        if (action === 'only_search') return '此源为纯搜索源，直接搜索片名即可！';
        return `注意:${action}`;
    },
};
