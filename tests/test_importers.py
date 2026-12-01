# -*- coding: utf-8 -*-
"""反向导入器回归测试（单元 C）。

守住这几条契约铁律：
    * 三个最小样例（tests/fixtures/sample.rpy / sample.ks / sample_events.json）
      都能转成 STMG，且包含第 4 期契约 4.2 节要求的关键行；
    * 转不了的东西记进报告，不静默丢弃；
    * 三个 CLI 都能跑通（退出码 0 = 成功，有警告也是 0）；
    * DataStore 缺文件不报错（缺素材不崩是老规矩）；
    * DataStore.from_json 忽略未知键（老存档兼容铁律）。

pytest 风格：普通函数 + assert，用 conftest.py 提供的 project / tmp_path。
"""

import os
import subprocess
import sys

# 导入器在 tools/ 下，不在 stmg 包里——先把 tools/ 塞进 sys.path。
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

import ks2stm                                    # noqa: E402
import rmz2stm                                   # noqa: E402
import rpy2stm                                   # noqa: E402
from stmg.data import DataStore, TABLES          # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")


def fixture(name):
    """取一个 fixtures 文件的绝对路径。"""
    return os.path.join(FIX, name)


# --------------------------------------------------------------------------- #
# 1. 三个导入器：样例 -> 期望关键行
# --------------------------------------------------------------------------- #
def test_rpy2stm_sample():
    """Ren'Py 样例：角色/背景/转场/台词/菜单/跳转/变量都要转出来。"""
    ctx, body, _ending = rpy2stm.convert_file(fixture("sample.rpy"), "_unused.stm")
    text = "\n".join(body)
    assert 'S.character("艾琳")' in text             # define Character -> 角色注册
    assert 'S.cg("bg room")' in text                 # scene bg room
    assert 'S.transition("dissolve")' in text        # with dissolve
    assert 'S.transition("fade")' in text            # with fade
    assert '艾琳"你好，我是艾琳。"' in text           # 角色台词（who"text"，无冒号）
    assert '"这是一句旁白。"' in text                 # 旁白
    assert "SET hp = 10" in text                     # $ hp = 10
    assert "Choose:" in text                         # menu
    assert '    "继续"' in text and '    "离开"' in text
    assert 'If "继续":' in text                      # 选项分支
    assert 'S.jump("next")' in text                  # jump next
    assert 'S.jump("ending")' in text
    # 没给 --assets 时，素材路径进报告，不静默吞掉
    assert any("素材" in r[1] for r in ctx.report.todo)


def test_ks2stm_sample():
    """KRKR 样例：SET/忽略标记/跳转/背景/台词都要转出来。"""
    ctx, body, _ending = ks2stm.convert_file(fixture("sample.ks"))
    text = "\n".join(body)
    assert 'S.character("艾琳")' in text             # 【艾琳】台词 -> 角色注册
    assert 'S.cg("bg/room.png")' in text             # [bg storage=...]
    assert '艾琳"你好，我是艾琳。"' in text           # 【名字】台词
    assert "SET hp = 10" in text                     # [eval exp="f.hp = 10"]
    assert "SET hp = hp + (2)" in text               # [eval exp="f.hp += 2"]
    assert "SET flag = 1" in text                    # true -> 1
    assert 'S.jump("next")' in text                  # [jump target=*next]
    assert "next:" in text                           # *next 标签
    assert '"我们走吧。"' in text                     # 「」台词
    # [*] 和 [s] 按契约忽略；[if] 转不了 -> 进报告
    assert ctx.report.stats.get("忽略([*])", 0) >= 1
    assert ctx.report.stats.get("忽略([s])", 0) >= 1
    assert any("[if]" in r[1] for r in ctx.report.todo)


def test_rmz2stm_sample():
    """MZ 样例：文本/开关/变量/选择支/分支都要转出来。"""
    ctx, body, _ending = rmz2stm.convert_files(
        [fixture("sample_events.json")], fixture("sample_events.json"))
    text = "\n".join(body)
    assert 'S.character("艾琳")' in text             # 101 的 parameters[0]
    assert '艾琳"你好，冒险者。"' in text             # 101 -> who"text"
    assert '艾琳"这是第二行正文。"' in text           # 401 续行沿用说话人
    assert "SET 开关1 = 1" in text                   # 121 -> SET 开关N
    assert "SET 变量1 = 变量1 + (5)" in text         # 122 -> SET 变量N
    assert "Choose:" in text                         # 102
    assert '    "接受"' in text and '    "拒绝"' in text
    assert 'If "接受":' in text                      # 402 分支
    assert '"你选择了接受。"' in text
    assert '"你选择了拒绝。"' in text
    # 这个样例里所有命令都转了，报告里没有待办
    assert ctx.report.todo_count == 0


# --------------------------------------------------------------------------- #
# 2. CLI：退出码 0 = 成功（有警告也是 0）
# --------------------------------------------------------------------------- #
def _run_cli(script, src, out, report):
    """跑一次导入器 CLI，返回 CompletedProcess。"""
    return subprocess.run(
        [sys.executable, os.path.join(TOOLS, script), src,
         "--out", out, "--report", report],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")


def test_cli_rpy(tmp_path):
    out = str(tmp_path / "out_rpy.stm")
    p = _run_cli("rpy2stm.py", fixture("sample.rpy"), out, str(tmp_path / "rep.md"))
    assert p.returncode == 0, p.stdout + p.stderr
    assert os.path.isfile(out)
    assert '艾琳"你好，我是艾琳。"' in open(out, encoding="utf-8").read()


def test_cli_ks(tmp_path):
    out = str(tmp_path / "out_ks.stm")
    p = _run_cli("ks2stm.py", fixture("sample.ks"), out, str(tmp_path / "rep.md"))
    assert p.returncode == 0, p.stdout + p.stderr
    assert os.path.isfile(out)
    assert "SET hp = 10" in open(out, encoding="utf-8").read()


def test_cli_rmz(tmp_path):
    out = str(tmp_path / "out_rmz.stm")
    p = _run_cli("rmz2stm.py", fixture("sample_events.json"), out,
                 str(tmp_path / "rep.md"))
    assert p.returncode == 0, p.stdout + p.stderr
    assert os.path.isfile(out)
    assert 'If "接受":' in open(out, encoding="utf-8").read()


def test_cli_help_is_chinese():
    """--help 要能打出中文说明，且退出码 0。"""
    p = subprocess.run([sys.executable, os.path.join(TOOLS, "ks2stm.py"), "--help"],
                       cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    assert p.returncode == 0
    assert "python" in p.stdout and "转换" in p.stdout


# --------------------------------------------------------------------------- #
# 3. DataStore：缺文件不报错
# --------------------------------------------------------------------------- #
def test_datastore_missing_files_no_error(tmp_path):
    """data/ 整个不存在时 load() 不抛异常，四张表都留空。"""
    db = DataStore(str(tmp_path / "根本没有这个目录"))
    db.load()                                       # 不抛异常就算过
    assert db.table_names() == list(TABLES)
    for name in TABLES:
        assert db.count(name) == 0
        assert db.list(name) == []
    assert db.get("actors", "hero") is None
    assert db.query("skills") == []


def test_datastore_bad_json_no_error(tmp_path):
    """JSON 坏了也只记 issues，不抛异常。"""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "actors.json").write_text("{这不是合法 JSON", encoding="utf-8")
    db = DataStore(str(tmp_path))
    db.load()
    assert db.count("actors") == 0
    assert any("读不了" in i for i in db.issues)


# --------------------------------------------------------------------------- #
# 4. DataStore：from_json 忽略未知键（老存档兼容铁律）
# --------------------------------------------------------------------------- #
def test_datastore_from_json_ignores_unknown_keys():
    db = DataStore("")
    db.from_json({
        "actors": [{"id": "hero", "name": "主角", "hp": 100}],
        "未知表": [{"id": "x"}],                     # 不认识的表：忽略
        "未来字段": {"a": 1},                        # 不认识的顶层键：忽略
        "version": 99,
    })
    assert db.get("actors", "hero")["name"] == "主角"
    assert db.get("未知表", "x") is None
    assert "未知表" not in db.tables
    # 老存档里缺的表保持空，不报错
    assert db.count("enemies") == 0


def test_datastore_from_json_bad_input_no_error():
    """from_json 收到 None / 列表 / 字符串都当没发生，不抛异常。"""
    db = DataStore("")
    for bad in (None, [1, 2, 3], "字符串", 42):
        db.from_json(bad)
    assert db.table_names() == list(TABLES)


def test_datastore_to_json_round_trip():
    """导出 -> 导入，来回一致（未知键仍忽略）。"""
    db = DataStore("")
    db.set_value("actors", "hero", "hp", 80)
    blob = db.to_json()
    blob["多出来的键"] = "忽略我"
    back = DataStore("")
    back.from_json(blob)
    assert back.get("actors", "hero")["hp"] == 80
    assert back.to_json() == db.to_json()
