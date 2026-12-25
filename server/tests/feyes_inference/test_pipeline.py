import json
import numpy as np
import pytest
from pathlib import Path
from feyes_inference.pipeline import preprocess_rgb, connected_component_proposals, write_json_atomic, export_coco


def test_preprocess_rgb_is_chw_float32_and_deterministic():
    image=np.full((8,12,3),128,dtype=np.uint8)
    a=preprocess_rgb(image,(16,16)); b=preprocess_rgb(image,(16,16))
    assert a.shape==(3,16,16) and a.dtype==np.float32
    assert np.array_equal(a,b)


def test_preprocess_rejects_invalid_image_and_std():
    with pytest.raises(ValueError): preprocess_rgb(None)
    with pytest.raises(ValueError): preprocess_rgb(np.zeros((2,2,3),np.uint8),std=(1,0,1))


def test_connected_components_are_candidates_not_ground_truth():
    mask=np.zeros((20,20),np.uint8); mask[1:5,2:6]=1; mask[10:14,12:17]=2
    rows=connected_component_proposals(mask,min_area=4)
    assert len(rows)==2
    assert rows[0]['bbox']==[2,1,6,5]
    assert all(r['is_ground_truth'] is False and r['review_status']=='unreviewed' for r in rows)


def test_atomic_json_and_coco_export(tmp_path):
    path=tmp_path/'nested'/'run.json'; write_json_atomic(path,{'ok':True})
    assert json.loads(path.read_text())=={'ok':True}
    coco=tmp_path/'annotations.json'; export_coco([{'id':1,'file_name':'x.png','width':10,'height':10}],[],coco)
    data=json.loads(coco.read_text()); assert 'not ground truth' in data['info']['description']
    assert [x['name'] for x in data['categories']]==['ic','capacitor','connector']
