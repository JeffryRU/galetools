"""Summary of a DevKit session (events.jsonl + frames.jsonl written by the Vanilla+ DevKit mod). Pure, no I/O."""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field


@dataclass
class ErrorGroup:
    source: str
    message: str
    count: int
    stack: str = ""
    scene: str = ""
    last_command: str = ""


@dataclass
class SceneStats:
    scene: str
    seconds: int = 0
    fps_avg: float = 0.0
    fps_min: float = 0.0
    low1_min: float = 0.0
    worst_ms: float = 0.0
    gc_per_min: float = 0.0
    mem_max_mb: float = 0.0
    enemies_max: int = 0


@dataclass
class SessionSummary:
    errors: list[ErrorGroup] = field(default_factory=list)
    scenes: list[SceneStats] = field(default_factory=list)
    kinds: Counter = field(default_factory=Counter)
    spikes: list[tuple[str, float]] = field(default_factory=list)     # (scene, ms)
    deaths: list[str] = field(default_factory=list)
    zones: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    last_player: dict | None = None
    bad_lines: int = 0


def _parse(lines: list[str], summary: SessionSummary) -> list[dict]:
    out = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            summary.bad_lines += 1   # last line may be half-written while the game runs
    return out


def summarize_session(event_lines: list[str], frame_lines: list[str]) -> SessionSummary:
    s = SessionSummary()
    groups: dict[tuple[str, str], ErrorGroup] = {}
    for e in _parse(event_lines, s):
        kind = e.get("kind", "?")
        s.kinds[kind] += 1
        if kind == "error":
            key = (e.get("source", ""), e.get("message", ""))
            g = groups.get(key)
            if g is None:
                g = groups[key] = ErrorGroup(key[0], key[1], 0, e.get("stack", ""), e.get("scene", ""), e.get("last_command", ""))
            g.count = max(g.count + 1, int(e.get("occurrence", 1)))
        elif kind == "error_counts":
            for k, n in e.items():
                if k in ("t", "kind", "scene") or "|" not in k:
                    continue
                source, message = k.split("|", 1)
                for g in groups.values():
                    if g.source == source and _norm(g.message) == message:
                        g.count = max(g.count, int(n))
        elif kind == "spike":
            s.spikes.append((e.get("scene", ""), float(e.get("ms", 0))))
        elif kind == "death":
            s.deaths.append(f"{e.get('victim', '?')} (por {e.get('attacker', '?')}, {e.get('scene', '')})")
        elif kind == "map_zone":
            s.zones.append(f"{e.get('zone', '?')} en {e.get('scene', '')} {e.get('pos', '')}")
        elif kind == "cmd_done":
            s.commands.append(f"{e.get('cmd')}: {'ok' if e.get('ok') else 'ERROR ' + str(e.get('error', ''))}")
    s.errors = sorted(groups.values(), key=lambda g: -g.count)

    per_scene: dict[str, list[dict]] = {}
    for f in _parse(frame_lines, s):
        per_scene.setdefault(f.get("scene", "?"), []).append(f)
        if f.get("player"):
            s.last_player = f["player"]
    for scene, rows in per_scene.items():
        fps = [float(r.get("fps", 0)) for r in rows]
        st = SceneStats(scene, seconds=len(rows))
        st.fps_avg = round(sum(fps) / len(fps), 1)
        st.fps_min = round(min(fps), 1)
        st.low1_min = round(min(float(r.get("low1", 0)) for r in rows), 1)
        st.worst_ms = round(max(float(r.get("worst_ms", 0)) for r in rows), 1)
        st.gc_per_min = round(sum(int(r.get("gc0", 0)) for r in rows) * 60 / len(rows), 1)
        st.mem_max_mb = round(max(float(r.get("mem_mb", 0)) for r in rows), 1)
        st.enemies_max = max(int(r.get("enemies", 0)) for r in rows)
        s.scenes.append(st)
    return s


def _norm(text: str) -> str:
    """Same normalisation as the mod uses for its repeat counters (each run of digits -> '#')."""
    out, digits = [], False
    for c in text:
        if c.isdigit():
            if not digits:
                out.append("#")
            digits = True
        else:
            out.append(c)
            digits = False
    return "".join(out)
