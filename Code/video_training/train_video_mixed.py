"""Offline whole-video fall-classification experiment on a pinned GMDCSA24 subset.
MoveNet frozen. Dataset/subject splits chosen before predictions. Not a live alarm.
"""
import argparse,json,time,hashlib,urllib.request
from pathlib import Path
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit
from train_urfd import temporal_features,metrics


def safe_metrics(y,prediction):
 result=metrics(y,prediction);positive=int(sum(y==1));negative=int(sum(y==0))
 result.update(fall_clips=positive,adl_clips=negative,accuracy=(result['tp']+result['tn'])/len(y) if positive and negative else None,nonfall_false_flag_rate=result['fp']/negative if negative else None)
 if not positive:result['recall']=None
 if not positive or not negative:result['precision']=None;result['f1']=None
 return result


def main():
 p=argparse.ArgumentParser();p.add_argument('--project',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--manifest',type=Path,required=True);p.add_argument('--phase',choices=['prepare','fit'],required=True);p.add_argument('--urfd-run',type=Path);a=p.parse_args();out=a.output
 if a.phase=='prepare':
  out.mkdir(parents=True,exist_ok=False);meta=json.loads(a.manifest.read_text());rows=meta['videos'];root=a.project/'training_data/gmdcsa24';root.mkdir(parents=True,exist_ok=True)
  (out/'protocol.json').write_text(json.dumps(dict(source_manifest=meta,target='Whole saved recording contains a staged fall; not causal event detection',split='GMD subjects1,2=train;3=validation;4=test; URFD retains fixed recording split',limitations=['Only32 preselected GMD recordings','URFD subjects unknown: mixed result not wholly subject-independent','MoveNet confidence exclusions counted; no clinical or live camera acceptance','No media redistributed']),indent=2))
  def fetch(r):
   f=root/(r['subject']+'_'+str(r['label'])+'_'+Path(r['path']).name)
   if not f.exists():
    u='https://raw.githubusercontent.com/'+meta['repository']+'/'+meta['revision']+'/'+quote(r['path'])
    with urllib.request.urlopen(u,timeout=40) as response:b=response.read(30*1024**2)
    assert len(b)==r['bytes'];assert hashlib.sha1(('blob '+str(len(b))+'\0').encode()+b).hexdigest()==r['git_blob_sha1'];f.write_bytes(b)
   b=f.read_bytes();assert hashlib.sha1(('blob '+str(len(b))+'\0').encode()+b).hexdigest()==r['git_blob_sha1'];return f
  with ThreadPoolExecutor(max_workers=2) as pool:paths=list(pool.map(fetch,rows))
  import cv2
  from ai_edge_litert.interpreter import Interpreter
  m=Interpreter(model_path=str(a.project/'models/video/movenet_lightning_int8.tflite'),num_threads=2);m.allocate_tensors();inp=m.get_input_details()[0];op=m.get_output_details()[0];records=[];start=time.monotonic()
  for r,f in zip(rows,paths):
   cap=cv2.VideoCapture(str(f));count=int(cap.get(cv2.CAP_PROP_FRAME_COUNT));assert count>=4;poses=[]
   for i in np.unique(np.linspace(0,count-1,min(32,count)).astype(int)):
    cap.set(cv2.CAP_PROP_POS_FRAMES,int(i));ok,img=cap.read();assert ok
    h,w=img.shape[:2];scale=192/max(h,w);nw,nh=round(w*scale),round(h*scale);left,top=(192-nw)//2,(192-nh)//2;canvas=np.zeros((192,192,3),np.uint8);canvas[top:top+nh,left:left+nw]=cv2.resize(cv2.cvtColor(img,cv2.COLOR_BGR2RGB),(nw,nh));m.set_tensor(inp['index'],canvas[None]);m.invoke();k=m.get_tensor(op['index']).reshape(17,3).copy();k[:,0]=(k[:,0]*192-top)/nh;k[:,1]=(k[:,1]*192-left)/nw;poses.append(k)
   cap.release()
   try:x,coverage=temporal_features(poses);record=dict(r,features=x.tolist(),pose_coverage=coverage,status='accepted')
   except ValueError as e:record=dict(r,status='abstained',reason=str(e))
   records.append(record);print('GMD',r['path'],record['status'],flush=True)
  (out/'gmd_features.json').write_text(json.dumps(records,indent=2));print('Prepared',len(records),'GMD videos',time.monotonic()-start,flush=True);return
 if not a.urfd_run:raise ValueError('--urfd-run required')
 old=json.loads((a.urfd_run/'pose_coverage.json').read_text());gmd=json.loads((out/'gmd_features.json').read_text());records=[]
 for r in old['accepted']:
  with np.load(a.urfd_run/(r['id']+'_pose.npz'),allow_pickle=False) as f:x,_=temporal_features(f['keypoints'])
  records.append(dict(r,dataset='URFD',features=x.tolist()))
 records.extend(dict(r,dataset='GMDCSA24') for r in gmd if r['status']=='accepted')
 X=np.array([r['features'] for r in records]);y=np.array([r['label'] for r in records]);splits=np.array([r['split'] for r in records]);tr=splits=='train';va=splits=='validation';te=splits=='test'
 assert len(set(y[tr]))==2 and len(set(y[va]))==2
 mean=X[tr].mean(0);std=np.maximum(X[tr].std(0),1e-4);A=np.column_stack(((X-mean)/std,np.ones(len(X))));T=A[tr];labels=y[tr];weight=np.where(labels==1,len(labels)/(2*sum(labels)),len(labels)/(2*sum(1-labels)))
 def objective(w):
  z=T@w;g=T.T@(weight*(expit(z)-labels))/len(labels);g[:-1]+=w[:-1];return np.mean(weight*(np.logaddexp(0,z)-labels*z))+.5*sum(w[:-1]**2),g
 fit=minimize(objective,np.zeros(A.shape[1]),jac=True,method='L-BFGS-B',options={'maxiter':500});assert fit.success
 score=expit(A@fit.x)
 validation_abstained_falls=sum(r['split']=='validation' and r['label']==1 for r in old['excluded'])+sum(r['split']=='validation' and r['label']==1 and r['status']=='abstained' for r in gmd)
 def validation_score(t):
  v=metrics(y[va],score[va]>=t)
  return 2*v['tp']/max(1,2*v['tp']+v['fp']+v['fn']+validation_abstained_falls)
 threshold=max(np.arange(.1,1,.05),key=lambda t:(validation_score(t),t))
 (out/'fit_protocol.json').write_text(json.dumps(dict(regularization=1,threshold_grid=list(map(float,np.arange(.1,1,.05))),selection='Pooled validation F1 with abstained positive clips counted as missed; comparison data excluded',validation_abstained_falls=validation_abstained_falls),indent=2))
 np.savez(out/'mixed_fall_sequence_head.npz',weights=fit.x,mean=mean,std=std,threshold=threshold)
 report=dict(state='trained_offline_candidate',threshold=float(threshold),accepted=len(records),train=safe_metrics(y[tr],score[tr]>=threshold),validation=safe_metrics(y[va],score[va]>=threshold),test=safe_metrics(y[te],score[te]>=threshold),by_dataset={},limitations=json.loads((out/'protocol.json').read_text())['limitations'])
 oldmodel=np.load(a.urfd_run/'fall_sequence_head.npz',allow_pickle=False);baseline_score=expit(np.column_stack(((X-oldmodel['mean'])/oldmodel['std'],np.ones(len(X))))@oldmodel['weights'])
 for d in ['URFD','GMDCSA24']:
  mask=te&np.array([r['dataset']==d for r in records]);report['by_dataset'][d]=dict(mixed=safe_metrics(y[mask],score[mask]>=threshold),urfd_only=safe_metrics(y[mask],baseline_score[mask]>=float(oldmodel['threshold'])),accepted_test=int(sum(mask)))
 report['gmd_abstained']=[{k:v for k,v in r.items() if k!='features'} for r in gmd if r['status']=='abstained'];report['urfd_abstained']=old['excluded']
 report['test_total']=sum(r['split']=='test' for r in gmd)+sum(r['split']=='test' for r in old['accepted']+old['excluded'])
 missed=sum(r['split']=='test' and r['label']==1 for r in report['gmd_abstained']+report['urfd_abstained']);report['test_recall_including_abstained_falls']=report['test']['tp']/max(1,report['test']['tp']+report['test']['fn']+missed)
 (out/'results.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2),flush=True)

if __name__=='__main__':main()
