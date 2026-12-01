# -*- coding: utf-8 -*-
"""IR 中间层回归测试：事件无损转换、往返一致、阻塞判定、JSON 往返、Schema 覆盖。

这些用例守住 IR 层的**兼容铁律**：
    * 原生事件转 IR 之后，字段一个都不能丢、不能改；
    * IR 转回原生事件之后，运行时认得；
    * blocking 的判定必须跟 `session.SIDE_EFFECTS` 一致（不能抄一份常量）；
    * JSON 存进去读出来一模一样；
    * Schema 里 23 种 op 一条都不能少。

IR 层是纯增量的：这些用例全绿 = 运行时行为没被改动过。
"""

import json
import os

from stmg import ir, parser, runtime, session

# --------------------------------------------------------------------------- #
# 23 种 op 的代表性原生事件
# --------------------------------------------------------------------------- #
# 字段按 runtime.py 里实际产出的样子写全（含可选项），
# 用来验证「args 是原事件的浅拷贝，一个字段都不能丢」。
SAMPLE_EVENTS = {
    "say": {"t": "say", "who": "小明", "text": "你好呀", "line": 12,
            "color": "#ff88bb"},
    "choose": {"t": "choose", "options": ["选项一", "选项二"], "line": 20},
    "question": {"t": "question", "prompt": "你叫什么？", "line": 25,
                 "qtype": "text"},
    "label": {"t": "label", "name": "Start", "line": 3},
    "camera": {"t": "camera", "dur": 0.4, "mode": "shake", "amp": 8.0},
    "transition": {"t": "transition", "kind": "fade", "dur": 0.4},
    "avg": {"t": "avg", "action": "draw", "shape": "box", "x": 10.0, "y": 20.0,
            "color": "#ffffff", "size": 30.0, "width": 2,
            "ops": [{"k": "rect"}]},
    "toast": {"t": "toast", "text": "提示一下"},
    "achieve": {"t": "achieve", "name": "初次相遇", "is_new": True},
    "hide": {"t": "hide", "what": "sprite"},
    "stop": {"t": "stop", "what": "bgm"},
    "bg": {"t": "bg", "path": "bg/room.png", "clear": True, "dur": 0.4},
    "picture": {"t": "picture", "path": "png/note.png", "dur": 0.2},
    "sprite": {"t": "sprite", "path": "png/hero.png", "pos": "left",
               "tag": "hero", "scale": 1.2, "alpha": 255, "y": 0.0,
               "rotate": 0.0, "expr": "", "dur": 0.3},
    "bgm": {"t": "bgm", "path": "music/bgm.ogg", "loop": True},
    "se": {"t": "se", "path": "music/ding.ogg"},
    "voice": {"t": "voice", "path": "voice/hero/0001.wav", "auto": True,
              "tag": "hero"},
    "python": {"t": "python", "name": "math"},
    "api_result": {"t": "api_result", "ok": True, "result": {"a": 1}, "n": 3},
    "os_result": {"t": "os_result", "ok": True, "op": "read",
                  "path": "a.txt", "content": "内容", "n": 1},
    "wait": {"t": "wait", "dur": 1.5},
    "fatal": {"t": "fatal", "message": "算式算不出来", "trace": "Traceback..."},
    "end": {"t": "end"},
}

# 契约 2.2 节的模块归属表（测试里再抄一份，是故意的：
# 契约表改了，测试必须跟着红，不能是代码里改了自己也改自己的测试）。
CONTRACT_MODULES = {
    "say": "adv", "choose": "adv", "question": "adv", "label": "adv",
    "camera": "adv", "transition": "adv", "avg": "adv", "toast": "adv",
    "achieve": "adv", "hide": "adv", "stop": "adv",
    "bg": "stage", "picture": "stage", "sprite": "stage",
    "bgm": "audio", "se": "audio", "voice": "audio",
    "python": "script",
    "api_result": "net",
    "os_result": "os",
    "wait": "core", "fatal": "core", "end": "core",
}

HEAD = """<
Size=1280x720
title="IR 测试"
>
<
Start:
"""


def build(project, body):
    """写剧本 + 解析，返回 Script。"""
    _, write = project
    sc = parser.parse_file(write(HEAD + body + "\n>\n"))
    assert sc.error_count() == 0, [str(i) for i in sc.issues]
    return sc


# --------------------------------------------------------------------------- #
# 1. 23 种原生事件全部能转，args 无损
# --------------------------------------------------------------------------- #
def test_op_table_covers_23_events():
    """op 表必须是 23 种，且和契约的事件全集对得上。"""
    assert len(ir.ALL_OPS) == 23, len(ir.ALL_OPS)
    assert len(set(ir.ALL_OPS)) == 23, "op 表里有重复项"
    expected = {
        "achieve", "api_result", "avg", "bg", "bgm", "camera", "choose",
        "end", "fatal", "hide", "os_result", "picture", "python", "question",
        "say", "se", "sprite", "stop", "toast", "transition", "voice", "wait",
        "label",
    }
    assert set(ir.ALL_OPS) == expected


def test_from_native_keeps_all_fields():
    """逐字段比对：args 必须是原事件除 t 外的全部字段，一个不丢不改。"""
    for op, ev in SAMPLE_EVENTS.items():
        node = ir.IRNode.from_native(ev)
        assert node.op == op, op
        assert node.args == {k: v for k, v in ev.items() if k != "t"}, op
        # 一个字段都不能少
        assert set(node.args) == set(ev) - {"t"}, op
        # 值也不能被改（浅拷贝，值相等）
        for k, v in ev.items():
            if k != "t":
                assert node.args[k] == v, (op, k)


def test_from_native_does_not_mutate_source():
    """from_native 不能改到原事件字典（不然会污染运行时的事件流）。"""
    ev = {"t": "say", "who": "甲", "text": "乙", "line": 1}
    snapshot = dict(ev)
    node = ir.IRNode.from_native(ev)
    node.args["text"] = "改过了"
    assert ev == snapshot, "原事件被改了"


def test_unknown_event_type_does_not_raise():
    """不认识的事件类型也要能转（归属落到 core），不能抛异常。"""
    node = ir.IRNode.from_native({"t": "未来事件", "payload": 42})
    assert node.op == "未来事件"
    assert node.args == {"payload": 42}
    assert node.module == ir.DEFAULT_MODULE
    assert node.to_native() == {"t": "未来事件", "payload": 42}


def test_module_mapping_matches_contract():
    """模块归属表必须跟契约 2.2 节一模一样。"""
    assert ir.OP_MODULES == CONTRACT_MODULES
    for op, mod in CONTRACT_MODULES.items():
        assert ir.IRNode.from_native({"t": op}).module == mod, op


def test_line_taken_from_event():
    """事件自带 line 时以自带的为准；没带才用调用方给的兜底值。"""
    n1 = ir.IRNode.from_native({"t": "say", "text": "x", "line": 42})
    assert n1.line == 42
    n2 = ir.IRNode.from_native({"t": "bg", "path": "a.png"}, line=7)
    assert n2.line == 7


# --------------------------------------------------------------------------- #
# 2. to_native() 往返一致
# --------------------------------------------------------------------------- #
def test_to_native_round_trip():
    """IR → 原生事件 → IR，来回一模一样。"""
    for op, ev in SAMPLE_EVENTS.items():
        node = ir.IRNode.from_native(ev)
        back = node.to_native()
        assert back == ev, op
        assert back["t"] == op
        node2 = ir.IRNode.from_native(back)
        assert node2.to_native() == back, op
        assert node2.args == node.args, op


def test_to_native_returns_new_dict():
    """to_native 返回的是新字典，调用方随便改都不会污染 IR 节点。"""
    node = ir.IRNode.from_native({"t": "say", "text": "原话"})
    out = node.to_native()
    out["text"] = "改过的"
    assert node.args["text"] == "原话"


# --------------------------------------------------------------------------- #
# 3. blocking 判定跟 session.SIDE_EFFECTS 一致
# --------------------------------------------------------------------------- #
def test_blocking_matches_side_effects():
    """blocking 必须跟 session.SIDE_EFFECTS 一致（这里直接 import 常量比对）。"""
    for op in ir.ALL_OPS:
        node = ir.IRNode.from_native({"t": op})
        expect = op not in session.SIDE_EFFECTS
        assert node.blocking == expect, op
    # 显式点名几个关键的，别让上面那句循环糊弄过去
    assert ir.IRNode.from_native({"t": "say"}).blocking is True
    assert ir.IRNode.from_native({"t": "choose"}).blocking is True
    assert ir.IRNode.from_native({"t": "wait"}).blocking is True
    assert ir.IRNode.from_native({"t": "bg"}).blocking is False
    assert ir.IRNode.from_native({"t": "camera"}).blocking is False


def test_blocking_uses_live_session_constant():
    """IR 层不能自己抄一份 SIDE_EFFECTS —— 必须是 session 那一份。"""
    assert ir.session.SIDE_EFFECTS is session.SIDE_EFFECTS
    # 临时加一个副作用类型，IR 立刻跟着变（说明不是抄的）
    old = session.SIDE_EFFECTS
    try:
        session.SIDE_EFFECTS = tuple(old) + ("临时副作用",)
        assert ir.IRNode.from_native({"t": "临时副作用"}).blocking is False
    finally:
        session.SIDE_EFFECTS = old


# --------------------------------------------------------------------------- #
# 4. JSON 往返
# --------------------------------------------------------------------------- #
def test_json_round_trip():
    """IRDoc → JSON → IRDoc，来回一模一样。"""
    doc = ir.IRDoc(title="测试剧本")
    for op, ev in SAMPLE_EVENTS.items():
        doc.add_native(ev)
    text = doc.to_json()
    assert isinstance(text, str)
    back = ir.IRDoc.from_json(text)
    assert back.title == doc.title
    assert len(back) == len(doc)
    assert [n.to_dict() for n in back] == [n.to_dict() for n in doc]
    assert back.to_native() == doc.to_native()


def test_json_is_chinese_readable():
    """JSON 用 ensure_ascii=False：中文原样写出来，不转义。"""
    doc = ir.IRDoc()
    doc.add_native({"t": "say", "who": "小明", "text": "你好"})
    text = doc.to_json()
    assert "小明" in text
    assert "\\u" not in text


def test_json_from_dict_accepted():
    """from_json 除了字符串，也接受已经解析好的字典。"""
    doc = ir.IRDoc()
    doc.add_native({"t": "say", "text": "一句"})
    back = ir.IRDoc.from_json(json.loads(doc.to_json()))
    assert back.to_native() == doc.to_native()


def test_doc_unknown_keys_kept():
    """IR 文档里以后新增的顶层键，老代码读回来不报错也不丢。"""
    data = {"format": 1, "kind": "stmg.ir", "title": "t",
            "nodes": [{"op": "say", "args": {"text": "x"}, "blocking": True,
                       "module": "adv", "line": 1, "meta": {}}],
            "未来字段": {"a": 1}}
    back = ir.IRDoc.from_json(data)
    assert back.meta["extra"]["未来字段"] == {"a": 1}
    assert back.to_native() == [{"t": "say", "text": "x"}]


# --------------------------------------------------------------------------- #
# 5. Schema 里每个 op 都有条目
# --------------------------------------------------------------------------- #
def test_schema_has_entry_for_every_op():
    """oneOf 里 23 种 op 一条都不能少。"""
    schema = ir.to_schema_json()
    assert "$schema" in schema and "title" in schema and "oneOf" in schema
    got = {e["properties"]["t"]["const"] for e in schema["oneOf"]}
    assert got == set(ir.ALL_OPS)
    assert len(schema["oneOf"]) == 23


def test_schema_entry_shape():
    """每个 op 的条目：t 字段名保持叫 t，另有 op 别名，additionalProperties 为 true。"""
    for entry in ir.to_schema_json()["oneOf"]:
        props = entry["properties"]
        assert "t" in props and "op" in props
        op = props["t"]["const"]
        # os_result 的原生事件自带 op 字段（操作名），别名跟它合并成 anyOf 了；
        # 其它 op 的别名就是简单的 const。
        if op == "os_result":
            consts = [s.get("const") for s in props["op"]["anyOf"]]
            assert "os_result" in consts
        else:
            assert props["op"]["const"] == op
        assert entry["additionalProperties"] is True
        assert "t" in entry["required"]


def test_schema_file_matches_code():
    """仓库里的 stmg/ir_schema.json 必须和代码生成的完全一致。"""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "stmg", "ir_schema.json")
    assert os.path.isfile(path), "缺少 stmg/ir_schema.json"
    with open(path, "r", encoding="utf-8") as f:
        on_disk = json.load(f)
    assert on_disk == ir.to_schema_json(), "ir_schema.json 过期了，跑一下 " \
                                           "python -m stmg.ir --dump-schema"


# --------------------------------------------------------------------------- #
# 6. 端到端：真跑一份剧本，整段事件无损进 IR
# --------------------------------------------------------------------------- #
def test_runtime_stream_converts_losslessly(project):
    """真跑一遍 Runtime，整段原生事件转 IR 再转回来，事件流一模一样。"""
    sc = build(project, (
        'S.cg("bg/room.png")\n'
        'S.character("png/hero.png", pos="left")\n'
        'S.play("music/bgm.ogg")\n'
        '"第一句"\n'
        'S.camera(shake=4, dur=0.2)\n'
        "Choose:\n"
        '    "选项一"\n'
        '    "选项二"\n'
        'S.transition("fade", dur=0.3)\n'
        'S.wait(0.5)\n'
        '"第二句"\n'
    ))
    rt = runtime.Runtime(sc, None, True)
    native = []
    gen = rt.run()
    nxt = None
    while True:
        try:
            ev = nxt if nxt is not None else next(gen)
        except StopIteration:
            break
        nxt = None
        native.append(ev)
        if ev.get("t") in ("choose", "question"):
            try:
                nxt = gen.send("选项一")
            except StopIteration:
                break
    assert native, "剧本没跑出事件"

    doc = ir.to_irdoc(native)
    # 无损：IR 转回去的原生事件和原来的一模一样
    assert doc.to_native() == native
    # 事件类型都在 op 表里
    assert set(doc.ops()) <= set(ir.ALL_OPS), doc.ops()
    # 真的有内容
    assert "say" in doc.ops() and "choose" in doc.ops()
    assert "bg" in doc.ops() and "camera" in doc.ops()


def test_to_irdoc_from_session(project):
    """to_irdoc 能直接吃一个 Session（内部走 from_session）。"""
    sc = build(project, (
        'S.cg("bg/room.png")\n'
        '"一句"\n'
        "Choose:\n"
        '    "甲"\n'
        '    "乙"\n'
        '"两句"\n'
    ))
    sess = session.Session(sc, None, True)
    doc = ir.to_irdoc(sess)
    ops = doc.ops()
    assert "say" in ops and "choose" in ops
    assert "bg" in ops, "Session 吃掉的副作用事件（换背景）也要进 IR"
    # 还原出来的原生事件运行时认得
    for ev in doc.to_native():
        assert "t" in ev


def test_to_irdoc_from_runtime(project):
    """to_irdoc 能直接吃一个 Runtime（内部走 from_runtime）。"""
    sc = build(project, '"甲"\n"乙"\n')
    rt = runtime.Runtime(sc, None, True)
    doc = ir.to_irdoc(rt)
    assert "say" in doc.ops()
    assert doc.to_native()[-1]["t"] == "end"


def test_to_irdoc_from_script(project):
    """to_irdoc 能直接吃一个 Script（内部自己建 Runtime 跑一遍）。"""
    sc = build(project, '"甲"\n"乙"\n')
    doc = ir.to_irdoc(sc)
    assert "say" in doc.ops()
    assert doc.to_native()[-1]["t"] == "end"


def test_to_irdoc_from_event_list():
    """to_irdoc 能直接吃一段原生事件列表。"""
    evs = [{"t": "say", "text": "一句"}, {"t": "bg", "path": "a.png"}]
    doc = ir.to_irdoc(evs)
    assert doc.to_native() == evs


def test_to_irdoc_rejects_unknown_source():
    """不认识的来源要报中文错，别静默吞掉。"""
    try:
        ir.to_irdoc(12345)
    except TypeError as e:
        assert "不认识的事件来源类型" in str(e)
    else:
        raise AssertionError("应该抛 TypeError")
