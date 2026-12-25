from __future__ import annotations
import argparse, hashlib, json, sys, uuid
from pathlib import Path
import cv2
from .pipeline import sha256_file, preprocess_rgb, connected_component_proposals, write_json_atomic, atomic_write_bytes
from .pcbvision_unet import load_checkpoint, CLASS_MAP
from .repository import PostgresRunRepository, MODEL_ID
from .runtime import configure_device


def read_manifest(path: Path):
    rows=[]; seen={}
    for line_no,line in enumerate(path.read_text().splitlines(),1):
        if not line.strip(): continue
        row=json.loads(line); image=Path(row['path'])
        if not image.is_file(): raise FileNotFoundError(f'manifest line {line_no}: {image}')
        actual=sha256_file(image); expected=row.get('sha256')
        if expected and expected!=actual: raise ValueError(f'manifest SHA mismatch at line {line_no}')
        row['sha256']=actual
        # One inference item per unique byte identity; retain all logical refs.
        entry=seen.setdefault(actual,{'sha256':actual,'path':str(image),'image_ids':[],'integrity_state':row.get('integrity_state','verified')})
        entry['image_ids'].append(row.get('image_id'))
    return list(seen.values())


def run(args):
    repo=PostgresRunRepository(args.db_dsn) if args.db_dsn else None
    if args.manifest:
        entries=read_manifest(args.manifest)
    elif repo and args.dataset_version_id and args.object_root:
        entries=repo.resolve_dataset_entries(args.dataset_version_id,args.object_root)
    else:
        raise ValueError('provide --manifest, or use --db-dsn with --dataset-version-id and --object-root')
    run_id=args.resume_run_id or str(uuid.uuid4())
    manifest_identity=hashlib.sha256(''.join(f"{e['sha256']}\n" for e in sorted(entries,key=lambda x:x['sha256'])).encode()).hexdigest()
    config={'input_manifest_sha256':manifest_identity,'dataset_version_id':args.dataset_version_id,'input_size':[args.height,args.width],'mean':args.mean,'std':args.std,'min_area':args.min_area,
            'model':'pcbvision-rgb-unet','source_commit':'f2926dd87d8c2c3e9724335e00716c1a47e6fafa',
            'checkpoint_sha256_expected':args.checkpoint_sha256,'checkpoint_source_url':args.checkpoint_source_url,
            'device':args.device,'device_uuid':args.device_uuid,'gpu_memory_fraction':args.gpu_memory_fraction,'amp':args.amp}
    config_sha=hashlib.sha256(json.dumps(config,sort_keys=True).encode()).hexdigest()
    if repo and not args.dataset_version_id: raise ValueError('--dataset-version-id is required with --db-dsn')
    if repo:
        run_id, _db_status = repo.create_or_resume_run(run_id=run_id,dataset_version_id=args.dataset_version_id,
            run_type='dry_run' if args.dry_run else args.run_type,code_commit=args.code_commit,
            config_sha256=config_sha,config=config,device_identity=args.device_identity,device_uuid=args.device_uuid)
        repo.sync_items(run_id,entries)
    out=args.output/run_id
    previous=out/'run_manifest.json'
    manifest={'run_id':run_id,'status':'planned' if args.dry_run else 'blocked_checkpoint','config':config,
      'config_sha256':config_sha,'unique_images':len(entries),'items':[],'class_map':CLASS_MAP,
      'proposal_semantics':'model candidates only; never ground truth'}
    if previous.is_file() and args.resume_run_id:
        prior=json.loads(previous.read_text())
        if prior.get('config_sha256') != config_sha: raise ValueError('resume config differs from original run')
        manifest=prior
    if args.dry_run:
        if repo: repo.mark_run(run_id,'planned',{'unique_images':len(entries),'dry_run':True})
        prior_items={x['sha256']:x for x in manifest.get('items',[])}
        manifest['items']=[prior_items.get(e['sha256'],{'sha256':e['sha256'],'path':e['path'],'status':'pending','image_ids':e['image_ids']}) for e in entries]
        write_json_atomic(out/'run_manifest.json',manifest); print(json.dumps(manifest,indent=2)); return 0
    if not args.checkpoint:
        manifest.update(status='failed',blocked_reason='official_author_verified_checkpoint_unavailable')
        manifest['items']=[{'sha256':e['sha256'],'path':e['path'],'image_ids':e['image_ids'],'status':'pending'} for e in entries]
        write_json_atomic(out/'run_manifest.json',manifest)
        if repo: repo.mark_run(run_id,'failed',{'reason':'official_checkpoint_unavailable','unique_images':len(entries)})
        raise RuntimeError('BLOCKED: official author-verified PCB-Vision RGB_unet.pth checkpoint is unavailable; no random-weight inference is permitted')
    if not args.checkpoint_sha256 or not args.checkpoint_source_url or not args.checkpoint_verified_by:
        manifest.update(status='failed',blocked_reason='checkpoint_provenance_attestation_missing')
        write_json_atomic(out/'run_manifest.json',manifest)
        if repo: repo.mark_run(run_id,'failed',{'reason':'checkpoint_provenance_attestation_missing'})
        raise RuntimeError('BLOCKED: provide author-verified --checkpoint-sha256, --checkpoint-source-url and --checkpoint-verified-by; checkpoint provenance is mandatory')
    import torch
    runtime=configure_device(torch,args.device,args.device_uuid,args.gpu_memory_fraction)
    model,checkpoint_sha=load_checkpoint(args.checkpoint,runtime['device'])
    if checkpoint_sha != args.checkpoint_sha256.lower():
        raise RuntimeError(f'BLOCKED: checkpoint SHA-256 mismatch (actual {checkpoint_sha})')
    if repo:
        with repo._connect() as conn, conn.cursor() as cur:
            cur.execute("UPDATE model_artifact SET checkpoint_uri=%s,checkpoint_sha256=%s,checkpoint_source_url=%s,checkpoint_verified_at=now(),checkpoint_verified_by=%s,status='ready' WHERE model_artifact_id=%s",(str(args.checkpoint.resolve()),checkpoint_sha,args.checkpoint_source_url,args.checkpoint_verified_by,MODEL_ID))
    manifest.update(status='running',checkpoint_sha256=checkpoint_sha,**runtime,amp=bool(args.amp))
    if repo: repo.mark_run(run_id,'running',{'unique_images':len(entries)},started=True)
    completed={x['sha256'] for x in manifest.get('items',[]) if x.get('status')=='succeeded'}
    if repo: completed &= repo.get_completed_shas(run_id)
    items_by_sha={x['sha256']:x for x in manifest.get('items',[])}
    for e in entries:
        if e['sha256'] in completed: continue
        item={'sha256':e['sha256'],'path':e['path'],'image_ids':e['image_ids']}
        if repo: repo.mark_item(run_id,e['sha256'],'running')
        try:
            if e.get('integrity_state') != 'verified':
                item.update(status='skipped',error_code='OBJECT_NOT_VERIFIED',error_message=f"integrity_state={e.get('integrity_state')}")
                if repo: repo.mark_item(run_id,e['sha256'],'skipped',error_code='OBJECT_NOT_VERIFIED',error_message=item['error_message'])
                items_by_sha[e['sha256']]=item
                manifest['items']=[items_by_sha[k] for k in sorted(items_by_sha)]
                write_json_atomic(out/'run_manifest.json',manifest)
                continue
            bgr=cv2.imread(e['path'],cv2.IMREAD_COLOR)
            if bgr is None: raise ValueError('image decode failed')
            rgb=cv2.cvtColor(bgr,cv2.COLOR_BGR2RGB)
            tensor=preprocess_rgb(rgb,(args.height,args.width),args.mean,args.std)
            with torch.inference_mode():
                with torch.autocast(device_type='cuda',dtype=torch.float16,enabled=bool(args.amp and runtime['device'].startswith('cuda'))):
                    logits=model(torch.from_numpy(tensor).unsqueeze(0).to(runtime['device']))
                probs=torch.softmax(logits,dim=1)[0].detach().cpu().numpy()
            mask=probs.argmax(axis=0).astype('uint8')
            mask=cv2.resize(mask,(rgb.shape[1],rgb.shape[0]),interpolation=cv2.INTER_NEAREST)
            proposals=connected_component_proposals(mask,min_area=args.min_area)
            stem=e['sha256']; mask_path=out/'masks'/f'{stem}.png'; proposal_path=out/'proposals'/f'{stem}.json'
            ok,encoded=cv2.imencode('.png',mask)
            if not ok: raise RuntimeError('mask PNG encoding failed')
            atomic_write_bytes(mask_path,encoded.tobytes()); write_json_atomic(proposal_path,{'image_sha256':stem,'proposals':proposals})
            item.update(status='succeeded',mask_uri=str(mask_path),mask_sha256=sha256_file(mask_path),proposal_uri=str(proposal_path),proposal_sha256=sha256_file(proposal_path))
            if repo:
                repo.mark_item(run_id,e['sha256'],'succeeded')
                repo.add_artifact(run_id,e['sha256'],'semantic_mask',str(mask_path),item['mask_sha256'],'image/png',int(mask.shape[1]),int(mask.shape[0]),'uint8-class-index',{'class_map':CLASS_MAP})
                repo.add_artifact(run_id,e['sha256'],'proposals_json',str(proposal_path),item['proposal_sha256'],'application/json',None,None,'json',{'proposal_method':'semantic_connected_component','is_ground_truth':False})
        except Exception as exc:
            item.update(status='failed',error_code=type(exc).__name__,error_message=str(exc)[:1000])
            if repo: repo.mark_item(run_id,e['sha256'],'failed',error_code=type(exc).__name__,error_message=str(exc)[:1000])
        items_by_sha[e['sha256']]=item
        manifest['items']=[items_by_sha[k] for k in sorted(items_by_sha)]
        write_json_atomic(out/'run_manifest.json',manifest)
    successes=sum(x['status']=='succeeded' for x in manifest['items'])
    skipped=sum(x['status']=='skipped' for x in manifest['items'])
    failures=len(entries)-successes-skipped
    manifest['status']='completed' if successes==len(entries) else ('completed_with_errors' if successes or skipped else 'failed')
    if repo: repo.mark_run(run_id,manifest['status'],{'unique_images':len(entries),'succeeded':successes,'failed':failures,'skipped':skipped})
    write_json_atomic(out/'run_manifest.json',manifest)
    print(json.dumps({'run_id':run_id,'status':manifest['status'],'succeeded':successes,'failed':failures,'skipped':skipped,'output':str(out)},indent=2))
    return 0 if successes==len(entries) else 2


def main():
    p=argparse.ArgumentParser(description='FEYES offline PCB-Vision inference worker')
    p.add_argument('--manifest',type=Path,help='JSONL: {path, image_id?, sha256?}; optional with DB dataset resolver')
    p.add_argument('--object-root',type=Path,help='Dataset root containing raw/objects/<prefix>/<sha>.<ext>')
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--checkpoint',type=Path)
    p.add_argument('--checkpoint-sha256',help='Expected SHA-256 from the verified author release')
    p.add_argument('--checkpoint-source-url',help='Traceable official author/release URL for the checkpoint')
    p.add_argument('--checkpoint-verified-by',help='Operator identity attesting checkpoint provenance verification')
    p.add_argument('--resume-run-id',help='Resume an existing run with identical config')
    p.add_argument('--db-dsn',default=None,help='PostgreSQL DSN; use only the isolated FEYES DEV database')
    p.add_argument('--dataset-version-id',help='Existing dataset_version UUID required with --db-dsn')
    p.add_argument('--run-type',choices=['baseline','batch','evaluation'],default='baseline')
    p.add_argument('--code-commit',default='working-tree')
    p.add_argument('--device-identity',default=None); p.add_argument('--device-uuid',default=None)
    p.add_argument('--device',default='cpu',help='cpu or cuda:<index>; CUDA requires matching --device-uuid')
    p.add_argument('--gpu-memory-fraction',type=float,default=0.50,help='Per-process CUDA memory cap (0.05-0.90)')
    p.add_argument('--amp',action='store_true',help='Enable FP16 autocast for CUDA inference')
    p.add_argument('--width',type=int,default=640); p.add_argument('--height',type=int,default=640)
    p.add_argument('--mean',type=float,nargs=3,default=(0,0,0)); p.add_argument('--std',type=float,nargs=3,default=(1,1,1))
    p.add_argument('--min-area',type=int,default=4); p.add_argument('--dry-run',action='store_true')
    args=p.parse_args()
    try: return run(args)
    except Exception as exc: print(f'ERROR: {exc}',file=sys.stderr); return 2
if __name__=='__main__': raise SystemExit(main())
