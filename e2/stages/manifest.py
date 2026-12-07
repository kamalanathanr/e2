"""A project's packaging manifest: packaging.yml (or .yaml) at the repository root.

It lists the apps the project ships (targets) and the files each one must leave out. When a project has one,
the Target Platform stage builds only the targets it declares, each from a copy of the workspace without its
excluded files, with the builder and settings the target names. Without one, E2 works as before.

    exclude: [tools/**, "**/*.md"]            # every target
    targets:
      macos:   {platform: mac, builder: pyinstaller, spec: packaging/app.spec, output: dmg, exclude: [android/**]}
      windows: {platform: windows, builder: pyinstaller, spec: packaging/app.spec, installer: packaging/win.iss}
      tv:      {platform: android, builder: gradle, dir: android, task: assembleRelease}
      ios:     {platform: ios, builder: xcode, dir: ios, project: project.yml, scheme: App}

TV platforms are tv_android and tv_ios. When the manifest declares none for a selected TV platform, the
android (or ios) targets are built for it instead, from the same code (ios ones with the tvOS SDK).
"""
import os
import shutil
from fnmatch import fnmatchcase
from pathlib import Path

import yaml

NAMES = ("packaging.yml", "packaging.yaml")
PLATFORMS = {"mac", "windows", "linux", "ios", "android", "tv_android", "tv_ios"}
TV = {"tv_android": "android", "tv_ios": "ios"}
BUILDERS = {"pyinstaller", "gradle", "xcode"}
KEEP = {".git", ".venv", ".e2venv", ".e2build"}  # never copied into a target's build folder


def path(ws: Path) -> Path | None:
    return next((ws / n for n in NAMES if (ws / n).is_file()), None)


def load(ws: Path) -> dict | None:
    """The manifest, checked; None when the project has none."""
    f = path(ws)
    if not f:
        return None
    m = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    targets = m.get("targets") or {}
    if not isinstance(targets, dict) or not targets:
        raise ValueError(f"{f.name}: 'targets' is empty")
    for name, t in targets.items():
        if t.get("platform") not in PLATFORMS:
            raise ValueError(f"{f.name}: target '{name}' needs platform: one of {', '.join(sorted(PLATFORMS))}")
        if t.get("builder") not in BUILDERS:
            raise ValueError(f"{f.name}: target '{name}' needs builder: one of {', '.join(sorted(BUILDERS))}")
    return m


def targets_for(m: dict, platform: str) -> list[tuple[str, dict]]:
    own = [(n, t) for n, t in m["targets"].items() if t["platform"] == platform]
    if own or platform not in TV:
        return own
    return [(f"{n}-tv", {**t, "platform": platform}) for n, t in m["targets"].items()
            if t["platform"] == TV[platform] and (platform != "tv_ios" or t["builder"] == "xcode")]


def excludes(m: dict, target: dict) -> list[str]:
    return list(m.get("exclude") or []) + list(target.get("exclude") or [])


def excluded(rel: str, patterns: list[str]) -> bool:
    """`rel` is relative to the repository root with forward slashes. "dir/**" drops a folder, "**/x" matches at any depth."""
    rel = rel.strip("/")
    for p in patterns:
        if fnmatchcase(rel, p) or (p.startswith("**/") and fnmatchcase(rel, p[3:])):
            return True
        if p.endswith("/**") and (rel == p[:-3] or rel.startswith(p[:-2])):
            return True
    return False


def stage(ws: Path, name: str, patterns: list[str]) -> tuple[Path, int]:
    """Copy the workspace into .e2build/targets/<name> without the excluded files. Returns (folder, files left out)."""
    dst = ws / ".e2build" / "targets" / name
    shutil.rmtree(dst, ignore_errors=True)
    dropped = 0

    def ignore(d, names):
        nonlocal dropped
        rd = Path(d).relative_to(ws).as_posix()
        skip = set()
        for n in names:
            rel = n if rd == "." else f"{rd}/{n}"
            if (rd == "." and n in KEEP) or (excluded(rel, patterns) and rel not in NAMES):
                skip.add(n)
                if n not in KEEP:
                    dropped += sum(len(f) for _, _, f in os.walk(Path(d) / n)) if (Path(d) / n).is_dir() else 1
        return skip

    shutil.copytree(ws, dst, ignore=ignore, symlinks=True)
    return dst, dropped


def leaked(built: Path, patterns: list[str]) -> list[str]:
    """Folders excluded as a whole ("tools/**") that still turned up at a built app's data root."""
    whole = {p[:-3] for p in patterns if p.endswith("/**") and "*" not in p[:-3] and "/" not in p[:-3]}
    roots = [d for d in (built / "Contents" / "Resources", built / "_internal", built) if d.is_dir()]
    return sorted({str(r / b) for r in roots for b in whole if (r / b).exists()})


def _count_left_out(ws: Path, patterns: list[str]) -> tuple[int, list[str]]:
    """How many files a target's build would leave out, and the top-level paths they come from (no copying)."""
    n, tops = 0, set()
    for d, dirs, files in os.walk(ws):
        rd = Path(d).relative_to(ws).as_posix()
        for x in list(dirs):
            rel = x if rd == "." else f"{rd}/{x}"
            if (rd == "." and x in KEEP) or x == ".git":
                dirs.remove(x)
            elif excluded(rel, patterns):
                dirs.remove(x)
                n += sum(len(f) for _, _, f in os.walk(Path(d) / x))
                tops.add(rel + "/")
        for x in files:
            rel = x if rd == "." else f"{rd}/{x}"
            if rel not in NAMES and excluded(rel, patterns):
                n += 1
                tops.add(rel)
    return n, sorted(tops)


def preview(ws: Path) -> dict:
    """What the dashboard shows: the manifest's targets, what each leaves out, and how much that is right now."""
    f = path(ws)
    if not f:
        return {"found": False, "names": list(NAMES)}
    try:
        m = load(ws)
    except Exception as e:  # noqa: BLE001
        return {"found": True, "file": f.name, "error": str(e)}
    shared = list(m.get("exclude") or [])
    targets = []
    for name, t in m["targets"].items():
        own = list(t.get("exclude") or [])
        count, paths = _count_left_out(ws, shared + own)
        kept = sorted(x.name + ("/" if x.is_dir() else "") for x in ws.iterdir()
                      if x.name not in KEEP and x.name != ".git" and not excluded(x.name, shared + own))
        targets.append({"included": kept, "name": name, "platform": t["platform"], "builder": t["builder"], "output": t.get("output") or "",
                        "exclude": own, "left_out": count, "paths": paths[:40]})
    return {"found": True, "file": f.name, "app": m.get("app") or {}, "exclude": shared, "targets": targets}
