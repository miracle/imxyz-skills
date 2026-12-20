#!/usr/bin/env bash
# 用 macOS 自带的 say 合成示例录音（不含任何真实录音）。
# 脚本在 scripts/*.txt 里，每行「声音|台词」。需要 macOS 和 ffmpeg。
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
ffmpeg -v error -f lavfi -i anullsrc=r=16000:cl=mono -t 0.6 "$tmp/gap.wav"
for script in scripts/*.txt; do
  name=$(basename "$script" .txt)
  : > "$tmp/list.txt"
  n=0
  while IFS='|' read -r voice line; do
    [ -z "$line" ] && continue
    n=$((n + 1))
    say -v "$voice" -o "$tmp/$n.aiff" "$line"
    ffmpeg -nostdin -v error -y -i "$tmp/$n.aiff" -ar 16000 -ac 1 "$tmp/$n.wav"
    printf "file '%s'\nfile '%s'\n" "$tmp/$n.wav" "$tmp/gap.wav" >> "$tmp/list.txt"
  done < "$script"
  ffmpeg -nostdin -v error -y -f concat -safe 0 -i "$tmp/list.txt" -c:a aac -b:a 48k -map_metadata -1 "$name.m4a"
  echo "$name.m4a"
done
