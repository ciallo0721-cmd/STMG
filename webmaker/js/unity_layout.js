/* ==========================================================================
   STMG 制作器 · Unity 风格布局骨架
   --------------------------------------------------------------------------
   职责：
     1. 事件总线（Unity 层内部 + 和 app.js 之间通信的唯一通道）
     2. 菜单栏（文件 / 编辑 / 游戏对象 / 窗口 / 帮助）
     3. 三条分隔条：Hierarchy 宽 / Scene-Code 高 / Inspector 宽
     4. 播放控件：▶ 接 app.js 的运行，‖ 只遮挡预览（不停引擎），■ 接停止
     5. 面板显隐（窗口菜单）+ 状态栏
   --------------------------------------------------------------------------
   对外：
     window.STMGUnity.setApi(api)   由 app.js 注入能力（见 app.js 结尾）
     window.STMGUnity.on(ev, fn)     订阅事件
     window.STMGUnity.emit(ev, data) 广播事件
     window.STMGUnity.panels         各面板实例（hierarchy / inspector / timeline）
   ========================================================================== */
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };

  /* ---------------- 事件总线 ---------------- */
  var listeners = {};
  var api = {};
  var panels = {};
  var booted = false;

  function on(ev, fn) {
    (listeners[ev] = listeners[ev] || []).push(fn);
  }
  function off(ev, fn) {
    var a = listeners[ev];
    if (!a) return;
    var i = a.indexOf(fn);
    if (i >= 0) a.splice(i, 1);
  }
  function emit(ev, data) {
    var a = listeners[ev];
    if (!a) return;
    a.slice().forEach(function (fn) {
      try { fn(data); }
      catch (e) { console.error("[Unity] 事件「" + ev + "」处理出错：", e); }
    });
  }

  /* ---------------- 小工具 ---------------- */
  function esc(s) {
    return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }

  /* 简易浮层提示（帮助 / 关于这类信息用） */
  function dialog(title, html) {
    var mask = document.createElement("div");
    mask.className = "u-dialog-mask";
    mask.innerHTML = '<div class="u-dialog"><h3>' + esc(title) + "</h3>"
      + '<div class="u-dialog-body">' + html + "</div>"
      + '<div class="u-dialog-foot"><button class="btn primary">知道了</button></div></div>';
    document.body.appendChild(mask);
    function close() { mask.remove(); }
    mask.addEventListener("click", function (e) {
      if (e.target === mask) close();
    });
    mask.querySelector("button").onclick = close;
    return { close: close };
  }

  /* ---------------- 菜单栏 ---------------- */
  /* 菜单项尽量直接点顶栏上已经存在的按钮，保证原有功能一条都不少。
     只有 Unity 风格布局自己的动作（面板显隐 / 标签跳转）才自己实现。 */
  var MENU_ACTIONS = {
    /* 文件 */
    "new": function () { click("btn-new"); },
    "import": function () { click("btn-import"); },
    "export": function () { click("btn-export"); },
    "save": function () { api.save && api.save(); },
    /* 编辑 */
    "find": function () { click("btn-find"); },
    "check": function () { click("btn-check"); },
    "issue": function () { $("issues").classList.toggle("collapsed"); },
    /* 游戏对象 */
    "goto-start": function () { jumpLabel("Start"); },
    "prev-label": function () { stepLabel(-1); },
    "next-label": function () { stepLabel(1); },
    "refresh-tree": function () {
      if (panels.hierarchy && panels.hierarchy.render) panels.hierarchy.render();
      emit("files-changed");
      emit("layout-changed");
    },
    /* 窗口 */
    "toggle-hierarchy": function () { toggleBody("hier-hidden"); },
    "toggle-scene": function () { toggleScene(); },
    "toggle-code": function () { toggleBody("code-hidden"); },
    "toggle-inspector": function () { toggleInspector(); },
    "toggle-timeline": function () { toggleBody("tl-hidden"); },
    "reset-layout": function () { resetLayout(); },
    /* 帮助 */
    "shortcuts": function () {
      dialog("快捷键一览", [
        "<table class='u-kv'>",
        "<tr><td>Ctrl+S</td><td>保存到浏览器</td></tr>",
        "<tr><td>Ctrl+N</td><td>新建 / 打开项目</td></tr>",
        "<tr><td>Ctrl+O</td><td>导入素材 / 项目</td></tr>",
        "<tr><td>Ctrl+F</td><td>查找替换</td></tr>",
        "<tr><td>Ctrl+B</td><td>剧本体检</td></tr>",
        "<tr><td>Ctrl+W</td><td>关闭当前标签页</td></tr>",
        "<tr><td>F5</td><td>运行预览</td></tr>",
        "<tr><td>Shift+F5</td><td>停止预览</td></tr>",
        "<tr><td>Esc</td><td>关掉弹窗 / 查找条</td></tr>",
        "</table>"
      ].join(""));
    },
    "about": function () {
      dialog("关于 STMG 制作器",
        "<p>Unity 风格工作台 · 第 4 期单元 B</p>"
        + "<p>左 Hierarchy、中 Scene + Code、右 Inspector、底 Timeline。</p>"
        + "<p class='u-dim'>纯静态前端，零依赖，离线可用。</p>");
    }
  };

  function click(id) {
    var el = $(id);
    if (el && typeof el.onclick === "function") el.onclick();
  }

  function currentPlatform() {
    var el = $("platform-select");
    return el ? el.value : "desktop";
  }

  function bindMenus() {
    var menus = $("u-menus");
    if (!menus) return;

    menus.addEventListener("click", function (e) {
      var btn = e.target.closest(".u-menu-btn");
      if (!btn) return;
      e.stopPropagation();
      var menu = btn.parentNode;
      var wasOpen = menu.classList.contains("open");
      closeAllMenus();
      if (!wasOpen) menu.classList.add("open");
    });

    menus.addEventListener("click", function (e) {
      var item = e.target.closest("[data-act]");
      if (!item) return;
      e.stopPropagation();
      closeAllMenus();
      var act = item.dataset.act;
      var fn = MENU_ACTIONS[act];
      if (fn) fn();
    });

    document.addEventListener("click", closeAllMenus);
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") closeAllMenus();
    });
  }

  function closeAllMenus() {
    Array.prototype.forEach.call(document.querySelectorAll(".u-menu.open"), function (m) {
      m.classList.remove("open");
    });
  }

  /* ---------------- 面板显隐 ---------------- */
  function toggleBody(cls) {
    document.body.classList.toggle(cls);
    emit("layout-changed");
  }

  function toggleInspector() {
    /* 窄屏是抽屉，宽屏是收列 —— 两种表现都算「折叠」 */
    if (window.innerWidth <= 1100) {
      document.body.classList.toggle("insp-drawer");
    } else {
      toggleBody("insp-hidden");
    }
    emit("layout-changed");
  }

  function toggleScene() {
    var main = $("main");
    var pane = $("preview-pane");
    if (main.classList.contains("no-preview")) {
      main.classList.remove("no-preview");
      if (pane) pane.classList.remove("collapsed");
      var wrap = $("preview-frame-wrap");
      var empty = $("preview-empty");
      if (wrap) wrap.classList.add("on");
      if (empty) empty.classList.add("hide");
    } else {
      main.classList.add("no-preview");
      if (pane) pane.classList.add("collapsed");
      var w2 = $("preview-frame-wrap");
      var e2 = $("preview-empty");
      if (w2) w2.classList.remove("on");
      if (e2) e2.classList.remove("hide");
    }
    emit("layout-changed");
  }

  function resetLayout() {
    document.body.classList.remove("hier-hidden", "code-hidden", "tl-hidden", "insp-hidden", "insp-drawer");
    var main = $("main");
    if (main) main.classList.remove("no-preview");
    var pane = $("preview-pane");
    if (pane) pane.classList.remove("collapsed");
    var wrap = $("preview-frame-wrap");
    var empty = $("preview-empty");
    if (wrap) wrap.classList.add("on");
    if (empty) empty.classList.add("hide");
    document.documentElement.style.setProperty("--u-hier-w", "260px");
    document.documentElement.style.setProperty("--u-insp-w", "300px");
    document.documentElement.style.setProperty("--u-scene-h", "42%");
    emit("layout-changed");
  }

  /* ---------------- 分隔条拖拽 ---------------- */
  function bindSplits() {
    var doc = document.documentElement;

    /* 左侧：Hierarchy 宽度 */
    dragCol($("vsplit-a"), function (clientX) {
      var w = clamp(clientX, 180, 460);
      doc.style.setProperty("--u-hier-w", w + "px");
    });

    /* 右侧：Inspector 宽度（从窗口右边缘往回算） */
    dragCol($("vsplit-b"), function (clientX) {
      var total = $("main").clientWidth;
      var w = clamp(total - clientX, 220, 560);
      doc.style.setProperty("--u-insp-w", w + "px");
    });

    /* 中间：Scene / Code 的高度比例 */
    var h = $("hsplit-center");
    if (!h) return;
    h.addEventListener("mousedown", function (e) {
      e.preventDefault();
      h.classList.add("drag");
      var center = $("center");
      var move = function (ev) {
        var r = center.getBoundingClientRect();
        var pct = clamp(((ev.clientY - r.top) / r.height) * 100, 12, 88);
        doc.style.setProperty("--u-scene-h", pct.toFixed(1) + "%");
      };
      var up = function () {
        h.classList.remove("drag");
        document.removeEventListener("mousemove", move);
        document.removeEventListener("mouseup", up);
        document.body.style.cursor = "";
      };
      document.body.style.cursor = "row-resize";
      document.addEventListener("mousemove", move);
      document.addEventListener("mouseup", up);
    });
  }

  function dragCol(el, onMove) {
    if (!el) return;
    el.addEventListener("mousedown", function (e) {
      e.preventDefault();
      el.classList.add("drag");
      var move = function (ev) { onMove(ev.clientX); };
      var up = function () {
        el.classList.remove("drag");
        document.removeEventListener("mousemove", move);
        document.removeEventListener("mouseup", up);
        document.body.style.cursor = "";
        emit("layout-changed");
      };
      document.body.style.cursor = "col-resize";
      document.addEventListener("mousemove", move);
      document.addEventListener("mouseup", up);
    });
  }

  /* ---------------- 播放控件 ---------------- */
  function bindPlay() {
    /* ▶ 与 ■ 由 app.js 绑定（run / stopRun），这里只管 ‖ */
    var pause = $("btn-pause");
    if (!pause) return;
    pause.onclick = function () {
      var body = $("preview-body");
      var mask = $("preview-paused");
      var on = !body.classList.contains("preview-pause");
      body.classList.toggle("preview-pause", on);
      if (mask) mask.classList.toggle("on", on);
      pause.classList.toggle("on", on);
      var status = $("preview-status");
      if (status && on) status.textContent = "已暂停";
      else if (status && !on) status.textContent = "运行中";
    };
  }

  /* ---------------- 工具栏 / 状态栏 ---------------- */
  function bindToolbar() {
    var sel = $("platform-select");
    if (sel) {
      sel.onchange = function () {
        emit("platform-changed", sel.value);
      };
    }

    var findCode = $("btn-find-code");
    if (findCode) findCode.onclick = function () { click("btn-find"); };

    var issuesToggle = $("btn-issues-toggle");
    if (issuesToggle) {
      issuesToggle.onclick = function () { $("issues").classList.toggle("collapsed"); };
    }

    var inspClose = $("btn-inspector-close");
    if (inspClose) inspClose.onclick = function () { toggleInspector(); };

    var tlClose = $("btn-timeline-close");
    if (tlClose) tlClose.onclick = function () { toggleBody("tl-hidden"); };
  }

  function setStatus() {
    /* 由各面板通过 emit('status', {...}) 汇总刷新 */
    var st = statusCache;
    if (st.pos != null) $("sb-pos").textContent = "行 " + st.pos.line + "，列 " + st.pos.col;
    if (st.zoom != null) $("sb-zoom").textContent = "缩放 " + st.zoom;
    if (st.issues != null) $("sb-issues").textContent = "问题 " + st.issues;
    if (st.slot != null) $("sb-slot").textContent = "存档位：" + st.slot;
  }
  var statusCache = { pos: null, zoom: null, issues: null, slot: "—" };

  /* ---------------- 标签跳转（游戏对象菜单） ---------------- */
  function jumpLabel(name) {
    if (panels.hierarchy && panels.hierarchy.gotoLabel) panels.hierarchy.gotoLabel(name);
  }
  function stepLabel(dir) {
    if (panels.hierarchy && panels.hierarchy.stepLabel) panels.hierarchy.stepLabel(dir);
  }

  /* ---------------- 对外 ---------------- */
  var STMGUnity = {
    version: "1.0",
    on: on,
    off: off,
    emit: emit,
    panels: panels,
    setApi: function (a) { api = a || {}; },
    getApi: function () { return api; },
    esc: esc,
    clamp: clamp,
    dialog: dialog,

    /* 面板登记：各面板脚本在 app.js 之前加载，先把自己塞进来 */
    register: function (name, obj) { panels[name] = obj; return obj; },

    /* 状态栏汇总 */
    setStatus: function (patch) {
      var k;
      for (k in patch) {
        if (Object.prototype.hasOwnProperty.call(patch, k)) statusCache[k] = patch[k];
      }
      setStatus();
    },

    /* 由 app.js 在初始化末尾调用 */
    boot: function () {
      if (booted) return;
      booted = true;
      bindMenus();
      bindSplits();
      bindPlay();
      bindToolbar();

      Object.keys(panels).forEach(function (name) {
        var p = panels[name];
        if (p && typeof p.init === "function") {
          try { p.init(); }
          catch (e) { console.error("[Unity] 面板「" + name + "」初始化失败：", e); }
        }
      });

      on("status", setStatus);
      setStatus();
      emit("unity-booted");
    }
  };

  window.STMGUnity = STMGUnity;
})();
