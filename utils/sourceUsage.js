/**
 * 源搜索可用度统计
 *
 * 存储：data/source-usage.db（SQLite；Docker 已挂载 data 目录，随容器持久化）。
 * 写入时机：Python 搜索工具拿到播放链接后，通过 /api/admin/source-usage/increment 上报，给该源计数器 +1。
 * 读取时机：/config 生成 sites 后按计数降序稳定排序（相同计数保持原自然/订阅顺序）。
 *
 * 兼容顺序：Node 22 内置 node:sqlite → 项目已有 node-sqlite3-wasm → 降级为不落库。
 * 任何数据库异常都只告警，不影响搜索与配置主链路。
 */
import fs from 'fs';
import path from 'path';
import {PROJECT_ROOT} from './pathHelper.js';
import {logWarn} from './log.js';

const CREATE_TABLE_SQL = `
CREATE TABLE IF NOT EXISTS source_usage (
    source_key TEXT PRIMARY KEY,
    success_count INTEGER NOT NULL DEFAULT 0,
    last_success_at TEXT
)
`;
const UPSERT_SQL = `
INSERT INTO source_usage (source_key, success_count, last_success_at)
VALUES (?, 1, ?)
ON CONFLICT(source_key) DO UPDATE SET
    success_count = success_count + 1,
    last_success_at = excluded.last_success_at
`;

let dbPromise = null;
let unavailable = false;
let writeChain = Promise.resolve();

/** 数据库路径支持环境变量覆盖，便于单测使用临时文件 */
function getDbPath() {
    const override = process.env.DRPYS_SOURCE_USAGE_DB;
    return override
        ? path.resolve(override)
        : path.join(PROJECT_ROOT, 'data', 'source-usage.db');
}

/** Node 22 内置 sqlite 适配器 */
async function openNodeSqlite(dbPath) {
    const sqlite = await import('node:sqlite');
    const DatabaseSync = sqlite.DatabaseSync;
    const db = new DatabaseSync(dbPath);
    db.exec('PRAGMA journal_mode = WAL; PRAGMA busy_timeout = 3000;');
    db.exec(CREATE_TABLE_SQL);
    return {
        kind: 'node:sqlite',
        db,
        all(sql, params = []) {
            return db.prepare(sql).all(...params);
        },
        get(sql, params = []) {
            return db.prepare(sql).get(...params) || null;
        },
        run(sql, params = []) {
            db.prepare(sql).run(...params);
        },
    };
}

/** 项目已有 wasm sqlite 适配器（Node 18/20 或无 node:sqlite 时） */
async function openWasmSqlite(dbPath) {
    const pkg = await import('node-sqlite3-wasm');
    const Database = pkg.default ? pkg.default.Database : pkg.Database;
    const db = new Database(dbPath);
    if (typeof db.exec === 'function') {
        db.exec('PRAGMA journal_mode = WAL; PRAGMA busy_timeout = 3000;');
    } else {
        db.run('PRAGMA journal_mode = WAL');
        db.run('PRAGMA busy_timeout = 3000');
    }
    db.run(CREATE_TABLE_SQL);
    return {
        kind: 'node-sqlite3-wasm',
        db,
        all(sql, params = []) {
            return db.all(sql, params);
        },
        get(sql, params = []) {
            return db.get(sql, params) || null;
        },
        run(sql, params = []) {
            return db.run(sql, params);
        },
    };
}

function openDb() {
    if (unavailable) return Promise.resolve(null);
    if (!dbPromise) {
        dbPromise = (async () => {
            const dbPath = getDbPath();
            fs.mkdirSync(path.dirname(dbPath), {recursive: true});
            try {
                return await openNodeSqlite(dbPath);
            } catch (nodeError) {
                try {
                    return await openWasmSqlite(dbPath);
                } catch (wasmError) {
                    unavailable = true;
                    logWarn('[sourceUsage] SQLite 不可用，搜索可用度统计已降级为不落库:',
                        nodeError?.message || wasmError?.message);
                    return null;
                }
            }
        })();
    }
    return dbPromise;
}

/** 串行执行数据库操作，避免并发搜索时写冲突 */
function enqueue(task) {
    const result = writeChain.then(task);
    writeChain = result.catch(() => {});
    return result.catch((error) => {
        logWarn('[sourceUsage] 数据库操作失败:', error?.message);
        return null;
    });
}

/**
 * 归一化源标识：URL/路径取末段，解码并去掉扩展名。
 * 目标是把 /api/4K影视[优] 与 spider/js/4K影视[优].js 归到同一个 key。
 */
export function normalizeSourceKey(value) {
    let key = String(value ?? '').trim();
    if (!key) return '';
    key = key.split(/[?#]/)[0];
    try {
        key = decodeURIComponent(key);
    } catch {
        // 非法编码序列保留原值
    }
    if (/^https?:\/\//i.test(key)) {
        try {
            const parts = new URL(key).pathname.split('/').filter(Boolean);
            key = parts[parts.length - 1] || key;
            // URL.pathname 会重新编码非 ASCII 字符，需再解码一次
            try {
                key = decodeURIComponent(key);
            } catch {
                // 非法编码序列保留 URL 解析结果
            }
        } catch {
            // URL 解析失败时按普通路径处理
        }
    }
    key = key.replace(/\\/g, '/').split('/').filter(Boolean).pop() || '';
    return key.replace(/\.(js|py|php|json)$/i, '').trim();
}

/** 去掉配置名里的类型后缀，让「xxx(DS)」也能命中 API 记录的「xxx」 */
export function stripSourceLabel(value) {
    return String(value ?? '')
        .replace(/\((?:DS|DR2|PHP|HIPY|CAT|DRPY2?|T3)\)$/i, '')
        .trim();
}

/** 从 /config 的 api/ext 字段中提取可用于匹配的源标识 */
export function sourceKeyFromApi(value) {
    const key = normalizeSourceKey(value);
    // DR2 的 T3 配置 api 是公共解析器脚本，真正源在 ext 中；此处不作为源计数 key
    if (/^drpy2(?:-fast)?\.min$/i.test(key)) return '';
    return key;
}

/** 列出一个站点所有可能命中计数的标识（配置名、标题、key、api、ext） */
export function sourceAliasesForSite(site) {
    if (!site || typeof site !== 'object') return [];
    const values = [site.key, site.name, site.title, sourceKeyFromApi(site.api)];
    if (typeof site.ext === 'string') values.push(sourceKeyFromApi(site.ext));
    const aliases = [];
    for (const value of values) {
        for (const candidate of [normalizeSourceKey(value), stripSourceLabel(normalizeSourceKey(value))]) {
            if (candidate && !aliases.includes(candidate)) aliases.push(candidate);
        }
    }
    return aliases;
}

/** 纯函数：取站点可用度（同源多个别名取最大值） */
export function scoreForSite(site, scores) {
    let best = 0;
    for (const alias of sourceAliasesForSite(site)) {
        best = Math.max(best, Number(scores?.[alias]) || 0);
    }
    return best;
}

/** 纯函数：按可用度降序稳定排序；未命中的源保持传入顺序 */
export function sortSitesByUsage(sites, scores) {
    const decorated = (sites || []).map((site, index) => ({
        site,
        index,
        count: scoreForSite(site, scores),
    }));
    decorated.sort((a, b) => {
        if (a.count !== b.count) return b.count - a.count;
        return a.index - b.index;
    });
    return decorated.map((item) => item.site);
}

/** 搜索成功后调用：给一个或多个源标识的计数器 +1（fire-and-forget 安全） */
export function recordSearchSuccess(sources) {
    const values = Array.isArray(sources) ? sources : [sources];
    const keys = [];
    for (const value of values) {
        const key = normalizeSourceKey(value);
        if (key && !keys.includes(key)) keys.push(key);
    }
    if (keys.length === 0) return Promise.resolve();
    return enqueue(async () => {
        const db = await openDb();
        if (!db) return;
        const now = new Date().toISOString();
        for (const key of keys) db.run(UPSERT_SQL, [key, now]);
    });
}

/** 读取全部源计数：{source_key: success_count} */
export function getSourceUsageScores() {
    return enqueue(async () => {
        const db = await openDb();
        if (!db) return {};
        const rows = db.all('SELECT source_key, success_count FROM source_usage') || [];
        const scores = {};
        for (const row of rows) {
            if (row?.source_key) scores[row.source_key] = Number(row.success_count) || 0;
        }
        return scores;
    });
}

/** 仅用于测试：切换数据库路径并重置连接/队列 */
export function resetSourceUsageForTest(dbPath) {
    if (dbPath) process.env.DRPYS_SOURCE_USAGE_DB = dbPath;
    dbPromise = null;
    unavailable = false;
    writeChain = Promise.resolve();
}
