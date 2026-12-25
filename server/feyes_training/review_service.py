"""Isolated DEV-only authenticated review API; never imported by Production API."""
from __future__ import annotations

import hashlib
import csv
import hmac
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Mapping

from flask import Flask, g, jsonify, request, send_file, Response

from .permissions import Capability, Principal, Role, authorize


class ReviewServiceError(RuntimeError):
    pass


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def initialize_auth_store(path: Path) -> None:
    with _connect(path) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY COLLATE NOCASE,
            password_salt BLOB NOT NULL,
            password_hash BLOB NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('reviewer','adjudicator','admin')),
            active INTEGER NOT NULL DEFAULT 1,
            created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            username TEXT NOT NULL REFERENCES users(username),
            expires_at INTEGER NOT NULL,
            created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS review_submissions (
            submission_id TEXT PRIMARY KEY,
            sample_id TEXT NOT NULL,
            task TEXT NOT NULL,
            reviewer_id TEXT NOT NULL,
            label TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            reference_image_id TEXT,
            reference_verified INTEGER NOT NULL DEFAULT 0,
            submitted_at INTEGER NOT NULL,
            UNIQUE(sample_id, task, reviewer_id)
        );
        CREATE INDEX IF NOT EXISTS idx_review_submissions_task
          ON review_submissions(task, submitted_at);
        """)


def _password_material(password: str, salt: bytes) -> bytes:
    if len(password) < 12:
        raise ValueError("password_must_be_at_least_12_characters")
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)


def create_user(path: Path, username: str, password: str, role: str = "reviewer") -> None:
    username = username.strip()
    if not username or len(username) > 80:
        raise ValueError("invalid_username")
    if role not in {"reviewer", "adjudicator", "admin"}:
        raise ValueError("invalid_role")
    initialize_auth_store(path)
    salt = secrets.token_bytes(16)
    digest = _password_material(password, salt)
    with _connect(path) as db:
        db.execute(
            "INSERT INTO users(username,password_salt,password_hash,role,active,created_at) VALUES(?,?,?,?,1,?)",
            (username, salt, digest, role, int(time.time())),
        )


def _issue_session(path: Path, username: str, password: str, ttl_seconds: int) -> str | None:
    with _connect(path) as db:
        user = db.execute(
            "SELECT username,password_salt,password_hash,role,active FROM users WHERE username=? COLLATE NOCASE",
            (username.strip(),),
        ).fetchone()
        if not user or not user["active"]:
            return None
        try:
            candidate = _password_material(password, user["password_salt"])
        except ValueError:
            return None
        if not hmac.compare_digest(candidate, user["password_hash"]):
            return None
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute("INSERT INTO sessions(token_hash,username,expires_at,created_at) VALUES(?,?,?,?)",
                   (hashlib.sha256(token.encode()).hexdigest(), user["username"], now + ttl_seconds, now))
        return token


def _principal(path: Path, token: str | None) -> Principal:
    if not token:
        return Principal()
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with _connect(path) as db:
        row = db.execute("""SELECT u.username,u.role FROM sessions s JOIN users u
            ON u.username=s.username WHERE s.token_hash=? AND s.expires_at>? AND u.active=1""",
            (token_hash, int(time.time()))).fetchone()
    if not row:
        return Principal()
    return Principal(subject=row["username"], role=Role(row["role"]))


def create_app(*, auth_db: Path, assignments_db: Path, dataset_root: Path | None = None,
               taxonomy: Mapping[str, tuple[str, ...]] | None = None,
               session_ttl_seconds: int = 8 * 60 * 60) -> Flask:
    """Create a standalone DEV review API using separate writable auth/review storage.

    `assignments_db` is always opened read-only. Taxonomies are explicit inputs;
    review submission is disabled for any task without an approved vocabulary.
    """
    auth_db = Path(auth_db).resolve()
    assignments_db = Path(assignments_db).resolve()
    if not assignments_db.is_file():
        raise FileNotFoundError(assignments_db)
    initialize_auth_store(auth_db)
    dataset_root = Path(dataset_root).resolve() if dataset_root else None
    approved_taxonomy = {k: tuple(v) for k, v in (taxonomy or {}).items()}
    app = Flask("feyes_dev_review")
    app.config.update(AUTH_DB=auth_db, ASSIGNMENTS_DB=assignments_db,
                      DATASET_ROOT=dataset_root, TAXONOMY=approved_taxonomy,
                      SESSION_TTL=session_ttl_seconds)

    def assigned_image_record(sample_id: str, task: str, principal: Principal):
        if not principal.authenticated or principal.role not in {Role.REVIEWER, Role.ADJUDICATOR, Role.ADMIN}:
            return None, (jsonify(error="authentication_required"), 401)
        db_uri = f"file:{assignments_db.as_posix()}?mode=ro"
        with sqlite3.connect(db_uri, uri=True) as db:
            ok = db.execute("SELECT 1 FROM review_assignments WHERE sample_id=? AND task=? AND reviewer_id=? COLLATE NOCASE",
                            (sample_id, task, principal.subject)).fetchone()
        if not ok:
            return None, (jsonify(error="assignment_not_found"), 404)
        if dataset_root is None:
            return None, (jsonify(error="dataset_root_not_configured"), 503)
        with sqlite3.connect(db_uri, uri=True) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM images WHERE image_id=?", (sample_id,)).fetchone()
        if row is None:
            return None, (jsonify(error="sample_image_not_found"), 404)
        return dict(row), None

    def safe_object_path(record):
        candidate = (dataset_root / record["object_path"]).resolve()
        if not candidate.is_relative_to(dataset_root) or not candidate.is_file():
            raise FileNotFoundError("image_object_unavailable")
        digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
        if not hmac.compare_digest(digest, str(record["sha256"])):
            raise ValueError("image_sha256_mismatch")
        return candidate


    @app.before_request
    def load_principal():
        header = request.headers.get("Authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else None
        g.principal = _principal(auth_db, token)

    @app.post("/auth/login")
    def login():
        body = request.get_json(silent=True) or {}
        token = _issue_session(auth_db, str(body.get("username", "")),
                               str(body.get("password", "")), app.config["SESSION_TTL"])
        if token is None:
            return jsonify(error="invalid_credentials"), 401
        return jsonify(access_token=token, token_type="Bearer", expires_in=app.config["SESSION_TTL"])

    @app.post("/auth/logout")
    def logout():
        header = request.headers.get("Authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else None
        if token:
            with _connect(auth_db) as db:
                db.execute("DELETE FROM sessions WHERE token_hash=?",
                           (hashlib.sha256(token.encode()).hexdigest(),))
        return jsonify(status="logged_out")

    @app.get("/auth/me")
    def me():
        p = g.principal
        if not p.authenticated:
            return jsonify(authenticated=False, role="anonymous"), 401
        return jsonify(authenticated=True, subject=p.subject, role=p.role.value)

    @app.get("/review/tasks")
    def assigned_tasks():
        p = g.principal
        if not p.authenticated:
            return jsonify(error="authentication_required"), 401
        if p.role not in {Role.REVIEWER, Role.ADJUDICATOR, Role.ADMIN}:
            return jsonify(error="insufficient_role"), 403
        db_uri = f"file:{assignments_db.as_posix()}?mode=ro"
        with sqlite3.connect(db_uri, uri=True) as db:
            rows = db.execute("""SELECT sample_id,task,assignment_status,assigned_at
                FROM review_assignments WHERE reviewer_id=? COLLATE NOCASE
                ORDER BY task,sample_id""", (p.subject,)).fetchall()
        return jsonify(assignments=[dict(sample_id=r[0], task=r[1],
            assignment_status=r[2], assigned_at=r[3],
            taxonomy_configured=bool(app.config["TAXONOMY"].get(r[1]))) for r in rows])

    @app.get("/review/ui")
    def review_ui():
        html = r"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>FEYES DEV Review</title>
<style>body{font:15px system-ui;margin:24px auto;padding:0 16px;max-width:1200px;color:#20242a}input,button,select,textarea{font:inherit;padding:8px;margin:4px}button{cursor:pointer}.hidden{display:none}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:18px}.panel{border:1px solid #bbb;border-radius:8px;padding:14px;margin:12px 0}img{max-width:100%;max-height:620px;object-fit:contain;background:#eee}.meta{font:12px ui-monospace,monospace;overflow-wrap:anywhere}.warn{color:#8a4b00}</style>
<h1>FEYES — DEV Human Review</h1><p class="warn">DEV review only. Candidate reference images are not ground truth.</p>
<section id="login" class="panel"><h2>Sign in</h2><input id="username" autocomplete="username" placeholder="Username"><input id="password" type="password" autocomplete="current-password" placeholder="Password"><button id="loginBtn">Sign in</button><span id="loginMsg"></span></section>
<section id="workspace" class="hidden"><button id="logoutBtn">Sign out</button><h2>My assignments</h2><select id="taskFilter"><option value="">All tasks</option><option>appearance</option><option>golden_difference</option></select><div id="tasks"></div><section id="detail" class="hidden panel"></section></section>
<script>
let token=null, assignments=[]; const $=id=>document.getElementById(id);
async function api(url,opts={}){opts.headers={...(opts.headers||{}),...(token?{Authorization:'Bearer '+token}:{})};let r=await fetch(url,opts);let d=await r.json().catch(()=>({}));if(!r.ok)throw Error(d.error||('HTTP '+r.status));return d}
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
async function load(){let d=await api('/review/tasks');assignments=d.assignments;$('login').classList.add('hidden');$('workspace').classList.remove('hidden');renderTasks()}
function renderTasks(){let f=$('taskFilter').value;let rows=assignments.filter(a=>!f||a.task===f);$('tasks').innerHTML=rows.map(a=>`<button data-s="${esc(a.sample_id)}" data-t="${esc(a.task)}">${esc(a.task)} · ${esc(a.sample_id.slice(0,24))}… · ${esc(a.assignment_status)}</button>`).join(' ')||'<p>No assignments.</p>';document.querySelectorAll('#tasks button').forEach(b=>b.onclick=()=>showTask(b.dataset.s,b.dataset.t))}
async function showTask(sample,task){let d=await api(`/review/tasks/${encodeURIComponent(task)}/${encodeURIComponent(sample)}`);let ref=d.reference;$('detail').classList.remove('hidden');$('detail').innerHTML=`<h2>${esc(task)}</h2><p>${esc(d.metadata.product_id)} · session ${esc(d.metadata.session_id)} · ROI ${esc(d.metadata.roi_id)} · role ${esc(d.metadata.image_role)}</p><div class="grid"><div><h3>Original assigned image</h3><img src="${d.image_url}" alt="Original sample"><div class="meta">${esc(d.metadata.image_id)}<br>SHA-256: ${esc(d.metadata.sha256)}<br>${esc(d.metadata.width)} × ${esc(d.metadata.height)}</div></div>${ref?`<div><h3>Candidate reference — verify visually</h3><img src="${ref.image_url}" alt="Candidate reference"><div class="meta">${esc(ref.image_id)}<br>SHA-256: ${esc(ref.sha256)}<br>Status: ${esc(ref.mapping_status)}</div></div>`:'<div><p>No candidate reference mapped.</p></div>'}</div><form id="reviewForm"><h3>Review decision</h3><div id="labels"></div>${task==='golden_difference'?'<label><input type="checkbox" id="refVerified"> I visually verified that the displayed candidate is the intended reference</label>':''}<p><textarea id="notes" rows="3" maxlength="4000" placeholder="Review notes (optional)"></textarea></p><button type="submit">Submit immutable review</button><span id="submitMsg"></span></form>`;
let labels=task==='appearance'?['pass','fail','uncertain']:['same','different','uncertain'];$('labels').innerHTML=labels.map((v,i)=>`<label><input type="radio" name="label" value="${v}" ${i===0?'checked':''}> ${v}</label>`).join(' ');
$('reviewForm').onsubmit=async e=>{e.preventDefault();let label=document.querySelector('input[name=label]:checked')?.value;let body={sample_id:sample,task,label,notes:$('notes').value};if(task==='golden_difference'){body.reference_image_id=ref?.image_id;body.reference_verified=$('refVerified').checked}try{await api('/review/submissions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});$('submitMsg').textContent='Submitted. This assignment is now immutable.'}catch(err){$('submitMsg').textContent=err.message}}}
$('loginBtn').onclick=async()=>{try{let d=await api('/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:$('username').value,password:$('password').value})});token=d.access_token;$('password').value='';await load()}catch(e){$('loginMsg').textContent=e.message}};
$('logoutBtn').onclick=async()=>{try{await api('/auth/logout',{method:'POST'})}finally{token=null;assignments=[];$('workspace').classList.add('hidden');$('login').classList.remove('hidden');$('detail').classList.add('hidden')}};$('taskFilter').onchange=renderTasks;
</script></html>"""
        return Response(html, mimetype="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/review/tasks/<task>/<sample_id>")
    def task_detail(task, sample_id):
        record, error = assigned_image_record(sample_id, task, g.principal)
        if error: return error
        result = {k: record.get(k) for k in ("image_id", "source_kind", "source_relative_path", "product_id", "session_id", "roi_id", "image_role", "sha256", "width", "height")}
        result["image_url"] = f"/review/images/{task}/{sample_id}/original"
        reference = None
        if task == "golden_difference":
            candidates = dataset_root / "review_protocol" / "difference_reference_candidates.csv"
            if candidates.is_file():
                with candidates.open(newline="", encoding="utf-8") as stream:
                    for item in csv.DictReader(stream):
                        if item.get("sample_id") == sample_id and item.get("task") == task:
                            ref_id = item.get("candidate_reference_id", "")
                            db_uri = f"file:{assignments_db.as_posix()}?mode=ro"
                            with sqlite3.connect(db_uri, uri=True) as db:
                                db.row_factory = sqlite3.Row
                                ref_row = db.execute("SELECT * FROM images WHERE image_id=?", (ref_id,)).fetchone()
                            if ref_row:
                                rr = dict(ref_row)
                                reference = {"image_id": ref_id, "sha256": rr["sha256"], "mapping_status": item.get("mapping_status"),
                                             "image_url": f"/review/images/{task}/{sample_id}/reference"}
                            break
        return jsonify(metadata=result, image_url=result["image_url"], reference=reference)

    @app.get("/review/images/<task>/<sample_id>/<role>")
    def review_image(task, sample_id, role):
        record, error = assigned_image_record(sample_id, task, g.principal)
        if error: return error
        if role == "original":
            selected = record
        elif role == "reference" and task == "golden_difference":
            candidates = dataset_root / "review_protocol" / "difference_reference_candidates.csv"
            selected = None
            if candidates.is_file():
                with candidates.open(newline="", encoding="utf-8") as stream:
                    for item in csv.DictReader(stream):
                        if item.get("sample_id") == sample_id and item.get("task") == task:
                            with sqlite3.connect(f"file:{assignments_db.as_posix()}?mode=ro", uri=True) as db:
                                db.row_factory = sqlite3.Row
                                row = db.execute("SELECT * FROM images WHERE image_id=?", (item.get("candidate_reference_id"),)).fetchone()
                            selected = dict(row) if row else None
                            break
            if selected is None: return jsonify(error="candidate_reference_not_found"), 404
        else:
            return jsonify(error="invalid_image_role"), 404
        try:
            path = safe_object_path(selected)
        except FileNotFoundError:
            return jsonify(error="image_object_unavailable"), 404
        except ValueError:
            return jsonify(error="image_integrity_check_failed"), 409
        response = send_file(path, mimetype="image/jpeg", conditional=True, max_age=0)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/adjudication/queue")
    def adjudication_queue():
        p = g.principal
        decision = authorize(p, Capability.REVIEW_ADJUDICATE)
        if not decision.allowed:
            status = 401 if decision.reason == "authentication_required" else 403
            return jsonify(error=decision.reason), status
        with _connect(auth_db) as db:
            rows = db.execute("""SELECT sample_id,task,COUNT(*) AS review_count,
                COUNT(DISTINCT reviewer_id) AS reviewer_count,
                COUNT(DISTINCT label) AS distinct_label_count,
                MIN(submitted_at) AS first_submitted_at,
                MAX(submitted_at) AS last_submitted_at
                FROM review_submissions GROUP BY sample_id,task
                ORDER BY task,sample_id""").fetchall()
            items = []
            for row in rows:
                item = dict(row)
                item["status"] = ("ready_for_adjudication" if item["reviewer_count"] >= 2
                                  and item["review_count"] >= 2 else "awaiting_independent_review")
                item["comparison"] = ("disagreement" if item["distinct_label_count"] > 1
                                       else "agreement_or_single_review")
                items.append(item)
        return jsonify(items=items, policy_mode="read_only", adjudication_writes_enabled=False)

    @app.get("/adjudication/queue/<task>/<sample_id>")
    def adjudication_detail(task, sample_id):
        p = g.principal
        decision = authorize(p, Capability.REVIEW_ADJUDICATE)
        if not decision.allowed:
            status = 401 if decision.reason == "authentication_required" else 403
            return jsonify(error=decision.reason), status
        with _connect(auth_db) as db:
            rows = db.execute("""SELECT submission_id,sample_id,task,reviewer_id,label,notes,
                reference_image_id,reference_verified,submitted_at
                FROM review_submissions WHERE sample_id=? AND task=? ORDER BY submitted_at,reviewer_id""",
                (sample_id, task)).fetchall()
        if not rows:
            return jsonify(error="reviews_not_found"), 404
        reviews = [dict(row) for row in rows]
        return jsonify(sample_id=sample_id, task=task, reviews=reviews,
                       distinct_labels=sorted({row["label"] for row in reviews}),
                       adjudication_write_enabled=False)

    @app.post("/review/submissions")
    def submit_review():
        p = g.principal
        body = request.get_json(silent=True) or {}
        sample_id, task, label = (str(body.get(k, "")).strip() for k in ("sample_id", "task", "label"))
        if not sample_id or not task or not label:
            return jsonify(error="sample_id_task_label_required"), 400
        with sqlite3.connect(f"file:{assignments_db.as_posix()}?mode=ro", uri=True) as db:
            assignment = db.execute("""SELECT 1 FROM review_assignments
                WHERE sample_id=? AND task=? AND reviewer_id=? COLLATE NOCASE""",
                (sample_id, task, p.subject or "")).fetchone()
        decision = authorize(p, Capability.REVIEW_SUBMIT,
                             assigned_reviewer_id=p.subject if assignment else None)
        if not decision.allowed:
            status = 401 if decision.reason == "authentication_required" else 403
            return jsonify(error=decision.reason), status
        allowed_labels = app.config["TAXONOMY"].get(task, ())
        if not allowed_labels:
            return jsonify(error="task_taxonomy_not_approved", task=task), 409
        if label not in allowed_labels:
            return jsonify(error="label_not_in_approved_taxonomy"), 422
        notes = str(body.get("notes", ""))
        if len(notes) > 4000:
            return jsonify(error="notes_too_long"), 422
        reference_image_id = body.get("reference_image_id")
        reference_verified = bool(body.get("reference_verified", False))
        if task == "golden_difference":
            if not reference_image_id or not reference_verified:
                return jsonify(error="verified_reference_required_for_golden_difference"), 422
            if dataset_root is None:
                return jsonify(error="dataset_root_not_configured"), 503
            candidate_file = dataset_root / "review_protocol" / "difference_reference_candidates.csv"
            expected_reference = None
            if candidate_file.is_file():
                with candidate_file.open(newline="", encoding="utf-8") as stream:
                    for candidate in csv.DictReader(stream):
                        if candidate.get("sample_id") == sample_id and candidate.get("task") == task:
                            expected_reference = candidate.get("candidate_reference_id")
                            break
            if not expected_reference or not hmac.compare_digest(str(reference_image_id), expected_reference):
                return jsonify(error="reference_not_mapped_to_assigned_candidate"), 422
        submission_id = secrets.token_hex(16)
        try:
            with _connect(auth_db) as db:
                db.execute("""INSERT INTO review_submissions
                    (submission_id,sample_id,task,reviewer_id,label,notes,reference_image_id,
                     reference_verified,submitted_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                    (submission_id, sample_id, task, p.subject, label, notes,
                     reference_image_id, int(reference_verified), int(time.time())))
        except sqlite3.IntegrityError:
            return jsonify(error="review_already_submitted_immutable"), 409
        return jsonify(status="submitted", submission_id=submission_id), 201

    @app.get("/health")
    def health():
        return jsonify(service="feyes-dev-review", status="ok", source_assignments="read_only",
                       taxonomy_tasks=sorted(app.config["TAXONOMY"].keys()))

    return app
