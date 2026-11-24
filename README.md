# Nexent 全量测试看板

独立读取测试报告，支持团队填写失败分析。无第三方 CDN、无前端安装依赖。所有日期以北京时间展示。
功能：正式全量/补跑分类、D0–D6、历史趋势、责任田、搜索分页、CSV、Local evidence、两批指纹比较、启动失败与收口状态。

## 本地验证

需要 Python 3.11+；Node 仅用于纯函数测试，运行页面不需要 Node。

```powershell
python -m unittest discover -s tests -v
node --test tests/ui.test.mjs
python -m dashboard.collector --source <test-home> --output <outside-test-home>/data
python -m dashboard.server --web web --data <outside-test-home>/data --port 18130
```

不要将导出目录放进测试 home，也不要对原报告执行写操作。测试完全使用临时合成数据，无产品/模型调用。

## Ubuntu 独立部署

源码 `/home/jason/projects/nexent-test-dashboard`；运行数据 `/home/jason/nexent-test-dashboard/data`。
首次部署前检查目录、18130 端口、源目录是否存在，并保存现有配置与服务清单。
使用 jason UID/GID 1000，目录不可全局写。读取原报告不需要停止 Runner 或产品。

```bash
docker compose -p nexent-test-dashboard build
docker compose -p nexent-test-dashboard up -d
docker compose -p nexent-test-dashboard ps
curl -f http://127.0.0.1:18130/healthz
```

部署时可通过 `PYTHON_IMAGE=python@sha256:...` 固定实际取得的官方镜像摘要，并记录到私有部署回执。
只发布 127.0.0.1:18130，不挂 Docker socket。未授权前不创建公网入口、不修改 Syncthing、不配置飞书。

镜像仓库暂不可达时，提供离线运行时路径：`python3 tools/offline_runtime.py --image <已缓存镜像ID>`。
该工具只提取 CPython 3.11、标准库及所需 ELF 库，验证归档不含产品代码、site-packages 或 SSH 目录。
再以 `DASHBOARD_DOCKERFILE=Dockerfile.offline docker compose build` 构建 `FROM scratch` 镜像。
保留提取回执和源码归档；这不启动产品服务，也不复制产品配置或密钥。

Windows 访问（可更换未占用的本地端口）：

```powershell
ssh -N -L 127.0.0.1:18130:127.0.0.1:18130 -i <SSH私钥路径> -p <SSH端口> <用户名>@<Ubuntu主机>
```

浏览器打开 `http://127.0.0.1:18130`。SSH 密钥不复制到项目或镜像内。

## 更新与回退

只更新本项目，源码/镜像版本与 Compose 配置先备份到运行目录的 backups；不改产品仓库。
先单次采集、校验 JSON 与测试，再更新本 Compose 项目。检查 60 秒周期与页面。
回退：停止本项目的 collector/web，恢复旧配置/镜像并启动；保留导出数据，绝不 `down -v` 或操作产品卷。
首次部署若失败，只停止本项目，不动 Runner、产品服务、历史证据或原配置。

见 [数据、安全与统计口径](docs/architecture.md)。Git 仓库仅保存程序、测试和部署说明；运行数据、原始证据、本地配置和离线运行时不入库。

## 测试机证据下载

用例详情 → 测试机证据下载 → 查看可下载证据，可直接下载单文件或允许证据 ZIP，无需勾选声明。
范围仅为当前已登记批次/用例的 `cases` 以及结果记录中对应的部署分组；不包含其他用例或恢复分组。
白名单包括日志、XML、截图、命名为 trace.zip / *.trace.zip 的 Trace，以及 receipt/status/assertions 等固定结果 JSON。
配置、环境、resolved-assets、密钥、输入、脚本、符号链接和未允许类型不提供下载。ZIP 不是原目录完整副本。
原始日志和 Trace 仍可能含敏感业务数据，不能保证自动脱敏；仅供经 SSH 访问的内部排查，不对外转发。
单文件最多 64 MiB，ZIP 总原始大小最多 32 MiB，同时最多两个证据请求。超限文件明确标注，不偷偷截断。
Web 新增 repository-daily 的只读挂载；不会写原件、改变权限或读取部署配置。无此挂载时接口返回不可用。

## 批量证据下载

用例明细支持跨页勾选（切换批次清空）、勾选当前页、下载勾选用例或全部当前筛选结果（不是仅当前页）。
先生成只读计划，核对数量后直接下载；缺失/不可读/排除记录可在详情查看。
按最多 32 MiB 原始数据自动分 ZIP；可逐包下载，或顺序下载全部分包、停止队列。浏览器可能要求允许多个下载。
超过 32 MiB、但不超过 64 MiB 的允许文件单列为“单独下载”；超过 64 MiB 明确标为不可下载，不静默丢弃。
每包按批次/Case-ID 组织，内附 `_download-manifest.json`，记录请求用例、缺失与排除计数、该包实际文件及 SHA-256。
可另存完整计划 JSON。计划不表示下载完成，“已交浏览器”需用户核对下载记录。
每次最多 1000 条用例、20000 个允许文件、1 GiB 计划预算、64 包、25 秒扫描预算，超预算需缩小范围。
原件大小/时间或快照变化后，拒绝使用旧计划（409），需重新生成；不写原目录、不在服务器保存 ZIP 或下载任务。
分包以流式接收显示字节进度；元数据计划等待 45 秒，原始分包对慢速 SSH 链路最多等待 30 分钟，可随时停止队列。
下载弹窗默认只显示文件数、总大小、ZIP 数量与主下载按钮；没有保密提示或确认框，单包不显示重复表格。
清单、逐包下载、大文件及缺失详情收在“更多详情”中，重要缺失/大文件数量仍在主视图提醒。停止按钮仅在下载中出现。

## 失败分析与团队编辑

在用例详情的「失败分析与处理」填写分类、理由、处理结果、证据或复测，然后直接保存。
「关联问题单」选填，支持内部编号、数字编号、`组织/仓库#数字` 或 GitHub Issue 地址。
跨批次按相同编号去重，各用例各自保留分析。没有编号的已确认记录单列，填写人可以以后补编号。
已关联的用例可在「更多操作」中改关联或拆分为无编号的独立记录，这些操作仅影响当前用例。
使用仓库限定编号或 Issue 地址可区分不同仓库的同一数字编号。
同一编号的已确认分类不一致时，统计将问题列为「归因待核对」。
执行结论、时长、证据和责任田仍来自原有采集。D0 失败且没有实际用例执行时，在批次原因分布登记一条 D0 记录。

Ubuntu 部署前创建由 UID 1000 私有读写的持久目录 `/home/jason/nexent-test-dashboard/triage`。
只给 Web 容器挂载该目录为可写。SQLite 文件位于该目录，不随镜像重建。
有测试数据的共享环境里，通过 HTTPS 或现有 SSH 隧道进入看板。
运维按实际姓名分别签发令牌，私下交给对应成员。重复签发会立即替换旧令牌。

```bash
docker compose exec -T web python -m dashboard.triage issue-token --db /triage/triage.sqlite3 --name '成员姓名'
docker compose exec -T web python -m dashboard.triage revoke-token --db /triage/triage.sqlite3 --name '成员姓名'
```

点「编辑身份」粘贴个人令牌并验证。令牌仅保留在当前页面会话，服务端只保存令牌哈希。
所有已发令牌的成员可以更新团队问题，修改会记录实际身份、时间和修改后的内容。
同时编辑时，后提交的过期表单会提示冲突。刷新后重新应用变更。
团队入口的查看权限沿用现有看板。分析表单里填写脱敏说明和证据引用。
要备份或迁移分析数据库，用 SQLite `Connection.backup` 生成一致副本。

## Responsibility routing

The dashboard displays one owner and one responsibility domain per Case, from a versioned metadata export. Lists, owner groups, filters, comparisons and CSV use the same map. The collector preserves original batch ownership, execution results and evidence internally without rewriting test-home.

Maintain `test-e2e/infra/config/report-ownership.yaml` in the product repository. Feature mappings are inherited by Cases; explicit Case exceptions take precedence. The product asset validator requires coverage for active/planned Features and non-retired Cases. Contact changes do not require modifying hundreds of Case contracts.

Generate `current-ownership.json` outside the product repository with `test-e2e/infra/tools/ownership_catalog.py --root <repo> --export <output>`. The collector reads its read-only routing mount every 60 seconds. Exports include a payload hash, configuration hash, Git base and an uncommitted flag, shown on the page. An uncommitted export does not establish adoption by develop or Daily.

### 自动同步

看板代码部署后，由 **jason 的独立宿主机任务** 调用产品仓库维护的导出工具；collector/web 不执行产品代码，不增加 Docker socket 或产品仓库写入挂载。无需修改 Daily 工作流或产品用例。

先单次验证（参数中的目录沿用现有部署布局）：

```bash
cd /home/jason/projects/nexent-test-dashboard
PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -m dashboard.routing_sync \
  --repo /home/jason/projects/nexent \
  --python /home/jason/nexent-test-suite/runtime/test-venv/bin/python \
  --output /home/jason/nexent-test-dashboard/routing/current-ownership.json
```

确认单次成功、看板镜像已包含本次显示修改后，安装本仓库的 user service/timer：

```bash
mkdir -p ~/.config/systemd/user
cp deploy/systemd/nexent-dashboard-routing.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now nexent-dashboard-routing.timer
systemctl --user status nexent-dashboard-routing.timer
```

timer 每分钟检查一次 Git HEAD 和责任田输入指纹；未变化只更新检查回执，不重写映射。新增 Feature/Case、负责人调整、导出文件损坏或产品版本变化时，重新调用严格导出工具。拒绝未提交的责任田/测试资产修改；导出期间输入发生变化也不会发布。这里不 fetch、不提交、不修改产品仓库、测试环境或历史报告，不持有 Daily 锁。
健康检查时间仅更新索引；不会让每个历史批次每分钟产生一份新的快照。

需要 user systemd 在退出 SSH 后持续运行；先核实 `loginctl show-user jason -p Linger`，未启用时按机器运维规则配置用户服务持续运行，不能把仅在当前终端存活当成部署完成。

校验通过后原子替换当前映射，**不生成旧映射备份副本**。失败保留当前有效文件，写入同目录 `ownership-sync-status.json` 的固定错误码；不输出导出工具的原始诊断。下个 timer 周期重试，失败不会阻断 Daily。并发更新通过独立输出锁跳过，超时受限。

看板同时检查回执与映射的 HEAD/内容哈希：更新失败、回执损坏或超过三分钟未检查均提示；没有回执显示“自动同步尚未启用”，不能仅凭导出时间声称自动更新正常。映射未覆盖的条目标为“映射待同步”，只有映射中明确的缺失/歧义才标为“未分配/分配待确认”。历史 Feature 已移出当前目录时也可能待同步，需核对历史范围，不猜测原负责人。

Invalid/missing exports show an explicit warning and mapping-unavailable labels. Failed synchronization retains the validated current file with a visible stale/failure warning; neither path silently falls back to original batch owners. The dashboard has no assignment write API and sends no messages. Keep original test reports and evidence unchanged.

回退仅需 `systemctl --user disable --now nexent-dashboard-routing.timer`；保留最后有效映射和回执，页面会在三分钟后提示检查已过期。更新任务是否健康与用例执行结果分开显示。
