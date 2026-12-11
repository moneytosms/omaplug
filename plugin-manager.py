#!/usr/bin/env python3
"""Plugin and bar manager data layer for Omaplug (stdlib only).

Reads: `omarchy plugin list --json`, `omarchy-shell shell listShellConfig`,
and git state of plugin checkouts. Writes: only through `omarchy bar` and
`omarchy plugin` commands. Never touches shell.json or pushes anything.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

NESTED_WARNING = "nested widgets do not load on Omarchy 4.6"
POINTER_FLAGS = {" ": "match", "+": "moved", "-": "uninitialized", "U": "conflict"}
PLUGINS_DIR = Path(os.path.realpath(Path.home() / ".config/omarchy/plugins"))


def entry_id(entry):
    if isinstance(entry, dict):
        entry = entry.get("id")
    return entry if isinstance(entry, str) and entry else None


def walk_layout(config):
    """Yield (id, section, index, host) for top-level bar entries and nested children."""
    layout = (config.get("bar") or {}).get("layout") or {}
    for section, entries in layout.items():
        if not isinstance(entries, list):
            continue
        for index, entry in enumerate(entries):
            eid = entry_id(entry)
            if eid is None:
                continue
            yield eid, section, index, None
            if isinstance(entry, dict):
                for key in ("items", "widgets"):
                    children = entry.get(key)
                    if not isinstance(children, list):
                        continue
                    for child in children:
                        cid = entry_id(child)
                        if cid is not None:
                            yield cid, section, index, eid


def classify(plugins, config):
    """One row per installed plugin: in-bar, nested, enabled or disabled."""
    top, nested = {}, {}
    layout_ids = set()
    for eid, section, index, host in walk_layout(config):
        layout_ids.add(eid)
        if host is None:
            top.setdefault(eid, (section, index))
        else:
            nested.setdefault(eid, host)

    rows = []
    known = set()
    for plugin in plugins:
        pid = plugin["id"]
        known.add(pid)
        row = {
            "id": pid,
            "name": plugin.get("name", pid),
            "kinds": plugin.get("kinds", []),
            "firstParty": bool(plugin.get("firstParty")),
            "enabled": bool(plugin.get("enabled")),
            "section": None,
            "index": None,
            "host": None,
            "warning": None,
        }
        if pid in top:
            row["state"] = "in-bar"
            row["section"], row["index"] = top[pid]
        elif pid in nested:
            row["state"] = "nested"
            row["host"] = nested[pid]
            row["warning"] = NESTED_WARNING
        elif row["enabled"]:
            row["state"] = "enabled"
        else:
            row["state"] = "disabled"
        rows.append(row)

    orphans = sorted(layout_ids - known)
    return rows, orphans


def verify_placement(config, pid, section, index=None):
    """Re-read result: is pid top-level in section (at index, when given)?"""
    for eid, sec, idx, host in walk_layout(config):
        if host is None and eid == pid and sec == section:
            return index is None or idx == index
    return False


def parse_submodule_status(text):
    """Parse `git submodule status` lines: '<flag><sha> <path> (<describe>)'."""
    out = []
    for line in text.splitlines():
        if len(line) < 42:
            continue
        parts = line[1:].split(" ", 2)
        if len(parts) < 2:
            continue
        path = parts[1]
        out.append({
            "id": os.path.basename(path),
            "path": path,
            "pointer": POINTER_FLAGS.get(line[0], "unknown"),
        })
    return out


def parse_dirty(porcelain):
    return len([line for line in porcelain.splitlines() if line.strip()])


def parse_counts(text):
    """`rev-list --left-right --count HEAD...REF` -> (ahead, behind)."""
    left, right = text.split()
    return int(left), int(right)


def git(args, cwd, timeout=30):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=timeout)


def drift_for(path, fetch):
    dirty = parse_dirty(git(["status", "--porcelain", "--untracked-files=normal"], path).stdout)
    ref = None
    if fetch:
        fetched = git(["fetch", "--quiet", "origin", "HEAD"], path, timeout=15)
        if fetched.returncode == 0:
            ref = "FETCH_HEAD"
    else:
        if git(["rev-parse", "--verify", "-q", "origin/HEAD"], path).returncode == 0:
            ref = "origin/HEAD"
    ahead = behind = None
    if ref:
        counted = git(["rev-list", "--left-right", "--count", f"HEAD...{ref}"], path)
        if counted.returncode == 0:
            ahead, behind = parse_counts(counted.stdout)
    if dirty:
        state = "dirty"
    elif ahead is None:
        state = "unknown"
    elif ahead and behind:
        state = "diverged"
    elif behind:
        state = "behind"
    elif ahead:
        state = "ahead"
    else:
        state = "current"
    return {"dirty": dirty, "ahead": ahead, "behind": behind, "state": state}


def dotfiles_root():
    top = git(["rev-parse", "--show-toplevel"], PLUGINS_DIR)
    return Path(top.stdout.strip())


def read_drift(fetch):
    root = dotfiles_root()
    status = git(["submodule", "status"], root)
    rows = []
    for sub in parse_submodule_status(status.stdout):
        if not sub["path"].startswith("desktop/.config/omarchy/plugins/"):
            continue
        row = dict(sub)
        row.update(drift_for(root / sub["path"], fetch))
        rows.append(row)
    return rows


def read_state():
    plugins = json.loads(run_ok(["omarchy", "plugin", "list", "--json"]))
    config = json.loads(run_ok(["omarchy-shell", "shell", "listShellConfig"]))
    return classify(plugins, config), config


def run_ok(args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise SystemExit(f"{args[0]} {args[1]}: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def write(args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=60)
    return result.returncode == 0, (result.stdout + result.stderr).strip()


def print_rows(rows, orphans):
    print(f"{'STATE':<9} {'ID':<40} PLACEMENT")
    for row in rows:
        if row["state"] == "in-bar":
            where = f"{row['section']}[{row['index']}]"
        elif row["state"] == "nested":
            where = f"in {row['host']} (does not load on 4.6)"
        else:
            where = "-"
        print(f"{row['state']:<9} {row['id']:<40} {where}")
    print(f"{len(rows)} plugins")
    if orphans:
        print(f"layout ids with no installed plugin: {', '.join(orphans)}")


def print_drift(rows):
    print(f"{'STATE':<9} {'ID':<40} {'POINTER':<12} {'DIRTY':<6} AHEAD/BEHIND")
    for row in rows:
        counts = "?" if row["ahead"] is None else f"{row['ahead']}/{row['behind']}"
        print(f"{row['state']:<9} {row['id']:<40} {row['pointer']:<12} {row['dirty']:<6} {counts}")
    print(f"{len(rows)} submodules")


def main(argv):
    parser = argparse.ArgumentParser(prog="plugin-manager.py")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="plugins with live state")
    p_list.add_argument("--json", action="store_true")

    p_drift = sub.add_parser("drift", help="submodule drift per plugin")
    p_drift.add_argument("--fetch", action="store_true", help="fetch origin before comparing")
    p_drift.add_argument("--json", action="store_true")

    p_move = sub.add_parser("move", help="move a bar widget, verified by re-reading the shell config")
    p_move.add_argument("id")
    p_move.add_argument("section")
    p_move.add_argument("--index", type=int)

    p_remove = sub.add_parser("remove", help="remove a widget from the bar (omarchy plugin disable)")
    p_remove.add_argument("id")

    p_update = sub.add_parser("update", help="omarchy plugin update <id> --yes")
    p_update.add_argument("id")

    args = parser.parse_args(argv)

    if args.command == "list":
        (rows, orphans), _ = read_state()
        if args.json:
            print(json.dumps({"plugins": rows, "orphanLayoutIds": orphans}, indent=2))
        else:
            print_rows(rows, orphans)
        return 0

    if args.command == "drift":
        rows = read_drift(args.fetch)
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            print_drift(rows)
        return 0

    if args.command == "move":
        cmd = ["omarchy", "bar", "move", args.id, "--section", args.section]
        if args.index is not None:
            cmd += ["--index", str(args.index)]
        ok, out = write(cmd)
        if not ok:
            print(f"move failed: {out}", file=sys.stderr)
            return 1
        config = json.loads(run_ok(["omarchy-shell", "shell", "listShellConfig"]))
        if not verify_placement(config, args.id, args.section, args.index):
            print(f"move not verified: {args.id} is not at {args.section}", file=sys.stderr)
            return 1
        print(f"verified: {args.id} in {args.section}" + (f"[{args.index}]" if args.index is not None else ""))
        return 0

    if args.command == "remove":
        ok, out = write(["omarchy", "plugin", "disable", args.id])
        if not ok:
            print(f"remove failed: {out}", file=sys.stderr)
            return 1
        (rows, _), _ = read_state()
        row = next((r for r in rows if r["id"] == args.id), None)
        if row is None or row["state"] == "in-bar":
            print(f"remove not verified: {args.id} is still on the bar", file=sys.stderr)
            return 1
        print(f"verified: {args.id} is {row['state']}, off the bar")
        return 0

    if args.command == "update":
        ok, out = write(["omarchy", "plugin", "update", args.id, "--yes"])
        print(out)
        return 0 if ok else 1

    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
