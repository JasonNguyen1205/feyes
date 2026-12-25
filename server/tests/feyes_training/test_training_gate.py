import csv
import sqlite3
from pathlib import Path
import pytest
from feyes_training.training_gate import TrainingBlocked, validate_training_gate


def test_training_gate_blocks_unlabeled_data(tmp_path: Path):
    manifest=tmp_path/'split.csv'
    fields=['split','label_status','appearance_label','golden_difference_label']
    with manifest.open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerow({'split':'train','label_status':'unlabeled'})
    db=tmp_path/'annotations.sqlite3'; con=sqlite3.connect(db)
    con.execute('CREATE TABLE adjudications(sample_id TEXT, task TEXT, final_label TEXT)');con.commit();con.close()
    with pytest.raises(TrainingBlocked, match='no_adjudicated_task_labels_in_train_split'):
        validate_training_gate(manifest,db,'appearance')


def test_training_gate_rejects_unknown_task(tmp_path: Path):
    with pytest.raises(ValueError,match='unsupported task'):
        validate_training_gate(tmp_path/'missing.csv',tmp_path/'missing.db','unknown')
