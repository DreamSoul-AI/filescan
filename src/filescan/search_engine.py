import os
import subprocess
import json
from collections import defaultdict
from pathlib import Path
from typing import List, Dict, Any, Optional


# -------------------------------------------------
# Sort by semantic priority
# -------------------------------------------------

PRIORITY = {
    "definition": 0,
    "declaration": 0,
    "inherits": 1,
    "calls": 2,
    "references": 3,
    "imports": 4,
    "unknown": 5,
}


class SearchEngine:
    """
    Hybrid search engine:
    - ripgrep for fast text search
    - AST graph for semantic enrichment
    """

    def __init__(self, root: Path, ast_graph):
        """
        ast_graph must be builder.ast
        """
        self.root = Path(root).resolve()
        self.graph = ast_graph

    # -------------------------------------------------
    # Public API
    # -------------------------------------------------

    def search(self, query: str) -> List[Dict[str, Any]]:

        matches = list(self._grep(query))
        if not matches:
            return []

        results = []

        # Resolve semantic targets by symbol name
        target_ids = set(self.graph.by_name.get(query, []))
        occurrences = self._positioned_relations(target_ids)

        for m in matches:
            file_path = Path(m["file"]).resolve()

            try:
                module_path = os.path.normpath(
                    os.path.relpath(file_path, self.root)
                )
            except ValueError:
                continue

            container_id = self._find_symbol_at(
                module_path,
                m["line"],
                target_ids,
            )

            container = (
                self.graph.nodes.get(container_id)
                if container_id
                else None
            )

            match_type = "unknown"

            # -------------------------------------------------
            # 1️⃣ Definition
            # -------------------------------------------------
            is_target = not target_ids or container_id in target_ids
            if is_target and container and container.get("lineno"):
                try:
                    if int(container["lineno"]) == m["line"]:
                        match_type = "declaration" if container.get("kind") == "declaration" else "definition"
                except (ValueError, TypeError):
                    pass

            if match_type == "unknown":
                positioned = [edge for edge in occurrences.get((module_path, m["line"]), ())
                              if any(start < int(edge["end_column"]) and end > int(edge["column"])
                                     for start, end in m.get("spans", ()))]
                if positioned:
                    edge = min(positioned, key=lambda item: PRIORITY.get(item["relation"], 99))
                    match_type = edge["relation"]
                    container_id = edge["source"]
                    container = self.graph.nodes[container_id]

            if match_type == "unknown" and container_id and target_ids:
                for edge in self.graph.out_edges.get(container_id, []):
                    if edge["target"] in target_ids and "column" not in edge:
                        match_type = edge.get("relation", "unknown")
                        break

            results.append({
                "file": str(file_path),
                "line": m["line"],
                "text": m["text"].strip(),
                "symbol_id": container_id,
                "symbol": container,
                "match_type": match_type,
            })

        results.sort(
            key=lambda r: (
                PRIORITY.get(r["match_type"], 99),
                r["file"],
                r["line"],
            )
        )

        return results

    def _positioned_relations(self, targets):
        occurrences = defaultdict(list)
        for target in targets:
            for edge in self.graph.in_edges.get(target, ()):
                if edge.get("column") in (None, "") or edge["lineno"] != edge["end_lineno"]:
                    continue
                source = self.graph.nodes[edge["source"]]
                path = os.path.normpath(source["module_path"])
                occurrences[path, int(edge["lineno"])].append(edge)
        return occurrences

    # -------------------------------------------------
    # Symbol Resolver
    # -------------------------------------------------

    def _find_symbol_at(
        self, module_path: str, line: int, target_ids: Optional[set[str]] = None
    ) -> Optional[str]:

        candidates = []

        for start, end, nid in self.graph.symbols_by_file.get(module_path, []):
            if start <= line <= end:
                is_target = start == line and target_ids is not None and nid in target_ids
                candidates.append((not is_target, end - start, nid))

        if not candidates:
            return None

        return min(candidates)[2]

    # -------------------------------------------------
    # Ripgrep Layer
    # -------------------------------------------------

    def _grep(self, query: str):

        cmd = [
            "rg",
            "--json",
            "--line-number",
            "--with-filename",
            query,
            str(self.root),
        ]

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
        except FileNotFoundError:
            raise RuntimeError(
                "ripgrep (rg) not found. Please install it."
            )

        for line in proc.stdout:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue

            if event.get("type") == "match":
                yield {
                    "file": event["data"]["path"]["text"],
                    "line": event["data"]["line_number"],
                    "text": event["data"]["lines"]["text"],
                    "spans": [(match["start"], match["end"]) for match in event["data"]["submatches"]],
                }

        proc.wait()
