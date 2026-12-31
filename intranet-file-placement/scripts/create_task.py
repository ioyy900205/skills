#!/usr/bin/env python3
"""Create a safe, idempotent taskwatch package for placing one local file."""
from __future__ import annotations

import argparse
import hashlib
import os
import shlex
import shutil
from pathlib import Path


def shell_quote(value: str) -> str:
    return shlex.quote(value)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def make_run(filename: str, destination: str) -> str:
    q_name = shell_quote(filename)
    q_dest = shell_quote(destination)
    return f'''#!/usr/bin/env bash
# Idempotently place {filename} in an existing intranet directory.
set -uo pipefail
DEST={q_dest}
NAME={q_name}
HERE=$(cd -- "$(dirname -- "${{BASH_SOURCE[0]}}")" && pwd)
SRC="$HERE/$NAME"
OUT="$DEST/$NAME"
mkdir -p -- "$HERE/output" 2>/dev/null || true
LOG="$HERE/output/place.log"
exec > >(tee -a "$LOG") 2>&1
sha() {{ sha256sum -- "$1" | awk '{{print $1}}'; }}
rc=0

echo "主机 $(hostname)，用户 $(id -un)，$(date '+%F %T')"
echo "源文件: $SRC"
echo "目标文件: $OUT"
if [[ ! -f "$SRC" ]]; then
  echo "失败: 源文件不存在: $SRC"
  rc=1
elif [[ ! -d "$DEST" || -L "$DEST" ]]; then
  echo "失败: 目标目录不存在: $DEST"
  rc=1
elif [[ ! -w "$DEST" || ! -x "$DEST" ]]; then
  echo "失败: 目标目录不可写: $DEST"
  rc=1
else
  want=$(sha "$SRC")
  size=$(stat -c %s -- "$SRC")
  echo "源文件大小: $size 字节"
  echo "源文件 SHA-256: $want"
  if [[ -e "$OUT" || -L "$OUT" ]]; then
    if [[ -f "$OUT" && ! -L "$OUT" && "$(sha "$OUT")" == "$want" ]]; then
      echo "已存在且内容一致: $OUT"
    else
      echo "失败: 已有同名但内容不同的文件，未覆盖: $OUT"
      rc=1
    fi
  else
    free=$(df -PB1 "$DEST" | awk 'NR==2{{print $4}}')
    if [[ -z "$free" ]] || (( free < size )); then
      echo "失败: 空间不足，需要 $size 字节，剩余 ${{free:-未知}} 字节"
      rc=1
    else
      part="$DEST/.$NAME.part.$$"
      trap '[[ -n "${{part:-}}" ]] && rm -f -- "$part"' EXIT
      if cp -- "$SRC" "$part" && [[ "$(sha "$part")" == "$want" ]] && mv -nT -- "$part" "$OUT" && [[ -f "$OUT" && ! -L "$OUT" && "$(sha "$OUT")" == "$want" ]]; then
        part=''
        echo "完成: $OUT"
      else
        echo "失败: 复制或校验失败，未确认目标文件"
        rc=1
      fi
    fi
  fi
  if [[ -f "$OUT" && ! -L "$OUT" ]]; then
    echo "目标文件大小: $(stat -c %s -- "$OUT") 字节"
    echo "目标文件 SHA-256: $(sha "$OUT")"
  fi
fi
if (( rc == 0 )); then echo '结果: 全部放好'; else echo '结果: 失败，见上面'; fi
exit "$rc"
'''


def make_task(filename: str, destination: str) -> str:
    return f'''# 任务：把 {filename} 放到内网目标目录

我（liuliang）要求：把本任务目录中的文件 `{filename}` 放到内网目录 `{destination}/`。

## 步骤

1. 使用任务目录的绝对路径运行 `bash 任务目录/run.sh`。
2. 脚本必须从自身所在目录读取文件，并把原始输出写入 `output/place.log`。
3. 在任务目录写 `RESULT.md`。第一行写完成或失败，列出目标文件完整路径、SHA-256 和脚本原始输出摘要。

## 停止条件

- `{destination}/` 不存在、不可写，或目标已有同名但内容不同的文件时停止，不创建目标目录，不覆盖文件。
- 复制后 SHA-256 校验不一致时停止并如实记录。

## 硬性限制

- 只在 `{destination}/` 里新增 `{filename}`，只通过 `run.sh` 放置。
- 不修改、移动、删除已有文件，不改权限，不解压，不用 sudo。
- 不联网、不安装软件，不停止或重启任何服务。
- 命令失败就如实记录，不要改脚本或换办法绕过。
'''


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    source = args.source.expanduser().resolve()
    destination = str(args.destination)
    output_dir = args.output_dir.expanduser().resolve()
    if not source.is_file():
        parser.error(f"source is not a regular file: {source}")
    if not destination.startswith("/"):
        parser.error("destination must be an absolute path")
    if output_dir.exists():
        parser.error(f"output directory already exists: {output_dir}")
    output_dir.mkdir(parents=True)
    shutil.copy2(source, output_dir / source.name)
    (output_dir / "TASK.md").write_text(make_task(source.name, destination), encoding="utf-8")
    run = output_dir / "run.sh"
    run.write_text(make_run(source.name, destination), encoding="utf-8")
    run.chmod(0o755)
    print(f"created {output_dir}")
    print(f"source_sha256 {sha256(source)}")


if __name__ == "__main__":
    main()
