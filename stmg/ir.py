# -*- coding: utf-8 -*-
"""STMG IR 中间层 —— 把原生事件流规范化成「类型化节点」，可导出、可校验。

这一层是**纯增量**的：不改运行时行为，不改 session / gui 的任何语义，
只是在原生事件（`{"t": "say", "who": ..., "text": ...}`）外面套一层
有类型、有归属模块、有元数据的壳。

它解决三个问题：
    1. **统一类型化**：把散落在 runtime / session / gui 里的字符串事件名
       收拢成一张 op 表（`ALL_OPS`），以后加新事件只要登记一张表。
    2. **可导出**：一整段事件流能存成 JSON（`IRDoc.to_json()`），
       也能生成 JSON Schema（`to_schema_json()`）给编辑器 / 网页端校验。
    3. **向后兼容**：`IRNode.args` 是原生事件「除 t 外全部字段」的浅拷贝，
       一个字段都不丢、不改；`to_native()` 能原样还原成运行时认得的字典。
       所以 IR 永远是原生事件的**无损视图**，不是替代品。

核心概念：
    IRNode   一条事件节点（op / args / blocking / module / line / meta）
    IRDoc    一段剧本的 IR 序列（若干 IRNode 组成的容器）

模块归属（契约 2.2 节）：
    adv    剧情演出：台词 / 选项 / 提问 / 标签 / 镜头 / 转场 / AVG / 提示 / 成就
    stage  舞台：背景 / 叠图 / 立绘
    audio  音频：BGM / 音效 / 语音
    script 脚本：python 代码块
    net    网络：联网结果
    os     系统：受控文件操作结果
    core   内核：等待 / 致命错误 / 结束

「blocking」= 要不要等玩家操作才能继续。
判定直接来自 `session.SIDE_EFFECTS`（副作用型事件不挡推进），
**不在这里复制一份常量**——契约 2.4 节明确要求，改 session 时自动跟着变。

用法：

    from stmg import ir

    doc = ir.to_irdoc(session_or_runtime)     # 一整段原生事件 → IRDoc
    print(doc.to_json())                      # 纯 JSON，中文不转义
    ir.dump_schema()                          # 生成 stmg/ir_schema.json

命令行：

    python -m stmg.ir --dump-schema           # 把 JSON Schema 写到 stmg/ir_schema.json
"""

import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

# 直接 import session 拿 SIDE_EFFECTS，不复制常量（契约 2.4 节硬性要求）。
# 用模块形式 import 是为了在测试里能断言 ir.session.SIDE_EFFECTS is
# session.SIDE_EFFECTS —— 一旦有人在 ir.py 里抄了一份常量，这条断言就红。
from . import session

__all__ = [
    "IRNode", "IRDoc", "ALL_OPS", "OP_MODULES", "OP_DESCRIPTIONS",
    "DEFAULT_MODULE", "to_schema_json", "dump_schema", "from_events",
    "from_runtime", "from_session", "to_irdoc", "module_of", "is_blocking",
]


# --------------------------------------------------------------------------- #
# op 表
# --------------------------------------------------------------------------- #

# op → 归属模块（契约 2.2 节的映射表，一字不改）。
# 顺序按「剧情 → 舞台 → 音频 → 脚本 → 网络 → 系统 → 内核」排，
# 生成 schema 时 oneOf 的顺序就跟着它走，导出结果稳定可 diff。
OP_MODULES = {
    # ---- 剧情演出 ----
    "say": "adv",
    "choose": "adv",
    "question": "adv",
    "label": "adv",
    "camera": "adv",
    "transition": "adv",
    "avg": "adv",
    "toast": "adv",
    "achieve": "adv",
    "hide": "adv",
    "stop": "adv",
    # ---- 舞台 ----
    "bg": "stage",
    "picture": "stage",
    "sprite": "stage",
    # ---- 音频 ----
    "bgm": "audio",
    "se": "audio",
    "voice": "audio",
    # ---- 脚本 ----
    "python": "script",
    # ---- 网络 ----
    "api_result": "net",
    # ---- 系统 ----
    "os_result": "os",
    # ---- 内核 ----
    "wait": "core",
    "fatal": "core",
    "end": "core",
}

# 全部 op（23 种）。未知 op 也允许进 IR，只是归属落到 DEFAULT_MODULE。
ALL_OPS = tuple(OP_MODULES.keys())

# 未知 op 的归属模块：保守地归到 core（核心流程），不认识的一律不猜。
DEFAULT_MODULE = "core"

# 每个 op 在 schema 里的一句话说明，给编辑器 / 网页端当提示文字用。
OP_DESCRIPTIONS = {
    "say": "一句台词或旁白",
    "choose": "等玩家选择",
    "question": "等玩家打字",
    "label": "剧本标签（跳转锚点）",
    "camera": "镜头演出（震屏 / 推拉 / 平移）",
    "transition": "转场遮罩",
    "avg": "AVG 绘图层",
    "toast": "右上角提示",
    "achieve": "成就解锁",
    "hide": "隐藏图层",
    "stop": "停音频",
    "bg": "换背景",
    "picture": "背景上的叠图",
    "sprite": "立绘",
    "bgm": "背景音乐",
    "se": "音效",
    "voice": "语音",
    "python": "载入 python 扩展库",
    "api_result": "联网结果",
    "os_result": "受控文件操作结果",
    "wait": "停一会儿再往下",
    "fatal": "跑不动了（致命错误）",
    "end": "剧本结束",
}

# --------------------------------------------------------------------------- #
# 每个 op 的字段形状（给 JSON Schema 用）
# --------------------------------------------------------------------------- #

# op → {字段名: JSON Schema 片段}。字段没登记 = 运行时本来就不产出它。
_OP_FIELDS = {
    "say": {
        "who": {"type": ["string", "null"], "description": "说话人，空表示旁白"},
        "text": {"type": "string", "description": "台词正文"},
        "line": {"type": "integer", "description": "剧本行号"},
        "color": {"type": "string", "description": "说话人名字颜色"},
    },
    "choose": {
        "options": {"type": "array", "items": {"type": "string"},
                    "description": "选项文本列表"},
        "line": {"type": "integer", "description": "剧本行号"},
    },
    "question": {
        "prompt": {"type": "string", "description": "输入提示语"},
        "line": {"type": "integer", "description": "剧本行号"},
        "qtype": {"type": "string", "description": "输入类型：text / int / num"},
        "qmin": {"type": "number", "description": "数值下限"},
        "qmax": {"type": "number", "description": "数值上限"},
        "qmaxlen": {"type": "integer", "description": "文本最长字符数"},
    },
    "label": {
        "name": {"type": "string", "description": "标签名"},
        "line": {"type": "integer", "description": "剧本行号"},
    },
    "camera": {
        "mode": {"type": "string", "description": "镜头模式：shake / zoom / pan"},
        "dur": {"type": "number", "description": "动画时长（秒）"},
        "amp": {"type": "number", "description": "震屏幅度（像素）"},
        "zoom": {"type": "number", "description": "缩放目标值"},
        "dx": {"type": "number", "description": "水平平移量（屏宽比例）"},
        "dy": {"type": "number", "description": "垂直平移量（屏高比例）"},
    },
    "transition": {
        "kind": {"type": "string", "description": "转场类型：fade / dissolve / flash"},
        "dur": {"type": "number", "description": "转场时长（秒）"},
    },
    "avg": {
        "action": {"type": "string", "description": "draw（画）/ clear（清屏）"},
        "shape": {"type": "string", "description": "形状名"},
        "x": {"type": "number", "description": "横坐标"},
        "y": {"type": "number", "description": "纵坐标"},
        "color": {"type": "string", "description": "颜色"},
        "size": {"type": "number", "description": "尺寸"},
        "width": {"type": "integer", "description": "线宽"},
        "ops": {"type": "array", "items": {"type": "object"},
                "description": "用户自定义形状的绘图指令"},
    },
    "toast": {
        "text": {"type": "string", "description": "提示文字"},
    },
    "achieve": {
        "name": {"type": "string", "description": "成就名称"},
        "is_new": {"type": "boolean", "description": "是不是这次刚解锁"},
    },
    "hide": {
        "what": {"type": "string", "description": "要藏的东西：sprite / picture / tag"},
    },
    "stop": {
        "what": {"type": "string", "description": "要停的音频：bgm / se / voice / all"},
    },
    "bg": {
        "path": {"type": "string", "description": "背景图片路径"},
        "clear": {"type": "boolean", "description": "换背景时顺带清场"},
        "dur": {"type": "number", "description": "补间时长（秒）"},
    },
    "picture": {
        "path": {"type": "string", "description": "叠图路径"},
        "dur": {"type": "number", "description": "补间时长（秒）"},
    },
    "sprite": {
        "path": {"type": "string", "description": "立绘图片路径"},
        "pos": {"type": "string", "description": "站位：left / center / right"},
        "tag": {"type": "string", "description": "立绘标识（用来区分同屏多张）"},
        "scale": {"type": "number", "description": "缩放"},
        "alpha": {"type": "integer", "description": "透明度"},
        "y": {"type": "number", "description": "纵向偏移"},
        "rotate": {"type": "number", "description": "旋转角度"},
        "expr": {"type": "string", "description": "自定义表达式"},
        "dur": {"type": "number", "description": "补间时长（秒）"},
    },
    "bgm": {
        "path": {"type": "string", "description": "音乐文件路径"},
        "loop": {"type": "boolean", "description": "是否循环"},
    },
    "se": {
        "path": {"type": "string", "description": "音效文件路径"},
    },
    "voice": {
        "path": {"type": "string", "description": "语音文件路径"},
        "auto": {"type": "boolean", "description": "是不是自动挂载的配音"},
        "tag": {"type": "string", "description": "配音对应的角色名"},
    },
    "python": {
        "name": {"type": "string", "description": "扩展库名"},
    },
    "api_result": {
        "ok": {"type": "boolean", "description": "请求是否成功"},
        "result": {"description": "返回内容（任意 JSON 值）"},
        "n": {"type": "integer", "description": "第几次调用"},
    },
    "os_result": {
        "ok": {"type": "boolean", "description": "操作是否成功"},
        # 注意：os_result 的原生事件里本来就有一个 op 字段（操作名 read/create/
        # remove/revision），和 IR 层的 op 别名（= "os_result"）撞名了。
        # 这里保留原生的那个语义，schema 生成时会把两者合并成 anyOf，
        # 详见 to_schema_json() 里的 _merge_op_alias()。
        "op": {"type": "string",
               "description": "操作名：read / create / remove / revision"},
        "path": {"type": "string", "description": "文件路径"},
        "content": {"type": "string", "description": "读到的内容"},
        "n": {"type": "integer", "description": "第几次调用"},
    },
    "wait": {
        "dur": {"type": "number", "description": "等待时长（秒）"},
    },
    "fatal": {
        "message": {"type": "string", "description": "错误说明"},
        "trace": {"type": "string", "description": "调用栈（开发模式才有）"},
    },
    "end": {},
}

# op → 必填字段（运行时保证一定会带上）。
# 「t」不在这里单列——schema 生成时会自动补在最前面。
_OP_REQUIRED = {
    "say": ["who", "text", "line"],
    "choose": ["options", "line"],
    "question": ["prompt", "line", "qtype"],
    "label": ["name", "line"],
    "camera": ["mode", "dur"],
    "transition": ["kind", "dur"],
    "avg": ["action"],
    "toast": ["text"],
    "achieve": ["name", "is_new"],
    "hide": ["what"],
    "stop": ["what"],
    "bg": ["path", "clear"],
    "picture": ["path"],
    "sprite": ["path", "pos", "tag"],
    "bgm": ["path", "loop"],
    "se": ["path"],
    "voice": ["path"],
    "python": ["name"],
    "api_result": ["ok", "result", "n"],
    "os_result": ["ok", "op", "path", "content", "n"],
    "wait": ["dur"],
    "fatal": ["message", "trace"],
    "end": [],
}


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def module_of(op):
    """查一个 op 归属哪个模块。

    干什么：查契约 2.2 节的模块归属表；表里没有的 op 一律归 core
        （不认识的不猜，保守处理，保证 IR 层永远不因为新事件类型而崩）。
    参数：op  事件类型字符串。
    返回：模块名（adv / stage / audio / script / net / os / core）。
    删了会怎么样：IR 节点就没有归属模块，编辑器 / 时间轴没法按模块分轨。
    被谁调用：`IRNode.__post_init__` / `IRNode.from_native`。
    """
    return OP_MODULES.get(op, DEFAULT_MODULE)


def is_blocking(op):
    """这个 op 要不要等玩家操作才能继续。

    干什么：直接查 `session.SIDE_EFFECTS`——在副作用表里 = 不挡推进
        （blocking 为 False），不在表里 = 要停下等玩家（blocking 为 True）。
        这里**不复制常量**，契约 2.4 节明确要求：session 那边加了新事件，
        这边自动跟着变，不会两边跑偏。
    参数：op  事件类型字符串。
    返回：True（阻塞）/ False（不阻塞）。
    删了会怎么样：IR 层对「挡不挡推进」的判断会和运行时实际行为对不上，
        编辑器画出来的流程图会和服务端真实推进脱节。
    被谁调用：`IRNode.__post_init__` / `IRNode.from_native`。
    """
    return op not in session.SIDE_EFFECTS


def _as_int(value, default=0):
    """尽量把一个值转成 int；转不了就用默认值（不抛异常）。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- #
# IRNode
# --------------------------------------------------------------------------- #
@dataclass
class IRNode:
    """IR 的一条事件节点。

    干什么：把一条原生事件（`{"t": "say", ...}`）规范化成
        「有类型、有归属、有行号、有元数据」的结构化节点。
        **args 是原生事件除 "t" 以外全部字段的浅拷贝**，
        一个字段都不丢、不改（契约硬性要求：丢字段 = 破坏兼容）。
    字段：
        op       事件类型，就是原生事件的 t 值（如 "say"）
        args     原生事件里除 t 外的全部字段，原样保留
        blocking 是否需要玩家操作才能继续（= 不在 session.SIDE_EFFECTS 里）
        module   归属模块：adv / stage / audio / script / net / os / core
        line     源码行号，没有就 0
        meta     扩展元数据（前后节点 id、跳转目标等），随便放
    典型用法：`IRNode.from_native(ev)` / `node.to_native()`。
    """

    op: str
    args: Dict[str, Any] = field(default_factory=dict)
    # blocking 留 None 表示「没显式指定」——初始化时按 op 自动判定，
    # 这样直接 IRNode(op="say") 也能得到正确的阻塞属性。
    blocking: Optional[bool] = None
    module: str = ""
    line: int = 0
    meta: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        """补齐没填的字段：blocking / module / line。

        干什么：dataclass 只做赋值，这里把「能自动算的」算出来——
            blocking 没给就按 session.SIDE_EFFECTS 判；
            module 没给就查模块归属表；
            args / meta 不是字典就换成空字典（别让后面炸在 AttributeError 上）。
        """
        if self.blocking is None:
            self.blocking = is_blocking(self.op)
        else:
            self.blocking = bool(self.blocking)
        if not self.module:
            self.module = module_of(self.op)
        self.line = _as_int(self.line, 0)
        if not isinstance(self.args, dict):
            self.args = {}
        if not isinstance(self.meta, dict):
            self.meta = {}

    # ---------------- 构造 / 还原 ---------------- #
    @classmethod
    def from_native(cls, ev, line=0):
        """把一条原生事件转成 IRNode。

        干什么：把 `{"t": "say", "who": "小明", "text": "你好", "line": 3}`
            变成 IRNode(op="say", args={"who": "小明", "text": "你好", "line": 3})。
            **args 是原事件的浅拷贝**：字段一个不少、值一个不改
            （契约硬性要求，丢字段 = 破坏兼容 = 不通过）。
            未知事件类型照样能转（归属落到 core），不抛异常——
            将来 runtime 加了新事件，老版本 IR 层也不该崩。
        参数：
            ev    原生事件字典（必须带 "t"）。
            line  源码行号兜底值。事件自带 "line" 字段时以自带的为准
                  （运行时标的行号最准），没带才用这个参数。
        返回：IRNode。
        删了会怎么样：IR 层拿不到事件流，编辑器和数据层就没地基了。
        被谁调用：`IRDoc.add_native` / `from_events` / `to_irdoc`。
        """
        if not isinstance(ev, dict):
            raise TypeError("原生事件必须是字典，收到的是：%s"
                            % type(ev).__name__)
        if "t" not in ev:
            raise ValueError("原生事件缺 't' 字段（事件类型）：%r" % (ev,))
        op = ev.get("t")
        if not isinstance(op, str):
            op = str(op)
        # 浅拷贝：除 t 外的全部字段原样搬过去，嵌套对象按引用共享（浅拷贝语义）。
        args = dict(ev)
        args.pop("t", None)
        # 行号：事件自带的优先，自带的没有就用调用方给的。
        ev_line = ev.get("line")
        real_line = ev_line if isinstance(ev_line, int) and not isinstance(ev_line, bool) \
            else _as_int(line, 0)
        return cls(op=op, args=args, blocking=is_blocking(op),
                   module=module_of(op), line=real_line, meta={})

    def to_native(self):
        """还原成运行时认得的原生事件。

        干什么：返回 `{"t": op, **args}`。用新字典，不改 self.args
            （谁拿到返回值都能随便改，不会污染 IR 节点）。
        返回：原生事件字典。
        删了会怎么样：IR 就没法回灌给运行时，回归测试也做不了。
        被谁调用：`IRDoc.to_native` / 单测。
        """
        out = {"t": self.op}
        out.update(self.args)
        return out

    # ---------------- 序列化 ---------------- #
    def to_dict(self):
        """转成纯 JSON 友好的字典（IR 自己的形状，不是原生事件形状）。"""
        return {
            "op": self.op,
            "args": dict(self.args),
            "blocking": bool(self.blocking),
            "module": self.module,
            "line": int(self.line),
            "meta": dict(self.meta),
        }

    @classmethod
    def from_dict(cls, data):
        """从 IR 形状的字典还原节点（不认识的多余键塞进 meta["extra"]，不丢）。"""
        if not isinstance(data, dict):
            raise TypeError("IR 节点必须是字典，收到的是：%s"
                            % type(data).__name__)
        known = {"op", "args", "blocking", "module", "line", "meta"}
        extra = {k: v for k, v in data.items() if k not in known}
        op = data.get("op") or data.get("t") or ""
        meta = data.get("meta")
        meta = dict(meta) if isinstance(meta, dict) else {}
        if extra:
            meta.setdefault("extra", {}).update(extra)
        blocking = data.get("blocking")
        return cls(
            op=str(op),
            args=dict(data.get("args") or {}),
            blocking=None if blocking is None else bool(blocking),
            module=str(data.get("module") or "") or module_of(str(op)),
            line=_as_int(data.get("line"), 0),
            meta=meta,
        )

    def __repr__(self):                       # pragma: no cover - 调试用
        return ("IRNode(op=%r, blocking=%r, module=%r, line=%d, args=%r)"
                % (self.op, self.blocking, self.module, self.line, self.args))


# --------------------------------------------------------------------------- #
# IRDoc
# --------------------------------------------------------------------------- #
class IRDoc(object):
    """一段剧本的 IR 序列（若干 IRNode 组成的容器）。

    干什么：把「一整段事件流」装起来，提供整体导出 / 导入：
        to_json()      导成 JSON 字符串（中文不转义）
        from_json()    从 JSON 字符串或字典读回来
        to_native()    还原成原生事件列表，能直接喂回运行时
    字段：
        nodes  IRNode 列表
        title  剧本标题（可选，纯粹是给人看的）
        meta   文档级元数据
    典型用法：`doc = ir.to_irdoc(runtime)` → `doc.to_json()`。
    """

    FORMAT = 1               # IR 文档格式版本，老版本读不到就当 1
    KIND = "stmg.ir"         # 文档种类标记

    def __init__(self, nodes=None, title="", meta=None):
        """建一个 IR 文档。

        参数：
            nodes  IRNode 列表 / IR 形状的字典列表 / None（空文档）
            title  剧本标题
            meta   文档级元数据
        """
        self.nodes = []
        self.title = title or ""
        self.meta = dict(meta or {})
        for n in (nodes or []):
            self.append(n)

    # ---------------- 容器 ---------------- #
    def append(self, node):
        """追加一个节点（IRNode 或 IR 形状的字典都行），返回该节点。"""
        if isinstance(node, IRNode):
            self.nodes.append(node)
            return node
        node = IRNode.from_dict(node)
        self.nodes.append(node)
        return node

    def add_native(self, ev, line=0):
        """追加一条原生事件（转成 IRNode），返回该节点。"""
        return self.append(IRNode.from_native(ev, line=line))

    def extend_native(self, events, line=0):
        """追加一整段原生事件。"""
        for ev in (events or []):
            self.add_native(ev, line=line)

    def to_native(self):
        """还原成原生事件列表（顺序不变）。"""
        return [n.to_native() for n in self.nodes]

    def ops(self):
        """列出本文档出现过的 op（按出现顺序，去重）。"""
        seen = []
        for n in self.nodes:
            if n.op not in seen:
                seen.append(n.op)
        return seen

    def modules(self):
        """列出本文档出现过的模块（按出现顺序，去重）。"""
        seen = []
        for n in self.nodes:
            if n.module not in seen:
                seen.append(n.module)
        return seen

    def __len__(self):
        return len(self.nodes)

    def __iter__(self):
        return iter(self.nodes)

    def __getitem__(self, index):
        return self.nodes[index]

    def __repr__(self):                       # pragma: no cover - 调试用
        return "IRDoc(%d 个节点, ops=%r)" % (len(self.nodes), self.ops())

    # ---------------- 序列化 ---------------- #
    def to_dict(self):
        """转成纯 JSON 友好的字典。"""
        return {
            "format": self.FORMAT,
            "kind": self.KIND,
            "title": self.title,
            "meta": dict(self.meta),
            "nodes": [n.to_dict() for n in self.nodes],
        }

    def to_json(self, indent=2):
        """导成 JSON 字符串。

        干什么：`ensure_ascii=False`，中文原样写进文件（老存档 / 老导出都是
            这个规矩，契约第 6 节铁律第 4 条）。
        参数：indent  缩进（默认 2，好看；传 None 出紧凑格式）。
        返回：JSON 字符串。
        """
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    @classmethod
    def from_json(cls, data):
        """从 JSON 字符串（或已经解析好的字典）读回 IR 文档。

        干什么：兼容两种输入——`from_json('{"nodes": [...]}')` 和
            `from_json({"nodes": [...]})`，调用方不用自己先 json.loads。
            不认识的顶层键不报错，塞进 meta["extra"] 保留住
            （向前兼容：以后 IR 加了新字段，老代码读回来也不丢）。
        参数：data  JSON 字符串 / 字典。
        返回：IRDoc。
        """
        if isinstance(data, (bytes, bytearray)):
            data = data.decode("utf-8")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError as e:
                raise ValueError("IR 文档不是合法的 JSON：%s" % e)
        if not isinstance(data, dict):
            raise TypeError("IR 文档必须是字典或 JSON 字符串，收到的是：%s"
                            % type(data).__name__)
        known = {"format", "kind", "title", "meta", "nodes"}
        extra = {k: v for k, v in data.items() if k not in known}
        meta = data.get("meta")
        meta = dict(meta) if isinstance(meta, dict) else {}
        if extra:
            meta.setdefault("extra", {}).update(extra)
        doc = cls(title=data.get("title") or "", meta=meta)
        for n in (data.get("nodes") or []):
            doc.append(IRNode.from_dict(n))
        return doc

    def to_schema_json(self):
        """返回 IR 的 JSON Schema（跟模块级 `to_schema_json()` 同一份）。"""
        return to_schema_json()


# --------------------------------------------------------------------------- #
# JSON Schema
# --------------------------------------------------------------------------- #
def _merge_op_alias(op, native_field):
    """把「IR 层的 op 别名」和「原生事件里同名的 op 字段」合并成一个属性。

    干什么：绝大多数 op 的原生事件里没有 op 字段，别名直接写成
        `{"const": "<op>"}` 就行。但 os_result 是例外——它的原生事件里
        本来就有个 op 字段（操作名 read / create / remove / revision），
        和别名撞名。硬写 const 会让原生 os_result 事件校验不过，
        所以这里用 anyOf 把两种含义都收下：
            - IR 层的别名（值 = "os_result"）
            - 原生的操作名（read / create / remove / revision）
        两种都能过校验，两种都不丢信息。
    参数：
        op           当前 op 名
        native_field 该 op 的原生 op 字段描述（没有就传 None）
    返回：合并后的属性描述字典。
    """
    alias = {"type": "string", "const": op,
             "description": "op 别名（IR 层用，与 t 同值）"}
    if not native_field:
        return alias
    ops = ("read", "create", "remove", "revision")
    return {
        "description": "op 别名（IR 层用，值 = %s）；"
                       "原生事件里这个字段是操作名（%s）" % (op, " / ".join(ops)),
        "anyOf": [
            {"const": op},
            {"type": "string", "enum": list(ops)},
        ],
    }


def to_schema_json():
    """生成 IR 的 JSON Schema。

    干什么：返回一份描述「原生事件流」的 JSON Schema：
        * 顶层有 `$schema` / `title` / `oneOf`；
        * `oneOf` 按 op 展开，23 种 op 一条一项；
        * 每项的 `properties` 里事件类型字段名保持叫 `t`（兼容原生事件），
          另加一个 `op` 别名字段（IR 层自己用）；
        * `required` 列出必填字段；
        * `additionalProperties: true`——老事件可能有额外字段，别卡死。
    返回：schema 字典（纯 JSON 友好）。
    删了会怎么样：单元 B / C 拿不到可校验的事件结构定义。
    被谁调用：`dump_schema()` / `IRDoc.to_schema_json()` / 单测。
    """
    one_of = []
    for op in ALL_OPS:
        fields = _OP_FIELDS.get(op, {})
        props = {
            "t": {"type": "string", "const": op,
                  "description": "原生事件类型（兼容运行时，字段名保持叫 t）"},
            # op 别名：os_result 的原生 op 字段会跟它撞名，交给 _merge_op_alias 处理
            "op": _merge_op_alias(op, fields.get("op")),
        }
        for k, v in fields.items():
            if k == "op":
                continue          # 已经合并进别名属性了
            props[k] = v
        one_of.append({
            "type": "object",
            "title": "%s 事件" % op,
            "description": OP_DESCRIPTIONS.get(op, "STMG 事件：%s" % op),
            "properties": props,
            "required": ["t"] + list(_OP_REQUIRED.get(op, [])),
            # 老事件可能带额外字段（第三方扩展 / 未来版本），不卡死
            "additionalProperties": True,
        })

    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://stmg.local/schema/ir.schema.json",
        "title": "STMG IR 事件流",
        "description": "STMG 中间层（IR）的结构定义：一份原生事件流由若干事件组成，"
                       "事件类型（op / t）共 %d 种。字段 t 保持原生命名，"
                       "op 是同值的别名。additionalProperties 恒为 true，"
                       "保证老事件 / 第三方扩展事件不被卡死。" % len(ALL_OPS),
        "type": "object",
        "oneOf": one_of,
        "$defs": {
            "ir_node": {
                "type": "object",
                "title": "IR 节点",
                "description": "IR 层的单个节点（op / args / blocking / module / line / meta）",
                "properties": {
                    "op": {"type": "string", "description": "事件类型"},
                    "args": {"type": "object",
                             "description": "原生事件除 t 外的全部字段"},
                    "blocking": {"type": "boolean", "description": "要不要等玩家操作"},
                    "module": {"type": "string",
                               "enum": sorted(set(OP_MODULES.values()) | {DEFAULT_MODULE}),
                               "description": "归属模块"},
                    "line": {"type": "integer", "description": "剧本行号"},
                    "meta": {"type": "object", "description": "扩展元数据"},
                },
                "required": ["op", "args", "blocking", "module", "line", "meta"],
                "additionalProperties": True,
            },
            "ir_doc": {
                "type": "object",
                "title": "IR 文档",
                "description": "一段剧本的 IR 序列",
                "properties": {
                    "format": {"const": IRDoc.FORMAT, "description": "文档格式版本"},
                    "kind": {"const": IRDoc.KIND, "description": "文档种类"},
                    "title": {"type": "string", "description": "剧本标题"},
                    "meta": {"type": "object", "description": "文档级元数据"},
                    "nodes": {"type": "array", "items": {"$ref": "#/$defs/ir_node"},
                              "description": "IR 节点列表"},
                },
                "required": ["format", "kind", "nodes"],
                "additionalProperties": True,
            },
        },
    }


def dump_schema(path=None):
    """把 JSON Schema 写到文件（默认写到 stmg/ir_schema.json）。

    干什么：生成 schema 并落盘，中文不转义。
    参数：path  目标路径；不给就用模块同目录下的 ir_schema.json。
    返回：写出的文件绝对路径。
    删了会怎么样：仓库里那份 schema 会和代码脱节，别人拿它校验会误判。
    被谁调用：`python -m stmg.ir --dump-schema`。
    """
    target = os.path.abspath(path or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "ir_schema.json"))
    schema = to_schema_json()
    with open(target, "w", encoding="utf-8") as f:
        json.dump(schema, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return target


# --------------------------------------------------------------------------- #
# 便利函数：整段原生事件 → IRDoc
# --------------------------------------------------------------------------- #
def from_events(events, title="", line=0):
    """一段原生事件（字典列表）→ IRDoc。

    参数：events  原生事件列表；title  文档标题；line  行号兜底值。
    返回：IRDoc。
    """
    doc = IRDoc(title=title)
    doc.extend_native(events, line=line)
    return doc


def from_runtime(rt, answers=None, max_steps=100000):
    """把 Runtime 跑出来的**整段**原生事件转成 IRDoc。

    干什么：驱动 `rt.run()` 这个生成器，把所有事件（包括被 session
        吃掉的副作用事件）统统收进 IRDoc。碰到 choose / question 会自动
        喂一个答案（优先用 answers 队列里的，剩下就选第一个选项 / 空串），
        所以不会卡住。
    参数：
        rt       Runtime 实例（也接受 Script，会自己建一个 Runtime）
        answers  喂给 choose / question 的答案队列
        max_steps  事件数上限，防死循环剧本把机器卡住
    返回：IRDoc。
    被谁调用：`to_irdoc()`。
    """
    if not hasattr(rt, "run"):                    # 传进来的是 Script
        from .runtime import Runtime
        rt = Runtime(rt, None, True)
    answers = list(answers or [])
    doc = IRDoc(title=getattr(getattr(rt, "script", None), "title", "") or "")
    gen = rt.run()
    pending = None
    steps = 0
    while steps < max_steps:
        try:
            ev = pending if pending is not None else next(gen)
        except StopIteration:
            break
        pending = None
        steps += 1
        doc.add_native(ev)
        t = ev.get("t")
        if t == "choose":
            opts = ev.get("options") or []
            ans = answers.pop(0) if answers else (opts[0] if opts else "")
        elif t == "question":
            ans = answers.pop(0) if answers else ""
        else:
            continue
        try:
            pending = gen.send(ans)
        except StopIteration:
            break
    return doc


def from_session(sess, answers=None, max_steps=100000):
    """把 Session 消费过的**整段**原生事件转成 IRDoc。

    干什么：Session 把副作用事件吃进 `session.effects`、把要等玩家的
        事件留在 `session.block`。这里按「effects 在前、block 在后」的
        真实顺序还原出原生事件流，再交给 IR。
        碰到 choose / question 会自动喂答案（优先用 answers 队列里的）。
    参数：
        sess      Session 实例
        answers   喂给 choose / question 的答案队列
        max_steps 推进步数上限，防死循环
    返回：IRDoc。
    被谁调用：`to_irdoc()`。
    """
    answers = list(answers or [])
    doc = IRDoc(title=getattr(getattr(sess, "script", None), "title", "") or "")
    blk = getattr(sess, "block", None)
    steps = 0
    while blk is not None and steps < max_steps:
        steps += 1
        for ev in (getattr(sess, "effects", None) or []):
            doc.add_native(ev)
        doc.add_native(blk)
        t = blk.get("t")
        if t in ("end", "fatal"):
            break
        if t == "choose":
            opts = blk.get("options") or []
            ans = answers.pop(0) if answers else (opts[0] if opts else "")
            blk = sess.answer(ans)
        elif t == "question":
            ans = answers.pop(0) if answers else ""
            blk = sess.answer(ans)
        else:
            blk = sess.next_block()
    return doc


def to_irdoc(source, answers=None):
    """**通用入口**：把各种「原生事件来源」统一转成 IRDoc。

    干什么：认下面这几种源，自动分派：
        * IRDoc             原样返回
        * dict              单条原生事件
        * Session           走 from_session()（拿得到 effects + block）
        * Runtime           走 from_runtime()（拿得到完整事件流）
        * Script            走 from_runtime()（内部自己建一个 Runtime）
        * list / tuple      一段原生事件
        * 任意可迭代对象      一段原生事件（生成器等）
    参数：
        source   上面的任意一种
        answers  喂给 choose / question 的答案队列（Session / Runtime / Script 用）
    返回：IRDoc。
    删了会怎么样：调用方得自己判断类型分别调 from_*，容易用错。
    被谁调用：单元 B / C 的代码、命令行工具。
    """
    if isinstance(source, IRDoc):
        return source
    if isinstance(source, dict):
        doc = IRDoc()
        doc.add_native(source)
        return doc
    if hasattr(source, "block") and hasattr(source, "effects"):
        return from_session(source, answers=answers)
    if hasattr(source, "run") and hasattr(source, "script"):
        return from_runtime(source, answers=answers)
    if hasattr(source, "body") and hasattr(source, "path"):
        return from_runtime(source, answers=answers)   # Script：内部建 Runtime
    if isinstance(source, (list, tuple)):
        return from_events(list(source))
    if hasattr(source, "__iter__"):
        return from_events(list(source))
    raise TypeError("不认识的事件来源类型：%s" % type(source).__name__)


# --------------------------------------------------------------------------- #
# 命令行入口
# --------------------------------------------------------------------------- #
def main(argv=None):
    """命令行入口：目前只提供 `--dump-schema`。

    用法：`python -m stmg.ir --dump-schema`
    返回：进程退出码（0 成功 / 2 用法错误）。
    """
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:                            # noqa: BLE001 - 老 Python 没这属性
        pass
    args = list(sys.argv[1:] if argv is None else argv)
    if "--dump-schema" in args:
        path = dump_schema()
        count = len(to_schema_json()["oneOf"])
        print("已写出 IR JSON Schema：%s" % path)
        print("覆盖事件类型 %d 种（%s）" % (count, "、".join(ALL_OPS)))
        return 0
    print(__doc__)
    print("用法：python -m stmg.ir --dump-schema")
    return 2


if __name__ == "__main__":
    sys.exit(main())
