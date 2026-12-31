---
name: intranet-file-placement
description: 将本地文件通过 push230 交给内网 taskwatch agent，安全放入已存在的内网目录，并核对任务结果。适用于需要把图片、报告或其他单个文件同步到内网指定目录的请求，不适用于安装软件或覆盖已有内容。
---

# 内网文件放置

这个 skill 处理一条可追溯的 44 → 230 → 内网 taskwatch 流程。先确认用户已经给出源文件和内网目标目录，并确认允许向内网发送该文件。目标目录由内网现有配置提供，放置脚本不能替用户创建它。

## 创建任务包

用 `scripts/create_task.py` 生成一个独立任务目录。脚本会复制源文件，生成 `TASK.md` 和幂等的 `run.sh`。示例：

```bash
python3 <skill目录>/scripts/create_task.py \
  /path/to/jishi_ROX_measurements.png \
  /hulon/signal/data/car/jishi_ROX \
  --output-dir "$HOME/intranet_tasks/jishi-rox-measurements"
```

生成的脚本遵循这些边界：

- 目标目录不存在、不可写，或已有同名但内容不同的文件时失败并停止
- 已有同名且 SHA-256 一致时报告成功，不覆盖文件
- 新文件先复制到目标目录中的临时文件，校验后原子改名
- 只新增目标文件，不创建目标目录，不解压，不联网，不使用 sudo
- `output/place.log` 保存原始输出

创建后先检查 `bash -n run.sh`，再检查任务目录中没有密钥、token、私人录音或不需要的文件。

## 同步和执行

在任务目录运行以下命令。正式发送前必须先通过检查和 dry-run：

```bash
cd "$HOME/intranet_tasks/<任务名>"
bash -n run.sh
push230 --check
push230 --dry-run --task TASK.md run.sh <源文件名> 2>&1 | tee dry-run.log
push230 --task TASK.md run.sh <源文件名> 2>&1 | tee send.log
```

记录正式包名和 Jenkins build。`build 成功` 只表示压缩包已经到内网同步目录，不表示文件已经放置成功。不要因为 Jenkins 成功就写成任务完成。

## 验收

如果当前环境能通过已有 SSH 信任访问 `.4`，查询 taskwatch 和 agent 结果：

```bash
ssh liuliang@10.10.10.4 '~/bin/taskwatch --status | grep <包名>'
ssh liuliang@10.10.10.4 'find ~/agent_tasks -path "*<包名>*" -name RESULT.md -print'
```

阅读 `RESULT.md`、`output/place.log` 和 `STATUS.txt`，并确认目标文件存在、大小和 SHA-256 与源文件一致。SSH 超时或内网不可达时，保留 `send.log` 中的同步证据，将验收状态写为“已同步，内网执行未验证”，不能宣称放置完成。不要手动改发 SSH，也不要绕过 taskwatch 直接写内网目录。

若 agent 报告目标已有不同内容、目录不可写或校验失败，照实记录并停止。只有 agent 的结果和目标文件核验都通过时，才报告完成。
