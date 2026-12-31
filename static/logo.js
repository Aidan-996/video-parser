/* VideoDL - 多平台视频解析下载器
   Copyright (c) 2027 Aidan-996 · MIT License(见仓库根目录的 LICENSE) */

/* VideoDL 标志:线框圆环面(torus)。Canvas 实时绘制,圆环缓慢自转并轻轻翻滚。
 * 用法:<span class="logo"><canvas data-logo></canvas></span>
 * 没有 JS 时显示 .logo 背景里的静态 logo.svg。静态版由 tools/make_logo.py 生成,几何与配色和这里一致。
 */
(() => {
  const R = 1.0, r = 0.46;      // 主环半径 / 管半径
  const F = 3.6;                // 透视焦距
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const items = [];
  // ?still:只绘制一帧、不循环(截图 / 低功耗场景);静态帧固定用一个中间时刻的姿态
  const STILL = new URLSearchParams(location.search).has("still");
  const STILL_T = 1800;

  function setup(canvas) {
    const css = canvas.clientWidth || 40;
    // 大尺寸装饰画布(首屏背景)限制像素比并减淡辉光,避免每帧重绘拖慢页面
    const big = css > 300;
    const dpr = clamp(window.devicePixelRatio || 1, 1, big ? 1.5 : 2.5);
    canvas.width = Math.round(css * dpr);
    canvas.height = Math.round(css * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    // 网格密度随尺寸变化:小图标线少而粗,大图线密而细
    const st = {
      canvas, ctx, css, big,
      U: clamp(Math.round(css * 0.45), 12, 44),   // 截面圆圈数
      V: clamp(Math.round(css * 0.16), 5, 13),    // 纬线圈数
      lw: clamp(css * 0.03, 0.9, 2.2),
      scale: css / (2 * (R + r)) * 0.9,
      stars: [],
    };
    if (css >= 56) {
      // 几颗静态位置的星星,缓慢闪烁
      st.stars = [[0.14, 0.17, 0.9, 0], [0.84, 0.22, 0.7, 1.3], [0.2, 0.81, 0.8, 2.1], [0.88, 0.77, 1.0, 0.6], [0.55, 0.1, 0.6, 1.8]];
    }
    const i = items.findIndex((x) => x.canvas === canvas);
    if (i >= 0) items[i] = st; else items.push(st);
    // 重设画布尺寸会清空内容:静态模式下在这里同步补画一帧,避免截图时恰好是空白
    if (STILL) draw(st, STILL_T);
  }

  function project(x, y, z, cT, sT) {
    // 绕 X 轴倾斜(俯视)
    const y1 = y * cT - z * sT;
    const z1 = y * sT + z * cT;
    const s = F / (F - z1);
    return [x * s, y1 * s, z1];
  }

  function draw(st, t) {
    const { ctx, css, U, V, lw, scale } = st;
    const w = css, h = css, cx = w / 2, cy = h / 2 + w * 0.025;
    ctx.clearRect(0, 0, w, h);

    for (const [sx, sy, sr, ph] of st.stars) {
      ctx.globalAlpha = 0.35 + 0.45 * (0.5 + 0.5 * Math.sin(t * 0.0012 + ph));
      ctx.fillStyle = "#fff";
      ctx.beginPath();
      ctx.arc(sx * w, sy * h, sr * (w / 128), 0, Math.PI * 2);
      ctx.fill();
    }

    const tilt = 1.02 + 0.18 * Math.sin(t * 0.00055);   // 约 58°,随时间 ±10°
    const spin = t * 0.0005;
    const roll = 0.18 * Math.sin(t * 0.00033);
    const cT = Math.cos(tilt), sT = Math.sin(tilt), cZ = Math.cos(roll), sZ = Math.sin(roll);

    const far = new Path2D(), mid = new Path2D(), near = new Path2D();
    const buckets = [far, mid, near];
    const emit = (pts) => {
      for (let i = 1; i < pts.length; i++) {
        const [x1, y1, z1] = pts[i - 1], [x2, y2, z2] = pts[i];
        const d = z1 + z2;
        const p = d < -0.9 ? far : d < 0.9 ? mid : near;
        p.moveTo(cx + x1 * scale, cy - y1 * scale);
        p.lineTo(cx + x2 * scale, cy - y2 * scale);
      }
    };
    const sample = (fix, n, aroundU) => {
      const pts = [];
      for (let i = 0; i <= n; i++) {
        const a = (2 * Math.PI * i) / n;
        const u = aroundU ? a : fix, v = aroundU ? fix : a;
        const ring = R + r * Math.cos(v);
        // 先绕环轴自转,倾斜后再在画面内轻微旋转(roll)
        const x = ring * Math.cos(u + spin), z = ring * Math.sin(u + spin), y = r * Math.sin(v);
        const [px, py, pz] = project(x, y, z, cT, sT);
        pts.push([px * cZ - py * sZ, px * sZ + py * cZ, pz]);
      }
      return pts;
    };
    const vPts = Math.max(48, U * 3);
    for (let j = 0; j < V; j++) emit(sample((2 * Math.PI * j) / V, vPts, true));
    for (let i = 0; i < U; i++) emit(sample((2 * Math.PI * i) / U, 24, false));

    const grad = ctx.createLinearGradient(0, h * 0.08, w * 0.12, h * 0.92);
    grad.addColorStop(0, "#f8c88e");
    grad.addColorStop(0.5, "#7cf0dc");
    grad.addColorStop(1, "#f8c88e");
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.strokeStyle = grad;
    ctx.lineWidth = lw;
    ctx.shadowColor = "rgba(94, 234, 212, 0.55)";
    ctx.shadowBlur = w * (st.big ? 0.05 : 0.14);
    [0.38, 0.7, 1].forEach((alpha, i) => {
      ctx.globalAlpha = alpha;
      ctx.stroke(buckets[i]);
    });
    ctx.globalAlpha = 1;
    ctx.shadowBlur = 0;
  }

  function loop(t) {
    if (!document.hidden) {
      const vh = window.innerHeight;
      for (const st of items) {
        // 滚出视口的画布(首屏背景)跳过绘制
        const top = st.canvas.getBoundingClientRect().top;
        if (top > vh || top + st.css < 0) continue;
        draw(st, t);
      }
    }
    requestAnimationFrame(loop);
  }

  const init = () => document.querySelectorAll("canvas[data-logo]").forEach(setup);
  init();
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  if ("ResizeObserver" in window) {
    const ro = new ResizeObserver((entries) => entries.forEach((e) => setup(e.target)));
    document.querySelectorAll("canvas[data-logo]").forEach((c) => ro.observe(c));
  }
  if (!STILL) requestAnimationFrame(loop);
})();
