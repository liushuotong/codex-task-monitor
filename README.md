# Codex Task Monitor · 运算任务

在 Codex 侧栏按电脑或服务器查看真实运算进度。每项任务一条进度条。百分比取自程序报告的完成量；排队、挂起和没有总量的任务显示状态。点开任务可查看读数来源、最近核实时间，也可手动调用 Codex 模型解释当前读数。

## 安装

本机需要支持插件市场的 Codex CLI、支持 MCP Apps 全局入口的 Codex 桌面端，以及桌面端能从 PATH 找到的 Node.js 22+ 和 Python 3.9+。本项目已在 macOS 实测，采集器支持 macOS/Linux 的进程表和 Linux Slurm。运行以下两条命令：

```sh
codex plugin marketplace add liushuotong/codex-task-monitor
codex plugin add task-monitor@compute-tools
```

重新打开桌面端，在左侧导航栏选择 **运算任务**，或打开 [Codex 插件入口](codex://plugins/task-monitor@compute-tools/app/dashboard)。仓库包含构建好的插件，安装时无需运行 npm。首次打开默认只检查本机。刚装好时出现空列表是正常的，可以按下面的示例添加一个任务。

## 试用一个本机任务

下面会在当前账号的配置目录中添加一个示例任务。再次执行前请确认同名示例文件可以覆盖。

```sh
dir="${TASK_MONITOR_HOME:-$HOME/.config/codex-task-monitor}"
mkdir -p "$dir/tasks.d"
printf '%s\n' '{"state":"running","completed":3,"total":10,"stage":"示例分析"}' > "$dir/example-status.json"
python3 - "$dir" <<'PY'
import json, sys
from pathlib import Path
root = Path(sys.argv[1]).resolve()
record = {"platform": "local", "name": "示例分析", "path": str(root / "example-status.json")}
(root / "tasks.d" / "example.json").write_text(json.dumps(record, ensure_ascii=False))
PY
```

在面板点 **刷新进度**，示例显示 **30%**。给真实任务使用时，让程序写入自己的状态文件，然后把登记记录里的 path 指向该文件。建议程序先写临时文件再原子替换。终态可写 complete 或 failed。下载任务也支持 verified_files / total_files 或 received_bytes / total_bytes。

## 接入自己的服务器

先在自己的 SSH 配置中设置并验证主机别名、密钥和主机指纹。远端需要 Python 3.9+ 和 Bash。Slurm 登录环境中还需要能执行 squeue 和 sacct。

在 ~/.config/codex-task-monitor/platforms.json 写入实际使用的平台，然后重新启动面板后端（插件版可重新打开桌面端）。示例：

```json
{
  "local": {"name": "我的电脑", "type": "local"},
  "server": {"name": "分析服务器", "type": "ssh", "host": "lab-server"},
  "cluster": {"name": "计算集群", "type": "slurm", "host": "lab-cluster"}
}
```

键是平台 ID，可以自定义。在 tasks.d 下为每项任务创建一个 JSON 文件，platform 填对应的 ID。SSH 任务的 path 是远端路径。可选的 agent 字段用于显示提交来源。

```json
{"platform":"server","name":"样本分析","agent":"Codex","path":"/work/example/status.json"}
```

Slurm 自动发现当前账号排队和运行中的作业。已观察到的作业离开队列后，可通过 sacct 读取终态。可以用 job 字段给作业起名。若要同时显示自己的完成量，添加同一条记录的 path 字段，由作业写状态文件。也支持已登记的 OrthoFinder 聚类日志阶段位置。

```json
{"platform":"cluster","name":"批量分析","job":"12345","path":"/work/example/slurm-status.json"}
```

本机和普通 SSH 主机会识别部分常用运算进程。自定义 Python 或 shell 脚本可用状态文件接入。离线平台保留上次读数并标明采集失败。模型检查由用户点击触发，发送任务名、状态、阶段、证据类型和百分比到本机已登录的 Codex CLI 所配置的模型服务。可用 TASK_MONITOR_MODEL 指定账号有权使用的轻量模型。

## 浏览器模式与开发

在仓库目录运行以下命令，浏览器打开终端打印的本机地址。浏览器模式仅需 Python。面板查询当前用户的作业，没有提交或取消作业的操作。

```sh
python3 plugin/server.py
```

启动后，在运行服务的电脑上打开[本机面板](http://127.0.0.1:8765/)。默认端口为 8765。可通过 `TASK_MONITOR_PORT` 指定端口，通过 `TASK_MONITOR_HOME` 指定配置与缓存目录。插件模式会自动选取本机空闲端口，MCP 进程退出时关闭对应的后端。

修改 JavaScript 源码后运行 npm ci 和 npm run build，提交生成的插件文件。安装包使用 MIT 许可证，第三方依赖的许可证见 [THIRD_PARTY_NOTICES.txt](plugin/THIRD_PARTY_NOTICES.txt)。
