/* 夜晚顺序 / 玩家端配板：纯函数，不碰 DOM。
 *
 * 单独成文件是为了能用 `node tests/night_logic.test.js` 直接测；
 * 构建时 panel/build.py 会把它内联进单文件面板。
 *
 * 关键规则：
 *  - 自制角色必须按「当前板子自己的 JSON」排序，不能用全局聚合的 extra_roles 序号；
 *  - 某个夜晚不行动的角色（本板 night 数组里没有、百科该章节也没有）不能出现在
 *    该夜晚的行动顺序里，更不能因为「在场」被高亮；
 *  - 玩家端配板只按人数取基础配比，最多跟着哨兵 ±1，不暴露说书人当前的真实配板。
 */
(function (root) {
  'use strict';

  var PHASES = { first: '首个夜晚', other: '其他夜晚' };

  function list(value) {
    return Array.isArray(value) ? value : [];
  }

  function scriptNightPairs(ctx, phase) {
    var def = (ctx && ctx.scriptDef) || {};
    if (!def.night) return null;
    var rows = def.night[phase];
    return Array.isArray(rows) ? rows : [];
  }

  // 角色在这个夜晚的顺序坐标；null = 这个夜晚不行动
  function nightIndex(ctx, name, phase) {
    if (!name || !PHASES[phase]) return null;
    var pairs = scriptNightPairs(ctx, phase);
    if (pairs) {
      for (var i = 0; i < pairs.length; i++) {
        if (pairs[i] && pairs[i][0] === name) return Number(pairs[i][1]);
      }
      // 本板 JSON 里的角色这一夜没序号：这一夜不行动，绝不回退到聚合序号。
      // （后来手动加进板子的角色不在原 roles 里，才允许回退。）
      var def = (ctx && ctx.scriptDef) || {};
      var original = list(def.roles).map(function (row) { return Array.isArray(row) ? row[0] : row; });
      if (!original.length) original = list(ctx.boardNames);
      if (original.indexOf(name) >= 0) return null;
    }
    var label = PHASES[phase];
    var book = list(ctx.nightBook);
    for (var j = 0; j < book.length; j++) {
      if (book[j] && book[j].phase === label && book[j].name === name) {
        return Number(book[j].index);
      }
    }
    var entry = (ctx.catalog || {})[name] || {};
    var number = Number(phase === 'first' ? entry.fn : entry.on) || 0;
    return number > 0 ? (Number(ctx.customOffset) || 10000) + number : null;
  }

  function nightHas(ctx, name, phase) {
    return nightIndex(ctx, name, phase) !== null;
  }

  // 整块板子（含在场旅行者/手动加的角色）这一夜的行动顺序
  function nightRoleNames(ctx, phase) {
    var names = [];
    var seen = new Set();
    list(ctx.boardNames).concat(list(ctx.inPlay)).forEach(function (name) {
      if (name && !seen.has(name)) {
        seen.add(name);
        names.push(name);
      }
    });
    var rows = [];
    names.forEach(function (name, order) {
      var index = nightIndex(ctx, name, phase);
      if (index !== null) rows.push({ name: name, index: index, order: order });
    });
    rows.sort(function (a, b) {
      return a.index - b.index || a.order - b.order;
    });
    return rows.map(function (row) { return row.name; });
  }

  // 说书人行动顺序：固定步骤 + 本夜行动的角色，黎明永远收尾
  function stepsFor(ctx, phase) {
    var label = PHASES[phase];
    if (!label) throw new Error('phase 只能是 first 或 other');
    var fixedPage = ctx.fixedPage;
    var board = new Set(list(ctx.boardNames));
    var inPlay = new Set(list(ctx.inPlay));
    var seen = new Set();
    var rows = [];

    list(ctx.nightBook).forEach(function (entry) {
      if (!entry || entry.phase !== label) return;
      var page = entry.page;
      var wanted = page === fixedPage || board.has(entry.name) || inPlay.has(entry.name)
        || board.has(page) || inPlay.has(page);
      if (!wanted || seen.has(entry.name)) return;
      seen.add(entry.name);
      var step = Object.assign({}, entry);
      step.fixed = page === fixedPage;
      rows.push(step);
    });

    nightRoleNames(ctx, phase).forEach(function (name) {
      if (seen.has(name)) return;
      var entry = (ctx.catalog || {})[name] || {};
      rows.push({
        phase: label,
        index: nightIndex(ctx, name, phase),
        name: name,
        page: name,
        action: entry.a || '（剧本 JSON 没给能力文本）',
        note: entry.custom ? '自制角色 · 顺序取自剧本原表' : '',
        custom: !!entry.custom,
        boardOnly: board.has(name) && !inPlay.has(name),
      });
      seen.add(name);
    });

    rows.forEach(function (step, order) { step.__order = order; });
    rows.sort(function (a, b) {
      return a.index - b.index || a.__order - b.__order;
    });
    rows.forEach(function (step) { delete step.__order; });

    // 场上存在、但本夜不行动的角色：仍然列出角色和座位号，放在行动步骤之后、
    // 黎明之前，并标记 dormant（前端不高亮）。
    var dormant = [];
    var dormantSeen = new Set();
    list(ctx.inPlay).forEach(function (name) {
      if (!name || seen.has(name) || dormantSeen.has(name)) return;
      dormantSeen.add(name);
      var entry = (ctx.catalog || {})[name] || {};
      dormant.push({
        phase: label,
        index: null,
        name: name,
        page: name,
        action: entry.a || '',
        note: '',
        dormant: true,
        boardOnly: false,
      });
    });

    var dawn = rows.filter(function (step) { return step.name === '黎明'; });
    return rows.filter(function (step) { return step.name !== '黎明'; })
      .concat(dormant)
      .concat(dawn);
  }

  // 白天投票：某个号码在当前步骤是否变灰/不可选
  // 发起人步骤：已发起过提名或已死亡；被提名不会影响发起
  // 被提名步骤：本白天已经被提名过；死亡不影响被提名
  function voteSeatUsed(day, step, seat, deadSeats) {
    var nominated = list(day && day.nominated);
    var beenNominated = list(day && day.beenNominated);
    if (step === 1) return nominated.indexOf(seat) >= 0 || list(deadSeats).indexOf(seat) >= 0;
    if (step === 2) return beenNominated.indexOf(seat) >= 0;
    return false;
  }

  // 玩家端配板：当前人数的原始配比。哨兵对玩家端不产生影响。
  function playerBoardDist(distribution, players) {
    var base = distribution && distribution[String(players)];
    if (!Array.isArray(base) || base.length < 4) return null;
    return base.slice();
  }

  // 玩家端传奇角色栏：不向玩家提示哨兵
  function playerBoardLegendary(legendary) {
    return list(legendary).filter(function (name) { return name !== '哨兵'; });
  }

  // 这个角色的玩家是否全部死亡（全部死亡才提示「无需唤醒」）
  function roleDead(players, deadIds) {
    var rows = list(players).filter(Boolean);
    if (!rows.length) return false;
    var dead = new Set(list(deadIds));
    return rows.every(function (player) { return dead.has(player.id); });
  }

  function formatRecordTime(iso) {
    var d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    var pad = function (n) { return String(n).padStart(2, '0'); };
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate())
      + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
  }

  // 导出记录：开始游戏后才会生成；header 用导出时的当前状态
  function buildRecordText(record, header) {
    if (!record || !header) return '';
    var players = list(header.players);
    var lines = [
      '剧本：' + (header.script || ''),
      '人数：' + (header.count != null ? header.count : players.length),
      '开始时间：' + formatRecordTime(record.startedAt),
      '配比：' + list(header.distribution).join(' / '),
      '玩家身份',
    ];
    players.forEach(function (player) {
      lines.push(player.seat + '：' + (player.role || '待分配'));
    });
    lines.push('恶魔伪装：' + (list(header.bluffs).filter(Boolean).join(' ') || '无'));
    if (header.hasLunatic) {
      lines.push('疯子伪装：' + (list(header.lunaticBluffs).filter(Boolean).join(' ') || '无'));
    }
    if (list(record.sections).length) {
      record.sections.forEach(function (section) {
        lines.push('-'.repeat(60));
        lines.push(section.title || '');
        list(section.lines).forEach(function (line) { lines.push(line); });
      });
      return lines.join('\n');
    }
    lines.push('-'.repeat(60));
    lines.push('首个夜晚');
    if (list(record.first).length) lines.push.apply(lines, record.first);
    if (list(record.other).length || record.otherSeen) {
      lines.push('其他夜晚');
      if (list(record.other).length) lines.push.apply(lines, record.other);
    }
    if (list(record.votes).length) {
      lines.push('投票');
      lines.push.apply(lines, record.votes);
    }
    return lines.join('\n');
  }

  var api = {
    scriptNightPairs: scriptNightPairs,
    nightIndex: nightIndex,
    nightHas: nightHas,
    nightRoleNames: nightRoleNames,
    stepsFor: stepsFor,
    playerBoardDist: playerBoardDist,
    playerBoardLegendary: playerBoardLegendary,
    roleDead: roleDead,
    voteSeatUsed: voteSeatUsed,
    formatRecordTime: formatRecordTime,
    buildRecordText: buildRecordText,
  };

  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.BOTC_NIGHT = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
