"""PostgreSQL lifecycle persistence for the isolated FEYES inference DEV schema."""
from __future__ import annotations
import json
import uuid
from pathlib import Path
from .pipeline import sha256_file

MODEL_ID = 'f2926dd8-7d8c-42c3-9724-3325e00716cf'


class PostgresRunRepository:
    def __init__(self, dsn: str):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:  # pragma: no cover - depends on worker install
            raise RuntimeError('Install psycopg[binary] to enable PostgreSQL run persistence') from exc
        self._psycopg = psycopg
        self._dict_row = dict_row
        self._dsn = dsn

    def _connect(self):
        return self._psycopg.connect(self._dsn, row_factory=self._dict_row)

    def create_or_resume_run(self, *, run_id: str, dataset_version_id: str, run_type: str,
                             code_commit: str, config_sha256: str, config: dict,
                             device_identity: str | None = None, device_uuid: str | None = None):
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("""SELECT inference_run_id,status FROM inference_run
                WHERE dataset_version_id=%s AND model_artifact_id=%s AND run_type=%s AND config_sha256=%s""",
                (dataset_version_id, MODEL_ID, run_type, config_sha256))
            existing=cur.fetchone()
            if existing:
                return str(existing['inference_run_id']), existing['status']
            cur.execute("""INSERT INTO inference_run
                (inference_run_id,dataset_version_id,model_artifact_id,run_type,status,code_commit,
                 device_identity,device_uuid,config_sha256,config_json,summary_json)
                VALUES (%s,%s,%s,%s,'planned',%s,%s,%s,%s,%s::jsonb,'{}'::jsonb)
                RETURNING inference_run_id,status""",
                (run_id,dataset_version_id,MODEL_ID,run_type,code_commit,device_identity,device_uuid,
                 config_sha256,json.dumps(config)))
            row=cur.fetchone(); return str(row['inference_run_id']),row['status']

    def sync_items(self, run_id: str, entries: list[dict]):
        with self._connect() as conn, conn.cursor() as cur:
            for entry in entries:
                cur.execute("""INSERT INTO inference_item
                    (inference_item_id,inference_run_id,image_object_sha256,status)
                    VALUES (%s,%s,%s,'pending') ON CONFLICT (inference_run_id,image_object_sha256) DO NOTHING""",
                    (str(uuid.uuid4()),run_id,entry['sha256']))
            cur.execute("SELECT image_object_sha256,status,attempt_count FROM inference_item WHERE inference_run_id=%s",
                        (run_id,))
            return {r['image_object_sha256'].strip():dict(r) for r in cur.fetchall()}

    def mark_run(self, run_id: str, status: str, summary: dict, started: bool=False):
        allowed={'planned','running','completed','completed_with_errors','failed','cancelled'}
        if status not in allowed: raise ValueError(f'Invalid run status: {status}')
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("""UPDATE inference_run SET status=%s,summary_json=%s::jsonb,
                started_at=CASE WHEN %s THEN COALESCE(started_at,now()) ELSE started_at END,
                completed_at=CASE WHEN %s THEN now() ELSE NULL END WHERE inference_run_id=%s""",
                (status,json.dumps(summary),started,status in {'completed','completed_with_errors','failed','cancelled'},run_id))

    def mark_item(self, run_id: str, sha256: str, status: str, *, error_code=None, error_message=None):
        if status not in {'pending','running','succeeded','failed','skipped'}: raise ValueError(status)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("""UPDATE inference_item SET status=%s,attempt_count=attempt_count+CASE WHEN %s='running' THEN 1 ELSE 0 END,
                started_at=CASE WHEN %s='running' THEN now() ELSE started_at END,
                completed_at=CASE WHEN %s IN ('succeeded','failed','skipped') THEN now() ELSE NULL END,
                error_code=%s,error_message=%s WHERE inference_run_id=%s AND image_object_sha256=%s""",
                (status,status,status,status,error_code,error_message,run_id,sha256))

    def add_artifact(self, run_id: str, sha256: str, artifact_type: str, uri: str, digest: str,
                     media_type: str, width: int | None, height: int | None, encoding: str | None,
                     metadata: dict):
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("""INSERT INTO inference_artifact
                (inference_artifact_id,inference_item_id,artifact_type,uri,sha256,media_type,width,height,encoding,metadata_json)
                SELECT %s,inference_item_id,%s,%s,%s,%s,%s,%s,%s,%s::jsonb FROM inference_item
                WHERE inference_run_id=%s AND image_object_sha256=%s
                ON CONFLICT (inference_item_id,artifact_type) DO UPDATE SET
                  uri=EXCLUDED.uri,sha256=EXCLUDED.sha256,media_type=EXCLUDED.media_type,
                  width=EXCLUDED.width,height=EXCLUDED.height,encoding=EXCLUDED.encoding,metadata_json=EXCLUDED.metadata_json""",
                (str(uuid.uuid4()),artifact_type,uri,digest,media_type,width,height,encoding,json.dumps(metadata),run_id,sha256))


    def resolve_dataset_entries(self, dataset_version_id: str, object_root: Path):
        """Resolve a frozen DB version to unique content objects and logical image IDs."""
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("""SELECT a.image_id,o.sha256,o.integrity_state
                FROM dataset_version_image dvi
                JOIN image_asset a ON a.image_id=dvi.image_id
                JOIN image_object o ON o.sha256=a.sha256
                WHERE dvi.dataset_version_id=%s ORDER BY o.sha256,a.image_id""",(dataset_version_id,))
            rows=cur.fetchall()
        grouped={}
        for row in rows:
            sha=row['sha256'].strip()
            entry=grouped.setdefault(sha,{'sha256':sha,'image_ids':[],'integrity_state':row['integrity_state'],'path':None})
            entry['image_ids'].append(row['image_id'])
        for sha,entry in grouped.items():
            candidates=sorted((object_root/'raw'/'objects'/sha[:2]).glob(f'{sha}.*'))
            if len(candidates)!=1:
                raise FileNotFoundError(f'expected one object file for {sha}; found {len(candidates)}')
            entry['path']=str(candidates[0])
            if sha256_file(candidates[0])!=sha:
                raise ValueError(f'object store SHA mismatch for {sha}')
        return list(grouped.values())

    def get_completed_shas(self, run_id: str):
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("""SELECT i.image_object_sha256,a.uri,a.sha256 FROM inference_item i
                JOIN inference_artifact a ON a.inference_item_id=i.inference_item_id
                WHERE i.inference_run_id=%s AND i.status='succeeded'""",(run_id,))
            rows=cur.fetchall()
            verified={}
            for row in rows:
                path=Path(row['uri'])
                if path.is_file() and sha256_file(path)==row['sha256'].strip():
                    verified.setdefault(row['image_object_sha256'].strip(),set()).add(row['uri'])
            # A completed item must have both required outputs, each checksum-verified.
            cur.execute("SELECT image_object_sha256 FROM inference_item WHERE inference_run_id=%s AND status='succeeded'",(run_id,))
            expected={r['image_object_sha256'].strip() for r in cur.fetchall()}
            return {sha for sha in expected if len(verified.get(sha,set()))>=2}
