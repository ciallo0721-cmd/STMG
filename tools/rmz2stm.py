#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""RPG Maker MZ 事件 JSON → STMG 剧本（尽力转换版）。

    python tools/rmz2stm.py <事件.json 或目录> --out <输出.stm> [--report 报告.md]

输入可以是：
    * 一个 MZ 地图 / 事件 JSON（比如 ``data/Map001.json``）；
    * 一个装着若干 ``*.json`` 的目录（按文件名排序，全部并进一份剧本）。

转换结果是一份能直接喂给 ``python tools/check.py`` 的 STMG 剧本。

映射（按第 4 期接口契约第 4.2 节）：
    命令 101 / 401 / 405（文本）  ->  who"text"  （101 的 parameters[0] 当说话人）
    命令 102 / 402 / 401（选择支）->  Choose: + 缩进选项 + If "选项名": + 缩进
    命令 121（开关）              ->  SET 开关N = 1 / 0 / 1 - 开关N
    命令 122（变量）              ->  SET 变量N = ...

MZ 的事件指令是一条扁平列表，靠 ``indent`` 表示层级；本导入器用 402 / 404
标记切出选择支的各个分支，逐支转成 ``If "选项名":`` —— 契约里写的「401 分支」
也一并兼容（没有 402 时拿 401 当分支标题）。

转不了的东西（移动路线 / 条件分岐 / 插件命令 / 图片显示……）一条条列进报告，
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
    Report, clean_text, enable_utf8, print_summary, read_json,
    safe_who, say_line, stmg_header, write_stm,
)

# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #
# MZ 事件命令代码
CODE_END = 0             # 指令列表结束（结构标记，忽略）
CODE_TEXT = 101          # 显示文章（第一条）
CODE_CHOICES = 102       # 显示选择项
CODE_COMMENT = 108       # 注释
CODE_SWITCH = 121        # 操作开关
CODE_VARIABLE = 122      # 操作变量
CODE_TEXT_LINE = 401     # 文章的后续行 /（兼容）选择支分支标题
CODE_CHOICE_ITEM = 402   # 选择项分支（When）
CODE_CHOICE_CANCEL = 403 # 选择项「取消」
CODE_CHOICE_END = 404    # 选择项结束
CODE_SCROLL_TEXT = 405   # 滚动文字

TEXT_CODES = (CODE_TEXT, CODE_TEXT_LINE, CODE_SCROLL_TEXT)

# 开关操作（parameters[0]）
SWITCH_OPS = {0: "ON", 1: "OFF", 2: "切换"}
# 变量操作（parameters[0]）
VAR_OPS = {0: "=", 1: "+", 2: "-", 3: "*", 4: "/", 5: "%"}

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".avif", ".psd")


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def is_image_name(s):
    """一个参数看着像立绘 / 图片文件名吗（带常见图片后缀）。"""
    low = str(s or "").strip().lower()
    return any(low.endswith(ext) for ext in IMAGE_EXT)


def text_of(params):
    """从命令参数里挑出正文。

    MZ 的 101 参数形如 ``[脸图, 脸号, 背景, 位置, 正文]``，正文在最后；
    401 的正文在 ``params[0]``；405 的正文位置不固定。这里统一取
    「最长的、不像图片文件名的字符串参数」，稳且不用死记索引。
    """
    cands = []
    for p in params or []:
        if isinstance(p, str) and p.strip() and not is_image_name(p) and "/" not in p:
            cands.append(p.strip())
    if not cands:
        return ""
    return max(cands, key=len)


def speaker_of(params, code):
    """101 的脸图 / 说话人参数（parameters[0]）能当说话人就用。

    注意：MZ 里它有时是脸图名（比如 ``Actor1``），有时真是说话人名字。
    这里只要非空、不像图片文件、不含路径就当说话人；认错了报告里会写清楚，
    作者手工改一下即可。401 / 405 没有这个参数，返回空串。
    """
    if code != CODE_TEXT or not params:
        return ""
    first = params[0]
    if not isinstance(first, str):
        return ""
    s = first.strip()
    if not s or is_image_name(s) or "/" in s or "\\" in s:
        return ""
    body = text_of(params)
    if body and s == body:
        return ""
    return s


def var_name(kind, idx):
    """MZ 的开关 / 变量编号 -> STMG 变量名（开关1 / 变量1）。"""
    return "%s%s" % (kind, int(idx) if str(idx).isdigit() else idx)


def where_of(src, cmd, idx):
    """报告里定位一条命令用的字符串。"""
    return "%s:第%d条(代码%d)" % (os.path.basename(src), idx + 1, cmd.code)


# --------------------------------------------------------------------------- #
# 命令封装
# --------------------------------------------------------------------------- #
class Cmd(object):
    """一条 MZ 事件指令（只留转换要用的字段）。"""

    def __init__(self, code, indent, params, src, pos):
        self.code = code
        self.indent = int(indent or 0)
        self.params = params or []
        self.src = src
        self.pos = pos           # 在原始 list 里的下标（报告定位用）

    def where(self):
        return where_of(self.src, self, self.pos)


# --------------------------------------------------------------------------- #
# 读取事件
# --------------------------------------------------------------------------- #
def _iter_command_lists(data):
    """从一份 MZ JSON 里找出所有「指令列表」，产出 (来源标签, list)。

    兼容三种常见结构：
        {"events": [{"name": ..., "pages": [{"list": [...]}]}]}  —— MZ 地图
        {"pages": [{"list": [...]}]}                             —— 单个事件
        [...] 或 {"list": [...]}                                 —— 直接就是指令表
    """
    if isinstance(data, list):
        yield ("事件", data)
        return
    if not isinstance(data, dict):
        return
    if isinstance(data.get("list"), list):
        name = str(data.get("name") or data.get("displayName") or "事件")
        yield (name, data["list"])
        return
    if isinstance(data.get("pages"), list):
        name = str(data.get("name") or data.get("displayName") or "事件")
        for page in data["pages"]:
            if isinstance(page, dict) and isinstance(page.get("list"), list):
                yield (name, page["list"])
        return
    events = data.get("events")
    if isinstance(events, list):
        for ev in events:
            if not isinstance(ev, dict):
                continue
            ename = str(ev.get("name") or "事件%s" % ev.get("id", "?"))
            pages = ev.get("pages") or []
            for page in pages:
                if isinstance(page, dict) and isinstance(page.get("list"), list):
                    yield (ename, page["list"])


def load_cmds(path):
    """读一个 JSON 文件 -> [Cmd]。读不了返回空列表（不抛异常，记报告）。"""
    data = read_json(path)
    out = []
    if data is None:
        return out
    for _name, lst in _iter_command_lists(data):
        for idx, raw in enumerate(lst):
            if not isinstance(raw, dict):
                continue
            try:
                code = int(raw.get("code", -1))
            except (TypeError, ValueError):
                code = -1
            out.append(Cmd(code, raw.get("indent", 0), raw.get("parameters", []),
                           path, idx))
    return out


def input_files(target):
    """把输入参数展开成 JSON 文件列表（目录 -> 里面所有 *.json，排序）。"""
    if os.path.isfile(target):
        return [target]
    if os.path.isdir(target):
        names = sorted(n for n in os.listdir(target) if n.lower().endswith(".json"))
        return [os.path.join(target, n) for n in names]
    return []


# --------------------------------------------------------------------------- #
# 转换上下文
# --------------------------------------------------------------------------- #
class Ctx(object):
    """一次转换的中间状态。"""

    def __init__(self, source):
        self.source = source
        self.speakers = []        # 说话人（去重，按出现顺序）
        self._speaker_set = set()
        self.vars = set()         # 已经 SET 过的变量（复合赋值补初值用）
        self.report = Report("RPG Maker MZ → STMG 转换报告", source, "")

    def add_speaker(self, who):
        who = (who or "").strip()
        if who and who not in self._speaker_set:
            self._speaker_set.add(who)
            self.speakers.append(who)

    def tick(self, key, n=1):
        self.report.tick(key, n)

    def note(self, where, why, raw=""):
        self.report.note(where, why, raw)


# --------------------------------------------------------------------------- #
# 转换主体
# --------------------------------------------------------------------------- #
class Converter(object):
    """把一串 MZ 命令转成 STMG 行列表。"""

    def __init__(self, ctx):
        self.ctx = ctx

    def pad(self, level):
        """缩进前缀（STMG 每层 4 格）。"""
        return " " * (4 * level)

    # ---- 预扫描：说话人 ---- #
    def scan_speakers(self, cmds):
        """MZ 的指令表是扁平的，扫一遍就够了（选择支分支也在同一张表里）。"""
        for c in cmds:
            if c.code in TEXT_CODES:
                who = speaker_of(c.params, c.code)
                if who:
                    self.ctx.add_speaker(who)
                # 401 续行沿用上一条 101 的说话人，也要注册
                if c.code == CODE_TEXT_LINE and self._last_speaker:
                    self.ctx.add_speaker(self._last_speaker)
            if c.code == CODE_TEXT:
                self._last_speaker = speaker_of(c.params, c.code)
        self._last_speaker = ""

    # ---- 文本 ---- #
    def text_cmd(self, cmd, out, level, last_speaker):
        """101 / 401 / 405 -> 一条台词。"""
        pad = self.pad(level)
        body = clean_text(text_of(cmd.params))
        if not body:
            self.ctx.note(cmd.where(), "文本命令里没找到正文", cmd.params)
            self.ctx.tick("无法转换")
            out.append(pad + "<-- 转换不了：空的文本命令 -->")
            return
        # 101 用自带说话人；401 续行沿用上一条 101 的说话人
        who = speaker_of(cmd.params, cmd.code) if cmd.code == CODE_TEXT else last_speaker
        self.ctx.tick("台词" if who else "旁白")
        out.append(pad + say_line(who, body))

    # ---- 开关 121 ---- #
    def switch_cmd(self, cmd, out, level):
        """121 -> SET 开关N = 1 / 0 / 1 - 开关N。"""
        pad = self.pad(level)
        p = cmd.params
        if len(p) < 3:
            self.ctx.note(cmd.where(), "开关命令参数不全", cmd.params)
            self.ctx.tick("无法转换")
            out.append(pad + "<-- 转换不了：开关命令参数不全 -->")
            return
        try:
            op = int(p[0])
            start = int(p[1])
            end = int(p[2])
        except (TypeError, ValueError):
            self.ctx.note(cmd.where(), "开关编号看不懂", cmd.params)
            self.ctx.tick("无法转换")
            out.append(pad + "<-- 转换不了：开关编号看不懂 -->")
            return
        if op not in SWITCH_OPS:
            self.ctx.note(cmd.where(), "开关操作 %s 不支持" % op, cmd.params)
            self.ctx.tick("无法转换")
            out.append(pad + "<-- 转换不了：未知开关操作 %s -->" % op)
            return
        if end < start:
            start, end = end, start
        if end - start > 20:
            self.ctx.note(cmd.where(), "一次操作 %d 个开关，只转前 21 个" % (end - start + 1),
                          cmd.params)
            end = start + 20
        for n in range(start, end + 1):
            var = var_name("开关", n)
            if op == 0:
                expr = "1"
            elif op == 1:
                expr = "0"
            else:
                expr = "1 - %s" % var
                if var not in self.ctx.vars:
                    self.ctx.tick("变量初值")
                    out.append(pad + "SET %s = 0" % var)
            self.ctx.vars.add(var)
            self.ctx.tick("开关")
            out.append(pad + "SET %s = %s" % (var, expr))

    # ---- 变量 122 ---- #
    def variable_cmd(self, cmd, out, level):
        """122 -> SET 变量N = ...。"""
        pad = self.pad(level)
        p = cmd.params
        if len(p) < 5:
            self.ctx.note(cmd.where(), "变量命令参数不全", cmd.params)
            self.ctx.tick("无法转换")
            out.append(pad + "<-- 转换不了：变量命令参数不全 -->")
            return
        try:
            op = int(p[0])
            start = int(p[1])
            end = int(p[2])
            operand_type = int(p[3])
            value = p[4]
        except (TypeError, ValueError):
            self.ctx.note(cmd.where(), "变量编号看不懂", cmd.params)
            self.ctx.tick("无法转换")
            out.append(pad + "<-- 转换不了：变量编号看不懂 -->")
            return
        if op not in VAR_OPS:
            self.ctx.note(cmd.where(), "变量操作 %s 不支持" % op, cmd.params)
            self.ctx.tick("无法转换")
            out.append(pad + "<-- 转换不了：未知变量操作 %s -->" % op)
            return
        if operand_type == 0:
            # 常量：数字原样，字符串加引号
            if isinstance(value, str):
                val = '"%s"' % value.replace('"', "'")
            else:
                val = str(value)
        elif operand_type == 1:
            # 另一个变量
            try:
                val = var_name("变量", int(value))
            except (TypeError, ValueError):
                self.ctx.note(cmd.where(), "操作数变量编号看不懂", cmd.params)
                self.ctx.tick("无法转换")
                out.append(pad + "<-- 转换不了：操作数变量编号看不懂 -->")
                return
        else:
            self.ctx.note(cmd.where(), "操作数类型 %s（随机数/角色参数等）转不了" % operand_type,
                          cmd.params)
            self.ctx.tick("无法转换")
            out.append(pad + "<-- 转换不了：操作数是 %s 类型 -->" % operand_type)
            return
        if end < start:
            start, end = end, start
        if end - start > 20:
            self.ctx.note(cmd.where(), "一次操作 %d 个变量，只转前 21 个" % (end - start + 1),
                          cmd.params)
            end = start + 20
        symbol = VAR_OPS[op]
        for n in range(start, end + 1):
            var = var_name("变量", n)
            if symbol == "=":
                expr = val
            else:
                expr = "%s %s (%s)" % (var, symbol, val)
                if var not in self.ctx.vars:
                    self.ctx.tick("变量初值")
                    out.append(pad + "SET %s = 0" % var)
            self.ctx.vars.add(var)
            self.ctx.tick("变量")
            out.append(pad + "SET %s = %s" % (var, expr))

    # ---- 选择支 102 ---- #
    def choice(self, cmds, i, out, level):
        """处理 102 选择支，返回下一条命令的下标。"""
        cmd = cmds[i]
        pad = self.pad(level)

        # 1) 选项文字：优先用 102 的 parameters[0] 列表
        captions = []
        p0 = cmd.params[0] if cmd.params else None
        if isinstance(p0, list):
            captions = [clean_text(x) for x in p0 if isinstance(x, str) and x.strip()]
        # 2) 找分支起点：402（契约兼容 401），以及结束标记 404
        #    用 depth 数嵌套的 102/404，免得把内层选择支的 404 当成自己的结束。
        starts = []
        depth = 0
        j = i + 1
        while j < len(cmds):
            c = cmds[j]
            if c.code == CODE_CHOICES:
                depth += 1
            elif c.code == CODE_CHOICE_END:
                if depth == 0:
                    break
                depth -= 1
            if depth == 0 and c.code in (CODE_CHOICE_ITEM, CODE_TEXT_LINE) \
                    and c.indent == cmd.indent + 1:
                cap = clean_text(text_of(c.params))
                if cap:
                    starts.append((cap, j))
            j += 1
        if not captions:
            captions = [cap for cap, _ in starts]
        if not captions:
            self.ctx.note(cmd.where(), "选择支里没解析出选项", cmd.params)
            self.ctx.tick("无法转换")
            out.append(pad + "<-- 转换不了：空的选择支 -->")
            return j + (1 if j < len(cmds) and cmds[j].code == CODE_CHOICE_END else 0)

        # 输出 Choose: + 缩进选项
        self.ctx.tick("选择支", len(captions))
        out.append(pad + "Choose:")
        for cap in captions:
            out.append(pad + '    "%s"' % cap.replace('"', "'"))
        out.append("")

        # 每个选项一个 If "选项名":，分支体递归转换
        for k, cap in enumerate(captions):
            out.append(pad + 'If "%s":' % cap.replace('"', "'"))
            begin = starts[k][1] + 1 if k < len(starts) else j
            end = starts[k + 1][1] if k + 1 < len(starts) else j
            body = cmds[begin:end]
            if body:
                self.convert_commands(body, out, level + 1)
            else:
                out.append(self.pad(level + 1) + "<-- 这个选项原来没有内容 -->")
            out.append("")

        # 跳过 404
        if j < len(cmds) and cmds[j].code == CODE_CHOICE_END:
            j += 1
        return j

    # ---- 转不了的 ---- #
    def unknown(self, cmd, out, level):
        """未知命令：记进报告 + 留个注释，不静默丢。"""
        why = {
            CODE_CHOICE_CANCEL: "选择支的「取消」分支 STMG 没有直接对应",
        }.get(cmd.code, "MZ 命令 %d 没有对应实现" % cmd.code)
        self.ctx.note(cmd.where(), why, cmd.params)
        self.ctx.tick("无法转换")
        out.append(self.pad(level) + "<-- 转换不了：%s -->"
                   % (str(cmd.params)[:60].replace("-->", "→")))

    # ---- 入口 ---- #
    def convert_commands(self, cmds, out, level=0):
        """把一串命令转成 STMG 行，追加到 out。"""
        i = 0
        last_speaker = ""
        while i < len(cmds):
            cmd = cmds[i]
            code = cmd.code
            if code == CODE_CHOICES:
                i = self.choice(cmds, i, out, level)
            elif code in TEXT_CODES:
                self.text_cmd(cmd, out, level, last_speaker)
                if code == CODE_TEXT:
                    last_speaker = speaker_of(cmd.params, cmd.code)
                i += 1
            elif code == CODE_SWITCH:
                self.switch_cmd(cmd, out, level)
                i += 1
            elif code == CODE_VARIABLE:
                self.variable_cmd(cmd, out, level)
                i += 1
            elif code == CODE_COMMENT:
                self.ctx.tick("注释")
                out.append(self.pad(level) + "<-- %s -->"
                           % clean_text(text_of(cmd.params)).replace("-->", "→"))
                i += 1
            elif code == CODE_END:
                i += 1
            elif code in (CODE_CHOICE_ITEM, CODE_CHOICE_CANCEL, CODE_CHOICE_END):
                # 孤立的分支标记（正常情况会被 choice() 吃掉）
                self.unknown(cmd, out, level)
                i += 1
            else:
                self.unknown(cmd, out, level)
                i += 1
        return out


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def convert_files(paths, source):
    """转换一个或多个 JSON。返回 (ctx, body, ending)。"""
    ctx = Ctx(source)
    conv = Converter(ctx)

    all_cmds = []
    for path in paths:
        cmds = load_cmds(path)
        if not cmds:
            ctx.note(os.path.basename(path), "文件读不了或里面没有可转换的事件指令", "")
            ctx.tick("无法转换")
            continue
        all_cmds.extend(cmds)
        ctx.tick("事件文件")
    conv.scan_speakers(all_cmds)

    body = ["Start:", ""]
    if ctx.speakers:
        body.append("<-- 下面这些说话人是从事件文本里抽出来的 -->")
        for who in ctx.speakers:
            body.append('S.character("%s")' % who.replace('"', "'"))
        body.append("")

    conv.convert_commands(all_cmds, body, 0)
    ending = ['"（本剧本由 tools/rmz2stm.py 自动转换，请人工校对一遍）"']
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
            print("只能给一个输入（文件或目录），多余的输入：%s" % a)
            return 1
        i += 1

    if not src:
        print("没给输入（用 --help 看用法）")
        return 1
    if not out_path:
        print("没给 --out（用 --help 看用法）")
        return 1
    paths = input_files(src)
    if not paths:
        print("找不到输入文件或目录：%s" % src)
        return 1

    ctx, body, ending = convert_files(paths, src)

    title = os.path.splitext(os.path.basename(src.rstrip("/\\")))[0] or "MZ导入"
    header = stmg_header(title, pack="com.example.rmz")
    write_stm(out_path, header, body, ending)

    ctx.report.output = os.path.abspath(out_path)
    notes = [
        "转换器是**尽力转换**：转不动的都写在上面「需要手工处理的」里，没有静默丢弃。",
        "STMG 的台词写法是 `名字\"台词\"`（中间没有空格）；变量第一次出现必须用 `SET`。",
        "MZ 的开关翻成了 `开关N`、变量翻成了 `变量N`（N 是事件编辑器里的编号）。",
        "101 的 parameters[0] 当说话人：若它是脸图名（如 Actor1）请手工改成角色名。",
        "401 续行沿用上一条 101 的说话人；选择支的 402/401 分支翻成了 If \"选项名\":。",
        "MZ 命令 403（取消分支）、移动路线 / 条件分岐 / 插件命令等没有对应实现，见清单。",
    ]
    ctx.report.write(report_path, notes)

    print("-" * 56)
    print("来源　　：%s" % os.path.abspath(src))
    print("输出　　：%s" % os.path.abspath(out_path))
    if report_path:
        print("报告　　：%s" % os.path.abspath(report_path))
    print("事件文件：%d 个" % len(paths))
    print("角色　　：%d 个" % len(ctx.speakers))
    print_summary(ctx.report, os.path.abspath(out_path))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
