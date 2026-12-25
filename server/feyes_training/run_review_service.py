"""Run the isolated FEYES DEV review service on loopback by default."""
from __future__ import annotations
import json
import os
from pathlib import Path
from .review_service import create_app


def main() -> None:
    auth_db = Path(os.environ['FEYES_REVIEW_AUTH_DB'])
    assignments_db = Path(os.environ['FEYES_REVIEW_ASSIGNMENTS_DB'])
    taxonomy_path = Path(__file__).resolve().parents[1] / 'config' / 'feyes_review_taxonomy.json'
    taxonomy_raw = os.environ.get('FEYES_REVIEW_TAXONOMY_JSON')
    taxonomy = json.loads(taxonomy_raw) if taxonomy_raw else json.loads(taxonomy_path.read_text(encoding='utf-8'))
    if not isinstance(taxonomy, dict) or any(
        not isinstance(k, str) or not isinstance(v, list)
        or not all(isinstance(label, str) and label for label in v)
        for k, v in taxonomy.items()
    ):
        raise SystemExit('FEYES_REVIEW_TAXONOMY_JSON must be a JSON object of task -> label list')
    expected_tasks = {'appearance', 'golden_difference'}
    if set(taxonomy) != expected_tasks:
        raise SystemExit(f'taxonomy must define exactly: {sorted(expected_tasks)}')
    if any(not v or len(v) != len(set(v)) for v in taxonomy.values()):
        raise SystemExit('taxonomy labels must be non-empty and unique')
    dataset_root = Path(os.environ['FEYES_REVIEW_DATASET_ROOT']) if os.environ.get('FEYES_REVIEW_DATASET_ROOT') else None
    app = create_app(auth_db=auth_db, assignments_db=assignments_db, dataset_root=dataset_root,
                     taxonomy={k: tuple(v) for k, v in taxonomy.items()})
    host = os.environ.get('FEYES_REVIEW_BIND', '127.0.0.1')
    port = int(os.environ.get('FEYES_REVIEW_PORT', '8765'))
    if host not in {'127.0.0.1', '::1', 'localhost'} and os.environ.get('FEYES_REVIEW_ALLOW_REMOTE') != '1':
        raise SystemExit('Remote bind blocked; set FEYES_REVIEW_ALLOW_REMOTE=1 only behind authenticated TLS reverse proxy')
    app.run(host=host, port=port, debug=False, threaded=True)

if __name__ == '__main__':
    main()
