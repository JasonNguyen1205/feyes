"""Deterministic image preprocessing, proposals, and atomic artifact helpers."""
from __future__ import annotations
import hashlib, json, os, tempfile
from pathlib import Path
import cv2
import numpy as np


def sha256_file(path: Path) -> str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
    return h.hexdigest()


def preprocess_rgb(image: np.ndarray, size: tuple[int,int]=(640,640), mean=(0.0,0.0,0.0), std=(1.0,1.0,1.0)):
    if image is None or image.ndim != 3 or image.shape[2] != 3:
        raise ValueError('Expected a decodable 3-channel RGB image')
    if len(mean)!=3 or len(std)!=3 or any(float(s)<=0 for s in std):
        raise ValueError('mean/std must contain three channels and std must be positive')
    resized=cv2.resize(image,(int(size[1]),int(size[0])),interpolation=cv2.INTER_LINEAR)
    arr=resized.astype(np.float32)/255.0
    arr=(arr-np.asarray(mean,dtype=np.float32))/np.asarray(std,dtype=np.float32)
    return np.ascontiguousarray(arr.transpose(2,0,1),dtype=np.float32)


def connected_component_proposals(mask: np.ndarray, probabilities: np.ndarray|None=None, min_area: int=4):
    if mask.ndim!=2: raise ValueError('mask must be HxW class IDs')
    proposals=[]
    for class_id in sorted(int(x) for x in np.unique(mask) if int(x)!=0):
        binary=(mask==class_id).astype(np.uint8)
        count, labels, stats, _=cv2.connectedComponentsWithStats(binary,8)
        for label in range(1,count):
            x,y,w,h,area=map(int,stats[label])
            if area<min_area: continue
            score=None
            if probabilities is not None:
                if probabilities.ndim!=3 or probabilities.shape[1:]!=mask.shape:
                    raise ValueError('probabilities must be CxHxW and spatially match mask')
                score=float(probabilities[class_id][labels==label].mean())
            proposals.append({'category_id':class_id,'category_name':{1:'ic',2:'capacitor',3:'connector'}.get(class_id,'unknown'),
              'bbox':[x,y,x+w,y+h],'area':area,'score':score,
              'proposal_method':'semantic_connected_component','review_status':'unreviewed','is_ground_truth':False})
    return proposals


def atomic_write_bytes(path: Path, data: bytes):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=f'.{path.name}.',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    except Exception:
        try: os.unlink(tmp)
        except FileNotFoundError: pass
        raise


def write_json_atomic(path: Path, payload):
    atomic_write_bytes(path,(json.dumps(payload,sort_keys=True,separators=(',',':'))+'\n').encode())


def export_coco(images: list[dict], annotations: list[dict], output: Path):
    payload={'info':{'description':'FEYES model-generated proposals; not ground truth'},
      'licenses':[], 'images':images,
      'categories':[{'id':k,'name':v} for k,v in ((1,'ic'),(2,'capacitor'),(3,'connector'))],
      'annotations':annotations}
    write_json_atomic(output,payload)
