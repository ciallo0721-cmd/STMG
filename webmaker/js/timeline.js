/* ==========================================================================
   STMG 制作器 · Timeline 面板（底）
   --------------------------------------------------------------------------
   5 条轨：相机 / 背景 / 立绘 / 音频 / 文本。
   片段来自剧本里的 S.camera / S.cg / S.character / S.play / 台词，
   按行号排开，宽度 = 到同轨下一段为止。

   第一版只做「只读 + 定位」：
     点片段   -> 跳到对应行
     拖播放头 -> 定位到那一行
   不做轨道编辑（工期控制，契约 5.2 第 4 条）。
   ========================================================================== */
(function () {
  "use strict";

  var U = window.STMGUnity;
  var H = window.STMGHierarchy;
  var $ = function (id) { return document.getElementById(id); };

  var PX_PER_LINE = 9;        // 每行占多少像素
  var TRACKS = [
    { key: "camera", name: "相机", dot: "#7a5ec9", cls: "camera", match: { call: "camera" } },
    { key: "bg", name: "背景", dot: "#3f8fd0", cls: "bg", match: { call: ["cg", "bg", "background"] } },
    { key: "sprite", name: "立绘", dot: "#3fa87a", cls: "sprite", match: { call: "character" } },
    { key: "audio", name: "音频", dot: "#d08a3f", cls: "audio", match: { call: ["play", "sound", "voice"] } },
    { key: "text", name: "文本", dot: "#8a8a8a", cls: "text", match: { say: true } }
  ];

  var dragging = false;

  /* ---------------- 收集片段 ---------------- */
  function collect(model) {
    var out = {};
    TRACKS.forEach(function (t) { out[t.key] = []; });

    if (!model) return out;

    (model.calls || []).forEach(function (c) {
      TRACKS.forEach(function (t) {
        var m = t.match.call;
        if (!m) return;
        var hit = Array.isArray(m) ? m.indexOf(c.method) >= 0 : c.method === m;
        if (!hit) return;
        out[t.key].push({ line: c.line, label: describe(c), kind: t.cls });
      });
    });

    (model.says || []).forEach(function (s) {
      out.text.push({
        line: s.line,
        label: s.who ? (s.who + " " + s.text) : s.text,
        kind: "text"
      });
    });

    /* 同一轨里按行号排好，再算出每段到哪儿结束 */
    TRACKS.forEach(function (t) {
      var list = out[t.key];
      list.sort(function (a, b) { return a.line - b.line; });
      for (var i = 0; i < list.length; i++) {
        var end = (i + 1 < list.length) ? list[i + 1].line : list[i].line + 3;
        list[i].end = Math.max(end, list[i].line + 1);
      }
    });

    return out;
  }

  function describe(call) {
    var args = String(call.args || "").trim();
    if (!args) return call.method;
    /* 把参数里第一个引号串（一般是素材路径）提出来当标题 */
    var m = /"([^"]*)"/.exec(args);
    var head = m ? m[1] : args.split(/[,;]/)[0];
    head = String(head).replace(/^["']|["']$/g, "");
    if (head.length > 26) head = head.slice(0, 24) + "…";
    return call.method + (head ? " " + head : "");
  }

  /* ---------------- 渲染 ---------------- */
  function render() {
    var names = $("tl-names");
    var ruler = $("tl-ruler");
    var tracks = $("tl-tracks");
    var content = $("tl-content");
    var info = $("timeline-info");
    if (!names || !tracks) return;

    var model = H ? H.getModel() : null;
    var clips = collect(model);
    var total = model ? Math.max(1, model.lines) : 1;
    var width = Math.max(total * PX_PER_LINE, 240);

    names.innerHTML = "";
    ruler.innerHTML = "";
    tracks.innerHTML = "";

    /* 左边的轨名 */
    var spacer = document.createElement("div");
    spacer.className = "tl-name";
    spacer.style.height = "22px";
    spacer.style.background = "transparent";
    spacer.style.borderBottom = "1px solid #1e1e1e";
    names.appendChild(spacer);

    TRACKS.forEach(function (t) {
      var row = document.createElement("div");
      row.className = "tl-name";
      var dot = document.createElement("span");
      dot.className = "n-dot";
      dot.style.background = t.dot;
      row.appendChild(dot);
      var nm = document.createElement("span");
      nm.textContent = t.name;
      row.appendChild(nm);
      var cnt = document.createElement("span");
      cnt.style.marginLeft = "auto";
      cnt.style.color = "#6e6e6e";
      cnt.style.fontSize = "10.5px";
      cnt.textContent = String(clips[t.key].length);
      row.appendChild(cnt);
      names.appendChild(row);
    });

    /* 刻度尺 */
    var step = total > 200 ? 50 : (total > 80 ? 20 : 10);
    for (var ln = 1; ln <= total; ln += step) {
      var tick = document.createElement("div");
      tick.className = "tl-tick";
      tick.style.left = ((ln - 1) * PX_PER_LINE) + "px";
      tick.textContent = String(ln);
      ruler.appendChild(tick);
    }

    /* 轨道 + 片段 */
    TRACKS.forEach(function (t) {
      var row = document.createElement("div");
      row.className = "tl-row";
      clips[t.key].forEach(function (c) {
        var el = document.createElement("div");
        el.className = "tl-clip " + c.kind;
        el.style.left = ((c.line - 1) * PX_PER_LINE) + "px";
        el.style.width = Math.max(14, (c.end - c.line) * PX_PER_LINE) + "px";
        el.textContent = c.label;
        el.title = c.label + "（第 " + c.line + " 行）";
        el.onclick = function (e) {
          e.stopPropagation();
          jumpTo(c.line);
        };
        row.appendChild(el);
      });
      tracks.appendChild(row);
    });

    content.style.width = width + "px";
    if (info) {
      info.textContent = "只读 · " + TRACKS.length + " 条轨 · " + total + " 行";
    }

    /* 重画之后保留播放头原来的位置 */
    var ph = playheadEl();
    setPlayhead(lineFromX(ph ? (parseFloat(ph.style.left) || 0) : 0));
  }

  /* ---------------- 播放头 ---------------- */
  function playheadEl() { return $("tl-playhead"); }

  function setPlayhead(line) {
    var ph = playheadEl();
    if (!ph) return;
    var x = (line - 1) * PX_PER_LINE;
    ph.style.left = x + "px";
    ph.dataset.line = String(line);
  }

  function lineFromX(x) {
    return Math.max(1, Math.round(x / PX_PER_LINE) + 1);
  }

  function jumpTo(line) {
    var app = window.STMG_APP;
    if (app && app.gotoLine) app.gotoLine(line);
    setPlayhead(line);
  }

  function bindPlayhead() {
    var ph = playheadEl();
    if (!ph) return;
    ph.classList.add("on");

    function moveTo(clientX) {
      var scroll = $("tl-scroll");
      var content = $("tl-content");
      if (!scroll || !content) return;
      var r = scroll.getBoundingClientRect();
      var cr = content.getBoundingClientRect();
      var x = clientX - cr.left;
      if (x < 0) x = 0;
      var line = lineFromX(x);
      setPlayhead(line);
      var st = $("sb-pos");
      if (st) st.textContent = "行 " + line;
    }

    ph.addEventListener("mousedown", function (e) {
      e.preventDefault();
      e.stopPropagation();
      dragging = true;
      ph.classList.add("on");
      document.body.style.cursor = "ew-resize";
      moveTo(e.clientX);
    });

    document.addEventListener("mousemove", function (e) {
      if (!dragging) return;
      moveTo(e.clientX);
    });

    document.addEventListener("mouseup", function (e) {
      if (!dragging) return;
      dragging = false;
      document.body.style.cursor = "";
      var line = parseInt(playheadEl().dataset.line, 10) || 1;
      jumpTo(line);
    });

    /* 点刻度尺也能定位 */
    var ruler = $("tl-ruler");
    if (ruler) {
      ruler.addEventListener("click", function (e) {
        var content = $("tl-content");
        var cr = content.getBoundingClientRect();
        jumpTo(lineFromX(e.clientX - cr.left));
      });
    }
  }

  var panel = {
    init: function () {
      bindPlayhead();
      render();

      U.on("script-changed", function () { render(); });
      U.on("file-opened", function () { render(); });
      U.on("cursor-moved", function (p) {
        if (p && p.line) setPlayhead(p.line);
      });
    },
    render: render,
    setPlayhead: setPlayhead,
    getPlayhead: function () { return playheadEl(); }
  };

  window.STMGTimeline = panel;
  if (U && U.register) U.register("timeline", panel);
})();
