/* Non-invasive ECharts Apple Light-Mode Palette Adapter (preserves 100% of all 20+ charts) */
(function () {
  if (!window.echarts) return;
  const _origInit = window.echarts.init.bind(window.echarts);
  const _instances = new Set();

  const LIGHT_COLOR_MAP = {
    "#cbd5e1": "#1d1d1f",
    "#e2e8f0": "#1d1d1f",
    "#ffffff": "#1d1d1f",
    "#fff": "#1d1d1f",
    "#94a3b8": "#6e6e73",
    "#38bdf8": "#0071e3",
    "#22d3ee": "#0071e3",
    "#10b981": "#248a3d",
    "#f59e0b": "#ff9500",
    "#ef4444": "#ff3b30",
    "#a78bfa": "#5856d6",
    "#0b1324": "#eef2f6",
    "#0f172a": "#eef2f6",
    "#1e293b": "#f1f5f9",
    "rgba(51,65,85,0.4)": "rgba(0,0,0,0.06)",
    "rgba(51, 65, 85, 0.4)": "rgba(0,0,0,0.06)",
    "rgba(148,163,184,0.2)": "rgba(0,0,0,0.06)",
  };

  const TEXT_PARENT_KEYS = new Set(["textStyle", "axisLabel", "label", "nameTextStyle", "title", "subtextStyle"]);
  const DARK_BG_KEYS = new Set(["#0b1324", "#0f172a", "#1e293b"]);

  function adaptLight(obj, parentKey) {
    if (!obj || typeof obj !== "object") return obj;
    if (Array.isArray(obj)) {
      // Colour ramps such as visualMap.inRange.color are plain string arrays, so map them here
      return obj.map((item) => (typeof item === "string" && parentKey === "color" ? LIGHT_COLOR_MAP[item.toLowerCase()] || item : adaptLight(item, parentKey)));
    }
    const out = {};
    for (const [k, v] of Object.entries(obj)) {
      if (typeof v === "string") {
        const low = v.trim().toLowerCase();
        // Keep white label text on colored graph/bar pills and white slice borders in light mode
        if (k === "color" && (low === "#fff" || low === "#ffffff") && parentKey === "label") {
          out[k] = v;
        } else if (k === "borderColor" && (low === "#fff" || low === "#ffffff")) {
          out[k] = v;
        } else if (k === "color" && DARK_BG_KEYS.has(low) && TEXT_PARENT_KEYS.has(parentKey)) {
          // Preserve explicitly dark text colors chosen for light mode
          out[k] = v;
        } else {
          out[k] = LIGHT_COLOR_MAP[low] || v;
        }
      } else if (v && typeof v === "object") {
        out[k] = adaptLight(v, k);
      } else {
        out[k] = v;
      }
    }
    return out;
  }

  // Legend markers use itemStyle.color; copy the line colour over so legend and line always match
  function matchLegendToLine(opt) {
    if (!opt || !Array.isArray(opt.series)) return opt;
    return Object.assign({}, opt, {
      series: opt.series.map((s) =>
        s && s.type === "line" && s.lineStyle && s.lineStyle.color && !(s.itemStyle && s.itemStyle.color)
          ? Object.assign({}, s, { itemStyle: Object.assign({}, s.itemStyle, { color: s.lineStyle.color }) })
          : s
      ),
    });
  }

  window.echarts.init = function (...args) {
    const inst = _origInit(...args);
    const _origSetOption = inst.setOption.bind(inst);
    inst._lastRawOption = null;
    inst.setOption = function (opt, ...rest) {
      inst._lastRawOption = opt;
      const isDark = document.body.classList.contains("apple-dark");
      const finalOpt = matchLegendToLine(isDark ? opt : adaptLight(opt, ""));
      return _origSetOption(finalOpt, ...rest);
    };
    _instances.add(inst);
    return inst;
  };

  function preserveDataZoom(inst, rawOpt) {
    if (!rawOpt || !rawOpt.dataZoom) return rawOpt;
    try {
      const cur = inst.getOption();
      if (!cur || !Array.isArray(cur.dataZoom) || !cur.dataZoom.length) return rawOpt;
      const cloned = Object.assign({}, rawOpt);
      const srcDz = Array.isArray(rawOpt.dataZoom) ? rawOpt.dataZoom : [rawOpt.dataZoom];
      cloned.dataZoom = srcDz.map((dz, idx) => {
        const live = cur.dataZoom[idx];
        if (!live) return dz;
        const merged = Object.assign({}, dz);
        if (typeof live.start === "number") merged.start = live.start;
        if (typeof live.end === "number") merged.end = live.end;
        if (live.startValue !== undefined) merged.startValue = live.startValue;
        if (live.endValue !== undefined) merged.endValue = live.endValue;
        return merged;
      });
      return cloned;
    } catch (_) {
      return rawOpt;
    }
  }

  window.applyAppleTheme = function (mode, notifyParent = false) {
    const wantDark = mode === "dark";
    document.body.classList.toggle("apple-dark", wantDark);
    try { localStorage.setItem("platform_theme", wantDark ? "dark" : "light"); } catch (_) {}
    const btn = document.getElementById("apple-theme-toggle");
    if (btn) btn.textContent = wantDark ? "☀️ Apple 浅色" : "🌙 原版深色";
    _instances.forEach((inst) => {
      if (inst._lastRawOption && !inst.isDisposed()) {
        const optWithZoom = preserveDataZoom(inst, inst._lastRawOption);
        inst.setOption(optWithZoom, true);
      }
    });
    if (notifyParent && window.parent && window.parent !== window) {
      try { window.parent.postMessage({ type: "THEME_CHANGED", theme: wantDark ? "dark" : "light" }, "*"); } catch (_) {}
    }
  };

  window.toggleAppleTheme = function () {
    const nextMode = document.body.classList.contains("apple-dark") ? "light" : "dark";
    window.applyAppleTheme(nextMode, true);
  };

  window.addEventListener("DOMContentLoaded", () => {
    try {
      if (localStorage.getItem("platform_theme") === "dark") {
        document.body.classList.add("apple-dark");
        const btn = document.getElementById("apple-theme-toggle");
        if (btn) btn.textContent = "☀️ Apple 浅色";
      }
    } catch (_) {}
  });
})();
