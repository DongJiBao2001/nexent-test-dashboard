# Nexent 全量测试看板

独立、只读、无第三方 CDN、无前端安装依赖。所有日期以北京时间展示。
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

## Responsibility routing

The dashboard displays one owner and one responsibility domain per Case, from a versioned metadata export. Lists, owner groups, filters, comparisons and CSV use the same map. The collector preserves original batch ownership, execution results and evidence internally without rewriting test-home.

Maintain `test-e2e/infra/config/report-ownership.yaml` in the product repository. Feature mappings are inherited by Cases; explicit Case exceptions take precedence. The product asset validator requires coverage for active/planned Features and non-retired Cases. Contact changes do not require modifying hundreds of Case contracts.

Generate `current-ownership.json` outside the product repository with `test-e2e/infra/tools/ownership_catalog.py --root <repo> --export <output>`. Publish this metadata file atomically under `/home/jason/nexent-test-dashboard/routing/`; the collector reads its read-only mount every 60 seconds. Repository edits alone do not refresh the dashboard until re-exported. Exports include a payload hash, configuration hash, Git base and an uncommitted flag, shown on the page. An uncommitted export does not establish adoption by develop or Daily.

Invalid/missing exports show an explicit warning and unassigned contacts, without silently reusing stale owners. The dashboard has no assignment write API and sends no messages. Keep original test reports and evidence unchanged.
