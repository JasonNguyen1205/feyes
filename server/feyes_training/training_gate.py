"""Fail-closed gate for supervised training on adjudicated FEYES labels."""
from __future__ import annotations
import csv
import sqlite3
from pathlib import Path

# Canonical task identifiers match the reviewed assignment database.
TASK_LABEL_FIELDS = {
    "appearance": "appearance_label",
    "golden_difference": "golden_difference_label",
}


class TrainingBlocked(RuntimeError):
    pass


def validate_training_gate(manifest_csv: Path, annotations_db: Path, task: str) -> dict:
    if task not in TASK_LABEL_FIELDS:
        raise ValueError(f"unsupported task: {task}")
    label_field = TASK_LABEL_FIELDS[task]
    with manifest_csv.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    selected = [row for row in rows if (row.get("split") or "") == "train"]
    labeled = [
        row for row in selected
        if (row.get("label_status") or "").strip().lower() == "adjudicated"
        and (row.get(label_field) or "").strip()
    ]
    connection = sqlite3.connect(f"file:{annotations_db}?mode=ro", uri=True)
    try:
        adjudications = connection.execute(
            "SELECT COUNT(*) FROM adjudications WHERE task = ?", (task,)
        ).fetchone()[0]
    finally:
        connection.close()
    reasons = []
    if not selected:
        reasons.append("no_train_split_records")
    if not labeled:
        reasons.append("no_adjudicated_task_labels_in_train_split")
    if adjudications == 0:
        reasons.append("no_task_adjudications")
    result = {
        "task": task,
        "train_records": len(selected),
        "adjudicated_labeled_train_records": len(labeled),
        "task_adjudications": adjudications,
        "training_allowed": not reasons,
        "blocking_reasons": reasons,
    }
    if reasons:
        raise TrainingBlocked(str(result))
    return result
