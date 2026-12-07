#!/bin/bash
exec /usr/bin/env python3 "$(cd "$(dirname "$0")" && pwd)/kakao-tile-watch.py" "$@"
