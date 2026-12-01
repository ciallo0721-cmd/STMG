# -*- coding: utf-8 -*-
"""三个反向导入器（rpy2stm / ks2stm / rmz2stm）共用的底座。

    python tools/rpy2stm.py  ...    # Ren'Py  → STMG
    python tools/ks2stm.py   ...    # KRKR   → STMG
    python tools/rmz2stm.py  ...    # RPG Maker MZ → STMG

这个模块提供三样东西：

  1. **文本清洗**：把别人引擎的台词标记（{b}、\\*\\*、[color=]……）统一翻成
     STMG 的 Markdown 风格标记，外加变量名 / 标签名的合法化。
  2. **台词抽取**：把「谁说的 + 说了什么」拼成 STMG 的 `who"text"` 写法。
  3. **报告输出**：统一的「转换报告.md」格式，和 `tools/stm2renpy.py` 的风格对齐
     —— 转不了的东西一条条列出来，**绝不静默丢弃**。

原则（和 STMG 其它工具一致）：
  * 转换器是**尽力转换**：转不动的不要硬猜，写进报告让作者手工处理。
  * 打印到 stdout 的中文要先切 UTF-8（Windows 控制台是 cp1252，会整步判红）。
  * 退出码：0 = 成功（有警告也是 0），1 = 出错。
"""

import io
import os
import re
import sys
from collections import Counter

# --------------------------------------------------------------------------- #
# 输出编码兜底
# --------------------------------------------------------------------------- #
def enable_utf8():
    """把 stdout / stderr 切到 UTF-8（终端不认就用替换字符兜着）。

    干什么：
        Windows 的英文控制台（CI 用的 windows-latest 也是）默认编码是 cp1252，
        print 一个中文就抛 UnicodeEncodeError，把工具自己先弄死。这里统一
        切到 utf-8；万一终端真的不支持，errors="replace" 至少保证结论能打出来。

    被谁调用：三个导入器在 main() 开头都会调一次。
    """
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


# --------------------------------------------------------------------------- #
# 报告
# --------------------------------------------------------------------------- #
class Report(object):
    """一次转换的「账本」：统计 + 待手工处理清单。

    干什么：
        统计（stats）用来生成报告里的「转换统计」表；
        todo 里每一条是 (位置, 原因, 原文) —— 凡是没能自动转成 STMG 的内容
        都往这里塞，最后原样写进报告，**不静默丢弃**。

    被谁调用：三个导入器的转换主体（rpy2stm / ks2stm / rmz2stm）。
    """

    def __init__(self, title, source, output):
        self.title = title
        self.source = source
        self.output = output
        self.stats = Counter()
        self.todo = []

    # ---- 记账 ---- #
    def tick(self, key, n=1):
        """统计计数 +1（报告里的「转换统计」表用它）。"""
        self.stats[key] += n

    def note(self, where, why, raw=""):
        """记一条「需要手工处理」的内容。

        参数：
            where 位置（行号 / 标签名 / 命令号，随便什么能定位的东西）
            why   原因（中文，说清楚为什么转不了）
            raw   原文（尽量原样带过来，方便作者照着改）
        """
        self.todo.append((where, why, str(raw).strip()))

    # ---- 输出 ---- #
    def render(self, extra_notes=None):
        """生成报告正文（Markdown 字符串）。

        格式和 tools/stm2renpy.py 的「转换报告.md」对齐：
        标题 → 来源/输出 → 转换统计 → 怎么用 → 需要手工处理的 → 已知差异。
        """
        out = []
        out.append("# %s\n" % self.title)
        out.append("来源：`%s`\n" % self.source)
        out.append("输出：`%s`\n" % self.output)
        out.append("\n## 转换统计\n\n| 项目 | 数量 |\n|---|---|\n")
        for k, v in self.stats.most_common():
            out.append("| %s | %d |\n" % (k, v))
        out.append("\n## 怎么用\n\n")
        out.append("1. 用 `python tools/check.py <输出.stm> --verbose` 体检一遍\n"
                   "2. 有「提示」就按提示改（比如缺素材、立绘路径没解析出来）\n"
                   "3. 用 `python start.py --auto <输出.stm>` 无头跑一遍看看\n\n")
        out.append("## 需要手工处理的\n\n")
        if not self.todo:
            out.append("没有。全部转换成功。\n")
        else:
            out.append("| 位置 | 原因 | 原文 |\n|---|---|---|\n")
            for where, why, raw in self.todo:
                out.append("| %s | %s | `%s` |\n"
                           % (str(where).replace("|", "\\|"),
                              why.replace("|", "\\|"),
                              raw.replace("|", "\\|").replace("\n", " ")))
        out.append("\n## 已知差异\n\n")
        for line in (extra_notes or DEFAULT_NOTES):
            out.append("- %s\n" % line)
        return "".join(out)

    def write(self, path, extra_notes=None):
        """把报告写到文件（目录不存在就建）。返回写进去的路径。"""
        if not path:
            return ""
        d = os.path.dirname(os.path.abspath(path))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.render(extra_notes))
        return os.path.abspath(path)

    @property
    def todo_count(self):
        """有几处需要手工处理。"""
        return len(self.todo)


# 三个导入器共用的「已知差异」提示（各导入器可以自己追加）。
DEFAULT_NOTES = [
    "转换器是**尽力转换**：转不动的都写在上面「需要手工处理的」里，没有静默丢弃。",
    "STMG 的台词写法是 `名字\"台词\"`（中间没有空格）；变量第一次出现必须用 `SET`。",
    "导入出来的素材路径是原样搬过来的，素材文件还得自己拷进项目目录。",
]


# --------------------------------------------------------------------------- #
# STMG 剧本骨架
# --------------------------------------------------------------------------- #
def stmg_header(title, size="1280x720", pack="com.example.imported", ver="1.0.0"):
    """生成 STMG 剧本的「头部块」（< ... > 里的名称=值）。

    格式照 demo/script.stm：Size / title / Ver / Pack / Lang / Font。
    """
    return [
        "<",
        "Size=%s" % size,
        'title="%s"' % title.replace('"', "'"),
        'Ver="%s"' % ver,
        'Pack="%s"' % pack,
        'Lang="cn"',
        'Font="Microsoft YaHei"',
        ">",
    ]


def stmg_script(header, body, ending=None):
    """把头部 / 正文 / 结尾拼成一份完整的 STMG 剧本文本。

    参数：
        header 头部行列表（一般用 stmg_header() 生成）
        body   正文行列表（必须包含 Start:）
        ending 结尾行列表（可省）
    """
    lines = list(header)
    lines.append("<")
    lines.extend(body)
    lines.append(">")
    if ending:
        lines.append("<")
        lines.extend(ending)
        lines.append(">")
    return "\n".join(lines) + "\n"


def write_stm(path, header, body, ending=None):
    """写出一份 STMG 剧本文件，返回绝对路径。"""
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(stmg_script(header, body, ending))
    return os.path.abspath(path)


# --------------------------------------------------------------------------- #
# 文本清洗
# --------------------------------------------------------------------------- #
# STMG 的标记：{b}→**、{i}→*、{color=#xxx}→[color=#xxx]、{size=n}→[size=n]
_RE_RPY_B = re.compile(r"\{b\}(.*?)\{/b\}", re.S)
_RE_RPY_I = re.compile(r"\{i\}(.*?)\{/i\}", re.S)
_RE_RPY_COLOR = re.compile(r"\{color=(#[0-9a-fA-F]{3,8}|[A-Za-z]+)\}(.*?)\{/color\}", re.S)
_RE_RPY_SIZE = re.compile(r"\{size=(\d+)\}(.*?)\{/size\}", re.S)
_RE_RPY_DROP = re.compile(r"\{/?(?:u|w|p|nw|rp|fastforward|clear|done|plain)\}")
_RE_RPY_INTERP = re.compile(r"\[([A-Za-z_][\w.\[\]]*)\]")


def renpy_tags_to_stmg(text, notes=None):
    """Ren'Py 的行内标记 → STMG 的 Markdown 风格标记。

    干什么：
        {b}粗体{/b}   → **粗体**
        {i}斜体{/i}   → *斜体*
        {color=#f00}x{/color} → [color=#f00]x[/color]
        {size=24}x{/size}      → [size=24]x[/size]
        {u}下划线{/u} → 只留内容（STMG 没有下划线，记进 notes）
        {w} {p} {nw} 之类的控制标记 → 删掉

    参数：
        text  原始文本
        notes 可选的列表，用来收集「这条降级处理了」的信息（会被报告引用）
    返回：清洗后的文本。
    """
    if not text:
        return ""
    out = text
    out = _RE_RPY_B.sub(lambda m: "**%s**" % m.group(1), out)
    out = _RE_RPY_I.sub(lambda m: "*%s*" % m.group(1), out)
    out = _RE_RPY_COLOR.sub(lambda m: "[color=%s]%s[/color]" % (m.group(1), m.group(2)), out)
    out = _RE_RPY_SIZE.sub(lambda m: "[size=%s]%s[/size]" % (m.group(1), m.group(2)), out)
    if notes is not None and "{u}" in out:
        notes.append("下划线 {u} 在 STMG 里没有对应写法，只保留了文字")
    out = _RE_RPY_DROP.sub("", out)
    return out


def clean_text(text):
    """把文本压成一行（换行 / 制表符 → 空格，两端去空白）。

    STMG 一行就是一句话，源剧本里的软换行不能带进来。
    """
    if text is None:
        return ""
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("\n", " ").replace("\t", " ")
    s = re.sub(r"[ 　]+", " ", s)
    return s.strip()


def strip_quotes(text):
    """剥掉文本两端的英文双引号（Ren'Py 的字符串字面量）。"""
    s = (text or "").strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1]
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1]
    return s


def quote_text(text):
    """把文本包成 STMG 的字符串字面量（加双引号）。

    STMG 里台词的引号是硬性要求：say 语句的正文必须以 " 开头。
    """
    return '"%s"' % (text or "").replace('"', "'")


# --------------------------------------------------------------------------- #
# 台词抽取
# --------------------------------------------------------------------------- #
def say_line(who, text):
    """拼一条 STMG 台词。

    参数：
        who  说话人（None / 空串 = 旁白）
        text 台词内容（**不含**外层引号）
    返回：`角色"台词"` 或 `"旁白"` 这样的一行。

    注意 STMG 的写法是 `who"text"`（中间没有空格）。
    """
    body = quote_text(text)
    if who:
        return '%s%s' % (safe_who(who), body)
    return body


def normalize_char_name(name):
    """把角色名收拾成 STMG 认的形式（能当 `S.character("名字")` 的角色注册）。

    干什么：
        * 双引号换成单引号——STMG 的台词行 `who"text"` 里 who 不能带双引号；
        * 斜杠换成下划线——`S.character("a/b")` 会被当成立绘图片而不是角色注册；
        * 图片后缀去掉——`S.character("艾琳.png")` 同样会被当成图片。

    说话人名字和角色注册用的是同一个函数，两边才对得上。
    """
    s = str(name or "").strip()
    s = s.replace('"', "'").replace("\u201c", "'").replace("\u201d", "'")
    s = s.replace("/", "_").replace("\\", "_")
    for ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".avif"):
        if s.lower().endswith(ext):
            s = s[: -len(ext)]
            break
    return s.strip()


def safe_who(who):
    """把说话人名字收拾成 STMG 能认的形式。

    STMG 解析台词时，说话人部分不能含双引号、也不能以空格开头
    （见 stmg/parser.py 的 SAY_RE）。这里顺手把斜杠和图片后缀也去掉，
    免得角色注册和说话人对不上。
    """
    return normalize_char_name(who)


# Ren'Py 的说话人写法：变量名（可带 . 属性）+ 可选的姿态词 + 引号串
_RE_RPY_SAY = re.compile(r'^(?P<who>[A-Za-z_]\w*)(?:\.[A-Za-z_]\w*)*'
                          r'(?:\s+[A-Za-z_]\w*)*\s+(?P<text>".*"|\'.*\')\s*$')
_RE_RPY_BARE = re.compile(r'^(?:centered|extend|nvl\s+clear)?\s*(?P<text>".*"|\'.*\')\s*$')

# 这些词看着像角色变量，其实是说「旁白」的方式
_RPY_NARRATION = ("centered", "extend", "nvl", "center")


def split_rpy_say(line):
    """把 Ren'Py 的一行台词拆成 (说话人变量, 文本)。

    认这几种写法：
        e "你好"            → ("e", "你好")
        e.center "你好"     → ("e", "你好")
        e happy "你好"      → ("e", "你好")     （姿态词不算说话人）
        "旁白"              → ("", "旁白")
        centered "旁白"     → ("", "旁白")
    认不出来返回 None（交给调用方当「不是台词」处理）。
    """
    s = (line or "").strip()
    if not s:
        return None
    m = _RE_RPY_SAY.match(s)
    if m:
        who = m.group("who")
        if who.lower() in _RPY_NARRATION:
            return "", strip_quotes(m.group("text"))
        return who, strip_quotes(m.group("text"))
    m = _RE_RPY_BARE.match(s)
    if m:
        return "", strip_quotes(m.group("text"))
    return None


# --------------------------------------------------------------------------- #
# 名字合法化
# --------------------------------------------------------------------------- #
# STMG 标签名规则（stmg/parser.py 的 LABEL_RE）：字母/下划线/汉字开头，
# 后面跟字母/数字/下划线/汉字。
_RESERVED_LABELS = {"choose", "if", "else", "elif", "endif", "endchoose",
                    "question", "set"}


def safe_label(name, fallback="标签"):
    """把标签名收拾成 STMG 认的合法标签名。

    干什么：
        别人的引擎允许标签名里有空格、点号、日文假名，STMG 不允许。
        这里把非法字符换成 _，开头不是字母/下划线/汉字就补一个前缀，
        撞上保留字（choose / if / set……）就加后缀。

    返回：(合法标签名, 是否被改过)
    """
    raw = (name or "").strip()
    s = re.sub(r"[^0-9A-Za-z_一-鿿]", "_", raw)
    s = s.strip("_") or fallback
    if not re.match(r"^[A-Za-z_一-鿿]", s):
        s = "L" + s
    if s.lower() in _RESERVED_LABELS:
        s += "_"
    return s, s != raw


def safe_var(name, fallback="变量"):
    r"""把变量名收拾成 STMG 认的合法变量名（SET 后面那个）。

    STMG 的 SET 变量名规则是 ``[\w.]+``（字母数字下划线汉字）。
    """
    raw = (name or "").strip()
    s = re.sub(r"[^0-9A-Za-z_一-鿿]", "_", raw)
    s = s.strip("_") or fallback
    if not re.match(r"^[A-Za-z_一-鿿]", s):
        s = "v" + s
    if s.lower() in _RESERVED_LABELS:
        s += "_"
    return s, s != raw


# --------------------------------------------------------------------------- #
# 杂项
# --------------------------------------------------------------------------- #
def read_text(path):
    """读一个文本文件（UTF-8 / 带 BOM 都能读；坏字节替换掉，不崩）。"""
    with io.open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        return f.read()


def read_json(path):
    """读一个 JSON 文件。读不了返回 None（不抛异常）。"""
    import json
    try:
        with io.open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def indent_of(raw):
    """算一行源码的缩进宽度（只数前导空格和 tab）。"""
    return len(raw) - len(raw.lstrip(" \t"))


def strip_hash_comment(line):
    """去掉行尾的 # 注释，但不动字符串里的 #。"""
    out, in_str, i = [], None, 0
    while i < len(line):
        c = line[i]
        if in_str:
            if c == "\\" and i + 1 < len(line):
                out.append(c)
                out.append(line[i + 1])
                i += 2
                continue
            if c == in_str:
                in_str = None
            out.append(c)
        else:
            if c in "\"'":
                in_str = c
                out.append(c)
            elif c == "#":
                break
            else:
                out.append(c)
        i += 1
    return "".join(out).rstrip()


def print_summary(report, out_path, extra=""):
    """打印一行中文摘要（三个导入器共用）。"""
    print("-" * 56)
    print("剧本　　：%s" % out_path)
    if report.todo_count:
        print("要手工处理 %d 处，清单见转换报告" % report.todo_count)
    else:
        print("全部转换成功，没有遗留。")
    if extra:
        print(extra)
