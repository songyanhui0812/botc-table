const DATA = JSON.parse(document.getElementById('botc-data').textContent);
const CATALOG = DATA.catalog || {};
const LIB = DATA.library || [];
const PHASE_LABEL = { first: '首个夜晚', other: '其他夜晚' };
const TYPE_CLASS = { '镇民': 't-good', '外来者': 't-other', '爪牙': 't-evil', '恶魔': 't-evil', '旅行者': 't-traveler' };
const TYPE_ORDER = ['镇民', '外来者', '爪牙', '恶魔'];
const FIXED = '夜晚行动顺序一览';
const KEY = 'botc-panel:v2';

const initialRoles = (DATA.players || []).map(p => ({ id: 'r' + p.seat, role: p.role }));

function blank() {
  return {
    v: 2,
    script: DATA.meta.script,
    roles: initialRoles,
    travelers: [],
    phase: 'first',
    sel: { first: 0, other: 0 },
    tokens: {},
    tags: {},           // 座位 id -> [自定义标签]
    dead: [],
    layout: 'circle', // 玩家区布局：circle 圆桌 / grid 一行四个
    selectedRole: null, // 板子一览里选中的角色（持久高亮）
    locks: {},                         // 座位索引 -> 锁定的角色名（0 基）
    lobbyToken: '',
    joinUrl: '',
    pad: '',                           // 话术板草稿（自动保存）
    padShown: true,
    padFull: false,
    padChips: true,                    // 话术板左侧关键词是否展开
    padSaved: [],                      // 本局保存的话术
    bluffs: [null, null, null],        // 恶魔伪装：给恶魔的三个不在场角色
    lunaticBluffs: [null, null, null], // 疯子伪装：疯子的三个假皮（仅场上有疯子时用）
    startedAt: new Date().toISOString(),
    log: [{ t: new Date().toISOString(), kind: '发牌', text: `开局：${DATA.meta.script} · ${initialRoles.length} 人（初始发牌）` }],
    edits: {},        // 角色名 -> {t, a}：改类型/能力（家规、自制角色）
    rosterEdits: {},  // 剧本 key -> {added: [{name,t,a}], removed: [角色名]}
  };
}
let state = load();
// localStorage 里可能是旧版本/已被删掉的板子，回落到默认剧本
if (!scriptDef(state.script).name) state.script = DATA.meta.script;
function load() {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return blank();
    const parsed = JSON.parse(raw);
    if (!parsed || parsed.v !== 2 || !Array.isArray(parsed.roles)) return blank();
    parsed.layout = parsed.layout === 'grid' ? 'grid' : 'circle';
    parsed.selectedRole = parsed.selectedRole || null;
    parsed.startedAt = parsed.startedAt || new Date().toISOString();
    parsed.log = Array.isArray(parsed.log) ? parsed.log : [];
    parsed.tags = parsed.tags || {};
    parsed.locks = parsed.locks && typeof parsed.locks === 'object' ? parsed.locks : {};
    parsed.lobbyToken = typeof parsed.lobbyToken === 'string' ? parsed.lobbyToken : '';
    parsed.joinUrl = typeof parsed.joinUrl === 'string' ? parsed.joinUrl : '';
    parsed.pad = typeof parsed.pad === 'string' ? parsed.pad : '';
    parsed.padShown = parsed.padShown !== false;
    parsed.padFull = parsed.padFull === true;
    parsed.padChips = parsed.padChips !== false;
    parsed.padSaved = Array.isArray(parsed.padSaved) ? parsed.padSaved : [];
    parsed.bluffs = Array.isArray(parsed.bluffs) ? parsed.bluffs.slice(0, 3) : [null, null, null];
    while (parsed.bluffs.length < 3) parsed.bluffs.push(null);
    parsed.lunaticBluffs = Array.isArray(parsed.lunaticBluffs) ? parsed.lunaticBluffs.slice(0, 3) : [null, null, null];
    while (parsed.lunaticBluffs.length < 3) parsed.lunaticBluffs.push(null);
    parsed.edits = parsed.edits || {};
    parsed.rosterEdits = parsed.rosterEdits || {};
    return parsed;
  } catch (e) { return blank(); }
}
function save() { try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (e) {} }

function toast(text) {
  const el = document.getElementById('toast');
  el.textContent = text;
  el.classList.add('on');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove('on'), 1800);
}
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
function shuffle(arr) {
  const a = arr.slice();
  for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
  return a;
}

/* ---------------------------------------------------------------- 名册 */
function roster() {
  const base = state.roles.map((item, i) => ({ id: item.id, seat: i + 1, role: item.role, traveler: false }));
  const tr = state.travelers.map((item, i) => ({ id: item.id, seat: state.roles.length + i + 1, role: item.role, traveler: true }));
  return base.concat(tr);
}
const seatName = p => p.seat + '号位';
const VORTOX = '涡流';
const vortoxActive = () => roster().some(p => p.role === VORTOX);
// 诺-达鲺：与你最近的两侧镇民中毒（跳过爪牙/外来者/旅行者）
const isNoDashii = role => /诺[-·]?达鲺/.test(role || '');

function noDashiiPoisoned() {
  const list = roster();
  const at = list.findIndex(p => isNoDashii(p.role));
  const out = new Map();
  if (at < 0) return out;
  const n = list.length;
  const nearestTownsfolk = dir => {
    for (let step = 1; step < n; step++) {
      const p = list[(at + dir * step + n) % n];
      if (roleType(p.role) === '镇民') return p;
    }
    return null;
  };
  const left = nearestTownsfolk(-1);
  const right = nearestTownsfolk(1);
  if (left) out.set(left.id, list[at].role);
  if (right) out.set(right.id, list[at].role);
  return out;
}

// 「获取信息」的镇民：能力里会得到某种信息（涡流会让这些信息为假）
const isInfoTownsfolk = role => roleType(role) === '镇民'
  && /(得知|知道|看到|获知|询问|线索|建议|告诉你)/.test(abilityOf(role) || '');

const editOf = role => (state.edits || {})[role] || {};
const roleType = role => editOf(role).t || (CATALOG[role] || {}).t || '';
const abilityOf = role => (editOf(role).a !== undefined ? editOf(role).a : (CATALOG[role] || {}).a) || '';
const tokensOf = role => (CATALOG[role] || {}).k || [];
const allRoles = () => state.roles.map(r => r.role).concat(state.travelers.map(t => t.role));

/* ---------------------------------------------------------------- 发牌 */
// 剧本来源有两种：官方（按名字，角色池取自百科 scripts 字段）
// 和「板子库」（导入的 1000+ 份剧本 JSON，角色表是固定的）

function scriptDef(key) {
  if (typeof key === 'string' && key.startsWith('lib:')) {
    const def = LIB[Number(key.slice(4))];
    if (def) return { key, kind: 'lib', name: def.name, author: def.author || '', roles: def.roles, jinx: def.jinx || [], issue: def.issue, url: def.url };
  }
  return { key, kind: 'official', name: key, author: '', roles: null };
}
function scriptLabel(key) {
  const def = scriptDef(key);
  return def.kind === 'lib' ? `${def.name}${def.author ? '（' + def.author + '）' : ''}` : def.name;
}

function poolByType(script) {
  const out = { 镇民: [], 外来者: [], 爪牙: [], 恶魔: [] };
  rosterFor(script).forEach(row => {
    if (out[row.team] && !out[row.team].includes(row.name)) out[row.team].push(row.name);
  });
  return out;
}

function actualDistribution() {
  const counts = { 镇民: 0, 外来者: 0, 爪牙: 0, 恶魔: 0 };
  roster().forEach(p => { const t = roleType(p.role); if (counts[t] !== undefined) counts[t]++; });
  return [counts.镇民, counts.外来者, counts.爪牙, counts.恶魔];
}

function setupModifierNotes() {
  return allRoles()
    .filter(r => (DATA.modifiers || {})[r])
    .map(r => {
      const m = DATA.modifiers[r];
      const parts = [];
      if (m[0]) parts.push(`外来者 ${m[0] > 0 ? '+' : ''}${m[0]}`);
      if (m[1]) parts.push(`爪牙 ${m[1] > 0 ? '+' : ''}${m[1]}`);
      if (m[2]) parts.push(`恶魔 ${m[2] > 0 ? '+' : ''}${m[2]}`);
      return `${r}（${parts.join('、') || '无净变化'}）`;
    });
}

// 说书人可以选 ±1 的那些角色
const FLEX_MODIFIERS = ['教父', '哨兵', '气球驾驶员', '隐士'];

// 教父/哨兵这类「±1 外来者」：直接在座位上换牌，不重发整局
function adjustOutsider(delta) {
  const players = [...state.roles, ...state.travelers];
  const pool = poolByType(state.script);
  const inPlay = new Set(players.map(p => p.role));
  const seatOf = id => (roster().find(p => p.id === id) || {}).seat;
  const swap = (fromType, toType, label) => {
    const from = players.filter(p => roleType(p.role) === fromType);
    const cand = shuffle(pool[toType].filter(r => !inPlay.has(r)));
    if (!from.length || !cand.length) { toast(`没有可以换的${toType}牌`); return false; }
    const player = from[Math.floor(Math.random() * from.length)];
    const before = player.role;
    player.role = cand[0];
    addLog('编辑', `${label}：${seatOf(player.id)}号位 ${before} → ${cand[0]}`);
    return true;
  };
  if (delta > 0) swap('镇民', '外来者', '外来者 +1');
  else swap('外来者', '镇民', '外来者 -1');
  save();
  renderAll();
}

function canPlay(script, n) {
  const dist = DATA.distribution[String(n)];
  if (!dist) return false;
  const pool = poolByType(script);
  return TYPE_ORDER.every((t, i) => pool[t].length >= dist[i]);
}

// 落难少女联动是单向的：有巡山人 → 必须有落难少女；有落难少女 → 不要求巡山人
function linkDamselRanger(roles) {
  const RANGER = '巡山人';
  const DAMSEL = '落难少女';
  if (!roles.includes(RANGER) || roles.includes(DAMSEL) || !CATALOG[DAMSEL]) return roles;
  // 用另一个外来者换进来，保持配比不变
  const swapOut = roles.filter(r => roleType(r) === '外来者' && r !== RANGER);
  if (!swapOut.length) return roles;
  const victim = swapOut[Math.floor(Math.random() * swapOut.length)];
  return roles.map(r => (r === victim ? DAMSEL : r));
}

// 锁定的座位：重发牌时保留这些位置的角色（其余随机）
function applyLocks(roles, n) {
  const locks = state.locks || {};
  const indices = Object.keys(locks)
    .map(Number)
    .filter(i => Number.isInteger(i) && i >= 0 && i < n && CATALOG[locks[i]]);
  if (!indices.length) return roles;
  const out = roles.slice();
  indices.forEach(i => {
    const role = locks[i];
    const at = out.indexOf(role);
    if (at >= 0) {
      [out[i], out[at]] = [out[at], out[i]];
      return;
    }
    const type = roleType(role);
    const victim = out.findIndex((r, idx) => idx !== i && !indices.includes(idx) && roleType(r) === type);
    if (victim >= 0) out[victim] = role;
    else out[i] = role;
  });
  return out;
}

function modifiersOf(roles) {
  let dOut = 0, dMin = 0, dDev = 0, kazali = false;
  roles.forEach(r => {
    const m = (DATA.modifiers || {})[r];
    if (m) { dOut += m[0]; dMin += m[1]; dDev += m[2]; }
    if (r === '卡扎力' || r === '堤丰之首') kazali = true;
  });
  return { dOut, dMin, dDev, kazali };
}

function wantedCounts(script, n, roles) {
  const dist = DATA.distribution[String(n)] || DATA.distribution['8'];
  const pool = poolByType(script);
  const { dOut, dMin, dDev, kazali } = modifiersOf(roles);
  const out = clamp(dist[1] + dOut, 0, pool['外来者'].length);
  let min = clamp(dist[2] + dMin, 0, pool['爪牙'].length);
  const dev = clamp(dist[3] + dDev, 1, Math.max(1, pool['恶魔'].length));
  if (kazali) min = 0;
  const town = clamp(n - out - min - dev, 0, pool['镇民'].length);
  return { 镇民: town, 外来者: out, 爪牙: min, 恶魔: dev };
}

function dealFor(script, n) {
  const pool = poolByType(script);
  const dist = DATA.distribution[String(n)] || DATA.distribution['8'];
  let roles = [];
  TYPE_ORDER.forEach((t, i) => { roles.push(...shuffle(pool[t]).slice(0, dist[i])); });

  // 配比调整可能引入更多同类型角色（甚至再触发别的调整），迭代到稳定
  for (let round = 0; round < 8; round++) {
    const wanted = wantedCounts(script, n, roles);
    const counts = {};
    TYPE_ORDER.forEach(t => { counts[t] = roles.filter(r => roleType(r) === t).length; });
    if (TYPE_ORDER.every(t => counts[t] === wanted[t])) {
      return { roles: shuffle(linkDamselRanger(roles)), wanted, kazali: !!modifiersOf(roles).kazali };
    }
    const next = [];
    TYPE_ORDER.forEach(t => {
      let have = roles.filter(r => roleType(r) === t);
      const need = wanted[t];
      if (have.length > need) {
        // 多出来的优先去掉「不带配比调整」的角色，别把方古/男爵自己换掉
        have = have.slice().sort((a, b) => (DATA.modifiers[b] ? 1 : 0) - (DATA.modifiers[a] ? 1 : 0)).slice(0, need);
      } else if (have.length < need) {
        const rest = shuffle(pool[t].filter(r => !have.includes(r)));
        have = have.concat(rest.slice(0, need - have.length));
      }
      next.push(...have);
    });
    roles = next;
  }
  return { roles: shuffle(linkDamselRanger(roles)), wanted: wantedCounts(script, n, roles), kazali: !!modifiersOf(roles).kazali };
}

function deal(script, n, note) {
  if (!canPlay(script, n)) { toast(`「${scriptLabel(script)}」在 ${n} 人局凑不齐配比`); return false; }
  const searchBox = document.getElementById('scriptSearch');
  if (searchBox) searchBox.value = '';
  Object.keys(state.locks || {}).forEach(key => { if (Number(key) >= n) delete state.locks[key]; });
  const { roles: drawn } = dealFor(script, n);
  const roles = applyLocks(drawn, n);
  state.script = script;
  state.roles = roles.map((role, i) => ({ id: 'r' + (i + 1), role }));
  state.travelers = [];
  state.tokens = {};
  state.dead = [];
  state.tags = {};
  state.bluffs = [null, null, null];
  state.lunaticBluffs = [null, null, null];
  state.sel = { first: 0, other: 0 };
  addLog('发牌', `${scriptLabel(script)} · ${n} 人：` + state.roles.map((item, i) => `${i + 1}号位=${item.role}`).join('，'));
  const jx = currentJinx();
  if (jx.length) addLog('编辑', `本局相克：${jx.map(j => `${j.role_a} × ${j.role_b}`).join('、')}`);
  save(); renderAll();
  if (note) toast(note);
  return true;
}

/* ---------------------------------------------------------------- 夜晚顺序 */
// 自制角色不在百科的行动顺序表里，用剧本 JSON 的 firstNight/otherNight 补，
// 编号加 10000 偏移，统一排在官方步骤之后
const CUSTOM_OFFSET = 10000;

function customSteps(phase) {
  const out = [];
  allRoles().forEach(role => {
    const entry = CATALOG[role];
    if (!entry || !entry.custom) return;
    const n = Number(phase === 'first' ? entry.fn : entry.on) || 0;
    if (n <= 0) return;
    out.push({
      phase: phase === 'first' ? '首个夜晚' : '其他夜晚',
      index: CUSTOM_OFFSET + n,
      name: role,
      page: role,
      action: entry.a || '（剧本 JSON 没给能力文本）',
      note: '自制角色 · 顺序取自剧本原表',
    });
  });
  return out.sort((a, b) => a.index - b.index);
}

// 某个角色由几号位玩家扮演（场上没这个角色就返回 null）
function seatOfRole(role) {
  return roster().find(p => p.role === role) || null;
}

// 角色在某个夜晚的官方顺序号：优先查百科顺序表，自制角色用 firstNight/otherNight
function nightIndexOf(role, phase) {
  const label = phase === 'first' ? '首个夜晚' : '其他夜晚';
  const hit = (DATA.nightBook || []).find(e => e.phase === label && e.name === role);
  if (hit) return hit.index;
  const entry = CATALOG[role] || {};
  const n = Number(phase === 'first' ? entry.fn : entry.on) || 0;
  return n > 0 ? CUSTOM_OFFSET + n : null;
}

function stepsFor(phase) {
  const roles = new Set(allRoles());
  const label = phase === 'first' ? '首个夜晚' : '其他夜晚';
  const wiki = (DATA.nightBook || []).filter(e =>
    e.phase === label && (e.page === FIXED || roles.has(e.name) || roles.has(e.page))
  );
  const list = wiki.concat(customSteps(phase)).sort((a, b) => a.index - b.index);
  // 黎明永远是最后一步
  return list.filter(s => s.name !== '黎明').concat(list.filter(s => s.name === '黎明'));
}
function stepList() { return stepsFor(state.phase); }
function selected() { return stepList()[state.sel[state.phase]] || null; }

/* ---------------------------------------------------------------- 顶部 */
function renderMeta() {
  const dist = actualDistribution();
  const chips = [
    `<span class="chip">剧本 <b>${esc(scriptLabel(state.script))}</b></span>`,
    `<span class="chip">${state.roles.length} 人${state.travelers.length ? ` + ${state.travelers.length} 旅行者` : ''} · <b>${dist.join('/')}</b></span>`,
  ];
  const jx = currentJinx();
  if (jx.length) chips.push(`<span class="chip">相克 <b>${jx.length}</b></span>`);
  document.getElementById('meta').innerHTML = chips.join('');
  document.getElementById('phase').innerHTML = Object.entries(PHASE_LABEL)
    .map(([k, v]) => `<button data-phase="${k}" class="${state.phase === k ? 'on' : ''}">${v}</button>`)
    .join('');
}

function currentJinx() {
  const roles = new Set(allRoles());
  const wiki = (DATA.jinx || []).filter(j => j.role_a && j.role_b && roles.has(j.role_a) && roles.has(j.role_b));
  // 社区剧本自带相克（JSON 里以「A&B」条目存在），两边都在场才算
  const def = scriptDef(state.script);
  const lib = (def.kind === 'lib' ? def.jinx : [])
    .map(pair => String(pair).split(/[&＆]/))
    .filter(([a, b]) => a && b && roles.has(a.trim()) && roles.has(b.trim()))
    .map(([a, b]) => ({ role_a: a.trim(), role_b: b.trim(), text: '' }));
  const seen = new Set();
  const out = [];
  for (const rule of wiki.concat(lib)) {
    const key = [rule.role_a, rule.role_b].sort().join('|');
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(rule);
  }
  return out;
}

// 相克提示卡：两边角色都在场时整块出现
function renderJinxBox() {
  const box = document.getElementById('jinxBox');
  if (!box) return;
  const list = currentJinx();
  if (!list.length) { box.hidden = true; box.innerHTML = ''; return; }
  box.hidden = false;
  box.innerHTML = `<div class="jinx-head">相克规则 · ${list.length} 条生效</div>` +
    list.map(rule => `<div class="jinx-item">
      <div class="jinx-pair">${iconHtml(rule.role_a, 'jinx-icon')}${esc(rule.role_a)}
        <span class="jinx-x">×</span>${iconHtml(rule.role_b, 'jinx-icon')}${esc(rule.role_b)}</div>
      <div class="jinx-text">${esc(rule.text || '（社区剧本只标了组合，未写规则文本）')}</div>
    </div>`).join('');
}

/* ---------------------------------------------------------------- 板子面板 */
function renderSetup() {
  const select = document.getElementById('script');
  const searchEl = document.getElementById('scriptSearch');
  if (searchEl) searchEl.placeholder = '搜索板子…（' + LIB.length + ' 份社区剧本）';
  const keyword = (document.getElementById('scriptSearch') || {}).value || '';
  const match = label => !keyword || label.toLowerCase().includes(keyword.toLowerCase());
  const official = (DATA.scripts || []).filter(match);
  const community = LIB.map((s, i) => ({ i, s })).filter(({ s }) => match(s.name + (s.author || '')));

  const groups = [];
  if (official.length) {
    groups.push(
      `<optgroup label="官方剧本">${official
        .map(s => `<option value="${esc(s)}"${s === state.script ? ' selected' : ''}>${esc(s)}</option>`)
        .join('')}</optgroup>`
    );
  }
  if (community.length) {
    groups.push(
      `<optgroup label="社区剧本（${LIB.length}）">${community
        .map(({ i, s }) => {
          const value = 'lib:' + i;
          const label = s.name + (s.author ? '（' + s.author + '）' : '');
          return `<option value="${esc(value)}"${value === state.script ? ' selected' : ''}>${esc(label)}</option>`;
        })
        .join('')}</optgroup>`
    );
  }
  const hasCurrent =
    official.includes(state.script) || community.some(({ i }) => 'lib:' + i === state.script);
  if (!hasCurrent && scriptDef(state.script).name) {
    groups.unshift(
      `<optgroup label="当前"><option value="${esc(state.script)}" selected>${esc(scriptLabel(state.script))}（当前）</option></optgroup>`
    );
  }
  select.innerHTML = groups.join('') || '<option value="">没有匹配的板子</option>';

  document.getElementById('nlabel').textContent = state.roles.length;
  document.getElementById('minus').disabled = !canPlay(state.script, state.roles.length - 1);
  document.getElementById('plus').disabled = !canPlay(state.script, state.roles.length + 1);

  const def = scriptDef(state.script);
  const baseDist = DATA.distribution[String(state.roles.length)] || [];
  const actual = actualDistribution();
  const modNotes = setupModifierNotes();
  const special = allRoles().filter(r => (DATA.specialRoles || {})[r]);
  const custom = allRoles().filter(r => (CATALOG[r] || {}).custom);
  const noOrder = custom.filter(r => {
    const e = CATALOG[r] || {};
    return !(Number(e.fn) > 0 || Number(e.on) > 0);
  });
  const linked = allRoles().includes('巡山人') && allRoles().includes('落难少女');
  const notes = [
    def.kind === 'lib' ? `作者 <b>${esc(def.author || '佚名')}</b>` : '',
    def.issue ? `第 <b>${def.issue}</b> 期 · <a href="${esc(def.url || '#')}" target="_blank" rel="noreferrer">剧本社区原文</a>` : '',
    actual.join('/') === baseDist.join('/')
      ? `配比 <b>${actual.join(' / ')}</b>（镇民/外来者/爪牙/恶魔）`
      : `配比 <b>${actual.join(' / ')}</b>（基础 ${baseDist.join('/')}，已按在场角色的设置调整）`,
    ...modNotes.map(n => `<span class="warn">设置调整：${esc(n)}</span>`),
    linked ? '<span class="warn">巡山人在场 → 落难少女必须一起上场（单向联动）</span>' : '',
    state.travelers.length ? `旅行者 <b>${state.travelers.length}</b> 名，不计入胜负人数` : '',
    noOrder.length ? `<span class="warn">${noOrder.length} 个自制角色没有夜晚序号，请对照剧本原表</span>` : '',
    ...special.map(r => `<span class="warn">${esc(r)}：${esc(DATA.specialRoles[r])}</span>`),
    (() => {
      const flex = allRoles().filter(r => FLEX_MODIFIERS.some(f => r.includes(f)));
      if (!flex.length) return '';
      const pool = poolByType(state.script);
      const inPlay = new Set(allRoles());
      const spareOut = pool['外来者'].filter(r => !inPlay.has(r)).length;
      const spareTown = pool['镇民'].filter(r => !inPlay.has(r)).length;
      const canPlus = spareOut > 0 && actual[0] > 0;
      const canMinus = spareTown > 0 && actual[1] > 0;
      return `<span class="bias">外来者 ±1
        <button data-bias="-1" ${canMinus ? '' : 'disabled'} title="把一个外来者换成镇民">−</button>
        <button data-bias="1" ${canPlus ? '' : 'disabled'} title="把一个镇民换成外来者">+</button>
        <span class="bias-hint">${flex.join('、')}：点按钮直接换一张牌（候选不足时按钮禁用）</span></span>`;
    })(),
    `<span class="warn">换板子 / 改人数会重新发牌并清空标记</span>`,
  ].filter(Boolean);
  document.getElementById('setupNote').innerHTML = notes.join('<br>');
  document.querySelectorAll('#setupNote [data-bias]').forEach(btn => btn.addEventListener('click', () => {
    adjustOutsider(Number(btn.dataset.bias));
  }));
}

/* ---------------------------------------------------------------- 步骤列表 */
function iconHtml(role, cls) {
  const src = (CATALOG[role] || {}).i;
  if (src) return `<img class="${cls}" src="${src}" alt="${esc(role)}">`;
  const ch = role ? role.slice(0, 1) : '?';
  return `<span class="${cls} fallback">${esc(ch)}</span>`;
}

function renderSteps() {
  const ul = document.getElementById('steps');
  const steps = stepList();

  const names = new Set(allRoles());
  ul.innerHTML = steps.map((step, i) => {
    const fixed = step.page === FIXED;
    const player = seatOfRole(step.name);
    // 左列改成「这个角色由几号位玩家扮演」；固定步骤没有座位，用圆点占位
    const no = player ? player.seat : (fixed ? '·' : '—');
    const cls = ['step', fixed ? 'fixed' : '', step.manual ? 'extra' : ''].join(' ');
    const tags = fixed
      ? '<span class="tag">固定</span>'
      : step.manual
        ? `<span class="tag">手动</span>${player ? '<span class="tag seat">场上</span>' : ''}`
        : step.index >= CUSTOM_OFFSET
          ? '<span class="tag">自制</span>'
          : '';
    return `<li class="${cls}" data-i="${i}" title="行动顺序 #${step.index}">
      <span class="no">${no}</span>
      <span class="step-label">${names.has(step.name) ? iconHtml(step.name, 'step-icon') : '<span class="step-icon ghost"></span>'}
        <span class="step-name">${esc(step.name)}${tags}</span></span>
    </li>`;
  }).join('');
}

// 角色选择器：默认列当前板子的角色，可勾选「全部角色」；场上已有的角色加黑框但仍可选
function openRolePicker({ title, current, allowClear, redRoles, chosen, extraAction, onPick }) {
  const inPlay = new Set(roster().map(p => p.role));
  const boardGroups = {};
  scriptRoster().forEach(row => {
    const type = row.team || '其他';
    (boardGroups[type] = boardGroups[type] || []).push(row.name);
  });
  const allGroups = {};
  Object.keys(CATALOG).forEach(name => {
    const entry = CATALOG[name] || {};
    if (!String(entry.a || '').trim()) return; // 过滤只有名字、没能力的脏数据
    const type = roleType(name) || '其他';
    (allGroups[type] = allGroups[type] || []).push(name);
  });
  const order = ['镇民', '外来者', '爪牙', '恶魔', '旅行者', '传奇角色', '奇遇角色', '其他'];

  openModal(
    title,
    `<input class="picker-search" id="pickSearch" placeholder="搜索角色名…">
     <label class="picker-all"><input type="checkbox" id="pickAll"> 包含全部角色（默认只列当前板子）</label>
     <div id="pickGroups"></div>`,
    `${extraAction ? `<button class="btn" id="pickExtra">${esc(extraAction.label)}</button>` : ''}
     ${allowClear ? '<button class="btn danger" id="pickClear">清除</button>' : ''}
     <button class="btn" id="mCancel">取消</button>`,
    () => {
      const draw = () => {
        const kw = document.getElementById('pickSearch').value.trim();
        const source = document.getElementById('pickAll').checked ? allGroups : boardGroups;
        const html = order.filter(type => source[type]).map(type => {
          const names = source[type].filter(name => !kw || name.includes(kw)).sort();
          if (!names.length) return '';
          return `<div class="picker-group"><h4>${type}</h4><div class="picker-grid">${names.map(name =>
            `<button class="pick-card ${inPlay.has(name) ? 'inplay' : ''} ${redRoles && redRoles.has(name) ? 'red' : ''} ${chosen && chosen.has(name) ? 'chosen' : ''}" data-pick="${esc(name)}" title="${esc((redRoles && redRoles.has(name) ? '恶魔伪装正在用 · ' : '') + (abilityOf(name) || ''))}">
              ${iconHtml(name, 'roster-icon')}<span>${esc(name)}</span></button>`).join('')}</div></div>`;
        }).join('');
        document.getElementById('pickGroups').innerHTML = html || '<div class="modal-hint">没有匹配的角色</div>';
        document.querySelectorAll('[data-pick]').forEach(el => el.addEventListener('click', () => {
          onPick(el.dataset.pick);
          closeModal();
        }));
      };
      draw();
      document.getElementById('pickSearch').addEventListener('input', draw);
      document.getElementById('pickAll').addEventListener('change', draw);
      document.getElementById('mCancel').onclick = closeModal;
      const clear = document.getElementById('pickClear');
      if (clear) clear.onclick = () => { onPick(null); closeModal(); };
      const extra = document.getElementById('pickExtra');
      if (extra) extra.onclick = () => { closeModal(); extraAction.onClick(); };
    }
  );
}

// 三张伪装卡（恶魔/疯子共用）
function bluffCardsHtml(list) {
  return [0, 1, 2].map(slot => {
    const role = list[slot];
    if (!role) {
      return `<div class="bluff-card empty" data-bluff="${slot}"><span class="bluff-name">＋ 选择伪装角色</span></div>`;
    }
    return `<div class="bluff-card" data-bluff="${slot}" title="点击更换：${esc(abilityOf(role) || '')}">
      ${iconHtml(role, 'roster-icon')}<span class="bluff-name">${esc(role)}</span>
    </div>`;
  }).join('');
}

// 侧栏「恶魔伪装」；场上有疯子时，下面再挂一组「疯子伪装」
function renderBluffs() {
  const box = document.getElementById('bluffCards');
  if (!box) return;
  box.innerHTML = bluffCardsHtml(state.bluffs);
  box.querySelectorAll('[data-bluff]').forEach(el => {
    const slot = Number(el.dataset.bluff);
    openPickerFor(el, slot, state.bluffs, `恶魔伪装 · 第 ${slot + 1} 张`, null, renderBluffs);
  });

  const wrap = document.getElementById('lunaticWrap');
  const lunatic = roster().find(p => p.role === '疯子');
  if (!lunatic) { wrap.hidden = true; return; }
  wrap.hidden = false;
  const lun = document.getElementById('lunaticBluffCards');
  lun.innerHTML = bluffCardsHtml(state.lunaticBluffs);
  const red = new Set(state.bluffs.filter(Boolean)); // 恶魔的三张皮在疯子选项里标红
  lun.querySelectorAll('[data-bluff]').forEach(el => {
    const slot = Number(el.dataset.bluff);
    openPickerFor(el, slot, state.lunaticBluffs, `疯子伪装 · 第 ${slot + 1} 张`, red, renderBluffs);
  });
}

function openPickerFor(el, slot, list, title, redRoles, rerender) {
  el.addEventListener('click', () => {
    openRolePicker({
      title,
      current: list[slot],
      allowClear: !!list[slot],
      redRoles,
      chosen: new Set(list.filter(Boolean)),
      onPick: role => {
        list[slot] = role;
        const who = title.startsWith('疯子') ? '疯子' : '恶魔';
        if (role) addLog('编辑', `${who}伪装第 ${slot + 1} 张 → ${role}`);
        else addLog('编辑', `清除${who}伪装第 ${slot + 1} 张`);
        save();
        rerender();
        renderSummary();
      },
    });
  });
}

/* ---------------------------------------------------------------- 详情 */
/* ---------------------------------------------------------------- 玩家 */
function hasToken(playerId, tokenId) {
  return (state.tokens[playerId] || []).includes(tokenId);
}
function toggleToken(playerId, tokenId) {
  const list = state.tokens[playerId] || (state.tokens[playerId] = []);
  const at = list.indexOf(tokenId);
  if (at >= 0) list.splice(at, 1); else list.push(tokenId);
  if (!list.length) delete state.tokens[playerId];
  const player = roster().find(p => p.id === playerId);
  const [src, label] = tokenId.split('::');
  if (player) addLog('标记', `${seatName(player)} ${at >= 0 ? '移除' : '放置'}「${label}」（来自 ${src}）`);
  save(); renderPlayers(); renderSummary();
}

function renderPlayers() {
  const table = document.getElementById('players');
  const list = roster();
  const n = list.length;
  const isGrid = state.layout === 'grid';
  const compact = !isGrid && n > 9;
  table.classList.toggle('compact', compact);
  table.classList.toggle('grid-mode', isGrid);
  table.style.maxWidth = isGrid ? 'none' : compact ? '780px' : '560px';
  document.querySelectorAll('#layoutSwitch [data-layout]').forEach(btn => {
    btn.classList.toggle('on', btn.dataset.layout === state.layout);
  });

  const alive = list.filter(p => !state.dead.includes(p.id)).length;
  const typeCount = {};
  list.forEach(p => { const t = roleType(p.role); typeCount[t] = (typeCount[t] || 0) + 1; });
  const legend = TYPE_ORDER.concat(['旅行者']).filter(t => typeCount[t])
    .map(t => `<span><i class="${TYPE_CLASS[t] || 't-other'}"></i>${esc(t)}${typeCount[t]}</span>`).join('');

  const poisonMap = noDashiiPoisoned();
  const cards = list.map(p => {
    const dead = state.dead.includes(p.id);
    const tokens = (state.tokens[p.id] || []).map(t => {
      const [src, label] = t.split('::');
      return `<span class="ptoken" title="来自 ${esc(src || '')}">${src ? iconHtml(src, 'ptoken-icon') : ''}${esc(label || t)}<button data-rm="${p.id}" data-token="${esc(t)}" title="移除标记">×</button></span>`;
    }).join('');
    const tagList = state.tags[p.id] || [];
    const poisonSrc = poisonMap.get(p.id);
    const poisonTag = poisonSrc
      ? `<span class="ptag auto poison" title="${esc(poisonSrc)}在场：与你邻近的镇民中毒（跳过爪牙/外来者）">${iconHtml(poisonSrc, 'ptag-icon')}中毒</span>`
      : '';
    const autoTag = vortoxActive() && isInfoTownsfolk(p.role)
      ? `<span class="ptag auto" title="涡流在场：这个镇民能力得到的都是错误信息（信息错误）">${iconHtml(VORTOX, 'ptag-icon')}错误</span>`
      : '';
    const tags = tagList.map((tag, idx) =>
      `<span class="ptag" data-tag-player="${p.id}" data-tag-index="${idx}" title="点击修改：${esc(tag)}">${esc(tag)}</span>`
    ).join('');
    const roleIndex = state.roles.findIndex(r => r.id === p.id);
    const locked = roleIndex >= 0 && state.locks[roleIndex] !== undefined;
    return `<div class="pcard ${dead ? 'dead' : ''} ${locked ? 'locked' : ''}" data-pid="${p.id}">
      ${roleIndex >= 0 ? `<button class="lock" data-lock="${roleIndex}" title="${locked ? '解除锁定（重发牌时会被随机）' : '锁定这个座位的角色（重发牌时保留）'}">${locked ? '🔒' : '🔓'}</button>` : ''}
      <button class="kill" data-kill="${p.id}" title="${dead ? '复活' : '死亡'}">${dead ? '✚' : '☠'}</button>
      <button class="rm" data-seat="${p.id}" title="移除这个座位">✕</button>
      ${iconHtml(p.role, 'avatar')}
      <div class="pbody">
        <div class="who">${seatName(p)}</div>
        <div class="role editable" data-seat-edit="${p.id}" title="点击修改这个座位的角色">${esc(p.role)}</div>
        <div class="type"><i class="${TYPE_CLASS[roleType(p.role)] || 't-other'}"></i>${esc(roleType(p.role) || '未知')}</div>
        <div class="ptokens">${tokens}</div>
        <div class="ptags">${poisonTag}${autoTag}${tags}<button class="ptag-add" data-tag-add="${p.id}" title="加自定义标签">＋</button><button class="ptag-add" data-token-add="${p.id}" title="放置 / 移除标记">✚</button></div>
      </div>
    </div>`;
  }).join('');

  table.innerHTML = `
    <div class="hub">
      <div class="hub-total">${n}<span>人</span></div>
      <div class="hub-script">${esc(scriptDef(state.script).name)}</div>
      <div class="hub-alive">存活 <b>${alive}</b> / ${n}</div>
      <div class="hub-legend">${legend}</div>
      <div class="hub-hint">1 号位在正上方 · 顺时针</div>
    </div>
    ${cards}
  `;

  if (!isGrid) {
    const radius = 42;
    list.forEach((p, i) => {
      const el = table.querySelector(`[data-pid="${p.id}"]`);
      if (!el) return;
      const angle = ((-90 + (360 / n) * i) * Math.PI) / 180;
      el.style.left = (50 + radius * Math.cos(angle)).toFixed(2) + '%';
      el.style.top = (50 + radius * Math.sin(angle)).toFixed(2) + '%';
    });
  }

  table.querySelectorAll('[data-kill]').forEach(el => el.addEventListener('click', () => {
    const id = el.dataset.kill;
    const at = state.dead.indexOf(id);
    if (at >= 0) state.dead.splice(at, 1); else state.dead.push(id);
    const player = roster().find(p => p.id === id);
    if (player) addLog('死亡', `${seatName(player)}（${player.role}）${at >= 0 ? '标记复活' : '标记死亡'}`);
    save(); renderPlayers(); renderSummary();
  }));
  table.querySelectorAll('[data-rm]').forEach(el => el.addEventListener('click', () => {
    toggleToken(el.dataset.rm, el.dataset.token);
  }));
  table.querySelectorAll('[data-lock]').forEach(el => el.addEventListener('click', event => {
    event.stopPropagation();
    const index = Number(el.dataset.lock);
    if (state.locks[index] !== undefined) delete state.locks[index];
    else if (state.roles[index]) state.locks[index] = state.roles[index].role;
    // 索引会随人数变化，超出范围的锁丢掉
    Object.keys(state.locks).forEach(key => { if (Number(key) >= state.roles.length) delete state.locks[key]; });
    save();
    renderPlayers();
    toast(state.locks[index] !== undefined ? `已锁定 ${index + 1}号位` : '已解锁');
  }));
  table.querySelectorAll('[data-seat]').forEach(el => el.addEventListener('click', () => removeSeat(el.dataset.seat)));
  table.querySelectorAll('[data-seat-edit]').forEach(el => el.addEventListener('click', () => openSeatRole(el.dataset.seatEdit)));
  table.querySelectorAll('[data-tag-add]').forEach(el => el.addEventListener('click', event => {
    event.stopPropagation();
    openTagEditor(el.dataset.tagAdd);
  }));
  table.querySelectorAll('[data-token-add]').forEach(el => el.addEventListener('click', event => {
    event.stopPropagation();
    openTokenEditor(el.dataset.tokenAdd);
  }));
  table.querySelectorAll('[data-tag-player]').forEach(el => el.addEventListener('click', event => {
    event.stopPropagation();
    openTagEditor(el.dataset.tagPlayer, Number(el.dataset.tagIndex));
  }));
}

/* ---------------------------------------------------------------- 增删座位 */
function removeSeat(id) {
  const leaving = roster().find(p => p.id === id);
  const travelerAt = state.travelers.findIndex(t => t.id === id);
  if (travelerAt >= 0) {
    state.travelers.splice(travelerAt, 1);
  } else {
    const at = state.roles.findIndex(r => r.id === id);
    if (at < 0) return;
    if (state.roles.length <= 5) { toast('最少 5 人开局'); return; }
    state.roles.splice(at, 1);
    // 配比可能因此不合法，提示但不强行重发
    if (!canPlay(state.script, state.roles.length)) toast('当前人数在这个板子里配比不齐，建议换剧本或重发牌');
  }
  delete state.tokens[id];
  delete state.tags[id];
  state.dead = state.dead.filter(x => x !== id);
  if (leaving) addLog('座位', `移除 ${seatName(leaving)}（${leaving.role}）`);
  save(); renderAll();
  toast('已移除一个座位');
}

function addTraveler() {
  const present = new Set(allRoles());
  const pool = (DATA.travelers || []).filter(r => !present.has(r));
  if (!pool.length) { toast('没有可加的旅行者了'); return; }
  const role = pool[Math.floor(Math.random() * pool.length)];
  state.travelers.push({ id: 't' + Date.now().toString(36), role });
  addLog('座位', `加入旅行者「${role}」（不计入胜负人数）`);
  save(); renderAll();
  toast(`加入旅行者：${role}`);
}

/* ---------------------------------------------------------------- 结算 */
function deathsTonight() {
  return roster().filter(p => state.dead.includes(p.id));
}

function renderSummary() {
  const deaths = deathsTonight();
  const steps = stepList();
  document.getElementById('summary').innerHTML = `
    <span>黎明宣布死亡：<b>${deaths.length ? deaths.map(p => esc(seatName(p))).join('、') : '无人死亡'}</b></span>
  `;

  const jinx = currentJinx().map(j => `相克：${j.role_a} + ${j.role_b}`).join('\n');
  const list = roster();
  const def = scriptDef(state.script);
  const lines = [
    `剧本：${scriptLabel(state.script)}　人数：${list.length}　生成：${DATA.meta.generatedAt}`,
    def.issue ? `剧本社区：第 ${def.issue} 期 ${def.url || ''}` : '',
    `配比：${actualDistribution().join(' / ')}${actualDistribution().join('/') === (DATA.distribution[String(state.roles.length)] || []).join('/') ? '' : `（基础 ${(DATA.distribution[String(state.roles.length)] || []).join('/')}，设置调整：${setupModifierNotes().join('、') || '无'}）`}`,
    `玩家：${list.map(p => {
      const tags = (state.tags[p.id] || []).join('、');
      return `${seatName(p)}=${p.role}${tags ? `[${tags}]` : ''}`;
    }).join('，')}`,
    `恶魔伪装：${state.bluffs.filter(Boolean).join('、') || '未设置'}`,
    ...(list.some(p => p.role === '疯子') ? [`疯子伪装：${state.lunaticBluffs.filter(Boolean).join('、') || '未设置'}`] : []),
    ...(list.some(p => p.role === VORTOX) ? ['涡流在场：所有获取信息的镇民得到的是错误信息'] : []),
    ...(() => {
      const poisoned = noDashiiPoisoned();
      if (!poisoned.size) return [];
      const seats = [...poisoned.keys()].map(id => {
        const player = list.find(p => p.id === id);
        return player ? seatName(player) : id;
      });
      return [`诺达鲺毒：${seats.join('、')}`];
    })(),
    jinx ? `\n${jinx}` : '',
    `\n【${PHASE_LABEL[state.phase]}】`,
    ...steps.map(s => `  ${s.index}. ${s.name}${s.page === FIXED ? '（固定）' : ''}`),
    `\n黎明宣布死亡：${deaths.length ? deaths.map(p => seatName(p)).join('、') : '无人死亡'}`,
  ];
  document.getElementById('log').value = lines.filter(Boolean).join('\n');
  document.getElementById('warns').innerHTML = (DATA.meta.warnings || [])
    .map(w => `<div class="warn">· ${esc(w)}</div>`).join('');
}

/* ---------------------------------------------------------------- 板子一览 */
const ROSTER_GROUPS = [
  ['镇民', '善良阵营 · 镇民', 'good'],
  ['外来者', '善良阵营 · 外来者', 'good'],
  ['爪牙', '邪恶阵营 · 爪牙', 'evil'],
  ['恶魔', '邪恶阵营 · 恶魔', 'evil'],
];
const ROSTER_EXTRA = [
  ['旅行者', '旅行者', 'other'],
  ['传奇角色', '传奇角色', 'other'],
  ['奇遇角色', '奇遇角色', 'other'],
];

// 板子的角色表 = 基础表（官方按 scripts 字段 / 社区按 JSON） + 手工增删 + 类型覆盖
function rosterFor(key) {
  const def = scriptDef(key);
  const edits = (state.rosterEdits || {})[key] || {};
  const removed = new Set(edits.removed || []);
  let base;
  if (def.kind === 'lib') {
    base = def.roles.map(([name]) => name);
  } else {
    base = Object.entries(CATALOG)
      .filter(([, entry]) => (entry.s || []).includes(key))
      .map(([name]) => name);
  }
  const out = base.filter(name => !removed.has(name)).map(name => ({ name, team: roleType(name) }));
  (edits.added || []).forEach(item => {
    if (!out.some(row => row.name === item.name)) out.push({ name: item.name, team: roleType(item.name) });
  });
  return out;
}

function scriptRoster() { return rosterFor(state.script); }

function rosterEditsOf(key) {
  const all = state.rosterEdits || (state.rosterEdits = {});
  if (!all[key]) all[key] = { added: [], removed: [] };
  all[key].added = all[key].added || [];
  all[key].removed = all[key].removed || [];
  return all[key];
}

function rosterColumn(group, items, inPlay) {
  const [team, label, cls] = group;
  const list = items.filter(r => r.team === team);
  if (!list.length) return '';
  return `<div class="roster-col ${cls}">
    <h3>${label}<span class="n">${list.length}</span></h3>
    <div class="roster-list">${list.map(r => `
      <div class="roster-item ${inPlay.has(r.name) ? 'on' : ''} ${state.selectedRole === r.name ? 'selected' : ''}"
        data-role="${esc(r.name)}" title="点击选中并查看能力：${esc(abilityOf(r.name) || '暂无能力文本')}">
        ${iconHtml(r.name, 'roster-icon')}<span>${esc(r.name)}</span>
        <span class="edit-dot" data-edit-role="${esc(r.name)}" title="编辑角色">✎</span>
      </div>`).join('')}</div>
  </div>`;
}

function renderRoster() {
  const box = document.getElementById('roster');
  const items = scriptRoster();
  const inPlay = new Set(allRoles());
  const main = ROSTER_GROUPS.map(g => rosterColumn(g, items, inPlay)).join('');
  // 旅行者/传奇/奇遇不属于四类主阵营，横向排一行小标签即可
  const extras = items.filter(r => ['旅行者', '传奇角色', '奇遇角色'].includes(r.team));
  const extraHtml = extras.length
    ? `<div class="roster-extra"><span class="roster-extra-label">旅行者 / 传奇 / 奇遇 ${extras.length}</span>${extras
        .map(r => `<span class="roster-chip ${inPlay.has(r.name) ? 'on' : ''} ${state.selectedRole === r.name ? 'selected' : ''}"
          data-role="${esc(r.name)}" title="点击选中并查看能力">
          ${iconHtml(r.name, 'roster-icon')}${esc(r.name)}
          <span class="edit-dot" data-edit-role="${esc(r.name)}" title="编辑角色">✎</span></span>`)
        .join('')}</div>`
    : '';
  box.innerHTML =
    (main ? `<div class="roster-grid">${main}</div>` : '<div class="roster-empty">这个板子没有可识别的角色表</div>') +
    extraHtml;
  box.querySelectorAll('[data-edit-role]').forEach(el => el.addEventListener('click', event => {
    event.stopPropagation();
    openRoleEditor(el.dataset.editRole);
  }));
  box.querySelectorAll('[data-role]').forEach(el => el.addEventListener('click', () => toggleRoleSelect(el.dataset.role)));

  const info = document.getElementById('rosterInfo');
  const picked = state.selectedRole;
  if (picked) {
    info.hidden = false;
    info.innerHTML = `${iconHtml(picked, 'roster-icon')}
      <div><b>${esc(picked)}</b><span class="kind">${esc(roleType(picked) || '未知')}</span>
      <div>${esc(abilityOf(picked) || '（还没有能力文本，点 ✎ 补上）')}</div></div>`;
  } else {
    info.hidden = true;
    info.innerHTML = '';
  }
}

function toggleRoleSelect(name) {
  state.selectedRole = state.selectedRole === name ? null : name;
  save();
  renderRoster();
}

/* ---------------------------------------------------------------- 话术板 */
const PAD_GROUPS = [
  ['唤醒', ['请睁眼', '请闭眼', '请选择一名玩家', '请选择两名玩家', '请选择三名玩家', '请指给我看', '请收回你的角色标记']],
  ['状态', ['你中毒了', '你醉酒了', '你的能力失效了', '你被保护了', '你已经死亡', '你复活了']],
  ['信息', ['你会得知：', '你的信息是错误的', '没有人死亡', '没有人被处决', '你得知的数字是：']],
  ['流程', ['现在开始投票', '投票结束', '你被提名了', '你被处决了', '天亮，请睁眼']],
];

function renderPad() {
  const card = document.getElementById('padCard');
  const text = document.getElementById('padText');
  const chips = document.getElementById('padChips');
  if (!card) return;
  card.hidden = !state.padShown;
  document.getElementById('padOpen').classList.toggle('on', state.padShown);
  if (text.value !== (state.pad || '')) text.value = state.pad || '';

  card.classList.toggle('pad-full', !!state.padFull);
  document.getElementById('padFull').textContent = state.padFull ? '退出全屏' : '全屏';
  card.classList.toggle('chips-collapsed', !state.padChips);
  document.getElementById('padChipsToggle').textContent = state.padChips ? '隐藏关键词' : '显示关键词';

  const dynamic = [];
  roster().forEach(p => dynamic.push([seatName(p), seatName(p)]));

  const bluffChips = list => {
    const chipsHtml = (list || []).filter(Boolean).map(role =>
      `<button class="pad-chip" data-pad="${esc(role)}">${esc(role)}</button>`).join('');
    return chipsHtml || '<span class="pad-empty">未设置</span>';
  };
  const savedChips = (state.padSaved || []).map((text, i) =>
    `<span class="pad-saved"><button class="pad-chip" data-pad="${esc(text)}" title="${esc(text)}">${esc(text.length > 14 ? text.slice(0, 14) + '…' : text)}</button><button class="pad-saved-del" data-saved-del="${i}" title="删除这条话术">×</button></span>`).join('');

  chips.innerHTML = PAD_GROUPS.map(([title, items]) => `
    <div class="pad-group-title">${esc(title)}</div>
    <div class="pad-group-chips">${items.map(t =>
      `<button class="pad-chip" data-pad="${esc(t)}">${esc(t)}</button>`).join('')}</div>`).join('') +
    `<div class="pad-group-title">恶魔伪装</div><div class="pad-group-chips">${bluffChips(state.bluffs)}</div>` +
    (roster().some(p => p.role === '疯子')
      ? `<div class="pad-group-title">疯子伪装</div><div class="pad-group-chips">${bluffChips(state.lunaticBluffs)}</div>`
      : '') +
    (dynamic.length ? `<div class="pad-group-title">座位</div><div class="pad-group-chips">${dynamic
      .map(([label, value]) => `<button class="pad-chip" data-pad="${esc(value)}">${esc(label)}</button>`).join('')}</div>` : '') +
    (savedChips ? `<div class="pad-group-title">已存话术</div><div class="pad-group-chips">${savedChips}</div>` : '');

  chips.querySelectorAll('[data-pad]').forEach(btn => btn.addEventListener('click', () => insertPad(btn.dataset.pad)));
  chips.querySelectorAll('[data-saved-del]').forEach(btn => btn.addEventListener('click', event => {
    event.stopPropagation();
    state.padSaved.splice(Number(btn.dataset.savedDel), 1);
    save();
    renderPad();
  }));
}

// 在光标处插入关键词，保留已有草稿
function insertPad(text) {
  const el = document.getElementById('padText');
  const start = typeof el.selectionStart === 'number' ? el.selectionStart : el.value.length;
  const end = typeof el.selectionEnd === 'number' ? el.selectionEnd : el.value.length;
  const before = el.value.slice(0, start);
  const after = el.value.slice(end);
  const glue = before && !/[\s\n（(]$/.test(before) ? ' ' : '';
  el.value = before + glue + text + after;
  el.focus();
  const caret = (before + glue + text).length;
  el.selectionStart = el.selectionEnd = caret;
  state.pad = el.value;
  save();
}

/* ---------------------------------------------------------------- 玩家端大厅 */
const lobbyHosted = () => location.protocol === 'http:' || location.protocol === 'https:';
let lobbyPoll = null;

async function lobbyApi(path, body) {
  const res = await fetch(path, {
    method: body ? 'POST' : 'GET',
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  return res.json();
}

function renderLobbyCard() {
  const box = document.getElementById('lobbyBody');
  if (!box) return;
  if (!lobbyHosted()) {
    box.innerHTML = `<div class="lobby-hint">多人同时抽身份需要一台「公共服务器」让手机们连同一个页面：<br>
      <b>python -m player.server</b><br>
      然后从 <b>http://你的IP:8777/host</b> 打开说书人面板，玩家扫同一地址落座。<br><br>
      电脑、服务器、或安卓手机的 Termux 都可以跑它（手机开热点，玩家连热点即可）。</div>`;
    return;
  }
  if (!state.lobbyToken) {
    box.innerHTML = `<div class="lobby-hint">创建大厅后，玩家用手机打开地址选座位。</div>
      <button class="btn" id="lobbyCreate">创建玩家大厅</button>`;
    document.getElementById('lobbyCreate').onclick = createLobby;
    return;
  }
  box.innerHTML = `
    <div class="lobby-hint">说书人入口（自己收藏，别转发）：</div>
    <div class="lobby-row"><button class="btn small" id="lobbyHostLink">复制我的说书人链接</button></div>
    <div class="lobby-hint">玩家扫码落座（同一 WiFi）：</div>
    <img class="join-qr" src="/api/qr?text=${encodeURIComponent(state.joinUrl || location.origin + '/')}" alt="玩家加入二维码">
    <div class="join-url">${esc(state.joinUrl || location.origin + '/')}</div>
    <div class="lobby-row" id="lobbySeats"></div>
    <div class="lobby-row">
      <button class="btn" id="lobbyStart">开始游戏</button>
      <button class="btn" id="lobbyReset">重置座位</button>
      <button class="btn" id="lobbyClose">关闭大厅</button>
    </div>
    <div class="lobby-hint" id="lobbyStatus">等待玩家入座…</div>`;
  document.getElementById('lobbyHostLink').onclick = copyHostLink;
  document.getElementById('lobbyStart').onclick = startLobby;
  document.getElementById('lobbyReset').onclick = resetLobby;
  document.getElementById('lobbyClose').onclick = () => {
    state.lobbyToken = '';
    state.joinUrl = '';
    save();
    renderLobbyCard();
  };
  refreshLobby();
  refreshJoinUrl();
  if (!lobbyPoll) {
    lobbyPoll = setInterval(() => {
      if (state.lobbyToken && lobbyHosted()) refreshLobby();
    }, 2000);
  }
}

async function createLobby() {
  const seats = state.roles.map((item, i) => ({
    seat: i + 1,
    role: item.role,
    locked: (state.locks || {})[i] !== undefined,
  }));
  const roleInfo = {};
  roster().forEach(p => {
    roleInfo[p.role] = {
      t: roleType(p.role),
      a: abilityOf(p.role),
      icon: (CATALOG[p.role] || {}).i || '',
    };
  });

  // 整张板子的角色表 + 夜间顺序，给玩家端画「角色一览」
  const boardTeams = { 镇民: [], 外来者: [], 爪牙: [], 恶魔: [], 旅行者: [], 传奇角色: [], 奇遇角色: [] };
  scriptRoster().forEach(row => {
    const team = boardTeams[row.team] ? row.team : '镇民';
    boardTeams[team].push({
      name: row.name,
      a: abilityOf(row.name),
      icon: (CATALOG[row.name] || {}).i || '',
    });
  });
  const phaseName = phase => (phase === 'first' ? '首个夜晚' : '其他夜晚');
  const nightHas = (name, phase) =>
    (DATA.nightBook || []).some(e => e.phase === phaseName(phase) && e.name === name) ||
    Number((CATALOG[name] || {})[phase === 'first' ? 'fn' : 'on']) > 0;
  Object.values(boardTeams).forEach(list => list.forEach(row => {
    row.first = nightHas(row.name, 'first');
    row.other = nightHas(row.name, 'other');
  }));
  const boardNames = new Set(scriptRoster().map(r => r.name));
  const board = {
    script: scriptLabel(state.script),
    players: state.roles.length,
    teams: boardTeams,
    firstNight: (DATA.nightBook || [])
      .filter(e => e.phase === '首个夜晚' && boardNames.has(e.name))
      .sort((a, b) => a.index - b.index)
      .map(e => e.name),
    otherNight: (DATA.nightBook || [])
      .filter(e => e.phase === '其他夜晚' && boardNames.has(e.name))
      .sort((a, b) => a.index - b.index)
      .map(e => e.name),
  };
  try {
    const res = await lobbyApi('/api/session', { script: scriptLabel(state.script), seats, roleInfo, board, hostName: '' });
    if (res.error) { toast(res.error); return; }
    state.lobbyToken = res.hostToken;
    state.joinUrl = res.joinUrl;
    save();
    renderLobbyCard();
    toast('大厅已创建，把地址发给玩家');
  } catch (e) {
    toast('连不上本地服务器');
  }
}

async function copyHostLink() {
  try {
    const res = await lobbyApi('/api/host-link');
    if (!res.url) { toast(res.error || '拿不到入口'); return; }
    await navigator.clipboard.writeText(res.url);
    toast('已复制说书人入口，别发给别人');
  } catch (e) {
    toast('连不上服务器：请用 /host?key=… 地址打开，并确认服务器在运行');
  }
}

// 热点/局域网 IP 可能变，定期用服务器最新地址刷新二维码
async function refreshJoinUrl() {
  try {
    const info = await lobbyApi('/api/session');
    if (info.joinUrl && info.joinUrl !== state.joinUrl) {
      state.joinUrl = info.joinUrl;
      save();
      const img = document.querySelector('.join-qr');
      const link = document.querySelector('.join-url');
      if (img) img.src = '/api/qr?text=' + encodeURIComponent(info.joinUrl);
      if (link) link.textContent = info.joinUrl;
    }
  } catch (e) { /* 连不上时保持原样，refreshLobby 会提示 */ }
}

async function startLobby() {
  try {
    const res = await lobbyApi('/api/start', { hostToken: state.lobbyToken });
    if (res.error) { toast(res.error); return; }
    toast('已开始，玩家现在能看到身份');
    refreshLobby();
  } catch (e) { toast('连不上本地服务器'); }
}

async function resetLobby() {
  try {
    const res = await lobbyApi('/api/reset', { hostToken: state.lobbyToken });
    if (res.error) { toast(res.error); return; }
    toast('已重置座位');
    refreshLobby();
  } catch (e) { toast('连不上本地服务器'); }
}

async function refreshLobby() {
  try {
    const data = await lobbyApi('/api/lobby');
    const seats = document.getElementById('lobbySeats');
    const status = document.getElementById('lobbyStatus');
    if (!seats) return;
    if (!data.active) { if (status) status.textContent = '大厅已被关闭'; return; }
    seats.innerHTML = data.seats.map(s => `<span class="lobby-seat ${s.taken ? 'on' : ''}">${s.seat}号位${s.taken ? ' · ' + esc(s.player) : ''}</span>`).join('');
    if (status) {
      const joined = data.seats.filter(s => s.taken).length;
      status.textContent = data.started ? '游戏已开始' : `等待玩家入座…（${joined}/${data.seats.length}）`;
    }
    const startBtn = document.getElementById('lobbyStart');
    if (startBtn) startBtn.disabled = !!data.started;
  } catch (e) {
    const box = document.getElementById('lobbyBody');
    if (box) {
      box.innerHTML = `<div class="lobby-hint">连不上服务器。<br>
        确认终端里 <b>python -m player.server</b> 还在运行，并且你是用它打印的
        <b>http://IP:8777/host?key=...</b> 打开的这页（不是直接双击 HTML）。</div>
        <button class="btn" id="lobbyRetry">重新连接</button>`;
      const retry = document.getElementById('lobbyRetry');
      if (retry) retry.onclick = () => renderLobbyCard();
    }
  }
}

/* ---------------------------------------------------------------- 对局记录 */
const LOG_KIND_CLASS = {
  发牌: 'k-deal', 标记: 'k-token', 死亡: 'k-death', 步骤: 'k-step',
  编辑: 'k-edit', 座位: 'k-seat', 夜晚: 'k-phase', 重置: 'k-reset',
};

function addLog(kind, text) {
  state.log.push({ t: new Date().toISOString(), kind, text });
  if (state.log.length > 600) state.log.splice(0, state.log.length - 600);
  save();
}
const fmtTime = iso => {
  const d = new Date(iso);
  return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
};
const fmtDate = iso => {
  const d = new Date(iso);
  return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
};

function renderLogPage() {
  const meta = document.getElementById('logMeta');
  const list = document.getElementById('logList');
  const players = roster();
  meta.textContent = `${scriptLabel(state.script)} · ${players.length} 人 · ${fmtDate(state.startedAt)} 开始 · 共 ${state.log.length} 条`;
  if (!state.log.length) {
    list.innerHTML = '<div class="log-empty">还没有操作记录。发牌、放标记、标死亡、完成步骤都会记在这里。</div>';
    return;
  }
  list.innerHTML = state.log.map(entry => `<div class="log-row">
    <span class="log-time">${fmtTime(entry.t)}</span>
    <span class="log-kind ${LOG_KIND_CLASS[entry.kind] || ''}">${esc(entry.kind)}</span>
    <span class="log-text">${esc(entry.text)}</span>
  </div>`).join('');
}

function openLogPage() {
  document.getElementById('logPage').hidden = false;
  renderLogPage();
  const body = document.getElementById('logList');
  body.scrollTop = body.scrollHeight;
}

function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

function fitText(ctx, text, maxWidth) {
  if (ctx.measureText(text).width <= maxWidth) return text;
  let out = text;
  while (out.length > 1 && ctx.measureText(out + '…').width > maxWidth) out = out.slice(0, -1);
  return out + '…';
}

function wrapText(ctx, text, maxWidth) {
  const lines = [];
  let cur = '';
  for (const ch of String(text)) {
    if (ch === '\n') { lines.push(cur); cur = ''; continue; }
    if (cur && ctx.measureText(cur + ch).width > maxWidth) { lines.push(cur); cur = ch; }
    else cur += ch;
  }
  if (cur) lines.push(cur);
  return lines.length ? lines : [''];
}

// 把整局记录画成一张长图（纯 canvas，不依赖任何截图插件）
function renderLogCanvas() {
  const W = 920, PAD = 52;
  const font = '15px "Noto Serif SC","Songti SC","Microsoft YaHei",sans-serif';
  const probe = document.createElement('canvas').getContext('2d');
  probe.font = font;
  const textW = W - PAD * 2 - 110;
  const rows = state.log.map(e => ({ t: fmtTime(e.t), kind: e.kind, lines: wrapText(probe, e.text, textW) }));
  const players = roster();
  const playerRows = Math.ceil(Math.max(players.length, 1) / 2);
  const headerH = 150 + playerRows * 28;
  const bodyH = rows.reduce((sum, row) => sum + row.lines.length * 26 + 14, 0);
  const H = headerH + bodyH + 110;
  // 长图很高时降采样，否则会撞上浏览器 canvas 的 32767px 上限
  const dpr = H * 2 > 30000 ? 1 : 2;

  const canvas = document.createElement('canvas');
  canvas.width = W * dpr;
  canvas.height = H * dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);

  ctx.fillStyle = '#f6f0e4';
  ctx.fillRect(0, 0, W, H);
  ctx.fillStyle = '#fffdf7';
  ctx.strokeStyle = '#e3d8c3';
  roundRect(ctx, 18, 18, W - 36, H - 36, 18);
  ctx.fill();
  ctx.stroke();

  let y = 64;
  ctx.fillStyle = '#2a241d';
  ctx.font = 'bold 28px "Noto Serif SC","Songti SC",serif';
  ctx.fillText('对局记录', PAD, y);
  ctx.font = font;
  ctx.fillStyle = '#837767';
  y += 30;
  ctx.fillText(`${scriptLabel(state.script)} · ${players.length} 人 · ${fmtDate(state.startedAt)} 开始 · 共 ${state.log.length} 条`, PAD, y);

  y += 40;
  ctx.fillStyle = '#2a241d';
  ctx.font = 'bold 15px "Noto Serif SC",serif';
  ctx.fillText(`座位（存活 ${players.filter(p => !state.dead.includes(p.id)).length} / ${players.length}）`, PAD, y);
  y += 26;
  ctx.font = font;
  const colW = (W - PAD * 2) / 2;
  players.forEach((p, i) => {
    const x = PAD + (i % 2) * colW;
    const yy = y + Math.floor(i / 2) * 28;
    ctx.fillStyle = '#2a241d';
    const tags = (state.tags[p.id] || []).join('、');
    const line = `${p.seat}号位  ${p.role}${state.dead.includes(p.id) ? '（死亡）' : ''}${tags ? `　[${tags}]` : ''}`;
    ctx.fillText(fitText(ctx, line, colW - 24), x, yy);
  });
  y += playerRows * 28 + 16;

  y += 22;
  ctx.font = font;
  ctx.fillStyle = '#2a241d';
  ctx.fillText(`恶魔伪装：${state.bluffs.filter(Boolean).join('、') || '未设置'}`, PAD, y);
  y += 22;
  if (players.some(p => p.role === '疯子')) {
    ctx.fillText(`疯子伪装：${state.lunaticBluffs.filter(Boolean).join('、') || '未设置'}`, PAD, y);
    y += 22;
  }
  if (players.some(p => p.role === VORTOX)) {
    ctx.fillText('涡流在场：所有获取信息的镇民得到的是错误信息', PAD, y);
    y += 22;
  }
  const dashii = [...noDashiiPoisoned().keys()].map(id => players.find(p => p.id === id)).filter(Boolean);
  if (dashii.length) {
    ctx.fillText(`诺达鲺毒：${dashii.map(p => `${p.seat}号位 ${p.role}`).join('、')}`, PAD, y);
    y += 22;
  }

  ctx.strokeStyle = '#e3d8c3';
  ctx.beginPath();
  ctx.moveTo(PAD, y);
  ctx.lineTo(W - PAD, y);
  ctx.stroke();
  y += 32;

  for (const row of rows) {
    ctx.font = '12px ui-monospace, Consolas, monospace';
    ctx.fillStyle = '#a2927b';
    ctx.fillText(row.t, PAD, y);
    ctx.font = '12px "Microsoft YaHei",sans-serif';
    ctx.fillStyle = '#b0842f';
    ctx.fillText(row.kind, PAD + 50, y);
    ctx.font = font;
    ctx.fillStyle = '#2a241d';
    row.lines.forEach((line, idx) => ctx.fillText(line, PAD + 104, y + idx * 26));
    y += row.lines.length * 26 + 14;
  }

  ctx.font = '12px "Microsoft YaHei",sans-serif';
  ctx.fillStyle = '#a2927b';
  ctx.fillText(`${fmtDate(new Date().toISOString())} · 夜晚流程台生成`, PAD, H - 38);
  return canvas;
}

function exportLogImage() {
  const canvas = renderLogCanvas();
  const safeName = `对局记录_${scriptDef(state.script).name}_${fmtDate(new Date().toISOString())}`.replace(/[\\/:*?"<>|]/g, '_');
  canvas.toBlob(blob => {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = safeName + '.png';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
  }, 'image/png');
  toast('长图已生成，正在下载');
}

function logText() {
  const players = roster();
  return [
    `对局记录 · ${scriptLabel(state.script)} · ${players.length} 人`,
    `开始：${fmtDate(state.startedAt)}`,
    `座位：${players.map(p => {
      const tags = (state.tags[p.id] || []).join('、');
      return `${p.seat}号位=${p.role}${state.dead.includes(p.id) ? '（死亡）' : ''}${tags ? `[${tags}]` : ''}`;
    }).join('，')}`,
    '',
    ...state.log.map(e => `${fmtTime(e.t)} [${e.kind}] ${e.text}`),
  ].join('\n');
}

/* ---------------------------------------------------------------- 角色编辑 */
const ROLE_TYPES_ALL = ['镇民', '外来者', '爪牙', '恶魔', '旅行者', '传奇角色', '奇遇角色'];

function openModal(title, bodyHtml, footHtml, onMount) {
  document.getElementById('modalTitle').textContent = title;
  document.getElementById('modalBody').innerHTML = bodyHtml;
  document.getElementById('modalFoot').innerHTML = footHtml;
  document.getElementById('modal').hidden = false;
  if (onMount) onMount();
}
function closeModal() { document.getElementById('modal').hidden = true; }

// 改某个座位拿到的角色：从当前板子角色表里挑，或临时手输
function openSeatRole(playerId) {
  const p = roster().find(row => row.id === playerId);
  if (!p) return;
  openRolePicker({
    title: `改 ${seatName(p)} 的角色`,
    current: p.role,
    chosen: new Set([p.role]),
    extraAction: { label: '自定义角色名', onClick: () => openCustomSeatRole(playerId) },
    onPick: role => applySeatRole(playerId, role),
  });
}

function applySeatRole(playerId, role) {
  const item = state.roles.find(row => row.id === playerId) || state.travelers.find(row => row.id === playerId);
  const p = roster().find(row => row.id === playerId);
  if (!item || !p) return;
  const before = item.role;
  item.role = role;
  addLog('编辑', `${seatName(p)} 角色 ${before} → ${role}`);
  // 手输的角色不在板子表里时，顺手加进去，之后可以在「板子一览」里编辑
  if (!scriptRoster().some(row => row.name === role)) {
    const rosterEdits = rosterEditsOf(state.script);
    if (!rosterEdits.added.some(row => row.name === role)) rosterEdits.added.push({ name: role });
    if (!state.edits[role]) state.edits[role] = { t: '镇民', a: '' };
  }
  // 手动改成巡山人/落难少女时，也把另一半补进最近的空外来者位
  const partner = role === '巡山人' ? '落难少女' : null;
  if (partner && CATALOG[partner] && !state.roles.some(r => r.role === partner)) {
    const victim = state.roles.find(r => r.id !== item.id && roleType(r.role) === '外来者');
    if (victim) {
      const old = victim.role;
      victim.role = partner;
      const at = roster().find(r => r.id === victim.id);
      addLog('编辑', `联动补牌：${at ? seatName(at) : ''} ${old} → ${partner}`);
      toast(`${seatName(p)} → ${role}，并补上 ${partner}`);
    }
  }
  save();
  renderAll();
}

function openCustomSeatRole(playerId) {
  const p = roster().find(row => row.id === playerId);
  if (!p) return;
  openModal(
    `自定义 ${seatName(p)} 的角色`,
    `<label class="modal-field">角色名<input id="customRole" placeholder="输入一个不在板子里的角色名"></label>
     <div class="modal-hint">保存后会把这个角色加进当前板子，可在「板子一览」里改它的类型和能力。</div>`,
    '<button class="btn" id="mCancel">取消</button><button class="btn primary" id="mSave">保存</button>',
    () => {
      document.getElementById('mCancel').onclick = closeModal;
      document.getElementById('mSave').onclick = () => {
        const name = document.getElementById('customRole').value.trim();
        if (!name) return;
        applySeatRole(playerId, name);
        closeModal();
      };
    }
  );
}

// 给某个座位放/收标记：列出场上每个角色的提示标记
function openTokenEditor(playerId) {
  const p = roster().find(row => row.id === playerId);
  if (!p) return;
  const roles = [...new Set(allRoles())].filter(role => tokensOf(role).length);
  const groups = roles.map(role => {
    const chips = tokensOf(role).map(token => {
      const name = (token.names && token.names[0]) || '标记';
      const id = `${role}::${name}`;
      const on = hasToken(playerId, id);
      return `<button class="tk-chip ${on ? 'on' : ''}" data-token-id="${esc(id)}"
        title="${esc(token.place_when || '')}">${esc(name)}</button>`;
    }).join('');
    return `<div class="tk-group">
      <div class="tk-role">${iconHtml(role, 'roster-icon')}${esc(role)}</div>
      <div class="tk-chips">${chips}</div>
    </div>`;
  }).join('');
  openModal(
    `${seatName(p)} 的标记`,
    `${groups || '<div class="modal-hint">场上角色都没有提示标记</div>'}
     <div class="modal-hint">标记会显示在玩家卡上，并写进对局记录与长图。</div>`,
    '<button class="btn" id="mCancel">关闭</button>',
    () => {
      document.getElementById('mCancel').onclick = closeModal;
      document.querySelectorAll('#modalBody [data-token-id]').forEach(el => el.addEventListener('click', () => {
        toggleToken(playerId, el.dataset.tokenId);
        el.classList.toggle('on');
      }));
    }
  );
}

// 给某个座位加/改自定义标签（说书人备注，不参与结算）
function openTagEditor(playerId, index) {
  const player = roster().find(row => row.id === playerId);
  if (!player) return;
  const tags = state.tags[playerId] || (state.tags[playerId] = []);
  const editing = typeof index === 'number';
  const current = editing ? tags[index] || '' : '';
  openModal(
    `${seatName(player)} 的自定义标签`,
    `<label class="modal-field">标签内容<input id="tagText" value="${esc(current)}" placeholder="例如：已用能力 / 被下毒 / 欠一票 / 聊过他的角色"></label>
     <div class="modal-hint">只是说书人的备注：不参与规则结算，但会写进对局记录与导出长图。</div>`,
    `${editing ? '<button class="btn danger" id="tagDelete">删除</button>' : ''}
     <button class="btn" id="mCancel">取消</button><button class="btn primary" id="tagSave">保存</button>`,
    () => {
      document.getElementById('mCancel').onclick = closeModal;
      document.getElementById('tagSave').onclick = () => {
        const text = document.getElementById('tagText').value.trim();
        if (!text) return;
        if (editing) {
          tags[index] = text;
          addLog('编辑', `${seatName(player)} 修改标签「${text}」`);
        } else {
          tags.push(text);
          addLog('编辑', `${seatName(player)} 加标签「${text}」`);
        }
        save(); closeModal(); renderPlayers(); renderSummary();
      };
      const del = document.getElementById('tagDelete');
      if (del) {
        del.onclick = () => {
          const old = tags[index];
          tags.splice(index, 1);
          if (!tags.length) delete state.tags[playerId];
          addLog('编辑', `${seatName(player)} 删除标签「${old}」`);
          save(); closeModal(); renderPlayers(); renderSummary();
        };
      }
    }
  );
}

// 编辑/新增板子里的角色：改类型与能力，或从板子移除
function openRoleEditor(name, team) {
  const editing = !!name;
  const type = editing ? (roleType(name) || '镇民') : (team || '镇民');
  const ability = editing ? abilityOf(name) : '';
  openModal(
    editing ? `编辑角色 · ${name}` : '添加角色',
    `<label class="modal-field">角色名<input id="edName" value="${esc(name || '')}" ${editing ? 'disabled' : ''} placeholder="新角色名"></label>
     <label class="modal-field">阵营 / 类型<select id="edType">${ROLE_TYPES_ALL.map(
       item => `<option value="${item}"${item === type ? ' selected' : ''}>${item}</option>`
     ).join('')}</select></label>
     <label class="modal-field">角色能力<textarea id="edAbility" placeholder="能力文本会显示在玩家卡和详情页">${esc(ability)}</textarea></label>
     <div class="modal-hint">${
       editing
         ? '改类型/能力后，凡是在场这个角色都会用新文本；改名请用「添加 + 移除」。'
         : '新角色会加入当前板子的角色表，之后发牌就可能抽到。'
     }</div>`,
    `${editing ? '<button class="btn danger" id="mRemove">从板子移除</button>' : ''}
     <button class="btn" id="mCancel">取消</button><button class="btn primary" id="mSave">保存</button>`,
    () => {
      document.getElementById('mCancel').onclick = closeModal;
      document.getElementById('mSave').onclick = () => {
        const target = editing ? name : document.getElementById('edName').value.trim();
        if (!target) { toast('先填个角色名'); return; }
        const nextType = document.getElementById('edType').value;
        const nextAbility = document.getElementById('edAbility').value.trim();
        state.edits[target] = { t: nextType, a: nextAbility };
        if (!editing) {
          const rosterEdits = rosterEditsOf(state.script);
          if (!rosterEdits.added.some(row => row.name === target)) rosterEdits.added.push({ name: target });
        }
        addLog('编辑', editing ? `修改角色《${target}》类型=${nextType}、能力` : `添加角色《${target}》（${nextType}）`);
        toast(editing ? `已更新《${target}》` : `已添加《${target}》`);
        save(); closeModal(); renderAll();
      };
      const removeBtn = document.getElementById('mRemove');
      if (removeBtn) {
        removeBtn.onclick = () => {
          const rosterEdits = rosterEditsOf(state.script);
          if (!rosterEdits.removed.includes(name)) rosterEdits.removed.push(name);
          rosterEdits.added = rosterEdits.added.filter(row => row.name !== name);
          delete state.edits[name];
          addLog('编辑', `从当前板子移除《${name}》`);
          toast(`已从当前板子移除《${name}》`);
          save(); closeModal(); renderAll();
        };
      }
    }
  );
}

document.getElementById('modalClose').addEventListener('click', closeModal);
document.getElementById('modal').addEventListener('click', event => {
  if (event.target.id === 'modal') closeModal();
});
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape') return;
  closeModal();
  document.getElementById('logPage').hidden = true;
});
document.getElementById('addRoleBtn').addEventListener('click', () => openRoleEditor(null));
document.getElementById('padText').addEventListener('input', event => {
  state.pad = event.target.value;
  save();
});
document.getElementById('padChipsToggle').addEventListener('click', () => {
  state.padChips = !state.padChips;
  save();
  renderPad();
  if (state.padChips) document.getElementById('padText').focus();
});
document.getElementById('padSave').addEventListener('click', () => {
  const text = document.getElementById('padText').value.trim();
  if (!text) { toast('先写点什么再保存'); return; }
  if (!state.padSaved.includes(text)) state.padSaved.unshift(text);
  if (state.padSaved.length > 50) state.padSaved.pop();
  save();
  renderPad();
  toast('已保存到本局话术');
});
document.getElementById('padFull').addEventListener('click', () => {
  state.padFull = !state.padFull;
  save();
  renderPad();
  document.getElementById('padText').focus();
});
document.getElementById('padCopy').addEventListener('click', async () => {
  const text = document.getElementById('padText').value.trim();
  if (!text) { toast('先写点什么'); return; }
  try {
    await navigator.clipboard.writeText(text);
    toast('已复制话术');
  } catch (e) {
    toast('复制失败，请手动选择文本');
  }
});
document.getElementById('padClear').addEventListener('click', () => {
  document.getElementById('padText').value = '';
  state.pad = '';
  save();
  document.getElementById('padText').focus();
});
document.getElementById('padToggle').addEventListener('click', () => {
  state.padShown = false;
  save();
  renderPad();
});
document.getElementById('padOpen').addEventListener('click', () => {
  state.padShown = !state.padShown;
  save();
  renderPad();
  if (state.padShown) document.getElementById('padText').focus();
});
document.getElementById('mobileNav').addEventListener('click', event => {
  const btn = event.target.closest('[data-jump]');
  if (!btn) return;
  const target = document.getElementById(btn.dataset.jump);
  if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
});
document.getElementById('logOpen').addEventListener('click', openLogPage);
document.getElementById('logClose').addEventListener('click', () => { document.getElementById('logPage').hidden = true; });
document.getElementById('logExport').addEventListener('click', exportLogImage);
document.getElementById('logCopy').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(logText());
    toast('记录已复制');
  } catch (e) {
    toast('复制失败，请手动选择文本');
  }
});
document.getElementById('logClear').addEventListener('click', () => {
  state.log = [];
  addLog('重置', '清空对局记录');
  save();
  renderLogPage();
  toast('记录已清空');
});
document.getElementById('layoutSwitch').addEventListener('click', event => {
  const btn = event.target.closest('[data-layout]');
  if (!btn) return;
  state.layout = btn.dataset.layout;
  save();
  renderPlayers();
});

/* ---------------------------------------------------------------- 事件 */
function renderAll() { renderMeta(); renderSetup(); renderSteps(); renderBluffs(); renderPad(); renderLobbyCard(); renderPlayers(); renderRoster(); renderJinxBox(); renderSummary(); }

document.getElementById('phase').addEventListener('click', e => {
  const btn = e.target.closest('[data-phase]');
  if (!btn) return;
  state.phase = btn.dataset.phase;
  addLog('夜晚', `切换到「${PHASE_LABEL[state.phase]}」`);
  save(); renderMeta(); renderSteps(); renderSummary();
});
document.getElementById('scriptSearch').addEventListener('input', () => renderSetup());
document.getElementById('script').addEventListener('change', e => {
  const script = e.target.value;
  if (!script) return;
  if (!canPlay(script, state.roles.length)) {
    const target = Object.keys(DATA.distribution).map(Number).sort((a, b) => a - b)
      .find(n => canPlay(script, n));
    if (!target) { toast(`「${scriptLabel(script)}」当前人数不可用`); e.target.value = state.script; return; }
    deal(script, target, `已换板子并调整到 ${target} 人`);
    return;
  }
  deal(script, state.roles.length, `已换到「${scriptLabel(script)}」并重新发牌`);
});
document.getElementById('minus').addEventListener('click', () => {
  const n = state.roles.length - 1;
  if (n < 5) { toast('最少 5 人开局'); return; }
  deal(state.script, n, `已减到 ${n} 人并重新发牌`);
});
document.getElementById('plus').addEventListener('click', () => {
  const n = state.roles.length + 1;
  if (n > 15) { toast('超过 15 人请用「＋旅行者」'); return; }
  deal(state.script, n, `已加到 ${n} 人并重新发牌`);
});
document.getElementById('deal').addEventListener('click', () => deal(state.script, state.roles.length, '已重新发牌'));
document.getElementById('addTraveler').addEventListener('click', addTraveler);
document.getElementById('reset').addEventListener('click', () => {
  state.tokens = {};
  state.dead = [];
  addLog('重置', '清空标记与死亡');
  save(); renderAll(); toast('已清空标记和死亡');
});
document.getElementById('export').addEventListener('click', async () => {
  const text = document.getElementById('log').value;
  try {
    await navigator.clipboard.writeText(text);
    toast('记录已复制到剪贴板');
  } catch (e) {
    const ta = document.getElementById('log');
    ta.select(); document.execCommand('copy'); toast('记录已复制');
  }
});

renderAll();