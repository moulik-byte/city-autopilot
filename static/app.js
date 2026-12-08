(() => {
  const canvas = document.getElementById("city-canvas");
  const ctx = canvas.getContext("2d");

  let state = null;
  let selectedItem = null;
  let truckInterp = {};
  let animPhase = 0;

  const layers = {
    power: document.getElementById("layer-power"),
    water: document.getElementById("layer-water"),
    sensors: document.getElementById("layer-sensors"),
    routes: document.getElementById("layer-routes"),
  };

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function postControl(action, payload = {}) {
    try {
      const res = await fetch("/api/control", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, ...payload }),
      });
      const data = await res.json();
      if (data.snapshot) applyState(data.snapshot);
      if (data.note) document.getElementById("inspector-text").textContent = data.note;
      return data;
    } catch (err) {
      console.error("Control error", err);
    }
  }

  function applyState(nextState) {
    state = nextState;
    for (const trk of state.trucks) {
      if (!truckInterp[trk.id]) truckInterp[trk.id] = { x: trk.x, y: trk.y };
    }
    renderHUD();
    renderTriageQueue();
    renderWatchdog();
    renderFleet();
    renderLogs();
    renderInspector();
  }

  function connectStream() {
    const es = new EventSource("/api/stream");
    es.onmessage = (ev) => {
      try {
        applyState(JSON.parse(ev.data));
      } catch (e) {
        console.error(e);
      }
    };
    es.onerror = () => {
      es.close();
      setTimeout(connectStream, 1500);
    };
  }

  function drawSparkline(canvasId, values, color) {
    const c = document.getElementById(canvasId);
    if (!c || !values.length) return;
    const g = c.getContext("2d");
    g.clearRect(0, 0, c.width, c.height);
    const min = Math.min(...values, 65);
    const max = Math.max(...values, 100);
    const span = Math.max(1, max - min);

    g.strokeStyle = color;
    g.lineWidth = 1.5;
    g.beginPath();
    values.forEach((v, idx) => {
      const x = (idx / Math.max(1, values.length - 1)) * (c.width - 2) + 1;
      const y = c.height - 2 - ((v - min) / span) * (c.height - 4);
      if (idx === 0) g.moveTo(x, y);
      else g.lineTo(x, y);
    });
    g.stroke();
  }

  function renderHUD() {
    if (!state) return;
    const { meta, kpis, telemetry_history } = state;

    document.getElementById("tick-badge").textContent = `T+${meta.tick}`;
    document.getElementById("kpi-power").textContent = `${kpis.power_stability}%`;
    document.getElementById("kpi-water").textContent = `${kpis.water_pressure}%`;
    document.getElementById("kpi-active").textContent = String(kpis.active_incidents);
    document.getElementById("kpi-fleet").textContent = `${kpis.trucks_active}/${kpis.trucks_total}`;
    const avgTxt = kpis.avg_response_ticks > 0 ? ` (${kpis.avg_response_ticks}t)` : "";
    document.getElementById("kpi-resolved").textContent = `${kpis.resolved_total}${avgTxt}`;

    drawSparkline("spark-power", telemetry_history.map((h) => h.power_stability), "#f59e0b");
    drawSparkline("spark-water", telemetry_history.map((h) => h.water_pressure), "#38bdf8");

    const btnAuto = document.getElementById("btn-autopilot");
    btnAuto.classList.toggle("active", meta.autopilot_enabled);
    document.getElementById("autopilot-label").textContent = meta.autopilot_enabled ? "Autopilot ON" : "Manual Mode";

    document.getElementById("btn-pause").textContent = meta.paused ? "Resume" : "Pause";
    document.getElementById("chk-ambient").checked = Boolean(meta.auto_ambient_faults);

    document.querySelectorAll(".seg-btn[data-speed]").forEach((el) => {
      el.classList.toggle("active", Number(el.dataset.speed) === Number(meta.speed_multiplier));
    });
  }

  function renderTriageQueue() {
    const list = document.getElementById("triage-list");
    const countPill = document.getElementById("queue-count");
    const resolvedStrip = document.getElementById("resolved-strip");

    const incidents = state.incidents || [];
    countPill.textContent = String(incidents.length);

    if (incidents.length === 0) {
      list.innerHTML = `<div class="empty-msg">All Delhi feeders &amp; water mains nominal.</div>`;
    } else {
      list.innerHTML = incidents
        .map((inc, idx) => {
          const isPower = inc.domain === "POWER";
          const faultLabel = isPower ? "Power Feeder Break" : "Water Main Leak";
          const b = inc.breakdown || {};
          const truckTxt = inc.assigned_truck_callsign
            ? `${escapeHtml(inc.assigned_truck_callsign)} · ${escapeHtml(inc.status.replace("_", " "))}`
            : `Awaiting unit`;

          const manualBtn = !inc.assigned_truck_id
            ? `<button class="btn-mini" data-dispatch="${escapeHtml(inc.id)}">Dispatch</button>`
            : "";

          return `
            <div class="inc-card tier-${escapeHtml(inc.severity_tier)}" data-inc-id="${escapeHtml(inc.id)}">
              <div class="inc-row1">
                <span class="inc-rank ${idx === 0 ? "worst" : ""}">#${idx + 1} ${idx === 0 ? "PRIMARY" : inc.severity_tier}</span>
                <span class="inc-score ${inc.severity_tier === "CRITICAL" ? "val-alert" : "val-power"}">${inc.severity_score}</span>
              </div>
              <div class="inc-name">${escapeHtml(inc.asset_name)}</div>
              <div class="inc-sub">
                <span>${faultLabel} (${Math.round(inc.confidence * 100)}%)</span>
                <span>${inc.affected_population.toLocaleString()} pop</span>
              </div>
              <div class="inc-bars">
                <div>Safety ${b.life_safety ?? 0}<div class="bar-bg"><div class="bar-fg safety" style="width:${Math.min(100, ((b.life_safety || 0) / 32) * 100)}%"></div></div></div>
                <div>Infra ${b.critical_infra ?? 0}<div class="bar-bg"><div class="bar-fg infra" style="width:${Math.min(100, ((b.critical_infra || 0) / 28) * 100)}%"></div></div></div>
                <div>Pop ${b.population_impact ?? 0}<div class="bar-bg"><div class="bar-fg pop" style="width:${Math.min(100, ((b.population_impact || 0) / 20) * 100)}%"></div></div></div>
                <div>Cascade ${b.cascade_escalation ?? 0}<div class="bar-bg"><div class="bar-fg cascade" style="width:${Math.min(100, ((b.cascade_escalation || 0) / 20) * 100)}%"></div></div></div>
              </div>
              <div class="inc-reasons">
                ${(inc.reasons || []).slice(0, 3).map((r) => `<span class="reason-chip">${escapeHtml(r)}</span>`).join("")}
              </div>
              <div class="inc-foot">
                <span>${truckTxt}</span>
                ${manualBtn}
              </div>
            </div>
          `;
        })
        .join("");
    }

    const recent = state.resolved_recent || [];
    resolvedStrip.innerHTML = recent.length
      ? recent.slice(0, 4).map((r) => `<span class="res-pill">Resolved ${escapeHtml(r.id)}</span>`).join("")
      : "";
  }

  function renderWatchdog() {
    const wd = state.watchdog;
    const statusEl = document.getElementById("wd-status");
    statusEl.textContent = wd.status;
    statusEl.className = `wd-pill ${wd.status === "ARMED" ? "wd-armed" : "wd-intervening"}`;

    document.getElementById("wd-health").textContent = `${wd.health_score}%`;
    document.getElementById("wd-latency").textContent = `${wd.last_latency_ms} ms`;
    document.getElementById("wd-glitches").textContent = String(wd.false_positives_blocked);
    document.getElementById("wd-failovers").textContent = String(wd.truck_failovers);
    document.getElementById("wd-recoveries").textContent = String(wd.autopilot_recoveries);
    document.getElementById("wd-checks").textContent = String(wd.checks_run);

    document.getElementById("wd-alerts").innerHTML = (wd.active_alerts || [])
      .map((a) => `<div class="wd-alert-row">${escapeHtml(a)}</div>`)
      .join("");
  }

  function renderFleet() {
    const grid = document.getElementById("fleet-grid");
    const trucks = state.trucks || [];
    const active = trucks.filter((t) => t.status === "EN_ROUTE" || t.status === "ON_SITE").length;
    document.getElementById("fleet-sub").textContent = `${active}/${trucks.length} active`;

    grid.innerHTML = trucks
      .map((t) => {
        let cls = "";
        if (t.status === "EN_ROUTE") cls = "val-water";
        else if (t.status === "ON_SITE") cls = "val-power";
        else if (t.status === "STALLED") cls = "val-alert";
        else if (t.status === "IDLE") cls = "val-ok";

        const sub =
          t.status === "ON_SITE"
            ? `Repair ${Math.round(t.repair_progress)}%`
            : t.status === "EN_ROUTE"
            ? `ETA ${t.eta_seconds}s`
            : t.assigned_incident_id || t.specialty;

        return `
          <div class="truck-item">
            <div class="truck-top">
              <span>${escapeHtml(t.callsign)}</span>
              <span class="${cls}">${escapeHtml(t.status)}</span>
            </div>
            <div class="truck-bot">
              <span>${escapeHtml(sub)}</span>
              <span>${t.repairs_completed} fixed</span>
            </div>
          </div>
        `;
      })
      .join("");
  }

  function renderLogs() {
    const feed = document.getElementById("log-feed");
    feed.innerHTML = (state.logs || [])
      .map(
        (l) => `
      <div class="log-row src-${escapeHtml(l.source)} lvl-${escapeHtml(l.level)}">
        <div class="log-meta">
          <span>${escapeHtml(l.source)} · ${escapeHtml(l.level)}</span>
          <span>T+${l.tick}</span>
        </div>
        <div>${escapeHtml(l.message)}</div>
      </div>
    `
      )
      .join("");
  }

  function renderInspector() {
    if (!state || !selectedItem) return;
    const textEl = document.getElementById("inspector-text");

    if (selectedItem.kind === "asset") {
      const asset = state.assets.find((a) => a.id === selectedItem.id);
      const sns = state.sensors.find((s) => s.asset_id === selectedItem.id);
      if (!asset || !sns) return;
      const units = asset.domain === "POWER" ? ["kV", "A", "arc-dB"] : ["PSI", "L/s", "dB"];
      textEl.innerHTML =
        `<strong>${escapeHtml(asset.name)}</strong> [${escapeHtml(asset.status)} · ${asset.health}%] · ` +
        `${sns.primary_val} ${units[0]} · ${sns.secondary_val} ${units[1]} · Noise ${sns.noise_val} ${units[2]} · ` +
        `Z=${sns.z_score} (${escapeHtml(sns.health_state)}) ` +
        (asset.status === "NOMINAL"
          ? `<button class="btn-mini" id="btn-inspect-fault">Inject Fault Here</button>`
          : "");
      const btn = document.getElementById("btn-inspect-fault");
      if (btn) {
        btn.onclick = () =>
          postControl(asset.domain === "POWER" ? "inject_power" : "inject_water", { asset_id: asset.id });
      }
    } else if (selectedItem.kind === "truck") {
      const trk = state.trucks.find((t) => t.id === selectedItem.id);
      if (!trk) return;
      textEl.textContent = `${trk.callsign} (${trk.specialty}) · ${trk.status} · Incident: ${
        trk.assigned_incident_id || "None"
      } · ETA ${trk.eta_seconds}s · Completed: ${trk.repairs_completed}`;
    } else if (selectedItem.kind === "facility") {
      const fac = state.facilities.find((f) => f.id === selectedItem.id);
      if (!fac) return;
      textEl.textContent = `${fac.name} (${fac.kind.replace("_", " ")}) · Criticality ${Math.round(
        fac.criticality * 100
      )}% · ${fac.population.toLocaleString()} population served`;
    }
  }

  function pointToSegDist(px, py, x1, y1, x2, y2) {
    const dx = x2 - x1;
    const dy = y2 - y1;
    const len2 = dx * dx + dy * dy || 1;
    let t = ((px - x1) * dx + (py - y1) * dy) / len2;
    t = Math.max(0, Math.min(1, t));
    return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
  }

  canvas.addEventListener("click", (ev) => {
    if (!state) return;
    const rect = canvas.getBoundingClientRect();
    const scale = Math.min(rect.width / canvas.width, rect.height / canvas.height);
    const offsetX = (rect.width - canvas.width * scale) / 2;
    const offsetY = (rect.height - canvas.height * scale) / 2;
    const x = (ev.clientX - rect.left - offsetX) / scale;
    const y = (ev.clientY - rect.top - offsetY) / scale;

    for (const t of state.trucks) {
      const p = truckInterp[t.id] || t;
      if (Math.hypot(p.x - x, p.y - y) < 22) {
        selectedItem = { kind: "truck", id: t.id };
        renderInspector();
        return;
      }
    }
    for (const f of state.facilities) {
      if (Math.hypot(f.x - x, f.y - y) < 22) {
        selectedItem = { kind: "facility", id: f.id };
        renderInspector();
        return;
      }
    }
    let bestAsset = null;
    let bestDist = 18;
    for (const a of state.assets) {
      const d = pointToSegDist(x, y, a.x1, a.y1, a.x2, a.y2);
      if (d < bestDist) {
        bestDist = d;
        bestAsset = a;
      }
    }
    if (bestAsset) {
      selectedItem = { kind: "asset", id: bestAsset.id };
      renderInspector();
    }
  });

  function drawDelhiMap() {
    animPhase += 0.04;
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    // Subtle cartographic lat/lon graticule
    ctx.strokeStyle = "rgba(36, 44, 60, 0.25)";
    ctx.lineWidth = 1;
    for (let gx = 80; gx < canvas.width; gx += 120) {
      ctx.beginPath();
      ctx.moveTo(gx, 0);
      ctx.lineTo(gx, canvas.height);
      ctx.stroke();
    }
    for (let gy = 80; gy < canvas.height; gy += 120) {
      ctx.beginPath();
      ctx.moveTo(0, gy);
      ctx.lineTo(canvas.width, gy);
      ctx.stroke();
    }

    if (!state) {
      requestAnimationFrame(drawDelhiMap);
      return;
    }

    const geo = state.geo || {};

    // 1. Delhi Greenbelts (Central Ridge, North Ridge, Kartavya Path, Sanjay Van)
    if (geo.parks) {
      ctx.save();
      ctx.fillStyle = "rgba(18, 35, 29, 0.72)";
      ctx.strokeStyle = "rgba(38, 72, 58, 0.55)";
      ctx.lineWidth = 1;
      for (const poly of geo.parks) {
        if (!poly.length) continue;
        ctx.beginPath();
        ctx.moveTo(poly[0][0], poly[0][1]);
        for (let i = 1; i < poly.length; i++) ctx.lineTo(poly[i][0], poly[i][1]);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
      }
      ctx.restore();
    }

    // 2. Yamuna River (wide natural floodplain + inner channel)
    if (geo.yamuna_line && geo.yamuna_line.length > 1) {
      const pts = geo.yamuna_line;
      ctx.save();
      ctx.lineCap = "round";
      ctx.lineJoin = "round";

      // Floodplain bed
      ctx.strokeStyle = "rgba(16, 36, 56, 0.45)";
      ctx.lineWidth = 58;
      ctx.beginPath();
      ctx.moveTo(pts[0][0], pts[0][1]);
      for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
      ctx.stroke();

      // Main river channel
      ctx.strokeStyle = "#102a43";
      ctx.lineWidth = 28;
      ctx.beginPath();
      ctx.moveTo(pts[0][0], pts[0][1]);
      for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
      ctx.stroke();

      // River center contour
      ctx.strokeStyle = "rgba(56, 189, 248, 0.22)";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(pts[0][0], pts[0][1]);
      for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
      ctx.stroke();

      // Yamuna bridges
      if (geo.bridges) {
        ctx.strokeStyle = "#334155";
        ctx.lineWidth = 5;
        for (const b of geo.bridges) {
          ctx.beginPath();
          ctx.moveTo(b.p1[0], b.p1[1]);
          ctx.lineTo(b.p2[0], b.p2[1]);
          ctx.stroke();
        }
      }

      // Cartographic river label
      ctx.translate(pts[4][0] + 6, pts[4][1] + 22);
      ctx.rotate(1.25);
      ctx.fillStyle = "rgba(125, 211, 252, 0.42)";
      ctx.font = "600 10px Segoe UI, sans-serif";
      ctx.fillText("YAMUNA RIVER", 0, 0);
      ctx.restore();
    }

    // 3. Subtle District Labels
    if (geo.district_labels) {
      ctx.save();
      ctx.fillStyle = "rgba(148, 163, 184, 0.22)";
      ctx.font = "600 11px Segoe UI, sans-serif";
      ctx.textAlign = "center";
      for (const d of geo.district_labels) {
        ctx.fillText(d.name, d.x, d.y - 16);
      }
      ctx.restore();
    }

    // 4. Delhi Road Network
    const nodeMap = {};
    state.nodes.forEach((n) => (nodeMap[n.id] = n));

    const drawnEdges = new Set();
    ctx.save();
    ctx.strokeStyle = "#1c2330";
    ctx.lineWidth = 7;
    ctx.lineCap = "round";
    for (const n of state.nodes) {
      for (const nbId of n.neighbors) {
        const key = n.id < nbId ? `${n.id}-${nbId}` : `${nbId}-${n.id}`;
        if (drawnEdges.has(key)) continue;
        drawnEdges.add(key);
        const nb = nodeMap[nbId];
        ctx.beginPath();
        ctx.moveTo(n.x, n.y);
        ctx.lineTo(nb.x, nb.y);
        ctx.stroke();
      }
    }

    ctx.strokeStyle = "rgba(100, 116, 139, 0.16)";
    ctx.lineWidth = 1;
    drawnEdges.forEach((key) => {
      const [aId, bId] = key.split("-");
      const na = nodeMap[aId];
      const nb = nodeMap[bId];
      ctx.beginPath();
      ctx.moveTo(na.x, na.y);
      ctx.lineTo(nb.x, nb.y);
      ctx.stroke();
    });
    ctx.restore();

    // 5. Power Lines & Water Mains
    for (const asset of state.assets) {
      if (asset.domain === "POWER" && !layers.power.checked) continue;
      if (asset.domain === "WATER" && !layers.water.checked) continue;

      const isFaulted = asset.status === "FAULTED";
      const isSelected = selectedItem && selectedItem.kind === "asset" && selectedItem.id === asset.id;

      ctx.save();
      if (isFaulted) {
        const pulse = 0.55 + 0.45 * Math.sin(animPhase * 3.0);
        ctx.strokeStyle = `rgba(239, 68, 68, ${pulse})`;
        ctx.lineWidth = 4;
      } else if (asset.domain === "POWER") {
        ctx.strokeStyle = isSelected ? "#fbbf24" : "rgba(245, 158, 11, 0.65)";
        ctx.lineWidth = isSelected ? 3.5 : 1.8;
      } else {
        ctx.strokeStyle = isSelected ? "#7dd3fc" : "rgba(56, 189, 248, 0.62)";
        ctx.lineWidth = isSelected ? 3.5 : 1.8;
      }

      ctx.beginPath();
      ctx.moveTo(asset.x1, asset.y1);
      ctx.lineTo(asset.x2, asset.y2);
      ctx.stroke();
      ctx.restore();
    }

    // 6. Sensors
    if (layers.sensors.checked) {
      for (const sns of state.sensors) {
        if (sns.domain === "POWER" && !layers.power.checked) continue;
        if (sns.domain === "WATER" && !layers.water.checked) continue;

        ctx.save();
        if (sns.health_state === "QUARANTINED") {
          ctx.fillStyle = "#c084fc";
          ctx.translate(sns.x, sns.y);
          ctx.rotate(Math.PI / 4);
          ctx.fillRect(-4, -4, 8, 8);
        } else {
          ctx.beginPath();
          ctx.arc(sns.x, sns.y, sns.anomaly_score >= 0.5 ? 4 : 2.5, 0, Math.PI * 2);
          ctx.fillStyle =
            sns.anomaly_score >= 0.5 ? "#ef4444" : sns.domain === "POWER" ? "rgba(245,158,11,0.85)" : "rgba(56,189,248,0.85)";
          ctx.fill();
        }
        ctx.restore();
      }
    }

    // 7. Delhi Facilities & Landmarks (Clean vector markers, zero emojis)
    for (const fac of state.facilities) {
      ctx.save();
      const borderCol =
        fac.kind === "HOSPITAL"
          ? "#ef4444"
          : fac.kind === "POWER_PLANT" || fac.kind === "SUBSTATION"
          ? "#f59e0b"
          : fac.kind === "WATER_PLANT"
          ? "#38bdf8"
          : "#64748b";

      ctx.fillStyle = "#0e1219";
      ctx.strokeStyle = borderCol;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.arc(fac.x, fac.y, 7.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();

      // Inner glyph
      ctx.fillStyle = borderCol;
      if (fac.kind === "HOSPITAL") {
        ctx.fillRect(fac.x - 1.2, fac.y - 4, 2.4, 8);
        ctx.fillRect(fac.x - 4, fac.y - 1.2, 8, 2.4);
      } else {
        ctx.beginPath();
        ctx.arc(fac.x, fac.y, 2.4, 0, Math.PI * 2);
        ctx.fill();
      }

      ctx.font = "500 10px Segoe UI, sans-serif";
      ctx.fillStyle = "rgba(226, 232, 240, 0.85)";
      ctx.textAlign = "center";
      ctx.fillText(fac.name, fac.x, fac.y + 18);
      ctx.restore();
    }

    // 8. Active Incident Markers
    state.incidents.forEach((inc, idx) => {
      const r = 9 + ((animPhase * 7) % 14);
      const alpha = Math.max(0, 1 - (r - 9) / 14);
      ctx.save();
      ctx.strokeStyle = inc.severity_tier === "CRITICAL" ? `rgba(239, 68, 68, ${alpha})` : `rgba(245, 158, 11, ${alpha})`;
      ctx.lineWidth = 1.8;
      ctx.beginPath();
      ctx.arc(inc.x, inc.y, r, 0, Math.PI * 2);
      ctx.stroke();

      ctx.fillStyle = inc.severity_tier === "CRITICAL" ? "#ef4444" : "#f59e0b";
      ctx.beginPath();
      ctx.arc(inc.x, inc.y, 5.5, 0, Math.PI * 2);
      ctx.fill();

      // Callout pill
      const tag = `#${idx + 1} · ${Math.round(inc.severity_score)}`;
      ctx.font = "600 10px Consolas, monospace";
      const tw = ctx.measureText(tag).width + 10;
      ctx.fillStyle = "rgba(10, 13, 18, 0.88)";
      ctx.strokeStyle = inc.severity_tier === "CRITICAL" ? "#ef4444" : "#f59e0b";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.roundRect(inc.x - tw / 2, inc.y - 25, tw, 15, 3);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = "#f8fafc";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(tag, inc.x, inc.y - 17.5);
      ctx.restore();
    });

    // 9. Truck Routes & Fleet Units
    for (const trk of state.trucks) {
      const interp = truckInterp[trk.id] || { x: trk.x, y: trk.y };
      interp.x += (trk.x - interp.x) * 0.28;
      interp.y += (trk.y - interp.y) * 0.28;
      truckInterp[trk.id] = interp;

      if (layers.routes.checked && trk.route_coords && trk.route_coords.length > 1 && trk.status === "EN_ROUTE") {
        ctx.save();
        ctx.strokeStyle = trk.specialty === "POWER" ? "#f59e0b" : trk.specialty === "WATER" ? "#38bdf8" : "#34d399";
        ctx.lineWidth = 2;
        ctx.setLineDash([5, 5]);
        ctx.lineDashOffset = -animPhase * 9;
        ctx.beginPath();
        ctx.moveTo(interp.x, interp.y);
        for (let i = Math.max(0, trk.route_index + 1); i < trk.route_coords.length; i++) {
          ctx.lineTo(trk.route_coords[i].x, trk.route_coords[i].y);
        }
        ctx.stroke();
        ctx.restore();
      }

      ctx.save();
      const col =
        trk.status === "STALLED"
          ? "#ef4444"
          : trk.specialty === "POWER"
          ? "#f59e0b"
          : trk.specialty === "WATER"
          ? "#38bdf8"
          : "#34d399";

      ctx.fillStyle = "#0e1219";
      ctx.strokeStyle = col;
      ctx.lineWidth = 1.8;
      ctx.beginPath();
      ctx.roundRect(interp.x - 9, interp.y - 6.5, 18, 13, 3);
      ctx.fill();
      ctx.stroke();

      if (trk.status === "ON_SITE") {
        ctx.strokeStyle = "#34d399";
        ctx.lineWidth = 2.4;
        ctx.beginPath();
        ctx.arc(interp.x, interp.y, 13, -Math.PI / 2, -Math.PI / 2 + (Math.PI * 2 * trk.repair_progress) / 100);
        ctx.stroke();
      }

      ctx.fillStyle = col;
      ctx.font = "600 9px Consolas, monospace";
      ctx.textAlign = "center";
      ctx.fillText(trk.callsign, interp.x, interp.y - 10);
      ctx.restore();
    }

    requestAnimationFrame(drawDelhiMap);
  }

  // Event bindings
  document.getElementById("btn-autopilot").onclick = () => postControl("toggle_autopilot");
  document.getElementById("btn-pause").onclick = () => postControl("toggle_pause");
  document.getElementById("btn-reset").onclick = () => postControl("reset");
  document.getElementById("chk-ambient").onchange = () => postControl("toggle_ambient");
  document.getElementById("btn-inject-power").onclick = () => postControl("inject_power");
  document.getElementById("btn-inject-water").onclick = () => postControl("inject_water");
  document.getElementById("btn-storm").onclick = () => postControl("trigger_storm");
  document.getElementById("btn-chaos-glitch").onclick = () => postControl("chaos_sensor_glitch");
  document.getElementById("btn-chaos-stall").onclick = () => postControl("chaos_truck_stall");
  document.getElementById("btn-chaos-freeze").onclick = () => postControl("chaos_autopilot_freeze");

  document.querySelectorAll(".seg-btn[data-speed]").forEach((btn) => {
    btn.onclick = () => postControl("set_speed", { speed: Number(btn.dataset.speed) });
  });

  document.getElementById("triage-list").addEventListener("click", (ev) => {
    const dispatchBtn = ev.target.closest("[data-dispatch]");
    if (dispatchBtn) {
      ev.stopPropagation();
      postControl("manual_dispatch", { incident_id: dispatchBtn.dataset.dispatch });
      return;
    }
    const card = ev.target.closest("[data-inc-id]");
    if (card && state) {
      const inc = state.incidents.find((i) => i.id === card.dataset.incId);
      if (inc) {
        selectedItem = { kind: "asset", id: inc.asset_id };
        renderInspector();
      }
    }
  });

  const modal = document.getElementById("history-modal");
  document.getElementById("btn-history").onclick = async () => {
    modal.classList.remove("hidden");
    const res = await fetch("/api/history");
    const data = await res.json();
    document.getElementById("db-path-label").textContent = `${data.db_path} · ${data.total_incidents} incidents · ${data.total_events} events`;
    const body = document.getElementById("history-body");
    const incRows = (data.incidents || [])
      .map(
        (i) =>
          `<div class="log-row src-DISPATCH"><strong>${escapeHtml(i.incident_id)}</strong> · ${escapeHtml(
            i.asset_name
          )} · Score ${i.severity_score} (${escapeHtml(i.severity_tier)}) · ${escapeHtml(
            i.assigned_truck || "Unassigned"
          )} · <strong>${escapeHtml(i.status)}</strong></div>`
      )
      .join("");
    const evRows = (data.events || [])
      .slice(0, 20)
      .map(
        (e) =>
          `<div class="log-row src-${escapeHtml(e.source)}">[${escapeHtml(e.source)}] T+${e.tick}: ${escapeHtml(
            e.message
          )}</div>`
      )
      .join("");
    body.innerHTML = `<strong>Recorded Incidents</strong>${incRows || "<div>None yet</div>"}<strong style="margin-top:8px">Recent Events</strong>${evRows}`;
  };
  document.getElementById("btn-close-modal").onclick = () => modal.classList.add("hidden");

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  fetch("/api/state")
    .then((r) => r.json())
    .then(applyState)
    .catch(() => {});
  connectStream();
  requestAnimationFrame(drawDelhiMap);
})();
