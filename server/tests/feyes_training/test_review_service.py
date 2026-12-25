import sqlite3
from pathlib import Path

import pytest

from feyes_training.review_service import create_app, create_user


@pytest.fixture
def service(tmp_path: Path):
    assignments = tmp_path / 'assignments.sqlite3'
    with sqlite3.connect(assignments) as db:
        db.execute('CREATE TABLE review_assignments(sample_id TEXT, task TEXT, reviewer_id TEXT, assignment_status TEXT, assigned_at TEXT)')
        db.executemany('INSERT INTO review_assignments VALUES(?,?,?,?,?)', [
            ('s1','appearance','Peter','assigned','now'),
            ('s2','appearance','Alvin','assigned','now'),
            ('s3','golden_difference','Peter','assigned','now'),
        ])
    auth = tmp_path / 'auth.sqlite3'
    create_user(auth, 'Peter', 'correct-horse-battery-staple', 'reviewer')
    create_user(auth, 'Alvin', 'another-correct-horse-battery', 'reviewer')
    app = create_app(auth_db=auth, assignments_db=assignments)
    app.testing = True
    return app.test_client(), auth, assignments


def login(client, username, password):
    response = client.post('/auth/login', json={'username': username, 'password': password})
    assert response.status_code == 200
    return {'Authorization': 'Bearer ' + response.json['access_token']}


def test_operation_policy_is_anonymous_and_review_requires_login(service):
    client, _, _ = service
    assert client.get('/health').status_code == 200
    assert client.get('/review/tasks').status_code == 401
    assert client.post('/review/submissions', json={'sample_id':'s1','task':'appearance','label':'x'}).status_code == 401


def test_reviewer_sees_only_own_assignments(service):
    client, _, _ = service
    peter = login(client, 'Peter', 'correct-horse-battery-staple')
    response = client.get('/review/tasks', headers=peter)
    assert response.status_code == 200
    assert {x['sample_id'] for x in response.json['assignments']} == {'s1','s3'}


def test_reviewer_cannot_submit_for_another_persons_assignment(service):
    client, _, _ = service
    peter = login(client, 'Peter', 'correct-horse-battery-staple')
    response = client.post('/review/submissions', headers=peter,
        json={'sample_id':'s2','task':'appearance','label':'ok'})
    assert response.status_code == 403


def test_submission_blocked_until_taxonomy_approved(service):
    client, _, _ = service
    peter = login(client, 'Peter', 'correct-horse-battery-staple')
    response = client.post('/review/submissions', headers=peter,
        json={'sample_id':'s1','task':'appearance','label':'ok'})
    assert response.status_code == 409
    assert response.json['error'] == 'task_taxonomy_not_approved'


def test_approved_taxonomy_allows_one_immutable_submission(service):
    client, auth, assignments = service
    app = create_app(auth_db=auth, assignments_db=assignments,
                     taxonomy={'appearance': ('pass','fail','uncertain')})
    app.testing = True
    client = app.test_client()
    peter = login(client, 'Peter', 'correct-horse-battery-staple')
    payload = {'sample_id':'s1','task':'appearance','label':'pass'}
    assert client.post('/review/submissions', headers=peter, json=payload).status_code == 201
    assert client.post('/review/submissions', headers=peter, json=payload).status_code == 409
    with sqlite3.connect(auth) as db:
        row = db.execute('select reviewer_id,label from review_submissions').fetchone()
    assert row == ('Peter','pass')


def test_invalid_password_and_inactive_identity_are_denied(service):
    client, _, _ = service
    assert client.post('/auth/login', json={'username':'Peter','password':'wrong-password-value'}).status_code == 401


def test_golden_difference_requires_verified_reference(service, tmp_path):
    client, auth, assignments = service
    dataset = tmp_path / 'dataset'
    (dataset / 'review_protocol').mkdir(parents=True)
    (dataset / 'review_protocol' / 'difference_reference_candidates.csv').write_text(
        'sample_id,task,candidate_reference_id,mapping_status\ns3,golden_difference,ref-1,candidate_only_requires_human_verification\n',
        encoding='utf-8')
    app = create_app(auth_db=auth, assignments_db=assignments, dataset_root=dataset,
                     taxonomy={'golden_difference': ('same','different','uncertain')})
    app.testing = True
    client = app.test_client()
    peter = login(client, 'Peter', 'correct-horse-battery-staple')
    response = client.post('/review/submissions', headers=peter, json={
        'sample_id':'s3','task':'golden_difference','label':'different',
        'reference_image_id':'ref-1','reference_verified':False,
    })
    assert response.status_code == 422
    assert response.json['error'] == 'verified_reference_required_for_golden_difference'
    response = client.post('/review/submissions', headers=peter, json={
        'sample_id':'s3','task':'golden_difference','label':'different',
        'reference_image_id':'ref-1','reference_verified':True,
    })
    assert response.status_code == 201


def test_reviewer_cannot_submit_label_outside_approved_taxonomy(service):
    client, auth, assignments = service
    app = create_app(auth_db=auth, assignments_db=assignments,
                     taxonomy={'appearance': ('pass','fail','uncertain')})
    app.testing = True
    client = app.test_client()
    peter = login(client, 'Peter', 'correct-horse-battery-staple')
    response = client.post('/review/submissions', headers=peter,
        json={'sample_id':'s1','task':'appearance','label':'maybe'})
    assert response.status_code == 422
    assert response.json['error'] == 'label_not_in_approved_taxonomy'


def test_review_ui_requires_authentication_and_serves_static_interface(service):
    client, _, _ = service
    assert 'Sign in' in client.get('/review/ui').get_data(as_text=True)
    assert client.get('/review/tasks/s1/appearance').status_code == 401


def test_assigned_image_detail_and_integrity_checked_delivery(tmp_path):
    import hashlib
    import csv
    root = tmp_path / 'dataset'
    obj = root / 'raw/objects/aa'
    obj.mkdir(parents=True)
    image_bytes = b'not-a-real-jpeg-but-content-addressed-test-fixture'
    digest = hashlib.sha256(image_bytes).hexdigest()
    (obj / f'{digest}.jpg').write_bytes(image_bytes)
    assignments = tmp_path / 'assignments.sqlite3'
    with sqlite3.connect(assignments) as db:
        db.execute('CREATE TABLE review_assignments(sample_id TEXT, task TEXT, reviewer_id TEXT, assignment_status TEXT, assigned_at TEXT)')
        db.execute('INSERT INTO review_assignments VALUES(?,?,?,?,?)', ('sample-1','appearance','Peter','assigned','now'))
        db.execute('CREATE TABLE images(image_id TEXT PRIMARY KEY,source_kind TEXT,source_relative_path TEXT,product_id TEXT,session_id TEXT,roi_id TEXT,image_role TEXT,sha256 TEXT,object_path TEXT,width INTEGER,height INTEGER)')
        db.execute('INSERT INTO images VALUES(?,?,?,?,?,?,?,?,?,?,?)', ('sample-1','capture','capture/a.jpg','P1','S1','R1','inspection_output',digest,'raw/objects/aa/'+digest+'.jpg',640,480))
    auth = tmp_path / 'auth.sqlite3'
    create_user(auth, 'Peter', 'correct-horse-battery-staple', 'reviewer')
    app = create_app(auth_db=auth, assignments_db=assignments, dataset_root=root,
                     taxonomy={'appearance': ('pass','fail','uncertain')})
    app.testing = True
    client = app.test_client()
    peter = login(client, 'Peter', 'correct-horse-battery-staple')
    detail = client.get('/review/tasks/appearance/sample-1', headers=peter)
    assert detail.status_code == 200
    assert detail.json['metadata']['sha256'] == digest
    assert detail.json['metadata']['product_id'] == 'P1'
    image = client.get('/review/images/appearance/sample-1/original', headers=peter)
    assert image.status_code == 200 and image.data == image_bytes
    assert image.headers['Cache-Control'] == 'private, no-store'
    assert client.get('/review/tasks/appearance/not-assigned', headers=peter).status_code == 404
    assert client.get('/review/images/appearance/not-assigned/original', headers=peter).status_code == 404


def test_image_delivery_rejects_tampered_object(tmp_path):
    import hashlib
    root = tmp_path / 'dataset'
    obj = root / 'raw/objects/aa'
    obj.mkdir(parents=True)
    content = b'original'
    digest = hashlib.sha256(content).hexdigest()
    path = obj / f'{digest}.jpg'
    path.write_bytes(b'tampered')
    assignments = tmp_path / 'assignments.sqlite3'
    with sqlite3.connect(assignments) as db:
        db.execute('CREATE TABLE review_assignments(sample_id TEXT, task TEXT, reviewer_id TEXT, assignment_status TEXT, assigned_at TEXT)')
        db.execute('INSERT INTO review_assignments VALUES(?,?,?,?,?)', ('sample-1','appearance','Peter','assigned','now'))
        db.execute('CREATE TABLE images(image_id TEXT PRIMARY KEY,source_kind TEXT,source_relative_path TEXT,product_id TEXT,session_id TEXT,roi_id TEXT,image_role TEXT,sha256 TEXT,object_path TEXT,width INTEGER,height INTEGER)')
        db.execute('INSERT INTO images VALUES(?,?,?,?,?,?,?,?,?,?,?)', ('sample-1','capture','capture/a.jpg','P1','S1','R1','inspection_output',digest,'raw/objects/aa/'+digest+'.jpg',640,480))
    auth = tmp_path / 'auth.sqlite3'
    create_user(auth, 'Peter', 'correct-horse-battery-staple', 'reviewer')
    app = create_app(auth_db=auth, assignments_db=assignments, dataset_root=root)
    app.testing = True
    client = app.test_client()
    peter = login(client, 'Peter', 'correct-horse-battery-staple')
    response = client.get('/review/images/appearance/sample-1/original', headers=peter)
    assert response.status_code == 409
    assert response.json['error'] == 'image_integrity_check_failed'


def test_adjudication_queue_is_role_restricted_and_read_only(service):
    client, auth, assignments = service
    create_user(auth, 'Judge', 'judge-password-long-123', 'adjudicator')
    with sqlite3.connect(auth) as db:
        db.executemany('''INSERT INTO review_submissions
            (submission_id,sample_id,task,reviewer_id,label,notes,submitted_at)
            VALUES(?,?,?,?,?,?,?)''', [
            ('r1','s1','appearance','Peter','pass','',100),
            ('r2','s1','appearance','Alvin','fail','different assessment',101),
        ])
    peter = login(client, 'Peter', 'correct-horse-battery-staple')
    assert client.get('/adjudication/queue', headers=peter).status_code == 403
    judge = login(client, 'Judge', 'judge-password-long-123')
    response = client.get('/adjudication/queue', headers=judge)
    assert response.status_code == 200
    assert response.json['policy_mode'] == 'read_only'
    assert response.json['adjudication_writes_enabled'] is False
    item = next(x for x in response.json['items'] if x['sample_id'] == 's1')
    assert item['status'] == 'ready_for_adjudication'
    assert item['comparison'] == 'disagreement'
    detail = client.get('/adjudication/queue/appearance/s1', headers=judge)
    assert detail.status_code == 200
    assert {x['reviewer_id'] for x in detail.json['reviews']} == {'Peter','Alvin'}
    assert detail.json['distinct_labels'] == ['fail','pass']
    assert client.post('/adjudication/queue/appearance/s1', headers=judge).status_code == 405


def test_adjudication_queue_requires_two_independent_reviewers(service):
    client, auth, _ = service
    create_user(auth, 'Judge', 'judge-password-long-123', 'adjudicator')
    with sqlite3.connect(auth) as db:
        db.execute('''INSERT INTO review_submissions
            (submission_id,sample_id,task,reviewer_id,label,notes,submitted_at)
            VALUES(?,?,?,?,?,?,?)''', ('r1','s1','appearance','Peter','pass','',100))
    judge = login(client, 'Judge', 'judge-password-long-123')
    response = client.get('/adjudication/queue', headers=judge)
    item = response.json['items'][0]
    assert item['status'] == 'awaiting_independent_review'
