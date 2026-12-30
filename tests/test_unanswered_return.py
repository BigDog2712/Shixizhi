"""学习/练习提前交卷：未作答的题退回题库，只统计做完的题。

不启动 server.py：
  · 静态约束读 static/app.js 与 server.py 的真实源码；
  · 服务端 api_practice_mark 用 AST 取出真实方法，在内存 SQLite 上执行；
  · 模考口径不变（未答仍保留占位行，不退回）。
"""

import ast
import json
import pathlib
import re
import sqlite3
import threading
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_JS = ROOT / "static" / "app.js"
SERVER_PY = ROOT / "server.py"


def extract_js_function(source, name):
    match = re.search(r"(?:async\s+)?function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", source)
    if not match:
        raise AssertionError("Function not found: " + name)
    start = match.start()
    brace_start = source.find("{", match.start())
    depth = 0
    state = "code"
    escaped = False
    i = brace_start
    while i < len(source):
        char = source[i]
        nxt = source[i + 1] if i + 1 < len(source) else ""
        if state == "code":
            if char == "'":
                state = "single"
            elif char == '"':
                state = "double"
            elif char == "`":
                state = "template"
            elif char == "/" and nxt == "/":
                state = "line_comment"
                i += 1
            elif char == "/" and nxt == "*":
                state = "block_comment"
                i += 1
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return source[start:i + 1]
        elif state in ("single", "double", "template"):
            quote = {"single": "'", "double": '"', "template": "`"}[state]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                state = "code"
        elif state == "line_comment":
            if char == "\n":
                state = "code"
        elif state == "block_comment" and char == "*" and nxt == "/":
            state = "code"
            i += 1
        i += 1
    raise AssertionError("Unclosed function body: " + name)


def _practice_mark_source():
    source = SERVER_PY.read_text(encoding="utf-8")
    tree = ast.parse(source)
    handler = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Handler")
    method = next(n for n in handler.body if isinstance(n, ast.FunctionDef) and n.name == "api_practice_mark")
    return ast.get_source_segment(source, method)


class FrontendContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = APP_JS.read_text(encoding="utf-8")
        cls.submit = extract_js_function(cls.js, "deferredSubmit")
        cls.report = extract_js_function(cls.js, "renderReport")

    def test_submit_only_counts_answered_questions_for_practice(self):
        body = self.submit
        self.assertIn("const doneQueue = S.queue.filter(c => S.answers[c.id]);", body)
        self.assertIn("const targetQueue = isExam ? S.queue : doneQueue;", body)
        self.assertIn("!isExam && !doneQueue.length", body, "一题都没做时不应生成空报告")
        self.assertIn("未作答的 ${unanswered} 题会自动退回题库", body, "确认框要说明退回题库与只统计已答题")
        self.assertIn("不计入本组题数、正确率与学习记录", body)
        self.assertIn("if (!isExam) markOpt.return_unanswered = 1;", body)
        self.assertIn("kg_seen", body, "本机已做缓存要摘掉退回的题，否则新题仍抽不到")
        self.assertIn("S.report.returned = unanswered", body)
        # 模考分支保持原样：仍然覆盖整卷，不传 return_unanswered
        self.assertIn("if (S.mode === 'exam' && gradableN === results.length)", body)

    def test_report_hides_unanswered_stat_and_explains_return(self):
        self.assertIn("题已自动退回题库，不计入本次题数、正确率与学习记录", self.report)
        self.assertIn("${isExam || unanswered ?", self.report,
                      "练习报告里未答已退回，不应再显示未答格子")


class ServerContractTest(unittest.TestCase):
    def test_mark_endpoint_returns_unanswered_only_for_practice(self):
        src = _practice_mark_source()
        self.assertIn('p.get("return_unanswered")', src)
        self.assertIn('group["mode"] != "exam"', src, "模考不退回未作答题")
        self.assertIn("TRIM(IFNULL(choice,''))='' AND graded_at IS NULL", src,
                      "只删未作答占位行，已作答/已判分的行不能删")
        self.assertIn("UPDATE practice_groups SET size=?", src)
        self.assertIn('get_user_setting(uid, "prefs")', src)


class MarkEndpointRuntimeTest(unittest.TestCase):
    def _db(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript("""
            ATTACH DATABASE ':memory:' AS qdb;
            CREATE TABLE qdb.questions(id INTEGER PRIMARY KEY, qid TEXT, answer TEXT);
            CREATE TABLE practice_groups(gid TEXT PRIMARY KEY, uid TEXT, mode TEXT, answer_mode TEXT,
                                         title TEXT, scope TEXT, size INTEGER, started TEXT,
                                         ended TEXT, total_ms INTEGER, state TEXT);
            CREATE TABLE practice_items(gid TEXT, uid TEXT, qid TEXT, pos INTEGER, choice TEXT,
                                        answer TEXT, correct INTEGER, timeout INTEGER, ms INTEGER,
                                        graded_at TEXT, dropped INTEGER DEFAULT 0,
                                        answered_at TEXT DEFAULT '', PRIMARY KEY(gid, qid));
            CREATE TABLE user_settings(uid TEXT, key TEXT, value TEXT, PRIMARY KEY(uid, key));
        """)
        for i, (qid, ans) in enumerate((("q1", "A"), ("q2", "B"), ("q3", "C"), ("q4", "D"))):
            conn.execute("INSERT INTO qdb.questions VALUES(?,?,?)", (i + 1, qid, ans))
        return conn

    def _run_mark(self, conn, payload):
        source = _practice_mark_source()
        namespace = {
            "need_uid": lambda tok: "u1",
            "q_one": lambda sql, args=(): (dict(r) if (r := conn.execute(sql, args).fetchone()) else None),
            "q_all": lambda sql, args=(): [dict(r) for r in conn.execute(sql, args).fetchall()],
            "db": lambda: conn,
            "_LOCK": threading.RLock(),
            "now": lambda: "2026-12-30T10:00:00",
            "_int": lambda v, d=0: d if v is None else int(v),
            "_chunks": lambda seq, n=400: (seq[i:i + n] for i in range(0, len(seq), n)),
            "get_user_setting": lambda uid, key, default=None: (
                (r["value"] if (r := conn.execute(
                    "SELECT value FROM user_settings WHERE uid=? AND key=?", (uid, key)).fetchone()) else default)),
            "set_user_setting": lambda uid, key, value: conn.execute(
                "INSERT OR REPLACE INTO user_settings(uid,key,value) VALUES(?,?,?)", (uid, key, str(value))),
            "re": re,
            "json": json,
            "print": lambda *a, **k: None,
        }
        module = ast.Module(body=ast.parse("class _H:\n" + "\n".join("    " + ln for ln in source.splitlines())).body,
                            type_ignores=[])
        ast.fix_missing_locations(module)
        exec(compile(module, str(SERVER_PY), "exec"), namespace)
        out = {}

        class H(namespace["_H"]):
            def _send(self, code, body):
                out["code"] = code
                out["body"] = body

        H().api_practice_mark(payload)
        return out

    def _seed(self, conn, mode="new", answer_mode="deferred"):
        conn.execute("INSERT INTO practice_groups VALUES('g1','u1',?,?,'练习新题','全部模块',4,'2026-12-30T09:59:00',NULL,0,'open')",
                     (mode, answer_mode))
        for i, qid in enumerate(("q1", "q2", "q3", "q4"), 1):
            conn.execute("INSERT INTO practice_items(gid,uid,qid,pos) VALUES('g1','u1',?,?)", (qid, i))
        # 只答了 q1、q3（选完即落库，与前端 deferredChoose 一致）
        conn.execute("UPDATE practice_items SET choice='A',answer='A',correct=1,graded_at='2026-12-30T09:59:30',ms=900 WHERE qid='q1'")
        conn.execute("UPDATE practice_items SET choice='D',answer='C',correct=0,graded_at='2026-12-30T09:59:40',ms=1100 WHERE qid='q3'")
        conn.execute("INSERT INTO user_settings VALUES('u1','prefs',?)",
                     (json.dumps({"seen": ["q1", "q2", "q3", "q4"]}),))
        conn.commit()

    def test_practice_early_submit_removes_unanswered_and_counts_done(self):
        conn = self._db()
        try:
            self._seed(conn)
            out = self._run_mark(conn, {
                "token": "t", "gid": "g1", "finish": 1, "return_unanswered": 1,
                "total_ms": 4000,
                "items": [
                    {"qid": "q1", "choice": "A", "correct": 1, "ms": 900, "pos": 1},
                    {"qid": "q3", "choice": "D", "correct": 0, "ms": 1100, "pos": 3},
                ],
            })
            self.assertEqual(out["code"], 200)
            self.assertEqual(sorted(out["body"]["returned"]), ["q2", "q4"])
            rows = conn.execute("SELECT qid, choice, correct, graded_at FROM practice_items WHERE gid='g1' ORDER BY pos").fetchall()
            self.assertEqual([r["qid"] for r in rows], ["q1", "q3"])
            self.assertTrue(all(r["graded_at"] for r in rows))
            grp = conn.execute("SELECT state, size, total_ms FROM practice_groups WHERE gid='g1'").fetchone()
            self.assertEqual((grp["state"], grp["size"], grp["total_ms"]), ("done", 2, 4000))
            prefs = json.loads(conn.execute("SELECT value FROM user_settings WHERE uid='u1' AND key='prefs'").fetchone()["value"])
            self.assertEqual(prefs["seen"], ["q1", "q3"], "退回的未答题要从已做清单摘掉，答过的保留")
        finally:
            conn.close()

    def test_exam_mode_keeps_unanswered_rows(self):
        conn = self._db()
        try:
            self._seed(conn, mode="exam", answer_mode="deferred")
            out = self._run_mark(conn, {
                "token": "t", "gid": "g1", "finish": 1, "return_unanswered": 1,
                "total_ms": 4000,
                "items": [
                    {"qid": "q1", "choice": "A", "correct": 1, "ms": 900, "pos": 1},
                    {"qid": "q2", "choice": "", "correct": 0, "skip": 1, "ms": 0, "pos": 2},
                    {"qid": "q3", "choice": "D", "correct": 0, "ms": 1100, "pos": 3},
                    {"qid": "q4", "choice": "", "correct": 0, "skip": 1, "ms": 0, "pos": 4},
                ],
            })
            self.assertEqual(out["code"], 200)
            self.assertNotIn("returned", out["body"])
            rows = conn.execute("SELECT qid FROM practice_items WHERE gid='g1'").fetchall()
            self.assertEqual([r["qid"] for r in rows], ["q1", "q2", "q3", "q4"])
            self.assertEqual(conn.execute("SELECT size FROM practice_groups WHERE gid='g1'").fetchone()["size"], 4)
            prefs = json.loads(conn.execute("SELECT value FROM user_settings WHERE uid='u1' AND key='prefs'").fetchone()["value"])
            self.assertEqual(prefs["seen"], ["q1", "q2", "q3", "q4"])
        finally:
            conn.close()

    def test_dropped_and_answered_rows_never_deleted(self):
        conn = self._db()
        try:
            self._seed(conn)
            conn.execute("UPDATE practice_items SET dropped=1 WHERE qid='q4'")
            conn.execute("UPDATE practice_items SET choice='B',answer='B',correct=1,graded_at='2026-12-30T09:59:50' WHERE qid='q2'")
            conn.execute("UPDATE practice_items SET choice='',answer='',correct=0,graded_at=NULL,ms=0 WHERE qid='q3'")
            conn.commit()
            out = self._run_mark(conn, {
                "token": "t", "gid": "g1", "finish": 1, "return_unanswered": 1, "total_ms": 1,
                "items": [{"qid": "q1", "choice": "A", "correct": 1, "pos": 1}],
            })
            self.assertEqual(out["body"].get("returned"), ["q3"], "只退回既未作答也未丢弃的行")
            rows = conn.execute("SELECT qid, dropped FROM practice_items WHERE gid='g1' ORDER BY pos").fetchall()
            self.assertEqual([(r["qid"], r["dropped"]) for r in rows], [("q1", 0), ("q2", 0), ("q4", 1)])
            self.assertEqual(conn.execute("SELECT size FROM practice_groups WHERE gid='g1'").fetchone()["size"], 2)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
