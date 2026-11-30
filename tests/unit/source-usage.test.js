import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {
    getSourceUsageScores,
    normalizeSourceKey,
    recordSearchSuccess,
    resetSourceUsageForTest,
    sortSitesByUsage,
    sourceAliasesForSite,
    sourceKeyFromApi,
    stripSourceLabel,
} from '../../utils/sourceUsage.js';

test('normalizeSourceKey 把 URL/路径/扩展名归一到同一标识', () => {
    assert.equal(normalizeSourceKey('http://127.0.0.1:5757/api/4K影视[优]?pwd=x'), '4K影视[优]');
    assert.equal(normalizeSourceKey('spider/js/4K影视[优].js'), '4K影视[优]');
    assert.equal(normalizeSourceKey('C:\\drpys\\spider\\js\\荐片[优].js'), '荐片[优]');
    assert.equal(normalizeSourceKey(''), '');
});

test('sourceAliasesForSite 覆盖配置名、标题、api 与 ext', () => {
    const aliases = sourceAliasesForSite({
        name: '4K影视[优](DS)',
        title: '4K影视[优]',
        key: 'drpyS_4K影视[优]',
        api: 'http://127.0.0.1:5757/api/4K影视[优]?pwd=x',
        ext: '',
    });
    assert.ok(aliases.includes('4K影视[优]'));
    assert.equal(stripSourceLabel('4K影视[优](DS)'), '4K影视[优]');
    assert.equal(sourceKeyFromApi('http://127.0.0.1:5757/public/drpy/drpy2.min.js'), '');
});

test('sortSitesByUsage 按计数降序，未命中源保持稳定顺序', () => {
    const sites = [
        {name: 'A'}, {name: '4K影视[优](DS)'}, {name: 'B'}, {name: 'C'},
    ];
    const sorted = sortSitesByUsage(sites, {'4K影视[优]': 7, B: 3});
    assert.deepEqual(sorted.map(site => site.name), ['4K影视[优](DS)', 'B', 'A', 'C']);
});

test('recordSearchSuccess 持久化计数并支持多个源标识', async (t) => {
    const oldEnv = process.env.DRPYS_SOURCE_USAGE_DB;
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'drpys-source-usage-'));
    const dbPath = path.join(dir, 'usage.db');
    t.after(() => {
        if (oldEnv === undefined) delete process.env.DRPYS_SOURCE_USAGE_DB;
        else process.env.DRPYS_SOURCE_USAGE_DB = oldEnv;
        resetSourceUsageForTest(oldEnv);
        fs.rmSync(dir, {recursive: true, force: true});
    });
    resetSourceUsageForTest(dbPath);

    await recordSearchSuccess('4K影视[优]');
    await recordSearchSuccess(['4K影视[优]', 'spider/js/荐片[优].js']);

    const scores = await getSourceUsageScores();
    assert.equal(scores['4K影视[优]'], 2);
    assert.equal(scores['荐片[优]'], 1);
    assert.ok(fs.existsSync(dbPath));
});
