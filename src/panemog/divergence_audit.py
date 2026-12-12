"""Background lite-model semantic auditor for Divergence trees (main vs tangent + topics)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from panemog.divergence import lineage_path, load_run, resolve_panemog_argv, update_run

VALID_LANES: frozenset[str] = frozenset({"main", "tangent", "dead_end"})

_HARNESS_ALIASES: dict[str, str] = {
    "antigravity": "agy",
    "claude-code": "claude",
    "cc": "claude",
    "cdx": "codex",
    "oc": "opencode",
    "cursor-cli": "cursor",
    "cursor-agent": "cursor",
}

_DEFAULT_LITE_MODELS: dict[str, str] = {
    "claude": "haiku",
    "agy": "gemini-4-hydrogen-low",
    "codex": "o4-mini",
}

_STOPWORDS: frozenset[str] = frozenset(
    {
        "the", "and", "for", "with", "into", "from", "that", "this", "mode",
        "branch", "option", "choice", "exploring", "tradeoffs", "cleanly",
        "evaluate", "initial", "divergence", "point", "using", "via", "add",
        "use", "new", "vs", "over", "under", "approach", "tier",
    }
)

_TANGENT_HINTS: frozenset[str] = frozenset(
    {
        "tangent", "detour", "experimental", "experiment", "side", "bonus",
        "wildcard", "rewrite", "rewrite-all", "micro", "fanout", "bloom",
        "crdt", "pubsub", "websocket", "grpc", "redis",
    }
)


def normalize_audit_agent(agent: str | None) -> str:
    """Resolve harness name/alias to canonical Panemog harness key."""
    raw = str(agent or "").strip().lower()
    if not raw:
        return "agy"
    return _HARNESS_ALIASES.get(raw, raw)


def build_lite_audit_command(
    agent: str | None,
    prompt: str,
    *,
    model_override: str = "",
    with_model: bool = True,
) -> list[str]:
    """Build non-interactive single-turn lite-model CLI invocation for any harness."""
    canon = normalize_audit_agent(agent)
    env_model = os.environ.get("PANEMOG_DIVERGE_AUDIT_MODEL", "").strip()
    eff_model = str(model_override or "").strip() or env_model or _DEFAULT_LITE_MODELS.get(canon, "")

    if canon == "claude":
        cmd = ["claude", "-p"]
        if with_model and eff_model:
            cmd.extend(["--model", eff_model])
        cmd.extend(["--no-session-persistence", prompt])
        return cmd

    if canon == "agy":
        cmd = ["agy", "-p"]
        if with_model and eff_model:
            cmd.extend(["--model", eff_model])
        cmd.extend(
            [
                "--effort",
                "low",
                "--disable-slash-commands",
                "--print-timeout",
                "25s",
                prompt,
            ]
        )
        return cmd

    if canon == "codex":
        cmd = ["codex", "exec", "-s", "read-only"]
        if with_model and eff_model:
            cmd.extend(["-m", eff_model])
        cmd.append(prompt)
        return cmd

    if canon == "opencode":
        cmd = ["opencode", "run"]
        if with_model and eff_model:
            cmd.extend(["-m", eff_model])
        cmd.append(prompt)
        return cmd

    if canon == "cursor":
        return ["cursor-agent", "-p", "--output-format", "text", prompt]

    if canon == "grok":
        return ["grok", "-p", prompt]

    return [canon, "-p", prompt]


def compute_audit_fingerprint(run: Mapping[str, Any]) -> str:
    """Return deterministic SHA-256 fingerprint of tree topology + summaries."""
    nodes = run.get("nodes") or {}
    items = []
    for nid in sorted(nodes):
        node = nodes[nid] or {}
        items.append(
            [
                nid,
                str(node.get("parent_id") or ""),
                str(node.get("status") or ""),
                " ".join(str(node.get("title") or "").split())[:64],
                " ".join(str(node.get("snippet") or "").split())[:80],
            ]
        )
    raw = json.dumps(items, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def build_audit_prompt(run: Mapping[str, Any]) -> str:
    """Build compact (~300-600 token) strict-JSON semantic classification prompt."""
    nodes = run.get("nodes") or {}
    root = nodes.get("root") or {}
    root_goal = " ".join(
        str(root.get("prompt") or root.get("snippet") or root.get("title") or "Solve root task").split()
    )[:180]

    compact_nodes = []
    for nid in sorted(nodes):
        n = nodes[nid] or {}
        compact_nodes.append(
            {
                "id": nid,
                "parent": n.get("parent_id"),
                "status": str(n.get("status") or "active"),
                "title": " ".join(str(n.get("title") or nid).split())[:48],
                "snippet": " ".join(str(n.get("snippet") or "").split())[:80],
            }
        )

    payload = json.dumps({"root_goal": root_goal, "nodes": compact_nodes}, separators=(",", ":"))
    return (
        "Classify this branching agent exploration tree into:\n"
        '1) "clusters": 2-4 concise 2-word topic groups: [{"id":0,"name":"Topic Name"},...]\n'
        '2) "nodes": map every node id to {"lane":"main"|"tangent"|"dead_end","cluster":0..3,"reason":"<=70 chars"}.\n'
        '- "main": directly advances root_goal cleanly.\n'
        '- "tangent": interesting side-quest / premature complexity / detour.\n'
        '- "dead_end": pruned, redundant, or off-track.\n'
        '- Keep "root" as "main". Return STRICT JSON ONLY (no markdown, no prose).\n'
        f"TREE={payload}"
    )


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    text = str(raw_text or "").strip()
    if not text:
        return None
    candidates = [text]
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    candidates.extend(fenced)
    first = text.find("{")
    last = text.rfind("}")
    if first != -1 and last > first:
        candidates.append(text[first : last + 1])

    for cand in candidates:
        try:
            obj = json.loads(cand)
        except Exception:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("nodes"), dict):
            return obj
    return None


def parse_audit_response(
    raw_text: str,
    valid_ids: Sequence[str] | set[str],
) -> dict[str, Any] | None:
    """Parse and clamp strict JSON audit response from a lite model."""
    obj = _extract_json_object(raw_text)
    if obj is None:
        return None

    clusters: dict[str, str] = {}
    raw_clusters = obj.get("clusters")
    if isinstance(raw_clusters, list):
        for idx, item in enumerate(raw_clusters[:4]):
            if isinstance(item, Mapping):
                cid = str(int(item.get("id", idx)) % 4)
                cname = " ".join(str(item.get("name") or f"Cluster {cid}").split())[:18]
                if cname:
                    clusters[cid] = cname
    elif isinstance(raw_clusters, Mapping):
        for k, v in list(raw_clusters.items())[:4]:
            try:
                cid = str(int(k) % 4)
            except (TypeError, ValueError):
                cid = "0"
            cname = " ".join(str(v or f"Cluster {cid}").split())[:18]
            if cname:
                clusters[cid] = cname
    if not clusters:
        clusters = {"0": "Core Track", "1": "Alt Paths"}

    valid_cids = sorted(int(k) for k in clusters)
    valid_set = set(valid_ids)
    raw_nodes = obj.get("nodes") or {}
    parsed_nodes: dict[str, dict[str, Any]] = {}

    for nid in valid_set:
        entry = raw_nodes.get(nid)
        if not isinstance(entry, Mapping):
            continue
        lane = str(entry.get("lane") or "main").strip().lower().replace("-", "_").replace(" ", "_")
        if lane not in VALID_LANES:
            lane = "main"
        if nid == "root":
            lane = "main"
        try:
            cid_raw = int(entry.get("cluster", 0))
        except (TypeError, ValueError):
            cid_raw = 0
        cid = cid_raw if cid_raw in valid_cids else valid_cids[cid_raw % len(valid_cids)]
        reason = " ".join(str(entry.get("reason") or "").split())[:70]
        parsed_nodes[nid] = {
            "lane": lane,
            "cluster_id": cid,
            "topic": clusters.get(str(cid), "Core Track"),
            "lane_reason": reason,
        }

    if not parsed_nodes:
        return None
    if "root" in valid_set and "root" not in parsed_nodes:
        cid0 = valid_cids[0]
        parsed_nodes["root"] = {
            "lane": "main",
            "cluster_id": cid0,
            "topic": clusters.get(str(cid0), "Core Track"),
            "lane_reason": "Root objective",
        }
    return {"clusters": clusters, "nodes": parsed_nodes}


def _tokens(text: str) -> list[str]:
    return [
        w
        for w in re.findall(r"[a-z0-9]{3,}", text.lower())
        if w not in _STOPWORDS and not w.startswith("branch")
    ]


def heuristic_audit_run(run: Mapping[str, Any]) -> dict[str, Any]:
    """Deterministic zero-network fallback classifying main vs tangent + topic clusters."""
    nodes = run.get("nodes") or {}
    root = nodes.get("root") or {}
    crowned_id = str(run.get("crowned_node_id") or "")
    win_spine = set(lineage_path(nodes, crowned_id)) if crowned_id and crowned_id in nodes else set()
    root_tokens = set(
        _tokens(f"{root.get('title', '')} {root.get('prompt', '')} {root.get('snippet', '')}")
    )

    # Extract top title tokens across nodes to seed up to 4 readable clusters
    freq: Counter[str] = Counter()
    for nid, n in nodes.items():
        if nid == "root":
            continue
        freq.update(_tokens(str((n or {}).get("title") or "")))
    top_words = [w.upper() if len(w) <= 4 else w.capitalize() for w, _ in freq.most_common(4)]
    defaults = ["Core Architecture", "Storage & Cache", "Sync & Scale", "Edge Protocols"]
    clusters: dict[str, str] = {}
    for idx in range(4):
        if idx < len(top_words):
            clusters[str(idx)] = f"{top_words[idx]} Track"[:18]
        else:
            clusters[str(idx)] = defaults[idx]

    top_keys = [w.lower() for w, _ in freq.most_common(4)]
    node_out: dict[str, dict[str, Any]] = {}

    for nid in sorted(nodes):
        n = nodes[nid] or {}
        st = str(n.get("status") or "active")
        title = " ".join(str(n.get("title") or nid).split())
        ntoks = _tokens(f"{title} {n.get('snippet', '')}")
        tok_set = set(ntoks)

        cid = 0
        for idx, kw in enumerate(top_keys):
            if kw in tok_set:
                cid = idx
                break
        else:
            cid = sum(ord(c) for c in nid) % len(clusters)

        if nid == "root" or nid in win_spine or st == "crowned":
            lane = "main"
            reason = "Direct root objective / winning spine."
        elif st == "pruned":
            lane = "dead_end"
            reason = str(n.get("prune_reason") or "Pruned branch path.")[:70]
        elif tok_set & _TANGENT_HINTS:
            lane = "tangent"
            reason = "Exploratory side-quest diverging from core goal."
        elif tok_set & root_tokens:
            lane = "main"
            reason = "Aligned with root architecture goals."
        elif str(n.get("choice_slot") or "").upper() == "B" and len(nid) >= 2:
            lane = "tangent"
            reason = "Alternative B detour away from primary track."
        else:
            lane = "main"
            reason = "Continues main exploration thread."

        node_out[nid] = {
            "lane": lane,
            "cluster_id": cid,
            "topic": clusters[str(cid)],
            "lane_reason": reason,
        }

    return {"clusters": clusters, "nodes": node_out}


def audit_divergence_run(
    run_id: str,
    *,
    agent: str | None = None,
    model: str | None = None,
    timeout: float = 28.0,
    use_llm: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """Audit ``run_id`` with a lite model (or deterministic fallback) and save results atomically."""
    run = load_run(run_id)
    if not run:
        raise KeyError(f"Unknown Divergence run {run_id!r}")

    fp = compute_audit_fingerprint(run)
    if not force and run.get("audit_fingerprint") == fp and run.get("topic_clusters"):
        return {
            "run_id": run_id,
            "skipped": True,
            "audit_source": run.get("audit_source", "cached"),
            "clusters": run.get("topic_clusters", {}),
        }

    nodes = run.get("nodes") or {}
    eff_agent = normalize_audit_agent(agent or str(run.get("root_agent") or "agy"))
    parsed: dict[str, Any] | None = None
    source = "heuristic"

    if use_llm and os.environ.get("PANEMOG_NO_AUDIT_LLM") != "1" and nodes:
        prompt = build_audit_prompt(run)
        for with_model in (True, False):
            cmd = build_lite_audit_command(
                eff_agent,
                prompt,
                model_override=str(model or ""),
                with_model=with_model,
            )
            exe = shutil.which(cmd[0])
            if not exe:
                break
            try:
                proc = subprocess.run(
                    [exe, *cmd[1:]],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    env={**os.environ, "PANEMOG_CHILD": "1"},
                )
            except (OSError, subprocess.TimeoutExpired):
                continue
            if proc.returncode == 0 and proc.stdout.strip():
                candidate = parse_audit_response(proc.stdout, set(nodes.keys()))
                if candidate is not None:
                    parsed = candidate
                    source = f"llm:{eff_agent}"
                    break

    if parsed is None:
        parsed = heuristic_audit_run(run)
        source = "heuristic"

    clusters = parsed["clusters"]
    node_map = parsed["nodes"]
    now = time.time()

    def _apply(r: dict[str, Any]) -> None:
        r["topic_clusters"] = clusters
        r["audit_fingerprint"] = fp
        r["audit_source"] = source
        r["audit_ts"] = now
        r["audit_in_flight_ts"] = 0.0
        r_nodes = r.get("nodes") or {}
        for nid, meta in node_map.items():
            cur = r_nodes.get(nid)
            if isinstance(cur, dict):
                cur["lane"] = meta["lane"]
                cur["cluster_id"] = meta["cluster_id"]
                cur["topic"] = meta["topic"]
                cur["lane_reason"] = meta["lane_reason"]

    update_run(run_id, _apply)
    return {
        "run_id": run_id,
        "skipped": False,
        "audit_source": source,
        "clusters": clusters,
        "nodes_updated": len(node_map),
    }


def maybe_spawn_divergence_audit(
    run_id: str,
    *,
    panemog_bin: str = "mog",
    force: bool = False,
) -> bool:
    """Spawn a debounced background `mog diverge _audit <run_id>` worker."""
    if os.environ.get("PANEMOG_NO_AUDIT") == "1":
        return False
    if "unittest" in sys.modules and os.environ.get("PANEMOG_ALLOW_AUDIT_SPAWN") != "1":
        return False

    run = load_run(run_id)
    if not run or run.get("ended_at") is not None:
        return False
    fp = compute_audit_fingerprint(run)
    now = time.time()

    def _claim(r: dict[str, Any]) -> bool:
        if not force:
            if r.get("audit_fingerprint") == fp and r.get("topic_clusters"):
                return False
            in_flight = float(r.get("audit_in_flight_ts") or 0.0)
            if in_flight > 0.0 and (now - in_flight) < 30.0:
                return False
        r["audit_in_flight_ts"] = now
        return True

    _, claimed = update_run(run_id, _claim)
    if not claimed:
        return False

    cmd = resolve_panemog_argv(panemog_bin, "diverge", "_audit", "--run", run_id)
    if force:
        cmd.append("--force")
    try:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            env={**os.environ, "PANEMOG_CHILD": "1"},
        )
        return True
    except OSError:
        return False
