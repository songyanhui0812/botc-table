// 纯 JS 夜晚顺序/玩家配板逻辑测试（只依赖 panel/night_logic.js，不需要浏览器）
const assert = require('assert');
const N = require('../panel/night_logic.js');

const FIXED = '夜晚行动顺序一览';

function bookRow(phase, index, name, page) {
  return { phase, index, name, page, action: '', note: '' };
}

const nightBook = [
  bookRow('首个夜晚', 1, '黄昏', FIXED),
  bookRow('首个夜晚', 12, '爪牙信息', FIXED),
  bookRow('首个夜晚', 18, '恶魔信息', FIXED),
  bookRow('首个夜晚', 54, '洗衣妇', '洗衣妇'),
  bookRow('首个夜晚', 59, '占卜师', '占卜师'),
  bookRow('首个夜晚', 87, '黎明', FIXED),
  bookRow('其他夜晚', 1, '黄昏', FIXED),
  bookRow('其他夜晚', 47, '小恶魔', '小恶魔'),
  bookRow('其他夜晚', 124, '黎明', FIXED),
];

const libCtx = {
  nightBook,
  fixedPage: FIXED,
  customOffset: 10000,
  catalog: {
    洗衣妇: { t: '镇民', a: '洗衣妇能力' },
    占卜师: { t: '镇民', a: '占卜师能力' },
    小恶魔: { t: '恶魔', a: '小恶魔能力' },
    自定义甲: { t: '镇民', a: '自定义甲能力', custom: 1, fn: 999, on: 999 },
  },
  scriptDef: {
    kind: 'lib',
    roles: [['自定义乙', '镇民'], ['洗衣妇', '镇民'], ['自定义甲', '镇民'], ['占卜师', '镇民'], ['不行动', '镇民'], ['小恶魔', '恶魔']],
    night: {
      first: [['自定义乙', 5], ['洗衣妇', 54], ['自定义甲', 56.5], ['占卜师', 59]],
      other: [['小恶魔', 47]],
    },
  },
  boardNames: ['自定义乙', '洗衣妇', '自定义甲', '占卜师', '不行动', '小恶魔'],
  inPlay: ['自定义乙', '洗衣妇', '自定义甲', '占卜师', '不行动', '小恶魔'],
};

// 1. 玩家端配板：只按当前人数的原始配比，哨兵不再影响，也不提示哨兵
assert.deepStrictEqual(N.playerBoardDist({ 8: [5, 1, 1, 1] }, 8), [5, 1, 1, 1]);
assert.deepStrictEqual(N.playerBoardDist({ 8: [5, 1, 1, 1] }, 8, ['哨兵'], 1), [5, 1, 1, 1]);
assert.deepStrictEqual(N.playerBoardDist({ 8: [5, 1, 1, 1] }, 8, ['哨兵'], -1), [5, 1, 1, 1]);
assert.deepStrictEqual(N.playerBoardDist({ 8: [5, 1, 1, 1] }, 8, ['官员'], 1), [5, 1, 1, 1]);
assert.strictEqual(N.playerBoardDist({}, 8, [], 1), null);
assert.deepStrictEqual(N.playerBoardLegendary(['哨兵', '官员']), ['官员']);
assert.deepStrictEqual(N.playerBoardLegendary([]), []);

// 2. 自制角色按本板 JSON 的顺序插入；首夜不行动的角色不出现
assert.deepStrictEqual(
  N.nightRoleNames(libCtx, 'first'),
  ['自定义乙', '洗衣妇', '自定义甲', '占卜师'],
);
const first = N.stepsFor(libCtx, 'first');
assert.deepStrictEqual(
  first.map(s => s.name),
  ['黄昏', '自定义乙', '爪牙信息', '恶魔信息', '洗衣妇', '自定义甲', '占卜师', '不行动', '小恶魔', '黎明'],
);
assert.strictEqual(first.find(s => s.name === '自定义甲').custom, true);
assert.strictEqual(first.find(s => s.name === '自定义甲').action, '自定义甲能力');
assert.deepStrictEqual(
  first.filter(s => s.dormant).map(s => s.name),
  ['不行动', '小恶魔'],
  '场上存在但本夜不行动的角色仍要列出',
);
const dormant = first.find(s => s.name === '不行动');
assert.strictEqual(dormant.dormant, true);
assert.strictEqual(dormant.index, null, '不行动的角色没有夜晚序号');
assert.strictEqual(first.find(s => s.name === '小恶魔').dormant, true, '其他夜晚才行动的角色首夜不行动');

// 3. 其他夜晚：本夜行动的角色在前，不行动的场上角色在后
const other = N.stepsFor(libCtx, 'other');
assert.deepStrictEqual(
  other.map(s => s.name),
  ['黄昏', '小恶魔', '自定义乙', '洗衣妇', '自定义甲', '占卜师', '不行动', '黎明'],
);
assert.deepStrictEqual(
  other.filter(s => !s.dormant).map(s => s.name),
  ['黄昏', '小恶魔', '黎明'],
);
assert.deepStrictEqual(
  other.filter(s => s.dormant).map(s => s.name),
  ['自定义乙', '洗衣妇', '自定义甲', '占卜师', '不行动'],
);

// 4. 本板没有的夜晚序号不能退回聚合数据（否则又出现「不行动也高亮」）
assert.strictEqual(N.nightIndex(libCtx, '自定义甲', 'other'), null);
assert.strictEqual(N.nightHas(libCtx, '自定义甲', 'first'), true);
assert.strictEqual(N.nightHas(libCtx, '自定义甲', 'other'), false);
assert.strictEqual(N.nightHas(libCtx, '不行动', 'first'), false);

// 后来手动加进板子的角色不在原 roles 里，可以退回 catalog 的序号
const addedCtx = {
  ...libCtx,
  catalog: { ...libCtx.catalog, 新加角色: { a: '新加能力', custom: 1, fn: 7, on: 0 } },
  boardNames: libCtx.boardNames.concat(['新加角色']),
  inPlay: libCtx.inPlay.concat(['新加角色']),
};
assert.strictEqual(N.nightIndex(addedCtx, '新加角色', 'first'), 10007);
assert.strictEqual(N.nightIndex(addedCtx, '新加角色', 'other'), null);

// 5. 官方板子没有本板 night 数据时退回百科表
const officialCtx = {
  nightBook,
  fixedPage: FIXED,
  catalog: { 洗衣妇: { a: '洗衣妇能力' }, 占卜师: { a: '占卜师能力' } },
  scriptDef: { kind: 'official' },
  boardNames: ['洗衣妇', '占卜师', '不行动'],
  inPlay: ['洗衣妇', '占卜师', '不行动'],
};
assert.deepStrictEqual(
  N.stepsFor(officialCtx, 'first').map(s => s.name),
  ['黄昏', '爪牙信息', '恶魔信息', '洗衣妇', '占卜师', '不行动', '黎明'],
);
const officialDormant = N.stepsFor(officialCtx, 'first').find(s => s.name === '不行动');
assert.strictEqual(officialDormant.dormant, true);
assert.strictEqual(officialDormant.index, null);

// 6. 死亡标记：同角色所有玩家都死了，才提示「无需唤醒」
assert.strictEqual(N.roleDead([{ id: 'r1' }], ['r1']), true);
assert.strictEqual(N.roleDead([{ id: 'r1' }], []), false);
assert.strictEqual(N.roleDead([{ id: 'r1' }, { id: 'r2' }], ['r1']), false);
assert.strictEqual(N.roleDead([{ id: 'r1' }, { id: 'r2' }], ['r1', 'r2']), true);
assert.strictEqual(N.roleDead([], ['r1']), false);

// 7. 导出记录：开始游戏后按固定格式生成
assert.strictEqual(N.buildRecordText(null, null), '');
const record = {
  startedAt: new Date(2026, 10, 30, 10, 5).toISOString(),
  first: ['1号玩家：获得了「中毒」标签', '3号玩家：死亡'],
  other: [],
};
const header = {
  script: '测试剧本',
  count: 2,
  distribution: [1, 0, 1, 0],
  players: [{ seat: 1, role: '洗衣妇' }, { seat: 2, role: '小恶魔' }],
  bluffs: ['占卜师', '镇长', '男爵'],
  lunaticBluffs: [],
  hasLunatic: false,
};
const recordText = N.buildRecordText(record, header);
const recordLines = recordText.split('\n');
assert.deepStrictEqual(recordLines.slice(0, 9), [
  '剧本：测试剧本',
  '人数：2',
  '开始时间：2026-11-30 10:05',
  '配比：1 / 0 / 1 / 0',
  '玩家身份',
  '1：洗衣妇',
  '2：小恶魔',
  '恶魔伪装：占卜师 镇长 男爵',
  '------------------------------------------------------------',
]);
assert.deepStrictEqual(recordLines.slice(9), [
  '首个夜晚',
  '1号玩家：获得了「中毒」标签',
  '3号玩家：死亡',
]);
assert.strictEqual(N.formatRecordTime(record.startedAt), '2026-11-30 10:05');

const lunaticText = N.buildRecordText({ ...record, first: [], other: ['2号玩家：投了死人票'] }, {
  ...header,
  hasLunatic: true,
  lunaticBluffs: ['骗子', '酒鬼', '陌客'],
});
const lunaticLines = lunaticText.split('\n');
assert.ok(lunaticLines.includes('疯子伪装：骗子 酒鬼 陌客'));
assert.ok(lunaticLines.includes('首个夜晚'));
assert.ok(lunaticLines.includes('其他夜晚'));
assert.ok(lunaticLines.includes('2号玩家：投了死人票'));

const sectionText = N.buildRecordText({
  startedAt: record.startedAt,
  sections: [
    { title: '第一天晚', lines: ['1号玩家：获得了「中毒」标签'] },
    { title: '第二天白', lines: ['1号玩家 提名 2号玩家：3号玩家（1票）'] },
    { title: '第二天夜', lines: [] },
  ],
}, header);
const sectionLines = sectionText.split('\n');
assert.ok(sectionLines.includes('第一天晚'));
assert.ok(sectionLines.includes('1号玩家：获得了「中毒」标签'));
assert.ok(sectionLines.includes('第二天白'));
assert.ok(sectionLines.includes('1号玩家 提名 2号玩家：3号玩家（1票）'));
assert.ok(sectionLines.includes('第二天夜'));
for (const title of ['第一天晚', '第二天白', '第二天夜']) {
  assert.strictEqual(sectionLines[sectionLines.indexOf(title) - 1], '-'.repeat(60), title + ' 上方应有分隔线');
}

const voteText = N.buildRecordText({
  ...record,
  first: [],
  other: [],
  votes: ['1号玩家 提名 2号玩家：3号玩家、4号玩家（2票）'],
}, header);
assert.ok(voteText.split('\n').includes('投票'));
assert.ok(voteText.split('\n').includes('1号玩家 提名 2号玩家：3号玩家、4号玩家（2票）'));

// 8. 发起/被提分开算：被提名不会让该号码在「发起人」步骤变灰
const voteDay = { nominated: [1], beenNominated: [2] };
assert.strictEqual(N.voteSeatUsed(voteDay, 1, 1, []), true, '已发起过的人不能再发起');
assert.strictEqual(N.voteSeatUsed(voteDay, 1, 2, []), false, '被提名过的人仍可发起');
assert.strictEqual(N.voteSeatUsed(voteDay, 1, 3, []), false);
assert.strictEqual(N.voteSeatUsed(voteDay, 1, 4, [4]), true, '死亡玩家不能发起');
assert.strictEqual(N.voteSeatUsed(voteDay, 2, 2, []), true, '已被提名的人不能再次被提名');
assert.strictEqual(N.voteSeatUsed(voteDay, 2, 1, []), false, '发起过的人仍可被提名');
assert.strictEqual(N.voteSeatUsed(voteDay, 2, 4, [4]), false, '死亡玩家仍可被提名');

// 9. 黎明永远最后
const lateDawnCtx = JSON.parse(JSON.stringify(libCtx));
lateDawnCtx.nightBook = nightBook.map(row =>
  row.name === '黎明' && row.phase === '首个夜晚' ? { ...row, index: 3 } : row,
);
assert.strictEqual(N.stepsFor(lateDawnCtx, 'first').slice(-1)[0].name, '黎明');

console.log('night_logic: all assertions passed');
