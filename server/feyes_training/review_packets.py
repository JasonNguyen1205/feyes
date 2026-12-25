"""Export immutable, read-only human-review packets from FEYES assignments."""
from __future__ import annotations
import csv
import json
from collections import defaultdict
from pathlib import Path


class ReviewPacketError(ValueError):
    pass


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def export_review_packets(dataset_root: Path, output_dir: Path) -> dict:
    db_path = dataset_root / "annotations.sqlite3"
    import sqlite3
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        assignments = [dict(row) for row in connection.execute(
            "SELECT sample_id, task, reviewer_id, assignment_status, assigned_at "
            "FROM review_assignments ORDER BY reviewer_id, task, sample_id"
        )]
        images = {row["image_id"]: dict(row) for row in connection.execute(
            "SELECT image_id, source_kind, source_relative_path, product_id, session_id, roi_id, "
            "image_role, sha256, object_path, width, height FROM images"
        )}
    finally:
        connection.close()

    refs_path = dataset_root / "review_protocol" / "difference_reference_candidates.csv"
    refs = {row["sample_id"]: row for row in _read_csv(refs_path)}
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for assignment in assignments:
        sid = assignment["sample_id"]
        if sid not in images:
            raise ReviewPacketError(f"assignment references unknown image: {sid}")
        image = images[sid]
        object_path = dataset_root / image["object_path"]
        if not object_path.is_file():
            raise ReviewPacketError(f"missing image object for {sid}: {object_path}")
        if not image["width"] or not image["height"]:
            raise ReviewPacketError(f"invalid image dimensions for assigned sample: {sid}")
        record = {
            "sample_id": sid,
            "task": assignment["task"],
            "reviewer_id": assignment["reviewer_id"],
            "assignment_status": assignment["assignment_status"],
            "source_kind": image["source_kind"],
            "source_relative_path": image["source_relative_path"],
            "product_id": image["product_id"] or "",
            "session_id": image["session_id"] or "",
            "roi_id": image["roi_id"] or "",
            "image_role": image["image_role"],
            "sha256": image["sha256"],
            "image_width": image["width"],
            "image_height": image["height"],
            "image_file": str(object_path),
            "candidate_reference_id": "",
            "candidate_reference_file": "",
            "reference_mapping_status": "not_applicable",
            "review_label": "",
            "review_notes": "",
        }
        if assignment["task"] == "golden_difference":
            ref = refs.get(sid)
            if not ref:
                raise ReviewPacketError(f"golden-difference sample has no candidate reference record: {sid}")
            candidate_id = ref["candidate_reference_id"]
            if candidate_id not in images:
                raise ReviewPacketError(f"candidate reference image not found: {candidate_id}")
            candidate = images[candidate_id]
            candidate_path = dataset_root / candidate["object_path"]
            if not candidate_path.is_file():
                raise ReviewPacketError(f"candidate reference object missing: {candidate_path}")
            record.update({
                "candidate_reference_id": candidate_id,
                "candidate_reference_file": str(candidate_path),
                "reference_mapping_status": ref["mapping_status"],
            })
        grouped[(assignment["reviewer_id"], assignment["task"])].append(record)

    # Double-annotation integrity: every sample/task must be assigned exactly once to each reviewer.
    coverage: dict[tuple[str, str], set[str]] = defaultdict(set)
    for item in assignments:
        coverage[(item["task"], item["sample_id"])].add(item["reviewer_id"])
    bad_coverage = [(task, sid, sorted(reviewers)) for (task, sid), reviewers in coverage.items()
                    if reviewers != {"Peter", "Alvin"}]
    if bad_coverage:
        raise ReviewPacketError(f"double-review coverage is incomplete: {bad_coverage[:5]}")

    output_dir.mkdir(parents=True, exist_ok=True)
    summary = {"assignment_count": len(assignments), "unique_sample_task_count": len(coverage),
               "reviewers": sorted({a["reviewer_id"] for a in assignments}),
               "tasks": sorted({a["task"] for a in assignments}), "packets": [],
               "labels_written": 0, "source_database_mode": "read_only",
               "candidate_references_are_ground_truth": False}
    for (reviewer, task), records in sorted(grouped.items()):
        path = output_dir / reviewer.lower() / f"{task}.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(records[0]))
            writer.writeheader()
            writer.writerows(records)
        summary["packets"].append({"reviewer": reviewer, "task": task,
                                   "records": len(records), "path": str(path)})
    (output_dir / "packet_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return summary
