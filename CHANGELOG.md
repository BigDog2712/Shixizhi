# 时习之 · Shixizhi 更新日志

本项目面向多端学习与复习；当前以行测练习为主要内容，未来规划见 [版本规划](docs/未来开发规划.md)。历史版本沿用当时的版本号与产品称呼。

本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/)：`主版本.次版本.修订号`。
本文件记录每个版本的**用户可感知变化**、**问题根因**与**升级注意事项**。

## re1.3.10 — 2026-12-30

### 新增 / 优化 / 修复（构建号 shixizhi-1.0.0-preview.20261230g）：学习提前交卷未作答题退回题库、只统计做完的题

```text
新增：学习或练习中提前交卷时，未作答的题目会自动退回题库，下次练习新题仍可抽到。
优化：提前交卷后的练习报告、正确率、各模块统计与今日回溯只统计已作答的题目，题数与答题用时都按已答题计算。
修复：提前交卷时未作答的题仍计入正确率分母、留在本组记录并占着「已做」名单的问题已修复。
刷新页面即可生效。
```

- **问题根因**：学习/练习的先答后对模式（mode 非 exam）里，抽题时整组题目被写入 `practice_items` 骨架并加入前端 `kg_seen`（账号偏好 `prefs.seen`）；提前交卷时 `deferredSubmit()` 把整组（含未答）都放进 `S.report.results`，`renderReport()` 的正确率分母 `gradedRows.length` 与各模块统计也把未答算进去；`/api/practice/mark` 还会为未答题写一条 `choice=''`/`graded_at=NULL` 的占位行，组大小与今日回溯的 `n` 仍按原题量显示。结果未答题虽然不进记忆曲线，却拉低报告正确率、占着本组题位，且因在 `seen` 里抽新题时被排除。
- **前端交卷**（`static/app.js` `deferredSubmit`）：非模考只对已作答队列 `doneQueue` 拉取整份卡片并生成 `results`（模考仍按整卷，未答照旧展示）；确认框改为说明「未作答的 N 题会自动退回题库，只统计已作答的 M 题」；一题未答时拦截并提示先作答或「放弃」；交卷 `markPractice` 带 `return_unanswered: 1`，成功后按服务端返回的 `returned` 从本机 `kg_seen` 摘掉这些题并 `cloudSchedule()` 同步；`S.report.returned` 供报告展示说明。
- **报告**（`renderReport`）：`results` 只含已答题，正确率、一共/答对/答错、各模块统计与总用时自然只算做完的题；非模考且无未答时不再显示「未答」格子；有退回时显示「未作答的 N 题已自动退回题库，不计入本次题数、正确率与学习记录」。
- **服务端**（`/api/practice/mark`，`finish=1` 且带 `return_unanswered`）：仅对 `mode != 'exam'` 生效。按 `IFNULL(dropped,0)=0 AND TRIM(IFNULL(choice,''))='' AND graded_at IS NULL` 找出本组未作答占位行并删除，已作答/已判分/已丢弃的行绝不删；把 `practice_groups.size` 更新为剩余有效题数，使今日回溯的题数/已答/正确率只统计做完的题；同时从账号 `prefs.seen` 摘掉退回的 qid（返回给前端 `returned` 列表，跨设备也不再把它们当已做）。`srs` 不动：未作答题本来就保持未学/原进度。模考不传该参数，口径与原来一致。
- **测试**：新增 `tests/test_unanswered_return.py`：前端 `deferredSubmit`/`renderReport` 静态契约，加上从 `server.py` 用 AST 取真实 `api_practice_mark` 在内存 SQLite 上跑通三组用例——练习提前交卷删未答占位行/更新组题数/摘 `seen`/返回 `returned`，模考保留未答占位行，已答与已丢弃行不被误删。版本同步至 `shixizhi-1.0.0-preview.20261230g`（`index.html` 4 处、`app.js` 的 `APP_VER`、`server.py` 公告与各测试版本断言）。

## re1.3.9 — 2026-12-30

### 新增 / 优化 / 修复（构建号 shixizhi-1.0.0-preview.20261230f）：资料分析按组复习、复习范围勾选多选与计时时长调整

```text
新增：资料分析复习按材料 5 题整组出题，同一材料整组连续复习，计时复习可选择 5 至 60 分钟；管理员可在设置页检查并一键更新到 GitHub 仓库最新版本，自动校验、备份并重启生效。
优化：复习范围改为按模块或按大类勾选多选，勾选项紧凑排列，今日待复习与错题池数量同步按所选范围统计。
修复：选择复习范围后，今日待复习数量仍按全库统计、与当前范围不一致的问题已修复；未标注地区的题目题头不再显示问号，材料图片与图表统一为圆角；四海资料分析 600 题中因解析扫描识别不完整导致公式缺失、文字错乱的题目已恢复为完整解析。
刷新页面即可生效。
```

- **四海资料分析 600 题解析修复（20261230e→20261230f）**：`sihai-zlfx-600-2026` 解析篇为扫描 OCR，`tmp-sihai-zlfx/parse_jiexi.py` 把纯数字/算式行按噪声过滤、右栏「花生批注」整栏丢弃，导致竖式与表格被吞、批注编号残留在正文（例：91000043 解析变成「……年均增长量：：180②万人」）。按 OCR 原页逐题重建解析（`D:/1-Workshop/103-考公/tmp-zlfx-fix/`，30 套 600 题全部核对）：先修练习题03套 13 题（91000041/42/43/44/46/47/49/52/54/55/57/59/60），再批量修复其余 28 个套次 266 题（01、02、04–30 套中受损题，修复文本存 `extract/fixes_*.json`，纯文本逐段转 `<p>` 并转义 `&lt;`/`&gt;`），合计改写 279 题；另 24 题核对后判为库内文本完整可读未改（记于 `extract/skips_a.json`）。写前备份 `tmp-zlfx-fix/kaogong.before-zlfxfix-all.db`，单事务写入后 `integrity_check=ok`、回读 266/266 一致；`qbank-data/kaogong.db.part-00..06` 重切（sha256 `2ea398d4…`，合库回读一致）。

- **资料分析按组复习**：`server.py` 新增 `zlfx_expand_review_groups()`，在 `/api/next?mode=review` 与 `mode=wrongreview` 抽题后调用：命中资料分析某材料组任意一题时，把同材料 5 题按组内顺序整组带出；仅当整组 5 题都在本次范围且未被丢弃时展开，范围外/非 5 题旧组仍按单题。到期复习对组内今天已复习过的题不再重复塞回（`skip_done_today=True`），计时复习半组到点后下一轮只补剩余题。整组题序连续、组内按 `q.id` 升序，与练习新题的 `zlfx_pick_group_rows()` 口径一致。
- **复习范围勾选多选**：`build_where()` 的 `module` / `category` 支持逗号分隔多值（`IN`，单值仍走 `=`，兼容旧调用）；复习设置页把两个下拉改为「按模块 / 按大类」二选一切换 + 紧凑标签式小勾选框（`#review-scope-mode` / `#review-scope-modules` / `#review-scope-categories`，勾选即多选、不勾选为全部）；标签高 26px、字号 .78rem、12px 复选框，大类列表（29 项）限高 96px 内滚动，不占整屏，四类开始入口（完整、计时、今日目标、错题复习）与 `/api/review/plan` 均带同一份范围。
- **计时复习时长**：`#review-duration` 选项改为 5/10/15/20/25/30/35/40/45/50/55/60 分钟（默认 10）；`startSession()` 对 `reviewMinutes` 夹取 5–60。
- **范围统计修复**：`/api/review/plan` 的 `today`（今日待复习）此前未按 module/category 过滤；现与 `/api/next?mode=review` 同口径按所选范围统计（`JOIN qdb.questions q` + 同一 `cond`），`wrong_pool` 复用同一份范围条件。
- **题头来源标签**：600 道 2026 年题目（资料分析材料图等新卷）`questions.region` 为空，题头此前用 `c.region || '?'` 兜底显示成「？ 2026」。现在新增 `srcLabel()`，地区为空时只显示年份，两者都没有才写「来源未标注」；练习、回看、详情与疑点列表四处同步（题库未改动）。
- **材料图片圆角**：资料分析的整图材料（如 `zlfx-mat-*.webp`）在 `.material:has(> p > img:not([flag="tex"]))` 下 `overflow:visible`，图片本身无圆角，白底大图在深色主题里是直角方块。现给 `.material img:not([flag="tex"])` 加 `border-radius:var(--radius)`（14px，与 `.card` 一致），行内公式小图仍为 0。
- **应用自更新（管理页）**：新增 `tools/update/updater.py`（零依赖）：按更新源链（自动=gh-proxy 镜像→GitHub 官方→ghproxy.net/codeload/jsDelivr；可选 GitHub 官方 / gh-proxy / 自定义 https 镜像前缀 + 可选只读 GitHub Token）读最新提交与版本号；下载仓库归档 zip，逐文件按 git blob sha 与本地比对，只写有差异的文件；`data/`、`dev-data/`、`kaogong.db`、`ai-analysis.json.gz`、`.git/`、缓存与日志一律跳过；覆盖前把旧文件备份到 `data/update/backups/<id>/`，校验（版本号一致 + `server.py` 可编译）失败自动回滚；删除只针对上一版清单里已有、新归档里没有的路径（首次更新不删文件）；支持手动回滚到上一版本。
- **服务端接口与自重启**：`GET /api/version`（重启探针）；`GET /api/admin/update/status`、`POST /api/admin/update/{config,check,apply,rollback}` 均 `need_admin`；`apply/rollback` 后台任务带阶段/百分比/日志，完成后 `_restart_soon()` 停 `serve_forever`，`main()` 以 `os.execv` 原地重启（Windows 另起进程退出；`KAOGONG_UPDATE_NO_RESTART=1` 只更新不重启，供本地与测试）；状态/配置存 `data/update/`（本地 `dev-data/update/`），GitHub Token 用独立字段 `gh_token` 且只回 `has_token`。
- **管理页卡片**：设置 → 管理新增「应用更新」：当前/最新版本、仓库提交、更新源/自定义镜像/Token、检查更新、立即更新（确认后进度条 + 日志，重启阶段轮询 `/api/version` 就绪后自动刷新）、本地版本高于仓库时改出「强制覆盖」、有备份时可「回滚到上一版本」。
- **测试**：`tests/test_update_feature.py`（本地假镜像 HTTP 服务，覆盖检查/应用/保护/删除/回滚/失败自动回滚/强制覆盖/同版本新提交/接口 401 兜底 + 服务端与前端静态契约）；无头浏览器探针验证管理页更新卡片交互 18 项。
- **测试**：`tests/test_review_strategy.py` 新增（多选 `build_where`、`zlfx_expand_review_groups` 整组/范围/已做今日跳过、`/api/review/plan` 范围计数）；无头 Chrome 探针验证复习设置页勾选交互与 5–60 分钟选项。

## re1.3.8 — 2026-12-26

### 新增 / 优化 / 修复（构建号 shixizhi-1.0.0-preview.20261226a）：录入 2024 黑龙江省考行测整卷并补齐答案解析

```text
新增：2024 年黑龙江省考《行测》（网友回忆版）120 道题已完整录入题库，全部补齐正确答案、全站正确率与逐题解析，新增的 10 道资料分析题配套文字材料与解析配图，练习、模考与错题复习均可直接使用。
优化：本卷题目按模块、细分题型与考点归类，配图同步入库，按分类筛选与整卷模拟更完整。
修复：资料分析中不带段落标志词的文字材料不再漏显，另有 21 道题的题干、选项与解析文字按原卷完成勘误。
刷新页面即可生效。
```

- **整卷录入**：《2024年黑龙江省公务员录用考试《行测》题（网友回忆版）》120 题按粉笔逐题核对入库。已有 110 题只回填 `fb_answer / fb_rate / fb_analysis / fb_at` 与标准答案列；新增资料分析 Q106–Q115 共 10 题（qid `19890319–19890328`，`source=导入试卷`、`region=黑龙江`、`year=2024`），新建 `papers` 1 行与 `paper_items` 120 行，整卷在模拟考试清单中 `imported:true, complete:true, items:120, minutes:120, exam_type:shengkao`。题库总量 28066→28076，试卷 34→35，试卷题目 4421→4541。
- **配图与勘误**：新增解析图 `90-图片/解析图/fb-2024hlj-072.png`（Q072 时针法），另新增 34 张题目图 `90-图片/题目图/q-*.png`；整题按原图重录 17 题、局部补丁 4 题，解析 120/120 定稿（`proofread_qc` 0 ERROR / 21 WARNING，AI 交叉复核 5 题提意见经放大原页核实均为粉笔原文）。
- **材料识别**：`paper_split.py` 补充无「（一）」标志词的资料分析文字材料识别（选项之后、段首缩进 `x>55` 的整行，遇到选项行结束），避免同类整卷材料漏显；新题 10 道资料分析全部带材料、资料分析恒显示。
- **数据与校验**：写库前备份 `fenbi-dump/kaogong_before_hlj2024_20261226_101413.db`；单事务写入，受保护列哈希一致、回读必对 0 失败、`integrity_check=ok`，用户库未动。`qbank-data/kaogong.db.part-00..06` 已按最新 `kaogong.db` 重切（sha256 `51362be1…`），合库回读一致。
- **测试**：`tests/test_doubtfix_20261215.py` 与 `tests/test_qbank_material_fix.py` 基线刷新至 28076 题；`test_trend_module.py`、`test_qbank_material_fix.py` 通过，全量唯一红仍是已知的 `test_viewas_accuracy` 基线用例。完整校对记录见 `fenbi-dump/proofread_hlj2024/REPORT_hlj2024.md`。

## re1.3.7 — 2026-12-24

### 新增 / 优化 / 修复（构建号 shixizhi-1.0.0-preview.20261224a）：第三十五季补录答案解析、新卷分类考点、暗色公式图白块与模考下划线错位修复

```text
新增：2026 下半年省考第三十五季行测模考大赛（通用卷）已补齐正确答案、全站正确率与逐题解析，125 道题都可查看答案与解析；需要看图的 5 道解析题已配上原图，支持按错题复习。
优化：第三十五到三十七季全部题目补齐细分题型与考点分类；图形推理与资料题的图片在暗色下保留白底原图显示，分数等小公式融入背景、清晰可读。
修复：暗色模式下，部分题目的选项数字、分数和符号显示成白色方块、看不到内容的问题已修复；模考卷中带下划线的选项不再显示成多余的横线。
刷新页面即可生效。
```

- **第三十五季答案解析**：第三十五季通用卷（125 题，qid `19889939–19890063`）按粉笔逐题截图补录 `fb_answer`、`fb_rate`、`fb_analysis` 各 125/125，`fb_at=2026-12-24 10:15:24`，并回填标准答案列 `answer=fb_answer`（125/125，与第三十六/三十七季口径一致，模考判分与正确项高亮可用）；新增 5 张解析图 `90-图片/解析图/fb-2026s35-{071,072,073,075,078}.png`。题库总数 28066 不变，仅改题库、用户库未动；校对与写库记录见 `fenbi-dump/proofread_s35/REPORT_s35.md`。
- **分类考点**：第三十五、三十六、三十七季共 380 题的 `category` 与 `kadian` 按现有新卷口径补齐（此前仅 `module`），按模块/大类筛选与错题复习范围可覆盖这三卷。
- **下划线错位**：`paper_split.py` 原先把所有行底细线都当填空线插入 `______`，导致「画横线」题（如第三十六季 Q84「衬字」）选项出现多余横线。现按「线上方有字符中心」识别画横线并输出 `<u>…</u>`，线上方无字才插 `______`；更新 4 道题（qid `19889763`、`19890147`、`19890157`、`19890271`）的 `options`。
- **暗色公式图白块**：题库里有 73 张被 `flag="tex"` 引用的公式图（`/90-图片/题目图/q-*.png`）是不透明 RGB 白底黑字 PNG（287 张 q-*.png 中 73 张被当前题库引用）。暗色规则原先对全部 `img[flag="tex"]` 做 `filter:brightness(0) invert(1)`：`brightness(0)` 把白底也压成黑、再 `invert(1)` 把整块刷成纯白，选项里的分数（如 12/35）只剩白色方块；图形推理、资料图等大图同样整块变白。现暗色下 `img[flag="tex"][src$=".png"]` 改为 `filter:invert(1)` + `mix-blend-mode:screen`（白底反相成黑后透出卡片底色，黑字反相成白字；透明底 webp 公式图原规则不变），`app.js` 新增 `markTexFigures` 按 HTML `width>=120` 给大图加 `.tex-figure` 保留白底原图不反相，小公式仍走透明反相。
- **数据与校验**：写库前备份 `D:/kaogong-backups/kaogong-before-s35-answer-backfill-20261224.db`；保护列逐行哈希一致，回读必对 0 失败，其余表行数无变化，`integrity_check=ok`；`qbank-data/kaogong.db.part-00..06` 已按更新后的 `kaogong.db` 重切（sha256 `2cce9956…`），合库回读一致。
- **验证**：无头 Chrome 探针（暗色 `data-theme="dark"` + 真实 `style.css` + 真实选项图 `q-bfc4c08b171d23c9.png` 等）确认 12/35 等分数白字显示、普通卡片/绿色正确项/红色错选底色均透出、透明底 webp 公式图不受影响；`markTexFigures` 插入动态 DOM 后能正确给大图打 `.tex-figure`、小图不打标。测试 `tests/test_trend_module.py`、`tests/test_qbank_material_fix.py`、`tests/test_p2_runtime.py` 全通过。

## re1.3.6 — 2026-12-23

### 新增（构建号 shixizhi-1.0.0-preview.20261223a）：第三十六季省考模考（通用卷）补齐答案与解析

```text
新增：2026 下半年省考第三十六季行测模考大赛（通用卷）已补齐正确答案、全站正确率与逐题解析，125 道题都可查看答案与解析、按错题复习。
优化：需要看图的解析题已配上原图，公式、选项和结论可以完整对照。
刷新页面即可生效。
```

- **背景**：第三十六季通用卷（qid `19890064–19890188`，125 题）导入时源文件无答案页，`answer / analysis / ai_json / fb_*` 全为空；本次按粉笔 App 一题一图流程补齐 `fb_answer`（125/125）、`fb_analysis`（125/125）、`fb_rate`（125/125）与 `fb_at`。
- **数据**：仅修改题库（`kaogong.db` 与其分卷 `qbank-data/kaogong.db.part-00..06`），题库总数 28066 不变，用户库未改；写库前备份 `fenbi-dump/kaogong_before_fenbi_merge_s36_20261223_212215.db`，保护列哈希无变化。
- **配图**：新增 7 张解析图 `90-图片/解析图/fb-2026s36-{064,071,075,076-1..4}.png`（`[[图:解析图/…]]` 已在定稿写入对应解析）。
- **质检**：125 题逐题人工对图核查 + 机械 QC `with_error 0` + AI 交叉复核 125/125（Q096、Q118 意见已修订并复检 OK）。完整记录见 `fenbi-dump/proofread_s36/REPORT_s36.md`。

### 追加（构建号 shixizhi-1.0.0-preview.20261223b）：练习报告与模考报告的模块统计恢复答对题数与正确率进度条

```text
优化：练习报告与模考报告的模块统计恢复显示「共 N 题，答对 X 题，正确率 P%，用时 T」，并在下面补回绿色正确率进度条，答对数用绿色加粗标出。
修复：模块统计只剩「已核对 K 题」、看不到各模块答对多少题的问题已修复。
刷新页面即可生效。
```

- **背景**：`shixizhi-1.0.0-preview.20261216j`（commit `ffb7249d`）调整待核对口径时，把报告里的 `.rp-mod` 模块行由「共 N 题，答对 X 题，正确率 P% + 进度条」改成了「共 N 题 · 已核对 K 题 · 用时 T」；本次按旧形态恢复，答对数用 `--ok` 加粗高亮并补回 `.pbar` 绿色进度条。
- **口径**：正确率与进度条分母用可核对题数 `m.graded`，存在待核对题时追加「（已核对 K 题）」，不让无答案题拉低正确率；老报告没有 `gradable` 字段时按可核对处理，等同旧版行为。
- **验证**：`tests/test_qbank_material_fix.py`、`tests/test_study_time_fix.py`、`tests/test_trend_module.py`、`tests/test_p2_runtime.py` 共 149 项通过；浅色 / 深色主题下无头 Chrome 探针确认进度条 5px、填充 60% / 50% / 0% 与 `--ok` 颜色正常。

### 追加（构建号 shixizhi-1.0.0-preview.20261223c）：模考解析 / 复习 / 练习报告统一点亮正确选项

```text
修复：模拟考试、练习报告和复习中，部分新卷题目只看得到「你的选择」、看不到正确选项绿色标记的问题已修复。
优化：正确选项统一按标准答案点亮并标出「正确答案」，错选仍保留红色标识，与日常练习保持一致。
刷新页面即可生效。
```

- **现象与根因**：2026 省考等新卷中有 267 道单选题在题库 `options` JSON 里的 `is_answer` 标记缺失（如 qid `19890090`），另有 338 道多选 / 组合答案题的标记与单个字母答案不可比；解析页（含模考报告「全部解析」）与复习页按 `o.is_answer` 判断正确项，于是只标出「你的选择」，正确选项没有绿色高亮。
- **改法**：服务端 `clean_card(reveal=True)` 统一以 `answer`（单个 A–F 字母）重算 `options[].is_answer`，覆盖看解析 / 复习 / 模考报告 / 题目详情等全部出口；前端新增 `optIsAnswer(o, answer)` 兜底，`renderOptions`、`analysisPage`、题目详情页都按「标记或标准答案」判定，旧会话快照恢复也生效。
- **验证**：`tests/test_qbank_material_fix.py`、`tests/test_study_time_fix.py`、`tests/test_trend_module.py`、`tests/test_p2_runtime.py` 全通过；本地题库全量 28,066 题核对：单字母答案题 27,599 道中 27,332 道标记原本正确、267 道缺标；qid `19890090` 解析页探针确认 A 项点亮 `show-ans` 并显示「正确答案」。

## re1.3.5 — 2026-12-21

### 优化（构建号 shixizhi-1.0.0-preview.20261221b）：完整复习答题卡默认单行滑动，可展开全部题号

```text
优化：完整复习的答题卡默认收成一行，当前题自动居中、可左右滑动，题号再多也不占满屏幕；点「展开」仍可查看全部题号，点「收起」回到一行。
修复：完整复习题量大时答题卡平铺多行、把题目挤到屏幕外的问题已修复。
刷新页面即可生效。
```

- **现象与根因**：完整复习一组的题量可达数百题（如 341 题），答题卡 `.rev-deck-nav` 原先写死 `flex-wrap:wrap`，题号全部平铺成多行，把题目区挤到首屏之外；而模考看解析页的题号条早已改为「默认单行横向滑动、当前题自动居中、点展开看整页矩阵」。
- **改法**：`revAnswerSheetHtml()` 复用同一范式——题量超过 12 题时显示 `#rev-deck-toggle`（展开 / 收起 + `aria-expanded`），`.rev-deck` 与 `#rev-deck-nav` 加 `expanded` 类；`bindRevSheet()` 新增 `placeCur()` 把当前题滚到可视区中间、鼠标纵向滚轮转横向滚动、到头把滚动还给页面；展开状态存 `state.revDeckOpen`（新开一组 `startSession()` 重置为收起）。样式对齐 `.ra-nav` / `.ra-dots-toggle`：默认 `flex-wrap:nowrap;overflow-x:auto`、隐藏滚动条，`.expanded` 恢复换行；收起态答题卡只占一行，墨迹缩放画布高度补偿由 `100dvh - 206px` 放宽到 `100dvh - 170px`；手机端也显示单行答题卡并保留题目区空间。时限 / 目标复习仍不显示答题卡（`revSheetHtml()` 判空逻辑不变）。
- **验证**：`tests/test_study_time_fix.py` 16 项通过；无头 Chrome 探针（`tmp-rev-deck-probe/`）341 题下默认单行、当前题第 150 题居中、点展开为 7 行矩阵且文案切「收起」、再点收回单行并重新居中。

## re1.3.4 — 2026-12-21

### 修复（构建号 shixizhi-1.0.0-preview.20261221a）：恢复五套模拟卷资料分析

```text
新增：五套模拟试卷的资料分析题目已恢复，可继续按完整卷练习与模考。
优化：已完成的两套模考保留原有作答与成绩，恢复后可继续查看解析和错题。
修复：模拟卷题目数不完整的问题已修复。
刷新页面即可生效。
```

- **现象与根因**：2026-12-20 资料分析清理删除非五题组与无材料散题时，五套模拟卷各 20 道资料分析题（共 100 题）连同 `paper_items` 排序被移除；2027 上半年第一季、第二季的作答记录仍在用户库，但题库缺题后无法完整展示题干与解析。
- **恢复**：从 `tmp-sihai-zlfx/kaogong.before-purge.db` 按原 qid 与卷内位置恢复 100 题、卷单与题目总数；五套卷分别恢复为 125 / 125 / 130 / 130 / 130 题，各含 20 道资料分析。题库 27966→28066，完整性检查通过，119 个图片引用均存在。
- **数据保护**：仅修改题库分卷 `qbank-data/kaogong.db.part-00/05/06`；用户库未改，两套已答卷各 130 条作答及 3 条成绩记录完整保留；恢复前题库副本存于 `D:/kaogong-backups/kaogong-before-restore-mock-20261221.db`。
- **测试**：题库、材料与版本基线同步刷新；两套已答卷的 40 道资料分析作答逐题关联恢复后的题目。

## re1.3.3 — 2026-12-20

### 新增（构建号 shixizhi-1.0.0-preview.20261220d）：资料分析「同一材料 5 题一组」与四海资料分析 600 题新题库

```text
新增：总览「各模块正确率趋势」新增「按题」分组粒度，可按每 10 / 15 / 20 / 30 题或自定义 5–100 题一组查看各模块正确率走势，与全部时间 / 本月 / 自定义日期自由组合。
新增：题库新增「四海公考 · 资料分析600题（2026）」，30 套共 600 题，每套 4 篇材料、每篇 5 题。
优化：资料分析练习与模拟考试改为同一材料 5 题一组整组出题，练习池只保留 5 题组并支持按题库筛选；原题库中的非五题组与无材料散题已清理。
优化：按题分组时正确率仍按每组题量加权，提示与读屏会同时报出该组题号区间和覆盖日期，排行、累计与近 7 天继续按所选时间范围统计。
刷新页面即可生效。
```

- **新题库**：从四海公考《资料分析600题》题本篇 + 解析篇两份 PDF 重建 600 题（qid 91000001–91000600，source=导入试卷，不写 ai_json）：30 套 × 4 篇材料 × 5 题，共 120 个材料组；材料为整页裁图（`90-图片/题目图/zlfx-mat-*.webp`，163 张），13 道题干内图表（`zlfx-q-*.webp`）与 21 道图形选项（`zlfx-opt-*-A..D.webp`）逐题裁图，文字题补全 OCR 漏行 / 错字 / 空格化数字，解析清除 91 处串入的下一篇材料正文。`qbank-data/qbanks.json` 追加题库 `sihai-zlfx-600-2026`（名称「四海公考 · 资料分析600题（2026）」，30 个题集，每集 20 题）。
- **资料分析练习改为整组**：`/api/next` 在模块为资料分析（或题库选四海资料分析 600 题）且未限定大类/考点时，走 `zlfx_pick_group_rows()` 按「同一材料恰好 5 题」整组抽取并返回按组连续的卡片（题量向上取 5 的倍数，新题整组优先、`new` 模式只取全组皆新的 5 题组）；选了大类或考点时仍按单题筛，避免整组里无命中项。`/api/materials` 只列 `HAVING COUNT(*)=5` 的材料组（不满足 5 题组的旧材料不再出现在材料练习池），返回题库名与「练习题XX套 · 资料X」标题；`mode=material` 仅接受 5 题组。旧非 5 题组题目保留在题库内，避免破坏整卷真题与既有测试基线。
- **模考资料分析按组入卷**：`exam_compose()` 的资料分析配额（15 / 20 题）改为整组抽取（3 / 4 组，组内题序连续、同组连续排列），不足时再散题补齐；其余模块逻辑不变。
- **前端**：材料练习页按题库筛选、每批 60 组加载更多，新题库组卡显示套 / 资料标题；学习页资料分析自动把题量取 5 的倍数并给出提示；`APP_VER` 升至 `shixizhi-1.0.0-preview.20261220d`。
- **清理旧资料分析散题**：删除原资料分析题库中非五题组 207 组 740 题 + 无材料散题 181 题，共 921 题（蒸馏库 719 / 导入试卷 100 / 原始库 82 / 真题录入 20；含 12 份整卷里受影响的 149 道资料分析题，`paper_items` 同步删除、`papers.total` 同步扣减，并清理 `appearances` 3558 行、`review_verified` 10 行）。全库 28887→27966 题，资料分析 4371→3450 题 = 新 600 + 原五题组 2850，剩余 690 组全部为同一材料 5 题一组。
- **测试**：新增 `tests/test_zlfx_bank.py`（600 题字段、120 组 × 5 连续、图片存在、qbanks 元数据、代码结构契约）；`tests/test_doubtfix_20261215.py` 基线刷新（27966 题、ai 非空 15642、导入试卷 1140、AI 列哈希、清理后保留题断言）；`tests/test_qbank_material_fix.py` 材料计数同步（7138/4194/4504，callout 151，ziliao_no_material 0）。全量 229 项仅剩既有基线 `test_viewas_accuracy` 失败。

## re1.3.2 — 2026-12-20

### 新增（构建号 shixizhi-1.0.0-preview.20261220b）：总览正确率趋势新增「按题」分组粒度

```text
新增：总览「各模块正确率趋势」新增「按题」分组粒度，可按每 10 / 15 / 20 / 30 题或自定义 5–100 题一组查看各模块正确率走势，与全部时间 / 本月 / 自定义日期自由组合。
优化：按题分组时正确率仍按每组题量加权，提示与读屏会同时报出该组题号区间和覆盖日期，排行、累计与近 7 天继续按所选时间范围统计。
刷新页面即可生效。
```

- **为什么按题分组**：日粒度对「这次刷的这 20 题整体怎么样」不敏感——一天的题可能来自好几组，按天合并会把短期手感波动平均掉。新增的「按题」粒度把每个模块的作答按**该模块自己**的作答顺序每 N 题切一组（默认 20 题、预设 10 / 15 / 20 / 30、可自定义 5–100），一组不足 N 题时作为最后一组保留、不产生空尾组；组序号区间是该模块在所选时间范围内的第几题（如「第 221–240 题」）。排行、`#viz-top` 的累计 / 近 7 天与 `#viz-foot` 仍是所选时间范围口径，只有图、提示、读屏表与 sr 表按题分组。
- **接口（新增，代看只读白名单已开放）**：`GET /api/stats/module-trend-seq` 返回 `{from, to, dates, modules:[{m, seq:[[dayIndex, ok], ...]}], excluded}`。窗口与口径与 `/api/stats/module-trend` 逐条同源：同一套 `first_rows`（每题全历史最早一次有效作答）+ `exam_rows`（模考不去重、按 `answered_at` 归日）+ `LEFT JOIN qdb.questions`，只收 `TRIM(module)` 属于六模块的行、其余计入 `excluded`；未来日期夹回今天，超过 3660 天只留最近 3660 天。序列按作答时间升序（`COALESCE(NULLIF(answered_at,''), graded_at)`，同刻用 `graded_at / gid / qid` 破平），单模块上限 `TREND_SEQ_MAX = 50000`（超长只保留最近部分），同窗口下逐模块 `len(seq) == n`、`Σok == c`。
- **懒加载**：序列接口只在首次切到「按题」（或恢复的偏好就是按题）时拉一次，缓存进卡片的 `S.seq`；之后切时间范围、切题数、切模块、切回按日再切回按题都不再请求。拉取期间卡片走加载态（同一副坐标轴 + `aria-busy`），失败进现有错误态，「重试」在按题序列缺失时只重拉序列、不重拉主数据；401 / 代看失效仍静默返回；视图已被替换时丢弃结果。前端用 `trendSeqValid()` 严格校验（结构、六模块顺序、`dayIndex` 落界、`ok ∈ {0,1}`、同模块非降序、条数上限），坏数据一律走错误态。
- **正确率与展示**：仍只由 `trendPct(c, n)` 算一次（组内题数加权），空值仍只由题数为 0 判定；图上 X 轴刻度换成题号区间（宽档 5 个 / 窄档 3 个规则不变），提示标题为「第 1–20 题 · 12/3–12/5」（单日只写一次日期），读屏为「第 1 至 20 题（12月3日至12月5日）：判断推理正确率 80%（16/20 题）。」，粒度切换播报「按题分组：每 20 题一组，共 8 个图点。」；sr 表按组序号区间 × 六模块，模块缺该组写「—」，caption 标注「每 20 题一组」，>400 行仍省略。
- **偏好**：`kg_trend_gran` 合法值扩为 `'1' | '3' | '7' | 'q' | 'custom'`，新增 `kg_trend_qn`（默认 20，夹 5–100 取整，非法输入恢复当前值）。时间模式（按日 / 3 天 / 7 天 / 自定义天数）的行为与文案未改。
- 测试：`tests/test_trend_module.py` 1163 → 1636 行、52 项（新增按题序列接口口径 / 校验 / 分桶 / 文案 / sr 表 / 绘图 / 偏好 / 模板接线）；`tests/test_qbank_material_fix.py` 与 `tests/test_viewas_accuracy.py` 的版本号 / 代看白名单断言同步；全量 221 项只剩既有基线 `test_viewas_accuracy` 失败。

## re1.3.1 — 2026-12-20

### 修复（构建号 shixizhi-1.0.0-preview.20261220a）：复习答错间隔与篇章阅读原文

```text
优化：复习答对时按连对次数延长下次到期日，答错时缩短，但四档掌握程度仍按忘记 / 困难 / 一般 / 熟悉区分；
修复：篇章阅读题（如 2020 北京乡镇《流浪地球》组）做题页重新显示原文，题干含「原文」「选文」「最后一段」或段号写在材料后段时不再误藏。
刷新页面即可生效。
```

- **答错惩罚过重（四档全变 1 天）**：`tools/migration/sm2.py` 的 `grade_state()` 在客观答错且自评困难 / 一般 / 熟悉时，曾用卡片原间隔乘答错倍率（0.5~0.6）覆盖到期天数，并把 `interval` 写回到期天数；原间隔为 1 天的题（新题首评、学习中、此前答错被压回的题）四档全部变成 1 天，旧间隔较大时三档也被压成同一天。现抽出纯 SM-2 步进 `_sm2_step()`，`interval` 始终只由档位 / 难度 / 节奏决定、与对错无关；答错到期日以本次该档 SM-2 间隔乘倍率计算，并保序兜底 忘记 ≤ 困难 ≤ 一般 ≤ 熟悉、答错 ≤ 未选 ≤ 答对、1~365 天封顶。答对侧（连对 1.25 / 1.15 / 1.08 / 1.05、连错后答对归 1）经复查无问题，未改。
- **篇章阅读原文被误藏**：`server.py` 的 `material_visible()` 段落编号检测原只看材料前 250 字（《流浪地球》等段号在篇末的被漏判），题干问法也缺「原文 / 选文 / 最后一段」及汉字、阿拉伯数字段号；现段落编号改用全文匹配、问法正则补全，组头声明仍限前 250 字。规则直放 4464→4502 题、隐藏 2652→2634 题。
- 测试：`tests/test_sm2_intervals.py` 22→31 项；`tests/test_qbank_material_fix.py` 计数与版本同步；全量仅既有基线 `test_viewas_accuracy` 失败。

## re1.3.0 — 2026-12-18

### 追加（构建号 shixizhi-1.0.0-preview.20261218f）：修复窄屏布局

```text
优化：练习与复习的顶栏显示今日已学，右侧画笔图标缩小并居中；
修复：笔记输入框不再越界，编辑时画笔按钮自动让开；总览趋势模块无需横向滚动，底栏不遮挡末尾内容；答题页原始缩放下只保留页面滚动。
刷新页面即可生效。
```

- 恢复上一晚的全站盒模型。趋势模块选择器在窄屏分行，保留原有模块切换和统计功能。浮动画笔保持原点击范围，笔记聚焦时暂时隐藏；移动导航下方预留安全区和滚动空间。

### 追加（构建号 shixizhi-1.0.0-preview.20261218e）：复习计时和答题滚动

```text
优化：练习与复习的顶栏计时胶囊都显示今日已学时长；
修复：答题和复习在原始缩放下只随页面滚动，不再出现第二根纵向滚动条。
刷新页面即可生效。
```

- 目标复习和计时复习复用普通练习的今日时长来源。长题、解析与笔记在原始缩放下随页面滚动；只有放大画布时才在题面内启用平移。换题时回到页面顶部，同一题重绘不主动回顶。

### 追加（构建号 shixizhi-1.0.0-preview.20261218d）：今日已学并入练习计时胶囊

```text
优化：练习顶栏左侧只留题号与对错数字，今日已学并入右侧计时胶囊；
修复：答题页不再显示独立学习时长浮窗，计时目标复习不再显示重复进度卡。
刷新页面即可生效。
```

- 本题与本组用时沿用原计时；今日总时长通过现有统计接口与记账回执更新。手机仅显示紧凑数字，359px 以下让位；复习和模考保留原控件。

### 追加（构建号 shixizhi-1.0.0-preview.20261218c）：答题顶栏数字化与计时界面回滚

```text
优化：练习顶栏左侧只留题号与对错数字，窄屏保持数字进度清晰；
修复：撤销学习时长浮窗及计时胶囊中的今日时长；计时目标复习不再显示题号卡，顶栏计数与读屏仍正常更新。
刷新页面即可生效。
```

- 边答边对显示 `3/20 · 1 · 0`，正确与错误用绿、红区分；先答后对和复习显示对应的数字进度。悬停提示和读屏保留完整说明，窄屏沿用数字进度规则。
- 学习时长仅按原有做题、看解析、复习逻辑记账，并由总览统计展示；答题计时器恢复 `6061045d` 的 `#qtimer` 结构，不含今日总时长。计时或目标复习不显示题号卡，顶栏和读屏进度照常更新；普通复习题号卡保留。

### 追加（构建号 shixizhi-1.0.0-preview.20261218a）：主题配色重构 + 错题复习 / 复习排序 + 学习时长悬浮窗 + 正确率趋势改版（本次发布汇总）

#### 更新说明（应用内公告原文）

```
新增：学习时长悬浮窗改为全透明两行小字（今日「已学 xxmin」+ 当前做题 / 复习 / 看解析时长与彩点），支持拖动并可在「设置 → 外观」开关；复习页新增「错题复习」，把做错过的题（含已掌握的题）按 15 题一组重新过一遍，可按模块与大类缩小范围；界面配色改为 8 个色系 × 3 档墨色（清 / 雅 / 浓）共 24 种，纸面、墨字与边框保持稳定；
优化：各模块正确率趋势改为「模块排行 + 单模块趋势图」，支持全部时间 / 本月 / 自定义日期与按日或每 2–31 天合并，中间没练的日子不再打断趋势线；到期复习按「逾期比例 → 错误率 → 间隔短」排序，更该先巩固的题排在前面；对错选项、标签、答题卡、练习报告与正确率矩阵统一跟随主题语义色，切换任意色系都能一眼分清对错；
修复：从今日回溯、模考记录与练习报告打开解析，学习时长都会正确计入「看解析」；旧版九档配色升级后会自动迁移到相近的新档位，不会重置为默认色。
刷新页面即可生效。
```

#### 改动

##### 主题配色「纸墨三层」（8 色系 × 3 档墨色）

- 配色参考：以 [Radix Colors](https://www.radix-ui.com/colors) 的 12 步角色划分（背景 → 控件底 → 边框 → 实心 → 文字，亮暗双套、6 种带色相灰）作为角色模型，辅以 [Coolors](https://coolors.co/)、[Adobe Color](https://color.adobe.com/)、[Color Hunt](https://colorhunt.co/)、[Realtime Colors](https://realtimecolors.com/)、[Leonardo](https://leonardo.design/)、[Huemint](https://huemint.com/) 的取色与对比度校验思路；所有色值在 OKLCH 下计算并按 sRGB 色域夹取。
- 旧方案（8 色系 × 9 档）同一色系只改彩度，主色明度几乎不变，9 档看不出差别；黄 / 青 / 绿高彩度时被色域裁剪；页面里约 200 处硬编码 hex/oklch 与主题色脱节，暗色下还有对不上的独立色块。
- 新方案「纸墨三层」：① 纸墨中性层固定（纸、墨、线、玻璃、阴影不随色系变，阅读面对比恒定）；② 墨色层 8 色系 × 3 档（清 / 雅 / 浓），只染 `--brand` 及其衍生（选中、热力图、侧栏、封面、玻璃边缘）；③ 语义层固定色相（成功 150、提醒 78、错误 27、紫 315），与墨色解耦。
- 24 个预设全部校验对比度：浅色主色对表面 ≥ 5.9:1、白字在主色上 ≥ 6.1:1；暗色主色对表面 ≥ 6.2:1、深字在主色上 ≥ 7.1:1。默认主题色为 `green-2` 松墨，与旧 `pine` 一致。
- 组件语义色统一到 token：标签（未学 / 学习中 / 复习中 / 已丢弃 / 答错）、选项对错、评分按钮、题工具、考试题号圆点、答题卡（含暗色，删除独立深色块）、练习报告 `rp-*`、正确率 4 档色阶 `--acc-1..4`、悬浮窗数据点 `--v10-*`、趋势卡模块色 `--viz-cat-1..6`、设置页索引 hover 等；删除暗色重复覆盖与 2px 硬文字投影。
- 色板选择器改为 `html[data-palette="id"]`（并保留 `[data-palette-swatch]` 供设置页色卡即时预览），避免被 `:root` 兜底变量按优先级压过导致色系不生效。
- 迁移：`index.html` 初始化脚本与 `app.js` 的 `PALETTE_LEGACY` 把旧 12 色与旧 9 档按 `ceil(n/3)` 就近迁到 3 档（`pine → green-2`），旧用户配色不丢失；设置页文案改为「8 个色系 × 3 档墨色（清 / 雅 / 浓）」。

##### 错题复习（复习页新增）

- 复习页新增「错题复习」卡片与「错题复习（15 题一组）」按钮：把**所有做错过的题**（`srs.wrong>0`，含已掌握的题）当作复习池，一次 15 题、做完即止（不续题、不重建组）；按完整复习流程逐题作答（当场看答案 + 自评掌握程度 + 四档间隔提示），结果同样记入今日复习与复习间隔（做对拉长、做错缩短，「没做」按「忘记」记一次）。
- 服务端新增 `/api/next?mode=wrongreview` 抽题分支：只按 `s.wrong>0` 取题，不筛 `due`（错题随时可复习）、不套 `exclude`（刚做错的题能立刻抽到）、排除已丢弃题（`discard_filter`），带 `srs_*` 列供四档间隔提示；组 `mode` 统一记 `review`，计入今日复习。
- 复习范围：复习页顶部新增模块 / 大类选择器，同时作用于到期复习（完整 / 计时 / 按今日目标）与错题复习；`/api/review/plan` 接受 `module` / `category`，并返回 `wrong_pool` 计数，页面显示「当前范围：xx · 错题池 n 题（每组抽 15 题）」。
- 复习排序：到期复习取题改为三级优先「逾期比例（逾期天数 / 间隔）→ 错误率（wrong / (correct + wrong)）→ 复习间隔短」，再按 `due`、`ease` 兜底；分母统一 `COALESCE + MAX(...,1)` 防 NULL / 0 除。

##### 学习时长悬浮窗与解析计时

- 解析计时修正 + 学习时长悬浮窗，后改为全透明两行小字（今日「已学 xxmin」+ 当前做题 / 复习 / 看解析时长与彩点）、可拖动、`设置 → 外观` 开关；`floatOn` 纳入账号偏好 `PREFS_KEYS` 同步。过程记录与根因见下文 re1.2.0（2026-12-17）两段。

##### 各模块正确率趋势改版

- 模块排行 + 单模块趋势图、全部时间 / 本月 / 自定义范围、按日 / 3 天 / 7 天 / 自定义 2–31 天合并；`/api/stats/module-trend` 改为返回全量日粒度（约 10 年上限保护）。过程记录见下文 re1.2.0（2026-12-18）段。

##### 版本与测试

- 同步版本号 `20261217h → 20261218a` 与测试；新增 `tests/test_study_time_fix.py` 纳入测试集。

### 追加（构建号 shixizhi-1.0.0-preview.20261218b）：复习间隔奖惩（答对拉长 / 答错缩短）+ 复习答题页去掉「这题没做」按钮 + 答题圆角恢复

#### 更新说明（应用内公告原文）

```
新增：复习时选对选项会拉长下次复习间隔（首次答对约 1.25 倍），选错则缩短（约 0.6 倍），不选选项只评掌握程度时间隔不变；连续答对越多次倍率越温和，连续答错则再提前一档；
优化：复习答题页去掉「这题没做」按钮，想先核对答案只用「直接看答案与解析（按 0）」一个入口，不再有两个重复按钮；
修复：选项答题的对错现在会实时反映到四个掌握程度按钮上的天数上，选完就能看到答对奖励或答错惩罚后的天数，不用等评完才变；答题界面的选项与掌握程度按钮圆角恢复正常，重新和卡片一样圆润，不再是接近直角的方框。
刷新页面即可生效。
```

#### 改动

##### 复习间隔奖惩（A 方案：乘数只进到期日，不写回 interval）

- 需求口径：复习时「选项答对 / 答错」与四档掌握程度自评是两件事，互不覆盖——自评照旧走 SM-2，客观对错只在算出的间隔上给奖惩；完全可以选择选项直接自评（倍率 1.0，间隔不变）。
- A 方案（用户确认）：`interval` 始终是纯 SM-2 值（只由四档自评决定）；客观对错倍率只乘在**本次到期日 `due_days`** 上，不写回 `interval`。写回会与 `ease × GROW_FACTOR` 链式相乘造成复利（10→31→90→243 天），并污染掌握度分桶（`mastery_bucket` 按 `interval` 分）与到期排序里「逾期天数 ÷ 间隔」的分母。
- 带符号连击 `ans_streak`（`srs` 新列，`INTEGER DEFAULT 0`）：答对正数累加（负数归 1）、答错负数累减（正数归 -1）、没选选项原样不动；即连对与连错各自计档，换向从 1 重新起算。
- 倍率表（`tools/migration/sm2.py`）：答对首答 ×1.25、连对 2 次 ×1.15、连对 3 次 ×1.08、连对 ≥4 次 ×1.05（`ANSWER_RIGHT_MULT` / `ANSWER_RIGHT_MAX_MULT`）；答错首答 ×0.60、连错 ≥2 次 ×0.50（`ANSWER_WRONG_MULT` / `ANSWER_WRONG_MIN_MULT`）；没选选项 ×1.0。
- 答错且自评 ≥ 困难（3/4/5）：不承认 SM-2 的增长——以原间隔 `cur`（为 0 时退回新算出的 `interval`）乘倍率重新起算到期日，并把虚高的 `interval` 收回 `min(interval, due_days)`；到期日绝不超过原间隔。答错且自评忘记（1）：照旧走忘记分支，另扣 `ANSWER_WRONG_EASE_PENALTY = 0.15` 的 ease（下限 1.3）；答错但自评 ≥3 时不再按 SM-2 公式加 ease，堵住「答错还选熟悉反而 ease +0.1」的漏洞。
- 封顶：`MAX_INTERVAL = 365` 同时约束 `interval` 与 `due_days`，`due_days` 下限 1（今日题今日不复习）。
- 服务端：`review_interval_table(uid, state, cfg, answer=None, streak=0)` 改为返回 `due_days`（用户看到的「N 天后」是下次该复习的时间；不传 `answer` 时等价旧行为）；新增 `question_answer()` / `judge_choice()` 判客观对错；`/api/review/intervals` 接受 `answer=right|wrong` 并带出 `s.ans_streak`；`_apply_grade` 判对错、读旧连击、调 `sm2.grade_state(..., answer=answer, streak=prev_streak)`，`srs` 更新补 `ans_streak`，`/api/grade` 响应回传新间隔字段。
- 存储与迁移：`tools/migration/migrate_v2.py` 建表、`ensure_tables` 的 `cloud_srs` 定义补 `ans_streak INTEGER DEFAULT 0`，并 `ALTER TABLE cloud_srs ADD COLUMN ans_streak` 兜底老库升级；`_SRS_SNAP`、快照 / 云同步读写、`purge_untouched_progress`、导出导入全部带上 `ans_streak`；改评撤回（`grade_undo`）随快照一起回滚。
- 前端实时刷新：`static/app.js` 新增 `refreshReviewIntervals(S, c, 'right' | 'wrong')`，`doReveal` 在看答案前先按选项对错拉取四档天数并写回 `c.review_intervals`，再重绘选项与四档按钮——选完选项第一眼看到的就是奖惩后的天数，不必等评分；四档天数包在 `<span class="due" data-due="N">` 里，`doGrade` 改用 `gr.due_days`；评分说明文案改为「做对拉长间隔，做错缩短间隔，没做则间隔不变」。
- 今日复习数口径顺带修正：`api_review_plan.today_n` 补 `AND IFNULL(date(last_review),'')<>?` 排除今天已复习的题，与 `/api/next?mode=review` 取题池同口径，总览「今日待复习」不再把刚复习完的题算进去。

##### 去掉「这题没做」按钮

- 复习答题页在「直接看答案与解析（按 0）」旁原有一个「⏭ 这题没做（按「忘记」记入复习）」按钮，两个入口做的事高度重叠：看答案不产生作答流水，跳过则按「忘记」写一次复习记录。用户实际只用前者，后者属于冗余入口，删除。
- `static/app.js`：删除按钮 DOM 与 `#btn-skip` 的整段 `onclick` 处理器（内部走 `doGrade(1, {quiet:true})` 再 `toast('已跳过 …')`），提示文案由「点下面这行」改为「点下面的按钮」。`btn-skip` / 「这题没做」全仓已无残留引用。
- 未改动同名的其他机制：`skip:1` 字段（模考未作答标记）、「还剩 N 题没做」的进度文案、「「没做」按「忘记」记一次」的评分说明，均属于复习评分/模考的另一套语义，保留原样。

##### 答题圆角恢复

- 根因：本轮主题配色重构由 `tmp-palette-redesign/build_css.py` 重建 `style.css`，脚本里 `cut(src, ":root{\n  color-scheme:light;", "h1,h2{font-family:var(--font-sans)", "")` 把后置的「学习工作台」`:root` 块整段删掉，而圆角变量 `--radius:14px; --radius-sm:8px;` 正好只定义在该块内。删掉后圆角回落到文首历史遗留的 `--radius:5px; --radius-sm:3px;`，选项与掌握程度按钮看起来接近直角。
- 修法：把圆角收敛为**唯一一处定义**——文首 `:root` 直接写 `--radius:14px; --radius-sm:8px;`，`--radius-pill:99px` 不变，全文件不再有第二处 `--radius` 声明，避免同类删块再次踩空。
- 暗色主题不单独覆盖 radius（`git show` 核对旧版同样如此），亮暗共用同一组值，行为与重构前等价。实测计算样式：`.opt` 8px、`.grade button` 8px、`.card` 14px。
- 同步修 `tmp-palette-redesign/build_css.py` 的 `TOKENS` 常量为 14/8，防止脚本重跑再次把圆角打回 5/3。

##### 版本与测试

- 版本号沿用 `shixizhi-1.0.0-preview.20261218b`（`20261218b` 此前未上线过，公告并入同版而不另升 `20261218c`）：`static/index.html` 4 处版本串（含 `kg-app-ver` meta 与 3 处 `?v=`）、`static/app.js` 的 `APP_VER`、`server.py` 的 `APP_RELEASE_NOTES`、`tests/test_trend_module.py` 的 `EXPECTED_VER`、`tests/test_qbank_material_fix.py` 的版本断言。
- `tests/test_trend_module.py::test_release_notes_describe_current_build` 由「恰好 4 行 + 固定关键词」改写为结构式校验：行数 2–5、每行前缀属「新增/优化/修复」、本次必须同时出现「优化：」与「修复：」、必含「这题没做」「圆角」「答对+间隔」「答错」「不变」「连续答对/连击」、末行固定为「刷新页面即可生效。」、正文不得出现 `server.py` / `app.js` / `style.css`，且公告原文必须逐字出现在本文件中。
- `tests/test_sm2_intervals.py` 由 6 项扩展到 22 项：新增带符号连击 `ans_streak`（累加 / 翻转 / None 不动 / `grade_state` 回传）、倍率表逐档（答对 1.25→1.15→1.08→1.05、答错 0.60→0.50、None 恒 1.0）、A 方案不变量（`interval` 与选项对错无关、答对拉长 `due`、答错缩短并收回 `interval` 且不超过原间隔、ease 惩罚只在低档）、封顶与下限（365 天封顶、`due_days >= 1` 穷举）。
- `tests/test_p2_runtime.py::GradeConfirmationTest` 的 `doGrade` 夹具补 `revAnsweredRight` 桩（评分失败重试用例只测确认流程，不关心客观对错）。

## re1.2.0 — 2026-12-18

### 追加（构建号 shixizhi-1.0.0-preview.20261217h）：各模块正确率趋势改版（模块排行 + 单模块趋势、时间范围与自定义合并）

#### 更新说明（应用内公告原文）

```
新增：各模块正确率趋势改为「模块排行 + 单模块趋势图」，点击左侧模块即可切换，支持全部时间 / 本月 / 自定义日期统计，并可按日或每 2–31 天合并时间轴；
优化：排行按所选范围正确率从高到低排列，详情显示累计题量、近 7 天正确率、所选范围均值虚线与最新一次正确率气泡；
修复：中间没练的日子不再把趋势线打断，圆点大小表示当期题量，一眼看出哪几天练得多。
刷新页面即可生效。
```

#### 改动

- 卡片改为「左侧模块排行 + 右侧单模块趋势图」：排行按所选时间范围的整体正确率（Σc/Σn）从高到低排列，无作答模块沉底并显示「—」；点击模块切换右侧详情。
- 右上角新增两组控件：统计范围「全部 / 本月 / 自定义」与合并粒度「按日 / 3 天 / 7 天 / 自定义」；自定义范围提供起止日期选择，自定义粒度可填每 2–31 天合并为一期。范围与粒度记在 `localStorage`（`kg_trend_range` / `kg_trend_from` / `kg_trend_to` / `kg_trend_gran` / `kg_trend_gran_n`），切换只做本地切片与分桶，零请求。
- 接口 `/api/stats/module-trend` 去掉固定近 30 天窗口：改为返回该用户最早一次有效作答日到今天（约 10 年上限保护）的全量日粒度数据，前端本地切片，口径与首答正确率完全同源。
- 图表：平滑折线 + 面积 + 所选范围均值虚线（标注「均值 xx%」）+ 末个有效点气泡（最新值）+ 题量圆点（圆点随当期题量增大）；无作答的日期不再打断趋势线；超过 45 个时间点时只标末点与悬停点；悬停/触控/键盘读图与读屏播报、sr-only 数据表同步更新。
- 同步版本号 `20261217g → 20261217h` 与测试。

## re1.2.0 — 2026-12-17

### 追加（构建号 shixizhi-1.0.0-preview.20261217g）：学习时长悬浮窗全透明紧凑版与开关

#### 更新说明（应用内公告原文）

```
新增：学习时长悬浮窗改为全透明两行小字，上行为「已学 xxmin」，下行按当前做题 / 复习 / 看解析切换彩色圆点与分钟时长，可在「设置 → 外观」开启或关闭；
优化：悬浮窗支持按住拖动到任意位置，默认停在页面右侧偏上的不易误触处，位置会自动记住；
修复：悬浮窗不再遮挡底部导航、答题按钮与右下角画笔钮。
刷新页面即可生效。
```

#### 改动

- 悬浮窗由「胶囊 + 折叠面板」改为两行小条（约 61 × 29px）：时间统一为分钟（`xxmin`，向下取整），总时间不再显示秒；上行「已学」总时长无圆点、不显秒，下行按 `stCurrentKind()` 切换当前任务的时长与圆点颜色（做题橙、复习蓝、看解析绿），不计时时圆点变灰。
- 全透明背景：去掉卡片底色、边框、悬停底色与背景模糊，仅保留文字纸色光晕与可读性对比。
- 可拖动：按住拖动带 4px 起步阈值，限制在视口内，位置记在 `localStorage['kg_study_float_pos']`，窗口缩放自动收回可视区，方向键每次移动 10px；默认位置桌面右侧 26dvh、手机右侧距顶 68px（避开拇指、底部导航与右下画笔钮）。
- 设置 → 外观新增「学习时长悬浮窗」开关（`kg_float_on`，默认开启），并随偏好同步到账号（`/api/prefs` 的 `floatOn` 字段）。

## re1.2.0 — 2026-12-17

### 追加（构建号 shixizhi-1.0.0-preview.20261217d）：解析计时修正与学习时长悬浮窗

#### 更新说明（应用内公告原文）

```
新增：新增很小的学习时长悬浮窗，实时显示今日学习总时长，点开可看做题 / 看解析 / 复习分段；
优化：只在实际做题与回看题目、解析的页面计时，停在设置类页面不再计入学习时长；
修复：从今日回溯、模考记录与练习报告里打开解析，学习时长都会正确计入「看解析」。
刷新页面即可生效。
```

- **版本号**：上一构建为 `shixizhi-1.0.0-preview.20261217c`（已提交未发布，本构建发布后覆盖它），本次顺延为 **`shixizhi-1.0.0-preview.20261217d`**。`static/index.html` 的 `kg-app-ver` 与 `?v=`、`static/app.js` 的 `APP_VER`、`tests/test_qbank_material_fix.py` 与 `tests/test_trend_module.py` 的版本断言同步；`APP_RELEASE_NOTES` 换成本段公告。
- **根因**：学习时长三段（`answer/analysis/review`）靠 `stCurrentKind()` 按 hash 与 `state.session` 猜当前界面。练习报告、逐题解析、今日回溯都是**就地渲染、不改 hash**：从今日回溯打开做题记录的解析时 hash 仍是 `#/today`（不在计时路由表里）→ 整段不计；练习/模考报告页没有 `#session-done` 标记、`#/study` 等路由又靠残留的 `state.session` 判断 → 报告与解析被计入「做题」甚至漏计；设置类配置页停在 `#/study`、`#/review` 也被当成做题/复习计时。
- **计时口径**：改为以屏幕实际渲染的界面为准。`analysisPage` 与 `renderReport` 根节点加 `data-kg-view="analysis"`（`stOnAnalysisView()` 识别，不依赖 hash）；`stOnPracticePage()` 仍以 `#qtimer` + 未交卷为准；路由回看页 `ST_ANALYSIS_ROUTES = #/detail #/browse #/kadian #/doubts #/today #/wrongbook #/favorites #/materials #/exam` 一律计 `analysis`；`#/study`、`#/review` 等配置页与实际未在学习页的时段不再计时。做题页内展开解析仍按 `S.phase === 'answer'` 计「看解析」，复习未揭晓前计「复习」。
- **悬浮窗**：挂载在 `body` 的 `#kg-study-float`（不随 `app.innerHTML` 重绘），右下角小胶囊只显示「今日 + 实时总时长」（已确认 `ST.todayMs` + 本机未上报增量，秒级刷新）；点一下展开 178px 小面板显示 做题 / 看解析 / 复习 分段与当前状态（正在计时·做题/看解析/复习、已暂停、切到后台、当前页面不计时），再点或 Esc 收起；`stPrime()` 进页面先取一次 `/api/study-time {ms:0}` 校准（用 `ST.syncSeq` 防晚到的旧响应覆盖新数）；`VIEWAS` 代看时隐藏。窄屏答题页因右下角有画笔悬浮钮，胶囊自动挪到左下角、面板向右上展开；其余窄屏抬到 `#mobile-nav` 上方。仅 `app.js` 追加逻辑与 `style.css` 末尾追加规则，未动服务端口径与表结构。
- **验证**：`node --check static/app.js`、`py_compile server.py`、`git diff --check` 通过；用 Node + 轻量 DOM 桩验证 `stCurrentKind/stShouldRun` 对 `#today` 解析页、报告页、练习页三阶段、配置页与 `VIEWAS` 的判定，以及 `stLive/stFmtClock` 增量显示；全量 `python -m unittest discover -s tests` 结果见交付说明（唯一基线失败为 `tests/test_viewas_accuracy.py::AccuracyQueryTest::test_real_accuracy_queries_and_aggregation_semantics`，改动前即红）。未启动 server，`data/` 未产生文件。

### 追加（构建号 shixizhi-1.0.0-preview.20261217c）：总览趋势卡改为各模块正确率趋势

#### 更新说明（应用内公告原文）

```
新增：主页新增「各模块正确率趋势」折线图，按判断推理、言语理解与表达、数量关系、资料分析、常识判断、政治理论六个模块，展示近 30 天每日正确率（首答口径，按已判分题数加权），Y 轴固定 0–100%；可切换按 1 天 / 3 天 / 一周为节点查看，悬停、点按或用键盘方向键可看每个时间点的正确率与「答对/已判分」样本量。
刷新页面即可生效。
```

- **版本号**：上一构建为 `shixizhi-1.0.0-preview.20261217b`（未发布线上），本次顺延为 **`shixizhi-1.0.0-preview.20261217c`**。`static/index.html` 的 `kg-app-ver` 与 3 处 `?v=`、`static/app.js` 的 `APP_VER`、`tests/test_qbank_material_fix.py` 的版本断言同步；`APP_RELEASE_NOTES` 换成本段公告。
- **根因**：上一构建（`20261217b`，仅本地、未发布）把总览趋势卡的指标做成「每日做题量（题）」，用户明确纠正要的是**正确率（%）**。本次指标改为正确率，并与主页顶部「各模块正确率」（`/api/accuracy/summary`）**同一首答口径**，量纲同为单位 %；差别只在显示精度——顶部沿用既有取整（`76%`），趋势卡用 1 位小数（`76.5%`）。卡片位置、配色、位置骨架、三档粒度、切档零请求、无障碍模型全部沿用，只换指标与口径。
- **接口**：`GET /api/stats/module-trend?days=30&token=…[&as=…]` 路径、`need_uid`、`VIEWAS_READ_ALLOW` 白名单不变；响应 `{from, to, dates[30], modules[6], excluded}`，`modules[i] = {m, n, c, counts[30], hits[30]}`——`counts` 每日**已判分题数**（分母）、`hits` 每日**答对题数**（分子）、`n = Σcounts`、`c = Σhits`；**删除 `total`、不返回 `acc`**（小数只在客户端算一次，避免 Python `round` 的 half-even 与 JS `Math.round` 的 half-up 差 0.1）。恒 6 项按 `TREND_MODULES` 顺序（不随数值排名变动）。
- **首答口径**（与 `/api/accuracy/summary` 同源）：先全局 `ROW_NUMBER() OVER (PARTITION BY it.qid ORDER BY IFNULL(it.graded_at, gp.started), it.gid)` 取 `rn=1` 的非复习非模考有效作答（`IFNULL(gp.mode,'') NOT IN ('review','exam')`、`graded_at IS NOT NULL`、`IFNULL(dropped,0)=0`、`TRIM(choice)`/`TRIM(answer)` 均非空），**窗口过滤只在 CTE 外层**（`date(a.d) BETWEEN ? AND ?`）——窗口外已首答的旧题，窗口内重做不再算首答、也不落进窗口；模考 `mode='exam'` 逐行全计不去重，归日 `date(COALESCE(NULLIF(answered_at,''), graded_at))`；`ok = CASE WHEN UPPER(TRIM(choice)) = UPPER(TRIM(answer)) THEN 1 ELSE 0 END`（不用 `it.correct`）；模块 `TRIM(IFNULL(q.module,''))`，**必须 `LEFT JOIN qdb.questions`**（缺题的行要能被 `excluded` 数到，`INNER JOIN` 会整行丢）；未知/空/缺题模块只累加 `excluded`（仅诊断）；不含 `review` 组、不查 `srs`/旧 `reviews`（故 Σn 可能小于热力图当日题数，属预期）。`days` 仍钳制 7–90、默认 30，日期基准取 `server.today()` 不用 SQLite `date('now')`。
- **前端数值**：唯一入口 `trendPct(c, n)`（`n<=0 → null`；`c<=0 → '0%'`；`c>=n → '100%'`；其余 `Math.round(c*1000/n)/10` 并夹 0.1–99.9，整数省略 `.0`）——tooltip 主值 / 图例 / 读屏播报 / sr 表 / svg 摘要共用；桶值 `vals[i] = Σn>0 ? {c:Σhits, n:Σcounts} : null`（**题数加权**，不是每日百分比的算术平均；**null 只由 Σn=0 判定**）；整卡空态 = 所有模块 `n === 0`，全 0% 是正常有数据态。`trendValid` 严格校验 30 个递增日期 / 六模块顺序名 / 非负整数 / `hits<=counts` / `n=Σcounts` / `c=Σhits`，旧 `{total, counts}` 形状拒收（直接进错误态）。
- **视觉**：Y 轴恒 **0–100%**，恒 5 条水平网格 `0% / 25% / 50% / 75% / 100%`，`Y(v) = y1 − v/100 × (y1 − y0)`，`PL` 固定 `38`（删除 `trendNiceStep` / `yMax` 自适应量程 / `maxV===0` 空分支 / 「0 值非末点不跳点」规则）；加载态与空态改画**同一副固定坐标系**（带 `0%–100%` 刻度，与有数据态逐像素一致，切档/出入态不跳量程）。`0%` 是有效值：照常出点、贴基线 `y1`；`N ≤ 12` 每非空点 `r=2.4`、末点 `r=3.2`；`N > 12` 只画末点 **+ 孤立点**（左右邻桶均 null / 越界）`r=3.2`（否则隔几天才做一次的模块在 1 天档整段隐形），单点不画 path 只出点；悬停桶内该模块点升到 `r=3.4`；整模块 Σn=0 → 不画线不出点。tooltip 改 **4 列**（色点 / 模块名 / 主值正确率 / 次值 `对/总`），`min-width:208px`，第 3/4 列定宽 `2.9333rem` / `2.8rem`、`em` 新增 `font-size:.7333rem`、`b` 去掉 `padding-inline-start:12px` 改 `text-align:right`（rem 随 App 字号缩放不溢出）；无数据行主值 `—` + 次值留空 + `.is-null`。图例值 = 30 天整体 `trendPct(c, n)`，`n=0` → `—` + `.is-null`（不再产 `.is-empty`）；`.viz-tip` 之外 `.viz-*` / `--viz-cat-1..6` 亮暗两套 / `.seg.seg-sm` 原规则未动。
- **交互 / 无障碍**：切档零请求（仍只在客户端重分桶，`1 天 30 桶 / 3 天 10 桶 / 一周 5 桶`）、`localStorage['kg_trend_gran']` 档位记忆、鼠标 / 触控 sticky 与 scrub / 键盘 `← → Home End Esc`、单 tab stop、`ResizeObserver`、401 与代看失效静默全部保留；文案与读屏换正确率版：标题「各模块正确率趋势」、副标题「近 30 天 · 单位：%」、加载「正在统计各模块正确率…」、空「近 30 天还没有作答记录」、错误「暂时无法加载正确率趋势。」+ 重试（只重取一次接口）、`#viz-plot` aria-label「各模块正确率趋势折线图（1 天，30 个时间点）。按左右方向键逐桶查看，Esc 收起提示。」、图例 `aria-label="图例（近 30 天整体正确率）"`；`trendLiveText` 逐项读 `10月1日：判断推理 66.7%（2/3 题），言语理解与表达 无数据，…。`，整桶全 null 读 `各模块均无作答记录。`，全 0% 照常逐项读 `0%（0/3 题）`；sr 表 caption 改「近 30 天各模块每日正确率（首答口径；答对/已判分）」，单元格 `66.7%（2/3）` / `—`，合计行 = 30 天整体。
- **上一构建说明**：`20261217b` 的「各模块做题量趋势」从未上线（仅本地提交），本构建整体替换其指标与文案，线上不存在做题量版趋势卡。
- **验证**：`node --check static/app.js`、`python -m py_compile server.py`、`git diff --check` 通过；`tests/test_trend_module.py` 按新口径整体重写（33 项：静态契约 8 + 接口口径 10 + 前端纯函数 15），`python -m unittest tests.test_trend_module -v` 全绿；`python -m unittest discover -s tests` 结果见提交说明（唯一基线失败 `tests/test_viewas_accuracy.py::AccuracyQueryTest::test_real_accuracy_queries_and_aggregation_semantics` 与本次无关，该用例自 `/api/accuracy/v2` 重构后即未同步）。未启动 server、`data/` 未产生任何文件。

### 追加（构建号 shixizhi-1.0.0-preview.20261217b）：主页新增各模块做题量趋势折线图

#### 更新说明（应用内公告原文）

```
新增：主页新增「各模块做题量趋势」折线图，按判断推理、言语理解与表达、数量关系、资料分析、常识判断、政治理论六个模块展示近 30 天做题量；可切换按 1 天 / 3 天 / 一周为节点查看，悬停、点按或用键盘方向键可看每个时间点的具体题数。
刷新页面即可生效。
```

- **版本号**：上一构建为 `shixizhi-1.0.0-preview.20261217a`，本次顺延为 **`shixizhi-1.0.0-preview.20261217b`**。`static/index.html` 的 `kg-app-ver` 与 3 处 `?v=`、`static/app.js` 的 `APP_VER`、`tests/test_qbank_material_fix.py` 的版本断言同步；`APP_RELEASE_NOTES` 换成本段公告。
- **接口**：新增 `GET /api/stats/module-trend?days=30`（`api()` 里独立分支，不并入 `/api/stats` 大 handler；路径已加入 `VIEWAS_READ_ALLOW`，陪伴者代看可读）。响应 `from / to / dates[30] / modules[{m,total,counts[30]}] / excluded`：模块恒 6 项、顺序固定为 `TREND_MODULES`（判断推理 → 言语理解与表达 → 数量关系 → 资料分析 → 常识判断 → 政治理论，即配色绑定顺序，不随题量排名变动）；`total === Σ counts`、`counts` 为非负整数、不返回 null；`days` 钳制 7–90 默认 30，窗口日期以 `server.today()` 为基准（不用 SQLite `date('now')`）。口径与 `done_by_day` 的 practice_items 分支逐条一致：一次判分算一题、`dropped=1` 不计、exam 组必须已选选项、exam 归日优先 `answered_at`（空则退回 `graded_at`）、不查旧 `reviews`；模块只认 `qdb.questions.module` 精确匹配六名，未知/空模块计入 `excluded`（仅诊断，界面不展示）。
- **卡片与分桶**：总览 `.folio-workgrid` 末尾新增整行卡片 `section.folio-trend`（标题「各模块做题量趋势」、副标题「近 30 天 · 单位：题」、复用 `.seg` 只加 `.seg-sm` 尺寸修饰符的三键 1 天 / 3 天 / 一周）。窗口固定 30 天、三档同一窗口；数据只取一次（单独 Promise，不 await 进 `Promise.all`，接口挂了只让这张卡进错误态），切档在前端 `trendBuckets()` 本地重分桶、**零请求**：30 / 10 / 5 桶，从今天往回对齐（不足一桶的短桶放最旧端，末桶恒以今天收尾，最近一周恒为满桶）；图例数值恒取服务端 `total`，三档不变。
- **图形**：SVG 按 `#viz-plot` 实测宽度 1:1 绘制（`viewBox` 宽高 = 实际像素，不靠固定 viewBox 缩放），宽档 H=220 / 5 个 X 标签、容器 < 620 进窄档 H=176 / 3 个标签——11px 刻度在手机上不被缩小；2px 折线直连（不做样条）、Y 轴恒从 0 起按整数 nice step 取整、6 条线颜色绑模块（新增 `--viz-cat-1..6` 亮/暗两套字面 oklch token，不随调色板变化）；桶数 > 12 只标末点、≤ 12 逐桶标点、0 值贴基线参与连线、`null` 断线、整模块零活跃不画线且图例淡化（数值仍显示 `0`）。图例只读不可点，卡片纯只读不跳转。
- **三态与交互**：加载（空坐标系 + 「正在统计各模块做题量…」）、空（仅 y=0 基线 + 「近 30 天还没有做题记录」，图例保留 6 项全 0 不淡化）、错误（左对齐「暂时无法加载做题量趋势。」+ 重试，分段与图例隐藏）；401 / 代看失效静默，不渲染错误也不播报。鼠标（按桶取最近索引 + 竖线 + tooltip，`top` 恒 14px、贴边翻左并夹边，点击不产生 tooltip）、触控（按下即 sticky、按住横拖 scrub、再点同桶或点图外任意处收起、`pointercancel` 收起、`touch-action:pan-y` 不抢纵向滚动）、键盘（`#viz-plot` 单 tab stop，`← / → / Home / End / Esc`，`:focus-visible` 进入自动读末桶，失焦收起）；`ResizeObserver` 观察 `#viz-plot`，宽度变化按新宽度重绘并保留激活桶与 tooltip 位置，视图已替换时自摘观察者；档位记忆 `localStorage['kg_trend_gran']`（非法值回退 1 天）。
- **无障碍**：`#viz-plot` 仅在「有数据」态具备 `role="group" tabindex="0"` 与含档位 / 时间点数的 aria-label；`svg[role=img]` 带「近 30 天各模块做题量，共 N 题。…」摘要；`#viz-trend-live`（role=status）按单桶 / 聚合桶 / 全 0 三种格式逐桶播报，鼠标移动不播报；`#viz-trend-table` 为 30 天 × 7 列 sr-only 数据表（含合计行，切档不重写）；tooltip `aria-hidden`。`.viz-tip` 字号 `.8rem`、标题 `.7667rem`（随 App 字号缩放），`(pointer:coarse)` 下分段按钮与重试按钮加高到 44px；图内小字与占位文案显式 `text-shadow:none`，不被 `.dash.folio` 的字影糊脏；`.seg` 原规则未改，答题页样式零变化。
- **验证**：`node --check static/app.js`、`py_compile server.py`、`git diff --check` 通过；`python -m unittest discover -s tests` 共 152 项、151 通过（唯一失败 `test_viewas_accuracy.AccuracyQueryTest.test_real_accuracy_queries_and_aggregation_semantics` 在改动前即失败：该用例按 AST 统计 `/api/accuracy/v2` 分支内 `q_all` 字符串常量应为 2 个，而现状为 3 个，与本次改动无关），其中新增 `tests/test_trend_module.py` 25 项（接口口径内存 sqlite 夹具 + 前端纯函数 node 断言 + 静态契约）。另用 headless Chrome 对真实 `style.css` 与 `bindTrendCard` 驱动 74 项交互断言全部通过（鼠标 / 触控 / 键盘 / 切档零请求 / Resize / 三态 / 401 静默），量得 1180 视口 svg 1048×220（1:1、11px 真实像素、无横向溢出）、390 视口 svg 340×176 且只有 3 个 X 标签、360 视口 tooltip 不出绘图区。

### 追加（构建号 shixizhi-1.0.0-preview.20261217a）：模考解析题号条改为单行滑动

#### 更新说明（应用内公告原文）

```
优化：模考看解析时，上方的题号区改为单行滑动，当前题自动居中，题目再多也不占满屏幕；点「展开」仍可查看全部题号。
刷新页面即可生效。
```

- **版本号**：上一构建为 `shixizhi-1.0.0-preview.20261216m`，本次顺延为 **`shixizhi-1.0.0-preview.20261217a`**。`static/index.html` 的 `kg-app-ver` 与 3 处 `?v=`、`static/app.js` 的 `APP_VER`、`tests/test_qbank_material_fix.py` 的版本断言同步；`APP_RELEASE_NOTES` 换成本段公告。
- **根因**：解析页（`analysisPage`）的题号区 `.rp-dots.compact` 沿用 `flex-wrap: wrap` 的网格排布，130 题的整卷模考在手机竖屏上要占 13 行、近半屏；看解析需要向下滑很久才露出题目。
- **改动**：`app.js` 给题号区套一层 `.ra-nav` 容器，默认 `flex-wrap:nowrap + overflow-x:auto` 单行横向滑动，隐藏滚动条；渲染后把当前题的题号滚到可视区中间（只改容器 `scrollLeft`，不改变整页位置）；列表超过 12 题时右侧出现「展开 / 收起」按钮，可切回整页矩阵总览；桌面端鼠标滚轮在题号条上转为横向滚动（滑到两端后把滚动还给页面）。展开状态记在 `state.raDotsOpen`，回到报告页自动恢复单行。`style.css` 新增 `.ra-nav / .ra-dots-toggle` 规则及窄屏高度对齐。报告页「答题卡」的 `.rp-dots`（非 compact）不受影响，仍为换行网格。
- **验证**：`node --check static/app.js`、`git diff --check` 通过；用 Chromium 无头截图对比 390×844 竖屏下 130 题解析页改动前后的首屏，确认题号区只剩一行、当前题居中、题目卡片首屏可见。

## re1.2.0 — 2026-12-16

### 追加（构建号 shixizhi-1.0.0-preview.20261216m）：第三十七季模考粉笔解析补全

#### 更新说明（应用内公告原文）

```
新增：2026 下半年省考第三十七季行测模考大赛（通用卷）已补充粉笔官方解析与全站正确率；
刷新页面即可生效。
```

- **版本号**：上一构建为 `shixizhi-1.0.0-preview.20261216l`，本次顺延为 **`shixizhi-1.0.0-preview.20261216m`**。`static/index.html` 的 `kg-app-ver` 与 3 处 `?v=`、`static/app.js` 的 `APP_VER`、`tests/test_qbank_material_fix.py` 的版本断言同步；`APP_RELEASE_NOTES` 换成本段公告。
- **题库数据**：2026 下半年省考第三十七季行测模考大赛（通用卷）130 题（`qid` 19890189–19890318，对应 `questions.id` 93057–93186）写入粉笔官方答案、全站正确率与逐题解析（`fb_answer / fb_rate / fb_analysis / fb_at` 均 130/130）。解析正文引用配图 6 张（Q069、Q070、Q071、Q075、Q076、Q077，`90-图片/解析图/fb-2026s37-*.png`），沿用既有的 `fbTextHtml` 白名单渲染，未改前端逻辑。写库前后全库行数均 28,287、`PRAGMA integrity_check=ok`，`fb_wrong / fb_mine / fb_changed` 未写（保持 NULL），`answer/options` 未动。
- **采集与校对**：Q084、Q086、Q111–Q130 共 22 题单屏解析超出一屏，经模拟器滚动补拍与复核重拍后拼接抽取，答案/正确率/解析与界面一致。130 篇定稿经 `proofread_qc --figs` 零 ERROR；经两个 ginka key 的 AI 交叉复核 130/130 题，采纳修正 Q118 两处分母笔误（5480→5484、6180→6181），其余疑点为原图原文或已在前轮处置。
- **验证**：`py_compile server.py`、`node --check static/app.js`、`git diff --check` 通过；发布前生产全库快照 `D:/kaogong-backups/users-20261216-232804-15cade-manual.db` 已下载并校验 `integrity_check=ok`（4,726,784 字节；账号 2 个、srs 2025、reviews 3201、notes 12）。

### 追加（构建号 shixizhi-1.0.0-preview.20261216l）：粉笔解析补全与第一季模考答案校正

#### 更新说明（应用内公告原文）

```
新增：2027 上半年省考第一季、第二季行测模考大赛已补充粉笔官方解析、全站正确率与解析配图；
修复：2027 上半年省考第一季 5 道模考题的参考答案已按粉笔官方答案更正。
刷新页面即可生效。
```

- **版本号**：上一构建为 `shixizhi-1.0.0-preview.20261216k`，本次顺延为 **`shixizhi-1.0.0-preview.20261216l`**。`static/index.html` 的 `kg-app-ver` 与 3 处 `?v=`、`static/app.js` 的 `APP_VER`、`tests/test_qbank_material_fix.py` 的版本断言同步；`APP_RELEASE_NOTES` 换成本段公告。
- **题库数据**：2027 上半年省考第一季、第二季行测模考大赛（通用卷）各 130 题写入粉笔官方答案、全站正确率与逐题解析（两卷均 130/130，`fb_answer / fb_rate / fb_analysis / fb_at`）。解析正文中的配图以白名单标记 `[[图:解析图/xxx.png]]` 引用，共 13 张（第二季 7 张、第一季 6 张，位于 `90-图片/解析图/fb-2027s1-*.png`、`fb-2027s2-*.png`）。两卷写库前后全库行数不变（28,287），其余表逐表哈希一致，`PRAGMA integrity_check=ok`。
- **第一季答案校正（本次体检发现并修复）**：第一季原答案来自导入期 AI 推演，其中 5 题与粉笔官方答案不一致，且此前只写了 `fb_*` 列、未同步判分用的 `answer`，会导致用户按旧答案被判分、解析却指向另一选项。逐题核对选项内容与粉笔解析后校正：19889835 A→C（欲速则不达）、19889872 C→D（二月份的星期四）、19889881 A→B（图形对称性）、19889883 D→B（立体拼合）、19889901 B→A（迈步：走路）。`answer` 与 `options[].is_answer` 同步为官方答案并置 `fb_changed='1'`；原 `analysis` / `ai_json` 保留，页面按第二季既有口径提示「题库原答案已按粉笔官方答案校正；下方 AI 解析为校正前推演，仅供参考」。校正后两卷 260 题的 `answer`、选项标记、粉笔答案、解析结论全部一致。
- **前端**：新增 `fbTextHtml()`，先整体转义粉笔解析文本，再仅将白名单内的 `[[图:解析图/文件名.(png|jpg|webp)]]` 还原为 `<figure class="fb-fig"><img loading="lazy"></figure>`；`style.css` 增加 `.fb-fig` 居中、白底、边框与暗色处理。
- **验证**：`py_compile server.py`、`node --check static/app.js`、`git diff --check` 通过；`unittest` 127 项 126 通过，唯一失败 `test_viewas_accuracy.AccuracyQueryTest.test_real_accuracy_queries_and_aggregation_semantics` 为既有源码正则失配（该用例自 11-30 未随 `/api/accuracy/v2` 重构更新，与本次改动无关）。发布前生产快照 `D:/kaogong-backups/users-20261216-210545-d93b3f-manual.db` 已校验 `integrity_check=ok`，账号 2 个（huihui2000/admin、XX/student）、srs 2018、reviews 3201、notes 12。

### 追加（构建号 shixizhi-1.0.0-preview.20261216k）：篇章原文显示修复

#### 更新说明（应用内公告原文）

```
修复：部分篇章阅读题未显示原文材料的问题。
刷新页面即可生效。
```

- **版本号**：上一构建为 `shixizhi-1.0.0-preview.20261216j`，本次顺延为 **`shixizhi-1.0.0-preview.20261216k`**。`static/index.html` 的 `kg-app-ver` 与 3 处 `?v=`、`static/app.js` 的 `APP_VER`、`tests/test_qbank_material_fix.py` 的版本断言同步。
- **根因**：`material_visible()` 的启发式隐藏规则把部分真篇章题的原文藏掉。一是题干写圈号段号「第④段」时，旧正则只认汉字/阿拉伯数字段号，且篇章问法不认「观点 / 是指 / 主要讲的是 / 内容是」；二是北京 2022「祝融星」一拖五组材料无组头声明、无段落编号，自动规则无法识别。
- **修复**：`_PARA_STEM` 补圈号段号与上述问法；新增 `_MATERIAL_EXTRA_VISIBLE` 逐题放行祝融星组 4652248/4652250/4652263，不整组放大。题库原文未改动，只改展示规则。全库共 8 题恢复原文显示。
- **验证**：`py_compile server.py`、`node --check static/app.js`、`git diff --check` 通过；`tests.test_qbank_material_fix` 44 项全通过，并新增截图回归用例。发布前生产快照 `D:/kaogong-backups/users-20261216-170018-b9291e-manual.db` 已校验 `integrity_check=ok`，账号 2 个、srs 2018、reviews 3189、notes 12。

### 追加（构建号 shixizhi-1.0.0-preview.20261216j）：模考待核对与选项标记复原

#### 更新说明（应用内公告原文）

```
新增：暂无标准答案的模考作答会单独标为「待核对」，答案补齐后可重新核分并查看报告；
优化：模考报告与今日回溯区分「已核对」和「待核对」题，避免无答案题拉低正确率；粉笔解析中的提示文字更醒目；
修复：交卷解析中的选项标记恢复为原来的「你选 / 你的选择」显示。
刷新页面即可生效。
```

- **版本号**：上一构建为 `shixizhi-1.0.0-preview.20261216i`，本次顺延为 **`shixizhi-1.0.0-preview.20261216j`**。`static/index.html` 的 `kg-app-ver` 与 3 处 `?v=`、`static/app.js` 的 `APP_VER`、`tests/test_qbank_material_fix.py` 的版本断言同步。`APP_RELEASE_NOTES` 换成本段公告，线上首次启动会按 `APP_RELEASE_VERSION` 变化发布一次更新公告。
- **待核对模考**：无标准答案的作答只保存选择，不写判分时间、不计今日完成数/正确率，也不进入复习计划；标准答案补齐后，`/api/practice/regrade` 对完整整卷逐题复核，并更新或补写 `exam_history`。模考报告、今日回溯、模考历史增加「待核对」状态与重新核分入口。
- **选项标记复原**：移除 2026-12-16 09:39 引入的统一徽标 `pickBadge`；复习页、练习揭晓页、交卷解析分别恢复为原先的「✗ 你选」「✔ 正确」「你的选择」显示，红色错误边框与绿色正确边框保持不变。
- **解析样式**：粉笔解析的提示行 `.fb-note` 补上独立间距、警示色与字号行高，避免提示混在正文里。
- **验证**：`py_compile server.py`、`node --check static/app.js`、`git diff --check` 通过。发布前生产快照 `D:/kaogong-backups/users-20261216-160147-ca5e06-manual.db` 已校验 `integrity_check=ok`，账号 2 个、srs 2018、reviews 3158、notes 12。

### 追加（构建号 shixizhi-1.0.0-preview.20261216i）：题库新增 2026 下半年省考第三十五/三十六/三十七季模考卷 380 题（仅拆题，不含答案与解析）

#### 更新说明（应用内公告原文）

```
新增：题库新增《2026下半年省考第三十五季/第三十六季/第三十七季行测模考大赛（通用卷）》三套整卷共 380 题（125+125+130），覆盖政治理论、常识判断、言语理解与表达、数量关系、判断推理、资料分析六大模块；
新增：三套试卷已进入模拟考试的完整试卷列表，可直接开考整卷模考；本次仅完成拆题入库，答案与解析暂未配置。
刷新页面即可生效。
```

- **版本号**：上一构建为 `shixizhi-1.0.0-preview.20261216h`，本次顺延为 **`shixizhi-1.0.0-preview.20261216i`**（`static/index.html` 的 `kg-app-ver` 及 3 处 `?v=`、`static/app.js` 的 `APP_VER` 共 5 处同步）。`APP_RELEASE_NOTES` 换成上段公告，线上首次启动会按 `APP_RELEASE_VERSION` 变化发布一次更新公告。
- **题库**：`paper_import.py --file 试卷拆解/2026下半年省考第{三十五,三十六,三十七}季行测模考大赛（通用卷）/试卷.json` 新增 380 题，`papers` 3 行、`paper_items` 380 行；题库总量 27,907 → **28,287**，`max(qid)=19890318`。第三十五季 125 题（qid `19889939`–`19890063`，判断推理 71–105、资料分析 106–125）；第三十六季 125 题（qid `19890064`–`19890188`，判断推理 71–105、资料分析 106–125，该卷版式左边界与其它卷不同，拆卷时单独适配）；第三十七季 130 题（qid `19890189`–`19890318`，判断推理 71–110、资料分析 111–130）。三卷均 `year='2026'`、`region='省考'`、`source='导入试卷'`。
- **图片与材料**：三卷题目图去重后共 85 张（73 张 `q-*.png` + 12 张 `mat-*.png`），其中 81 张为新落盘（4 张与既有题库图片同哈希复用），`img_refs` 138 处引用；带图题 28/28/29 题；资料分析每卷 4 组材料 × 20 题，共 60 题带完整材料 HTML。
- **答案与解析（本次未做）**：按要求只拆试卷结构入题库，`answer`、`analysis`、`category`、`kadian` 留空，不写 `ai_json`（全库 `ai_json` 非空仍为 15,710 条，`ai-analysis.json.gz` 不变）。`paper_import.py` 的 `normalize_payload` 放宽为允许空答案（空答案时选项 `is_answer` 全为 `false`），写了非空答案仍校验必须落在选项键内。
- **不动项**：`questions` 原有 27,907 行与备份库逐列 `EXCEPT` 比对 0 差异；`kaogong.db` 仍不入 Git。
- **验证**：`paper_import.py --dry` → 三卷分别「新增 125/125/130 · 更新 0」；写库后 `PRAGMA integrity_check=ok`、新 380 行 `answer/analysis/category/kadian` 为空且 `ai_json IS NULL`、新 `img_refs` 138/138 文件存在且与题干/选项/材料 HTML 一致；`py_compile paper_import.py server.py`、`node --check static/app.js`、`git diff --check` 通过；同步刷新 `tests/test_doubtfix_20261215.py` 的题库基线（27907→28287、ai 非空保持 15710、来源分布「导入试卷 640」与 ai 列哈希），以及 `tests/test_qbank_material_fix.py` 的材料计数（7386→7446 / 4395→4455 / 4726→4786）与版本号断言。

### 追加（构建号 shixizhi-1.0.0-preview.20261216h）：题库新增《2027上半年省考第一季行测模考大赛（通用卷）》130 题（含 AI 解析）

#### 更新说明（应用内公告原文）

```
新增：题库新增《2027上半年省考第一季行测模考大赛（通用卷）》整套 130 题，覆盖政治理论、常识判断、言语理解与表达、数量关系、判断推理、资料分析六大模块，每题都配文字解析与 AI 精讲；
新增：该套试卷已进入模拟考试的完整试卷列表，可直接开考整卷模考。
刷新页面即可生效。
```

- **版本号**：上一构建为 `shixizhi-1.0.0-preview.20261216g`，本次顺延为 **`shixizhi-1.0.0-preview.20261216h`**（`static/index.html` 的 `kg-app-ver` 及 3 处 `?v=`、`static/app.js` 的 `APP_VER` 共 5 处同步）。`APP_RELEASE_NOTES` 换成上段公告，线上首次启动会按 `APP_RELEASE_VERSION` 变化发布一次更新公告。
- **题库**：`paper_import.py --file 试卷拆解/2027上半年省考第一季行测模考大赛（通用卷）/试卷.json` 新增 130 题（qid `19889809`–`19889938`，`source='导入试卷'`，`paper='2027上半年省考第一季行测模考大赛（通用卷）'`），`papers` 1 行、`paper_items` 130 行；题库总量 27,777 → **27,907**。带图题 27 道、引用题目图 28 张（`90-图片/题目图/` 下 23 张 `q-*.png` + 5 张 `mat-*.png`）；资料分析 111–130 共 4 组材料（文字含公式 1 组 + 文字＋表图 2 组 + 纯文字 1 组）。
- **答案与解析**：粉笔只导出题目、无官方答案页，公开渠道未检索到本卷答案表，130 题均由 AI 逐题作答推演（资料分析逐题手算复核，第 32 题对照《人民日报》原文，第 107 题穷举全部合法排列验证），并按题库 `ai_json` 结构（题干骨架 / 逐项判定 / 可迁移方法 / 避坑提醒 / 笔记）写入 `questions.ai_json`（`ai_model='ai-20261216-bot'`，130/130），`analysis` 同步写入文字解析（末句「故正确答案为X。」）。`ai-analysis.json.gz` 快照同步重建（15,580 → 15,710 条）。
- **自检修正**：成稿复核中修正 5 处：第 3 题（比对官方表述后定 B）、第 7 题（②“基层是城市治理体系的基本单元”应为社区，定 C）、第 32 题（由 A 改为 D）、第 76 题（逐格核色确认 A）、第 107 题（重新建模穷举，确认 A）。答案来源与抽检说明见 `试卷拆解/2027上半年省考第一季行测模考大赛（通用卷）/答案核验记录.json`。
- **不动项**：`questions` 原有 27,777 行与备份库逐列 `EXCEPT` 比对 0 差异；`.gitignore` 的 `ai-analysis.json.gz`、`data/`、`dev-data/` 未入库；`kaogong.db` 仍只走分卷/本地上传，不入 Git。
- **验证**：`paper_import.py --dry` → 新增 130 · 更新 0；写库后 `PRAGMA integrity_check=ok`、答案全部 A–D、解析非空、`ai_json` 130/130、`max(qid)=19889938`；`py_compile server.py`、`node --check static/app.js`、`git diff --check` 通过；`unittest discover -s tests -t .` 同步刷新 `tests/test_doubtfix_20261215.py` 的题库基线（27777→27907、ai 非空 15580→15710、来源分布「导入试卷 260」与 ai 列哈希），以及 `tests/test_qbank_material_fix.py` 的材料计数（7366→7386 / 4375→4395 / 4706→4726）与版本号断言。

## re1.2.0 — 2026-12-15

### 修复（构建号 shixizhi-1.0.0-preview.20261215c）：模拟考试（整套作答）暂停计时后「剩余」倒计时仍在走

#### 更新说明（应用内公告原文）

```
修复：模拟考试（整套作答）暂停计时后「剩余」倒计时仍在继续的问题，现在两者共用同一个暂停开关，暂停期间剩余时间冻结，继续后从暂停处接着倒计时。
刷新页面即可生效。
```

- **问题**：整套作答（模拟考试）时页面有两套计时——计时胶囊的「本题用时 / 累计用时」按 `cAcc + cRun` 累计，点一下就会暂停；右上角「剩余」则直接用绝对截止时间 `examDeadline - Date.now()`，点暂停后仍然照常流逝，甚至暂停期间到点也会自动交卷。两套计时各管各的暂停，看起来就是「计时停了、剩余还在跑」。
- **修复**：把模考剩余计时并入同一套暂停开关。`clockPause()` 时给模考会话记 `examPausedAt`（剩余冻结）；`clockResume()` 时把「当前时间 − examPausedAt」补回 `examDeadline` 后清零；新增 `examLeftMs()` 统一计算剩余（暂停中按 `examPausedAt` 取值）。点计时胶囊、切后台、离开答题页（暂时退出 / 返回报告）都会同时冻结两套计时并一起恢复，不再出现一边停一边走。`examPausedAt` 随快照保存和恢复，刷新 / 换设备续做也能接着原来的剩余时间。`toggleClockPause()` 后立即重算一次剩余显示；暂停中即使剩余为 0 也不触发自动交卷，恢复后再按真实截止时间判断。
- **版本号**：`shixizhi-1.0.0-preview.20261215b` → **`shixizhi-1.0.0-preview.20261215c`**（`static/index.html` 4 处引用、`static/app.js` 的 `APP_VER`），`APP_RELEASE_NOTES` 换成本次修复说明，`tests/test_qbank_material_fix.py` 的版本断言同步。
- **验证**：`node --check static/app.js`、`git diff --check`、`py_compile server.py` 通过；`unittest discover -s tests -t .` 全过（124 项）；另用 Node 抽取真实函数模拟「暂停 30 秒」场景核对：暂停期间 `examLeftMs` 不变、恢复后 `examDeadline` 顺延 30 秒、剩余时间从暂停处继续。

### 追加（构建号 shixizhi-1.0.0-preview.20261215b）：题库新增《2027上半年省考第二季行测模考大赛（通用卷）》130 题（含 AI 解析）

#### 更新说明（应用内公告原文）

```
新增：题库新增《2027上半年省考第二季行测模考大赛（通用卷）》整套 130 题，覆盖政治理论、常识判断、言语理解与表达、数量关系、判断推理、资料分析六大模块，每题都配文字解析与 AI 精讲；
新增：该套试卷已进入模拟考试的完整试卷列表，可直接开考整卷模考。
刷新页面即可生效。
```

- **版本号**：产品更名后前端版本前缀为 `shixizhi-1.0.0-preview`，上一个线上版本是 `shixizhi-1.0.0-preview.20261215a`，本次顺延为 **`shixizhi-1.0.0-preview.20261215b`**（`static/index.html` 的 `kg-app-ver` 及 3 处 `?v=`、`static/app.js` 的 `APP_VER` 共 5 处同步）。`APP_RELEASE_NOTES` 换成上段公告，线上首次启动会按 `APP_RELEASE_VERSION` 变化发布一次更新公告。
- **题库**：`paper_import.py --file 试卷拆解/2027上半年省考第二季行测模考大赛（通用卷）/试卷.json` 新增 130 题（qid `19889679`–`19889808`，`source='导入试卷'`，`paper='2027上半年省考第二季行测模考大赛（通用卷）'`），`papers` 1 行、`paper_items` 130 行；题库总量 27,647 → **27,777**。带图题 37 道、引用题目图 40 张（`90-图片/题目图/` 下 37 张 `q-*.png` + 3 张 `mat-*.png`，公式图为透明底 PNG 随仓库入库）；资料分析 111–130 共 4 组材料（文字 1 组 + 文字含公式 1 组 + 表图 2 组）。
- **答案与解析**：粉笔只导出题目、无官方答案页。资料分析 20 题采用公开复盘速查表并与逐题手算交叉核对，完全一致；其余 110 题由 AI 逐题作答并按题库 `ai_json` 结构（题干骨架 / 逐项判定 / 可迁移方法 / 避坑提醒 / 笔记）写入 `questions.ai_json`（`ai_model='ai-20261215-bot'`，130/130），`analysis` 同步写入文字解析（末句「故正确答案为X。」）。`ai-analysis.json.gz` 快照同步重建（15,450 → 15,580 条）。
- **自检修正**：成稿复核中纠正 4 处答案笔误：第 2 题（长征胜利讲话，②③ → D）、第 20 题（压缩冲程能量转化 → A）、第 21 题（84 消毒液呈碱性 → D）、第 105 题（¬R→¬P 逆否等价 → D），并重写第 90 题干扰项描述、补齐第 12/14/15/16/17/18/19/23/24/61/62/64/66/68/69 题解析过程。答案来源与抽检说明见 `试卷拆解/2027上半年省考第二季行测模考大赛（通用卷）/答案核验记录.json`。
- **不动项**：`questions` 原有 27,647 行与备份库逐列 `EXCEPT` 比对 0 差异；`.gitignore` 的 `ai-analysis.json.gz`、`data/`、`dev-data/` 未入库；`kaogong.db` 仍只走分卷/本地上传，不入 Git。
- **验证**：`paper_import.py --dry` → 新增 130 · 更新 0；写库后 `PRAGMA integrity_check=ok`、答案全部 A–D、解析非空、`ai_json` 130/130、`max(qid)=19889808`；`py_compile server.py`、`node --check static/app.js`、`git diff --check` 通过；`unittest discover -s tests -t .` 124 项全过（同步刷新 `tests/test_doubtfix_20261215.py` 的题库基线 27647→27777、ai 非空 15450→15580、来源分布加入「导入试卷 130」与 ai 列哈希，以及 `tests/test_qbank_material_fix.py` 的材料计数 7346→7366 / 4686→4706 与版本号断言）。

### 追加（构建号 re1.2.0-preview.20261215b）：全部题库每套试卷小字显示已学习 / 未学习题数

#### 更新说明（应用内公告原文）

```
新增：全部题库展开年份后，每套试卷下方用小字显示已学习 / 未学习题数，年份行同步汇总；模拟考试习题的完整试卷卡片也显示同样的进度；
新增：模拟考试习题的完整试卷卡片上可直接锁定或解除锁定，锁定后整套试卷不再进入日常练习；
优化：陪伴圈收到的推题改为先作答再显示答案与解析；暗色模式下答对/答错的选项改用深色底与高对比文字；
修复：复习计划里题库已不存在的残留进度不再计入待复习，已丢弃的题也不会再出现在续做进度里。
刷新页面即可生效。
```

- **口径**：已学习 = `srs` 中 `status!='new'`、题目仍在 `qdb.questions` 且未被 `discarded` 的题数，与 `/api/stats` 的 `learned` 使用同一个 `srs_live()` 口径；未学习 = 可学题数（`items`，缺省回退 `total`）− 已学习，结果钳制在 0..items。同一道题出现在多套导入卷时（如 2026 国考副省级 / 地市级 / 行政执法卷共用题目），每套卷各自计入该题，因此各卷 `learned` 之和可能大于 `/api/stats` 的全局去重 `learned`，这是按卷统计的预期语义。
- **后端**：`server.py` 新增 `paper_learned_counts(uid)`——两条聚合 SQL 分别按 `qdb.paper_items.paper_id`（导入卷）与 `qdb.questions.paper`（内置卷）统计有效已学题数；`exam_paper_list(..., uid="")` 每行新增 `learned` / `unlearned` 字段（导入卷与内置卷同名时优先取导入清单口径，仅导入卷走 `paper_items`）；`/api/exam/papers` 传入 `need_uid(token)`，代看视角自动统计被查看账号，未传 uid 的内部调用保持 `learned=0` 兼容。`APP_RELEASE_NOTES` 顶部加入本次公告行。
- **前端**：`static/app.js` 新增 `paperStudyCounts` / `paperStudyHtml`；`bankYearHtml` 在每套试卷行的题量说明下方追加 `<small class="bank-paper-study">已学习 N 题 · 未学习 M 题</small>`，年份行汇总同步显示筛选后各卷之和（随「完整 / 不完整 / 全部」筛选变化）；`viewPapers` 的完整试卷卡片也显示同样一行；旧版服务端未返回 `learned` 时返回空串，不误报成 0；`bankHubHtml` 面板说明更新。`static/style.css` 为 `.bank-paper-study` / `.paper-study-line` 补数字等宽与加粗；版本升至 `re1.2.0-preview.20261215b`（`static/index.html` 4 处引用与 `static/app.js` 的 `APP_VER` 同步）。
- **验证**：
  - 单测：`PYTHONUTF8=1 python -m unittest tests.test_p2_runtime tests.test_sm2_intervals tests.test_viewas_accuracy` → 52 个测试全部通过。新增 `PaperStudyProgressTest` 3 条：`srs_live` 口径聚合（排除 `new`、`discarded`、孤儿 qid 并区分账号）、`exam_paper_list` 对同名导入卷 / 内置卷 / 仅导入卷返回 `learned`/`unlearned`、Node 运行 `bankYearHtml` 校验试卷行小字、年份汇总、筛选联动、边界值与旧接口无 `learned` 不渲染，并断言 `viewPapers` 卡片接入 `paperStudyHtml`。
  - 隔离冒烟（临时目录 `KAOGONG_USER_DB` + 随机端口启动真实 `server.py`，未触碰 `dev-data/`、`data/` 与题库文件）：临时账号注册后 `/api/exam/papers` 返回 329 行全部 `learned=0`、`unlearned=items`；向临时用户库注入真实进度（含 `discarded` 题与孤儿 qid）后逐卷核对 329 行均等于「该卷题目 ∩ 有效已学题」期望（2026 国考副省级 2/135、地市级 2/130、行政执法卷 2/130、天津市选调内置卷 1/142），`/api/stats` 的 `learned=3` 且排除了丢弃题与孤儿进度；`type=guokao` 返回 29 行均带字段并符合过滤；第二账号全部为 0；无 token 返回 401；`index.html` / `app.js` / `sw.js` 均为 `20261215b`；`/api/announcement` 含新公告。结束后服务已停止、临时目录已删除。
  - 未做真实浏览器可视化实测；前端渲染逻辑以上述 Node 单测覆盖，页面实际观感需在浏览器中确认。

### 追加（构建号 re1.2.0-preview.20261215a）：暗色错题配色、试卷锁定迁移、复习残留与陪伴者推题

#### 更新说明（应用内公告原文）

```
新增：模拟考试习题的完整试卷卡片上可直接锁定或解除锁定，锁定后整套试卷不再进入日常练习；
优化：陪伴圈收到的推题改为先作答再显示答案与解析；暗色模式下答对/答错的选项改用深色底与高对比文字；
修复：复习计划里题库已不存在的残留进度不再计入待复习，已丢弃的题也不会再出现在续做进度里。
刷新页面即可生效。
```

- **修复 1 · 暗色错题选项看不清**：错题解析的「你的选择」整块沿用日间浅粉底（`.opt.wrong` 写死 `oklch(96% ...)`）却配暗色主题的近白正文，文字几乎消失；`.opt.correct` 同类问题。此前只有 `.answer-sheet` 白色卷面内的暗色覆盖，解析页 / 错题回看用的是普通 `.opts`。补 `html[data-theme="dark"] .opt.correct/.wrong` 深色底 + 亮色描边，并给 `.tag.new/.learning/.review/.vbadge`、`.qtool.on`、`.mat-missing` 补暗色变体。验证：真实样式探针渲染并读计算样式——错题底 `oklch(0.29 0.045 27)` / 字 `rgb(237,241,232)`、正确项底 `oklch(0.28 0.035 152)`，截图确认对比清晰。
- **新增 2 · 锁定试卷入口挪到「模拟考试习题」的完整试卷**：原来锁按钮挂在「全部题库」的年份列表里（混着不完整卷）。现在从 `bankYearHtml`/`bindPaperYearFilter` 移除锁定工具，在 `viewPapers`（只列完整试卷）每张卷卡上放锁 / 解锁按钮 + 顶部「已锁定 N 套 / 全部解除」，仅管理员可操作，普通账号看到锁标记。后端 `paper_lock_filter` 语义不变——已用于日常新题 / 智能复习补题 / 丢弃补题，锁定后正常练习抽不到这套卷的题。验证：本地服务管理员调 `/api/admin/paper/lock` → `/api/exam/papers` 的 `locked` 变 true、`/api/papers/locks` 列出；锁住 130 题的整卷后连抽 600 道新题命中 0，解锁恢复。
- **修复 3 · 4 道复习题做不了**：线上只读查询实证——`/api/stats` 的 `learned=1083` 与 `by_module.learned` 合计 `1079` 差 4，`due_review` 也比 `due_by_module` 合计多 4；`/api/review/plan.today=70` 而 `/api/next?mode=review` 只返回 66 题。根因不是 `discarded`（18 条已丢弃与进行中快照 76 题无交集），而是 `srs` 里有 4 条题号已不在题库的孤儿进度：统计只查 `srs` 会计入，复习抽题要 JOIN `qdb.questions` 永远抽不到。修法：`srs_live()` 增加 `EXISTS (qdb.questions ...)` 题目存在性条件，统计与队列统一排除；启动新增 `purge_orphan_srs()` 清理孤儿 `srs`/`grade_undo` 行并从 `prefs.seen` 摘掉（保留 reviews 历史）。同时堵住丢弃题另一条残留路径：丢题后 `scrub_snapshot_qid()` 从账号侧 `practice_snapshots` 剔除该题并前移 `idx`（快照存的是题目自增 id，qid 与自增 id 都要匹配）；`/api/session/cards` 给每张卡带 `dropped` 标记，`hydrateSession()` 恢复云端骨架时过滤丢弃题并按剔除位置修正题号；新增 `GET /api/discarded`，本机快照恢复前 `filterDroppedSession()` 先剔除丢弃题，整组全丢弃则清空并提示重开。验证：单测覆盖 `srs_live` 排除孤儿 / 丢弃、`purge_orphan_srs` 只删孤儿并同步 seen、`scrub_snapshot_qid` 改 qids/idx 与删空骨架、`hydrateSession`/`filterDroppedSession`；本地服务注入「1 条真实 + 1 条孤儿」进度重启后 `learned=1, due_review=1`、孤儿行已删；丢题后快照 `[73,74,75] idx=2` 变 `[73,75] idx=1`，`/api/session/cards` 对应卡 `dropped=1`。
- **优化 4 · 陪伴者推题先答题**：陪伴圈「收到的推题」原来「看这题」直接跳 `#/detail`，题干、正确答案和解析全部提前露出。现在收件箱改「▶ 做题」按钮，点击先标已读，再用 `startSession({mode:'ids', ids:[qn], size:1, title:'陪伴者推题'})` 复用普通答题页——先选选项，判分后才显示答案与解析；发出的记录仍保留「看这题」详情链接。验证：`/api/next?mode=ids` 返回卡片无 `answer` 字段、选项 `is_answer` 全为 false（不提前泄题），并新增推题入口静态回归。

## re1.2.0 — 2026-12-05

### 追加（构建号 re1.2.0-preview.20261205d）：总览「今日/历史」切换的选中块改为半透明

#### 更新说明（应用内公告原文）

```
修复：总览卡片里「今日 / 历史」切换的选中块改成半透明底，卡片文字设为深色时不再糊成一团黑，两边都看得清；
刷新页面即可生效。
```

- **根因**：`.folio-acc-tabs button.is-on` 写的是 `background:var(--folio-rail-ink);color:var(--study-tint)` —— 底色和字色都取自「卡片文字色」。文字色默认是浅色（白底深字，正常），但用户在「时长与背景设置」里把卡片文字切成深色后，`--folio-rail-ink` 变成 `#141816`，`--study-tint` 本身也是近黑的 `#182820`，于是**黑底黑字**，选中项只剩一个空墨块。
- **修法**：选中块改用同一字色的半透明——底 `color-mix(in srgb,var(--folio-rail-ink) 30%,transparent)`、内描边 44%、字色回到 `--folio-rail-ink` 满值；未选中档压到 60% 透明左右，深浅两档都有明确的主次。外层胶囊容器也从写死的 `#ffffff1f` 换成同色 12%，深字模式下不再出现「白底黑字」的割裂。
- **验证**：两套主题 × 两种卡片文字色渲染探针并读计算样式——浅字模式是 `color(srgb 1 1 1 / .3)` 白底白字、深字模式是 `color(srgb .078 .094 .086 / .3)` 黑半透明底黑字，两种都清晰可辨，选中/未选中对比明确。新增 `HeroAccTabsTest` 静态回归。

## re1.2.0 — 2026-12-05

### 追加（构建号 re1.2.0-preview.20261205c）：总览卡片的文字加上对比色阴影

#### 更新说明（应用内公告原文）

```
优化：总览页的卡片文字多了一层向右下偏移的阴影——白字配黑影、黑字配白影，数字和标题看着更立体；
刷新页面即可生效。
```

- **做法**：`text-shadow: 2px 2px 0` 硬阴影，颜色取原字的对比色（白字配黑影 `rgba(0,0,0,.55)`、黑字配白影 `rgba(255,255,255,.92)`），偏移 2px 落在右下，不模糊不加羽化，形成的是一道能看清的「边」而不是柔光。
- **方向怎么定**：纸面卡片（`.card` / `.folio-widget`）的字色随主题反转——日间深字、夜间浅字，所以阴影方向也跟着主题换（`--ts-card`）。背景图卡片（`.folio-study`）的底色不随主题变，字色由用户设置里的「文字深浅」决定，于是按 `data-text-color` 分支：浅字配黑影、深字配白影，主按钮（浅底深字）单独反相。
- **不该有影的地方**：进度条、掌握度色段、寄语胶囊这类色块没有文字，统一 `text-shadow:none`，否则整块会发脏。
- **验证**：用真实类名与结构拼探针页，两套主题 × 两种文字色各渲一遍，并读 `getComputedStyle` 定量核对——白字（`rgb(242,245,243)`）对应 `rgba(0,0,0,.55) 2px 2px 0`，深字（`rgb(24,51,38)`）对应 `rgba(255,255,255,.92) 2px 2px 0`，色块为 `none`。新增 `DashboardTextShadowTest` 静态回归。

## re1.2.0 — 2026-12-05

### 追加（构建号 re1.2.0-preview.20261205b）：资料分析材料里的公式不再被拆成一行一个

#### 更新说明（应用内公告原文）

```
修复：资料分析题的材料里，百分数不再被单独拆成一行、整段话碎成一条一条，公式紧贴正文排版；
修复：暗色背景下这些公式数字恢复为清晰的白色，不再发灰看不清；
刷新页面即可生效。
```

- **根因（排版）**：`v1.17.1` 为了「图表型材料不套 230px 限高」，加了 `.material:has(> p > img:not([flag="tex"])) img{display:block}` —— 选择器只在外层 `:has` 里排除了公式图，内层 `img` 却是**全量命中**。于是凡是材料里有图表（资料分析几乎是全部），句子里每个行内公式都被设成块级，每个「0.3%」独占一行，后面的「，同比」只能另起一行、开头孤零零一个逗号。实测该材料 `<p>` 从 3 行变成 11 行。
- **修法**：`display:block` 只给 `img:not([flag="tex"])`；另给 `img[flag="tex"]` 去掉全局 `img` 的 2px 内边距与 1px 边框（那是给图表用的），一句话里不再凭空多出 6px 空隙、也不会比正文低半行。
- **根因（暗色发灰）**：暗色公式图原来是 `invert(1) brightness(.92)`——公式图本身是近黑字（实测 3.3 万张字色 0~20），反相后是 242，再乘 0.92 掉到 222，比正文 243 暗一档；叠上 1px 细笔画和缩放抗锯齿，就成了「看得见但发虚」。改为 `brightness(0) invert(1)`：先归一成纯黑再反相，字一律纯白 255，细笔画也能立住。
- **验证**：用库里的真实材料渲染量计算样式——`display:inline`、`padding:0`、边框 0，整段 `paraLines` 由 11 降到 3；暗色下公式与正文峰值亮度都是 255。新增 2 条静态回归（`MaterialFormulaLayoutTest`），全量 37 条通过。

## re1.2.0 — 2026-12-05

### 追加（构建号 re1.2.0-preview.20261205a）：多端续做——换设备接着做上次没做完的那组

#### 更新说明（应用内公告原文）

```
新增：在电脑上没做完的一组题，换到手机上打开就能从同一题接着做，选项、已答和标记都还在，反过来也一样；
刷新页面即可生效。
```

- **根因**：练习进度（做到第几题、每题选了什么、本组统计）只写在 `localStorage` 的 `kg_session_v1` 里，从来没进过账号。同一台机器刷新能接上，换设备就完全不知道有这组题——手机端总览页连「继续上次刷题」都不显示。
- **修法**：新增 `practice_snapshots` 表与 `/api/session`（存 / 取 / 清）、`/api/session/cards`（按题号取回题干）。前端 `saveSession()` 在落本地之外把**骨架**推给账号：题号列表 + 每题选项 + 本组统计 + 倒计时截止时间，**不传题干**（复习一组最多 500 道，几百 KB 每答一题传一次手机上扛不住）。换设备时按题号把题干重新取回来再恢复。推送 1.5 秒合并一次，关页面 / 切后台走 `sendBeacon` 兜底；两端谁新听谁的（服务端拒绝 `savedAt` 更旧的覆盖）；账号里已清空则在开机对账时作废本机那份骨架，避免「续」到一组已交卷的题。顺带修好：`revMode`（「再复习今天做过的题」这类 ids 组）没进快照，恢复后丢复习态。
- **验证**：`POST /api/session` 存 5 题骨架（idx=2、两题已答）后，另一处 `GET /api/session` 取回 qids 与 idx 一致；`POST /api/session/cards` 按 qids 取回的题目**顺序与题干完全一致**；旧 `savedAt` 的覆盖被拒（返回 `stale`）。新增 8 条前端回归（`tests/test_p2_runtime.py::CrossDeviceProgressTest`）：云端更新压过旧本地、本地更新反推、已完成组不可续、上传体不含题干、对账三种分支、题被删时当前题号收进有效范围。

## re1.2.0 — 2026-12-04

### 追加（构建号 re1.2.0-preview.20261204c）：档位条上的天数改为现算

#### 更新说明（应用内公告原文）

```
修复：复习时档位条上的「N 天后」偶尔还显示修复前的旧数字，现在每次打开题目都按当前进度重算；
刷新页面即可生效。
```

- **根因（显示，不是计算）**：`review_intervals` 由 `/api/next` 在抽题那一刻算好塞进卡片，而卡片会被 `saveSession()` 完整写进 localStorage。只要会话是早前开的（或跨过修复前的时间点），后续所有渲染都用那份旧表——服务端早已算对，界面却一直显示「困难 6 天后 / 一般 5 天后」这种旧数字。生产核对：修复后 26 条新评分里困难档确实短于一般（2 vs 5、1 vs 3），但用户看到的仍是旧表。
- **修法**：`/api/question` 增加现算的 `review_intervals`，揭晓答案时用返回值覆盖卡片上的旧表；恢复会话时调 `POST /api/review-intervals` 批量重算剩余队列表，取不到就删掉旧表退回到已归一化的设置值。前端另加 `syncReviewIntervals()`。
- **验证**：同一批卡片 id 经新接口返回 困难 3 / 一般 5 / 熟悉 6，详情接口亦带同一份现算结果。

## re1.2.0 — 2026-12-04

### 追加（构建号 re1.2.0-preview.20261204b）：四档顺序归一与历史间隔重排

#### 更新说明（应用内公告原文）

```
修复：复习时选「困难」的下一间隔一定短于「一般」，设置里四档天数填反时也按顺序生效；
优化：此前按旧规则排得过远的题目，下次复习时间已按新规则缩短。
刷新页面即可生效。
```

- **顺序归一**：上一版只修了「间隔已被拉长过」的路径（`reps > 1`）。`reps == 1`（新题首评、或评过「忘记」后重新学）时直接取用户设置的四档天数，若设置里「困难」填得比「一般」大，仍会出现困难更远。现在 `sm2.first_intervals()` 在算出结果前就归一为 `困难 < 一般 < 熟悉`；前端 `gradeIntervalDays()`（练习/错题重练的档位条兜底）同样处理。
- **历史重排**：36 次「困难」评分中共 18 道题的间隔被旧系数（困难 1.2 / 一般 1.0）拉长，平均多排 6.2 天，最长一条 19 天（新曲线 7 天）。新增 `recalc_hard_intervals()` 与 `POST /api/admin/recalc-hard`（默认只预览，`confirm=1` 才写库）：按评分当时的 repetitions/ease 重放新曲线，只改 `srs.interval / due`，不改 `reviews` 历史日志。本次共缩短 112 天，其中 8 条新到期日已过期，会自然进入今日待复习。
- **口径说明**：到期日按「评分日 + 新间隔」回推，不按今天顺延；「今日题目今日不复习」只约束当天新评的题。

## re1.2.0 — 2026-12-04

### 追加（构建号 re1.2.0-preview.20261204a）：收藏状态与「困难」档间隔

#### 更新说明（应用内公告原文）

```
修复：答题页和收藏练习里的收藏状态显示不正确，已收藏的题会显示成未收藏；
修复：复习时选「困难」，下次复习天数反而比「一般」更远。
刷新页面即可生效。
```

- **收藏状态显示**：抽题接口返回的是做题阶段卡片，而 `fav` 只在看解析（reveal）时才填，于是答题页和收藏练习的按钮永远显示「☆ 收藏」，点一次看着没变化，再点一次反而取消收藏。现在 `/api/next`（含模考组卷）按账号一次性批量补 `fav`；收藏接口改为按服务端落库结果回真实状态，并挡住连点重复提交，失败时明确提示而不是静默无反应。
- **「困难」比「一般」推得更远（根因）**：记忆曲线的间隔增长系数写成了 `困难 1.2 / 一般 1.0`，乘上 ease 之后，同一题评「困难」得到的间隔反而长于「一般」（实测 12 天间隔：困难 36 天、一般 30 天，且常与「熟悉」齐平）。难题因此被越推越远，下次回来照样困难。现在困难档按 Anki 的约 1.25 倍取值（`ease × 0.5`），并加了一道兜底：无论 ease、取整与节奏系数如何，困难档都不超过同状态下的一般档。评分按钮上显示的「N 天后」随之修正。
- **不改动历史**：已写入的间隔不会批量重算，下次评分时按新曲线重新计算；本次只影响此后产生的复习安排。

## re1.2.0 — 2026-12-03

### 追加（构建号 re1.2.0-preview.20261203b）：复习池清理与总览文字颜色

#### 更新说明（应用内公告原文）

```
新增：总览卡片可在右上角设置中选择默认、黑色或白色文字；
修复：复习中只加载但未评分的题不再被误判为已复习。
刷新页面即可生效。
```

- **复习池清理**：此前只要题目曾进入复习组就一律保留，导致未作答且未评分的加载记录被误认为用户见过。现在只有实际评分的复习记录才构成保留证据；题目选择记录和较高自评仍会保护真实学习进度。生产快照按新判据识别出 14 道候选题，并已在副本验证回滚后候选归零、真实复习记录保留。管理员清理接口默认只预览，须明确传入 `confirm=1` 才执行。
- **总览文字颜色**：移除总览卡片文字阴影设置，新增默认、黑色文字、白色文字三档，保存在账号个性化设置中。

## re1.2.0 — 2026-12-02

### 追加（构建号 re1.2.0-preview.20261202d）：总览卡片描边与默认文字阴影

#### 更新说明（应用内公告原文）

```
修复：移除总览卡片照片背景上的深色描边，并默认显示柔和文字阴影。
刷新页面即可生效。
```

- **描边**：卡片照片铺到边缘时，半透明边框色与图片混合后仍显深色；改为透明边框，保留原圆角和布局。
- **文字阴影**：新用户和未设置该项的旧用户默认使用柔和阴影，用户仍可在卡片设置中改为关闭或清晰。

### 追加（构建号 re1.2.0-preview.20261202c）：锁定试卷、目标复习与总览卡片

#### 更新说明（应用内公告原文）

```
新增：到期复习可选择完整复习、按时长复习或按今日目标复习；
优化：锁定试卷设置在题库更新后继续保留，且不进入日常练习；
修复：总览卡片边框与其他卡片统一，并可设置文字阴影。
刷新页面即可生效。
```

- **试卷锁定**：锁定状态改存用户数据主库，题库更新或重建不会覆盖；兼容迁移旧题库中的锁定记录。日常抽题和智能混合补题继续过滤锁定卷题目，整卷作答入口保留。
- **到期复习**：新增按今日目标模式，按每日目标减去今日已复习数量计算本轮题量，完成后剩余到期题仍在复习计划中。完整复习继续处理全部到期题，按时长模式按所选分钟停止。
- **总览卡片**：大卡片边框采用与周边玻璃卡片相同的颜色，并新增关闭、柔和、清晰三档文字阴影设置。

### 追加（构建号 re1.2.0-preview.20261202b）：复习池清理

#### 更新说明（应用内公告原文）

```
修复：整卷或模考里没作答的题不再进入复习计划，此前已经混进复习的题会自动清出。
刷新页面即可生效。
```

- **现象**：待复习里出现大量从没见过的题。生产库实查——huihui2000 的待复习 370 道里有 162 道是「从没选过任何选项」的题，其中 121 道来自 11-30 那份行政执法卷（130 题只答了 3 题），41 道来自 11-29 的「全模块模考」（一题未答、成绩 0 分）。错题本 361 道里同样有 162 道是假的。
- **根因两层**：① 交卷时把整卷每一题都写了 `graded_at`，没作答的也写；② 之后打开报告页，`flushReportGrades` 把「没自评」的题统一按默认档位（答错→1 忘记）补写，于是 127 道空题全部进了记忆曲线，`due` 正好落在次日。上一版只堵了 ① 和前端补写，历史数据仍是脏的。
- **兜底**：`POST /api/grade` 增加服务端判定——若这笔评分带的 `gid` 指向一个 `answer_mode='deferred'` 的组（整卷/模考/先答后对）且 `choice` 为空，直接返回 `skipped: unanswered` 不落库。浏览器缓存的旧 `app.js` 再打开旧报告页也写不进去。
- **清理**：新增 `purge_untouched_progress()` + `POST /api/admin/purge-untouched`（`dry=1` 预览），并发版时由 `ensure_purge_untouched()` 自动跑一次。判据四条全中才动：`srs` 非 new、`practice_items` 里没有任何 `choice` 非空的记录、没有 `mode='review'` 组的作答记录、`reviews` 里没有 `grade>=3`（报告页主动自评过说明看过题，保留）。命中后回滚 `srs` 为 `new`、删掉 `grade<=1` 的批量补写、把 `choice` 为空那几行的 `graded_at` 置空，并从 `prefs.seen`（近期已做过）里摘掉——不清 `seen` 的话 `srs` 回滚了仍抽不到。
- **实测**（生产快照 2026-12-02 07:57）：162 题退回未作答，待复习 370→208、已学 706→544、错题本 361→199，`seen` 800→641；保留的 6 道「整卷里真答过」的题进度不动；再跑一次返回 `count=0`。

### 追加（构建号 re1.2.0-preview.20261202a）：AI解析恢复、暗色公式图、删除模考记录

#### 更新说明（应用内公告原文）

```
新增：模考记录可删除，删除整卷作答时这场考试的成绩一并消失；
修复：AI解析卡片丢失的问题已恢复；
修复：暗色模式下公式图里的数字与符号显示为黑色、看不清；
修复：整卷作答里没作答的题不再计入正确率，也不会进入复习计划。
刷新页面即可生效。
```

- **AI 解析恢复**：`questions.ai_json` 是 v1.12.0 才加的列，按许可只随本地题库与应用发布、不进 GitHub 分卷。于是每次「用 `assemble_db.py` 从分卷合库覆盖 `kaogong.db`」都会把这 1.5 万条结构化解析整片抹掉。本次已从 `D:\kaogong-backups\ai-gen-artifacts-20261124\` 的跑批产物合并回库（15,450 题；2.71 万条 qid 全库比对，271 条在库中已下架、跳过）。新增启动自愈 `ensure_ai_analysis()`：缺列补列，整库一条都没有时从随包快照 `ai-analysis.json.gz`（14.5MB，`.gitignore` 排除）灌回；已有数据一律不动。
- **暗色公式图**：题库的行内公式是「透明底 + 近黑字」的 webp（33,507 张，实测全部单色，通道差 ≤1），暗色主题却给它们铺了 `#101113` 深底，黑字黑底直接消失——资料分析、数量关系的分数与百分数最明显。改为 `filter:invert(1)` 反相成浅字、底保持透明，不再出现白块也不丢笔画；规则从「只在答题纸内」扩大到全局 `img[flag="tex"]`。
- **未作答不进复习**：整卷/模考交卷时原来把每题都按「未答=答错」写入记忆曲线，一场 130 题的考试只答 60 题，另外 70 题会变成待复习。现在 `practice_items` 对未作答的题只留一行空痕迹（`graded_at` 为 NULL，用 `skip=1` 标记），不计入完成题数与正确率；报告页这类题不再显示记忆强度按钮，离开报告时也不会按默认档位补写。冲突更新一律 `COALESCE` 保留先前的判分时间，答过的题不会被改回未答。
- **模考记录可删**：`exam_history` 增列 `gid`，交卷时记下这场考试属于哪一组作答；「模考记录」每行新增删除按钮（`POST /api/exam/delete`），回溯里删除整卷记录时模考成绩一起消失。删除统一走 `_delete_group()`：撤回本组评分（只撤「正好是这题最新一笔」）、删组与逐题、退回学习时长、清理「近期已做过」清单，题回到未作答、不再留在复习里。

## re1.2.0 — 2026-11-30

### 追加（构建号 re1.2.0-preview.20261130u）：总览计时、卡片蒙版与复习目标

#### 更新说明（应用内公告原文）

```
优化：总览主卡片突出今日总复习时长，已学习、待复习贴右侧并同时显示今日与累计；
优化：题库的锁定试卷管理并入全部题库，已锁定试卷在整卷作答左侧显示锁图标，点按即可加锁或解锁；
优化：今日正确率、历史正确率与各模块正确率恒常显示，不再需要手动勾选；
修复：总览卡片蒙版显示发灰发脏、内容超出时下半截缺背景的问题；模块进度改为名称、数量、进度三行；
修复：今日目标按新题统计；每日复习上限改为每日复习目标，完成目标后仍可继续复习。
刷新页面即可生效。
```

- 主卡片的时长、已学习、待复习三个主数字统一为 56px（窄屏按视口收缩），单位字收小；已学习显示今日新题与累计已学，待复习显示今日复习量与累计复习题次。
- 已学习、待复习两块统一顶对齐到卡片右上（`align-self:start`），不再沉到卡片中下部；两块并排、按内容自适应宽度、贴右边缘且单行不折断。
- 正确率四块（今日、历史、各模块今日、各模块历史）恒常显示：`heroAccuracyHtml` 不再接收 `card_fields`，卡片永远同时渲染数字格与模块格（含今日/历史切换）；「卡片比例与背景」弹窗里的勾选组已移除，保存时不再回写 `card_fields`（服务端仍兼容旧值）。
- 今日目标改按新题口径统计（`/api/stats` 新增 `new_today`/`review_today`），避免把复习量算进新题目标；学习页目标环同口径。
- 目标进度条宽度改为 50%，两个目标条不再横贯整张卡片。
- 卡片比例由 `aspect-ratio` 改为 JS 写入的 `min-height`（`syncCardMinHeight`）：内容变多时卡片随之长高，背景图与蒙版始终盖满整张卡，圆角由 `overflow:hidden` 裁切。
- 去掉叠加在蒙版上的第二层固定暗角 `::after` 与文字阴影，蒙版只剩一层，低浓度时不再发灰。
- 模块进度改为三行：模块名 / 数量与待复习左右分列 / 通栏进度条。
- 「锁定试卷管理」面板并入「全部题库」：筛选按钮右侧显示已锁定数量与「全部解除」，每套试卷的锁图标在「整卷作答」左侧，点按切换锁定状态；非管理员只读显示锁图标。
- 复习限流改为目标：`/api/next` 的 `mode=review` 不再按 `daily_limit` 截断题量（`daily_limit=0` 仍表示暂停自动抽取），达到目标后可以继续复习。

### 追加（构建号 re1.2.0-preview.20261130t）：锁定试卷与学习、题库调整

#### 更新说明（应用内公告原文）

```
新增：管理员可批量锁定试卷，锁定卷题不进入日常新题练习，仍可参加整卷模拟考试；
优化：题库支持按年份展开并筛选完整、不完整或全部试卷；模拟考试习题页只显示完整试卷及其数量；
优化：学习页移除待复习数量角标，并调整首次正确率、今日记录和模块正确率顺序；
修复：锁定试卷题目不会通过丢弃补题进入日常练习；统一练习中的标记入口为收藏。
刷新页面即可生效。
```

- 题库总览的年份列表提供完整度筛选；「模拟考试习题」仅列完整卷并显示完整卷数量。
- 管理员可多选、全选或反选试卷并锁定。锁定只排除日常新题和换题补题，整卷模拟考试仍可使用。
- 学习页隐藏待复习角标，按天首次正确率、今日练习记录、模块正确率的顺序显示。
- 版本号对齐至 `re1.2.0-preview.20261130t`。

### 追加（构建号 re1.2.0-preview.20261130r）：总览学习卡片细节

- 已学习、待复习和继续学习入口默认透明，仅悬停或按压时显示与正确率模块一致的浅色反馈。
- 正确率区下移并增加间距；继续学习移至设置按钮右侧；复习目标移到今日目标下方，进度条按目标顺序纵向排列。
- 放大日期与今日总学习时长；答题、复习、解析改为总时长下方统一小字显示。


### 追加（构建号 re1.2.0-preview.20261130q）：总览学习卡片

- 移除已学习、待复习指标后的引导语和总题量模块；将今日目标与复习目标并列展示。
- 将“时长与背景”收为卡片右上角悬停显示的图标按钮，手机端常驻；有可续做进度时，“继续学习”也显示在右上角。
- 调整卡片为“时长与双目标 + 学习指标 + 正确率”的层级，窄屏下分行展示，保持目标和指标易读。

### 追加（构建号 re1.2.0-preview.20261130p）：优化配色预览

- 色卡改为横向浅色、主题色、深色三段展示，移除斜切渐变；调整圆角、间距与选中态描边，色彩样式更易比较。
- 当前选择以勾选标记和轻描边突出；移动设备在按压时显示反馈。

### 追加（构建号 re1.2.0-preview.20261130o）：设置分类导航

- 设置分类移至“设置”标题右侧，横向排列并缩小按钮尺寸；手机屏幕较窄时可横向滑动查看。
- 分类导航默认透明，鼠标悬停、键盘聚焦或触摸按压时显示浅色反馈。

### 追加（构建号 re1.2.0-preview.20261130n）：题库「全部题库」改为按年份分布

- 题库页的「全部题库」改成**只列年份**：一年一行，`2026 年` + `19 套 · 1,440 题 · 3 套可整卷`，不再在题库页铺开具体试卷。
- 点年份跳到试卷页并带上该年筛选（`#/papers?year=2026`），具体卷名、整卷作答、需补齐标记都在那边。
- 根因：这一块原来把 300+ 套试卷一次平铺（前 3 个年份还预设展开），进题库页要先划过大半屏才能看到「个性化题库」「按模块找题」；年份层级本身就是用户找卷的第一跳，没必要在首页展开到卷名。
- 年份行的整卷作答按钮随卷名一起移走，`bindPaperStart()` 在题库页不再使用。

### 追加（构建号 re1.2.0-preview.20261130m）：配色九宫格

- 每个色系扩展为 9 种配色，色块按 3×3 展示并加大；红、橙、黄、绿、青、蓝、紫、灰分类保持不变。
- 已保存的配色继续有效，新增配色也可即时切换并保存在当前浏览器。

### 追加（构建号 re1.2.0-preview.20261130i）：总览入口与完整/限时复习

#### 更新说明（应用内公告原文 · 当前）

```
本次更新：
修复：总览卡片去除正确率区域的白色底板，并恢复显示今日总学习时长；
新增：没有答题记录时仍显示全部模块；点击模块直达该模块的新题练习，悬停和触摸时有按压反馈；
优化：已学习与待复习数字可直接进入对应练习，卡片不再单独显示练习新题、到期复习和学习统计调整入口；
新增：可设置每日复习题量及忘记、困难、一般、熟悉四档的首次复习间隔；评分按钮显示本题预计的下次复习时间；
新增：复习支持完整复习和按时长复习；完整复习不再按 15 题一组中断，限时模式显示已复习题数并在时间结束时停止；
优化：新题练习不占用复习额度，未完成的到期复习题会保留到后续日期。
刷新页面即可生效。
```

- 总览保留无记录的模块正确率入口；“已学习”“待复习”指标可进入新题与复习流程，卡片只保留续做入口，不显示单独的学习统计调整入口。
- 设置页新增每日复习上限（0–500）和四档初次间隔（1–365 天）。每日上限只作用于自动抽取的到期复习题；未完成题保留在池中。
- 评分按钮按当前题目的掌握状态、历史次数、节奏与四档设置显示预计间隔；评分后由服务端返回实际间隔，并允许撤回后按新档位重算。
- 复习可按本日剩余额度连续取题，历史流水仍分批保存；限时复习按有效学习计时，达到所选时长后结束本轮。
- 默认首轮间隔调整为忘记 1 天、困难 1 天、一般 3 天、熟悉 5 天。
- 复习额度按当日已完成的复习练习记录行计数，与总览今日剩余额度、抽题限制使用相同口径。


构建号 `re1.2.0-preview.20261130a`，接在 re1.1.0 之后：本轮重做总览卡片，并把练习与题库两侧补全。

### 更新说明（应用内公告原文）

```
本次更新：
新增：今日卡片可以自定义比例（1:1 到 21:9），并可选择显示今日正确率、今日各模块正确率、历史正确率与历史各模块正确率；
新增：学习页按六个模块分别显示正确率，点模块即带该模块开始练习；
新增：题库支持分库浏览、导入题库、查看已移出新题的题目、修改题库名称与简介；
新增：可以按整个题库或单道题把题目移出「练习新题」，「练习新题」也能只练某一个题库；
新增：「模拟考试习题」按年份列出试卷，可关联引入题库已有题目来补齐整卷；
优化：总览进度同时显示总题量、已学习与待复习，不再只显示待复习；
修复：放弃练习后这组题仍留在今日练习记录并计入今日练习量。
刷新页面即可生效。
```

### ✨ 新增：今日卡片可视化配置

- **比例**：`card_ratio` 支持 `1:1` 到 `21:9` 任意整数比（服务端 `WORKSPACE_RATIO` 限定 1–40），默认 `16:9`。宽屏下比例是**目标高度**，内容多时允许向下增高（`.folio-study{overflow:visible}`），不再裁切模块行。
- **信息项**：`card_fields` 可选 `today`（今日正确率）、`today_module`（今日各模块）、`history`（历史正确率）、`history_module`（历史各模块），默认 `["today","history"]`；提交时校验至少保留一项。
- 新增只读接口 `GET /api/accuracy/summary`，一次返回 `{today:{n,c,acc,by_module}, history:{…}}`，口径与 `/api/accuracy/v2` 完全一致（只认 `practice_items` 里每题最早一次非复习组作答，`choice` 与 `answer` 都非空才进分母，`dropped=0`、`gp.mode<>'review'`）。
- 设置入口在总览卡片的个性化编辑弹窗里，改完即时生效，无需刷新。

### ✨ 新增：总览进度三口径

- 卡片三格指标改为 **总题量（附今日 +N）/ 已学习 / 待复习**，不再只显示待复习；下方补一条今日目标进度行。
- 总题量走题库真实规模（含导入题库），已学习走 `srs.status!='new'`，待复习走 `srs_live()`，三者互不重叠。

### ✨ 新增：六模块正确率与直达练习

- 学习页新增 6 张模块卡（`#hub-module-data`），每张显示该模块的历史正确率与题量；点击跳 `#/study?module=…`，与「模块进度」里的练习入口走同一条 `startSession` 路径，进入后自动选中该模块。
- 模块正确率只统计该模块下已作答的题，未作答不计入分母，避免新模块永远显示 0%。

### ✨ 新增：题库管理（分库 / 导入 / 改名 / 移出新题）

- 新增三张表：`qbank_meta`（改名与简介覆盖层）、`qbank_ignored`（按账号忽略的题目）、`qbank_custom`（页面导入的题库）。
- `load_qbanks()` 重写为「`qbanks.json` 构建产物 + 库内导入题库」合并，再套用改名/简介，并**剔除题库里不存在的 qid**。原 `qbanks.json` 有 272 个幽灵 qid，内置「四海逻辑填空」名义 600 题实际只有 328 题，校正前选择该库会抽到空。
- 新增接口：`GET /api/qbanks`、`GET /api/qbanks/ignored`、`POST /api/qbanks/meta`、`POST /api/qbanks/ignore`、`POST /api/qbanks/import`。导入时逐个校验 qid 必须在题库内，缺题直接 400 并列出题号，不做半截写入。
- 新路由 `#/bank/manage`（题库设置：改名、简介、整库移出/恢复、已移出题目清单与单题恢复）、`#/bank` 支持 `?only=ignored` 浏览已移出的题目。
- **忽略 ≠ 丢弃**：`discarded` 是彻底不做（抽题全模式排除），`qbank_ignored` 只是不进「练习新题」，复习计划、错题本、题库浏览照旧。忽略过滤通过 `ignored_filter(uid)` 拼进 `/api/next` 的 new / study / mix 补题三个分支，内置真题库禁止整库关闭（会抽不出题）。
- 「练习新题」页新增题库范围下拉（`bank` 参数），可锁定只练某一个库；`/api/next` 按该库 qid 集合拼 `q.qid IN (...)`。

### ✨ 新增：模拟考试习题（按试卷细分）

- 新路由 `#/papers`：按年份分组列卷，国考/省考筛选，「只看完整」默认勾选；`/api/exam/papers` 默认返回上限从 300 提到 1000，并新增 `items`（`paper_items` 实际条数）与 `complete`（是否够整卷作答）两个字段。
- **关联引入**：`paper_import.py` 新增 `link_only` 模式，只写 `papers`/`paper_items` 不动 `questions`；匹配先用 qid 命中，再退回归一化题干（`NFKC` + 去全部非 `\w` 字符，兼容全角半角标点差异），因此 PDF 拆出来的同一道题不会重复入库。页面导入默认勾选关联引入，并提供「先校验」试跑。
- **现状**：库内 327 套卷子里 27 套（国考 2016–2026）够整卷作答，其余 300 套缺题；因仓库内没有原始 PDF，缺口只能靠导入补齐，界面如实标注「需补齐」而不虚构题目。

### 🐛 变更：放弃练习即删除记录

- **现象**：练习中点「放弃」后，这组题仍出现在「今日练习记录」里，已作答的题计入今日练习量，也进了记忆曲线。
- **根因**：旧实现只把 `practice_groups.state` 置为 `aborted`，`practice_items` 与 `srs`/`reviews` 全部保留，统计口径只按 `graded_at` 取数，不看组状态。
- **修法**：`/api/practice/abort` 改为「整组删除 + 撤销评分」——先用 `_undo_group_grades()` 按 `reviews.gid` 还原 srs 快照，再删 `practice_items` 与 `practice_groups`，`_deduct_group_study()` 扣掉这组的计时，并把 qid 从 `prefs.seen` 里移除，题目回到未作答、以后会作为新题重新抽到。已交卷（`done`）的组拒绝放弃（409），要撤回请走「删除整组」。
- 前端确认文案同步改为「记录会被删除 / 已作答的题退回未作答 / 不计入今日练习与复习计划」。

### ✨ 追加（构建号 re1.2.0-preview.20261130c）：蒙版浓度、48 色与题库重分组

#### 更新说明（应用内公告原文 · 当前）

```
本次更新：
修复：总览卡片去除正确率区域的白色底板，并恢复显示今日总学习时长；
新增：没有答题记录时仍显示全部模块；点击模块直达该模块的新题练习，悬停和触摸时有按压反馈；
优化：已学习与待复习数字可直接进入对应练习，卡片不再单独显示练习新题、到期复习和学习统计调整入口；
新增：可设置每日复习题量及忘记、困难、一般、熟悉四档的首次复习间隔；评分按钮显示本题预计的下次复习时间；
优化：新题练习不占用复习额度，未完成的到期复习题会保留到后续日期。
刷新页面即可生效。
```

#### 卡片蒙版并入「时长与背景」

- 新偏好 `card_mask`（0–100，默认 78），滑块放在「时长与背景」弹窗里、背景图预览正下方，拖动时预览里的蒙版与百分比同步变化。
- 落值是 `.folio-study::before` 的 `opacity`（`--folio-mask`）：0 是图片原样，100 是纯纸色。
- 有自定义背景或浓度低于 55 时自动加一层底暗角 + 文字阴影，避免白字压在亮图上看不清。

#### 配色扩到 48 种

- 8 个色系（红 27° / 橙 58° / 黄 96° / 绿 155° / 青 196° / 蓝 258° / 紫 312° / 灰 250°）× 6 档彩度，同一色系色相不变、只调饱和与浓度，`pine`（松墨绿）作为绿系第三档同时是默认色。
- 选择器改成 8 行色系矩阵，每行 6 个色块 + 中文名，48 个选项共用一组 radio，键盘方向键可直接扫。
- 旧 12 色（ocean/iris/rose…）启动时就近迁移到新色系并写回 `localStorage`，升级后配色不会被重置。

#### 题库重分组：全部题库（按年份）+ 个性化题库

- **全部题库**：不再有「内置真题库」这一层，直接按年份折叠，年份下按试卷名列，标出国考/省考与副省级、地市级、行政执法、联考；题量齐全的当场「整卷作答」，缺题的标「需补齐」。
- **个性化题库**：与全部题库并列的独立面板。用户可以「从试卷生成」（服务端按 `paper_items` 或 `questions.paper` 取题，内部键用 `<uid>:<试卷哈希>`，URL 不会长得离谱），也可以粘贴 JSON 指定题号；自己建的可改名、可删，删除只删题库清单、题目仍留在全部题库里。
- **归属隔离**：`qbank_custom` 增加 `uid` 列（老库自动 `ALTER`）。空值＝共享题集，有值＝个人题库；`visible_banks(uid, admin)` 是唯一可见性口径，`/api/qbanks`、`/api/bootstrap`、`/api/next?bank=`、忽略与改名接口都走它。实测第二个账号看不到、也用不了别人的题库（404）。
- 共享题集（如 `qbanks.json` 里的四海逻辑填空）在个性化题库里单列一组，只能练不能删，避免误删系统题集。
- 新增接口 `POST /api/qbanks/from-paper`、`POST /api/qbanks/delete`；`/api/qbanks/import` 从「仅管理员」放开给所有登录用户（管理员加 `shared=1` 才建共享题集）。
- 学习页的题库下拉去掉「内置真题库」，只留「全部题库」+ 自己的/共享的题集。

#### 卡片信息密度调整（构建号 re1.2.0-preview.20261130f）

- **时长不再用大号总时长**：删掉 `.folio-study-time` 那颗大数字与「时长显示」下拉（新题 / 作答 / 手动三档停用），改为一行小字拆三段——答题、复习、看解析，分别取 `today_parts.answer / review / analysis`。服务端仍保留 `mode` / `minutes` 字段，老数据不报错，只是不再写入。
- **正确率合并**：`today` 与 `history` 两个整体正确率并排放进同一格（`.folio-acc-pair` 左列），`today_module` 与 `history_module` 合并成右列一栏，栏头两个小按钮切换口径，切换只重绘模块网格不重绘整卡。四项仍各自可勾选，未勾模块项时正确率区自动单列（`is-solo`）。
- **指标补第二口径**：总题量副注改「未学」（取 `stats.new`，含丢弃/忽略后的真实可做池）；已学习副注「今日 +N」；待复习副注「累计复习 N 次」（新增 `stats.review_total`，`reviews` 行数，含复习组与练习组评分）。
- **空态与排版**：某时段无作答时模块栏显示「这段时间还没有作答记录」而不是六条横线；宽屏下正确率区在 16:9 的剩余高度里垂直居中，避免空白全堆在卡片底部。

### ⚠️ 升级注意

- 新增表 `qbank_meta`、`qbank_ignored`、`qbank_custom`（启动时 `CREATE TABLE IF NOT EXISTS`）。
- 新增只读接口 `/api/accuracy/summary`、`/api/qbanks`、`/api/qbanks/ignored`，新增写接口 `/api/qbanks/meta`、`/api/qbanks/ignore`、`/api/qbanks/import`；`/api/practice/abort` 语义变更（删除而非标记），调用方不要再假设组还在。
- 追加（20261130c）：`qbank_custom` 增加 `uid` 列（启动自动迁移），新增 `POST /api/qbanks/from-paper`、`POST /api/qbanks/delete`；`/api/qbanks/import` 改为所有登录用户可用，管理员传 `shared=1` 才写共享题集。`/api/qbanks`、`/api/bootstrap`、`/api/next?bank=` 现在都按归属过滤，别人的个性化题库一律 404。
- `/api/workspace` 新增 `card_ratio`、`card_fields` 两项，旧前端不传时按默认值补齐，不会报错。
- 页面导入的题库落在 `qbank_custom`，改名与忽略状态也在库里；`qbanks.json` 仍是构建产物，重新生成不会覆盖改名。

## v1.17.0 — 2026-11-29

### 更新说明（应用内公告原文）

```
本次更新：
新增：模拟考试只分国考、省考两种模式，可按住国考或省考规则混合组卷，也可直接做某一年的整卷真题；答题界面与练习页完全一致（画笔、划线、笔记、收藏、丢弃、答题卡都在），固定「先答后对」，倒计时到点自动交卷，交卷后逐题看解析并自评记忆强度；
新增：管理员可以在设置页按整卷导入试卷，导入后「整卷真题」里能直接选到这份卷，重复导入不会产生重复题；
优化：丢弃已在复习计划里的题时，会同时把它移出复习，待复习数量随之减少；在「已丢弃」里恢复后按原进度回到复习，历史作答记录始终保留；
修复：丢弃复习中的题后，「今日待复习」与复习计划里仍会统计这道题的问题。
刷新页面即可生效。
```

### ✨ 新增：模拟考试重做（国考 / 省考）

- **两种模式**：国考（副省级 135 题 / 地市级 130 题 / 行政执法 130 题）、省考（通用卷 120 题），限时均为 120 分钟。规则写在 `server.py` 的 `EXAM_RULES`，前端不再自己拼题量。
- **两种出题方式**：`混合模拟` 按规则的模块顺序与题量配额抽题（优先没做过的，模块不足时用做过的补齐，绝不出一张缺模块的卷）；`整卷真题` 直接按年份调一份真卷，顺序取 `paper_items.pos`。
- **界面统一**：模考不再有第二套 UI，直接走 `startSession({mode:'exam'})`，因此画笔、框选划线、文字标注、笔记、收藏、丢弃本题、答题卡、暂退、放弃、交卷报告全部与练习页一致。
- **只能先答后对**：`answerMode` 强制 `deferred`，不读设置里的答题模式；交卷前不显示对错。
- **倒计时**：顶栏红色胶囊显示剩余时间，最后 5 分钟转为告警色；到 0 自动交卷（未答按答错计）。截止时间随会话快照持久化，刷新/切后台回来继续走同一条命。
- **成绩归档**：交卷后写一条 `exam_history`（`record_only=1`，只记成绩），判分与记忆曲线仍由报告页自评负责，同一题不会被记两遍进度。

### ✨ 新增：按整卷导入试卷

- `papers` / `paper_items` 两张表（建在题库 `qdb` 里）记录「一份卷子有哪些题、按什么顺序排」。
- 三个入口共用 `paper_import.py`：设置页管理员导入、`POST /api/admin/paper/import`、`python paper_import.py --file …`。
- **幂等**：导入前把题库题干归一化建索引，按题干认领已有题目复用 qid，认不到才新建；重复导入同一份卷子是 `新增 0 · 复用 N`。
- 格式说明见 [docs/试卷导入格式.md](docs/试卷导入格式.md)。

### 🐛 修复：丢弃复习中的题仍在待复习里

- **现象**：一道题进入复习计划后被「丢弃」，抽题不再出现，但「今日待复习」「复习计划」里仍然算它，总览数字和实际能做/该做的题对不上。
- **根因**：丢弃只写 `discarded` 表，抽题时排除；而所有复习口径（`/api/stats`、`/api/review/plan`、`/api/next?mode=review`、掌握度分布、错题本统计）都是直接查 `srs`，没有关联 `discarded`。
- **修法**：新增 `srs_live(alias)` 作为复习池的唯一口径 —— `status!='new'` 且该题不在 `discarded` 里。所有统计、复习队列、正确率聚合、陪伴者摘要都改走它。丢弃本身仍不动 `srs`，所以「已丢弃 → 恢复」后按原来的 `due` 回到复习，`reviews` 里的作答历史一条不少。

### ⚠️ 升级注意

- 新增表 `qdb.papers` / `qdb.paper_items`（启动时 `CREATE TABLE IF NOT EXISTS`，题库只读时静默跳过，模拟考试自动退回「按 `questions.paper` 聚合」的老口径）。
- 新增只读接口 `/api/exam/config`、`/api/exam/papers`（已加入代看白名单），新增写接口 `/api/admin/paper/import`（管理员）。
- 先答后对的交卷改为 6 并发拉取逐题解析（模考 130+ 题一次并发会打爆网关/线程池），行为不变。
- 线上通过接口导入的卷子落在题库文件里，下次发布替换 `kaogong.db` 会消失；要长期保留请命令行导入本地题库并提交。

## v1.16.0 — 2026-11-28

### 更新说明（应用内公告原文）

```
本次更新：
新增：今日回溯里每一组练习都能删除，包括误触交卷的那组；删掉的题回到未作答，以后会重新作为新题出现，这组的题数、正确率、答题用时也一并从统计里扣掉；
优化：删除复习组时，这些题会重新回到待复习，记忆进度撤回到这次复习之前。
刷新页面即可生效。
```

### ✨ 新增：删除整组练习（含已交卷）

- **入口**：今日回溯每个组头右侧的「删除」。此前只允许删没交卷的半截记录，交卷的一律 409。
- **做什么**：删组、删逐题记录、撤回这组交卷时写下的记忆曲线评分（`srs` 整份还原到做这组之前、删掉那条 `reviews` 与 `grade_undo` 快照），并从当天 `study_time` 扣掉这组的逐题用时。题数与正确率走 `practice_items`，删完自然同步。
- **题回到未作答**：评分撤回后 `srs` 回到 `status='new'`，`/api/next` 的新题池重新包含它们。同时清掉服务端 `prefs.seen` 与本机 `kg_seen` 里的这几个 qid，否则「近期已做过」会继续把它们排除（换设备同步回来也一样）。
- **复习组**：撤的是本次复习那一笔，题目回到复习前的到期状态，不是变成新题——这是删组与「重置练习」的分界。

### ⚠️ 升级注意

- `reviews` 新增 `gid` 列（自动 `ALTER`，幂等）。评分请求可带 `gid`（报告页自评、复习作答、超时都会带），删组时按它精确定位要撤的那一条。
- 历史 `reviews.gid` 为空，删组退回「组开始 ~ 组结束 +30 分钟」时间窗查找，且必须通过 `grade_undo.review_id` 校验（= 这题最新一条评分）才撤。**只会撤本组那一笔**；这题之后又复习 / 重练过的，最新一条不属于本组，保留不动。
- 撤评分依赖 `grade_undo`（每题只留最新一份快照），所以同一题在多组重复作答时，只有最后一笔可撤。

## v1.15.0 — 2026-11-26（与 v1.14.0 合并发布）

### 更新说明（应用内公告原文）

```
本次更新：
新增：数据统计新增「首次正确率」曲线与按天模块矩阵，第一次做题的水平变化一眼可见；
新增：陪伴者点开某个人就能进入他的视角，总览、数据统计、错题本、收藏、真题浏览都和他自己打开时一样，页顶保留他的实时答题状态；
优化：各模块、大类正确率拆成「首次」与「复习」两个数字，复习成绩不再混进真实水平；
优化：查看视角下答题与复习入口自动收起，不会误改对方记录，退出即回到陪伴者页；
修复：网络不佳时学习时长可能被重复记录，以及交卷瞬间打开今日回溯会看到一半新一半旧的数据。
刷新页面即可生效。
```

> 本次一次发布两版内容：v1.14.0（数据统计正确率改版）+ v1.15.0（陪伴者共用视角）。公告合并成一份，用户刷新一次即可看到全部变化。

### ✨ 新增：陪伴者「共用视角」

- **点卡片就进对方界面**：陪伴圈里点任意一张卡，直接进入该账号的视角——总览、数据统计、错题本、我的收藏、真题浏览、考点导航全部复用他自己的视图，数据、图表、口径与他自己打开时完全一致。今后这些页面再改版，陪伴者侧**不需要跟着改**。
- **实时答题状态保留在页顶**：新接口 `/api/coach/live` 读进程内存里的答题心跳（3 秒轮询，内容没变不重绘），显示第几题 / 已答几题 / 材料 / 题干 / 四个选项与他选的那项。题干、选项、材料限高滚动，完整内容点「完整习题」看。
- **只读由服务端兜底**：进入视角后前端每个 GET 自动带 `as=<对方 uid>`，服务端在 `need_uid()` 一处把身份换成对方，所以所有读接口天然生效；写操作两道锁——`POST()` 在代看时直接抛错，`do_POST` 见 `as` 一律 403。

### 🔧 变更

- **代看不能碰的路径**（`VIEWAS_DENY`）：`/api/next`（会替对方补 srs 进度行）、账号与密码、管理员、备份恢复、导出导入、`/api/prefs`（偏好属于本机，代看仍用我自己的主题字号）、寄语（双方私密对话）、`/api/teacher/*`（避免链式代看）、`/api/coach/peers`（对方的陪伴圈名单）、推题记录。
- **答题入口一刀切在 `startSession()`**：错题本「只练错题」、收藏「只练收藏」、今日回溯「重做本组」、考点导航、材料组题全部走这个函数，代看时统一提示并返回，不需要逐个按钮改。
- **总览页在代看时收起「开始复习到期 / 练习新题 / 材料组题 / 疑点复核」**，换成一行「答题与复习入口已收起」；各模块卡片的「练习该模块」也一并隐藏，只留浏览真题库与考点导航。
- **侧栏在代看时只留数据类入口**（总览 / 错题本 / 收藏 / 真题浏览 / 考点导航 / 数据统计），练习、复习、模考、设置、陪伴者本身都收起；路由层再拦一次，直接改 hash 也进不去。
- **练习快照按视角分键**：`kg_session_v1` → 代看时 `kg_session_v1:as:<uid>`。否则陪伴者点进练习页会覆盖自己未交的卷子，或把对方的半套卷当成自己的接着做（快照里带 gid）。
- **学习时长与角标**：代看时 `stShouldRun()` 直接返回 false（看别人的数据不算我的学习时长），寄语 / 推题角标不再轮询。
- **退出即复位**：退出查看回到陪伴者页，同时刷新侧栏统计（否则会留着对方的六个数字），并清掉会话级 `VIEWAS`。
- **寄语弹窗在代看下隐藏输入区**：即使将来放开寄语的读接口，也不会出现「以他的名义回复」。

### 🗑 移除

- 旧的独立只读看板 `viewTeacherStudent` / `coachRvCard` / `coachRvItemsHtml` / `loadCoachToday`（约 190 行）已删除——数据区改由共用视图承担，实时卡改由代看外壳承担。

### 🛠 并发与计时加固（同版修复）

并发读同一题组的实测结论与四项加固，都是「两个人同时看一份记录」这条路上会碰到的：

- **学习时长重复记录**：`api_study_time` 原来是 `ms = ms + ?`，没有任何幂等键。弱网下请求已落库、响应却丢了（15 秒超时后前端按设计连本带利重发）就会记两遍。现在前端每次未确认的增量带一个 `rid`，失败重发时不变；服务端 `study_credit(uid, rid)` 主键去重，重复上报只返回当前值、不再累加。流水只留 14 天。
- **交卷瞬间读到混合快照**：`_group_payload` 的「组状态」和「逐题作答」是两条独立 SELECT，别人正好在交卷时会拼出「组已 done、逐题还是旧的」。新增 `read_tx` 上下文（`BEGIN` + 两条查询 + `commit`），只包住需要一致的两条查询，解析卡片留在事务外，避免把写请求堵住。
- **逐题查询补上 uid 约束**：`practice_items` 的读取原来只按 `gid`，安全前提是 `practice_groups.gid` 为主键（已确认）。现在显式加 `AND it.uid=?`，并在结果为空时按 gid 再取一次，兼容早期没写 uid 的行。
- **连接队列 5 → 64**：`ThreadingHTTPServer.request_queue_size` 默认 5，多标签页 + 陪伴者 3 秒轮询同时到达时多余连接在内核队列里排队，12 并发实测出现过一次 517ms 长尾；改 `_Server` 子类后同一压测 p95 从 517ms 降到 200ms 内。
- **断连不再刷 traceback**：浏览器刷新 / 切走时 `ConnectionResetError` 会打一整屏堆栈（`finish()` 阶段的异常不在 `handle_one_request` 里）。补 `handle_error` 静默这三类连接异常，真错误照旧抛出。

并发实测（本地 40 题组、dev 库）：同账号 36 并发读返回内容指纹唯一；本人 + 代看各 16 并发两边完全一致；12 读 + 2 写混跑 6 秒读 530 次写 284 次全 200；交卷竞态 663 次读只出现 `(0, open)` 与 `(40, done)` 两种组合；纯读压测前后 `items / graded / notes / srs` 行数不变。

### ⬆️ 升级注意

- 新增 `study_credit` 表（`ensure_tables()` 启动时自动建，幂等）；`read_tx` 为显式读事务，勿在已有写事务里嵌套调用（内部会检测 `in_transaction` 并沿用）。
- 新增 `/api/coach/live`；`need_uid()` 增加代看分支（线程局部 `_VIEW`，`do_GET` 的 finally 里清理，避免线程复用串号）。
- 前端容器调整：`#app` 拆成 `#coach-shell`（只读条 + 实时卡）与 `#app-body`（所有视图写入）。`const app` 改指 `#app-body`，视图函数无需改动。**以后再往 `#app` 里直接塞内容会绕过代看外壳，注意别这么做。**
- 版本号 `20261126a → 20261126b → 20261126c`，对应 `APP_VER` 与 `kg-app-ver`。

## v1.14.0 — 2026-11-26

### 更新说明（应用内公告原文）

```
本次更新：
新增：数据统计新增「首次正确率」曲线与按天模块矩阵，第一次做题的水平变化一眼可见；
优化：各模块、大类正确率拆成「首次」与「复习」两个数字，复习成绩不再混进真实水平。
刷新页面即可生效。
```

### ✨ 新增

- **正确率总览（首次）**：三格并排——首次正确率、复习正确率、近 30 天首次正确率（含与前 30 天的环比）。下面一张每日首次正确率折线：细线是每日真实值，虚线是 7 日题量加权平滑，底部浅柱是当天首次作答的题量；支持 30 / 60 / 120 天切换。
- **按天 × 模块（大类）矩阵**：最近 14 天（手机 8 天）每天各模块的首次正确率，颜色按 50 / 65 / 80 分四档，格内写百分比；样本只有 1–2 题的格子颜色调淡，避免偶然值被当成趋势。
- **首次 / 复习对比条**：每个模块（大类）一根实色条 = 首次正确率，条上竖线 = 复习正确率，同一把尺子直接比；右侧给两个数字与首次题数。可切「按模块 / 按大类」。

### 🔧 变更

- **正确率口径重做**：旧的各模块正确率来自 `srs.correct / (correct + wrong)` 累计值，复习自评「会了」也会记成答对，复习越多数字越漂亮，跟真实水平脱钩。新接口 `/api/accuracy/v2` 改为读 `practice_items` 的客观选项：
  - **首次** = 每道题最早一次「非复习组」的作答，按首次那天归日；
  - **复习** = 复习组里重新选了选项的作答；
  - 直接看答案 / 超时跳过（没选选项）的题不进分母，避免把「不想做」算成「做错」。
- **限时练习报告的「平时正确率」**同步改用首次口径，与「本次限时」可比。
- 统计页把正确率排到打卡 KPI 之后、学习时长之前——正确率是这一页的主信息。

### ⬆️ 升级注意

- 无表结构变化、不需要迁移；题库不变。
- 首次 / 复习统计依赖 `practice_items`（今日回溯的分组记录）。分组功能上线前的旧作答没有逐题选项，不进新口径，所以首次题数可能小于「已学」题数，属正常。
- 前端版本号 `20261125g → 20261126a`。

---

## v1.13.5 — 2026-11-25

### 更新说明（应用内公告原文）

```
本次更新：
修复：练习新题偶发提示「网络连接失败」，以及做题较多后点「练习新题」进不去的问题。
刷新页面即可生效。
```

### 🔧 修复

- **练习新题报「网络连接失败」**：练新题时前端会把本地「近期做过的题」拼进 `/api/next` 的 `exclude` 参数做跨次去重，而本地缓存上限是 800 条。真到 800 条时 query string 约 8.9KB，越过网关（stgw）请求行 8KB 上限：要么返回 414，要么直接断连——断连时浏览器只抛一个 TypeError，页面就显示「网络连接失败，请检查网络后重试」，看起来像没网。现在前端只发最近 500 条（与服务端上限一致），`ids` 只发 200 条，按最长的 9 位题号估算地址长度约 6KB，回到安全区。
- **降级重试**：`/api/next` 首次失败（弱网瞬断或仍被网关掐断）时，先去掉 `exclude` 再取一次；最坏结果只是这组可能抽到做过的题，不再是整页报错。通用 GET 请求也加了「400ms 后重试一次」，手机切网/锁屏把在途请求掐断时不会立刻报错。
- **服务端去重方向反了**：`exclude` 取的是前 500 条而不是最近 500 条，等于排除最老的 500 道题、最近的反而没排除。改为取尾部 500 条。

### ⬆️ 升级注意

- 无表结构变化、不需要迁移；题库不变。
- 前端版本号 `20261125f → 20261125g`。

---

## v1.13.4 — 2026-11-25

### 更新说明（应用内公告原文）

```
本次更新：
优化：复习答题卡移到页面顶部，选项直接展开，作答后自动展开解析，未作答按 0 也能直接看答案解析；
优化：今日学习时长按「逐题作答 + 看解析」重新统计，总览与今日回溯显示同一口径；
修复：复习完成页「返回总览」点了没反应、完成页题数显示为 0，以及作答后正确选项没点亮的问题。
刷新页面即可生效。
```

### ✨ 优化

- **答题卡置顶**：复习页的答题卡从作答区挪到顶栏下面，一屏内同时看到进度、本组题号、当前题；顶栏压成一行「第 x / n 题 · 已评 n / n」给它让位。手机端宽度不够，答题卡整块隐藏，换题仍用顶栏的上一题 / 下一题。
- **选项固定展开**：去掉复习选项的折叠，题干下面直接是四个选项，点一下或按 1 / 2 / 3 / 4 就作答，不用先按空格。
- **解析自动展开**：揭晓答案（选选项或按 0 / 点「直接看答案与解析」）后解析一起展开，按 0 可再收起。未作答也能按 0 直接看答案与解析，答案不再打码——既然解析都摊开了，答案再糊一层没有意义。
- **正确项点亮**：复习作答后正确选项标绿并显示「✔ 正确」，选错的那一项标红，一眼看出错在哪（此前 `ans-visible` 类没挂到卷面上，两个标记都没生效）。
- **学习时长统一口径**：今日 / 累计学习时长按「逐题作答用时 + 看解析用时」统计，与今日回溯里的答题用时能对上；回溯里每组头的「用时」也改成逐题用时合计，不再用会把锁屏、挂机时间算进去的组计时器。

### 🔧 修复

- **复习完成页「返回总览」点了没反应**：完成页是在 `#app` 里就地渲染的，不改 hash；如果本组是从总览直接点进来的（hash 本来就是 `#/`），`<a href="#/">` 不会触发 hashchange，按钮就成了摆设。现在统一拦截这类返回总览的链接，还在答题页 / 报告页 / 交卷结果里就走 `backToDashboard()`。
- **完成页题数显示为 0**：复习模式不记对错，`tally` 一直是 0，完成页照抄成了「本轮练习 0 题」。现在复习完成页改说「本轮复习 N 题 · 已评掌握程度 M 题」，没评完的会提示还剩几题留在计划里。

### ⬆️ 升级注意

- 新增管理员接口 `POST /api/admin/recalc-study`：按 `practice_items.ms` 重算 `study_time`（`ms = max(原值, answer_ms + review_ms + analysis_ms)`，`analysis_ms` 沿用原值），所以只补漏记、不会把任何一天改小；`dry=1` 只算不写，`uid` 可选只重算单个账号；没有逐题用时的旧日期直接跳过，不清零。服务端启动时按 `settings.study_recalc_v20261125` 标记自动跑一次，本次发布后已对全部历史执行。
- 只改前端与上述接口，无表结构变化、不需要迁移；题库不变。
- 前端版本号 `20261125d → 20261125f`。

---

## v1.13.3 — 2026-11-25

### 更新说明（应用内公告原文）

```
本次更新：
新增：复习时选完选项再选掌握程度，选完自动进入下一题；掌握程度在解析前后各给一次；
优化：选项与解析分成两块可各自折叠，空格展开选项、0 展开解析，1 / 2 / 3 / 4 选 A–D 或掌握程度；
修复：学习时长明显偏少（复习 40 分钟只记到 14 分钟）的问题。
刷新页面即可生效。
```

### ✨ 新增

- **复习流程重排**：题目 → 选项 → 答案 → 掌握程度 ① → 解析 → 掌握程度 ②。选完选项**不再替你定档**，由你自己选掌握程度，选完自动进入下一题；不想看解析就用上面那条档位，看完长解析不用往回滚，解析末尾还有一条。
- **选项与解析各自折叠**：选项默认收起（先自己回忆），按空格或点标题展开；解析只在作答后出现，按 0 或点标题展开。两块独立，收起选项专看解析也行。选项的展开状态在本组内记住，不用每题都按空格。
- **键盘一套流**：空格展开选项，1 / 2 / 3 / 4 选 A / B / C / D；作答后同一个 1 / 2 / 3 / 4 改为选掌握程度，选完自动下一题；0 展开 / 收起解析，← / → 换题，回车在作答后进入下一题。
- 去掉了答题卡下方的「上一题 / 下一题」，只保留顶栏那一处（答题卡仍可直接点题号跳转）。

### 🔧 修复

- **学习时长明显偏少（根因）**：前端每秒把「距上次结算」的增量记进当天学习时长，但单次最多只认 10 秒。手机浏览器省电时会把手上的 1 秒心跳节流到 30–60 秒一次，于是每 60 秒只记到 10 秒——实测复习 40 分钟（组内计时 40.6 分钟、明细用时 34.1 分钟），当天只记到 14.5 分钟。现在单次上限提到 5 分钟，并在每次按键 / 点屏时顺手结算一次，交互越密集误差越小；真正「不在学」的时段仍由「页面不可见 / 离开答题页」挡住，不靠这个截断。
- 答对后不再自动补记掌握程度：离开一题时只保留已选的选项与解析状态，没评档的题留着，下次还排在复习计划里（原先会按「一般」自动补记，等于替用户做了决定）。

### 🗑 删除

- 答题卡内的「上一题 / 下一题」按钮（顶栏已有，模块内重复）。
- 复习「答对自动按一般记档」的默认行为。

### ⬆️ 升级注意

- 只改前端（`static/app.js` / `style.css` / `index.html`）与公告文案，无数据结构变化、不需要迁移；题库不变。
- 前端版本号 `20261125c → 20261125d`。

---

## v1.13.2 — 2026-11-25

### 更新说明（应用内公告原文）

```
本次更新：
修复：复习或练习时点「暂时退出」偶发没反应、退不回总览的问题。
刷新页面即可生效。
```

### 🔧 修复

- **「暂时退出」偶发点了没反应（根因）**：练习与复习都是**就地渲染**、不改地址的，但退出按钮执行的是 `location.hash = '#/'`。从总览「继续上次刷题」、总览/今日回溯就地开练时，地址本来就是 `#/` —— 把 hash 设成同一个值不会产生任何变化，浏览器也就不发 hashchange，路由不跑、页面停在答题纸上。从 `#/study`、`#/today`、`#/review` 这些入口进来时 hash 会变，所以看起来是「偶现」。
- 新增 `backToDashboard()` 统一收口：先 `saveSession()` 落盘，再看当前 hash——不是 `#/` 就交给路由正常跳转；已经是 `#/` 就手动补一遍 `route()` 离开练习页的清理（结算并暂停计时 `pauseClock`、留存本题笔迹 `captureInk`、报告页补写未自评的题 `flushReportGrades`），然后直接渲染总览并补一次 `stSync()` 把学习时长落库。
- 「一题都补不到 → 收工回总览」（丢弃本题的兜底分支）同一处写法，一并改走 `backToDashboard()`。

### 🗑 删除

- 无。

### ⬆️ 升级注意

- 只改前端 `static/app.js`，无数据结构变化、不需要迁移；题库不变。
- 前端版本号 `20261125b → 20261125c`（只改了 `kg-app-ver`，其余 4 处由 `sync_frontend_version()` 启动时自动对齐）。

---

## v1.13.1 — 2026-11-25

### 更新说明（应用内公告原文）

```
本次更新：
新增：复习页答题卡，能看到本组全部题目并点题号直接跳题；
优化：复习可改掌握程度，答对不再自动跳题，停在本页看解析、改档位；
修复：中途退出练习后总览「今日学习时长」偏少、复习计划今日待复习偶发对不上的问题。
刷新页面即可生效。
```

### ✨ 新增

- **复习答题卡**：与练习「先答后对」同款。本组题目全部平铺成题号，已评的按档位着色（忘记红 / 困难黄 / 一般蓝 / 熟悉绿）、当前题高亮，点任意题号直接跳过去；答题卡下方是「← 上一题 / 下一题 →」，顶栏那两个小箭头保留作快捷。上一版只有顶栏箭头，窄屏只露 ← →，题一多也没法定位，于是被当成「功能没出现」。
- 记完或改完档位，答题卡上的题号颜色与「已评 n / m」就地刷新，不用重绘整页。

### 🔧 修复

- **前端版本号漏改，新功能加载不出来（v1.13.0 回归）**：版本号一共散在 5 处——`index.html` 的 `kg-app-ver`、`style.css?v=`、`app.js?v=`、「强制加载最新版本」链接，以及 `app.js` 里的 `APP_VER`。上一版只改了 meta，app.js 仍带着旧版本号，自愈逻辑一比对发现不一致就把页面跳到旧地址，用户刷新多少次看到的都还是旧界面，于是「上一题 / 下一题」压根没加载出来。
- 现在新增 `sync_frontend_version()`：启动时以 meta 为唯一来源，把其余 4 处自动对齐，只在真的不一致时才写盘（幂等）。以后发版只手改 `kg-app-ver` 一处。

### 🗑 删除

- 无。

### ⬆️ 升级注意

- 无数据结构变化，不需要迁移；题库不变。
- 前端版本号 `20261125a → 20261125b`（5 处已统一）。

---

## v1.13.0 — 2026-11-25

### 更新说明（应用内公告原文）

```
本次更新：
新增：复习时可点「上一题 / 下一题」跳题，跳回去还能改这道题的掌握程度；
优化：答对不再自动跳题，停在本页看解析、改档位，点「下一题」才前进；
修复：中途退出练习后总览「今日学习时长」偏少、复习计划今日待复习偶发对不上的问题。
刷新页面即可生效。
```

### ✨ 新增

- **复习跳题**：复习到期（含「再复习今天做过的题」）的顶栏多了「← 上一题 / → 下一题」，键盘 ← / → 同效。跳回做过的题会还原当时的选项、解析展开状态和已记档位，不会变成一张空白题。
- **改掌握程度**：跳回一题后点其它档位就是改评。服务端先把这题**最近一次评分整份撤回**（SM2 状态、对错计数、错题本连续次数），再按新档位重算一次，所以改两次记忆曲线也不会被连推两三次；评分历史里始终只留最后一条。
- **改评快照表 `grade_undo`**：每题只留最新一次评分前的 srs 状态，配 `review_id` 确认「要撤的就是那条」，撤回即删。用户库自动建表，老库启动时补建。

### 🔧 修复

- **总览学习时长偏少（根因）**：计时是否启用以「当前 hash 在不在白名单」判断，而练习是就地渲染的——从总览「继续上次刷题」、今日回溯「重做本组」进入的练习**不改 hash**，整组时间一秒都没计。现在改成「答题页（计时胶囊）在屏幕上」优先判断，交卷报告页也算「看解析」，与 hash 无关。
- **上报丢时间的两个口子**：① 服务端返回非 2xx 时前端也把增量记成「已上报」，网络抖一次就白丢一段；② 一次请求挂住会让后续上报全被 `sending` 挡住。现在只有明确回 `ok` 才记已上报，请求带 15 秒超时，失败连本带利重发。
- **离开页面强制落库**：离开学习页不再受「攒够 1 秒才上报」限制，几百毫秒也落库；心跳从 20 秒缩到 10 秒。
- **复习计划今日数与总览对不上**：`/api/review/plan` 用 SQLite 的 `date('now')`（UTC），总览用服务端本地日期，东八区每天 00:00–08:00 差一天（总览待复习 55、复习计划今天 0）。统一改用本地 `today()`。
- **同一题重渲染重复计入本组已答**：练习题自评后重渲染会给 `tally` 再加一次，超时的题也是；改为按题号只计一次。

### 🗑 删除

- 无。

### ⬆️ 升级注意

- 用户库新增表 `grade_undo`（开启即自动创建），不需要手动迁移；题库无结构变化。
- 从 v1.12.0 之前的全库快照恢复时，恢复完成会自动补建新表，无需重启。
- 前端版本号 `20261124g → 20261125a`；公告内容由 `APP_RELEASE_NOTES` 决定，发版即推送一次。

---

## v1.12.0 — 2026-11-24

### ✨ 新增

- **每题新增「🤖 AI解析」**：解析区最上方多一块结构化解析卡片——题干骨架 → 逐项判定（每个选项为什么选 / 为什么排除，✓ 绿色、✗ 红色）→ 可迁移方法 → 避坑提醒 → 可直接抄进错题本的笔记。答题页、交卷报告、完整标注页三处同时出现。
- **解析存表格不存图片**：内容以 JSON 存在题库 `questions.ai_json`，前端渲染成表格。同样内容若做成 PNG，2.8 万题约 1.4GB 且不能搜索、不能复制；表格方案约 55MB，可全文搜索、可复制、手机自动折行。
- **批量生成工具 `tools/ai/build_ai_analysis.py`**：走兼容 OpenAI 协议的接口，支持按模块 / 大类 / 指定题号灰度，断点续跑（已生成的自动跳过），并发数与模型可配，附 `--stats` 覆盖率看板和 `--dry` 单题试跑。生成结果同时可 `--out` 导出 JSON 备份。
- **离线导入工具 `tools/ai/import_ai_analysis.py`**：按约定 JSON 结构写入 `ai_json`，入库前逐题校验结构、比对答案（与题库答案不一致时以题库为准），支持 `--dry` 只校验不落库。
- **题库新增三列**：`ai_json`（解析内容）、`ai_model`（生成模型）、`ai_at`（生成时间），便于按模型或时间重跑。
- **复习到期可以直接点选项作答**：点对即按「熟悉程度 3（一般）」写入记忆曲线并自动进入下一题（留 350ms 看得清对勾）；点错留在本题展开解析、不跳转，由自己再自评。两种结果都会落进该题的作答历史——答案旁的「历史 xx」和今日回溯的「你的选择」都能看到，不再只留一句「遗忘」。不想作答的，自评区仍可凭回忆直接给档位，也可以点「🙈 直接看答案与解析」先核对。

#### 题库数据更新（本次随版本生成）

- **题库已批量生成结构化 AI 解析**：本地题库 27,778 题中，**17,132 题**写入了 `ai_json`，覆盖全部 10,131 道无配图题（100%）；10,647 道含图题按约定跳过（模型看不到图会编答案）。这是题库内容数据的一次更新，不是代码依赖——只写题库 `kaogong.db`，不碰用户库。
- **分模块覆盖**：政治理论 1,068/1,084（98.5%）、言语理解与表达 6,606/7,229（91.4%）、常识判断 4,282/4,844（88.4%）、判断推理 4,852/7,749（62.6%）、数量关系 256/3,223（7.9%）、资料分析 57/3,649（1.6%）。后三个模块覆盖率低是因为题目大量配图被主动跳过，不是生成失败。
- **数据质量**：全部解析含「逐项判定 + 可迁移方法 + 避坑提醒 + 笔记」结构；整库 `integrity_check` 通过，JSON 损坏 0、AI 答案与题库答案不一致 0。少量模型输出残缺的题经多轮补跑与人工补齐，无遗漏。
- **许可边界**：题库及配图不在 Apache-2.0 内，这份 AI 解析数据属于题库内容改动，**只保留在本地题库并随应用发布，不提交进本 GitHub 仓库**，题库分卷 `kaogong.db.part-*` 保持上游原样（详见[许可](#许可)）。别人克隆仓库后需自行跑脚本生成。

### 🔧 修复

- **复习里「直接看答案」不再被算成答错**：没选选项、只是揭晓答案时不写作答流水，今日正确率与历史答案不再被这次「核对」污染。

### 🗑 删除

- 无。

### ⬆️ 升级注意

- 题库 `kaogong.db` 新增三个字段（`ai_json` / `ai_model` / `ai_at`），老库启动前需执行一次 `ALTER TABLE`；已有版本可直接用 `python tools/ai/build_ai_analysis.py --stats` 验证三列存在。
- **不生成也不影响使用**：没有 `ai_json` 的题，「AI解析」区块整块不渲染，其余解析与原有功能完全不变。
- 生成脚本只写题库、不碰用户库，学习进度、笔记、复习计划不受影响；写库前需先停 `server.py`（SQLite 单写者）。
- 用户库结构无变化，无需迁移。

---

## v1.11.0 — 2026-11-24

### ✨ 新增

- **左侧功能栏可以自己排序**：设置页新增「🧭 左侧功能栏排序」，用 ↑ ↓ 把常用功能挪到最上面，改完立即生效；电脑端竖栏与手机端顶部横条共用同一份顺序，并随账号偏好同步到其它设备，随时可「恢复默认顺序」。新增功能会自动补在末尾，老账号升级后顺序不变。
- **陪伴者可以看陪读的「今日回溯」**：陪读详情页的「✅ 今日已练习」现在可点，直接展开今天的每一组练习；逐题显示当时选了什么、对没对、用时多久，**陪读写过的笔记直接显示在题干下面**（组头还会标出这组有几条笔记）。样式与陪读自己看到的「今日回溯」完全一致，仍然只读，不能改任何记录。
- **正确答案旁边回顾历史选择**：做题 / 复习揭晓答案后，「正确答案：C」右边多一行极小的「历史 C·B·A」——这道题以前每次选的是什么、对没对一眼可见，鼠标停上去看每次的具体时间；最多显示 5 次，多的折成「+N」。复习模式下答案未揭晓时这行不出现，不会提前提示。

### 🔧 修复

- **陪伴者「最近作答」停在几小时前**：原来只读 `reviews` 表，而先答后对（交卷后未自评）的作答只写进练习分组明细，于是刚练完的一整组在陪伴者端完全不出现（实测今日已练习 89，最近作答却停在 3 小时前的 08:02）。现在「最近作答」「累计作答」「正确率」「最近学习时间」统一改读同一份作答流水（练习分组明细 + 分组前的旧 `review` 记录，按题按天去重），与「今日已练习」「今日回溯」逐组对得上（实测三者都是 89）。
- **陪伴者看板累计数字偏小**：同上，累计作答从 133 修正为 163，正确率随之重算。

### 🗑 删除

- 无。

### ⬆️ 升级注意

- 数据库结构无变化，无需迁移；`navOrder` 作为普通偏好存进 `user_settings`，未设置过的账号沿用默认顺序。
- 陪伴者接口新增 `GET /api/coach/today`、`GET /api/coach/group`（只读，权限沿用双向陪伴关系）；`GET /api/question` 的题卡新增 `choice_hist` 字段。

---

## v1.10.0 — 2026-11-24

### ✨ 新增

- **「我的笔记」三处常驻**：练习（边答边对 / 先答后对 / 复习到期）、交卷后的看解析、完整标注页都直接显示同一个笔记模块，不用先点「📝 笔记」；三处读写服务端同一份数据，任一处改动，另外两处即时一致。
- **笔记自动保存，没有保存按钮**：停笔约 0.7 秒自动落盘，失焦立即保存；切换题目、刷新、关掉浏览器都不会丢（离开前用 `sendBeacon` 兜住最后一次输入）。框下显示「已自动保存 · 月-日 时:分」，保存失败时保留文字并自动重试，最多两次。
- **答题页直接带笔记**：`GET /api/next` 的题卡附带本题笔记，做题时就能看着笔记答题或补写。
- **真题浏览按题库分类**：顶部新增题库切换条（全部题库 / 内置真题库 / 各导入题库），选中导入题库后按它自己的分类（如「题集 01 套」）浏览；`GET /api/browse` 支持 `bank` / `group`，`GET /api/bootstrap` 返回题库清单。
- **导入题库元数据 `qbanks.json`**：由 `tools/qbank/build_qbanks.py` 从导入 JSON + 合并计划生成「题库 → 分类 → 成员题号」，再导入新题库时重跑一次即可，服务端启动时只读加载。

### 🔧 修复

- **导入题库的题在列表里是空白**：这些题没有考点名、地区、年份，列表、题头、搜索结果显示为「题库 · 题集 · 第 N 题」。
- **题库筛选恒为空**：成员题号超过分块阈值时，多个 `IN` 分块被 `AND` 拼接（等于取交集），现改为并集。
- **笔记未保存就切走会丢**：输入中的草稿按题缓存在内存里，重渲染、翻题、切页回来仍在（现已改为自动保存，见上）。

### 🗑 删除

- **练习页的「📝 笔记」按钮与折叠区**：笔记改为常驻模块，不再需要展开。
- **「保存笔记」按钮**：改为自动保存，按钮与 Ctrl+Enter 都不再需要（快捷键仍可直接落盘）。

### ⬆️ 升级注意

- `qbanks.json` 随仓库提供（只有题号，不含题目内容）；没有这个文件时按「没有导入题库」运行，真题浏览不受影响。
- 数据库结构无变化，无需迁移。

---

## v1.9.0 — 2026-11-24

### ✨ 新增

- **练习顶栏两个出口**：「⏸ 暂时退出」保住本组进度回总览，可点「继续上次刷题」接着做；「✕ 放弃」结束本组、不再继续，已作答的题留在回溯里标「已放弃」。
- **今日回溯可删未完成记录**：没交卷或已放弃的组，组头右侧有「删除」，可清掉整条记录；已交卷的记录不提供删除。
- **丢弃自动补同类题**：丢弃一题后按同模块 + 同一大类补一道（优先没做过的），补回同一题位，本组题数保持不变；补不到时按少一题处理并提示。
- **学习时长分段计时**：总时长拆成「做题 / 看解析 / 复习」三段，新增 `GET /api/study-time/stat`，数据统计页多出「学习时长构成」模块（今日、累计、近 14 天堆叠柱）。
- **口径统一**：今日回溯「完成题数」、总览「今日已练习」、热力图、打卡、陪伴者看板全部改为「已判分题数」，同一题在不同组各算一次。

### 🔧 修复

- **总览与今日回溯的练习数对不上**：旧口径用 `COUNT(DISTINCT qid)` 统计，同一道题在两组里重做会被并成一题（生产账号当日 74 vs 89），现统一按判分次数统计，两处都是 89。
- **今日回溯「共练习题数」把没作答的题位也算进去**：5 组各 15 题只做了 89 题，旧版显示 105；现在首卡显示完成题数，未作答的题单独在下方说明里标出。
- **丢弃题后本组少一题**：原来是直接 `splice` 掉，练习页进度条的题数会跳；现在由服务端补题，题数、题号都稳定。
- **今日题目今日不复习**：`mode=review` 与 `mode=mix` 增加 `date(last_review)<>今天` 条件，刚做完的题不会被自动抽回来；当天想重做仍可走「错题重练 / 再练今天答错的题 / 重做这组」。
- **回溯组头改为 `div[role=button]`**：原来组头是 `<button>`，无法内嵌删除按钮；键盘 Enter / Space 仍可展开。

### 🗑 删除

- **「放弃」不再删除本组记录**：改为 `state='aborted'` 标记。删记录会让「今日已练习」随放弃倒退，看起来像白做了；想彻底清掉用回溯里的「删除」。
- **移除「答题 + 看解析」两段式时长文案**：改为三段口径，旧记录的时长归到「旧记录（未拆分）」。

### ⬆️ 升级注意

- 数据库自动迁移，无需手工操作：`study_time` 增加 `answer_ms / analysis_ms / review_ms`，`practice_items` 增加 `dropped`。
- 本版之前的学习时长只有总数，统计里显示为「旧记录（未拆分）」；从本版起新产生的时长按三段记录。
- 备份 JSON 的 `study_time` 增加三段字段，导入旧备份时按较大值合并，不会把已有拆解冲掉。

---

## v1.8.1 — 2026-11-23（未发布，已并入 v1.9.0）

> 这一版的改动与 v1.9.0 同批发版：练习两个出口、回溯可删半截记录、「今日题目今日不复习」、组头改为 `div[role=button]`。
> 其中「放弃时删除整组记录」的做法在 v1.9.0 改为标记 `aborted`，原因见 v1.9.0 的「删除」一节。

---

## v1.8.0 — 2026-11-23

> 主题：**答题时可以直接写字。**
> 以前只能在题干上划线、用画笔画圈，想写一句「先看材料」「数字核对两遍」只能另外记。
> 这一版给答题纸加了文字标注：双击落点就出现光标，写完回车即落笔。

### ✨ 变化

| 功能 | 现在怎么做 |
| :--- | :--- |
| ⌨️ **双击写字** | 练习与复习界面上，左键双击答题区任意位置，落点处直接出现带光标的输入框；没开画笔时双击答题纸空白处同样可用（双击正文仍是浏览器选词） |
| 🅣 **文字工具** | 工具条新增「T 文字」、手机悬浮钮新增第三枚「T」：开启后单击落点即可写字，适合连续标注；手机长按该钮可调字号 |
| 🎨 **颜色跟随画笔** | 文字颜色与当前画笔颜色始终一致；编辑中切换颜色，输入框里的字会同步变色，落笔即为新颜色 |
| 🖱️ **滚轮调字号** | 输入状态下滚轮直接改字号（屏幕提示当前 px），不会连带缩放画布 |
| 📝 **记住上次字号** | 默认 **16px**（与正文文字接近），每次调整后写入本地，下次双击沿用上一次的大小；范围 10–72px |
| ↩️ **可撤销** | 落笔后与手写笔迹一样可撤销/回退；文字写进画布，随题目保存，切题回来、刷新续做都在 |

### 🔧 行为与修复

- **双击落点不再留小黑点**：画笔改为「真正落墨时才记撤销点」，双击时的两次空点击不产生墨迹、也不污染撤销栈。
- **写到纸边自动折行**：按可用宽度逐字折行，长句不会画到画布外面被裁掉。
- **只收纯文本**：粘贴时剥掉外部样式，避免把网页字体、颜色带进画布。
- **与既有手势互不干扰**：文字框内的点选/拖选不触发作答、不触发框选划线；`Enter` 落笔、`Esc` 取消、点别处自动落笔。

### ⬆️ 升级注意

- 无数据库结构变化，直接替换代码即可；已有笔迹、划线、备份与管理员配置都不受影响。
- 文字标注保存在浏览器本地的本次答题笔迹里（与画笔一致），不写入服务端题库。

---

## v1.7.2 — 2026-11-23

> 主题：**公告终于有了自己的底图。**
> 原来的公告弹窗只有一层阴影、没有背景色，文字直接浮在遮罩上，背后内容一花就难读。
> 这一版给它补上半透明纸面，并把头部、正文、底部重新排了一遍。

### ✨ 变化

| 功能 | 现在怎么做 |
| :--- | :--- |
| 📢 **公告弹窗** | 半透明纸面 + 背景模糊：底下的页面透得出来但被虚化，文字始终清楚；头部是图标 +「管理员公告」标签 + 标题，底部左右分列发布时间与「知晓」按钮 |
| 👀 **发布前可预览** | 管理员的发布卡片新增「预览效果」，用当前填写的标题和正文直接渲染真实弹窗，不用先发出去再改 |
| 🌗 **深浅两套皮肤** | 日间是暖白半透明纸面，夜读模式换成深色半透明面板，边框、阴影、徽章透明度分别调整 |

### 🔧 行为与修复

- **公告弹窗原本没有底图**：`.modal` 只设置了阴影，没有 `background`，等于文字飘在遮罩上。现在补上 84% 不透明度的纸面与 `backdrop-filter` 模糊；不支持背景模糊的浏览器通过 `@supports` 退回不透明纸底，优先保证可读。
- **遮罩层加轻模糊**：背后页面退成底图，弹窗成为视觉主体；遮罩透明度同时加深一档。
- **图标改用内联 SVG**：原先的 📢 emoji 在部分 Windows 字体里渲染成彩色方块，换成描边图标准确可控。
- **窄屏适配**：视口 ≤560px 时压缩内边距、标题降一档字号，底部时间与按钮允许换行。
- **正文区独立滚动**：长公告在弹窗内滚动，标题与底部按钮保持固定，不会一起被滚走。
- **发布卡片**：新增正文字数统计，发布后自动归零。

---

## v1.7.1 — 2026-11-23

> 主题：**备份只留对自己有用的那一份，管理员只留一个。**
> v1.7.0 把路径配置删干净了，但个人快照还按天堆 7 份、管理员页还留着「备份根目录」的位置，
> 更麻烦的是启动逻辑会自己造一个 `admin/123456` 管理员。这一版把这三件事都收掉。

### ✨ 变化

| 功能 | 现在怎么做 |
| :--- | :--- |
| ☁️ **个人云端快照** | 每天 0 点自动保存一份，**账号下只保留最新这一份**；「立即保存到云端」直接覆盖上一份 |
| 🗄 **管理员全库快照** | 彻底移除「全库备份根目录」输入框与接口，页面不再显示「按账号独立快照」表；全库快照仍保留最近 7 份 |
| 👤 **管理员账号** | **全库唯一**：程序不再自动创建管理员，不再清库重建 `admin/123456`；页面显示「当前唯一管理员」 |

### 🔧 行为与修复

- **删掉会造管理员账号的启动逻辑**：原 `ensure_admin_baseline()` 会在首次启动时清空所有账号并重建 `admin/123456`，既多造一个管理员，也有误清线上数据的风险。现改为 `ensure_single_admin()`：只读现有账号、不新建、不改密码。
- **多管理员自动收敛**：库里若出现多个 `role='admin'`，保留最早创建的真实账号（内置用户名 `admin` 视为旧版本遗留），其余降为普通账号；一个都没有时只告警，可用 `KAOGONG_PROMOTE_USER=<用户名>` 显式指定。
- **注册永远不造管理员**：注册接口显式检查 `role='admin'`，**只要库里已存在管理员账号，后续注册一律是普通账号**；仅当「既没有管理员、也没有任何账号」时，第一个注册者才成为唯一管理员（否则新部署没人能进管理面板）。即使库里只剩普通账号而暂时没有管理员，也不会把新注册者提为管理员，只会打印告警。同一瞬间的并发注册也只允许一个拿到管理员角色。
- **唯一管理员不能注销自己**：避免删完最后一个管理员后没人能管理系统。
- **旧的多份个人快照**：升级启动时会自动整理，每个账号只留最新一份。

---

## v1.7.0 — 2026-11-23

> 主题：**备份只留两个入口，不再让人猜「路径」是什么。**
> v1.6 的备份能用了，但入口太多、含义还互相打架：管理员要填「服务进程能访问的路径」，
> 普通用户也要填「个人备份目录」，而线上部署里这两个路径其实都在服务器上，用户既看不到也改不了。
> 这一版把路径配置整套删掉，备份统一存服务端，个人只保留「云端快照」和「本地 JSON」两种。

### ✨ 变化

| 功能 | 现在怎么做 |
| :--- | :--- |
| 📁 **备份路径** | 移除「全库备份根目录」「个人备份目录」设置与接口。备份只写 `data/backups/kaogong-<实例标识>/`，需要本机副本就点「下载」 |
| ☁️ **个人云端快照** | 跟随账号，每天 0 点自动一份（保留 7 天）；可「立即保存到云端」、下载、恢复、删除 |
| 💾 **个人本地备份** | 设置页下半部分独立成「导出到本机（.json）/ 从本机文件恢复」，不再和云端快照混在一起 |
| 🗄 **管理员全库快照** | 每天 0 点自动一份整库快照（保留 7 份）；可立即创建、下载、恢复、删除；不再显示按账号的快照表 |
| ♻️ **旧备份收编** | 升级时把散落在旧路径、`backups/` 根目录、`backups/accounts/` 的快照统一搬进实例目录，并删除 `backup_local_path` / `personal_backup_path` 设置 |

### 🔧 行为与修复

- **每日快照不再漏天**：以前靠「看到跨过零点」触发，0 点服务没跑就整天空缺；现在用 `settings.last_daily_snapshot` 记日期，启动后发现当天缺失会立即补做，失败每 60 秒重试。
- **快照列表看得见全部**：旧版本把快照放在 `backups/` 根目录时列表扫不到、下载却能扫到，属于"看得见和取不到不一致"；现在统一目录，列表带「每日自动 / 手动创建 / 导入前保护 / 恢复前保护」标识，校验失败的会标出来并禁用恢复。
- **失败就是失败**：快照写入后做 `PRAGMA integrity_check`，失败会删掉半截文件并返回错误，不再出现"提示成功但文件是坏的"。
- **账号删除清快照**：删除账号（管理员删除或本人注销）时一并删除该账号的云端快照目录，避免服务器留下已注销账号的数据。
- **越权防护**：个人快照的列表 / 下载 / 恢复 / 删除全部由 token 取 uid 拼路径，`account-YYYYMMDD.json` 之外的名称（含 `../`）一律 400；实测其他账号拿不到、删不掉同名快照。

### ⬆️ 升级注意

- 升级后第一次启动会自动整理历史备份，日志会打印 `[backup] 已废弃备份路径设置，收归快照 N 份`；如果原来配置的路径已不存在，只清设置、不影响服务启动。
- 备份仍然只在服务器上。**每次发布前请用管理员「立即创建快照」+「下载」取回本机并核验文件非零。**

---

## v1.6.0 — 2026-11-23

> 主题：**数据自己手里有一份。**
> 用户库不再「只活在服务器上」：服务端每 30 分钟自动留全库快照（保留 20 份），
> 设置页新增「备份与恢复」，可把本人全部学习数据导出成 JSON、随时导入找回。
> 同时清理了项目根目录残留的旧 `users.db`（避免它哪天又"复活"成线上库）。

### ✨ 新增

| 功能 | 说明 |
| :--- | :--- |
| 💾 **完整数据备份（设置页）** | 「导出完整备份 (.json)」把本人账号的复习进度、复习历史、错题计数、收藏、笔记、疑点、弃题、考试记录、每日学习时长导出为一个 JSON；「从备份恢复」可把它合并回当前账号（换设备、误清空、换服务器都能用） |
| 🗂 **全库自动快照** | 服务端启动时 + 每 30 分钟检查一次，库有变化就用 SQLite backup API 留一份一致性副本到 `data/backups/`，自动保留最近 20 份 |
| 🧹 **旧库自动归档** | 启动时若项目里还残留旧的 `users.db`（里程碑遗留），不再留在源码目录，而是移到 `data/backups/legacy-*.db` |

### 🔧 恢复语义（重要）

- 导入按 **qid** 合并，同一题以 `last_review` **较晚**的一方为准，答对/答错次数取较大值 —— 不会用旧备份盖掉更新的进度。
- 复习历史按 `qid + ts` 去重，重复导入不会产生重复记录。
- 备份只含本人账号数据，不含密码哈希与他人信息。

---

## v1.5.0 — 2026-11-23

> 主题：**发布更新不再动用户数据。**
> v1.4.0 上线后线上账号无法登录，根因不是密码校验，而是**发布时把本地开发库
> `users.db` 一起打包上传，覆盖了线上真实用户库**。这一次把用户库挪出「源码目录」，
> 从机制上断掉这条路。

### 🐞 事故与根因

**现象**：v1.4.0 发布后，线上既有账号（含 `huihui2000`）登录提示「用户名或密码错误」。

**根因**：发布是把**整个项目目录**打包上传到沙箱。用户库原本位于项目根目录 `users.db`，
它虽被 `.gitignore` 排除（不进 Git 仓库），但**发布打包不看 `.gitignore`** —— 本地那份
（几百 KB、含开发期测试账号的快照）每次上线都会覆盖线上用户库，线上此后新注册的账号
与学习记录随之消失。

| 层 | 之前 | 现在 |
| :--- | :--- | :--- |
| 用户库位置 | 项目根目录 `users.db` | 线上 **`data/users.db`**；本地开发 **`dev-data/users.db`**（用 `KAOGONG_USER_DB` 指定） |
| 发布打包 | 会带上 `users.db`，覆盖线上 | 两个目录本地都**不产生线上那份文件**，上传的只有代码与题库，线上数据原样保留 |
| 老库兼容 | — | 首次启动若只有根目录 `users.db`，**自动迁移**到当前数据文件（幂等，只做一次） |
| 自定义位置 | — | 支持 `KAOGONG_USER_DB=/abs/path` 指定任意数据文件 |

### 🔧 迁移说明

- 升级后首次启动日志会打印 `[db] 用户库已迁移到独立数据文件: .../data/users.db`。
- 迁移只在 `data/users.db` **不存在**时执行一次；之后的发布不会再用上传的 `users.db` 覆盖它。
- 备份口径不变，仍是「拷一个文件」，只是路径从 `users.db` 变成 `data/users.db`。

### ⚠️ 数据说明

本次事故中，v1.4.0 覆盖动作发生在服务端，被覆盖前的线上用户库没有留存副本，
**受影响的账号学习记录无法从服务端恢复**。账号本身已重新建立，可正常登录使用。

---

## v1.4.0 — 2026-11-23

> 主题：**让练习更可控、复习更省事。**
> 刷题时能「丢掉」不想要的题（且不再被抽到）、随时回总览续进度；
> 复习时不必先看选项和解析，直接自评就能跳下一题；
> 数据统计的热力图从 5 档粗糙分级换成 8 档细腻配色。

### ✨ 新功能 1：练习时可以「丢弃该题」

- 练习页题头新增 **🚫 丢弃**（详情页同样可丢弃 / 恢复），确认后本题立刻从本组队列消失。
- 服务端新增 `discarded` 表与 `POST /api/discard`；**新题 / 混合 / 错题重练 / 复习到期 /
  收藏 / 材料组题 / 指定 ids** 全部抽题路径都排除已丢弃的题，「未学新题」计数同步扣减。
- 真题浏览页顶部新增 **「🚫 已丢弃 N」** 入口：列表带「已丢弃」标签与 **↺ 恢复** 按钮，
  恢复后重新回到抽题池；普通浏览列表里丢弃题也会带标记显示，不会"凭空消失"。

### ✨ 新功能 2：练习页「返回总览」

进度条右侧新增 **⌂ 总览**：跳转前先保存本组进度，总览页随即出现
「继续上次刷题（剩 N 题）」，随时接着做，不必担心退出丢进度。

### ✨ 新功能 3：复习时直接自评掌握度

复习模式一进来就在题干下方显示 **忘记 / 困难 / 一般 / 熟悉** 四档，
**无需先揭示选项与解析**，点一下（或按 `1` `2` `3` `4`）即写入记忆曲线并跳到下一题；
想核对答案再点上方「🧠 先回忆…」，两条路径互不干扰。

### 🎨 优化：练习热力图更细腻

| 项 | 之前 | 现在 |
| :--- | :--- | :--- |
| 分级档数 | 5 档（固定阈值 1/5/10/20） | **8 档**（按实际练习日的分位切分） |
| 配色 | 单色系深绿 | 青 → 翠绿 → 黄绿 → **金/琥珀**，暗色与亮色各一套梯度 |
| 日期键 | `toISOString()`（UTC，东八区整体错一天） | 本地日期，格子与"今天"对齐 |
| 信息 | 仅格子上色 | 卡片头显示「N 天有练习 · 共 X 题 · 最猛的一天 Y 题」，悬停显示日期星期与题量 |

### ⬆️ 升级注意

- `server.py` 有改动（新表 `discarded` + 新接口 `/api/discard`），**部署后需重启一次 Python 服务**。
- 前端版本串 `20261122c` → `20261123a`，老客户端会自动拉新，无需手动清缓存。
- 旧数据无需迁移：`discarded` 表在启动时 `CREATE TABLE IF NOT EXISTS` 自动建好。

---

## v1.3.1 — 2026-10-23

> 主题：**把"打开是空白 / 停在加载中"这件事从根上解决。**
> 那个提示"页面没有正常加载完成，通常是缓存导致"其实是旧版的一个兜底提示，
> 它只说对了现象、说错了原因——真正的原因是接口失败后前端把异常吞掉，
> 页面就永远停在"加载中…"。这次连缓存机制里的隐患一起清了。

### 🐞 修复 1：页面停在"加载中…"（真实原因：异常被吞）

**现象**：打开应用后主区域一直显示"加载中…"，8 秒后弹出"页面没有正常加载完成，通常是浏览器里残留的旧版本缓存导致"。

**根因**（不是缓存）：

```js
async function API(p) {
  const r = await fetch(withUrl(p));
  if (r.status === 401) { onExpired(); return {}; }   // ← 失败返回空对象
  return r.json();
}
```

接口一旦返回 401（登录态失效）或网络抖动，`API()` 给调用方的是一个空对象 `{}`；
`viewDashboard()` 紧接着执行 `s.due_by_module.forEach(...)`，对 `undefined` 调 `forEach` 抛 `TypeError`；
而这个调用链**没有任何 catch**，于是渲染中断，`#app` 永远停在上一帧的"加载中…"。

**修复**（三层）：

| 层 | 改动 |
| :--- | :--- |
| 接口层 | `API()/POST()` 失败时抛出带语义的 `ApiError`（区分网络失败 / 401 / 5xx / 数据异常），不再返回 `{}` |
| 路由层 | `nav()` 包一层 try/catch，任何视图抛错都渲染"出错了 + 重试按钮"，绝不白屏 |
| 视图层 | 对可选字段做兜底（`(s.due_by_module \|\| [])`），旧后端返回的残缺数据也不会炸 |

### 🐞 修复 2：数据库健康检查会锁死写入

上一版把 `PRAGMA quick_check` 放进运营面板接口，实测：

| 场景 | 结果 |
| :--- | :--- |
| 1.8 GB 的 `users.db` 上 `quick_check` | **114 秒** |
| 放在 HTTP 请求里 | 面板 health 接口稳定超时 180s+ |
| 挪到后台线程 | 期间游客登录直接 `database is locked` → 500 |
| 挪到独立进程 | 仍持共享锁 14.8 秒，写入照样失败 |

根因：本项目跨库原子性依赖回滚日志的 super-journal（**不能开 WAL**），
而 `journal_mode=delete` 下任何全库扫描都会持共享锁把写入全挡在外面。
结论：**全库扫描注定无法和线上服务共存**，它不该是面板的一部分。

**修复**：改为离线快检脚本 `tools/qa/check_integrity.py`，只做毫秒级无锁检查
（可打开、页数、关键表行数、能否 100ms 内拿到写锁），结果写 JSON，面板只读文件。

| 指标 | 之前 | 现在 |
| :--- | :--- | :--- |
| 面板 health 耗时 | 超时 >180s | **0.24s** |
| 并发写入 | `database is locked` | **正常** |
| 快检自身耗时 | 114s | **0.14s** |

需要全库扫描时（如迁移前）用 `python3 tools/qa/check_integrity.py --full`，**必须先停服务**。

### 🔧 修复 3：SW 版本号改为单一来源

`sw.js` 里的 `SW_VER` 原先需要手改，且容易和 `index.html` 的 `kg-app-ver` 不一致。
现在服务端下发 `sw.js` 时自动把 `__APP_VER__` 替换为 `index.html` 里的真实版本号，
版本号只有一处需要维护。版本串升至 `20261023a`，老客户端会被强制拉新。

### ⬆️ 升级注意

前端版本串变了（`20261022b` → `20261023a`），用户下次打开会自动拉新，无需手动清缓存。
不需要改任何环境变量。

---

## v1.3.0 — 2026-10-22

> 主题：**让站长有一张自己的表。**
> 之前想了解"今天有多少人在学、题库有没有坏"，只能翻服务器日志或直接连数据库。
> 这个版本加了一个只读运营面板：打开就是一张看板，不写库、不碰学习内容、不设口令时连入口都不存在。

### ✨ 新增：只读运营面板 `/ops`

访问 `/ops`，输入口令即进入。**默认关闭**——没设 `OPS_TOKEN` 时，`/ops` 及全部子接口一律返回 404，
外人连"这里有个后台"都探测不到。

**面板内容**

| 区块 | 说明 |
| :--- | :--- |
| 四张指标卡 | 今日活跃、今日答题、正式账号数、今日新增（均带近 7 / 30 天对照） |
| 答题活跃度 | 按天柱状趋势，悬停显示当日"人数 · 题量"；区间可切 7 / 30 / 90 天 |
| 新增账号 | 按天柱状，悬停区分正式与游客 |
| 用户做题量分布 | 100+ / 30-99 / 10-29 / 1-9 / 0 题五档，带人数与占比 |
| 最近活跃账号 | 近 7 天有答题记录的前 12 个账号：昵称、类型、最近答题时间、累计题量 |
| 题库与存储健康 | 题量、`quick_check` 自检结果、进度行数、缺解析题数、库文件体积、日志模式、模块分布 |

**只读是怎么保证的**

- 全部接口只有 `SELECT`，代码里没有任何写库路径；
- 面板会话独立于用户体系，存在进程内存里（8 小时过期、上限 32 个），**普通用户的 token 进不来**；
- 只做聚合统计，不返回任何用户的学习内容（做过哪些题、错题、笔记都不出面板）。

**防爆破**

- 同 IP 10 分钟内失败 8 次即锁；
- 每次口令错误额外 `sleep 0.4s`，把在线猜解速度压到每秒 2 次以下；
- 口令用 `secrets.compare_digest` 常数时间比对；
- 口令少于 16 位视为未配置（防止手滑设个 `123456` 等于没设）。

### 🐞 修复（v1.3.0 补充）

**运营面板的「题库完整性」一栏把整个面板拖死**：`PRAGMA quick_check` 在 1.8 GB 的 `users.db` 上
实测要 **114 秒**，之前直接放在 HTTP 请求里跑，导致 `/ops/api/health` 稳定超时（页面永远转圈）。

改为：后台守护线程每 6 小时自检一次（`quick_check(1)`，发现问题即停），接口只读缓存结果。
接口耗时从 **超时（>180s）降到 0.11s**。面板上额外显示"上次自检时间 + 耗时"。

### 🔧 顺带修掉的两处显示问题

| 问题 | 原因 | 处理 |
| :--- | :--- | :--- |
| 趋势图柱子全挤在左侧 | 接口只返回"有数据的日期"，没数据的日子被跳过 | 服务端按区间先把日期轴铺满，缺的补 0；前端 0 值不画柱，避免"啥也没发生"被画成一根柱子 |
| 做题量分布看不出轻重 | 只有条长没有占比，"0 题"一档把其他档压成一条线 | 每档补百分比，末档单独压暗区分 |

### ⬆️ 升级注意

面板默认关闭，**不设 `OPS_TOKEN` 就等于没这个功能**，其余行为与 v1.2.0 完全一致。

```bash
# 生成口令
python3 -c "import secrets;print(secrets.token_urlsafe(24))"

# 带上口令启动
OPS_TOKEN="刚才生成的那串" python3 server.py
# 访问 http://127.0.0.1:8300/ops
```

面板会话存在内存里，**重启服务后需要重新输入口令**，属预期行为。

---

## v1.2.0 — 2026-10-22

> 主题：**把"偶发报错"和"看不到解析"两个最影响体验的问题彻底解决。**
> 一次彻底的系统自检后，修掉了 1 个会造成注册失败的服务端并发缺陷、1 个答题流程中断的
> 前端状态缺陷，重写了整套视觉样式，并把首屏体积压缩了七成。

### 🐞 修复

#### 1. 注册 / 登录 / 游客登录偶发 `database is locked`（**严重**）

**用户看到的现象**：点注册或游客登录，有时弹出一句 `database is locked`，重试一下又好；人多的时候几乎必现。

**根因（三层叠加）**：

| 层 | 问题 | 后果 |
|---|---|---|
| 连接管理 | 所有请求线程**共用同一条 SQLite 连接**，且连接永不关闭（单进程可积累 36+ 个文件句柄）；写操作加锁、读操作不加锁 | 读事务与写事务在同一条连接上交错，是报错的主要放大器 |
| 数据写入量 | 新账号注册时要**预铺 27,506 行**空白学习进度（每道题一行），在 180 万行的用户库上实测插入 1.3 秒 + 提交 0.6 秒 | 每次注册独占写锁约 2 秒，两人同时注册必然撞车 |
| 等待策略 | 锁等待只有默认 5 秒，且失败不重试 | 外部进程（备份、命令行、另一实例）短暂占锁时，用户直接看到报错 |

**修复方式**：
- **每个请求独享连接**，用完即关；异常中断自动回滚，不给进程留半截事务
- 锁等待统一放宽到 **30 秒**：短暂占用时**等待**而不是报错
- 所有写路径统一串行 + 失败回滚
- **取消预铺进度行，改为按需生成**：抽题、看详情、收藏、评分、交卷时，只给涉及到的题补一行（毫秒级）

**效果**：

| 指标 | 修复前 | 修复后 |
|---|---|---|
| 单次注册耗时 | ~1.5 秒 | **~50 毫秒** |
| 写锁持有时间 | ~2 秒 | **毫秒级** |
| 24 人同时注册 | 全部失败，或最长等 40 秒 | **24/24 成功，总耗时 1.1 秒** |

#### 2. 评分后立刻翻页，解析一秒都看不到（**体验**）

**现象**：点「忘记 / 一般」的瞬间就切到下一题，刚展开的官方解析、易错点、推理链被一起划走；
倒计时超时判错更是**直接跳过解析**，用户连自己为什么错都不知道。

**修复**：评分后**停在原题**，只把评分区换成「已记录 · 看完解析再继续　[下一题 →]」，
正文与解析原地保留。看完按 **空格 / 回车**或点按钮再前进；键盘 `1`–`4` 评分与前进操作互不冲突。

#### 3. 夜读（暗色）主题下彩色按钮文字几乎不可见（**可访问性**）

暗色主题的强调色是亮色（亮度 74%），按钮文字却沿用白色，实测对比度仅约 **1.7:1**，
远低于 WCAG AA 的 4.5:1。现按主题分别指定前景色：**深底配白字、亮底配深墨**，两套主题均达到 AA 标准。

#### 4. 非法 URL 参数导致 500

访问 `?size=abc`、`?page=` 这类畸形参数时后端直接抛 500。现已统一容错，退回默认值。

#### 5. 「继续上次刷题」按了没反应（v1.1.1 已修，此处归档说明）

恢复会话时未补齐 `marked` 等字段，渲染时抛 `TypeError`，页面停在总览面板看似无响应。
现已补齐会话字段并对渲染加保护：**任何情况下按钮都不会再点不动**。

### ✨ 新增

- **纸感专注视觉主题**：暖纸白底 + 墨色文字，标题用宋体、正文用无衬线，题面成为绝对主角；圆角收窄、阴影压淡、去掉全部弹跳动效，阅读宽度限制在 68 字以内
- **独立夜读主题**：暗色不是简单反色，而是重新调配墨纸关系，行高单独放宽到 1.8
- **移动端两级适配**（820px / 560px）：选项触控高度提到 46px 以上，评分按钮 52px
- **尊重系统「减少动态效果」设置**
- **服务端 gzip 压缩**：`app.js` 89KB → **25KB**（-72%），`style.css` 17KB → **4.8KB**
- **静态资源强缓存 30 天**，靠 `?v=` 版本串穿透，日常访问不再有协商往返
- **启动预热**：题库索引先读进页缓存，冷启动后首个请求不再抖动

### 🔧 改进

- **题库与用户库分库存储**：`kaogong.db`（只读题库）与 `users.db`（账号与学习记录）彻底分离，**备份只需复制 `users.db` 一个文件**，更新题库不会碰到学习进度
- 导入同步改为单事务，中途失败不再留下半截数据
- 首次启动自动完成分库迁移（幂等、失败整体回滚、迁移前自动备份）
- 统计口径改为「题库总数 − 已学」，不再依赖预铺行

### ⚠️ 升级注意

- **版本串 `20261022b`**：浏览器会自动拉新，无需手动清缓存
- 首次以本版启动会**自动完成分库迁移**，并在同目录留下 `kaogong.db.bak-<时间戳>` 备份，确认无误后可手动删除
- 本版**不启用 WAL 模式**：跨库事务的原子性依赖回滚日志，开启 WAL 会破坏该保证
- 备份用户数据请用 `sqlite3 users.db ".backup"`，**不要直接 `cp` 正在使用的库文件**

### 🧪 质量验证

| 测试 | 结果 |
|---|---|
| API 冒烟（56 项） | 56/56 |
| 浏览器端到端（13 路由 + 2 条完整流程） | 15/15 |
| 数据库锁专项回归（新增） | 16/16 |
| 线上站点实测（12 路由 + E2E） | 16/16 |
| 24 路并发注册压测 | 24/24，1.1 秒 |
| 360 次混合读写压测 | 360/360，6 秒内 |

---

## v1.1.0 — 2026-10-05

### ✨ 新增
- **题库与用户库分库存储**：题库 `kaogong.db` 只读、用户数据 `users.db` 独立，备份与题库更新互不干扰
- 首次启动自动迁移，迁移前自动备份，失败整体回滚
- 加载性能优化：gzip 压缩、静态资源强缓存、启动请求并行化

### 🐞 修复
- 非法 query 参数导致接口 500

---

## v1.0.0 — 2026-10-02

首个公开版本：27,506 道真题、SM-2 间隔重复、错题本、模拟考试、材料组题、
疑点复核、考点导航、数据统计、Markdown 导出、离线图片、PWA 可安装。
