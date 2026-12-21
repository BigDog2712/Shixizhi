# 时习之 · Shixizhi

> 学而时习之，不亦说乎？
>
> 时习之是一款支持多端继续学习的复习工具。当前版本以公务员行测习题为主要内容，帮助学习者练习、复习并回顾进度；未来可接入英语单词、一级建造师等不同题库与学习材料。

**在线体验**：<https://kaogong-naoku-87074.app.workbuddy.host/?sharecode=DAYKONVYCN>

打开上面带 `?sharecode=...` 的完整链接，注册账号或以游客身份即可体验。演示站跑在受资源限制的沙箱上，适合快速试用；长期使用、多人使用请按下方「部署与运行」自己部署一份。

## 产品进度

项目已进入成熟开发阶段。**V1.0.0 的产品目标是稳定完成行测练习与复习闭环**；后续按版本逐步扩展题库类型与媒体内容。版本号以应用实际发布记录为准。

### 当前已有

- **练习与复习**：行测新题练习、到期复习、错题重练、收藏练习、记忆程度评分与复习安排。
- **学习总览**：学习记录、进度统计、学习时长、薄弱项与题目回顾。
- **跨设备续学**：登录账号后可在不同设备继续未完成的练习。
- **陪伴者**：用户可互相建立陪伴关系，在授权范围内查看学习状态、互相推题和发送寄语。
- **模拟考试与题目工具**：支持行测模拟考试、整卷浏览、笔记、标注与个人数据备份。

陪伴者权限应由用户主动建立，并可撤销；当前已有的是个人间的陪伴关系，**学习小组尚未实现**。

## 版本规划

- **V1.0.0 · 行测学习**：把行测练习、复习、总览和多端续学作为当前核心，打磨稳定的学习闭环。
- **后续 · 陪伴与小组**：完善陪伴授权、可见范围和撤销机制；规划学习小组，让成员在明确授权下共享学习进度、互相督促。
- **V2.0 · 多题库与多媒体**：支持更换或管理不同习题集，逐步覆盖英语单词、一级建造师等学习场景；探索音频、视频、PDF 等材料与习题的关联使用。
- **私密部署**：考虑增加密码锁等访问保护，并探索由维护者提供、经授权后部署的服务方案。付费部署、授权范围与服务方式仍需另行明确。

以上为产品方向，不代表相关功能已经实现或承诺的交付日期。

## 部署与运行

### 准备工作

- **Python 3**：只使用标准库，不需要 `pip install` 任何依赖（已在 Python 3.13 验证，建议使用较新版本）。
- **Git**（可选）：也可直接下载 [Releases](https://github.com/BigDog2712/Shixizhi/releases) 里的源码压缩包，解压后得到 `Shixizhi-1.0.0/` 目录。
- **磁盘空间**：约 350 MB（源码解压约 250 MB，合并分卷后约 310 MB）。
- **无需数据库服务**：题库与用户数据都是本地 SQLite 文件。

### 方式一：本地运行（单机自用）

```bash
git clone https://github.com/BigDog2712/Shixizhi.git
cd Shixizhi
python3 tools/db/assemble_db.py   # 合并题库分卷，生成 kaogong.db（约 10 秒）
python3 server.py        # 启动服务
```

浏览器打开 <http://127.0.0.1:8300>。

- **Windows**：双击 `合并题库.bat` 合并题库，再双击 `启动考公系统.bat`（自动打开浏览器，关闭黑色窗口即停止服务）。命令行用户也可执行 `python tools/db/assemble_db.py`。
- **Linux / macOS**：`bash start.sh`。
- 直接运行 `python3 server.py` 时，用户库默认是 `data/users.db`；`start.sh` 和 bat 脚本把用户库指到 `dev-data/users.db`，用于本地开发、与线上数据隔离。两个位置都不会被提交到 Git；离线完整性检查可显式设置 `KAOGONG_USER_DB` 指向对应库。
- 首次启动自动创建用户库。**全新空库中第一个注册的账号自动成为管理员**，之后注册的都是普通账号；也可以点登录页的「以游客身份开始」直接试用。
- 换端口：`PORT=9000 python3 server.py`（Windows PowerShell：`$env:PORT=9000; python server.py`）。

### 方式二：部署为 WorkBuddy 在线应用（无需自有服务器）

部署思路参考上游项目 [jangviktor-web/GongkaoNaoku 的 WorkBuddy 部署说明](https://github.com/jangviktor-web/GongkaoNaoku)，以下命令按本项目的目录与入口整理：

1. **准备**：打开 [WorkBuddy](https://www.workbuddy.ai)，新建一个会话（项目工作区）。工作区自带 Python 3 和 git，无需额外装环境。
2. **取代码**：让助手执行 `git clone https://github.com/BigDog2712/Shixizhi.git <工作区>/kaogong-webapp`；或者把 Releases 中的 `Shixizhi-v1.0.0-source.zip` 上传到工作区并解压。
3. **合并题库**：让助手执行 `python tools/db/assemble_db.py`，生成 `kaogong.db`。
4. **本地预览**：让助手执行 `python server.py` 并在内置浏览器打开，确认能登录、能答题。首次请求可能等十几秒，是启动预热，属正常。
5. **发布**：让助手把该目录发布为在线应用，参数为：语言 `Python`、启动命令 `python server.py`、端口 `3000`。平台会注入 `PORT` 环境变量，`server.py` 优先读取它并监听 `0.0.0.0`。发布前确认目录内不含 `data/users.db`、`dev-data/`、快照等用户数据。
6. **分享**：发布后会得到一个形如 `https://xxxx.app.workbuddy.host/?sharecode=XXXX` 的公开链接。**分享时必须带 `?sharecode=...`**，只发域名根路径会被网关拦截。
7. **更新**：代码或题库更新后，在工作区 `git pull` 再重新发布一次，链接不变。发布后核对线上 `static/index.html` 的 `kg-app-ver` 是否已是新版本号；若页面仍显示旧版，强制刷新或点「强制加载最新版本」。

> 托管沙箱资源有限，演示站仅适合体验。正式学习、多人同时使用，建议用下面的自有服务器方案，或部署自己的 WorkBuddy 应用。

### 方式三：自有服务器 / 云主机自托管

```bash
# 1) 取代码并合并题库
git clone https://github.com/BigDog2712/Shixizhi.git /opt/shixizhi
cd /opt/shixizhi
python3 tools/db/assemble_db.py

# 2) 把用户库放到独立的持久化目录（绝对路径），避免随代码目录一起被替换
mkdir -p /var/lib/shixizhi
PORT=8300 KAOGONG_USER_DB=/var/lib/shixizhi/users.db python3 server.py
```

- 服务默认监听 `0.0.0.0:8300`，可通过 `PORT`（或 `KAOGONG_PORT`）改端口。
- 守护进程可用 systemd、supervisor 或 tmux。systemd 示例：

```ini
# /etc/systemd/system/shixizhi.service
[Unit]
Description=Shixizhi
After=network.target

[Service]
WorkingDirectory=/opt/shixizhi
Environment=PORT=8300
Environment=KAOGONG_USER_DB=/var/lib/shixizhi/users.db
ExecStart=/usr/bin/python3 /opt/shixizhi/server.py
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now shixizhi
```

- 本项目不内置 HTTPS，公网访问请用反向代理（如 Caddy 自动证书）：

```caddyfile
study.example.com {
    reverse_proxy 127.0.0.1:8300
}
```

- 防火墙只需放行 443（反代）或受限来源的 8300；公网部署建议同时配置访问控制与定期异机备份。
- 上游 README 还记录了 Cloudflare Workers + D1 的进阶部署路线；本仓库当前**未附带** `cloudflare/` 适配代码，如需该路线请以本仓库代码自行适配或参考上游说明。

### 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `PORT` | 空 | 监听端口；优先于 `KAOGONG_PORT`，都未设时用 `8300` |
| `KAOGONG_PORT` | `8300` | 备用端口变量（`PORT` 未设置时生效） |
| `KAOGONG_USER_DB` | `<项目>/data/users.db` | 用户库文件路径（建议绝对路径） |
| `KAOGONG_PROMOTE_USER` | 空 | 指定一个已存在的用户名为唯一管理员（原管理员降为普通账号），用于找回管理权限 |
| `OPS_TOKEN` | 空 | 设置后才开启只读运营面板 `/ops`；不设置则面板关闭 |
| `OPS_HIDE_ANON` | `1` | 运营面板是否不计入游客（设为 `0` 才计入） |
| `KAOGONG_VAULT` | 空 | 仅用 `tools/db/parse.py` / `tools/images/img2webp.py` 从原始题库 Vault 重建时使用，日常部署不需要 |

### 数据、备份与升级

- `kaogong.db`：题库数据库（只读使用）；`data/users.db`（或 `KAOGONG_USER_DB` 指定的文件）：用户库，保存账号、做题记录、复习计划、笔记、收藏等。
- 题库与用户库分开存放：更新代码或替换题库只动 `kaogong.db`，**不要删除、覆盖或重置用户库**。
- 备份：管理员登录 →「设置」→「管理员：全库快照」→「立即创建快照」→ 下载到服务器以外，并用 `PRAGMA integrity_check` 校验结果为 `ok`。服务端快照目录只在本机，不是异机备份。
- **禁止**把 `users.db`、`data/`、`dev-data/`、任何数据库副本或快照加入 Git 或部署包；`.gitignore` 也不会阻止打包工具上传整个目录，发布前请自行检查。
- 更多维护细节见 [维护手册](docs/维护手册.md)。

### 常见问题

- **打开提示「链接不完整」或 403**：WorkBuddy 在线应用必须使用带 `?sharecode=...` 的完整链接；首次打开后浏览器会记住访问凭证。
- **首次访问很慢**：启动后在预热缓存，属正常；之后为毫秒级。
- **改了代码却还是旧界面**：确认 `static/index.html` 的 `kg-app-ver` 与 `static/app.js` 的 `APP_VER` 已一起更新；再硬刷新（Ctrl+Shift+R）。
- **8300 端口被占用**：用 `PORT=9000 python3 server.py` 换端口。
- **找不到管理员账号**：全新空库第一个注册的账号就是管理员；已有账号时可用 `KAOGONG_PROMOTE_USER=<用户名>` 启动一次来指定唯一管理员。
- **题库从哪来**：`qbank-data/` 中的题库分卷 `kaogong.db.part-*` 与配图 `90-图片/` 随仓库提供，运行 `tools/db/assemble_db.py` 即可合并；配图与题库内容的使用范围见 [NOTICE](NOTICE)。

## 题库与内容说明

当前以行测习题为主。题库已进行持续整理与修订，具体数量和内容以实际构建的题库为准；旧统计文档可能使用不同口径，不作为当前权威数字。题干、选项、材料、答案、解析和配图等内容与源代码适用不同权利范围，使用或再分发前应自行确认授权，详见 [NOTICE](NOTICE)。

## 许可与致谢

源代码和文档依仓库中的 [Apache License 2.0](LICENSE) 授权；修改过的文件保留许可要求的修改声明。题库和配图不因源代码许可而自动获得再分发授权。详细范围见 [NOTICE](NOTICE)。

感谢 [jangviktor-web/GongkaoNaoku](https://github.com/jangviktor-web/GongkaoNaoku) 提供早期参考项目。本项目在产品定位、代码架构、功能实现及题库整理方面持续独立演进；此处为来源致谢，不表示当前实现与上游相同或由上游背书。

##  MeMe
该项目基于 [jangviktor-web/GongkaoNaoku](https://github.com/jangviktor-web/GongkaoNaoku) 开发，非常非常感谢大佬的项目！后续对库进行了重构：
1. 将个人数据和题库数据分离，便于生成快照保障数据不会因更新或网站异常而损失；
2. 重构了数据总览功能，便于查看自己每日的做题正确率、历史正确率，可以自定义规定复习间隔、复习目标，学习目标；
3. 上线了管理员账号及对应功能，具备了题库更新接口、账户手动清理、数据临时备份等更高权限的功能；
4. UI全新架构，使用了6.3astra及opus5.5对UI进行重新设计，制作了总览卡片，简化了功能界面;交互更便捷，点击已学习即可学习、点击已复习即可复习，或点击某模块正确率即可唤起模块学习;
5. 优化了总览卡片，支持自定义图片，调整了文字结构适应卡片;
6. 完整试题读取与学习功能上线，支持对完整试题锁定，锁定试题不会再出现在日常学习，提高模考真实性;
7. 使用deepseekv4.1flash对题库解析及试题进行重构，补充了6000余道习题的ai解析，核实了部分习题材料错配问题;
8. 优化了复习结构，基于SEM-2复习策略进行了重构：1.错题优先；2.延期比优先；3.选项正确错误具有奖惩机制影响复习间隔；该优化旨在无法完成全部复习时对复习顺序进行排序，优先完成近期错题、反复错题；对无需复习习题手动拉长，如往期具有时效性的zz题，可直接选择间隔，对于言语可先做获取奖惩再选择间隔；
9. 导入了花生十三的言语与资料分析试题，重构了资料分析答题模式及试题，删除了零散的资料分析试题；
10. 使用了6.3astra对全库文件进行重构，使其存储更有逻辑，条理更加清晰

由于基于jangviktor大佬的项目进行了100多次更新与修补，原来的忒修斯之船无法满足我对该项目预期了，仅此对其进行了重新命名为“时习之”，源于“学而时习之，不亦说乎”，我希望打造成一个可自定义题库，实现班级式共同学习的学习管理平台，或许在ai前时代，该平台还能为我们这群需要学习的人做触点贡献

以下是未来开发计划
1. 近期完成更新接口功能，管理员可通过更新接口更新平台，不再需要到workbuddy重新部署（待研究）
2. v1.1.0:更丰富的陪伴圈功能(预计N月后）
3. v1.2.0:多媒体数据支持，允许视频、音频等形式习题（预计N+1月后）
4. v1.3.0:定制化题库升级（预计N+N月后）

目前的平台已足够实现行测做题功能，后续会持续导入更多模拟试题，可能等到省考结束，才会考虑对平台进行深化，祝各位皆能榜上有名！！
