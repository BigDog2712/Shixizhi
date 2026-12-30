# -*- coding: utf-8 -*-
"""应用自更新（tools/update/updater.py + 服务端/管理页接入）回归测试。

用本地假镜像 HTTP 服务模拟 GitHub API / raw / archive，不依赖外网：
  · 版本比较、路径清洗、保护名单；
  · 检查更新（有新版本 / 已是最新 / 本地比仓库新 / 接口挂了仍能按版本判断）；
  · 应用更新（只写差异文件、保护 data/ 与 ai-analysis.json.gz、丢弃越界路径）；
  · 第二版删除旧清单里的文件；回滚恢复文件与清单；
  · 校验失败自动回滚；版本更低需 force；进度回调与最后状态。
"""
import io
import json
import os
import pathlib
import re
import shutil
import tempfile
import threading
import unittest
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(ROOT))
from tools.update import updater as U  # noqa: E402


def build_zip(files, prefix="Shixizhi-master/"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            if isinstance(content, str):
                content = content.encode("utf-8")
            zf.writestr(prefix + name, content)
    return buf.getvalue()


def index_html(version):
    return ('<!DOCTYPE html><html><head><meta name="kg-app-ver" content="%s">'
            '<link rel="stylesheet" href="/static/style.css?v=%s"></head><body></body></html>'
            % (version, version))


class FakeMirror:
    """本地假镜像：路径形如 /https://api.github.com/...、/https://raw.githubusercontent.com/...、
    /https://github.com/o/r/archive/<ref>.zip。"""

    def __init__(self):
        self.repo = {"sha": "a" * 40, "version": "20261230e", "message": "release: test build",
                     "date": "2026-12-30T02:00:00Z", "zips": {}, "api_fail": False, "hits": []}
        mirror = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                from urllib.parse import unquote, urlsplit
                path = unquote(urlsplit(self.path).path)
                mirror.repo["hits"].append((path, self.headers.get("Authorization") or ""))
                repo = mirror.repo
                if path.endswith("static/index.html"):
                    body = index_html(repo["version"]).encode("utf-8")
                    return self._send(200, body, "text/html; charset=utf-8")
                if "/repos/" in path and "/commits/" in path:
                    if repo["api_fail"]:
                        return self._send(500, b'{"message":"boom"}', "application/json")
                    payload = {"sha": repo["sha"], "html_url": "https://github.com/o/r/commit/" + repo["sha"],
                               "commit": {"message": repo["message"], "author": {"date": repo["date"]}}}
                    return self._send(200, json.dumps(payload).encode("utf-8"), "application/json")
                m = re.search(r"/archive/([^/]+)\.zip$", path) or re.search(r"/zip/([^/]+)$", path)
                if m:
                    ref = m.group(1)
                    z = repo["zips"].get(ref) or repo["zips"].get("*")
                    if z is None:
                        return self._send(404, b"no archive", "text/plain")
                    return self._send(200, z, "application/zip")
                return self._send(404, b"not found", "text/plain")

            def _send(self, code, body, ctype):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    @property
    def prefix(self):
        return "http://127.0.0.1:%d/" % self.port

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    def set_release(self, version, sha, files, message="release: next", date="2026-12-30T03:00:00Z"):
        self.repo.update(version=version, sha=sha, message=message, date=date)
        self.repo["zips"] = {sha: build_zip(files), "*": build_zip(files)}


class HelperTest(unittest.TestCase):
    def test_version_compare(self):
        self.assertEqual(U.cmp_version("shixizhi-1.0.0-preview.20261230d", "shixizhi-1.0.0-preview.20261230c"), 1)
        self.assertEqual(U.cmp_version("shixizhi-1.0.0-preview.20261230b", "shixizhi-1.0.0-preview.20261230a"), 1)
        self.assertEqual(U.cmp_version("shixizhi-1.0.0-preview.20261230c", "shixizhi-1.0.0-preview.20261230c"), 0)
        self.assertEqual(U.cmp_version("shixizhi-1.0.0-preview.20261230a", "shixizhi-1.0.0-preview.20261230"), 1)
        self.assertEqual(U.cmp_version("shixizhi-1.0.0-preview.20261229z", "shixizhi-1.0.0-preview.20261230a"), -1)
        self.assertEqual(U.cmp_version("shixizhi-1.0.7", "shixizhi-1.0.6"), 1)

    def test_normalize_and_protect(self):
        self.assertEqual(U.normalize_rel("Shixizhi-master/static/index.html"), "Shixizhi-master/static/index.html")
        self.assertEqual(U.normalize_rel("./a//b.txt"), "a/b.txt")
        self.assertIsNone(U.normalize_rel("../evil.txt"))
        self.assertIsNone(U.normalize_rel("a/../../evil.txt"))
        self.assertIsNone(U.normalize_rel("C:/Windows/x"))
        self.assertIsNone(U.normalize_rel(""))
        self.assertTrue(U.is_protected("data/users.db"))
        self.assertTrue(U.is_protected("dev-data/users.db"))
        self.assertTrue(U.is_protected("kaogong.db"))
        self.assertTrue(U.is_protected("ai-analysis.json.gz"))
        self.assertTrue(U.is_protected("tools/__pycache__/x.pyc"))
        self.assertTrue(U.is_protected("x.log"))
        self.assertFalse(U.is_protected("qbank-data/kaogong.db.part-00"))
        self.assertFalse(U.is_protected("90-图片/题目图/a.webp"))
        self.assertFalse(U.is_protected("static/app.js"))

    def test_prefix_validation(self):
        self.assertEqual(U.validate_prefix("https://gh-proxy.com"), "https://gh-proxy.com/")
        self.assertEqual(U.validate_prefix("http://127.0.0.1:9000/"), "http://127.0.0.1:9000/")
        with self.assertRaises(U.UpdateError):
            U.validate_prefix("http://evil.example.com/")
        with self.assertRaises(U.UpdateError):
            U.validate_prefix("")

    def test_chain_presets(self):
        up = U.Updater(".", ".", source="auto")
        api, raw, arch = up.source_chain()
        self.assertTrue(any("api.github.com" in x for x in api))
        self.assertTrue(any("raw.githubusercontent.com" in x for x in raw))
        self.assertTrue(any("codeload.github.com" in x for x in arch))
        up = U.Updater(".", ".", source="ghproxy")
        api, raw, arch = up.source_chain()
        self.assertTrue(all("https://gh-proxy.com/https://" in x for x in api + raw + arch))

    def test_config_mask(self):
        cfg = {"source": "custom", "custom_prefix": "https://mirror.example/", "token": "secret-token"}
        m = U.mask_config(cfg)
        self.assertTrue(m["has_token"])
        self.assertNotIn("secret-token", json.dumps(m))


class ApplyFlowTest(unittest.TestCase):
    def setUp(self):
        self.mirror = FakeMirror()
        self.tmp = tempfile.mkdtemp(prefix="kg-upd-")
        self.home = os.path.join(self.tmp, "app")
        os.makedirs(os.path.join(self.home, "static"))
        os.makedirs(os.path.join(self.home, "data"))
        with open(os.path.join(self.home, "static", "index.html"), "w", encoding="utf-8") as f:
            f.write(index_html("shixizhi-1.0.0-preview.20261230c"))
        with open(os.path.join(self.home, "server.py"), "w", encoding="utf-8") as f:
            f.write("print('old server')\n")
        with open(os.path.join(self.home, "keepalive.sh"), "w", encoding="utf-8") as f:
            f.write("#!/bin/bash\necho old\n")
        with open(os.path.join(self.home, "data", "users.db"), "wb") as f:
            f.write(b"LOCAL-DB-DO-NOT-TOUCH")
        with open(os.path.join(self.home, "ai-analysis.json.gz"), "wb") as f:
            f.write(b"LOCAL-AI-DATA")
        self.state_dir = os.path.join(self.home, "data", "update")

    def tearDown(self):
        self.mirror.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def updater(self, **kw):
        kw.setdefault("source", "custom")
        kw.setdefault("custom_prefix", self.mirror.prefix)
        return U.Updater(self.home, self.state_dir, **kw)

    def read(self, rel, mode="r"):
        p = os.path.join(self.home, *rel.split("/"))
        if mode == "rb":
            with open(p, "rb") as f:
                return f.read()
        with open(p, encoding="utf-8") as f:
            return f.read()

    def release_files(self, version, extra=None, server_py="print('new server')\n"):
        files = {
            "static/index.html": index_html(version),
            "server.py": server_py,
            "newfile.txt": "new " + version,
            "data/users.db": "ARCHIVE-EVIL-DB",
            "ai-analysis.json.gz": "ARCHIVE-EVIL-AI",
            "tools/__pycache__/x.pyc": "pyc",
            "../evil.txt": "evil",
        }
        if extra:
            files.update(extra)
        return files

    def test_check_and_apply_and_rollback(self):
        mirror = self.mirror
        # 检查：远程更新
        mirror.set_release("shixizhi-1.0.0-preview.20261230e", "b" * 40, self.release_files("shixizhi-1.0.0-preview.20261230e"))
        up = self.updater(token="tok-123")
        res = up.check("shixizhi-1.0.0-preview.20261230c")
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["has_update"])
        self.assertFalse(res["newer_local"])
        self.assertEqual(res["latest"]["version"], "shixizhi-1.0.0-preview.20261230e")
        self.assertEqual(res["latest"]["sha"], "b" * 40)
        self.assertIn("release", res["latest"]["message"])
        # 带 token 时 API 请求带 Authorization
        self.assertTrue(any(a == "Bearer tok-123" for _, a in mirror.repo["hits"]))

        # 应用
        events = []
        summary = up.apply(progress=lambda ph, pct, msg, extra=None: events.append((ph, pct, msg)))
        self.assertEqual(summary["to_version"], "shixizhi-1.0.0-preview.20261230e")
        self.assertEqual(summary["changed"], 2)   # static/index.html、server.py
        self.assertEqual(summary["added"], 1)     # newfile.txt
        self.assertEqual(summary["protected_skipped"], 3)  # data/users.db, ai-analysis, x.pyc
        self.assertTrue(events and events[-1][0] == "done" and events[-1][1] == 100)
        self.assertIn("20261230e", self.read("static/index.html"))
        self.assertIn("new server", self.read("server.py"))
        self.assertEqual(self.read("newfile.txt"), "new shixizhi-1.0.0-preview.20261230e")
        # 受保护文件未被归档内容覆盖
        self.assertEqual(self.read("data/users.db", "rb"), b"LOCAL-DB-DO-NOT-TOUCH")
        self.assertEqual(self.read("ai-analysis.json.gz", "rb"), b"LOCAL-AI-DATA")
        # 越界路径没被写出
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "evil.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.home, "evil.txt")))
        # 备份：旧文件是上一版
        backup = os.path.join(self.state_dir, "backups", summary["backup"])
        self.assertIn("20261230c", open(os.path.join(backup, "files", "static", "index.html"), encoding="utf-8").read())
        self.assertIn("old server", open(os.path.join(backup, "files", "server.py"), encoding="utf-8").read())
        # 清单不含受保护路径
        manifest = json.loads(__import__("gzip").open(os.path.join(self.state_dir, "manifest.json.gz"), "rt", encoding="utf-8").read())
        self.assertIn("newfile.txt", manifest["files"])
        self.assertNotIn("data/users.db", manifest["files"])
        # 再次检查：已是最新
        res2 = up.check("shixizhi-1.0.0-preview.20261230e")
        self.assertFalse(res2["has_update"])
        self.assertFalse(res2["newer_local"])

        # 第二版：删除 old.txt、增加 second.txt（先造出 old.txt 并写入第一版清单）
        old_manifest_path = os.path.join(self.home, "old.txt")
        with open(old_manifest_path, "w", encoding="utf-8") as f:
            f.write("old file")
        mf = os.path.join(self.state_dir, "manifest.json.gz")
        data = json.loads(__import__("gzip").open(mf, "rt", encoding="utf-8").read())
        data["files"].append("old.txt")
        with __import__("gzip").open(mf, "wt", encoding="utf-8") as f:
            json.dump(data, f)
        mirror.set_release("shixizhi-1.0.0-preview.20261230f", "c" * 40,
                           self.release_files("shixizhi-1.0.0-preview.20261230f", {"second.txt": "second"}))
        events.clear()
        summary2 = up.apply()
        self.assertEqual(summary2["to_version"], "shixizhi-1.0.0-preview.20261230f")
        self.assertEqual(summary2["removed"], 1)
        self.assertFalse(os.path.exists(old_manifest_path))
        self.assertEqual(self.read("second.txt"), "second")
        self.assertIn("20261230f", self.read("static/index.html"))
        backup2 = os.path.join(self.state_dir, "backups", summary2["backup"])
        self.assertTrue(os.path.exists(os.path.join(backup2, "files", "old.txt")))
        self.assertTrue(os.path.exists(os.path.join(backup2, "manifest.json.gz")))

        # 回滚到上一版（e）
        events.clear()
        rb = up.rollback(progress=lambda ph, pct, msg, extra=None: events.append((ph, pct, msg)))
        self.assertEqual(rb["version"], "shixizhi-1.0.0-preview.20261230e")
        self.assertIn("20261230e", self.read("static/index.html"))
        self.assertEqual(self.read("old.txt"), "old file")
        self.assertFalse(os.path.exists(os.path.join(self.home, "second.txt")))
        self.assertEqual(self.read("data/users.db", "rb"), b"LOCAL-DB-DO-NOT-TOUCH")
        self.assertEqual(events[-1][0], "done")

        # 回滚后状态：版本 e，可继续再检查/更新
        with open(os.path.join(self.state_dir, "state.json"), encoding="utf-8") as f:
            st = json.load(f)
        self.assertEqual(st["version"], "shixizhi-1.0.0-preview.20261230e")
        self.assertTrue(all(b["id"] != summary2["backup"] for b in st["backups"]))

    def test_newer_local_needs_force(self):
        mirror = self.mirror
        mirror.set_release("shixizhi-1.0.0-preview.20261230d", "d" * 40,
                           self.release_files("shixizhi-1.0.0-preview.20261230d"))
        up = self.updater()
        res = up.check("shixizhi-1.0.0-preview.20261230c")
        self.assertTrue(res["has_update"])
        # 把本地版本抬到比仓库更高
        with open(os.path.join(self.home, "static", "index.html"), "w", encoding="utf-8") as f:
            f.write(index_html("shixizhi-1.0.0-preview.20261230z"))
        res = up.check("shixizhi-1.0.0-preview.20261230z")
        self.assertTrue(res["newer_local"])
        self.assertFalse(res["has_update"])
        with self.assertRaises(U.UpdateError) as ctx:
            up.apply()
        self.assertIn("低于本机", str(ctx.exception))
        ok = up.apply(force=True)
        self.assertEqual(ok["to_version"], "shixizhi-1.0.0-preview.20261230d")

    def test_failed_verify_rolls_back(self):
        mirror = self.mirror
        mirror.set_release("shixizhi-1.0.0-preview.20261230e", "e" * 40,
                           self.release_files("shixizhi-1.0.0-preview.20261230e",
                                              server_py="def broken(:\n"))
        up = self.updater()
        with self.assertRaises(U.UpdateError) as ctx:
            up.apply()
        msg = str(ctx.exception)
        self.assertIn("自动回滚", msg)
        # 旧文件全部还在、新文件被删、状态没前进
        self.assertIn("20261230c", self.read("static/index.html"))
        self.assertIn("old server", self.read("server.py"))
        self.assertFalse(os.path.exists(os.path.join(self.home, "newfile.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.state_dir, "manifest.json.gz")))
        st_path = os.path.join(self.state_dir, "state.json")
        if os.path.exists(st_path):
            with open(st_path, encoding="utf-8") as f:
                self.assertNotEqual(json.load(f).get("version"), "shixizhi-1.0.0-preview.20261230e")

    def test_api_down_still_checks_by_version(self):
        mirror = self.mirror
        mirror.set_release("shixizhi-1.0.0-preview.20261230e", "f" * 40,
                           self.release_files("shixizhi-1.0.0-preview.20261230e"))
        mirror.repo["api_fail"] = True
        res = self.updater().check("shixizhi-1.0.0-preview.20261230c")
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["has_update"])
        self.assertEqual(res["latest"]["version"], "shixizhi-1.0.0-preview.20261230e")
        self.assertIn("仅按版本号判断", res["warning"])
        self.assertFalse(res["latest"].get("sha"))

    def test_same_version_new_commit_detected(self):
        mirror = self.mirror
        v = "shixizhi-1.0.0-preview.20261230c"
        mirror.set_release(v, "1" * 40, self.release_files(v))
        up = self.updater()
        res = up.check(v)   # 首次一致：记录基线提交
        self.assertFalse(res["has_update"])
        st = json.load(open(os.path.join(self.state_dir, "state.json"), encoding="utf-8"))
        self.assertEqual(st["commit"], "1" * 40)
        mirror.set_release(v, "2" * 40, self.release_files(v))
        res2 = up.check(v)
        self.assertTrue(res2["has_update"])
        self.assertIn("版本号未变", res2["warning"])

    def test_status_snapshot(self):
        snap = self.updater().status("shixizhi-1.0.0-preview.20261230c")
        self.assertEqual(snap["current_version"], "shixizhi-1.0.0-preview.20261230c")
        self.assertEqual(snap["config"]["source"], "custom")
        self.assertFalse(snap["config"]["has_token"])
        self.assertNotIn("token", snap["config"])


class ServerIntegrationContractTest(unittest.TestCase):
    """服务端与前端接入的静态契约（不启动服务）。"""

    @classmethod
    def setUpClass(cls):
        cls.server = (ROOT / "server.py").read_text(encoding="utf-8")
        cls.js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        cls.css = (ROOT / "static" / "style.css").read_text(encoding="utf-8")

    def test_routes_and_admin_guard(self):
        s = self.server
        for route in ('"/api/admin/update/config"', '"/api/admin/update/check"',
                      '"/api/admin/update/apply"', '"/api/admin/update/rollback"'):
            self.assertIn(route, s)
        self.assertIn('if path == "/api/admin/update/status":\n            need_admin(g("token"))', s)
        self.assertIn('if path == "/api/version":', s)
        for fn in ("def api_admin_update_config", "def api_admin_update_check",
                   "def api_admin_update_apply", "def api_admin_update_rollback"):
            self.assertIn(fn, s)
        for fn in ("def api_admin_update_config", "def api_admin_update_check", "def api_admin_update_apply"):
            part = s[s.index(fn):]
            part = part[:part.index("\n    def ", 10)]
            self.assertIn('need_admin(p.get("token"))', part)

    def test_self_restart_wiring(self):
        s = self.server
        self.assertIn("_RESTART_REQUESTED", s)
        self.assertIn("os.execv(sys.executable, argv)", s)
        self.assertIn("srv.shutdown()", s)
        self.assertIn("if _RESTART_REQUESTED and os.environ.get(\"KAOGONG_UPDATE_NO_RESTART\") != \"1\":", s)
        self.assertIn("from tools.update import updater as update_mod", s)
        self.assertIn('UPDATE_DIR = os.path.join(os.path.dirname(USERS_DB_PATH) or HERE, "update")', s)

    def test_frontend_admin_update_card(self):
        js = self.js
        self.assertIn("管理员：应用更新", js)
        for el in ("admin-update-card", "upd-source", "upd-prefix", "upd-token",
                   "upd-check", "upd-apply", "upd-rollback", "upd-msg",
                   "upd-progress", "upd-bar-fill", "upd-progress-text", "upd-log"):
            self.assertIn(el, js)
        self.assertIn("function initAdminUpdate()", js)
        self.assertIn("initAdminUpdate();", js)
        for api in ("/api/admin/update/status", "/api/admin/update/check",
                    "/api/admin/update/apply", "/api/admin/update/rollback"):
            self.assertIn(api, js)
        self.assertIn("/api/version", js)


if __name__ == "__main__":
    unittest.main()
