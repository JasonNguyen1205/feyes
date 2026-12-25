"""Leakage-safe deterministic FEYES dataset grouping and split planning."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import sqlite3
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable

DEFAULT_RATIOS = {"train": 0.70, "validation": 0.15, "test": 0.15}
PLACEHOLDER_SESSION_IDS = {"_client_writable"}


class DatasetValidationError(ValueError):
    pass


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _effective_session(row: dict[str, str]) -> str:
    session_id = (row.get("session_id") or "").strip()
    if session_id not in PLACEHOLDER_SESSION_IDS:
        return session_id
    # `_client_writable` is a storage namespace, not a session identity.
    # The next path segment is the actual capture session UUID.
    parts = Path(row.get("source_relative_path") or "").parts
    if len(parts) >= 2 and parts[0] == session_id:
        return parts[1]
    return ""


def _row_keys(row: dict[str, str]) -> tuple[str, ...]:
    keys = []
    for field, value in (
        ("product", (row.get("product_id") or "").strip()),
        ("session", _effective_session(row)),
        ("sha256", (row.get("sha256") or "").strip().lower()),
    ):
        if value:
            keys.append(f"{field}:{value}")
    if not keys:
        raise DatasetValidationError(
            f"Record has no usable product/session/hash grouping keys: {row.get('source_relative_path')}"
        )
    return tuple(keys)


def _group_rows(rows: list[dict[str, str]]) -> dict[str, list[int]]:
    parent = list(range(len(rows)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[max(left_root, right_root)] = min(left_root, right_root)

    key_owner: dict[str, int] = {}
    for index, row in enumerate(rows):
        for key in _row_keys(row):
            owner = key_owner.setdefault(key, index)
            union(index, owner)

    components: dict[int, list[int]] = defaultdict(list)
    for index in range(len(rows)):
        components[find(index)].append(index)

    groups: dict[str, list[int]] = {}
    for indexes in components.values():
        identity = sorted(
            f"{(rows[i].get('sha256') or '').lower()}:{rows[i].get('source_relative_path', '')}"
            for i in indexes
        )
        group_id = hashlib.sha256("\n".join(identity).encode()).hexdigest()[:20]
        groups[group_id] = indexes
    return groups


def _assign_groups(groups: dict[str, list[int]], ratios: dict[str, float], seed: int) -> dict[str, str]:
    names = list(ratios)
    total = sum(len(indexes) for indexes in groups.values())
    targets = {name: total * ratios[name] for name in names}
    counts = Counter({name: 0 for name in names})
    assigned: dict[str, str] = {}
    tie_break = {group_id: hashlib.sha256(f"{seed}:{group_id}".encode()).hexdigest() for group_id in groups}
    ordered = sorted(groups, key=lambda gid: (-len(groups[gid]), tie_break[gid], gid))
    for group_id in ordered:
        # Assign to the split with the largest proportional deficit.
        chosen = max(names, key=lambda name: ((targets[name] - counts[name]) / targets[name], -names.index(name)))
        assigned[group_id] = chosen
        counts[chosen] += len(groups[group_id])
    return assigned


def _overlap_audit(rows: list[dict[str, str]], split_by_index: dict[int, str]) -> dict:
    fields = ("sha256", "product_id")
    overlap = {}
    for field in fields:
        owners: dict[str, set[str]] = defaultdict(set)
        for index, row in enumerate(rows):
            value = (row.get(field) or "").strip().lower()
            if value:
                owners[value].add(split_by_index[index])
        overlap[field] = sum(len(splits) > 1 for splits in owners.values())
    owners: dict[str, set[str]] = defaultdict(set)
    for index, row in enumerate(rows):
        value = _effective_session(row)
        if value:
            owners[value].add(split_by_index[index])
    overlap["effective_session_id"] = sum(len(splits) > 1 for splits in owners.values())
    return overlap


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def inspect_label_readiness(images_csv: Path, annotations_db: Path) -> dict:
    with images_csv.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    labels_present = sum(
        bool((row.get("appearance_label") or "").strip() or (row.get("golden_difference_label") or "").strip())
        for row in rows
    )
    connection = sqlite3.connect(f"file:{annotations_db}?mode=ro", uri=True)
    try:
        counts = {}
        for table in ("annotations", "independent_reviews", "adjudications", "review_assignments"):
            counts[table] = connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    finally:
        connection.close()
    reasons = []
    if labels_present == 0:
        reasons.append("manifest_has_no_labels")
    if counts["annotations"] == 0:
        reasons.append("annotation_table_empty")
    if counts["independent_reviews"] == 0:
        reasons.append("no_independent_reviews")
    if counts["adjudications"] == 0:
        reasons.append("no_adjudications")
    return {
        "training_ready": not reasons,
        "logical_images": len(rows),
        "manifest_labeled_images": labels_present,
        "review_database_counts": counts,
        "blocking_reasons": reasons,
        "training_started": False,
    }


def prepare_grouped_splits(
    images_csv: Path,
    annotations_db: Path,
    output_dir: Path,
    *,
    ratios: dict[str, float] | None = None,
    seed: int = 20261224,
) -> dict:
    ratios = ratios or DEFAULT_RATIOS
    if set(ratios) != {"train", "validation", "test"}:
        raise DatasetValidationError("ratios must define train, validation and test")
    if any(value <= 0 for value in ratios.values()) or abs(sum(ratios.values()) - 1.0) > 1e-9:
        raise DatasetValidationError("split ratios must be positive and sum to 1")

    with images_csv.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or not {"sha256", "source_relative_path", "product_id", "session_id"}.issubset(reader.fieldnames):
            raise DatasetValidationError("manifest is missing required provenance/grouping columns")
        rows = list(reader)
    if not rows:
        raise DatasetValidationError("manifest contains no image records")
    if any(not (row.get("sha256") or "").strip() for row in rows):
        raise DatasetValidationError("every image record must have a SHA-256")

    groups = _group_rows(rows)
    assignment = _assign_groups(groups, ratios, seed)
    split_by_index = {index: assignment[group_id] for group_id, indexes in groups.items() for index in indexes}
    overlap = _overlap_audit(rows, split_by_index)
    if any(overlap.values()):
        raise DatasetValidationError(f"group leakage detected: {overlap}")

    output_rows = []
    for group_id, indexes in groups.items():
        for index in indexes:
            row = dict(rows[index])
            row["source_split_status"] = row.pop("split", "")
            row["effective_session_id"] = _effective_session(row)
            row["group_id"] = group_id
            row["split"] = assignment[group_id]
            row["split_status"] = "candidate_unlabeled"
            output_rows.append(row)
    output_rows.sort(key=lambda row: (row["split"], row["group_id"], row["source_relative_path"]))
    fieldnames = [name for name in rows[0] if name != "split"] + ["source_split_status", "effective_session_id", "group_id", "split", "split_status"]
    import io
    csv_buffer = io.StringIO(newline="")
    writer = csv.DictWriter(csv_buffer, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(output_rows)

    label_readiness = inspect_label_readiness(images_csv, annotations_db)
    counts = Counter(row["split"] for row in output_rows)
    group_counts = Counter(assignment.values())
    summary = {
        "schema_version": 1,
        "dataset_manifest": str(images_csv),
        "dataset_manifest_sha256": _sha256_file(images_csv),
        "annotation_database": str(annotations_db),
        "seed": seed,
        "requested_ratios": ratios,
        "logical_image_count": len(rows),
        "unique_sha256_count": len({row["sha256"].lower() for row in rows}),
        "group_count": len(groups),
        "largest_group_size": max(map(len, groups.values())),
        "split_image_counts": dict(counts),
        "actual_split_ratios": {name: round(counts[name] / len(rows), 6) for name in ratios},
        "split_group_counts": dict(group_counts),
        "leakage_audit": overlap,
        "label_readiness": label_readiness,
        "split_status": "candidate_only",
        "training_status": "blocked" if not label_readiness["training_ready"] else "eligible_for_training_gate_review",
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_content = csv_buffer.getvalue()
    summary["split_manifest_sha256"] = hashlib.sha256(manifest_content.encode()).hexdigest()
    _atomic_write(output_dir / "split_manifest.csv", manifest_content)
    _atomic_write(output_dir / "split_summary.json", json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return summary
