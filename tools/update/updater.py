# -*- coding: utf-8 -*-
"""应用自更新（零依赖）：检查 GitHub 仓库最新版本、下载归档、差量落盘、备份回滚。

设计约束
--------
· 只更新程序文件与静态资源；用户数据一律不碰：data/、dev-data/、kaogong.db、
  ai-analysis.json.gz、.git/、.workbuddy/、日志与缓存（见 is_protected）。
· 下载走仓库归档 zip（codeload / gh-proxy 等镜像链），整包校验后逐文件按
  git blob sha 比对本地文件，只写有差异的文件 —— 更新量小，可重复执行（幂等）。
· 每次更新前把被覆盖/删除的旧文件备份到 <state_dir>/backups/<id>/；校验失败
  自动回滚；管理员也可在界面手动回滚到上一版本。
· 删除只发生在「上一版清单里有、新归档里没有」的路径上；首次更新不删任何文件，
  避免误删本地未入库的运行文件（如 ai-analysis.json.gz）。
"""
import gzip
import hashlib
import json
import os
import re
import shutil
import time
import urllib.parse
import urllib.request
import zipfile

DEFAULT_REPO = "BigDog2712/Shixizhi"
DEFAULT_BRANCH = "master"

# 更新源预设：api=提交信息 / raw=单文件 / archive=仓库归档 zip
SOURCES = ("auto", "github", "ghproxy", "custom")
SOURCE_LABELS = {
    "auto": "自动（GitHub 与镜像依次尝试）",
    "github": "GitHub 官方",
    "ghproxy": "gh-proxy 镜像",
    "custom": "自定义镜像前缀",
}

# 目录段（任一段命中即跳过）
PROTECTED_DIRS = {
    "data", "dev-data", ".git", ".workbuddy", ".venv", "venv", "node_modules",
    "__pycache__", ".idea", ".vscode", ".pytest_cache",
}
# 精确文件名（小写比较）
PROTECTED_NAMES = {
    "kaogong.db", "users.db", "ai-analysis.json.gz", "keepalive.log",
}
# 后缀（小写比较）
PROTECTED_SUFFIXES = (
    ".pyc", ".pyo", ".log", ".db-wal", ".db-shm", ".db-journal", ".tmp", ".bak",
)

_VER_RE = re.compile(r'name="kg-app-ver"\s+content="([^"]+)"')
_PREVIEW_RE = re.compile(r"preview\.(\d{8})([a-z]*)")
_SEMVER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


class UpdateError(Exception):
    """更新过程中的可读错误（直接面向管理员的提示）。"""


# ---------------------------------------------------------------- 基础工具

def git_blob_sha(data):
    """与 git hash-object 相同的 blob 哈希，用于和仓库归档逐文件比对。"""
    h = hashlib.sha1()
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()


def normalize_rel(raw):
    """把归档内路径规整成安全的相对路径；越界 / 盘符 / 空段一律返回 None。"""
    if not raw:
        return None
    s = str(raw).replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    s = s.lstrip("/")
    if not s:
        return None
    parts = []
    for part in s.split("/"):
        if part in ("", "."):
            continue
        if part == ".." or ":" in part or "\x00" in part:
            return None
        parts.append(part)
    return "/".join(parts) if parts else None


def is_protected(rel):
    """该路径是否属于运行数据 / 缓存，更新时必须跳过。"""
    parts = [p.lower() for p in str(rel or "").replace("\\", "/").split("/") if p]
    if not parts:
        return True
    if any(p in PROTECTED_DIRS for p in parts[:-1]) or parts[-1] in PROTECTED_DIRS:
        return True
    name = parts[-1]
    if name in PROTECTED_NAMES:
        return True
    return name.endswith(PROTECTED_SUFFIXES)


def parse_version(v):
    """把版本号转成可比较的元组；无法识别时返回 None。

    构建号形如 shixizhi-1.0.0-preview.20261230c → (1, "20261230", "c")；
    旧式 semver（1.0.7）→ (0, 1, 0, 7)。
    """
    s = str(v or "")
    m = _PREVIEW_RE.search(s)
    if m:
        return (1, m.group(1), m.group(2))
    m = _SEMVER_RE.search(s)
    if m:
        return (0, int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


def cmp_version(a, b):
    """比较版本：a 比 b 新返回 1，旧返回 -1，相同 0。"""
    pa, pb = parse_version(a), parse_version(b)
    if pa is not None and pb is not None:
        if pa[0] == pb[0]:
            # 构建号按「日期 + 后缀字母」比较：20261230 < 20261230a < 20261230b
            ka = (pa[1], pa[2]) if pa[0] == 1 else pa[1:]
            kb = (pb[1], pb[2]) if pb[0] == 1 else pb[1:]
            return (ka > kb) - (ka < kb)
        # 预览构建号视为比旧 semver 新
        return (pa[0] > pb[0]) - (pa[0] < pb[0])
    sa, sb = str(a or ""), str(b or "")
    return (sa > sb) - (sa < sb)


def read_local_version(home):
    """读本地 static/index.html 的 kg-app-ver（不经过服务端缓存）。"""
    try:
        with open(os.path.join(home, "static", "index.html"), encoding="utf-8") as f:
            m = _VER_RE.search(f.read())
        return m.group(1) if m else "0"
    except Exception:
        return "0"


def _atomic_write(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".upd-tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def _load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save_json(path, data):
    _atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))


def now_iso():
    return time.strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- 配置 / 状态

def default_config():
    return {"source": "auto", "custom_prefix": "", "token": ""}


def load_config(state_dir):
    cfg = default_config()
    raw = _load_json(os.path.join(state_dir, "config.json"), {}) or {}
    if raw.get("source") in SOURCES:
        cfg["source"] = raw["source"]
    cfg["custom_prefix"] = str(raw.get("custom_prefix") or "").strip()
    cfg["token"] = str(raw.get("token") or "").strip()
    return cfg


def save_config(state_dir, cfg):
    clean = {
        "source": cfg.get("source") if cfg.get("source") in SOURCES else "auto",
        "custom_prefix": str(cfg.get("custom_prefix") or "").strip(),
        "token": str(cfg.get("token") or "").strip(),
    }
    _save_json(os.path.join(state_dir, "config.json"), clean)
    return clean


def validate_prefix(prefix):
    """校验并规范化镜像前缀（供配置保存时提前报错）。"""
    return _check_prefix(prefix)


def mask_config(cfg):
    return {
        "source": cfg.get("source") or "auto",
        "custom_prefix": cfg.get("custom_prefix") or "",
        "has_token": bool(cfg.get("token")),
        "sources": [{"id": s, "label": SOURCE_LABELS[s]} for s in SOURCES],
    }


def _check_prefix(prefix):
    """镜像前缀只允许 https；仅本机调试地址允许 http。"""
    p = str(prefix or "").strip()
    if not p:
        raise UpdateError("自定义镜像前缀不能为空（示例：https://gh-proxy.com/）")
    if not p.endswith("/"):
        p += "/"
    u = urllib.parse.urlparse(p)
    host = (u.hostname or "").lower()
    if u.scheme == "https":
        return p
    if u.scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
        return p
    raise UpdateError("自定义镜像前缀必须以 https:// 开头")


# ---------------------------------------------------------------- 更新器

class Updater:
    """一次更新会话：home=程序目录，state_dir=运行数据目录（data/update）。"""

    def __init__(self, home, state_dir, source="auto", custom_prefix="", token="",
                 repo=None, branch=None, timeout=20):
        self.home = os.path.abspath(home)
        self.state_dir = os.path.abspath(state_dir)
        repo = str(repo or os.environ.get("KAOGONG_UPDATE_REPO") or DEFAULT_REPO)
        owner, _, name = repo.partition("/")
        self.owner, self.repo = owner.strip(), name.strip()
        self.branch = str(branch or os.environ.get("KAOGONG_UPDATE_BRANCH") or DEFAULT_BRANCH).strip()
        self.source = source if source in SOURCES else "auto"
        self.custom_prefix = str(custom_prefix or "").strip()
        self.token = str(token or "").strip()
        self.timeout = timeout

    # ---- 源链：按当前设置生成 (api_bases, raw_templates, archive_templates)
    def source_chain(self):
        o, r = self.owner, self.repo
        gh = "https://github.com/%s/%s" % (o, r)
        api = "https://api.github.com"
        raw = "https://raw.githubusercontent.com/%s/%s" % (o, r)
        codeload = "https://codeload.github.com/%s/%s/zip" % (o, r)
        jd = "https://fastly.jsdelivr.net/gh/%s/%s@{ref}/{path}" % (o, r)
        raw_tpl = lambda base: base + "/{ref}/{path}"
        arch_tpl = lambda base: base + "/archive/{ref}.zip"

        if self.source == "custom":
            p = _check_prefix(self.custom_prefix)
            return ([p + api], [raw_tpl(p + raw)], [arch_tpl(p + gh)])

        if self.source == "github":
            return ([api], [raw_tpl(raw)], [codeload + "/{ref}"])

        if self.source == "ghproxy":
            p = "https://gh-proxy.com/"
            return ([p + api], [raw_tpl(p + raw)], [arch_tpl(p + gh)])

        # auto：GitHub 官方 + 常用镜像交替兜底
        return (
            ["https://gh-proxy.com/" + api, api],
            [raw_tpl("https://gh-proxy.com/" + raw),
             raw_tpl("https://ghproxy.net/" + raw),
             raw_tpl(raw), jd],
            [arch_tpl("https://gh-proxy.com/" + gh), codeload + "/{ref}",
             arch_tpl("https://ghproxy.net/" + gh)],
        )

    # ---- HTTP
    def _request(self, url, timeout=None):
        req = urllib.request.Request(url, headers={
            "User-Agent": "Shixizhi-Updater/1.0",
            "Accept": "*/*",
        })
        if self.token and "api.github.com" in url:
            req.add_header("Authorization", "Bearer " + self.token)
        return urllib.request.urlopen(req, timeout=timeout or self.timeout)

    def _api_json(self, path):
        errs = []
        for base in self.source_chain()[0]:
            url = base + path
            try:
                with self._request(url) as resp:
                    raw = resp.read(4 * 1024 * 1024 + 1)
                if len(raw) > 4 * 1024 * 1024:
                    raise UpdateError("响应过大")
                data = json.loads(raw.decode("utf-8"))
                if isinstance(data, dict) and data.get("message") and not data.get("sha"):
                    raise UpdateError(str(data.get("message"))[:120])
                return data
            except Exception as e:
                errs.append("%s → %s" % (urllib.parse.urlparse(url).netloc or url, e))
        raise UpdateError("无法访问 GitHub 接口：" + "；".join(errs))

    # ---- 查询
    def resolve_latest(self):
        """最新提交：{sha, message, date, url, ref}（branch 作为 ref 兜底解析）。"""
        data = self._api_json("/repos/%s/%s/commits/%s?t=%d"
                              % (self.owner, self.repo, urllib.parse.quote(self.branch), int(time.time())))
        sha = str(data.get("sha") or "").strip()
        if not sha:
            raise UpdateError("GitHub 接口未返回提交号")
        commit = data.get("commit") or {}
        message = str(commit.get("message") or "").splitlines()
        return {
            "sha": sha,
            "message": (message[0] if message else "")[:200],
            "date": str((commit.get("author") or {}).get("date") or "")[:19].replace("T", " "),
            "url": data.get("html_url") or "",
        }

    def remote_version(self, ref):
        """读远端 static/index.html 的 kg-app-ver。ref 可以是提交号或分支名。"""
        _, raws, _ = self.source_chain()
        path = urllib.parse.quote("static/index.html")
        errs = []
        for tpl in raws:
            url = tpl.format(ref=urllib.parse.quote(str(ref)), path=path)
            try:
                req = urllib.request.Request(url + ("&" if "?" in url else "?") + "t=%d" % int(time.time()),
                                             headers={"User-Agent": "Shixizhi-Updater/1.0"})
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    html = resp.read(512 * 1024).decode("utf-8", "ignore")
                m = _VER_RE.search(html)
                if not m:
                    raise UpdateError("页面里没有版本号")
                return m.group(1), urllib.parse.urlparse(url).netloc or url
            except Exception as e:
                errs.append("%s → %s" % (urllib.parse.urlparse(url).netloc or url, e))
        raise UpdateError("无法读取仓库版本号：" + "；".join(errs))

    def check(self, current_version, persist=True):
        """检查是否有新版本；结果写入 state.last_check（不含 token）。"""
        state = self._load_state()
        res = {
            "ok": True, "current_version": current_version, "checked_at": now_iso(),
            "has_update": False, "newer_local": False, "latest": None,
            "error": "", "warning": "", "source": self.source,
        }
        info = None
        try:
            info = self.resolve_latest()
        except Exception as e:
            res["warning"] = "提交信息接口不可用（%s），仅按版本号判断" % str(e)[:160]
        ver, used = None, ""
        if info:
            try:
                ver, used = self.remote_version(info["sha"])
            except Exception:
                ver = None
        if ver is None:
            try:
                ref = info["sha"] if info else self.branch
                ver, used = self.remote_version(ref)
            except Exception as e:
                res["ok"] = False
                res["error"] = str(e)[:300]
                if info is None and res["warning"]:
                    res["error"] = res["warning"] + "；" + res["error"]
                if persist:
                    state["last_check"] = res
                    self._save_state(state)
                return res
        res["origin"] = used
        cmp = cmp_version(ver, current_version)
        latest = {"version": ver}
        if info:
            latest.update({"sha": info["sha"], "message": info["message"],
                           "date": info["date"], "url": info.get("url") or ""})
        res["latest"] = latest
        res["has_update"] = bool(cmp > 0)
        res["newer_local"] = bool(cmp < 0)
        known_commit = str(state.get("commit") or "")
        if cmp == 0 and info and known_commit and info["sha"] != known_commit:
            res["has_update"] = True
            res["warning"] = (res["warning"] + "；" if res["warning"] else "") + "仓库有新提交（版本号未变）"
        elif cmp == 0 and info and not known_commit:
            # 首次检查版本一致：把当前提交记为基线，后续可识别同版本号的新提交
            state["commit"] = info["sha"]
            state["version"] = current_version
        if persist:
            state["last_check"] = res
            self._save_state(state)
        return res

    # ---- 状态读写
    def _state_path(self):
        return os.path.join(self.state_dir, "state.json")

    def _manifest_path(self):
        return os.path.join(self.state_dir, "manifest.json.gz")

    def _load_state(self):
        st = _load_json(self._state_path(), {}) or {}
        st.setdefault("backups", [])
        return st

    def _save_state(self, st):
        _save_json(self._state_path(), st)

    def _load_manifest(self):
        """上一版写入的文件清单 {version, files:[rel]}；不存在返回 None。"""
        try:
            with gzip.open(self._manifest_path(), "rt", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _save_manifest(self, version, files):
        payload = json.dumps({"version": version, "files": sorted(files)},
                             ensure_ascii=False).encode("utf-8")
        _atomic_write(self._manifest_path(), gzip.compress(payload, 6))

    def status(self, current_version):
        """给管理页的状态快照（不含 token 明文）。"""
        st = self._load_state()
        cfg = {"source": self.source, "custom_prefix": self.custom_prefix,
               "has_token": bool(self.token), "sources": [{"id": s, "label": SOURCE_LABELS[s]} for s in SOURCES]}
        return {
            "current_version": current_version,
            "config": cfg,
            "state": {
                "version": st.get("version") or current_version,
                "commit": st.get("commit") or "",
                "updated_at": st.get("updated_at") or "",
                "backups": st.get("backups") or [],
            },
            "last_check": st.get("last_check") or None,
        }

    # ---- 本地文件比对
    def _local_blob(self, rel, cache):
        if rel in cache:
            return cache[rel]
        path = os.path.join(self.home, *rel.split("/"))
        val = None
        try:
            if os.path.isfile(path) and not os.path.islink(path):
                size = os.path.getsize(path)
                h = hashlib.sha1()
                h.update(b"blob %d\0" % size)
                with open(path, "rb") as f:
                    for chunk in iter(lambda: f.read(1024 * 1024), b""):
                        h.update(chunk)
                val = h.hexdigest()
        except Exception:
            val = None
        cache[rel] = val
        return val

    # ---- 下载归档
    def _download_archive(self, ref, dest_path, progress_cb):
        _, _, archives = self.source_chain()
        errs = []
        for tpl in archives:
            url = tpl.format(ref=urllib.parse.quote(str(ref)))
            try:
                if progress_cb:
                    progress_cb("download", 4, "连接更新源…", {})
                with self._request(url, timeout=max(self.timeout, 30)) as resp, open(dest_path, "wb") as f:
                    total = int(resp.headers.get("Content-Length") or 0)
                    got, last_t, last_report = 0, time.time(), 0.0
                    while True:
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        got += len(chunk)
                        now = time.time()
                        if progress_cb and now - last_report > 0.3:
                            last_report = now
                            pct = 4 + int(58 * got / total) if total else 5
                            msg = "下载更新包 %.1f MB%s" % (
                                got / 1048576.0, (" / %.1f MB" % (total / 1048576.0)) if total else "")
                            progress_cb("download", pct, msg, {"downloaded": got, "total": total})
                    if total and got < total:
                        raise UpdateError("下载不完整（%d/%d 字节）" % (got, total))
                    if got == 0:
                        raise UpdateError("下载内容为空")
                # 文件已关闭、缓冲已落盘后再校验 zip 头
                if not zipfile.is_zipfile(dest_path):
                    raise UpdateError("下载内容不是有效的 zip 归档")
                if progress_cb:
                    progress_cb("download", 62, "更新包下载完成 %.1f MB" % (got / 1048576.0),
                                {"downloaded": got, "total": total})
                return url
            except Exception as e:
                errs.append("%s → %s" % (urllib.parse.urlparse(url).netloc or url, str(e)[:120]))
                try:
                    if os.path.exists(dest_path):
                        os.remove(dest_path)
                except Exception:
                    pass
        raise UpdateError("下载更新包失败（已尝试 %d 个源）：%s" % (len(archives), "；".join(errs)))

    # ---- 应用更新
    def apply(self, force=False, progress=None):
        """下载并应用最新版本；返回摘要。失败会自动回滚已改动的文件。"""
        report = progress or (lambda phase, pct, msg, extra=None: None)
        os.makedirs(self.state_dir, exist_ok=True)
        state = self._load_state()
        cur_ver = read_local_version(self.home)

        report("resolve", 1, "读取仓库最新版本…")
        info = self.resolve_latest()
        ref = info["sha"]
        remote_ver, _used = self.remote_version(ref)
        cmp = cmp_version(remote_ver, cur_ver)
        if cmp < 0 and not force:
            raise UpdateError("仓库版本 %s 低于本机 %s（可能是尚未发布的本地改动）；如确实要覆盖请用强制更新"
                              % (remote_ver, cur_ver))
        if cmp == 0 and not force:
            known = str(state.get("commit") or "")
            if not known or known == ref:
                raise UpdateError("当前已是最新版本（%s）" % cur_ver)

        tmp_dir = os.path.join(self.state_dir, "tmp")
        os.makedirs(tmp_dir, exist_ok=True)
        zip_path = os.path.join(tmp_dir, "update-%d.zip" % int(time.time() * 1000))
        try:
            report("download", 4, "准备下载更新包…")
            self._download_archive(ref, zip_path, report)
            return self._apply_zip(zip_path, info, remote_ver, cur_ver, force, report)
        finally:
            try:
                if os.path.exists(zip_path):
                    os.remove(zip_path)
            except Exception:
                pass

    def _apply_zip(self, zip_path, info, remote_ver, cur_ver, force, report):
        state = self._load_state()
        old_manifest = self._load_manifest()
        backup_id = time.strftime("%Y%m%d-%H%M%S") + "_" + re.sub(r"[^0-9A-Za-z._-]", "", cur_ver)[-24:]
        backup_dir = os.path.join(self.state_dir, "backups", backup_id)
        files_backup = os.path.join(backup_dir, "files")
        meta = {
            "id": backup_id, "from_version": cur_ver, "to_version": remote_ver,
            "from_commit": state.get("commit") or "", "to_commit": info.get("sha") or "",
            "created_at": now_iso(), "files": [], "added": [], "removed": [],
        }
        os.makedirs(files_backup, exist_ok=True)

        def backup_old(rel):
            src = os.path.join(self.home, *rel.split("/"))
            if not os.path.isfile(src):
                return False
            dst = os.path.join(files_backup, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            return True

        try:
            with zipfile.ZipFile(zip_path) as zf:
                infos = [i for i in zf.infolist() if not i.is_dir()]
                if not infos:
                    raise UpdateError("更新包为空")
                root = infos[0].filename.split("/", 1)[0] + "/"
                if "/" not in infos[0].filename:
                    root = ""   # 归档没有统一根目录
                total = len(infos)
                report("compare", 64, "校验并比对 %d 个文件…" % total)
                new_manifest, to_write, unsafe, skipped = {}, [], 0, 0
                local_cache = {}
                for i, zi in enumerate(infos):
                    name = zi.filename
                    if root:
                        if not name.startswith(root):
                            continue
                        name = name[len(root):]
                    rel = normalize_rel(name)
                    if not rel:
                        unsafe += 1
                        continue
                    if is_protected(rel):
                        skipped += 1
                        continue
                    if zi.file_size > 256 * 1024 * 1024:
                        raise UpdateError("更新包内文件过大：%s" % rel)
                    data = zf.read(zi)
                    sha = git_blob_sha(data)
                    new_manifest[rel] = sha
                    if self._local_blob(rel, local_cache) != sha:
                        to_write.append((rel, zi))
                    if i % 300 == 0:
                        report("compare", 64 + int(12 * i / max(1, total)),
                               "校验文件 %d / %d" % (i + 1, total))
                # 写盘：只写有差异的文件；覆盖前先备份旧文件
                changed = added = removed = 0
                for k, (rel, zi) in enumerate(to_write):
                    dest = os.path.join(self.home, *rel.split("/"))
                    existed = os.path.isfile(dest)
                    if existed and backup_old(rel):
                        meta["files"].append(rel)
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    data = zf.read(zi)
                    tmp = dest + ".upd-tmp"
                    with open(tmp, "wb") as f:
                        f.write(data)
                    os.replace(tmp, dest)
                    if rel.endswith(".sh"):
                        try:
                            os.chmod(dest, 0o755)
                        except Exception:
                            pass
                    if existed:
                        changed += 1
                    else:
                        added += 1
                        meta["added"].append(rel)
                    if k % 20 == 0 or k == len(to_write) - 1:
                        report("apply", 76 + int(14 * (k + 1) / max(1, len(to_write))),
                               "写入文件 %d / %d" % (k + 1, len(to_write)))
                if not to_write:
                    report("apply", 90, "文件无差异，仅更新版本记录")
                # 删除：只删上一版清单里有、新归档里已不存在的路径（首次更新不删）
                if old_manifest and isinstance(old_manifest.get("files"), list):
                    for rel in old_manifest["files"]:
                        if rel in new_manifest or is_protected(rel):
                            continue
                        dest = os.path.join(self.home, *rel.split("/"))
                        if not os.path.isfile(dest):
                            continue
                        if backup_old(rel):
                            meta["files"].append(rel)
                        os.remove(dest)
                        meta["removed"].append(rel)
                        removed += 1

            # 校验结果：版本号一致 + server.py 可编译
            report("verify", 92, "校验更新结果…")
            ver_now = read_local_version(self.home)
            if ver_now != remote_ver:
                raise UpdateError("更新后版本号 %s 与目标 %s 不一致" % (ver_now, remote_ver))
            srv = os.path.join(self.home, "server.py")
            if os.path.isfile(srv):
                with open(srv, encoding="utf-8") as f:
                    compile(f.read(), "server.py", "exec")
            if "static/index.html" not in new_manifest:
                raise UpdateError("更新包缺少 static/index.html")

            # 落盘：备份元数据、清单、状态
            if old_manifest is not None and os.path.exists(self._manifest_path()):
                try:
                    shutil.copy2(self._manifest_path(), os.path.join(backup_dir, "manifest.json.gz"))
                except Exception:
                    pass
            self._save_json_plain(os.path.join(backup_dir, "meta.json"), meta)
            self._save_manifest(remote_ver, list(new_manifest))
            state["version"] = remote_ver
            state["commit"] = info.get("sha") or ""
            state["updated_at"] = now_iso()
            state["last_backup"] = backup_id
            entry = {"id": backup_id, "from_version": cur_ver, "to_version": remote_ver,
                     "created_at": meta["created_at"], "changed": changed,
                     "added": added, "removed": removed}
            state["backups"] = [entry] + [b for b in (state.get("backups") or []) if b.get("id") != backup_id]
            # 清理多余备份目录（保留最近 3 份）
            keep = [b.get("id") for b in state["backups"][:3]]
            state["backups"] = state["backups"][:3]
            bdir_root = os.path.join(self.state_dir, "backups")
            for name in os.listdir(bdir_root) if os.path.isdir(bdir_root) else []:
                if name not in keep:
                    shutil.rmtree(os.path.join(bdir_root, name), ignore_errors=True)
            self._save_state(state)
            report("done", 100, "更新完成：%s → %s（修改 %d · 新增 %d · 删除 %d）"
                   % (cur_ver, remote_ver, changed, added, removed),
                   {"changed": changed, "added": added, "removed": removed,
                    "protected_skipped": skipped, "unsafe_skipped": unsafe})
            return {"ok": True, "from_version": cur_ver, "to_version": remote_ver,
                    "commit": info.get("sha") or "", "changed": changed, "added": added,
                    "removed": removed, "protected_skipped": skipped, "backup": backup_id}
        except Exception as e:
            # 失败回滚：把已备份的旧文件写回，删掉本次新增的文件
            try:
                self._restore_from_backup(files_backup, meta)
            except Exception:
                pass
            msg = str(e) if isinstance(e, UpdateError) else ("%s: %s" % (type(e).__name__, e))
            if not isinstance(e, UpdateError) or "自动回滚" not in msg:
                raise UpdateError(msg + "（已自动回滚本次改动）")
            raise

    @staticmethod
    def _save_json_plain(path, data):
        _atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))

    def _restore_from_backup(self, files_backup, meta):
        home = self.home
        for rel in meta.get("added") or []:
            dest = os.path.join(home, *rel.split("/"))
            try:
                if os.path.isfile(dest):
                    os.remove(dest)
            except Exception:
                pass
        for rel in meta.get("files") or []:
            src = os.path.join(files_backup, *rel.split("/"))
            if os.path.isfile(src):
                dest = os.path.join(home, *rel.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copy2(src, dest)

    # ---- 回滚
    def rollback(self, backup_id=None, progress=None):
        """把上一份备份的原文件写回（即回到更新前的版本）。"""
        report = progress or (lambda phase, pct, msg, extra=None: None)
        state = self._load_state()
        backups = state.get("backups") or []
        if not backups:
            raise UpdateError("没有可回滚的备份（尚未通过本功能更新过，或备份已清理）")
        entry = None
        if backup_id:
            entry = next((b for b in backups if b.get("id") == backup_id), None)
        else:
            entry = backups[0]
        if not entry:
            raise UpdateError("找不到指定备份")
        bid = entry["id"]
        if os.path.basename(bid) != bid:
            raise UpdateError("备份编号无效")
        backup_dir = os.path.join(self.state_dir, "backups", bid)
        meta = _load_json(os.path.join(backup_dir, "meta.json"), None)
        if not meta:
            raise UpdateError("备份元数据缺失，无法回滚")
        files_backup = os.path.join(backup_dir, "files")
        report("rollback", 15, "正在回滚到 %s…" % meta.get("from_version", "上一版本"))
        # 先备份「当前（新）文件」不是必须的：回滚即放弃新版本
        self._restore_from_backup(files_backup, meta)
        report("rollback", 70, "恢复文件 %d 个" % (len(meta.get("files") or []) + len(meta.get("removed") or [])))
        # 还原清单
        old_manifest = os.path.join(backup_dir, "manifest.json.gz")
        try:
            if os.path.exists(old_manifest):
                shutil.copy2(old_manifest, self._manifest_path())
            elif os.path.exists(self._manifest_path()):
                os.remove(self._manifest_path())
        except Exception:
            pass
        ver_now = read_local_version(self.home)
        if ver_now != meta.get("from_version"):
            raise UpdateError("回滚后版本号 %s 与备份记录 %s 不一致" % (ver_now, meta.get("from_version")))
        state["version"] = meta.get("from_version")
        state["commit"] = meta.get("from_commit") or ""
        state["updated_at"] = now_iso()
        state["backups"] = [b for b in backups if b.get("id") != bid]
        state["last_backup"] = (state["backups"][0]["id"] if state["backups"] else "")
        self._save_state(state)
        report("done", 100, "已回滚到 %s" % meta.get("from_version"), {})
        return {"ok": True, "version": ver_now, "removed_backup": bid}
