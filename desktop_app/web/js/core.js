/* ==========================================================================
   core.js — Per-Match Rolling 24H Net Profit Engine & Storage
   ========================================================================== */
(function (global) {
  'use strict';

  var LS_KEY = 'delta_24h_profit_db_v3';
  var MS_24H = 24 * 3600 * 1000;

  var DEFAULT_SETTINGS = {
    cnyPerMillion: 10.0,
    autoSyncEnabled: true,
    autoSyncSec: 60,
    theme: 'dark',
    showExactHaf: false
  };

  function defaultDB() {
    return {
      version: 3,
      updatedAt: Date.now(),
      settings: Object.assign({}, DEFAULT_SETTINGS),
      records: []
    };
  }

  function isExcludedRecord(r) {
    if (!r || typeof r.t !== 'number') return true;
    var mid = String(r.mapId || '');
    if (mid === '3931' || mid === '3932') return true;
    var text = String(r.map || '') + ' ' + String(r.diff || '');
    return text.indexOf('巅峰赛') >= 0;
  }

  function normalizeDB(raw) {
    var base = defaultDB();
    if (!raw || typeof raw !== 'object') return base;
    base.settings = Object.assign({}, DEFAULT_SETTINGS, raw.settings || {});
    if (Array.isArray(raw.records)) {
      base.records = raw.records.filter(function (r) { return !isExcludedRecord(r); });
    }
    base.updatedAt = raw.updatedAt || Date.now();
    return base;
  }

  function uid(prefix) {
    return (prefix || 'm') + '_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6);
  }

  function escHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function clsSign(v) {
    return v > 0 ? 'pos' : v < 0 ? 'neg' : 'flat';
  }

  /* ==================== Formatting ==================== */
  function fmtHaf(haf, signed) {
    var v = Math.round(Number(haf) || 0);
    var str = Math.abs(v).toLocaleString('zh-CN');
    if (v > 0) return (signed ? '+' : '') + str;
    if (v < 0) return '-' + str;
    return '0';
  }

  function fmtWan(haf, signed) {
    var w = (Number(haf) || 0) / 10000;
    var abs = Math.abs(w);
    var str = abs >= 1000
      ? abs.toLocaleString('zh-CN', { maximumFractionDigits: 1 })
      : abs.toLocaleString('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    if (w > 0.0005) return (signed ? '+' : '') + str;
    if (w < -0.0005) return '-' + str;
    return '0.0';
  }

  function fmtProfit(haf, settings, signed) {
    var exact = settings && settings.showExactHaf;
    return exact ? (fmtHaf(haf, signed) + ' 哈夫币') : (fmtWan(haf, signed) + ' 万');
  }

  function fmtCny(haf, settings) {
    var rate = Number((settings || DEFAULT_SETTINGS).cnyPerMillion) || 0;
    var rmb = ((Number(haf) || 0) / 1000000) * rate;
    var sign = rmb > 0.005 ? '+' : rmb < -0.005 ? '-' : '';
    return sign + '¥' + Math.abs(rmb).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function fmtDateTime(ts) {
    var d = new Date(ts);
    var p = function (x) { return (x < 10 ? '0' : '') + x; };
    return (d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  function fmtFullDateTime(ts) {
    var d = new Date(ts);
    var p = function (x) { return (x < 10 ? '0' : '') + x; };
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate())
      + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  function toInputDateTime(ts) {
    var d = new Date(ts || Date.now());
    var p = function (x) { return (x < 10 ? '0' : '') + x; };
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate())
      + 'T' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  function fmtBeijingFull(ts) {
    var d = new Date((ts || Date.now()) + 8 * 3600000);
    var p = function (x) { return (x < 10 ? '0' : '') + x; };
    return d.getUTCFullYear() + '-' + p(d.getUTCMonth() + 1) + '-' + p(d.getUTCDate())
      + ' ' + p(d.getUTCHours()) + ':' + p(d.getUTCMinutes()) + ':' + p(d.getUTCSeconds());
  }

  function fmtBeijingShort(ts) {
    var d = new Date((ts || Date.now()) + 8 * 3600000);
    var p = function (x) { return (x < 10 ? '0' : '') + x; };
    return p(d.getUTCMonth() + 1) + '-' + p(d.getUTCDate()) + ' ' + p(d.getUTCHours()) + ':' + p(d.getUTCMinutes());
  }

  function fmtRemain(ms) {
    if (ms <= 0) return '即将';
    var mins = Math.ceil(ms / 60000);
    if (mins < 60) return mins + ' 分钟';
    var h = Math.floor(mins / 60);
    var m = mins % 60;
    return h + ' 小时' + (m ? (' ' + m + ' 分') : '');
  }

  /* ==================== Core Math: Per-Match Rolling 24H ==================== */
  /**
   * For every match M_i (sorted chronologically by end timestamp t_i),
   * computes exact net profit over the rolling 24h window [t_i - 24h, t_i]:
   *   rolling24hNet   = sum of netProfit for all matches in [t_i - 24h, t_i]
   *   rolling24hCount = number of matches in [t_i - 24h, t_i]
   *   rolling24hCarry = sum of finalPrice in [t_i - 24h, t_i]
   *   rolling24hOk    = count of successful extractions in [t_i - 24h, t_i]
   */
  function annotateRolling24h(records) {
    var sorted = (records || []).filter(function (r) { return !isExcludedRecord(r); }).slice().sort(function (a, b) {
      return (a.t - b.t) || String(a.id).localeCompare(String(b.id));
    });

    var left = 0;
    var winNet = 0;
    var winCarry = 0;
    var winOk = 0;

    return sorted.map(function (r, idx) {
      var net = Number(r.netProfit) || 0;
      var carry = Number(r.finalPrice) || 0;
      winNet += net;
      winCarry += carry;
      if (r.extract) winOk += 1;

      while (left < idx && sorted[left].t < r.t - MS_24H) {
        winNet -= (Number(sorted[left].netProfit) || 0);
        winCarry -= (Number(sorted[left].finalPrice) || 0);
        if (sorted[left].extract) winOk -= 1;
        left++;
      }

      var count = idx - left + 1;
      var best = null, worst = null;
      for (var k = left; k <= idx; k++) {
        var pn = Number(sorted[k].netProfit) || 0;
        if (best === null || pn > best) best = pn;
        if (worst === null || pn < worst) worst = pn;
      }

      return Object.assign({}, r, {
        rolling24hNet: winNet,
        rolling24hCarry: winCarry,
        rolling24hCount: count,
        rolling24hOk: winOk,
        rolling24hFail: count - winOk,
        rolling24hBest: best,
        rolling24hWorst: worst,
        windowStart: r.t - MS_24H
      });
    });
  }

  /**
   * Computes live rolling 24h profit as of current wall clock (nowMs)
   * AND predicts the very next match scheduled to slide out of the 24h window.
   */
  function computeLiveNow24h(annotatedRecords, nowMs) {
    var now = nowMs || Date.now();
    var cutoff = now - MS_24H;
    var inWin = (annotatedRecords || []).filter(function (r) {
      return r.t >= cutoff && r.t <= now + 60000;
    });

    var sumNet = 0;
    var sumCarry = 0;
    inWin.forEach(function (r) {
      sumNet += (Number(r.netProfit) || 0);
      sumCarry += (Number(r.finalPrice) || 0);
    });

    var nextSlide = null;
    if (inWin.length) {
      var oldest = inWin[0];
      nextSlide = {
        record: oldest,
        remainMs: Math.max(0, (oldest.t + MS_24H) - now),
        slideNet: Number(oldest.netProfit) || 0,
        afterNet: sumNet - (Number(oldest.netProfit) || 0)
      };
    }

    return {
      now: now,
      windowStart: cutoff,
      count: inWin.length,
      net: sumNet,
      carry: sumCarry,
      nextSlide: nextSlide
    };
  }

  /**
   * Computes natural-day net profit aligned to Beijing Time (UTC+8) 00:00:00:
   *   - today:     [today 00:00, tomorrow 00:00)  (resets daily at 00:00 Beijing Time)
   *   - yesterday: [yesterday 00:00, today 00:00) (full 24h ending at today's 00:00 Beijing Time)
   */
  function computeMidnightDaily(records, nowMs) {
    var now = nowMs || Date.now();
    var BJ_OFFSET = 8 * 3600000;
    var bj = new Date(now + BJ_OFFSET);
    var todayStart = Date.UTC(bj.getUTCFullYear(), bj.getUTCMonth(), bj.getUTCDate()) - BJ_OFFSET;
    var tomorrowStart = todayStart + MS_24H;
    var yesterdayStart = todayStart - MS_24H;

    var todayNet = 0, todayCarry = 0, todayCount = 0;
    var yestNet = 0, yestCarry = 0, yestCount = 0;

    (records || []).forEach(function (r) {
      if (isExcludedRecord(r)) return;
      var net = Number(r.netProfit) || 0;
      var carry = Number(r.finalPrice) || 0;
      if (r.t >= todayStart && r.t < tomorrowStart) {
        todayNet += net;
        todayCarry += carry;
        todayCount += 1;
      } else if (r.t >= yesterdayStart && r.t < todayStart) {
        yestNet += net;
        yestCarry += carry;
        yestCount += 1;
      }
    });

    return {
      today: {
        dateStr: fmtBeijingFull(todayStart).slice(0, 10),
        start: todayStart,
        end: tomorrowStart,
        remainMs: Math.max(0, tomorrowStart - now),
        count: todayCount,
        net: todayNet,
        carry: todayCarry
      },
      yesterday: {
        dateStr: fmtBeijingFull(yesterdayStart).slice(0, 10),
        start: yesterdayStart,
        end: todayStart,
        count: yestCount,
        net: yestNet,
        carry: yestCarry
      }
    };
  }

  function filterByRange(annotated, rangeKey, nowMs) {
    if (!annotated.length || rangeKey === 'all') return annotated;
    var anchor = Math.max(nowMs || Date.now(), annotated[annotated.length - 1].t);
    var hours = rangeKey === '24h' ? 24 : (rangeKey === '72h' ? 72 : 168);
    var cutoff = anchor - hours * 3600000;
    return annotated.filter(function (r) { return r.t >= cutoff; });
  }

  /* ==================== Persistence Store ==================== */
  var Store = {
    online: false,
    db: defaultDB(),
    _timer: null,

    init: function () {
      var self = this;
      try {
        var cached = localStorage.getItem(LS_KEY);
        if (cached) self.db = normalizeDB(JSON.parse(cached));
      } catch (e) {}

      if (location.protocol === 'file:') {
        self.online = false;
        return Promise.resolve(false);
      }

      return fetch('/api/health', { cache: 'no-store' })
        .then(function (r) { if (!r.ok) throw new Error(); return r.json(); })
        .then(function (h) {
          if (!h || !h.ok) throw new Error();
          self.online = true;
          return fetch('/api/db', { cache: 'no-store' }).then(function (r) { return r.json(); });
        })
        .then(function (res) {
          if (res && res.ok && res.db) {
            var remote = normalizeDB(res.db);
            // Always prefer server disk DB once connected; only push local cache if server has never synced any records
            var localManualOnly = self.db.records.filter(function (r) { return r.source === 'manual'; });
            if (!remote.records.length && localManualOnly.length) {
              self.db.records = localManualOnly;
              self.save(true);
            } else {
              self.db = remote;
              self._mirror();
            }
          }
          return true;
        })
        .catch(function () {
          self.online = false;
          return false;
        });
    },

    _mirror: function () {
      try { localStorage.setItem(LS_KEY, JSON.stringify(this.db)); } catch (e) {}
    },

    reload: function () {
      var self = this;
      if (!self.online) return Promise.resolve(false);
      return fetch('/api/db', { cache: 'no-store' })
        .then(function (r) { return r.json(); })
        .then(function (res) {
          if (res && res.ok && res.db) {
            self.db = normalizeDB(res.db);
            self._mirror();
          }
          return true;
        })
        .catch(function () { return false; });
    },

    save: function (immediate) {
      var self = this;
      self.db.updatedAt = Date.now();
      self._mirror();
      if (!self.online) return;
      var send = function () {
        fetch('/api/db', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ db: self.db })
        }).catch(function () {});
      };
      if (immediate) {
        clearTimeout(self._timer);
        send();
      } else {
        clearTimeout(self._timer);
        self._timer = setTimeout(send, 200);
      }
    }
  };

  global.DeltaCore = {
    MS_24H: MS_24H,
    DEFAULT_SETTINGS: DEFAULT_SETTINGS,
    uid: uid,
    escHtml: escHtml,
    clsSign: clsSign,
    fmtHaf: fmtHaf,
    fmtWan: fmtWan,
    fmtProfit: fmtProfit,
    fmtCny: fmtCny,
    fmtDateTime: fmtDateTime,
    fmtFullDateTime: fmtFullDateTime,
    fmtBeijingFull: fmtBeijingFull,
    fmtBeijingShort: fmtBeijingShort,
    toInputDateTime: toInputDateTime,
    fmtRemain: fmtRemain,
    annotateRolling24h: annotateRolling24h,
    computeLiveNow24h: computeLiveNow24h,
    computeMidnightDaily: computeMidnightDaily,
    filterByRange: filterByRange,
    Store: Store
  };
})(window);
