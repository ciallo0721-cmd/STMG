# -*- coding: utf-8 -*-
"""STMG 数据层 —— 读项目里的 data/*.json，给剧本 / 战斗模块一张可查的表。

项目目录结构（和契约第 3 节一致）：

    <项目>/
      data/
        actors.json     角色
        skills.json     技能
        items.json      道具
        enemies.json    敌人

每个文件的格式（RPG Maker 风味，但技能 / 道具效果用 IR op 表达）：

    {
      "skills": [
        {
          "id": "slash",
          "name": "斩击",
          "desc": "造成物理伤害",
          "mp": 5,
          "effects": [
            {"op": "damage", "args": {"target": "enemy", "kind": "hp", "amount": 12}},
            {"op": "status", "args": {"target": "enemy", "status": "bleed", "turns": 2}}
          ]
        }
      ]
    }

设计上的几条老规矩（和 STMG 其它模块一致）：

  * **缺东西不崩**：文件不在 / JSON 坏了 / 字段少了，一律降级成空表，
    只把原因记进 `issues`，绝不抛异常——「缺素材不崩」是 STMG 的老规矩。
  * **不认识就忽略**：`from_json()` 收到老存档里没有的键（或者新版本多出来的键）
    一律忽略，绝不报错——老存档兼容铁律。
  * **数据层不是事件**：它不进 `session.SIDE_EFFECTS`，只是张表。

用法：

    from stmg.data import DataStore

    db = DataStore("projects/我的游戏")
    db.load()
    hero = db.get("actors", "hero")
    print(hero["name"], hero["hp"])
    db.set_value("actors", "hero", "hp", 80)
    print(db.query("enemies", **{"stats.atk": 6}))
"""

import json
import os

# 数据层认识哪几张表。表名同时也是 data/ 下的文件名（去掉 .json）。
TABLES = ("actors", "skills", "items", "enemies")

# data/ 目录名（放在项目根底下）。
DATA_DIR = "data"


class DataStore(object):
    """一张「表」的集合：角色 / 技能 / 道具 / 敌人。

    干什么：
        把 `<root>/data/*.json` 读进内存，按表名分好；之后剧本或战斗模块
        可以 `get` 一条、`list` 一整张表、`query` 筛一批，或者 `set_value`
        改内存里的某个字段（改完不进存档，除非调用方自己存）。

    主要属性：
        root     项目根目录（构造时给的）
        tables   {表名: [记录, ...]}，记录就是原始 JSON 里的 dict
        issues   读数据时发现的问题（中文说明），只是提示，不会中断

    典型用法：
        db = DataStore(root)
        db.load()                       # 读不到文件就是空表，不报错
        db.get("actors", "hero")        # 取一条，没有返回 None
        db.list("skills")               # 取整张表
        db.query("enemies", stats__atk=6)   # 等值筛选
        db.set_value("actors", "hero", "hp", 80)   # 只改内存态
        blob = db.to_json()             # 整体导出（存档用）
        db.from_json(blob)              # 读回来（老存档的未知键会被忽略）
    """

    def __init__(self, root):
        """建一个空的数据层。

        参数 root：项目根目录（data/ 在它下面）。传空串也没关系，
        那样 load() 就是读不到文件 → 空表。
        """
        self.root = root or ""
        self.tables = {}
        self.issues = []
        for name in TABLES:
            self.tables[name] = []

    # ------------------------------------------------------------------ #
    # 读
    # ------------------------------------------------------------------ #
    def data_dir(self):
        """data/ 目录的绝对路径。"""
        return os.path.join(self.root, DATA_DIR) if self.root else DATA_DIR

    def load(self):
        """把 data/*.json 全部读进来。

        干什么：
            逐个读 `data/actors.json` 等四张表。文件不存在 → 这张表留空；
            文件坏了（不是合法 JSON / 顶层结构不对）→ 这张表留空，并把原因
            记进 `issues`。**任何一种情况都不抛异常**。

        返回：None（结果在 self.tables 里）。
        """
        self.issues = []
        for name in TABLES:
            self.tables[name] = []
            path = os.path.join(self.data_dir(), name + ".json")
            if not os.path.isfile(path):
                continue                       # 缺文件 = 空表，这是老规矩
            try:
                with open(path, "r", encoding="utf-8-sig") as f:
                    raw = json.load(f)
            except (OSError, ValueError, UnicodeDecodeError) as e:
                self.issues.append("读不了 %s：%s" % (path, e))
                continue
            rows = self._rows_of(raw, name, path)
            self.tables[name] = rows
        return None

    def _rows_of(self, raw, table, path):
        """从文件内容里挑出这张表的记录列表。

        支持三种写法（都见过，别人的项目各有各的习惯）：
            {"actors": [...]}   —— 带表名键（契约里的标准写法）
            {"data": [...]}     —— 通用键
            [...]               —— 直接就是数组
        挑不出来就返回空表，并把原因记进 issues。
        """
        if isinstance(raw, list):
            return [r for r in raw if isinstance(r, dict)]
        if isinstance(raw, dict):
            for key in (table, "data", "items", "rows"):
                val = raw.get(key)
                if isinstance(val, list):
                    return [r for r in val if isinstance(r, dict)]
            # 顶层是 dict，但没有认识的数组键：只认「值本身是 dict」的记录
            if all(isinstance(v, dict) for v in raw.values()):
                rows = []
                for key, val in raw.items():
                    row = dict(val)
                    row.setdefault("id", key)
                    rows.append(row)
                return rows
            self.issues.append("%s 里的结构看不懂（既不是数组也没有表名键）" % path)
            return []
        self.issues.append("%s 的内容不是对象也不是数组" % path)
        return []

    # ------------------------------------------------------------------ #
    # 查
    # ------------------------------------------------------------------ #
    def get(self, table, id):
        """取一条记录（按 id 找）。找不到返回 None。

        参数：
            table  表名（actors / skills / items / enemies）
            id     记录的 id 字段值
        """
        for row in self.tables.get(table) or []:
            if str(row.get("id")) == str(id):
                return row
        return None

    def list(self, table):
        """取一整张表（返回列表的副本，改它不影响表本身）。

        参数 table：表名。
        返回：记录列表；表名不认识就返回空列表（不报错）。
        """
        return list(self.tables.get(table) or [])

    def query(self, table, **filters):
        """按条件筛一批记录（简单等值过滤）。

        用法：
            db.query("enemies", name="史莱姆")
            db.query("actors", **{"stats.atk": 12})     # 嵌套字段用点号
            db.query("skills", **{"effects.op": "damage"})  # 列表字段也能点进去

        规则：
            * 条件是「字段名=值」；值是列表 / 字典时按相等比较。
            * 字段名带点号 → 一层层往下钻（skills 那种 effects 列表也能钻）。
            * 字段不存在 → 这条记录不匹配（不抛异常）。
        返回：命中的记录列表（顺序和表里一样）。
        """
        rows = self.tables.get(table) or []
        if not filters:
            return list(rows)
        out = []
        for row in rows:
            if all(self._match(row, key, val) for key, val in filters.items()):
                out.append(row)
        return out

    def _match(self, row, key, val):
        """一条记录是否满足「key == val」（key 可以带点号往下钻）。"""
        cur = row
        for part in str(key).split("."):
            if isinstance(cur, list):
                # 列表：每一项都要能取到 part 且相等才算命中
                if not cur:
                    return False
                for item in cur:
                    if not self._match(item, part, val):
                        return False
                return True
            if not isinstance(cur, dict) or part not in cur:
                return False
            cur = cur[part]
        return cur == val

    # ------------------------------------------------------------------ #
    # 改
    # ------------------------------------------------------------------ #
    def set_value(self, table, id, key, value):
        """改内存里的一个字段（**不进存档**）。

        干什么：
            按 id 找到记录，把某个字段换成新值。找不到这条记录就新建一条
            （只带 id 和这个字段），这样「给新角色补个血量」也能用。

        参数：
            table  表名
            id     记录 id
            key    字段名（支持 "stats.atk" 这种点号写法）
            value  新值
        返回：True = 改到了已有的记录；False = 新建了一条记录。
        """
        if table not in self.tables:
            self.tables[table] = []
        row = self.get(table, id)
        if row is None:
            row = {"id": id}
            self.tables[table].append(row)
            fresh = False
        else:
            fresh = True
        parts = str(key).split(".")
        cur = row
        for part in parts[:-1]:
            nxt = cur.get(part)
            if not isinstance(nxt, dict):
                nxt = {}
                cur[part] = nxt
            cur = nxt
        cur[parts[-1]] = value
        return fresh

    # ------------------------------------------------------------------ #
    # 导出 / 导入
    # ------------------------------------------------------------------ #
    def to_json(self):
        """整体导出成一个纯 JSON 友好的 dict（存档用）。

        返回：{"actors": [...], "skills": [...], "items": [...], "enemies": [...]}
        记录是副本，改返回值不会影响表本身。空表也会出现在结果里（键存在、值为 []），
        这样存进去再读回来结构完全一样。
        """
        out = {}
        for name in TABLES:
            rows = self.tables.get(name) or []
            out[name] = [dict(r) for r in rows]
        return out

    def from_json(self, data):
        """从一份导出数据（或老存档）恢复表。

        干什么：
            认得的表名（actors / skills / items / enemies）→ 直接覆盖；
            **不认识的键一律忽略**，不报错、不抛异常——老存档兼容铁律。
            data 不是 dict（是 None / 列表 / 字符串）时什么都不做。

        返回：None。
        """
        if not isinstance(data, dict):
            return None
        # 有些存档会把四张表包在 "tables" 里，两种都认
        payload = data.get("tables") if isinstance(data.get("tables"), dict) else data
        for name in TABLES:
            rows = payload.get(name)
            if isinstance(rows, list):
                self.tables[name] = [r for r in rows if isinstance(r, dict)]
            elif name not in self.tables:
                self.tables[name] = []
        return None

    # ------------------------------------------------------------------ #
    # 杂项
    # ------------------------------------------------------------------ #
    def table_names(self):
        """当前有哪几张表（按 TABLES 的顺序）。"""
        return list(self.tables.keys())

    def count(self, table):
        """某张表有几条记录。"""
        return len(self.tables.get(table) or [])
