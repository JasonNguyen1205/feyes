import json
import subprocess
import sys
from pathlib import Path
import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[2]


def test_cli_dry_run_deduplicates_and_preserves_source_hash(tmp_path):
    image=tmp_path/'a.png'; cv2.imwrite(str(image),np.full((8,9,3),120,np.uint8))
    import hashlib
    digest=hashlib.sha256(image.read_bytes()).hexdigest()
    manifest=tmp_path/'images.jsonl'
    manifest.write_text('\n'.join([json.dumps({'path':str(image),'image_id':'one','sha256':digest}),json.dumps({'path':str(image),'image_id':'two','sha256':digest})]))
    before=hashlib.sha256(image.read_bytes()).hexdigest()
    out=tmp_path/'out'
    proc=subprocess.run([sys.executable,'-m','feyes_inference','--manifest',str(manifest),'--output',str(out),'--dry-run'],env={'PYTHONPATH':str(ROOT)},capture_output=True,text=True)
    assert proc.returncode==0,proc.stderr
    payload=json.loads(proc.stdout)
    assert payload['unique_images']==1
    assert len(payload['items'])==1 and payload['items'][0]['image_ids']==['one','two']
    assert hashlib.sha256(image.read_bytes()).hexdigest()==before


def test_cli_real_inference_fails_closed_without_checkpoint(tmp_path):
    image=tmp_path/'a.png'; cv2.imwrite(str(image),np.zeros((8,8,3),np.uint8))
    manifest=tmp_path/'images.jsonl'; manifest.write_text(json.dumps({'path':str(image)}))
    proc=subprocess.run([sys.executable,'-m','feyes_inference','--manifest',str(manifest),'--output',str(tmp_path/'out')],env={'PYTHONPATH':str(ROOT)},capture_output=True,text=True)
    assert proc.returncode==2
    assert 'official author-verified' in proc.stderr
