/* ==========================================================================
   STMG 制作器 · Inspector 面板（右）
   --------------------------------------------------------------------------
   选中 Hierarchy 里的一个剧本标签时，这里显示它的属性：
     名称 / 起始行 / 台词条数 / 被引用次数 / 标签类型（章节 / 普通）
   其中「名称」和「章节显示名」可以编辑并回写：
     改名     -> 改剧本里那一行标签
     显示名   -> 写进项目元数据 project.json 的 chapters 字段

   面板底部接着现有��问题面板（#issues，由 app.js 渲染）。
   ========================================================================== */
(function () {
  "use strict";

  var U = window.STMGUnity;
  var H = window.STMGHierarchy;
  var $ = function (id) { return document.getElementById(id); };

  var current = null;   // 当前选中的标签

  function field(label, valueHtml) {
    var row = document.createElement("div");
    row.className = "insp-field";
    var lb = document.createElement("label");
    lb.textContent = label;
    row.appendChild(lb);
    if (typeof valueHtml === "string") {
      var v = document.createElement("span");
      v.className = "val";
      v.innerHTML = valueHtml;
      row.appendChild(v);
    } else {
      row.appendChild(valueHtml);
    }
    return row;
  }

  function section(text) {
    var d = document.createElement("div");
    d.className = "insp-section";
    d.textContent = text;
    return d;
  }

  function render() {
    var box = $("inspector-body");
    if (!box) return;
    box.innerHTML = "";

    if (!current) {
      box.innerHTML = '<div class="insp-empty">在 Hierarchy 里点一个剧本标签，'
        + "这里会显示它的属性——名字、起始行、台词条数、被引用次数。<br><br>"
        + "名字和章节显示名可以直接改，改完会写回剧本 / project.json。</div>";
      return;
    }

    box.appendChild(section("标签 " + current.name));

    /* --- 名称（可编辑） --- */
    var nameInput = document.createElement("input");
    nameInput.type = "text";
    nameInput.value = current.name;
    nameInput.spellcheck = false;
    nameInput.addEventListener("keydown", function (e) {
      if (e.key === "Enter") { e.preventDefault(); nameInput.blur(); }
    });
    nameInput.addEventListener("blur", function () {
      var v = nameInput.value.trim();
      if (!v || v === current.name) { nameInput.value = current.name; return; }
      var r = H.renameLabel(current.name, v);
      if (!r.ok) {
        nameInput.value = current.name;
        U.dialog("改不了", "<p>" + U.esc(r.why) + "</p>");
        return;
      }
      toast("标签已改名为 " + v);
    });
    box.appendChild(field("名称", nameInput));

    /* --- 起始行 --- */
    box.appendChild(field("起始行", "第 " + current.line + " 行"));

    /* --- 台词条数 --- */
    box.appendChild(field("台词条数", String(current.sayCount)));

    /* --- 被引用次数 --- */
    box.appendChild(field("被引用次数", String(current.refs)));

    /* --- 标签类型 --- */
    var tag = '<span class="insp-tag' + (current.chapter ? " chapter" : "") + '">'
      + (current.chapter ? "章节" : "普通") + "</span>";
    box.appendChild(field("标签类型", tag));

    /* --- 章节显示名（只有章节能写） --- */
    if (current.chapter) {
      var disp = document.createElement("input");
      disp.type = "text";
      disp.value = current.display || "";
      disp.placeholder = "章节在菜单里显示的名字";
      disp.spellcheck = false;
      disp.addEventListener("keydown", function (e) {
        if (e.key === "Enter") { e.preventDefault(); disp.blur(); }
      });
      disp.addEventListener("blur", function () {
        var v = disp.value.trim();
        if (v === (current.display || "")) return;
        if (H.writeChapterMeta(current.name, v)) {
          current.display = v;
          toast(v ? ("章节显示名已改成「" + v + "」") : "已清掉章节显示名");
        } else {
          toast("写不进 project.json", true);
        }
      });
      box.appendChild(field("显示名", disp));
    }

    /* --- 快捷操作 --- */
    var acts = document.createElement("div");
    acts.className = "insp-actions";
    var jump = document.createElement("button");
    jump.className = "btn primary";
    jump.textContent = "跳到这一行";
    jump.onclick = function () {
      var app = window.STMG_APP;
      if (app) app.gotoLine(current.line);
    };
    acts.appendChild(jump);
    box.appendChild(acts);

    var note = document.createElement("div");
    note.className = "insp-note";
    note.textContent = current.chapter
      ? "章节显示名写在 project.json 的 chapters 里，导出时会一起带走。"
      : "改名只改剧本里那一行标签文字；引用这个标签的地方要自己同步改。";
    box.appendChild(note);
  }

  function toast(text, bad) {
    var el = document.createElement("div");
    el.textContent = text;
    el.style.cssText = "position:fixed;right:18px;bottom:44px;z-index:300;"
      + "padding:8px 14px;border-radius:6px;font-size:12.5px;background:#333;"
      + "border:1px solid #555;color:#ddd;box-shadow:0 8px 22px rgba(0,0,0,.5)";
    document.body.appendChild(el);
    setTimeout(function () { el.remove(); }, 2200);
  }

  var panel = {
    init: function () {
      U.on("label-selected", function (label) {
        current = label;
        render();
      });
      U.on("script-changed", function () {
        /* 剧本改过之后，当前标签的行号 / 台词数可能要更新 */
        if (!current) return;
        var model = H.getModel();
        if (!model) return;
        model.labels.forEach(function (l) {
          if (l.name === current.name) current = l;
        });
        render();
      });
      render();
    },
    render: render,
    getCurrent: function () { return current; }
  };

  window.STMGInspector = panel;
  if (U && U.register) U.register("inspector", panel);
})();
