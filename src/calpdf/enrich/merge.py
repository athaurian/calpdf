from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# Merging with an existing outline
# ---------------------------------------------------------------------------


def _flatten_tree(
    entries: list[dict[str, Any]], level: int = 1
) -> list[tuple[dict[str, Any], int]]:
    """Flatten a ToC tree into (entry, level) pairs."""
    flat: list[tuple[dict[str, Any], int]] = []
    for entry in entries:
        flat.append((entry, level))
        flat.extend(_flatten_tree(entry.get("children") or [], level + 1))
    return flat


def _tree_from_flat(items: list[tuple[dict[str, Any], int]]) -> list[dict[str, Any]]:
    """Rebuild a ToC tree from (entry, level) pairs."""
    roots: list[dict[str, Any]] = []
    stack: list[tuple[int, dict[str, Any]]] = []
    for entry, level in items:
        node = {key: value for key, value in entry.items() if key != "children"}
        node["children"] = []
        while stack and stack[-1][0] >= level:
            stack.pop()
        if stack:
            stack[-1][1]["children"].append(node)
        else:
            roots.append(node)
        stack.append((level, node))
    return roots


def merge_missing(
    existing: list[dict[str, Any]],
    proposed: list[dict[str, Any]],
    tolerance: int = 2,
) -> list[dict[str, Any]]:
    """Merge *proposed* entries into *existing*, keeping every existing entry.

    Existing entries win when a proposed entry targets a page within
    *tolerance* of one they already cover. Existing entries without a page
    target are dropped because the ToC JSON format requires one.
    """
    merged: list[tuple[dict[str, Any], int, int]] = []
    for index, (entry, level) in enumerate(_flatten_tree(existing)):
        if not isinstance(entry.get("page_number"), int):
            continue
        merged.append((entry, level, index))
    for entry, level in _flatten_tree(proposed):
        page = entry["page_number"]
        if any(abs(page - other["page_number"]) <= tolerance for other, _, _ in merged):
            continue
        merged.append((entry, level, len(merged)))
    merged.sort(key=lambda item: (item[0]["page_number"], item[2]))
    return _tree_from_flat([(entry, level) for entry, level, _ in merged])
