#!/usr/bin/env python3
"""Generate a GitHub issue dependency graph from exported issue JSON."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


DEPENDS_ON_RE = re.compile(r"\bdepends on\s+#(\d+)\b", re.IGNORECASE)
BLOCKS_RE = re.compile(r"\bblocks\s+#(\d+)\b", re.IGNORECASE)
RELATED_ISSUES_HEADING_RE = re.compile(r"^(#{1,6})\s+Related Issues\s*$", re.IGNORECASE)
MARKDOWN_HEADING_RE = re.compile(r"^(#{1,6})\s+.+$")


@dataclass(frozen=True, order=True)
class EdgeEvidence:
    blocker: int
    blocked: int
    reason: str
    source_issue: int


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Generate a deterministic dependency graph from exported GitHub issue JSON. "
            "Dependencies are parsed from issue bodies using 'Depends on #N' and 'Blocks #N'."
        )
    )
    parser.add_argument(
        "input",
        nargs="?",
        default="tasks.json",
        help="Path to the exported issues JSON file. Defaults to tasks.json.",
    )
    parser.add_argument(
        "--format",
        choices=("json", "mermaid", "dot", "all"),
        default="all",
        help="Output format. Defaults to all.",
    )
    parser.add_argument(
        "--output-dir",
        help="Directory to write outputs into. Required when --format=all.",
    )
    parser.add_argument(
        "--indent",
        type=int,
        default=2,
        help="JSON indentation size. Defaults to 2.",
    )
    return parser.parse_args()


def load_issues(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    if isinstance(payload, list):
        issues = payload
    elif isinstance(payload, dict) and isinstance(payload.get("tasks"), list):
        issues = payload["tasks"]
    else:
        raise ValueError(
            "Unsupported JSON structure. Expected a top-level array or an object with a 'tasks' array."
        )

    normalized = []
    for issue in issues:
        issue_id = issue.get("id")
        if not isinstance(issue_id, int):
            continue

        normalized.append(
            {
                "id": issue_id,
                "title": str(issue.get("title") or f"Issue {issue_id}"),
                "body": str(issue.get("body") or ""),
                "url": issue.get("url"),
                "state": issue.get("state"),
            }
        )

    return sorted(normalized, key=lambda issue: issue["id"])


def strip_related_issues_sections(body: str) -> str:
    lines = body.splitlines()
    kept: list[str] = []
    skipping = False
    skip_level = 0

    for line in lines:
        related_match = RELATED_ISSUES_HEADING_RE.match(line.strip())
        if related_match:
            skipping = True
            skip_level = len(related_match.group(1))
            continue

        if skipping:
            heading_match = MARKDOWN_HEADING_RE.match(line.strip())
            if heading_match and len(heading_match.group(1)) <= skip_level:
                skipping = False
            else:
                continue

        if not skipping:
            kept.append(line)

    return "\n".join(kept)


def parse_edges(issues: Iterable[dict]) -> list[dict]:
    edge_map: dict[tuple[int, int], dict[str, set[int] | int | set[str]]] = {}

    for issue in issues:
        issue_id = issue["id"]
        body = strip_related_issues_sections(issue["body"])

        for match in DEPENDS_ON_RE.finditer(body):
            dependency_id = int(match.group(1))
            if dependency_id == issue_id:
                continue
            key = (dependency_id, issue_id)
            edge_map.setdefault(
                key,
                {"blocker": dependency_id, "blocked": issue_id, "reasons": set(), "source_issues": set()},
            )
            edge_map[key]["reasons"].add("depends_on")
            edge_map[key]["source_issues"].add(issue_id)

        for match in BLOCKS_RE.finditer(body):
            blocked_id = int(match.group(1))
            if blocked_id == issue_id:
                continue
            key = (issue_id, blocked_id)
            edge_map.setdefault(
                key,
                {"blocker": issue_id, "blocked": blocked_id, "reasons": set(), "source_issues": set()},
            )
            edge_map[key]["reasons"].add("blocks")
            edge_map[key]["source_issues"].add(issue_id)

    return [
        {
            "blocker": blocker,
            "blocked": blocked,
            "reasons": sorted(edge_map[(blocker, blocked)]["reasons"]),
            "source_issues": sorted(edge_map[(blocker, blocked)]["source_issues"]),
        }
        for blocker, blocked in sorted(edge_map)
    ]


def build_adjacency(node_ids: list[int], edges: list[dict]) -> tuple[dict[int, list[int]], dict[int, int]]:
    adjacency = {node_id: [] for node_id in node_ids}
    indegree = {node_id: 0 for node_id in node_ids}

    for edge in edges:
        adjacency[edge["blocker"]].append(edge["blocked"])
        indegree[edge["blocked"]] += 1

    for blocked_ids in adjacency.values():
        blocked_ids.sort()

    return adjacency, indegree


def topological_order(node_ids: list[int], edges: list[dict]) -> list[int]:
    adjacency, indegree = build_adjacency(node_ids, edges)
    queue = deque(sorted(node_id for node_id, degree in indegree.items() if degree == 0))
    ordered: list[int] = []

    while queue:
        node_id = queue.popleft()
        ordered.append(node_id)
        for blocked_id in adjacency[node_id]:
            indegree[blocked_id] -= 1
            if indegree[blocked_id] == 0:
                queue.append(blocked_id)

    return ordered


def canonical_cycle(cycle: list[int]) -> tuple[int, ...]:
    ring = cycle[:-1]
    rotations = []
    for index in range(len(ring)):
        rotations.append(tuple(ring[index:] + ring[:index]))
    reversed_ring = list(reversed(ring))
    for index in range(len(reversed_ring)):
        rotations.append(tuple(reversed_ring[index:] + reversed_ring[:index]))
    return min(rotations)


def detect_cycles(node_ids: list[int], edges: list[dict]) -> list[list[int]]:
    adjacency, _ = build_adjacency(node_ids, edges)
    cycles: set[tuple[int, ...]] = set()

    def visit(start: int, current: int, path: list[int], seen: set[int]) -> None:
        for neighbor in adjacency[current]:
            if neighbor == start:
                cycles.add(canonical_cycle(path + [start]))
                continue
            if neighbor < start or neighbor in seen:
                continue
            visit(start, neighbor, path + [neighbor], seen | {neighbor})

    for node_id in node_ids:
        visit(node_id, node_id, [node_id], {node_id})

    return [list(cycle) + [cycle[0]] for cycle in sorted(cycles)]


def issue_label(issue: dict | None, issue_id: int) -> str:
    if issue is None:
        return f"#{issue_id}"
    return f"#{issue_id} {issue['title']}"


def mermaid_safe(text: str) -> str:
    return text.replace('"', "'")


def dot_safe(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def build_graph(issues: list[dict], edges: list[dict]) -> dict:
    issue_by_id = {issue["id"]: issue for issue in issues}
    node_ids = sorted(
        {issue["id"] for issue in issues} | {edge["blocker"] for edge in edges} | {edge["blocked"] for edge in edges}
    )
    cycles = detect_cycles(node_ids, edges)
    ordered = topological_order(node_ids, edges)
    has_cycle = len(ordered) != len(node_ids)

    nodes = [
        {
            "id": node_id,
            "title": issue_by_id.get(node_id, {}).get("title"),
            "url": issue_by_id.get(node_id, {}).get("url"),
            "state": issue_by_id.get(node_id, {}).get("state"),
            "missing": node_id not in issue_by_id,
        }
        for node_id in node_ids
    ]

    return {
        "summary": {
            "issue_count": len(nodes),
            "edge_count": len(edges),
            "cycle_count": len(cycles),
            "has_cycle": has_cycle,
        },
        "nodes": nodes,
        "edges": edges,
        "cycles": cycles,
        "topological_order": None if has_cycle else ordered,
    }


def render_json(graph: dict, indent: int) -> str:
    return json.dumps(graph, ensure_ascii=False, indent=indent) + "\n"


def render_mermaid(graph: dict) -> str:
    node_lines = ["flowchart TD"]
    node_ids = [node["id"] for node in graph["nodes"]]
    node_lookup = {node["id"]: node for node in graph["nodes"]}

    for node_id in node_ids:
        label = mermaid_safe(issue_label(node_lookup.get(node_id), node_id))
        node_lines.append(f'  issue_{node_id}["{label}"]')

    for edge in graph["edges"]:
        node_lines.append(f"  issue_{edge['blocker']} --> issue_{edge['blocked']}")

    if graph["summary"]["has_cycle"]:
        for cycle in graph["cycles"]:
            path = " -> ".join(f"#{node_id}" for node_id in cycle)
            node_lines.append(f"  %% cycle: {path}")

    return "\n".join(node_lines) + "\n"


def render_dot(graph: dict) -> str:
    lines = ["digraph issue_dependencies {", "  rankdir=LR;"]
    node_lookup = {node["id"]: node for node in graph["nodes"]}

    for node in graph["nodes"]:
        label = dot_safe(issue_label(node_lookup.get(node["id"]), node["id"]))
        lines.append(f'  issue_{node["id"]} [label="{label}"];')

    for edge in graph["edges"]:
        lines.append(f'  issue_{edge["blocker"]} -> issue_{edge["blocked"]};')

    for cycle in graph["cycles"]:
        path = " -> ".join(f"#{node_id}" for node_id in cycle)
        lines.append(f'  // cycle: {path}')

    lines.append("}")
    return "\n".join(lines) + "\n"


def write_outputs(graph: dict, output_dir: Path, formats: list[str], indent: int) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    renderers = {
        "json": output_dir / "issue-dependency-graph.json",
        "mermaid": output_dir / "issue-dependency-graph.mmd",
        "dot": output_dir / "issue-dependency-graph.dot",
    }
    contents = {
        "json": render_json(graph, indent),
        "mermaid": render_mermaid(graph),
        "dot": render_dot(graph),
    }
    written: list[Path] = []

    for format_name in formats:
        path = renderers[format_name]
        path.write_text(contents[format_name], encoding="utf-8")
        written.append(path)

    return written


def main() -> int:
    args = parse_args()

    if args.format == "all" and not args.output_dir:
        print("--output-dir is required when --format=all", file=sys.stderr)
        return 2

    issues = load_issues(Path(args.input))
    edges = parse_edges(issues)
    graph = build_graph(issues, edges)
    requested_formats = ["json", "mermaid", "dot"] if args.format == "all" else [args.format]

    if args.output_dir:
        written = write_outputs(graph, Path(args.output_dir), requested_formats, args.indent)
        for path in written:
            print(path)
        return 0

    if args.format == "json":
        sys.stdout.write(render_json(graph, args.indent))
    elif args.format == "mermaid":
        sys.stdout.write(render_mermaid(graph))
    elif args.format == "dot":
        sys.stdout.write(render_dot(graph))
    else:
        print("--format=all requires --output-dir", file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
