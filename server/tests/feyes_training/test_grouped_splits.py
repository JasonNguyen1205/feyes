from __future__ import annotations
import csv
import sqlite3
from pathlib import Path
import pytest
from feyes_training.grouped_splits import (
    DatasetValidationError,
    _effective_session,
    prepare_grouped_splits,
)


def _fixtures(tmp_path: Path):
    manifest = tmp_path / 'images.csv'
    fields = ['source_kind','source_relative_path','product_id','session_id','sha256','appearance_label','golden_difference_label','split']
    records = [
        {'source_kind':'product','source_relative_path':'p1/a.jpg','product_id':'P1','session_id':'','sha256':'a'*64,'appearance_label':'','golden_difference_label':'','split':'pending_grouped_split'},
        {'source_kind':'product','source_relative_path':'p1/b.jpg','product_id':'P1','session_id':'','sha256':'b'*64,'appearance_label':'','golden_difference_label':'','split':'pending_grouped_split'},
        {'source_kind':'session','source_relative_path':'_client_writable/S1/captures/a.jpg','product_id':'','session_id':'_client_writable','sha256':'c'*64,'appearance_label':'','golden_difference_label':'','split':'pending_grouped_split'},
        {'source_kind':'session','source_relative_path':'_client_writable/S1/captures/b.jpg','product_id':'','session_id':'_client_writable','sha256':'d'*64,'appearance_label':'','golden_difference_label':'','split':'pending_grouped_split'},
        {'source_kind':'session','source_relative_path':'S2/output/a.jpg','product_id':'','session_id':'S2','sha256':'a'*64,'appearance_label':'','golden_difference_label':'','split':'pending_grouped_split'},
        {'source_kind':'product','source_relative_path':'p3/a.jpg','product_id':'P3','session_id':'','sha256':'e'*64,'appearance_label':'','golden_difference_label':'','split':'pending_grouped_split'},
    ]
    with manifest.open('w', newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields); writer.writeheader(); writer.writerows(records)
    db=tmp_path/'annotations.sqlite3'
    con=sqlite3.connect(db)
    con.executescript('''CREATE TABLE annotations(image_id TEXT); CREATE TABLE independent_reviews(review_id INTEGER); CREATE TABLE adjudications(adjudication_id INTEGER); CREATE TABLE review_assignments(sample_id TEXT);''')
    con.close()
    return manifest, db


def test_placeholder_session_resolves_uuid():
    assert _effective_session({'session_id':'_client_writable','source_relative_path':'_client_writable/abc-123/captures/a.jpg'}) == 'abc-123'


def test_grouped_splits_are_deterministic_and_leakage_safe(tmp_path):
    manifest, db = _fixtures(tmp_path)
    a=prepare_grouped_splits(manifest,db,tmp_path/'out-a',seed=17)
    b=prepare_grouped_splits(manifest,db,tmp_path/'out-b',seed=17)
    assert a == b
    assert a['leakage_audit'] == {'sha256':0,'product_id':0,'effective_session_id':0}
    rows=list(csv.DictReader((tmp_path/'out-a/split_manifest.csv').open()))
    p1={r['split'] for r in rows if r['product_id']=='P1'}
    s1={r['split'] for r in rows if r['effective_session_id']=='S1'}
    assert len(p1)==1 and len(s1)==1
    assert 'source_split_status' in rows[0]
    assert a['training_status']=='blocked'


def test_shared_hash_joins_product_and_session_group(tmp_path):
    manifest, db = _fixtures(tmp_path)
    prepare_grouped_splits(manifest,db,tmp_path/'out')
    rows=list(csv.DictReader((tmp_path/'out/split_manifest.csv').open()))
    shared=[r for r in rows if r['sha256']=='a'*64]
    assert len({r['group_id'] for r in shared})==1
    assert len({r['split'] for r in shared})==1


def test_missing_grouping_keys_fail_closed(tmp_path):
    manifest, db = _fixtures(tmp_path)
    rows=list(csv.DictReader(manifest.open()))
    rows[0].update(product_id='',session_id='',sha256='')
    with manifest.open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=rows[0].keys());writer.writeheader();writer.writerows(rows)
    with pytest.raises(DatasetValidationError):
        prepare_grouped_splits(manifest,db,tmp_path/'out')


def test_invalid_ratios_fail_closed(tmp_path):
    manifest, db = _fixtures(tmp_path)
    with pytest.raises(DatasetValidationError):
        prepare_grouped_splits(manifest,db,tmp_path/'out',ratios={'train':.8,'validation':.1,'test':.2})


def test_split_assignment_is_independent_of_manifest_row_order(tmp_path):
    manifest, db = _fixtures(tmp_path)
    first=tmp_path/'first'; second=tmp_path/'second'
    prepare_grouped_splits(manifest,db,first,seed=99)
    rows=list(csv.DictReader(manifest.open()))
    with manifest.open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=rows[0].keys());writer.writeheader();writer.writerows(reversed(rows))
    prepare_grouped_splits(manifest,db,second,seed=99)
    def mapping(path):
        return {r['source_relative_path']: (r['group_id'],r['split']) for r in csv.DictReader((path/'split_manifest.csv').open())}
    assert mapping(first)==mapping(second)
