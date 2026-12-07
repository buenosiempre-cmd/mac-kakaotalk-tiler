#!/usr/bin/env python3
# kakao-tile — macOS 카카오톡 창을 한 모니터에 나란히 붙입니다.
#
# 친구 목록(메인) 창을 대상 모니터 맨 왼쪽에 두고, 열린 채팅창을 그 오른쪽에
# 차례로 붙입니다. 각 창은 모니터 폭의 약 1/4이며, 높이는 메뉴 막대 아래부터
# 화면(또는 Dock) 위까지 채웁니다. 채팅창이 적어도 가로로 늘리지 않습니다.
# 채팅창이 칸 수보다 많으면 가장 최근에 연 창만 칸에 두고, 나머지는 마지막
# 칸에 겹칩니다.
#
# 입력·클릭·메시지 발송은 하지 않으며, 가능하면 원래 앞에 있던 앱을 유지합니다.
"""macOS KakaoTalk window tiler."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

APP_NAME = "mac-kakaotalk-tiler"
DEFAULT_DATA_DIR = Path.home() / ".config" / APP_NAME
DEFAULT_CONFIG_NAME = "config.json"

MAIN_NAMES = {"카카오톡", "KakaoTalk"}
# 이모티콘 팔레트·무제 팝업·설정 창은 채팅방이 아님.
IGNORE_NAMES = {
    "Window",
    "카카오이모티콘",
    "이모티콘",
    "설정",
    "Preferences",
    "Settings",
}
MIN_ROOM_W = 280
MIN_ROOM_H = 400
MIN_WINDOW = 80

# 기본값. 파일·환경 변수·명령줄 인자로 덮어씁니다.
DEFAULTS: Dict[str, Any] = {
    "display": "",
    "list_width": 0,  # 0이면 사용 가능 폭의 1/4
    "margin_left": 24,
    "margin_right": 24,
    "max_chats": 3,
    "use_visible_frame": True,
    "menu_bar_height": 31,
    "verbose": False,
    "data_dir": "",
    "dry_run": False,
}

LIST_SCRIPT = r'''
tell application "System Events"
  if not (exists process "KakaoTalk") then return "NO_PROCESS"
  set out to ""
  tell process "KakaoTalk"
    repeat with w in windows
      try
        set wn to name of w
        set pos to position of w
        set sz to size of w
        set minz to false
        try
          set minz to value of attribute "AXMinimized" of w
        end try
        set out to out & wn & tab & (item 1 of pos as string) & tab & (item 2 of pos as string) & tab & (item 1 of sz as string) & tab & (item 2 of sz as string) & tab & (minz as string) & linefeed
      end try
    end repeat
  end tell
  return out
end tell
'''

SCREENS_SCRIPT = r'''
ObjC.import("AppKit");
var ss = $.NSScreen.screens;
var primary = ss.objectAtIndex(0);
var primaryMaxY = primary.frame.origin.y + primary.frame.size.height;
var main = $.NSScreen.mainScreen;
var out = [];
for (var i = 0; i < ss.count; i++) {
  var s = ss.objectAtIndex(i);
  var f = s.frame;
  var v = s.visibleFrame;
  var name = s.localizedName.js || ("Screen " + i);
  var axY = primaryMaxY - (f.origin.y + f.size.height);
  var axVisY = primaryMaxY - (v.origin.y + v.size.height);
  var isPrimary = (i === 0) ? 1 : 0;
  var isMain = 0;
  try {
    if (s.isEqual(main)) isMain = 1;
  } catch (e) {
    if (name === (main.localizedName.js || "") && f.origin.x === main.frame.origin.x) isMain = 1;
  }
  out.push([
    name,
    f.origin.x, f.origin.y, f.size.width, f.size.height,
    axY,
    v.origin.x, axVisY, v.size.width, v.size.height,
    isPrimary, isMain, i
  ].join("\t"));
}
out.join("\n");
'''


def is_chat_name(name: str) -> bool:
    return bool(name) and name not in MAIN_NAMES and name not in IGNORE_NAMES


def is_chat_window(win: Dict[str, Any]) -> bool:
    return is_chat_name(win["name"]) and win["w"] >= MIN_ROOM_W and win["h"] >= MIN_ROOM_H


def ts() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S KST")


def data_dir_from(cfg: Dict[str, Any]) -> Path:
    raw = (cfg.get("data_dir") or "").strip()
    if raw:
        return Path(raw).expanduser()
    env = os.environ.get("MAC_KAKAOTALK_TILER_DIR") or os.environ.get("KAKAO_TILE_DATA_DIR")
    if env:
        return Path(env).expanduser()
    return DEFAULT_DATA_DIR


def log_path(cfg: Dict[str, Any]) -> Path:
    return data_dir_from(cfg) / "kakao-tile.log"


def order_path(cfg: Dict[str, Any]) -> Path:
    return data_dir_from(cfg) / "tile-order.txt"


def pos_path(cfg: Dict[str, Any]) -> Path:
    return data_dir_from(cfg) / "left-position.txt"


def log(cfg: Dict[str, Any], msg: str) -> None:
    line = f"{ts()} | {msg}\n"
    path = log_path(cfg)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf8") as f:
            f.write(line)
    except OSError:
        pass
    print(line, end="")


def run_osa(script: str, timeout: int = 12, javascript: bool = False) -> Tuple[int, str, str]:
    cmd = ["/usr/bin/osascript"]
    if javascript:
        cmd += ["-l", "JavaScript"]
    cmd += ["-e", script]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def load_json_config(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: Dict[str, Any] = {}
    for key in DEFAULTS:
        if key in data:
            out[key] = data[key]
    return out


def apply_env(cfg: Dict[str, Any]) -> None:
    if os.environ.get("KAKAO_TILE_DISPLAY"):
        cfg["display"] = os.environ["KAKAO_TILE_DISPLAY"]
    if os.environ.get("KAKAO_TILE_LIST_WIDTH"):
        try:
            cfg["list_width"] = int(os.environ["KAKAO_TILE_LIST_WIDTH"])
        except ValueError:
            pass
    if os.environ.get("KAKAO_TILE_MAX_CHATS"):
        try:
            cfg["max_chats"] = int(os.environ["KAKAO_TILE_MAX_CHATS"])
        except ValueError:
            pass
    if os.environ.get("MAC_KAKAOTALK_TILER_DIR") or os.environ.get("KAKAO_TILE_DATA_DIR"):
        cfg["data_dir"] = os.environ.get("MAC_KAKAOTALK_TILER_DIR") or os.environ.get("KAKAO_TILE_DATA_DIR")


def default_config() -> Dict[str, Any]:
    cfg = dict(DEFAULTS)
    # 데이터 폴더의 config.json은 data_dir 기본값 기준으로 먼저 읽습니다.
    preview = dict(DEFAULTS)
    apply_env(preview)
    cfg.update(load_json_config(data_dir_from(preview) / DEFAULT_CONFIG_NAME))
    apply_env(cfg)
    return cfg


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="카카오톡 친구 목록과 채팅창을 모니터 왼쪽에 1/4 폭으로 나란히 정렬합니다.",
    )
    p.add_argument("--dry-run", action="store_true", help="창을 옮기지 않고 배치 계획만 출력합니다.")
    p.add_argument("--display", default=None, help="대상 모니터 이름(일부 일치). 생략하면 자동 감지합니다.")
    p.add_argument("--display-index", type=int, default=None, help="대상 모니터 번호(0부터, --list-displays 참고).")
    p.add_argument("--list-width", type=int, default=None, help="친구 목록 창 폭(포인트). 생략하면 사용 가능 폭의 1/4.")
    p.add_argument("--margin-left", type=int, default=None, help="왼쪽 여백(기본 24).")
    p.add_argument("--margin-right", type=int, default=None, help="오른쪽 여백(기본 24).")
    p.add_argument("--max-chats", type=int, default=None, help="나란히 붙일 채팅창 최대 개수(기본 3).")
    p.add_argument("--menu-bar-height", type=int, default=None, help="visibleFrame을 쓰지 않을 때 메뉴 막대 높이(기본 31).")
    p.add_argument("--no-visible-frame", action="store_true", help="Dock·메뉴 막대를 뺀 visibleFrame 대신 전체 화면에서 메뉴 막대만 뺍니다.")
    p.add_argument("--data-dir", default=None, help=f"설정·로그·순서 파일 폴더(기본 {DEFAULT_DATA_DIR}).")
    p.add_argument("--verbose", action="store_true", help="채팅방 이름을 로그에 남깁니다. 기본은 개수만 기록합니다.")
    p.add_argument("--list-displays", action="store_true", help="연결된 모니터 목록을 출력하고 종료합니다.")
    p.add_argument("--write-example-config", action="store_true", help="기본값으로 config.json 예시를 데이터 폴더에 씁니다.")
    return p


def parse_args(argv: Optional[List[str]] = None) -> Dict[str, Any]:
    args = build_parser().parse_args(argv)
    cfg = default_config()
    if args.data_dir:
        cfg["data_dir"] = args.data_dir
        # data-dir를 바꾼 뒤 그곳의 config.json도 반영합니다.
        cfg.update(load_json_config(data_dir_from(cfg) / DEFAULT_CONFIG_NAME))
        apply_env(cfg)
        cfg["data_dir"] = args.data_dir
    if args.display is not None:
        cfg["display"] = args.display
    if args.list_width is not None:
        cfg["list_width"] = args.list_width
    if args.margin_left is not None:
        cfg["margin_left"] = args.margin_left
    if args.margin_right is not None:
        cfg["margin_right"] = args.margin_right
    if args.max_chats is not None:
        cfg["max_chats"] = args.max_chats
    if args.menu_bar_height is not None:
        cfg["menu_bar_height"] = args.menu_bar_height
    if args.no_visible_frame:
        cfg["use_visible_frame"] = False
    if args.verbose:
        cfg["verbose"] = True
    if args.dry_run:
        cfg["dry_run"] = True
    cfg["_display_index"] = args.display_index
    cfg["_list_displays"] = args.list_displays
    cfg["_write_example_config"] = args.write_example_config
    return cfg


def list_screens() -> Optional[List[Dict[str, Any]]]:
    try:
        code, out, err = run_osa(SCREENS_SCRIPT, timeout=8, javascript=True)
    except subprocess.TimeoutExpired:
        return None
    if code != 0:
        return None
    screens: List[Dict[str, Any]] = []
    for line in (out or "").splitlines():
        p = line.split("\t")
        if len(p) != 13:
            continue
        try:
            screens.append(
                dict(
                    name=p[0],
                    x=float(p[1]),
                    y=float(p[2]),
                    w=float(p[3]),
                    h=float(p[4]),
                    ax_y=float(p[5]),
                    vis_x=float(p[6]),
                    vis_y=float(p[7]),
                    vis_w=float(p[8]),
                    vis_h=float(p[9]),
                    is_primary=p[10] == "1",
                    is_main=p[11] == "1",
                    index=int(float(p[12])),
                )
            )
        except ValueError:
            continue
    return screens


def usable_rect(screen: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, int]:
    menu = int(cfg.get("menu_bar_height") or 31)
    use_vis = bool(cfg.get("use_visible_frame", True))
    if use_vis and screen["vis_h"] >= 200:
        top_inset = screen["vis_y"] - screen["ax_y"]
        if top_inset >= 16:
            return dict(
                x=int(round(screen["vis_x"])),
                y=int(round(screen["vis_y"])),
                w=int(round(screen["vis_w"])),
                h=int(round(screen["vis_h"])),
            )
    return dict(
        x=int(round(screen["x"])),
        y=int(round(screen["ax_y"])) + menu,
        w=int(round(screen["w"])),
        h=int(round(screen["h"])) - menu,
    )


def on_screen(win: Dict[str, Any], screen: Dict[str, Any], slack: int = 40) -> bool:
    mid = win["x"] + win["w"] / 2
    return (screen["x"] - slack) <= mid <= (screen["x"] + screen["w"] + slack)


def pick_screen(
    screens: List[Dict[str, Any]],
    cfg: Dict[str, Any],
    wins: Optional[List[Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    if not screens:
        return None
    idx = cfg.get("_display_index")
    if idx is not None:
        for s in screens:
            if s["index"] == idx:
                return s
        return None
    wanted = (cfg.get("display") or "").strip().lower()
    if wanted:
        matches = [s for s in screens if wanted in s["name"].lower()]
        return matches[0] if matches else None

    wins = wins or []
    mains = [w for w in wins if w["name"] in MAIN_NAMES]
    for w in mains:
        for s in screens:
            if on_screen(w, s):
                return s
    rooms = [w for w in wins if is_chat_window(w)]
    if rooms:
        counts: Dict[int, int] = {}
        by_index = {s["index"]: s for s in screens}
        for w in rooms:
            for s in screens:
                if on_screen(w, s):
                    counts[s["index"]] = counts.get(s["index"], 0) + 1
                    break
        if counts:
            best = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
            return by_index.get(best[0])
    for s in screens:
        if s.get("is_primary"):
            return s
    return screens[0]


def format_screen(s: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    u = usable_rect(s, cfg)
    flags = []
    if s.get("is_primary"):
        flags.append("주모니터")
    if s.get("is_main"):
        flags.append("현재 주화면")
    flag = f" ({', '.join(flags)})" if flags else ""
    return (
        f"[{s['index']}] {s['name']}{flag}  "
        f"frame={int(s['x'])},{int(s['ax_y'])} {int(s['w'])}x{int(s['h'])}  "
        f"usable={u['x']},{u['y']} {u['w']}x{u['h']}"
    )


def list_kakao_windows() -> Optional[List[Dict[str, Any]]]:
    code, out, err = run_osa(LIST_SCRIPT)
    if code != 0:
        return None
    if out == "NO_PROCESS":
        return []
    wins: List[Dict[str, Any]] = []
    for line in out.splitlines():
        p = line.split("\t")
        if len(p) < 6:
            continue
        name = p[0]
        try:
            x, y, w, h = int(float(p[1])), int(float(p[2])), int(float(p[3])), int(float(p[4]))
        except ValueError:
            continue
        minimized = p[5].lower() == "true"
        if minimized or w < MIN_WINDOW or h < MIN_WINDOW:
            continue
        wins.append(dict(name=name, x=x, y=y, w=w, h=h))
    return wins


def load_order(cfg: Dict[str, Any]) -> List[str]:
    path = order_path(cfg)
    if not path.exists():
        return []
    try:
        return [ln.strip() for ln in path.read_text(encoding="utf8").splitlines() if ln.strip()]
    except OSError:
        return []


def save_order(cfg: Dict[str, Any], names: List[str]) -> None:
    path = order_path(cfg)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(names) + ("\n" if names else ""), encoding="utf8")
    except OSError:
        pass


def write_posfile(cfg: Dict[str, Any], x: int, y: int, w: int, h: int) -> None:
    path = pos_path(cfg)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{x},{y},{w},{h}\n", encoding="utf8")
    except OSError:
        pass


def resolve_order(rooms: List[Dict[str, Any]], cfg: Dict[str, Any]) -> List[str]:
    live = [w["name"] for w in rooms]
    live_set = set(live)
    prev = load_order(cfg)
    ordered = [n for n in prev if n in live_set]
    known = set(ordered)
    newcomers = [
        w["name"]
        for w in sorted(rooms, key=lambda r: (r["x"], r["name"]))
        if w["name"] not in known
    ]
    if not prev:
        ordered = [w["name"] for w in sorted(rooms, key=lambda r: (r["x"], r["name"]))]
    else:
        ordered.extend(newcomers)
    for n in live:
        if n not in ordered:
            ordered.append(n)
    return ordered


def split_widths(avail: int, n: int) -> List[int]:
    if n <= 0:
        return []
    if avail < n:
        return [max(1, avail // n)] * n
    base, rem = divmod(avail, n)
    return [base + (1 if i < rem else 0) for i in range(n)]


def set_windows(actions: List[Tuple[str, int, int, int, int]]) -> Tuple[int, str, str]:
    # 한 번의 AppleScript에서 앞 앱을 기억하고, 먼저 맞춘 뒤 실패한 창만 짧게 재시도합니다.
    lines = [
        'tell application "System Events"',
        '  if not (exists process "KakaoTalk") then return "NO_PROCESS"',
        "  set beforeName to name of first process whose frontmost is true",
        '  set report to ""',
        '  tell process "KakaoTalk"',
    ]
    for i, (name, x, y, w, h) in enumerate(actions):
        esc = name.replace("\\", "\\\\").replace('"', '\\"')
        lines += [
            "    try",
            f'      set w{i} to window "{esc}"',
            f"      set position of w{i} to {{{x}, {y}}}",
            f"      set size of w{i} to {{{w}, {h}}}",
            "    on error errMsg",
            f'      set report to report & "{esc}" & tab & "ERR " & errMsg & linefeed',
            "    end try",
        ]
    lines.append("    delay 0.03")
    for i, (name, x, y, w, h) in enumerate(actions):
        esc = name.replace("\\", "\\\\").replace('"', '\\"')
        lines += [
            "    try",
            f"      set p to position of w{i}",
            f"      set s to size of w{i}",
            f"      if (item 1 of p) is not {x} or (item 2 of p) is not {y} or (item 1 of s) is not {w} or (item 2 of s) is not {h} then",
            f"        set position of w{i} to {{{x}, {y}}}",
            "        delay 0.03",
            f"        set size of w{i} to {{{w}, {h}}}",
            "        delay 0.03",
            f"        set p to position of w{i}",
            f"        set s to size of w{i}",
            "      end if",
            f'      set report to report & "{esc}" & tab & (item 1 of p as string) & "," & (item 2 of p as string) & tab & (item 1 of s as string) & "x" & (item 2 of s as string) & linefeed',
            "    on error errMsg",
            f'      if report does not contain "{esc}" & tab & "ERR " then set report to report & "{esc}" & tab & "ERR " & errMsg & linefeed',
            "    end try",
        ]
    lines += [
        "  end tell",
        "  set afterName to name of first process whose frontmost is true",
        '  if beforeName is not "" and afterName is not beforeName then',
        "    try",
        "      set frontmost of process beforeName to true",
        '      set report to report & "RESTORE" & tab & afterName & "->" & beforeName & linefeed',
        "    end try",
        "  end if",
        "  return report",
        "end tell",
    ]
    return run_osa("\n".join(lines), timeout=12)


def names_for_log(cfg: Dict[str, Any], items: List[Any]) -> str:
    if not items:
        return "0"
    if not cfg.get("verbose"):
        return str(len(items))
    parts = []
    for it in items:
        if isinstance(it, dict):
            parts.append(it.get("name", ""))
        else:
            parts.append(str(it))
    return ", ".join(p for p in parts if p)


def write_example_config(cfg: Dict[str, Any]) -> int:
    path = data_dir_from(cfg) / DEFAULT_CONFIG_NAME
    example = {
        "display": "",
        "list_width": 0,
        "margin_left": 24,
        "margin_right": 24,
        "max_chats": 3,
        "use_visible_frame": True,
        "menu_bar_height": 31,
        "verbose": False,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(example, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(f"wrote {path}")
    return 0


def tile(cfg: Optional[Dict[str, Any]] = None) -> int:
    if cfg is None:
        cfg = default_config()

    if cfg.get("_write_example_config"):
        return write_example_config(cfg)

    screens = list_screens()
    if not screens:
        log(cfg, "skip: could not read displays")
        return 2

    if cfg.get("_list_displays"):
        for s in screens:
            print(format_screen(s, cfg))
        return 0

    wins = list_kakao_windows()
    if wins is None:
        log(cfg, "list err")
        return 2

    target = pick_screen(screens, cfg, wins)
    if not target:
        wanted = (cfg.get("display") or "").strip() or f"index={cfg.get('_display_index')}"
        log(cfg, f"skip: display not found ({wanted})")
        return 0

    if not wins:
        log(cfg, "no KakaoTalk windows")
        return 0

    usable = usable_rect(target, cfg)
    left_m = int(cfg.get("margin_left") or 0)
    right_m = int(cfg.get("margin_right") or 0)
    inner_x = usable["x"] + left_m
    inner_right = usable["x"] + usable["w"] - right_m
    inner_w = inner_right - inner_x
    if inner_w < 200:
        inner_x = usable["x"]
        inner_right = usable["x"] + usable["w"]
        inner_w = usable["w"]

    list_w = int(cfg.get("list_width") or 0)
    if list_w <= 0:
        list_w = max(1, inner_w // 4)

    my, mh = usable["y"], usable["h"]
    if mh < 200:
        mh = max(200, int(round(target["h"])) - int(cfg.get("menu_bar_height") or 31))

    mains = [w for w in wins if w["name"] in MAIN_NAMES]
    rooms = [w for w in wins if is_chat_window(w) and on_screen(w, target)]
    off = [w for w in wins if is_chat_window(w) and not on_screen(w, target)]
    ignored = [w for w in wins if w["name"] not in MAIN_NAMES and not is_chat_window(w)]
    if ignored:
        log(cfg, "ignore non-chat: " + names_for_log(cfg, ignored))
    if off:
        log(cfg, "leave off-display rooms: " + names_for_log(cfg, off))

    ordered_names = resolve_order(rooms, cfg)
    rooms_by_name: Dict[str, List[Dict[str, Any]]] = {}
    for w in rooms:
        rooms_by_name.setdefault(w["name"], []).append(w)
    ordered: List[Dict[str, Any]] = []
    for n in ordered_names:
        lst = rooms_by_name.get(n) or []
        if lst:
            ordered.append(lst.pop(0))
    save_order(cfg, [w["name"] for w in ordered])
    write_posfile(cfg, inner_x, my, list_w, mh)

    actions: List[Tuple[str, int, int, int, int]] = []
    if mains:
        actions.append((mains[0]["name"], inner_x, my, list_w, mh))
    else:
        log(cfg, "main window not found")

    start_x = inner_x + list_w
    avail = inner_right - start_x
    max_chats = int(cfg.get("max_chats") or 3)
    if max_chats < 1:
        max_chats = 1
    slots = split_widths(avail, max_chats)
    visible_rooms = ordered
    overflow: List[Dict[str, Any]] = []
    if len(ordered) > max_chats:
        visible_rooms = ordered[-max_chats:]
        overflow = ordered[:-max_chats]
        log(
            cfg,
            f"more than {max_chats} chats ({len(ordered)}); "
            f"newest {max_chats} in slots, older overlap last slot: "
            + names_for_log(cfg, overflow),
        )

    last_slot_x = start_x + sum(slots[:-1]) if slots else start_x
    last_slot_w = slots[-1] if slots else avail
    for i, w in enumerate(overflow):
        ox = last_slot_x + 24 * (i + 1)
        max_x = inner_right - last_slot_w
        if ox > max_x:
            ox = max_x
        actions.append((w["name"], ox, my, last_slot_w, mh))

    x = start_x
    for w, wi in zip(visible_rooms, slots):
        actions.append((w["name"], x, my, wi, mh))
        x += wi

    if cfg.get("verbose"):
        plan = " | ".join(f"{n}={ax},{ay} {aw}x{ah}" for n, ax, ay, aw, ah in actions)
    else:
        plan = (
            f"display={target['name']} list={inner_x},{my} {list_w}x{mh} "
            f"chats={len(visible_rooms)} overflow={len(overflow)}"
        )

    if cfg.get("dry_run"):
        log(cfg, "dry-run " + plan)
        if cfg.get("verbose"):
            print(plan)
        else:
            for n, ax, ay, aw, ah in actions:
                kind = "list" if n in MAIN_NAMES else "chat"
                print(f"{kind}\t{ax},{ay}\t{aw}x{ah}")
        return 0

    current = {w["name"]: w for w in wins}
    pending = []
    for act in actions:
        name, ax, ay, aw, ah = act
        cur = current.get(name)
        if cur and cur["x"] == ax and cur["y"] == ay and cur["w"] == aw and cur["h"] == ah:
            continue
        pending.append(act)
    if not pending:
        log(cfg, "already tiled " + plan)
        print(plan)
        return 0

    t0 = time.perf_counter()
    code, out, err = set_windows(pending)
    if "RESTORE" in (out or ""):
        for ln in (out or "").splitlines():
            if ln.startswith("RESTORE"):
                log(cfg, "restored frontmost " + ln[len("RESTORE"):].strip())
    if code != 0:
        log(cfg, f"set failed {err} {out}")
        return 2
    ms = (time.perf_counter() - t0) * 1000
    log(cfg, "tiled in %.0fms " % ms + (out.replace("\n", " | ") if (out and cfg.get("verbose")) else plan))
    print(out or plan) if cfg.get("verbose") else print(plan)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    cfg = parse_args(argv)
    try:
        return tile(cfg)
    except subprocess.TimeoutExpired:
        log(cfg, "timeout")
        return 2
    except Exception as e:
        log(cfg, f"exc {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
