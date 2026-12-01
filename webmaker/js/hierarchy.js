/* ==========================================================================
   STMG 制作器 · Hierarchy 面板（左）
   --------------------------------------------------------------------------
   上半：剧本标签树
       从当前剧本（默认 script.stm）里解析出所有「顶层标签」（Start:、Chapter1: 这种），
       点一下跳到编辑器对应行，并在行号槽里高亮一下。
   下半：资源树
       原来那棵文件树挪进来，按「脚本 / 图片 / 音频 / 其它」分组。

   解析全部按正则做，尽量宽容：解析不了就显示提示，绝不让编辑器崩。

   对外：
     window.STMGHierarchy.parse(text)   解析剧本，返回 {labels, calls, says}
     window.STMGHierarchy.render()      重画标签树
     window.STMGHierarchy.renderTree(box)  重画资源树
   ========================================================================== */
(function () {
  "use strict";

  var U = window.STMGUnity;
  var $ = function (id) { return document.getElementById(id); };

  /* ---------------- 剧本语法（对齐 stmg/parser.py） ---------------- */
  var LABEL_RE = /^([A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff]*)\s*:\s*$/;
  /* 保留字：这些词后面跟冒号是关键字，不是标签（start 不算，它是合法入口标签） */
  var RESERVED = {
    choose: 1, if: 1, else: 1, elif: 1, endif: 1,
    endchoose: 1, question: 1, set: 1
  };
  var SAY_RE = /^([^"\s][^"]*?)\s*[:：]?\s*(".*)$/;
  var BARE_SAY_RE = /^(".*)$/;
  var OPTIONS_RE = /^\s*(?:"[^"]*"\s*[:：]?\s*)+\s*$/;
  var CALL_RE = /^([A-Za-z_][\w-]*(?:\.[A-Za-z_][\w-]*)*)\s*\((.*)\)\s*$/;
  var CONTROL_RE = /^(Call|include|Return|Repeat|While|If|Else|Elif|EndIf|EndChoose|SET|Set|set|Achieve)\b/i;
  var CTRL_OPEN_RE = /^(If|Choose|Repeat|While)\b/i;
  var CTRL_CLOSE_RE = /^(EndIf|EndChoose)\b/i;

  function isReserved(name) {
    return !!RESERVED[String(name || "").toLowerCase()];
  }

  /* ---------------- 解析剧本 ---------------- */
  /**
   * 解析一份剧本文本。
   * @param {string} text 剧本全文
   * @returns {{labels:Array, calls:Array, says:Array, lines:number, error:string}}
   */
  function parse(text) {
    var res = { labels: [], calls: [], says: [], lines: 0, error: "" };
    var src = String(text == null ? "" : text);
    var lines = src.split(/\r?\n/);
    res.lines = lines.length;

    var ctrlDepth = 0;      // If / Choose / Repeat 块深度
    var inPy = false;       // 是不是在 <python: ... > 代码块里
    var lastLabel = null;   // 上一个标签（用来算台词条数）

    for (var i = 0; i < lines.length; i++) {
      var raw = lines[i];
      var no = i + 1;
      var trimmed = raw.trim();
      if (!trimmed) continue;

      /* --- Python 内嵌代码块：里面什么都别认 --- */
      if (/^<\s*(python|py)\s*:/i.test(trimmed)) { inPy = true; continue; }
      if (inPy) {
        if (/^>$/.test(trimmed)) inPy = false;
        continue;
      }

      /* --- 剧情块标记 < / > / <Name --- */
      if (/^<\/?[A-Za-z]*>$/.test(trimmed)) continue;

      var indent = (raw.match(/^\s*/) || [""])[0].length;

      /* --- 控制块进出 --- */
      if (CTRL_CLOSE_RE.test(trimmed)) { ctrlDepth = Math.max(0, ctrlDepth - 1); continue; }
      if (CTRL_OPEN_RE.test(trimmed)) { ctrlDepth++; continue; }

      /* --- 标签 --- */
      var lm = LABEL_RE.exec(trimmed);
      if (lm) {
        var name = lm[1];
        if (!isReserved(name)) {
          var label = {
            name: name,
            line: no,
            indent: indent,
            top: indent === 0 && ctrlDepth === 0,
            sayCount: 0,
            refs: 0,
            chapter: isChapterName(name),
            display: ""
          };
          res.labels.push(label);
          if (label.top) lastLabel = label;
        }
        continue;
      }

      /* --- 函数调用 S.xxx(...) --- */
      var cm = CALL_RE.exec(trimmed);
      if (cm) {
        var target = cm[1].replace(/-/g, "_");
        var parts = target.split(".");
        res.calls.push({
          line: no,
          obj: parts.length > 1 ? parts.slice(0, -1).join(".") : "",
          method: parts[parts.length - 1].toLowerCase(),
          args: cm[2] || "",
          raw: trimmed
        });
        continue;
      }

      /* --- 控制语句（Call / include / SET ...） --- */
      if (CONTROL_RE.test(trimmed)) continue;

      /* --- 选项行：缩进的一串引号，是 Choose 的选项不是台词 --- */
      if (OPTIONS_RE.test(raw) && indent > 0) continue;

      /* --- 台词 --- */
      var say = null;
      var sm = SAY_RE.exec(trimmed);
      if (sm) say = { who: sm[1].trim(), text: sm[2] };
      else {
        var bm = BARE_SAY_RE.exec(trimmed);
        if (bm) say = { who: "", text: bm[1] };
      }
      if (say) {
        res.says.push({ line: no, who: say.who, text: say.text, raw: trimmed });
        if (lastLabel) lastLabel.sayCount++;
      }
    }

    /* --- 被引用次数：S.jump("X") / Call "X" / "X" 都算 --- */
    res.labels.forEach(function (label) {
      label.refs = countRefs(src, label.name);
    });

    /* --- 章节显示名（从 project.json 里读） --- */
    var meta = readProjectMeta();
    res.labels.forEach(function (label) {
      label.chapter = label.chapter || !!(meta.chapters && meta.chapters[label.name]);
      label.display = (meta.chapters && meta.chapters[label.name]) || "";
    });

    return res;
  }

  /* 判断是不是「章节」标签。
     Chapter1 / Chapter 2 / Chap3 / 第一章 / 幕一 都算；
     注意别用 \b 收尾 —— Chapter1 后面跟的是数字，\b 匹配不上。 */
  function isChapterName(name) {
    var n = String(name || "");
    if (!n) return false;
    return /^(chapter|chap|part|scene|stage|act|第|章节|章|幕|節|节)/i.test(n);
  }

  function countRefs(src, name) {
    if (!name) return 0;
    var esc = String(name).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    var re = new RegExp("[\"']" + esc + "[\"']|\\b(?:jump|Call|call)\\s*\\(?\\s*" + esc + "\\b", "g");
    var m = re.exec(src);
    var n = 0;
    while (m) { n++; re.lastIndex = m.index + m[0].length; m = re.exec(src); }
    return n;
  }

  /* ---------------- 项目元数据 project.json ---------------- */
  function readProjectMeta() {
    var app = window.STMG_APP;
    try {
      if (!app || !app.state || !app.state.proj) return { chapters: {} };
      var f = app.state.proj.files["project.json"];
      if (!f || f.type !== "text" || !f.text) return { chapters: {} };
      var o = JSON.parse(f.text);
      if (!o || typeof o !== "object") return { chapters: {} };
      if (!o.chapters || typeof o.chapters !== "object") o.chapters = {};
      return o;
    } catch (e) {
      return { chapters: {} };
    }
  }

  function writeChapterMeta(labelName, displayName) {
    var app = window.STMG_APP;
    if (!app || !app.writeFileText) return false;
    var meta = readProjectMeta();
    if (!meta.chapters) meta.chapters = {};
    if (displayName) meta.chapters[labelName] = displayName;
    else delete meta.chapters[labelName];
    try {
      app.writeFileText("project.json", JSON.stringify(meta, null, 2));
      return true;
    } catch (e) {
      return false;
    }
  }

  /* ---------------- 当前剧本文本 ---------------- */
  function currentScriptPath() {
    var app = window.STMG_APP;
    if (!app || !app.state || !app.state.proj) return "";
    var files = app.state.proj.files || {};
    if (files["script.stm"]) return "script.stm";
    var stm = Object.keys(files).filter(function (p) { return /\.stm$/i.test(p); });
    return stm[0] || "";
  }

  function currentScriptText() {
    var app = window.STMG_APP;
    if (!app || !app.state || !app.state.proj) return "";
    var path = currentScriptPath();
    if (!path) return "";
    var f = app.state.proj.files[path];
    return f && f.type === "text" ? (f.text || "") : "";
  }

  /* ---------------- 状态 ---------------- */
  var model = null;         // 最近一次解析结果
  var selected = null;      // 选中的标签
  var lastError = "";

  /* ---------------- 标签树 ---------------- */
  function render() {
    var box = $("hier-labels");
    if (!box) return;
    box.innerHTML = "";

    var text = currentScriptText();
    if (!text) {
      box.innerHTML = '<div class="hier-hint">还没有剧本文件。'
        + "新建一个 .stm，或从左边资源树里点一个剧本文件。</div>";
      model = null;
      return;
    }

    try {
      model = parse(text);
      lastError = "";
    } catch (e) {
      model = null;
      lastError = String(e && e.message ? e.message : e);
      box.innerHTML = '<div class="hier-hint">剧本解析失败：'
        + U.esc(lastError) + "<br>不影响其它功能，可以继续手改剧本。</div>";
      return;
    }

    if (!model.labels.length) {
      box.innerHTML = '<div class="hier-hint">这个剧本里还没找到标签。'
        + "写一行 <code>Start:</code> 就能在这里看到。</div>";
      return;
    }

    var head = document.createElement("div");
    head.className = "hier-group";
    head.textContent = "剧本标签 · " + model.labels.length + " 个";
    box.appendChild(head);

    model.labels.forEach(function (label) {
      var row = document.createElement("div");
      row.className = "hier-item" + (label.chapter ? " chapter" : "")
        + (selected && selected.name === label.name ? " active" : "")
        + (label.top ? "" : " nested");
      row.dataset.label = label.name;
      row.dataset.line = label.line;

      var ico = document.createElement("span");
      ico.className = "h-ico";
      ico.textContent = label.chapter ? "章" : (label.top ? "T" : "·");
      row.appendChild(ico);

      var nm = document.createElement("span");
      nm.className = "h-name";
      nm.textContent = label.name;
      row.appendChild(nm);

      var meta = document.createElement("span");
      meta.className = "h-meta";
      meta.textContent = label.line + " 行";
      row.appendChild(meta);

      row.onclick = function () { select(label.name); gotoLabel(label.name); };
      box.appendChild(row);
    });
  }

  /* 光标行高亮。
     「选中」（点过的那一行）和「光标所在段落」是两回事，分开标：
       .active  = 选中的标签（Unity 蓝实底）
       .at-line = 光标当前落在哪个标签的段落里（左边一道竖条）
     别把两个混在一起用，不然点一个标签会被光标立刻抢走高亮。 */
  function highlightLine(no) {
    var box = $("hier-labels");
    if (!box || !model) return;
    var cur = findLabel(no);
    var rows = box.querySelectorAll(".hier-item");
    var hit = null;
    Array.prototype.forEach.call(rows, function (r) {
      var on = !!cur && String(cur.name) === r.dataset.label;
      r.classList.toggle("at-line", on);
      if (on) hit = r;
    });
    if (hit && hit.scrollIntoView) {
      try { hit.scrollIntoView({ block: "nearest" }); } catch (e) {}
    }
  }

  /* 找光标落在哪个标签的段落里（取行号不大于光标行的最后一个标签） */
  function findLabel(no) {
    if (!model) return null;
    var best = null;
    model.labels.forEach(function (l) {
      if (l.line <= no) best = l;
    });
    /* 光标在第一个标签之前，就高亮第一个 */
    if (!best && model.labels.length) best = model.labels[0];
    return best;
  }

  function select(name) {
    selected = null;
    if (model) {
      model.labels.forEach(function (l) {
        if (l.name === name) selected = l;
      });
    }
    render();
    U.emit("label-selected", selected);
  }

  /* ---------------- 跳转 ---------------- */
  function gotoLabel(name) {
    var app = window.STMG_APP;
    if (!app || !model) return;
    var label = null;
    model.labels.forEach(function (l) { if (l.name === name) label = l; });
    if (!label) return;
    app.gotoLine(label.line);
  }

  function stepLabel(dir) {
    var app = window.STMG_APP;
    if (!model || !model.labels.length) return;
    var cur = 0;
    if (selected) {
      model.labels.forEach(function (l, i) { if (l.name === selected.name) cur = i; });
    }
    var next = (cur + dir + model.labels.length) % model.labels.length;
    var label = model.labels[next];
    select(label.name);
    gotoLabel(label.name);
  }

  /* ---------------- 改名（回写剧本那一行） ---------------- */
  function renameLabel(name, newName) {
    var app = window.STMG_APP;
    if (!app || !model) return { ok: false, why: "剧本还没打开" };
    newName = String(newName || "").trim();
    if (!newName) return { ok: false, why: "名字不能为空" };
    if (!/^[A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff]*$/.test(newName)) {
      return { ok: false, why: "名字只能用字母、数字、下划线和中文，且不能以数字开头" };
    }
    if (isReserved(newName)) {
      return { ok: false, why: "「" + newName + "」是保留字，不能当标签名" };
    }
    var dup = false;
    model.labels.forEach(function (l) { if (l.name === newName) dup = true; });
    if (dup) return { ok: false, why: "已经有同名标签了" };

    var label = null;
    model.labels.forEach(function (l) { if (l.name === name) label = l; });
    if (!label) return { ok: false, why: "找不到这个标签" };

    var ed = app.editor();
    if (!ed) return { ok: false, why: "编辑器还没准备好" };

    var text = ed.getValue();
    var lines = text.split("\n");
    var idx = label.line - 1;
    if (idx < 0 || idx >= lines.length) return { ok: false, why: "行号对不上了" };

    var m = new RegExp("^(\\s*)(" + name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + ")(\\s*:)")
      .exec(lines[idx]);
    if (!m) return { ok: false, why: "这一行已经不是这个标签了" };

    var start = 0, i;
    for (i = 0; i < idx; i++) start += lines[i].length + 1;
    var a = start + m[1].length;
    var b = a + m[2].length;

    ed.replaceRange(a, b, newName);
    /* 改名之后要把「选中」也换成新名字，
       不然标签树高亮和 Inspector 还会指着旧名字。
       注意 replaceRange 已经触发过 script-changed，model 已经是新的了。 */
    if (selected && selected.name === name) {
      selected = null;
      model.labels.forEach(function (l) { if (l.name === newName) selected = l; });
      render();
    }
    U.emit("label-selected", selected);
    return { ok: true, line: label.line, name: newName };
  }

  /* ---------------- 资源树（分组） ---------------- */
  var GROUPS = [
    { key: "script", title: "脚本", kinds: ["stm", "py"], cls: "stm", letter: "S" },
    { key: "image", title: "图片", kinds: ["img"], cls: "img", letter: "I" },
    { key: "audio", title: "音频", kinds: ["aud"], cls: "aud", letter: "A" },
    { key: "other", title: "其它", kinds: ["txt", "bin"], cls: "txt", letter: "T" }
  ];

  function kindOf(p) {
    var FS = window.STMGFS;
    return FS ? FS.kindOf(p) : "txt";
  }

  function groupOf(kind) {
    for (var i = 0; i < GROUPS.length; i++) {
      if (GROUPS[i].kinds.indexOf(kind) >= 0) return GROUPS[i];
    }
    return GROUPS[GROUPS.length - 1];
  }

  function renderTree(box) {
    if (!box) return;
    box.innerHTML = "";
    var app = window.STMG_APP;
    if (!app || !app.state || !app.state.proj) return;

    var files = Object.keys(app.state.proj.files || {}).sort();
    var active = app.state.active;

    GROUPS.forEach(function (g) {
      var mine = files.filter(function (p) { return groupOf(kindOf(p)).key === g.key; });
      if (!mine.length) return;

      var head = document.createElement("div");
      head.className = "hier-group";
      head.textContent = g.title + " · " + mine.length;
      box.appendChild(head);

      /* 组内保留原来的目录树结构 */
      var tree = { dirs: {}, files: [] };
      mine.forEach(function (p) {
        var seg = p.split("/");
        var node = tree;
        for (var i = 0; i < seg.length - 1; i++) {
          if (!node.dirs[seg[i]]) node.dirs[seg[i]] = { dirs: {}, files: [] };
          node = node.dirs[seg[i]];
        }
        node.files.push(p);
      });

      (function walk(node, depth) {
        Object.keys(node.dirs).sort().forEach(function (name) {
          var dirEl = document.createElement("div");
          dirEl.className = "node dir-node";
          dirEl.style.paddingLeft = (6 + depth * 10) + "px";
          dirEl.textContent = name + "/";
          box.appendChild(dirEl);
          walk(node.dirs[name], depth + 1);
        });
        node.files.forEach(function (p) {
          var k = kindOf(p);
          var el = document.createElement("div");
          el.className = "node" + (active === p ? " active" : "");
          el.dataset.path = p;
          el.style.paddingLeft = (6 + depth * 10) + "px";
          el.innerHTML = '<span class="ico ' + (k === "bin" ? "txt" : k) + '">' + g.letter + "</span>"
            + '<span class="nm">' + U.esc(p.split("/").pop()) + "</span>";
          el.onclick = function () { app.openFile(p); };
          box.appendChild(el);
        });
      })(tree, 0);
    });

    if (!files.length) {
      box.innerHTML = '<div class="hier-hint">项目里还没有文件。</div>';
    }
  }

  /* ---------------- 面板注册 ---------------- */
  var panel = {
    init: function () {
      render();
      renderTree($("tree"));

      U.on("script-changed", function () { render(); renderTree($("tree")); });
      U.on("files-changed", function () { render(); renderTree($("tree")); });
      U.on("file-opened", function () { renderTree($("tree")); });
      U.on("cursor-moved", function (p) {
        if (p && p.line) highlightLine(p.line);
      });
    },
    render: render,
    renderTree: function () { renderTree($("tree")); },
    parse: parse,
    gotoLabel: gotoLabel,
    stepLabel: stepLabel,
    select: select,
    renameLabel: renameLabel,
    writeChapterMeta: writeChapterMeta,
    readProjectMeta: readProjectMeta,
    currentScriptPath: currentScriptPath,
    currentScriptText: currentScriptText,
    getSelected: function () { return selected; },
    getModel: function () { return model; }
  };

  window.STMGHierarchy = panel;
  if (U && U.register) U.register("hierarchy", panel);
})();
