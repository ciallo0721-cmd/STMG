#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""KRKR / KAG ``.ks`` → STMG 剧本（尽力转换版）。

    python tools/ks2stm.py <输入.ks> --out <输出.stm> [--report 报告.md]

输入是 KRKR 引擎里**一个**场景脚本（.ks），转换结果是一份能直接喂给
``python tools/check.py`` 的 STMG 剧本。

映射（按第 4 期接口契约第 4.2 节）：
    [eval exp="f.hp=10"]  ->  SET hp = 10
    [s exp="f.x=1"]       ->  SET x = 1        （带 exp 的保存点）
    [s]                   ->  忽略，记进报告（纯停留/存档点，没有变量可 SET）
    [*]                   ->  忽略（自动推进 / 标签占位标记）
    [jump target=*next]   ->  S.jump("next")
    [bg storage="x.png"]  ->  S.cg("x.png")

顺手还认这些常见写法（认不出来的照样进报告，绝不静默丢弃）：
    *label | 标题         ->  label:
    【名字】台词           ->  名字"台词"        （角色自动注册）
    「台词」/ 普通台词行   ->  "台词"
    ; 注释                 ->  <-- 注释 -->
    [p] [l] [r] [cm]      ->  忽略（翻页 / 等待 / 换行 / 清屏）

转不了的东西（[if] / [button] / [back] / 自定义插件……）一条条列进报告，
绝不静默丢弃——这是 STMG 导入器的老规矩。
"""

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from importers_common import (                          # noqa: E402
    Report, clean_text, enable_utf8, print_summary, read_text,
    safe_label, safe_var, say_line, stmg_header, write_stm,
)

# --------------------------------------------------------------------------- #
# 正则
# --------------------------------------------------------------------------- #
# 一个 KAG 标签： [eval exp="..."] / [bg storage="x"] / [s] / [*]
RE_TAG = re.compile(r"\[([^\[\]]*)\]")

# 标签行： *label 或 *label | 显示名
RE_LABEL = re.compile(r"^\*([^\s|]+)(?:\s*\|\s*(.*))?$")

# 说话人前缀： 【名字】台词
RE_SPEAKER = re.compile(r"^【(.+?)】")

# 标签里的属性： key=value / key="value" / key='value'
RE_ATTR = re.compile(r"([\w]+)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s\]]+)")

# eval / s 里的赋值表达式： f.hp = 10 / f.hp += 2 / x = 1
RE_ASSIGN = re.compile(
    r"^\s*(?:(?:sf|f|s|g)\.)?([A-Za-z_]\w*)\s*(\+=|-=|\*=|/=|=)\s*(.+)$")

# KAG 变量名前缀（f. / s. / sf. / g.）
RE_KAG_VAR = re.compile(r"\b(?:sf|f|s|g)\.([A-Za-z_]\w*)")

# 一句话里像「函数调用」的东西——这种表达式不敢硬转
RE_FUNCALL = re.compile(r"[A-Za-z_]\w*\s*\(")

# KAG 里明确可以忽略的推进 / 清屏类标签
IGNORABLE_TAGS = {
    "p": "翻页等待", "l": "行末等待", "r": "换行", "cm": "清空文字层",
    "er": "擦除文字", "ct": "清除文字层",
}


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def parse_tag(raw):
    """把一个标签的内容（``eval exp="x=1"``）拆成 (标签名, 属性字典, 原文)。

    标签名就是第一个空格前的词；后面 ``key=value`` 收进字典，键统一小写。
    ``[*]`` 这种纯符号标签的标签名就是 ``*``，属性为空。
    """
    body = (raw or "").strip()
    if not body:
        return "", {}, body
    parts = body.split(None, 1)
    name = parts[0].lower()
    rest = parts[1] if len(parts) > 1 else ""
    attrs = {}
    for m in RE_ATTR.finditer(rest):
        val = m.group(2).strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        attrs[m.group(1).lower()] = val
    return name, attrs, body


def convert_expr(expr):
    """把 KAG 表达式翻成 STMG 能求值的 Python 表达式。

    干什么：
        * ``f.hp`` / ``s.flag`` / ``sf.x`` / ``g.n`` → ``hp`` / ``flag`` / ``x`` / ``n``
        * ``true`` / ``false`` → ``1`` / ``0``（STMG 用 0/1 表示真假）
        * 数字、字符串、四则运算原样保留（STMG 的 SET 就是 Python 表达式）

    不会做副作用：只做文本替换，不调用 eval，不猜函数调用。
    """
    s = (expr or "").strip()
    s = RE_KAG_VAR.sub(lambda m: m.group(1), s)
    s = re.sub(r"\btrue\b", "1", s, flags=re.I)
    s = re.sub(r"\bfalse\b", "0", s, flags=re.I)
    return s


def split_line(text):
    """把一行 .ks 拆成 [("文本"/"标签", 内容), ...]，按出现顺序。

    KAG 允许文本和标签混在一行，比如 ``【艾琳】你好[p]``。这里按标签位置切开，
    标签交给 process_tag，文本交给 parse_text，两边的先后次序不乱。
    """
    out = []
    pos = 0
    for m in RE_TAG.finditer(text or ""):
        if m.start() > pos:
            piece = text[pos:m.start()]
            if piece.strip():
                out.append(("文本", piece))
        out.append(("标签", m.group(1)))
        pos = m.end()
    if pos < len(text):
        piece = text[pos:]
        if piece.strip():
            out.append(("文本", piece))
    return out


# --------------------------------------------------------------------------- #
# 转换上下文
# --------------------------------------------------------------------------- #
class Ctx(object):
    """一次转换的中间状态（角色表 / 标签表 / 变量表 / 报告）。"""

    def __init__(self, source):
        self.source = source
        self.speakers = []        # 说过的角色（去重，按出现顺序）
        self._speaker_set = set()
        self.labels = {}          # KAG 标签 -> STMG 标签
        self.used_labels = set()
        self.vars = set()         # SET 中出现过的变量名
        self.report = Report("KRKR(.ks) → STMG 转换报告", source, "")

    def add_speaker(self, who):
        """登记一个说话人（后面统一发 S.character 注册）。"""
        who = (who or "").strip()
        if who and who not in self._speaker_set:
            self._speaker_set.add(who)
            self.speakers.append(who)

    def add_label(self, raw):
        """登记一个 KAG 标签，返回转换后的 STMG 标签名。"""
        stm, _changed = safe_label(raw.replace(".", "_"), fallback="标签")
        if stm.lower() == "start":
            stm = "Start"
        self.labels.setdefault(raw, stm)
        self.used_labels.add(stm)
        return stm

    def tick(self, key, n=1):
        self.report.tick(key, n)

    def note(self, where, why, raw=""):
        self.report.note(where, why, raw)


# --------------------------------------------------------------------------- #
# 转换主体
# --------------------------------------------------------------------------- #
class Converter(object):
    """把一份 .ks 转成 STMG 的行列表。"""

    def __init__(self, ctx):
        self.ctx = ctx

    def pad(self, level):
        """缩进前缀（STMG 每层 4 格）。"""
        return " " * (4 * level)

    # ---- 预扫描：标签 / 说话人 ---- #
    def scan(self, items):
        """先把标签和说话人收齐：跳转校验要查标签，角色注册要写在台词前面。"""
        for _ind, text, _ln in items:
            m = RE_LABEL.match(text.strip())
            if m:
                self.ctx.add_label(m.group(1))
            if text.strip().startswith(";"):
                continue
            for kind, piece in split_line(text):
                if kind == "文本":
                    sp = RE_SPEAKER.match(piece.strip())
                    if sp:
                        self.ctx.add_speaker(sp.group(1).strip())

    # ---- 一行 ---- #
    def line(self, text, ln, out, level):
        """处理一行源码。"""
        s = (text or "").strip()
        if not s:
            return

        # 注释（KAG 用分号）
        if s.startswith(";"):
            self.ctx.tick("注释")
            out.append(self.pad(level) + "<-- %s -->" % s[1:].strip().replace("-->", "→"))
            return

        # 标签行：*label | 显示名
        m = RE_LABEL.match(s)
        if m:
            raw = m.group(1)
            stm = self.ctx.labels.get(raw) or self.ctx.add_label(raw)
            self.ctx.tick("标签")
            out.append("")
            out.append(self.pad(level) + "%s:" % stm)
            return

        # @tag 是 KAG 的单标签行简写（@bg storage="x" == [bg storage="x"]）
        if s.startswith("@"):
            self.process_tag(s[1:], ln, out, level)
            return

        # 文本 + 标签混排，按出现顺序处理
        for kind, piece in split_line(s):
            if kind == "标签":
                self.process_tag(piece, ln, out, level)
            else:
                self.parse_text(piece, ln, out, level)

    # ---- 台词 ---- #
    def parse_text(self, piece, ln, out, level):
        """一段文本 -> 一条台词（或旁白）。"""
        s = piece.strip()
        if not s:
            return
        who = ""
        m = RE_SPEAKER.match(s)
        if m:
            who = m.group(1).strip()
            s = s[m.end():]
        # 日式引号 「」 只是装饰，去掉
        s = s.strip()
        if s.startswith("「") and s.endswith("」"):
            s = s[1:-1]
        s = clean_text(s)
        if not s:
            return
        self.ctx.add_speaker(who)
        self.ctx.tick("台词" if who else "旁白")
        out.append(self.pad(level) + say_line(who, s))

    # ---- 标签 ---- #
    def process_tag(self, raw, ln, out, level):
        """处理一个 KAG 标签。"""
        name, attrs, body = parse_tag(raw)
        pad = self.pad(level)

        # [eval exp=...] 和带 exp 的 [s] —— 变量赋值
        if name in ("eval", "s") and "exp" in attrs:
            self.emit_set(attrs["exp"], ln, raw, out, level)
            return

        # [s] 纯停留 / 存档点：没有 exp 就没东西可 SET，记进报告后忽略
        if name == "s":
            self.ctx.note(ln, "[s] 是停留/存档点，没有变量可 SET，已忽略（如需 SET 请写 [eval exp=...]）", raw)
            self.ctx.tick("忽略([s])")
            return

        # [*] 自动推进 / 标签占位标记
        if name == "*":
            self.ctx.tick("忽略([*])")
            return

        # [jump target=*x]
        if name == "jump":
            target = (attrs.get("target") or "").strip().lstrip("*").strip()
            if not target:
                self.ctx.note(ln, "[jump] 没写 target，无法生成跳转", raw)
                self.ctx.tick("无法转换")
                out.append(pad + "<-- 转换不了：[jump] 没有 target -->")
                return
            stm = self.ctx.labels.get(target)
            if stm is None:
                stm, _ = safe_label(target.replace(".", "_"), fallback="标签")
            if target not in self.ctx.labels:
                self.ctx.note(ln, "跳转到不存在的标签「%s」，跑到这里会报错" % target, raw)
                self.ctx.tick("跳转目标缺失")
            self.ctx.tick("jump")
            out.append(pad + 'S.jump("%s")' % stm)
            return

        # [bg storage="x"]
        if name in ("bg", "background"):
            storage = (attrs.get("storage") or attrs.get("file") or "").strip()
            if not storage:
                self.ctx.note(ln, "[bg] 没写 storage，路径无法确定", raw)
                self.ctx.tick("无法转换")
                out.append(pad + "<-- 转换不了：[bg] 没有 storage -->")
                return
            self.ctx.tick("bg")
            out.append(pad + 'S.cg("%s")' % storage.replace("\\", "/").replace('"', "'"))
            return

        # [p] [l] [r] [cm] 等推进 / 清屏标记：明确忽略
        if name in IGNORABLE_TAGS:
            self.ctx.tick("忽略(%s)" % IGNORABLE_TAGS[name])
            return

        # 其它标签一律记进报告 + 留个注释，绝不静默丢弃
        why = {
            "if": "[if] 条件分支 STMG 没有直接对应，请手工改写成 If ...:",
            "endif": "[endif] 请配合手工改写的 If 补 EndIf",
            "button": "[button] 按钮 UI 请用 Choose: 或 gui.py 重做",
            "back": "[back] 返回上一步的操作没有对应",
            "image": "[image] 立绘请用 S.character(...) 手工指定",
            "playbgm": "[playbgm] 请用 S.play(...) 手工指定音频",
            "playsound": "[playsound] 请用 S.sound(...) 手工指定音频",
        }.get(name, "KAG 标签「%s」STMG 没有对应" % (name or "空"))
        self.ctx.note(ln, why, raw)
        self.ctx.tick("无法转换")
        out.append(pad + "<-- 转换不了：%s -->" % body.replace("-->", "→"))

    # ---- SET 赋值 ---- #
    def emit_set(self, exp, ln, raw, out, level):
        """把 exp 里的赋值翻成 STMG 的 SET 语句。"""
        pad = self.pad(level)
        m = RE_ASSIGN.match(exp or "")
        if not m:
            # 不是赋值（比如 [eval exp="f.x++"]）——记进报告，不硬猜
            self.ctx.note(ln, "eval 表达式不是简单赋值，转不了（能算的才转）", raw)
            self.ctx.tick("无法转换")
            out.append(pad + "<-- 转换不了：%s -->" % raw.replace("-->", "→"))
            return
        name, op, value = m.group(1), m.group(2), m.group(3)
        var, changed = safe_var(name, fallback="变量")
        if changed:
            self.ctx.note(ln, "变量名「%s」不合法，已改成「%s」" % (name, var), raw)
        if RE_FUNCALL.search(value):
            # 函数调用不敢硬转（KAG 的自制函数 STMG 里多半没有）
            self.ctx.note(ln, "赋值右侧含函数调用，转不了（能算的才转）", raw)
            self.ctx.tick("无法转换")
            out.append(pad + "<-- 转换不了：%s -->" % raw.replace("-->", "→"))
            return

        val = convert_expr(value)
        expr_stm = "%s = %s" % (var, val)
        if op == "=":
            pass
        elif op == "+=":
            expr_stm = "%s = %s + (%s)" % (var, var, val)
        elif op == "-=":
            expr_stm = "%s = %s - (%s)" % (var, var, val)
        elif op == "*=":
            expr_stm = "%s = %s * (%s)" % (var, var, val)
        elif op == "/=":
            expr_stm = "%s = %s / (%s)" % (var, var, val)

        # 复合赋值第一次出现时先补个初值，免得运行时引用未定义变量
        if op != "=" and var not in self.ctx.vars:
            self.ctx.tick("变量初值")
            out.append(pad + "SET %s = 0" % var)
        self.ctx.vars.add(var)
        self.ctx.tick("变量赋值")
        out.append(pad + "SET %s" % expr_stm)

    # ---- 入口 ---- #
    def convert(self, items, out, level=0):
        """把 [(缩进, 语句, 行号)] 转成 STMG 行，追加到 out。"""
        for ind, text, ln in items:
            self.line(text, ln, out, level)
        return out


# --------------------------------------------------------------------------- #
# 读文件
# --------------------------------------------------------------------------- #
def build_items(text):
    """把 .ks 源码切成 [(缩进, 语句, 行号)]（空行丢掉）。"""
    items = []
    for ln, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        items.append((len(raw) - len(raw.lstrip(" \t")), raw.strip(), ln))
    return items


def convert_file(src):
    """转换一个 .ks。返回 (ctx, body, ending)。"""
    ctx = Ctx(src)
    conv = Converter(ctx)
    items = build_items(read_text(src))
    conv.scan(items)

    body = []
    # 源里没有 start 标签时补一个，保证剧本有明确起点
    if not any(stm.lower() == "start" for stm in ctx.labels.values()):
        body.append("Start:")
        body.append("")

    # 角色注册先写（check.py 会检查「没登场就说话」）
    if ctx.speakers:
        body.append("<-- 下面这些说话人是从台词里的【名字】抽出来的 -->")
        for who in ctx.speakers:
            body.append('S.character("%s")' % who.replace('"', "'"))
        body.append("")

    conv.convert(items, body, 0)
    ending = ['"（本剧本由 tools/ks2stm.py 自动转换，请人工校对一遍）"']
    return ctx, body, ending


def main(argv):
    """命令行入口。"""
    enable_utf8()
    args = argv[1:]
    if not args or "--help" in args or "-h" in args:
        print(__doc__)
        return 0

    src = None
    out_path = None
    report_path = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--out":
            i += 1
            if i >= len(args):
                print("选项 --out 后面缺参数")
                return 1
            out_path = args[i]
        elif a == "--report":
            i += 1
            if i >= len(args):
                print("选项 --report 后面缺参数")
                return 1
            report_path = args[i]
        elif a.startswith("-"):
            print("不认识的选项：%s（用 --help 看用法）" % a)
            return 1
        elif src is None:
            src = a
        else:
            print("只能转一个文件，多余的输入：%s" % a)
            return 1
        i += 1

    if not src:
        print("没给输入文件（用 --help 看用法）")
        return 1
    if not out_path:
        print("没给 --out（用 --help 看用法）")
        return 1
    if not os.path.isfile(src):
        print("找不到输入文件：%s" % src)
        return 1

    ctx, body, ending = convert_file(src)

    title = os.path.splitext(os.path.basename(src))[0]
    header = stmg_header(title, pack="com.example.krkr")
    write_stm(out_path, header, body, ending)

    ctx.report.output = os.path.abspath(out_path)
    notes = [
        "转换器是**尽力转换**：转不动的都写在上面「需要手工处理的」里，没有静默丢弃。",
        "STMG 的台词写法是 `名字\"台词\"`（中间没有空格）；变量第一次出现必须用 `SET`。",
        "KAG 的变量前缀 `f.` / `s.` / `sf.` / `g.` 都去掉了；`true`/`false` 翻成了 `1`/`0`。",
        "[s] 是纯停留/存档点，没有变量可 SET，已忽略；真正要赋值请写 [eval exp=...]。",
        "[*] 自动推进标记按契约忽略；[jump target=*x] 翻成了 S.jump(\"x\")。",
        "KAG 的标签换行/翻页（[p] [l] [r] [cm]）已忽略，台词按原文顺序输出。",
    ]
    ctx.report.write(report_path, notes)

    print("-" * 56)
    print("来源　　：%s" % os.path.abspath(src))
    print("输出　　：%s" % os.path.abspath(out_path))
    if report_path:
        print("报告　　：%s" % os.path.abspath(report_path))
    print("角色　　：%d 个" % len(ctx.speakers))
    print("标签　　：%d 个" % len(ctx.labels))
    print_summary(ctx.report, os.path.abspath(out_path))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
