/* RoboTrade console — front-end logic (vanilla JS). */
(function () {
  'use strict';

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  const PAGE_TITLES = {
    dashboard: 'Dashboard', robot: 'Robô de trading', backtest: 'Backtest',
    settings: 'Configurações', logs: 'Logs',
  };
  const SIGNAL_MAP = {
    buy: ['COMPRA', 'buy'], sell: ['VENDA', 'sell'], hold: ['NEUTRO', 'hold'],
  };
  const PARAM_LABELS = {
    ema_fast: 'EMA rápida', ema_slow: 'EMA lenta', trend_ema: 'EMA de tendência',
    rsi_period: 'Período RSI', rsi_max: 'RSI máx. entrada', rsi_min: 'RSI sobrevenda',
    rsi_exit: 'RSI saída', pullback_rsi_min: 'RSI mín. do pullback',
    atr_period: 'Período ATR', atr_mult: 'Multiplicador ATR',
    reward_risk: 'Risco/retorno', donchian: 'Canal Donchian', donchian_exit: 'Saída Donchian',
    volume_mult: 'Volume mín. (x média)', min_atr_pct: 'ATR mín. % (rompimento)',
    use_trend_filter: 'Filtro de tendência',
    use_pullback: 'Entrada por pullback',
  };
  const INT_PARAMS = new Set(['ema_fast', 'ema_slow', 'trend_ema', 'rsi_period', 'atr_period', 'donchian', 'donchian_exit']);

  const S = {
    snap: null,
    page: 'dashboard',
    symbol: localStorage.getItem('rt_symbol') || 'BTCUSDT',
    interval: (function () {
      const v = localStorage.getItem('rt_interval') || '15m';
      return v === '1h' ? '60m' : v;
    })(),
    candles: null,
    chartReq: 0,
    strategies: [],
    timeframes: [],
    backtest: null,
    logs: [],
    logsFilter: 'all',
    ws: null,
    wsConnected: false,
    eqSig: '',
    symSig: '',
    paramsKey: '',
    robotFilled: false,
    settingsFilled: false,
    lastChartLoad: 0,
    toastCount: 0,
  };

  /* --------------------------------------------------------------- utils */
  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  const nf2 = new Intl.NumberFormat('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const nf0 = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 0 });
  const nf4 = new Intl.NumberFormat('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 4 });

  const money = (v) => nf2.format(Number(v || 0));
  const money4 = (v) => nf4.format(Number(v || 0));

  function fmtCompact(v) {
    const n = Number(v || 0);
    if (!isFinite(n) || n === 0) return '—';
    const abs = Math.abs(n);
    if (abs >= 1e9) return nf2.format(n / 1e9) + 'B';
    if (abs >= 1e6) return nf2.format(n / 1e6) + 'M';
    if (abs >= 1e3) return nf2.format(n / 1e3) + 'K';
    return nf2.format(n);
  }
  const signed = (v) => (Number(v) > 0 ? '+' : '') + nf2.format(Number(v || 0));
  const pct = (v) => (Number(v) > 0 ? '+' : '') + nf2.format(Number(v || 0)) + '%';
  const pnlClass = (v) => (Number(v) > 0 ? 'pos' : Number(v) < 0 ? 'neg' : 'neutral');
  const fmtPrice = (v) => (window.Charts ? Charts.fmtPrice(Number(v)) : String(v));

  function fmtDateTime(iso, short) {
    if (!iso) return '—';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '—';
    const opts = short
      ? { hour: '2-digit', minute: '2-digit', second: '2-digit' }
      : { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' };
    return d.toLocaleString('pt-BR', opts);
  }
  function timeAgo(iso) {
    if (!iso) return '—';
    const diff = Date.now() - new Date(iso).getTime();
    if (!isFinite(diff)) return '—';
    const s = Math.max(0, Math.floor(diff / 1000));
    if (s < 60) return s + 's atrás';
    if (s < 3600) return Math.floor(s / 60) + 'min atrás';
    if (s < 86400) return Math.floor(s / 3600) + 'h atrás';
    return Math.floor(s / 86400) + 'd atrás';
  }

  async function api(path, opts) {
    const init = Object.assign({ headers: { 'Content-Type': 'application/json' } }, opts || {});
    if (init.body && typeof init.body !== 'string') init.body = JSON.stringify(init.body);
    const res = await fetch(path, init);
    const text = await res.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch (e) { data = { detail: text }; }
    if (!res.ok) throw new Error(data.detail || data.message || 'Erro ' + res.status);
    return data;
  }

  function toast(message, type, ms) {
    const el = document.createElement('div');
    el.className = 'toast ' + (type || '');
    el.textContent = message;
    const box = $('#toasts');
    box.appendChild(el);
    while (box.children.length > 4) box.removeChild(box.firstChild);
    setTimeout(() => {
      el.style.opacity = '0';
      el.style.transition = 'opacity .25s';
      setTimeout(() => el.remove(), 260);
    }, ms || 4200);
  }

  /* --------------------------------------------------------------- modal */
  function openModal(opts) {
    $('#modalTitle').textContent = opts.title || 'Confirmar';
    $('#modalBody').innerHTML = opts.bodyHTML || '';
    const actions = $('#modalActions');
    actions.innerHTML = '';
    (opts.actions || []).forEach((a) => {
      const b = document.createElement('button');
      b.className = 'btn ' + (a.cls || 'ghost');
      b.textContent = a.label;
      b.addEventListener('click', () => (a.onClick ? a.onClick(b) : closeModal()));
      actions.appendChild(b);
    });
    $('#modal').hidden = false;
    if (opts.onMount) opts.onMount();
    const first = $('#modalBody input');
    if (first) setTimeout(() => first.focus(), 40);
  }
  function closeModal() {
    $('#modal').hidden = true;
    $('#modalBody').innerHTML = '';
    $('#modalActions').innerHTML = '';
  }
  function confirmModal(o) {
    openModal({
      title: o.title || 'Confirmar',
      bodyHTML: '<p>' + (o.message || '') + '</p>',
      actions: [
        { label: 'Cancelar', cls: 'ghost', onClick: closeModal },
        {
          label: o.confirmLabel || 'Confirmar', cls: o.cls || 'primary',
          onClick: async (btn) => {
            btn.disabled = true;
            try { await o.onConfirm(); closeModal(); }
            catch (err) { toast(err.message, 'err'); btn.disabled = false; }
          },
        },
      ],
    });
  }

  /* -------------------------------------------------------------- global */
  function setConn(online) {
    S.wsConnected = online;
    const dot = $('#connDot');
    dot.className = 'conn-dot ' + (online ? 'online' : 'offline');
    $('#connText').textContent = online ? 'Conectado em tempo real' : 'Reconectando…';
  }

  function goPage(page) {
    S.page = page;
    $$('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.page === page));
    $$('.page').forEach((sec) => sec.classList.toggle('active', sec.id === 'page-' + page));
    $('#pageTitle').textContent = PAGE_TITLES[page] || page;
    $('#sidebar').classList.remove('open');
    if (page === 'robot') fillRobot();
    if (page === 'settings') fillSettings();
    if (page === 'logs') loadLogs(true);
    if (page === 'backtest' && S.backtest) renderBacktest(S.backtest);
  }

  /* ------------------------------------------------------------- snapshot */
  async function refreshState(force) {
    try {
      const snap = await api('/api/state' + (force ? '?force=true' : ''));
      applySnapshot(snap);
    } catch (err) {
      toast('Falha ao carregar o estado: ' + err.message, 'err');
    }
  }

  function applySnapshot(snap) {
    S.snap = snap;
    renderHeader();
    renderWarnings();
    renderKpis();
    renderAccount();
    renderEquity();
    renderSignals();
    renderWatchlist();
    renderPositions();
    renderTrades();
    renderRobotStatus();
    syncSymbolOptions();
    if (S.page === 'robot' && !S.robotFilled) fillRobot();
    if (S.page === 'settings' && !S.settingsFilled) fillSettings();
    if (S.page === 'logs') renderLogs();
    if (snap.mode === 'real' && !S.realWarned) {
      S.realWarned = true;
      toast('Modo REAL ativo — as ordens usarão fundos reais da MEXC.', 'warn', 7000);
    }
    if (snap.mode === 'paper') S.realWarned = false;
  }

  /* --------------------------------------------------------------- header */
  function renderHeader() {
    const snap = S.snap;
    if (!snap) return;
    const mode = snap.mode;
    $('#modeBadge').textContent = mode === 'real' ? 'REAL' : 'SIMULADOR';
    $('#modeBadge').className = 'mode-badge ' + (mode === 'real' ? 'real' : '');
    $$('#modeSwitch button').forEach((b) => b.classList.toggle('active', b.dataset.mode === mode));

    const eng = snap.engine;
    const stateEl = $('#engineState');
    const textEl = $('#engineStateText');
    if (eng.error && eng.running) {
      stateEl.className = 'engine-state error';
      textEl.textContent = 'Erro no ciclo';
      stateEl.title = eng.error;
    } else if (eng.running) {
      stateEl.className = 'engine-state running';
      const next = eng.next_tick_in != null ? ' · próximo em ' + eng.next_tick_in + 's' : '';
      textEl.textContent = 'Robô ativo' + next;
      stateEl.title = eng.paused_reason || '';
    } else {
      stateEl.className = 'engine-state';
      textEl.textContent = 'Robô parado';
      stateEl.title = '';
    }
    const btn = $('#toggleEngineBtn');
    btn.textContent = eng.running ? 'Parar robô' : 'Iniciar robô';
    btn.className = 'btn ' + (eng.running ? 'primary stop' : 'primary');
    const robotBtn = $('#robotToggleBtn');
    if (robotBtn) robotBtn.textContent = eng.running ? 'Parar robô' : 'Iniciar robô';
    const chip = $('#robotStatusChip');
    if (chip) {
      chip.textContent = eng.running ? 'Ativo' : 'Parado';
      chip.style.color = eng.running ? 'var(--green)' : '';
      chip.style.borderColor = eng.running ? 'rgba(22,199,132,.3)' : '';
    }
  }

  function renderWarnings() {
    const box = $('#warnings');
    const list = (S.snap && S.snap.warnings) || [];
    if (!list.length) { box.innerHTML = ''; return; }
    box.innerHTML = list.map((w) =>
      '<div class="warn"><svg viewBox="0 0 24 24"><path d="M12 9v5M12 17h.01"/><path d="M10.3 4.2 2.6 17.5A2 2 0 0 0 4.3 20.5h15.4a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0Z"/></svg><span>' + escapeHtml(w) + '</span></div>'
    ).join('');
  }

  /* ----------------------------------------------------------------- kpis */
  function renderKpis() {
    const snap = S.snap;
    if (!snap) return;
    const a = snap.account || {};
    const st = snap.stats || {};
    const cfg = snap.config || {};
    const maxPos = (cfg.engine && cfg.engine.max_open_positions) || 0;
    const expo = a.equity ? (Number(a.positions_value || 0) / Number(a.equity)) * 100 : 0;
    const cards = [
      {
        label: 'Patrimônio total',
        value: money(a.equity) + ' <small class="muted" style="font-size:11px">USDT</small>',
        sub: '<b class="' + pnlClass(st.return_pct) + '">' + pct(st.return_pct) + '</b> desde o início',
      },
      {
        label: 'PnL hoje',
        value: '<span class="' + pnlClass(st.today_pnl) + '">' + signed(st.today_pnl) + '</span> <small class="muted" style="font-size:11px">USDT</small>',
        sub: '<b class="' + pnlClass(st.today_pnl_pct) + '">' + pct(st.today_pnl_pct) + '</b> · ' + (st.today_trades || 0) + ' operações fechadas',
      },
      {
        label: 'PnL realizado',
        value: '<span class="' + pnlClass(st.total_pnl) + '">' + signed(st.total_pnl) + '</span> <small class="muted" style="font-size:11px">USDT</small>',
        sub: (st.closed_trades || 0) + ' trades · win rate <b>' + nf2.format(st.win_rate || 0) + '%</b>',
      },
      {
        label: 'Posições abertas',
        value: (st.open_positions || 0) + ' <small class="muted" style="font-size:12px">/ ' + maxPos + '</small>',
        sub: 'Exposição <b>' + nf2.format(expo) + '%</b> · ' + (st.profit_factor ? 'PF ' + st.profit_factor : 'sem histórico'),
      },
    ];
    $('#kpis').innerHTML = cards.map((c) =>
      '<div class="kpi"><div class="kpi-label"><span>' + c.label + '</span></div>' +
      '<div class="kpi-value">' + c.value + '</div>' +
      '<div class="kpi-sub">' + c.sub + '</div></div>'
    ).join('');
  }

  function renderAccount() {
    const snap = S.snap;
    if (!snap) return;
    const a = snap.account || {};
    const eq = Number(a.equity || 0);
    const posVal = Number(a.positions_value || 0);
    const expo = eq ? (posVal / eq) * 100 : 0;
    $('#acctEquity').textContent = money(eq);
    $('#acctCash').textContent = money(a.cash) + ' USDT';
    $('#acctPositions').textContent = money(posVal) + ' USDT';
    const un = Number(a.unrealized_pnl || 0);
    const unEl = $('#acctUnrealized');
    unEl.textContent = signed(un) + ' USDT';
    unEl.className = pnlClass(un);
    $('#acctExposure').textContent = nf2.format(expo) + '%';
    $('#exposureFill').style.width = Math.max(0, Math.min(100, expo)) + '%';
    $('#accountModeChip').textContent = snap.mode === 'real' ? 'Conta real' : 'Simulador';
    $('#acctNote').textContent = snap.mode === 'real'
      ? 'Ordens reais na MEXC · o bot gerencia apenas posições abertas por ele.'
      : 'Verba virtual · execução simulada com preços reais da MEXC e taxas configuradas.';
    if (a.error) $('#acctNote').textContent = a.error;
  }

  function renderEquity() {
    const snap = S.snap;
    if (!snap) return;
    const points = snap.equity || [];
    const last = points.length ? points[points.length - 1].equity : 0;
    const sig = points.length + '|' + last;
    if (sig !== S.eqSig) {
      S.eqSig = sig;
      window.Charts.equity($('#equityChart'), points);
    }
    const start = snap.account && snap.account.starting_balance
      ? snap.account.starting_balance
      : (points.length ? points[0].equity : 0);
    $('#equitySub').textContent = points.length
      ? points.length + ' amostras · atualizado ' + timeAgo(snap.server_time)
      : 'O histórico começa quando o robô executa ciclos';
    $('#equityStartLegend').textContent = 'Início ' + money(start);
  }

  /* -------------------------------------------------------------- signals */
  function signalBadge(sig, withScore) {
    if (!sig) return '<span class="signal-badge hold">—</span>';
    const m = SIGNAL_MAP[sig.action] || SIGNAL_MAP.hold;
    let html = '<span class="signal-badge ' + m[1] + '">' + m[0] + '</span>';
    if (withScore && sig.action !== 'hold' && sig.score) {
      html += ' <span class="muted small">' + Math.round(sig.score) + '</span>';
    }
    return html;
  }

  function renderSignals() {
    const snap = S.snap;
    if (!snap) return;
    const list = (snap.watchlist || []).filter((w) => w.signal);
    list.sort((a, b) => {
      const rank = { buy: 0, sell: 1, hold: 2 };
      const d = (rank[a.signal.action] ?? 3) - (rank[b.signal.action] ?? 3);
      return d !== 0 ? d : (b.signal.score || 0) - (a.signal.score || 0);
    });
    if (!list.length) {
      $('#signalsList').innerHTML = '<div class="empty">Sem análise ainda. Inicie o robô ou aguarde o próximo ciclo.</div>';
      return;
    }
    $('#signalsList').innerHTML = list.map((w) => {
      const sig = w.signal;
      const m = SIGNAL_MAP[sig.action] || SIGNAL_MAP.hold;
      return '<div class="signal-row' + (w.symbol === S.symbol ? ' active' : '') + '" data-symbol="' + w.symbol + '">' +
        '<div class="sr-top"><span class="sr-symbol">' + w.symbol + '</span>' +
        '<span class="signal-badge ' + m[1] + '">' + m[0] + '</span>' +
        '<span class="sr-price">' + fmtPrice(w.price) + '</span></div>' +
        '<div style="text-align:right"><div class="muted small">' + Math.round(sig.score || 0) + '/100</div>' +
        '<div class="score-bar"><i style="width:' + Math.min(100, Math.max(0, sig.score || 0)) + '%;background:' +
        (sig.action === 'buy' ? 'var(--green)' : sig.action === 'sell' ? 'var(--red)' : '#4d5b72') + '"></i></div></div>' +
        '<div class="sr-reason" title="' + escapeHtml(sig.reason) + '">' + escapeHtml(sig.reason) + '</div></div>';
    }).join('');
    $('#signalsTs').textContent = 'atualizado ' + timeAgo((list[0] || {}).analysis_ts);
    $('#signalsList').onclick = (ev) => {
      const row = ev.target.closest('.signal-row');
      if (!row) return;
      selectSymbol(row.dataset.symbol);
    };
  }

  /* ------------------------------------------------------------ watchlist */
  function renderWatchlist() {
    const snap = S.snap;
    if (!snap) return;
    const rows = snap.watchlist || [];
    const body = $('#watchTable tbody');
    if (!rows.length) {
      body.innerHTML = '<tr class="empty-row"><td colspan="7">Nenhum par na watchlist. Adicione pares em Configurações.</td></tr>';
      return;
    }
    body.innerHTML = rows.map((w) => {
      const chg = Number(w.change_pct || 0);
      const pos = w.position;
      const posHtml = pos
        ? '<span class="' + pnlClass(pos.pnl) + '">' + money4(pos.qty) + ' · ' + signed(pos.pnl) + '</span>'
        : '<span class="muted">—</span>';
      return '<tr data-symbol="' + w.symbol + '">' +
        '<td class="sym">' + escapeHtml(w.base) + '<small>USDT</small></td>' +
        '<td class="num">' + fmtPrice(w.price) + '</td>' +
        '<td class="num ' + pnlClass(chg) + '">' + pct(chg) + '</td>' +
        '<td class="num muted" title="Volume negociado em 24h (USDT)">' + fmtCompact(w.quote_volume) + '</td>' +
        '<td>' + signalBadge(w.signal, true) + '</td>' +
        '<td>' + posHtml + '</td>' +
        '<td><div class="row-actions">' +
        (pos
          ? '<button class="mini-btn red" data-close="' + pos.id + '">Vender</button>'
          : '<button class="mini-btn green" data-buy="' + w.symbol + '">Comprar</button>') +
        '</div></td></tr>';
    }).join('');
    body.onclick = (ev) => {
      const buy = ev.target.closest('[data-buy]');
      const close = ev.target.closest('[data-close]');
      if (buy) { ev.stopPropagation(); openBuy(buy.dataset.buy); return; }
      if (close) { ev.stopPropagation(); openClose(Number(close.dataset.close)); return; }
      const row = ev.target.closest('tr[data-symbol]');
      if (row) selectSymbol(row.dataset.symbol);
    };
  }

  /* ------------------------------------------------------------- positions */
  function renderPositions() {
    const snap = S.snap;
    if (!snap) return;
    const rows = snap.positions || [];
    $('#openCountChip').textContent = rows.length;
    const body = $('#positionsTable tbody');
    if (!rows.length) {
      body.innerHTML = '<tr class="empty-row"><td colspan="6">Nenhuma posição aberta.</td></tr>';
      return;
    }
    body.innerHTML = rows.map((p) => {
      const stop = p.stop_price ? fmtPrice(p.stop_price) : '—';
      const age = p.age_hours != null ? (p.age_hours >= 24 ? nf2.format(p.age_hours / 24) + 'd' : nf0.format(p.age_hours) + 'h') : '—';
      return '<tr data-symbol="' + p.symbol + '">' +
        '<td class="sym">' + escapeHtml(p.symbol.replace('USDT', '')) + '<small>USDT</small></td>' +
        '<td class="num">' + fmtPrice(p.entry_price) + '</td>' +
        '<td class="num">' + fmtPrice(p.price) + '</td>' +
        '<td class="num ' + pnlClass(p.pnl) + '">' + signed(p.pnl) + '<br><small>' + pct(p.pnl_pct) + '</small></td>' +
        '<td class="num muted" title="Trailing/stop atual">' + stop + '<br><small>' + age + '</small></td>' +
        '<td><div class="row-actions"><button class="mini-btn red" data-close="' + p.id + '">Fechar</button></div></td></tr>';
    }).join('');
    body.onclick = (ev) => {
      const btn = ev.target.closest('[data-close]');
      if (btn) { ev.stopPropagation(); openClose(Number(btn.dataset.close)); return; }
      const row = ev.target.closest('tr[data-symbol]');
      if (row) selectSymbol(row.dataset.symbol);
    };
  }

  /* ---------------------------------------------------------------- trades */
  function renderTrades() {
    const snap = S.snap;
    if (!snap) return;
    const rows = snap.trades || [];
    const body = $('#tradesTable tbody');
    if (!rows.length) {
      body.innerHTML = '<tr class="empty-row"><td colspan="5">Nenhuma operação registrada.</td></tr>';
      return;
    }
    body.innerHTML = rows.slice(0, 14).map((t) => {
      const side = t.side === 'BUY' ? 'Compra' : 'Venda';
      const pnl = t.pnl != null ? '<span class="' + pnlClass(t.pnl) + '">' + signed(t.pnl) + '</span>' : '<span class="muted">—</span>';
      return '<tr title="' + escapeHtml(t.note || '') + '">' +
        '<td class="muted">' + fmtDateTime(t.ts, true) + '</td>' +
        '<td class="sym">' + escapeHtml(t.symbol) + '</td>' +
        '<td class="' + (t.side === 'BUY' ? 'buy' : 'sell') + '">' + side + '</td>' +
        '<td class="num">' + money(t.quote_qty) + '</td>' +
        '<td class="num">' + pnl + '</td></tr>';
    }).join('');
  }

  /* ------------------------------------------------------------ robot page */
  function renderRobotStatus() {
    const snap = S.snap;
    if (!snap) return;
    const e = snap.engine;
    $('#robotMode').textContent = snap.mode === 'real' ? 'Real (MEXC)' : 'Simulador';
    $('#robotLastTick').textContent = e.last_tick ? fmtDateTime(e.last_tick, true) : '—';
    $('#robotCycle').textContent = e.last_cycle_ms != null ? e.last_cycle_ms + ' ms' : '—';
    $('#robotNext').textContent = e.running && e.next_tick_in != null ? e.next_tick_in + ' s' : '—';
    $('#robotTicks').textContent = e.tick_count || 0;
    $('#robotStrategy').textContent = (snap.config.strategy && snap.config.strategy.name) || '—';
    const chip = $('#robotStatusChip');
    chip.textContent = e.running ? 'Ativo' : 'Parado';
    chip.style.color = e.running ? 'var(--green)' : '';
    chip.style.borderColor = e.running ? 'rgba(22,199,132,.3)' : '';
    const btn = $('#robotToggleBtn');
    btn.textContent = e.running ? 'Parar robô' : 'Iniciar robô';
  }

  function updatePositionCapacity() {
    const box = $('#positionCapacityHint');
    if (!box) return;
    const maxPos = Math.max(1, Number($('#setMaxPositions').value) || 1);
    const maxPct = Math.max(0, Number($('#setMaxPosPct').value) || 0);
    const capital = Math.max(0, Number($('#setCapital').value) || 0);
    const minQuote = Math.max(0, Number($('#setMinQuote').value) || 0);
    const snap = S.snap || {};
    const acct = snap.account || {};
    const equity = Number(acct.equity || 0);
    const cash = Number(acct.cash || 0);
    const invested = (snap.positions || []).reduce(
      (sum, p) => sum + Number(p.quote_invested || 0), 0
    );
    const available = capital > 0 ? Math.min(cash, Math.max(0, capital - invested)) : cash;
    const byPct = maxPct > 0 ? Math.floor(100 / maxPct) : maxPos;
    const effective = Math.min(maxPos, byPct);
    const notes = [];

    if (byPct < maxPos) {
      const suggested = Math.max(1, Math.floor(100 / maxPos));
      notes.push(
        'Com posição máxima de ' + maxPct + '%, o robô abre no máximo ' + Math.max(1, byPct) +
        ' posições cheias (100% ÷ ' + maxPct + '%). Para usar as ' + maxPos +
        ', defina a posição máxima em ' + suggested + '% ou menos.'
      );
    }
    if (minQuote > 0 && available > 0) {
      const buys = Math.floor(available / minQuote);
      if (buys < effective) {
        const label = capital > 0 ? 'capital' : 'saldo';
        notes.push(
          'O ' + label + ' disponível (' + money(available) + ' USDT) comporta ' + buys +
          ' compra(s) no mínimo de ' + money(minQuote) + ' USDT.'
        );
      }
    }
    if (!notes.length) {
      notes.push(
        'Limite efetivo: ' + effective + ' posições (máx. ' + maxPos +
        (maxPct > 0 ? ', com posição de até ' + maxPct + '% do capital' : '') + ').'
      );
    }
    box.textContent = notes.join(' ');
    box.classList.toggle('danger', byPct < maxPos);
  }

  function fillRobot(force) {
    const snap = S.snap;
    if (!snap) return;
    if (S.robotFilled && !force) return;
    const c = snap.config;
    $('#setTimeframe').value = c.engine.timeframe;
    $('#setInterval').value = c.engine.interval_sec;
    $('#setMaxPositions').value = c.engine.max_open_positions;
    $('#setCapital').value = c.engine.capital_usdt ?? 0;
    $('#setMinQuote').value = c.engine.min_quote_amount;
    $('#setMaxQuote').value = c.engine.max_quote_amount ?? 0;
    $('#setMinVolume').value = (c.engine.min_volume_usdt ?? 3_000_000) / 1_000_000;
    $('#setMaxChange').value = c.engine.max_change_pct ?? 15;
    $('#setUniverse').value = (c.engine.universe || []).join(', ');
    $('#setStrategy').value = c.strategy.name;
    $('#setRiskPct').value = c.risk.risk_per_trade_pct;
    $('#setMaxPosPct').value = c.risk.max_position_pct;
    $('#setStopPct').value = c.risk.stop_loss_pct;
    $('#setTakeProfit').value = c.risk.take_profit_pct ?? 0;
    $('#setTrailPct').value = c.risk.trailing_stop_pct;
    $('#setTrailActivate').value = c.risk.trailing_activation_pct ?? 0;
    $('#setMaxHold').value = c.risk.max_holding_hours;
    $('#setDailyLoss').value = c.engine.max_daily_loss_pct;
    $('#setCooldown').value = c.engine.cooldown_minutes;
    $('#setCooldownProfit').value = c.engine.cooldown_profit_minutes ?? 30;
    $('#setTrailing').checked = !!c.risk.use_trailing;
    $('#setLive').checked = !!c.engine.live_enabled;
    $('#setFee').value = c.paper.fee_pct;
    $('#setSlip').value = c.paper.slippage_bps;
    updateStrategyDesc();
    buildParams(c.strategy.params);
    updatePositionCapacity();
    S.robotFilled = true;
  }

  function updateStrategyDesc() {
    const id = $('#setStrategy').value;
    const strat = S.strategies.find((s) => s.id === id);
    $('#strategyDesc').textContent = strat ? strat.description : '';
    const cat = S.strategies.find((s) => s.id === id);
    if ($('#paramsStrategyLabel')) {
      $('#paramsStrategyLabel').textContent = cat ? cat.label : '';
    }
  }

  function buildParams(params) {
    const grid = $('#paramsGrid');
    const key = Object.keys(params).sort().join(',');
    if (S.paramsKey === key && grid.children.length) {
      Object.keys(params).forEach((k) => {
        const el = $('#param_' + k);
        if (!el) return;
        if (el.type === 'checkbox') el.checked = !!params[k];
        else el.value = params[k];
      });
      return;
    }
    S.paramsKey = key;
    grid.innerHTML = Object.keys(params).map((k) => {
      const label = PARAM_LABELS[k] || k;
      if (typeof params[k] === 'boolean') {
        return '<label class="check"><input type="checkbox" id="param_' + k + '" ' + (params[k] ? 'checked' : '') +
          ' /> <span>' + label + '</span></label>';
      }
      const step = INT_PARAMS.has(k) ? '1' : '0.1';
      return '<label class="field"><span>' + label + '</span>' +
        '<input type="number" id="param_' + k + '" value="' + params[k] + '" step="' + step + '" /></label>';
    }).join('');
  }

  function collectParams() {
    const out = {};
    $$('#paramsGrid input').forEach((el) => {
      const key = el.id.replace('param_', '');
      out[key] = el.type === 'checkbox' ? el.checked : Number(el.value);
    });
    return out;
  }

  async function saveRobot() {
    const btn = $('#saveRobotBtn');
    btn.disabled = true;
    try {
      const universe = $('#setUniverse').value.split(/[,;\n]/).map((s) => s.trim().toUpperCase()).filter(Boolean);
      await api('/api/settings', {
        method: 'PUT',
        body: {
          engine: {
            timeframe: $('#setTimeframe').value,
            interval_sec: Number($('#setInterval').value),
            max_open_positions: Number($('#setMaxPositions').value),
            capital_usdt: Number($('#setCapital').value),
            min_quote_amount: Number($('#setMinQuote').value),
            max_quote_amount: Number($('#setMaxQuote').value),
            min_volume_usdt: Number($('#setMinVolume').value) * 1_000_000,
            max_change_pct: Number($('#setMaxChange').value),
            universe,
          },
          strategy: {
            name: $('#setStrategy').value,
            params: collectParams(),
          },
        },
      });
      S.robotFilled = false;
      await refreshState(true);
      fillRobot(true);
      toast('Configurações do robô salvas.', 'ok');
    } catch (err) {
      toast(err.message, 'err');
    } finally { btn.disabled = false; }
  }

  async function suggestTopPairs() {
    const btn = $('#topPairsBtn');
    const original = btn.textContent;
    const countEl = $('#topPairsCount');
    const volEl = $('#topPairsMinVol');
    const count = Math.min(60, Math.max(5, Number(countEl.value) || 25));
    const minVol = Math.min(100, Math.max(0.2, Number(volEl.value) || 2.5));
    countEl.value = count;
    volEl.value = minVol;
    btn.disabled = true;
    btn.textContent = 'Buscando...';
    try {
      const data = await api('/api/market/top?limit=' + count +
        '&min_volume=' + Math.round(minVol * 1_000_000));
      const items = data.symbols || [];
      if (!items.length) {
        toast('Nenhum par passou pelos filtros de fluxo.', 'warn');
        return;
      }
      $('#setUniverse').value = items.map((it) => it.symbol).join(', ');
      const suffix = items.length < count
        ? ' de ' + count + ' solicitados (filtro de volume/risco)'
        : '';
      toast(items.length + ' pares carregados' + suffix +
        '. Clique em "Salvar configurações" para aplicar.', 'ok');
    } catch (err) {
      toast(err.message, 'err');
    } finally {
      btn.disabled = false;
      btn.textContent = original;
    }
  }

  function applyQuickProfile() {
    $('#setTimeframe').value = '15m';
    $('#setStrategy').value = 'breakout';
    $('#setRiskPct').value = 0.5;
    $('#setMaxPosPct').value = 8;
    $('#setStopPct').value = 2.0;
    $('#setTakeProfit').value = 1.5;
    $('#setTrailPct').value = 0;
    $('#setTrailActivate').value = 0;
    $('#setMaxHold').value = 12;
    $('#setCooldown').value = 30;
    $('#setCooldownProfit').value = 15;
    $('#setTrailing').checked = false;
    $('#setMaxPositions').value = 6;
    $('#setMinVolume').value = 3;
    $('#setMaxChange').value = 15;
    updatePositionCapacity();
    updateStrategyDesc();
    toast('Perfil "mais trades": 15m, alvo 1,5%, sem trailing. Nos testes ele rende menos que o 60m — use com cautela. Salve as duas abas.', 'warn');
  }

  function applyBalancedProfile() {
    $('#setTimeframe').value = '60m';
    $('#setStrategy').value = 'breakout';
    $('#setRiskPct').value = 0.5;
    $('#setMaxPosPct').value = 10;
    $('#setStopPct').value = 3.0;
    $('#setTakeProfit').value = 0;
    $('#setTrailPct').value = 0;
    $('#setTrailActivate').value = 0;
    $('#setMaxHold').value = 24;
    $('#setCooldown').value = 60;
    $('#setCooldownProfit').value = 30;
    $('#setTrailing').checked = false;
    $('#setMaxPositions').value = 4;
    $('#setMinVolume').value = 3;
    $('#setMaxChange').value = 15;
    updatePositionCapacity();
    updateStrategyDesc();
    toast('Perfil "equilibrado": 60m, sem trailing, stop 3%, 4 posições. Salve as duas abas para aplicar.', 'ok');
  }

  async function saveRisk() {
    const btn = $('#saveRiskBtn');
    btn.disabled = true;
    try {
      const live = $('#setLive').checked;
      const wasLive = !!(S.snap && S.snap.config.engine.live_enabled);
      const payload = {
        engine: {
          max_daily_loss_pct: Number($('#setDailyLoss').value),
          cooldown_minutes: Number($('#setCooldown').value),
          cooldown_profit_minutes: Number($('#setCooldownProfit').value),
          max_open_positions: Number($('#setMaxPositions').value),
          capital_usdt: Number($('#setCapital').value),
          min_quote_amount: Number($('#setMinQuote').value),
          max_quote_amount: Number($('#setMaxQuote').value),
          min_volume_usdt: Number($('#setMinVolume').value) * 1_000_000,
          max_change_pct: Number($('#setMaxChange').value),
          live_enabled: live,
        },
        risk: {
          risk_per_trade_pct: Number($('#setRiskPct').value),
          max_position_pct: Number($('#setMaxPosPct').value),
          stop_loss_pct: Number($('#setStopPct').value),
          take_profit_pct: Number($('#setTakeProfit').value),
          trailing_stop_pct: Number($('#setTrailPct').value),
          trailing_activation_pct: Number($('#setTrailActivate').value),
          max_holding_hours: Number($('#setMaxHold').value),
          use_trailing: $('#setTrailing').checked,
        },
        paper: {
          fee_pct: Number($('#setFee').value),
          slippage_bps: Number($('#setSlip').value),
        },
      };
      if (live && !wasLive) {
        const v = window.prompt('Isto permite ordens reais na MEXC com seu saldo.\nDigite REAL para confirmar:');
        if ((v || '').trim().toUpperCase() !== 'REAL') {
          $('#setLive').checked = false;
          toast('Ativação do modo real cancelada.', 'warn');
          btn.disabled = false;
          return;
        }
        payload.engine.confirm = 'REAL';
      }
      await api('/api/settings', { method: 'PUT', body: payload });
      await refreshState(true);
      updatePositionCapacity();
      toast('Gestão de risco atualizada.', 'ok');
    } catch (err) {
      $('#setLive').checked = !!(S.snap && S.snap.config.engine.live_enabled);
      toast(err.message, 'err');
    } finally { btn.disabled = false; }
  }

  async function saveParams() {
    try {
      await api('/api/settings', {
        method: 'PUT',
        body: { strategy: { name: $('#setStrategy').value, params: collectParams() } },
      });
      S.robotFilled = false;
      await refreshState(true);
      fillRobot(true);
      toast('Parâmetros da estratégia salvos.', 'ok');
    } catch (err) { toast(err.message, 'err'); }
  }

  /* ------------------------------------------------------------ settings */
  function fillSettings(force) {
    const snap = S.snap;
    if (!snap) return;
    if (S.settingsFilled && !force) return;
    const c = snap.config;
    $('#setBaseUrl').value = c.mexc.base_url;
    $('#setApiKey').value = '';
    $('#setApiSecret').value = '';
    const masked = c.mexc.api_key || '';
    $('#setApiKey').placeholder = masked
      ? 'Configurada (' + masked + ') — deixe vazio para manter'
      : 'Sua API key da MEXC';
    $('#setApiSecret').placeholder = c.mexc.has_keys ? 'Configurado — deixe vazio para manter' : 'Seu secret (fica só no servidor)';
    $('#apiStatusChip').textContent = c.mexc.has_keys ? 'Chaves configuradas' : 'Não validada';
    $('#apiStatusChip').style.color = c.mexc.has_keys ? 'var(--green)' : '';
    $('#setPaperBalance').value = c.paper.balance;
    $('#simCash').textContent = money(snap.account.cash) + ' USDT';
    const eq = snap.equity || [];
    $('#simStart').textContent = money(snap.account.starting_balance || (eq[0] && eq[0].equity) || c.paper.balance) + ' USDT';
    S.settingsFilled = true;
  }

  async function saveApi() {
    const btn = $('#saveApiBtn');
    btn.disabled = true;
    try {
      const payload = { mexc: { base_url: $('#setBaseUrl').value.trim() } };
      if ($('#setApiKey').value.trim()) payload.mexc.api_key = $('#setApiKey').value.trim();
      if ($('#setApiSecret').value.trim()) payload.mexc.api_secret = $('#setApiSecret').value.trim();
      if (!payload.mexc.api_key && !payload.mexc.api_secret && !S.snap.config.mexc.has_keys) {
        throw new Error('Informe a API key e o secret');
      }
      await api('/api/settings', { method: 'PUT', body: payload });
      S.settingsFilled = false;
      await refreshState(true);
      fillSettings(true);
      toast('Credenciais salvas no servidor.', 'ok');
    } catch (err) { toast(err.message, 'err'); }
    finally { btn.disabled = false; }
  }

  async function testApi() {
    const btn = $('#testApiBtn');
    const out = $('#testResult');
    btn.disabled = true;
    out.className = 'test-result show';
    out.textContent = 'Testando conexão com a MEXC…';
    try {
      const res = await api('/api/test-connection', { method: 'POST' });
      out.className = 'test-result show ok';
      out.textContent = res.authenticated
        ? 'Conexão autenticada · conta ' + (res.account_type || 'SPOT') + ' · ' + (res.latency_ms || 0) + ' ms · ' + (res.assets || 0) + ' ativos com saldo'
        : (res.message || 'API pública OK') + ' · ' + (res.latency_ms || 0) + ' ms';
      toast('Conexão com a MEXC OK.', 'ok');
    } catch (err) {
      out.className = 'test-result show err';
      out.textContent = err.message;
      toast(err.message, 'err');
    } finally { btn.disabled = false; }
  }

  function resetPaper() {
    openModal({
      title: 'Reiniciar conta simulada',
      bodyHTML:
        '<p>Isto apaga posições, operações e o histórico de patrimônio do <b>simulador</b>. O modo real não é afetado.</p>' +
        '<label class="field"><span>Nova banca virtual (USDT)</span>' +
        '<input type="number" id="resetBalance" min="10" max="1000000" step="100" value="' +
        (($('#setPaperBalance').value) || (S.snap ? S.snap.config.paper.balance : 1000)) + '" /></label>',
      actions: [
        { label: 'Cancelar', cls: 'ghost', onClick: closeModal },
        {
          label: 'Reiniciar', cls: 'danger',
          onClick: async (btn) => {
            btn.disabled = true;
            try {
              const balance = Number($('#resetBalance').value);
              await api('/api/paper/reset', { method: 'POST', body: { balance } });
              S.settingsFilled = false;
              await refreshState(true);
              fillSettings(true);
              toast('Simulador reiniciado com ' + money(balance) + ' USDT.', 'ok');
              closeModal();
            } catch (err) { toast(err.message, 'err'); btn.disabled = false; }
          },
        },
      ],
    });
  }

  /* --------------------------------------------------------------- chart */
  function syncSymbolOptions() {
    const snap = S.snap;
    if (!snap) return;
    const symbols = (snap.watchlist || []).map((w) => w.symbol);
    if (!symbols.includes(S.symbol)) symbols.unshift(S.symbol);
    const sig = symbols.join(',');
    if (sig === S.symSig) return;
    S.symSig = sig;
    const sel = $('#chartSymbol');
    sel.innerHTML = symbols.map((s) =>
      '<option value="' + s + '"' + (s === S.symbol ? ' selected' : '') + '>' + s + '</option>'
    ).join('');
  }

  function selectSymbol(symbol) {
    if (!symbol || symbol === S.symbol) return;
    S.symbol = symbol;
    localStorage.setItem('rt_symbol', symbol);
    $('#chartSymbol').value = symbol;
    loadChart(true);
    renderSignals();
  }

  async function loadChart(force) {
    if (!force && Date.now() - S.lastChartLoad < 4000) return;
    S.lastChartLoad = Date.now();
    const reqId = ++S.chartReq;
    const sym = S.symbol, tf = S.interval;
    try {
      const data = await api('/api/market/candles?symbol=' + encodeURIComponent(sym) +
        '&interval=' + encodeURIComponent(tf) + '&limit=400');
      if (reqId !== S.chartReq) return;
      S.candles = data;
      window.Charts.price($('#priceChart'), data, $('#priceTip'));
      const last = data.candles[data.candles.length - 1];
      const tk = data.ticker || {};
      $('#chartPrice').textContent = fmtPrice(tk.price || last.c);
      const chg = Number(tk.change_pct || 0);
      const chgEl = $('#chartChange');
      chgEl.textContent = (chg >= 0 ? '▲ ' : '▼ ') + nf2.format(Math.abs(chg)) + '% (24h)';
      chgEl.className = pnlClass(chg);
      renderSignalStrip(data);
    } catch (err) {
      if (reqId === S.chartReq) {
        $('#signalStrip').innerHTML = '<span class="signal-badge hold">—</span><span class="signal-reason">' +
          escapeHtml(err.message) + '</span>';
      }
    }
  }

  function renderSignalStrip(data) {
    const sig = data.signal;
    const ind = (sig && sig.indicators) || {};
    const m = sig ? (SIGNAL_MAP[sig.action] || SIGNAL_MAP.hold) : SIGNAL_MAP.hold;
    const chips = [];
    if (ind.rsi != null) chips.push('<span class="ind-chip">RSI <b>' + nf0.format(ind.rsi) + '</b></span>');
    if (ind.ema_fast != null && ind.ema_slow != null) {
      const up = Number(ind.ema_fast) >= Number(ind.ema_slow);
      chips.push('<span class="ind-chip">EMA <b class="' + (up ? 'pos' : 'neg') + '">' + (up ? 'alta' : 'baixa') + '</b></span>');
    }
    if (ind.atr != null) chips.push('<span class="ind-chip">ATR <b>' + fmtPrice(ind.atr) + '</b></span>');
    if (sig) chips.push('<span class="ind-chip">Confiança <b>' + Math.round(sig.score || 0) + '</b></span>');
    $('#signalStrip').innerHTML =
      '<span class="signal-badge ' + m[1] + '">' + m[0] + '</span>' +
      '<span class="signal-reason">' + escapeHtml(sig ? sig.reason : 'Sem análise disponível') + '</span>' +
      '<div class="ind-chips">' + chips.join('') + '</div>';
  }

  /* ---------------------------------------------------------------- buying */
  function openBuy(symbol) {
    const snap = S.snap;
    if (!snap) return;
    const w = (snap.watchlist || []).find((x) => x.symbol === symbol) || {};
    const cash = Number(snap.account.cash || 0);
    const price = w.price || 0;
    const suggested = Math.max(5, Math.min(cash, Math.round((cash * 0.1) * 100) / 100));
    openModal({
      title: 'Comprar ' + symbol,
      bodyHTML:
        '<div class="modal-kv"><span>Preço de mercado</span><b>' + fmtPrice(price) + ' USDT</b></div>' +
        '<div class="modal-kv"><span>Disponível</span><b>' + money(cash) + ' USDT</b></div>' +
        '<label class="field"><span>Valor da ordem (USDT)</span>' +
        '<input type="number" id="buyAmount" min="1" step="1" value="' + suggested + '" /></label>' +
        '<div class="quick-amounts" style="display:flex;gap:6px;margin-top:8px">' +
        [10, 25, 50, 100].map((v) => '<button class="mini-btn" data-amount="' + v + '">' + v + '</button>').join('') +
        '<button class="mini-btn" data-amount="all">Máx</button></div>' +
        '<p class="hint" style="margin-top:12px">Ordem a mercado no modo ' +
        (snap.mode === 'real' ? '<b>REAL</b>' : 'simulado') + '. Stop e alvo são definidos automaticamente.</p>',
      onMount: () => {
        $$('#modalBody [data-amount]').forEach((b) => {
          b.onclick = () => {
            $('#buyAmount').value = b.dataset.amount === 'all' ? Math.floor(cash * 100) / 100 : b.dataset.amount;
          };
        });
      },
      actions: [
        { label: 'Cancelar', cls: 'ghost', onClick: closeModal },
        {
          label: 'Comprar', cls: 'primary',
          onClick: async (btn) => {
            btn.disabled = true;
            try {
              const amount = Number($('#buyAmount').value);
              if (!(amount > 0)) throw new Error('Informe um valor válido');
              await api('/api/trade/manual', { method: 'POST', body: { symbol, side: 'buy', quote_amount: amount } });
              closeModal();
              toast('Compra de ' + money(amount) + ' USDT em ' + symbol + ' enviada.', 'ok');
              refreshState(true);
            } catch (err) { toast(err.message, 'err'); btn.disabled = false; }
          },
        },
      ],
    });
  }

  function openClose(id) {
    const snap = S.snap;
    const pos = (snap.positions || []).find((p) => p.id === id);
    if (!pos) return;
    confirmModal({
      title: 'Fechar ' + pos.symbol,
      message: 'Vender a posição inteira a mercado?<br><br>' +
        '<span class="modal-kv"><span>Quantidade</span><b>' + money4(pos.qty) + '</b></span>' +
        '<span class="modal-kv"><span>PnL estimado</span><b class="' + pnlClass(pos.pnl) + '">' + signed(pos.pnl) + ' USDT (' + pct(pos.pnl_pct) + ')</b></span>',
      confirmLabel: 'Vender agora',
      cls: 'danger',
      onConfirm: async () => {
        await api('/api/positions/' + id + '/close', { method: 'POST', body: { reason: 'Fechamento manual' } });
        toast('Posição fechada.', 'ok');
        refreshState(true);
      },
    });
  }

  /* ------------------------------------------------------------- engine */
  async function toggleEngine() {
    const running = S.snap && S.snap.engine.running;
    const btns = [$('#toggleEngineBtn'), $('#robotToggleBtn')].filter(Boolean);
    btns.forEach((b) => { b.disabled = true; });
    try {
      await api(running ? '/api/engine/stop' : '/api/engine/start', { method: 'POST' });
      toast(running ? 'Robô parado.' : 'Robô iniciado.', running ? 'warn' : 'ok');
      await refreshState(true);
    } catch (err) {
      toast(err.message, 'err', 6000);
    } finally { btns.forEach((b) => { b.disabled = false; }); }
  }

  function switchMode(mode) {
    if (S.snap && S.snap.mode === mode) return;
    if (mode === 'paper') {
      api('/api/mode', { method: 'POST', body: { mode: 'paper' } })
        .then(() => { toast('Modo simulador ativado.', 'ok'); refreshState(true); })
        .catch((err) => toast(err.message, 'err'));
      return;
    }
    openModal({
      title: 'Ativar modo REAL',
      bodyHTML:
        '<div class="warn" style="margin-bottom:12px"><svg viewBox="0 0 24 24"><path d="M12 9v5M12 17h.01"/><path d="M10.3 4.2 2.6 17.5A2 2 0 0 0 4.3 20.5h15.4a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0Z"/></svg><span>As ordens usarão saldo real da sua conta MEXC. O robô só opera se o trading real estiver ativado.</span></div>' +
        '<p>Digite <b>REAL</b> para confirmar a troca de modo:</p>' +
        '<label class="field"><input id="confirmReal" autocomplete="off" placeholder="REAL" /></label>',
      actions: [
        { label: 'Cancelar', cls: 'ghost', onClick: closeModal },
        {
          label: 'Ativar modo real', cls: 'danger',
          onClick: async (btn) => {
            if ($('#confirmReal').value.trim().toUpperCase() !== 'REAL') {
              toast('Digite REAL para confirmar.', 'warn');
              return;
            }
            btn.disabled = true;
            try {
              await api('/api/mode', { method: 'POST', body: { mode: 'real', confirm: 'REAL' } });
              closeModal();
              toast('Modo REAL ativado. O robô continua parado até você iniciar.', 'warn', 6000);
              refreshState(true);
            } catch (err) { toast(err.message, 'err'); btn.disabled = false; }
          },
        },
      ],
    });
  }

  /* ------------------------------------------------------------- backtest */
  async function runBacktest() {
    const btn = $('#runBacktestBtn');
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span> Executando…';
    const box = $('#btResults');
    box.innerHTML = '<div class="bt-empty">Buscando candles e simulando a estratégia…</div>';
    try {
      const payload = {
        symbol: $('#btSymbol').value.trim().toUpperCase(),
        interval: $('#btInterval').value,
        strategy: $('#btStrategy').value,
        bars: Number($('#btBars').value),
        initial_balance: Number($('#btBalance').value),
      };
      const res = await api('/api/backtest', { method: 'POST', body: payload });
      S.backtest = res;
      renderBacktest(res);
      toast('Backtest concluído: ' + pct(res.return_pct) + ' em ' + res.trades_count + ' trades.', res.return_pct >= 0 ? 'ok' : 'warn');
    } catch (err) {
      box.innerHTML = '<div class="bt-empty">Falha: ' + escapeHtml(err.message) + '</div>';
      toast(err.message, 'err', 6000);
    } finally {
      btn.disabled = false;
      btn.textContent = 'Executar backtest';
    }
  }

  function renderBacktest(r) {
    const box = $('#btResults');
    if (!r) { box.innerHTML = ''; return; }
    const metrics = [
      ['Retorno', pct(r.return_pct), pnlClass(r.return_pct)],
      ['Buy & hold', pct(r.buy_hold_pct), pnlClass(r.buy_hold_pct)],
      ['Drawdown máx.', '-' + nf2.format(r.max_drawdown_pct) + '%', 'neg'],
      ['Win rate', nf2.format(r.win_rate) + '%', ''],
      ['Trades', String(r.trades_count), ''],
      ['Profit factor', nf2.format(r.profit_factor), ''],
      ['Sharpe', nf2.format(r.sharpe), ''],
      ['Taxas pagas', money(r.fees_paid) + ' USDT', ''],
    ];
    const rows = (r.trades || []).slice(-40).reverse().map((t) =>
      '<tr><td class="muted">' + fmtDateTime(t.entry_ts) + '</td>' +
      '<td class="muted">' + fmtDateTime(t.exit_ts) + '</td>' +
      '<td class="num">' + fmtPrice(t.entry_price) + '</td>' +
      '<td class="num">' + fmtPrice(t.exit_price) + '</td>' +
      '<td class="num ' + pnlClass(t.pnl) + '">' + signed(t.pnl) + '</td>' +
      '<td class="num ' + pnlClass(t.pnl_pct) + '">' + pct(t.pnl_pct) + '</td>' +
      '<td class="muted">' + escapeHtml(t.reason) + '</td></tr>'
    ).join('');

    box.innerHTML =
      '<div class="card">' +
      '<div class="bt-head"><h2>' + escapeHtml(r.symbol) + ' · ' + escapeHtml(r.interval) + '</h2>' +
      '<span class="chip">' + escapeHtml(r.strategy_label || r.strategy) + '</span>' +
      '<span class="muted small">' + fmtDateTime(r.start) + ' → ' + fmtDateTime(r.end) + ' · ' + nf0.format(r.candles) + ' candles</span>' +
      '<span class="muted small" style="margin-left:auto">Capital ' + money(r.initial_balance) + ' → <b class="' + pnlClass(r.return_pct) + '">' + money(r.final_equity) + ' USDT</b></span></div>' +
      '<div class="bt-metrics" style="margin-top:14px">' +
      metrics.map((m) => '<div class="bt-metric"><span>' + m[0] + '</span><b class="' + m[2] + '">' + m[1] + '</b></div>').join('') +
      '</div>' +
      '<div class="chart-wrap tall" style="margin-top:16px"><canvas id="btEquityChart"></canvas></div>' +
      '</div>' +
      '<div class="card"><div class="card-head"><h2>Operações simuladas</h2><span class="chip">' + r.trades_count + ' trades</span></div>' +
      '<div class="table-wrap"><table class="table"><thead><tr><th>Entrada</th><th>Saída</th><th>Preço entrada</th><th>Preço saída</th><th>PnL</th><th>%</th><th>Motivo</th></tr></thead>' +
      '<tbody>' + (rows || '<tr class="empty-row"><td colspan="7">Nenhuma operação no período.</td></tr>') + '</tbody></table></div></div>';

    const curve = (r.equity_curve || []).map((p) => ({ ts: new Date(p.t).toISOString(), equity: p.equity }));
    if (curve.length > 1) window.Charts.equity($('#btEquityChart'), curve);
  }

  /* ----------------------------------------------------------------- logs */
  async function loadLogs(force) {
    if (!force && Date.now() - (S.logsLoaded || 0) < 8000) { renderLogs(); return; }
    S.logsLoaded = Date.now();
    try {
      const res = await api('/api/logs?limit=500');
      S.logs = res.logs || [];
      renderLogs();
    } catch (err) { /* silent */ }
  }

  function renderLogs() {
    const list = S.logs && S.logs.length ? S.logs : ((S.snap && S.snap.logs) || []);
    const filtered = S.logsFilter === 'all' ? list : list.filter((l) => l.level === S.logsFilter);
    const box = $('#logList');
    if (!filtered.length) { box.innerHTML = '<div class="empty">Nenhum log para este filtro.</div>'; return; }
    box.innerHTML = filtered.slice().reverse().map((l) =>
      '<div class="log-row"><span class="ts">' + fmtDateTime(l.ts) + '</span>' +
      '<span class="lvl ' + escapeHtml(l.level) + '">' + escapeHtml(l.level) + '</span>' +
      '<span class="msg">' + escapeHtml(l.message) + '</span></div>'
    ).join('');
  }

  /* --------------------------------------------------------------- setup */
  async function loadConfig() {
    try {
      const res = await api('/api/config');
      S.strategies = res.strategies || [];
      S.timeframes = res.timeframes || [];
      $('#setStrategy').innerHTML = S.strategies.map((s) => '<option value="' + s.id + '">' + s.label + '</option>').join('');
      $('#btStrategy').innerHTML = S.strategies.map((s) => '<option value="' + s.id + '">' + s.label + '</option>').join('');
      $('#setStrategy').onchange = () => {
        updateStrategyDesc();
        const strat = S.snap && S.snap.config.strategy;
        if (strat && strat.name !== $('#setStrategy').value) {
          // show current stored params until saved; keeps the form coherent
          S.paramsKey = '';
          buildParams(strat.params);
        }
      };
    } catch (err) {
      toast('Falha ao carregar configurações: ' + err.message, 'err');
    }
  }

  function bindEvents() {
    $$('.nav-item').forEach((b) => b.addEventListener('click', () => goPage(b.dataset.page)));
    $$('[data-goto]').forEach((b) => b.addEventListener('click', () => goPage(b.dataset.goto)));
    $('#menuBtn').addEventListener('click', () => $('#sidebar').classList.toggle('open'));

    $$('#modeSwitch button').forEach((b) => b.addEventListener('click', () => switchMode(b.dataset.mode)));

    $('#toggleEngineBtn').addEventListener('click', toggleEngine);
    $('#robotToggleBtn').addEventListener('click', toggleEngine);
    $('#refreshBtn').addEventListener('click', async () => {
      await refreshState(true);
      loadChart(true);
      if (S.page === 'logs') loadLogs(true);
      toast('Dados atualizados.', 'ok');
    });

    $('#chartSymbol').addEventListener('change', (e) => selectSymbol(e.target.value));
    $$('#tfGroup button').forEach((b) => b.addEventListener('click', () => {
      S.interval = b.dataset.tf;
      localStorage.setItem('rt_interval', S.interval);
      $$('#tfGroup button').forEach((x) => x.classList.toggle('active', x === b));
      loadChart(true);
    }));

    $('#saveRobotBtn').addEventListener('click', saveRobot);
    $('#saveQuickProfileBtn').addEventListener('click', applyQuickProfile);
    $('#balancedProfileBtn').addEventListener('click', applyBalancedProfile);
    $('#topPairsBtn').addEventListener('click', suggestTopPairs);
    $('#saveRiskBtn').addEventListener('click', saveRisk);
    ['#setMaxPositions', '#setCapital', '#setMinQuote', '#setMaxQuote', '#setMaxPosPct']
      .forEach((sel) => {
        const el = $(sel);
        if (el) el.addEventListener('input', updatePositionCapacity);
      });
    $('#saveParamsBtn').addEventListener('click', saveParams);
    $('#saveApiBtn').addEventListener('click', saveApi);
    $('#testApiBtn').addEventListener('click', testApi);
    $('#resetPaperBtn').addEventListener('click', resetPaper);
    $('#runBacktestBtn').addEventListener('click', runBacktest);

    $('#addSymbolBtn').addEventListener('click', addSymbol);
    $('#clearLogsBtn').addEventListener('click', async () => {
      try {
        await api('/api/logs', { method: 'DELETE' });
        S.logs = [];
        renderLogs();
        toast('Logs limpos.', 'ok');
      } catch (err) { toast(err.message, 'err'); }
    });
    $('#logFilter').addEventListener('change', (e) => { S.logsFilter = e.target.value; renderLogs(); });

    $('#modalClose').addEventListener('click', closeModal);
    $('#modal').addEventListener('click', (e) => { if (e.target.id === 'modal') closeModal(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeModal(); });
  }

  function addSymbol() {
    openModal({
      title: 'Adicionar par à watchlist',
      bodyHTML:
        '<label class="field"><span>Par (USDT)</span><input id="newSymbol" placeholder="EX: PEPEUSDT" spellcheck="false" style="text-transform:uppercase" /></label>' +
        '<p class="hint">O par precisa existir na MEXC e ser cotado em USDT.</p>',
      actions: [
        { label: 'Cancelar', cls: 'ghost', onClick: closeModal },
        {
          label: 'Adicionar', cls: 'primary',
          onClick: async (btn) => {
            const sym = ($('#newSymbol').value || '').trim().toUpperCase();
            if (!/^[A-Z0-9]{4,24}$/.test(sym) || !sym.endsWith('USDT')) {
              toast('Informe um par válido terminado em USDT.', 'warn');
              return;
            }
            btn.disabled = true;
            try {
              const uni = (S.snap.config.engine.universe || []).slice();
              if (!uni.includes(sym)) uni.push(sym);
              await api('/api/settings', { method: 'PUT', body: { engine: { universe: uni } } });
              closeModal();
              S.robotFilled = false;
              S.symSig = '';
              await refreshState(true);
              selectSymbol(sym);
              toast(sym + ' adicionado.', 'ok');
            } catch (err) { toast(err.message, 'err'); btn.disabled = false; }
          },
        },
      ],
    });
  }

  /* ---------------------------------------------------------------- ws */
  function connectWS() {
    if (S.ws && S.ws.readyState <= 1) return;
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    let ws;
    try { ws = new WebSocket(proto + '://' + location.host + '/ws'); }
    catch (e) { setConn(false); setTimeout(connectWS, 3000); return; }
    S.ws = ws;
    ws.onopen = () => setConn(true);
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'snapshot' && msg.data) applySnapshot(msg.data);
      } catch (e) { /* ignore */ }
    };
    ws.onclose = () => { setConn(false); S.ws = null; setTimeout(connectWS, 3000); };
    ws.onerror = () => { try { ws.close(); } catch (e) { /* ignore */ } };
  }

  /* --------------------------------------------------------------- init */
  async function init() {
    bindEvents();
    $$('#tfGroup button').forEach((b) => b.classList.toggle('active', b.dataset.tf === S.interval));
    await loadConfig();
    await refreshState(true);
    if (S.snap && S.snap.engine.running) S.robotFilled = false;
    fillRobot(true);
    fillSettings(true);
    selectSymbol(S.symbol);
    loadChart(true);
    connectWS();
    syncSymbolOptions();

    setInterval(() => {
      if (!S.wsConnected) refreshState(false);
    }, 15000);
    setInterval(() => {
      if (document.visibilityState !== 'hidden') loadChart(false);
    }, 25000);
    setInterval(() => {
      if (S.page === 'logs') loadLogs(false);
    }, 20000);
  }

  document.addEventListener('DOMContentLoaded', init);
})();
