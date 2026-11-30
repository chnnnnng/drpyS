/**
 * 自动化源可用性检测控制器
 *
 * 提供静态面板（apps/auto-source-checker）所需的后端能力：
 * - 运行/停止 Python 全量检测脚本（后台任务 + 进度日志）
 * - 读取/保存 cron 计划任务配置（cron 包，独立于 ENABLE_TASKER）
 * - 读取最近一次检测报告
 */
import {spawn} from 'child_process';
import fs from 'fs';
import path from 'path';
import {CronJob} from 'cron';
import {PROJECT_ROOT} from '../utils/pathHelper.js';
import {log, logError, logWarn} from '../utils/log.js';

const DATA_DIR = path.join(PROJECT_ROOT, 'data', 'auto-source-checker');
const CONFIG_FILE = path.join(DATA_DIR, 'config.json');
const REPORT_FILE = path.join(DATA_DIR, 'report.json');
const SCRIPT_FILE = path.join(PROJECT_ROOT, 'scripts', 'python', 'auto_source_checker.py');

const DEFAULT_CONFIG = {
    enabled: false,
    cron: '0 0 3 * * *', // 每天 03:00（cron 包为 6 段：秒 分 时 日 月 周）
    timeZone: 'Asia/Shanghai',
    lastRunAt: null,
    options: {
        engine: '',
        limit: 0,
        timeoutMs: 10000,
        searchKeyword: '爱',
        verifyPlay: false,
        strict: false,
        dryRun: false,
    },
};

let config = loadConfig();
let cronJob = null;
let currentChild = null;
let task = null;

function loadConfig() {
    try {
        const raw = JSON.parse(fs.readFileSync(CONFIG_FILE, 'utf8'));
        return {
            ...DEFAULT_CONFIG,
            ...raw,
            options: {...DEFAULT_CONFIG.options, ...(raw.options || {})},
        };
    } catch (error) {
        return JSON.parse(JSON.stringify(DEFAULT_CONFIG));
    }
}

function saveConfig() {
    fs.mkdirSync(DATA_DIR, {recursive: true});
    fs.writeFileSync(CONFIG_FILE, JSON.stringify(config, null, 2), 'utf8');
}

function sanitizeOptions(input = {}) {
    const out = {};
    if (typeof input.engine === 'string') out.engine = input.engine.trim();
    if (input.limit !== undefined && Number.isFinite(Number(input.limit))) {
        out.limit = Math.max(0, Math.floor(Number(input.limit)));
    }
    if (input.timeoutMs !== undefined && Number.isFinite(Number(input.timeoutMs))) {
        out.timeoutMs = Math.min(30000, Math.max(3000, Math.floor(Number(input.timeoutMs))));
    }
    if (typeof input.searchKeyword === 'string') out.searchKeyword = input.searchKeyword.trim() || '爱';
    for (const key of ['verifyPlay', 'strict', 'dryRun']) {
        if (input[key] !== undefined) out[key] = !!input[key];
    }
    return out;
}

function nextDate(cron) {
    try {
        const nd = cron && typeof cron.nextDate === 'function' ? cron.nextDate() : null;
        if (!nd) return null;
        if (nd instanceof Date) return nd.toISOString();
        if (typeof nd.toJSDate === 'function') return nd.toJSDate().toISOString();
        if (typeof nd.toDate === 'function') return nd.toDate().toISOString();
        return new Date(nd).toISOString();
    } catch {
        return null;
    }
}

function scheduleView() {
    return {
        enabled: !!config.enabled,
        cron: config.cron,
        timeZone: config.timeZone,
        nextRun: nextDate(cronJob),
        lastRunAt: config.lastRunAt || null,
    };
}

function taskView() {
    return task ? {...task, logs: [...(task.logs || [])]} : null;
}

function applySchedule() {
    if (cronJob) {
        try { cronJob.stop(); } catch {}
        cronJob = null;
    }
    if (!config.enabled || !config.cron) return;
    try {
        // 先以 start=false 构造，验证表达式/时区合法性后再启动
        const probe = new CronJob(config.cron, () => {}, null, false, config.timeZone || undefined);
        probe.stop();
        cronJob = new CronJob(config.cron, () => {
            startRun({}, {scheduled: true});
        }, null, true, config.timeZone || undefined);
        log(`[auto-source-checker] 计划任务已启用：${config.cron} (${config.timeZone})`);
    } catch (error) {
        cronJob = null;
        logWarn(`[auto-source-checker] cron 表达式无效，计划任务未启动：${error.message}`);
    }
}

function buildArgs(options) {
    const args = [SCRIPT_FILE, '--json', '--report', REPORT_FILE];
    if (options.engine) args.push('--engine', options.engine);
    if (options.limit) args.push('--limit', String(options.limit));
    if (options.timeoutMs) args.push('--timeout-ms', String(options.timeoutMs));
    if (options.searchKeyword) args.push('--search-keyword', options.searchKeyword);
    if (options.verifyPlay) args.push('--verify-play');
    if (options.strict) args.push('--strict');
    if (options.dryRun) args.push('--dry-run');
    return args;
}

function appendLog(line) {
    if (!task || !line || !line.trim()) return;
    const text = line.trim().slice(0, 300);
    task.logs.push(text);
    if (task.logs.length > 30) task.logs = task.logs.slice(-30);
    const progress = text.match(/进度\s+(\d+)\s*\/\s*(\d+)/);
    if (progress) {
        const done = Number(progress[1]);
        const total = Number(progress[2]) || 1;
        task.progress = Math.min(100, Math.round(done * 100 / total));
        task.message = `检测中 ${done}/${total}`;
        task.logs[task.logs.length - 1] = text;
    }
}

function startRun(override = {}, {scheduled = false} = {}) {
    if (task && task.status === 'running') return null;

    const options = {...config.options, ...sanitizeOptions(override)};
    const args = buildArgs(options);
    const id = `check-${Date.now()}`;
    task = {
        id,
        status: 'running',
        mode: scheduled ? 'cron' : 'manual',
        options,
        startedAt: Date.now(),
        finishedAt: null,
        progress: 0,
        message: '正在启动检测脚本...',
        logs: [],
        result: null,
        error: null,
    };

    const python = process.env.PYTHON_BIN || 'python3';
    let child;
    try {
        child = spawn(python, args, {
            cwd: PROJECT_ROOT,
            env: {...process.env, PYTHONIOENCODING: 'utf-8'},
        });
    } catch (error) {
        task.status = 'error';
        task.error = error.message;
        task.message = error.message;
        task.finishedAt = Date.now();
        return taskView();
    }
    currentChild = child;

    let stdout = '';
    let stderr = '';
    let finished = false;
    child.stdout.on('data', (chunk) => { stdout += chunk.toString(); });
    child.stderr.on('data', (chunk) => {
        const text = chunk.toString();
        stderr += text;
        for (const line of text.split(/\r?\n/)) appendLog(line);
    });
    child.on('error', (error) => {
        if (finished) return;
        finished = true;
        task.status = 'error';
        task.error = error.message;
        task.message = error.message;
        task.finishedAt = Date.now();
        currentChild = null;
        logError(`[auto-source-checker] 启动脚本失败：${error.message}`);
    });
    child.on('close', (code) => {
        if (finished) return;
        finished = true;
        currentChild = null;
        task.finishedAt = Date.now();
        task.progress = 100;
        config.lastRunAt = new Date(task.finishedAt).toISOString();
        saveConfig();
        try {
            task.result = JSON.parse(stdout.trim());
            task.status = task.result && task.result.total !== undefined ? 'done' : 'error';
            task.message = task.status === 'done'
                ? `检测完成：${task.result.total} 个源`
                : '脚本未返回有效报告';
            if (task.status === 'error') task.error = task.message;
        } catch (error) {
            task.status = 'error';
            task.error = (stderr.trim() || error.message).slice(-500);
            task.message = '检测失败';
            logError('[auto-source-checker] 解析报告失败：', error.message);
        }
        if (task.status === 'error') {
            logWarn(`[auto-source-checker] 检测失败：${task.error}`);
        }
    });
    return taskView();
}

function stopRun() {
    if (!currentChild || !task || task.status !== 'running') return false;
    task.message = '正在停止...';
    try { currentChild.kill('SIGTERM'); } catch (error) {
        task.error = error.message;
    }
    return true;
}

export default (fastify, options, done) => {
    applySchedule();

    fastify.get('/api/admin/auto-source-checker/config', async () => ({
        success: true,
        data: {config, schedule: scheduleView()},
    }));

    fastify.post('/api/admin/auto-source-checker/config', async (request, reply) => {
        const body = request.body || {};
        const next = {...config};
        if (body.enabled !== undefined) next.enabled = !!body.enabled;
        if (body.cron !== undefined) next.cron = String(body.cron || '').trim();
        if (body.timeZone !== undefined) next.timeZone = String(body.timeZone || '').trim() || 'Asia/Shanghai';
        if (body.options !== undefined) next.options = {...config.options, ...sanitizeOptions(body.options)};
        if (next.enabled && !next.cron) {
            return reply.code(400).send({success: false, error: '启用计划任务时 cron 表达式不能为空'});
        }
        if (next.enabled) {
            try {
                const probe = new CronJob(next.cron, () => {}, null, false, next.timeZone || undefined);
                probe.stop();
            } catch (error) {
                return reply.code(400).send({success: false, error: `cron 表达式无效：${error.message}`});
            }
        }
        config = next;
        saveConfig();
        applySchedule();
        return {success: true, data: {config, schedule: scheduleView()}};
    });

    fastify.post('/api/admin/auto-source-checker/run', async (request, reply) => {
        const current = taskView();
        if (current && current.status === 'running') {
            return reply.code(409).send({success: false, error: '已有检测任务运行中', data: current});
        }
        const created = startRun((request.body || {}).options || {}, {scheduled: false});
        if (!created) return reply.code(409).send({success: false, error: '检测任务启动失败'});
        return {success: true, data: created};
    });

    fastify.get('/api/admin/auto-source-checker/status', async () => ({
        success: true,
        data: {
            running: !!(task && task.status === 'running'),
            task: taskView(),
            schedule: scheduleView(),
        },
    }));

    fastify.post('/api/admin/auto-source-checker/stop', async () => ({
        success: true,
        stopped: stopRun(),
        data: taskView(),
    }));

    fastify.get('/api/admin/auto-source-checker/report', async (request, reply) => {
        try {
            const raw = fs.readFileSync(REPORT_FILE, 'utf8');
            return {success: true, data: JSON.parse(raw)};
        } catch (error) {
            if (error.code === 'ENOENT') {
                return reply.code(404).send({success: false, error: '还没有检测报告'});
            }
            return reply.code(500).send({success: false, error: error.message});
        }
    });

    fastify.addHook('onClose', async () => {
        if (cronJob) {
            try { cronJob.stop(); } catch {}
            cronJob = null;
        }
        if (currentChild) {
            try { currentChild.kill('SIGTERM'); } catch {}
            currentChild = null;
        }
    });

    done();
};
