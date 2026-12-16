#!/usr/bin/env python3
"""Strict allowlisted wrapper around `agent-browser` over sandboxed CDP (:3112).

Restricts QA (Tester) to isolated local e2e pages (`http://localhost:3100`),
confined screenshot writes under `scenarios/_bot/.results/screenshots`, safe
flag/selector parsing, and a minimal sanitized environment.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import secrets
import stat
import subprocess
import sys
from pathlib import Path
from typing import Sequence
from urllib.parse import urlsplit, urlunsplit

# Keep AGENT_BROWSER_BIN, CDP_PORT, NAMESPACE, SESSION synced with e2e-stack.sh.
AGENT_BROWSER_BIN = Path(
    "/Applications/Orca.app/Contents/Resources/agent-browser-darwin-arm64"
)
E2E_RUN_DIR = Path("/Users/vyductan/.vyductan-team/e2e-stack")
AB_HOME = E2E_RUN_DIR / "ab-home"
RESULTS_DIR = Path(
    "/Users/vyductan/Developer/vyductan-tester/apps/e2e/scenarios/_bot/.results"
)
SCREENSHOT_DIR = RESULTS_DIR / "screenshots"
CDP_PORT = "3112"
NAMESPACE = "vdt-qa"
SESSION = "qa"
CANONICAL_NETLOC = "localhost:3100"
ALLOWED_HOSTS = frozenset({"localhost", "127.0.0.1"})

MAX_ARGS = 20
MAX_ARG_LEN = 4000
CMD_TIMEOUT_SEC = 60

REL_SHOT_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}"
    r"(?:/[A-Za-z0-9][A-Za-z0-9._-]{0,79})?\.png\Z"
)
ATTR_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_:-]{0,63}\Z")
KEY_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._-]{0,39}\Z")
TAB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}\Z")
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}\Z")
CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")

ALLOWED_BUTTONS = frozenset({"left", "right", "middle"})
ALLOWED_MODIFIERS = frozenset({"control", "shift", "alt", "meta"})
ALLOWED_DIRECTIONS = frozenset({"up", "down", "left", "right"})
ALLOWED_LOADS = frozenset({"load", "domcontentloaded", "networkidle"})
ALLOWED_MEDIA = frozenset({"dark", "light", "reduced-motion"})
ALLOWED_FIND_LOCATORS = frozenset(
    {"role", "text", "label", "placeholder", "alt", "title", "testid"}
)
ALLOWED_FIND_ACTIONS = frozenset({"click", "fill", "check", "hover", "text"})
ALLOWED_GET_SELECTORS = frozenset({"text", "html", "value", "count", "box", "styles"})
ALLOWED_IS_CHECKS = frozenset({"visible", "enabled", "checked"})


def _check_single_line(value: str, label: str) -> str:
    if not value:
        raise ValueError(f"{label}: must not be empty")
    if CTRL_RE.search(value):
        raise ValueError(f"{label}: contains control characters")
    return value


def _safe_nonflag_text(value: str, label: str, max_len: int = 200) -> str:
    _check_single_line(value, label)
    if len(value) > max_len:
        raise ValueError(f"{label}: exceeds max length {max_len}")
    if value.startswith("-"):
        raise ValueError(f"{label}: must not start with '-'")
    return value


def _safe_selector(value: str, label: str = "selector") -> str:
    return _safe_nonflag_text(value, label, max_len=MAX_ARG_LEN)


def _next_arg(args: list[str], index: int, desc: str) -> str:
    if index + 1 >= len(args):
        raise ValueError(f"{desc} requires a value")
    return args[index + 1]


def _parse_int(raw: str, label: str, low: int, high: int) -> str:
    if not re.match(r"^-?[0-9]+\Z", raw):
        raise ValueError(f"{label}: expected integer in {low}..{high}")
    val = int(raw)
    if val < low or val > high:
        raise ValueError(f"{label}: out of range {low}..{high}")
    return str(val)


def normalize_local_url(raw: str) -> str:
    """Restrict navigation strictly to `http://localhost:3100` (rewriting 127.0.0.1/paths)."""
    _check_single_line(raw, "url")
    if any(ch.isspace() for ch in raw):
        raise ValueError("url: whitespace is not allowed")
    if raw.startswith("/"):
        if raw.startswith("//"):
            raise ValueError("url: protocol-relative '//' is not allowed")
        return f"http://{CANONICAL_NETLOC}{raw}"

    parts = urlsplit(raw)
    if parts.scheme.lower() != "http":
        raise ValueError("url: only http://localhost:3100 or relative /path is allowed")
    if parts.username is not None or parts.password is not None:
        raise ValueError("url: userinfo is not allowed")
    if (parts.hostname or "").lower() not in ALLOWED_HOSTS:
        raise ValueError("url: only localhost or 127.0.0.1 is allowed")
    if parts.port != 3100:
        raise ValueError("url: only port 3100 is allowed")
    return urlunsplit(("http", CANONICAL_NETLOC, parts.path or "/", parts.query, parts.fragment))


def _validate_dir_chain(
    path: Path, *, stop_at: Path | None = None, create: bool = False
) -> None:
    """Verify ancestors up to `stop_at` are non-symlink directories, optionally creating them."""
    ancestors: list[Path] = []
    cur = path
    while True:
        ancestors.append(cur)
        if stop_at is not None and cur == stop_at:
            break
        if cur.parent == cur:
            break
        if cur.exists() and stop_at is None:
            break
        cur = cur.parent
    for directory in reversed(ancestors):
        if directory.is_symlink():
            raise ValueError(f"symlink directory is forbidden: {directory}")
        if directory.exists():
            if not directory.is_dir():
                raise ValueError(f"expected directory at {directory}")
        elif create:
            directory.mkdir(parents=False, exist_ok=True)


def _check_existing_file_safe(path: Path) -> None:
    """Reject symlinks, directories, special files, hard links, or foreign-owned targets."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"target must be a regular non-symlink file: {path}")
    if st.st_nlink != 1:
        raise ValueError(f"hard-linked target is forbidden: {path}")
    if st.st_uid != os.getuid():
        raise ValueError(f"target not owned by current user: {path}")


def _resolve_with_missing_tail(path: Path) -> Path:
    missing: list[str] = []
    cur = path
    while not cur.exists():
        if cur.parent == cur:
            break
        missing.append(cur.name)
        cur = cur.parent
    resolved = cur.resolve(strict=True)
    for part in reversed(missing):
        resolved = resolved / part
    return resolved


def resolve_screenshot_path(
    rel: str | None,
    screenshot_dir: Path = SCREENSHOT_DIR,
    *,
    create_dirs: bool = False,
) -> Path:
    """Resolve screenshot output path strictly inside `screenshot_dir` without symlinks or hard links."""
    stop_parent = (
        screenshot_dir.parent if screenshot_dir.name == "screenshots" else screenshot_dir
    )
    _validate_dir_chain(screenshot_dir, stop_at=stop_parent, create=create_dirs)

    if rel is None:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        rel_clean = f"shot-{stamp}-{secrets.token_hex(3)}.png"
    else:
        _check_single_line(rel, "screenshot path")
        if not REL_SHOT_RE.match(rel):
            raise ValueError(
                "screenshot path: must be <name>.png or <id8>/<name>.png under screenshots/"
            )
        segments = rel.split("/")
        if any(seg in ("", ".", "..") for seg in segments):
            raise ValueError("screenshot path: traversal segments are not allowed")
        rel_clean = rel

    candidate = screenshot_dir / rel_clean
    if "/" in rel_clean:
        _validate_dir_chain(candidate.parent, stop_at=screenshot_dir, create=create_dirs)
    _check_existing_file_safe(candidate)

    base_resolved = _resolve_with_missing_tail(screenshot_dir)
    target_resolved = _resolve_with_missing_tail(candidate)
    if os.path.commonpath([str(base_resolved), str(target_resolved)]) != str(base_resolved):
        raise ValueError("screenshot path escapes screenshots directory")
    return target_resolved


def _parse_open(cmd_args: list[str]) -> list[str]:
    if len(cmd_args) != 1:
        raise ValueError("open/goto/navigate requires exactly 1 URL or /path")
    return ["open", "--", normalize_local_url(cmd_args[0])]


def _parse_zero(cmd: str, cmd_args: list[str]) -> list[str]:
    if cmd_args:
        raise ValueError(f"{cmd} takes no arguments")
    return [cmd]


def _parse_snapshot(cmd_args: list[str]) -> list[str]:
    out = ["snapshot"]
    i = 0
    while i < len(cmd_args):
        tok = cmd_args[i]
        if tok in ("-i", "-c", "-u", "--delta", "--full", "--json"):
            out.append(tok)
            i += 1
        elif tok in ("-s", "--selector"):
            sel = _safe_selector(_next_arg(cmd_args, i, f"snapshot {tok}"), "snapshot selector")
            out.extend([tok, sel])
            i += 2
        elif tok in ("-d", "--depth"):
            depth = _parse_int(_next_arg(cmd_args, i, f"snapshot {tok}"), "snapshot depth", 1, 20)
            out.extend([tok, depth])
            i += 2
        else:
            raise ValueError(f"snapshot: unsupported argument {tok!r}")
    return out


def _parse_read(cmd_args: list[str]) -> list[str]:
    out = ["read"]
    i = 0
    while i < len(cmd_args):
        tok = cmd_args[i]
        if tok == "--outline":
            out.append(tok)
            i += 1
        elif tok == "--filter":
            pattern = _safe_nonflag_text(_next_arg(cmd_args, i, "read --filter"), "read filter", 120)
            out.extend(["--filter", pattern])
            i += 2
        else:
            raise ValueError(f"read: unsupported argument {tok!r}")
    return out


def _parse_screenshot(
    cmd_args: list[str], screenshot_dir: Path, *, create_dirs: bool = False
) -> list[str]:
    flags: list[str] = []
    rel_path: str | None = None
    for tok in cmd_args:
        if tok in ("--annotate", "--full", "--if-changed"):
            if tok not in flags:
                flags.append(tok)
        elif tok.startswith("-"):
            raise ValueError(f"screenshot: unsupported flag {tok!r}")
        elif rel_path is None:
            rel_path = tok
        else:
            raise ValueError("screenshot accepts at most one output path")
    resolved = resolve_screenshot_path(
        rel_path, screenshot_dir=screenshot_dir, create_dirs=create_dirs
    )
    return ["screenshot", *flags, "--", str(resolved)]


def _parse_console_or_errors(cmd: str, cmd_args: list[str]) -> list[str]:
    out = [cmd]
    for tok in cmd_args:
        if tok in ("--clear", "--json"):
            out.append(tok)
        else:
            raise ValueError(f"{cmd}: unsupported argument {tok!r}")
    return out


def _parse_network(cmd_args: list[str]) -> list[str]:
    if not cmd_args:
        raise ValueError("network requires 'requests' or 'request <id>'")
    sub = cmd_args[0]
    rest = cmd_args[1:]
    if sub == "requests":
        out = ["network", "requests"]
        i = 0
        while i < len(rest):
            tok = rest[i]
            if tok in ("--clear", "--json"):
                out.append(tok)
                i += 1
            elif tok == "--filter":
                pattern = _safe_nonflag_text(
                    _next_arg(rest, i, "network requests --filter"), "network filter", 120
                )
                out.extend(["--filter", pattern])
                i += 2
            else:
                raise ValueError(f"network requests: unsupported argument {tok!r}")
        return out
    if sub == "request":
        if len(rest) != 1 or not REQUEST_ID_RE.match(rest[0]):
            raise ValueError("network request requires a single valid request id")
        return ["network", "request", rest[0]]
    raise ValueError(f"network: unsupported subcommand {sub!r}")


def _parse_get(cmd_args: list[str]) -> list[str]:
    if not cmd_args:
        raise ValueError("get requires a property name")
    sub = cmd_args[0]
    rest = cmd_args[1:]
    if sub in ("url", "title"):
        if rest:
            raise ValueError(f"get {sub} takes no selector")
        return ["get", sub]
    if sub in ALLOWED_GET_SELECTORS:
        if len(rest) != 1:
            raise ValueError(f"get {sub} requires exactly 1 selector")
        return ["get", sub, _safe_selector(rest[0])]
    if sub == "attr":
        if len(rest) != 2:
            raise ValueError("get attr requires <selector> <attr-name>")
        sel = _safe_selector(rest[0])
        attr = rest[1]
        if not ATTR_NAME_RE.match(attr):
            raise ValueError(f"get attr: invalid attribute name {attr!r}")
        return ["get", "attr", sel, attr]
    raise ValueError(f"get: unsupported property {sub!r}")


def _parse_is(cmd_args: list[str]) -> list[str]:
    if len(cmd_args) != 2 or cmd_args[0] not in ALLOWED_IS_CHECKS:
        raise ValueError("is requires <visible|enabled|checked> <selector>")
    return ["is", cmd_args[0], _safe_selector(cmd_args[1])]


def _parse_click(cmd: str, cmd_args: list[str]) -> list[str]:
    flags: list[str] = []
    positionals: list[str] = []
    has_new_tab = False
    has_button_or_mods = False
    i = 0
    while i < len(cmd_args):
        tok = cmd_args[i]
        if tok == "--new-tab" and cmd == "click":
            has_new_tab = True
            flags.append(tok)
            i += 1
        elif tok == "--button":
            btn = _next_arg(cmd_args, i, f"{cmd} --button")
            if btn not in ALLOWED_BUTTONS:
                raise ValueError(f"{cmd} --button must be left, right, or middle")
            has_button_or_mods = True
            flags.extend(["--button", btn])
            i += 2
        elif tok == "--modifiers":
            raw_mods = _next_arg(cmd_args, i, f"{cmd} --modifiers")
            mods = [m.strip().lower() for m in raw_mods.split(",") if m.strip()]
            if not mods or any(m not in ALLOWED_MODIFIERS for m in mods):
                raise ValueError(f"{cmd} --modifiers supports only control, shift, alt, meta")
            has_button_or_mods = True
            flags.extend(["--modifiers", ",".join(mods)])
            i += 2
        elif tok.startswith("-"):
            raise ValueError(f"{cmd}: unsupported flag {tok!r}")
        else:
            positionals.append(tok)
            i += 1
    if has_new_tab and has_button_or_mods:
        raise ValueError("click --new-tab cannot be combined with --button or --modifiers")
    if len(positionals) != 1:
        raise ValueError(f"{cmd} requires exactly 1 selector")
    return [cmd, *flags, "--", _safe_selector(positionals[0])]


def _parse_single_selector(cmd: str, cmd_args: list[str]) -> list[str]:
    if len(cmd_args) != 1:
        raise ValueError(f"{cmd} requires exactly 1 selector")
    return [cmd, "--", _safe_selector(cmd_args[0])]


def _parse_fill_or_type(cmd: str, cmd_args: list[str]) -> list[str]:
    if len(cmd_args) != 2:
        raise ValueError(f"{cmd} requires <selector> <text>")
    sel = _safe_selector(cmd_args[0])
    text = cmd_args[1]
    if "\x00" in text:
        raise ValueError(f"{cmd}: text contains NUL byte")
    return [cmd, sel, "--", text]


def _parse_key(cmd: str, cmd_args: list[str]) -> list[str]:
    if len(cmd_args) != 1 or not KEY_NAME_RE.match(cmd_args[0]):
        raise ValueError(f"{cmd} requires a valid single key specifier")
    return [cmd, cmd_args[0]]


def _parse_keyboard(cmd_args: list[str]) -> list[str]:
    if len(cmd_args) != 2 or cmd_args[0] not in ("type", "inserttext"):
        raise ValueError("keyboard requires <type|inserttext> <text>")
    text = cmd_args[1]
    if "\x00" in text:
        raise ValueError("keyboard: text contains NUL byte")
    return ["keyboard", cmd_args[0], "--", text]


def _parse_select(cmd_args: list[str]) -> list[str]:
    flags: list[str] = []
    positionals: list[str] = []
    i = 0
    while i < len(cmd_args):
        tok = cmd_args[i]
        if tok == "--by":
            by_mode = _next_arg(cmd_args, i, "select --by")
            if by_mode not in ("value", "label"):
                raise ValueError("select --by must be 'value' or 'label'")
            flags.extend(["--by", by_mode])
            i += 2
        elif tok.startswith("-"):
            raise ValueError(f"select: unsupported flag {tok!r}")
        else:
            positionals.append(tok)
            i += 1
    if len(positionals) < 2 or len(positionals) > 6:
        raise ValueError("select requires <selector> and 1..5 option values")
    sel = _safe_selector(positionals[0])
    values = [_check_single_line(v, "select option") for v in positionals[1:]]
    return ["select", sel, *flags, "--", *values]


def _parse_drag(cmd_args: list[str]) -> list[str]:
    if len(cmd_args) != 2:
        raise ValueError("drag requires <src-selector> <dst-selector>")
    return ["drag", "--", _safe_selector(cmd_args[0], "drag src"), _safe_selector(cmd_args[1], "drag dst")]


def _parse_scroll(cmd_args: list[str]) -> list[str]:
    if len(cmd_args) not in (1, 2) or cmd_args[0] not in ALLOWED_DIRECTIONS:
        raise ValueError("scroll requires <up|down|left|right> [px]")
    out = ["scroll", cmd_args[0]]
    if len(cmd_args) == 2:
        out.append(_parse_int(cmd_args[1], "scroll px", 1, 10000))
    return out


def _parse_mouse(cmd_args: list[str]) -> list[str]:
    if not cmd_args:
        raise ValueError("mouse requires move, down, up, or wheel")
    sub = cmd_args[0]
    rest = cmd_args[1:]
    if sub == "move":
        if len(rest) != 2:
            raise ValueError("mouse move requires <x> <y>")
        return [
            "mouse",
            "move",
            _parse_int(rest[0], "mouse x", 0, 5000),
            _parse_int(rest[1], "mouse y", 0, 5000),
        ]
    if sub in ("down", "up"):
        if not rest:
            return ["mouse", sub]
        if len(rest) == 1 and rest[0] in ALLOWED_BUTTONS:
            return ["mouse", sub, rest[0]]
        raise ValueError(f"mouse {sub} takes optional left|right|middle")
    if sub == "wheel":
        if len(rest) not in (1, 2):
            raise ValueError("mouse wheel requires <dy> [dx]")
        out = ["mouse", "wheel", _parse_int(rest[0], "mouse dy", -5000, 5000)]
        if len(rest) == 2:
            out.append(_parse_int(rest[1], "mouse dx", -5000, 5000))
        return out
    raise ValueError(f"mouse: unsupported subcommand {sub!r}")


def _parse_find(cmd_args: list[str]) -> list[str]:
    flags: list[str] = []
    positionals: list[str] = []
    i = 0
    while i < len(cmd_args):
        tok = cmd_args[i]
        if tok == "--exact":
            flags.append("--exact")
            i += 1
        elif tok == "--name":
            name_val = _safe_nonflag_text(_next_arg(cmd_args, i, "find --name"), "find --name", 200)
            flags.extend(["--name", name_val])
            i += 2
        elif tok.startswith("-"):
            raise ValueError(f"find: unsupported flag {tok!r}")
        else:
            positionals.append(tok)
            i += 1
    if len(positionals) not in (3, 4):
        raise ValueError("find requires <locator> <value> <action> [text]")
    locator, value, action = positionals[0], positionals[1], positionals[2]
    if locator not in ALLOWED_FIND_LOCATORS:
        raise ValueError(f"find: unsupported locator {locator!r}")
    if action not in ALLOWED_FIND_ACTIONS:
        raise ValueError(f"find: unsupported action {action!r}")
    safe_val = _safe_nonflag_text(value, "find value", 500)
    out = ["find", locator, safe_val, action]
    if len(positionals) == 4:
        if action != "fill":
            raise ValueError(f"find action {action!r} does not take extra text")
        out.append(_safe_nonflag_text(positionals[3], "find fill text", 500))
    out.extend(flags)
    return out


def _parse_wait(cmd_args: list[str]) -> list[str]:
    if not cmd_args:
        raise ValueError("wait requires milliseconds, selector, or a single wait flag")
    tok = cmd_args[0]
    if tok in ("--text", "-t"):
        if len(cmd_args) != 2:
            raise ValueError("wait --text requires 1 text argument")
        return ["wait", "--text", _safe_nonflag_text(cmd_args[1], "wait text", 300)]
    if tok in ("--url", "-u"):
        if len(cmd_args) != 2:
            raise ValueError("wait --url requires 1 URL pattern")
        return ["wait", "--url", _safe_nonflag_text(cmd_args[1], "wait url", 300)]
    if tok in ("--load", "-l"):
        if len(cmd_args) != 2 or cmd_args[1] not in ALLOWED_LOADS:
            raise ValueError("wait --load must be load, domcontentloaded, or networkidle")
        return ["wait", "--load", cmd_args[1]]
    if tok in ("--fn", "-f"):
        if len(cmd_args) != 2:
            raise ValueError("wait --fn requires 1 JS expression")
        return ["wait", "--fn", _safe_nonflag_text(cmd_args[1], "wait fn", 300)]
    if len(cmd_args) != 1:
        raise ValueError("wait requires exactly 1 selector or ms value")
    if re.match(r"^[0-9]+\Z", tok):
        return ["wait", _parse_int(tok, "wait ms", 1, 30000)]
    return ["wait", _safe_selector(tok, "wait selector")]


def _parse_dialog(cmd_args: list[str]) -> list[str]:
    if not cmd_args:
        raise ValueError("dialog requires status, accept, or dismiss")
    sub = cmd_args[0]
    rest = cmd_args[1:]
    if sub in ("status", "dismiss"):
        if rest:
            raise ValueError(f"dialog {sub} takes no arguments")
        return ["dialog", sub]
    if sub == "accept":
        if not rest:
            return ["dialog", "accept"]
        if len(rest) == 1:
            return ["dialog", "accept", _safe_nonflag_text(rest[0], "dialog text", 300)]
        raise ValueError("dialog accept takes at most 1 prompt answer")
    raise ValueError(f"dialog: unsupported subcommand {sub!r}")


def _parse_tab(cmd_args: list[str]) -> list[str]:
    if not cmd_args:
        return ["tab"]
    sub = cmd_args[0]
    rest = cmd_args[1:]
    if sub == "list":
        if rest:
            raise ValueError("tab list takes no arguments")
        return ["tab", "list"]
    if sub == "new":
        if not rest:
            return ["tab", "new"]
        if len(rest) == 1:
            return ["tab", "new", normalize_local_url(rest[0])]
        raise ValueError("tab new takes at most 1 URL or /path")
    if sub == "close":
        if not rest:
            return ["tab", "close"]
        if len(rest) == 1 and TAB_ID_RE.match(rest[0]):
            return ["tab", "close", rest[0]]
        raise ValueError("tab close: invalid tab id or label")
    if not rest and TAB_ID_RE.match(sub):
        return ["tab", sub]
    raise ValueError(f"tab: unsupported subcommand {sub!r}")


def _parse_set(cmd_args: list[str]) -> list[str]:
    if not cmd_args:
        raise ValueError("set requires viewport, device, or media")
    sub = cmd_args[0]
    rest = cmd_args[1:]
    if sub == "viewport":
        if len(rest) not in (2, 3):
            raise ValueError("set viewport requires <width> <height> [dpr]")
        out = [
            "set",
            "viewport",
            _parse_int(rest[0], "viewport width", 200, 3840),
            _parse_int(rest[1], "viewport height", 200, 2160),
        ]
        if len(rest) == 3:
            out.append(_parse_int(rest[2], "viewport dpr", 1, 3))
        return out
    if sub == "device":
        if len(rest) != 1:
            raise ValueError("set device requires 1 device name")
        return ["set", "device", _safe_nonflag_text(rest[0], "device name", 80)]
    if sub == "media":
        if len(rest) != 1 or rest[0] not in ALLOWED_MEDIA:
            raise ValueError("set media must be dark, light, or reduced-motion")
        return ["set", "media", rest[0]]
    raise ValueError(f"set: unsupported setting {sub!r}")


def build_agent_browser_args(
    argv: Sequence[str],
    *,
    screenshot_dir: Path = SCREENSHOT_DIR,
    create_dirs: bool = False,
) -> list[str]:
    """Validate QA CLI arguments against a strict per-subcommand allowlist."""
    if not argv:
        raise ValueError("missing subcommand (example: open /todo, snapshot -i, screenshot)")
    if len(argv) > MAX_ARGS:
        raise ValueError(f"too many arguments (max {MAX_ARGS})")
    for arg in argv:
        if not isinstance(arg, str):
            raise ValueError("all arguments must be strings")
        if "\x00" in arg:
            raise ValueError("NUL bytes are not allowed in arguments")
        if len(arg) > MAX_ARG_LEN:
            raise ValueError(f"argument exceeds max length {MAX_ARG_LEN}")

    cmd = argv[0]
    rest = list(argv[1:])

    if cmd in ("open", "goto", "navigate"):
        return _parse_open(rest)
    if cmd in ("back", "forward", "reload"):
        return _parse_zero(cmd, rest)
    if cmd == "snapshot":
        return _parse_snapshot(rest)
    if cmd == "read":
        return _parse_read(rest)
    if cmd == "screenshot":
        return _parse_screenshot(rest, screenshot_dir, create_dirs=create_dirs)
    if cmd in ("console", "errors"):
        return _parse_console_or_errors(cmd, rest)
    if cmd == "network":
        return _parse_network(rest)
    if cmd == "get":
        return _parse_get(rest)
    if cmd == "is":
        return _parse_is(rest)
    if cmd in ("click", "dblclick"):
        return _parse_click(cmd, rest)
    if cmd in ("hover", "focus", "check", "uncheck", "scrollintoview", "highlight"):
        return _parse_single_selector(cmd, rest)
    if cmd in ("fill", "type"):
        return _parse_fill_or_type(cmd, rest)
    if cmd in ("press", "keydown", "keyup"):
        return _parse_key(cmd, rest)
    if cmd == "keyboard":
        return _parse_keyboard(rest)
    if cmd == "select":
        return _parse_select(rest)
    if cmd == "drag":
        return _parse_drag(rest)
    if cmd == "scroll":
        return _parse_scroll(rest)
    if cmd == "mouse":
        return _parse_mouse(rest)
    if cmd == "find":
        return _parse_find(rest)
    if cmd == "wait":
        return _parse_wait(rest)
    if cmd == "dialog":
        return _parse_dialog(rest)
    if cmd == "tab":
        return _parse_tab(rest)
    if cmd == "set":
        return _parse_set(rest)

    raise ValueError(f"unsupported subcommand {cmd!r}")


def build_env(
    *, ab_home: Path = AB_HOME, screenshot_dir: Path = SCREENSHOT_DIR
) -> dict[str, str]:
    """Return a minimal sanitized environment for running `agent-browser`."""
    return {
        "PATH": "/usr/bin:/bin",
        "HOME": str(ab_home),
        "TMPDIR": str(ab_home / "tmp"),
        "LANG": "en_US.UTF-8",
        "AGENT_BROWSER_NO_VERSION_CHECK": "1",
        "AGENT_BROWSER_CONTENT_BOUNDARIES": "1",
        "AGENT_BROWSER_MAX_OUTPUT": "20000",
        "AGENT_BROWSER_SCREENSHOT_DIR": str(screenshot_dir),
        "AGENT_BROWSER_IDLE_TIMEOUT_MS": "600000",
    }


def main(
    argv: Sequence[str] | None = None,
    *,
    bin_path: Path = AGENT_BROWSER_BIN,
    ab_home: Path = AB_HOME,
    screenshot_dir: Path = SCREENSHOT_DIR,
) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    try:
        cmd_args = build_agent_browser_args(
            raw, screenshot_dir=screenshot_dir, create_dirs=False
        )
        if not bin_path.is_file():
            raise ValueError(f"missing binary {bin_path}")
        if ab_home.parent.is_dir():
            _validate_dir_chain(ab_home / "tmp", stop_at=ab_home.parent, create=True)
        elif not (ab_home / "tmp").is_dir():
            raise ValueError(
                f"missing {ab_home / 'tmp'} (start stack first with e2e-stack.sh)"
            )
        if cmd_args[0] == "screenshot":
            cmd_args = build_agent_browser_args(
                raw, screenshot_dir=screenshot_dir, create_dirs=True
            )
    except (ValueError, OSError) as exc:
        print(f"vdt-qa-browser: {exc}", file=sys.stderr)
        return 2

    full_cmd = [
        str(bin_path),
        "--namespace",
        NAMESPACE,
        "--session",
        SESSION,
        "--cdp",
        CDP_PORT,
        *cmd_args,
    ]
    try:
        res = subprocess.run(
            full_cmd,
            cwd=str(ab_home),
            env=build_env(ab_home=ab_home, screenshot_dir=screenshot_dir),
            capture_output=True,
            text=True,
            timeout=CMD_TIMEOUT_SEC,
            check=False,
        )
    except subprocess.TimeoutExpired:
        print(
            f"vdt-qa-browser: timed out after {CMD_TIMEOUT_SEC}s",
            file=sys.stderr,
        )
        return 124
    except OSError as exc:
        print(f"vdt-qa-browser: execution error: {exc}", file=sys.stderr)
        return 1

    if res.stdout:
        sys.stdout.write(res.stdout)
    if res.stderr:
        sys.stderr.write(res.stderr)
    combined = (res.stdout or "") + "\n" + (res.stderr or "")
    if res.returncode != 0 and "CDP connection failed" in combined:
        print(
            "Hint: start the stack first with e2e-stack.sh (or e2e-stack.sh branch ...)",
            file=sys.stderr,
        )
    return res.returncode


if __name__ == "__main__":
    sys.exit(main())
