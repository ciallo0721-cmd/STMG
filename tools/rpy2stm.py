#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Ren'Py ``.rpy`` → STMG 剧本（单文件版）。

    python tools/rpy2stm.py <输入.rpy> --out <输出.stm> [--report 报告.md] [--assets 素材目录]

<输入.rpy> 是 Ren'Py 工程里**一个**剧本文件（不是整个 game 目录）。
转换结果是一份能直接喂给 ``python tools/check.py`` 的 STMG 剧本。

映射（按第 4 期接口契约第 4.2 节）：
    define e = Character("艾琳")   ->  S.character("艾琳")   （角色注册）
    e "你好"                       ->  艾琳"你好"
    "旁白"                        ->  "旁白"
    scene bg room                 ->  S.cg("bg/room.png")
    show eileen happy at left     ->  S.character("...png", pos="left", tag="艾琳")
    with dissolve / with fade     ->  S.transition("dissolve") / S.transition("fade")
    menu: + 选项                  ->  Choose: + 缩进选项 + If "选项":
    jump 标签                     ->  S.jump("标签")
    call 标签                     ->  Call "标签"
    return                        ->  Return
    $ x = 1 / default x = 0       ->  SET x = 1 / SET x = 0
    {b}粗体{/b} / [变量]          ->  **粗体** / "前" + 变量 + "后"

转不了的东西（screen / transform / style / python 块 / 自定义转场……）
**一条条列进报告**，绝不静默丢弃。

素材：``--assets <素材目录>`` 指向 Ren'Py 的 game 目录（或 images/ 目录），
导入器会在里面找出 ``scene bg room`` / ``show eileen happy`` 指的是哪个真实文件，
把用到的素材拷到输出旁边的 ``assets/`` 里，剧本里写相对路径。
不给 ``--assets`` 时路径原样保留，并在报告里提示素材要自己补。
"""

import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from importers_common import (                          # noqa: E402
    Report, clean_text, enable_utf8, indent_of, print_summary,
    quote_text, read_text, renpy_tags_to_stmg, safe_label, split_rpy_say,
    stmg_header, strip_hash_comment, strip_quotes, write_stm,
)

# --------------------------------------------------------------------------- #
# 正则
# --------------------------------------------------------------------------- #
RE_DEF_CHAR = re.compile(r'^define\s+([A-Za-z_][\w]*)\s*=\s*Character\s*\((.*)\)\s*$')
RE_DEF_NAME = re.compile(r'^define\s+config\.name\s*=\s*_?\(\s*"(.*?)"\s*\)')
RE_IMAGE = re.compile(r'^image\s+([\w\u4e00-\u9fff][\w\u4e00-\u9fff\s\-]*?)\s*=\s*"(.*?)"\s*$')
RE_LABEL = re.compile(r'^label\s+([\w.]+)\s*(?:\(.*?\))?\s*:\s*$')
RE_MENU = re.compile(r'^menu\s*(?:\(.*?\))?\s*:\s*$')
RE_OPTION = re.compile(r'^"(?P<cap>[^"]*)"\s*(?:if\s+(?P<cond>.+?))?\s*:\s*$')
RE_IF = re.compile(r'^if\s+(.+?)\s*:\s*$')
RE_ELIF = re.compile(r'^elif\s+(.+?)\s*:\s*$')
RE_ELSE = re.compile(r'^else\s*:\s*$')
RE_DEFAULT = re.compile(r'^default\s+([A-Za-z_][\w.]*)\s*=\s*(.+)$')
RE_ASSIGN = re.compile(r'^([A-Za-z_][\w.]*)\s*(=|\+=|-=|\*=|/=)\s*(.+)$')
RE_STR = re.compile(r'"(?:[^"\\]|\\.)*"')

# 转场：Ren'Py 的名字 -> STMG 的 kind（stmg/render.py 里认识的）
TRANSITIONS = {
    "dissolve": "dissolve", "fade": "fade", "fadein": "fade",
    "fadeout": "fade", "flash": "flash", "wipe": "wipe", "wipeleft": "wipe",
    "zoom": "zoom", "iris": "iris", "slide_left": "slide_left",
    "slide_right": "slide_right", "slide_up": "slide_up",
    "slide_down": "slide_down",
}

# Ren'Py 里可以直接忽略的界面 / 等待类语句
SKIP_PREFIX = ("window ", "pause ", "pass", "nvl clear", "nvl ",
               "$ renpy.pause", "queue music", "queue sound")

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".avif")
AUDIO_EXT = (".ogg", ".mp3", ".wav", ".opus", ".flac", ".m4a")


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def first_string(text):
    """取文本里的第一个字符串字面量（没有就返回空串）。"""
    m = RE_STR.search(text or "")
    if not m:
        return ""
    return m.group(0)[1:-1].replace('\\"', '"').replace("\\n", "\n").replace("\\t", "\t")


def unescape(text):
    """还原字符串里的转义（\\" \\n \\t \\\\）。"""
    return (text.replace('\\"', '"').replace("\\n", "\n")
                .replace("\\t", "\t").replace("\\\\", "\\"))


def stm_var(name):
    """Ren'Py 的变量名 -> STMG 的变量名（点号换下划线）。

    为什么要换：STMG 的 ``SET`` 允许点号，但运行时是拿 Python 表达式求值的，
    ``player.name`` 在 Python 里根本不是合法表达式，会直接算崩。
    """
    return str(name or "").replace(".", "_")


def norm_expr(expr):
    """把表达式里的点号变量名换成下划线形式（字符串里的内容不动）。"""
    out = []
    for part in re.split(r'("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')', expr or ""):
        if part[:1] in ('"', "'"):
            out.append(part)
            continue
        out.append(re.sub(r'\b(\w+(?:\.\w+)+)\b',
                          lambda m: m.group(0).replace(".", "_"), part))
    return "".join(out)


def pos_of(at_raw):
    """从 ``at left/right/center`` 里挑出 STMG 认得的位置。"""
    for token in re.split(r'[,\s]+', at_raw or ""):
        t = token.strip().lower()
        if t in ("left", "right", "center", "truecenter"):
            return "center" if t == "truecenter" else t
    return "center"


def pick_pos(at_raw):
    """同 pos_of，但没匹配到时返回 None（表示源里没写 at）。"""
    for token in re.split(r'[,\s]+', at_raw or ""):
        t = token.strip().lower()
        if t in ("left", "right", "center"):
            return t
        if t == "truecenter":
            return "center"
    return None


# --------------------------------------------------------------------------- #
# 素材索引
# --------------------------------------------------------------------------- #
class Assets(object):
    """``--assets`` 目录的索引：按名字找真实文件。

    Ren'Py 的资源名经常不写扩展名（引擎会自动补），所以这里按「文件名去掉扩展名」
    建索引，找的时候先试常见目录，再全目录扫一遍。
    """

    def __init__(self, root):
        self.root = os.path.abspath(root) if root else ""
        self.index = {}        # 小写 stem -> 相对路径
        self.exact = {}        # 相对路径（小写）-> 绝对路径
        if self.root and os.path.isdir(self.root):
            self._scan()

    def _scan(self):
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, self.root).replace("\\", "/")
                self.exact[rel.lower()] = full
                stem = os.path.splitext(fn)[0].lower()
                # 优先保留 images/ audio/ 下面的（Ren'Py 的惯例）
                if stem not in self.index or rel.startswith(("images/", "audio/")):
                    self.index[stem] = rel

    def find(self, name):
        """按资源名找相对路径（相对于素材根目录）。找不到返回空串。"""
        if not self.root or not name:
            return ""
        name = str(name).strip().strip('"').replace("\\", "/")
        stem = os.path.splitext(os.path.basename(name))[0].lower()
        # 1) 原名直接命中
        for ext in IMAGE_EXT + AUDIO_EXT:
            for cand in (name + ext, "images/" + name + ext, "audio/" + name + ext):
                if cand.lower() in self.exact:
                    return self.exact[cand.lower()].replace("\\", "/")
        # 2) 去掉扩展名按 stem 找
        if stem in self.index:
            rel = self.index[stem]
            return os.path.join(self.root, rel).replace("\\", "/")
        return ""


# --------------------------------------------------------------------------- #
# 转换上下文
# --------------------------------------------------------------------------- #
class Ctx(object):
    """一次转换的全部中间状态。"""

    def __init__(self, source, assets=None):
        self.source = source
        self.assets = assets
        self.chars = {}          # Ren'Py 变量名 -> 显示名
        self.char_order = []     # 显示名（去重，按出现顺序）
        self.images = {}         # image 键 -> 素材里的相对路径
        self.labels = {}         # Ren'Py 标签名 -> STMG 标签名
        self.used_labels = set()
        self.report = Report("Ren'Py → STMG 转换报告", source, "")
        self.title = ""
        self.var_names = set()   # 出现过的变量名（STMG 形式）

    # ---- 角色 ---- #
    def add_char(self, var, name):
        """登记一个角色（define e = Character("艾琳")）。"""
        disp = (name or "").strip() or var
        self.chars[var] = disp
        if disp not in self.char_order:
            self.char_order.append(disp)

    def tick(self, key, n=1):
        self.report.tick(key, n)

    def note(self, where, why, raw=""):
        self.report.note(where, why, raw)


# --------------------------------------------------------------------------- #
# 素材路径
# --------------------------------------------------------------------------- #
def asset_path(ctx, name, where, raw):
    """把 Ren'Py 的资源名换成 STMG 里的相对路径。

    找得到 -> 拷进输出旁边的 assets/，返回 "assets/xxx.png"；
    找不到 -> 原样保留名字，并记进报告。
    """
    if not name:
        return ""
    rel = ctx.assets.find(name) if ctx.assets else ""
    if not rel:
        ctx.note(where, "素材没找到，路径原样保留（记得自己把图放进项目里）", raw)
        return name.replace("\\", "/")
    return "assets/" + rel.replace("\\", "/")


def copy_needed(ctx, out_dir):
    """把剧本里用到的素材拷到输出旁边的 assets/ 目录。返回拷贝的文件数。"""
    if not ctx.assets:
        return 0
    wanted = {}
    for rel in ctx.used_assets:
        src = ctx.assets.exact.get(rel.lower())
        if src and os.path.isfile(src):
            wanted[rel] = src
    n = 0
    for rel, src in sorted(wanted.items()):
        dst = os.path.join(out_dir, "assets", rel.replace("/", os.sep))
        d = os.path.dirname(dst)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        if not os.path.isfile(dst) or os.path.getsize(dst) != os.path.getsize(src):
            shutil.copy2(src, dst)
        n += 1
    return n


# --------------------------------------------------------------------------- #
# 台词与文本
# --------------------------------------------------------------------------- #
def render_text(ctx, where, raw_text):
    """Ren'Py 的台词正文 -> STMG 的台词表达式。

    没插值 -> ``"文本"``；
    有 ``[变量]`` -> 拼成 ``"前" + 变量 + "后"``（STMG 的字符串拼接写法）。
    """
    body = unescape(strip_quotes(raw_text.strip()))
    body = renpy_tags_to_stmg(body)

    parts = re.split(r'(\[[^\[\]]+\])', body)
    pieces = []
    for p in parts:
        if not p:
            continue
        m = re.fullmatch(r'\[([^\[\]]+)\]', p)
        if m and re.fullmatch(r'[A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff.]*', m.group(1)):
            pieces.append(stm_var(m.group(1)))       # 变量，不加引号
        else:
            pieces.append(quote_text(p.replace('"', "'")))
    if not pieces:
        return '""'
    if len(pieces) == 1:
        only = pieces[0]
        if only.startswith('"'):
            return only
        return '"" + ' + only
    expr = " + ".join(pieces)
    if not expr.startswith('"'):
        expr = '"" + ' + expr
    return expr


def say(ctx, who, text_expr):
    """拼一条 STMG 台词（``who"text"``，中间没有空格）。"""
    if who:
        return '%s%s' % (who, text_expr)
    return text_expr


# --------------------------------------------------------------------------- #
# 主转换
# --------------------------------------------------------------------------- #
class Converter(object):
    """把一个 .rpy 转成 STMG 的行列表。"""

    def __init__(self, ctx):
        self.ctx = ctx

    # ---- 预扫描：角色 / image / 标签 / default ---- #
    def scan(self, items):
        ctx = self.ctx
        for ind, text, ln in items:
            t = text.strip()
            m = RE_DEF_CHAR.match(t)
            if m:
                ctx.add_char(m.group(1), first_string(m.group(2)))
                continue
            m = RE_DEF_NAME.match(t)
            if m and not ctx.title:
                ctx.title = m.group(1)
                continue
            m = RE_IMAGE.match(t)
            if m:
                ctx.images[" ".join(m.group(1).split())] = m.group(2)
                continue
            m = RE_LABEL.match(t)
            if m:
                stm, _changed = safe_label(m.group(1).replace(".", "_"))
                ctx.labels[m.group(1)] = stm
                ctx.used_labels.add(stm)

    # ---- 块范围 ---- #
    @staticmethod
    def span(items, i):
        """第 i 行的块范围 [i+1, j)。"""
        ind = items[i][0]
        j = i + 1
        while j < len(items) and items[j][0] > ind:
            j += 1
        return j

    # ---- 主体 ---- #
    def convert(self, items, out, level=0):
        """把 items（同一层的语句）转成 STMG 行，追加到 out。"""
        i = 0
        while i < len(items):
            ind, text, ln = items[i]
            if text.startswith("<--"):
                out.append(self.pad(level) + text)
                i += 1
                continue
            i = self.one(items, i, out, level)
        return out

    def pad(self, level):
        """缩进前缀（STMG 每层 4 格）。"""
        return " " * (4 * level)

    def one(self, items, i, out, level):
        """转换一条语句，返回下一条的下标。"""
        ctx = self.ctx
        ind, text, ln = items[i]
        pad = self.pad(level)

        # ---- label ---- #
        m = RE_LABEL.match(text)
        if m:
            name = m.group(1)
            stm = ctx.labels.get(name) or safe_label(name.replace(".", "_"))[0]
            ctx.used_labels.add(stm)
            out.append(pad + "%s:" % stm)
            j = self.span(items, i)
            body = items[i + 1:j]
            if body:
                out.append("")
                self.convert(body, out, level)
            ctx.tick("标签")
            return j

        # ---- menu ---- #
        if RE_MENU.match(text):
            return self.menu(items, i, out, level)

        # ---- if / elif / else ---- #
        if RE_IF.match(text) or RE_ELIF.match(text) or RE_ELSE.match(text):
            return self.chain(items, i, out, level)

        # ---- default x = 0 ---- #
        m = RE_DEFAULT.match(text)
        if m:
            ctx.var_names.add(stm_var(m.group(1)))
            ctx.tick("变量初值")
            out.append(pad + "SET %s = %s" % (stm_var(m.group(1)),
                                              self.value(ctx, m.group(2))))
            return i + 1

        # ---- define / image（预扫描已经消化掉了）----
        if text.startswith("define ") or text.startswith("image "):
            ctx.tick("定义(已消化)")
            return i + 1

        # ---- $ 语句 ---- #
        if text.startswith("$"):
            self.python_stmt(ctx, ln, text[1:].strip(), out, level)
            return i + 1

        # ---- scene ---- #
        if text.startswith("scene ") or text == "scene":
            self.scene(ctx, ln, text, out, level)
            return i + 1

        # ---- show ---- #
        if text.startswith("show "):
            self.show(ctx, ln, text, out, level)
            return i + 1

        # ---- hide ---- #
        if text.startswith("hide "):
            rest = text[5:].strip()
            name = re.split(r'\s+(?:with|at|as)\s+', rest)[0]
            tag = self.tag_of(name)
            ctx.tick("hide")
            out.append(pad + 'S.hide("%s")' % tag)
            return i + 1

        # ---- 音频 ---- #
        for kw, method in (("play music", "S.play"), ("queue music", "S.play"),
                           ("play sound", "S.sound"), ("play audio", "S.sound"),
                           ("voice", "S.voice")):
            if text.startswith(kw + " "):
                fname = first_string(text[len(kw):])
                if not fname:
                    ctx.note(ln, "音频路径看不懂", text)
                    out.append(pad + "<-- 转换不了：%s -->" % text)
                    return i + 1
                rel = self.audio_path(ctx, ln, fname, text)
                ctx.tick(method.split(".")[1])
                out.append(pad + '%s("%s")' % (method, rel))
                return i + 1
        if text.startswith("stop music") or text.startswith("stop audio"):
            ctx.tick("stop")
            out.append(pad + 'S.stop("bgm")')
            return i + 1
        if text.startswith("stop sound"):
            ctx.tick("stop")
            out.append(pad + 'S.stop("se")')
            return i + 1
        if text.startswith("stop voice"):
            ctx.tick("stop")
            out.append(pad + 'S.stop("voice")')
            return i + 1

        # ---- 跳转 / 调用 / 返回 ---- #
        if text.startswith("jump "):
            target = text[5:].strip()
            stm = ctx.labels.get(target)
            if stm is None:
                stm, _ = safe_label(target.replace(".", "_"))
            if target not in ctx.labels:
                ctx.note(ln, "跳转到不存在的标签「%s」，跑到这里会报错" % target, text)
                ctx.tick("跳转目标缺失")
            ctx.tick("jump")
            out.append(pad + 'S.jump("%s")' % stm)
            return i + 1
        if text.startswith("call "):
            target = text[5:].strip()
            stm = ctx.labels.get(target)
            if stm is None:
                stm, _ = safe_label(target.replace(".", "_"))
            if target not in ctx.labels:
                ctx.note(ln, "调用不存在的标签「%s」" % target, text)
            ctx.tick("call")
            out.append(pad + 'Call "%s"' % stm)
            return i + 1
        if text in ("return", "return()"):
            ctx.tick("return")
            out.append(pad + "Return")
            return i + 1

        # ---- 转场 ---- #
        if text.lower() == "with" or text.lower().startswith("with "):
            kind = text[4:].strip().lower() if len(text) > 4 else ""
            if kind in TRANSITIONS:
                ctx.tick("转场")
                out.append(pad + 'S.transition("%s")' % TRANSITIONS[kind])
            else:
                ctx.note(ln, "转场「%s」STMG 没有，忽略了" % (kind or "空"), text)
                ctx.tick("丢弃(转场)")
            return i + 1

        # ---- 台词 ---- #
        say_re = split_rpy_say(text)
        if say_re is not None:
            var, raw_text = say_re
            if var:
                who = self.ctx.chars.get(var)
                if who is None:
                    who = var
                    ctx.note(ln, "说话人「%s」没有 define 过，先按变量名注册" % var, text)
                expr = render_text(ctx, ln, raw_text)
                ctx.tick("台词")
                out.append(pad + say(ctx, who, expr))
            else:
                expr = render_text(ctx, ln, raw_text)
                ctx.tick("旁白")
                out.append(pad + expr)
            return i + 1

        # ---- 明确可以忽略的 ---- #
        low = text.lower()
        for k in SKIP_PREFIX:
            if low.startswith(k):
                ctx.tick("忽略(界面/等待)")
                return i + 1

        # ---- 真的转不了 ---- #
        return self.unknown(items, i, out, level)

    # ---- 台词里的说话人 ---- #
    def tag_of(self, name):
        """立绘的 tag：优先用角色的显示名。"""
        base = str(name or "").split()[0] if str(name or "").split() else ""
        disp = self.ctx.chars.get(base)
        return disp or base or "sprite"

    # ---- scene / show ---- #
    def scene(self, ctx, ln, text, out, level):
        pad = self.pad(level)
        rest = text[6:].strip() if text.startswith("scene ") else ""
        if not rest:
            ctx.tick("scene")
            out.append(pad + 'S.cg("")')
            return
        name = re.split(r'\s+(?:with|at|as|behind|onlayer|zorder)\s+', rest)[0]
        name = name.strip()
        key = " ".join(name.split())
        raw = ctx.images.get(key, key)
        rel = asset_path(ctx, raw, ln, text)
        ctx.used_assets.add(rel.replace("assets/", "", 1)) if rel.startswith("assets/") else None
        ctx.tick("scene")
        out.append(pad + 'S.cg("%s")' % rel)

    def show(self, ctx, ln, text, out, level):
        pad = self.pad(level)
        rest = text[5:].strip()
        name = re.split(r'\s+(?:with|at|as|behind|onlayer|zorder)\s+', rest)[0].strip()
        at_raw = ""
        m = re.search(r'\bat\s+([A-Za-z_][\w,\s]*?)(?=\s+(?:with|behind|onlayer|as|zorder)\b|$)', rest)
        if m:
            at_raw = m.group(1)
        tag = re.search(r'\bas\s+([A-Za-z_][\w]*)', rest)
        key = " ".join(name.split())
        raw = ctx.images.get(key, key)
        rel = asset_path(ctx, raw, ln, text)
        if rel.startswith("assets/"):
            ctx.used_assets.add(rel[len("assets/"):])
        pos = pick_pos(at_raw) or "center"
        name_tag = tag.group(1) if tag else self.tag_of(name)
        ctx.tick("show->立绘")
        out.append(pad + 'S.character("%s", pos="%s", tag="%s")' % (rel, pos, name_tag))

    def audio_path(self, ctx, ln, fname, raw):
        """音频路径（找到了就拷进 assets/）。"""
        rel = ctx.assets.find(fname) if ctx.assets else ""
        if not rel:
            ctx.note(ln, "音频没找到，路径原样保留", raw)
            return fname.replace("\\", "/")
        ctx.used_assets.add(rel)
        return "assets/" + rel

    # ---- $ 语句 ---- #
    def python_stmt(self, ctx, ln, code, out, level):
        pad = self.pad(level)
        if "renpy.input" in code:
            prompt = ""
            m = re.search(r'renpy\.input\s*\(\s*(.*?)\s*\)\s*$', code)
            if m:
                prompt = first_string(m.group(1)) or ""
            ctx.tick("询问输入")
            out.append(pad + 'STM.Q = "%s"' % prompt.replace('"', "'"))
            out.append(pad + "Question:")
            return
        m = RE_ASSIGN.match(code)
        if m:
            name, op, value = m.group(1), m.group(2), m.group(3)
            var = stm_var(name)
            ctx.var_names.add(var)
            expr = self.value(ctx, value)
            if op == "=":
                out.append(pad + "SET %s = %s" % (var, expr))
            elif op == "+=":
                out.append(pad + "SET %s = %s + (%s)" % (var, var, expr))
            elif op == "-=":
                out.append(pad + "SET %s = %s - (%s)" % (var, var, expr))
            elif op == "*=":
                out.append(pad + "SET %s = %s * (%s)" % (var, var, expr))
            elif op == "/=":
                out.append(pad + "SET %s = %s / (%s)" % (var, var, expr))
            else:
                ctx.note(ln, "赋值运算符看不懂", code)
                out.append(pad + "<-- 转换不了：$ %s -->" % code)
            ctx.tick("变量赋值")
            return
        ctx.note(ln, "$ 语句没看懂", code)
        out.append(pad + "<-- 转换不了：$ %s -->" % code)

    def value(self, ctx, raw):
        """把 Ren'Py 的字面量翻成 STMG 能求值的表达式。"""
        v = str(raw or "").strip()
        if v in ("True", "true"):
            return "1"
        if v in ("False", "false"):
            return "0"
        if v in ("None", "null"):
            return '""'
        m = re.fullmatch(r'_(?:\("(.*)"|\'(.*)\')', v)
        if m:
            return quote_text(m.group(1) or m.group(2) or "")
        return norm_expr(v)

    # ---- if / elif / else 链 ---- #
    def chain(self, items, i, out, level):
        """Ren'Py 的 if/elif/else 链 -> STMG 的 If / Else 嵌套。

        STMG 没有 elif，elif 展开成「Else: 里面套一个 If」。
        关键：Else: 必须和它配对的那个 If 同一缩进，否则 parser 会认错。
        """
        ctx = self.ctx
        pad = self.pad(level)
        idx = i
        first = True
        while True:
            if idx >= len(items):
                break
            text = items[idx][1]
            m_if, m_el, m_es = RE_IF.match(text), RE_ELIF.match(text), RE_ELSE.match(text)
            cond = m_if.group(1) if m_if else (m_el.group(1) if m_el else None)
            j = self.span(items, idx)
            body = items[idx + 1:j]
            if cond is None:
                # else 分支
                out.append(pad + "Else:")
                if body:
                    self.convert(body, out, level + 1)
                else:
                    out.append(self.pad(level + 1) + "<-- 这里原来没有内容 -->")
                ctx.tick("else")
            else:
                if not first:
                    out.append(pad + "Else:")
                    inner = self.pad(level + 1)
                else:
                    inner = pad
                out.append(inner + "If %s:" % norm_expr(cond))
                if body:
                    self.convert(body, out, level + 1 if not first else level + 1)
                else:
                    out.append(self.pad(level + 1) + "<-- 这个分支原来没有内容 -->")
                ctx.tick("if")
            first = False
            idx = j
            if idx < len(items) and items[idx][0] == items[i][0] and \
                    (RE_ELIF.match(items[idx][1]) or RE_ELSE.match(items[idx][1])):
                continue
            break
        return idx

    # ---- menu ---- #
    def menu(self, items, i, out, level):
        """Ren'Py 的 menu -> Choose: + If "选项":。"""
        ctx = self.ctx
        pad = self.pad(level)
        j = self.span(items, i)
        body = items[i + 1:j]
        opts = []
        caption = ""
        k = 0
        while k < len(body):
            _ind, ctext, cln = body[k]
            m = RE_OPTION.match(ctext.strip())
            if m:
                cap = m.group("cap").replace('"', "'")
                if m.group("cond"):
                    ctx.note(cln, "选项带条件，条件被忽略了", "if %s" % m.group("cond"))
                end = k + 1
                while end < len(body) and body[end][0] > body[k][0]:
                    end += 1
                opts.append((cap, body[k + 1:end], cln))
                k = end
                continue
            # 菜单里第一行不是选项 -> 当提示语
            if not caption and ctext.strip().startswith(('"', "'")):
                caption = strip_quotes(ctext.strip())
                k += 1
                continue
            ctx.note(cln, "menu 里没看懂的语句", ctext)
            k += 1

        if not opts:
            ctx.note(items[i][2], "menu 里没有解析出选项", items[i][1])
            return j

        if caption:
            out.append(pad + quote_text(caption))
            out.append("")
        out.append(pad + "Choose:")
        for cap, _sub, _cl in opts:
            out.append(pad + '    "%s"' % cap)
        out.append("")
        for cap, sub, cln in opts:
            out.append(pad + 'If "%s":' % cap)
            if sub:
                self.convert(sub, out, level + 1)
            else:
                out.append(self.pad(level + 1) + "<-- 这个选项原来没有内容 -->")
            out.append("")
        ctx.tick("选择支", len(opts))
        return j

    # ---- 转不了的整块 ---- #
    def unknown(self, items, i, out, level):
        """转不了的整块代码，逐行注释掉（别让后面的正文被吃掉）。"""
        ctx = self.ctx
        j = self.span(items, i)
        text = items[i][1]
        head = text.split(":")[0].split()[0] if text.split() else text
        why = {
            "screen": "界面定义，STMG 用 gui.py 画界面",
            "transform": "变换定义，STMG 暂时没有",
            "style": "样式定义，STMG 暂时没有",
            "init": "初始化块（Python）",
            "python": "Python 块",
            "nvl": "对话模式切换",
            "voice": "旁白模式声明",
            "camera": "镜头声明",
        }.get(head, "没见过的语句")
        ctx.note(items[i][2], why, text)
        ctx.tick("无法转换")
        for _ind, t, _ln in items[i:j][:8]:
            out.append(self.pad(level) + "<-- 没能转换（%s）：%s -->"
                       % (why, t.replace("-->", "→")))
        if j - i > 8:
            out.append(self.pad(level) + "<-- ... 还有 %d 行（详见转换报告）-->" % (j - i - 8))
        return j


# --------------------------------------------------------------------------- #
# 读文件
# --------------------------------------------------------------------------- #
def build_items(text):
    """把 .rpy 的源码转成 [(缩进, 语句, 行号)]。"""
    items = []
    for ln, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        code = strip_hash_comment(raw).rstrip()
        if not code.strip():
            if raw.strip().startswith("#"):
                items.append((indent_of(raw), "<-- %s -->" % raw.strip()[1:].strip(), ln))
            continue
        items.append((indent_of(raw), code.strip(), ln))
    return items


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def convert_file(src, out_path, assets_dir=None):
    """转换一个 .rpy。返回 (report, body_lines)。"""
    text = read_text(src)
    assets = Assets(assets_dir) if assets_dir else None
    ctx = Ctx(src, assets)
    ctx.used_assets = set()
    conv = Converter(ctx)

    items = build_items(text)
    conv.scan(items)

    body = []
    # 角色注册先写（不然 check.py 会说「角色还没登场就开口说话」）
    if ctx.char_order:
        body.append("<-- 下面这些角色是从 define Character(...) 转过来的 -->")
        for disp in ctx.char_order:
            body.append('S.character("%s")' % disp)
        body.append("")

    # default 变量初值
    defaults = [(it[1], it[2]) for it in items if RE_DEFAULT.match(it[1])]
    conv.convert(items, body, 0)

    # 结尾块
    ending = ['"（本剧本由 tools/rpy2stm.py 自动转换，请人工校对一遍）"']
    return ctx, body, ending


def main(argv):
    enable_utf8()
    args = argv[1:]
    if not args or "--help" in args or "-h" in args:
        print(__doc__)
        return 0

    src = None
    out_path = None
    report_path = None
    assets_dir = None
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
        elif a == "--assets":
            i += 1
            if i >= len(args):
                print("选项 --assets 后面缺参数")
                return 1
            assets_dir = args[i]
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

    ctx, body, ending = convert_file(src, out_path, assets_dir)

    title = ctx.title or os.path.splitext(os.path.basename(src))[0]
    header = stmg_header(title, pack="com.example.renpy")
    write_stm(out_path, header, body, ending)

    # 素材拷贝
    out_dir = os.path.dirname(os.path.abspath(out_path))
    n_assets = copy_needed(ctx, out_dir)

    # 报告
    ctx.report.output = os.path.abspath(out_path)
    notes = [
        "转换器是**尽力转换**：转不动的都写在上面「需要手工处理的」里，没有静默丢弃。",
        "STMG 的台词写法是 `名字\"台词\"`（中间没有空格）；变量第一次出现必须用 `SET`。",
        "Ren'Py 的 label 之间是跳转关系，STMG 是顺序流：导入后请检查各段是否需要 `S.jump` 串起来。",
        "Ren'Py 的 `return` 转成了 STMG 的 `Return`（被 `Call` 调用时正常返回，"
        "顶层则结束剧本）。",
    ]
    if ctx.assets:
        notes.append("用到的素材已拷到输出旁边的 `assets/` 目录，剧本里写的是相对路径。")
    else:
        notes.append("这次没给 `--assets`，素材路径原样保留了，记得自己把图/音拷进项目里。")
    ctx.report.write(report_path, notes)

    print("-" * 56)
    print("来源　　：%s" % os.path.abspath(src))
    print("输出　　：%s" % os.path.abspath(out_path))
    if report_path:
        print("报告　　：%s" % os.path.abspath(report_path))
    print("角色　　：%d 个" % len(ctx.char_order))
    if n_assets:
        print("素材　　：复制 %d 个文件到 assets/" % n_assets)
    print_summary(ctx.report, os.path.abspath(out_path))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
