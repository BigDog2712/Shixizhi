#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# Modified for Shixizhi: 本项目早期参考 GongkaoNaoku，现已围绕多端学习与复习持续独立演进。
# 保留 Apache-2.0 修改声明；当前代码架构与功能实现以本仓库为准。
# 原项目以 Apache License 2.0 授权；题库与配图不在该许可范围内，见 NOTICE。
"""考公间隔重复系统 - 零依赖后端 (Python 标准库)
启动:  python server.py    然后浏览器打开 http://127.0.0.1:8300
"""
import os, re, sys, json, gzip, shutil, sqlite3, datetime, mimetypes, urllib.parse, threading, email.utils, hashlib, secrets, time, base64, subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from tools.migration import sm2
from tools.migration import migrate_v2
from tools.update import updater as update_mod
import paper_import

# ---------- 多用户（纯本地身份标识，最多 3 个账号） ----------
DEFAULT_UID = "u1"
MAX_USERS = 3

VAULT_ROOT = os.environ.get("KAOGONG_VAULT") or os.path.abspath(os.path.join(HERE, "..", "kaogongzhentizhengliu-main"))
DB_PATH = os.path.join(HERE, "kaogong.db")          # 题库（只读，ATTACH 为 qdb）
USERS_DB_PATH = (os.path.abspath(os.environ["KAOGONG_USER_DB"]) if os.environ.get("KAOGONG_USER_DB")
                 else os.path.join(HERE, "data", "users.db"))   # 线上固定 data/users.db；本地开发用 KAOGONG_USER_DB 指到 dev-data/

def _prepare_user_db():
    """用户库与「源码目录」分离，避免发布时把本地开发库传上去覆盖线上真实账号。

    发布是把整个项目目录打包上传（**不看 .gitignore**），所以只要用户库躺在项目里，
    每次上线都会用本地那份覆盖线上，线上新注册的账号与学习记录就全没了
    —— 这就是 v1.4.0 线上事故的根因（先发生在根目录 users.db，后又发生在 data/）。
    现在约定：
      · 线上（不带环境变量）= data/users.db，本地开发不写这个目录，因此永远不会被上传覆盖；
      · 本地开发用 KAOGONG_USER_DB 指到 dev-data/users.db（启动脚本已设好）；
      · 首次启动若只有根目录旧 users.db，则一次性迁移到当前数据文件（幂等）。
    """
    d = os.path.dirname(USERS_DB_PATH)
    if d:
        os.makedirs(d, exist_ok=True)
    legacy = os.path.join(HERE, "users.db")
    if os.path.abspath(legacy) == USERS_DB_PATH:
        return
    if os.path.exists(USERS_DB_PATH):
        # 两份并存（历史遗留：data/ 曾被误上传过）：以最近写入的那份为准，
        # 避免旧快照盖掉正在使用的新库；被淘汰的那份归档到 backups/，
        # 不再留在项目目录里——否则哪天 data/users.db 被删，它又会"复活"成线上库。
        if os.path.exists(legacy) and os.path.getsize(legacy) > 0:
            if os.path.getmtime(legacy) > os.path.getmtime(USERS_DB_PATH):
                shutil.copy2(legacy, USERS_DB_PATH)
                print(f"[db] 根目录 users.db 更新，已同步到 {USERS_DB_PATH}")
            else:
                try:
                    bkdir = os.path.join(os.path.dirname(USERS_DB_PATH), "backups")
                    os.makedirs(bkdir, exist_ok=True)
                    bk = os.path.join(bkdir, "legacy-%s.db" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
                    shutil.move(legacy, bk)
                    print(f"[db] 已归档历史用户库: {bk}")
                except Exception as e:
                    print("[db] 归档历史用户库失败:", e)
        return
    if os.path.exists(legacy) and os.path.getsize(legacy) > 0:
        shutil.copy2(legacy, USERS_DB_PATH)
        print(f"[db] 用户库已迁移到独立数据文件: {USERS_DB_PATH}")

_prepare_user_db()

# ---------- SQLite 快照（只存服务端，不再有自定义路径） ----------
# 目录结构（相对用户库所在目录）：
#   backups/kaogong-<实例标识>/users-YYYYMMDD-HHMMSS-xxxxxx[-tag].db   全库快照（管理员）
#   backups/kaogong-<实例标识>/accounts/<uid>/account-YYYYMMDD.json    单账号快照（个人云端）
# 备份一律留在服务端（部署机上就是"云端"），需要本机副本时用页面上的「下载」。
# 旧版本留下的「管理员备份根目录 / 个人备份目录」设置已废弃，升级时由
# _migrate_backup_layout() 把散落的快照收归这里，然后删掉这些设置。
BACKUP_DIR = os.path.join(os.path.dirname(USERS_DB_PATH), "backups")
BACKUP_KEEP = 7                 # 全库快照留 7 份，够回溯一周
ACCOUNT_SNAPSHOT_KEEP = 1       # 个人云端快照只留最新 1 份（用户明确要求只保存一份）
_BACKUP_LOCK = threading.RLock()

SNAPSHOT_TAG_LABEL = {"daily": "每日自动", "manual": "手动创建", "import": "导入前保护",
                      "prerestore": "恢复前保护", "prebaseline": "清库前保护"}


def _safe_uid(uid):
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(uid))[:80]


def _backup_instance_dir():
    identity = hashlib.sha256(os.path.realpath(USERS_DB_PATH).encode("utf-8")).hexdigest()[:12]
    return os.path.join(BACKUP_DIR, "kaogong-" + identity)


def _account_folder(uid):
    return os.path.join(_backup_instance_dir(), "accounts", _safe_uid(uid))


def _snapshot_label(name):
    m = re.search(r"-([a-z]+)\.db$", name)
    return SNAPSHOT_TAG_LABEL.get(m.group(1), "") if m else ""


def _prune_snapshots(folder, prefix="users-"):
    """只保留最近 BACKUP_KEEP 份；恢复前/清库前保护快照不参与淘汰，避免救急时被自动删掉。"""
    try:
        names = os.listdir(folder)
    except OSError:
        return
    files = sorted((os.path.join(folder, f) for f in names
                    if f.startswith(prefix) and f.endswith(".db") and os.path.isfile(os.path.join(folder, f))
                    and not re.search(r"-(prerestore|prebaseline)\.db$", f)),
                   key=os.path.getmtime, reverse=True)
    for old in files[BACKUP_KEEP:]:
        try:
            os.remove(old)
        except OSError as e:
            print("[backup] 清理旧快照失败:", e)


def _prune_account_folder(folder):
    """单账号快照只留最新一份：新快照写好后，旧日期的自动删掉。"""
    try:
        names = os.listdir(folder)
    except OSError:
        return
    files = sorted((os.path.join(folder, f) for f in names
                    if re.fullmatch(r"account-\d{8}\.json", f) and os.path.isfile(os.path.join(folder, f))),
                   key=os.path.getmtime, reverse=True)
    for old in files[ACCOUNT_SNAPSHOT_KEEP:]:
        try:
            os.remove(old)
        except OSError as e:
            print("[backup] 清理旧账号快照失败:", e)


def _snapshot_user_db(tag=""):
    """对用户库做一致性快照，写入服务端备份目录并校验完整性。

    返回快照绝对路径；失败返回 None —— 调用方必须把 None 当失败处理，
    绝不静默当作"已备份"（备份做没做成功，用户有权知道）。
    """
    if not os.path.exists(USERS_DB_PATH) or os.path.getsize(USERS_DB_PATH) == 0:
        return None
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    name = "users-%s-%s%s.db" % (stamp, secrets.token_hex(3), ("-" + tag) if tag else "")
    folder = _backup_instance_dir()
    dst = os.path.join(folder, name)
    try:
        with _BACKUP_LOCK:
            os.makedirs(folder, exist_ok=True)
            source = sqlite3.connect(USERS_DB_PATH, timeout=30)
            try:
                target = sqlite3.connect(dst, timeout=30)
                try:
                    source.backup(target)
                    target.commit()
                finally:
                    target.close()
            finally:
                source.close()
            check = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(os.path.abspath(dst)), uri=True)
            try:
                if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("快照完整性校验失败: " + dst)
            finally:
                check.close()
            _prune_snapshots(folder)
        print("[backup] 全库快照:", dst)
        return dst
    except Exception as e:
        print("[backup] 快照失败:", e)
        try:
            if os.path.exists(dst):
                os.remove(dst)      # 半截文件比没有更危险：清掉，等下次重试
        except OSError:
            pass
        return None


def _snapshot_one_account(uid, snapshot_date=None, prune=True):
    """把某个账号的学习数据导出成一份 JSON 快照，存进服务端（个人云端备份）。

    每个账号只保留最新一份（当天重复保存直接覆盖）；按账号目录严格隔离，
    别人既看不到也下载不到。
    """
    folder = _account_folder(uid)
    date_name = "account-%s.json" % (snapshot_date or datetime.datetime.now().strftime("%Y%m%d"))
    target = os.path.join(folder, date_name)
    connection = sqlite3.connect(USERS_DB_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    specs = {
        "srs": "SELECT qid,status,ease,interval,repetitions,lapses,due,last_review,correct,wrong,wb_status,wb_streak,last_choice,ans_streak FROM srs WHERE user_id=?",
        "reviews": "SELECT qid,grade,ts,interval_before,interval_after,ease,timeout FROM reviews WHERE user_id=?",
        "notes": "SELECT qid,text,updated FROM notes WHERE user_id=?",
        "favorites": "SELECT qid,added FROM favorites WHERE user_id=?",
        "doubt": "SELECT qid,status,note,updated FROM doubt_status WHERE user_id=?",
        "discarded": "SELECT qid,ts FROM discarded WHERE uid=?",
        "exam": "SELECT title,total,correct,score,duration,ts FROM exam_history WHERE user_id=?",
        "study_time": "SELECT day,ms FROM study_time WHERE uid=?",
    }
    try:
        connection.execute("BEGIN")
        data = {"format": "kaogong-backup-v1", "exported": now(), "user": {"id": uid}, "errors": []}
        for key, sql in specs.items():
            try:
                data[key] = [dict(row) for row in connection.execute(sql, (uid,)).fetchall()]
            except sqlite3.OperationalError:
                data[key] = []
        data["counts"] = {key: len(data.get(key, [])) for key in specs}
    finally:
        connection.close()
    try:
        with _BACKUP_LOCK:
            os.makedirs(folder, exist_ok=True)
            tmp = target + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, target)      # 原子替换：中途失败不会留下半截 JSON
            if prune:
                _prune_account_folder(folder)
        return target
    except Exception as e:
        print("[backup] 账号快照失败:", e)
        return None


def _snapshot_all_accounts(snapshot_date=None):
    """给所有账号各留一份当天快照；已有则跳过（幂等，重启后补做不会重复堆积）。"""
    day = snapshot_date or datetime.date.today().strftime("%Y%m%d")
    try:
        ids = [row[0] for row in db().execute("SELECT id FROM users ORDER BY id")]
    except Exception as e:
        print("[backup] 读取账号列表失败:", e)
        return 0
    created = 0
    for uid in ids:
        if os.path.isfile(os.path.join(_account_folder(uid), "account-%s.json" % day)):
            continue
        if _snapshot_one_account(uid, snapshot_date=day):
            created += 1
    return created


def _daily_backup():
    """每天一份：全库快照 + 每个账号的 JSON 快照。

    用 settings.last_daily_snapshot 记日期而不是靠"看到跨天"，所以服务在 0 点
    停机/重启也没关系——起来后发现当天还没有，就立刻补一张。
    """
    key = datetime.date.today().strftime("%Y-%m-%d")
    result = {"full": None, "accounts": 0, "created": False}
    if get_setting("last_daily_snapshot") != key:
        full = _snapshot_user_db(tag="daily")
        if not full:
            result["error"] = "全库快照失败"
            return result
        set_setting("last_daily_snapshot", key)
        db().commit()
        result.update(full=full, created=True)
    result["accounts"] = _snapshot_all_accounts()
    return result


def _backup_loop():
    """每 60 秒检查当天快照是否存在；缺失就补做，失败继续重试（备份失败不能只打一行日志了事）。"""
    while True:
        try:
            borrow()
            try:
                r = _daily_backup()
            finally:
                unborrow()
            if r.get("error"):
                print("[backup] 每日快照未完成，60 秒后重试:", r["error"])
        except Exception as e:
            print("[backup] 每日快照异常:", e)
        time.sleep(60)


def _import_legacy_snapshots(root, only_uid=None):
    """把旧版本写在别处的快照拷进统一目录（拷不搬：外部目录归用户自己处置）。"""
    if not root or not os.path.isdir(root):
        return 0
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        if dirpath[len(root):].count(os.sep) > 4:
            dirnames[:] = []
            continue
        for name in filenames:
            src = os.path.join(dirpath, name)
            if name.startswith("users-") and name.endswith(".db"):
                dst = os.path.join(_backup_instance_dir(), name)
            elif re.fullmatch(r"account-\d{8}\.json", name):
                uid = os.path.basename(dirpath)
                if only_uid and _safe_uid(only_uid) != uid:
                    continue
                dst = os.path.join(_backup_instance_dir(), "accounts", uid, name)
            else:
                continue
            if os.path.exists(dst):
                continue
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
                count += 1
            except OSError as e:
                print("[backup] 收编历史快照失败:", src, e)
    return count


def _migrate_backup_layout():
    """一次性整理：历史散落的快照统一收归服务端目录，并清掉已废弃的路径设置。

    v1.6 及更早版本支持「管理员备份根目录」「个人备份目录」，于是快照可能散落在
    任意路径，页面上还各有一套配置。现在备份只存服务端：把那些文件搬/拷进来，
    免得升级后老备份变成看不见、也恢复不了的孤儿。
    """
    instance = _backup_instance_dir()
    moved = 0
    try:
        os.makedirs(os.path.join(instance, "accounts"), exist_ok=True)
        # 早期版本直接把快照放在 backups/ 根下
        for name in os.listdir(BACKUP_DIR):
            full = os.path.join(BACKUP_DIR, name)
            if name.startswith("users-") and name.endswith(".db") and os.path.isfile(full):
                dst = os.path.join(instance, name)
                if not os.path.exists(dst):
                    shutil.move(full, dst)
                    moved += 1
        # 或放在 backups/accounts/<uid>/ 下
        for dirpath, dirnames, filenames in os.walk(os.path.join(BACKUP_DIR, "accounts")):
            for name in filenames:
                if not re.fullmatch(r"account-\d{8}\.json", name):
                    continue
                uid = os.path.basename(dirpath)
                dst = os.path.join(instance, "accounts", uid, name)
                if not os.path.exists(dst):
                    try:
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        shutil.move(os.path.join(dirpath, name), dst)
                        moved += 1
                    except OSError as e:
                        print("[backup] 归档历史账号快照失败:", e)
    except OSError as e:
        print("[backup] 创建备份目录失败:", e)
        return
    # 旧的自定义路径
    legacy_roots = []
    admin_path = (get_setting("backup_local_path", "") or "").strip()
    if admin_path:
        legacy_roots.append((os.path.abspath(os.path.expanduser(admin_path)), None))
    try:
        rows = db().execute("SELECT uid, value FROM user_settings WHERE key='personal_backup_path'").fetchall()
    except Exception:
        rows = []
    for row in rows:
        path = (row["value"] or "").strip()
        if path:
            legacy_roots.append((os.path.abspath(os.path.expanduser(path)), row["uid"]))
    for root, only_uid in legacy_roots:
        moved += _import_legacy_snapshots(root, only_uid)
    if admin_path or rows:
        with _LOCK:
            db().execute("DELETE FROM settings WHERE key='backup_local_path'")
            db().execute("DELETE FROM user_settings WHERE key='personal_backup_path'")
            db().commit()
        print("[backup] 已废弃备份路径设置，收归快照 %d 份" % moved)
    for folder in (instance, os.path.join(instance, "accounts")):
        if not os.path.isdir(folder):
            continue
        if folder == instance:
            _prune_snapshots(folder)
            continue
        for uid in os.listdir(folder):
            _prune_account_folder(os.path.join(folder, uid))


# 图片优先读本目录内的自包含副本（WebP），没有再回退到原题库
_LOCAL_IMG = os.path.join(HERE, "90-图片")
IMG_ROOT = _LOCAL_IMG if os.path.isdir(_LOCAL_IMG) else os.path.join(VAULT_ROOT, "90-图片")
STATIC = os.path.join(HERE, "static")
OPS_DIR = os.path.join(HERE, "ops")          # 运营面板静态页（与用户端完全分离）


def _is_within_directory(path, directory):
    """Return whether the resolved path is directory itself or one of its descendants."""
    root = os.path.realpath(directory)
    target = os.path.realpath(path)
    try:
        return os.path.commonpath((root, target)) == root
    except ValueError:  # Different drives on Windows cannot share a common path.
        return False
PORT = int(os.environ.get("PORT") or os.environ.get("KAOGONG_PORT") or "8300")
mimetypes.add_type("image/webp", ".webp")

_Q_TOTAL = None               # 题库总题数缓存
_LOCK = threading.RLock()      # 进程内写串行：绝不让两条连接同时写 users.db

# ---------- 应用自更新（管理页一键拉取 GitHub 最新版本） ----------
# 运行数据放在用户库同级目录（线上 data/update、本地 dev-data/update）：不随仓库发布，
# 也不会被更新覆盖（更新器跳过 data/ 与 dev-data/）。
UPDATE_DIR = os.path.join(os.path.dirname(USERS_DB_PATH) or HERE, "update")
_UPDATE_JOB_LOCK = threading.Lock()
_UPDATE_JOB = {"running": False}


def _update_engine():
    """按已保存的配置构造更新器（每次现读配置，保存后立即生效）。"""
    cfg = update_mod.load_config(UPDATE_DIR)
    return update_mod.Updater(HERE, UPDATE_DIR, **cfg)


def _update_cfg_from_payload(payload):
    """把管理页提交的源设置并入已存配置并落盘；token 留空表示保持原值。"""
    cfg = update_mod.load_config(UPDATE_DIR)
    changed = False
    if payload.get("source") in update_mod.SOURCES and payload.get("source") != cfg["source"]:
        cfg["source"] = payload["source"]
        changed = True
    if "custom_prefix" in payload:
        v = str(payload.get("custom_prefix") or "").strip()
        if v != cfg["custom_prefix"]:
            cfg["custom_prefix"] = v
            changed = True
    # 注意：payload["token"] 是本站登录令牌（全局 POST 自动附带），GitHub Token 用独立字段 gh_token
    if payload.get("clear_gh_token"):
        if cfg["token"]:
            cfg["token"] = ""
            changed = True
    elif payload.get("gh_token"):
        v = str(payload.get("gh_token")).strip()
        if v != cfg["token"]:
            cfg["token"] = v
            changed = True
    if cfg["source"] == "custom":
        cfg["custom_prefix"] = update_mod.validate_prefix(cfg["custom_prefix"])
    if changed:
        update_mod.save_config(UPDATE_DIR, cfg)
    return cfg


def _update_job_snapshot():
    with _UPDATE_JOB_LOCK:
        return json.loads(json.dumps(_UPDATE_JOB, ensure_ascii=False))


def _update_job_push(phase, percent, message, extra=None):
    with _UPDATE_JOB_LOCK:
        _UPDATE_JOB["phase"] = phase
        _UPDATE_JOB["percent"] = max(0, min(100, int(percent)))
        if message:
            _UPDATE_JOB["message"] = message
            logs = _UPDATE_JOB.setdefault("logs", [])
            if not logs or logs[-1] != message:
                logs.append(message)
                del logs[:-40]
        if extra and isinstance(extra, dict):
            _UPDATE_JOB.setdefault("extra", {}).update(extra)


def _update_job_start(kind, force=False):
    """启动后台更新/回滚任务；已有任务在跑返回 False。"""
    global _UPDATE_JOB
    with _UPDATE_JOB_LOCK:
        if _UPDATE_JOB.get("running"):
            return False
        _UPDATE_JOB = {
            "running": True, "kind": kind, "phase": "start", "percent": 0,
            "message": "准备中…", "logs": [], "error": "", "result": None,
            "restarting": False, "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": "",
        }
    threading.Thread(target=_update_job_run, args=(kind, force), daemon=True).start()
    return True


def _update_job_run(kind, force):
    global _UPDATE_JOB
    try:
        eng = _update_engine()
        if kind == "apply":
            result = eng.apply(force=force, progress=_update_job_push)
        else:
            result = eng.rollback(progress=_update_job_push)
        with _UPDATE_JOB_LOCK:
            _UPDATE_JOB["result"] = result
            _UPDATE_JOB["percent"] = 100
        if os.environ.get("KAOGONG_UPDATE_NO_RESTART") == "1":
            _update_job_push("done", 100, "任务完成（当前环境已禁止自动重启，请手动重启服务生效）")
            with _UPDATE_JOB_LOCK:
                _UPDATE_JOB["running"] = False
                _UPDATE_JOB["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            return
        _update_job_push("restarting", 100, "文件已就绪，正在重启服务…")
        with _UPDATE_JOB_LOCK:
            _UPDATE_JOB["restarting"] = True
        _restart_soon(1.2)
    except Exception as e:
        msg = str(e) if isinstance(e, update_mod.UpdateError) else ("%s: %s" % (type(e).__name__, e))
        _update_job_push("error", 0, "失败：" + msg)
        with _UPDATE_JOB_LOCK:
            _UPDATE_JOB["error"] = msg
            _UPDATE_JOB["running"] = False
            _UPDATE_JOB["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")


_RESTART_REQUESTED = False
_SERVER = None


def _restart_soon(delay=1.0):
    """延时停掉 HTTP 循环，由 main() 原地重启进程（DAO 已写完数据，不丢状态）。"""
    global _RESTART_REQUESTED
    _RESTART_REQUESTED = True

    def _kick():
        time.sleep(delay)
        srv = _SERVER
        try:
            if srv is not None:
                srv.shutdown()
        except Exception as e:
            print("[update] 停止服务失败：%s" % e)

    threading.Thread(target=_kick, daemon=True).start()


def _reexec_server():
    """重启用新代码：POSIX 用 execv 保留进程；Windows 另起进程后退出。"""
    argv = [sys.executable, os.path.abspath(__file__)] + sys.argv[1:]
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    if os.name == "nt":
        subprocess.Popen(argv, cwd=HERE, close_fds=True)
        os._exit(0)
    os.execv(sys.executable, argv)
_conn_local = threading.local()  # 当前请求借到的那条连接

def _new_conn():
    # timeout / busy_timeout 都放到 30s：外部（备份、sqlite3 命令行、另一实例）短暂占锁时
    # 宁可等一等，也不要把 "database is locked" 直接甩给用户
    c = sqlite3.connect(USERS_DB_PATH, timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=30000")
    # ATTACH 必须在事务外（此刻刚 connect，无未决事务）；不支持参数绑定，' 需双写转义
    c.execute("ATTACH DATABASE '%s' AS qdb" % DB_PATH.replace("'", "''"))
    return c

class _Conn:
    """一条连接的生命周期：借出 → 用 → 关掉。
    用一条新建、用完即关，换来两件事：线程之间绝不共用同一条 SQLite 连接
    （之前所有线程共用一条，交叉提交/读未提交事务正是 locked 的放大器），
    且任何异常都不会把半截事务留在进程里把库锁死。"""
    def __enter__(self):
        self._c = _new_conn()
        _conn_local.c = self._c   # 临时借用也挂到线程上：db() 后续取用不会拿到已关闭的连接
        return self._c
    def __exit__(self, et, ev, tb):
        c, self._c = self._c, None
        if c is None:
            return False
        try:
            if c.in_transaction:
                c.rollback()
        finally:
            c.close()
        if getattr(_conn_local, "c", None) is c:
            _conn_local.c = None
        return False

def db():
    """主连接 = 用户库 users.db；题库 kaogong.db 以别名 qdb ATTACH 进来。
    题库表一律写 qdb.questions 等带前缀引用；跨库 JOIN/事务由 SQLite 主日志保证。"""
    t = getattr(_conn_local, "c", None)
    if t is None:   # 未显式借用（启动校验等）→ 临时一条，语句级自动提交
        with _Conn() as c:
            return c
    return t

def borrow():
    """一个请求内复用同一条连接（含事务）。"""
    ctx = _Conn()
    _conn_local.c = ctx.__enter__()
    return ctx

def unborrow():
    c = getattr(_conn_local, "c", None)
    if c is not None:
        _conn_local.c = None
        try:
            if c.in_transaction:
                c.rollback()
        finally:
            c.close()

class read_tx:
    """把几条 SELECT 圈进同一个读事务，拿到同一时刻的快照。

    没有它时，「组状态」和「逐题作答」是两条独立语句：一个人在交卷、另一个人在回溯页刷新，
    就可能读到「组已结束、逐题还是旧的」这种混合状态。SQLite 的读事务在 BEGIN 后
    第一次 SELECT 时建立快照，直到 commit 都看到同一份数据；期间写请求会等这几十毫秒
    （busy_timeout 30s），换来读出去的数字自洽。
    只包住要一致的查询，解析卡片等重活放在事务外，别把写请求堵太久。
    """

    def __enter__(self):
        c = db()
        self.c = c
        self.started = False
        if not c.in_transaction:       # 已经在事务里（调用方自己开的）就沿用，不嵌套
            c.execute("BEGIN")
            self.started = True
        return c

    def __exit__(self, et, ev, tb):
        if not self.started:
            return False
        try:
            if et is None:
                self.c.commit()
            else:
                self.c.rollback()
        except Exception:
            pass
        return False


def today():
    return datetime.date.today().isoformat()

def now():
    return datetime.datetime.now().isoformat(timespec="seconds")

def done_by_day(uid, since=None):
    """按天统计「完成题数」，全站统一口径（总览 / 今日回溯 / 热力图 / 打卡 / 陪伴者看板）。

    一次判分算一题：practice_items 里 graded_at 非空的那些行，按逐题判分日期归到某天。
    同一道题在不同组里各做一次就算两题——这样和「今日回溯」里逐组的 已答 N 题 逐行对得上
    （旧口径用 reviews 的 COUNT(DISTINCT qid)，同一题重做会被并成一题，所以永远对不上）。
    丢弃掉的题（dropped=1）不计入。

    分组功能上线前的旧作答没有 practice_items，退回到 reviews 里那些「当天不在任何组内」的记录，
    历史热力图才不会一上线就被清零。
    """
    w1 = " AND date(CASE WHEN gp.mode='exam' THEN COALESCE(NULLIF(it.answered_at,''),it.graded_at) ELSE it.graded_at END)>=?" if since else ""
    w2 = " AND date(r.ts)>=?" if since else ""
    args = [uid] + ([since] if since else []) + [uid] + ([since] if since else []) + [uid]
    rows = q_all(f"""
        SELECT d, SUM(n) n FROM (
            SELECT date(CASE WHEN gp.mode='exam' THEN COALESCE(NULLIF(it.answered_at,''),it.graded_at)
                             ELSE it.graded_at END) d, COUNT(*) n
              FROM practice_items it JOIN practice_groups gp ON gp.gid=it.gid
             WHERE gp.uid=? AND it.graded_at IS NOT NULL AND IFNULL(it.dropped,0)=0
               AND (gp.mode<>'exam' OR TRIM(IFNULL(it.choice,''))<>''){w1}
             GROUP BY d
            UNION ALL
            SELECT date(r.ts) d, COUNT(*) n FROM reviews r
             WHERE r.user_id=?{w2}
               AND NOT EXISTS (SELECT 1 FROM practice_items it JOIN practice_groups gp ON gp.gid=it.gid
                                WHERE gp.uid=? AND it.qid=r.qid AND it.graded_at IS NOT NULL
                                  AND date(CASE WHEN gp.mode='exam'
                                                THEN COALESCE(NULLIF(it.answered_at,''),it.graded_at)
                                                ELSE it.graded_at END)=date(r.ts)
                                  AND (gp.mode<>'exam' OR TRIM(IFNULL(it.choice,''))<>''))
             GROUP BY d
        ) GROUP BY d""", tuple(args))
    return {r["d"]: int(r["n"] or 0) for r in rows if r["d"]}


# 学习时长重算口径（2026-11-25 用户确认）：
#     学习时长 = 逐题作答用时 + 看解析用时（与当天原值取较大者，只补漏记、不改小）
# · answer_ms / review_ms 来自 practice_items.ms（按组的 mode 分到两段）
# · analysis_ms 沿用该天已经记下的解析时长
# 组长计时器 practice_groups.total_ms 会把锁屏 / 挂机时间算进去（实测有一组 13.5 分钟的时间
# 跨度记出了 49 分钟），所以它只作为回溯里的组内参考，不再参与统计。
STUDY_RECALC_KEY = "study_recalc_v20261125"
# 「没作答却进了复习」的一次性清理：2026-11-30 那份整卷留下的 121 道空题
PURGE_UNTOUCHED_KEY = "purge_untouched_v20261202"


def recalc_study_time(uid=None, dry=False):
    """按练习明细重建 study_time（见上面的口径）。dry=True 只算不写。

    没有逐题用时的日期（旧版没记 per-item ms、或只看了解析）整行跳过，绝不清零。
    """
    rows = q_all("""SELECT gp.uid uid, date(gp.started) day,
                           SUM(CASE WHEN gp.mode='review' THEN IFNULL(it.ms,0) ELSE 0 END) rev_ms,
                           SUM(CASE WHEN gp.mode='review' THEN 0 ELSE IFNULL(it.ms,0) END) ans_ms
                    FROM practice_groups gp
                    LEFT JOIN practice_items it
                           ON it.gid=gp.gid AND IFNULL(it.dropped,0)=0 AND it.graded_at IS NOT NULL
                    WHERE (? IS NULL OR gp.uid=?)
                    GROUP BY gp.uid, date(gp.started)""", (uid, uid))
    names = {r["id"]: r["username"] for r in q_all("SELECT id,username FROM users")}
    before_total = after_total = 0
    changed, preview, stat_rows = 0, [], []
    for r in rows:
        u, day = r["uid"], r["day"]
        if not u or not day:
            continue
        rev, ans = int(r["rev_ms"] or 0), int(r["ans_ms"] or 0)
        if ans + rev <= 0:
            continue
        old = q_one("SELECT ms, IFNULL(analysis_ms,0) an FROM study_time WHERE uid=? AND day=?",
                    (u, day)) or {}
        an = int(old.get("an") or 0)
        # 取「原值」与「作答 + 解析」的较大者：只补漏记，绝不把任何一天改小
        # （早期版本的解析时长没进 parts，按明细算会低于原值，那不是漏记而是缺数据）
        ms = max(int(old.get("ms") or 0), ans + rev + an)
        before_total += int(old.get("ms") or 0)
        after_total += ms
        if int(old.get("ms") or 0) != ms:
            changed += 1
        if len(preview) < 40:
            preview.append({"user": names.get(u, u), "day": day,
                            "before_min": round(int(old.get("ms") or 0) / 60000, 1),
                            "after_min": round(ms / 60000, 1),
                            "answer_min": round(ans / 60000, 1),
                            "review_min": round(rev / 60000, 1),
                            "analysis_min": round(an / 60000, 1)})
        stat_rows.append((ms, ans, an, rev, u, day))
    if not dry and stat_rows:
        with _LOCK:
            for ms, ans, an, rev, u, day in stat_rows:
                db().execute("""INSERT INTO study_time(uid,day,ms,answer_ms,analysis_ms,review_ms)
                                VALUES(?,?,?,?,?,?)
                                ON CONFLICT(uid,day) DO UPDATE SET
                                  ms=excluded.ms, answer_ms=excluded.answer_ms,
                                  analysis_ms=excluded.analysis_ms, review_ms=excluded.review_ms""",
                             (u, day, ms, ans, an, rev))
            db().commit()
    return {"ok": True, "dry": bool(dry), "rows": len(stat_rows), "changed": changed,
            "before_ms": before_total, "after_ms": after_total, "preview": preview}


AI_SNAPSHOT = os.path.join(HERE, "ai-analysis.json.gz")


def ensure_ai_analysis():
    """题库结构化解析（questions.ai_json）自愈。

    背景：ai_json 是 v1.12.0 才加的列，只随本地题库与应用发布，不入 GitHub 的
    分卷（分卷保持上游原样）。于是「重新用 tools/db/assemble_db.py 合库 → 覆盖 kaogong.db」
    就会把 1.5 万条结构化解析整片抹掉，页面上就是「AI 解析没了」的倒退。

    这里只做两件事：缺列就补列；整库一条都没有时，从随包的
    ai-analysis.json.gz 一次性灌回去。已有数据一律不动。
    """
    if not os.path.exists(DB_PATH):
        return
    need_col = False
    try:
        c = sqlite3.connect(DB_PATH, timeout=30)
        try:
            cols = {r[1] for r in c.execute("PRAGMA table_info(questions)")}
            if "ai_json" not in cols:
                need_col = True
                for col in ("ai_json", "ai_model", "ai_at"):
                    if col not in cols:
                        c.execute("ALTER TABLE questions ADD COLUMN %s TEXT" % col)
                c.commit()
            filled = c.execute("SELECT COUNT(*) FROM questions WHERE IFNULL(ai_json,'')<>''").fetchone()[0]
        finally:
            c.close()
    except Exception as e:
        print("[ai] 题库列检查失败（不影响启动）:", e)
        return
    if filled or not os.path.exists(AI_SNAPSHOT):
        if need_col:
            print("[ai] 题库已补 ai_json 系列列（暂无解析数据）")
        return
    import gzip
    try:
        with gzip.open(AI_SNAPSHOT, "rb") as f:
            items = json.loads(f.read().decode("utf-8"))
    except Exception as e:
        print("[ai] 解析快照读取失败:", e)
        return
    rows = []
    for it in items:
        qid = str(it.get("qid") or "").strip()
        ai = it.get("ai")
        if qid and isinstance(ai, dict) and ai.get("blocks"):
            rows.append((json.dumps(ai, ensure_ascii=False), "restore", qid))
    if not rows:
        return
    try:
        c = sqlite3.connect(DB_PATH, timeout=60)
        try:
            c.executemany("UPDATE questions SET ai_json=?,ai_model=IFNULL(ai_model,'restore') WHERE qid=?", rows)
            c.commit()
        finally:
            c.close()
        print(f"[ai] 已从快照恢复结构化解析 {len(rows)} 条")
    except Exception as e:
        print("[ai] 解析快照导入失败:", e)


FIX_PATCH = os.path.join(HERE, "qbank-data", "qbank-fixes-20261215.json")
# 补丁允许回写的列（与 apply_qbank_fixes.py 白名单一致：绝不碰 ai_* / source；
# doubt 仅允许「原文 → 空串」清空，补丁里没有别的 doubt 写法）
FIX_FIELDS = ("stem", "options", "answer", "analysis", "material", "material_ref",
              "module", "category", "kadian", "ask_model", "reasoning", "fastest",
              "pitfalls", "mother", "doubt")


def ensure_qbank_fixes():
    """题库复核补丁自愈（幂等）：把 qbank-fixes-20261215.json 的字段修正写回题库。

    背景：人工复核确认的解析笔误/归类错标/材料错配只落在本地库；一旦用
    tools/db/assemble_db.py 重新合库把 kaogong.db 覆盖回上游原样，这些问题会整片复现。
    这里只做一件事：当前值仍等于补丁记录的 old 才写入 new；已等于 new 跳过；
    缺 JSON / 缺库 / 缺行都静默返回。不涉及 ai_json 等 AI 解析列（doubt 只做
    10 道已修正题的 old → 空串清空，其余字段同 apply_qbank_fixes.py 白名单）。
    """
    if not os.path.exists(DB_PATH) or not os.path.exists(FIX_PATCH):
        return
    try:
        with open(FIX_PATCH, encoding="utf-8") as f:
            fixes = json.load(f).get("fixes") or []
        c = sqlite3.connect(DB_PATH, timeout=60)
        try:
            n = 0
            for fx in fixes:
                qid = str(fx.get("qid") or "").strip()
                for field, new in (fx.get("fields") or {}).items():
                    old = (fx.get("old") or {}).get(field)
                    if not qid or field not in FIX_FIELDS or old is None or old == new:
                        continue
                    if field == "doubt" and new != "":
                        continue  # 与 apply_qbank_fixes.py 对称：doubt 只许清空，不许改写
                    row = c.execute("SELECT %s FROM questions WHERE qid=?" % field, (qid,)).fetchone()
                    if row and row[0] == old:
                        n += c.execute("UPDATE questions SET %s=? WHERE qid=?" % field,
                                       (new, qid)).rowcount
            c.commit()
        finally:
            c.close()
        if n:
            print(f"[fix] 题库复核补丁已回写 {n} 处字段修正")
    except Exception as e:
        print("[fix] 题库复核补丁应用失败（不影响启动）:", e)


def purge_untouched_progress(uid=None, dry=True):
    """清掉「从没作答、却已经进了复习计划」的进度。

    来源（2026-11-30 那份行政执法卷就是）：130 题只答了 3 题，交卷时每一题
    都写了 graded_at；之后打开报告页，旧逻辑又按「忘记」把空着的 127 题一并写进
    记忆曲线，于是它们带着 due=次日 出现在待复习里 —— 用户看到的就是
    「复习里有一堆我根本没做过的题」。

    判据四条全中才动，宁可少清不可误清：
      1) srs 不是 new（本来就在复习池里）
      2) practice_items 里没有任何 choice 非空的记录（从来没选过选项）
      3) 没有任何 review 组的作答记录（没真的复习过它）
      4) reviews 里没有 grade>=3（报告页主动自评过 = 用户看过题，保留）
    只回滚「进度」和那笔自动补写的假评分；题目本身、作答组、学习时长都不动。
    另外把 choice 为空那几行的 graded_at 置空，免得「今日已练习」把它们也算进去。
    """
    where = ["s.status<>'new'"]
    args = []
    if uid:
        where.append("s.user_id=?")
        args.append(uid)
    where.append("""NOT EXISTS (SELECT 1 FROM practice_items i
                             WHERE i.qid=s.qid AND i.uid=s.user_id
                               AND IFNULL(i.choice,'')<>'')""")
    where.append("""NOT EXISTS (SELECT 1 FROM practice_items i
                             JOIN practice_groups gp ON gp.gid=i.gid
                            WHERE i.qid=s.qid AND i.uid=s.user_id
                              AND gp.mode='review' AND i.graded_at IS NOT NULL)""")
    where.append("""NOT EXISTS (SELECT 1 FROM reviews r
                             WHERE r.qid=s.qid AND r.user_id=s.user_id
                               AND IFNULL(r.grade,0)>=3)""")
    rows = q_all("SELECT s.qid, s.user_id FROM srs s WHERE " + " AND ".join(where),
                 tuple(args))
    out = {"count": len(rows), "dry": 1 if dry else 0,
           "qids": [r["qid"] for r in rows][:300],
           "users": len({r["user_id"] for r in rows})}
    if dry or not rows:
        return out
    with _LOCK:
        for r in rows:
            qid, u = r["qid"], r["user_id"]
            db().execute("""UPDATE srs SET status='new', ease=2.5, interval=0,
                                   repetitions=0, lapses=0, due=NULL, last_review=NULL,
                                   correct=0, wrong=0, wb_status='active', wb_streak=0,
                                   last_choice=NULL, ans_streak=0
                              WHERE qid=? AND user_id=?""", (qid, u))
            # 只删「批量补写」的那笔：grade<=1，且不属于复习组
            db().execute("""DELETE FROM reviews
                             WHERE qid=? AND user_id=? AND IFNULL(grade,0)<=1
                               AND (IFNULL(gid,'')='' OR gid IN
                                    (SELECT gid FROM practice_groups WHERE mode='exam'))""",
                         (qid, u))
            db().execute("""UPDATE practice_items SET graded_at=NULL
                             WHERE qid=? AND uid=? AND IFNULL(choice,'')=''""", (qid, u))
        # 「近期已做过」清单也要摘掉：这些题从没做过却被记进了排除清单，
        # 只把 srs 回滚成 new 的话它们还是抽不到，用户看到的就是「删了还是见不到题」。
        by_user = {}
        for r in rows:
            by_user.setdefault(r["user_id"], []).append(str(r["qid"]))
        for u, qs in by_user.items():
            try:
                raw = get_user_setting(u, "prefs")
                if not raw:
                    continue
                pf = json.loads(raw) or {}
                seen = [str(x) for x in (pf.get("seen") or [])]
                keep = [x for x in seen if x not in set(qs)]
                if len(keep) != len(seen):
                    pf["seen"] = keep
                    set_user_setting(u, "prefs", json.dumps(pf, ensure_ascii=False))
            except Exception as e:
                print("[review] 清理已做清单失败:", e)
        db().commit()
    return out


def recalc_hard_intervals(uid=None, dry=True):
    """把「上一次评分是困难」的进度按修正后的曲线重算（旧系数 1.2 把困难推得比一般远）。

    只动 srs 的 interval / due，不改 reviews 历史日志，也不碰其它档位：
      · 判据：该题最近一次评分是 grade=3，且按新曲线算出的天数比现存天数短；
      · 回放：用评分前的 repetitions / ease 重算，等价于「当时就用新系数评分」；
      · 到期日：评分日 + 新间隔（不按今天顺延），已过期就让它自然进入待复习。
    dry=True 只出清单不写库。
    """
    rows = q_all("""SELECT s.user_id uid, s.qid qid, s.interval iv, s.repetitions reps,
                           s.ease ease, s.lapses lapses, s.due due,
                           r.ts ts, r.interval_before ib, r.grade g
                      FROM srs s
                      JOIN (SELECT qid, user_id, MAX(ts) mts FROM reviews GROUP BY qid, user_id) mx
                        ON mx.qid = s.qid AND mx.user_id = s.user_id
                      JOIN reviews r ON r.qid = s.qid AND r.user_id = s.user_id AND r.ts = mx.mts
                     WHERE s.status <> 'new'""" + (" AND s.user_id = ?" if uid else ""),
                (uid,) if uid else ())
    cfg_cache = {}
    items = []
    today_s = today()
    for r in rows:
        if int(r["g"] or 0) != 3:
            continue
        u = r["uid"]
        if u not in cfg_cache:
            cfg_cache[u] = (get_user_setting(u, "review_pacing", "std") or "std",
                            review_preferences(u)["intervals"])
        pacing, intervals = cfg_cache[u]
        # reviews.ease 存的是评分后的 ease；困难档会让 ease 掉 0.14，回放前加回去
        pre_ease = float(r["ease"] or 2.5) + 0.14
        pre = {"status": "review", "interval": int(r["ib"] or 0),
               "repetitions": max(0, int(r["reps"] or 1) - 1),
               "ease": pre_ease, "lapses": int(r["lapses"] or 0)}
        new_iv = int(sm2.grade_state(pre, 3, pacing, intervals)["interval"])
        old_iv = int(r["iv"] or 0)
        if new_iv >= old_iv:
            continue
        base = str(r["ts"] or "")[:10]
        try:
            new_due = (datetime.date.fromisoformat(base)
                       + datetime.timedelta(days=max(1, new_iv))).isoformat()
        except ValueError:
            new_due = sm2.add_days(max(1, new_iv))
        items.append({"uid": u, "qid": r["qid"], "old": old_iv, "new": new_iv,
                      "old_due": r["due"], "new_due": new_due,
                      "graded": r["ts"], "overdue": new_due <= today_s})
    items.sort(key=lambda x: -(x["old"] - x["new"]))
    if not dry and items:
        with _LOCK:
            for it in items:
                db().execute("UPDATE srs SET interval=?, due=? WHERE qid=? AND user_id=?",
                             (it["new"], it["new_due"], it["qid"], it["uid"]))
            db().commit()
    return {"dry": bool(dry), "count": len(items),
            "overdue": sum(1 for i in items if i["overdue"]),
            "total_days": sum(i["old"] - i["new"] for i in items),
            "items": items[:60]}


def ensure_purge_untouched():
    """旧版一次性自动清理已停用；保留函数名兼容启动调用。"""
    return


def ensure_study_time_recalc():
    """发版后自动跑一次历史重算（只跑一次，标记写进 settings）。"""
    if get_setting(STUDY_RECALC_KEY) == "1":
        return
    res = recalc_study_time()
    set_setting(STUDY_RECALC_KEY, "1")
    db().commit()
    print(f"[study] 学习时长已按新口径重算：{res['rows']} 个「账号×日期」，"
          f"{res['changed']} 条变化，合计 {round(res['before_ms']/60000)} → "
          f"{round(res['after_ms']/60000)} 分钟")


def answer_flow_sql():
    """统一的「作答流水」子查询：练习分组里的逐题作答 + 分组功能上线前的 reviews 旧记录。

    为什么需要它：边答边对时 /api/grade 会往 reviews 写一条，先答后对时只在 practice_items
    里记 graded_at，reviews 要等复盘自评才写。只读 reviews 就会出现「今日已练习 74、最近作答
    却是三小时前」的错位。这里两侧合并，去重规则与 done_by_day 一致：同一题同一天已经有了
    分组记录，就不再重复计 reviews 那一条。参数顺序固定为 (uid, uid, uid)。
    """
    return """
        SELECT it.graded_at ts, it.qid qid, IFNULL(it.choice,'') choice,
               IFNULL(it.correct,0) correct, IFNULL(it.timeout,0) timeout
          FROM practice_items it JOIN practice_groups gp ON gp.gid=it.gid
         WHERE gp.uid=? AND it.graded_at IS NOT NULL AND IFNULL(it.dropped,0)=0
        UNION ALL
        SELECT r.ts, r.qid, '', CASE WHEN IFNULL(r.grade,0)>=3 THEN 1 ELSE 0 END,
               IFNULL(r.timeout,0)
          FROM reviews r
         WHERE r.user_id=?
           AND NOT EXISTS (SELECT 1 FROM practice_items it2
                             JOIN practice_groups gp2 ON gp2.gid=it2.gid
                            WHERE gp2.uid=? AND it2.qid=r.qid
                              AND date(it2.graded_at)=date(r.ts))
    """


def answer_totals(uid):
    """累计作答题数 / 正确题数（口径同 done_by_day：一次判分算一题）。"""
    r = q_one("SELECT COUNT(*) n, SUM(correct) ok FROM (%s)" % answer_flow_sql(),
              (uid, uid, uid)) or {}
    return int(r.get("n") or 0), int(r.get("ok") or 0)


def answer_recent(uid, limit=40):
    """最近作答流水（含是否写过笔记），供陪伴者看板使用。"""
    limit = max(1, min(200, int(limit or 40)))
    return q_all("""SELECT e.ts, e.qid, e.choice, e.correct, e.timeout,
                           s.id, s.module, s.category, s.stem,
                           CASE WHEN TRIM(IFNULL(nn.text,''))='' THEN 0 ELSE 1 END has_note
                      FROM (%s) e
                      JOIN qdb.questions s ON s.qid=e.qid
                      LEFT JOIN notes nn ON nn.qid=e.qid AND nn.user_id=?
                     ORDER BY e.ts DESC LIMIT ?""" % answer_flow_sql(),
                 (uid, uid, uid, uid, limit))


def choice_history(uid, qid, limit=8):
    """这道题在本账号下历次都选了什么（新 → 旧）。

    只取真正选了选项的记录（复习自评没有选项，不进这里）。数据来自 practice_items，
    即使先答后对里没自评也存在，所以「以前每次选的什么」不会因为没写复习历史而丢失。
    """
    limit = max(1, min(20, int(limit or 8)))
    return q_all("""SELECT IFNULL(it.choice,'') c, it.graded_at ts, IFNULL(it.correct,0) ok, it.gid
                      FROM practice_items it JOIN practice_groups gp ON gp.gid=it.gid
                     WHERE gp.uid=? AND it.qid=? AND TRIM(IFNULL(it.choice,''))<>''
                       AND it.graded_at IS NOT NULL AND IFNULL(it.dropped,0)=0
                     ORDER BY it.graded_at DESC LIMIT ?""", (uid, qid, limit))


_APP_VER = {"v": None, "mtime": None}

def app_ver():
    """当前前端版本号：以 index.html 的 kg-app-ver 为唯一来源。"""
    fp = os.path.join(STATIC, "index.html")
    try:
        mt = os.stat(fp).st_mtime
        if _APP_VER["mtime"] == mt and _APP_VER["v"]:
            return _APP_VER["v"]
        with open(fp, encoding="utf-8") as f:
            m = re.search(r'name="kg-app-ver"\s+content="([^"]+)"', f.read())
        v = m.group(1) if m else "0"
        _APP_VER.update(v=v, mtime=mt)
        return v
    except Exception:
        return _APP_VER["v"] or "0"


def sync_frontend_version():
    """发版时只手改 index.html 的 kg-app-ver，其余版本号自动对齐。

    教训（v1.13.0）：版本号一共散在 5 处——index.html 的 meta、style.css?v=、app.js?v=、
    「强制加载最新版本」链接、以及 app.js 自愈逻辑里的 APP_VER。只改 meta 会让自愈逻辑
    拿着旧 APP_VER 把页面跳回旧地址，用户刷新多少次看到的都还是旧界面（按钮/新功能"没出现"）。
    这里以 meta 为唯一来源，启动时把其余几处改成同一个值，只在真的不一致时才写盘。"""
    v = app_ver()
    if not v or v == "0":
        return
    for fp, pat, rep in (
        (os.path.join(STATIC, "index.html"), r'\?v=[0-9A-Za-z._-]+', "?v=" + v),
        (os.path.join(STATIC, "app.js"), r"const APP_VER = '[^']*'", "const APP_VER = '" + v + "'"),
    ):
        try:
            with open(fp, encoding="utf-8") as f:
                s = f.read()
            s2 = re.sub(pat, rep, s)
            if s2 == s:
                continue
            tmp = fp + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                f.write(s2)
            os.replace(tmp, fp)
            print("[version] 已把 %s 的版本号对齐到 %s" % (os.path.basename(fp), v))
        except Exception as e:
            print("[version] 对齐 %s 失败（忽略）：%s" % (fp, e))

def q_one(sql, args=()):
    r = db().execute(sql, args).fetchone()
    return dict(r) if r else None
def _int(v, d):
    """query 参数安全取整：非数字/空 → 默认值（防 ?size=abc 直接 500）"""
    try:
        return int(v)
    except (TypeError, ValueError):
        return d

def q_all(sql, args=()):
    return [dict(r) for r in db().execute(sql, args).fetchall()]

class Unauthorized(Exception):
    """未登录 / token 失效。由 do_GET / do_POST 统一捕获并返回 401。"""


class Forbidden(Exception):
    """已登录但无权限（如非管理员调用管理员接口）。统一捕获并返回 403。"""


def auth_uid(token):
    """由 token 反查账号 id；无效或缺失返回 None。
    注意：绝不采信客户端传来的 u= 参数，避免越权访问他人数据。
    多设备支持：每个登录会话在 sessions 表各占一行，互不顶掉；
    users.token 仍保留为「最近一次签发」的兼容回落。"""
    tok = (token or "").strip()
    if not tok:
        return None
    r = q_one("SELECT uid FROM sessions WHERE token=?", (tok,))
    if r and r["uid"]:
        return r["uid"]
    r = q_one("SELECT id FROM users WHERE token=? AND IFNULL(token,'')<>''", (tok,))
    return r["id"] if r else None


# ---------- 代看：陪伴者以只读视角查看对方的数据 ----------
# 每个请求线程各自独立，do_GET 进 /api/ 时设置、finally 里清掉，
# 绝不能让上一个请求残留的 uid 串到下一个请求上（线程是复用的）。
_VIEW = threading.local()

# 代看时只开放已审查的只读接口；新路由默认拒绝，避免意外暴露账号或私密数据。
VIEWAS_READ_ALLOW = frozenset({
    "/api/announcement",
    "/api/coach/live",
    "/api/bootstrap",
    "/api/browse",
    "/api/accuracy/v2",
    "/api/discarded",
    "/api/doubts",
    "/api/exam/config",
    "/api/exam/papers",
    "/api/facets",
    "/api/heatmap",
    "/api/idseq",
    "/api/kadian",
    "/api/materials",
    "/api/practice/group",
    "/api/practice/today",
    "/api/question",
    "/api/review/plan",
    "/api/search",
    "/api/stats",
    "/api/stats/module-trend",
    "/api/stats/module-trend-seq",
    "/api/streak",
    "/api/study-time/stat",
    "/api/weak",
    "/api/wrongbook/stats",
})


def viewas_uid():
    """当前请求代看的目标账号；没在代看则为 None。"""
    return getattr(_VIEW, "uid", None)


def viewas_clear():
    _VIEW.uid = None
    _VIEW.me = None


def need_uid(token):
    """解析 token → 账号 id；失败抛 Unauthorized（上层转 401）。

    代看中（陪伴者只读查看对方）直接返回对方 uid：所有读接口据此改查对方数据。
    写接口在 do_POST 一律拒绝，所以不会写到对方账号上。"""
    v = getattr(_VIEW, "uid", None)
    if v:
        return v
    uid = auth_uid(token)
    if not uid:
        raise Unauthorized()
    return uid


def user_role(uid):
    """账号角色（历史遗留列）。陪伴者已融合为普通账号功能，不再据此限制任何写操作。"""
    if not uid:
        return "student"
    r = q_one("SELECT IFNULL(role,'student') role FROM users WHERE id=?", (uid,))
    return (r["role"] if r else "student") or "student"


def is_teacher_token(token):
    """历史接口保留：陪伴者不再只读，此函数仅供旧调用点判断，不再用于拦截。"""
    uid = auth_uid(token)
    return bool(uid) and user_role(uid) == "teacher"


def is_admin(uid):
    """是否为管理员账号（role='admin'）。管理员在普通功能之外，额外拥有
    查看并管理其它账号（改名称/用户名/密码、删除）的权限。"""
    return bool(uid) and user_role(uid) == "admin"


def need_admin(token):
    """解析 token → 管理员账号 id；非管理员抛 Forbidden（上层转 403）。"""
    uid = need_uid(token)
    if not is_admin(uid):
        raise Forbidden()
    return uid


def link_ok(a, b):
    """陪伴关系是双向的：任一方建立后，双方都能看对方情况、也能互相推题。"""
    return bool(q_one("""SELECT 1 FROM teacher_links
                         WHERE (teacher_uid=? AND student_uid=?)
                            OR (teacher_uid=? AND student_uid=?)""", (a, b, b, a)))


def viewas_enter(me, sid):
    """进入代看：对方存在且与我有陪伴关系才生效。返回是否生效。

    注意必须用真实 uid 判断（不能用 need_uid，否则会把自己当成对方再校验一次）。"""
    sid = (sid or "").strip()
    if not sid or not me or sid == me:
        return False
    if not q_one("SELECT 1 FROM users WHERE id=?", (sid,)):
        return False
    if not link_ok(me, sid):
        return False
    _VIEW.uid = sid
    _VIEW.me = me
    return True


# ---------- 陪读"正在答题"的实时状态（进程内存，单进程够用；120 秒没心跳即视为离线） ----------
_LIVE = {}
_LIVE_LOCK = threading.Lock()


def live_put(uid, data):
    with _LIVE_LOCK:
        _LIVE[uid] = dict(data, ts=int(time.time() * 1000))
        if len(_LIVE) > 400:      # 顺手清理一小时前的僵尸条目，别让字典无限涨
            cut = int(time.time() * 1000) - 3600_000
            for k in [k for k, v in _LIVE.items() if (v or {}).get("ts", 0) < cut]:
                _LIVE.pop(k, None)


def live_get(uid):
    with _LIVE_LOCK:
        d = _LIVE.get(uid)
    if not d:
        return None
    out = dict(d)
    out["age_ms"] = int(time.time() * 1000) - int(out.get("ts") or 0)
    # 只有「在答题」且心跳新鲜才算在线：切到别的页面后陪读端会主动报 idle
    out["online"] = out["age_ms"] < 120000 and out.get("status") == "answering"
    return out


def plain_text(h, n=80):
    """题目 HTML → 纯文本摘要（陪伴者的实时看板只需要一小段题干）。"""
    t = re.sub(r"<[^>]+>", " ", h or "")
    t = re.sub(r"\s+", " ", t).strip()
    return t[:n]


def ensure_user(uid):
    """确保账号存在；不存在则按默认名创建。返回用户行。"""
    r = q_one("SELECT * FROM users WHERE id=?", (uid,))
    if not r:
        db().execute("INSERT INTO users(id,name,created) VALUES(?,?,?)",
                     (uid, "用户" + uid[-1], now()))
        db().commit()
        r = q_one("SELECT * FROM users WHERE id=?", (uid,))
    return r


def init_user_srs(uid):
    """新账号初始化。
    只建账号行、不预铺 2.7 万行空白进度：以前注册要写满全库题量，
    在 180 万行的 users.db 上要一两秒且长时间占写锁 —— 既慢又是 locked 的温床。
    现在进度按需生成：取题时 auto_create=1 会给抽到的题建行，
    统计「新题剩余」用总数减已学，不再依赖预铺行。"""
    return 0


def ensure_srs_rows(uid, qids):
    """给指定题补齐空白进度行（已存在的跳过）。抽题/看详情时按需调用，
    一条语句完成、耗时毫秒级，取代过去注册时一次性铺 2.7 万行。"""
    qids = [q for q in (qids or []) if q]
    if not qids:
        return
    vals = ",".join("(?,?,?)" for _ in qids)
    args = []
    for q in qids:
        args += [q, uid, "new"]
    with _LOCK:
        try:
            db().execute("INSERT OR IGNORE INTO srs(qid,user_id,status) VALUES " + vals, args)
            db().commit()
        except Exception:
            db().rollback()
            raise


def learned_qids(uid):
    """该账号已接触过的 qid 集合（有进度行即算）。"""
    return {r["qid"] for r in q_all("SELECT qid FROM srs WHERE user_id=?", (uid,))}


def q_total():
    """题库总题数（进程内缓存，题库是只读的）。"""
    global _Q_TOTAL
    if _Q_TOTAL is None:
        _Q_TOTAL = q_one("SELECT COUNT(*) n FROM qdb.questions")["n"]
    return _Q_TOTAL


# ============ 导入题库（qbanks.json）============
# 合并进 kaogong.db 的导入题库原本只留下 questions.source / path，合并后「这题属于哪个题库、
# 在该题库第几套第几题」就丢了，真题浏览无法按导入题库分类。qbanks.json 由 build_qbanks.py
# 生成（题库 → 自有分类 → 成员 qid），这里只读它，不碰题库本体。
QBANKS_PATH = os.path.join(HERE, "qbank-data", "qbanks.json")
_QBANKS = None            # [{"id","name",...,"groups":[{"key","items":[{"qid","no"}],"n"}]}]
_QBANK_BY_ID = {}
_QBANK_OF_QID = {}        # qid -> {"id","name","group","no"}
_QBANK_ORDER = {}         # bank id -> {qid: 排序下标}


def _chunks(seq, n=400):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _qbank_custom_rows():
    """页面里导入的题库（存在 users.db，跟着备份走）。

    uid 为空＝全体共享；有值＝个人题库，bank_id 里带 `<uid>:` 前缀保证全局唯一。
    """
    try:
        rows = q_all("SELECT bank_id, IFNULL(uid,'') uid, payload FROM qbank_custom ORDER BY created")
    except Exception as e:
        print("[qbank] 读取导入题库失败:", e)
        return []
    out = []
    for r in rows:
        try:
            payload = json.loads(r["payload"])
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict):
            out.append({"id": str(r["bank_id"]), "owner": str(r["uid"] or ""), "payload": payload})
    return out


def _qbank_meta_map():
    try:
        return {str(r["bank_id"]): r for r in q_all("SELECT bank_id, name, intro FROM qbank_meta")}
    except Exception:
        return {}


def _norm_bank(raw):
    """把一份题库定义整理成内部结构；没有可用题集就返回 None。"""
    groups, total = [], 0
    for g in raw.get("groups") or []:
        items = [{"qid": str(x.get("qid") or ""), "no": int(x.get("no") or 0)}
                 for x in (g.get("items") or []) if str(x.get("qid") or "").strip()]
        if not items:
            continue
        for x in items:
            x["group"] = g.get("key") or ""
        groups.append({"key": g.get("key") or "", "n": len(items), "items": items})
        total += len(items)
    if not groups:
        return None
    bid = str(raw.get("id") or "").strip()
    if not bid:
        return None
    return {"id": bid, "name": str(raw.get("name") or bid)[:60],
            "book": str(raw.get("book") or "")[:200],
            "group_label": str(raw.get("group_label") or "题集")[:20],
            "intro": str(raw.get("intro") or "")[:600],
            # owner 为空＝全体共享（qbanks.json 的构建产物、管理员建的公共题库）；
            # 有值＝该账号自己建的个性化题库，别人看不到。
            "owner": str(raw.get("owner") or ""),
            "total": total, "groups": groups}


def load_qbanks():
    """读 qbanks.json + 页面导入的题库；再套上库里的改名与简介。

    题库里已经不存在的题自动剔除（重新合并题库后不会点开 404）。
    """
    global _QBANKS
    banks = []
    try:
        with open(QBANKS_PATH, encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        raw = {"banks": []}
    except Exception as e:
        print("[qbank] qbanks.json 读取失败，按无导入题库运行:", e)
        raw = {"banks": []}
    seen = set()
    custom = []
    for row in _qbank_custom_rows():
        payload = dict(row["payload"])
        payload["id"] = row["id"]          # 内部唯一键（个人题库带 uid 前缀），不信任 payload 里的 id
        payload["owner"] = row["owner"]
        custom.append(payload)
    for b in list(raw.get("banks") or []) + custom:
        bank = _norm_bank(b)
        if not bank or bank["id"] in seen:
            continue
        seen.add(bank["id"])
        banks.append(bank)
    # 题库换过（合并/裁剪）时，qbanks.json 里可能留着已经不存在的 qid。
    # 这里统一剔掉，否则题库页会点开 404，「整库忽略」也会带上一堆幽灵题。
    all_qids = [x["qid"] for bank in banks for g in bank["groups"] for x in g["items"]]
    existing = set()
    try:
        for ch in _chunks(all_qids, 400):
            existing |= {str(r["qid"]) for r in q_all(
                "SELECT qid FROM qdb.questions WHERE qid IN (%s)" % ",".join("?" * len(ch)), tuple(ch))}
    except Exception:
        existing = set(all_qids)
    pruned = []
    for bank in banks:
        groups = []
        for g in bank["groups"]:
            items = [x for x in g["items"] if x["qid"] in existing]
            if items:
                groups.append({"key": g["key"], "n": len(items), "items": items})
        if groups:
            bank["groups"] = groups
            bank["total"] = sum(g["n"] for g in groups)
            pruned.append(bank)
    banks = pruned
    meta = _qbank_meta_map()
    for bank in banks:
        saved = meta.get(bank["id"]) or {}
        if str(saved.get("name") or "").strip():
            bank["name"] = str(saved["name"])[:60]
        bank["intro"] = str(saved.get("intro") or bank.get("intro") or "")[:600]
    _QBANKS = banks
    _QBANK_BY_ID.clear()
    _QBANK_OF_QID.clear()
    _QBANK_ORDER.clear()
    for b in banks:
        _QBANK_BY_ID[b["id"]] = b
        order = {}
        for g in b["groups"]:
            for x in g["items"]:
                if x["qid"] in order:      # 同一题在多个题集里：以第一次出现为准
                    continue
                order[x["qid"]] = len(order)
                _QBANK_OF_QID.setdefault(x["qid"], {"id": b["id"], "name": b["name"],
                                                    "group": g["key"], "no": x["no"],
                                                    "group_label": b["group_label"]})
        _QBANK_ORDER[b["id"]] = order
    if banks:
        print("[qbank] 导入题库 %d 个：%s" % (len(banks), "、".join(
            "%s(%d)" % (b["name"], b["total"]) for b in banks)))
    return banks


def bank_visible(bank, uid=None, admin=False):
    """共享题库对所有人可见；个人题库只对自己的所有者（与管理员）可见。"""
    if not bank:
        return False
    owner = bank.get("owner") or ""
    return not owner or owner == uid or admin


def visible_banks(uid=None, admin=False):
    return [b for b in (_QBANKS or []) if bank_visible(b, uid, admin)]


def qbanks_meta(uid=None, admin=False):
    """给前端的题库清单（不含成员 qid，避免每次登录拖 40KB）。"""
    return [{"id": b["id"], "name": b["name"], "book": b["book"], "total": b["total"],
             "intro": b.get("intro") or "",
             "group_label": b["group_label"],
             "mine": bool(b.get("owner")),
             "groups": [{"key": g["key"], "n": g["n"]} for g in b["groups"]]}
            for b in visible_banks(uid, admin)]


def ignored_qids(uid):
    """这个账号设置为「不进入练习新题」的题目。"""
    try:
        return [str(r["qid"]) for r in q_all("SELECT qid FROM qbank_ignored WHERE uid=?", (uid,))]
    except Exception:
        return []


def ignored_filter(uid, alias="q"):
    """抽新题时排除「已忽略」的题。只作用于练习新题，复习与真题浏览不受影响。"""
    ids = [x for x in ignored_qids(uid) if re.fullmatch(r"\d+", x)]
    if not ids:
        return ""
    col = (alias + ".") if alias else ""
    return " AND %sqid NOT IN (%s)" % (col, ",".join("'%s'" % x for x in ids))


def paper_lock_filter(alias="q"):
    """锁定试卷的题目不参与日常抽新题；整卷作答接口不使用此条件。

    paper_locks 保存在持久化用户库（main），避免更新/重建只读题库 qdb 时丢失设置。
    """
    col = (alias + ".") if alias else ""
    return (f" AND {col}qid NOT IN (SELECT i.qid FROM qdb.paper_items i "
            "JOIN paper_locks l ON l.paper_id=i.paper_id WHERE l.locked=1) "
            f"AND {col}qid NOT IN (SELECT ql.qid FROM qdb.questions ql "
            "JOIN paper_locks l ON l.paper_id=ql.paper WHERE l.locked=1)")


def bank_ids_of(bank):
    """某题库（或某题库的一个题集）的成员 qid，按题库内顺序排好。"""
    if bank not in _QBANK_BY_ID:
        return []
    order = _QBANK_ORDER.get(bank) or {}
    return sorted(order, key=order.get)


def bank_of(qid):
    return _QBANK_OF_QID.get(str(qid or ""))


def qbank_display(qid):
    """导入题库的题没有 kadian/地区/年份，列表与题头用「题集 第 N 题」兜底显示。"""
    bi = bank_of(qid)
    if not bi:
        return ""
    return "%s · %s 第 %d 题" % (bi["name"], bi["group"], bi["no"]) if bi["no"] \
        else "%s · %s" % (bi["name"], bi["group"])


# ============ 云端账号：密码哈希 / token 鉴权 ============
def pw_hash(pw):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, 200000)
    return f"{salt.hex()}$200000${dk.hex()}"


def pw_verify(pw, stored):
    try:
        salt_hex, it, hash_hex = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt_hex), int(it))
        return secrets.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False


def new_token():
    return secrets.token_hex(24)


def cloud_uid(token):
    """由 token 反查云端账号 id（即用户名）；无效返回 None。"""
    if not token:
        return None
    r = q_one("SELECT id FROM cloud_accounts WHERE token=?", (token,))
    return r["id"] if r else None


# ============ 数据导出 / 导入（同步载体，支持本地与云端两套命名空间） ============
def _read_ns(prefix, uid_col, uid):
    """从指定命名空间（本地 srs / 云端 cloud_srs）读取某账号的全量业务数据。
    uid_col 为该命名空间的账号列名（本地为 user_id，云端为 uid）。"""
    return {
        "srs": q_all(f"""SELECT qid,status,ease,interval,repetitions,lapses,due,last_review,
                                correct,wrong,wb_status,wb_streak,last_choice,ans_streak
                         FROM {prefix}srs WHERE {uid_col}=?""", (uid,)),
        "reviews": q_all(f"""SELECT id,qid,grade,ts,interval_before,interval_after,ease,timeout
                           FROM {prefix}reviews WHERE {uid_col}=?""", (uid,)),
        "notes": q_all(f"SELECT qid,text,updated FROM {prefix}notes WHERE {uid_col}=?", (uid,)),
        "favorites": q_all(f"SELECT qid,added FROM {prefix}favorites WHERE {uid_col}=?", (uid,)),
        "doubt_status": q_all(f"SELECT qid,status,note,updated FROM {prefix}doubt_status WHERE {uid_col}=?", (uid,)),
        "exam_history": q_all(f"SELECT id,title,total,correct,score,duration,ts FROM {prefix}exam_history WHERE {uid_col}=?", (uid,)),
    }


def _write_ns(prefix, uid_col, uid, data):
    """把全量业务数据覆盖写入指定命名空间。全量覆盖（个人单用户、最后写入优先）。"""
    if not isinstance(data, dict):
        return
    with _LOCK:
        # 一次性长事务（原来逐表 commit，中途失败会留下半截数据）
        # srs：保留 qid 维度，按账号覆盖
        db().execute(f"DELETE FROM {prefix}srs WHERE {uid_col}=?", (uid,))
        for r in (data.get("srs") or []):
            db().execute(f"""INSERT OR REPLACE INTO {prefix}srs
                (qid,{uid_col},status,ease,interval,repetitions,lapses,due,last_review,
                 correct,wrong,wb_status,wb_streak,last_choice,ans_streak)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (r["qid"], uid, r.get("status", "new"), r.get("ease", 2.5), r.get("interval", 0),
                 r.get("repetitions", 0), r.get("lapses", 0), r.get("due"), r.get("last_review"),
                 r.get("correct", 0), r.get("wrong", 0), r.get("wb_status", "active"),
                 r.get("wb_streak", 0), r.get("last_choice"), r.get("ans_streak", 0)))
        db().execute(f"DELETE FROM {prefix}reviews WHERE {uid_col}=?", (uid,))
        for r in (data.get("reviews") or []):
            db().execute(f"""INSERT OR REPLACE INTO {prefix}reviews
                (id,qid,{uid_col},grade,ts,interval_before,interval_after,ease,timeout)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                (r.get("id"), r.get("qid"), uid, r.get("grade"), r.get("ts"),
                 r.get("interval_before"), r.get("interval_after"), r.get("ease"), r.get("timeout", 0)))
        db().execute(f"DELETE FROM {prefix}notes WHERE {uid_col}=?", (uid,))
        for r in (data.get("notes") or []):
            db().execute(f"INSERT OR REPLACE INTO {prefix}notes(qid,{uid_col},text,updated) VALUES(?,?,?,?)",
                         (r["qid"], uid, r.get("text"), r.get("updated")))
        db().execute(f"DELETE FROM {prefix}favorites WHERE {uid_col}=?", (uid,))
        for r in (data.get("favorites") or []):
            db().execute(f"INSERT OR REPLACE INTO {prefix}favorites(qid,{uid_col},added) VALUES(?,?,?)",
                         (r["qid"], uid, r.get("added")))
        db().execute(f"DELETE FROM {prefix}doubt_status WHERE {uid_col}=?", (uid,))
        for r in (data.get("doubt_status") or []):
            db().execute(f"INSERT OR REPLACE INTO {prefix}doubt_status(qid,{uid_col},status,note,updated) VALUES(?,?,?,?,?)",
                         (r["qid"], uid, r.get("status"), r.get("note"), r.get("updated")))
        db().execute(f"DELETE FROM {prefix}exam_history WHERE {uid_col}=?", (uid,))
        for r in (data.get("exam_history") or []):
            db().execute(f"""INSERT OR REPLACE INTO {prefix}exam_history
                (id,title,total,correct,score,duration,ts,{uid_col}) VALUES(?,?,?,?,?,?,?,?)""",
                (r.get("id"), r.get("title"), r.get("total"), r.get("correct"),
                 r.get("score"), r.get("duration"), r.get("ts"), uid))
        db().commit()


def export_data(uid):
    """导出本地某账号（u1..u3）的全部学习数据。"""
    return _read_ns("", "user_id", uid)


def import_data(uid, data):
    """用 data 覆盖本地某账号的全部学习数据。"""
    _write_ns("", "user_id", uid, data)


def export_cloud(uid):
    """导出云端某账号的全部学习数据。"""
    return _read_ns("cloud_", "uid", uid)


def import_cloud(uid, data):
    """用 data 覆盖云端某账号的全部学习数据。"""
    _write_ns("cloud_", "uid", uid, data)


# ---------- 拆库迁移：旧版混合 kaogong.db → 纯题库 + users.db（一次性，幂等） ----------
USER_TABLES = ("users", "srs", "reviews", "notes", "favorites", "doubt_status", "settings",
               "exam_history", "cloud_accounts", "cloud_meta", "cloud_srs", "cloud_reviews",
               "cloud_notes", "cloud_favorites", "cloud_doubt_status", "cloud_exam_history")


def ensure_split():
    """首次以拆库版启动时自动迁移：把 kaogong.db 里的用户表搬到 users.db。
    单事务跨 ATTACH 库（SQLite 主日志保证原子），失败整体回滚；迁移后主库 VACUUM 收缩。
    不开 WAL——跨库原子性依赖回滚日志的 super-journal。"""
    if os.path.exists(USERS_DB_PATH):
        return  # 已拆分，幂等返回
    src = sqlite3.connect(DB_PATH, timeout=30)
    have = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    src.close()
    if "users" not in have:
        return  # 纯题库 + 全新用户 → ensure_tables 自建空用户库即可
    bak = DB_PATH + ".bak-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    shutil.copy2(DB_PATH, bak)
    print(f"[split] 备份原库 → {bak}")
    dst = sqlite3.connect(USERS_DB_PATH, timeout=30)
    dst.isolation_level = None  # 手动事务
    dst.execute("ATTACH DATABASE '%s' AS old" % DB_PATH.replace("'", "''"))
    try:
        dst.execute("BEGIN")
        for t in USER_TABLES:
            row = dst.execute("SELECT sql FROM old.sqlite_master WHERE type='table' AND name=?",
                              (t,)).fetchone()
            if not row:
                continue
            dst.execute(row[0])  # 原样 DDL 建入 users.db
            cols = ",".join(r[1] for r in dst.execute(f"PRAGMA old.table_info({t})"))
            dst.execute(f"INSERT INTO main.{t}({cols}) SELECT {cols} FROM old.{t}")
            n = dst.execute("SELECT changes()").fetchone()[0]
            print(f"[split] {t}: {n} 行")
        ph = ",".join("?" * len(USER_TABLES))
        for (sql,) in dst.execute("SELECT sql FROM old.sqlite_master WHERE type='index' "
                                  f"AND sql IS NOT NULL AND tbl_name IN ({ph})", USER_TABLES):
            dst.execute(sql)
        for t in USER_TABLES:
            dst.execute(f"DROP TABLE old.{t}")
        dst.execute("COMMIT")
    except Exception as e:
        dst.execute("ROLLBACK")
        dst.close()
        print(f"[split] 迁移失败已回滚（原库与 users.db 均未破坏）: {e}")
        sys.exit(1)
    dst.execute("DETACH DATABASE old")
    dst.close()
    v = sqlite3.connect(DB_PATH, timeout=30)
    v.execute("VACUUM")  # 事务外收缩主库
    v.close()
    print("[split] 题库/用户库拆分完成：kaogong.db(纯题库) + users.db")


def _warm():
    """启动预热：把首页要用的统计和整份 qid 列表先读一遍，让 OS 页缓存兜住冷读。"""
    try:
        q_all("SELECT qid FROM qdb.questions")
        q_all("SELECT module, COUNT(*) n FROM qdb.questions GROUP BY module")
    except Exception as e:
        print("[WARN] 预热失败（不影响服务）:", e)


def ensure_tables():
    migrate_v2.ensure(db())   # v2：多用户隔离 / 错题本字段 / 超时标记（幂等；含缺表兜底）
    db().executescript("""
    CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, name TEXT, created TEXT);
    CREATE TABLE IF NOT EXISTS sessions(
        token TEXT PRIMARY KEY, uid TEXT NOT NULL, created TEXT);
    CREATE TABLE IF NOT EXISTS notes(
        qid TEXT PRIMARY KEY, text TEXT, updated TEXT);
    CREATE TABLE IF NOT EXISTS favorites(
        qid TEXT PRIMARY KEY, added TEXT);
    CREATE TABLE IF NOT EXISTS doubt_status(
        qid TEXT PRIMARY KEY, status TEXT, note TEXT, updated TEXT);
    CREATE TABLE IF NOT EXISTS settings(
        key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS user_settings(
        uid TEXT NOT NULL, key TEXT NOT NULL, value TEXT, PRIMARY KEY(uid,key));
    -- 练习进度快照（多端续做）：换设备接着做的唯一来源。
    -- 只存进度骨架——题号列表 + 每题选了什么 + 本题第几题，题干不进库，
    -- 恢复时按题号重新取（POST /api/session/cards）。整组题干传上去太重：
    -- 复习一组最多 500 道，几百 KB 每答一题上传一次，手机上根本扛不住。
    CREATE TABLE IF NOT EXISTS practice_snapshots(
        uid TEXT NOT NULL, key TEXT NOT NULL, data TEXT, saved_at TEXT,
        PRIMARY KEY(uid, key));
    CREATE TABLE IF NOT EXISTS paper_locks(
        paper_id TEXT PRIMARY KEY, locked INTEGER NOT NULL DEFAULT 0, updated TEXT);
    CREATE TABLE IF NOT EXISTS exam_history(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT, total INT, correct INT, score REAL, duration INT, ts TEXT);
    CREATE TABLE IF NOT EXISTS study_time(
        uid TEXT NOT NULL, day TEXT NOT NULL, ms INTEGER DEFAULT 0,
        PRIMARY KEY(uid, day));
    -- 学习时长的上报流水（只用来去重，不参与统计）。
    -- 弱网下那笔请求可能已经写进 study_time、响应却没回来，前端按设计会连本带利重发；
    -- 没有这张表就会把同一段时间记两次。rid 由前端每次增量生成，重发时保持不变。
    CREATE TABLE IF NOT EXISTS study_credit(
        uid TEXT NOT NULL, rid TEXT NOT NULL, day TEXT, ms INTEGER DEFAULT 0, ts TEXT,
        PRIMARY KEY(uid, rid));
    -- 丢弃的题：练习题里「我不想再做这道」的题，抽题时全部排除；
    -- 记录保留在这里，真题浏览的「已丢弃」列表里随时能找回并恢复。
    CREATE TABLE IF NOT EXISTS discarded(
        uid TEXT NOT NULL, qid TEXT NOT NULL, ts TEXT,
        PRIMARY KEY(uid, qid));
    """)
    if not q_one("SELECT value FROM settings WHERE key='daily_goal'"):
        db().execute("INSERT INTO settings(key,value) VALUES('daily_goal','120')")
    # 每日目标默认值由旧版 20 题调整为 120 题（只迁移一次，用户改过的值不再覆盖）
    if not q_one("SELECT value FROM settings WHERE key='goal_default_v2'"):
        cur = q_one("SELECT value FROM settings WHERE key='daily_goal'")
        if (not cur) or str(cur["value"]).strip() == '20':
            db().execute("INSERT OR REPLACE INTO settings(key,value) VALUES('daily_goal','120')")
        db().execute("INSERT OR REPLACE INTO settings(key,value) VALUES('goal_default_v2','1')")
    db().commit()
    # 游客(匿名)账号标记：anon=1 表示免注册账号，退出时一并清除数据
    try:
        db().execute("ALTER TABLE users ADD COLUMN anon INTEGER DEFAULT 0")
        db().commit()
    except Exception:
        pass
    # ---------- 陪伴者：不再是独立角色，而是普通账号的一个功能 ----------
    # 每个账号可自设 2-8 位「链接码」；别人用「用户名 + 链接码」即可加我为陪伴对象。
    # 保留 role 列兼容旧数据（旧 teacher 账号仍能登录，只是不再是只读角色）。
    try:
        db().execute("ALTER TABLE users ADD COLUMN link_code TEXT DEFAULT ''")
        db().commit()
    except Exception:
        pass
    # 推题：任意习题界面可把题目推给陪伴关系中的另一方（双向）。
    # from_uid/to_uid 是「谁推给谁」，qid 是题库 qid，note 是推题留言，read_ts 为接收方已读时间。
    db().executescript("""
    CREATE TABLE IF NOT EXISTS pushed_questions(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        from_uid TEXT NOT NULL,
        to_uid TEXT NOT NULL,
        qid TEXT NOT NULL,
        note TEXT DEFAULT '',
        ts TEXT,
        read_ts TEXT DEFAULT '');
    """)
    db().execute("CREATE INDEX IF NOT EXISTS idx_push_to ON pushed_questions(to_uid, id)")
    db().execute("CREATE INDEX IF NOT EXISTS idx_push_from ON pushed_questions(from_uid, id)")
    db().commit()
    # ---------- 陪伴者账号（只读督导）：role=teacher 的账号只能看，不能改 ----------
    try:
        db().execute("ALTER TABLE users ADD COLUMN role TEXT DEFAULT 'student'")
        db().commit()
    except Exception:
        pass
    db().executescript("""
    CREATE TABLE IF NOT EXISTS teacher_links(
        teacher_uid TEXT NOT NULL, student_uid TEXT NOT NULL, created TEXT,
        PRIMARY KEY(teacher_uid, student_uid));
    CREATE TABLE IF NOT EXISTS encouragements(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        teacher_uid TEXT NOT NULL,
        student_uid TEXT NOT NULL DEFAULT '*',
        text TEXT, image TEXT, ts TEXT);
    """)
    db().execute("CREATE INDEX IF NOT EXISTS idx_link_teacher ON teacher_links(teacher_uid)")
    db().execute("CREATE INDEX IF NOT EXISTS idx_link_student ON teacher_links(student_uid)")
    db().execute("CREATE INDEX IF NOT EXISTS idx_enc_student ON encouragements(student_uid, id)")
    # ---------- 寄语可回复：一条寄语 = 一个会话线程 ----------
    # parent_id=0 是陪伴者发的根留言，>0 是跟在这条留言下的往来消息；
    # role 记消息作者身份（teacher / student），teacher_uid 始终是「这条线程属于哪位陪伴者」，
    # 陪读的回复也照抄根的 teacher_uid，这样按陪伴者查列表的口径不用改。
    for _col, _ddl in (
        ("parent_id", "ALTER TABLE encouragements ADD COLUMN parent_id INTEGER DEFAULT 0"),
        ("author_uid", "ALTER TABLE encouragements ADD COLUMN author_uid TEXT DEFAULT ''"),
        ("role", "ALTER TABLE encouragements ADD COLUMN role TEXT DEFAULT 'teacher'"),
        ("read_ts", "ALTER TABLE encouragements ADD COLUMN read_ts TEXT DEFAULT ''"),
    ):
        try:
            db().execute(_ddl)
            db().commit()
        except Exception:
            pass
    db().execute("CREATE INDEX IF NOT EXISTS idx_enc_parent ON encouragements(parent_id, id)")
    # ---------- 今日回溯：一次练习 = 一组，逐题记录「对答案那一刻」的选择与正误 ----------
    # practice_groups 记组（模式 / 范围 / 起止时间），practice_items 记组内每题的状态。
    # 先答后对交卷时才判分，因此这里存的是交卷瞬间的选择，之后再怎么复看/自评都不会改它。
    db().executescript("""
    CREATE TABLE IF NOT EXISTS practice_groups(
        gid TEXT PRIMARY KEY,
        uid TEXT NOT NULL,
        mode TEXT,
        answer_mode TEXT,
        title TEXT,
        scope TEXT,
        size INTEGER DEFAULT 0,
        started TEXT,
        ended TEXT,
        total_ms INTEGER DEFAULT 0,
        state TEXT DEFAULT 'open');
    CREATE TABLE IF NOT EXISTS practice_items(
        gid TEXT NOT NULL,
        uid TEXT NOT NULL,
        qid TEXT NOT NULL,
        pos INTEGER DEFAULT 0,
        choice TEXT,
        answer TEXT,
        correct INTEGER DEFAULT 0,
        timeout INTEGER DEFAULT 0,
        ms INTEGER DEFAULT 0,
        graded_at TEXT,
        PRIMARY KEY(gid, qid));
    """)
    db().execute("CREATE INDEX IF NOT EXISTS idx_pg_uid_day ON practice_groups(uid, started)")
    db().execute("CREATE INDEX IF NOT EXISTS idx_pi_gid ON practice_items(gid, pos)")
    db().commit()
    # ---------- 改评用的「上一次评分前」快照 ----------
    # 复习里跳回上一题改掌握程度时，要先把上一次评分整个撤回（含 SM2 状态与错题本计数），
    # 再按新档位重算。这里只留每题最新一次评分前的那份状态，review_id 用来确认「撤的就是那条」。
    db().execute("""CREATE TABLE IF NOT EXISTS grade_undo(
        qid TEXT NOT NULL, user_id TEXT NOT NULL, prev_json TEXT,
        review_id INTEGER DEFAULT 0, ts TEXT, PRIMARY KEY(qid, user_id))""")
    db().commit()
    # ---------- 学习时长拆三段：做题 / 看解析 / 复习 ----------
    # ms 仍是总时长（老版本页面只报总数时全算作做题），三段是它的拆解，用来回答「时间花在哪」。
    for _col, _ddl in (
        ("answer_ms", "ALTER TABLE study_time ADD COLUMN answer_ms INTEGER DEFAULT 0"),
        ("analysis_ms", "ALTER TABLE study_time ADD COLUMN analysis_ms INTEGER DEFAULT 0"),
        ("review_ms", "ALTER TABLE study_time ADD COLUMN review_ms INTEGER DEFAULT 0"),
        # 练习题里被丢弃的行：保留痕迹（回溯里显示「已丢弃」），但不计入任何题数统计
        ("dropped", "ALTER TABLE practice_items ADD COLUMN dropped INTEGER DEFAULT 0"),
        ("answered_at", "ALTER TABLE practice_items ADD COLUMN answered_at TEXT DEFAULT ''"),
    ):
        try:
            db().execute(_ddl)
            db().commit()
        except Exception:
            pass
    # 删整组用：评分时记下「这条 review 是哪一组写下的」，删组时才能精确撤回那一笔。
    # 历史记录这一列为空，删组时退回按时间窗找，仍要过 grade_undo 的校验。
    try:
        db().execute("ALTER TABLE reviews ADD COLUMN gid TEXT DEFAULT ''")
        db().commit()
    except Exception:
        pass
    # 模考记录也记下「这场考试对应哪一组作答」：回溯里删掉整卷记录时，
    # 模考成绩表里的那一行要跟着消失，反之亦然。
    try:
        db().execute("ALTER TABLE exam_history ADD COLUMN gid TEXT DEFAULT ''")
        db().commit()
    except Exception:
        pass
    # ---------- 模拟考试的「整卷」清单（跟着题库走，建在 qdb 里） ----------
    # papers/paper_items 是导入试卷时写下的：这份卷子有哪些题、按什么顺序排。
    # 题库文件只读时会建表失败，模拟考试自动退回「按 questions.paper 聚合」的老口径。
    try:
        db().executescript("""
        CREATE TABLE IF NOT EXISTS qdb.papers(
            id TEXT PRIMARY KEY, name TEXT, exam_type TEXT, year TEXT, region TEXT,
            minutes INTEGER DEFAULT 120, total INTEGER DEFAULT 0,
            source TEXT DEFAULT 'import', created TEXT);
        CREATE TABLE IF NOT EXISTS qdb.paper_items(
            paper_id TEXT NOT NULL, qid TEXT NOT NULL, pos INTEGER DEFAULT 0,
            module TEXT, category TEXT, PRIMARY KEY(paper_id, qid));
        CREATE TABLE IF NOT EXISTS qdb.paper_locks(
            paper_id TEXT PRIMARY KEY, locked INTEGER NOT NULL DEFAULT 0, updated TEXT);
        """)
        db().execute("CREATE INDEX IF NOT EXISTS qdb.idx_paper_items ON paper_items(paper_id, pos)")
        db().commit()
    except Exception:
        pass
    # 兼容旧版本：锁定状态曾写在随题库重建的 qdb 中，首次升级时迁入持久化用户库。
    try:
        db().execute("INSERT OR IGNORE INTO paper_locks(paper_id,locked,updated) "
                     "SELECT paper_id,locked,updated FROM qdb.paper_locks WHERE locked=1")
        db().commit()
    except Exception:
        pass
    # ---------- 题库管理：改名/简介（全局）、忽略题目（按账号）、导入题库（全局） ----------
    # qbank_meta 只存显示层覆盖：qbanks.json 是构建产物，重跑 build_qbanks.py 会覆盖它，
    # 所以「题库叫什么、页面写什么」必须落库，不能回写源文件。
    # qbank_ignored 按账号记：这些题不再进入「练习新题」，但真题浏览与复习照旧。
    db().executescript("""
    CREATE TABLE IF NOT EXISTS qbank_meta(
        bank_id TEXT PRIMARY KEY, name TEXT, intro TEXT, updated TEXT);
    CREATE TABLE IF NOT EXISTS qbank_ignored(
        uid TEXT NOT NULL, bank_id TEXT NOT NULL, qid TEXT NOT NULL,
        ts TEXT, PRIMARY KEY(uid, qid));
    CREATE TABLE IF NOT EXISTS qbank_custom(
        bank_id TEXT PRIMARY KEY, payload TEXT NOT NULL, created TEXT, uid TEXT);
    """)
    # 老库升级：qbank_custom 增加 uid（空＝全体共享，有值＝个人题库）
    try:
        cols = {str(r["name"]) for r in q_all("PRAGMA table_info(qbank_custom)")}
        if "uid" not in cols:
            db().execute("ALTER TABLE qbank_custom ADD COLUMN uid TEXT DEFAULT ''")
            db().commit()
            print("[qbank] qbank_custom 已补 uid 列（个人题库归属）")
    except Exception as e:
        print("[qbank] qbank_custom 升级失败:", e)
    db().execute("CREATE INDEX IF NOT EXISTS idx_qbank_ignored ON qbank_ignored(uid, bank_id)")
    db().commit()
    # ---------- 云端账号体系（与本地纯昵称账号并存，互不影响） ----------
    db().executescript("""
    CREATE TABLE IF NOT EXISTS cloud_accounts(
        id TEXT PRIMARY KEY, username TEXT UNIQUE,
        pw_hash TEXT, token TEXT, created TEXT);
    CREATE TABLE IF NOT EXISTS cloud_meta(uid TEXT PRIMARY KEY, last_sync TEXT);
    CREATE TABLE IF NOT EXISTS cloud_srs(
        qid TEXT NOT NULL, uid TEXT NOT NULL,
        status TEXT DEFAULT 'new', ease REAL DEFAULT 2.5,
        interval INTEGER DEFAULT 0, repetitions INTEGER DEFAULT 0,
        lapses INTEGER DEFAULT 0, due TEXT, last_review TEXT,
        correct INTEGER DEFAULT 0, wrong INTEGER DEFAULT 0,
        wb_status TEXT DEFAULT 'active', wb_streak INTEGER DEFAULT 0,
        last_choice TEXT, ans_streak INTEGER DEFAULT 0, PRIMARY KEY(qid, uid));
    CREATE TABLE IF NOT EXISTS cloud_reviews(
        id INTEGER PRIMARY KEY AUTOINCREMENT, qid TEXT, uid TEXT NOT NULL,
        grade INT, ts TEXT, interval_before INT, interval_after INT, ease REAL,
        timeout INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS cloud_notes(
        qid TEXT NOT NULL, uid TEXT NOT NULL, text TEXT, updated TEXT,
        PRIMARY KEY(qid, uid));
    CREATE TABLE IF NOT EXISTS cloud_favorites(
        qid TEXT NOT NULL, uid TEXT NOT NULL, added TEXT, PRIMARY KEY(qid, uid));
    CREATE TABLE IF NOT EXISTS cloud_doubt_status(
        qid TEXT NOT NULL, uid TEXT NOT NULL, status TEXT, note TEXT, updated TEXT,
        PRIMARY KEY(qid, uid));
    CREATE TABLE IF NOT EXISTS cloud_exam_history(
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, total INT, correct INT,
        score REAL, duration INT, ts TEXT, uid TEXT);
    CREATE INDEX IF NOT EXISTS idx_cloud_srs ON cloud_srs(uid);
    CREATE INDEX IF NOT EXISTS idx_cloud_rev ON cloud_reviews(uid);
    """)
    # 老库升级：cloud_srs 补「客观对错连击」列（CREATE TABLE IF NOT EXISTS 不会给已有表加列）
    try:
        db().execute("ALTER TABLE cloud_srs ADD COLUMN ans_streak INTEGER DEFAULT 0")
        db().commit()
    except Exception:
        pass


# ---------- 管理员唯一：只认库里已有的管理员，绝不自动新建 ----------
# 历史上曾有「一次性基线：清空所有账号、重建 admin/123456」的逻辑：它会凭空多造
# 一个管理员账号，还带着清空线上数据的风险。现在彻底移除：
#   · 不再自动创建管理员账号，也不重置任何人的密码；
#   · 管理员 = 库里 role='admin' 的那个账号，有且仅有一个；
#   · 若库里意外出现多个管理员，保留最早的真实账号（内置 admin 视为旧版本遗留），
#     其余降为普通账号，保证唯一；
#   · 万一一个管理员都没有（例如误删），不造账号，只告警；可用环境变量
#     KAOGONG_PROMOTE_USER=<已存在的用户名> 显式指定一次。
BUILTIN_ADMIN_USERNAME = "admin"


def ensure_single_admin():
    """确保管理员账号唯一、且不由程序凭空创建（幂等，每次启动执行）。"""
    promote = (os.environ.get("KAOGONG_PROMOTE_USER") or "").strip()
    if promote:
        row = q_one("SELECT id FROM users WHERE username=?", (promote,))
        if row:
            with _LOCK:
                db().execute("UPDATE users SET role='student' "
                             "WHERE IFNULL(role,'student')='admin' AND id<>?", (row["id"],))
                db().execute("UPDATE users SET role='admin' WHERE id=?", (row["id"],))
                db().execute("INSERT OR REPLACE INTO settings(key,value) VALUES('admin_uid',?)", (row["id"],))
                db().commit()
            print("[admin] 已按 KAOGONG_PROMOTE_USER 指定唯一管理员:", promote)
        else:
            print("[admin] KAOGONG_PROMOTE_USER 指定的账号不存在:", promote)

    admins = q_all("SELECT id, username, created FROM users "
                   "WHERE IFNULL(role,'student')='admin' ORDER BY IFNULL(created,''), id")
    if not admins:
        print("[admin] 警告：库中没有管理员账号；程序不会自动创建，"
              "如需指定请用 KAOGONG_PROMOTE_USER=<已存在的用户名> 启动一次")
        return
    keeper = next((a for a in admins if (a["username"] or "") != BUILTIN_ADMIN_USERNAME), admins[0])
    with _LOCK:
        if len(admins) > 1:
            db().execute("UPDATE users SET role='student' "
                         "WHERE IFNULL(role,'student')='admin' AND id<>?", (keeper["id"],))
        db().execute("INSERT OR REPLACE INTO settings(key,value) VALUES('admin_uid',?)", (keeper["id"],))
        db().commit()
    if len(admins) > 1:
        extra = "、".join(a["username"] or a["id"] for a in admins if a["id"] != keeper["id"])
        print("[admin] 检测到多个管理员，已保留 %s，其余降为普通账号：%s" % (keeper["username"], extra))
    else:
        print("[admin] 当前管理员：%s（唯一）" % keeper["username"])


def get_setting(key, default=None):
    r = q_one("SELECT value FROM settings WHERE key=?", (key,))
    return r["value"] if r else default


APP_RELEASE_VERSION = app_ver()
APP_RELEASE_NOTES = ("新增：学习或练习中提前交卷时，未作答的题目会自动退回题库，下次练习新题仍可抽到。\n"
"优化：提前交卷后的练习报告、正确率、各模块统计与今日回溯只统计已作答的题目，题数与答题用时都按已答题计算。\n"
"修复：提前交卷时未作答的题仍计入正确率分母、留在本组记录并占着「已做」名单的问题已修复。\n"
"刷新页面即可生效。")


def ensure_release_announcement():
    """代码版本变化时发布一次更新公告；用户已读状态按公告 ID 和 uid 独立保存。"""
    if get_setting("announcement_app_version") == APP_RELEASE_VERSION:
        return
    announcement = {"id": "release-" + APP_RELEASE_VERSION + "-" + secrets.token_hex(4),
                    "title": "应用更新：" + APP_RELEASE_VERSION,
                    "content": APP_RELEASE_NOTES, "updated": now()}
    set_setting("announcement_current", json.dumps(announcement, ensure_ascii=False))
    set_setting("announcement_app_version", APP_RELEASE_VERSION)
    db().commit()
    print("[announcement] 已发布版本更新公告:", APP_RELEASE_VERSION)


def _list_user_snapshots():
    """全库快照列表：只来自服务端备份目录，按时间倒序。"""
    folder = _backup_instance_dir()
    items = []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    for name in names:
        full = os.path.join(folder, name)
        if not (name.startswith("users-") and name.endswith(".db") and os.path.isfile(full)):
            continue
        valid = True
        try:
            check = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(os.path.abspath(full)), uri=True)
            try:
                valid = check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            finally:
                check.close()
        except Exception:
            valid = False
        items.append({"name": name, "size": os.path.getsize(full), "mtime": os.path.getmtime(full),
                      "kind": _snapshot_label(name) or "手动创建", "valid": valid})
    return sorted(items, key=lambda x: x["mtime"], reverse=True)


def _list_account_snapshots(uid):
    """某个账号自己的云端快照；目录按 uid 隔离，天然不含他人数据。"""
    folder = _account_folder(uid)
    items = []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    for name in names:
        full = os.path.join(folder, name)
        if re.fullmatch(r"account-\d{8}\.json", name) and os.path.isfile(full):
            items.append({"name": name, "size": os.path.getsize(full), "mtime": os.path.getmtime(full)})
    return sorted(items, key=lambda x: x["mtime"], reverse=True)


def _drop_account_backups(uid):
    """删除账号时清掉它的云端快照目录；只允许删备份根目录内的路径。"""
    folder = _account_folder(uid)
    instance = os.path.abspath(_backup_instance_dir())
    if not os.path.isdir(folder) or not os.path.abspath(folder).startswith(instance + os.sep):
        return
    try:
        shutil.rmtree(folder)
    except OSError as e:
        print("[backup] 清理账号快照失败:", e)


def set_setting(key, value):
    db().execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, str(value)))


def _delete_account_data(uid):
    _drop_account_backups(uid)   # 账号没了，云端快照也不该继续留在服务器上
    for table, col in (("srs", "user_id"), ("reviews", "user_id"), ("notes", "user_id"),
                       ("favorites", "user_id"), ("doubt_status", "user_id"), ("exam_history", "user_id"),
                       ("practice_items", "uid"), ("practice_groups", "uid"), ("study_time", "uid"),
                       ("grade_undo", "user_id"),
                       ("discarded", "uid"), ("user_settings", "uid"), ("sessions", "uid"),
                       ("practice_snapshots", "uid")):
        db().execute("DELETE FROM %s WHERE %s=?" % (table, col), (uid,))
    db().execute("DELETE FROM teacher_links WHERE teacher_uid=? OR student_uid=?", (uid, uid))
    db().execute("DELETE FROM pushed_questions WHERE from_uid=? OR to_uid=?", (uid, uid))
    db().execute("DELETE FROM encouragements WHERE teacher_uid=? OR student_uid=?", (uid, uid))


def get_user_setting(uid, key, default=None):
    """按账号读取设置，缺省回落到全局默认值（每日目标等必须按账号隔离，否则多账号互相影响）。"""
    r = q_one("SELECT value FROM user_settings WHERE uid=? AND key=?", (uid, key))
    return r["value"] if r else default


def set_user_setting(uid, key, value):
    db().execute("INSERT OR REPLACE INTO user_settings(uid,key,value) VALUES(?,?,?)",
                 (uid, key, str(value)))

WORKSPACE_IMAGE_LIMIT = 240_000  # Max decoded bytes per image.
WORKSPACE_MODES = ("new", "answer", "study", "manual")
WORKSPACE_RATIO = re.compile(r"^([1-9]|[1-3]\d|40):([1-9]|[1-3]\d|40)$")
WORKSPACE_FIELDS = ("today", "today_module", "history", "history_module")
WORKSPACE_MASK_DEFAULT = 78      # 卡片蒙版浓度（%）：越大背景图越淡、文字越清楚
REVIEW_DAILY_LIMIT_DEFAULT = 40
REVIEW_GRADE_INTERVALS_DEFAULT = dict(sm2.DEFAULT_GRADE_INTERVALS)


def review_preferences(uid):
    """个人复习设置：每日复习上限与四档首次间隔天数。"""
    try:
        daily_limit = int(get_user_setting(uid, "review_daily_limit", REVIEW_DAILY_LIMIT_DEFAULT))
    except (TypeError, ValueError):
        daily_limit = REVIEW_DAILY_LIMIT_DEFAULT
    daily_limit = max(0, min(500, daily_limit))
    try:
        saved = json.loads(get_user_setting(uid, "review_grade_intervals", "{}") or "{}")
    except (TypeError, ValueError):
        saved = {}
    intervals = dict(REVIEW_GRADE_INTERVALS_DEFAULT)
    if isinstance(saved, dict):
        for key in intervals:
            try:
                intervals[key] = max(1, min(365, int(saved.get(key, intervals[key]))))
            except (TypeError, ValueError):
                pass
    return {"daily_limit": daily_limit, "intervals": intervals}


def review_interval_table(uid, state, cfg=None, answer=None, streak=0):
    """四档间隔预览（复习档位条上的「N 天后」）。

    必须在每次渲染时现算：卡片是会话开始时抓的，用户可能隔了很久才回来，
    这期间评分、改评、管理员重算都会改变进度。旧版把算好的表塞进卡片一路带着走，
    结果是「已经修好了，界面上还是旧数字」（困难比一般远）。
    cfg 可传入已取好的 (pacing, intervals)，批量时避免重复查库。

    answer/streak 是这门选的客观对错与既有连击：传了就在「本次到期天数」上乘倍率
    （答对拉长、答错缩短），不传（None）等价旧行为，四档数字与过去完全一致。
    返回的是 due_days 而不是 interval —— 用户看到的「N 天后」是下次该复习的时间。
    """
    pacing, intervals = cfg or (get_user_setting(uid, "review_pacing", "std") or "std",
                                review_preferences(uid)["intervals"])
    return {str(grade): sm2.grade_state(state, grade, pacing, intervals,
                                       answer=answer, streak=streak)["due_days"]
            for grade in (1, 3, 4, 5)}


def workspace_image(value):
    if value == "":
        return ""
    if not isinstance(value, str) or len(value) > WORKSPACE_IMAGE_LIMIT * 4 // 3 + 32:
        raise ValueError("图片超出大小限制")
    header, _, payload = value.partition(",")
    signatures = {"data:image/png;base64": b"\x89PNG\r\n\x1a\n",
                  "data:image/jpeg;base64": b"\xff\xd8\xff",
                  "data:image/webp;base64": b"RIFF"}
    try:
        data = base64.b64decode(payload, validate=True)
    except ValueError:
        raise ValueError("图片编码无效") from None
    if (header not in signatures or not data.startswith(signatures[header])
            or (header == "data:image/webp;base64" and data[8:12] != b"WEBP")):
        raise ValueError("请选择 PNG、JPEG 或 WebP 图片")
    if len(data) > WORKSPACE_IMAGE_LIMIT:
        raise ValueError("图片超出大小限制")
    return value


def workspace_preferences(uid, day):
    try:
        saved = json.loads(get_user_setting(uid, "workspace", "{}"))
    except (TypeError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    prefs = {**{"signature": "", "signature_image": "", "background": "", "mode": "new",
                "card_ratio": "16:9", "card_fields": ["today", "history"],
                "card_mask": WORKSPACE_MASK_DEFAULT, "card_text_color": "auto"}, **saved}
    fields = [x for x in (prefs.get("card_fields") or []) if x in WORKSPACE_FIELDS]
    mask = prefs.get("card_mask")
    if type(mask) is not int or not 0 <= mask <= 100:
        mask = WORKSPACE_MASK_DEFAULT
    return {key: prefs[key] for key in ("signature", "signature_image", "background", "mode")} | {
        "card_ratio": prefs.get("card_ratio") if WORKSPACE_RATIO.match(str(prefs.get("card_ratio") or ""))
        else "16:9",
        "card_fields": fields or ["today", "history"],
        "card_mask": mask,
        "card_text_color": prefs.get("card_text_color") if prefs.get("card_text_color") in ("auto", "dark", "light") else "auto",
        "day": day, "minutes": prefs.get("minutes") if prefs.get("day") == day else None,
    }


def resolve_qid(qid_int):
    r = q_one("SELECT qid FROM qdb.questions WHERE id=?", (qid_int,))
    return r["qid"] if r else None


def question_answer(qid_text):
    """取题库里的正确答案（大写去空白）。取不到返回 None。

    用于复习时判「客观对错」：只有客观对错才决定间隔倍率，掌握程度仍由用户自评。
    """
    if not qid_text:
        return None
    try:
        r = q_one("SELECT answer FROM qdb.questions WHERE qid=?", (str(qid_text),))
    except Exception:
        return None
    if not r:
        return None
    ans = (r["answer"] or "").strip().upper()
    return ans or None


def judge_choice(choice, answer):
    """选项 vs 答案 → True(对) / False(错) / None(没作答，不计倍率)。"""
    ch = (choice or "").strip().upper()
    if not ch or not answer:
        return None
    return ch == answer


def discarded_qids(uid):
    """当前账号丢弃过的 qid 列表（qid 是纯数字文本）。"""
    try:
        return [str(r["qid"]) for r in q_all("SELECT qid FROM discarded WHERE uid=?", (uid,))]
    except Exception:
        return []


def discard_filter(uid, alias="q"):
    """抽题时排除丢弃的题。

    qid 全是数字文本，这里直接内联成字面量：省掉占位符与各分支参数顺序的纠缠，
    也让这段条件可以安全拼进任意一条已有 SQL（cond 是纯字符串拼接）。
    alias 传空串即用于没有表别名的查询（FROM qdb.questions 直接写 qid）。
    """
    ids = [x for x in discarded_qids(uid) if re.fullmatch(r"\d+", x)]
    if not ids:
        return ""
    col = (alias + ".") if alias else ""
    return " AND %sqid NOT IN (%s)" % (col, ",".join("'%s'" % x for x in ids))


def srs_live(alias="s"):
    """复习池的唯一口径：这条进度「有记忆状态」且「这道题没被丢弃」。

    丢弃 = 用户明确说「这题我不想再做」，所以它必须同时从三处消失：
    待复习数 / 复习队列 / 掌握度与错题本统计。作答历史（reviews、practice_items）
    一律保留 —— 恢复丢弃后按原来的 due 回到复习池，等于「临时从计划里摘出去」。

    alias 传 srs 在该查询里的别名（srs / s / x）。条件里用 user_id 自关联，
    不额外占用 SQL 占位符，方便直接拼进已有字符串。
    """
    a = alias or "srs"
    # 题库里已经不存在的 qid（题库重建/删题遗留的孤儿进度）也要排除：
    # 它只在 srs 里有记录，待复习/复习计划会统计它，抽题却永远抽不到，
    # 用户看到的就是「待复习 4 题，点进去一道也做不了」。
    return ("{a}.status!='new' "
            "AND EXISTS (SELECT 1 FROM qdb.questions lqq WHERE lqq.qid={a}.qid) "
            "AND NOT EXISTS "
            "(SELECT 1 FROM discarded dsc WHERE dsc.uid={a}.user_id AND dsc.qid={a}.qid)").format(a=a)


def purge_orphan_srs():
    """清理孤儿进度：srs 里有记录，但 qid 在题库（qdb.questions）里已经不存在。

    题库重建/删题后可能留下这种行：它们被待复习计数统计，却永远抽不到题，
    表现为「待复习 4 题、一道也做不了」。只删 srs 行（reviews 历史原样保留），
    并把「近期已做过」里的这些 qid 也摘掉，避免连带影响新题抽取。
    """
    try:
        rows = q_all("""SELECT s.user_id uid, s.qid qid FROM srs s
                        WHERE NOT EXISTS (SELECT 1 FROM qdb.questions q WHERE q.qid=s.qid)""")
    except Exception as e:
        print("[srs] 孤儿进度检查失败:", e)
        return {"count": 0}
    if not rows:
        return {"count": 0}
    by_user = {}
    for r in rows:
        by_user.setdefault(r["uid"], []).append(str(r["qid"]))
    with _LOCK:
        db().execute("""DELETE FROM srs WHERE NOT EXISTS
                        (SELECT 1 FROM qdb.questions q WHERE q.qid=srs.qid)""")
        try:
            db().execute("""DELETE FROM grade_undo WHERE NOT EXISTS
                            (SELECT 1 FROM qdb.questions q WHERE q.qid=grade_undo.qid)""")
        except Exception:
            pass
        for u, qs in by_user.items():
            try:
                raw = get_user_setting(u, "prefs")
                if not raw:
                    continue
                pf = json.loads(raw) or {}
                seen = [str(x) for x in (pf.get("seen") or [])]
                keep = [x for x in seen if x not in set(qs)]
                if len(keep) != len(seen):
                    pf["seen"] = keep
                    set_user_setting(u, "prefs", json.dumps(pf, ensure_ascii=False))
            except Exception as e:
                print("[srs] 清理已做清单失败:", e)
        db().commit()
    print(f"[srs] 已清理孤儿进度 {len(rows)} 条（题目已不在题库）：{by_user}")
    return {"count": len(rows), "users": by_user}


def scrub_snapshot_qid(uid, qid):
    """把已丢弃的 qid 从账号侧练习快照（含其它设备）里摘掉。

    只靠抽题时排除不够：丢弃前已经抽进复习组、并且写进了 practice_snapshots 的题，
    换设备/续做时仍会原样回来，点进去也做不了（已被丢弃）。这里按 qids 剔除并
    把 idx 前移，避免恢复后停在旧题号。
    """
    qid_s = str(qid or "")
    if not qid_s:
        return
    # 快照里存的是题目自增 id（qdb.questions.id），丢弃记录存的是 qid 文本，两个都要认
    targets = {qid_s}
    try:
        qn = q_one("SELECT id FROM qdb.questions WHERE qid=?", (qid_s,))
        if qn and qn["id"] is not None:
            targets.add(str(qn["id"]))
    except Exception:
        pass
    try:
        rows = q_all("SELECT key, data FROM practice_snapshots WHERE uid=?", (uid,))
    except Exception:
        return
    for r in rows:
        try:
            d = json.loads(r["data"] or "{}")
        except Exception:
            continue
        orig = d.get("qids") or []
        if not any(str(x) in targets for x in orig):
            continue
        idx = max(0, _int(d.get("idx"), 0))
        before = sum(1 for x in orig[:idx] if str(x) in targets)
        kept = [x for x in orig if str(x) not in targets]
        if not kept:
            db().execute("DELETE FROM practice_snapshots WHERE uid=? AND key=?", (uid, r["key"]))
            continue
        d["qids"] = kept
        d["qcount"] = len(kept)
        d["idx"] = max(0, min(idx - before, len(kept) - 1))
        raw = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
        db().execute("UPDATE practice_snapshots SET data=? WHERE uid=? AND key=?", (raw, uid, r["key"]))


# 练习阶段对题干/材料做答案剧透清洗，避免直接泄露正确选项字母
_ANS_LEAK_PATTERNS = [
    # 负向断言(?!\s*项)：避免误伤题干设问，如"正确答案为D项的题目有多少道？"
    re.compile(r"正确答案[是为：: ]*[A-F](?!\s*项)"),
    re.compile(r"本题(的)?答案[是为：: ]*[A-F]"),
    re.compile(r"答案选[是为：: ]*[A-F]"),
    re.compile(r"应选[择：: ]*[A-F]"),
    re.compile(r"应当?选[择：: ]*[A-F]"),
    re.compile(r"因此?选[是为：: ]*[A-F]"),
    re.compile(r"故(而)?选[是为：: ]*[A-F]"),
]


def mask_answer_leak(text):
    """把题干/材料里直接点出正确选项的句式替换为占位，避免练习时剧透。
    仅作用于做题阶段(reveal=False)；作答后看解析(reveal=True)保留原文。"""
    if not text:
        return text
    for p in _ANS_LEAK_PATTERNS:
        text = p.sub("【答案已隐藏】", text)
    return text


# ---- 整块泄露剥离：材料里混入的「疑点/官方解析」备注会直接写出"答案X" ----
# Obsidian callout 块：'> [!warning] 标题' 及其后续连续的 '>' 行。
# 用通用 [!类型] 模式匹配（不枚举类型），未来出现任何新 callout 类型都能剥离；
# 只认『> [!xxx]』这一结构，绝不误删材料正文里普通的 '>' 引用句式。
# 对齐上游 v1.4.0：旧写法 `>[^\n]*` 会把任何普通引用块整块删掉；新写法只删带 [!类型] 的
# callout 及其后续连续的 '>' 行（本库覆盖 190 条 callout 材料）。
_LEAK_CALLOUT = re.compile(
    r"^[ \t]*>[ \t]*\[![^\]\n]+\][^\n]*"
    r"(?:\n[ \t]*>[^\n]*)*",
    re.M)
# HTML 引用块
_LEAK_BLOCKQUOTE = re.compile(r"<blockquote\b[\s\S]*?</blockquote>", re.I)
# 行内强解析信号（用于兜底清理不带 callout 标记的裸解析段落）
_LEAK_LINE = re.compile(
    r"(官方解析|疑点|待人工复核|人工复核"
    r"|不影响\s*(正确)?答案|不影响结论|不影响本题"
    r"|与答案\s*[：:]?\s*[A-F]|答案\s*[：:]?\s*[A-F]\s*(无误|一致|不受影响)"
    r"|以\s*[A-F]\s*作答为准|解析笔误|应为笔误|结论\s*无误)")


def strip_leak_blocks(text):
    """剥离材料里混入的解析/疑点备注块（做题阶段调用）。
    这些块形如 '> [!warning] 疑点（官方解析可能有误…）' 并在正文中直接写明"答案B"，
    属于解析范畴，作答前展示等于剧透。看解析(reveal=True)时保留原文。"""
    if not text:
        return text
    s = _LEAK_BLOCKQUOTE.sub("", text)
    s = _LEAK_CALLOUT.sub("", s)          # 覆盖 190 条 callout 材料
    # 兜底：整行含强解析信号的（且不含图片标签）直接剔除，避免裸解析段落残留
    out = []
    for line in s.split("\n"):
        plain = re.sub(r"<[^>]+>", "", line)
        if plain.strip() and not re.search(r"<img|<p>|</p>", line, re.I) \
                and _LEAK_LINE.search(plain):
            continue
        out.append(line)
    s = "\n".join(out)
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    return s


def safe_material(text, mask=True):
    """做题阶段展示材料：先剥离泄露块，再打码残留句式。"""
    if not text:
        return text
    s = strip_leak_blocks(text)
    return mask_answer_leak(s) if mask else s


# ============ 材料错配治理（移植上游 v1.4.0，详见上游 docs/材料关联核查.md） ============
# 背景：material_ref 的粒度是「原卷章节块」，不是「一篇材料」。除资料分析外，各模块的
# 材料关联大量是章节块级噪声（题干本身已是完整语段，材料框纯属干扰甚至剧透）：
#   言语理解 2505 题 → 只挂在 174 个组上（每组 14~35 题），组内混着片段阅读/逻辑填空/
#             语句表达，材料正文与题干零重叠（片段命中 0%）。
#   判断推理 107 题 → 7 组，多数挂的是空材料或类比推理单题；但有一组是
#             "根据所给材料，回答下列问题"的排位题（王莉/李明/丁勇分工），必须显示材料。
#   常识判断 665 题 → 64 组，大组材料与题干无关。
#   数量关系 273 题 / 政治理论 141 题 → 大量单题被挂上"汽车产销"等无关材料。
#   资料分析 3636 题 → 766 组，组内主题高度一致，是唯一有效且必须显示的材料关联。
# 自动识别「材料是否相关」的启发式（疑问词、词汇重叠、题干长度、题号连续）全部验证失败，
# 故改用「材料是否自带组头声明」这一结构特征 + 模块白名单。
# 四个入口（练习 /api/next、模考 mode=exam、详情 /api/question、看解析）统一走 clean_card。
MAT_SHOW_MODULES = ("资料分析",)

# 组头声明：材料开头即声明"这篇材料配哪几道题"。只在正文前 250 字内匹配，
# 避免正文中途偶然出现"阅读下列"被误判。
_MAT_HEADER = re.compile(
    r"(?:阅读下面|阅读以下|阅读这|请阅读|阅读下列|根据所给材料|根据以下材料)"
    r"[^。\n]{0,40}?(?:回答|完成|做)")

# 题干里指代"材料正文"的词。注意**不能**包含"这段文字"——那是片段阅读的固定问法
# （"这段文字意在强调"），指的是题干自身那一段，与材料无关。
_MAT_POINTER = re.compile(
    r"(?:文中|这篇文章|本文|该文|上述文章|文章中|划线|横线|第[一二三四五六七八九十\d]+段|填入文中)")

# 短题干阈值：篇章阅读的小题多是"这篇文章意在说明：""填入横线部分最恰当的一句是："这类。
MAT_SHORT_STEM = 60

# 言语「独立题护栏」题干阈值。
# 言语自带文段的独立题（逻辑填空/片段阅读等）题干往往 >150 字，题干里出现的
# "上面短文中的""这段文字"等指的是题干自身那一段，不是「给定材料」框。
# 护栏：言语 && 题干 >150 字时，_MAT_POINTER 不再作为显示依据（组级联动/明确指代不受影响）。
YUYAN_INDEPENDENT_STEM = 150

# 补回「无组头篇章题」：88531–88538 这类短题干篇章题（"根据文意""这篇文章意在"）材料本身
# 是完整篇章，但材料开头没有组头声明，旧规则不触发而被隐藏。
# 补法：材料含段落编号（①②③…）且题干是篇章内容型问法时，视为真篇章阅读显示。
_PARA_NUM = re.compile(r"[①②③④⑤⑥⑦⑧⑨⑩]")
# 2026-12-16 补：题干直接写「第②段/第④段」也算篇章内容型问法（旧正则只认汉字/阿拉伯数字段号，
# 圈号段号漏判）；「观点 / 是指 / 主要讲的是 / 内容是」同属篇章问法，避免因为没写「意在」被藏掉。
_PARA_STEM = re.compile(
    r"文意|文章|本文|文中|原文|选文|主旨|论述|表述|推断|概括|理解|原因|作用|主要说明|"
    r"意在|强调|观点|是指|主要讲的是|内容是|最后一段|"
    r"第\s*[①②③④⑤⑥⑦⑧⑨⑩一二三四五六七八九十\d]+\s*段")
# 独立题固定问法：命中这些则即便有段落编号也不补（"这段文字"指题干自身，不是材料）。
_PARA_STEM_EXCL = re.compile(
    r"下列句子|填入画横线|依次填入|填入划线|成语使用|语病|歧义|语序|排序|比喻|衔接|"
    r"关联词|没有语病|这段文字意在|这段文字说明|这段文字强调|这段文字主要")

# 题干出现「明确材料指代」时，任何模块都不得隐藏材料——藏掉会让题直接做不了。
# 例如 2022 上海 B 类综合分析 6 道真材料题（题干"结合材料/结合表中所给数据"）。
# 边界：
#   - "上表/下表" 需排除"说明书上表示"这类非表格用法：上表(?!示)，下表要求前面是句读或串首。
#   - 仍不包含"这段文字"（片段阅读固定问法，指题干自身，不是材料）。
_MAT_EXPLICIT = re.compile(
    r"结合材料|结合表中|结合所给|结合上述|根据所给|根据材料|根据表中|根据下表|根据上表|"
    r"依据材料|依据表中|依据所给|表中(?:所给)?数据|材料所给数据|所给数据|"
    r"如下表|上表(?!示)|(?:^|[，。；：\s])下表")

# 组级联动：综合分析题常是「一篇材料配多题」，只有部分小题题干写"根据材料"。
# 同一 material_ref 组内只要有任一题命中明确指代，就认定该组为真材料组，整组显示。
# 惰性构建一次（题库只读）。
_EXPLICIT_MAT_REFS = None


def _plain_for_mat(html):
    """材料判定用的纯文本：去 HTML 标签并压缩空白（长度阈值按纯文本算）。"""
    s = re.sub(r"<[^>]+>", "", html or "")
    return re.sub(r"\s+", " ", s).strip()


def _explicit_mat_refs():
    """含「明确材料指代」题干的 material_ref 集合（组级联动用），惰性构建、只读。

    与上游同语义（组内任一题命中 _MAT_EXPLICIT 即整组收下），但实现上合并成一次
    全表扫描：本库 material_ref 无索引，上游逐组 SELECT 会退化成 766 次全表扫描。
    异常时返回空集合（宁可不显示，也不让接口 500）。
    """
    global _EXPLICIT_MAT_REFS
    if _EXPLICIT_MAT_REFS is None:
        flagged = set()
        try:
            for q in q_all("SELECT material_ref, stem FROM qdb.questions "
                           "WHERE IFNULL(material_ref,'')<>'' AND IFNULL(material,'')<>''"):
                ref = q["material_ref"]
                if ref in flagged:
                    continue
                if _MAT_EXPLICIT.search(re.sub(r"<[^>]+>", "", q["stem"] or "")):
                    flagged.add(ref)
            _EXPLICIT_MAT_REFS = flagged
        except Exception:
            _EXPLICIT_MAT_REFS = set()
    return _EXPLICIT_MAT_REFS


# 常识判断材料型题（2026-12-15 复核后补）：
# 常识判断有 664 题挂了 material，其中 41 个小组（每组 ≤6 题、共 140 题）是原卷
# 「一拖N」材料题（案例/公文/报告配 1–5 小题），材料是作答必需；旧规则只认资料分析
# 恒显示 + 极窄的 _MAT_EXPLICIT，导致「材料中提到的…」「上面公文的…」以及整组案例题
# 的材料被隐藏，题直接做不了。大组（≥8 题）仍是章节块级噪声，不整组放行。
# 指针只在题干前 20 字内认，避免题干自带完整案例、句中偶然出现「本案中」的独立题误放行。
_MAT_CHANGSHI_PTR = re.compile(
    r"材料中|材料提到|材料所述|材料指出|材料显示|材料以|材料最后|材料开头|材料内容|"
    r"根据材料|依据材料|据材料|上述材料|以上材料|这则材料|该材料|从材料|从上述材料|"
    r"材料可知|由材料|针对上面公文|上面公文|上述公文|根据案例|案例中|本案|上述案例|"
    r"该案例|材料1|材料一|材料二")
MAT_CHANGSHI_PTR_PREFIX = 20
MAT_SMALL_GROUP_MAX = 6
_SMALL_MAT_REFS = None


def _small_mat_refs():
    """常识判断「一拖N」小材料组的 material_ref 集合（惰性构建、只读）。"""
    global _SMALL_MAT_REFS
    if _SMALL_MAT_REFS is None:
        refs = set()
        try:
            for g in q_all("SELECT material_ref FROM qdb.questions "
                           "WHERE IFNULL(material_ref,'')<>'' AND module LIKE '%常识%' "
                           "GROUP BY material_ref HAVING COUNT(*)<=?", (MAT_SMALL_GROUP_MAX,)):
                refs.add(g["material_ref"])
        except Exception:
            refs = set()
        _SMALL_MAT_REFS = refs
    return _SMALL_MAT_REFS


def material_visible(module, stem=None, material=None, material_ref=None, qid=""):
    """返回 True 表示该题应渲染「给定材料」框。所有入口共用，保证规则一致。

    规则：
      1. 资料分析 → 永远显示（不显示题就废了）
      2. 人工复核确认的真材料题白名单（_MATERIAL_EXTRA_VISIBLE）→ 显示
      3. 题干含明确材料指代（结合材料/根据所给/表中数据/下表/上表…），任何模块 → 显示
      4. 同 material_ref 组内出现明确指代题 → 该组为真材料组，整组显示
      5. 常识判断：题干前缀明确指代材料（材料中/根据材料/上面公文/根据案例…），
         或所在原卷小组是「一拖N」小材料组（≤6 题）→ 显示；人工判误配的不放行
      6. 材料自带组头声明 且（题干指代材料 或 题干很短）→ 显示，这是真篇章阅读；
         无组头但材料有段落编号且题干是篇章问法（含「第①–⑩段 / 观点 / 是指…」）也显示
      7. 其余 → 隐藏
    """
    mod = (module or "").strip()
    if not mod:
        return True                       # 模块缺失时保守显示，不制造"题做不了"
    if any(k in mod for k in MAT_SHOW_MODULES):
        return True
    if str(qid) in _MATERIAL_EXTRA_VISIBLE:
        return True                       # 人工逐题复核放行的真材料题
    plain_stem = re.sub(r"<[^>]+>", "", stem or "").strip()
    if _MAT_EXPLICIT.search(plain_stem):
        return True                       # 明确材料指代：任何模块都显示
    # 护栏：言语长题干独立题（自带文段）不继承组级联动
    if (material_ref and material_ref in _explicit_mat_refs()
            and not ("言语" in mod and len(plain_stem) > YUYAN_INDEPENDENT_STEM)):
        return True                       # 组级联动：同组有指代题，本题一并显示
    # 常识判断材料型题：前缀指代材料 或 原卷「一拖N」小材料组整组放行。
    # 人工逐题判为材料误配的题（_MATERIAL_REVIEW_HIDDEN）不在此放行。
    if "常识" in mod and material and str(qid) not in _MATERIAL_REVIEW_HIDDEN:
        m_ptr = _MAT_CHANGSHI_PTR.search(plain_stem)
        if m_ptr and m_ptr.start() <= MAT_CHANGSHI_PTR_PREFIX:
            return True
        if material_ref and material_ref in _small_mat_refs():
            return True
    yuyan = "言语" in mod
    if material:
        plain_mat = re.sub(r"<[^>]+>", "", material)
        # 组头声明只认正文前 250 字；段落编号可能在文末（如《流浪地球》篇末的①②③④），
        # 必须用全文匹配，否则整篇会因编号落在 250 字之外被误藏。
        plain_mat_head = plain_mat[:250]
        if _MAT_HEADER.search(plain_mat_head):
            # 护栏：言语长题干独立题的"文中/上面短文"指题干自身，禁用 pointer 路径。
            pointer_ok = _MAT_POINTER.search(plain_stem) and not (
                yuyan and len(plain_stem) > YUYAN_INDEPENDENT_STEM)
            if pointer_ok or len(plain_stem) < MAT_SHORT_STEM:
                return True
        # 补B：无组头但材料有段落编号 + 篇章内容型题干 → 真篇章阅读
        if not _MAT_HEADER.search(plain_mat_head) and _PARA_NUM.search(plain_mat):
            if (yuyan and len(plain_stem) < MAT_SHORT_STEM
                    and _PARA_STEM.search(plain_stem) and not _PARA_STEM_EXCL.search(plain_stem)):
                return True
    return False


# ---- 不确定题保护（本地新增，上游没有）----
# 用户明确要求：规则拿不准「是不是真需要材料」的题不要直接藏掉，保留显示并交给用户判断。
# 这些题会被 material_visible 判为隐藏，但题干里有"文中/材料/表中"这类指代信号，
# 疑似真需要材料；宁多显示，也不错藏。逐条列进 待判断清单_材料疑似真需求_*.csv。
_MAT_REVIEW_PTR = re.compile(
    r"文中|画线|划线|横线|填入|第[一二三四五六七八九十\d]+段|根据文意|根据文章|"
    r"根据这篇|本文|该文|上述|上文|下文|资料|材料|图表|表中|如图|阅读|这份|此表|据此")
_MAT_REVIEW_SHULIAO = re.compile(r"资料|材料|上述|表中|图中|表格|图表")
_MAT_REVIEW_ZHENGZHI = re.compile(r"材料|上述|文中")

# 阈值（纯文本字符数）：与 待判断清单 的 reason 一一对应
MAT_REVIEW_STEM_SHORT = 60        # 任意模块：短题干 + 指代信号 → stem_ptr
MAT_REVIEW_STEM_LOGIC = 80        # 判断推理：短题干 + 有实质材料 → logic_group
MAT_REVIEW_MAT_MIN = 60           # 判断推理：材料正文至少这么长才算「有实质材料」

# 人工判断（2026-12-15）：对上述 377 道「疑似真需要材料」逐题复核后，确认以下 35 题
# 的材料是配错到本组的（题干与材料主题无关：独立成语/词语/逻辑填空/图形/几何题等），
# 应隐藏；其余 342 题确认真需要材料（篇章阅读、资料分析型题、一拖五逻辑组、材料型常识），
# 继续保留显示。判断依据见 题库更新-20261215/判断结果_377题.csv。
_MATERIAL_REVIEW_HIDDEN = frozenset((
    # logic_group 5：图形/类比独立题，材料是其它题组的逻辑条件
    "19181455", "2172468", "2719360", "2050480", "2452767",
    # shuliao_like 4：数量关系独立题（排列/规律/几何），材料是资料分析表
    "11226595", "2395223", "2452933", "2732724",
    # 数量关系 stem_ptr 4：几何/数阵独立题，材料是统计资料
    "2187567", "2731346", "2732728", "5423718",
    # 常识判断 stem_ptr 3：独立科技/方法题，材料是时政公文
    "2453097", "2742105", "5703717",
    # 片段阅读 3：独立成语/病句/文言词义题
    "2453014", "5658550", "5658571",
    # 语句表达 7：独立成语/词语使用题
    "11226544", "2261512", "2262715", "2295294", "4695968", "5423768", "5423793",
    # 逻辑填空 9：空在题干自身的独立逻辑填空，与材料无关
    "11445934", "11445938", "1788578", "2042528", "2261607",
    "2395192", "2453063", "2742295", "4695879",
))

# 人工复核确认的真材料题白名单（2026-12-16）：
# 北京 2022「祝融星」一拖五组（Me6316bc8c684ae）材料是完整篇章、无组头声明、无段落编号，
# 自动规则无法识别；组内 3 道小题题干问的都是材料细节，藏掉后无法作答。逐题放行，不放大到整组。
_MATERIAL_EXTRA_VISIBLE = frozenset((
    "4652248", "4652250", "4652263",
))


def _material_review_reason(module, stem, material):
    """返回「疑似真需要材料、需用户判断」的原因标签；空串表示不需要判断。

    判据（纯文本，已去 HTML 标签并压缩空白）：
      - 资料分析：永远显示，不存在待判断 → ""
      - 任意模块：题干 <60 字且含指代信号 → stem_ptr
      - 判断推理：题干 <80 字且材料正文 >=60 字 → logic_group
      - 数量关系：题干含 资料|材料|上述|表中|图中|表格|图表 → shuliao_like
      - 政治理论：题干 <80 字且含 材料|上述|文中 → zhengzhi
    """
    mod = (module or "").strip()
    if "资料分析" in mod:
        return ""
    plain_stem = _plain_for_mat(stem)
    plain_mat = _plain_for_mat(material)
    if len(plain_stem) < MAT_REVIEW_STEM_SHORT and _MAT_REVIEW_PTR.search(plain_stem):
        return "stem_ptr"
    if "判断推理" in mod and len(plain_stem) < MAT_REVIEW_STEM_LOGIC \
            and len(plain_mat) >= MAT_REVIEW_MAT_MIN:
        return "logic_group"
    if "数量关系" in mod and _MAT_REVIEW_SHULIAO.search(plain_stem):
        return "shuliao_like"
    if "政治理论" in mod and len(plain_stem) < MAT_REVIEW_STEM_LOGIC \
            and _MAT_REVIEW_ZHENGZHI.search(plain_stem):
        return "zhengzhi"
    return ""


def _material_needs_review(module, stem, material, qid=""):
    """True = 疑似真需要材料但上游规则会误藏、且未被人工判断否定：保留显示。"""
    if qid and str(qid) in _MATERIAL_REVIEW_HIDDEN:
        return False
    return bool(_material_review_reason(module, stem, material))


def clean_card(row, reveal=False, uid=DEFAULT_UID):
    # 统一判定是否渲染材料框（见 material_visible 说明），所有入口共用。
    # 规则判为隐藏、但疑似真需要材料的题（不确定题保护）仍保留显示，并进待判断清单。
    _show_mat = material_visible(
        row["module"], row["stem"], row["material"],
        row["material_ref"] if "material_ref" in row.keys() else None,
        row["qid"] if "qid" in row.keys() else ""
    ) or (bool(row["material"])
          and _material_needs_review(row["module"], row["stem"], row["material"], row["qid"]))
    d = {
        "id": row["id"], "qid": row["qid"], "module": row["module"],
        "category": row["category"], "kadian": row["kadian"],
        "region": row["region"], "year": row["year"], "paper": row["paper"],
        "ask_model": row["ask_model"],
        # 做题阶段(reveal=False)才清洗；看解析时还原原题原文
        "stem": mask_answer_leak(row["stem"]) if not reveal else row["stem"],
        "options": json.loads(row["options"] or "[]"),
        # 材料：无论做题还是看解析，都剥离混入的 callout 块（[!warning]/[!note] 等疑点备注，
        # 其正文由 doubt 字段单独提供）。规则判为隐藏时传空串。
        "material": (strip_leak_blocks(row["material"]) if reveal
                     else safe_material(row["material"])) if _show_mat else "",
        "material_ref": row.get("material_ref", ""),
        # 排查/前端用：1 只表示「该题本来有材料、被规则隐藏（含人工判定误配的 35 题）」（本库 2779 题）。
        # 本来就没有材料的题（material 为空），以及规则放行 / 不确定题保护放行的题，都是 0。
        "material_hidden": 1 if (bool(row["material"]) and not _show_mat) else 0,
    }
    # 导入题库的题没有 kadian / 地区 / 年份：给一个「题库 · 题集 · 第 N 题」的显示用标签
    bi = bank_of(row["qid"])
    if bi:
        d["bank"], d["bank_group"], d["bank_no"] = bi["name"], bi["group"], bi["no"]
        d["bank_label"] = qbank_display(row["qid"])
    if not reveal:
        for o in d["options"]:
            o["is_answer"] = False
    else:
        # 正确项以标准答案列为准：部分新卷题目 options 里的 is_answer 标记缺失或错位，
        # 看解析 / 复习 / 模考报告统一按 answer 重新点亮，避免只标「你的选择」看不到正确项
        ans_key = str(row["answer"] or "").strip().upper()
        if re.fullmatch(r"[A-F]", ans_key):
            for o in d["options"]:
                o["is_answer"] = str(o.get("key", "")).strip().upper() == ans_key
        d.update({
            "answer": row["answer"], "reasoning": row["reasoning"],
            "fastest": row["fastest"], "pitfalls": row["pitfalls"],
            "mother": row["mother"], "analysis": row["analysis"],
            "doubt": clean_doubt(row["doubt"]), "related": row["related"],
            # AI解析（build_ai_analysis.py 写入 ai_json）；老题库没有该列时给空值
            "ai": (row["ai_json"] if "ai_json" in row.keys() else ""),
            # 粉笔解析 / 全站正确率：ai-analysis 自愈不涉及这些列，老库缺列时按无数据处理
            "fb": ({
                "answer": row["fb_answer"] or "", "analysis": row["fb_analysis"] or "",
                "rate": row["fb_rate"] or "", "wrong": row["fb_wrong"] or "",
                "mine": row["fb_mine"] or "",
                "changed": bool(row["fb_changed"]) if "fb_changed" in row.keys() else False,
            } if ("fb_analysis" in row.keys() and (row["fb_analysis"] or row["fb_rate"])) else None),
        })
        eqid = row["qid"]
        nt = q_one("SELECT text,updated FROM notes WHERE qid=? AND user_id=?", (eqid, uid))
        d["note"] = nt["text"] if nt else ""
        d["note_updated"] = nt["updated"] if nt else ""
        d["fav"] = 1 if q_one("SELECT qid FROM favorites WHERE qid=? AND user_id=?", (eqid, uid)) else 0
        ds = q_one("SELECT status,note FROM doubt_status WHERE qid=? AND user_id=?", (eqid, uid))
        d["doubt_status"] = ds["status"] if ds else ""
        d["srs_wrong"] = (q_one("SELECT wrong FROM srs WHERE qid=? AND user_id=?", (eqid, uid)) or {}).get("wrong", 0)
    vr = q_one("SELECT * FROM qdb.review_verified WHERE qid=?", (row["qid"],))
    if vr:
        # 做题阶段仅给"已复核"标记，不剧透答案；作答后(reveal)才给完整核实详情
        d["verified"] = {"status": vr["status"]} if not reveal else {
            "status": vr["status"], "answer": vr["verified_answer"],
            "supplement": vr["supplement"], "source_name": vr["source_name"],
            "source_url": vr["source_url"], "reasoning": vr["reasoning"],
        }
    else:
        d["verified"] = None
    return d

def fav_qids(uid, qids):
    """这批判题里哪些已经被本人收藏（返回 qid 集合）。

    抽题接口返回的是做题阶段的卡片（clean_card reveal=False），只有看解析时才带 fav；
    于是答题页「☆ 收藏」永远显示未收藏，收藏练习里也看不到 ★，点了还以为没生效。
    这里一次批量补齐，别再按题逐条查。
    """
    got = set()
    ids = [q for q in qids if q]
    for ch in _chunks(ids):
        got.update(r["qid"] for r in q_all(
            "SELECT qid FROM favorites WHERE user_id=? AND qid IN (%s)" % ",".join("?" * len(ch)),
            (uid, *ch)))
    return got


def plain_text(html, n=None):
    """题干/材料去 HTML 标签，取纯文本（导出与搜索摘要用）。"""
    s = re.sub(r"<[^>]+>", " ", html or "")
    s = re.sub(r"&(nbsp|amp|lt|gt|quot);?", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:n] if n else s


def brief_text(html, n=None):
    """给陪伴者看板用的摘要：图片留一个占位，别让图形题/带图材料变成空白。"""
    s = re.sub(r"<img[^>]*>", " ［图］ ", html or "", flags=re.I)
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"</(p|div|li|tr)>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"&(nbsp|amp|lt|gt|quot);?", " ", s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s).strip()
    return s[:n] if n else s


_DOUBT_HEAD = re.compile(r"^\s*\[![a-zA-Z]+\]\s*(疑点\s*（[^）]*）\s*)?", re.I)


def clean_doubt(s):
    """疑点正文来自题库的 Obsidian callout，去掉 '[!warning] 疑点（官方解析可能有误，待人工复核）'
    这类给编辑器看的前缀，只留真正的疑点内容。"""
    t = _DOUBT_HEAD.sub("", (s or "").strip()).strip()
    return t or (s or "").strip()


def _kadian_is_exact(kadian):
    """这个 kadian 是否本身就是库中存在的完整考点值（考点导航点进来传的是完整路径）。

    只是一次带 LIMIT 1 的存在性查询，异常时按「不是完整考点」处理（退回模糊匹配）。
    """
    try:
        return q_one("SELECT 1 x FROM qdb.questions WHERE kadian=? LIMIT 1",
                     (kadian,)) is not None
    except Exception:
        return False


def build_where(module, category, kadian, exact_kadian=False):
    cond, args = [], []
    # 范围多选：module / category 可传逗号分隔值（兼容旧单值），去空、去重、保序
    mods = list(dict.fromkeys(x.strip() for x in str(module or "").split(",") if x.strip()))
    if len(mods) == 1:
        cond.append("q.module=?"); args.append(mods[0])
    elif mods:
        cond.append("q.module IN (%s)" % ",".join("?" * len(mods))); args.extend(mods)
    cats = list(dict.fromkeys(x.strip() for x in str(category or "").split(",") if x.strip()))
    if len(cats) == 1:
        cond.append("q.category=?"); args.append(cats[0])
    elif cats:
        cond.append("q.category IN (%s)" % ",".join("?" * len(cats))); args.extend(cats)
    if kadian:
        # 混合口径（exact_kadian=True 的入口，即 /api/browse）：
        #   - 传进来的是库中存在的完整考点值（考点导航/薄弱考点点进来）→ 精确匹配，
        #     题数与考点卡片一致；
        #   - 不是完整考点（用户在「考点名」输入框手输的片段/关键词）→ 退回 LIKE 模糊匹配。
        # exact_kadian=False 的入口（练习 /api/next、模糊搜索）一律 LIKE。
        if exact_kadian and _kadian_is_exact(kadian):
            cond.append("q.kadian=?"); args.append(kadian)
        else:
            cond.append("q.kadian LIKE ?"); args.append("%" + kadian + "%")
    return (" AND " + " AND ".join(cond)) if cond else "", args


# ============ 资料分析：同一材料 5 题一组（2026-12-20） ============
# 真实资料分析是「一篇材料配 5 题」，练习与模考都应按整组抽题，不能把同一材料的 5 题拆散：
#   · 材料练习池只列 5 题组（/api/materials）；
#   · 学习页选资料分析（或直接选四海资料分析题库）时按组抽，返回 5 的倍数张卡片；
#   · 模考资料分析配额按组凑（15 题=3 组、20 题=4 组），组内题序连续。
ZLFX_MODULE = "资料分析"
ZLFX_BANK_ID = "sihai-zlfx-600-2026"
ZLFX_GROUP_SIZE = 5
ZLFX_RANGE_SQL = ("q.module='资料分析' AND IFNULL(q.material_ref,'')<>'' "
                  "AND IFNULL(q.material,'')<>''")


def _is_zlfx_scope(module=None, bank=None):
    return (ZLFX_MODULE in (module or "")) or ((bank or "").strip() == ZLFX_BANK_ID)


_ZLFX_REF_RE = re.compile(r"zlfx-(\d{2})-(\d)")


def _zlfx_group_title(ref):
    """资料分析新题库材料组的显示名：zlfx-01-2 → 练习题01套 · 资料二（旧组返回空串）。"""
    m = _ZLFX_REF_RE.fullmatch(str(ref or ""))
    if not m:
        return ""
    idx = int(m.group(2))
    return "练习题%s套 · 资料%s" % (m.group(1), "一二三四"[idx - 1] if 1 <= idx <= 4 else str(idx))


def zlfx_pick_group_rows(uid, size, cond="", bank_clause="", exclude_qids=None,
                         all_new=False, practice=True, extra_where="", cond_args=None):
    """资料分析按「同一材料 5 题一组」抽题：返回按组连续、组内按 id 排好的题目行。

    cond / bank_clause / extra_where 均以别名 q 拼在 WHERE 里；只有组内 5 题全部满足
    过滤条件（模块/分类/题库/丢弃/忽略/锁卷/近期排除）且组规模恰为 5 时该组才入选。
    all_new=True 时只取 5 题全是新题的组（练习新题）；否则新题整组优先、其余随机。
    practice=False 供模考用：不套忽略/锁卷/丢弃以外的练习过滤。
    """
    size = max(1, min(60, int(size or ZLFX_GROUP_SIZE)))
    n_groups = max(1, (size + ZLFX_GROUP_SIZE - 1) // ZLFX_GROUP_SIZE)
    ex = [str(x) for x in (exclude_qids or []) if re.fullmatch(r"\d+", str(x))]
    ex_sql = (" AND q.qid NOT IN (%s)" % ",".join("'%s'" % x for x in ex)) if ex else ""
    extra = discard_filter(uid) + (ignored_filter(uid) + paper_lock_filter() if practice else "")
    J = "FROM qdb.questions q LEFT JOIN srs s ON s.qid=q.qid AND s.user_id=?"
    # 先限定「全库恰好 5 题」的整组，再叠加本次过滤条件：避免某材料本是 8 题、其中 5 题命中
    # 分类时被误当成 5 题组，取回整组 8 题。
    five_sql = (" AND q.material_ref IN (SELECT material_ref FROM qdb.questions "
                "WHERE module='资料分析' AND IFNULL(material_ref,'')<>'' "
                "AND IFNULL(material,'')<>'' GROUP BY material_ref HAVING COUNT(*)=%d)" % ZLFX_GROUP_SIZE)
    base = f"{ZLFX_RANGE_SQL}{five_sql}{cond}{bank_clause}{extra_where}{extra}{ex_sql}"
    having = "HAVING COUNT(*)=%d" % ZLFX_GROUP_SIZE
    if all_new:
        having += " AND SUM(CASE WHEN s.qid IS NULL OR s.status='new' THEN 1 ELSE 0 END)=%d" % ZLFX_GROUP_SIZE
    refs = q_all(f"""SELECT q.material_ref ref
                     {J} WHERE {base}
                     GROUP BY q.material_ref {having}
                     ORDER BY (CASE WHEN SUM(CASE WHEN s.qid IS NULL OR s.status='new' THEN 1 ELSE 0 END)=%d
                                    THEN 0 ELSE 1 END), RANDOM() LIMIT ?""" % ZLFX_GROUP_SIZE,
                 (uid, *(cond_args or ()), n_groups))
    out = []
    for g in refs:
        out += q_all(f"""SELECT q.* {J} WHERE q.material_ref=?{extra}{ex_sql}
                         ORDER BY q.id""", (uid, g["ref"]))
    return out


def zlfx_expand_review_groups(uid, rows, size, cond="", cond_args=(), skip_done_today=False):
    """资料分析复习按「同一材料 5 题一组」整组带出。

    到期池（或错题池）命中的是某材料组里的任意一题时，把同材料整组 5 题按组内顺序
    一起排进本轮队列，避免同一篇材料被拆散到多轮、每次都要重新读材料。
      · 只有整组 5 题都满足本次范围/丢弃等 cond 条件时才整组带出（成员查询恰 5 行），
        范围外、已丢弃、或本身不是 5 题的旧组一律按普通单题处理；
      · skip_done_today=True（到期复习）时，组内今天已经复习过的题不再重复塞回队列，
        这样计时复习做到半组时间到，下一轮只补剩下的题，不会从头再来；
      · 按原排序逐条走，命中组时整组接在当前位置；总数接近 size 时不再塞新组（不拆组）。
    """
    if not rows:
        return rows
    out, tried, expanded = [], set(), set()
    n = max(1, int(size or len(rows)))
    td = today()
    for r in rows:
        if len(out) >= n:
            break
        ref = str(r["material_ref"] or "") if "material_ref" in r.keys() else ""
        is_zlfx = (r["module"] == ZLFX_MODULE and ref and (r["material"] or ""))
        if is_zlfx:
            if ref in expanded:
                continue
            if ref not in tried:
                tried.add(ref)
                members = q_all(f"""SELECT q.*, s.status srs_status, s.interval srs_interval,
                                           s.repetitions srs_repetitions, s.ease srs_ease,
                                           s.lapses srs_lapses, s.last_review srs_last_review
                                    FROM qdb.questions q LEFT JOIN srs s ON s.qid=q.qid AND s.user_id=?
                                    WHERE q.material_ref=? AND q.module='资料分析'
                                      AND IFNULL(q.material,'')<>''{cond}
                                    ORDER BY q.id""", (uid, ref, *(cond_args or ())))
                if len(members) == ZLFX_GROUP_SIZE:
                    if skip_done_today:
                        members = [m for m in members
                                   if str(m["srs_last_review"] or "")[:10] != td]
                    if members:
                        if out and len(out) + len(members) > n:
                            break
                        expanded.add(ref)
                        out.extend(members)
                        continue
        out.append(r)
    return out


# ============ 模拟考试：国考 / 省考 组卷规则 ============
# 只有两种模式（国考 / 省考），只有一种作答方式（先答后对，前端强制）。
# 混合出题的模块顺序与题量按真实行测卷的结构走，整卷则直接按年份调出一份真题。
EXAM_MODULE_ORDER = ["政治理论", "常识判断", "言语理解与表达", "数量关系", "判断推理", "资料分析"]

# 主页「各模块正确率趋势」的六个固定模块与配色绑定顺序（判断推理→1 钢蓝 … 政治理论→6 陶朱）。
# 顺序是契约：不能改成题库 GROUP BY module ORDER BY n 的题量序，否则题量一变线的颜色身份就漂了。
TREND_MODULES = ("判断推理", "言语理解与表达", "数量关系", "资料分析", "常识判断", "政治理论")
# 按题粒度（/api/stats/module-trend-seq）单模块序列上限：超过时只保留最近的一部分作答，
# 避免异常数据把响应撑爆；前端校验用同一个上限。
TREND_SEQ_MAX = 50000

EXAM_RULES = {
    "guokao": {
        "name": "国考",
        "subs": [
            {"id": "fushi", "name": "副省级", "minutes": 120, "total": 135, "modules": [
                ["政治理论", 20], ["常识判断", 15], ["言语理解与表达", 30],
                ["数量关系", 15], ["判断推理", 35], ["资料分析", 20]]},
            {"id": "dishi", "name": "地市级", "minutes": 120, "total": 130, "modules": [
                ["政治理论", 20], ["常识判断", 15], ["言语理解与表达", 30],
                ["数量关系", 10], ["判断推理", 35], ["资料分析", 20]]},
            {"id": "xingzheng", "name": "行政执法", "minutes": 120, "total": 130, "modules": [
                ["政治理论", 20], ["常识判断", 15], ["言语理解与表达", 30],
                ["数量关系", 10], ["判断推理", 35], ["资料分析", 20]]},
        ],
    },
    "shengkao": {
        "name": "省考",
        "subs": [
            {"id": "liankao", "name": "通用卷（联考结构）", "minutes": 120, "total": 120, "modules": [
                ["常识判断", 20], ["言语理解与表达", 35], ["数量关系", 10],
                ["判断推理", 35], ["资料分析", 20]]},
        ],
    },
}


def exam_rule(exam_type, sub_id=""):
    """取某个模式的卷别配置；sub_id 不合法时退回该模式的第一档（默认副省级 / 通用卷）。"""
    conf = EXAM_RULES.get((exam_type or "").strip() or "guokao") or EXAM_RULES["guokao"]
    for s in conf["subs"]:
        if s["id"] == (sub_id or "").strip():
            return conf, s
    return conf, conf["subs"][0]


def exam_type_of(paper, region=""):
    """判断一份试卷属于国考还是省考。region='国考' 或卷名里带「国家公务员」即国考。"""
    p = paper or ""
    if (region or "").strip() == "国考" or "国家公务员" in p or "国考" in p:
        return "guokao"
    return "shengkao"


def _mod_order_sql(alias="q"):
    """按真实行测卷的模块顺序排序（政治理论 → 常识 → 言语 → 数量 → 判断 → 资料）。"""
    cases = " ".join("WHEN '%s' THEN %d" % (m, i) for i, m in enumerate(EXAM_MODULE_ORDER))
    a = (alias + ".") if alias else ""
    return "CASE %smodule %s ELSE 99 END" % (a, cases)


def exam_compose(uid, exam_type="guokao", sub_id="", paper=""):
    """组一份模拟卷：整卷优先（给了 paper 就按整卷出），否则按规则配额混合出题。

    返回 (cards, meta)。整卷严格按卷面清单出题，不受个人丢弃状态影响；
    混合出题剔除已丢弃题并优先抽未做题，题量不足时再用已做题补齐。
    """
    conf, sub = exam_rule(exam_type, sub_id)
    paper = (paper or "").strip()
    if paper:
        # 整卷：有导入清单就按 pos 出，没有就按模块顺序 + 题号近似还原
        items = []
        try:
            items = q_all("""SELECT qid FROM qdb.paper_items WHERE paper_id=? ORDER BY pos""", (paper,))
        except Exception:
            items = []
        if items:
            seq = [str(r["qid"]) for r in items]
            rows = []
            for ch in _chunks(seq, 400):
                rows += q_all("""SELECT * FROM qdb.questions
                                 WHERE qid IN (%s)""" % ",".join("?" * len(ch)), tuple(ch))
            order = {q: i for i, q in enumerate(seq)}
            rows.sort(key=lambda r: order.get(r["qid"], 99999))
        else:
            rows = q_all("""SELECT * FROM qdb.questions WHERE paper=?
                             ORDER BY %s, id""" % _mod_order_sql(""), (paper,))
        meta = {"exam_type": exam_type, "mode": "paper", "paper": paper,
                "title": paper, "minutes": int(sub.get("minutes") or 120),
                "total": len(rows), "rule": None}
        return [clean_card(r, reveal=False) for r in rows], meta

    rows = []
    picked_qids = set()
    for mod, quota in sub["modules"]:
        quota = int(quota)
        if quota <= 0:
            continue
        if ZLFX_MODULE in (mod or ""):
            # 资料分析按「同一材料 5 题一组」整组入卷：组内连续，不再随机散抽。
            # mod 来自固定的 EXAM_RULES（非用户输入），直接内联成字面量避免占位符错位。
            got = zlfx_pick_group_rows(uid, quota,
                                       cond=" AND q.module='%s'" % mod.replace("'", "''"),
                                       practice=False)
            got = [r for r in got if r["qid"] not in picked_qids]
            got = got[:quota] if len(got) >= quota else got
            if len(got) < quota:      # 整组不够时仍按模块散题补齐，卷面题量不缩水
                need = quota - len(got)
                extra = q_all(f"""SELECT q.* FROM qdb.questions q
                                  WHERE q.module=?{discard_filter(uid)} AND q.qid NOT IN ({','.join('?' * (len(picked_qids) + len(got))) or "''"})
                                  ORDER BY RANDOM() LIMIT ?""",
                              (mod, *(list(picked_qids) + [r["qid"] for r in got]), need)) if need else []
                got += extra
        else:
            got = q_all(f"""SELECT q.* FROM qdb.questions q
                              LEFT JOIN srs s ON s.qid=q.qid AND s.user_id=?
                             WHERE q.module=?{discard_filter(uid)}
                             ORDER BY (CASE WHEN s.qid IS NULL OR s.status='new' THEN 0 ELSE 1 END), RANDOM()
                             LIMIT ?""", (uid, mod, quota))
            got = [r for r in got if r["qid"] not in picked_qids]
            if len(got) < quota:      # 该模块题不够：放宽条件再补（忽略做没做过）
                need = quota - len(got)
                extra = q_all(f"""SELECT q.* FROM qdb.questions q
                                  WHERE q.module=?{discard_filter(uid)} AND q.qid NOT IN ({','.join('?' * (len(picked_qids) + len(got))) or "''"})
                                  ORDER BY RANDOM() LIMIT ?""",
                              (mod, *(list(picked_qids) + [r["qid"] for r in got]), need)) if need else []
                got += extra
        got.sort(key=lambda r: EXAM_MODULE_ORDER.index(mod) if mod in EXAM_MODULE_ORDER else 99)
        rows += got
        picked_qids.update(r["qid"] for r in got)
    title = f"{conf['name']} · {sub['name']} 模拟"
    meta = {"exam_type": exam_type, "mode": "mixed", "paper": "", "title": title,
            "minutes": int(sub.get("minutes") or 120), "total": len(rows),
            "rule": [{"module": m, "n": n} for m, n in sub["modules"]]}
    return [clean_card(r, reveal=False) for r in rows], meta


def paper_learned_counts(uid):
    """按试卷统计当前账号已学习的题数，口径与 /api/stats 的 learned 一致（srs_live）。

    返回 (imported, loose)：导入试卷按 paper_items.paper_id 聚合，
    内置试卷按 questions.paper 聚合。没有 uid 时返回两个空表。
    """
    imported, loose = {}, {}
    if not uid:
        return imported, loose
    try:
        for r in q_all(f"""SELECT i.paper_id pid, COUNT(*) n
                             FROM qdb.paper_items i
                             JOIN srs s ON s.qid=i.qid AND s.user_id=?
                            WHERE {srs_live('s')}
                            GROUP BY i.paper_id""", (uid,)):
            imported[str(r["pid"])] = int(r["n"] or 0)
    except Exception as e:
        print("[exam] 导入试卷学习进度统计失败:", e)
    try:
        for r in q_all(f"""SELECT q.paper p, COUNT(*) n
                             FROM qdb.questions q
                             JOIN srs s ON s.qid=q.qid AND s.user_id=?
                            WHERE IFNULL(q.paper,'')<>'' AND q.paper<>'—' AND {srs_live('s')}
                            GROUP BY q.paper""", (uid,)):
            loose[str(r["p"] or "")] = int(r["n"] or 0)
    except Exception as e:
        print("[exam] 内置试卷学习进度统计失败:", e)
    return imported, loose


def exam_paper_list(exam_type="", keyword="", limit=300, uid=""):
    """可整卷作答的试卷清单：内置真题按 questions.paper 聚合，导入卷读 paper_items 登记表。

    国考 / 省考按卷名与 region 判定；同一份卷只出现一次（内置与导入同名时以导入为准，
    因为导入的带题序）。传 uid 时每行附带 learned / unlearned 题数（按当前账号进度）。
    """
    et = (exam_type or "").strip()
    kw = (keyword or "").strip()
    learned_imp, learned_loose = paper_learned_counts(uid)
    out = []
    try:
        loose = q_all("""SELECT paper, IFNULL(region,'') region, MAX(IFNULL(year,'')) year, COUNT(*) n
                           FROM qdb.questions
                          WHERE IFNULL(paper,'')<>'' AND IFNULL(paper,'')<>'—'
                          GROUP BY paper HAVING n>=20 ORDER BY year DESC, paper""")
    except Exception as e:
        print("[exam] 试卷清单读取失败:", e)
        loose = []
    imported = {}
    try:
        for r in q_all("""SELECT p.id, p.name, p.exam_type, p.year, p.total, p.minutes,
                                 IFNULL(p.region,'') region,
                                 (SELECT COUNT(*) FROM qdb.paper_items i WHERE i.paper_id=p.id) n_items
                            FROM qdb.papers p ORDER BY p.year DESC, p.name"""):
            imported[str(r["name"])] = r
    except Exception:
        imported = {}
    for r in loose:
        name = str(r["paper"])
        t = exam_type_of(name, r["region"])
        if et and t != et:
            continue
        if kw and kw not in name:
            continue
        imp = imported.get(name)
        items_n = int((imp or {}).get("n_items") or r["n"] or 0)
        # 整卷作答按 id=卷名 查 paper_items；只有导入卷 id 与卷名一致时才用导入清单口径
        learned = learned_imp.get(name, 0) if imp and str(imp["id"]) == name else learned_loose.get(name, 0)
        learned = min(items_n, max(0, int(learned or 0)))
        out.append({
            "id": name, "name": name, "exam_type": t,
            "year": (imp or {}).get("year") or str(r["year"] or ""),
            "total": int((imp or {}).get("total") or r["n"] or 0),
            "minutes": int((imp or {}).get("minutes") or 120),
            "region": r["region"], "imported": bool(imp),
            "items": items_n,
            "complete": bool(imp) and items_n >= int((imp or {}).get("total") or 0),
            "learned": learned, "unlearned": max(0, items_n - learned),
        })
    seen = {x["name"] for x in out}
    for name, r in imported.items():
        t = r["exam_type"] or exam_type_of(name, r["region"])
        if et and t != et:
            continue
        if kw and kw not in name:
            continue
        if name in seen:
            continue
        items_n = int(r["n_items"] or 0)
        learned = min(items_n, max(0, int(learned_imp.get(str(r["id"]), 0) or 0)))
        out.append({"id": r["id"], "name": name, "exam_type": t,
                    "year": str(r["year"] or ""), "total": int(r["total"] or 0),
                    "minutes": int(r["minutes"] or 120), "region": r["region"], "imported": True,
                    "items": items_n,
                    "complete": items_n >= int(r["total"] or 0),
                    "learned": learned, "unlearned": max(0, items_n - learned)})
    out.sort(key=lambda x: (str(x["year"] or ""), x["name"]), reverse=True)
    return out[:max(1, int(limit or 300))]


# ============ 只读运营面板（/ops）============
# 设计约束：
# 1. 口令只从环境变量 OPS_TOKEN 取，不落库、不进代码库；未配置则整个面板不可用（默认关闭）。
# 2. 会话令牌只存在进程内存（重启即失效），与用户 token 体系完全隔离 —— 普通用户 token 进不来。
# 3. 全部接口只读：只做 SELECT，没有任何写库路径。
OPS_TOKEN = (os.environ.get("OPS_TOKEN") or "").strip()
_OPS_SESS = {}            # sid -> (expire_ts, ua_hash)
_OPS_TTL = 8 * 3600
_OPS_TRIES = {}           # ip -> [timestamps]，失败口令限流
_OPS_HIDE_ANON = os.environ.get("OPS_HIDE_ANON", "1") != "0"   # 默认不把游客算进活跃


def ops_enabled():
    """口令至少 16 位才启用 —— 短口令等同没口令，宁可面板不可用。"""
    return len(OPS_TOKEN) >= 16


def _ops_rate_ok(ip):
    """同一 IP 10 分钟内最多 8 次失败，防暴力猜口令。"""
    now_ts = time.time()
    lst = [t for t in _OPS_TRIES.get(ip, []) if now_ts - t < 600]
    _OPS_TRIES[ip] = lst
    return len(lst) < 8


def _ops_fail(ip):
    _OPS_TRIES.setdefault(ip, []).append(time.time())


def ops_issue():
    sid = secrets.token_urlsafe(32)
    _OPS_SESS[sid] = (time.time() + _OPS_TTL, None)
    if len(_OPS_SESS) > 32:      # 会话上限，防内存被刷
        for k in sorted(_OPS_SESS, key=lambda k: _OPS_SESS[k][0])[:len(_OPS_SESS) - 32]:
            _OPS_SESS.pop(k, None)
    return sid


def ops_check(sid):
    rec = _OPS_SESS.get(sid or "")
    if not rec:
        return False
    if rec[0] < time.time():
        _OPS_SESS.pop(sid, None)
        return False
    return True


def ops_drop(sid):
    _OPS_SESS.pop(sid or "", None)


def ops_overview(days=30):
    days = max(1, min(365, int(days)))
    anon_cond = " AND IFNULL(u.anon,0)=0" if _OPS_HIDE_ANON else ""
    t = today()
    c = db()
    one = lambda sql, a=(): (c.execute(sql, a).fetchone() or [0])[0]

    # --- 账号 ---
    total_users = one("SELECT COUNT(*) FROM users")
    real_users = one("SELECT COUNT(*) FROM users WHERE IFNULL(anon,0)=0")
    anon_users = total_users - real_users
    new_today = one("SELECT COUNT(*) FROM users WHERE date(created)=?", (t,))
    new_7 = one("SELECT COUNT(*) FROM users WHERE date(created)>=date(?,'-6 day')", (t,))

    # --- 活跃（有答题记录 = 真学过的证据）---
    def active_users(d0):
        return one(f"""SELECT COUNT(DISTINCT r.user_id) FROM reviews r JOIN users u ON u.id=r.user_id
                       WHERE date(r.ts)>=date(?,'-{d0} day'){anon_cond}""", (t,))
    act_today = one(f"""SELECT COUNT(DISTINCT r.user_id) FROM reviews r JOIN users u ON u.id=r.user_id
                        WHERE date(r.ts)=?{anon_cond}""", (t,))
    act_7, act_30 = active_users(6), active_users(29)

    # --- 答题量 ---
    ans_today = one("SELECT COUNT(*) FROM reviews WHERE date(ts)=?", (t,))
    ans_7 = one("SELECT COUNT(*) FROM reviews WHERE date(ts)>=date(?,'-6 day')", (t,))
    ans_all = one("SELECT COUNT(*) FROM reviews")

    # --- 日期轴先铺满（没数据的日期补 0），否则柱子会挤在一侧、刻度也对不上 ---
    d0 = (datetime.date.today() - datetime.timedelta(days=days - 1)).isoformat()
    axis = [(datetime.date.fromisoformat(d0) + datetime.timedelta(days=i)).isoformat()
            for i in range(days)]

    # --- 每日趋势 ---
    rows = {r["d"]: dict(r) for r in c.execute(f"""
        SELECT date(r.ts) d, COUNT(DISTINCT r.user_id) users, COUNT(*) answers,
               SUM(CASE WHEN r.grade>=3 THEN 1 ELSE 0 END) right_n
        FROM reviews r JOIN users u ON u.id=r.user_id
        WHERE date(r.ts)>=date(?,'-{days - 1} day'){anon_cond}
        GROUP BY d ORDER BY d""", (t,))}
    trend = [rows.get(d) or {"d": d, "users": 0, "answers": 0, "right_n": 0} for d in axis]

    # --- 新增账号趋势 ---
    rrows = {r["d"]: dict(r) for r in c.execute(f"""
        SELECT date(u.created) d, COUNT(*) n,
               SUM(CASE WHEN IFNULL(u.anon,0)=0 THEN 1 ELSE 0 END) real_n
        FROM users u WHERE date(u.created)>=date(?,'-{days - 1} day')
        GROUP BY d ORDER BY d""", (t,))}
    reg = [rrows.get(d) or {"d": d, "n": 0, "real_n": 0} for d in axis]

    # --- 用户粘性分布 ---
    stick = [dict(r) for r in c.execute(f"""
        SELECT CASE WHEN n>=100 THEN '100+ 题' WHEN n>=30 THEN '30-99 题'
                    WHEN n>=10 THEN '10-29 题' WHEN n>=1 THEN '1-9 题' ELSE '0 题' END b,
               COUNT(*) n FROM (
            SELECT u.id, COUNT(r.user_id) n FROM users u
            LEFT JOIN reviews r ON r.user_id=u.id WHERE 1=1{anon_cond} GROUP BY u.id)
        GROUP BY b""")]

    # --- 最近活跃账号（只显示昵称与量级，不含任何学习内容）---
    recent = [dict(r) for r in c.execute(f"""
        SELECT u.name, IFNULL(u.anon,0) anon, MAX(r.ts) last_ts, COUNT(*) answers
        FROM reviews r JOIN users u ON u.id=r.user_id
        WHERE date(r.ts)>=date(?,'-6 day'){anon_cond}
        GROUP BY u.id ORDER BY last_ts DESC LIMIT 12""", (t,))]

    return {
        "today": t,
        "accounts": {"total": total_users, "real": real_users, "anon": anon_users,
                     "new_today": new_today, "new_7": new_7},
        "active": {"today": act_today, "d7": act_7, "d30": act_30},
        "answers": {"today": ans_today, "d7": ans_7, "all": ans_all},
        "trend": trend, "reg": reg, "stick": stick, "recent": recent,
        "scope": "正式账号" if _OPS_HIDE_ANON else "含游客",
    }


# 完整性自检很贵：1.8GB 的 users.db 上 PRAGMA quick_check 实测要分钟级，
# 且 journal_mode=delete 下它会持共享锁把并发写全堵住（曾导致游客登录 database is locked）。
# 结论：这个操作不属于 HTTP 请求，也不该跟服务跑在同一个连接/线程里。
# 做法：接口只报告 state 文件；真正的检查由独立进程（运维脚本/低峰期 cron）写文件。
_INTEG_FILE = os.path.join(HERE, "kaogong-integrity.json")
_INTEG_CACHE = {"mtime": None, "data": None}


def _integrity_read():
    """读最近一次自检结果（独立进程写入的文件），带 mtime 缓存，绝不触发实际检查。"""
    try:
        st = os.stat(_INTEG_FILE)
    except Exception:
        return {"state": "未执行", "at": None, "took": None,
                "how": "由服务器定时任务或手动执行 tools/qa/check_integrity.py 生成"}
    if _INTEG_CACHE["mtime"] == st.st_mtime:
        return _INTEG_CACHE["data"]
    try:
        with open(_INTEG_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        data = {"state": "读取失败: " + str(e)[:60], "at": None, "took": None}
    _INTEG_CACHE.update(mtime=st.st_mtime, data=data)
    return data


def ops_health():
    """题库与库文件健康度（只读，全部走计数与缓存，不做重活）。"""
    c = db()
    out = {"questions": q_one("SELECT COUNT(*) n FROM qdb.questions")["n"]}
    ig = _integrity_read()
    out["integrity"] = ig.get("state") or "未执行"
    out["integrity_at"] = ig.get("at")
    out["integrity_took"] = ig.get("took")
    try:
        out["users_db_mb"] = round(os.path.getsize(USERS_DB_PATH) / 1048576)
        out["qbank_mb"] = round(os.path.getsize(DB_PATH) / 1048576)
    except Exception:
        pass
    out["srs_rows"] = q_one("SELECT COUNT(*) n FROM srs")["n"]
    out["no_analysis"] = q_one("SELECT COUNT(*) n FROM qdb.questions WHERE IFNULL(analysis,'')=''")["n"]
    out["no_image_flag"] = q_one("SELECT COUNT(*) n FROM qdb.questions WHERE has_image=1")["n"]
    out["by_module"] = q_all("SELECT module m, COUNT(*) n FROM qdb.questions GROUP BY module ORDER BY n DESC")
    out["db_journal_mode"] = c.execute("PRAGMA journal_mode").fetchone()[0]
    out["ops_scope"] = "正式账号" if _OPS_HIDE_ANON else "含游客"
    return out


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def handle_one_request(self):
        """用户刷新 / 切走 / 锁屏时浏览器会直接掐断连接，标准库会打一整屏 traceback。
        这不是服务端错误，静默掉即可；其它异常照旧抛出，不掩盖真问题。"""
        try:
            super().handle_one_request()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            self.close_connection = True

    def handle_error(self, request, client_address):
        """兜住 finish() 阶段（写响应尾巴）的断连：异常不在 handle_one_request 里，
        但同样是用户侧断开，不该刷 traceback。"""
        import sys as _sys
        et = _sys.exc_info()[0]
        if et and issubclass(et, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)

    # gzip 压缩结果缓存（静态文件按 path+mtime 复用，避免每请求重复压缩）
    _GZ_CACHE = {}
    _GZ_TYPES = ("text/", "application/json", "application/javascript")

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None, gz_key=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        # gzip：文本类响应 + 客户端支持 + 超过阈值才压（304/HEAD/小响应自动跳过）；
        # 必须在 send_response（状态行）之后、end_headers 之前发头
        if (code == 200 and gz_key is not False and len(body) > 512
                and "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
                and any(t in ctype for t in self._GZ_TYPES)):
            if gz_key:
                hit = self._GZ_CACHE.get(gz_key)
                if hit:
                    body = hit
                else:
                    body = gzip.compress(body, 6)
                    if len(self._GZ_CACHE) > 64:
                        self._GZ_CACHE.clear()
                    self._GZ_CACHE[gz_key] = body
            else:
                body = gzip.compress(body, 6)
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        # 跨域：云端服务器常与本机应用不同源（不同主机/端口），需放行 CORS
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        # 默认禁用缓存；但若 extra 已提供 Cache-Control（如静态资源/图片长缓存），
        # 则不再叠加 no-store，避免两个 Cache-Control 头互相冲突导致缓存失效。
        if not extra or "Cache-Control" not in extra:
            self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _download_file(self, path, filename):
        """流式下载受保护的数据库快照，避免大用户库被整体读入内存。"""
        try:
            size = os.path.getsize(path)
            stream = open(path, "rb")
        except OSError:
            return self._send(404, {"error": "备份文件不存在"})
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", 'attachment; filename="%s"' % filename)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        if self.command != "HEAD":
            try:
                shutil.copyfileobj(stream, self.wfile, 1024 * 1024)
            except (BrokenPipeError, ConnectionResetError):
                pass
        stream.close()

    def _file(self, path, cache=True, max_age=86400, revalidate=False):
        """发送磁盘文件；先处理条件缓存，再读取内容，避免 304 仍触盘读文件。
        图片等二进制资源直接流式发送，降低多图并发时的内存峰值。"""
        try:
            st = os.stat(path)
        except OSError:
            return self._send(404, {"error": "not found"})
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        is_text = ctype.startswith("text/")
        if is_text:
            ctype += "; charset=utf-8"
        extra = {}
        if cache:
            etag = f'"{st.st_size:x}-{int(st.st_mtime):x}"'
            extra["Cache-Control"] = "no-cache" if revalidate else f"public, max-age={max_age}"
            extra["Last-Modified"] = email.utils.formatdate(st.st_mtime, usegmt=True)
            extra["ETag"] = etag
            inm = self.headers.get("If-None-Match")
            ims = self.headers.get("If-Modified-Since")
            if inm and inm.strip('"') == etag.strip('"'):
                return self._send(304, b"", extra=extra)
            if ims and not inm:
                try:
                    its = email.utils.parsedate_to_datetime(ims)
                    if its.tzinfo is None:
                        its = its.replace(tzinfo=datetime.timezone.utc)
                    if st.st_mtime <= its.timestamp() + 1:
                        return self._send(304, b"", extra=extra)
                except (TypeError, ValueError, OverflowError):
                    pass

        # JSON/HTML/JS/CSS 需要 gzip；其它资源（尤其大量题图）不必整体载入内存。
        if is_text:
            try:
                with open(path, "rb") as f:
                    data = f.read()
            except OSError:
                return self._send(404, {"error": "not found"})
            return self._send(200, data, ctype, extra=extra, gz_key=(path, st.st_size, int(st.st_mtime)))

        try:
            stream = open(path, "rb")
        except OSError:
            return self._send(404, {"error": "not found"})
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(st.st_size))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        if not extra or "Cache-Control" not in extra:
            self.send_header("Cache-Control", "no-store")
        for key, value in extra.items():
            self.send_header(key, value)
        self.end_headers()
        try:
            if self.command != "HEAD":
                shutil.copyfileobj(stream, self.wfile, 1024 * 1024)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        finally:
            stream.close()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(u.path)
        qs = urllib.parse.parse_qs(u.query)
        g = lambda k, d="": (qs.get(k) or [d])[0]

        if path == "/" or path == "/index.html":
            return self._file(os.path.join(STATIC, "index.html"), cache=True, revalidate=True)
        if path == "/ops" or path == "/ops/":
            # 未配置口令 → 404，连"这里有个后台"都不暴露
            if not ops_enabled():
                return self._send(404, {"error": "no route"})
            fp = os.path.join(OPS_DIR, "index.html")
            return self._file(fp, cache=False)
        if path.startswith("/ops/api/"):
            return self.ops_api(path[len("/ops/api/"):], g)

        if path == "/api/version":
            # 轻量版本探针：更新重启后前端轮询它判断新进程是否已就绪
            return self._send(200, {"ok": True, "version": app_ver(), "ts": int(time.time())},
                              extra={"Cache-Control": "no-store"})
        if path == "/favicon.ico":
            return self._send(200, b"", "image/x-icon")
        if path == "/sw.js":
            # Service Worker 必须从根路径发出，作用域才能覆盖整站；
            # 同时给 Service-Worker-Allowed 兜底，并禁止缓存以便随时更新策略。
            try:
                with open(os.path.join(STATIC, "sw.js"), "rb") as f:
                    data = f.read()
                # SW 版本号以 index.html 的 kg-app-ver 为唯一来源，避免三处手改漏一处
                data = data.replace(b"__APP_VER__", app_ver().encode())
            except Exception:
                return self._send(404, {"error": "not found"})
            return self._send(200, data, "application/javascript; charset=utf-8",
                              extra={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})
        if path.startswith("/static/"):
            fp = os.path.join(STATIC, path[len("/static/"):])
            if not _is_within_directory(fp, STATIC):
                return self._send(403, {"error": "forbidden"})
            # 页面脚本/样式：内容随 ?v= 版本串变化 → 强缓存 30 天，版本升级即换 URL 必回源，
            # 日常访问零协商 RTT（此前 no-cache 每次都多付一个往返）
            if fp.endswith(".js") or fp.endswith(".css"):
                return self._file(fp, cache=True, max_age=2592000)
            return self._file(fp, cache=True, max_age=600)
        if path.startswith("/90-图片/"):
            rel = path[len("/90-图片/"):]
            fp = os.path.join(IMG_ROOT, rel)
            if not _is_within_directory(fp, IMG_ROOT):
                return self._send(403, {"error": "forbidden"})
            if not os.path.exists(fp):  # 缺图兜底：返回"图片暂缺"占位 WebP，避免破图图标
                fp = os.path.join(IMG_ROOT, "__missing__.webp")
            return self._file(fp, cache=True, max_age=2592000)  # 图片内容不变，长缓存省回源
        if path.startswith("/api/"):
            borrow()   # 本请求独占一条连接（多线程不再共用，杜绝 database is locked）
            viewas_clear()          # 线程会复用：先清掉上一次可能残留的代看身份
            try:
                sid = (g("as") or "").strip()
                if sid:
                    me = auth_uid(g("token"))
                    if not me:
                        raise Unauthorized()
                    if not viewas_enter(me, sid):
                        return self._send(403, {"error": "代看权限已失效，请返回陪伴页重新进入", "code": "viewas_expired"})
                    if path not in VIEWAS_READ_ALLOW:
                        return self._send(403, {"error": "此接口不支持代看视角", "code": "viewas_denied"})
                return self.api(path, g)
            except Unauthorized:
                return self._send(401, {"error": "未登录或登录已失效，请重新登录"})
            except Forbidden:
                return self._send(403, {"error": "无权限：仅管理员可执行此操作"})
            except Exception as e:
                import traceback; traceback.print_exc()
                return self._send(500, {"error": str(e)})
            finally:
                viewas_clear()
                unborrow()
        return self._send(404, {"error": "no route"})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(u.path)
        n = int(self.headers.get("Content-Length") or 0)
        if path == "/api/workspace" and not 0 <= n <= 700_000:
            self.close_connection = True
            return self._send(413, {"error": "个性化设置请求过大"})
        raw = self.rfile.read(n) if n else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            return self._send(400, {"error": "请求必须是 JSON 对象"})
        if path in ("/ops/api/login", "/ops/api/logout"):
            return self.ops_post(path, payload)
        # 代看是只读的：任何写请求都不接受 as（URL 或 body 都不收）。
        # 若不拦，请求会以「我以为在改他」的印象写进自己的账号，数据就错位了。
        if payload.get("as") or "as=" in (u.query or ""):
            return self._send(403, {"error": "查看视角为只读，不能修改数据"})

        routes = {
            "/api/grade": self.api_grade,
            # 今日回溯：组 / 逐题作答状态
            "/api/practice/start": self.api_practice_start,
            "/api/practice/mark": self.api_practice_mark,
            "/api/practice/regrade": self.api_practice_regrade,
            "/api/practice/end": self.api_practice_end,
            "/api/practice/abort": self.api_practice_abort,
            "/api/practice/swap": self.api_practice_swap,
            "/api/practice/drop": self.api_practice_drop,
            "/api/practice/delete": self.api_practice_delete,
            "/api/note": self.api_note,
            "/api/fav": self.api_fav,
            "/api/review-intervals": self.api_review_intervals,
            "/api/discard": self.api_discard,
            "/api/import/mydata": self.api_import_mydata,
            "/api/goal": self.api_goal,
            "/api/pacing": self.api_pacing,
            "/api/review/settings": self.api_review_settings,
            "/api/doubt": self.api_doubt,
            "/api/exam/submit": self.api_exam_submit,
            "/api/exam/delete": self.api_exam_delete,
            "/api/users/rename": self.api_users_rename,
            "/api/users/delete": self.api_users_delete,
            "/api/account/reset-practice": self.api_account_reset,
            "/api/study-time": self.api_study_time,
            "/api/prefs": self.api_prefs,
            # 多端续做：进度快照与按题号取题
            "/api/session": self.api_session_save,
            "/api/session/cards": self.api_session_cards,
            "/api/workspace": self.api_workspace,
            # 陪伴者（只读督导）
            "/api/live/ping": self.api_live_ping,
            "/api/teacher/register": self.api_teacher_register,
            "/api/teacher/link": self.api_teacher_link,
            "/api/teacher/unlink": self.api_teacher_unlink,
            "/api/teacher/detach": self.api_teacher_detach,
            "/api/teacher/encourage": self.api_teacher_encourage,
            "/api/teacher/encourage/delete": self.api_teacher_encourage_delete,
            "/api/linkcode": self.api_linkcode,
            "/api/push": self.api_push,
            "/api/push/read": self.api_push_read,
            "/api/encourage/reply": self.api_encourage_reply,
            # 账号：注册 / 登录 / 退出 / 改密码 / 老账号补设密码
            "/api/auth/register": self.api_auth_register,
            "/api/auth/login": self.api_auth_login,
            "/api/auth/logout": self.api_auth_logout,
            "/api/auth/guest": self.api_auth_guest,
            "/api/auth/upgrade": self.api_auth_upgrade,
            "/api/auth/password": self.api_auth_password,
            "/api/auth/claim": self.api_auth_claim,
            # 管理员：管理其它账号（改名称/用户名/密码、删除）
            "/api/admin/account/update": self.api_admin_account_update,
            "/api/admin/account/delete": self.api_admin_account_delete,
            "/api/admin/recalc-study": self.api_admin_recalc_study,
            "/api/admin/recalc-hard": self.api_admin_recalc_hard,
            "/api/admin/purge-untouched": self.api_admin_purge_untouched,
            "/api/admin/paper/import": self.api_admin_paper_import,
            "/api/admin/paper/lock": self.api_admin_paper_lock,
            "/api/qbanks/meta": self.api_qbanks_meta,
            "/api/qbanks/ignore": self.api_qbanks_ignore,
            "/api/qbanks/import": self.api_qbanks_import,
            "/api/qbanks/delete": self.api_qbanks_delete,
            "/api/qbanks/from-paper": self.api_qbanks_from_paper,
            "/api/backup/run": self.api_backup_run,
            "/api/backup/restore": self.api_backup_restore,
            "/api/backup/delete": self.api_backup_delete,
            "/api/user-backup/run": self.api_user_backup_run,
            "/api/user-backup/restore": self.api_user_backup_restore,
            "/api/user-backup/delete": self.api_user_backup_delete,
            "/api/announcement": self.api_announcement,
            "/api/announcement/read": self.api_announcement_read,
            "/api/admin/announcement": self.api_admin_announcement,
            # 管理员：应用更新（拉取 GitHub 最新版本 → 替换代码 → 自动重启）
            "/api/admin/update/config": self.api_admin_update_config,
            "/api/admin/update/check": self.api_admin_update_check,
            "/api/admin/update/apply": self.api_admin_update_apply,
            "/api/admin/update/rollback": self.api_admin_update_rollback,
        }
        fn = routes.get(path)
        if fn:
            borrow()   # 同上：注册/登录/游客等写操作各用各的连接
            try:
                return fn(payload)
            except Unauthorized:
                return self._send(401, {"error": "未登录或登录已失效，请重新登录"})
            except Forbidden:
                return self._send(403, {"error": "无权限：仅管理员可执行此操作"})
            except Exception as e:
                import traceback; traceback.print_exc()
                return self._send(500, {"error": str(e)})
            finally:
                unborrow()
        return self._send(404, {"error": "no route"})

    def do_OPTIONS(self):
        """CORS 预检：云端接口跨源调用时浏览器会先发 OPTIONS。"""
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ---------- GET API ----------
    # ---------- 只读运营面板 ----------
    def _ops_sid(self, g):
        sid = g("sid") or self.headers.get("X-Ops-Sid") or ""
        if not sid:
            ck = self.headers.get("Cookie") or ""
            for part in ck.split(";"):
                k, _, v = part.strip().partition("=")
                if k == "kg_ops":
                    sid = v
        return sid

    def _ops_guard(self, g):
        """返回 True 表示已鉴权；否则已自行响应 401/429，调用方直接 return。"""
        if not ops_enabled():
            self._send(404, {"error": "no route"})
            return False
        if not ops_check(self._ops_sid(g)):
            self._send(401, {"error": "需要运营口令"})
            return False
        return True

    def ops_post(self, path, p):
        ip = self.client_address[0]
        if not ops_enabled():
            return self._send(404, {"error": "no route"})
        if path == "/ops/api/logout":
            ops_drop(self._ops_sid(lambda k, d="": (p.get(k) or d)))
            return self._send(200, {"ok": True}, extra={
                "Set-Cookie": "kg_ops=; Path=/ops; Max-Age=0; HttpOnly; SameSite=Strict"})
        # 登录
        if not _ops_rate_ok(ip):
            return self._send(429, {"error": "尝试过于频繁，请 10 分钟后再试"})
        got = (p.get("token") or "").strip()
        if not got or not secrets.compare_digest(got, OPS_TOKEN):
            _ops_fail(ip)
            time.sleep(0.4)          # 拖慢暴力猜解
            return self._send(401, {"error": "口令不正确"})
        sid = ops_issue()
        return self._send(200, {"ok": True}, extra={
            "Set-Cookie": "kg_ops=%s; Path=/ops; Max-Age=%d; HttpOnly; SameSite=Strict" % (sid, _OPS_TTL)})

    def ops_api(self, name, g):
        if not self._ops_guard(g):
            return
        borrow()          # 只读也要独立连接：不与主站请求抢同一条连接
        try:
            if name == "overview":
                return self._send(200, ops_overview(_int(g("days"), 30)))
            if name == "health":
                return self._send(200, ops_health())
            if name == "session":
                return self._send(200, {"ok": True, "scope": "正式账号" if _OPS_HIDE_ANON else "含游客"})
            return self._send(404, {"error": "no such ops api"})
        except Exception as e:
            import traceback; traceback.print_exc()
            return self._send(500, {"error": str(e)})
        finally:
            unborrow()

    def api(self, path, g):
        # 管理员：应用更新状态（含后台任务进度）；放在带异常包裹的 API 主干里，未登录/非管理员返回 401/403
        if path == "/api/admin/update/status":
            need_admin(g("token"))
            return self._send(200, self._update_status_payload())
        # 完整数据备份（导出）
        if path == "/api/export/mydata":
            return self.api_export_mydata({"token": g("token")})
        if path == "/api/announcement":
            return self.api_announcement({"token": g("token")})
        if path == "/api/user-backup/config":
            return self.api_user_backup_config({"token": g("token")})
        if path == "/api/bootstrap":
            mods = q_all("SELECT module, COUNT(*) n FROM qdb.questions GROUP BY module ORDER BY n DESC")
            cats = q_all("SELECT module, category, COUNT(*) n FROM qdb.questions GROUP BY module,category ORDER BY n DESC")
            total = q_one("SELECT COUNT(*) n FROM qdb.questions")["n"]
            boot_uid = getattr(_VIEW, "uid", None) or auth_uid(g("token"))
            banks = qbanks_meta(boot_uid, is_admin(boot_uid))
            banked = len(_QBANK_OF_QID)
            return self._send(200, {"total": total, "modules": mods, "categories": cats, "today": today(),
                                    "qbanks": banks, "banked": banked,
                                    "builtin": max(0, total - banked)})

        # ---------- 复习计划：未来逐日到期题数 ----------
        if path == "/api/review/plan":
            return self.api_review_plan({"token": g("token"), "module": g("module"), "category": g("category")})

        # ---------- 今日回溯：按组回看当天练过的题，以及「对答案那一刻」的状态 ----------
        if path == "/api/practice/today":
            uid = need_uid(g("token"))
            return self._send(200, self._today_payload(uid, g("date")))

        if path == "/api/practice/group":
            uid = need_uid(g("token"))
            got = self._group_payload(uid, g("gid"))
            if not got:
                return self._send(404, {"error": "没有这组练习记录"})
            gp, items = got
            # full=1：把每题的完整卡片（材料/选项/官方解析/收藏）一起带回，
            # 让回溯能直接复用「交卷后解析」那套界面，不用逐题再请求
            group_day = (g("day") or "").strip()
            if group_day and gp.get("mode") == "exam" and g("full") != "1":
                items = [x for x in items if str(x.get("answered_at") or x.get("graded_at") or "")[:10] == group_day]
            if g("full") == "1":
                ids = [x["id"] for x in items if x.get("id")]
                cards = {}
                if ids:
                    ph = ",".join("?" * len(ids))
                    for r in q_all(f"SELECT * FROM qdb.questions WHERE id IN ({ph})", ids):
                        cards[r["id"]] = clean_card(r, reveal=True, uid=uid)
                for x in items:
                    x["card"] = cards.get(x.get("id"))
            return self._send(200, {"ok": True, "group": gp, "items": items})


        # ---------- 陪伴者（只读督导）：陪读列表 / 陪读详情 / 实时看板 / 鼓励信息 ----------
        if path == "/api/teacher/students":
            uid = need_uid(g("token"))
            # 双向：我作为「陪伴者」绑的人 + 我作为「被陪伴者」绑我的人，都算我陪伴圈里的人
            rows = q_all("""SELECT u.id, u.name, u.username, MIN(l.created) linked,
                                   MAX(CASE WHEN l.teacher_uid=? THEN 1 ELSE 0 END) is_mine
                            FROM teacher_links l JOIN users u
                              ON u.id = CASE WHEN l.teacher_uid=? THEN l.student_uid ELSE l.teacher_uid END
                            WHERE l.teacher_uid=? OR l.student_uid=?
                            GROUP BY u.id ORDER BY linked DESC""", (uid, uid, uid, uid))
            out = []
            for r in rows:
                b = self._student_brief(r["id"])
                b.update({"id": r["id"], "name": r["name"], "username": r["username"], "linked": r["linked"]})
                out.append(b)
            out.sort(key=lambda x: str(x.get("last_ts") or ""), reverse=True)
            out.sort(key=lambda x: 0 if x.get("online") else 1)   # 正在答题的排最前
            return self._send(200, {"ok": True, "students": out})

        if path == "/api/teacher/student":
            uid = need_uid(g("token"))
            sid = (g("uid") or "").strip()
            if not link_ok(uid, sid):
                return self._send(403, {"error": "没有该陪读的查看权限"})
            u = q_one("""SELECT id, name, username, created, IFNULL(anon,0) anon,
                                IFNULL(role,'student') role FROM users WHERE id=?""", (sid,))
            days = q_all("""SELECT day, ms FROM study_time WHERE uid=? AND day>=date(?,'-13 day') ORDER BY day""",
                         (sid, today()))
            # 最近作答：与「今日已练习」同一份流水（练习分组 + 旧 reviews），
            # 否则先答后对里没自评的题根本不会出现在陪伴者眼前
            recent = answer_recent(sid, 40)
            for x in recent:
                x["stem"] = plain_text(x["stem"], 120)
                x["right"] = int(x["correct"] or 0) == 1
            wrong = q_all("""SELECT x.qid, x.wrong, x.due, x.wb_status, s.id, s.module, s.category, s.stem
                             FROM srs x JOIN qdb.questions s ON s.qid=x.qid
                             WHERE x.user_id=? AND x.wrong>0
                             ORDER BY x.wrong DESC, x.due ASC LIMIT 20""", (sid,))
            for x in wrong:
                x["stem"] = plain_text(x["stem"], 140)
            exams = q_all("""SELECT id,title,total,correct,score,duration,ts FROM exam_history
                             WHERE user_id=? ORDER BY id DESC LIMIT 10""", (sid,))
            return self._send(200, {"ok": True, "student": u, "brief": self._student_brief(sid, full=True),
                                    "days": days, "recent": recent, "wrong": wrong, "exams": exams})

        if path == "/api/teacher/question":
            # 陪伴者点开陪读做过的题：只读查看整道题（题干 / 材料 / 选项 / 答案 / 解析）
            uid = need_uid(g("token"))
            sid = (g("uid") or "").strip()
            if not link_ok(uid, sid):
                return self._send(403, {"error": "没有该陪读的查看权限"})
            qid = (g("qid") or "").strip()
            qidn = _int(g("id"), 0)
            row = (q_one("SELECT * FROM qdb.questions WHERE id=?", (qidn,)) if qidn
                   else q_one("SELECT * FROM qdb.questions WHERE qid=?", (qid,)))
            if not row:
                return self._send(404, {"error": "题目不存在"})
            srs = q_one("""SELECT status, due, interval, correct, wrong FROM srs
                            WHERE user_id=? AND qid=?""", (sid, row["qid"]))
            hist = q_all("""SELECT ts, grade, IFNULL(timeout,0) timeout FROM reviews
                            WHERE user_id=? AND qid=? ORDER BY id DESC LIMIT 10""", (sid, row["qid"]))
            for h in hist:
                h["right"] = int(h["grade"] or 0) >= 3
            return self._send(200, {"ok": True, "card": clean_card(row, reveal=True, uid=sid),
                                    "srs": srs, "history": hist})

        if path == "/api/teacher/live":
            uid = need_uid(g("token"))
            sid = (g("uid") or "").strip()
            if not link_ok(uid, sid):
                return self._send(403, {"error": "没有该陪读的查看权限"})
            return self._send(200, {"ok": True, "live": live_get(sid) or {"online": False, "status": "idle"},
                                    "student": q_one("SELECT name,username FROM users WHERE id=?", (sid,))})

        if path == "/api/teacher/encouragements":
            uid = need_uid(g("token"))
            rows = q_all("""SELECT e.id, e.text, e.ts, e.student_uid,
                                   CASE WHEN IFNULL(e.image,'')='' THEN 0 ELSE 1 END has_img,
                                   IFNULL(su.name,'全部陪读') target_name
                            FROM encouragements e LEFT JOIN users su ON su.id=e.student_uid
                            WHERE e.teacher_uid=? AND IFNULL(e.parent_id,0)=0
                            ORDER BY e.id DESC LIMIT 30""", (uid,))
            # 每条寄语下按陪读分组，给出「谁回过、回了什么、我还有几条没看」
            reps = q_all("""SELECT r.id, r.parent_id, r.text, r.ts, r.student_uid, r.role,
                                   IFNULL(r.read_ts,'') read_ts,
                                   CASE WHEN IFNULL(r.image,'')='' THEN 0 ELSE 1 END has_img,
                                   IFNULL(su.name, su.username) author_name
                            FROM encouragements r LEFT JOIN users su ON su.id=r.student_uid
                            WHERE r.teacher_uid=? AND IFNULL(r.parent_id,0)>0
                            ORDER BY r.id""", (uid,))
            by_root = {}
            for r in reps:
                if r["role"] == "student":
                    t = by_root.setdefault(r["parent_id"], {}).setdefault(
                        r["student_uid"], {"sid": r["student_uid"], "name": r["author_name"],
                                           "n": 0, "unread": 0, "last_ts": "", "last_text": ""})
                    t["n"] += 1
                    t["last_ts"] = r["ts"]
                    t["last_text"] = r["text"] or ("［图片］" if r["has_img"] else "")
                    if not r["read_ts"]:
                        t["unread"] += 1
            for e in rows:
                th = list((by_root.get(e["id"]) or {}).values())
                th.sort(key=lambda x: x["last_ts"] or "", reverse=True)
                e["threads"] = th
                e["reply_n"] = sum(t["n"] for t in th)
                e["unread"] = sum(t["unread"] for t in th)
                e["last_ts"] = th[0]["last_ts"] if th else ""
                e["last_text"] = th[0]["last_text"] if th else ""
                e["last_name"] = th[0]["name"] if th else ""
            return self._send(200, {"ok": True, "items": rows})

        if path == "/api/push/list":
            return self.api_push_list({"token": g("token"), "box": g("box", "in")})

        if path == "/api/coach/peers":
            # 陪伴者模块首页：我陪伴的人 / 我的陪伴者（双向关系各取一侧）
            uid = need_uid(g("token"))
            rows = q_all("""SELECT u.id, u.name, u.username, MIN(l.created) linked,
                                   MAX(CASE WHEN l.teacher_uid=? THEN 1 ELSE 0 END) is_mine
                            FROM teacher_links l JOIN users u
                              ON u.id = CASE WHEN l.teacher_uid=? THEN l.student_uid ELSE l.teacher_uid END
                            WHERE l.teacher_uid=? OR l.student_uid=?
                            GROUP BY u.id ORDER BY linked DESC""", (uid, uid, uid, uid))
            out = []
            for r in rows:
                b = self._student_brief(r["id"])
                b.update({"id": r["id"], "name": r["name"], "username": r["username"],
                          "linked": r["linked"], "is_mine": bool(r["is_mine"])})
                out.append(b)
            out.sort(key=lambda x: (0 if x.get("online") else 1, str(x.get("last_ts") or "")), reverse=False)
            return self._send(200, {"ok": True, "peers": out,
                                    "code": (q_one("SELECT IFNULL(link_code,'') c FROM users WHERE id=?",
                                                   (uid,)) or {}).get("c", "")})

        if path == "/api/coach/live":
            # 代看时的实时卡：只读进程内存里的答题心跳，权限同样来自双向陪伴关系。
            # 用真实 token 解析 uid（不能用 need_uid：代看中它会返回对方，等于自己校验自己）。
            me = auth_uid(g("token"))
            sid = (g("uid") or "").strip()
            if not me or not sid or not link_ok(me, sid):
                return self._send(403, {"error": "没有该陪读的查看权限"})
            u = q_one("SELECT id,name,username FROM users WHERE id=?", (sid,))
            if not u:
                return self._send(404, {"error": "账号不存在"})
            live = live_get(sid) or {"online": False, "status": "idle"}
            return self._send(200, {"ok": True, "live": live, "student": u})

        if path == "/api/coach/today":
            # 陪伴者看某位陪读的「今日回溯」：只读，权限来自双向陪伴关系。
            # 与陪读自己的 /api/practice/today 用同一个 _today_payload，口径完全一致。
            uid = need_uid(g("token"))
            sid = (g("uid") or "").strip()
            if not link_ok(uid, sid):
                return self._send(403, {"error": "没有该陪读的查看权限"})
            payload = self._today_payload(sid, g("date"))
            payload["uid"] = sid
            payload["student"] = q_one("SELECT id,name,username FROM users WHERE id=?", (sid,))
            return self._send(200, payload)

        if path == "/api/coach/group":
            # 陪伴者看某一组的逐题明细（含陪读在这一组的笔记）
            uid = need_uid(g("token"))
            sid = (g("uid") or "").strip()
            if not link_ok(uid, sid):
                return self._send(403, {"error": "没有该陪读的查看权限"})
            got = self._group_payload(sid, g("gid"), with_note=True)
            if not got:
                return self._send(404, {"error": "没有这组练习记录"})
            gp, items = got
            return self._send(200, {"ok": True, "group": gp, "items": items})

        if path == "/api/teacher/mine":
            uid = need_uid(g("token"))
            rows = q_all("""SELECT t.id, t.name, t.username, l.created FROM teacher_links l
                            JOIN users t ON t.id=l.teacher_uid
                            WHERE l.student_uid=? ORDER BY l.created""", (uid,))
            return self._send(200, {"ok": True, "teachers": rows})

        if path == "/api/encourage":
            uid = need_uid(g("token"))
            rows = q_all("""SELECT e.id, e.text, e.ts, e.student_uid,
                                   CASE WHEN IFNULL(e.image,'')='' THEN 0 ELSE 1 END has_img,
                                   IFNULL(t.name, t.username) teacher_name
                            FROM encouragements e
                            JOIN teacher_links l ON l.teacher_uid=e.teacher_uid AND l.student_uid=?
                            LEFT JOIN users t ON t.id=e.teacher_uid
                            WHERE IFNULL(e.parent_id,0)=0 AND (e.student_uid='*' OR e.student_uid=?)
                            ORDER BY e.id DESC LIMIT 6""", (uid, uid))
            reps = q_all("""SELECT r.parent_id, r.text, r.ts, r.role, IFNULL(r.read_ts,'') read_ts,
                                   CASE WHEN IFNULL(r.image,'')='' THEN 0 ELSE 1 END has_img
                            FROM encouragements r
                            WHERE r.student_uid=? AND IFNULL(r.parent_id,0)>0
                            ORDER BY r.id""", (uid,))
            by_root = {}
            for r in reps:
                b = by_root.setdefault(r["parent_id"], {"n": 0, "unread": 0, "last_ts": "", "last_text": "", "last_role": ""})
                b["n"] += 1
                b["last_ts"] = r["ts"]
                b["last_text"] = r["text"] or ("［图片］" if r["has_img"] else "")
                b["last_role"] = r["role"]
                if r["role"] == "teacher" and not r["read_ts"]:
                    b["unread"] += 1
            for e in rows:
                b = by_root.get(e["id"]) or {"n": 0, "unread": 0, "last_ts": "", "last_text": "", "last_role": ""}
                e.update(b)
            return self._send(200, {"ok": True, "items": rows})

        if path == "/api/encourage/unread":
            # 陪读看「陪伴者回复了几条没读」，陪伴者看「陪读回复了几条没读」
            uid = need_uid(g("token"))
            if user_role(uid) == "teacher":
                n = q_one("""SELECT COUNT(*) n FROM encouragements
                             WHERE teacher_uid=? AND role='student' AND IFNULL(read_ts,'')=''
                               AND IFNULL(parent_id,0)>0""", (uid,))["n"]
            else:
                n = q_one("""SELECT COUNT(*) n FROM encouragements
                             WHERE student_uid=? AND role='teacher' AND IFNULL(read_ts,'')=''
                               AND IFNULL(parent_id,0)>0""", (uid,))["n"]
            return self._send(200, {"ok": True, "n": n})

        if path == "/api/encourage/thread":
            # 一条寄语 = 一个会话线程；陪伴者侧按 (寄语, 陪读) 打开，陪读侧就是自己那条
            uid = need_uid(g("token"))
            rid = _int(g("id"), 0)
            root = q_one("""SELECT e.id, e.text, e.ts, e.teacher_uid, e.student_uid,
                                   CASE WHEN IFNULL(e.image,'')='' THEN 0 ELSE 1 END has_img,
                                   IFNULL(t.name, t.username) teacher_name,
                                   IFNULL(su.name,'全部陪读') target_name
                            FROM encouragements e
                            LEFT JOIN users t ON t.id=e.teacher_uid
                            LEFT JOIN users su ON su.id=e.student_uid
                            WHERE e.id=? AND IFNULL(e.parent_id,0)=0""", (rid,))
            if not root:
                return self._send(404, {"error": "这条寄语不存在"})
            is_t = user_role(uid) == "teacher"
            if is_t:
                if root["teacher_uid"] != uid:
                    return self._send(403, {"error": "只能查看自己发布的寄语"})
                sid = (g("sid") or "").strip()
                if not sid and root["student_uid"] != "*":
                    sid = root["student_uid"]
                if sid and not link_ok(uid, sid):
                    return self._send(403, {"error": "没有该陪读的查看权限"})
            else:
                sid = uid
                if (root["student_uid"] not in ("*", uid)) or not link_ok(root["teacher_uid"], uid):
                    return self._send(403, {"error": "没有这条寄语的查看权限"})
            if sid:
                msgs = q_all("""SELECT r.id, r.text, r.ts, r.role, r.student_uid,
                                       CASE WHEN IFNULL(r.image,'')='' THEN 0 ELSE 1 END has_img,
                                       IFNULL(su.name, su.username) author_name
                                FROM encouragements r LEFT JOIN users su ON su.id=r.student_uid
                                WHERE r.id=? OR (r.parent_id=? AND r.student_uid=?)
                                ORDER BY r.id""", (rid, rid, sid))
            else:
                msgs = [dict(root, role="teacher", author_name=root["teacher_name"])]
            for m in msgs:
                # 陪伴者发的消息作者就是这位陪伴者；陪读发的取自己的名字
                m["author_name"] = (root["teacher_name"] if m.get("role") == "teacher"
                                    else (m.get("author_name") or "陪读"))
            # 打开即已读：只看「对端发给我的」那几条，不碰自己发的
            with _LOCK:
                if is_t and sid:
                    db().execute("""UPDATE encouragements SET read_ts=?
                                    WHERE parent_id=? AND role='student' AND student_uid=?
                                      AND IFNULL(read_ts,'')=''""", (now(), rid, sid))
                elif not is_t:
                    db().execute("""UPDATE encouragements SET read_ts=?
                                    WHERE parent_id=? AND role='teacher' AND student_uid=?
                                      AND IFNULL(read_ts,'')=''""", (now(), rid, uid))
                db().commit()
            partner = (root["target_name"] if not is_t else
                       (q_one("SELECT IFNULL(name,username) nm FROM users WHERE id=?", (sid,)) or {}).get("nm", "陪读"))
            return self._send(200, {"ok": True, "root": root, "messages": msgs,
                                    "sid": sid or "", "is_teacher": is_t, "partner": partner or "陪读"})

        if path == "/api/encourage/img":
            uid = need_uid(g("token"))
            eid = _int(g("id"), 0)
            r = q_one("SELECT id, teacher_uid, student_uid, image FROM encouragements WHERE id=?", (eid,))
            if not r or not r["image"]:
                return self._send(404, {"error": "图片不存在"})
            allowed = (r["teacher_uid"] == uid or r["student_uid"] == uid
                       or (r["student_uid"] == "*" and link_ok(r["teacher_uid"], uid)))
            if not allowed:
                return self._send(403, {"error": "没有权限"})
            m = re.match(r"data:(image/[A-Za-z0-9.+-]+);base64,(.+)", r["image"], re.S)
            if not m:
                return self._send(404, {"error": "图片格式异常"})
            try:
                data = base64.b64decode(m.group(2))
            except Exception:
                return self._send(404, {"error": "图片数据损坏"})
            return self._send(200, data, m.group(1),
                              extra={"Cache-Control": "private, max-age=86400"})

        if path == "/api/workspace":
            uid = need_uid(g("token"))
            return self._send(200, {"ok": True, "workspace": workspace_preferences(uid, today())})

        if path == "/api/session":
            # 多端续做：取回账号里最近一次的练习进度骨架（换设备接着做的唯一来源）。
            # 与 /api/prefs 分开存：偏好像素级同步走合并语义，进度是「整份覆盖 + 时间戳大的赢」。
            uid = need_uid(g("token"))
            key = (g("key") or "main")[:40]
            row = q_one("SELECT data, saved_at FROM practice_snapshots WHERE uid=? AND key=?", (uid, key))
            data = None
            if row and row["data"]:
                try:
                    data = json.loads(row["data"])
                except Exception:
                    data = None
            if not isinstance(data, dict):
                data = None
            return self._send(200, {"ok": True, "data": data,
                                    "saved_at": row["saved_at"] if row else ""})

        if path == "/api/prefs":
            # 本机偏好（主题、字号、答题模式、限时、题量、宽度、右键手势、已做缓存）随应用账号走，不再依赖 WorkBuddy 云账号
            uid = need_uid(g("token"))
            raw = get_user_setting(uid, "prefs")
            data = {}
            if raw:
                try:
                    data = json.loads(raw) or {}
                except Exception:
                    data = {}
            if not isinstance(data, dict):
                data = {}
            data.pop("navOrder", None)  # 旧备份中的入口顺序已停用，不再同步
            return self._send(200, {"ok": True, "prefs": data,
                                    "updated": get_user_setting(uid, "prefs_at", "")})

        if path == "/api/stats":
            t = today(); uid = need_uid(g("token"))
            LIVE = srs_live("srs")
            learned = q_one(f"SELECT COUNT(*) n FROM srs WHERE user_id=? AND {LIVE}", (uid,))["n"]
            total_q = q_total()
            # 丢弃的题不会再被抽到，不能算进「未学新题」的可做池
            dropped_n = q_one("SELECT COUNT(*) n FROM discarded WHERE uid=?", (uid,))["n"]
            due_new = max(0, total_q - learned - dropped_n)   # 没进度行的题都算新题，不必预铺行
            due_rev = q_one(f"SELECT COUNT(*) n FROM srs WHERE user_id=? AND {LIVE} AND due<=?",
                            (uid, t))["n"]
            # 今日已练习 = 今日完成（已判分）的题数，与「今日回溯」里的已答题数同一口径
            studied_today = done_by_day(uid, t).get(t, 0)
            # 今日学习 / 今日复习分开计数：新题和模考属于学习，只有复习组占用复习目标。
            # 模考按逐题实际作答日期归属；未作答题不计入学习题数。
            new_today = q_one("""SELECT COUNT(*) n FROM practice_items it
                                 JOIN practice_groups gp ON gp.gid=it.gid
                                 WHERE gp.uid=? AND gp.mode IN ('new','exam')
                                   AND date(CASE WHEN gp.mode='exam'
                                                 THEN COALESCE(NULLIF(it.answered_at,''),it.graded_at)
                                                 ELSE it.graded_at END)=?
                                   AND it.graded_at IS NOT NULL AND IFNULL(it.dropped,0)=0
                                   AND (gp.mode<>'exam' OR TRIM(IFNULL(it.choice,''))<>'')""",
                              (uid, t))["n"]
            review_today = q_one("""SELECT COUNT(*) n FROM practice_items it
                                    JOIN practice_groups gp ON gp.gid=it.gid
                                    WHERE gp.uid=? AND gp.mode='review' AND date(it.graded_at)=?
                                      AND it.graded_at IS NOT NULL AND IFNULL(it.dropped,0)=0""",
                                 (uid, t))["n"]
            # 新题时长只统计纯新题组里已判分、未丢弃的逐题用时，日期与练习回溯一致。
            next_day = (datetime.date.fromisoformat(t) + datetime.timedelta(days=1)).isoformat()
            new_time = q_one("""SELECT COALESCE(SUM(it.ms), 0) ms
                                FROM practice_groups gp JOIN practice_items it ON it.gid=gp.gid
                                WHERE gp.uid=? AND gp.mode='new' AND gp.started>=? AND gp.started<?
                                  AND it.graded_at IS NOT NULL AND IFNULL(it.dropped,0)=0""", (uid, t, next_day))
            # 学习时长：ms 是总时长，下面三段是它的拆解（做题 / 看解析 / 复习）
            st_today = q_one("""SELECT ms, IFNULL(answer_ms,0) answer_ms, IFNULL(analysis_ms,0) analysis_ms,
                                       IFNULL(review_ms,0) review_ms
                                FROM study_time WHERE uid=? AND day=?""", (uid, t))
            st_total = q_one("""SELECT SUM(ms) s, SUM(IFNULL(answer_ms,0)) a, SUM(IFNULL(analysis_ms,0)) an,
                                       SUM(IFNULL(review_ms,0)) r FROM study_time WHERE uid=?""", (uid,))
            today_parts = {"answer": int((st_today or {}).get("answer_ms") or 0),
                           "analysis": int((st_today or {}).get("analysis_ms") or 0),
                           "review": int((st_today or {}).get("review_ms") or 0)}
            total_parts = {"answer": int((st_total or {}).get("a") or 0),
                           "analysis": int((st_total or {}).get("an") or 0),
                           "review": int((st_total or {}).get("r") or 0)}
            wrong_n = q_one(f"SELECT COUNT(*) n FROM srs WHERE user_id=? AND wrong>0 AND {LIVE}",
                            (uid,))["n"]
            # 累计复习题次：reviews 里每评一次算一次，用来和「今日待复习」配对展示
            review_total = q_one("SELECT COUNT(*) n FROM reviews WHERE user_id=?", (uid,))["n"]
            fav_n = q_one("SELECT COUNT(*) n FROM favorites WHERE user_id=?", (uid,))["n"]
            by_mod = q_all(f"""SELECT q.module m, COUNT(*) total,
                              SUM(CASE WHEN s.qid IS NOT NULL AND {srs_live('s')} THEN 1 ELSE 0 END) learned
                              FROM qdb.questions q LEFT JOIN srs s ON s.qid=q.qid AND s.user_id=?
                              GROUP BY q.module""", (uid,))
            due_by_mod = q_all(f"""SELECT q.module m, COUNT(*) n FROM srs s JOIN qdb.questions q ON q.qid=s.qid
                                  WHERE s.user_id=? AND {srs_live('s')} AND s.due<=? GROUP BY q.module""", (uid, t))
            mastery = q_all(f"SELECT interval FROM srs WHERE user_id=? AND {LIVE}", (uid,))
            buckets = {"学习中": 0, "初记": 0, "短期": 0, "长期": 0, "稳固": 0}
            for r in mastery:
                buckets[sm2.mastery_bucket(r["interval"])] += 1
            return self._send(200, {
                "new": due_new, "due_review": due_rev, "learned": learned,
                "studied_today": studied_today, "by_module": by_mod,
                "new_today": new_today, "review_today": review_today,
                "due_by_module": due_by_mod, "mastery": buckets,
                "wrong": wrong_n, "fav": fav_n, "discarded": dropped_n,
                "ignored": q_one("SELECT COUNT(*) n FROM qbank_ignored WHERE uid=?", (uid,))["n"],
                "today_ms": int((st_today or {}).get("ms") or 0),
                "today_new_ms": int((new_time or {}).get("ms") or 0),
                "total_ms": int((st_total or {}).get("s") or 0),
                "today_parts": today_parts, "total_parts": total_parts,
                "review_total": review_total,
                "total": total_q,
            })

        if path == "/api/next":
            mode = g("mode", "mix")
            size_cap = 500 if g("mode", "mix") == "review" else 60
            size = max(1, min(size_cap, _int(g("size"), 10)))
            uid = need_uid(g("token"))
            if mode == "exam":
                # 模拟考试：整卷 / 按国考省考规则混合组卷。题量由规则决定，不受 size 上限约束。
                cards, meta = exam_compose(uid, g("exam") or "guokao", g("variant") or "", g("paper") or "")
                if cards:
                    ensure_srs_rows(uid, [c["qid"] for c in cards])
                    favs = fav_qids(uid, [c["qid"] for c in cards])
                    memo = {}
                    for ch in _chunks([c["qid"] for c in cards]):
                        for nt in q_all("SELECT qid,text,updated FROM notes WHERE user_id=? AND qid IN (%s)"
                                        % ",".join("?" * len(ch)), (uid, *ch)):
                            memo[nt["qid"]] = nt
                    for c in cards:
                        nt = memo.get(c["qid"])
                        c["note"] = nt["text"] if nt else ""
                        c["note_updated"] = nt["updated"] if nt else ""
                        c["fav"] = 1 if c["qid"] in favs else 0
                return self._send(200, {"mode": "exam", "count": len(cards), "cards": cards,
                                        "exam": meta})
            cond, args = build_where(g("module"), g("category"), g("kadian"))
            # 丢弃过的题一律不再出现（任何模式：新题 / 错题重练 / 复习到期 / 收藏 / 材料）
            cond += discard_filter(uid)
            dcl_raw = discard_filter(uid, "")           # 下面两个分支的 SQL 没有表别名
            year = g("year")
            if year in {str(y) for y in range(2020, 2027)}:
                cond += " AND q.year=?"
                args.append(year)
            ref = g("ref")
            # 题库范围：练习新题可以直接锁定某个导入题库（「在题库里答题」）
            bank_scope = (g("bank") or "").strip()
            bank_clause = ""
            if bank_scope and bank_scope not in ("all", "builtin"):
                if bank_scope not in _QBANK_BY_ID or not bank_visible(_QBANK_BY_ID.get(bank_scope),
                                                                     uid, is_admin(uid)):
                    return self._send(404, {"error": "没有这个题库"})
                seq = [x for x in bank_ids_of(bank_scope) if re.fullmatch(r"\d+", x)]
                if not seq:
                    return self._send(200, {"mode": mode, "count": 0, "cards": []})
                bank_clause = " AND q.qid IN (%s)" % ",".join("'%s'" % x for x in seq)
            elif bank_scope == "builtin":
                got = set(_QBANK_OF_QID)
                if got:
                    bank_clause = " AND q.qid NOT IN (%s)" % ",".join("'%s'" % x for x in got
                                                                      if re.fullmatch(r"\d+", x))
            # 跨次去重：排除近期已练习过的 qid（由前端传入，取最近 500 个，仅作用于新题补充分支）
            # 取尾部而不是头部：前端发的是最近做过的题，排除它们才有意义（早先取头部等于排除最老的 500 道）
            excl = g("exclude", "")
            _ex = [x.strip() for x in excl.split(",") if re.fullmatch(r"\d+", x.strip())] if excl else []
            excl_ids = _ex[-500:]
            ea = args + excl_ids
            # 进度行按需生成：LEFT JOIN 让没有进度行的题也视为「新题」，
            # 不再依赖注册时预铺 2.7 万行空白记录（那是注册慢 + 写锁长的根源）
            J = "FROM qdb.questions q LEFT JOIN srs s ON s.qid=q.qid AND s.user_id=?"
            NEW = "(s.qid IS NULL OR s.status='new')"
            excl_clause = (f" AND q.qid NOT IN ({','.join('?' * len(excl_ids))})") if excl_ids else ""
            if (_is_zlfx_scope(g("module"), bank_scope) and mode in ("new", "mix", "study", "")
                    and not g("category") and not (g("kadian") or "").strip()):
                # 资料分析练习：同一材料 5 题一组整组抽（学习页选资料分析 / 选四海资料分析题库）；
                # 指定了大类/考点时仍按单题筛，避免整组里没有命中项时抽不出题。
                rows = zlfx_pick_group_rows(
                    uid, size, cond=cond, cond_args=args, bank_clause=bank_clause,
                    exclude_qids=(excl_ids if mode == "new" else None),
                    all_new=(mode == "new"))
            elif mode == "ids":
                # 按指定 id 取题（临时标记题复盘），保持传入顺序
                ids = [int(x) for x in g("ids", "").split(",") if re.fullmatch(r"\d+", x.strip())][:200]
                if not ids:
                    rows = []
                else:
                    ph = ",".join("?" * len(ids))
                    rows = q_all(f"SELECT * FROM qdb.questions WHERE id IN ({ph}){dcl_raw}", ids)
                    order = {int(x): i for i, x in enumerate(ids)}
                    rows.sort(key=lambda r: order.get(r["id"], 9999))
            elif mode == "material":
                # 材料练习只服务「同一材料 5 题一组」：非 5 题组不再可进入
                rows = q_all(f"""SELECT * FROM qdb.questions
                                 WHERE material_ref=?{dcl_raw}
                                   AND material_ref IN (SELECT material_ref FROM qdb.questions
                                         WHERE module='资料分析' AND IFNULL(material_ref,'')<>''
                                         GROUP BY material_ref HAVING COUNT(*)=?)
                                 ORDER BY id LIMIT ?""", (ref, ZLFX_GROUP_SIZE, size))
            elif mode == "fav":
                rows = q_all(f"""SELECT q.* {J}
                                WHERE q.qid IN (SELECT qid FROM favorites WHERE user_id=?){cond}
                                ORDER BY RANDOM() LIMIT ?""", (uid, uid, *args, size))
            elif mode == "wrongredo":
                # 错题专项重练：只抽「待重练」的错题，随机打散
                # 注意：错题重练就是「再做一遍」，绝不能套用 exclude（刚做完的错题会被全部排除，
                # 表现为「今天的错题一题都抽不到」）。
                rows = q_all(f"""SELECT q.* {J}
                                WHERE s.wrong>0 AND IFNULL(s.wb_status,'active')='active'{cond}
                                ORDER BY RANDOM() LIMIT ?""", (uid, *args, size))
            elif mode == "wrong":
                rows = q_all(f"""SELECT q.* {J}
                                WHERE s.wrong>0{cond} ORDER BY s.wrong DESC, s.ease ASC LIMIT ?""",
                             (uid, *args, size))
            elif mode == "wrongreview":
                # 2026-12-18 错题复习（新增）：把「所有做错过的题」当复习池来抽，走完整复习流程。
                #   ① 口径 = s.wrong>0，不筛 wb_status（已掌握的题也保留：用户要求「所有做错过的题」）、
                #      不筛 due（错题随时可复习，不等到期），也不套 exclude（刚做错的题要能立刻抽到）；
                #   ② 分类筛选直接复用 build_where 的 cond，前端传 module / category；
                #   ③ 默认 15 题一组由前端 size=15 决定（非 review 的 size 上限 60，够用）；
                #   ④ SELECT 带 srs_* 列，供下方 review_intervals 生成四档「按此评分后几天再见」提示。
                rows = q_all(f"""SELECT q.*, s.status srs_status, s.interval srs_interval,
                                        s.repetitions srs_repetitions, s.ease srs_ease, s.lapses srs_lapses
                                {J}
                                WHERE s.wrong>0{cond}
                                ORDER BY s.wrong DESC, s.due ASC, s.ease ASC LIMIT ?""",
                             (uid, *args, size))
                # 资料分析错题按材料 5 题整组带出，整组题序连续；范围外/已丢弃不扩。
                rows = zlfx_expand_review_groups(uid, rows, size, cond, args)
            elif mode == "review":
                # 2026-11-30：每日复习「目标」不再是硬上限 —— 达到目标后仍可继续复习，
                # 因此这里不按 daily_limit 截断题量，目标只用于总览进度与提示文案。
                # today() 使用本地日期，避免 UTC 跨日造成口径错位。
                if g("timed") == "1":
                    size = 500
                # 0 仍是旧语义里的「暂停自动抽取」：返回空池，不抽题。
                if review_preferences(uid)["daily_limit"] == 0:
                    size = 0
                # 2026-12-18：复习排序三级优先级（到期池内全部 due<=today，故逾期天数>=0）
                #   ① 逾期比 = 逾期天数 / 复习间隔，越大越靠前（间隔 3 天逾期 1 天 优先于 间隔 10 天逾期 1 天）；
                #   ② 错误率 = wrong / (correct + wrong)，越高越靠前；
                #   ③ 复习间隔短的优先（未逾期时 ratio 均为 0，由 ②③ 决定次序），最后按 due、ease兜底稳定排序。
                # 分母统一用 COALESCE + MAX(...,1) 防 NULL/0 除法。
                rows = q_all(f"""SELECT q.*, s.status srs_status, s.interval srs_interval,
                                        s.repetitions srs_repetitions, s.ease srs_ease, s.lapses srs_lapses
                                {J}
                                WHERE {srs_live('s')} AND s.due<=? AND IFNULL(date(s.last_review),'')<>?{cond}
                                ORDER BY (CAST(julianday(?) - julianday(s.due) AS REAL)
                                          / MAX(COALESCE(s.interval,0),1)) DESC,
                                         (CAST(COALESCE(s.wrong,0) AS REAL)
                                          / MAX(COALESCE(s.correct,0)+COALESCE(s.wrong,0),1)) DESC,
                                         COALESCE(s.interval,0) ASC,
                                         s.due ASC,
                                         s.ease ASC LIMIT ?""", (uid, today(), today(), *args, today(), size))
                # 资料分析复习按材料 5 题一组：到期池命中组内任一题就把同组未做题整组带出
                # （组内今天已复习过的不重复塞回，计时复习半组到点后下一轮只补剩余题）。
                rows = zlfx_expand_review_groups(uid, rows, size, cond, args, skip_done_today=True)
            elif mode == "mix":
                # 重复练习题优先：答错 > 遗忘(lapses) > 到期复习（此池不受 exclude 限制，刚做错的也能立刻重练）；
                # 新题仅作补充，且排除近期已练过的，避免无意义重复。
                # 「今日题目今日不复习」：今天做过的题今天不再自动抽回来，想重做走「错题重练 / 再练今天答错的题」。
                rows = q_all(f"""SELECT q.* {J}
                                WHERE 1=1{cond} AND (s.wrong>0 OR s.lapses>0 OR ({srs_live('s')} AND s.due<=?))
                                  AND IFNULL(date(s.last_review),'')<>?
                                ORDER BY (CASE WHEN s.wrong>0 THEN 0 WHEN s.lapses>0 THEN 1 ELSE 2 END),
                                         s.due ASC, RANDOM() LIMIT ?""", (uid, today(), today(), *args, size))
                if len(rows) < size:
                    fill = q_all(f"""SELECT q.* {J}
                                    WHERE 1=1{cond} AND {NEW}{bank_clause}{ignored_filter(uid)}{paper_lock_filter()}{excl_clause} ORDER BY RANDOM() LIMIT ?""",
                                 (uid, *ea, size - len(rows)))
                    rows += fill
            else:  # new / study / exam
                rows = q_all(f"""SELECT q.* {J}
                                WHERE {NEW}{cond}{bank_clause}{ignored_filter(uid)}{paper_lock_filter()}{excl_clause} ORDER BY RANDOM() LIMIT ?""", (uid, *ea, size))
            if rows:
                ensure_srs_rows(uid, [r["qid"] for r in rows])   # 抽到的题补齐进度行（一次事务）
            cards = [clean_card(r, reveal=False) for r in rows]
            if mode in ("review", "wrongreview"):
                cfg = (get_user_setting(uid, "review_pacing", "std") or "std",
                       review_preferences(uid)["intervals"])
                for card, row in zip(cards, rows):
                    state = {
                        "status": row["srs_status"], "interval": row["srs_interval"],
                        "repetitions": row["srs_repetitions"], "ease": row["srs_ease"],
                        "lapses": row["srs_lapses"],
                    }
                    card["review_intervals"] = review_interval_table(uid, state, cfg)
            # 笔记随卡带到答题页：做题时也能直接看到 / 编辑本题的笔记（与「完整标注」「看解析」同一份）
            if cards:
                favs = fav_qids(uid, [c["qid"] for c in cards])
                memo = {}
                for ch in _chunks([c["qid"] for c in cards]):
                    for nt in q_all("SELECT qid,text,updated FROM notes WHERE user_id=? AND qid IN (%s)"
                                    % ",".join("?" * len(ch)), (uid, *ch)):
                        memo[nt["qid"]] = nt
                for c in cards:
                    nt = memo.get(c["qid"])
                    c["note"] = nt["text"] if nt else ""
                    c["note_updated"] = nt["updated"] if nt else ""
                    c["fav"] = 1 if c["qid"] in favs else 0     # 收藏状态跟着卡片走，按钮才不会永远「☆」
            review_cfg = review_preferences(uid) if mode == "review" else None
            completed_today = q_one("""SELECT COUNT(*) n FROM practice_items it
                                      JOIN practice_groups gp ON gp.gid=it.gid
                                      WHERE gp.uid=? AND gp.mode='review' AND date(gp.started)=?
                                        AND it.graded_at IS NOT NULL AND IFNULL(it.dropped,0)=0""", (uid, today()))["n"] if mode == "review" else 0
            review_remaining = max(0, review_cfg["daily_limit"] - completed_today) if review_cfg else None
            return self._send(200, {"mode": mode, "count": len(rows), "cards": cards,
                                    "review_settings": review_cfg,
                                    "review_completed": completed_today,
                                    "review_remaining": max(0, review_cfg["daily_limit"] - completed_today) if review_cfg else None})

        if path == "/api/question":
            uid = need_uid(g("token"))
            r = q_one("SELECT * FROM qdb.questions WHERE id=?", (_int(g("id"), 0),))
            if not r:
                return self._send(404, {"error": "no such question"})
            srs = q_one("SELECT * FROM srs WHERE qid=? AND user_id=?", (r["qid"], uid))
            if not srs and not viewas_uid():
                # 代看时不要给对方补空白进度行——只读就是不写，哪怕只是一行 new
                ensure_srs_rows(uid, [r["qid"]])
                srs = q_one("SELECT * FROM srs WHERE qid=? AND user_id=?", (r["qid"], uid))
            dropped = bool(q_one("SELECT 1 x FROM discarded WHERE uid=? AND qid=?", (uid, r["qid"])))
            card = clean_card(r, reveal=True, uid=uid)
            # 正确答案旁边回顾「以前这道题我都选了什么」：新 → 旧，最多 8 次
            card["choice_hist"] = choice_history(uid, r["qid"])
            # 揭晓答案时顺带把四档间隔现算一遍：界面不再用会话开始时抓到的旧数字
            card["review_intervals"] = review_interval_table(uid, {
                "status": (srs or {}).get("status"), "interval": (srs or {}).get("interval"),
                "repetitions": (srs or {}).get("repetitions"), "ease": (srs or {}).get("ease"),
                "lapses": (srs or {}).get("lapses"),
            })
            return self._send(200, {"card": card, "srs": srs, "dropped": dropped})

        if path == "/api/discarded":
            # 当前账号已丢弃的 qid 清单：续做恢复时用来把丢弃题从队列里剔除
            uid = need_uid(g("token"))
            return self._send(200, {"ok": True, "qids": discarded_qids(uid)})

        if path == "/api/browse":
            page = max(1, _int(g("page"), 1)); size = max(1, min(100, _int(g("size"), 25)))
            uid = need_uid(g("token"))
            # 混合口径：传进来的是完整考点值（考点导航点进来）→ 精确匹配，题数与导航卡片一致；
            # 手输片段/关键词（不是完整考点值）→ 退回 LIKE 模糊匹配（见 build_where）。
            # 其余入口（/api/next 练习、关键词检索）始终走 LIKE。
            cond, args = build_where(g("module"), g("category"), g("kadian"), exact_kadian=True)
            region = g("region"); year = g("year"); kw = g("q")
            only = g("only")  # wrong | fav | mastered | discarded
            a2, b2 = list(args), list(args)
            if only == "wrong":
                cond += " AND s.wrong>0 AND IFNULL(s.wb_status,'active')='active'"
            elif only == "mastered":
                cond += " AND s.wrong>0 AND s.wb_status='cleared'"
            elif only == "discarded":
                # 练习题里丢弃的题集中在这里，可随时恢复
                cond += " AND q.qid IN (SELECT qid FROM discarded WHERE uid=?)"
                a2.append(uid); b2.append(uid)
            elif only == "fav":
                cond += " AND q.qid IN (SELECT qid FROM favorites WHERE user_id=?)"
                a2.append(uid); b2.append(uid)
            elif only == "ignored":
                cond += " AND q.qid IN (SELECT qid FROM qbank_ignored WHERE uid=?)"
                a2.append(uid); b2.append(uid)
            if region:
                cond += " AND q.region=?"; a2.append(region); b2.append(region)
            if year:
                cond += " AND q.year=?"; a2.append(year); b2.append(year)
            if kw:
                cond += " AND (q.stem LIKE ? OR q.kadian LIKE ?)"; a2 += ["%" + kw + "%"] * 2; b2 += ["%" + kw + "%"] * 2
            # 题库维度：all（默认，全部题）/ builtin（只看内置真题）/ <导入题库 id>（按该题库自有分类看）
            bank_id = (g("bank") or "").strip()
            bank_group = (g("group") or "").strip()
            bank_order = None
            if bank_id and bank_id not in ("all", "builtin"):
                if bank_id not in _QBANK_BY_ID:
                    return self._send(404, {"error": "没有这个题库"})
                b = _QBANK_BY_ID[bank_id]
                if bank_group:
                    seq = [x["qid"] for gg in b["groups"] if gg["key"] == bank_group for x in gg["items"]]
                else:
                    seq = bank_ids_of(bank_id)
                if not seq:
                    return self._send(200, {"total": 0, "page": page, "size": size, "rows": [],
                                            "discarded": q_one("SELECT COUNT(*) n FROM discarded WHERE uid=?",
                                                               (uid,))["n"],
                                            "bank": bank_id, "group": bank_group})
                bank_order = {q: i for i, q in enumerate(seq)}
                # 分块之间必须是 OR（并集）；写成 AND 等于取交集，结果恒为空
                parts = []
                for ch in _chunks(seq):
                    parts.append("q.qid IN (%s)" % ",".join("?" * len(ch)))
                    a2.extend(ch); b2.extend(ch)
                cond += " AND (" + " OR ".join(parts) + ")"
            elif bank_id == "builtin":
                banked = list(_QBANK_OF_QID)
                for ch in _chunks(banked):
                    cond += " AND q.qid NOT IN (%s)" % ",".join("?" * len(ch))
                    a2.extend(ch); b2.extend(ch)
            SEL = f"""SELECT q.id,q.qid,q.module,q.category,q.kadian,q.region,q.year,q.answer,q.has_image,q.ask_model,
                            IFNULL(s.status,'new') status,s.due,s.interval,
                            IFNULL(s.correct,0) correct,IFNULL(s.wrong,0) wrong,
                            IFNULL(s.wb_status,'active') wb_status,
                            CASE WHEN f.qid IS NOT NULL THEN 1 ELSE 0 END fav,
                            CASE WHEN d.qid IS NOT NULL THEN 1 ELSE 0 END dropped
                            FROM qdb.questions q
                            LEFT JOIN srs s ON s.qid=q.qid AND s.user_id=?
                            LEFT JOIN favorites f ON f.qid=q.qid AND f.user_id=?
                            LEFT JOIN discarded d ON d.qid=q.qid AND d.uid=?
                            WHERE 1=1{cond}"""
            if bank_order is not None:
                # 题库视图按「题集 → 题号」排，分页在内存里切（题库都是几百到几千题，代价可接受）
                allrows = q_all(SEL, (uid, uid, uid, *a2))
                allrows.sort(key=lambda r: bank_order.get(r["qid"], 1 << 30))
                total = len(allrows)
                rows = allrows[(page - 1) * size: page * size]
            else:
                # LEFT JOIN：没进度行的题也列出（空白进度 = 新题），不再依赖预铺行
                total = q_one(f"""SELECT COUNT(*) n FROM qdb.questions q LEFT JOIN srs s ON s.qid=q.qid AND s.user_id=?
                                  WHERE 1=1{cond}""", (uid, *b2))["n"]
                rows = q_all(SEL + " ORDER BY q.module,q.category,q.year DESC LIMIT ? OFFSET ?",
                             (uid, uid, uid, *a2, size, (page - 1) * size))
            for r in rows:      # 导入题库的题没有考点/地区/年份，用题库分类兜底，列表才不空
                bi = bank_of(r["qid"])
                if bi:
                    r["bname"], r["bgroup"], r["bno"] = bi["name"], bi["group"], bi["no"]
                    if not (r["kadian"] or "").strip():
                        r["kadian"] = qbank_display(r["qid"])
            dropped_n = q_one("SELECT COUNT(*) n FROM discarded WHERE uid=?", (uid,))["n"]
            return self._send(200, {"total": total, "page": page, "size": size,
                                    "rows": rows, "discarded": dropped_n,
                                    "bank": bank_id, "group": bank_group})

        if path == "/api/kadian":
            cond, args = build_where(g("module"), g("category"), "")
            rows = q_all(f"""SELECT q.kadian kd, q.module m, q.category c, COUNT(*) n,
                            MIN(q.mother) mother
                            FROM qdb.questions q WHERE 1=1{cond}
                            GROUP BY q.kadian ORDER BY n DESC LIMIT ?""", (*args, _int(g("size"), 500)))
            return self._send(200, {"rows": rows})

        if path == "/api/facets":
            return self._send(200, {
                "regions": [r["region"] for r in q_all("SELECT DISTINCT region FROM qdb.questions WHERE region!='' ORDER BY region")],
                "years": [r["year"] for r in q_all("SELECT DISTINCT year FROM qdb.questions WHERE year!='' ORDER BY year DESC")],
            })

        if path == "/api/favs":
            uid = need_uid(g("token"))
            ids = [r["qid"] for r in q_all("SELECT qid FROM favorites WHERE user_id=?", (uid,))]
            return self._send(200, {"ids": ids})

        if path == "/api/study-time/stat":
            # 学习时长构成：逐日三段（做题 / 看解析 / 复习）+ 累计
            uid = need_uid(g("token"))
            days = max(1, min(90, _int(g("days"), 14)))
            since = (datetime.date.today() - datetime.timedelta(days=days - 1)).isoformat()
            rows = q_all("""SELECT day, ms, IFNULL(answer_ms,0) a, IFNULL(analysis_ms,0) an,
                                   IFNULL(review_ms,0) r FROM study_time
                            WHERE uid=? AND day>=? ORDER BY day""", (uid, since))
            out = []
            for r in rows:
                a, an, rv = int(r["a"] or 0), int(r["an"] or 0), int(r["r"] or 0)
                ms = int(r["ms"] or 0)
                # other = 本版上线前的老记录（只有总数、没有拆解），单独显示，不硬塞进任何一段
                out.append({"day": r["day"], "ms": ms, "answer": a, "analysis": an,
                            "review": rv, "other": max(0, ms - a - an - rv)})
            tot = q_one("""SELECT SUM(ms) ms, SUM(IFNULL(answer_ms,0)) a, SUM(IFNULL(analysis_ms,0)) an,
                                  SUM(IFNULL(review_ms,0)) r FROM study_time WHERE uid=?""", (uid,)) or {}
            tm, ta = int(tot.get("ms") or 0), int(tot.get("a") or 0)
            tan, tr = int(tot.get("an") or 0), int(tot.get("r") or 0)
            blank = {"day": today(), "ms": 0, "answer": 0, "analysis": 0, "review": 0, "other": 0}
            return self._send(200, {"ok": True, "days": out,
                                    "total": {"ms": tm, "answer": ta, "analysis": tan, "review": tr,
                                              "other": max(0, tm - ta - tan - tr)},
                                    "today": next((x for x in out if x["day"] == today()), blank)})

        if path == "/api/heatmap":
            days = max(30, min(365, _int(g("days"), 120)))
            uid = need_uid(g("token"))
            since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
            # 与总览 / 今日回溯同一口径：一次判分算一题（旧记录退回 reviews）
            m = done_by_day(uid, since)
            return self._send(200, {"days": [{"d": d, "n": m[d]} for d in sorted(m)]})

        if path == "/api/stats/module-trend":
            # 总览「各模块正确率趋势」：返回从该用户最早一次有效作答日到今天（全部时间）的日粒度数据
            # (已判分题数 n, 答对题数 c)，一次取回；前端本地切片（全部 / 本月 / 自定义日期）与分桶
            # （按日 / 每 N 天合并），切换范围与粒度零请求。
            # 口径与 /api/accuracy/summary 的首答口径逐条同源：
            #   - first_rows：每题 qid 在**全历史**上取最早一次有效作答（graded_at 非空、dropped=0、
            #     choice/answer 去空格后非空、mode 非 review/exam；用 IFNULL(gp.mode,'') 包住，否则 NULL 模式
            #     会被 NOT IN 的三值逻辑误滤）。rn=1 在 CTE 里取，日期聚合在外层——
            #     同一题之后的重做不得算成首答；排序键与 accuracy/summary 完全一致；
            #   - exam_rows：模考每行都算（不去重、不参与 ROW_NUMBER），同样要求已判分 / 未 dropped /
            #     choice 与 answer 非空；归日优先 answered_at（空则退回 graded_at）；
            #   - ok 用 UPPER(TRIM(choice)) = UPPER(TRIM(answer)) 字符串比对，不用 it.correct；
            #   - 不含 review 组、不查 srs、不查旧 reviews 表（因此 Σn 可能小于热力图当日题数，属预期）；
            #   - LEFT JOIN qdb.questions：必须 LEFT，题库缺题的行才会留在结果里被 excluded 数到
            #     （INNER JOIN 会整行丢掉、诊断数恒少）；TRIM(module) 精确等于 TREND_MODULES 之一才入线，
            #     缺题 / 空模块 / 六名之外只累加 excluded（仅诊断，界面不展示）；
            #   - 日期范围：最早有效作答日（全历史，含未来日期的脏数据夹回今天）.. server.today()；
            #     超过 3660 天（约 10 年）时只保留最近 3660 天，防止异常数据把响应撑爆；
            #     新账号没有任何作答题 → dates=[today]，六模块全 0。
            # 服务端不算 acc、不返回 total：小数只在客户端 trendPct(c, n) 算一次，
            # 避免 Python round 的 half-even 与 JS Math.round 的 half-up 差 0.1。
            # 日期基准取 server.today()（本地日期），不用 SQLite 的 date('now')，避免两边差一天。
            uid = need_uid(g("token"))
            end = datetime.date.fromisoformat(today())
            end_iso = end.isoformat()
            rows = q_all("""
                WITH first_rows AS (
                    SELECT it.qid qid,
                           date(COALESCE(NULLIF(it.answered_at,''), it.graded_at)) d,
                           CASE WHEN UPPER(TRIM(it.choice)) = UPPER(TRIM(it.answer)) THEN 1 ELSE 0 END ok,
                           ROW_NUMBER() OVER (PARTITION BY it.qid
                                              ORDER BY IFNULL(it.graded_at, gp.started), it.gid) rn
                      FROM practice_items it JOIN practice_groups gp ON gp.gid = it.gid
                     WHERE gp.uid = ? AND it.graded_at IS NOT NULL
                       AND IFNULL(it.dropped, 0) = 0
                       AND IFNULL(gp.mode, '') NOT IN ('review','exam')
                       AND TRIM(IFNULL(it.choice,'')) <> '' AND TRIM(IFNULL(it.answer,'')) <> ''
                ), exam_rows AS (
                    SELECT it.qid qid,
                           date(COALESCE(NULLIF(it.answered_at,''), it.graded_at)) d,
                           CASE WHEN UPPER(TRIM(it.choice)) = UPPER(TRIM(it.answer)) THEN 1 ELSE 0 END ok
                      FROM practice_items it JOIN practice_groups gp ON gp.gid = it.gid
                     WHERE gp.uid=? AND gp.mode='exam' AND it.graded_at IS NOT NULL
                       AND IFNULL(it.dropped,0)=0 AND TRIM(IFNULL(it.choice,''))<>''
                       AND TRIM(IFNULL(it.answer,''))<>''
                ), allrows AS (
                    SELECT qid, d, ok FROM first_rows WHERE rn = 1
                    UNION ALL
                    SELECT qid, d, ok FROM exam_rows
                )
                SELECT TRIM(IFNULL(q.module,'')) m, date(a.d) d,
                       COUNT(*) n, SUM(CASE WHEN a.ok=1 THEN 1 ELSE 0 END) c
                  FROM allrows a LEFT JOIN qdb.questions q ON q.qid = a.qid
                 WHERE date(a.d) IS NOT NULL
                 GROUP BY m, d
            """, (uid, uid))
            # 脏日期（未来时间）夹回今天；无法解析的行跳过；用全部有效行（含 excluded 模块）里最早的
            # 一天作为全部时间的起点。
            clean = []
            for r in rows:
                d = r["d"]
                try:
                    dt = datetime.date.fromisoformat(d)
                except (TypeError, ValueError):
                    continue
                if dt > end:
                    dt = end
                clean.append((r["m"], dt.isoformat(), int(r["n"] or 0), int(r["c"] or 0)))
            if clean:
                first = min(x[1] for x in clean)
            else:
                first = end_iso
            start = datetime.date.fromisoformat(first)
            if (end - start).days > 3659:
                start = end - datetime.timedelta(days=3659)
            days = (end - start).days + 1
            dates = [(start + datetime.timedelta(days=i)).isoformat() for i in range(days)]
            idx = {d: i for i, d in enumerate(dates)}
            counts_by = {m: [0] * days for m in TREND_MODULES}
            hits_by = {m: [0] * days for m in TREND_MODULES}
            excluded = 0
            for m, d, n, c in clean:
                if m in counts_by and d in idx:
                    counts_by[m][idx[d]] += n
                    hits_by[m][idx[d]] += c
                else:
                    excluded += n
            return self._send(200, {
                "from": dates[0], "to": dates[-1], "dates": dates,
                "modules": [{"m": m, "n": sum(counts_by[m]), "c": sum(hits_by[m]),
                             "counts": counts_by[m], "hits": hits_by[m]} for m in TREND_MODULES],
                "excluded": excluded,
            })

        if path == "/api/stats/module-trend-seq":
            # 总览「各模块正确率趋势」的按题粒度（懒加载）：窗口与口径和 /api/stats/module-trend 逐条同源——
            # 同一套 first_rows（每题全历史最早一次有效作答：graded_at 非空、dropped=0、choice/answer
            # 去空格后非空、IFNULL(gp.mode,'') NOT IN ('review','exam')、ROW_NUMBER 排序键一致）+
            # exam_rows（模考不去重、按 answered_at 归日、空 choice/answer 不计）+ LEFT JOIN qdb.questions，
            # TRIM(module) 属 TREND_MODULES 才入线，其余计入 excluded；未来日期夹回今天，最早有效作答日
            # 到今天、超过 3660 天只留最近 3660 天，dates 连续（与 module-trend 完全一致）。
            # 差别只是输出形状：每题一条 [dayIndex, ok]（dayIndex 是 dates 下标、ok 为 0/1），按作答时间
            # 升序（answered_at 优先、空则 graded_at），同一时刻用 graded_at / gid / qid 稳定破平；
            # 同模块的 dayIndex 因此非降序。前端一次取回后本地按题分桶（每 N 题一组），
            # 切范围 / 切题数 / 切模块都零请求。同窗口下逐模块 len(seq) == n、Σok == c。
            # 服务端同样不算正确率：小数只在客户端 trendPct(c, n) 算一次。
            uid = need_uid(g("token"))
            end = datetime.date.fromisoformat(today())
            rows = q_all("""
                WITH first_rows AS (
                    SELECT it.qid qid,
                           date(COALESCE(NULLIF(it.answered_at,''), it.graded_at)) d,
                           COALESCE(NULLIF(it.answered_at,''), it.graded_at) ts,
                           it.graded_at gat, it.gid gid,
                           CASE WHEN UPPER(TRIM(it.choice)) = UPPER(TRIM(it.answer)) THEN 1 ELSE 0 END ok,
                           ROW_NUMBER() OVER (PARTITION BY it.qid
                                              ORDER BY IFNULL(it.graded_at, gp.started), it.gid) rn
                      FROM practice_items it JOIN practice_groups gp ON gp.gid = it.gid
                     WHERE gp.uid = ? AND it.graded_at IS NOT NULL
                       AND IFNULL(it.dropped, 0) = 0
                       AND IFNULL(gp.mode, '') NOT IN ('review','exam')
                       AND TRIM(IFNULL(it.choice,'')) <> '' AND TRIM(IFNULL(it.answer,'')) <> ''
                ), exam_rows AS (
                    SELECT it.qid qid,
                           date(COALESCE(NULLIF(it.answered_at,''), it.graded_at)) d,
                           COALESCE(NULLIF(it.answered_at,''), it.graded_at) ts,
                           it.graded_at gat, it.gid gid,
                           CASE WHEN UPPER(TRIM(it.choice)) = UPPER(TRIM(it.answer)) THEN 1 ELSE 0 END ok
                      FROM practice_items it JOIN practice_groups gp ON gp.gid = it.gid
                     WHERE gp.uid=? AND gp.mode='exam' AND it.graded_at IS NOT NULL
                       AND IFNULL(it.dropped,0)=0 AND TRIM(IFNULL(it.choice,''))<>''
                       AND TRIM(IFNULL(it.answer,''))<>''
                ), allrows AS (
                    SELECT qid, d, ts, gat, gid, ok FROM first_rows WHERE rn = 1
                    UNION ALL
                    SELECT qid, d, ts, gat, gid, ok FROM exam_rows
                )
                SELECT TRIM(IFNULL(q.module,'')) m, date(a.d) d, a.ok ok
                  FROM allrows a LEFT JOIN qdb.questions q ON q.qid = a.qid
                 WHERE date(a.d) IS NOT NULL
                 ORDER BY a.ts, a.gat, a.gid, a.qid, a.ok
            """, (uid, uid))
            # 与 module-trend 相同的窗口：脏日期（未来时间）夹回今天、无法解析的行跳过，
            # 起点 = 全部有效行里最早的一天（含 excluded 模块），超 3660 天只留最近 3660 天。
            clean = []
            for r in rows:
                d = r["d"]
                try:
                    dt = datetime.date.fromisoformat(d)
                except (TypeError, ValueError):
                    continue
                if dt > end:
                    dt = end
                clean.append((r["m"], dt, 1 if r["ok"] == 1 else 0))
            if clean:
                first = min(x[1] for x in clean)
            else:
                first = end
            start = first
            if (end - start).days > 3659:
                start = end - datetime.timedelta(days=3659)
            days = (end - start).days + 1
            dates = [(start + datetime.timedelta(days=i)).isoformat() for i in range(days)]
            idx = {d: i for i, d in enumerate(dates)}
            seqs = {m: [] for m in TREND_MODULES}
            excluded = 0
            for m, dt, ok in clean:
                i = idx.get(dt.isoformat())
                if m in seqs and i is not None:
                    seqs[m].append([i, ok])          # 已按作答时间升序，同模块 dayIndex 非降序
                else:
                    excluded += 1
            for m in TREND_MODULES:
                if len(seqs[m]) > TREND_SEQ_MAX:    # 超长只保留最近的部分作答，防止响应被撑爆
                    del seqs[m][:-TREND_SEQ_MAX]
            return self._send(200, {
                "from": dates[0], "to": dates[-1], "dates": dates,
                "modules": [{"m": m, "seq": seqs[m]} for m in TREND_MODULES],
                "excluded": excluded,
            })

        if path == "/api/streak":
            uid = need_uid(g("token"))
            m = done_by_day(uid)                     # 口径同上：热力图、打卡、总览三处数字一致
            dset = {d for d, n in m.items() if n > 0}
            dates = sorted(dset, reverse=True)
            cur = 0
            probe = datetime.date.today()
            # 今天没学也不断签：从昨天开始数
            if probe.isoformat() not in dset and dates:
                probe = probe - datetime.timedelta(days=1)
            while probe.isoformat() in dset:
                cur += 1
                probe -= datetime.timedelta(days=1)
            # best streak
            best = 0; run = 0; prev = None
            for d in sorted(dset):
                dt = datetime.date.fromisoformat(d)
                if prev and (dt - prev).days == 1:
                    run += 1
                else:
                    run = 1
                best = max(best, run); prev = dt
            goal = int(get_user_setting(uid, "daily_goal", get_setting("daily_goal", "120")) or 120)
            today_n = m.get(today(), 0)
            return self._send(200, {"current": cur, "best": best, "goal": goal, "today": today_n})

        if path == "/api/accuracy":
            uid = need_uid(g("token"))
            def agg(col):
                return q_all(f"""SELECT q.{col} k, COUNT(*) n, SUM(s.correct) c, SUM(s.wrong) w
                                FROM qdb.questions q JOIN srs s ON s.qid=q.qid AND s.user_id=?
                                WHERE {srs_live('s')} GROUP BY q.{col} HAVING n>=1 ORDER BY n DESC LIMIT 40""", (uid,))
            return self._send(200, {
                "module": agg("module"), "category": agg("category"),
                "region": agg("region"), "year": agg("year"),
            })

        if path == "/api/accuracy/v2":
            """正确率拆成「首次」与「复习」两套口径。

            老 /api/accuracy 拿 srs 里累计的 correct/wrong 直接相除：复习时自评「会了」
            也算答对，复习越多数字越漂亮，跟真实水平脱钩。这里改用 practice_items 里
            客观的选项判定（choice 与 answer 比对）：
              · 首次 = 每道题最早一次「非复习组」的作答，按首次那天归日；
              · 复习 = 复习组里重新选了选项的作答。
            没选选项的（直接看答案 / 超时跳过）不进分母——把「不想做」算成「做错」
            同样会让数字失真。
            """
            uid = need_uid(g("token"))
            first_rows = q_all("""
                WITH cand AS (
                    SELECT it.qid qid,
                           TRIM(IFNULL(it.choice, '')) ch,
                           TRIM(IFNULL(it.answer, '')) an,
                           substr(IFNULL(it.graded_at, gp.started), 1, 10) d,
                           ROW_NUMBER() OVER (
                               PARTITION BY it.qid
                               ORDER BY IFNULL(it.graded_at, gp.started), it.gid) rn
                      FROM practice_items it
                      JOIN practice_groups gp ON gp.gid = it.gid
                     WHERE gp.uid = ? AND it.graded_at IS NOT NULL
                       AND IFNULL(it.dropped, 0) = 0
                       AND IFNULL(gp.mode, '') NOT IN ('review','exam')
                       AND TRIM(IFNULL(it.choice, '')) <> ''
                       AND TRIM(IFNULL(it.answer, '')) <> ''
                )
                SELECT c.d d, q.module m, q.category cat,
                       CASE WHEN UPPER(c.ch) = UPPER(c.an) THEN 1 ELSE 0 END ok
                  FROM cand c JOIN qdb.questions q ON q.qid = c.qid
                 WHERE c.rn = 1""", (uid,))
            exam_rows = q_all("""
                SELECT date(COALESCE(NULLIF(it.answered_at,''),it.graded_at)) d,
                       q.module m, q.category cat,
                       CASE WHEN UPPER(TRIM(it.choice)) = UPPER(TRIM(it.answer)) THEN 1 ELSE 0 END ok
                  FROM practice_items it
                  JOIN practice_groups gp ON gp.gid = it.gid
                  JOIN qdb.questions q ON q.qid = it.qid
                 WHERE gp.uid = ? AND gp.mode = 'exam' AND it.graded_at IS NOT NULL
                   AND IFNULL(it.dropped, 0) = 0
                   AND TRIM(IFNULL(it.choice, '')) <> ''
                   AND TRIM(IFNULL(it.answer, '')) <> ''""", (uid,))
            review_rows = q_all("""
                SELECT substr(IFNULL(it.graded_at, gp.started), 1, 10) d,
                       q.module m, q.category cat,
                       CASE WHEN UPPER(TRIM(it.choice)) = UPPER(TRIM(it.answer)) THEN 1 ELSE 0 END ok
                  FROM practice_items it
                  JOIN practice_groups gp ON gp.gid = it.gid
                  JOIN qdb.questions q ON q.qid = it.qid
                 WHERE gp.uid = ? AND gp.mode = 'review' AND it.graded_at IS NOT NULL
                   AND IFNULL(it.dropped, 0) = 0
                   AND TRIM(IFNULL(it.choice, '')) <> ''
                   AND TRIM(IFNULL(it.answer, '')) <> ''""", (uid,))

            def _pack(rows, keep_day_matrix=False):
                by_day, by_mod, by_cat, by_day_mod, by_day_cat = {}, {}, {}, {}, {}
                for r in rows:
                    ok = int(r["ok"] or 0)
                    d = (r["d"] or "")[:10]
                    m = r["m"] or "未分类"
                    cat = r["cat"] or "未分类"
                    for box, k in ((by_day, d), (by_mod, m), (by_cat, cat)):
                        a = box.get(k)
                        if a is None:
                            box[k] = [1, ok]
                        else:
                            a[0] += 1
                            a[1] += ok
                    if keep_day_matrix and d:
                        for box, k in ((by_day_mod, (d, m)), (by_day_cat, (d, cat))):
                            a = box.get(k)
                            if a is None:
                                box[k] = [1, ok]
                            else:
                                a[0] += 1
                                a[1] += ok

                def as_list(box, with_key="k"):
                    out = [{"k": k, "n": v[0], "c": v[1],
                            "acc": round(v[1] / v[0] * 100, 1) if v[0] else 0}
                           for k, v in box.items()]
                    out.sort(key=lambda x: (-x["n"], x["k"]))
                    return out

                days = [{"d": k, "n": v[0], "c": v[1],
                         "acc": round(v[1] / v[0] * 100, 1) if v[0] else 0}
                        for k, v in sorted(by_day.items()) if k]
                # 曲线只留最近 400 天：够 90 天窗口和环比，也不至于把十年的碎日子全塞给前端
                if len(days) > 400:
                    days = days[-400:]
                total_n = sum(v[0] for v in by_day.values())
                total_c = sum(v[1] for v in by_day.values())
                res = {"n": total_n, "c": total_c,
                       "acc": round(total_c / total_n * 100, 1) if total_n else 0,
                       "by_day": days, "by_module": as_list(by_mod), "by_category": as_list(by_cat)}
                if keep_day_matrix:
                    dm = [{"d": d, "k": k, "n": v[0], "c": v[1]} for (d, k), v in by_day_mod.items()]
                    dc = [{"d": d, "k": k, "n": v[0], "c": v[1]} for (d, k), v in by_day_cat.items()]
                    res["by_day_module"] = dm
                    res["by_day_category"] = dc
                return res

            return self._send(200, {"first": _pack(first_rows + exam_rows, True),
                                    "review": _pack(review_rows)})

        if path == "/api/accuracy/summary":
            """总览卡片用的四个数：今日/历史 × 整体/各模块。

            与 /api/accuracy/v2 同一口径：只认「每道题最早一次非复习作答」，
            没选选项的不进分母，避免「看答案」被算成答错。
            """
            uid = need_uid(g("token"))
            t = today()
            rows = q_all("""
                WITH cand AS (
                    SELECT it.qid qid, date(CASE WHEN gp.mode='exam'
                                                   THEN COALESCE(NULLIF(it.answered_at,''),it.graded_at)
                                                   ELSE COALESCE(NULLIF(it.answered_at,''),it.graded_at) END) d,
                           CASE WHEN UPPER(TRIM(it.choice)) = UPPER(TRIM(it.answer)) THEN 1 ELSE 0 END ok,
                           ROW_NUMBER() OVER (PARTITION BY it.qid
                                              ORDER BY IFNULL(it.graded_at, gp.started), it.gid) rn
                      FROM practice_items it JOIN practice_groups gp ON gp.gid = it.gid
                     WHERE gp.uid = ? AND it.graded_at IS NOT NULL
                                   AND IFNULL(it.dropped, 0) = 0
                       AND IFNULL(gp.mode, '') NOT IN ('review','exam')
                       AND TRIM(IFNULL(it.choice, '')) <> '' AND TRIM(IFNULL(it.answer, '')) <> ''
                ), exam_rows AS (
                    SELECT it.qid qid, date(COALESCE(NULLIF(it.answered_at,''),it.graded_at)) d,
                           CASE WHEN UPPER(TRIM(it.choice)) = UPPER(TRIM(it.answer)) THEN 1 ELSE 0 END ok
                      FROM practice_items it JOIN practice_groups gp ON gp.gid=it.gid
                     WHERE gp.uid=? AND gp.mode='exam' AND it.graded_at IS NOT NULL
                       AND IFNULL(it.dropped,0)=0 AND TRIM(IFNULL(it.choice,''))<>''
                       AND TRIM(IFNULL(it.answer,''))<>''
                )
                SELECT c.d d, q.module m, c.ok ok
                  FROM cand c JOIN qdb.questions q ON q.qid = c.qid
                 WHERE c.rn = 1
                UNION ALL
                SELECT e.d d, q.module m, e.ok ok
                  FROM exam_rows e JOIN qdb.questions q ON q.qid=e.qid""", (uid, uid))

            def pack(subset):
                by_mod = {}
                n = c = 0
                for r in subset:
                    ok = int(r["ok"] or 0)
                    n += 1
                    c += ok
                    box = by_mod.setdefault(r["m"] or "未分类", [0, 0])
                    box[0] += 1
                    box[1] += ok
                mods = [{"k": k, "n": v[0], "c": v[1],
                         "acc": round(v[1] / v[0] * 100, 1) if v[0] else 0}
                        for k, v in by_mod.items()]
                mods.sort(key=lambda x: -x["n"])
                return {"n": n, "c": c, "acc": round(c / n * 100, 1) if n else 0,
                        "by_module": mods}

            today_rows = [r for r in rows if (r["d"] or "")[:10] == t]
            return self._send(200, {"date": t, "today": pack(today_rows),
                                    "history": pack(rows)})

        if path == "/api/weak":
            uid = need_uid(g("token"))
            rows = q_all(f"""SELECT q.kadian kd, q.module m, q.category cat, COUNT(*) seen,
                            SUM(s.correct) c, SUM(s.wrong) w, SUM(s.lapses) lp, MIN(s.ease) ease
                            FROM qdb.questions q JOIN srs s ON s.qid=q.qid AND s.user_id=?
                            WHERE {srs_live('s')} GROUP BY q.kadian
                            HAVING seen>=1 AND (w>0 OR lp>0)
                            ORDER BY (CAST(w AS REAL)+lp)/seen DESC, ease ASC LIMIT 30""", (uid,))
            for r in rows:
                tot = (r["c"] or 0) + (r["w"] or 0)
                r["acc"] = round((r["c"] or 0) / tot * 100, 1) if tot else 0
            return self._send(200, {"rows": rows})

        if path == "/api/materials":
            # 材料练习池只保留「同一材料 5 题一组」；不满足 5 题的材料组不再列出
            size = max(1, min(2000, _int(g("size"), 500)))
            rows = q_all("""SELECT g.ref, g.n, q.id rep_id, q.qid rep_qid, q.material
                            FROM (SELECT material_ref ref, COUNT(*) n, MIN(id) rep
                                  FROM qdb.questions
                                  WHERE module='资料分析' AND IFNULL(material_ref,'')<>''
                                  GROUP BY material_ref HAVING COUNT(*)=?) g
                            JOIN qdb.questions q ON q.id=g.rep
                            ORDER BY (CASE WHEN g.ref LIKE 'zlfx-%' THEN 0 ELSE 1 END),
                                     q.id LIMIT ?""", (ZLFX_GROUP_SIZE, size))
            out = []
            for r in rows:
                # 先剥离疑点/解析块，避免材料组列表页剧透答案
                snippet = re.sub(r"<[^>]+>", " ", strip_leak_blocks(r["material"] or ""))
                snippet = re.sub(r"\s+", " ", snippet).strip()[:70]
                bi = bank_of(r["rep_qid"]) or {}
                out.append({"ref": r["ref"], "n": r["n"], "rep_id": r["rep_id"],
                            "snippet": snippet, "title": _zlfx_group_title(r["ref"]),
                            "bank": bi.get("name", "")})
            return self._send(200, {"rows": out})

        if path == "/api/doubts":
            page = max(1, _int(g("page"), 1)); size = max(1, min(50, _int(g("size"), 20)))
            only = g("only")            # pending = 仅待复核；mine = 我标记过的
            sort = g("sort")            # time = 按我的标记时间倒序
            uid = auth_uid(g("token")) or ""
            cond = "q.doubt!=''"; args = []
            if only == "pending":
                cond += " AND IFNULL(ds.status,'')=''"
            elif only == "mine":
                cond += " AND ds.user_id IS NOT NULL"
            # 复核状态必须按人隔离：以前只按 qid 关联，多人标记同一题会出现重复行并串号
            join = "LEFT JOIN doubt_status ds ON ds.qid=q.qid AND ds.user_id=?"
            order = "q.module,q.category"
            if sort == "time":
                order = "(IFNULL(ds.updated,'')=''), ds.updated DESC, q.module, q.category"
            total = q_one(f"""SELECT COUNT(*) n FROM qdb.questions q {join}
                             WHERE {cond}""", [uid] + args)["n"]
            rows = q_all(f"""SELECT q.id,q.qid,q.module,q.category,q.kadian,q.region,q.year,q.doubt,
                            ds.status ds_status, ds.note ds_note, IFNULL(ds.updated,'') ds_updated
                            FROM qdb.questions q {join}
                            WHERE {cond} ORDER BY {order} LIMIT ? OFFSET ?""",
                         [uid] + args + [size, (page - 1) * size])
            for r in rows:
                r["doubt"] = clean_doubt(r["doubt"])
            mine_n = q_one("""SELECT COUNT(*) n FROM qdb.questions q
                              JOIN doubt_status ds ON ds.qid=q.qid AND ds.user_id=?
                              WHERE q.doubt!=''""", (uid,))["n"] if uid else 0
            return self._send(200, {"total": total, "page": page, "size": size,
                                    "rows": rows, "mine": mine_n})

        if path == "/api/exam/history":
            uid = need_uid(g("token"))
            rows = q_all("""SELECT id,title,total,correct,score,duration,ts,IFNULL(gid,'') gid
                              FROM exam_history WHERE user_id=? ORDER BY id DESC LIMIT 30""", (uid,))
            pending = q_all("""SELECT gp.gid,gp.title,gp.started,gp.size,
                                     SUM(CASE WHEN IFNULL(it.dropped,0)=0 AND TRIM(IFNULL(it.choice,''))<>'' THEN 1 ELSE 0 END) answered,
                                     SUM(CASE WHEN IFNULL(it.dropped,0)=0 AND TRIM(IFNULL(q.answer,'')) GLOB '[A-Fa-f]' THEN 1 ELSE 0 END) answer_n,
                                     SUM(CASE WHEN IFNULL(it.dropped,0)=0 AND TRIM(IFNULL(it.choice,''))<>'' AND it.graded_at IS NULL THEN 1 ELSE 0 END) pending_n,
                                     SUM(CASE WHEN IFNULL(it.dropped,0)=0 THEN 1 ELSE 0 END) live_n
                                FROM practice_groups gp JOIN practice_items it ON it.gid=gp.gid
                                JOIN qdb.questions q ON q.qid=it.qid
                               WHERE gp.uid=? AND gp.mode='exam' AND gp.answer_mode='deferred'
                                 AND gp.state='done'
                               GROUP BY gp.gid
                              HAVING answered>0 AND answer_n=live_n AND pending_n>0
                                 AND NOT EXISTS (SELECT 1 FROM exam_history eh WHERE eh.user_id=gp.uid AND eh.gid=gp.gid)
                               ORDER BY gp.ended DESC LIMIT 30""", (uid,))
            return self._send(200, {"rows": rows, "pending_regrade": pending})

        if path == "/api/exam/config":
            # 模拟考试只有两种模式，卷别与模块配额由服务端给，前端不再自己猜题量
            need_uid(g("token"))
            return self._send(200, {"rules": [
                {"id": k, "name": v["name"], "subs": v["subs"]} for k, v in EXAM_RULES.items()
            ]})

        if path == "/api/exam/papers":
            # 整卷清单：可按国考 / 省考过滤，也可按卷名搜关键字（前端选年份用）
            uid = need_uid(g("token"))
            rows = exam_paper_list(g("type") or "", g("q") or "", _int(g("limit"), 1000), uid)
            locked = {str(r["paper_id"]): 1 for r in q_all("SELECT paper_id FROM paper_locks WHERE locked=1")}
            for row in rows:
                row["locked"] = bool(locked.get(str(row["id"])))
            return self._send(200, {"rows": rows, "count": len(rows)})

        if path == "/api/papers/locks":
            need_uid(g("token"))
            rows = q_all("SELECT paper_id FROM paper_locks WHERE locked=1")
            return self._send(200, {"locked": [str(r["paper_id"]) for r in rows]})

        if path == "/api/qbanks":

            # 题库管理页：每个题库的总量、已忽略题数、按账号的忽略状态
            uid = need_uid(g("token"))
            counts = {str(r["bank_id"]): int(r["n"] or 0) for r in q_all(
                "SELECT bank_id, COUNT(*) n FROM qbank_ignored WHERE uid=? GROUP BY bank_id", (uid,))}
            banks = []
            for b in visible_banks(uid, is_admin(uid)):
                ignored = counts.get(b["id"], 0)
                banks.append({"id": b["id"], "name": b["name"], "intro": b.get("intro") or "",
                              "book": b.get("book") or "", "group_label": b["group_label"],
                              "total": b["total"], "groups": [{"key": x["key"], "n": x["n"]}
                                                              for x in b["groups"]],
                              "mine": bool(b.get("owner")),
                              "ignored": ignored, "off": bool(b["total"] and ignored >= b["total"])})
            banked = len(_QBANK_OF_QID)
            total = q_total()
            return self._send(200, {
                "banks": banks, "total": total,
                "builtin": {"id": "builtin", "name": "全部题库", "total": max(0, total - banked),
                            "ignored": counts.get("builtin", 0)},
                "ignored_total": sum(counts.values())})

        if path == "/api/qbanks/ignored":
            # 已忽略题目：这些题不进「练习新题」，但正文、解析、复习都还在
            uid = need_uid(g("token"))
            bank = (g("bank") or "").strip()
            size = max(1, min(300, _int(g("size"), 120)))
            args = [uid]
            sql = """SELECT i.qid, i.bank_id, i.ts, q.id qn, q.module, q.category, q.stem
                       FROM qbank_ignored i LEFT JOIN qdb.questions q ON q.qid=i.qid
                      WHERE i.uid=?"""
            if bank:
                sql += " AND i.bank_id=?"
                args.append(bank)
            sql += " ORDER BY i.ts DESC LIMIT ?"
            args.append(size)
            rows = q_all(sql, tuple(args))
            for r in rows:
                r["stem"] = plain_text(r["stem"], 90)
                r["bank_name"] = (_QBANK_BY_ID.get(r["bank_id"]) or {}).get("name") \
                    if r["bank_id"] not in ("", "builtin") else "内置真题库"
            return self._send(200, {"rows": rows, "count": len(rows)})

        # ---------- 账号 ----------
        if path == "/api/users":
            # 仅返回「当前登录者自己」的信息；不再列出全部账号，避免泄露他人昵称
            uid = need_uid(g("token"))
            u = q_one("SELECT id,name,username,anon,created FROM users WHERE id=?", (uid,))
            return self._send(200, {"users": [u] if u else [], "me": u, "max": 0})
        if path in ("/api/backup/config", "/api/admin/backups"):
            # 管理员全库快照列表（/api/backup/config 保留为旧路径别名）
            admin_uid = need_admin(g("token"))
            row = q_one("SELECT username FROM users WHERE id=?", (admin_uid,))
            return self._send(200, {"ok": True, "storage": "server", "keep": BACKUP_KEEP,
                                    "admin": (row["username"] if row else ""),
                                    "snapshots": _list_user_snapshots()})

        if path == "/api/user-backup/download":
            uid = need_uid(g("token"))
            name = str(g("name") or "")
            if not re.fullmatch(r"account-\d{8}\.json", name):
                return self._send(400, {"error": "快照名称无效"})
            source = os.path.join(_account_folder(uid), name)
            if not os.path.isfile(source):
                return self._send(404, {"error": "找不到本账号快照"})
            return self._download_file(source, name)

        if path == "/api/backup/download":
            need_admin(g("token"))
            name = str(g("name") or "")
            if not name or os.path.basename(name) != name:
                return self._send(400, {"error": "快照名称无效"})
            folders = [_backup_instance_dir(), BACKUP_DIR]
            source = next((os.path.join(folder, name) for folder in folders
                           if os.path.isfile(os.path.join(folder, name))), None)
            if not source:
                return self._send(404, {"error": "找不到该快照"})
            return self._download_file(source, name)

        if path == "/api/auth/me":
            uid = auth_uid(g("token"))
            if not uid:
                return self._send(200, {"ok": False})
            u = q_one("""SELECT id,name,username,anon,IFNULL(role,'student') role,
                                IFNULL(link_code,'') link_code FROM users WHERE id=?""", (uid,))
            if u:
                u["role"] = u["role"] or "student"
            return self._send(200, {"ok": True, "user": u})

        # ---------- 管理员：查看所有账号 ----------
        if path == "/api/admin/users":
            need_admin(g("token"))
            rows = q_all("""SELECT id, IFNULL(name,'') name, IFNULL(username,'') username,
                                   IFNULL(anon,0) anon, IFNULL(role,'student') role,
                                   IFNULL(created,'') created,
                                   (pw_hash IS NOT NULL AND pw_hash<>'') has_pw
                            FROM users ORDER BY (role='admin') DESC, created""")
            for r in rows:
                r["anon"] = bool(r["anon"])
                r["has_pw"] = bool(r["has_pw"])
                # 每账号的学习量摘要，便于管理员识别账号活跃度（纯读）
                try:
                    r["srs"] = q_one("SELECT COUNT(*) n FROM srs WHERE user_id=?", (r["id"],))["n"]
                    r["reviews"] = q_one("SELECT COUNT(*) n FROM reviews WHERE user_id=?", (r["id"],))["n"]
                except Exception:
                    r["srs"] = r["reviews"] = 0
            return self._send(200, {"ok": True, "users": rows, "count": len(rows)})

        # ---------- 功能1：错题本统计 ----------
        if path == "/api/wrongbook/stats":
            uid = need_uid(g("token"))
            LIVE = srs_live("srs")
            total = q_one(f"SELECT COUNT(*) n FROM srs WHERE user_id=? AND wrong>0 AND {LIVE}", (uid,))["n"]
            mastered = q_one(f"""SELECT COUNT(*) n FROM srs WHERE user_id=? AND wrong>0
                                AND wb_status='cleared' AND {LIVE}""", (uid,))["n"]
            return self._send(200, {"total": total, "mastered": mastered, "pending": total - mastered})

        # ---------- 错题/收藏逐题翻阅：返回同序 id 列表，供详情页「上一题 / 下一题」 ----------
        if path == "/api/idseq":
            uid = need_uid(g("token"))
            only = g("only") or "wrong"
            if only == "fav":
                rows = q_all("""SELECT q.id FROM qdb.questions q
                                JOIN favorites f ON f.qid=q.qid AND f.user_id=?
                                ORDER BY q.module,q.category,q.year DESC, q.id LIMIT 2000""", (uid,))
                return self._send(200, {"ids": [r["id"] for r in rows]})
            if only in ("today_review", "today_wrong"):
                # 空池兜底：今天已经练过 / 今天答错的题，允许立刻再过一遍
                t = today()
                if only == "today_review":
                    qids = [r["qid"] for r in q_all(
                        """SELECT qid, MAX(ts) mt FROM reviews WHERE user_id=? AND date(ts)=?
                           GROUP BY qid ORDER BY mt DESC LIMIT 200""", (uid, t))]
                else:
                    a = q_all("""SELECT DISTINCT pi.qid FROM practice_items pi
                                 JOIN practice_groups pg ON pg.gid=pi.gid
                                 WHERE pi.uid=? AND date(pg.started)=?
                                   AND IFNULL(pi.choice,'')!='' AND pi.correct=0""", (uid, t))
                    b = q_all("""SELECT DISTINCT qid FROM reviews WHERE user_id=? AND date(ts)=?
                                 AND (grade<=2 OR timeout=1)""", (uid, t))
                    qids = list(dict.fromkeys([r["qid"] for r in a] + [r["qid"] for r in b]))[:200]
                ids = []
                if qids:
                    ph = ",".join("?" * len(qids))
                    mp = {r["qid"]: r["id"] for r in q_all(
                        f"SELECT id,qid FROM qdb.questions WHERE qid IN ({ph})", qids)}
                    ids = [mp[q] for q in qids if q in mp]   # 保持「最近先重练」的顺序
                return self._send(200, {"ids": ids})
            # 与「错题本」列表同序（browse?only=wrong）
            rows = q_all("""SELECT q.id FROM qdb.questions q
                            LEFT JOIN srs s ON s.qid=q.qid AND s.user_id=?
                            WHERE s.wrong>0 AND IFNULL(s.wb_status,'active')='active'
                            ORDER BY q.module,q.category,q.year DESC, q.id LIMIT 2000""", (uid,))
            return self._send(200, {"ids": [r["id"] for r in rows]})

        # ---------- 功能4：题干关键词搜题 ----------
        if path == "/api/search":
            uid = need_uid(g("token"))
            kw = (g("q") or "").strip()
            size = max(1, min(60, _int(g("size"), 30)))
            if not kw:
                return self._send(200, {"total": 0, "rows": []})
            cond, args = build_where(g("module"), g("category"), "")
            like, pre = "%" + kw + "%", kw + "%"
            total = q_one(f"""SELECT COUNT(*) n FROM qdb.questions q LEFT JOIN srs s ON s.qid=q.qid AND s.user_id=?
                              WHERE (q.stem LIKE ? OR q.kadian LIKE ?){cond}""",
                          (uid, like, like, *args))["n"]
            rows = q_all(f"""SELECT q.id,q.qid,q.module,q.category,q.kadian,q.region,q.year,q.stem,
                                    q.answer,q.ask_model,s.wrong,IFNULL(s.status,'new') status,
                                    (SELECT 1 FROM favorites f WHERE f.qid=q.qid AND f.user_id=?) fav
                             FROM qdb.questions q LEFT JOIN srs s ON s.qid=q.qid AND s.user_id=?
                             WHERE (q.stem LIKE ? OR q.kadian LIKE ?){cond}
                             ORDER BY (CASE WHEN q.stem LIKE ? THEN 0 ELSE 1 END), q.id LIMIT ?""",
                         (uid, uid, like, like, *args, pre, size))
            out = []
            for r in rows:
                d = {k: r[k] for k in ("id", "qid", "module", "category", "kadian",
                                       "region", "year", "answer", "wrong", "status", "fav")}
                d["snippet"] = plain_text(r["stem"], 20)      # 题干前 20 字摘要
                bi = bank_of(r["qid"])
                if bi:                                        # 导入题库的题没有考点名，用题库分类兜底
                    d["bname"], d["bgroup"], d["bno"] = bi["name"], bi["group"], bi["no"]
                    if not (d["kadian"] or "").strip():
                        d["kadian"] = qbank_display(r["qid"])
                out.append(d)
            return self._send(200, {"total": total, "rows": out})

        # ---------- 功能5：Markdown 导出 ----------
        if path == "/api/export/wrongbook":
            uid = need_uid(g("token"))
            rows = q_all("""SELECT q.id,q.qid,q.module,q.category,q.kadian,q.stem,q.options,q.answer,
                                   q.analysis,q.reasoning,q.fastest,q.pitfalls,
                                   s.wrong,s.correct,s.last_choice,s.wb_status
                            FROM qdb.questions q JOIN srs s ON s.qid=q.qid AND s.user_id=?
                            WHERE s.wrong>0 ORDER BY q.module, s.wrong DESC, q.id""", (uid,))
            bymod = {}
            for r in rows:
                bymod.setdefault(r["module"] or "未分类", []).append(r)
            L = [f"# 错题本 · {today()}", "",
                 f"> 共 {len(rows)} 题 · 待重练 {sum(1 for r in rows if (r['wb_status'] or 'active') != 'cleared')} "
                 f"· 已掌握 {sum(1 for r in rows if r['wb_status'] == 'cleared')}", ""]
            for mod, items in bymod.items():
                L.append(f"## {mod}（{len(items)} 题）")
                for i, r in enumerate(items, 1):
                    L.append(f"\n### {i}. {plain_text(r['kadian'], 40) or '未命名考点'}")
                    L.append(f"- **题干**：{plain_text(r['stem'], 300)}")
                    try:
                        opts = json.loads(r["options"] or "[]")
                    except Exception:
                        opts = []
                    if opts:
                        L.append("- **选项**：" + " / ".join(
                            f"{o.get('key','')}. {plain_text(o.get('html') or o.get('label',''), 60)}" for o in opts))
                    L.append(f"- **你的答案**：{r['last_choice'] or '—'}")
                    L.append(f"- **正确答案**：{r['answer'] or '—'}")
                    L.append(f"- **错误次数**：{r['wrong'] or 0}　**答对次数**：{r['correct'] or 0}")
                    L.append(f"- **状态**：{'✅ 已掌握（已移出待重练）' if r['wb_status']=='cleared' else '🔁 待重练'}")
                    if r["analysis"]:
                        L.append(f"- **官方解析**：{plain_text(r['analysis'], 500)}")
                    elif r["reasoning"]:
                        L.append(f"- **推理链**：{plain_text(r['reasoning'], 500)}")
                    if r["pitfalls"]:
                        L.append(f"- **易错点**：{plain_text(r['pitfalls'], 300)}")
                    L.append(f"- [查看详情](#/detail?id={r['id']})")
            return self._send(200, {"filename": f"错题本_{today().replace('-','')}.md",
                                    "count": len(rows), "text": "\n".join(L) + "\n"})

        if path == "/api/export/notes":
            uid = need_uid(g("token"))
            rows = q_all("""SELECT q.id,q.qid,q.module,q.kadian,q.stem,n.text,n.updated
                            FROM notes n JOIN qdb.questions q ON q.qid=n.qid
                            WHERE n.user_id=? AND TRIM(IFNULL(n.text,''))!=''
                            ORDER BY q.module, n.updated DESC""", (uid,))
            bymod = {}
            for r in rows:
                bymod.setdefault(r["module"] or "未分类", []).append(r)
            L = [f"# 我的笔记 · {today()}", "", f"> 共 {len(rows)} 条笔记", ""]
            for mod, items in bymod.items():
                L.append(f"## {mod}（{len(items)} 条）")
                for i, r in enumerate(items, 1):
                    L.append(f"\n### {i}. {plain_text(r['kadian'], 40) or '未命名考点'}")
                    L.append(f"- **题干摘要**：{plain_text(r['stem'], 80)}")
                    L.append(f"- **更新时间**：{r['updated'] or '—'}")
                    L.append(f"\n{r['text']}\n")
            return self._send(200, {"filename": f"我的笔记_{today().replace('-','')}.md",
                                    "count": len(rows), "text": "\n".join(L) + "\n"})

        return self._send(404, {"error": "no api"})

    # ---------- POST API ----------
    _SRS_SNAP = ("status", "ease", "interval", "repetitions", "lapses", "due",
                 "last_review", "correct", "wrong", "wb_status", "wb_streak", "last_choice",
                 "ans_streak")

    def _apply_grade(self, eqid, grade, uid=DEFAULT_UID, timeout=0, choice=None, gid=""):
        """写入一次评分。含错题本状态机：连续 2 次自评「一般/熟悉」自动移出错题本。

        评分前把这一题的 srs 状态整份存进 grade_undo，供复习里「改掌握程度」整份撤回。
        gid 是这次评分所属的练习组：删整组时要靠它找到「这组写下的那一笔」，精确撤回。
        """
        st = q_one("SELECT * FROM srs WHERE qid=? AND user_id=?", (eqid, uid))
        if not st:
            return None
        before = st["interval"]
        prev = {k: st[k] for k in self._SRS_SNAP}
        pacing = get_user_setting(uid, "review_pacing", "std") or "std"
        review_cfg = review_preferences(uid)
        # 客观对错（选了选项才有）只乘在「本次到期日」上，不写回 interval；
        # 没选选项时 answer=None，四档数字与旧行为逐档一致。
        answer = judge_choice(choice, question_answer(eqid))
        prev_streak = st["ans_streak"] or 0
        new = sm2.grade_state(st, grade, pacing, review_cfg["intervals"],
                              answer=answer, streak=prev_streak)
        correct = 1 if grade >= 3 else 0
        wrong_now = (st["wrong"] or 0) + (0 if correct else 1)
        streak = st["wb_streak"] or 0
        wb = st["wb_status"] or "active"
        if wrong_now > 0:                      # 只有错过题的题才在错题本里
            if correct and grade >= 4:         # 一般(4) / 熟悉(5)
                streak += 1
                if streak >= 2:
                    wb = "cleared"             # 连续两次掌握 → 移出错题本
            else:
                streak = 0
                wb = "active"                  # 又答错/遗忘 → 回到待重练
        db().execute("""UPDATE srs SET status=?,ease=?,interval=?,repetitions=?,lapses=?,due=?,
                        last_review=?, correct=correct+?, wrong=wrong+?, wb_status=?, wb_streak=?,
                        last_choice=COALESCE(?,last_choice), ans_streak=?
                        WHERE qid=? AND user_id=?""",
                     (new["status"], new["ease"], new["interval"], new["repetitions"], new["lapses"],
                      new["due"], now(), correct, 0 if correct else 1, wb, streak, choice,
                      new.get("ans_streak", 0), eqid, uid))
        cur = db().execute("""INSERT INTO reviews(qid,user_id,grade,ts,interval_before,interval_after,ease,timeout,gid)
                        VALUES(?,?,?,?,?,?,?,?,?)""",
                     (eqid, uid, grade, now(), before, new["interval"], new["ease"],
                      1 if timeout else 0, (gid or "")[:40]))
        try:
            db().execute("""INSERT OR REPLACE INTO grade_undo(qid,user_id,prev_json,review_id,ts)
                            VALUES(?,?,?,?,?)""",
                         (eqid, uid, json.dumps(prev, ensure_ascii=False), cur.lastrowid, now()))
        except Exception as e:              # 老库还没补上这张表：评分照常，只是当次不能改评
            print("[grade] 记录改评快照失败:", e)
        return new

    def _revise_grade(self, eqid, grade, uid=DEFAULT_UID, timeout=0, choice=None, gid=""):
        """改判：撤回这题最近一次评分（把 srs 整份还原到评分前），再按新档位重算一次。

        只有「grade_undo 记的那条 review 正好是这题最新一条评分」时才允许，避免误撤别人的历史。
        撤回成功返回新状态并带 revised=True；没得撤返回 None。
        """
        try:
            undo = q_one("SELECT prev_json, review_id FROM grade_undo WHERE qid=? AND user_id=?", (eqid, uid))
        except Exception:
            return None
        last = q_one("SELECT id FROM reviews WHERE qid=? AND user_id=? ORDER BY id DESC LIMIT 1", (eqid, uid))
        if not undo or not last or int(last["id"] or 0) != int(undo["review_id"] or 0):
            return None
        try:
            prev = json.loads(undo["prev_json"] or "{}")
        except Exception:
            return None
        if not prev:
            return None
        db().execute("""UPDATE srs SET status=?,ease=?,interval=?,repetitions=?,lapses=?,due=?,
                        last_review=?,correct=?,wrong=?,wb_status=?,wb_streak=?,last_choice=?,
                        ans_streak=?
                        WHERE qid=? AND user_id=?""",
                     tuple(prev.get(k) for k in self._SRS_SNAP) + (eqid, uid))
        db().execute("DELETE FROM reviews WHERE id=?", (int(last["id"]),))
        db().execute("DELETE FROM grade_undo WHERE qid=? AND user_id=?", (eqid, uid))
        db().commit()
        new = self._apply_grade(eqid, grade, uid, timeout, choice, gid)
        return dict(new or {}, revised=True) if new else None

    # ---------- 今日回溯：练习分组 / 逐题对答案状态 ----------
    def api_practice_start(self, p):
        """开始一组练习：先落组与题目骨架，未作答的题也能在回溯里显示为「未答」。"""
        uid = need_uid(p.get("token"))
        qids = [str(x).strip() for x in (p.get("qids") or []) if str(x).strip()][:300]
        if not qids:
            return self._send(400, {"error": "这一组没有题目"})
        gid = "g" + secrets.token_hex(8)
        mode = (p.get("mode") or "mix").strip()[:20]
        am = "deferred" if (p.get("answer_mode") == "deferred") else "instant"
        title = (p.get("title") or "").strip()[:40]
        scope = (p.get("scope") or "").strip()[:80]
        with _LOCK:
            db().execute("""INSERT INTO practice_groups(gid,uid,mode,answer_mode,title,scope,size,started,state)
                            VALUES(?,?,?,?,?,?,?,?,'open')""",
                         (gid, uid, mode, am, title, scope, len(qids), now()))
            for i, q in enumerate(qids, 1):
                db().execute("INSERT OR IGNORE INTO practice_items(gid,uid,qid,pos) VALUES(?,?,?,?)",
                             (gid, uid, q, i))
            db().commit()
        return self._send(200, {"ok": True, "gid": gid})

    def api_practice_mark(self, p):
        """写入某组若干题的作答状态。choice 非空时以后端算的客观正误为准。"""
        uid = need_uid(p.get("token"))
        gid = (p.get("gid") or "").strip()
        gp = q_one("SELECT gid FROM practice_groups WHERE gid=? AND uid=?", (gid, uid))
        if not gp:
            return self._send(404, {"error": "没有这组练习记录"})
        items = p.get("items") or []
        group = q_one("SELECT mode, IFNULL(answer_mode,'') answer_mode FROM practice_groups WHERE gid=? AND uid=?",
                      (gid, uid))
        deferred = bool(group and group["mode"] == "exam" and group["answer_mode"] == "deferred")
        finish = bool(p.get("finish"))
        ts = now()
        returned = []
        with _LOCK:
            for it in items[:400]:
                qid = str(it.get("qid") or "").strip()
                if not qid:
                    continue
                row = q_one("SELECT answer FROM qdb.questions WHERE qid=?", (qid,))
                if not row:
                    continue
                ans = (row["answer"] or "").strip()
                choice = (it.get("choice") or "").strip()[:8]
                timeout = 1 if it.get("timeout") else 0
                if deferred and (not finish or not re.fullmatch(r"[A-F]", ans, re.I)):
                    # 交卷前始终只保存选择；交卷时答案未补齐的题继续保持待核对，
                    # 已有标准答案的题才按选择判分。补答案后由 /api/practice/regrade 复核。
                    correct = 0
                    graded = None
                elif choice:
                    correct = 1 if choice.upper() == ans.upper() else 0
                    graded = ts
                else:                       # 复习自评 / 超时：没有选项，用前端给的判定
                    correct = 1 if it.get("correct") else 0
                    graded = None if it.get("skip") else ts
                ms = max(0, min(6 * 3600 * 1000, _int(it.get("ms"), 0)))
                pos = _int(it.get("pos"), 0)
                # skip=1 或缺标准答案时只留作答痕迹，不写判分时间；
                # 冲突更新时用 COALESCE 保住先前已判分的时间，别把答过的题改回未答。
                answered_at = ts if choice else ""
                db().execute("""INSERT INTO practice_items(gid,uid,qid,pos,choice,answer,correct,timeout,ms,graded_at,answered_at)
                                VALUES(?,?,?,?,?,?,?,?,?,?,?)
                                ON CONFLICT(gid,qid) DO UPDATE SET
                                  choice=excluded.choice, answer=excluded.answer,
                                  correct=excluded.correct, timeout=excluded.timeout,
                                  ms=excluded.ms,
                                  graded_at=COALESCE(excluded.graded_at, practice_items.graded_at),
                                  answered_at=CASE WHEN excluded.choice<>'' AND IFNULL(practice_items.answered_at,'')=''
                                                   THEN excluded.answered_at ELSE practice_items.answered_at END,
                                  pos=CASE WHEN excluded.pos>0 THEN excluded.pos ELSE practice_items.pos END""",
                             (gid, uid, qid, pos, choice, ans, correct, timeout, ms, graded, answered_at))
            if finish:
                if p.get("return_unanswered") and group and group["mode"] != "exam":
                    # 学习/练习里提前交卷：没作答的题自动退回题库——删掉本组里这些题的占位行，
                    # 让本组题数、正确率与回溯只保留已做完的题；同时从「近期已做」清单摘掉，
                    # 下次练习新题还能抽到它们。已作答（choice 非空）或已判分的行绝不删除。
                    gone_rows = q_all("""SELECT qid FROM practice_items
                                          WHERE gid=? AND uid=? AND IFNULL(dropped,0)=0
                                            AND TRIM(IFNULL(choice,''))='' AND graded_at IS NULL""",
                                      (gid, uid))
                    returned = [str(r["qid"]) for r in gone_rows if r.get("qid")]
                    if returned:
                        for ch in _chunks(returned, 150):
                            db().execute("""DELETE FROM practice_items
                                             WHERE gid=? AND uid=? AND IFNULL(dropped,0)=0
                                               AND TRIM(IFNULL(choice,''))='' AND graded_at IS NULL
                                               AND qid IN (%s)""" % ",".join("?" * len(ch)),
                                         (gid, uid, *ch))
                        left = q_one("""SELECT COUNT(*) n FROM practice_items
                                         WHERE gid=? AND IFNULL(dropped,0)=0""", (gid,)) or {}
                        db().execute("UPDATE practice_groups SET size=? WHERE gid=? AND uid=?",
                                     (int(left.get("n") or 0), gid, uid))
                        try:
                            raw = get_user_setting(uid, "prefs")
                            if raw:
                                pf = json.loads(raw) or {}
                                seen = [str(x) for x in (pf.get("seen") or [])]
                                gone = set(returned)
                                keep = [q for q in seen if q not in gone]
                                if len(keep) != len(seen):
                                    pf["seen"] = keep
                                    set_user_setting(uid, "prefs", json.dumps(pf, ensure_ascii=False))
                        except Exception as e:
                            print("[practice] 退回未作答题时清理已做清单失败:", e)
                db().execute("""UPDATE practice_groups SET state='done', ended=?, total_ms=?
                                WHERE gid=? AND uid=?""",
                             (ts, max(0, _int(p.get("total_ms"), 0)), gid, uid))
            db().commit()
        out = {"ok": True}
        if returned:
            out["returned"] = returned
        return self._send(200, out)

    def api_practice_regrade(self, p):
        """对本人已交卷的先答后对模考组，用当前题库答案补核并归档成绩。"""
        uid = need_uid(p.get("token"))
        gid = (p.get("gid") or "").strip()[:40]
        gp = q_one("SELECT * FROM practice_groups WHERE gid=? AND uid=?", (gid, uid))
        if not gp or gp.get("mode") != "exam" or gp.get("answer_mode") != "deferred":
            return self._send(404, {"error": "没有可核分的模考记录"})
        if (gp.get("state") or "open") != "done":
            return self._send(409, {"error": "请先交卷，再补核答案"})
        meta = {}
        try:
            meta = q_one("SELECT id FROM qdb.papers WHERE id=?", (gp.get("title") or "",)) or {}
        except Exception:
            pass
        if not meta:
            return self._send(409, {"error": "仅支持完整整卷的补核分"})
        items = q_all("""SELECT it.qid,it.choice,it.dropped,q.answer
                        FROM practice_items it JOIN qdb.questions q ON q.qid=it.qid
                        WHERE it.gid=? AND it.uid=? ORDER BY it.pos""", (gid, uid))
        paper_items = q_all("SELECT qid FROM qdb.paper_items WHERE paper_id=? ORDER BY pos", (meta["id"],))
        if not paper_items or [str(x["qid"]) for x in paper_items] != [str(x["qid"]) for x in items]:
            return self._send(409, {"error": "模考题目与整卷清单不一致，停止补核分"})
        if any(int(it.get("dropped") or 0) for it in items):
            return self._send(409, {"error": "整卷中存在已丢弃题目，不能归档为完整模考成绩"})
        live = [it for it in items if not int(it.get("dropped") or 0)]
        valid = [it for it in live if re.fullmatch(r"[A-F]", str(it.get("answer") or "").strip(), re.I)]
        if not live or len(valid) != len(live):
            return self._send(200, {"ok": True, "ready": False, "gradable": len(valid), "total": len(live)})
        ts = now()
        correct = 0
        with _LOCK:
            for it in live:
                answer = str(it.get("answer") or "").strip().upper()
                choice = str(it.get("choice") or "").strip().upper()
                right = bool(choice and choice == answer)
                correct += int(right)
                db().execute("""UPDATE practice_items SET answer=?,correct=?,
                                  graded_at=CASE WHEN TRIM(IFNULL(choice,''))<>'' THEN COALESCE(graded_at,?)
                                                 ELSE graded_at END
                                WHERE gid=? AND uid=? AND qid=?""",
                             (answer, int(right), ts, gid, uid, it["qid"]))
            total = len(live)
            score = round(correct / total * 100, 1) if total else 0
            existing = q_one("SELECT id FROM exam_history WHERE user_id=? AND gid=? ORDER BY id DESC LIMIT 1", (uid, gid))
            if existing:
                db().execute("UPDATE exam_history SET total=?,correct=?,score=?,duration=?,ts=? WHERE id=?",
                             (total, correct, score, max(0, int(gp.get("total_ms") or 0) // 1000), ts, existing["id"]))
            else:
                db().execute("""INSERT INTO exam_history(title,total,correct,score,duration,ts,user_id,gid)
                                VALUES(?,?,?,?,?,?,?,?)""",
                             (gp.get("title") or "模拟考试", total, correct, score,
                              max(0, int(gp.get("total_ms") or 0) // 1000), ts, uid, gid))
            db().commit()
        return self._send(200, {"ok": True, "ready": True, "total": total,
                                "correct": correct, "score": score})

    def api_practice_end(self, p):
        """结束本组：记下结束时间与总用时（中途离开的组保持 open，回溯里显示「进行中」）。"""
        uid = need_uid(p.get("token"))
        gid = (p.get("gid") or "").strip()
        with _LOCK:
            n = db().execute("""UPDATE practice_groups SET state='done', ended=?, total_ms=?
                                WHERE gid=? AND uid=?""",
                             (now(), max(0, _int(p.get("total_ms"), 0)), gid, uid)).rowcount
            db().commit()
        if not n:
            return self._send(404, {"error": "没有这组练习记录"})
        return self._send(200, {"ok": True})

    def api_practice_drop(self, p):
        """删除一组「还没交卷」的练习记录。

        两个入口共用：练习中的「放弃本组」，以及今日回溯里清理没做完的半截记录。
        已交卷（state='done'）的记录不允许删除——那是真实做过的成绩，回溯里必须保留。
        """
        uid = need_uid(p.get("token"))
        gid = (p.get("gid") or "").strip()[:40]
        gp = q_one("SELECT gid, IFNULL(state,'open') state FROM practice_groups WHERE gid=? AND uid=?", (gid, uid))
        if not gp:
            return self._send(404, {"error": "没有这组练习记录"})
        if gp["state"] == "done":
            return self._send(409, {"error": "已交卷的练习记录不能删除"})
        with _LOCK:
            db().execute("DELETE FROM practice_items WHERE gid=?", (gid,))
            del_n = db().execute("DELETE FROM practice_groups WHERE gid=? AND uid=?", (gid, uid)).rowcount
            db().commit()
        return self._send(200, {"ok": True, "gid": gid, "removed": int(del_n or 0)})

    def _undo_group_grades(self, uid, gp, items):
        """撤回一组练习交卷时写下的评分：srs 整份还原到评分前，删掉那条 review 与改评快照。

        只撤「正好是这题最新一条评分」的那些。这题如果之后又复习 / 重练过，最新一条就不是
        本组的，保留不动——宁可留一次成绩，也不能把后续的复习进度删掉。
        返回撤掉的条数。
        """
        g_start = (gp["started"] or "").strip()
        g_end = (gp["ended"] or "").strip() or now()
        try:      # 历史记录没写 gid，按「组结束后半小时内」这个窗口找
            late = (datetime.datetime.fromisoformat(g_end)
                    + datetime.timedelta(minutes=30)).isoformat(timespec="seconds")
        except Exception:
            late = now()
        done = 0
        for it in items:
            qid = it["qid"]
            rev = q_one("""SELECT id FROM reviews WHERE qid=? AND user_id=? AND gid=?
                            ORDER BY id DESC LIMIT 1""", (qid, uid, gp["gid"]))
            if not rev and g_start:
                rev = q_one("""SELECT id FROM reviews WHERE qid=? AND user_id=?
                                 AND IFNULL(gid,'')='' AND ts>=? AND ts<=?
                               ORDER BY id DESC LIMIT 1""", (qid, uid, g_start, late))
            if not rev:
                continue
            last = q_one("SELECT id FROM reviews WHERE qid=? AND user_id=? ORDER BY id DESC LIMIT 1",
                         (qid, uid))
            undo = q_one("SELECT prev_json, review_id FROM grade_undo WHERE qid=? AND user_id=?",
                         (qid, uid))
            if (not last or not undo or int(last["id"] or 0) != int(rev["id"] or 0)
                    or int(undo["review_id"] or 0) != int(rev["id"] or 0)):
                continue
            try:
                prev = json.loads(undo["prev_json"] or "{}")
            except Exception:
                prev = {}
            if not prev:
                continue
            db().execute("""UPDATE srs SET status=?,ease=?,interval=?,repetitions=?,lapses=?,due=?,
                            last_review=?,correct=?,wrong=?,wb_status=?,wb_streak=?,last_choice=?,
                            ans_streak=?
                            WHERE qid=? AND user_id=?""",
                         tuple(prev.get(k) for k in self._SRS_SNAP) + (qid, uid))
            db().execute("DELETE FROM reviews WHERE id=?", (int(rev["id"]),))
            db().execute("DELETE FROM grade_undo WHERE qid=? AND user_id=?", (qid, uid))
            done += 1
        return done

    def _deduct_group_study(self, uid, day, ms, is_review):
        """把这组的逐题用时从当天学习时长里扣掉（只扣这组，不重算整天）。

        学习时长平时是「只补漏记、不改小」的，删除整组是唯一要往下走的场景：
        这组既然当作没发生过，它占的那几分钟也得一并退掉，否则会出现「今天 0 题却学了半小时」。
        """
        ms = max(0, int(ms or 0))
        if not ms or not day:
            return False
        cur = q_one("""SELECT ms, IFNULL(answer_ms,0) a, IFNULL(analysis_ms,0) an, IFNULL(review_ms,0) r
                       FROM study_time WHERE uid=? AND day=?""", (uid, day))
        if not cur:
            return False
        total = max(0, int(cur["ms"] or 0) - ms)
        ans = max(0, int(cur["a"] or 0) - (0 if is_review else ms))
        rev = max(0, int(cur["r"] or 0) - (ms if is_review else 0))
        db().execute("""UPDATE study_time SET ms=?, answer_ms=?, review_ms=?
                        WHERE uid=? AND day=?""", (total, ans, rev, uid, day))
        return True

    def api_practice_delete(self, p):
        """删除一整组练习（已交卷的也能删）：当作这组没发生过。

        与「放弃本组」的区别：放弃只停手，成绩还留在回溯里；删除会把组、逐题记录、
        交卷时写下的记忆曲线评分一起清掉，题数与学习时长同步退回。
        撤掉评分就等于这些题回到「未作答」，所以以后还能当新题抽到。
        """
        uid = need_uid(p.get("token"))
        gid = (p.get("gid") or "").strip()[:40]
        gp = q_one("SELECT * FROM practice_groups WHERE gid=? AND uid=?", (gid, uid))
        if not gp:
            return self._send(404, {"error": "没有这组练习记录"})
        r = self._delete_group(uid, gp)
        return self._send(200, {"ok": True, "gid": gid, **r})

    def _delete_group(self, uid, gp):
        """删掉一整组作答（组 + 逐题 + 交卷写下的评分 + 学习时长 + 关联模考成绩）。

        已交卷的也能删：用户口径是「这组当作没发生过」，题退回未作答、不留在复习里。
        撤回评分由 _undo_group_grades 做：只撤「正好是这题最新一笔」，
        之后又复习过的题保留后来的进度，宁可留一次成绩也不误删。
        """
        gid = gp["gid"]
        items = q_all("""SELECT qid, IFNULL(ms,0) ms, IFNULL(dropped,0) dropped,
                                IFNULL(graded_at,'') graded_at
                           FROM practice_items WHERE gid=?""", (gid,))
        qids = [x["qid"] for x in items if x.get("qid")]
        group_ms = sum(int(x["ms"] or 0) for x in items
                       if not int(x["dropped"] or 0) and x["graded_at"])
        is_review = (gp["mode"] == "review")
        with _LOCK:
            undo_n = self._undo_group_grades(uid, gp, items)
            db().execute("DELETE FROM practice_items WHERE gid=?", (gid,))
            db().execute("DELETE FROM practice_groups WHERE gid=? AND uid=?", (gid, uid))
            # 同一组的模考成绩一起删：整卷作答在「模考记录」里也有一行，
            # 只删回溯不删成绩，用户看到的就是「删了但成绩还在」。
            try:
                db().execute("DELETE FROM exam_history WHERE user_id=? AND IFNULL(gid,'')=?",
                             (uid, gid))
            except Exception as e:
                print("[practice] 删除模考成绩失败:", e)
            self._deduct_group_study(uid, (gp["started"] or "")[:10], group_ms, is_review)
            # 「近期已做过」清单也要把这几道题拿掉，否则它们仍被排除在新题之外，
            # 换了设备同步回来还会继续排除——用户在别处看到的就是「删了还是抽不到」。
            if qids:
                try:
                    raw = get_user_setting(uid, "prefs")
                    if raw:
                        pf = json.loads(raw) or {}
                        seen = [str(x) for x in (pf.get("seen") or [])]
                        gone = set(qids)
                        keep = [q for q in seen if q not in gone]
                        if len(keep) != len(seen):
                            pf["seen"] = keep
                            set_user_setting(uid, "prefs", json.dumps(pf, ensure_ascii=False))
                except Exception as e:
                    print("[practice] 清理已做清单失败:", e)
            db().commit()
        return {"questions": len(qids), "undo_grades": undo_n,
                "study_ms": group_ms, "qids": qids}

    def api_admin_purge_untouched(self, p):
        """管理员清理从未作答的误入复习题；默认只预览，执行须明确 confirm=1。"""
        need_admin(p.get("token"))
        uid = str(p.get("uid") or "").strip()
        if not uid:
            return self._send(400, {"error": "请指定要检查的账号 uid"})
        dry = str(p.get("confirm") or "").strip() not in ("1", "true", "yes")
        res = purge_untouched_progress(uid=uid, dry=dry)
        return self._send(200, res)

    def api_exam_delete(self, p):
        """删一条模考记录。带了 gid 就连那场考试的作答组一起删（题退回未作答）。"""
        uid = need_uid(p.get("token"))
        hid = _int(p.get("id"), 0)
        row = q_one("SELECT id, IFNULL(gid,'') gid FROM exam_history WHERE id=? AND user_id=?",
                    (hid, uid))
        if not row:
            return self._send(404, {"error": "没有这条模考记录"})
        out = {"ok": True, "id": hid, "gid": row["gid"], "questions": 0}
        gid = (row["gid"] or "").strip()
        if gid:
            gp = q_one("SELECT * FROM practice_groups WHERE gid=? AND uid=?", (gid, uid))
            if gp:
                out.update(self._delete_group(uid, gp))   # 里面会顺手删掉这条成绩
            else:
                with _LOCK:
                    db().execute("DELETE FROM exam_history WHERE id=? AND user_id=?", (hid, uid))
                    db().commit()
        else:
            with _LOCK:
                db().execute("DELETE FROM exam_history WHERE id=? AND user_id=?", (hid, uid))
                db().commit()
        return self._send(200, out)

    def api_practice_abort(self, p):
        """放弃本组：当作这组没发生过。

        口径（2026-11-30 用户确认）：放弃 = 删除记录，不保留作答信息。
        已判分的题按评分前快照还原 srs，删掉本组写入的 review，题回到未作答状态，
        下次仍然能被当作新题抽到；学习时长里这组占用的时间一并退回。
        「中途离开」不走这里——那只是把组留在 open，回溯里还能继续。
        """
        uid = need_uid(p.get("token"))
        gid = (p.get("gid") or "").strip()[:40]
        gp = q_one("SELECT * FROM practice_groups WHERE gid=? AND uid=?", (gid, uid))
        if not gp:
            return self._send(404, {"error": "没有这组练习记录"})
        if (gp["state"] or "open") == "done":
            return self._send(409, {"error": "已交卷的练习请用「删除记录」处理"})
        items = q_all("""SELECT qid, IFNULL(ms,0) ms, IFNULL(dropped,0) dropped,
                                IFNULL(graded_at,'') graded_at
                           FROM practice_items WHERE gid=?""", (gid,))
        qids = [x["qid"] for x in items if x.get("qid")]
        group_ms = sum(int(x["ms"] or 0) for x in items
                       if not int(x["dropped"] or 0) and x["graded_at"])
        is_review = (gp["mode"] == "review")
        with _LOCK:
            undo_n = self._undo_group_grades(uid, gp, items)
            db().execute("DELETE FROM practice_items WHERE gid=?", (gid,))
            db().execute("DELETE FROM practice_groups WHERE gid=? AND uid=?", (gid, uid))
            self._deduct_group_study(uid, (gp["started"] or "")[:10], group_ms, is_review)
            if qids:
                try:
                    raw = get_user_setting(uid, "prefs")
                    if raw:
                        pf = json.loads(raw) or {}
                        seen = [str(x) for x in (pf.get("seen") or [])]
                        gone = set(qids)
                        keep = [q for q in seen if q not in gone]
                        if len(keep) != len(seen):
                            pf["seen"] = keep
                            set_user_setting(uid, "prefs", json.dumps(pf, ensure_ascii=False))
                except Exception as e:
                    print("[practice] 放弃时清理已做清单失败:", e)
            db().commit()
        return self._send(200, {"ok": True, "state": "aborted", "gid": gid,
                                "questions": len(qids), "undo_grades": undo_n,
                                "study_ms": group_ms, "qids": qids})

    def api_practice_swap(self, p):
        """丢弃一题，当场补一道同类题（同模块 + 同大类），本组题数保持不变。

        丢弃本身写进 discarded：所有抽题模式都不再出现，真题浏览的「已丢弃」里能恢复。
        组内那一行打 dropped=1 留痕——今日回溯看得到「已丢弃」，但不计入题数与正确率。
        找不到同类题时返回 card=null，由前端把这道题从本组队列里摘掉（题数变少但不会错乱）。
        """
        uid = need_uid(p.get("token"))
        gid = (p.get("gid") or "").strip()[:40]
        qid = (p.get("qid") or "").strip()[:40]
        old = q_one("SELECT qid, module, IFNULL(category,'') category FROM qdb.questions WHERE qid=?", (qid,))
        if not old:
            return self._send(404, {"error": "没有这道题"})
        pos = 0
        # 丢之前先看它在不在复习计划里：前端据此提示「已一并移出复习」。
        # 只读不改 srs——丢弃靠 discarded 表统一排除，恢复后能按原进度回到复习池。
        was_review = bool(q_one(f"""SELECT 1 x FROM srs WHERE qid=? AND user_id=? AND {srs_live('srs')}""",
                               (qid, uid)))
        with _LOCK:
            db().execute("INSERT OR REPLACE INTO discarded(uid,qid,ts) VALUES(?,?,?)", (uid, qid, now()))
            scrub_snapshot_qid(uid, qid)
            if gid:
                row = q_one("SELECT pos, graded_at FROM practice_items WHERE gid=? AND uid=? AND qid=?",
                            (gid, uid, qid))
                if row and not row["graded_at"]:        # 没作答的才允许标丢弃；已判分的是真实成绩
                    db().execute("UPDATE practice_items SET dropped=1 WHERE gid=? AND uid=? AND qid=?",
                                 (gid, uid, qid))
                if row:
                    pos = int(row["pos"] or 0)
                else:
                    mx = q_one("SELECT MAX(pos) m FROM practice_items WHERE gid=?", (gid,)) or {}
                    pos = int(mx.get("m") or 0) + 1
            db().commit()
        excl = [x.strip() for x in (p.get("exclude") or "").split(",")
                if re.fullmatch(r"\d{1,20}", x.strip())][:400]
        excl_sql = (" AND q.qid NOT IN (%s)" % ",".join("?" * len(excl))) if excl else ""
        base_where = f"""q.qid NOT IN (SELECT qid FROM discarded WHERE uid=?)
                      AND q.qid NOT IN (SELECT qid FROM practice_items WHERE gid=?)
                      AND q.qid<>?{paper_lock_filter('q')}{excl_sql}"""

        def pick(extra, extra_args):
            sql = f"""SELECT q.* FROM qdb.questions q
                        LEFT JOIN srs s ON s.qid=q.qid AND s.user_id=?
                       WHERE {base_where}{extra}
                       ORDER BY (CASE WHEN s.qid IS NULL OR s.status='new' THEN 0 ELSE 1 END), RANDOM()
                       LIMIT 1"""
            # 参数顺序必须与 SQL 里的占位符一致：excl 的占位符在 base_where 末尾，所以排在 extra 之前
            return q_one(sql, tuple([uid, uid, gid or "-", qid] + excl + list(extra_args)))

        picked, how = None, ""
        if old["category"]:
            picked = pick(" AND q.module=? AND IFNULL(q.category,'')=?", (old["module"], old["category"]))
            how = "category"
        if not picked:
            picked = pick(" AND q.module=?", (old["module"],))
            how = "module"
        if not picked:
            return self._send(200, {"ok": True, "qid": "", "pos": pos, "card": None, "same": "",
                                    "was_review": was_review})
        ensure_srs_rows(uid, [picked["qid"]])
        if gid:
            with _LOCK:
                db().execute("""INSERT OR IGNORE INTO practice_items(gid,uid,qid,pos) VALUES(?,?,?,?)""",
                             (gid, uid, picked["qid"], pos))
                db().commit()
        return self._send(200, {"ok": True, "qid": picked["qid"], "pos": pos, "same": how,
                                "was_review": was_review,
                                "card": clean_card(picked, reveal=False)})

    def api_grade(self, p):
        try:
            qid_int = int(p.get("id")); grade = int(p.get("grade"))
        except Exception:
            return self._send(400, {"error": "id/grade required"})
        uid = need_uid(p.get("token"))
        timeout = 1 if p.get("timeout") else 0
        choice = (p.get("choice") or "").strip()[:4] or None
        # 这一笔评分属于哪一组（报告页自评 / 复习作答都会带）：删整组时靠它精确定位要撤哪一条
        gid = (p.get("gid") or "").strip()[:40]
        eqid = resolve_qid(qid_int)
        if not eqid:
            return self._send(404, {"error": "no such question"})
        # 服务端兜底：先答后对（整卷/模考/混合）的组里，没选选项的题一律不写记忆曲线。
        # 光靠前端跳过不够 —— 浏览器可能还缓存着旧 app.js，打开旧的报告页就会把
        # 空着的题按「忘记」全部补写进来，这正是「复习里一堆没做过的题」的来源。
        if not choice and gid:
            gp0 = q_one("SELECT mode, IFNULL(answer_mode,'') am FROM practice_groups"
                        " WHERE gid=? AND uid=?", (gid, uid))
            if gp0 and gp0["am"] == "deferred":
                return self._send(200, {"ok": True, "skipped": "unanswered", "eqid": eqid})
        st = q_one("SELECT * FROM srs WHERE qid=? AND user_id=?", (eqid, uid))
        if not st:   # 按需生成：极端情况下（旧缓存页面、外部写入）也能正常评分
            ensure_srs_rows(uid, [eqid])
            st = q_one("SELECT * FROM srs WHERE qid=? AND user_id=?", (eqid, uid))
        with _LOCK:
            if p.get("revise"):
                # 复习里改掌握程度：先撤回上一次评分再按新档位重算，不能让 SM2 连推进两次
                new = self._revise_grade(eqid, grade, uid, timeout, choice, gid)
                if new is None:               # 没有可撤的记录：退化成一次普通评分
                    new = self._apply_grade(eqid, grade, uid, timeout, choice, gid)
            else:
                new = self._apply_grade(eqid, grade, uid, timeout, choice, gid)
            db().commit()
        return self._send(200, {"ok": True, "eqid": eqid, **(new or {})})

    def api_note(self, p):
        eqid = resolve_qid(int(p.get("id", 0)))
        if not eqid:
            return self._send(404, {"error": "no question"})
        uid = need_uid(p.get("token"))
        text = (p.get("text") or "").strip()
        ts = now()          # 前端自动保存要用这个时间显示「已保存 · 11-24 10:32」
        with _LOCK:
            if text:
                db().execute("INSERT OR REPLACE INTO notes(qid,user_id,text,updated) VALUES(?,?,?,?)",
                             (eqid, uid, text, ts))
            else:
                db().execute("DELETE FROM notes WHERE qid=? AND user_id=?", (eqid, uid))
            db().commit()
        return self._send(200, {"ok": True, "text": text, "updated": ts if text else ""})

    def api_review_intervals(self, p):
        """批量现算四档间隔（复习会话恢复时用）。快照里带过来的旧数字一律作废。

        带 answer=right/wrong 表示「这题刚选完选项，客观对错已知」：只在本次到期天数上
        乘倍率（答对拉长、答错缩短），interval 仍是纯 SM-2 值。不带则等价旧行为。
        """
        uid = need_uid(p.get("token"))
        raw = p.get("ids")
        answer = {"right": True, "wrong": False}.get((p.get("answer") or "").strip().lower())
        ids = []
        if isinstance(raw, list):
            for x in raw[:120]:
                try:
                    ids.append(int(x))
                except (TypeError, ValueError):
                    pass
        out = {}
        if ids:
            cfg = (get_user_setting(uid, "review_pacing", "std") or "std",
                   review_preferences(uid)["intervals"])
            for ch in _chunks(ids, 100):
                for r in q_all("""SELECT q.id id, s.status st, s.interval iv, s.repetitions rp,
                                         s.ease ea, s.lapses lp, s.ans_streak ast
                                    FROM qdb.questions q
                                    LEFT JOIN srs s ON s.qid = q.qid AND s.user_id = ?
                                   WHERE q.id IN (%s)""" % ",".join("?" * len(ch)),
                                (uid, *ch)):
                    out[str(r["id"])] = review_interval_table(uid, {
                        "status": r["st"], "interval": r["iv"], "repetitions": r["rp"],
                        "ease": r["ea"], "lapses": r["lp"],
                        "ans_streak": r["ast"] or 0}, cfg,
                        answer=answer, streak=r["ast"] or 0)
        return self._send(200, {"tables": out})

    def api_fav(self, p):
        eqid = resolve_qid(int(p.get("id", 0)))
        if not eqid:
            return self._send(404, {"error": "no question"})
        uid = need_uid(p.get("token"))
        # 只认真正的真值：老写 bool(p.get("on")) 时，字符串 "0"/"false" 会被当成「收藏」，
        # 于是「取消收藏」反而又插了一条，按钮看着点了没反应。
        raw = p.get("on")
        on = raw is True or (isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw != 0) \
            or (isinstance(raw, str) and raw.strip().lower() in ("1", "true", "yes", "on"))
        ensure_srs_rows(uid, [eqid])   # 没进度行就补一条，保证后续评分/错题本可用
        with _LOCK:
            if on:
                db().execute("INSERT OR IGNORE INTO favorites(qid,user_id,added) VALUES(?,?,?)", (eqid, uid, now()))
            else:
                db().execute("DELETE FROM favorites WHERE qid=? AND user_id=?", (eqid, uid))
            db().commit()
        # 回一个「库里现在的真实状态」，前端按它渲染，不靠本地取反猜
        saved = 1 if q_one("SELECT 1 x FROM favorites WHERE qid=? AND user_id=?", (eqid, uid)) else 0
        return self._send(200, {"ok": True, "on": bool(saved), "fav": saved})

    def api_discard(self, p):
        """丢弃 / 恢复一道题。

        丢弃 = 这题「我不想再做」，抽题时全部模式都排除；记录留着，真题浏览的「已丢弃」
        列表里能找回来并一键恢复，所以不需要二次确认弹窗之外的保护。
        """
        eqid = resolve_qid(int(p.get("id", 0) or 0))
        if not eqid:
            return self._send(404, {"error": "no question"})
        uid = need_uid(p.get("token"))
        on = bool(p.get("on", 1))
        was_review = bool(q_one(f"""SELECT 1 x FROM srs WHERE qid=? AND user_id=? AND {srs_live('srs')}""",
                               (eqid, uid)))
        with _LOCK:
            if on:
                db().execute("INSERT OR REPLACE INTO discarded(uid,qid,ts) VALUES(?,?,?)",
                             (uid, eqid, now()))
                scrub_snapshot_qid(uid, eqid)
            else:
                db().execute("DELETE FROM discarded WHERE uid=? AND qid=?", (uid, eqid))
            db().commit()
        n = q_one("SELECT COUNT(*) n FROM discarded WHERE uid=?", (uid,))["n"]
        return self._send(200, {"ok": True, "on": on, "qid": eqid, "total": n,
                                "was_review": was_review})

    # ---------- 完整学习数据备份（JSON 导出 / 导入恢复） ----------
    def api_export_mydata(self, p):
        uid = need_uid(p.get("token"))
        out = {"format": "kaogong-backup-v1", "exported": now(),
               "srs": [], "reviews": [], "notes": [], "favorites": [],
               "doubt": [], "discarded": [], "exam": [], "study_time": [], "errors": []}
        try:
            u = q_one("SELECT id,IFNULL(username,'') username,IFNULL(name,'') name FROM users WHERE id=?", (uid,))
            out["user"] = dict(u) if u else {"id": uid}
        except Exception:
            out["user"] = {"id": uid}

        def dump(key, sql):
            try:
                out[key] = [dict(r) for r in q_all(sql, (uid,))]
            except Exception as e:
                out["errors"].append("%s: %s" % (key, e))

        dump("srs", "SELECT qid,status,ease,interval,repetitions,lapses,due,last_review,"
                    "correct,wrong,wb_status,wb_streak,last_choice,ans_streak FROM srs WHERE user_id=?")
        dump("reviews", "SELECT qid,grade,ts,interval_before,interval_after,ease,timeout "
                        "FROM reviews WHERE user_id=?")
        dump("notes", "SELECT qid,text,updated FROM notes WHERE user_id=?")
        dump("favorites", "SELECT qid,added FROM favorites WHERE user_id=?")
        dump("doubt", "SELECT qid,status,note,updated FROM doubt_status WHERE user_id=?")
        dump("exam", "SELECT title,total,correct,score,duration,ts FROM exam_history WHERE user_id=?")
        dump("discarded", "SELECT qid,ts FROM discarded WHERE uid=?")
        dump("study_time", "SELECT day,ms,IFNULL(answer_ms,0) answer_ms,"
                           "IFNULL(analysis_ms,0) analysis_ms,IFNULL(review_ms,0) review_ms "
                           "FROM study_time WHERE uid=?")
        out["counts"] = {k: len(out[k]) for k in ("srs", "reviews", "notes", "favorites",
                                                  "doubt", "discarded", "exam", "study_time")}
        fn = "kaogong-backup-%s.json" % today().replace("-", "")
        return self._send(200, out, extra={"Content-Disposition": 'attachment; filename="%s"' % fn})

    def api_import_mydata(self, p):
        """把备份 JSON 合并回当前账号：同一题取更晚的复习状态，计数取较大值，历史去重追加。"""
        uid = need_uid(p.get("token"))
        data = p.get("data") or {}
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except Exception:
                return self._send(400, {"error": "备份内容不是合法 JSON"})
        if not isinstance(data, dict) or not str(data.get("format", "")).startswith("kaogong-backup"):
            return self._send(400, {"error": "不是本应用导出的备份文件"})
        n = {k: 0 for k in ("srs", "reviews", "notes", "favorites", "doubt", "discarded", "exam", "study_time")}
        cols = ("status", "ease", "interval", "repetitions", "lapses", "due", "last_review",
                "correct", "wrong", "wb_status", "wb_streak", "last_choice", "ans_streak")
        with _LOCK:
            c = db()
            for r in data.get("srs") or []:
                qid = str(r.get("qid") or "")
                if not qid:
                    continue
                old = c.execute("SELECT correct,wrong,IFNULL(last_review,'') lr FROM srs WHERE qid=? AND user_id=?",
                                (qid, uid)).fetchone()
                nr = str(r.get("last_review") or "")
                if old and str(old["lr"]) > nr:
                    continue            # 现有进度更新，保留现有
                vals = [r.get(k) for k in cols]
                if old:
                    vals[cols.index("correct")] = max(int(old["correct"] or 0), int(r.get("correct") or 0))
                    vals[cols.index("wrong")] = max(int(old["wrong"] or 0), int(r.get("wrong") or 0))
                c.execute("INSERT OR REPLACE INTO srs(qid,user_id,%s) VALUES(?,?,%s)"
                          % (",".join(cols), ",".join("?" * len(cols))), [qid, uid] + vals)
                n["srs"] += 1
            for r in data.get("reviews") or []:
                qid = str(r.get("qid") or "")
                if not qid:
                    continue
                if c.execute("SELECT 1 FROM reviews WHERE user_id=? AND qid=? AND ts=?",
                             (uid, qid, r.get("ts"))).fetchone():
                    continue
                c.execute("INSERT INTO reviews(qid,user_id,grade,ts,interval_before,interval_after,ease,timeout) "
                          "VALUES(?,?,?,?,?,?,?,?)",
                          (qid, uid, r.get("grade"), r.get("ts"), r.get("interval_before"),
                           r.get("interval_after"), r.get("ease"), r.get("timeout") or 0))
                n["reviews"] += 1
            for r in data.get("notes") or []:
                qid, txt = str(r.get("qid") or ""), (r.get("text") or "")
                if not qid or not txt.strip():
                    continue
                old = c.execute("SELECT IFNULL(updated,'') u FROM notes WHERE qid=? AND user_id=?", (qid, uid)).fetchone()
                if old and str(old["u"]) > str(r.get("updated") or ""):
                    continue
                c.execute("INSERT OR REPLACE INTO notes(qid,user_id,text,updated) VALUES(?,?,?,?)",
                          (qid, uid, txt, r.get("updated") or now()))
                n["notes"] += 1
            for r in data.get("favorites") or []:
                qid = str(r.get("qid") or "")
                if not qid:
                    continue
                cur = c.execute("INSERT OR IGNORE INTO favorites(qid,user_id,added) VALUES(?,?,?)",
                                (qid, uid, r.get("added") or now()))
                n["favorites"] += cur.rowcount
            for r in data.get("doubt") or []:
                qid, st = str(r.get("qid") or ""), (r.get("status") or "")
                if not qid or st not in ("resolved", "open"):
                    continue
                c.execute("INSERT OR REPLACE INTO doubt_status(qid,user_id,status,note,updated) VALUES(?,?,?,?,?)",
                          (qid, uid, st, r.get("note") or "", r.get("updated") or now()))
                n["doubt"] += 1
            for r in data.get("discarded") or []:
                qid = str(r.get("qid") or "")
                if not qid:
                    continue
                cur = c.execute("INSERT OR IGNORE INTO discarded(uid,qid,ts) VALUES(?,?,?)",
                                (uid, qid, r.get("ts") or now()))
                n["discarded"] += cur.rowcount
            for r in data.get("study_time") or []:
                day = str(r.get("day") or "")
                if not day:
                    continue
                old = c.execute("""SELECT ms, IFNULL(answer_ms,0) answer_ms, IFNULL(analysis_ms,0) analysis_ms,
                                          IFNULL(review_ms,0) review_ms
                                   FROM study_time WHERE uid=? AND day=?""", (uid, day)).fetchone()
                ms = max(int(old["ms"] or 0) if old else 0, int(r.get("ms") or 0))
                # 三段取较大值合并（旧备份没有这三列 → 0，不会把已有拆解冲掉）
                parts = []
                for k in ("answer_ms", "analysis_ms", "review_ms"):
                    parts.append(max(int(old[k] or 0) if old else 0, int(r.get(k) or 0)))
                c.execute("""INSERT OR REPLACE INTO study_time(uid,day,ms,answer_ms,analysis_ms,review_ms)
                             VALUES(?,?,?,?,?,?)""", (uid, day, ms, *parts))
                n["study_time"] += 1
            for r in data.get("exam") or []:
                if not r.get("ts"):
                    continue
                if c.execute("SELECT 1 FROM exam_history WHERE user_id=? AND ts=?", (uid, r["ts"])).fetchone():
                    continue
                c.execute("INSERT INTO exam_history(title,total,correct,score,duration,ts,user_id) "
                          "VALUES(?,?,?,?,?,?,?)",
                          (r.get("title") or "模拟考试", r.get("total") or 0, r.get("correct") or 0,
                           r.get("score") or 0, r.get("duration") or 0, r.get("ts"), uid))
                n["exam"] += 1
            c.commit()
        _snapshot_user_db(tag="import")
        return self._send(200, {"ok": True, "imported": n,
                                "total": sum(n.values()),
                                "exported_at": data.get("exported") or ""})

    def api_review_settings(self, p):
        uid = need_uid(p.get("token"))
        raw_intervals = p.get("intervals") or {}
        if not isinstance(raw_intervals, dict):
            return self._send(400, {"error": "间隔设置格式不正确"})
        try:
            daily_limit = max(0, min(500, int(p.get("daily_limit", REVIEW_DAILY_LIMIT_DEFAULT))))
            intervals = {key: max(1, min(365, int(raw_intervals.get(key, REVIEW_GRADE_INTERVALS_DEFAULT[key]))))
                         for key in REVIEW_GRADE_INTERVALS_DEFAULT}
        except (TypeError, ValueError, KeyError):
            return self._send(400, {"error": "请输入有效的题量和间隔天数"})
        with _LOCK:
            set_user_setting(uid, "review_daily_limit", daily_limit)
            set_user_setting(uid, "review_grade_intervals", json.dumps(intervals, ensure_ascii=False))
            db().commit()
        return self._send(200, {"ok": True, "review_settings": {"daily_limit": daily_limit,
                                                                    "intervals": intervals}})

    def api_goal(self, p):
        uid = need_uid(p.get("token"))
        v = max(1, min(500, int(p.get("value", 120) or 120)))
        with _LOCK:
            set_user_setting(uid, "daily_goal", v)
            db().commit()
        return self._send(200, {"ok": True, "goal": v})

    def api_pacing(self, p):
        """复习节奏：tight 紧凑 ×0.7 / std 标准 ×1.0 / loose 舒缓 ×1.6，乘在每次算出的间隔上。"""
        uid = need_uid(p.get("token"))
        v = (p.get("value") or "std").strip()
        if v not in ("tight", "std", "loose"):
            return self._send(400, {"error": "不支持的节奏"})
        with _LOCK:
            set_user_setting(uid, "review_pacing", v)
            db().commit()
        return self._send(200, {"ok": True, "pacing": v})

    def api_review_plan(self, p):
        """复习计划：未来 30 天逐日到期题数 + 区间汇总，让「明天复习多少」看得见。"""
        uid = need_uid(p.get("token"))
        # 日期一律用本地 today()：SQLite 的 date('now') 是 UTC，和 today() 在东八区
        # 每天 00:00-08:00 会差一天，导致「复习计划」的今日待复习与总览对不上。
        t = today()
        LIVE = srs_live("srs")
        rows = q_all(f"""SELECT due, COUNT(*) n FROM srs WHERE user_id=? AND {LIVE}
                        AND due IS NOT NULL AND due > ?
                        GROUP BY due""", (uid, t))
        # 与 /api/next?mode=review 完全同口径：到期（due<=today）且今天还没复习过。
        # 少了后半句会让总览「今日待复习」把刚复习完的题继续算进去，和实际可抽池对不上。
        # 范围条件先算：今日待复习与错题池都按同一份模块 / 大类多选范围统计
        cond, cond_args = build_where(p.get("module"), p.get("category"), None)
        cond += discard_filter(uid)          # 与 /api/next 一致：被丢弃的题不参与抽题，也不计入池
        today_n = q_one(f"""SELECT COUNT(*) n FROM srs s JOIN qdb.questions q ON q.qid=s.qid
                            WHERE s.user_id=? AND {srs_live('s')} AND s.due<=?
                              AND IFNULL(date(s.last_review),'')<>?{cond}""",
                        (uid, t, t, *cond_args))["n"]
        plan = {r["due"]: r["n"] for r in rows}
        review_cfg = review_preferences(uid)
        completed_today = q_one("""SELECT COUNT(*) n FROM practice_items it
                                  JOIN practice_groups gp ON gp.gid=it.gid
                                  WHERE gp.uid=? AND gp.mode IN ('review','exam')
                                    AND date(CASE WHEN gp.mode='exam'
                                                  THEN COALESCE(NULLIF(it.answered_at,''),it.graded_at)
                                                  ELSE it.graded_at END)=?
                                    AND it.graded_at IS NOT NULL AND IFNULL(it.dropped,0)=0
                                    AND (gp.mode<>'exam' OR TRIM(IFNULL(it.choice,''))<>'')""", (uid, t))["n"]
        # 错题复习池：所有做错过的题（s.wrong>0，含已掌握 cleared），与 /api/next?mode=wrongreview 同口径；
        # 可带 module / category（支持逗号多选）缩小范围，供复习设置页提示「当前范围有多少题」。
        wrong_pool = q_one(f"""SELECT COUNT(*) n FROM qdb.questions q
                               JOIN srs s ON s.qid=q.qid AND s.user_id=?
                               WHERE s.wrong>0{cond}""", (uid, *cond_args))["n"]
        return self._send(200, {"today": today_n, "plan": plan,
                                "pacing": get_user_setting(uid, "review_pacing", "std") or "std",
                                "review_settings": review_cfg,
                                "completed_today": completed_today,
                                "wrong_pool": wrong_pool,
                                "remaining_today": max(0, review_cfg["daily_limit"] - completed_today)})

    def api_doubt(self, p):
        eqid = resolve_qid(int(p.get("id", 0)))
        if not eqid:
            return self._send(404, {"error": "no question"})
        uid = need_uid(p.get("token"))
        status = (p.get("status") or "").strip()
        note = (p.get("note") or "").strip()
        with _LOCK:
            if status or note:
                db().execute("INSERT OR REPLACE INTO doubt_status(qid,user_id,status,note,updated) VALUES(?,?,?,?,?)",
                             (eqid, uid, status, note, now()))
            else:
                db().execute("DELETE FROM doubt_status WHERE qid=? AND user_id=?", (eqid, uid))
            db().commit()
        return self._send(200, {"ok": True, "status": status})

    def api_exam_submit(self, p):
        items = p.get("items") or []
        title = (p.get("title") or "模拟考试").strip()[:40]
        duration = int(p.get("duration") or 0)
        uid = need_uid(p.get("token"))
        total = len(items); correct = 0
        if p.get("record_only"):
            # 统一到练习流之后的「只记成绩」入口：判分与记忆曲线由 /api/grade 负责，
            # 这里只补一条模考历史，避免同一道题被记两遍进度。
            total = max(0, _int(p.get("total"), 0)) or total
            correct = max(0, _int(p.get("correct"), 0))
            gid = (p.get("gid") or "").strip()[:40]
            score = round(correct / total * 100, 1) if total else 0
            with _LOCK:
                db().execute("""INSERT INTO exam_history(title,total,correct,score,duration,ts,user_id,gid)
                                VALUES(?,?,?,?,?,?,?,?)""",
                             (title, total, correct, score, duration, now(), uid, gid))
                db().commit()
            return self._send(200, {"ok": True, "total": total, "correct": correct, "score": score})
        eqids = [resolve_qid(int(it.get("id", 0) or 0)) for it in items]
        ensure_srs_rows(uid, [q for q in eqids if q])   # 交卷前统一补行（一次写）
        with _LOCK:
            for it, eqid in zip(items, eqids):
                if not eqid:
                    continue
                ok = bool(it.get("correct"))
                if ok:
                    correct += 1
                self._apply_grade(eqid, 4 if ok else 1, uid, 1 if it.get("timeout") else 0)
            score = round(correct / total * 100, 1) if total else 0
            db().execute("""INSERT INTO exam_history(title,total,correct,score,duration,ts,user_id)
                            VALUES(?,?,?,?,?,?,?)""", (title, total, correct, score, duration, now(), uid))
            db().commit()
        return self._send(200, {"ok": True, "total": total, "correct": correct, "score": score})


    # ---------- 账号：注册 / 登录 / 退出 / 密码 ----------
    def _new_uid(self):
        """生成新账号 id（不限制账号数量）。"""
        return "u" + secrets.token_hex(8)

    def _issue(self, uid):
        """签发新 token 并返回账号公开信息。"""
        tok = new_token()
        try:
            # 只新增一条会话，不覆盖 users.token 之外的东西：另一台设备的 token 依旧有效
            db().execute("INSERT OR REPLACE INTO sessions(token,uid,created) VALUES(?,?,?)",
                         (tok, uid, now()))
            db().execute("UPDATE users SET token=? WHERE id=?", (tok, uid))
            db().commit()
        except Exception:
            db().rollback()
            raise
        r = q_one("""SELECT id,name,username,anon,IFNULL(role,'student') role,
                            IFNULL(link_code,'') link_code FROM users WHERE id=?""", (uid,))
        return {"ok": True, "token": tok, "user": {"id": r["id"], "name": r["name"], "username": r["username"],
                                                  "anon": bool(r["anon"]), "role": r["role"] or "student",
                                                  "link_code": r["link_code"] or ""}}

    def api_auth_register(self, p):
        username = (p.get("username") or "").strip()
        name = (p.get("name") or username).strip()[:12]
        pw = p.get("password") or ""
        if len(username) < 2 or len(username) > 20:
            return self._send(400, {"error": "用户名需 2-20 个字符"})
        if not re.fullmatch(r"[\w一-龥\-]+", username):
            return self._send(400, {"error": "用户名仅支持中文、字母、数字、下划线、连字符"})
        if len(pw) < 6:
            return self._send(400, {"error": "密码至少 6 位"})
        if q_one("SELECT 1 FROM users WHERE username=?", (username,)):
            return self._send(400, {"error": "该用户名已被注册，换一个试试"})
        uid = self._new_uid()
        # 注册只建普通账号：管理员绝不会因为「有人注册」而被创建。
        # 唯一例外是全新空库（既没有任何账号、也没有任何管理员）时的第一个注册者，
        # 否则新部署将永远没有人能进入管理面板。只要库中已存在管理员账号，
        # 之后注册的一律是 role='student'，哪怕是第 2 个、第 100 个账号。
        with _LOCK:
            has_admin = q_one("SELECT 1 FROM users WHERE IFNULL(role,'student')='admin' LIMIT 1") is not None
            has_any_user = q_one("SELECT 1 FROM users LIMIT 1") is not None
            make_admin = (not has_admin) and (not has_any_user)
            try:
                db().execute("INSERT INTO users(id,name,username,pw_hash,token,created,role) VALUES(?,?,?,?,?,?,?)",
                             (uid, name or username, username, pw_hash(pw), "", now(),
                              "admin" if make_admin else "student"))
                if make_admin:
                    # 并发兜底：同一瞬间两个注册请求都判断为「空库」时，也只允许一个成为管理员
                    if q_one("SELECT COUNT(*) n FROM users WHERE IFNULL(role,'student')='admin'")["n"] > 1:
                        db().execute("UPDATE users SET role='student' WHERE id=?", (uid,))
                    else:
                        db().execute("INSERT OR REPLACE INTO settings(key,value) VALUES('admin_uid',?)", (uid,))
                init_user_srs(uid)      # 新账号初始化一套空白进度
                db().commit()
            except Exception:
                db().rollback()     # 失败整体回滚，不留半截账号
                raise
        return self._send(200, self._issue(uid))

    def api_auth_login(self, p):
        username = (p.get("username") or "").strip()
        pw = p.get("password") or ""
        r = q_one("SELECT * FROM users WHERE username=?", (username,))
        if not r:
            return self._send(401, {"error": "用户名或密码错误"})
        if not r["pw_hash"]:
            # 老账号尚未设置密码：提示前端进入「补设密码」流程
            return self._send(200, {"ok": False, "need_password": True, "username": username})
        if not pw_verify(pw, r["pw_hash"]):
            return self._send(401, {"error": "用户名或密码错误"})
        return self._send(200, self._issue(r["id"]))

    def api_auth_logout(self, p):
        tok = (p.get("token") or "").strip()
        if tok:
            uid = auth_uid(tok)          # 先按会话表解析，旧版单 token 也能识别
            with _LOCK:
                u = q_one("SELECT id,anon FROM users WHERE id=?", (uid,)) if uid else None
                if u and u["anon"]:
                    # 游客账号：退出即彻底清除，不留痕迹
                    for t in ("srs", "reviews", "notes", "favorites", "doubt_status", "exam_history"):
                        db().execute(f"DELETE FROM {t} WHERE user_id=?", (u["id"],))
                    db().execute("DELETE FROM study_time WHERE uid=?", (u["id"],))
                    db().execute("DELETE FROM grade_undo WHERE user_id=?", (u["id"],))
                    db().execute("DELETE FROM sessions WHERE uid=?", (u["id"],))
                    db().execute("DELETE FROM user_settings WHERE uid=?", (u["id"],))
                    db().execute("DELETE FROM users WHERE id=?", (u["id"],))
                else:
                    db().execute("DELETE FROM sessions WHERE token=?", (tok,))
                    db().execute("UPDATE users SET token='' WHERE token=?", (tok,))
                db().commit()
        return self._send(200, {"ok": True})

    def api_auth_guest(self, p):
        """游客模式（匿名）：免注册，自动生成仅本浏览器可见的云端身份。
        数据落服务端但与该 token 绑定；换浏览器/清缓存即新身份，彼此隔离。"""
        uid = self._new_uid()
        suffix = ''.join(secrets.choice("0123456789") for _ in range(4))
        username = "游客" + suffix
        while q_one("SELECT 1 FROM users WHERE username=?", (username,)):
            suffix = ''.join(secrets.choice("0123456789") for _ in range(4))
            username = "游客" + suffix
        with _LOCK:
            try:
                db().execute("INSERT INTO users(id,name,username,pw_hash,token,created,anon) VALUES(?,?,?,?,?,?,1)",
                             (uid, username, username, None, "", now()))
                init_user_srs(uid)
                db().commit()
            except Exception:
                db().rollback()
                raise
        return self._send(200, self._issue(uid))

    def api_auth_upgrade(self, p):
        """游客账号升级为正式账号：设定用户名 + 密码，解除匿名。"""
        uid = need_uid(p.get("token"))
        r = q_one("SELECT * FROM users WHERE id=?", (uid,))
        if not r["anon"]:
            return self._send(400, {"error": "该账号已是正式账号"})
        username = (p.get("username") or "").strip()
        pw = p.get("password") or ""
        if len(username) < 2 or len(username) > 20:
            return self._send(400, {"error": "用户名需 2-20 个字符"})
        if not re.fullmatch(r"[\w一-龥\-]+", username):
            return self._send(400, {"error": "用户名仅支持中文、字母、数字、下划线、连字符"})
        if len(pw) < 6:
            return self._send(400, {"error": "密码至少 6 位"})
        if q_one("SELECT 1 FROM users WHERE username=?", (username,)):
            return self._send(400, {"error": "该用户名已被占用，换一个试试"})
        with _LOCK:
            db().execute("UPDATE users SET username=?, name=?, pw_hash=?, anon=0 WHERE id=?",
                         (username, username, pw_hash(pw), uid))
            db().commit()
        return self._send(200, self._issue(uid))

    def api_auth_password(self, p):
        """修改密码（需已登录）；也用于老账号首次补设密码。"""
        uid = auth_uid(p.get("token"))
        old = p.get("old_password")
        newpw = p.get("password") or ""
        if len(newpw) < 6:
            return self._send(400, {"error": "新密码至少 6 位"})
        if not uid:
            # 未登录 → 走老账号补设：凭用户名 + 该账号当前无密码
            username = (p.get("username") or "").strip()
            r = q_one("SELECT * FROM users WHERE username=?", (username,))
            if not r or r["pw_hash"]:
                return self._send(401, {"error": "请重新登录后再修改密码"})
            uid = r["id"]
        else:
            r = q_one("SELECT * FROM users WHERE id=?", (uid,))
            if r["pw_hash"] and not pw_verify(old or "", r["pw_hash"]):
                return self._send(400, {"error": "原密码不正确"})
        with _LOCK:
            db().execute("UPDATE users SET pw_hash=? WHERE id=?", (pw_hash(newpw), uid))
            db().commit()
        return self._send(200, self._issue(uid))

    def api_auth_claim(self, p):
        """老账号首次补设密码：仅当该账号尚无密码时可用（一次性）。"""
        username = (p.get("username") or "").strip()
        pw = p.get("password") or ""
        legacy_id = (p.get("legacy_id") or "").strip()
        if len(pw) < 6:
            return self._send(400, {"error": "密码至少 6 位"})
        r = q_one("SELECT * FROM users WHERE username=?", (username,))
        if not r:
            return self._send(400, {"error": "账号不存在"})
        if r["pw_hash"]:
            return self._send(400, {"error": "该账号已设置密码，请直接登录"})
        # 必须携带本机此前保存的账号标识，避免陌生人抢注他人老账号
        if legacy_id and legacy_id != r["id"]:
            return self._send(400, {"error": "账号标识不匹配"})
        with _LOCK:
            db().execute("UPDATE users SET pw_hash=? WHERE id=?", (pw_hash(pw), r["id"]))
            db().commit()
        return self._send(200, self._issue(r["id"]))

    def api_users_rename(self, p):
        uid = need_uid(p.get("token"))
        name = (p.get("name") or "").strip()[:12]
        if not name:
            return self._send(400, {"error": "昵称不能为空"})
        with _LOCK:
            db().execute("UPDATE users SET name=? WHERE id=?", (name, uid))
            db().commit()
        return self._send(200, {"ok": True, "name": name})

    def api_admin_account_update(self, p):
        need_admin(p.get("token"))
        uid = str(p.get("uid") or "").strip()
        row = q_one("SELECT id FROM users WHERE id=?", (uid,))
        if not row:
            return self._send(404, {"error": "账号不存在"})
        name = str(p.get("name") or "").strip()[:40]
        username = str(p.get("username") or "").strip()[:40]
        password = str(p.get("password") or "")
        if not name or not username:
            return self._send(400, {"error": "名称和用户名不能为空"})
        if password and len(password) < 6:
            return self._send(400, {"error": "密码至少需要 6 位"})
        if q_one("SELECT id FROM users WHERE username=? AND id<>?", (username, uid)):
            return self._send(409, {"error": "用户名已被使用"})
        with _LOCK:
            if password:
                db().execute("UPDATE users SET name=?,username=?,pw_hash=? WHERE id=?",
                             (name, username, pw_hash(password), uid))
            else:
                db().execute("UPDATE users SET name=?,username=? WHERE id=?", (name, username, uid))
            db().commit()
        return self._send(200, {"ok": True})

    def api_admin_account_delete(self, p):
        admin_uid = need_admin(p.get("token"))
        uid = str(p.get("uid") or "").strip()
        row = q_one("SELECT id,role FROM users WHERE id=?", (uid,))
        if not row:
            return self._send(404, {"error": "账号不存在"})
        if uid == admin_uid:
            return self._send(400, {"error": "不能删除当前管理员账号"})
        if row["role"] == "admin" and q_one("SELECT COUNT(*) n FROM users WHERE role='admin'")["n"] <= 1:
            return self._send(400, {"error": "不能删除最后一个管理员"})
        with _LOCK:
            _delete_account_data(uid)
            db().execute("DELETE FROM users WHERE id=?", (uid,))
            db().commit()
        return self._send(200, {"ok": True})

    def api_admin_recalc_study(self, p):
        """按练习明细重算学习时长（管理员）。口径见 recalc_study_time。"""
        need_admin(p.get("token"))
        dry = str(p.get("dry") or "").strip() in ("1", "true", "yes")
        res = recalc_study_time(uid=str(p.get("uid") or "").strip() or None, dry=dry)
        return self._send(200, res)

    def api_admin_recalc_hard(self, p):
        """按新曲线重算「上一次评困难」的间隔（管理员）。默认只预览，confirm=1 才写库。"""
        need_admin(p.get("token"))
        dry = str(p.get("confirm") or "").strip() not in ("1", "true", "yes")
        res = recalc_hard_intervals(uid=str(p.get("uid") or "").strip() or None, dry=dry)
        return self._send(200, res)

    def api_qbanks_meta(self, p):
        """改题库名称与页面内容。只写覆盖表，不动 qbanks.json。"""
        uid = need_uid(p.get("token"))
        bid = str(p.get("id") or "").strip()[:120]
        bank = _QBANK_BY_ID.get(bid)
        if not bank:
            return self._send(404, {"error": "没有这个题库"})
        if bank.get("owner") and bank["owner"] != uid and not is_admin(uid):
            return self._send(403, {"error": "只能修改自己建的题库"})
        name = p.get("name", bank["name"])
        intro = p.get("intro", bank.get("intro") or "")
        if not isinstance(name, str) or not name.strip():
            return self._send(400, {"error": "题库名称不能为空"})
        name = name.strip()
        if len(name) > 40:
            return self._send(400, {"error": "题库名称最多 40 个字符"})
        if not isinstance(intro, str) or len(intro) > 600:
            return self._send(400, {"error": "题库简介最多 600 个字符"})
        with _LOCK:
            db().execute("""INSERT INTO qbank_meta(bank_id,name,intro,updated) VALUES(?,?,?,?)
                            ON CONFLICT(bank_id) DO UPDATE SET
                              name=excluded.name, intro=excluded.intro, updated=excluded.updated""",
                         (bid, name, intro.strip(), now()))
            db().commit()
        load_qbanks()
        return self._send(200, {"ok": True, "bank": {"id": bid, "name": name, "intro": intro.strip()}})

    def api_qbanks_ignore(self, p):
        """把自己不想要的题移出「练习新题」。

        qids 为空 + 给了 bank，就是整库开关；给了 qids 就是部分题目。
        只影响新题抽取，复习计划、真题浏览、错题本都不动 —— 想彻底删掉用「丢弃」。
        """
        uid = need_uid(p.get("token"))
        bid = str(p.get("bank") or "").strip()[:60]
        on = bool(p.get("on", 1))
        raw = p.get("qids")
        qids = [str(x).strip() for x in (raw if isinstance(raw, list) else []) if str(x).strip()]
        qids = [x for x in qids if re.fullmatch(r"\d+", x)][:3000]
        if bid and bid not in _QBANK_BY_ID:
            if bid == "builtin":
                return self._send(400, {"error": "全部题库请按题目忽略，不支持整库关闭"})
            return self._send(404, {"error": "没有这个题库"})
        if bid and not bank_visible(_QBANK_BY_ID.get(bid), uid, is_admin(uid)):
            return self._send(404, {"error": "没有这个题库"})
        if not qids:
            if not bid:
                return self._send(400, {"error": "请指定题库或题目"})
            qids = bank_ids_of(bid)
        if not qids:
            return self._send(400, {"error": "这个题库没有可操作的题目"})
        ts = now()
        with _LOCK:
            if on:
                db().executemany("""INSERT OR IGNORE INTO qbank_ignored(uid,bank_id,qid,ts)
                                    VALUES(?,?,?,?)""",
                                 [(uid, bid or "builtin", qid, ts) for qid in qids])
            else:
                for ch in _chunks(qids, 400):
                    db().execute("DELETE FROM qbank_ignored WHERE uid=? AND qid IN (%s)"
                                 % ",".join("?" * len(ch)), (uid, *ch))
            db().commit()
        total = q_one("SELECT COUNT(*) n FROM qbank_ignored WHERE uid=?", (uid,))["n"]
        return self._send(200, {"ok": True, "on": on, "count": len(qids), "ignored": total})

    def api_qbanks_import(self, p):
        """导入题库：只登记题目归属，不新增题目本身。

        格式与 qbanks.json 的 bank 一致（id/name/book/group_label/groups）。
        所有 qid 必须已经在题库里，缺一道就整份拒绝，避免出现「一半能练一半点开 404」。
        普通账号建的题库只对自己可见（个性化题库）；管理员带 shared=1 可建全体共享的题库。
        """
        uid = need_uid(p.get("token"))
        payload = p.get("bank") if isinstance(p.get("bank"), dict) else p.get("data")
        if not isinstance(payload, dict):
            return self._send(400, {"error": "题库内容格式不对"})
        bid = str(payload.get("id") or "").strip()
        if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z_-]{1,39}", bid):
            return self._send(400, {"error": "题库 ID 只能用 2-40 位字母、数字、下划线或短横线"})
        shared = bool(p.get("shared")) and is_admin(uid)
        # 个人题库用 `<uid>:<bid>` 做内部键，避免两个账号取同一个 id 互相覆盖
        internal = bid if shared else "%s:%s" % (uid, bid)
        if internal in _QBANK_BY_ID:
            return self._send(409, {"error": "这个题库 ID 已存在，请换一个"})
        bank = _norm_bank(payload)
        if not bank:
            return self._send(400, {"error": "题库里没有题目，至少需要一个题集"})
        qids = [x["qid"] for g in bank["groups"] for x in g["items"]]
        missing = []
        for ch in _chunks(qids, 400):
            got = {str(r["qid"]) for r in q_all(
                "SELECT qid FROM qdb.questions WHERE qid IN (%s)" % ",".join("?" * len(ch)), tuple(ch))}
            missing += [q for q in ch if q not in got]
        if missing:
            return self._send(400, {"error": "有 %d 道题不在题库里（如 %s），请先导入题目再建题库"
                                             % (len(missing), "、".join(missing[:5]))})
        with _LOCK:
            db().execute("""INSERT OR REPLACE INTO qbank_custom(bank_id,payload,created,uid)
                            VALUES(?,?,?,?)""",
                         (internal, json.dumps(payload, ensure_ascii=False), now(),
                          "" if shared else uid))
            db().commit()
        load_qbanks()
        return self._send(200, {"ok": True, "id": internal, "total": bank["total"],
                                "bank": next((x for x in qbanks_meta(uid, is_admin(uid))
                                              if x["id"] == internal), None)})

    def api_qbanks_from_paper(self, p):
        """把一套试卷收进「个性化题库」（普通账号可用）。

        题号直接读 paper_items（导入过的卷）或按 questions.paper 聚合，
        所以用户不需要自己拼 qid 清单就能建一个可整库练习的题库。
        """
        uid = need_uid(p.get("token"))
        paper = str(p.get("paper") or "").strip()
        name = str(p.get("name") or "").strip()[:40]
        if not paper:
            return self._send(400, {"error": "请选择一套试卷"})
        items = []
        try:
            items = [str(r["qid"]) for r in q_all(
                "SELECT qid FROM qdb.paper_items WHERE paper_id=? ORDER BY pos", (paper,))]
        except Exception:
            items = []
        if not items:
            items = [str(r["qid"]) for r in q_all(
                "SELECT qid FROM qdb.questions WHERE paper=? ORDER BY module, category, id", (paper,))]
        items = [x for x in items if re.fullmatch(r"\d+", x)]
        if len(items) < 2:
            return self._send(400, {"error": "这套试卷还没有足够题目，暂时不能建成题库"})
        if not name:
            row = q_one("SELECT name FROM qdb.papers WHERE id=?", (paper,)) \
                or q_one("SELECT paper name FROM qdb.questions WHERE paper=? LIMIT 1", (paper,))
            name = str((row or {}).get("name") or paper)[:40]
        # 内部键用短摘要：试卷名可能几十个汉字，直接当 id 会让 URL 变很长
        internal = "%s:%s" % (uid, hashlib.sha1(paper.encode("utf-8")).hexdigest()[:10])
        if internal in _QBANK_BY_ID:
            return self._send(409, {"error": "这套试卷已经在你的题库里了"})
        payload = {"id": internal.rsplit(":", 1)[-1], "name": name,
                   "group_label": "试卷题", "intro": "",
                   "groups": [{"key": paper, "n": len(items),
                               "items": [{"qid": q, "no": i + 1} for i, q in enumerate(items)]}]}
        with _LOCK:
            db().execute("""INSERT OR REPLACE INTO qbank_custom(bank_id,payload,created,uid)
                            VALUES(?,?,?,?)""",
                         (internal, json.dumps(payload, ensure_ascii=False), now(), uid))
            db().commit()
        load_qbanks()
        return self._send(200, {"ok": True, "id": internal, "total": len(items),
                                "bank": next((x for x in qbanks_meta(uid, is_admin(uid))
                                              if x["id"] == internal), None)})

    def api_qbanks_delete(self, p):
        """删除个性化题库（系统共享题库不允许删，只能整库移出新题）。"""
        uid = need_uid(p.get("token"))
        bid = str(p.get("id") or "").strip()[:120]
        bank = _QBANK_BY_ID.get(bid)
        if not bank:
            return self._send(404, {"error": "没有这个题库"})
        if not bank.get("owner"):
            return self._send(400, {"error": "系统题库不能删除，可以整库移出新题"})
        if bank["owner"] != uid and not is_admin(uid):
            return self._send(403, {"error": "只能删除自己建的题库"})
        with _LOCK:
            db().execute("DELETE FROM qbank_custom WHERE bank_id=?", (bid,))
            db().execute("DELETE FROM qbank_meta WHERE bank_id=?", (bid,))
            db().execute("DELETE FROM qbank_ignored WHERE bank_id=?", (bid,))
            db().commit()
        load_qbanks()
        return self._send(200, {"ok": True, "id": bid})

    def api_admin_paper_lock(self, p):
        """全局锁定/解锁试卷。锁定只影响日常抽新题，不影响整卷考试入口。"""
        need_admin(p.get("token"))
        ids = p.get("papers")
        if not isinstance(ids, list):
            return self._send(400, {"error": "papers 必须是试卷编号数组"})
        locked = 1 if bool(p.get("locked")) else 0
        known = {str(row["id"]) for row in exam_paper_list(limit=1000)}
        selected = list(dict.fromkeys(str(x).strip() for x in ids if str(x).strip()))
        if any(paper not in known for paper in selected):
            return self._send(400, {"error": "试卷列表已变化，请刷新后重试"})
        with _LOCK:
            for paper in selected:
                if locked:
                    db().execute("INSERT OR REPLACE INTO paper_locks(paper_id,locked,updated) VALUES(?,1,?)",
                                 (paper, now()))
                else:
                    db().execute("DELETE FROM paper_locks WHERE paper_id=?", (paper,))
            db().commit()
        return self._send(200, {"ok": True, "locked": locked, "count": len(selected)})

    def api_admin_paper_import(self, p):
        """按「完整试卷」导入习题（管理员）。

        body 既可以直接是 {paper:{…}, items:[…]}，也可以套一层 {data:{…}}。
        题目写进题库（qdb.questions），卷子清单写进 qdb.papers / qdb.paper_items，
        模拟考试的「整卷」立刻能选到这份卷。重复导入同一份卷子不会产生重复题：
        按去标签后的题干认领已有题目复用 qid。
        """
        need_admin(p.get("token"))
        payload = p.get("data") if isinstance(p.get("data"), dict) else p
        dry = str(p.get("dry") or "").strip() in ("1", "true", "yes")
        link_only = str(p.get("link_only") or "").strip() in ("1", "true", "yes")
        try:
            with _LOCK:
                res = paper_import.import_paper(db(), payload, dry=dry, prefix="qdb",
                                                link_only=link_only)
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        except sqlite3.OperationalError as e:
            return self._send(500, {"error": "题库写入失败（可能是只读或被占用）：%s" % e})
        # 题库总数变了，stats 里的缓存要失效
        global _Q_TOTAL
        _Q_TOTAL = None
        res["ok"] = True
        return self._send(200, res)

    def api_backup_run(self, p):
        """管理员手动创建一份全库快照（每日 0 点之外随时可加一份）。

        全库快照本身已包含所有账号的数据，不再顺带生成按账号的 JSON 副本。
        """
        need_admin(p.get("token"))
        snap = _snapshot_user_db(tag="manual")
        return self._send(200 if snap else 500, {"ok": bool(snap),
                                                  "name": os.path.basename(snap) if snap else "",
                                                  "error": "" if snap else "快照失败，请检查服务端磁盘空间与目录权限"})

    def api_user_backup_run(self, p):
        """用户手动保存一份云端快照（覆盖上一份，账号下始终只有一份）。"""
        uid = need_uid(p.get("token"))
        result = _snapshot_one_account(uid)
        return self._send(200 if result else 500, {"ok": bool(result),
                                                  "name": os.path.basename(result) if result else "",
                                                  "error": "" if result else "云端快照失败，请稍后再试"})

    def api_user_backup_restore(self, p):
        uid = need_uid(p.get("token"))
        name = str(p.get("name") or "")
        if not re.fullmatch(r"account-\d{8}\.json", name):
            return self._send(400, {"error": "快照名称无效"})
        source = os.path.join(_account_folder(uid), name)
        if not os.path.isfile(source):
            return self._send(404, {"error": "找不到本账号快照"})
        try:
            with open(source, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("user", {}).get("id") != uid:
                return self._send(403, {"error": "该快照不属于当前账号"})
            return self.api_import_mydata({"token": p.get("token"), "data": data})
        except Exception as e:
            return self._send(400, {"error": "个人快照读取失败：%s" % e})

    def api_user_backup_config(self, p):
        """个人云端快照列表（GET）；备份不再支持自定义目录，写入分支已删除。"""
        uid = need_uid(p.get("token"))
        return self._send(200, {"ok": True, "storage": "server", "keep": ACCOUNT_SNAPSHOT_KEEP,
                                "snapshots": _list_account_snapshots(uid)})

    def api_user_backup_delete(self, p):
        """删除自己的一份云端快照；只能删本账号目录下的文件。"""
        uid = need_uid(p.get("token"))
        name = str(p.get("name") or "")
        if not re.fullmatch(r"account-\d{8}\.json", name):
            return self._send(400, {"error": "快照名称无效"})
        target = os.path.join(_account_folder(uid), name)
        if not os.path.isfile(target):
            return self._send(404, {"error": "找不到该快照"})
        try:
            os.remove(target)
        except OSError as e:
            return self._send(500, {"error": "删除失败：%s" % e})
        return self._send(200, {"ok": True})

    def api_backup_delete(self, p):
        need_admin(p.get("token"))
        name = str(p.get("name") or "")
        if not name.startswith("users-") or not name.endswith(".db") or os.path.basename(name) != name:
            return self._send(400, {"error": "快照名称无效"})
        removed = False
        for folder in (_backup_instance_dir(), BACKUP_DIR):
            target = os.path.join(folder, name)
            if os.path.isfile(target):
                try:
                    os.remove(target)
                    removed = True
                except OSError as e:
                    return self._send(500, {"error": "删除失败：%s" % e})
        return self._send(200 if removed else 404, {"ok": removed,
                              "error": "找不到该快照" if not removed else ""})

    def api_announcement(self, p):
        uid = need_uid(p.get("token"))
        row = q_one("SELECT value FROM settings WHERE key='announcement_current'")
        announcement = None
        if row and row["value"]:
            try:
                announcement = json.loads(row["value"])
            except Exception:
                pass
        if viewas_uid():
            return self._send(200, {"announcement": announcement, "seen": False})
        read = q_one("SELECT value FROM user_settings WHERE uid=? AND key='announcement_read_id'", (uid,))
        return self._send(200, {"announcement": announcement,
                                "seen": bool(announcement and read and read["value"] == announcement.get("id"))})

    def api_announcement_read(self, p):
        uid = need_uid(p.get("token"))
        announcement_id = str(p.get("id") or "")[:80]
        if not announcement_id:
            return self._send(400, {"error": "公告 ID 不能为空"})
        with _LOCK:
            set_user_setting(uid, "announcement_read_id", announcement_id)
            db().commit()
        return self._send(200, {"ok": True})

    def api_admin_announcement(self, p):
        need_admin(p.get("token"))
        title = str(p.get("title") or "").strip()[:120]
        content = str(p.get("content") or "").strip()[:12000]
        if not title or not content:
            return self._send(400, {"error": "公告标题和内容不能为空"})
        announcement = {"id": secrets.token_urlsafe(12), "title": title,
                        "content": content, "updated": now()}
        with _LOCK:
            set_setting("announcement_current", json.dumps(announcement, ensure_ascii=False))
            db().commit()
        return self._send(200, {"ok": True, "announcement": announcement})

    # ---------- 管理员：应用更新 ----------
    def _update_status_payload(self):
        data = _update_engine().status(app_ver())
        data["job"] = _update_job_snapshot()
        data["update_dir"] = UPDATE_DIR
        return data

    def api_admin_update_config(self, p):
        need_admin(p.get("token"))
        try:
            cfg = _update_cfg_from_payload(p)
        except update_mod.UpdateError as e:
            return self._send(400, {"error": str(e)})
        return self._send(200, {"ok": True, "config": update_mod.mask_config(cfg)})

    def api_admin_update_check(self, p):
        need_admin(p.get("token"))
        try:
            cfg = _update_cfg_from_payload(p)
        except update_mod.UpdateError as e:
            return self._send(400, {"error": str(e)})
        try:
            res = update_mod.Updater(HERE, UPDATE_DIR, **cfg).check(app_ver())
        except update_mod.UpdateError as e:
            return self._send(200, {"ok": False, "error": str(e), "current_version": app_ver()})
        return self._send(200, res)

    def api_admin_update_apply(self, p):
        need_admin(p.get("token"))
        try:
            _update_cfg_from_payload(p)
        except update_mod.UpdateError as e:
            return self._send(400, {"error": str(e)})
        if not _update_job_start("apply", force=bool(p.get("force"))):
            return self._send(409, {"error": "已有更新任务正在进行，请稍候再试"})
        return self._send(200, {"ok": True, "job": _update_job_snapshot()})

    def api_admin_update_rollback(self, p):
        need_admin(p.get("token"))
        if not _update_job_start("rollback"):
            return self._send(409, {"error": "已有更新任务正在进行，请稍候再试"})
        return self._send(200, {"ok": True, "job": _update_job_snapshot()})

    def api_backup_restore(self, p):
        need_admin(p.get("token"))
        name = str(p.get("name") or "")
        if not name or os.path.basename(name) != name:
            return self._send(400, {"error": "快照名称无效"})
        folders = [_backup_instance_dir(), BACKUP_DIR]
        src = next((os.path.join(d, name) for d in folders if os.path.isfile(os.path.join(d, name))), None)
        if not src:
            return self._send(404, {"error": "找不到该快照"})
        try:
            check = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(os.path.abspath(src)), uri=True)
            valid = check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            has_users = check.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
            check.close()
            if not valid or not has_users:
                return self._send(400, {"error": "快照校验失败"})
            safety = _snapshot_user_db(tag="prerestore")
            if not safety:
                return self._send(500, {"error": "恢复前快照失败，已取消恢复"})
            with _LOCK:
                source = sqlite3.connect(src, timeout=10)
                source.backup(db())
                db().commit()
                source.close()
            try:
                ensure_tables()      # 旧快照可能缺新表（如 grade_undo），恢复后按当前版本补齐
            except Exception as e:
                print("[restore] 补建表结构失败（不影响启动，重启会重试）:", e)
            return self._send(200, {"ok": True, "restored": name, "safety_snapshot": safety})
        except Exception as e:
            return self._send(500, {"error": "恢复失败：%s" % e})

    PREFS_KEYS = ("limits", "limitOn", "theme", "fontscale", "focus", "navfit",
                  "answerMode", "readw", "sessionSize", "rmouse", "seen")

    def api_workspace(self, p):
        uid = need_uid(p.get("token"))
        day = today()
        try:
            changes = {}
            name = None
            if "name" in p:
                raw_name = p["name"]
                if not isinstance(raw_name, str) or not raw_name.strip():
                    raise ValueError("昵称不能为空")
                name = raw_name.strip()
                if len(name) > 12:
                    raise ValueError("昵称最多 12 个字符")
            if "signature" in p:
                if not isinstance(p["signature"], str) or len(p["signature"]) > 80:
                    raise ValueError("签名最多 80 个字符")
                changes["signature"] = p["signature"].strip()
            for key in ("signature_image", "background"):
                if key in p:
                    changes[key] = workspace_image(p[key])
            if "mode" in p:
                if p["mode"] not in WORKSPACE_MODES:
                    raise ValueError("请选择有效的时长口径")
                changes["mode"] = p["mode"]
            if "card_ratio" in p:
                ratio = str(p["card_ratio"] or "").strip()
                if not WORKSPACE_RATIO.match(ratio):
                    raise ValueError("卡片比例须写成 16:9 这样的宽:高，且每边 1-40")
                changes["card_ratio"] = ratio
            if "card_fields" in p:
                raw_fields = p["card_fields"]
                if not isinstance(raw_fields, list):
                    raise ValueError("卡片信息配置格式不对")
                picked = []
                for key in raw_fields:
                    if key in WORKSPACE_FIELDS and key not in picked:
                        picked.append(key)
                if not picked:
                    raise ValueError("至少保留一项卡片信息")
                changes["card_fields"] = picked
            if "card_mask" in p:
                mask = p["card_mask"]
                if type(mask) is not int or not 0 <= mask <= 100:
                    raise ValueError("卡片蒙版须为 0 至 100 的整数（百分比）")
                changes["card_mask"] = mask
            if "card_text_color" in p:
                color = p["card_text_color"]
                if color not in ("auto", "dark", "light"):
                    raise ValueError("请选择有效的总览文字颜色")
                changes["card_text_color"] = color
            if "minutes" in p:
                minutes = p["minutes"]
                if p.get("day") != day:
                    return self._send(409, {"error": "已跨日，请刷新后再填写今日时长"})
                if minutes is not None and (type(minutes) is not int or not 0 <= minutes <= 1440):
                    raise ValueError("分钟数须为 0 至 1440 之间的整数")
                changes["minutes"] = minutes
        except ValueError as error:
            return self._send(400, {"error": str(error)})
        with _LOCK, db() as conn:
            prefs = workspace_preferences(uid, day)
            prefs.update(changes)
            set_user_setting(uid, "workspace", json.dumps(prefs, ensure_ascii=False))
            if name is not None:
                conn.execute("UPDATE users SET name=? WHERE id=?", (name, uid))
        result = {"ok": True, "workspace": prefs}
        if name is not None:
            result["name"] = name
        return self._send(200, result)

    def api_prefs(self, p):
        """保存本机偏好到当前账号。写入为「合并」：seen 取并集（保留最近 800 条），
        limits 按模块合并，其余字段后写覆盖先写，避免多设备互相清空。"""
        uid = need_uid(p.get("token"))
        d = p.get("prefs")
        if not isinstance(d, dict):
            return self._send(400, {"ok": False, "error": "prefs 必须是对象"})
        cur = {}
        raw = get_user_setting(uid, "prefs")
        if raw:
            try:
                cur = json.loads(raw) or {}
            except Exception:
                cur = {}
        if not isinstance(cur, dict):
            cur = {}
        merged = dict(cur)
        for k in self.PREFS_KEYS:
            if k not in d:
                continue
            v = d[k]
            if k == "seen":
                if isinstance(v, list):
                    seq = []
                    for q in list(cur.get("seen") or []) + [str(x) for x in v]:
                        if q and q not in seq:
                            seq.append(q)
                    merged["seen"] = seq[-800:]
                continue
            if k == "limits":
                if isinstance(v, dict):
                    lm = dict(cur.get("limits") or {})
                    for a, b in v.items():
                        try:
                            lm[str(a)] = max(1, min(500, int(b)))
                        except Exception:
                            pass
                    merged["limits"] = lm
                continue
            merged[k] = v
        ts = now()
        with _LOCK:
            set_user_setting(uid, "prefs", json.dumps(merged, ensure_ascii=False))
            set_user_setting(uid, "prefs_at", ts)
            db().commit()
        return self._send(200, {"ok": True, "updated": ts})

    def api_session_save(self, p):
        """多端续做：把「做到第几题、每题选了什么」存进账号。

        只存进度骨架（题号列表 + 作答 + 统计），题干不进库：整组题传上去太重，
        复习一组最多 500 道、几百 KB，每答一题上传一次手机上扛不住。
        恢复时按题号重新取题干（POST /api/session/cards）。
        """
        uid = need_uid(p.get("token"))
        key = str(p.get("key") or "main")[:40]
        if p.get("clear"):
            with _LOCK:
                db().execute("DELETE FROM practice_snapshots WHERE uid=? AND key=?", (uid, key))
                db().commit()
            return self._send(200, {"ok": True, "cleared": 1})
        data = p.get("data")
        if not isinstance(data, dict) or data.get("kind") != "study":
            return self._send(400, {"ok": False, "error": "data 必须是练习进度对象"})
        if not isinstance(data.get("qids"), list) or not data.get("qids"):
            return self._send(400, {"ok": False, "error": "缺少题号列表"})
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        if len(raw) > 400_000:
            return self._send(413, {"ok": False, "error": "进度快照过大"})
        at = _int(data.get("savedAt"), 0)
        with _LOCK:
            cur = q_one("SELECT data, saved_at FROM practice_snapshots WHERE uid=? AND key=?", (uid, key))
            if cur and cur["data"]:
                try:
                    old = json.loads(cur["data"]) or {}
                except Exception:
                    old = {}
                # 两台设备各做一半时「最后落盘的那份算数」。老设备把更旧的进度推上来
                # 不能盖掉新的（手机已经做到第 12 题，PC 还停在第 3 题）。
                if _int(old.get("savedAt"), 0) > at:
                    return self._send(200, {"ok": True, "stale": 1, "saved_at": cur["saved_at"]})
            ts = now()
            db().execute("INSERT OR REPLACE INTO practice_snapshots(uid,key,data,saved_at) VALUES(?,?,?,?)",
                         (uid, key, raw, ts))
            db().commit()
        return self._send(200, {"ok": True, "saved_at": ts})

    def api_session_cards(self, p):
        """按题号把一组题的题干取回来：换设备接着做时用。

        走 POST 而不是把题号拼进 query string —— 复习组最多 500 道，
        拼进地址栏会越过网关 8KB 的请求行上限，直接 414（页面上只显示「网络连接失败」）。
        """
        uid = need_uid(p.get("token"))
        raw = p.get("ids")
        ids = []
        seen = set()
        for x in (raw if isinstance(raw, list) else []):
            v = _int(x, 0)
            if v > 0 and v not in seen:
                seen.add(v)
                ids.append(v)
        ids = ids[:600]
        if not ids:
            return self._send(200, {"ok": True, "count": 0, "cards": []})
        mode = str(p.get("mode") or "")
        ph = ",".join("?" * len(ids))
        rows = q_all("SELECT * FROM qdb.questions WHERE id IN (%s)" % ph, tuple(ids))
        order = {v: i for i, v in enumerate(ids)}
        rows.sort(key=lambda r: order.get(r["id"], len(ids)))   # 保持原组顺序
        cards = [clean_card(r, reveal=False) for r in rows]
        disc = set(discarded_qids(uid)) if cards else set()
        if cards:
            favs = fav_qids(uid, [c["qid"] for c in cards])
            memo = {}
            for ch in _chunks([c["qid"] for c in cards]):
                for nt in q_all("SELECT qid,text,updated FROM notes WHERE user_id=? AND qid IN (%s)"
                                % ",".join("?" * len(ch)), (uid, *ch)):
                    memo[nt["qid"]] = nt
            for c in cards:
                nt = memo.get(c["qid"])
                c["note"] = nt["text"] if nt else ""
                c["note_updated"] = nt["updated"] if nt else ""
                c["fav"] = 1 if c["qid"] in favs else 0
                # 已被丢弃的题仍按原顺序返回，但打上标记：前端恢复续做时剔除，
                # 不能让它留在复习队列里（留在队里就是「点进去也做不了」）。
                c["dropped"] = 1 if c["qid"] in disc else 0
        if mode == "review" and cards:
            # 复习的四档天数随卡走，和 /api/next 一致：续做时改掌握程度才看得到当前天数
            cfg = (get_user_setting(uid, "review_pacing", "std") or "std",
                   review_preferences(uid)["intervals"])
            for c in cards:
                sr = q_one("SELECT * FROM srs WHERE qid=? AND user_id=?", (c["qid"], uid))
                st = dict(sr) if sr else {}
                c["review_intervals"] = review_interval_table(uid, {
                    "status": st.get("status"), "interval": st.get("interval"),
                    "repetitions": st.get("repetitions"), "ease": st.get("ease"),
                    "lapses": st.get("lapses"),
                }, cfg)
        return self._send(200, {"ok": True, "count": len(cards), "cards": cards})

    def api_study_time(self, p):
        """累计学习时长（毫秒）。前端在答题页 / 解析页按秒累计，每 20 秒或离开页面时上报一次。

        ms 是总时长；parts 是它的拆解：answer 做题 / analysis 看解析 / review 复习到期。
        旧版页面只报 ms（没有 parts）时全部算作做题，保证总数永远准确、三段之和不超过总数。
        单次每段上限 6 小时，避免异常数据把统计冲爆。
        """
        uid = need_uid(p.get("token"))
        try:
            ms = int(p.get("ms") or 0)
        except (TypeError, ValueError):
            ms = 0
        ms = max(0, min(ms, 6 * 3600 * 1000))
        cap = 6 * 3600 * 1000
        parts = {"answer": 0, "analysis": 0, "review": 0}
        raw = p.get("parts")
        if isinstance(raw, dict):
            for k in parts:
                try:
                    parts[k] = max(0, min(int(raw.get(k) or 0), cap))
                except (TypeError, ValueError):
                    parts[k] = 0
        if not any(parts.values()):
            parts["answer"] = ms                   # 老页面 / 只报总数：算作做题
        add = sum(parts.values())
        d = today()
        # 前端每次「未确认的增量」带同一个 rid，重发时不变：弱网下请求已落库、响应却丢了的
        # 那一次，重发会被这里认出来，只返回当前值，不再累加第二遍。
        rid = (p.get("rid") or "").strip()[:48]
        if add:
            with _LOCK:
                dup = False
                if rid:
                    cur = db().execute(
                        "INSERT OR IGNORE INTO study_credit(uid,rid,day,ms,ts) VALUES(?,?,?,?,?)",
                        (uid, rid, d, add, now()))
                    dup = (cur.rowcount == 0)
                if not dup:
                    db().execute("""INSERT OR IGNORE INTO study_time(uid,day,ms,answer_ms,analysis_ms,review_ms)
                                    VALUES(?,?,0,0,0,0)""", (uid, d))
                    db().execute("""UPDATE study_time SET ms=ms+?, answer_ms=answer_ms+?,
                                           analysis_ms=analysis_ms+?, review_ms=review_ms+?
                                    WHERE uid=? AND day=?""",
                                 (add, parts["answer"], parts["analysis"], parts["review"], uid, d))
                    # 流水只留两周，表不会无限长（每天几十条，删除代价可忽略）
                    db().execute("DELETE FROM study_credit WHERE day<?",
                                 ((datetime.date.today() - datetime.timedelta(days=14)).isoformat(),))
                db().commit()
                if dup:
                    add = 0
        cur = q_one("""SELECT ms, IFNULL(answer_ms,0) a, IFNULL(analysis_ms,0) an, IFNULL(review_ms,0) r
                       FROM study_time WHERE uid=? AND day=?""", (uid, d)) or {}
        tot = q_one("""SELECT SUM(ms) s, SUM(IFNULL(answer_ms,0)) a, SUM(IFNULL(analysis_ms,0)) an,
                              SUM(IFNULL(review_ms,0)) r FROM study_time WHERE uid=?""", (uid,)) or {}
        return self._send(200, {
            "ok": True, "added": add,
            "today_ms": int(cur.get("ms") or 0),
            "total_ms": int(tot.get("s") or 0),
            "today_parts": {"answer": int(cur.get("a") or 0),
                            "analysis": int(cur.get("an") or 0),
                            "review": int(cur.get("r") or 0)},
            "total_parts": {"answer": int(tot.get("a") or 0),
                            "analysis": int(tot.get("an") or 0),
                            "review": int(tot.get("r") or 0)},
        })

    def api_account_reset(self, p):
        """清空当前账号的做题信息：答题/复习记录、模考历史、进度与统计全部归零。
        收藏、笔记、疑点标记属于用户资产，保留不清。"""
        uid = need_uid(p.get("token"))
        with _LOCK:
            n_srs = db().execute("DELETE FROM srs WHERE user_id=?", (uid,)).rowcount
            n_rev = db().execute("DELETE FROM reviews WHERE user_id=?", (uid,)).rowcount
            n_exam = db().execute("DELETE FROM exam_history WHERE user_id=?", (uid,)).rowcount
            db().execute("DELETE FROM practice_items WHERE uid=?", (uid,))
            db().execute("DELETE FROM practice_groups WHERE uid=?", (uid,))
            db().execute("DELETE FROM grade_undo WHERE user_id=?", (uid,))
            n_time = db().execute("DELETE FROM study_time WHERE uid=?", (uid,)).rowcount
            n_drop = db().execute("DELETE FROM discarded WHERE uid=?", (uid,)).rowcount
            # 进度骨架不清，换设备登录又会被「继续上次刷题」拉回一组已经清掉的题
            db().execute("DELETE FROM practice_snapshots WHERE uid=?", (uid,))
            # 偏好里还存着「已做题目缓存」，不清掉的话换设备登录又会被拉回来
            raw = get_user_setting(uid, "prefs")
            if raw:
                try:
                    pf = json.loads(raw) or {}
                except Exception:
                    pf = {}
                if isinstance(pf, dict) and pf.get("seen"):
                    pf["seen"] = []
                    set_user_setting(uid, "prefs", json.dumps(pf, ensure_ascii=False))
                    set_user_setting(uid, "prefs_at", now())
            db().commit()
        return self._send(200, {"ok": True, "srs": n_srs, "reviews": n_rev, "exams": n_exam,
                                "study_time": n_time, "discarded": n_drop})

    def _group_payload(self, uid, gid, with_note=False):
        """一组练习的逐题状态。uid 是这组属于谁（陪读自己，或陪伴者代看）。

        with_note=True 时把每题在该账号下的笔记一起带回（陪伴者需要看到陪读的想法）。
        """
        gid = (gid or "").strip()
        # 组状态与逐题作答必须来自同一份快照：另一个人正在交卷时，两条独立 SELECT
        # 会拼出「组已结束、逐题还是旧的」。这里圈一个读事务，几十毫秒的代价换自洽。
        with read_tx():
            gp = q_one("SELECT * FROM practice_groups WHERE gid=? AND uid=?", (gid, uid))
            if not gp:
                return None
            items = q_all("""SELECT it.qid, it.pos, it.choice, COALESCE(NULLIF(it.answer,''), s.answer) answer,
                                    IFNULL(it.correct,0) correct, IFNULL(it.timeout,0) timeout,
                                    IFNULL(it.ms,0) ms, it.graded_at, IFNULL(it.answered_at,'') answered_at,
                                    IFNULL(it.dropped,0) dropped,
                                    s.id, s.module, s.category, s.kadian, s.stem
                             FROM practice_items it LEFT JOIN qdb.questions s ON s.qid=it.qid
                             WHERE it.gid=? AND it.uid=? ORDER BY it.pos, it.rowid""", (gid, uid))
            if not items:
                # 兜底：分组功能刚上线时个别行没写 uid，按 gid 再取一次。
                # 安全前提仍是 practice_groups.gid 是主键（组已按 uid 校验过）。
                items = q_all("""SELECT it.qid, it.pos, it.choice, COALESCE(NULLIF(it.answer,''), s.answer) answer,
                                        IFNULL(it.correct,0) correct, IFNULL(it.timeout,0) timeout,
                                        IFNULL(it.ms,0) ms, it.graded_at, IFNULL(it.answered_at,'') answered_at,
                                        IFNULL(it.dropped,0) dropped,
                                        s.id, s.module, s.category, s.kadian, s.stem
                                 FROM practice_items it LEFT JOIN qdb.questions s ON s.qid=it.qid
                                 WHERE it.gid=? ORDER BY it.pos, it.rowid""", (gid,))
        qids = [x["qid"] for x in items if x.get("qid")] if with_note else []
        notes = {}
        if qids:
            ph = ",".join("?" * len(qids))
            notes = {r["qid"]: r["text"] for r in q_all(
                "SELECT qid, text FROM notes WHERE user_id=? AND qid IN (%s)" % ph,
                [uid] + qids)}
        for x in items:
            x["stem"] = plain_text(x["stem"], 140)
            if with_note:
                x["note"] = notes.get(x["qid"]) or ""
        exam_row = q_one("SELECT id,score,total,correct FROM exam_history WHERE user_id=? AND gid=? ORDER BY id DESC LIMIT 1",
                         (uid, gid))
        live = [x for x in items if not int(x.get("dropped") or 0)]
        answer_ready = bool(live) and all(re.fullmatch(r"[A-F]", str(x.get("answer") or "").strip(), re.I)
                                          for x in live)
        pending_regrade = any(str(x.get("choice") or "").strip() and not x.get("graded_at") for x in live)
        has_choices = any(str(x.get("choice") or "").strip() for x in live)
        gp["answer_ready"] = answer_ready
        gp["pending_regrade"] = pending_regrade
        gp["has_choices"] = has_choices
        gp["exam_id"] = exam_row["id"] if exam_row else None
        gp["exam_score"] = exam_row["score"] if exam_row else None
        gp["exam_total"] = exam_row["total"] if exam_row else None
        gp["exam_correct"] = exam_row["correct"] if exam_row else None
        gp["legacy"] = False
        return gp, items

    def _today_payload(self, uid, want_day=None):
        """某一天（默认今天）的练习分组与逐题状态。陪读自己和陪伴者共用同一份口径。"""
        day = (want_day or "").strip()
        try:
            d0 = datetime.date.fromisoformat(day) if day else datetime.date.today()
        except Exception:
            d0 = datetime.date.today()
        span = (datetime.date.today() - d0).days
        if span < 0 or span > 31:          # 只开放最近 31 天，避免随意翻库
            d0 = datetime.date.today()
        day = d0.isoformat()
        # 分组与「历史记录」取同一份快照：另一个人正在交卷的那一瞬，
        # 两条独立查询会拼出「组已是 done、逐题还是旧的」这种半新半旧的分组。
        with read_tx():
            rows = q_all("""SELECT gp.gid, gp.mode, gp.answer_mode, gp.title, gp.scope, gp.size,
                                       gp.started, gp.ended, IFNULL(gp.total_ms,0) total_ms,
                                       IFNULL(gp.state,'open') state,
                                       (SELECT eh.id FROM exam_history eh WHERE eh.user_id=gp.uid AND eh.gid=gp.gid ORDER BY eh.id DESC LIMIT 1) exam_id,
                                       (SELECT eh.score FROM exam_history eh WHERE eh.user_id=gp.uid AND eh.gid=gp.gid ORDER BY eh.id DESC LIMIT 1) exam_score,
                                       SUM(CASE WHEN IFNULL(it.dropped,0)=0 THEN 1 ELSE 0 END) n,
                                       SUM(CASE WHEN IFNULL(it.dropped,0)=0 AND it.graded_at IS NOT NULL
                                                THEN 1 ELSE 0 END) answered,
                                       SUM(CASE WHEN IFNULL(it.dropped,0)=0 AND it.graded_at IS NOT NULL
                                                 AND IFNULL(it.correct,0)=1 THEN 1 ELSE 0 END) right_n,
                                       SUM(CASE WHEN IFNULL(it.dropped,0)=0 AND it.graded_at IS NOT NULL
                                                 AND IFNULL(it.correct,0)=0 THEN 1 ELSE 0 END) wrong_n,
                                       SUM(CASE WHEN IFNULL(it.dropped,0)=0 AND gp.mode='exam'
                                                 AND TRIM(IFNULL(it.choice,''))<>'' AND it.graded_at IS NULL
                                                 THEN 1 ELSE 0 END) pending_n,
                                       SUM(CASE WHEN IFNULL(it.dropped,0)=0 THEN IFNULL(it.timeout,0) ELSE 0 END) timeout_n,
                                       SUM(CASE WHEN IFNULL(it.dropped,0)=0 THEN IFNULL(it.ms,0) ELSE 0 END) spent_ms,
                                       SUM(CASE WHEN IFNULL(it.dropped,0)=1 THEN 1 ELSE 0 END) dropped_n
                                FROM practice_groups gp LEFT JOIN practice_items it ON it.gid=gp.gid
                                  AND (gp.mode<>'exam' OR
                                       date(COALESCE(NULLIF(it.answered_at,''),it.graded_at))=? OR
                                       (it.graded_at IS NULL AND IFNULL(gp.state,'open')<>'done'
                                        AND date(gp.started)=?))
                                WHERE gp.uid=? AND (
                                  (gp.mode<>'exam' AND date(gp.started)=?) OR
                                  (gp.mode='exam' AND (
                                    (IFNULL(gp.state,'open')<>'done' AND date(gp.started)=?) OR
                                    EXISTS (SELECT 1 FROM practice_items ix
                                      WHERE ix.gid=gp.gid AND date(COALESCE(NULLIF(ix.answered_at,''),ix.graded_at))=?))))
                                GROUP BY gp.gid ORDER BY gp.started DESC""", (day, day, uid, day, day, day))
            # 今天之前上线、没有分组记录的旧作答：合成一个「历史记录」组，如实标注未保存选项
            legacy = q_all("""SELECT r.qid, r.grade, r.ts, IFNULL(r.timeout,0) timeout,
                                     s.id, s.module, s.category, s.stem, s.answer
                              FROM reviews r JOIN qdb.questions s ON s.qid=r.qid
                              WHERE r.user_id=? AND date(r.ts)=?
                                AND r.id=(SELECT MAX(r2.id) FROM reviews r2
                                          WHERE r2.user_id=r.user_id AND r2.qid=r.qid AND date(r2.ts)=?)
                                AND r.qid NOT IN (SELECT it.qid FROM practice_items it
                                                  JOIN practice_groups gp ON gp.gid=it.gid
                                                  WHERE gp.uid=? AND date(CASE WHEN gp.mode='exam'
                                                    THEN COALESCE(NULLIF(it.answered_at,''),it.graded_at,gp.started)
                                                    ELSE gp.started END)=?
                                                    AND (gp.mode<>'exam' OR TRIM(IFNULL(it.choice,''))<>'') )
                              ORDER BY r.id""", (uid, day, day, uid, day))
        groups = []
        for r in rows:
            r["n"] = int(r["n"] or 0)
            r["answered"] = int(r["answered"] or 0)
            r["right_n"] = int(r["right_n"] or 0)
            r["wrong_n"] = int(r["wrong_n"] or 0)
            r["pending_n"] = int(r.get("pending_n") or 0)
            live_answers = q_all("""SELECT COALESCE(NULLIF(it.answer,''),q.answer) answer
                                     FROM practice_items it LEFT JOIN qdb.questions q ON q.qid=it.qid
                                    WHERE it.gid=? AND it.uid=? AND IFNULL(it.dropped,0)=0""",
                                 (r["gid"], uid))
            r["answer_ready"] = bool(live_answers) and r["pending_n"] > 0 and r["answered"] > 0 and all(
                re.fullmatch(r"[A-F]", str(it.get("answer") or "").strip(), re.I)
                for it in live_answers)
            r["timeout_n"] = int(r["timeout_n"] or 0)
            r["spent_ms"] = int(r["spent_ms"] or 0)
            r["total_ms"] = int(r["total_ms"] or 0)
            r["dropped_n"] = int(r["dropped_n"] or 0)
            r["legacy"] = False
            groups.append(r)
        if legacy:
            items = []
            for i, r in enumerate(legacy, 1):
                items.append({"qid": r["qid"], "id": r["id"], "pos": i,
                              "module": r["module"], "category": r["category"],
                              "stem": plain_text(r["stem"], 140), "answer": r["answer"],
                              "choice": "", "correct": 1 if int(r["grade"] or 0) >= 3 else 0,
                              "timeout": r["timeout"], "ms": 0, "graded_at": r["ts"]})
            right_n = sum(1 for x in items if x["correct"])
            groups.append({"gid": "legacy-" + day, "mode": "legacy", "answer_mode": "instant",
                           "title": "未分组的作答记录", "scope": "", "size": len(items),
                           "started": legacy[0]["ts"], "ended": legacy[-1]["ts"],
                           "total_ms": 0, "state": "done", "n": len(items),
                           "answered": len(items), "right_n": right_n,
                           "wrong_n": len(items) - right_n, "timeout_n": sum(1 for x in items if x["timeout"]),
                           "spent_ms": 0, "legacy": True, "items": items})
        # 每组有多少题写过笔记：陪伴者据此一眼看出哪一组该点开看想法
        for x in groups:
            if x.get("legacy"):
                continue
            x["note_n"] = int((q_one("""SELECT COUNT(*) n FROM practice_items it
                                          JOIN notes nn ON nn.qid=it.qid AND nn.user_id=?
                                         WHERE it.gid=? AND TRIM(IFNULL(nn.text,''))!=''""",
                                     (uid, x["gid"])) or {}).get("n") or 0)
        # 该天的「学习时长」与总览同一来源（study_time），答题用时是它的子集：
        # 逐题用时算作答，看解析的时间单独记在 analysis，页面上把两者一起说明白
        st_day = q_one("""SELECT IFNULL(ms,0) ms, IFNULL(answer_ms,0) a,
                                 IFNULL(analysis_ms,0) an, IFNULL(review_ms,0) r
                          FROM study_time WHERE uid=? AND day=?""", (uid, day)) or {}
        summary = {
            "groups": len(groups),
            "questions": sum(x["n"] for x in groups),
            "answered": sum(x["answered"] for x in groups),
            "pending": sum(x.get("pending_n", 0) for x in groups),
            "right": sum(x["right_n"] for x in groups),
            "wrong": sum(x["wrong_n"] for x in groups),
            "timeout": sum(x["timeout_n"] for x in groups),
            "ms": sum(x["spent_ms"] for x in groups),
            "study_ms": int(st_day.get("ms") or 0),
            "study_answer_ms": int(st_day.get("a") or 0),
            "study_review_ms": int(st_day.get("r") or 0),
            "study_analysis_ms": int(st_day.get("an") or 0),
        }
        return {"ok": True, "date": day, "summary": summary, "groups": groups}

    # ---------- 陪伴者（只读督导） ----------
    def _student_brief(self, uid, full=False):
        """陪伴者的列表/详情共用的陪读摘要（纯读，不改任何记录）。

        口径与陪读自己的总览面板（/api/stats）保持一致：
        今日待复习 / 未学新题 / 今日已练习 / 已纳入复习 / 错题本 / 收藏 / 今日学习时长 / 总学习时长。
        full=True 时额外给「各模块进度」与「掌握度分布」（各模块要扫题库，只在详情页算）。
        """
        t = today()
        LIVE = srs_live("srs")
        learned = q_one(f"SELECT COUNT(*) n FROM srs WHERE user_id=? AND {LIVE}", (uid,))["n"]
        due = q_one(f"SELECT COUNT(*) n FROM srs WHERE user_id=? AND {LIVE} AND due<=?", (uid, t))["n"]
        wrong = q_one(f"SELECT COUNT(*) n FROM srs WHERE user_id=? AND wrong>0 AND {LIVE}", (uid,))["n"]
        today_n = done_by_day(uid, t).get(t, 0)      # 与这位陪读自己的总览同一口径
        # 累计作答 / 正确率同样走「作答流水」：只数 reviews 会漏掉先答后对里没自评的题，
        # 于是出现「今日已练习 74、累计作答却比昨天还少」的错位。
        n, ok = answer_totals(uid)
        st_today = q_one("""SELECT ms, IFNULL(answer_ms,0) answer_ms, IFNULL(analysis_ms,0) analysis_ms,
                                   IFNULL(review_ms,0) review_ms
                            FROM study_time WHERE uid=? AND day=?""", (uid, t))
        st_all = q_one("SELECT SUM(ms) s FROM study_time WHERE uid=?", (uid,))
        last = q_one("SELECT MAX(ts) ts FROM (%s)" % answer_flow_sql(), (uid, uid, uid))
        fav = q_one("SELECT COUNT(*) n FROM favorites WHERE user_id=?", (uid,))["n"]
        total_q = q_total()
        live = live_get(uid)
        out = {
            "learned": learned, "due_review": due, "wrong": wrong, "studied_today": today_n,
            "new": max(0, total_q - learned), "fav": fav, "total": total_q,
            "answered": n, "accuracy": round(ok * 100.0 / n, 1) if n else 0,
            "today_ms": int((st_today or {}).get("ms") or 0),
            "total_ms": int((st_all or {}).get("s") or 0),
            "today_parts": {"answer": int((st_today or {}).get("answer_ms") or 0),
                            "analysis": int((st_today or {}).get("analysis_ms") or 0),
                            "review": int((st_today or {}).get("review_ms") or 0)},
            "last_ts": (last or {}).get("ts") or "",
            "online": bool(live and live.get("online")),
            "live": live or {"online": False, "status": "idle"},
        }
        if full:
            out["by_module"] = q_all(f"""SELECT q.module m, COUNT(*) total,
                                        SUM(CASE WHEN s.qid IS NOT NULL AND {srs_live('s')} THEN 1 ELSE 0 END) learned
                                        FROM qdb.questions q LEFT JOIN srs s ON s.qid=q.qid AND s.user_id=?
                                        GROUP BY q.module""", (uid,))
            out["due_by_module"] = q_all(f"""SELECT q.module m, COUNT(*) n FROM srs s JOIN qdb.questions q ON q.qid=s.qid
                                            WHERE s.user_id=? AND {srs_live('s')} AND s.due<=? GROUP BY q.module""",
                                         (uid, t))
            buckets = {"学习中": 0, "初记": 0, "短期": 0, "长期": 0, "稳固": 0}
            for r in q_all(f"SELECT interval FROM srs WHERE user_id=? AND {LIVE}", (uid,)):
                buckets[sm2.mastery_bucket(r["interval"])] += 1
            out["mastery"] = buckets
        return out

    def _username_err(self, username):
        if len(username) < 2 or len(username) > 20:
            return "用户名需 2-20 个字符"
        if not re.fullmatch(r"[\w一-龥\-]+", username):
            return "用户名仅支持中文、字母、数字、下划线、连字符"
        return ""

    def api_live_ping(self, p):
        """陪读端答题心跳：陪伴者端据此实时看到"正在答哪一题"。只写内存，不落库。"""
        uid = need_uid(p.get("token"))
        if user_role(uid) == "teacher":
            return self._send(403, {"error": "陪伴者账号为只读模式"})
        d = {"status": "idle"}
        for k in ("status", "mode", "idx", "total", "answered", "right", "wrong",
                  "q_ms", "all_ms", "paused", "choice", "submitted", "started_at", "id"):
            if k in p and not isinstance(p.get(k), (dict, list)):
                d[k] = p.get(k)
        # 选项也带过来：陪伴者光看题干无法判断孩子在做什么，必须能看到四个选项
        # （图形推理的选项本身就是图片，所以带原文 HTML，纯文本只作兜底）
        opts = p.get("options")
        if isinstance(opts, list) and opts:
            d["options"] = []
            for o in opts[:6]:
                if not isinstance(o, dict):
                    continue
                raw = str(o.get("label") or "")
                d["options"].append({"key": str(o.get("key") or "")[:2],
                                     "label": brief_text(raw, 200),
                                     "html": raw[:600]})
        qid = str(p.get("qid") or "").strip()
        if qid:
            q = q_one("SELECT module, category, stem, material FROM qdb.questions WHERE qid=?", (qid,))
            if q:
                d["qid"] = qid
                d["module"] = q["module"]
                d["category"] = q["category"]
                # 纯文本摘要（兜底 / 截断判断）
                d["stem"] = brief_text(q["stem"], 3000)
                mat = brief_text(q["material"] or "", 5000)
                if mat:
                    d["material"] = mat
                # 原文 HTML：资料分析的图表/公式都是 <img>，纯文本会全变成「［图］」，
                # 陪伴者根本看不懂孩子在读什么，所以看板直接按练习页的方式渲染原文
                sh, mh = q["stem"] or "", q["material"] or ""
                d["stem_html"] = sh[:12000]
                if mh:
                    d["material_html"] = mh[:20000]
                d["cut"] = len(sh) > 12000 or len(mh) > 20000
        live_put(uid, d)
        return self._send(200, {"ok": True})

    def api_teacher_register(self, p):
        """添加陪伴者：用对方的「用户名 + 链接码」即可，不需要对方密码。

        链接码由对方在自己的「设置 → 陪伴者」里设定（2-8 位），相当于一次性授权凭证：
        知道用户名 + 链接码，就能把对方加进我的陪伴圈（双向：双方都能看对方、互相推题）。
        """
        uid = need_uid(p.get("token"))
        username = (p.get("username") or "").strip()
        code = (p.get("code") or "").strip()
        if not username:
            return self._send(400, {"error": "请填写对方的用户名"})
        if not re.fullmatch(r"[0-9A-Za-z]{2,8}", code):
            return self._send(400, {"error": "链接码为 2-8 位字母或数字"})
        r = q_one("SELECT id,name,username,IFNULL(link_code,'') code FROM users WHERE username=?", (username,))
        if not r:
            return self._send(404, {"error": "没有这个用户名的账号"})
        if r["id"] == uid:
            return self._send(400, {"error": "不能添加自己为陪伴者"})
        if not r["code"]:
            return self._send(400, {"error": "对方还没有设置链接码，请他先在「设置 → 陪伴者」里设置"})
        if r["code"] != code:
            return self._send(401, {"error": "链接码不正确"})
        with _LOCK:
            db().execute("INSERT OR IGNORE INTO teacher_links(teacher_uid,student_uid,created) VALUES(?,?,?)",
                         (r["id"], uid, now()))
            db().commit()
        return self._send(200, {"ok": True, "created": False,
                                "peer": {"id": r["id"], "name": r["name"] or r["username"],
                                         "username": r["username"]}})

    def api_teacher_link(self, p):
        """兼容旧接口：陪伴者加陪读。现在统一走链接码，不再需要密码。"""
        return self.api_teacher_register(p)

    def api_teacher_unlink(self, p):
        """解除陪伴关系（双向一起解除）。"""
        uid = need_uid(p.get("token"))
        peer = (p.get("uid") or "").strip()
        with _LOCK:
            db().execute("""DELETE FROM teacher_links
                            WHERE (teacher_uid=? AND student_uid=?) OR (teacher_uid=? AND student_uid=?)""",
                         (uid, peer, peer, uid))
            db().commit()
        return self._send(200, {"ok": True})

    def api_teacher_detach(self, p):
        """兼容旧接口：解除陪伴关系。"""
        tid = (p.get("teacher_uid") or "").strip()
        p2 = dict(p); p2["uid"] = tid
        return self.api_teacher_unlink(p2)

    def api_teacher_encourage(self, p):
        tid = need_uid(p.get("token"))
        text = (p.get("text") or "").strip()[:300]
        image = p.get("image") or ""
        target = (p.get("student_uid") or "*").strip() or "*"
        if target != "*" and not link_ok(tid, target):
            return self._send(403, {"error": "没有该陪伴对象的权限"})
        if not text and not image:
            return self._send(400, {"error": "写点文字或选一张照片吧"})
        if image and not image.startswith("data:image/"):
            return self._send(400, {"error": "图片格式不支持"})
        if len(image) > 2_400_000:
            return self._send(400, {"error": "图片过大，请换一张（建议 2MB 以内）"})
        with _LOCK:
            cur = db().execute("""INSERT INTO encouragements
                                  (teacher_uid, student_uid, text, image, ts, parent_id, author_uid, role, read_ts)
                                  VALUES(?,?,?,?,?,0,?,'teacher','')""",
                               (tid, target, text, image, now(), tid))
            db().commit()
            eid = cur.lastrowid
        return self._send(200, {"ok": True, "id": eid})

    def api_teacher_encourage_delete(self, p):
        tid = need_uid(p.get("token"))
        eid = _int(p.get("id"), 0)
        with _LOCK:
            # 删的是整条线程：根留言和它下面的往来一起消失
            db().execute("DELETE FROM encouragements WHERE teacher_uid=? AND (id=? OR parent_id=?)",
                         (tid, eid, eid))
            db().commit()
        return self._send(200, {"ok": True})

    def api_linkcode(self, p):
        """设置 / 修改自己的链接码（2-8 位字母数字）。别人凭「用户名 + 链接码」加我为陪伴者。"""
        uid = need_uid(p.get("token"))
        code = (p.get("code") or "").strip()
        if not code:
            # 空值 = 清除链接码，别人就无法再用链接码加我
            with _LOCK:
                db().execute("UPDATE users SET link_code='' WHERE id=?", (uid,))
                db().commit()
            return self._send(200, {"ok": True, "code": ""})
        if not re.fullmatch(r"[0-9A-Za-z]{2,8}", code):
            return self._send(400, {"error": "链接码为 2-8 位字母或数字"})
        with _LOCK:
            db().execute("UPDATE users SET link_code=? WHERE id=?", (code, uid))
            db().commit()
        return self._send(200, {"ok": True, "code": code})

    def api_push(self, p):
        """推题：把任意题目推给陪伴关系中的某个人（双向）。接收方在「陪伴者」模块查看。"""
        uid = need_uid(p.get("token"))
        to = (p.get("to_uid") or "").strip()
        note = (p.get("note") or "").strip()[:200]
        qidn = _int(p.get("id"), 0)
        qid_s = (p.get("qid") or "").strip()
        row = (q_one("SELECT qid FROM qdb.questions WHERE id=?", (qidn,)) if qidn
               else q_one("SELECT qid FROM qdb.questions WHERE qid=?", (qid_s,)))
        if not row:
            return self._send(404, {"error": "题目不存在"})
        if not to:
            return self._send(400, {"error": "请选择要推送给谁"})
        if to == uid:
            return self._send(400, {"error": "不能推给自己"})
        if not link_ok(uid, to):
            return self._send(403, {"error": "你们还不是陪伴关系，先在「陪伴者」模块互相添加"})
        with _LOCK:
            cur = db().execute("""INSERT INTO pushed_questions(from_uid,to_uid,qid,note,ts,read_ts)
                                  VALUES(?,?,?,?,?,'')""", (uid, to, row["qid"], note, now()))
            db().commit()
            pid = cur.lastrowid
        return self._send(200, {"ok": True, "id": pid})

    def api_push_list(self, p):
        """推题收发件箱。box=in（收到的）/ out（我推出去的）。"""
        uid = need_uid(p.get("token"))
        box = (p.get("box") or "in").strip()
        if box == "out":
            rows = q_all("""SELECT x.id, x.qid, x.note, x.ts, x.read_ts, x.from_uid, x.to_uid,
                                   IFNULL(u.name,u.username) peer_name, u.username peer_username,
                                   q.id qn, q.module, q.category, q.stem
                            FROM pushed_questions x
                            LEFT JOIN users u ON u.id=x.to_uid
                            LEFT JOIN qdb.questions q ON q.qid=x.qid
                            WHERE x.from_uid=? ORDER BY x.id DESC LIMIT 60""", (uid,))
        else:
            rows = q_all("""SELECT x.id, x.qid, x.note, x.ts, x.read_ts, x.from_uid, x.to_uid,
                                   IFNULL(u.name,u.username) peer_name, u.username peer_username,
                                   q.id qn, q.module, q.category, q.stem
                            FROM pushed_questions x
                            LEFT JOIN users u ON u.id=x.from_uid
                            LEFT JOIN qdb.questions q ON q.qid=x.qid
                            WHERE x.to_uid=? ORDER BY x.id DESC LIMIT 60""", (uid,))
        for r in rows:
            r["stem"] = plain_text(r["stem"], 120)
        unread = q_one("SELECT COUNT(*) n FROM pushed_questions WHERE to_uid=? AND IFNULL(read_ts,'')=''",
                       (uid,))["n"]
        return self._send(200, {"ok": True, "items": rows, "unread": unread})

    def api_push_read(self, p):
        """把收到的推题标为已读（传 id 标一条，不传标全部）。"""
        uid = need_uid(p.get("token"))
        pid = _int(p.get("id"), 0)
        with _LOCK:
            if pid:
                db().execute("UPDATE pushed_questions SET read_ts=? WHERE id=? AND to_uid=?",
                             (now(), pid, uid))
            else:
                db().execute("UPDATE pushed_questions SET read_ts=? WHERE to_uid=? AND IFNULL(read_ts,'')=''",
                             (now(), uid))
            db().commit()
        return self._send(200, {"ok": True})

    def api_encourage_reply(self, p):
        """寄语回复：双方共用，按登录身份决定这条消息算谁说的。

        陪伴者回给某位陪读时必须指定 sid（从哪条会话里点的），
        且这位陪读要么是这条寄语的指定对象，要么已经在这条寄语下回过话。
        """
        uid = need_uid(p.get("token"))
        rid = _int(p.get("id"), 0)
        text = (p.get("text") or "").strip()[:1000]
        image = p.get("image") or ""
        if not text and not image:
            return self._send(400, {"error": "写点内容或选一张照片再发吧"})
        if image and not image.startswith("data:image/"):
            return self._send(400, {"error": "图片格式不支持"})
        if len(image) > 2_400_000:
            return self._send(400, {"error": "图片过大，请换一张（建议 2MB 以内）"})
        root = q_one("""SELECT id, teacher_uid, student_uid, text FROM encouragements
                        WHERE id=? AND IFNULL(parent_id,0)=0""", (rid,))
        if not root:
            return self._send(404, {"error": "这条寄语不存在"})
        is_t = user_role(uid) == "teacher"
        if is_t:
            if root["teacher_uid"] != uid:
                return self._send(403, {"error": "只能回复自己发布的寄语"})
            sid = (p.get("sid") or "").strip() or (root["student_uid"] if root["student_uid"] != "*" else "")
            if not sid or not link_ok(uid, sid):
                return self._send(403, {"error": "没有该陪读的权限"})
            if root["student_uid"] != sid:
                joined = q_one("""SELECT 1 n FROM encouragements
                                  WHERE parent_id=? AND student_uid=? LIMIT 1""", (rid, sid))
                if not joined:
                    return self._send(403, {"error": "这位陪读还没在这条寄语下留过言"})
        else:
            sid = uid
            if root["student_uid"] not in ("*", uid) or not link_ok(root["teacher_uid"], uid):
                return self._send(403, {"error": "没有这条寄语的回复权限"})
        with _LOCK:
            cur = db().execute("""INSERT INTO encouragements
                                  (teacher_uid, student_uid, text, image, ts, parent_id, author_uid, role, read_ts)
                                  VALUES(?,?,?,?,?,?,?,?,'')""",
                               (root["teacher_uid"], sid, text, image, now(), rid, uid,
                                "teacher" if is_t else "student"))
            db().commit()
            nid = cur.lastrowid
        return self._send(200, {"ok": True, "id": nid})

    def api_users_delete(self, p):
        """删除当前登录账号及其全部学习数据（需再次输入密码确认）。"""
        uid = need_uid(p.get("token"))
        if is_admin(uid) and q_one("SELECT COUNT(*) n FROM users WHERE IFNULL(role,'student')='admin'")["n"] <= 1:
            return self._send(400, {"error": "当前账号是唯一管理员，不能删除（否则没人能管理系统）"})
        r = q_one("SELECT * FROM users WHERE id=?", (uid,))
        if not pw_verify(p.get("password") or "", r["pw_hash"] or ""):
            return self._send(400, {"error": "密码不正确，删除已取消"})
        with _LOCK:
            _drop_account_backups(uid)
            for t in ("srs", "reviews", "notes", "favorites", "doubt_status", "exam_history"):
                db().execute(f"DELETE FROM {t} WHERE user_id=?", (uid,))
            db().execute("DELETE FROM practice_items WHERE uid=?", (uid,))
            db().execute("DELETE FROM practice_groups WHERE uid=?", (uid,))
            db().execute("DELETE FROM study_time WHERE uid=?", (uid,))
            db().execute("DELETE FROM grade_undo WHERE user_id=?", (uid,))
            db().execute("DELETE FROM discarded WHERE uid=?", (uid,))
            db().execute("DELETE FROM user_settings WHERE uid=?", (uid,))
            db().execute("DELETE FROM sessions WHERE uid=?", (uid,))
            # 陪伴者关联、陪伴者发布的鼓励、推题记录：账号没了，关联也不该留着
            db().execute("DELETE FROM teacher_links WHERE teacher_uid=? OR student_uid=?", (uid, uid))
            db().execute("DELETE FROM pushed_questions WHERE from_uid=? OR to_uid=?", (uid, uid))
            db().execute("DELETE FROM encouragements WHERE teacher_uid=? OR student_uid=?", (uid, uid))
            db().execute("DELETE FROM users WHERE id=?", (uid,))
            db().commit()
        return self._send(200, {"ok": True})


def main():
    if not os.path.exists(DB_PATH):
        print("[ERR] 数据库不存在，请先运行: python tools/db/parse.py")
        sys.exit(1)
    sync_frontend_version()   # 以 index.html 的 kg-app-ver 为准对齐其余版本号（发版只改一处）
    ensure_split()
    borrow()   # 启动期整段复用一个连接：建表迁移 → 题库校验
    try:
        ensure_tables()
        _migrate_backup_layout()  # 历史备份收归服务端统一目录，并清掉已废弃的路径设置
        ensure_single_admin()      # 只校验/收敛已有管理员，绝不自动新建账号
        ensure_release_announcement()
        try:
            ensure_ai_analysis()   # 题库结构化解析：缺列补齐，整库为空时从随包快照恢复
        except Exception as e:
            print(f"[WARN] AI 解析自愈失败（不影响启动）: {e}")
        try:
            ensure_qbank_fixes()   # 题库复核补丁：解析笔误/归类错标/材料错配的幂等回写
        except Exception as e:
            print(f"[WARN] 题库复核补丁自愈失败（不影响启动）: {e}")
        try:
            ensure_study_time_recalc()   # 只跑一次：按「逐题作答 + 看解析」重建历史学习时长
        except Exception as e:
            print(f"[WARN] 学习时长重算失败（不影响启动）: {e}")
        try:
            ensure_purge_untouched()     # 只跑一次：把「没作答却进了复习」的题退回未作答
        except Exception as e:
            print(f"[WARN] 复习池清理失败（不影响启动）: {e}")
        try:
            purge_orphan_srs()           # 题库里已不存在的孤儿进度：从复习计划/待复习里清出去
        except Exception as e:
            print(f"[WARN] 孤儿进度清理失败（不影响启动）: {e}")
        q_one("SELECT COUNT(*) n FROM qdb.questions")   # 兜底：ATTACH 缺文件会静默建空库
        _warm()      # 预热题库 → OS 页缓存（新账号播种、出题查询首次都更快）
        load_qbanks()   # 导入题库元数据（没有 qbanks.json 就当作没有导入题库）
    except Exception as e:
        print(f"[ERR] 题库 kaogong.db 不可读: {e}")
        sys.exit(1)
    finally:
        unborrow()
    print(f"[INFO] vault  = {VAULT_ROOT}")
    print(f"[INFO] images = {IMG_ROOT}  exists={os.path.isdir(IMG_ROOT)}")
    print(f"[INFO] userdb = {USERS_DB_PATH}")
    threading.Thread(target=_backup_loop, daemon=True).start()   # 每日 0 点自动快照用户库
    print(f"[INFO] 打开浏览器访问:  http://127.0.0.1:{PORT}")
    global _SERVER
    srv = _Server(("0.0.0.0", PORT), Handler)
    _SERVER = srv
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[INFO] 已停止")
    finally:
        try:
            srv.server_close()
        except Exception:
            pass
    if _RESTART_REQUESTED and os.environ.get("KAOGONG_UPDATE_NO_RESTART") != "1":
        print("[INFO] 应用更新完成，正在重启服务…")
        _reexec_server()


class _Server(ThreadingHTTPServer):
    """listen backlog 默认只有 5：几个标签页 + 陪伴者每 3 秒轮询同时到达时，
    多出来的连接会在内核队列里排队，实测 12 并发出现过一次 500ms 长尾。
    调到 64 后同一压测的 p95 稳定在 100ms 内，正常使用不会再有『偶尔卡一下』。"""
    daemon_threads = True
    request_queue_size = 64
    allow_reuse_address = True


if __name__ == "__main__":
    main()
