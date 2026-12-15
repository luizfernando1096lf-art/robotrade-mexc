/* Canvas charts: equity curve + candlestick market chart (no dependencies). */
(function () {
  'use strict';

  const C = {
    grid: 'rgba(255,255,255,0.045)',
    axis: '#66748a',
    text: '#aab6c8',
    accent: '#5b9bff',
    green: '#16c784',
    red: '#f04a5a',
    amber: '#f3a83b',
    purple: '#9d7bff',
    line: 'rgba(255,255,255,0.06)',
  };
  const charts = new WeakMap();
  const FONT = '10.5px ui-monospace, "Cascadia Mono", Consolas, monospace';

  function setup(canvas) {
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const W = Math.max(10, rect.width);
    const H = Math.max(10, rect.height);
    if (canvas.width !== Math.floor(W * dpr) || canvas.height !== Math.floor(H * dpr)) {
      canvas.width = Math.floor(W * dpr);
      canvas.height = Math.floor(H * dpr);
    }
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    return { ctx, W, H };
  }

  function fmtPrice(v) {
    if (!isFinite(v)) return '—';
    const a = Math.abs(v);
    let d = 2;
    if (a < 0.0001) d = 8;
    else if (a < 0.01) d = 6;
    else if (a < 1) d = 5;
    else if (a < 100) d = 3;
    return v.toLocaleString('pt-BR', { minimumFractionDigits: d, maximumFractionDigits: d });
  }

  function fmtAxis(v) {
    const a = Math.abs(v);
    if (a >= 1_000_000) return (v / 1_000_000).toFixed(1) + 'M';
    if (a >= 10_000) return (v / 1000).toFixed(0) + 'k';
    if (a >= 1000) return (v / 1000).toFixed(1) + 'k';
    if (a >= 10) return v.toFixed(0);
    if (a >= 1) return v.toFixed(2);
    return v.toFixed(4);
  }

  function fmtAxisSpan(v, span) {
    if (!isFinite(v)) return '—';
    if (span >= 1000) return fmtAxis(v);
    const d = span >= 100 ? 0 : span >= 10 ? 1 : 2;
    return v.toFixed(d);
  }

  function fmtTs(ms, withDate) {
    const d = new Date(ms);
    const dd = String(d.getDate()).padStart(2, '0');
    const mm = String(d.getMonth() + 1).padStart(2, '0');
    const hh = String(d.getHours()).padStart(2, '0');
    const mi = String(d.getMinutes()).padStart(2, '0');
    return withDate ? dd + '/' + mm + ' ' + hh + ':' + mi : hh + ':' + mi;
  }

  function ensureTip(canvas, custom) {
    if (custom) return custom;
    const wrap = canvas.parentElement;
    let tip = wrap.querySelector('.chart-tip');
    if (!tip) {
      tip = document.createElement('div');
      tip.className = 'chart-tip';
      wrap.appendChild(tip);
    }
    return tip;
  }

  function mount(canvas, renderer, tipEl) {
    const tip = ensureTip(canvas, tipEl);
    const entry = { renderer, tip, hover: null, data: null };
    charts.set(canvas, entry);

    if (!canvas._chartBound) {
      canvas._chartBound = true;
      const onMove = (ev) => {
        const st = charts.get(canvas);
        if (!st || !st.data) return;
        const rect = canvas.getBoundingClientRect();
        st.hover = { x: ev.clientX - rect.left, y: ev.clientY - rect.top };
        st.draw();
      };
      const onLeave = () => {
        const st = charts.get(canvas);
        if (!st) return;
        st.hover = null;
        st.tip.classList.remove('show');
        st.draw();
      };
      canvas.addEventListener('mousemove', onMove);
      canvas.addEventListener('mouseleave', onLeave);
    }

    const st = charts.get(canvas);
    st.draw = () => renderer(canvas, st);
    if (canvas._ro) canvas._ro.disconnect();
    canvas._ro = new ResizeObserver(() => {
      if (st.data) st.draw();
    });
    canvas._ro.observe(canvas.parentElement);
    st.draw();
  }

  function empty(canvas, ctx, W, H, message) {
    ctx.fillStyle = C.axis;
    ctx.font = FONT;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(message, W / 2, H / 2);
  }

  /* ------------------------------------------------------------- equity */
  function equity(canvas, points) {
    mount(canvas, (cv, st) => {
      const { ctx, W, H } = setup(cv);
      points = points || [];
      st.data = points.length >= 2 ? points : null;
      if (!st.data) {
        st.tip.classList.remove('show');
        empty(cv, ctx, W, H, 'Aguardando histórico de patrimônio…');
        return;
      }
      const pad = { l: 2, r: 64, t: 12, b: 20 };
      const pw = W - pad.l - pad.r;
      const ph = H - pad.t - pad.b;
      const vals = points.map((p) => p.equity);
      let min = Math.min.apply(null, vals);
      let max = Math.max.apply(null, vals);
      if (max - min < 1e-9) { max += 1; min -= 1; }
      const range = max - min;
      min -= range * 0.1;
      max += range * 0.1;
      const X = (i) => pad.l + (i / (points.length - 1)) * pw;
      const Y = (v) => pad.t + ((max - v) / (max - min)) * ph;

      ctx.font = FONT;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      for (let g = 0; g <= 4; g++) {
        const v = min + ((max - min) / 4) * g;
        const y = Math.round(Y(v)) + 0.5;
        ctx.strokeStyle = C.grid;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(pad.l, y);
        ctx.lineTo(pad.l + pw, y);
        ctx.stroke();
        ctx.fillStyle = C.axis;
        ctx.fillText(fmtAxisSpan(v, max - min), pad.l + pw + 8, y);
      }

      const grad = ctx.createLinearGradient(0, pad.t, 0, pad.t + ph);
      grad.addColorStop(0, 'rgba(91, 155, 255, 0.26)');
      grad.addColorStop(0.6, 'rgba(91, 155, 255, 0.06)');
      grad.addColorStop(1, 'rgba(91, 155, 255, 0)');

      ctx.beginPath();
      ctx.moveTo(X(0), Y(vals[0]));
      for (let i = 1; i < points.length; i++) ctx.lineTo(X(i), Y(vals[i]));
      ctx.lineTo(X(points.length - 1), pad.t + ph);
      ctx.lineTo(X(0), pad.t + ph);
      ctx.closePath();
      ctx.fillStyle = grad;
      ctx.fill();

      ctx.beginPath();
      ctx.moveTo(X(0), Y(vals[0]));
      for (let i = 1; i < points.length; i++) ctx.lineTo(X(i), Y(vals[i]));
      ctx.strokeStyle = C.accent;
      ctx.lineWidth = 1.9;
      ctx.lineJoin = 'round';
      ctx.stroke();

      const lastX = X(points.length - 1);
      const lastY = Y(vals[vals.length - 1]);
      ctx.beginPath();
      ctx.arc(lastX, lastY, 4.5, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(91,155,255,0.22)';
      ctx.fill();
      ctx.beginPath();
      ctx.arc(lastX, lastY, 2.4, 0, Math.PI * 2);
      ctx.fillStyle = '#cfe0ff';
      ctx.fill();

      const idxs = [0, Math.floor((points.length - 1) / 2), points.length - 1];
      ctx.fillStyle = C.axis;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'top';
      idxs.forEach((i, n) => {
        const p = points[i];
        if (!p) return;
        ctx.textAlign = n === 0 ? 'left' : n === idxs.length - 1 ? 'right' : 'center';
        ctx.fillText(fmtTs(p.ts ? Date.parse(p.ts) : p.t, true), X(i), H - 13);
      });

      if (!st.hover) { st.tip.classList.remove('show'); return; }
      const mx = Math.max(pad.l, Math.min(pad.l + pw, st.hover.x));
      const idx = Math.round(((mx - pad.l) / pw) * (points.length - 1));
      const p = points[Math.max(0, Math.min(points.length - 1, idx))];
      const px = X(idx);
      const py = Y(p.equity);
      ctx.strokeStyle = 'rgba(255,255,255,0.18)';
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(px, pad.t);
      ctx.lineTo(px, pad.t + ph);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.beginPath();
      ctx.arc(px, py, 3.2, 0, Math.PI * 2);
      ctx.fillStyle = '#e9eff8';
      ctx.fill();

      const ts = p.ts ? Date.parse(p.ts) : p.t;
      st.tip.innerHTML =
        '<div class="tt-title">' + fmtTs(ts, true) + '</div>' +
        '<div class="tt-row"><span>Patrimônio</span><span>' + fmtPrice(p.equity) + ' USDT</span></div>';
      st.tip.classList.add('show');
      const tw = 152;
      const left = Math.min(W - tw - 6, Math.max(6, px - tw / 2));
      st.tip.style.left = left + 'px';
      st.tip.style.top = Math.max(4, Math.min(H - 54, py - 56)) + 'px';
    }, document.getElementById('equityTip'));
  }

  /* -------------------------------------------------------------- price */
  function price(canvas, payload, tipEl) {
    mount(canvas, (cv, st) => {
      const { ctx, W, H } = setup(cv);
      const all = (payload && payload.candles) || [];
      st.data = all.length ? payload : null;
      if (!all.length) {
        st.tip.classList.remove('show');
        empty(cv, ctx, W, H, 'Carregando candles da MEXC…');
        return;
      }
      const pad = { l: 4, r: 62, t: 10, b: 20 };
      const volH = Math.max(30, Math.floor(H * 0.16));
      const pw = W - pad.l - pad.r;
      const ph = H - pad.t - pad.b - volH - 8;
      const step = pw / Math.max(1, Math.min(all.length, Math.floor(pw / 5)));
      const visible = Math.min(all.length, Math.max(20, Math.floor(pw / 5)));
      const start = all.length - visible;
      const bars = all.slice(start);
      const ov = payload.overlays || {};

      let min = Infinity, max = -Infinity, volMax = 0;
      bars.forEach((b) => {
        if (b.l < min) min = b.l;
        if (b.h > max) max = b.h;
        if (b.v > volMax) volMax = b.v;
      });
      ['ema_fast', 'ema_slow', 'ema_trend'].forEach((k) => {
        const arr = ov[k];
        if (!arr) return;
        for (let i = start; i < all.length; i++) {
          const v = arr[i];
          if (v != null && isFinite(v)) {
            if (v < min) min = v;
            if (v > max) max = v;
          }
        }
      });
      if (!isFinite(min) || !isFinite(max) || max <= min) return;
      const padR = (max - min) * 0.06;
      min -= padR;
      max += padR;

      const X = (i) => pad.l + (i - start + 0.5) * step;
      const Y = (v) => pad.t + ((max - v) / (max - min)) * ph;
      const volTop = pad.t + ph + 10;
      const volBottom = H - pad.b;
      const VY = (v) => volBottom - (volMax ? (v / volMax) * (volBottom - volTop) : 0);

      ctx.font = FONT;
      for (let g = 0; g <= 4; g++) {
        const v = min + ((max - min) / 4) * g;
        const y = Math.round(Y(v)) + 0.5;
        ctx.strokeStyle = C.grid;
        ctx.beginPath();
        ctx.moveTo(pad.l, y);
        ctx.lineTo(pad.l + pw, y);
        ctx.stroke();
        ctx.fillStyle = C.axis;
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        ctx.fillText(fmtAxis(v), pad.l + pw + 7, y);
      }

      const bodyW = Math.max(1.2, Math.min(12, step * 0.64));
      const up = C.green, down = C.red;
      bars.forEach((b, k) => {
        const i = start + k;
        const x = X(i);
        const color = b.c >= b.o ? up : down;
        ctx.strokeStyle = color;
        ctx.fillStyle = color;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(x, Y(b.h));
        ctx.lineTo(x, Y(b.l));
        ctx.stroke();
        const top = Y(Math.max(b.o, b.c));
        const bot = Y(Math.min(b.o, b.c));
        const hgt = Math.max(1, bot - top);
        if (b.c >= b.o) {
          ctx.fillRect(x - bodyW / 2, top, bodyW, hgt);
        } else {
          ctx.fillRect(x - bodyW / 2, top, bodyW, hgt);
        }
        const vh = volBottom - VY(b.v);
        ctx.fillStyle = b.c >= b.o ? 'rgba(22,199,132,0.28)' : 'rgba(240,74,90,0.26)';
        ctx.fillRect(x - bodyW / 2, VY(b.v), bodyW, Math.max(1, vh));
      });

      const lines = [
        ['ema_trend', 'rgba(157,123,255,0.55)', 1],
        ['ema_slow', 'rgba(243,168,59,0.85)', 1.2],
        ['ema_fast', 'rgba(91,155,255,0.95)', 1.25],
      ];
      lines.forEach(([key, color, lw]) => {
        const arr = ov[key];
        if (!arr) return;
        ctx.beginPath();
        let started = false;
        for (let i = start; i < all.length; i++) {
          const v = arr[i];
          if (v == null || !isFinite(v)) { started = false; continue; }
          const x = X(i), y = Y(v);
          if (!started) { ctx.moveTo(x, y); started = true; }
          else ctx.lineTo(x, y);
        }
        ctx.strokeStyle = color;
        ctx.lineWidth = lw;
        ctx.stroke();
      });

      const last = all[all.length - 1];
      const lastY = Y(last.c);
      ctx.strokeStyle = last.c >= last.o ? 'rgba(22,199,132,0.45)' : 'rgba(240,74,90,0.45)';
      ctx.setLineDash([4, 4]);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(pad.l, lastY);
      ctx.lineTo(pad.l + pw, lastY);
      ctx.stroke();
      ctx.setLineDash([]);
      const label = fmtPrice(last.c);
      ctx.font = '10px ui-monospace, Consolas, monospace';
      const tw2 = ctx.measureText(label).width + 12;
      ctx.fillStyle = last.c >= last.o ? 'rgba(22,199,132,0.18)' : 'rgba(240,74,90,0.18)';
      ctx.fillRect(pad.l + pw + 4, lastY - 9, tw2, 18);
      ctx.fillStyle = last.c >= last.o ? '#7fe8c2' : '#ffa2ab';
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillText(label, pad.l + pw + 10, lastY);

      ctx.fillStyle = C.axis;
      ctx.textBaseline = 'top';
      const ticks = 4;
      for (let t = 0; t <= ticks; t++) {
        const idx = Math.min(all.length - 1, Math.round(start + ((all.length - 1 - start) / ticks) * t));
        const x = X(idx);
        ctx.textAlign = t === 0 ? 'left' : t === ticks ? 'right' : 'center';
        ctx.fillText(fmtTs(all[idx].t, true), Math.max(pad.l, Math.min(pad.l + pw, x)), H - 13);
      }

      if (!st.hover) { st.tip.classList.remove('show'); return; }
      const mx = Math.max(pad.l, Math.min(pad.l + pw, st.hover.x));
      let idx = Math.floor((mx - pad.l) / step) + start;
      idx = Math.max(start, Math.min(all.length - 1, idx));
      const bar = all[idx];
      const bx = X(idx);
      ctx.strokeStyle = 'rgba(255,255,255,0.2)';
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(bx, pad.t);
      ctx.lineTo(bx, H - pad.b);
      ctx.stroke();
      ctx.setLineDash([]);

      const e1 = ov.ema_fast ? ov.ema_fast[idx] : null;
      const e2 = ov.ema_slow ? ov.ema_slow[idx] : null;
      const chg = ((bar.c - bar.o) / bar.o) * 100;
      st.tip.innerHTML =
        '<div class="tt-title">' + payload.symbol + ' · ' + payload.interval + '</div>' +
        '<div class="tt-row"><span>' + fmtTs(bar.t, true) + '</span><span class="' + (chg >= 0 ? 'pos' : 'neg') + '">' + (chg >= 0 ? '+' : '') + chg.toFixed(2) + '%</span></div>' +
        '<div class="tt-row"><span>Abertura</span><span>' + fmtPrice(bar.o) + '</span></div>' +
        '<div class="tt-row"><span>Máxima</span><span>' + fmtPrice(bar.h) + '</span></div>' +
        '<div class="tt-row"><span>Mínima</span><span>' + fmtPrice(bar.l) + '</span></div>' +
        '<div class="tt-row"><span>Fechamento</span><span>' + fmtPrice(bar.c) + '</span></div>' +
        '<div class="tt-row"><span>Volume</span><span>' + fmtAxis(bar.v) + '</span></div>' +
        (e1 != null ? '<div class="tt-row"><span>EMA rápida</span><span>' + fmtPrice(e1) + '</span></div>' : '') +
        (e2 != null ? '<div class="tt-row"><span>EMA lenta</span><span>' + fmtPrice(e2) + '</span></div>' : '');
      st.tip.classList.add('show');
      const tw = 168;
      let left = bx + 14;
      if (left + tw > W - 4) left = bx - tw - 14;
      st.tip.style.left = Math.max(4, left) + 'px';
      st.tip.style.top = Math.max(4, Math.min(H - 190, st.hover.y - 20)) + 'px';
    }, tipEl);
  }

  window.Charts = { equity, price, fmtPrice, fmtTs };
})();
