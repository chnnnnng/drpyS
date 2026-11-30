/**
 * 源搜索可用度统计接口
 *
 * Python 搜索工具在真正拿到播放链接后，把本轮成功的源上报到这里；
 * /config 生成站点列表时会读取同一份计数并按可用度排序。
 */
import {getSourceUsageScores, recordSearchSuccess} from '../utils/sourceUsage.js';

function sanitizeSources(value) {
    const values = Array.isArray(value) ? value : [value];
    const sources = [];
    for (const raw of values) {
        const source = typeof raw === 'string' ? raw.trim() : '';
        if (!source || source.length > 128) continue;
        if (!sources.includes(source)) sources.push(source);
        if (sources.length >= 200) break;
    }
    return sources;
}

export default (fastify, options, done) => {
    // 上报成功取到播放链接的源（/api/admin 前缀由全局 Basic Auth 保护）
    fastify.post('/api/admin/source-usage/increment', async (request, reply) => {
        const sources = sanitizeSources(request.body?.sources ?? request.body?.source);
        if (sources.length === 0) {
            return reply.code(400).send({success: false, error: 'sources 不能为空'});
        }
        await recordSearchSuccess(sources);
        return reply.send({success: true, data: {reported: sources.length}});
    });

    // 调试/展示用：读取当前计数
    fastify.get('/api/admin/source-usage', async () => ({
        success: true,
        data: {scores: await getSourceUsageScores()},
    }));

    done();
};
