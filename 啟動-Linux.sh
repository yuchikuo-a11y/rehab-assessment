#!/bin/bash
# 傳統整復士評量系統：Linux 一鍵啟動：在終端機執行 ./啟動-Linux.sh
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then
  python3 scripts/launcher.py "$@"
else
  echo
  echo "【錯誤】找不到 Python 3。請到 https://www.python.org/downloads/ 安裝 Python 3.10 以上。"
fi
echo
read -r -p "按 Enter 關閉視窗…" _
