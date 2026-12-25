import csv
import sqlite3
from pathlib import Path
import pytest
from feyes_training.review_packets import export_review_packets, ReviewPacketError


def test_review_packet_export_is_double_blind_and_keeps_reference_candidate(tmp_path: Path):
    root=tmp_path/'dataset'; (root/'review_protocol').mkdir(parents=True)
    (root/'raw/objects').mkdir(parents=True)
    image=b'not-a-real-image-but-test-object'
    import hashlib
    sha=hashlib.sha256(image).hexdigest(); object_path=f'raw/objects/{sha[:2]}/{sha}.jpg'
    p=root/object_path;p.parent.mkdir(parents=True);p.write_bytes(image)
    sid=f'{sha}:sample'; rid=f'{sha}:reference'
    db=sqlite3.connect(root/'annotations.sqlite3')
    db.executescript('''CREATE TABLE review_assignments(sample_id TEXT,task TEXT,reviewer_id TEXT,assignment_status TEXT,assigned_at TEXT); CREATE TABLE images(image_id TEXT,source_kind TEXT,source_relative_path TEXT,product_id TEXT,session_id TEXT,roi_id TEXT,image_role TEXT,sha256 TEXT,object_path TEXT,width INTEGER,height INTEGER);''')
    for iid,role in [(sid,'previous_reference_candidate'),(rid,'golden_reference_candidate')]:
        db.execute('INSERT INTO images VALUES(?,?,?,?,?,?,?,?,?,?,?)',(iid,'product','p/roi/a.jpg','P1','','roi_1',role,sha,object_path,10,10))
    for reviewer in ['Peter','Alvin']:
        db.execute('INSERT INTO review_assignments VALUES(?,?,?,?,?)',(sid,'golden_difference',reviewer,'assigned','now'))
    db.commit();db.close()
    (root/'review_protocol/difference_reference_candidates.csv').write_text('sample_id,task,candidate_reference_id,mapping_status\n'+f'{sid},golden_difference,{rid},candidate_only_requires_human_verification\n')
    summary=export_review_packets(root,tmp_path/'out')
    assert summary['assignment_count']==2 and summary['labels_written']==0
    packet=tmp_path/'out/peter/golden_difference.csv'
    row=next(csv.DictReader(packet.open()))
    assert row['review_label']=='' and row['candidate_reference_file']==str(p)
    assert row['reference_mapping_status']=='candidate_only_requires_human_verification'


def test_review_packet_fails_incomplete_double_review(tmp_path: Path):
    root=tmp_path/'dataset';(root/'review_protocol').mkdir(parents=True);(root/'raw/objects').mkdir(parents=True)
    image=b'x';import hashlib
    sha=hashlib.sha256(image).hexdigest();op=f'raw/objects/{sha[:2]}/{sha}.jpg';p=root/op;p.parent.mkdir(parents=True);p.write_bytes(image)
    db=sqlite3.connect(root/'annotations.sqlite3')
    db.executescript('CREATE TABLE review_assignments(sample_id TEXT,task TEXT,reviewer_id TEXT,assignment_status TEXT,assigned_at TEXT); CREATE TABLE images(image_id TEXT,source_kind TEXT,source_relative_path TEXT,product_id TEXT,session_id TEXT,roi_id TEXT,image_role TEXT,sha256 TEXT,object_path TEXT,width INTEGER,height INTEGER);')
    sid=f'{sha}:x';db.execute('INSERT INTO images VALUES(?,?,?,?,?,?,?,?,?,?,?)',(sid,'product','p/a','P','','r','capture',sha,op,1,1));db.execute('INSERT INTO review_assignments VALUES(?,?,?,?,?)',(sid,'appearance','Peter','assigned','now'));db.commit();db.close()
    (root/'review_protocol/difference_reference_candidates.csv').write_text('sample_id,task,candidate_reference_id,mapping_status\n')
    with pytest.raises(ReviewPacketError,match='double-review coverage'):
        export_review_packets(root,tmp_path/'out')
