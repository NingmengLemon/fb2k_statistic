(() => {
  const DATA = JSON.parse(document.getElementById("report-data").textContent);
  const COVERS = DATA.covers || {};
  const OV = DATA.overview;
  const tip = document.getElementById("chart-tip");

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function coverObj(cid) {
    return cid && COVERS[cid] ? COVERS[cid] : null;
  }

  function coverHtml(cid, title, cls = "") {
    const c = coverObj(cid);
    if (c) {
      return `<div class="cover-box ${cls}"><img src="${c.uri}" alt="${esc(title)}" loading="lazy" /></div>`;
    }
    const ch = (title || "♪").trim().slice(0, 1).toUpperCase();
    return `<div class="cover-box ${cls}"><div class="cover-fallback">${esc(ch)}</div></div>`;
  }

  function setAmbientFromCover(cid) {
    const c = coverObj(cid);
    if (!c) return;
    document.documentElement.style.setProperty("--ambient-glow", c.glow);
    document.documentElement.style.setProperty("--ambient-accent", c.accent);
  }

  function showTip(evt, html) {
    tip.innerHTML = html;
    tip.classList.add("show");
    moveTip(evt);
  }
  function moveTip(evt) {
    const pad = 16;
    const w = tip.offsetWidth || 240;
    const h = tip.offsetHeight || 80;
    let x = evt.clientX + pad;
    let y = evt.clientY + pad;
    if (x + w > window.innerWidth - 10) x = evt.clientX - w - pad;
    if (y + h > window.innerHeight - 10) y = evt.clientY - h - pad;
    tip.style.left = Math.max(8, x) + "px";
    tip.style.top = Math.max(8, y) + "px";
  }
  function hideTip() { tip.classList.remove("show"); }

  // Initialize ambient color with signature song cover
  setAmbientFromCover(DATA.track_spotlights.signature.cover);

  // Theme Toggle
  const btnTheme = document.getElementById("btn-theme");
  btnTheme.addEventListener("click", () => {
    const html = document.documentElement;
    const next = html.getAttribute("data-theme") === "dark" ? "paper" : "dark";
    html.setAttribute("data-theme", next);
    btnTheme.textContent = next === "dark" ? "纸本模式" : "暗房模式";
  });

  // -------------------------------------------------------------------------
  // 01. OVERVIEW, COVER MOSAIC & PALETTE DNA
  // -------------------------------------------------------------------------
  document.getElementById("hero-lead").textContent =
    `从 ${OV.window_start} 到 ${OV.window_end}，在 ${OV.window_days} 天里的 ${OV.active_days} 天都有声音作伴。` +
    `电脑端与手机端累计记录 ${OV.total_plays.toLocaleString()} 次聆听，最长的连续听歌纪录达到 ${OV.longest_streak} 天。`;

  const kpis = [
    { val: OV.union_hours.toFixed(1), unit: "小时", label: "真实听歌时长（时间并集）", sub: `双端累计 ${OV.cumulative_hours.toFixed(1)} h` },
    { val: OV.active_days, unit: `/${OV.window_days} 天`, label: "有音乐陪伴的天数", sub: `日均 ${OV.daily_avg_hours} h` },
    { val: OV.longest_streak, unit: "天", label: "最长连续不断档", sub: `${OV.longest_streak_start.slice(5)} → ${OV.longest_streak_end.slice(5)}` },
    { val: OV.unique_tracks.toLocaleString(), unit: "首", label: "听过的独立曲目", sub: `${OV.total_plays.toLocaleString()} 次聆听` },
    { val: OV.unique_artists.toLocaleString(), unit: "位", label: "相遇的音乐人", sub: `涵盖 ${OV.unique_albums.toLocaleString()} 张有效专辑` },
    { val: DATA.meta.covers_unique_embedded, unit: "张", label: "本地内嵌高清封面", sub: `已清洗无专辑占位名` },
  ];
  document.getElementById("kpi-grid").innerHTML = kpis.map(k => `
    <div class="kpi-box">
      <div class="kpi-val">${esc(k.val)}<small>${esc(k.unit)}</small></div>
      <div class="kpi-label">${esc(k.label)}</div>
      <div class="kpi-sub">${esc(k.sub)}</div>
    </div>
  `).join("");

  document.getElementById("hero-footnote").textContent =
    `口径说明：时间统一为 UTC+8；去重时间并集剔除了双端同时播放（${OV.cross_device_overlap_hours} h）与手机端分钟粒度内重叠（${OV.salt_minute_overlap_hours} h）。`;

  // Cover Mosaic
  const mosaicEl = document.getElementById("mosaic-grid");
  const inspEl = document.getElementById("mosaic-inspector");
  function renderInspector(item) {
    const c = coverObj(item.cover);
    inspEl.innerHTML = `
      ${coverHtml(item.cover, item.title)}
      <div class="mosaic-meta">
        <div class="mosaic-title">${esc(item.title)}</div>
        <div class="mosaic-artist">${esc(item.artist)}${item.album ? " · " + esc(item.album) : ""}</div>
        <div class="mono dim" style="font-size:11px;margin-top:2px;">${item.minutes} 分钟 · ${item.plays} 次 · ${item.days} 天</div>
      </div>
      ${c ? `<div class="swatch-chip"><span class="swatch-dot" style="background:${c.primary}"></span>${c.primary}</div>` : ""}
    `;
  }
  mosaicEl.innerHTML = DATA.cover_mosaic.map((item, idx) => {
    const c = coverObj(item.cover);
    return `<div class="mosaic-tile ${idx === 0 ? "selected" : ""}" data-idx="${idx}" style="--tile-accent:${c ? c.accent : "#e8b86d"}">
      <img src="${c.uri}" alt="${esc(item.title)}" loading="lazy" />
    </div>`;
  }).join("");
  if (DATA.cover_mosaic.length) renderInspector(DATA.cover_mosaic[0]);

  mosaicEl.addEventListener("click", (e) => {
    const tile = e.target.closest(".mosaic-tile");
    if (!tile) return;
    mosaicEl.querySelectorAll(".mosaic-tile.selected").forEach(el => el.classList.remove("selected"));
    tile.classList.add("selected");
    const item = DATA.cover_mosaic[Number(tile.dataset.idx)];
    renderInspector(item);
    setAmbientFromCover(item.cover);
  });

  // Palette DNA
  const palBar = document.getElementById("palette-bar");
  const palLeg = document.getElementById("palette-legend");
  palBar.innerHTML = DATA.palette_dna.map((p, i) => `
    <div class="palette-seg" data-pidx="${i}" style="flex:${Math.max(6, p.share)};background:${p.hex};" title="${esc(p.label)} ${p.share}%">
      <span>${p.share >= 9 ? esc(p.label) + " " + p.share + "%" : p.share + "%"}</span>
    </div>
  `).join("");
  palLeg.innerHTML = DATA.palette_dna.map((p, i) => {
    const c = coverObj(p.cover);
    return `
      <div class="palette-item" data-pidx="${i}">
        ${c ? `<img src="${c.uri}" alt="${esc(p.sample_title)}" />` : ""}
        <div class="palette-item-txt">
          <div class="palette-item-name">
            <span class="swatch-dot" style="background:${p.hex}"></span>
            <span>${esc(p.label)}</span>
            <span class="mono muted" style="font-weight:400;margin-left:auto;">${p.share}%</span>
          </div>
          <div class="palette-item-sub">${esc(p.sample_title)}</div>
        </div>
      </div>
    `;
  }).join("");
  const onPalettePick = (e) => {
    const el = e.target.closest("[data-pidx]");
    if (!el) return;
    const p = DATA.palette_dna[Number(el.dataset.pidx)];
    if (p) setAmbientFromCover(p.cover);
  };
  palBar.addEventListener("click", onPalettePick);
  palLeg.addEventListener("click", onPalettePick);

  // -------------------------------------------------------------------------
  // 02. DEVICES, DUAL TIDE SVG & CALENDAR HEATMAP
  // -------------------------------------------------------------------------
  const fb = DATA.devices.fb2k;
  const sa = DATA.devices.salt;
  const sumDev = (fb.hours + sa.hours) || 1;
  const pcPct = (fb.hours / sumDev * 100).toFixed(1);
  const mobPct = (sa.hours / sumDev * 100).toFixed(1);
  document.getElementById("device-summary-card").innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:baseline;">
      <div class="serif" style="font-size:19px;font-weight:600;">桌面 × 随身双端分工</div>
      <div class="mono muted" style="font-size:12px;">累计 ${OV.cumulative_hours} h / 并集 ${OV.union_hours} h</div>
    </div>
    <div class="device-split-bar">
      <div class="device-split-pc" style="width:${pcPct}%"></div>
      <div class="device-split-mobile" style="width:${mobPct}%"></div>
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:16px;">
      <div class="card-flat" style="border-color:color-mix(in srgb,var(--pc) 35%,var(--border))">
        <div class="badge badge-pc">PC · ${pcPct}%</div>
        <div class="mono" style="font-size:26px;font-weight:700;margin-top:8px;">${fb.hours}<small style="font-size:12px;color:var(--text-muted)"> h</small></div>
        <div class="muted" style="font-size:12px;margin-top:4px;">${fb.plays.toLocaleString()} 片段 · ${fb.days} 天 · ${fb.tracks.toLocaleString()} 首</div>
        <div class="dim mono" style="font-size:11px;margin-top:4px;">${fb.start_date} ~ ${fb.end_date}</div>
      </div>
      <div class="card-flat" style="border-color:color-mix(in srgb,var(--mobile) 35%,var(--border))">
        <div class="badge badge-mobile">MOBILE · ${mobPct}%</div>
        <div class="mono" style="font-size:26px;font-weight:700;margin-top:8px;">${sa.hours}<small style="font-size:12px;color:var(--text-muted)"> h</small></div>
        <div class="muted" style="font-size:12px;margin-top:4px;">${sa.plays.toLocaleString()} 次 · ${sa.days} 天 · ${sa.tracks.toLocaleString()} 首</div>
        <div class="dim mono" style="font-size:11px;margin-top:4px;">${sa.start_date} ~ ${sa.end_date}</div>
      </div>
    </div>
    <div class="muted" style="font-size:12px;margin-top:14px;">
      注：手机端 Salt Player 自 ${sa.start_date} 起录得数据（其中 ${sa.orphan_events} 条记录因原曲已移除手机仅计入时长）。
    </div>
  `;

  // 24h Dual Tide Mirror Chart
  (() => {
    const svg = document.getElementById("svg-dual-tide");
    const hFb = DATA.devices.hourly_fb;
    const hSa = DATA.devices.hourly_salt;
    const maxV = Math.max(...hFb, ...hSa, 1);
    const midY = 122;
    const maxH = 92;
    const padL = 26, padR = 14, colW = (600 - padL - padR) / 24;
    let out = `<line x1="${padL}" y1="${midY}" x2="${600 - padR}" y2="${midY}" stroke="var(--border-strong)" stroke-width="1"/>`;
    for (let h = 0; h < 24; h++) {
      const x = padL + h * colW + 3;
      const bw = colW - 6;
      const fh = (hFb[h] / maxV) * maxH;
      const sh = (hSa[h] / maxV) * maxH;
      out += `<g class="tide-col" data-h="${h}" style="cursor:pointer">
        <rect x="${x}" y="${midY - fh}" width="${bw}" height="${Math.max(1, fh)}" rx="3" fill="var(--pc)" opacity="0.88"/>
        <rect x="${x}" y="${midY + 2}" width="${bw}" height="${Math.max(1, sh)}" rx="3" fill="var(--mobile)" opacity="0.88"/>
        <rect x="${x - 2}" y="16" width="${bw + 4}" height="206" fill="transparent"/>
        ${h % 3 === 0 ? `<text x="${x + bw / 2}" y="234" text-anchor="middle" fill="var(--text-dim)" font-size="10" font-family="var(--font-mono)">${String(h).padStart(2, "0")}</text>` : ""}
      </g>`;
    }
    svg.innerHTML = out;
    svg.addEventListener("mousemove", (e) => {
      const g = e.target.closest(".tide-col");
      if (!g) return hideTip();
      const h = Number(g.dataset.h);
      showTip(e, `
        <div class="mono" style="font-weight:700;margin-bottom:4px;">${String(h).padStart(2, "0")}:00 – ${String(h).padStart(2, "0")}:59</div>
        <div><span style="color:var(--pc)">●</span> 电脑端：<b>${hFb[h].toFixed(1)} h</b></div>
        <div><span style="color:var(--mobile)">●</span> 手机端：<b>${hSa[h].toFixed(1)} h</b></div>
        <div class="muted" style="margin-top:3px;">合计 ${(hFb[h] + hSa[h]).toFixed(1)} 小时</div>
      `);
    });
    svg.addEventListener("mouseleave", hideTip);
  })();

  // 365-Day Calendar Heatmap
  (() => {
    const svg = document.getElementById("svg-calendar");
    const days = DATA.calendar;
    const maxMin = Math.max(...days.map(d => d.min), 60);
    const cell = 13, gap = 3, step = cell + gap;
    const startPad = days.length ? days[0].wd : 0; // Mon=0..Sun=6
    const totalCols = Math.ceil((startPad + days.length) / 7);
    const leftPad = 32, topPad = 24;
    const width = leftPad + totalCols * step + 10;
    const height = topPad + 7 * step + 10;
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

    function levelColor(m) {
      if (m <= 0) return "rgba(255,255,255,0.06)";
      const r = m / Math.min(maxMin, 720);
      if (r < 0.22) return "#26494a";
      if (r < 0.48) return "#3a7c77";
      if (r < 0.78) return "#8eb36c";
      return "#e8b86d";
    }

    let out = "";
    ["一", "三", "五", "日"].forEach((lbl, idx) => {
      const row = idx * 2;
      out += `<text x="6" y="${topPad + row * step + 10}" fill="var(--text-dim)" font-size="10">${lbl}</text>`;
    });
    let lastMonth = -1;
    days.forEach((d, idx) => {
      const pos = startPad + idx;
      const col = Math.floor(pos / 7);
      const row = pos % 7;
      const x = leftPad + col * step;
      const y = topPad + row * step;
      const m = Number(d.date.slice(5, 7));
      if (m !== lastMonth && row <= 2) {
        out += `<text x="${x}" y="14" fill="var(--text-muted)" font-size="10" font-family="var(--font-mono)">${m}月</text>`;
        lastMonth = m;
      }
      const stroke = d.min <= 0 ? "rgba(255,115,115,0.45)" : "transparent";
      out += `<rect class="cal-cell" data-didx="${idx}" x="${x}" y="${y}" width="${cell}" height="${cell}" rx="3" fill="${levelColor(d.min)}" stroke="${stroke}" stroke-width="${d.min <= 0 ? 1 : 0}"/>`;
    });
    svg.innerHTML = out;

    document.getElementById("cal-subtitle").textContent =
      `共 ${OV.active_days} 天点亮声纹，红框标注全年仅有的 ${OV.silent_days.length} 个无声日；悬停任意一天查看当天主打单曲与内嵌封面。`;
    document.getElementById("cal-footer").innerHTML = `
      <div>最长连续听歌纪录：<b style="color:var(--text)">${OV.longest_streak} 天</b>（${OV.longest_streak_start} 至 ${OV.longest_streak_end}）</div>
      <div>无声日：<span class="mono">${OV.silent_days.length ? OV.silent_days.join(" · ") : "全年无休"}</span></div>
    `;

    svg.addEventListener("mousemove", (e) => {
      const r = e.target.closest(".cal-cell");
      if (!r) return hideTip();
      const d = days[Number(r.dataset.didx)];
      if (d.min <= 0) {
        showTip(e, `<div class="mono" style="font-weight:700;">${d.date}</div><div class="muted" style="margin-top:4px;">安静的一天，没有播放记录。</div>`);
        return;
      }
      const c = coverObj(d.cover);
      showTip(e, `
        <div class="tip-row">
          ${c ? `<img class="tip-cover" src="${c.uri}" alt="" />` : ""}
          <div style="min-width:0">
            <div class="mono" style="font-weight:700;">${d.date} · ${(d.min / 60).toFixed(1)} h</div>
            <div style="font-size:12px;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:190px;">当日主打：<b>${esc(d.top_title || "-")}</b></div>
            <div class="muted" style="font-size:11px;">PC ${d.fb}m · 手机 ${d.salt}m · ${d.plays}次</div>
          </div>
        </div>
      `);
    });
    svg.addEventListener("mouseleave", hideTip);
  })();

  // Device Crossovers & Exclusives
  (() => {
    const groups = [
      { title: "跨端挚爱（两端都在听）", badge: "PC + MOBILE", list: DATA.devices.crossover_top.slice(0, 5) },
      { title: "电脑端专属常驻", badge: "FB2K ONLY", list: DATA.devices.fb_only_top.slice(0, 5) },
      { title: "手机端随身常驻", badge: "SALT ONLY", list: DATA.devices.salt_only_top.slice(0, 5) },
    ];
    document.getElementById("device-exclusive-grid").innerHTML = groups.map(g => `
      <div class="card">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;">
          <div class="serif" style="font-size:17px;font-weight:600;">${esc(g.title)}</div>
          <span class="badge">${esc(g.badge)}</span>
        </div>
        <div style="display:flex;flex-direction:column;gap:10px;">
          ${g.list.map(t => `
            <div style="display:flex;align-items:center;gap:10px;">
              ${coverHtml(t.cover, t.title)}
              <div style="min-width:0;flex:1;">
                <div style="font-size:13.5px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(t.title)}</div>
                <div class="muted" style="font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(t.artist_str)}</div>
              </div>
              <div class="mono muted" style="font-size:11.5px;text-align:right;flex-shrink:0;">${t.minutes}m<br/><span class="dim">${t.days}天</span></div>
            </div>
          `).join("")}
        </div>
      </div>
    `).join("").replace(/class="cover-box "/g, 'class="cover-box" style="width:42px;height:42px;border-radius:7px;" ');
  })();

  // -------------------------------------------------------------------------
  // 03. TRACK SPOTLIGHT VINYL STAGE & SORTABLE LIST
  // -------------------------------------------------------------------------
  const spotKeys = [
    { key: "signature", label: "年度代表曲" },
    { key: "hours_champion", label: "时长之最" },
    { key: "days_champion", label: "最长情陪伴" },
  ];
  let curSpotKey = "signature";
  const spotTabsEl = document.getElementById("spotlight-tabs");
  const vinylStageEl = document.getElementById("vinyl-stage");
  const vinylLayoutEl = document.getElementById("vinyl-layout");

  function renderSpotlight(key) {
    curSpotKey = key;
    const item = DATA.track_spotlights[key];
    const c = coverObj(item.cover);
    if (c) {
      vinylStageEl.style.setProperty("--stage-glow", c.glow);
      vinylStageEl.style.setProperty("--stage-accent", c.accent);
    }
    spotTabsEl.innerHTML = spotKeys.map(s =>
      `<button class="tab-btn ${s.key === key ? "active" : ""}" data-skey="${s.key}">${esc(s.label)}</button>`
    ).join("");
    vinylLayoutEl.innerHTML = `
      <div>
        <div class="vinyl-assembly" id="vinyl-assembly" title="点击暂停或继续旋转">
          <div class="vinyl-disc">
            <div class="vinyl-label">
              ${c ? `<img src="${c.uri}" alt="${esc(item.title)}" />` : `<div class="cover-fallback">${esc(item.title.slice(0,1))}</div>`}
              <div class="vinyl-spindle"></div>
            </div>
          </div>
        </div>
        <div class="vinyl-hint">点击唱片切换旋转 · ${c ? "主色 " + c.primary : "本地档案"}</div>
      </div>
      <div>
        <span class="badge" style="border-color:var(--stage-accent,var(--gold));color:var(--stage-accent,var(--gold));">${esc(item.badge)}</span>
        <h3 class="spot-title">${esc(item.title)}</h3>
        <div style="font-size:15.5px;color:var(--text-muted);">${esc(item.artist_str)}${item.album ? " · 《" + esc(item.album) + "》" : ""}</div>
        <p class="dim" style="font-size:13px;margin-top:8px;">${esc(item.note)}</p>
        <div class="spot-stats">
          <div><div class="spot-stat-num">${item.minutes}<small style="font-size:13px;font-weight:400;color:var(--text-muted)"> 分</small></div><div class="spot-stat-lbl">累计收听（${item.hours} h）</div></div>
          <div><div class="spot-stat-num">${item.plays}<small style="font-size:13px;font-weight:400;color:var(--text-muted)"> 次</small></div><div class="spot-stat-lbl">全年播放次数</div></div>
          <div><div class="spot-stat-num">${item.days}<small style="font-size:13px;font-weight:400;color:var(--text-muted)"> 天</small></div><div class="spot-stat-lbl">独立陪伴天数</div></div>
          <div><div class="spot-stat-num">${item.peak_day_minutes}<small style="font-size:13px;font-weight:400;color:var(--text-muted)"> 分</small></div><div class="spot-stat-lbl">单日最高（${item.peak_day || "-"}）</div></div>
        </div>
        <div class="mono dim" style="font-size:11.5px;margin-top:14px;">
          今年初听：${item.first_date} · 最近一次：${item.last_date} · 电脑 ${item.fb_minutes}m / 手机 ${item.salt_minutes}m
        </div>
      </div>
    `;
    const va = document.getElementById("vinyl-assembly");
    va.addEventListener("click", () => va.classList.toggle("paused"));
  }
  spotTabsEl.addEventListener("click", (e) => {
    const b = e.target.closest("[data-skey]");
    if (!b) return;
    renderSpotlight(b.dataset.skey);
  });
  renderSpotlight("signature");

  // Sortable & Searchable Track List
  let trackSort = "minutes";
  let trackQuery = "";
  const trackListEl = document.getElementById("track-list");
  function renderTrackList() {
    const q = trackQuery.trim().toLowerCase();
    let list = DATA.top_tracks.filter(t => {
      if (!q) return true;
      return (t.title + " " + t.artist_str + " " + t.album).toLowerCase().includes(q);
    });
    list = list.slice().sort((a, b) => (b[trackSort] - a[trackSort]) || (b.minutes - a.minutes)).slice(0, 25);
    const maxVal = Math.max(...list.map(t => t.minutes), 1);
    trackListEl.innerHTML = list.map((t, i) => {
      const c = coverObj(t.cover);
      const pcW = (t.fb_minutes / maxVal * 100).toFixed(1);
      const mobW = (t.salt_minutes / maxVal * 100).toFixed(1);
      return `
        <div class="track-row" style="--row-accent:${c ? c.accent : "var(--gold)"}">
          <div class="track-rank">${String(i + 1).padStart(2, "0")}</div>
          ${coverHtml(t.cover, t.title)}
          <div class="track-info">
            <div class="track-name">${esc(t.title)}</div>
            <div class="track-sub">${esc(t.artist_str)}${t.album ? " · " + esc(t.album) : ""} · 初听 ${t.first_date.slice(5)}</div>
          </div>
          <div class="dual-bar-wrap">
            <div class="dual-bar">
              <div class="dual-bar-pc" style="width:${pcW}%"></div>
              <div class="dual-bar-mob" style="width:${mobW}%"></div>
            </div>
            <div class="mono dim" style="font-size:10.5px;">PC ${t.fb_minutes}m · 手机 ${t.salt_minutes}m</div>
          </div>
          <div class="track-metrics">
            <div><b>${t.minutes}</b> <span class="dim">分</span></div>
            <div class="dim">${t.plays}次 · ${t.days}天</div>
          </div>
        </div>
      `;
    }).join("") || `<div class="card-flat muted" style="text-align:center;">没有匹配的曲目</div>`;
  }
  document.getElementById("track-sort-tabs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-sort]");
    if (!b) return;
    document.querySelectorAll("#track-sort-tabs .tab-btn").forEach(el => el.classList.remove("active"));
    b.classList.add("active");
    trackSort = b.dataset.sort;
    renderTrackList();
  });
  document.getElementById("track-search").addEventListener("input", (e) => {
    trackQuery = e.target.value;
    renderTrackList();
  });
  renderTrackList();

  // -------------------------------------------------------------------------
  // 04. ALBUM VINYL RACK
  // -------------------------------------------------------------------------
  const cleanedEntries = Object.entries(DATA.meta.cleaned_placeholder_albums || {});
  document.getElementById("album-subtitle").textContent =
    cleanedEntries.length
      ? `已核对本地音频标签，自动滤除手机端无专辑字段产生的目录占位名（如 ${cleanedEntries.slice(0, 3).map(x => x[0]).join("、")} 等）。点击唱片套展开专辑内页。`
      : "点击任意唱片套展开该专辑今年最常听的曲目内页。";

  const albGrid = document.getElementById("album-grid");
  const albDrawer = document.getElementById("album-drawer");
  function renderAlbumDrawer(idx) {
    const a = DATA.top_albums[idx];
    if (!a) return;
    albGrid.querySelectorAll(".album-card.active").forEach(el => el.classList.remove("active"));
    const card = albGrid.querySelector(`[data-aidx="${idx}"]`);
    if (card) card.classList.add("active");
    setAmbientFromCover(a.cover);
    albDrawer.innerHTML = `
      ${coverHtml(a.cover, a.album)}
      <div>
        <div class="mono" style="font-size:11px;letter-spacing:0.15em;color:var(--ambient-accent);">LINER NOTES · ALBUM #${idx + 1}</div>
        <div class="serif" style="font-size:23px;font-weight:700;margin-top:4px;">${esc(a.album)}</div>
        <div class="muted" style="font-size:13.5px;margin-top:2px;">${esc(a.artist)} · ${a.hours} 小时 · ${a.tracks} 首已点亮 · 陪伴 ${a.days} 天</div>
        <div class="liner-list">
          ${a.top_tracks.map((t, ti) => `
            <div class="liner-item">
              <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
                <span class="mono dim">${String(ti + 1).padStart(2, "0")}</span> ${esc(t.title)}
              </span>
              <span class="mono muted" style="flex-shrink:0;">${t.minutes}m · ${t.plays}次</span>
            </div>
          `).join("")}
        </div>
      </div>
    `;
  }
  albGrid.innerHTML = DATA.top_albums.slice(0, 12).map((a, idx) => {
    const c = coverObj(a.cover);
    return `
      <div class="album-card" data-aidx="${idx}" style="--alb-accent:${c ? c.accent : "var(--gold)"}">
        <div class="sleeve-wrap">
          <div class="sleeve-vinyl"></div>
          <div class="sleeve-cover">
            ${c ? `<img src="${c.uri}" alt="${esc(a.album)}" loading="lazy" />` : `<div class="cover-fallback">${esc(a.album.slice(0,1))}</div>`}
          </div>
        </div>
        <div class="album-title" title="${esc(a.album)}">${esc(a.album)}</div>
        <div class="muted" style="font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(a.artist)}</div>
        <div class="album-meta">
          <span><b>${a.hours}</b> h</span>
          <span>${a.tracks} 首 · ${a.days} 天</span>
        </div>
      </div>
    `;
  }).join("");
  albGrid.addEventListener("click", (e) => {
    const card = e.target.closest("[data-aidx]");
    if (card) renderAlbumDrawer(Number(card.dataset.aidx));
  });
  if (DATA.top_albums.length) renderAlbumDrawer(0);

  // -------------------------------------------------------------------------
  // 05. ARTISTS & COLLABORATION CONSTELLATION
  // -------------------------------------------------------------------------
  const vFolderNoteEl = document.getElementById("v-folder-note");
  if (DATA.artist_network.v_folder_singles_hours > 0) {
    vFolderNoteEl.textContent =
      `注：部分 V 家曲目标签仅记 P 主；V家/ 目录下单曲另贡献 ${DATA.artist_network.v_folder_singles_hours}h（${DATA.artist_network.v_folder_singles_tracks} 首）。`;
  }

  const artistGridEl = document.getElementById("artist-grid");
  function renderArtists(filterMode) {
    let list = DATA.top_artists;
    if (filterMode === "creators") list = list.filter(a => !a.is_virtual);
    else if (filterMode === "virtual") list = list.filter(a => a.is_virtual);
    artistGridEl.innerHTML = list.slice(0, 15).map((a, idx) => {
      const c = coverObj(a.cover);
      return `
        <div class="artist-card" style="--art-accent:${c ? c.accent : "var(--gold)"}">
          <div class="artist-avatar">
            ${c ? `<img src="${c.uri}" alt="${esc(a.name)}" loading="lazy" />` : `<div class="cover-fallback">${esc(a.name.slice(0,1))}</div>`}
          </div>
          <div style="min-width:0;flex:1;">
            <div style="display:flex;align-items:baseline;justify-content:space-between;gap:8px;">
              <div style="font-weight:600;font-size:14.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
                <span class="mono dim" style="font-size:11.5px;margin-right:4px;">#${idx + 1}</span>${esc(a.name)}
              </div>
              <div class="mono" style="font-size:13px;font-weight:700;color:var(--art-accent);flex-shrink:0;">${a.hours}h</div>
            </div>
            <div class="muted" style="font-size:11.5px;margin-top:2px;">${a.tracks} 首 · ${a.plays} 次 · ${a.days} 天${a.is_virtual ? " · 虚拟歌手" : ""}</div>
            <div class="dim" style="font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px;">最爱：${esc(a.top_track)}</div>
          </div>
        </div>
      `;
    }).join("") || `<div class="card-flat muted">暂无该分类音乐人数据</div>`;
  }
  document.getElementById("artist-filter-tabs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-afilt]");
    if (!b) return;
    document.querySelectorAll("#artist-filter-tabs .tab-btn").forEach(el => el.classList.remove("active"));
    b.classList.add("active");
    renderArtists(b.dataset.afilt);
  });
  renderArtists("all");

  // SVG Collaboration Constellation (default: creators only, toggleable)
  (() => {
    const svg = document.getElementById("svg-collab");
    const infoEl = document.getElementById("collab-hover-info");
    const titleEl = document.getElementById("collab-title");
    let currentNet = DATA.artist_network.creators;

    function renderCollab(mode) {
      currentNet = DATA.artist_network[mode] || DATA.artist_network.creators;
      titleEl.textContent = mode === "creators"
        ? "创作者高频合作星图（不含虚拟歌手 · 共同收听 ≥ 1 小时）"
        : "全员合作星图（含标签显式标注的虚拟歌手 · 共同收听 ≥ 1 小时）";
      infoEl.textContent = "悬停节点查看合作关系";
      const nodes = currentNet.nodes || [];
      const links = currentNet.links || [];
      if (!nodes.length || !links.length) {
        svg.innerHTML = `<text x="480" y="220" text-anchor="middle" fill="var(--text-dim)">暂无达到阈值的高频合作数据</text>`;
        return;
      }
      const cx = 480, cy = 220, rx = 350, ry = 162;
      const pos = {};
      nodes.forEach((n, i) => {
        const ang = (i / nodes.length) * Math.PI * 2 - Math.PI / 2;
        pos[n.id] = { x: cx + Math.cos(ang) * rx, y: cy + Math.sin(ang) * ry, ang };
      });
      const maxLink = Math.max(...links.map(l => l.hours), 1);
      let defs = "<defs>";
      nodes.forEach((n, i) => {
        defs += `<clipPath id="clip-${mode}-${i}"><circle cx="${pos[n.id].x}" cy="${pos[n.id].y}" r="18"/></clipPath>`;
      });
      defs += "</defs>";

      let linkSvg = "";
      links.forEach((l, li) => {
        const p1 = pos[l.source], p2 = pos[l.target];
        if (!p1 || !p2) return;
        const mx = (p1.x + p2.x) * 0.5 * 0.72 + cx * 0.28;
        const my = (p1.y + p2.y) * 0.5 * 0.72 + cy * 0.28;
        const sw = 1.4 + (l.hours / maxLink) * 5.2;
        linkSvg += `<path class="collab-link" data-s="${esc(l.source)}" data-t="${esc(l.target)}" data-li="${li}"
          d="M${p1.x.toFixed(1)},${p1.y.toFixed(1)} Q${mx.toFixed(1)},${my.toFixed(1)} ${p2.x.toFixed(1)},${p2.y.toFixed(1)}"
          fill="none" stroke="var(--ambient-accent)" stroke-opacity="0.34" stroke-width="${sw.toFixed(1)}" style="transition:all 0.2s ease"/>`;
      });

      let nodeSvg = "";
      nodes.forEach((n, i) => {
        const p = pos[n.id];
        const c = coverObj(n.cover);
        const tx = cx + Math.cos(p.ang) * (rx + 36);
        const ty = cy + Math.sin(p.ang) * (ry + 30);
        const anchor = Math.cos(p.ang) > 0.25 ? "start" : (Math.cos(p.ang) < -0.25 ? "end" : "middle");
        nodeSvg += `<g class="collab-node" data-nid="${esc(n.id)}" style="cursor:pointer">
          <circle cx="${p.x}" cy="${p.y}" r="20" fill="var(--bg-card-solid)" stroke="${c ? c.accent : "var(--gold)"}" stroke-width="2"/>
          ${c ? `<image href="${c.uri}" x="${p.x - 18}" y="${p.y - 18}" width="36" height="36" clip-path="url(#clip-${mode}-${i})" preserveAspectRatio="xMidYMid slice"/>` : ""}
          <text x="${tx.toFixed(1)}" y="${(ty + 4).toFixed(1)}" text-anchor="${anchor}" fill="var(--text)" font-size="11.5" font-weight="500">${esc(n.name)}</text>
        </g>`;
      });
      svg.innerHTML = defs + linkSvg + nodeSvg;
    }

    svg.addEventListener("mouseover", (e) => {
      const g = e.target.closest(".collab-node");
      if (!g) return;
      const nid = g.dataset.nid;
      const links = currentNet.links || [];
      const nodes = currentNet.nodes || [];
      const linkEls = Array.from(svg.querySelectorAll(".collab-link"));
      const partners = [];
      linkEls.forEach(el => {
        const hit = el.dataset.s === nid || el.dataset.t === nid;
        el.setAttribute("stroke-opacity", hit ? "0.92" : "0.08");
        if (hit) {
          const l = links[Number(el.dataset.li)];
          const other = l.source === nid ? l.target_name : l.source_name;
          partners.push(`${other}(${l.hours}h)`);
        }
      });
      const nObj = nodes.find(x => x.id === nid);
      if (nObj) infoEl.textContent = `${nObj.name} 的高频搭档：${partners.join(" · ")}`;
    });
    svg.addEventListener("mouseleave", () => {
      svg.querySelectorAll(".collab-link").forEach(el => el.setAttribute("stroke-opacity", "0.34"));
      infoEl.textContent = "悬停节点查看合作关系";
    });
    document.getElementById("collab-mode-tabs").addEventListener("click", (e) => {
      const b = e.target.closest("[data-cmode]");
      if (!b) return;
      document.querySelectorAll("#collab-mode-tabs .tab-btn").forEach(el => el.classList.remove("active"));
      b.classList.add("active");
      renderCollab(b.dataset.cmode);
    });
    renderCollab("creators");
  })();

  // -------------------------------------------------------------------------
  // 06. MONTHLY REELS & SEASONS
  // -------------------------------------------------------------------------
  const maxMonthH = Math.max(...DATA.monthly.map(m => m.hours), 1);
  document.getElementById("month-grid").innerHTML = DATA.monthly.map(m => {
    const ts = m.top_song;
    const pcP = (m.fb_hours / maxMonthH * 100).toFixed(1);
    const saP = (m.salt_hours / maxMonthH * 100).toFixed(1);
    return `
      <div class="month-card">
        <div class="month-top">
          <div class="month-num">${String(m.month).padStart(2, "0")}<span class="muted" style="font-size:12px;font-family:var(--font-sans);margin-left:3px;">月</span></div>
          <div class="mono" style="font-size:13px;font-weight:700;">${m.hours} h</div>
        </div>
        <div class="dual-bar">
          <div class="dual-bar-pc" style="width:${pcP}%"></div>
          <div class="dual-bar-mob" style="width:${saP}%"></div>
        </div>
        ${ts ? `
          <div class="month-body">
            ${coverHtml(ts.cover, ts.title)}
            <div style="min-width:0;flex:1;">
              <div class="dim" style="font-size:10.5px;">当月主打单曲</div>
              <div style="font-weight:600;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(ts.title)}</div>
              <div class="muted" style="font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(ts.artist)} · ${ts.minutes}m</div>
            </div>
          </div>
        ` : `<div class="dim" style="font-size:12px;">暂无数据</div>`}
        <div class="dim" style="font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;border-top:1px dashed var(--border);padding-top:8px;">
          最爱艺人：${esc(m.top_artist || "-")} · 专辑：${esc(m.top_album ? m.top_album.album : "-")}
        </div>
      </div>
    `;
  }).join("");

  document.getElementById("season-grid").innerHTML = DATA.seasons.map(s => {
    const c = s.top_song ? coverObj(s.top_song.cover) : null;
    return `
      <div class="season-card" style="--sea-glow:${c ? c.glow : "#2c3242"}">
        <div class="season-head">
          <div>
            <div class="season-char">${esc(s.label)}</div>
            <div class="muted" style="font-size:12px;margin-top:3px;">${esc(s.months)} · ${esc(s.tagline)}</div>
          </div>
          <div class="mono" style="text-align:right;">
            <div style="font-size:20px;font-weight:700;">${s.hours} h</div>
            <div class="dim" style="font-size:11px;">峰值 ${s.peak_hour}</div>
          </div>
        </div>
        ${s.top_song ? `
          <div class="season-cover-row">
            ${coverHtml(s.top_song.cover, s.top_song.title)}
            <div style="min-width:0;flex:1;">
              <div class="dim" style="font-size:10.5px;">季节主打</div>
              <div style="font-weight:600;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(s.top_song.title)}</div>
              <div class="muted" style="font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(s.top_song.artist)} · ${s.top_song.minutes}m</div>
            </div>
          </div>
        ` : ""}
        <div class="dim" style="font-size:11.5px;margin-top:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
          季节专辑：${esc(s.top_album ? s.top_album.album + " (" + s.top_album.hours + "h)" : "-")}
        </div>
      </div>
    `;
  }).join("");

  // -------------------------------------------------------------------------
  // 07. POLAR CLOCK, WEEKDAY & EXTREMES
  // -------------------------------------------------------------------------
  (() => {
    const r = DATA.rhythm;
    document.getElementById("peak-hour-label").textContent = `峰值 ${String(r.peak_hour).padStart(2, "0")}:00 (${r.hourly_total[r.peak_hour]} h)`;
    const svg = document.getElementById("svg-polar-clock");
    const cx = 190, cy = 190, innerR = 54, maxR = 148;
    const maxV = Math.max(...r.hourly_total, 1);
    let out = `
      <circle cx="${cx}" cy="${cy}" r="${innerR}" fill="none" stroke="var(--border-strong)" stroke-dasharray="3 3"/>
      <circle cx="${cx}" cy="${cy}" r="${(innerR + maxR) / 2}" fill="none" stroke="var(--border)"/>
      <circle cx="${cx}" cy="${cy}" r="${maxR}" fill="none" stroke="var(--border)"/>
    `;
    // Highlight midnight 00:00..05:00 arc
    const a0 = -Math.PI / 2, a5 = -Math.PI / 2 + (5 / 24) * Math.PI * 2;
    const x0 = cx + Math.cos(a0) * maxR, y0 = cy + Math.sin(a0) * maxR;
    const x5 = cx + Math.cos(a5) * maxR, y5 = cy + Math.sin(a5) * maxR;
    out += `<path d="M${cx},${cy} L${x0},${y0} A${maxR},${maxR} 0 0,1 ${x5},${y5} Z" fill="rgba(96,120,210,0.10)"/>`;

    for (let h = 0; h < 24; h++) {
      const ang = (h / 24) * Math.PI * 2 - Math.PI / 2;
      const len = innerR + (r.hourly_total[h] / maxV) * (maxR - innerR);
      const x1 = cx + Math.cos(ang) * innerR, y1 = cy + Math.sin(ang) * innerR;
      const x2 = cx + Math.cos(ang) * len, y2 = cy + Math.sin(ang) * len;
      const isNight = h < 5;
      const isPeak = h === r.peak_hour;
      const color = isPeak ? "var(--gold)" : (isNight ? "#7b93e8" : "var(--mobile)");
      out += `<line class="clock-spoke" data-h="${h}" x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}"
        stroke="${color}" stroke-width="${isPeak ? 9 : 7}" stroke-linecap="round" opacity="${isPeak ? 1 : 0.82}" style="cursor:pointer"/>`;
      if (h % 3 === 0) {
        const lx = cx + Math.cos(ang) * (maxR + 18);
        const ly = cy + Math.sin(ang) * (maxR + 18) + 4;
        out += `<text x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="middle" fill="var(--text-muted)" font-size="11" font-family="var(--font-mono)">${String(h).padStart(2, "0")}</text>`;
      }
    }
    out += `<text x="${cx}" y="${cy - 4}" text-anchor="middle" fill="var(--text)" font-size="16" font-weight="700" font-family="var(--font-mono)">${r.night_hours}h</text>
            <text x="${cx}" y="${cy + 14}" text-anchor="middle" fill="var(--text-dim)" font-size="10.5">深夜 0–5 点</text>`;
    svg.innerHTML = out;
    svg.addEventListener("mousemove", (e) => {
      const s = e.target.closest(".clock-spoke");
      if (!s) return hideTip();
      const h = Number(s.dataset.h);
      showTip(e, `<div class="mono"><b>${String(h).padStart(2, "0")}:00</b> · 累计 <b>${r.hourly_total[h]} 小时</b></div>`);
    });
    svg.addEventListener("mouseleave", hideTip);

    // Weekday Bar
    document.getElementById("weekday-compare").textContent =
      `工作日日均 ${r.workday_daily_avg_hours}h vs 周末 ${r.weekend_daily_avg_hours}h`;
    const wsvg = document.getElementById("svg-weekday");
    const wMax = Math.max(...r.weekday_hours, 1);
    const colW = 500 / 7;
    wsvg.innerHTML = r.weekday_hours.map((v, i) => {
      const bh = (v / wMax) * 98;
      const x = 14 + i * colW + 10;
      const isWe = i >= 5;
      return `
        <rect x="${x}" y="${120 - bh}" width="${colW - 20}" height="${bh}" rx="6" fill="${isWe ? "var(--gold)" : "var(--mobile)"}" opacity="0.86"/>
        <text x="${x + (colW - 20) / 2}" y="${113 - bh}" text-anchor="middle" fill="var(--text-muted)" font-size="10.5" font-family="var(--font-mono)">${v}h</text>
        <text x="${x + (colW - 20) / 2}" y="142" text-anchor="middle" fill="var(--text)" font-size="12">${r.weekday_labels[i]}</text>
      `;
    }).join("");

    // Night Top 6
    document.getElementById("night-summary").textContent = `${r.night_days} 个夜晚有声 · 共 ${r.night_hours} 小时`;
    document.getElementById("night-list").innerHTML = r.night_top.map(t => `
      <div style="display:flex;align-items:center;gap:9px;padding:7px 8px;border-radius:10px;background:color-mix(in srgb,var(--bg-elev) 70%,transparent);border:1px solid var(--border);">
        ${coverHtml(t.cover, t.title)}
        <div style="min-width:0;flex:1;">
          <div style="font-size:12.5px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(t.title)}</div>
          <div class="mono dim" style="font-size:11px;">${t.minutes}m · ${esc(t.artist)}</div>
        </div>
      </div>
    `).join("").replace(/class="cover-box "/g, 'class="cover-box" style="width:36px;height:36px;border-radius:6px;" ');

    // Extremes Grid
    const ex = DATA.extremes;
    const exCards = [
      { tag: "开年第一声", time: ex.first_track.time, title: ex.first_track.title, sub: `${ex.first_track.artist} · ${ex.first_track.source}`, cover: ex.first_track.cover },
      { tag: "最新收官之声", time: ex.latest_track.time, title: ex.latest_track.title, sub: `${ex.latest_track.artist} · ${ex.latest_track.source}`, cover: ex.latest_track.cover },
      { tag: "听得最沉浸的一天", time: `${ex.busiest_day.date} · 真实 ${ex.busiest_day.hours} 小时`, title: `当日主打：${ex.busiest_day.top_title}`, sub: `双端累计 ${ex.busiest_day.cumulative_hours}h · ${ex.busiest_day.plays} 次 · ${ex.busiest_day.tracks} 首`, cover: ex.busiest_day.cover },
      { tag: "最深单曲循环", time: `${ex.deepest_loop.date} · 单日 ${ex.deepest_loop.hours} 小时`, title: ex.deepest_loop.title, sub: `${ex.deepest_loop.artist}${ex.deepest_loop.est_loops ? " · 约连播 " + ex.deepest_loop.est_loops + " 遍" : ""}`, cover: ex.deepest_loop.cover },
      ex.longest_track ? { tag: "最长常听作品", time: `单曲全长 ${ex.longest_track.length_minutes} 分钟`, title: ex.longest_track.title, sub: `${ex.longest_track.artist} · 全年听了 ${ex.longest_track.plays} 次（${ex.longest_track.hours}h）`, cover: ex.longest_track.cover } : null,
      ex.latest_night ? { tag: "最晚的凌晨耳语", time: ex.latest_night.time, title: ex.latest_night.title, sub: `${ex.latest_night.artist} · ${ex.latest_night.source}`, cover: ex.latest_night.cover } : null,
    ].filter(Boolean);

    document.getElementById("extreme-grid").innerHTML = exCards.map(ec => `
      <div class="extreme-card">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <span class="badge">${esc(ec.tag)}</span>
          <span class="mono dim" style="font-size:11px;">${esc(ec.time)}</span>
        </div>
        <div class="extreme-row">
          ${coverHtml(ec.cover, ec.title)}
          <div style="min-width:0;flex:1;">
            <div style="font-weight:600;font-size:14.5px;line-height:1.35;">${esc(ec.title)}</div>
            <div class="muted" style="font-size:12px;margin-top:3px;">${esc(ec.sub)}</div>
          </div>
        </div>
      </div>
    `).join("");
  })();

  // -------------------------------------------------------------------------
  // 08. PLAYLISTS & AUDIO FOR STUDY
  // -------------------------------------------------------------------------
  document.getElementById("playlist-grid").innerHTML = DATA.playlists.slice(0, 9).map(pl => `
    <div class="cassette-card">
      <div class="cassette-head">
        <div class="cassette-name">${esc(pl.name)}</div>
        <div class="mono" style="font-size:16px;font-weight:700;color:var(--mobile);">${pl.hours} h</div>
      </div>
      <div class="prog-track"><div class="prog-fill" style="width:${pl.coverage_pct}%"></div></div>
      <div class="mono muted" style="font-size:11.5px;display:flex;justify-content:space-between;">
        <span>已点亮 ${pl.played_songs}/${pl.total_songs} 首 (${pl.coverage_pct}%)</span>
        <span>峰值 ${pl.peak_hour}</span>
      </div>
      <div class="mini-covers">
        ${pl.top_tracks.map(t => `
          <div class="mini-cover-pill" title="${esc(t.title)} (${t.minutes}m)">
            ${coverHtml(t.cover, t.title)}
            <div class="mini-cover-title">${esc(t.title)}</div>
          </div>
        `).join("")}
      </div>
    </div>
  `).join("");

  const st = DATA.study;
  const studyLabel = (st.root || "").split(/[\\/]/).filter(Boolean).pop() || "专注曲库";
  const studyEl = document.getElementById("study-card");
  if (st.available) {
    studyEl.innerHTML = `
      <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:baseline;gap:12px;margin-bottom:16px;">
        <div>
          <div class="chapter-kicker" style="margin-bottom:2px;">SPECIALIZED WORK & STUDY ARCHIVE</div>
          <div class="serif" style="font-size:21px;font-weight:600;">专注曲库特辑 · ${esc(studyLabel)}</div>
        </div>
        <div class="mono" style="font-size:14px;"><b>${st.hours} 小时</b> <span class="muted">· ${st.plays} 次 · ${st.days} 个专注日</span></div>
      </div>
      <div class="evo-grid" style="grid-template-columns:repeat(auto-fit,minmax(160px,1fr));">
        ${st.top_albums.map(a => `
          <div class="evo-card">
            ${coverHtml(a.cover, a.album)}
            <div style="font-weight:600;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;" title="${esc(a.album)}">${esc(a.album)}</div>
            <div class="mono muted" style="font-size:11.5px;">${a.hours} 小时</div>
          </div>
        `).join("")}
      </div>
    `;
  } else {
    studyEl.style.display = "none";
  }

  // -------------------------------------------------------------------------
  // 09. LYRIC ARCHIVES (lemony-lrc-parser)
  // -------------------------------------------------------------------------
  const LYR = DATA.lyrics || { available: false };
  const secLyrics = document.getElementById("sec-lyrics");
  if (!LYR.available) {
    secLyrics.style.display = "none";
    document.querySelector('a.nav-pill[href="#sec-lyrics"]')?.remove();
  } else {
    document.getElementById("lyrics-subtitle").textContent =
      `基于 lemony-lrc-parser 只读解析 ${LYR.files_parsed.toLocaleString()} 份本地 LRC（${LYR.lines_parsed.toLocaleString()} 行，双语占比 ${LYR.bilingual_pct}%），还原你的词曲与意象档案。`;

    // Interactive Bilingual Postcard Stage
    const stageEl = document.getElementById("lyric-stage");
    const cards = LYR.postcards || [];
    let cardIdx = 0;

    function renderPostcard(idx) {
      if (!cards.length) {
        stageEl.innerHTML = `<div class="muted">暂无可展示的歌词摘录</div>`;
        return;
      }
      cardIdx = ((idx % cards.length) + cards.length) % cards.length;
      const item = cards[cardIdx];
      const c = coverObj(item.cover);
      if (c) {
        stageEl.style.setProperty("--lyric-glow", c.glow);
        stageEl.style.setProperty("--lyric-accent", c.accent);
      }
      const credits = [
        item.lyricists.length ? `作词：${item.lyricists.join(" / ")}` : "",
        item.composers.length ? `作曲：${item.composers.join(" / ")}` : "",
      ].filter(Boolean).join(" · ");

      stageEl.innerHTML = `
        <div class="lyric-postcard">
          <div>
            ${coverHtml(item.cover, item.title)}
            <div style="margin-top:12px;">
              <div style="font-weight:700;font-size:15.5px;line-height:1.35;">${esc(item.title)}</div>
              <div class="muted" style="font-size:12.5px;margin-top:2px;">${esc(item.artist)}</div>
              <div class="mono dim" style="font-size:11px;margin-top:5px;">${item.minutes} 分钟 · ${item.plays} 次</div>
              ${credits ? `<div class="dim" style="font-size:11px;margin-top:4px;">${esc(credits)}</div>` : ""}
            </div>
          </div>
          <div>
            <div class="mono" style="font-size:11px;letter-spacing:0.15em;color:var(--lyric-accent,var(--gold));margin-bottom:10px;">
              LYRIC POSTCARD ${String(cardIdx + 1).padStart(2, "0")} / ${String(cards.length).padStart(2, "0")}${item.has_bilingual ? " · BILINGUAL" : ""}
            </div>
            <div class="lyric-lines">
              ${item.excerpt.map(ln => `
                <div class="lyric-line-item">
                  <div class="lyric-ts">[${esc(ln.time)}]</div>
                  <div class="lyric-orig">${esc(ln.text)}</div>
                  ${ln.translation ? `<div class="lyric-trans">${esc(ln.translation)}</div>` : ""}
                </div>
              `).join("")}
            </div>
          </div>
        </div>
        <div class="lyric-nav">
          <div class="lyric-thumbs" id="lyric-thumbs">
            ${cards.map((p, i) => {
              const pc = coverObj(p.cover);
              return `<div class="lyric-thumb ${i === cardIdx ? "active" : ""}" data-lidx="${i}" title="${esc(p.title)}">
                ${pc ? `<img src="${pc.uri}" alt="" />` : `<div class="cover-fallback" style="font-size:12px;">${esc(p.title.slice(0,1))}</div>`}
              </div>`;
            }).join("")}
          </div>
          <div style="display:flex;gap:8px;">
            <button class="btn" id="btn-lyric-prev">← 上一笺</button>
            <button class="btn" id="btn-lyric-rand">随机邂逅</button>
            <button class="btn btn-accent" id="btn-lyric-next">下一笺 →</button>
          </div>
        </div>
      `;
      stageEl.querySelector("#lyric-thumbs").addEventListener("click", (e) => {
        const th = e.target.closest("[data-lidx]");
        if (th) renderPostcard(Number(th.dataset.lidx));
      });
      stageEl.querySelector("#btn-lyric-prev").addEventListener("click", () => renderPostcard(cardIdx - 1));
      stageEl.querySelector("#btn-lyric-next").addEventListener("click", () => renderPostcard(cardIdx + 1));
      stageEl.querySelector("#btn-lyric-rand").addEventListener("click", () => {
        if (cards.length <= 1) return;
        let next = cardIdx;
        while (next === cardIdx) next = Math.floor(Math.random() * cards.length);
        renderPostcard(next);
      });
    }
    renderPostcard(0);

    // Language Spectrum + Macro Lyric Counters
    const langSpec = LYR.language_spectrum || [];
    const wordy = LYR.wordiest_track;
    const inst = LYR.top_instrumental;
    document.getElementById("lyric-lang-card").innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:baseline;">
        <div class="serif" style="font-size:19px;font-weight:600;">语种光谱与歌词体量</div>
        <div class="mono muted" style="font-size:12px;">双语率 ${LYR.bilingual_pct}%</div>
      </div>
      <div class="lang-bar">
        ${langSpec.map(l => `<div style="flex:${Math.max(4, l.pct)};background:${l.color};" title="${esc(l.label)} ${l.pct}% (${l.hours}h)"></div>`).join("")}
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:10px 16px;font-size:12px;margin-bottom:16px;">
        ${langSpec.map(l => `<span><span class="swatch-dot" style="background:${l.color};display:inline-block;margin-right:5px;"></span>${esc(l.label)} <b class="mono">${l.pct}%</b> <span class="dim mono">(${l.hours}h)</span></span>`).join("")}
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
        <div class="card-flat">
          <div class="mono" style="font-size:22px;font-weight:700;color:var(--gold);">${(LYR.experienced_chars / 10000).toFixed(1)}<small style="font-size:12px;font-weight:400;color:var(--text-muted)"> 万字</small></div>
          <div class="muted" style="font-size:12px;">全年耳畔流淌过的歌词总字数</div>
          <div class="mono dim" style="font-size:11px;margin-top:2px;">约 ${LYR.experienced_lines.toLocaleString()} 行</div>
        </div>
        <div class="card-flat">
          <div class="mono" style="font-size:22px;font-weight:700;color:var(--mobile);">${LYR.tracks_with_lrc.toLocaleString()}<small style="font-size:12px;font-weight:400;color:var(--text-muted)"> 首</small></div>
          <div class="muted" style="font-size:12px;">已匹配本地 LRC 的年度曲目</div>
          <div class="mono dim" style="font-size:11px;margin-top:2px;">其中 ${LYR.bilingual_tracks.toLocaleString()} 首含双语翻译</div>
        </div>
      </div>
      ${wordy || inst ? `
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:10px;">
          ${wordy ? `<div class="card-flat" style="padding:12px;"><div class="dim" style="font-size:11px;">最密长篇歌词</div><div style="font-weight:600;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px;" title="${esc(wordy.title)}">${esc(wordy.title)}</div><div class="mono muted" style="font-size:11px;margin-top:2px;">${wordy.chars.toLocaleString()} 字 · ${wordy.lines} 行</div></div>` : ""}
          ${inst ? `<div class="card-flat" style="padding:12px;"><div class="dim" style="font-size:11px;">最常听的纯音乐 / 无词伴侣</div><div style="font-weight:600;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px;" title="${esc(inst.title)}">${esc(inst.title)}</div><div class="mono muted" style="font-size:11px;margin-top:2px;">${inst.minutes} 分钟 · ${esc(inst.artist)}</div></div>` : ""}
        </div>
      ` : ""}
    `;

    // Interactive Lyric Motif Cloud
    const motifEl = document.getElementById("lyric-motif-card");
    const motifs = LYR.motif_cloud || [];
    const maxW = motifs.length ? Math.max(...motifs.map(m => m.weight)) : 1;
    const minW = motifs.length ? Math.min(...motifs.map(m => m.weight)) : 0;

    function renderMotifCard(activeIdx) {
      const active = motifs[activeIdx];
      motifEl.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:baseline;">
          <div class="serif" style="font-size:19px;font-weight:600;">高频歌词意象墙</div>
          <div class="mono dim" style="font-size:11.5px;">点击意象词查看唱到它的歌</div>
        </div>
        <div class="motif-cloud" id="motif-cloud">
          ${motifs.map((m, i) => {
            const ratio = maxW > minW ? (m.weight - minW) / (maxW - minW) : 0.5;
            const fs = (13 + ratio * 11).toFixed(1);
            return `<button class="motif-pill ${i === activeIdx ? "active" : ""}" data-midx="${i}" style="font-size:${fs}px;">
              ${esc(m.word)} <span class="mono" style="font-size:10.5px;opacity:0.7;">${m.tracks}</span>
            </button>`;
          }).join("")}
        </div>
        ${active ? `
          <div class="dim" style="font-size:12px;margin-top:14px;">在 <b>${active.tracks}</b> 首你听过的歌里出现了「<b>${esc(active.word)}</b>」，代表旋律：</div>
          <div class="motif-drawer">
            ${active.samples.map(s => `
              <div style="display:flex;align-items:center;gap:8px;min-width:0;">
                ${coverHtml(s.cover, s.title)}
                <div style="min-width:0;">
                  <div style="font-size:12.5px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;" title="${esc(s.title)}">${esc(s.title)}</div>
                  <div class="mono dim" style="font-size:11px;">${s.minutes}m</div>
                </div>
              </div>
            `).join("").replace(/class="cover-box "/g, 'class="cover-box" style="width:38px;height:38px;border-radius:7px;" ')}
          </div>
        ` : ""}
      `;
      motifEl.querySelector("#motif-cloud").addEventListener("click", (e) => {
        const b = e.target.closest("[data-midx]");
        if (b) renderMotifCard(Number(b.dataset.midx));
      });
    }
    renderMotifCard(0);

    // Top Lyricists & Top Composers
    function renderCreatorBoard(containerId, title, badgeTxt, list) {
      document.getElementById(containerId).innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;">
          <div class="serif" style="font-size:19px;font-weight:600;">${esc(title)}</div>
          <span class="badge">${esc(badgeTxt)}</span>
        </div>
        <div style="display:flex;flex-direction:column;gap:9px;">
          ${list.length ? list.map((c, idx) => `
            <div class="creator-row">
              <div class="mono dim" style="width:20px;font-size:12px;font-weight:700;">#${idx + 1}</div>
              ${coverHtml(c.cover, c.name)}
              <div style="min-width:0;flex:1;">
                <div style="font-weight:600;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(c.name)}</div>
                <div class="dim" style="font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">代表作：${esc(c.top_track)}</div>
              </div>
              <div class="mono" style="text-align:right;flex-shrink:0;">
                <div style="font-size:13.5px;font-weight:700;color:var(--gold);">${c.hours} h</div>
                <div class="dim" style="font-size:11px;">${c.tracks} 首</div>
              </div>
            </div>
          `).join("") : `<div class="muted" style="font-size:13px;">LRC 中未检测到足够的署名行</div>`}
        </div>
      `;
    }
    renderCreatorBoard("lyric-lyricists-card", "年度作词人 TOP 6", "FROM LRC CREDITS", LYR.top_lyricists || []);
    renderCreatorBoard("lyric-composers-card", "年度作曲人 TOP 6", "FROM LRC CREDITS", LYR.top_composers || []);
  }

  // -------------------------------------------------------------------------
  // 10. EVOLUTION & AUDIO DNA
  // -------------------------------------------------------------------------
  (() => {
    const evo = DATA.evolution;
    const maxY = Math.max(...evo.fb2k_years.map(y => y.hours), 1);
    document.getElementById("yoy-card").innerHTML = `
      <div class="serif" style="font-size:18px;font-weight:600;margin-bottom:14px;">电脑端历年纵览（同口径 foobar2000）</div>
      <div style="display:flex;flex-direction:column;gap:12px;">
        ${evo.fb2k_years.map(y => `
          <div>
            <div style="display:flex;justify-content:space-between;font-size:13px;margin-bottom:4px;">
              <span class="mono" style="font-weight:700;">${y.year} 年</span>
              <span class="mono muted">${y.hours} h · ${y.plays.toLocaleString()} 片段</span>
            </div>
            <div class="prog-track" style="height:10px;">
              <div class="prog-fill" style="width:${(y.hours / maxY * 100).toFixed(1)}%;background:${y.year === OV.year ? "var(--gold)" : "var(--mobile)"}"></div>
            </div>
          </div>
        `).join("")}
      </div>
      <div class="dim" style="font-size:11.5px;margin-top:12px;">注：2024 年记录始于 12 月下旬；2026 年另叠加了手机端 ${DATA.devices.salt.hours} 小时。</div>
    `;

    const dna = evo.audio_dna;
    document.getElementById("audio-dna-card").innerHTML = `
      <div class="serif" style="font-size:18px;font-weight:600;margin-bottom:14px;">音频格式与听歌习惯 DNA</div>
      <div style="display:grid;grid-template-columns:repeat(2,1fr);gap:12px;">
        <div class="card-flat">
          <div class="mono" style="font-size:26px;font-weight:700;color:var(--gold);">${dna.lossless_pct}%</div>
          <div class="muted" style="font-size:12px;">本地曲库无损收听占比</div>
          <div class="mono dim" style="font-size:11px;margin-top:4px;">${dna.formats.map(f => `${f.ext} ${f.pct}%`).join(" · ")}</div>
        </div>
        <div class="card-flat">
          <div class="mono" style="font-size:26px;font-weight:700;color:var(--mobile);">${dna.avg_completion_pct ?? "-"}%</div>
          <div class="muted" style="font-size:12px;">新版采集器平均完播率</div>
          <div class="mono dim" style="font-size:11px;margin-top:4px;">完整听完 ${dna.full_play_pct ?? "-"}% · 样本 ${dna.fb_snapshot_count.toLocaleString()} 段</div>
        </div>
      </div>
    `;

    const evoGrid = document.getElementById("evo-grid");
    function renderEvo(key) {
      const arr = evo[key] || [];
      if (key === "new_artists") {
        evoGrid.innerHTML = arr.map(a => `
          <div class="evo-card">
            ${coverHtml(a.cover, a.name)}
            <div style="font-weight:600;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(a.name)}</div>
            <div class="mono muted" style="font-size:12px;">${a.hours} h · ${a.tracks} 首</div>
          </div>
        `).join("");
        return;
      }
      if (key === "faded_songs") {
        evoGrid.innerHTML = arr.map(t => `
          <div class="evo-card">
            ${coverHtml(t.cover, t.title)}
            <div style="font-weight:600;font-size:13.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;" title="${esc(t.title)}">${esc(t.title)}</div>
            <div class="muted" style="font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(t.artist)}</div>
            <div class="mono dim" style="font-size:11px;">去年 ${t.prev_hours}h → 今年 ${t.cur_minutes}m</div>
          </div>
        `).join("");
        return;
      }
      evoGrid.innerHTML = arr.map(t => `
        <div class="evo-card">
          ${coverHtml(t.cover, t.title)}
          <div style="font-weight:600;font-size:13.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;" title="${esc(t.title)}">${esc(t.title)}</div>
          <div class="muted" style="font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(t.artist_str)}</div>
          <div class="mono muted" style="font-size:11.5px;">${t.minutes}m · ${t.days}天${t.prev_minutes ? " · 去年" + t.prev_minutes + "m" : ""}</div>
        </div>
      `).join("");
    }
    document.getElementById("evo-tabs").addEventListener("click", (e) => {
      const b = e.target.closest("[data-evo]");
      if (!b) return;
      document.querySelectorAll("#evo-tabs .tab-btn").forEach(el => el.classList.remove("active"));
      b.classList.add("active");
      renderEvo(b.dataset.evo);
    });
    renderEvo("new_songs");
  })();

  // -------------------------------------------------------------------------
  // 10. CANVAS HIGH-RES POSTER GENERATOR (1080 x 1920)
  // -------------------------------------------------------------------------
  let posterTheme = "vinyl";
  const pCanvas = document.getElementById("poster-canvas");
  const pCtx = pCanvas.getContext("2d");

  function loadImg(uri) {
    return new Promise((resolve) => {
      if (!uri) return resolve(null);
      const im = new Image();
      im.onload = () => resolve(im);
      im.onerror = () => resolve(null);
      im.src = uri;
    });
  }

  function roundRectPath(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  async function drawPoster(theme) {
    posterTheme = theme;
    const W = 1080, H = 1920;
    const sig = DATA.track_spotlights.signature;
    const sigCov = coverObj(sig.cover);
    const palettes = {
      vinyl: { bg1: "#090b10", bg2: "#171422", text: "#f3efe6", muted: "#a49f96", accent: "#e8b86d", card: "rgba(255,255,255,0.06)" },
      cover: { bg1: sigCov ? sigCov.glow : "#1f2438", bg2: "#0a0c12", text: "#f6f3ec", muted: "#c9c4ba", accent: sigCov ? sigCov.accent : "#e8b86d", card: "rgba(0,0,0,0.28)" },
      paper: { bg1: "#f6f1e7", bg2: "#eae1d0", text: "#1b1916", muted: "#5c564c", accent: "#9e651e", card: "rgba(30,24,14,0.06)" },
    };
    const pal = palettes[theme] || palettes.vinyl;

    const grad = pCtx.createLinearGradient(0, 0, W, H);
    grad.addColorStop(0, pal.bg1);
    grad.addColorStop(1, pal.bg2);
    pCtx.fillStyle = grad;
    pCtx.fillRect(0, 0, W, H);

    // Ambient orb
    if (sigCov) {
      const rg = pCtx.createRadialGradient(W * 0.5, 480, 40, W * 0.5, 480, 520);
      rg.addColorStop(0, sigCov.accent + "44");
      rg.addColorStop(1, "transparent");
      pCtx.fillStyle = rg;
      pCtx.fillRect(0, 0, W, 1100);
    }

    // Header
    pCtx.fillStyle = pal.accent;
    pCtx.font = "600 26px Consolas, monospace";
    pCtx.fillText(`SOUNDTRACK ARCHIVE · ${OV.year}`, 82, 118);
    pCtx.fillStyle = pal.text;
    pCtx.font = "700 66px 'Noto Serif SC', 'Songti SC', Georgia, serif";
    pCtx.fillText("年度听歌纪念签", 80, 198);

    // Big hero cover + subtle vinyl peek
    const imgSig = await loadImg(sigCov ? sigCov.uri : null);
    pCtx.save();
    pCtx.beginPath();
    pCtx.arc(740, 515, 215, 0, Math.PI * 2);
    pCtx.fillStyle = "#0e1016";
    pCtx.fill();
    pCtx.strokeStyle = pal.accent + "66";
    pCtx.lineWidth = 4;
    pCtx.stroke();
    pCtx.restore();

    if (imgSig) {
      pCtx.save();
      roundRectPath(pCtx, 130, 275, 480, 480, 28);
      pCtx.clip();
      pCtx.drawImage(imgSig, 130, 275, 480, 480);
      pCtx.restore();
    }

    // Signature track caption
    pCtx.fillStyle = pal.accent;
    pCtx.font = "600 24px Consolas, monospace";
    pCtx.fillText("SIGNATURE TRACK OF THE YEAR", 82, 822);
    pCtx.fillStyle = pal.text;
    pCtx.font = "700 44px 'Noto Serif SC', 'Microsoft YaHei UI', serif";
    const tTitle = sig.title.length > 22 ? sig.title.slice(0, 21) + "…" : sig.title;
    pCtx.fillText(tTitle, 82, 882);
    pCtx.fillStyle = pal.muted;
    pCtx.font = "400 28px 'Microsoft YaHei UI', sans-serif";
    pCtx.fillText(`${sig.artist_str}  ·  ${sig.minutes} 分钟 / ${sig.days} 天`, 82, 930);

    // 4 Core KPI cards
    const stats = [
      { v: `${OV.union_hours} h`, k: `真实时长（累计 ${OV.cumulative_hours}h）` },
      { v: `${OV.active_days} 天`, k: `最长连续 ${OV.longest_streak} 天不断档` },
      { v: `${OV.unique_tracks.toLocaleString()}`, k: `听过的独立曲目` },
      { v: `${DATA.top_artists[0] ? DATA.top_artists[0].name : "-"}`, k: `年度音乐人 · ${DATA.top_artists[0] ? DATA.top_artists[0].hours : 0}h` },
    ];
    stats.forEach((stItem, idx) => {
      const col = idx % 2, row = Math.floor(idx / 2);
      const bx = 82 + col * 470, by = 985 + row * 165;
      roundRectPath(pCtx, bx, by, 444, 142, 22);
      pCtx.fillStyle = pal.card;
      pCtx.fill();
      pCtx.fillStyle = pal.text;
      pCtx.font = "700 44px Consolas, 'Microsoft YaHei UI', monospace";
      const valTxt = stItem.v.length > 10 ? stItem.v.slice(0, 10) + "…" : stItem.v;
      pCtx.fillText(valTxt, bx + 28, by + 68);
      pCtx.fillStyle = pal.muted;
      pCtx.font = "400 23px 'Microsoft YaHei UI', sans-serif";
      pCtx.fillText(stItem.k, bx + 28, by + 112);
    });

    // Top 6 Albums Strip
    pCtx.fillStyle = pal.accent;
    pCtx.font = "600 22px Consolas, monospace";
    pCtx.fillText("TOP ALBUMS IN ROTATION", 82, 1372);
    const top6 = DATA.top_albums.slice(0, 6);
    const albImgs = await Promise.all(top6.map(a => loadImg(coverObj(a.cover)?.uri)));
    albImgs.forEach((im, i) => {
      const ax = 82 + i * 155, ay = 1400;
      if (im) {
        pCtx.save();
        roundRectPath(pCtx, ax, ay, 140, 140, 16);
        pCtx.clip();
        pCtx.drawImage(im, ax, ay, 140, 140);
        pCtx.restore();
      }
    });

    // Annual Color DNA Strip
    pCtx.fillStyle = pal.accent;
    pCtx.font = "600 22px Consolas, monospace";
    pCtx.fillText("ANNUAL COVER CHROMATICS", 82, 1612);
    let sx = 82;
    const totalW = 916;
    const sumShare = DATA.palette_dna.reduce((acc, x) => acc + x.share, 0) || 100;
    DATA.palette_dna.forEach(p => {
      const sw = (p.share / sumShare) * totalW;
      pCtx.fillStyle = p.hex;
      pCtx.fillRect(sx, 1636, sw + 1, 56);
      sx += sw;
    });

    // Footer
    pCtx.fillStyle = pal.muted;
    pCtx.font = "400 23px Consolas, monospace";
    pCtx.fillText(`${OV.window_start}  ~  ${OV.window_end}   |   foobar2000 + Salt Player`, 82, 1796);
    pCtx.fillText(`GENERATED LOCALLY · ${DATA.meta.covers_unique_embedded} EMBEDDED COVERS`, 82, 1840);
  }

  document.getElementById("poster-theme-tabs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-ptheme]");
    if (!b) return;
    document.querySelectorAll("#poster-theme-tabs .tab-btn").forEach(el => el.classList.remove("active"));
    b.classList.add("active");
    drawPoster(b.dataset.ptheme);
  });
  document.getElementById("btn-download-poster").addEventListener("click", () => {
    const a = document.createElement("a");
    a.download = `soundtrack-archive-${OV.year}-${posterTheme}.png`;
    a.href = pCanvas.toDataURL("image/png");
    a.click();
  });
  drawPoster("vinyl");

  // -------------------------------------------------------------------------
  // STORY DECK OVERLAY (10 FULL-SCREEN SLIDES)
  // -------------------------------------------------------------------------
  const deckOverlay = document.getElementById("deck-overlay");
  const deckBody = document.getElementById("deck-body");
  const deckDots = document.getElementById("deck-dots");
  const deckCounter = document.getElementById("deck-counter");
  const sig = DATA.track_spotlights.signature;
  const topAlb = DATA.top_albums[0];
  const topArt = DATA.top_artists[0];
  const ex = DATA.extremes;

  const SLIDES = [
    {
      kicker: `01 / OPENING · ${OV.year}`,
      glow: coverObj(sig.cover)?.glow,
      html: `
        <div>
          <h2 class="serif" style="font-size:44px;line-height:1.15;">这一年，耳机陪你走了<br/><span style="color:#e8b86d">${OV.union_hours} 小时</span></h2>
          <p style="color:#a49f96;font-size:17px;margin-top:16px;">双端累计 ${OV.cumulative_hours} 小时 · ${OV.total_plays.toLocaleString()} 次聆听 · 跨越 ${OV.unique_tracks.toLocaleString()} 首曲目。</p>
        </div>
        <div style="display:grid;grid-template-columns:repeat(8,1fr);gap:8px;">
          ${DATA.cover_mosaic.slice(0, 16).map(m => `<img src="${coverObj(m.cover).uri}" style="width:100%;aspect-ratio:1;object-fit:cover;border-radius:8px;" />`).join("")}
        </div>
      `
    },
    {
      kicker: "02 / STREAK · 365 DAYS",
      glow: "#1f4745",
      html: `
        <div>
          <h2 class="serif" style="font-size:42px;line-height:1.2;">${OV.window_days} 天里，有 <span style="color:#5ec2b7">${OV.active_days} 天</span> 响着音乐</h2>
          <p style="color:#a49f96;font-size:17px;margin-top:14px;">全年只有 ${OV.silent_days.length} 天保持安静；从 ${OV.longest_streak_start} 起，你创下了连续 <b style="color:#f3efe6">${OV.longest_streak} 天</b> 不断档的纪录。</p>
        </div>
        <div class="mono" style="font-size:20px;color:#e8b86d;">平均每个有声日听歌 ${OV.daily_avg_hours} 小时</div>
      `
    },
    {
      kicker: "03 / DUAL DEVICE",
      glow: "#40311d",
      html: `
        <div>
          <h2 class="serif" style="font-size:40px;">桌面与随身的双重奏</h2>
          <p style="color:#a49f96;font-size:16px;margin-top:12px;">电脑端 foobar2000 陪了你 <b style="color:#e8b86d">${fb.hours} 小时</b>，手机端椒盐音乐陪了你 <b style="color:#5ec2b7">${sa.hours} 小时</b>。</p>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:16px;">
          <div style="padding:18px;border-radius:14px;background:rgba(255,255,255,0.05);">
            <div class="mono" style="color:#e8b86d;font-size:12px;">DESKTOP</div>
            <div class="mono" style="font-size:32px;font-weight:700;margin-top:6px;">${fb.hours} h</div>
            <div class="muted" style="font-size:13px;">${fb.days} 天 · ${fb.tracks.toLocaleString()} 首</div>
          </div>
          <div style="padding:18px;border-radius:14px;background:rgba(255,255,255,0.05);">
            <div class="mono" style="color:#5ec2b7;font-size:12px;">MOBILE</div>
            <div class="mono" style="font-size:32px;font-weight:700;margin-top:6px;">${sa.hours} h</div>
            <div class="muted" style="font-size:13px;">${sa.days} 天 · ${sa.tracks.toLocaleString()} 首</div>
          </div>
        </div>
      `
    },
    {
      kicker: "04 / SIGNATURE TRACK",
      glow: coverObj(sig.cover)?.glow,
      html: `
        <div style="display:flex;gap:28px;align-items:center;flex-wrap:wrap;">
          ${coverObj(sig.cover) ? `<img src="${coverObj(sig.cover).uri}" style="width:210px;height:210px;border-radius:18px;box-shadow:0 20px 50px rgba(0,0,0,0.6);" />` : ""}
          <div style="flex:1;min-width:240px;">
            <div class="mono" style="color:#e8b86d;font-size:13px;">年度代表曲</div>
            <h2 class="serif" style="font-size:36px;margin:8px 0;">${esc(sig.title)}</h2>
            <div style="color:#a49f96;font-size:16px;">${esc(sig.artist_str)}</div>
            <div class="mono" style="font-size:20px;margin-top:18px;color:#f3efe6;">${sig.minutes} 分钟 · ${sig.plays} 次 · 陪伴 ${sig.days} 天</div>
          </div>
        </div>
      `
    },
    {
      kicker: "05 / ALBUM OF THE YEAR",
      glow: topAlb ? coverObj(topAlb.cover)?.glow : "#2c2838",
      html: topAlb ? `
        <div style="display:flex;gap:28px;align-items:center;flex-wrap:wrap;">
          ${coverObj(topAlb.cover) ? `<img src="${coverObj(topAlb.cover).uri}" style="width:210px;height:210px;border-radius:18px;box-shadow:0 20px 50px rgba(0,0,0,0.6);" />` : ""}
          <div style="flex:1;min-width:240px;">
            <div class="mono" style="color:#e8b86d;font-size:13px;">年度最爱专辑</div>
            <h2 class="serif" style="font-size:36px;margin:8px 0;">${esc(topAlb.album)}</h2>
            <div style="color:#a49f96;font-size:16px;">${esc(topAlb.artist)} · ${topAlb.tracks} 首曲目 · ${topAlb.days} 天</div>
            <div class="mono" style="font-size:24px;margin-top:16px;color:#e8b86d;">${topAlb.hours} 小时</div>
          </div>
        </div>
      ` : ""
    },
    {
      kicker: "06 / ARTIST OF THE YEAR",
      glow: topArt ? coverObj(topArt.cover)?.glow : "#2b3042",
      html: topArt ? `
        <div style="display:flex;gap:28px;align-items:center;flex-wrap:wrap;">
          ${coverObj(topArt.cover) ? `<img src="${coverObj(topArt.cover).uri}" style="width:200px;height:200px;border-radius:50%;border:3px solid #e8b86d;object-fit:cover;" />` : ""}
          <div style="flex:1;min-width:240px;">
            <div class="mono" style="color:#e8b86d;font-size:13px;">年度最常聆听的音乐人</div>
            <h2 class="serif" style="font-size:42px;margin:8px 0;">${esc(topArt.name)}</h2>
            <div style="color:#a49f96;font-size:16px;">听过 ${topArt.tracks} 首作品 · 累计 ${topArt.plays} 次 · ${topArt.days} 天相伴</div>
            <div class="mono" style="font-size:24px;margin-top:16px;color:#5ec2b7;">${topArt.hours} 小时 · 最爱《${esc(topArt.top_track)}》</div>
          </div>
        </div>
      ` : ""
    },
    {
      kicker: "07 / ANNUAL CHROMATICS",
      glow: DATA.palette_dna[0] ? coverObj(DATA.palette_dna[0].cover)?.glow : "#2c3140",
      html: `
        <div>
          <h2 class="serif" style="font-size:38px;">你的 ${OV.year} 封面底色是<br/><span style="color:${DATA.palette_dna[0]?.accent || "#e8b86d"}">${esc(DATA.palette_dna[0]?.label || "-")}</span></h2>
          <p style="color:#a49f96;margin-top:10px;">从本地曲库内嵌封面真实提取并按收听时长加权的 8 支年度色彩：</p>
        </div>
        <div style="display:flex;height:74px;border-radius:14px;overflow:hidden;gap:3px;">
          ${DATA.palette_dna.map(p => `<div style="flex:${Math.max(8, p.share)};background:${p.hex};display:flex;align-items:flex-end;padding:8px;"><span class="mono" style="font-size:11px;color:#fff;text-shadow:0 1px 4px #000;">${esc(p.label)}</span></div>`).join("")}
        </div>
      `
    },
    {
      kicker: "08 / NIGHT & OBSESSION",
      glow: "#252b4f",
      html: `
        <div>
          <h2 class="serif" style="font-size:38px;">深夜 ${DATA.rhythm.night_hours} 小时，<br/>与一次长达 ${ex.deepest_loop.hours} 小时的循环</h2>
          <p style="color:#a49f96;font-size:16px;margin-top:14px;">${ex.deepest_loop.date} 那天，你把《${esc(ex.deepest_loop.title)}》循环了 ${ex.deepest_loop.hours} 小时${ex.deepest_loop.est_loops ? "（约 " + ex.deepest_loop.est_loops + " 遍）" : ""}。</p>
          <p style="color:#a49f96;font-size:15px;margin-top:8px;">全年共有 ${DATA.rhythm.night_days} 个凌晨 0–5 点，耳机还在亮着。</p>
        </div>
      `
    },
    {
      kicker: "09 / PLAYLISTS & FOCUS",
      glow: "#1f3f3c",
      html: `
        <div>
          <h2 class="serif" style="font-size:38px;">歌单与专注时刻</h2>
          <p style="color:#a49f96;font-size:16px;margin-top:10px;">手机歌单「${esc(DATA.playlists[0]?.name || "-")}」贡献了 ${DATA.playlists[0]?.hours || 0} 小时${st.available ? `；专注曲库「${esc(studyLabel)}」陪你度过了 ${st.hours} 小时` : ""}。</p>
        </div>
        <div style="display:flex;gap:12px;flex-wrap:wrap;">
          ${DATA.playlists.slice(0, 5).map(p => `<div style="padding:12px 16px;border-radius:12px;background:rgba(255,255,255,0.06);"><div class="serif" style="font-size:18px;font-weight:700;">${esc(p.name)}</div><div class="mono" style="color:#5ec2b7;font-size:13px;">${p.hours}h · ${p.coverage_pct}%点亮</div></div>`).join("")}
        </div>
      `
    },
    ...(LYR.available && LYR.postcards && LYR.postcards.length ? [{
      kicker: "10 / LYRIC POSTCARD",
      glow: coverObj(LYR.postcards[0].cover)?.glow || "#2f2a42",
      html: `
        <div>
          <div class="mono" style="color:#e8b86d;font-size:13px;">全年耳畔流淌过约 ${(LYR.experienced_chars / 10000).toFixed(1)} 万字歌词 · 最高频意象「${esc(LYR.motif_cloud[0]?.word || "-")}」</div>
          <div style="margin-top:18px;display:flex;flex-direction:column;gap:10px;">
            ${LYR.postcards[0].excerpt.map(ln => `
              <div style="border-left:2px solid #e8b86d;padding-left:14px;">
                <div class="serif" style="font-size:22px;color:#f3efe6;">${esc(ln.text)}</div>
                ${ln.translation ? `<div style="font-size:14px;color:#a49f96;margin-top:2px;">${esc(ln.translation)}</div>` : ""}
              </div>
            `).join("")}
          </div>
          <div class="muted" style="font-size:13px;margin-top:16px;">摘自《${esc(LYR.postcards[0].title)}》 · ${esc(LYR.postcards[0].artist)}</div>
        </div>
      `
    }] : []),
    {
      kicker: `FINALE · ${OV.year}`,
      glow: coverObj(ex.latest_track.cover)?.glow,
      html: `
        <div>
          <h2 class="serif" style="font-size:40px;line-height:1.2;">从 ${ex.first_track.time.slice(5)} 到 ${ex.latest_track.time.slice(5)}</h2>
          <p style="color:#a49f96;font-size:16px;margin-top:14px;">今年的第一首是《${esc(ex.first_track.title)}》，最新一首是《${esc(ex.latest_track.title)}》。</p>
          <p style="color:#a49f96;font-size:16px;margin-top:8px;">祝下一年的每一段路，依然有好声音刚好响起。</p>
        </div>
        <div>
          <button class="btn btn-accent" onclick="document.getElementById('btn-deck-close').click();document.getElementById('sec-poster').scrollIntoView({behavior:'smooth'})">去导出高清纪念海报 →</button>
        </div>
      `
    }
  ];

  let deckIdx = 0;
  function renderDeck() {
    const s = SLIDES[deckIdx];
    deckCounter.textContent = `${String(deckIdx + 1).padStart(2, "0")} / ${SLIDES.length}`;
    deckDots.innerHTML = SLIDES.map((_, i) => `<div class="deck-dot ${i === deckIdx ? "active" : ""}" data-di="${i}"></div>`).join("");
    deckBody.innerHTML = `
      <div class="deck-card" style="--deck-glow:${s.glow || "#2d2a42"}">
        <div class="mono" style="font-size:12px;letter-spacing:0.18em;color:#e8b86d;">${esc(s.kicker)}</div>
        ${s.html}
      </div>
    `;
  }
  function openDeck(idx = 0) {
    deckIdx = idx;
    renderDeck();
    deckOverlay.classList.add("open");
    deckOverlay.setAttribute("aria-hidden", "false");
  }
  function closeDeck() {
    deckOverlay.classList.remove("open");
    deckOverlay.setAttribute("aria-hidden", "true");
  }
  document.getElementById("btn-deck").addEventListener("click", () => openDeck(0));
  document.getElementById("btn-open-deck-bottom").addEventListener("click", () => openDeck(0));
  document.getElementById("btn-deck-close").addEventListener("click", closeDeck);
  document.getElementById("btn-deck-prev").addEventListener("click", () => { deckIdx = (deckIdx - 1 + SLIDES.length) % SLIDES.length; renderDeck(); });
  document.getElementById("btn-deck-next").addEventListener("click", () => { deckIdx = (deckIdx + 1) % SLIDES.length; renderDeck(); });
  deckDots.addEventListener("click", (e) => {
    const d = e.target.closest("[data-di]");
    if (d) { deckIdx = Number(d.dataset.di); renderDeck(); }
  });
  document.addEventListener("keydown", (e) => {
    if (deckOverlay.classList.contains("open")) {
      if (e.key === "Escape") closeDeck();
      else if (e.key === "ArrowRight" || e.key === " ") { e.preventDefault(); deckIdx = (deckIdx + 1) % SLIDES.length; renderDeck(); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); deckIdx = (deckIdx - 1 + SLIDES.length) % SLIDES.length; renderDeck(); }
    } else if (e.key === "f" && document.activeElement.tagName !== "INPUT") {
      openDeck(0);
    }
  });

  // Footer & Audit
  const rootsTxt = Object.entries(DATA.meta.library_roots || {}).map(([k, v]) => `${k} (${v.toLocaleString()})`).join(" + ");
  document.getElementById("meta-audit").textContent =
    `只读索引曲库：${rootsTxt} · 内嵌封面命中 ${DATA.meta.covers_files_hit}/${DATA.meta.covers_files_tried}（去重 ${DATA.meta.covers_unique_embedded} 张）`;
  document.getElementById("footer-left").textContent =
    `SOUNDTRACK ARCHIVE ${OV.year} · 完全离线自包含单文件 HTML，数据来自本地只读 SQLite 与音频内嵌封面。`;
  document.getElementById("footer-right").textContent = `Generated ${DATA.meta.generated_at}`;
})();
