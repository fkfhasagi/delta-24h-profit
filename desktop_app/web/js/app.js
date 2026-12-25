/* ==========================================================================
   app.js — Clean Controller for Delta Force Per-Match 24H Net Profit Tracker
   ========================================================================== */
(function (global) {
  'use strict';

  var C = global.DeltaCore;

  var state = {
    logged: false,
    loginProvider: 'qq_quick',
    editingId: null,
    qrPollTimer: null,
    syncTimer: null,
    syncCountdown: 0,
    syncing: false,
    syncFailCount: 0,
    annotated: []
  };

  /* ==================== Toast & Alert ==================== */
  var toastTimer = null;
  function toast(msg, isErr) {
    var el = document.getElementById('toast');
    el.textContent = msg;
    el.className = 'toast show' + (isErr ? ' err' : '');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.classList.remove('show'); }, 2600);
  }

  function showAlert(msg, showRelogin) {
    var el = document.getElementById('topAlert');
    if (!msg) { el.classList.add('hidden'); el.innerHTML = ''; return; }
    el.innerHTML = '<span>' + C.escHtml(msg) + '</span>'
      + (showRelogin ? '<button type="button" class="alert-action-btn" id="alertQuickReloginBtn">QQ 快捷重登</button>' : '');
    if (showRelogin) {
      var btn = document.getElementById('alertQuickReloginBtn');
      if (btn) btn.addEventListener('click', function () { openLoginModal('qq_quick'); });
    }
    el.classList.remove('hidden');
  }

  /* ==================== Theme ==================== */
  function applyTheme(theme) {
    var t = theme === 'light' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', t);
    C.Store.db.settings.theme = t;
    document.getElementById('themeToggleBtn').textContent = t === 'light' ? '☾' : '☀';
  }

  /* ==================== Core Render ==================== */
  function renderAll() {
    var db = C.Store.db;
    var s = db.settings;
    var annotated = C.annotateRolling24h(db.records);
    state.annotated = annotated;

    renderHeroAndKPIs(annotated, s);
    renderTable(annotated, s);
  }

  function renderHeroAndKPIs(annotated, s) {
    var unitBtn = document.getElementById('unitToggleBtn');
    unitBtn.textContent = s.showExactHaf ? '显示：精确哈夫币' : '显示：万哈夫币';

    var heroEl = document.getElementById('heroRolling24h');
    var exactEl = document.getElementById('heroExactHaf');
    var cnyEl = document.getElementById('heroCny');
    var cntEl = document.getElementById('heroMatchCount');
    var winSpan = document.getElementById('heroWindowSpan');

    if (!annotated.length) {
      heroEl.innerHTML = '0.0<span class="hero-unit">万</span>';
      heroEl.className = 'hero-number flat';
      exactEl.textContent = '0 哈夫币';
      cnyEl.textContent = '≈ ¥0.00';
      cntEl.textContent = '窗口内 0 局';
      document.getElementById('heroRollingCarry').textContent = '0.0 万';
      winSpan.textContent = '请点击右上角「QQ / 微信扫码登录」自动同步逐局战绩，或先点下方「体验示例数据」';

      document.getElementById('kpiLastNet').textContent = '—';
      document.getElementById('kpiLastNet').className = 'kpi-val flat';
      document.getElementById('kpiLastMeta').textContent = '暂无战局';
      document.getElementById('kpiAvgNet').textContent = '—';
      document.getElementById('kpiAvgNet').className = 'kpi-val flat';
      document.getElementById('kpiTotalCarry').textContent = '前 24H 累计带出 0.0 万';
      updateLiveStrip();
      return;
    }

    var latest = annotated[annotated.length - 1];
    var r24 = latest.rolling24hNet;

    if (s.showExactHaf) {
      heroEl.innerHTML = C.fmtHaf(r24, true) + '<span class="hero-unit">哈夫币</span>';
    } else {
      heroEl.innerHTML = C.fmtWan(r24, true) + '<span class="hero-unit">万</span>';
    }
    heroEl.className = 'hero-number ' + C.clsSign(r24);
    exactEl.textContent = C.fmtHaf(r24, true) + ' 哈夫币';
    cnyEl.textContent = '≈ ' + C.fmtCny(r24, s) + '（' + s.cnyPerMillion + '元/百万）';
    cntEl.textContent = '该 24H 窗口共 ' + latest.rolling24hCount + ' 局';
    document.getElementById('heroRollingCarry').textContent = C.fmtProfit(latest.rolling24hCarry, s, false);
    winSpan.textContent = '统计窗口：' + C.fmtDateTime(latest.windowStart) + ' 至 ' + C.fmtDateTime(latest.t) + '（最新一局结束）';

    // Card 1: Latest Match Net Profit
    var lastEl = document.getElementById('kpiLastNet');
    lastEl.textContent = C.fmtProfit(latest.netProfit, s, true);
    lastEl.className = 'kpi-val ' + C.clsSign(latest.netProfit);
    document.getElementById('kpiLastMeta').textContent =
      latest.map + (latest.diff ? '-' + latest.diff : '') + ' · '
      + (latest.extract ? '撤离成功' : '撤离失败') + ' · 带出 ' + C.fmtWan(latest.finalPrice) + ' 万';

    // Card 2: Avg Net Profit per match in latest 24H window
    var avgHaf = latest.rolling24hCount ? (r24 / latest.rolling24hCount) : 0;
    var avgEl = document.getElementById('kpiAvgNet');
    avgEl.textContent = C.fmtProfit(avgHaf, s, true);
    avgEl.className = 'kpi-val ' + C.clsSign(avgHaf);
    document.getElementById('kpiTotalCarry').textContent = '前 24H 累计带出 ' + C.fmtWan(latest.rolling24hCarry) + ' 万';

    updateLiveStrip();
  }

  function updateLiveStrip() {
    var s = C.Store.db.settings;
    var now = Date.now();
    var live = C.computeLiveNow24h(state.annotated, now);

    document.getElementById('bjClockText').textContent = '北京时间 ' + C.fmtBeijingFull(now);
    document.getElementById('bjWindowText').textContent =
      '滚动窗口：' + C.fmtBeijingShort(live.windowStart) + ' 至 ' + C.fmtBeijingShort(now);

    var liveEl = document.getElementById('liveNow24h');
    liveEl.textContent = C.fmtProfit(live.net, s, true);
    liveEl.className = 'bj-net ' + C.clsSign(live.net);

    document.getElementById('liveNowSub').textContent =
      C.fmtHaf(live.net, true) + ' 哈夫币 · ≈ ' + C.fmtCny(live.net, s) + ' · ' + live.count + ' 局';

    document.getElementById('liveNowCarry').textContent = C.fmtProfit(live.carry, s, false);

    var foreEl = document.getElementById('slideForecastText');
    if (live.nextSlide) {
      var ns = live.nextSlide;
      foreEl.innerHTML = '约 <b>' + C.fmtRemain(ns.remainMs) + '</b> 后滑出一局（<span class="' + C.clsSign(ns.slideNet) + '">'
        + C.fmtWan(ns.slideNet, true) + '万</span>），滑出后净收益预计 <b class="' + C.clsSign(ns.afterNet) + '">'
        + C.fmtProfit(ns.afterNet, s, true) + '</b>';
    } else {
      foreEl.textContent = '当前 24 小时内暂无对局';
    }

    // Natural-day net profit aligned to Beijing Time 00:00 (Today 00:00~now & Yesterday 00:00~today 00:00)
    var md = C.computeMidnightDaily(state.annotated, now);
    document.getElementById('todayDateText').textContent = md.today.dateStr;
    document.getElementById('todayResetText').textContent = '距次日 00:00 重置 ' + C.fmtRemain(md.today.remainMs);
    var tNetEl = document.getElementById('todayMidnightNet');
    tNetEl.textContent = C.fmtProfit(md.today.net, s, true);
    tNetEl.className = 'mn-net ' + C.clsSign(md.today.net);
    document.getElementById('todayMidnightSub').textContent =
      C.fmtHaf(md.today.net, true) + ' 哈夫币 · ≈ ' + C.fmtCny(md.today.net, s) + ' · ' + md.today.count + ' 局';
    document.getElementById('todayMidnightCarry').textContent = C.fmtProfit(md.today.carry, s, false);

    document.getElementById('yestDateText').textContent = md.yesterday.dateStr;
    document.getElementById('yestWindowText').textContent =
      C.fmtBeijingShort(md.yesterday.start) + ' 至 ' + C.fmtBeijingShort(md.yesterday.end);
    var yNetEl = document.getElementById('yestMidnightNet');
    yNetEl.textContent = C.fmtProfit(md.yesterday.net, s, true);
    yNetEl.className = 'mn-net ' + C.clsSign(md.yesterday.net);
    document.getElementById('yestMidnightSub').textContent =
      C.fmtHaf(md.yesterday.net, true) + ' 哈夫币 · ≈ ' + C.fmtCny(md.yesterday.net, s) + ' · ' + md.yesterday.count + ' 局';
    document.getElementById('yestMidnightCarry').textContent = C.fmtProfit(md.yesterday.carry, s, false);
  }

  function renderTable(annotated, s) {
    var fMapEl = document.getElementById('filterMap');
    var existingMaps = {};
    for (var i = 0; i < fMapEl.options.length; i++) existingMaps[fMapEl.options[i].value] = true;
    annotated.forEach(function (r) {
      if (r.map && !existingMaps[r.map]) {
        var opt = document.createElement('option');
        opt.value = r.map;
        opt.textContent = r.map;
        fMapEl.appendChild(opt);
        existingMaps[r.map] = true;
      }
    });
    var fMap = fMapEl.value;
    var fSt = document.getElementById('filterStatus').value;

    var rows = annotated.filter(function (r) {
      if (fMap && r.map !== fMap) return false;
      if (fSt === '1' && !r.extract) return false;
      if (fSt === '0' && r.extract) return false;
      return true;
    }).slice().reverse(); // Newest match on top!

    document.getElementById('tableSummaryText').textContent =
      '显示 ' + rows.length + ' 局（总存档 ' + annotated.length + ' 局 · 已自动排除纵横巅峰赛）· 高亮列为「打完该局瞬间的前 24H 净收益」';

    var body = document.getElementById('recordsBody');
    if (!rows.length) {
      body.innerHTML = '<tr><td colspan="9" class="empty-row">暂无战局记录。点击右上角「QQ / 微信扫码登录」自动同步，或点「体验示例数据」预览。</td></tr>';
      return;
    }

    // Group stats per calendar day (Beijing date) for crisp day-divider headers
    var dayKeyOf = function (ts) { return C.fmtBeijingFull(ts).slice(0, 10); };
    var todayKey = dayKeyOf(Date.now());
    var yestKey = dayKeyOf(Date.now() - 86400000);
    var dayStats = {};
    rows.forEach(function (r) {
      var dk = dayKeyOf(r.t);
      if (!dayStats[dk]) dayStats[dk] = { count: 0, net: 0, carry: 0 };
      dayStats[dk].count += 1;
      dayStats[dk].net += (Number(r.netProfit) || 0);
      dayStats[dk].carry += (Number(r.finalPrice) || 0);
    });

    var dayColorMap = {};
    var dayColorIdx = 0;
    var lastDayKey = '';
    var htmlParts = [];

    rows.forEach(function (r, idx) {
      var fullStr = C.fmtBeijingFull(r.t);
      var dk = fullStr.slice(0, 10);
      var hm = fullStr.slice(11, 16);

      if (!(dk in dayColorMap)) {
        dayColorMap[dk] = 'day-c' + (dayColorIdx % 4);
        dayColorIdx++;
      }
      var cCls = dayColorMap[dk];

      if (dk !== lastDayKey) {
        lastDayKey = dk;
        var ds = dayStats[dk];
        var rel = dk === todayKey ? '（今天）' : (dk === yestKey ? '（昨天）' : '');
        htmlParts.push(
          '<tr class="day-sep-row ' + cCls + '"><td colspan="9"><div class="day-sep-inner">'
          + '<span class="day-dot"></span>'
          + '<span class="day-sep-date">' + dk + '</span>'
          + (rel ? '<span class="day-sep-rel">' + rel + '</span>' : '')
          + '<span class="day-sep-meta">当日 ' + ds.count + ' 局 · 当日净收益 <b class="' + C.clsSign(ds.net) + '">' + C.fmtProfit(ds.net, s, true) + '</b> · 带出 ' + C.fmtWan(ds.carry) + '万</span>'
          + '</div></td></tr>'
        );
      }

      var srcTag = r.source === 'manual' ? '手动' : (r.manualEdited ? '已改' : '官方');
      var diffStr = r.diff ? (' · ' + C.escHtml(r.diff)) : '';
      htmlParts.push(
        '<tr class="' + cCls + '">'
        + '<td class="mono col-idx">' + (idx + 1) + '</td>'
        + '<td class="mono"><span class="date-pill">' + dk + '</span><span class="time-part">' + hm + '</span></td>'
        + '<td><b>' + C.escHtml(r.map) + '</b><span class="flat">' + diffStr + '</span></td>'
        + '<td><span class="tag ' + (r.extract ? 'tag-ok' : 'tag-fail') + '">' + (r.extract ? '撤离成功' : C.escHtml(r.reasonText || '撤离失败')) + '</span></td>'
        + '<td class="num">' + C.fmtWan(r.finalPrice) + ' 万</td>'
        + '<td class="num ' + C.clsSign(r.netProfit) + '"><b>' + C.fmtProfit(r.netProfit, s, true) + '</b></td>'
        + '<td class="num col-highlight">'
        + '<span class="rolling-main ' + C.clsSign(r.rolling24hNet) + '">' + C.fmtProfit(r.rolling24hNet, s, true) + '</span>'
        + '<span class="rolling-cnt">' + r.rolling24hCount + '局 · 带出 ' + C.fmtWan(r.rolling24hCarry) + '万</span>'
        + '</td>'
        + '<td><span class="src-badge">' + srcTag + '</span>' + C.escHtml(r.note || '') + '</td>'
        + '<td><div class="op-group">'
        + '<button type="button" class="op-btn" data-edit="' + r.id + '">改</button>'
        + '<button type="button" class="op-btn del" data-del="' + r.id + '">删</button>'
        + '</div></td></tr>'
      );
    });

    body.innerHTML = htmlParts.join('');
  }

  /* ==================== Account Auth & Auto Sync ==================== */
  function stopQrPoll() {
    if (state.qrPollTimer) { clearInterval(state.qrPollTimer); state.qrPollTimer = null; }
  }

  function stopAutoSync() {
    if (state.syncTimer) { clearInterval(state.syncTimer); state.syncTimer = null; }
  }

  function updateDiagnostics(lines) {
    if (Array.isArray(lines) && lines.length) {
      document.getElementById('diagPre').textContent = lines.join('\n');
    }
  }

  function refreshAccountStatus() {
    if (!C.Store.online) {
      document.getElementById('serverStatusText').textContent = '离线直开模式（双击 .bat 启动服务可扫码自动同步）';
      return Promise.resolve(false);
    }
    if (window.pywebview && window.pywebview.api) {
      document.getElementById('serverStatusText').textContent = '独立桌面版 · 登录态自动保存（关闭窗口自动驻留托盘）';
    } else {
      document.getElementById('serverStatusText').textContent = '本地服务已连接 · 登录态与数据自动保存（下次免扫码）';
    }
    return fetch('/api/account/status', { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        updateDiagnostics(d.diagnostics);
        state.logged = !!d.logged;
        document.getElementById('loggedOutBar').classList.toggle('hidden', state.logged);
        document.getElementById('loggedInBar').classList.toggle('hidden', !state.logged);
        if (state.logged) {
          var label = d.characName || d.nickname || d.openidMask || '已连接';
          var plat = d.acctype === 'wx' ? '微信' : 'QQ';
          document.getElementById('accNameText').textContent = plat + ' · ' + label;
          startAutoSyncLoop();
        } else {
          stopAutoSync();
        }
        return state.logged;
      })
      .catch(function () { return false; });
  }

  function openLoginModal(provider) {
    if (!C.Store.online) {
      toast('离线直开模式无法登录，请双击运行「启动三角洲24H净收益终端.bat」', true);
      return;
    }
    state.loginProvider = provider || 'qq_quick';
    document.querySelectorAll('.ltab').forEach(function (b) {
      b.classList.toggle('active', b.getAttribute('data-provider') === state.loginProvider);
    });
    document.getElementById('loginMask').classList.remove('hidden');
    switchLoginView();
  }

  function switchLoginView() {
    stopQrPoll();
    var isQuick = state.loginProvider === 'qq_quick';
    document.getElementById('quickLoginBox').classList.toggle('hidden', !isQuick);
    document.getElementById('refreshQuickBtn').classList.toggle('hidden', !isQuick);
    document.getElementById('qrBox').classList.toggle('hidden', isQuick);
    document.getElementById('refreshQrBtn').classList.toggle('hidden', isQuick);
    if (isQuick) {
      loadQuickAccounts();
    } else {
      loadQrCode();
    }
  }

  function loadQuickAccounts() {
    var box = document.getElementById('quickLoginBox');
    box.innerHTML = '<div class="quick-loading">正在检测本机已登录的电脑 QQ…</div>';
    setQrStatus('正在读取本机电脑 QQ 客户端状态…', '');

    fetch('/api/auth/qq/quick/accounts?t=' + Date.now(), { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d.ok || !d.available || !Array.isArray(d.accounts) || !d.accounts.length) {
          box.innerHTML = '<div class="quick-empty">'
            + C.escHtml((d && d.msg) || '未检测到运行中的电脑版 QQ。请先在本机登录 QQ，再点下方「重新检测」，或切换到上方「QQ 扫码 / 微信扫码」。')
            + '</div>';
          setQrStatus('未检测到本机 QQ，可先启动电脑 QQ 或改用扫码', '');
          return;
        }
        box.innerHTML = '';
        d.accounts.forEach(function (acc) {
          var btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'quick-acc-btn';
          var initial = (acc.nickname || 'Q').slice(0, 1).toUpperCase();
          btn.innerHTML =
            '<img class="quick-avatar" src="' + C.escHtml(acc.avatar || '') + '" alt="" referrerpolicy="no-referrer" onerror="this.outerHTML=\'<div class=quick-avatar>' + C.escHtml(initial) + '</div>\'">'
            + '<div class="quick-meta">'
            + '<div class="quick-nick">' + C.escHtml(acc.nickname || '电脑 QQ') + '</div>'
            + '<div class="quick-uin mono">QQ ' + C.escHtml(acc.uinMask || '') + '</div>'
            + '</div>'
            + '<span class="quick-go">一键登录</span>';
          btn.addEventListener('click', function () {
            doQuickLogin(acc.uin, acc.nickname, btn);
          });
          box.appendChild(btn);
        });
        setQrStatus('点击下方本机 QQ 账号即可免扫码一键登录', 'ok');
      })
      .catch(function (e) {
        box.innerHTML = '<div class="quick-empty">检测本机 QQ 异常：' + C.escHtml(e.message || String(e)) + '</div>';
        setQrStatus('检测失败，请重试或改用扫码登录', 'err');
      });
  }

  function doQuickLogin(uin, nickname, btn) {
    var allBtns = document.querySelectorAll('.quick-acc-btn');
    allBtns.forEach(function (b) { b.disabled = true; });
    if (btn) {
      var tag = btn.querySelector('.quick-go');
      if (tag) tag.textContent = '登录中…';
    }
    setQrStatus('正在授权 ' + (nickname || 'QQ') + ' 登录 WeGame 通道…', '');

    fetch('/api/auth/qq/quick/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ uin: uin })
    })
      .then(function (r) { return r.json().then(function (j) { return { status: r.status, body: j }; }); })
      .then(function (res) {
        if (!res.body || !res.body.ok) {
          throw new Error((res.body && res.body.msg) || '快捷登录失败');
        }
        setQrStatus('QQ 快捷登录成功，正在同步逐局战绩…', 'ok');
        showAlert('');
        return refreshAccountStatus().then(function () {
          closeLoginModal();
          toast('QQ 快捷登录成功，正在拉取你的逐局战绩！');
          syncRecordsNow(false);
        });
      })
      .catch(function (e) {
        setQrStatus('快捷登录失败：' + (e.message || String(e)), 'err');
        refreshAccountStatus();
        allBtns.forEach(function (b) {
          b.disabled = false;
          var t = b.querySelector('.quick-go');
          if (t) t.textContent = '一键登录';
        });
      });
  }

  function closeLoginModal() {
    stopQrPoll();
    document.getElementById('loginMask').classList.add('hidden');
  }

  function setQrStatus(text, kind) {
    var el = document.getElementById('qrStatusText');
    el.textContent = text;
    el.className = 'qr-status' + (kind ? (' ' + kind) : '');
  }

  function loadQrCode() {
    stopQrPoll();
    var p = state.loginProvider;
    var box = document.getElementById('qrBox');
    box.innerHTML = '<span class="qr-loading">正在获取二维码…</span>';
    setQrStatus(p === 'wx' ? '正在申请微信登录二维码…' : '正在申请 QQ 登录二维码…', '');

    fetch('/api/auth/' + p + '/qrcode?t=' + Date.now())
      .then(function (r) {
        if (!r.ok) return r.json().then(function (j) { throw new Error(j.msg || '获取失败'); });
        return r.blob();
      })
      .then(function (blob) {
        var url = URL.createObjectURL(blob);
        box.innerHTML = '<img src="' + url + '" alt="登录二维码">';
        setQrStatus(p === 'wx' ? '请用手机微信扫描二维码' : '请用手机 QQ 扫描二维码', '');
        state.qrPollTimer = setInterval(pollQrStatus, 1800);
      })
      .catch(function (e) {
        box.innerHTML = '<span class="qr-loading" style="color:#dc2626">' + C.escHtml(e.message) + '</span>';
        setQrStatus('二维码获取失败，请点击刷新重试', 'err');
      });
  }

  function pollQrStatus() {
    var p = state.loginProvider;
    fetch('/api/auth/' + p + '/poll', { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d.state === 'waiting') {
          setQrStatus(d.msg || '等待扫码…', '');
        } else if (d.state === 'scanned') {
          setQrStatus(d.msg || '已扫码，请在手机点击确认登录', '');
        } else if (d.state === 'confirmed') {
          stopQrPoll();
          setQrStatus('登录成功，正在同步逐局战绩…', 'ok');
          refreshAccountStatus().then(function () {
            closeLoginModal();
            toast('登录成功，正在拉取你的逐局战绩！');
            syncRecordsNow(false);
          });
        } else if (d.state === 'expired' || d.state === 'refused' || d.state === 'error') {
          stopQrPoll();
          setQrStatus(d.msg || '登录中断，请点击刷新二维码重试', 'err');
          refreshAccountStatus();
        }
      })
      .catch(function () {});
  }

  function syncRecordsNow(silent) {
    if (!C.Store.online || !state.logged || state.syncing) return Promise.resolve();
    state.syncing = true;
    var btn = document.getElementById('syncNowBtn');
    btn.textContent = '同步中…';
    btn.disabled = true;

    return fetch('/api/sync/records', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ maxPages: 10, coverHours: 72 })
    })
      .then(function (r) {
        return r.json().then(function (j) { return { status: r.status, body: j }; });
      })
      .then(function (pack) {
        var res = pack.body || {};
        updateDiagnostics(res.diagnostics);
        if (pack.status === 401 || res.authExpired) {
          var err = new Error(res.msg || 'WeGame 登录态已过期，请点击「QQ 快捷登录」或扫码重新登录');
          err.authExpired = true;
          throw err;
        }
        if (!res.ok) throw new Error(res.msg || '同步失败');
        state.syncFailCount = 0;
        showAlert('');
        if (Array.isArray(res.records)) {
          C.Store.db.records = res.records;
          C.Store._mirror();
          renderAll();
        }
        if (!silent || res.added > 0) {
          toast('同步完成：拉取 ' + res.fetchedCount + ' 局' + (res.added > 0 ? ('，新增 ' + res.added + ' 局') : '（已是最新）'));
        }
        resetSyncCountdown();
      })
      .catch(function (e) {
        state.syncFailCount++;
        var msg = e.message || String(e);
        if (e.authExpired) {
          showAlert('登录状态已过期：' + msg, true);
          if (!silent) toast('登录已过期，请点击「QQ 快捷重登」一键恢复', true);
        } else if (!silent || state.syncFailCount >= 2) {
          showAlert('同步提示：' + msg + '（网络恢复后将自动重试）', false);
          if (!silent) toast('同步失败：' + msg, true);
        }
      })
      .then(function () {
        state.syncing = false;
        btn.textContent = '立即同步战绩';
        btn.disabled = false;
      });
  }

  function resetSyncCountdown() {
    state.syncCountdown = Math.max(20, Number(C.Store.db.settings.autoSyncSec) || 60);
  }

  function startAutoSyncLoop() {
    stopAutoSync();
    resetSyncCountdown();
    state.syncTimer = setInterval(function () {
      var s = C.Store.db.settings;
      var cdEl = document.getElementById('syncCdText');
      if (!state.logged || !s.autoSyncEnabled) {
        cdEl.textContent = '自动同步已关';
        return;
      }
      state.syncCountdown--;
      if (state.syncCountdown <= 0) {
        cdEl.textContent = '同步中…';
        syncRecordsNow(true);
      } else {
        cdEl.textContent = state.syncCountdown + 's 后自动刷新';
      }
    }, 1000);
  }

  /* ==================== Manual Add / Edit Modal ==================== */
  function openMatchModal(rec) {
    state.editingId = rec ? rec.id : null;
    document.getElementById('matchModalTitle').textContent = rec ? '编辑战局记录' : '手动补录战局';
    document.getElementById('mTime').value = C.toInputDateTime(rec ? rec.t : Date.now());
    document.getElementById('mExtract').value = rec ? (rec.extract ? '1' : '0') : '1';
    document.getElementById('mMap').value = (rec && rec.map) || '零号大坝';
    document.getElementById('mDiff').value = (rec && rec.diff) || '机密';
    document.getElementById('mNetWan').value = rec ? (Math.round((rec.netProfit / 10000) * 100) / 100) : '';
    document.getElementById('mCarryWan').value = rec ? (Math.round((rec.finalPrice / 10000) * 100) / 100) : '';
    document.getElementById('mNote').value = (rec && rec.note) || '';
    document.getElementById('matchMask').classList.remove('hidden');
    setTimeout(function () { document.getElementById('mNetWan').focus(); }, 40);
  }

  function closeMatchModal() {
    document.getElementById('matchMask').classList.add('hidden');
    state.editingId = null;
  }

  function submitMatchForm(e) {
    e.preventDefault();
    var tVal = document.getElementById('mTime').value;
    var t = tVal ? new Date(tVal).getTime() : Date.now();
    if (isNaN(t)) t = Date.now();
    var netWan = parseFloat(document.getElementById('mNetWan').value);
    if (isNaN(netWan)) { toast('请输入本局净收益（亏损请填负数）', true); return; }
    var carryWan = parseFloat(document.getElementById('mCarryWan').value) || 0;
    var extract = document.getElementById('mExtract').value === '1';

    var payload = {
      id: state.editingId || C.uid('manual'),
      source: state.editingId ? undefined : 'manual',
      t: t,
      map: document.getElementById('mMap').value,
      diff: document.getElementById('mDiff').value,
      extract: extract,
      reasonText: extract ? '撤离成功' : '撤离失败',
      finalPrice: Math.round(Math.max(0, carryWan) * 10000),
      netProfit: Math.round(netWan * 10000),
      note: document.getElementById('mNote').value.trim()
    };

    var recs = C.Store.db.records;
    if (state.editingId) {
      var idx = recs.findIndex(function (r) { return r.id === state.editingId; });
      if (idx >= 0) {
        payload.source = recs[idx].source || 'manual';
        payload.manualEdited = true;
        recs[idx] = Object.assign({}, recs[idx], payload);
      }
      toast('已更新该局记录');
    } else {
      recs.push(payload);
      toast('已补录战局并重算前 24H 净收益');
    }

    C.Store.save();
    closeMatchModal();
    renderAll();
  }

  /* ==================== Demo / Export / Import ==================== */
  function loadDemoData() {
    if (C.Store.db.records.length && !confirm('将追加 14 局示例对局记录（横跨近 30 小时，便于观察前 24H 窗口滑动变化），是否继续？')) {
      return;
    }
    var now = Date.now();
    var samples = [
      { hrsAgo: 28.5, map: '零号大坝', diff: '机密', ok: true, carry: 78, net: 64, note: '24H 窗口外（对比用）' },
      { hrsAgo: 23.2, map: '长弓溪谷', diff: '机密', ok: true, carry: 92, net: 75, note: '约 48 分钟后即将滑出 24H' },
      { hrsAgo: 20.5, map: '航天基地', diff: '绝密', ok: false, carry: 12, net: -58, note: '被架点阵亡' },
      { hrsAgo: 18.0, map: '巴克什', diff: '机密', ok: true, carry: 124, net: 102, note: '清了一队满改' },
      { hrsAgo: 15.6, map: '零号大坝', diff: '常规', ok: true, carry: 46, net: 42, note: '轻装稳撤' },
      { hrsAgo: 13.2, map: '航天基地', diff: '绝密', ok: true, carry: 245, net: 215, note: '出高价值大红撤离' },
      { hrsAgo: 11.4, map: '航天基地', diff: '绝密', ok: false, carry: 18, net: -54, note: '总裁室混战阵亡' },
      { hrsAgo: 8.8, map: '巴克什', diff: '绝密', ok: true, carry: 162, net: 134, note: '巴别塔肥撤' },
      { hrsAgo: 6.5, map: '潮汐监狱', diff: '绝密', ok: false, carry: 25, net: -82, note: '高压图失误' },
      { hrsAgo: 4.7, map: '零号大坝', diff: '机密', ok: true, carry: 84, net: 71, note: '行政楼连开保险' },
      { hrsAgo: 3.1, map: '长弓溪谷', diff: '机密', ok: true, carry: 68, net: 55, note: '酒店搜刮' },
      { hrsAgo: 1.9, map: '航天基地', diff: '绝密', ok: true, carry: 196, net: 168, note: '拉闸稳健带出' },
      { hrsAgo: 0.9, map: '巴克什', diff: '机密', ok: false, carry: 10, net: -32, note: '撤离点遭遇伏击' },
      { hrsAgo: 0.2, map: '航天基地', diff: '绝密', ok: true, carry: 154, net: 129, note: '最新一局' }
    ];
    samples.forEach(function (s) {
      C.Store.db.records.push({
        id: C.uid('demo'),
        source: 'manual',
        t: now - Math.round(s.hrsAgo * 3600000),
        map: s.map,
        diff: s.diff,
        extract: s.ok,
        reasonText: s.ok ? '撤离成功' : '撤离失败',
        finalPrice: Math.round(s.carry * 10000),
        netProfit: Math.round(s.net * 10000),
        note: s.note
      });
    });
    C.Store.save();
    renderAll();
    toast('已载入 14 局示例数据，可直观查看每局前 24H 净收益变化');
  }

  function downloadFile(filename, text, mime) {
    if (window.pywebview && window.pywebview.api && window.pywebview.api.save_text_file) {
      window.pywebview.api.save_text_file(filename, text).then(function (res) {
        if (res && res.saved) toast('已保存到：' + res.path);
        else if (res && res.error) toast('保存失败：' + res.error, true);
      }).catch(function () {
        toast('保存文件失败', true);
      });
      return;
    }
    var blob = new Blob([text], { type: mime });
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 300);
  }

  function exportCsv() {
    if (!state.annotated.length) { toast('暂无数据可导出', true); return; }
    var rows = [['结算时间', '地图', '难度', '结果', '带出价值(哈夫币)', '本局净收益(哈夫币)', '截至本局前24H净收益(哈夫币)', '前24H局数', '备注']];
    state.annotated.forEach(function (r) {
      rows.push([
        C.fmtFullDateTime(r.t), r.map, r.diff || '', r.extract ? '撤离成功' : '撤离失败',
        r.finalPrice, r.netProfit, r.rolling24hNet, r.rolling24hCount,
        (r.note || '').replace(/[,\r\n]/g, ' ')
      ]);
    });
    var csv = '\uFEFF' + rows.map(function (x) { return x.join(','); }).join('\r\n');
    downloadFile('三角洲24H净收益明细-' + Date.now() + '.csv', csv, 'text/csv;charset=utf-8');
    toast('已导出 CSV 文件');
  }

  function exportJson() {
    var payload = { version: 3, exportedAt: Date.now(), settings: C.Store.db.settings, records: C.Store.db.records };
    downloadFile('三角洲24H净收益备份-' + Date.now() + '.json', JSON.stringify(payload, null, 2), 'application/json');
    toast('已导出 JSON 备份');
  }

  function importJson(file) {
    var reader = new FileReader();
    reader.onload = function () {
      try {
        var parsed = JSON.parse(reader.result);
        var list = parsed.records || parsed;
        if (!Array.isArray(list)) throw new Error('JSON 格式不正确');
        var exist = {};
        C.Store.db.records.forEach(function (r) { exist[r.id] = true; });
        var added = 0;
        list.forEach(function (raw) {
          if (!raw || typeof raw.t !== 'number') return;
          var id = raw.id || C.uid('imp');
          if (exist[id]) return;
          var net = raw.netProfit != null ? Number(raw.netProfit) : Math.round((Number(raw.loot) || 0) * 10000);
          var fp = raw.finalPrice != null ? Number(raw.finalPrice) : Math.round((Number(raw.loot) || 0) * 10000);
          C.Store.db.records.push({
            id: id,
            source: raw.source || 'manual',
            t: raw.t,
            map: raw.map || '其他',
            diff: raw.diff || '',
            extract: raw.extract !== false,
            reasonText: raw.reasonText || (raw.extract !== false ? '撤离成功' : '撤离失败'),
            finalPrice: fp,
            netProfit: net,
            note: raw.note || ''
          });
          exist[id] = true;
          added++;
        });
        C.Store.save(true);
        renderAll();
        toast('导入成功，新增 ' + added + ' 局');
      } catch (e) {
        toast('导入失败：' + e.message, true);
      }
    };
    reader.readAsText(file, 'utf-8');
  }

  /* ==================== Settings Modal ==================== */
  function openSettingsModal() {
    var s = C.Store.db.settings;
    document.getElementById('setCny').value = s.cnyPerMillion;
    document.getElementById('setSyncSec').value = s.autoSyncSec;
    document.getElementById('setAutoSync').checked = !!s.autoSyncEnabled;
    document.getElementById('setShowExact').checked = !!s.showExactHaf;
    refreshDesktopInfo();
    document.getElementById('settingsMask').classList.remove('hidden');
  }

  function closeSettingsModal() {
    document.getElementById('settingsMask').classList.add('hidden');
  }

  function saveSettings() {
    var s = C.Store.db.settings;
    s.cnyPerMillion = Math.max(0, parseFloat(document.getElementById('setCny').value) || 0);
    s.autoSyncSec = Math.max(20, Math.min(600, parseInt(document.getElementById('setSyncSec').value || '60', 10)));
    s.autoSyncEnabled = document.getElementById('setAutoSync').checked;
    s.showExactHaf = document.getElementById('setShowExact').checked;
    C.Store.save(true);
    resetSyncCountdown();
    closeSettingsModal();
    renderAll();
    toast('设置已保存');
  }

  /* ==================== Event Wiring ==================== */
  function bindEvents() {
    document.getElementById('openQQQuickBtn').addEventListener('click', function () { openLoginModal('qq_quick'); });
    document.getElementById('openQQLoginBtn').addEventListener('click', function () { openLoginModal('qq'); });
    document.getElementById('openWxLoginBtn').addEventListener('click', function () { openLoginModal('wx'); });
    document.getElementById('closeLoginBtn').addEventListener('click', closeLoginModal);
    document.getElementById('loginMask').addEventListener('click', function (e) {
      if (e.target.id === 'loginMask') closeLoginModal();
    });
    document.querySelectorAll('.ltab').forEach(function (btn) {
      btn.addEventListener('click', function () {
        state.loginProvider = btn.getAttribute('data-provider');
        document.querySelectorAll('.ltab').forEach(function (b) { b.classList.toggle('active', b === btn); });
        switchLoginView();
      });
    });
    document.getElementById('refreshQuickBtn').addEventListener('click', loadQuickAccounts);
    document.getElementById('refreshQrBtn').addEventListener('click', loadQrCode);

    document.getElementById('syncNowBtn').addEventListener('click', function () { syncRecordsNow(false); });
    document.getElementById('logoutBtn').addEventListener('click', function () {
      if (!confirm('确定退出当前账号？已同步的本地战绩记录会保留。')) return;
      fetch('/api/auth/logout', { method: 'POST' }).then(function () {
        state.logged = false;
        stopAutoSync();
        refreshAccountStatus();
        toast('已退出账号');
      });
    });

    document.getElementById('unitToggleBtn').addEventListener('click', function () {
      C.Store.db.settings.showExactHaf = !C.Store.db.settings.showExactHaf;
      C.Store.save();
      renderAll();
    });

    document.getElementById('themeToggleBtn').addEventListener('click', function () {
      var next = C.Store.db.settings.theme === 'light' ? 'dark' : 'light';
      applyTheme(next);
      C.Store.save();
    });

    ['filterMap', 'filterStatus'].forEach(function (id) {
      document.getElementById(id).addEventListener('change', function () {
        renderTable(state.annotated, C.Store.db.settings);
      });
    });

    document.getElementById('recordsBody').addEventListener('click', function (e) {
      var edit = e.target.closest('[data-edit]');
      var del = e.target.closest('[data-del]');
      if (edit) {
        var rec = C.Store.db.records.find(function (r) { return r.id === edit.getAttribute('data-edit'); });
        if (rec) openMatchModal(rec);
      } else if (del) {
        if (!confirm('确定删除这条战局记录？')) return;
        var id = del.getAttribute('data-del');
        C.Store.db.records = C.Store.db.records.filter(function (r) { return r.id !== id; });
        C.Store.save();
        renderAll();
        toast('已删除记录');
      }
    });

    document.getElementById('openAddMatchBtn').addEventListener('click', function () { openMatchModal(null); });
    document.getElementById('closeMatchBtn').addEventListener('click', closeMatchModal);
    document.getElementById('cancelMatchBtn').addEventListener('click', closeMatchModal);
    document.getElementById('matchMask').addEventListener('click', function (e) {
      if (e.target.id === 'matchMask') closeMatchModal();
    });
    document.getElementById('matchForm').addEventListener('submit', submitMatchForm);

    document.getElementById('openSettingsBtn').addEventListener('click', openSettingsModal);
    document.getElementById('closeSettingsBtn').addEventListener('click', closeSettingsModal);
    document.getElementById('cancelSettingsBtn').addEventListener('click', closeSettingsModal);
    document.getElementById('settingsMask').addEventListener('click', function (e) {
      if (e.target.id === 'settingsMask') closeSettingsModal();
    });
    document.getElementById('saveSettingsBtn').addEventListener('click', saveSettings);

    document.getElementById('loadDemoBtn').addEventListener('click', loadDemoData);
    document.getElementById('exportCsvBtn').addEventListener('click', exportCsv);
    document.getElementById('exportJsonBtn').addEventListener('click', exportJson);
    document.getElementById('importJsonBtn').addEventListener('click', function () {
      document.getElementById('importFileInput').click();
    });
    document.getElementById('importFileInput').addEventListener('change', function (e) {
      if (e.target.files && e.target.files[0]) importJson(e.target.files[0]);
      e.target.value = '';
    });
    document.getElementById('clearAllBtn').addEventListener('click', function () {
      if (!C.Store.db.records.length) { toast('暂无记录'); return; }
      if (!confirm('确定清空全部 ' + C.Store.db.records.length + ' 条记录？')) return;
      C.Store.db.records = [];
      C.Store.save(true);
      renderAll();
      toast('已清空全部记录');
    });

    // Lock mouse wheel inside match table so scrolling past top/bottom never drags the main page
    var tableWrap = document.querySelector('.table-wrap');
    if (tableWrap) {
      tableWrap.addEventListener('wheel', function (e) {
        if (tableWrap.scrollHeight <= tableWrap.clientHeight + 1) return;
        if (Math.abs(e.deltaY) < Math.abs(e.deltaX)) return;
        var atTop = tableWrap.scrollTop <= 0;
        var atBottom = tableWrap.scrollTop + tableWrap.clientHeight >= tableWrap.scrollHeight - 1;
        if ((e.deltaY < 0 && atTop) || (e.deltaY > 0 && atBottom)) {
          e.preventDefault();
        }
      }, { passive: false });
    }
  }

  var DEFAULT_DIR_NOTE = '保存战绩记录、登录凭证、自动备份与浏览器缓存（打包分享绝不泄露）。支持迁移到 D 盘等非 C 盘位置。';

  function applyDesktopDirInfo(info, customNote) {
    if (!info) return;
    var pathEl = document.getElementById('desktopDataPath');
    var badgeEl = document.getElementById('desktopDirBadge');
    var noteEl = document.getElementById('desktopDirNote');
    var resetBtn = document.getElementById('resetDataDirBtn');
    var restartBtn = document.getElementById('restartAppBtn');

    if (pathEl && info.dataDir) pathEl.textContent = info.dataDir;
    if (badgeEl) {
      badgeEl.textContent = info.isCustomDir ? '自定义目录' : '默认目录';
      badgeEl.classList.toggle('custom', !!info.isCustomDir);
    }
    if (resetBtn) resetBtn.classList.toggle('hidden', !info.isCustomDir);
    if (restartBtn) restartBtn.classList.toggle('hidden', !info.cacheRestartPending);

    if (noteEl) {
      if (customNote) {
        noteEl.textContent = customNote;
        noteEl.classList.add('ok');
      } else if (info.cacheRestartPending) {
        noteEl.textContent = '战绩与登录态已切换至新目录；点击「立即重启迁移缓存」即可把内置浏览器缓存也一并迁走并自动清理旧缓存。';
        noteEl.classList.add('ok');
      } else {
        noteEl.textContent = DEFAULT_DIR_NOTE;
        noteEl.classList.remove('ok');
      }
    }
  }

  function refreshDesktopInfo() {
    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_info) return;
    window.pywebview.api.get_info().then(function (info) {
      if (!info) return;
      var pinBtn = document.getElementById('pinWindowBtn');
      if (pinBtn) pinBtn.classList.toggle('pinned', !!info.onTop);
      applyDesktopDirInfo(info);
    }).catch(function () {});
  }

  function handleDataDirResult(res) {
    if (!res || res.cancelled) return;
    if (!res.ok) {
      toast(res.msg || '更改数据目录失败', true);
      return;
    }
    if (!res.changed) {
      toast(res.msg || '数据目录未变化');
      return;
    }

    var noteMsg;
    if (res.loadedExisting) {
      noteMsg = '已切换到新目录并加载该目录原有数据（未覆盖）！点「立即重启迁移缓存」可同步迁移浏览器缓存。';
    } else if (res.cacheRestartPending) {
      noteMsg = '战绩与登录态已迁移到新目录并立即生效！点「立即重启迁移缓存」即可将浏览器缓存一并迁走并清理旧目录。';
    } else {
      noteMsg = '数据目录已切换并立即生效！';
    }
    applyDesktopDirInfo(res, noteMsg);

    C.Store.reload().then(function () {
      applyTheme(C.Store.db.settings.theme);
      renderAll();
      refreshAccountStatus();
      var s = C.Store.db.settings;
      document.getElementById('setCny').value = s.cnyPerMillion;
      document.getElementById('setSyncSec').value = s.autoSyncSec;
      document.getElementById('setAutoSync').checked = !!s.autoSyncEnabled;
      document.getElementById('setShowExact').checked = !!s.showExactHaf;
    });

    toast('数据目录已切换至：' + res.dataDir);
  }

  function initDesktopBridge() {
    if (!window.pywebview || !window.pywebview.api) return;
    var pinBtn = document.getElementById('pinWindowBtn');
    var dBox = document.getElementById('desktopSetBox');
    if (pinBtn) pinBtn.classList.remove('hidden');
    if (dBox) dBox.classList.remove('hidden');

    document.getElementById('serverStatusText').textContent = '独立桌面版 · 登录态自动保存（关闭窗口自动驻留托盘）';
    refreshDesktopInfo();
  }

  global.onDesktopOnTopChanged = function (isOnTop) {
    var pinBtn = document.getElementById('pinWindowBtn');
    if (pinBtn) pinBtn.classList.toggle('pinned', !!isOnTop);
  };

  function bootstrap() {
    bindEvents();

    var pinBtn = document.getElementById('pinWindowBtn');
    if (pinBtn) {
      pinBtn.addEventListener('click', function () {
        if (!window.pywebview || !window.pywebview.api) return;
        window.pywebview.api.toggle_on_top().then(function (res) {
          var on = !!(res && res.onTop);
          pinBtn.classList.toggle('pinned', on);
          toast(on ? '已开启窗口置顶' : '已取消窗口置顶');
        }).catch(function () {});
      });
    }
    var changeDirBtn = document.getElementById('changeDataDirBtn');
    if (changeDirBtn) {
      changeDirBtn.addEventListener('click', function () {
        if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.choose_data_dir) return;
        changeDirBtn.disabled = true;
        changeDirBtn.textContent = '选择中…';
        window.pywebview.api.choose_data_dir().then(handleDataDirResult).catch(function (e) {
          toast('更改目录失败：' + (e && e.message ? e.message : String(e)), true);
        }).then(function () {
          changeDirBtn.disabled = false;
          changeDirBtn.textContent = '更改目录';
        });
      });
    }
    var resetDirBtn = document.getElementById('resetDataDirBtn');
    if (resetDirBtn) {
      resetDirBtn.addEventListener('click', function () {
        if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.reset_data_dir) return;
        if (!confirm('确定恢复为默认数据目录，并将当前战绩与登录态同步过去？')) return;
        resetDirBtn.disabled = true;
        window.pywebview.api.reset_data_dir().then(handleDataDirResult).catch(function (e) {
          toast('恢复默认目录失败：' + (e && e.message ? e.message : String(e)), true);
        }).then(function () {
          resetDirBtn.disabled = false;
        });
      });
    }
    var restartBtn = document.getElementById('restartAppBtn');
    if (restartBtn) {
      restartBtn.addEventListener('click', function () {
        if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.restart_app) return;
        restartBtn.disabled = true;
        toast('正在重启以迁移浏览器缓存并清理旧目录…');
        window.pywebview.api.restart_app();
      });
    }
    var openDirBtn = document.getElementById('openDataDirBtn');
    if (openDirBtn) {
      openDirBtn.addEventListener('click', function () {
        if (window.pywebview && window.pywebview.api) window.pywebview.api.open_data_dir();
      });
    }
    var quitBtn = document.getElementById('quitAppBtn');
    if (quitBtn) {
      quitBtn.addEventListener('click', function () {
        if (window.pywebview && window.pywebview.api) window.pywebview.api.quit_app();
      });
    }

    window.addEventListener('pywebviewready', initDesktopBridge);
    if (window.pywebview && window.pywebview.api) initDesktopBridge();

    C.Store.init().then(function () {
      applyTheme(C.Store.db.settings.theme);
      renderAll();
      refreshAccountStatus().then(function (logged) {
        if (logged) syncRecordsNow(true);
      });
      // Tick Beijing time & live 24h rolling profit every 1s
      setInterval(updateLiveStrip, 1000);
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootstrap);
  } else {
    bootstrap();
  }
})(window);
