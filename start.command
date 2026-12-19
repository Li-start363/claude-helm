#!/bin/bash
cd "$(dirname "$0")"
echo "Claude Code 本地视图 → http://127.0.0.1:8765  （Ctrl+C 停止）"
python3 -I server.py --port 8765
