"""Offline RGB sequence classifier: frozen MoveNet + temporal summary logistic head.
Not a live event detector; split by whole recording, not frames. Subject IDs unavailable.
"""
import argparse, hashlib, json, shutil, time, urllib.request
from pathlib import Path
from zipfile import ZipFile
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit


def metrics(y,p):
 t=int(np.sum((y==1)&p));f=int(np.sum((y==0)&p));n=int(np.sum((y==1)&~p));z=int(np.sum((y==0)&~p))
 return dict(tp=t,fp=f,fn=n,tn=z,precision=t/max(1,t+f),recall=t/max(1,t+n),f1=2*t/max(1,2*t+f+n))


def temporal_features(points):
 """Reject low coverage; do not interpolate across unknown poses."""
 values=[];valid=[]
 for k in points:
  good=k[:,2]>=.3
  if not good[[5,6,11,12]].all() or good.sum()<6:values.append(np.zeros(6));valid.append(False);continue
  shoulder=k[[5,6],:2].mean(0);hip=k[[11,12],:2].mean(0)
  h,w=np.ptp(k[good,:2],axis=0);dy,dx=hip-shoulder
  values.append([hip[0],w/max(h,.01),abs(np.arctan2(dx,dy))/np.pi,h,k[good,0].max(),shoulder[0]])
  valid.append(True)
 values=np.asarray(values);valid=np.asarray(valid)
 if valid.mean()<.5 or valid.sum()<4:raise ValueError('Insufficient confident pose coverage')
 adjacent=valid[1:]&valid[:-1]
 delta=np.abs(np.diff(values,axis=0))[adjacent]
 if len(delta)<2:raise ValueError('Insufficient consecutive confident poses')
 features=np.r_[np.quantile(values[valid],[0,.25,.5,.75,1],axis=0).ravel(),delta.max(axis=0)]
 return features,float(valid.mean())


def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--project',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--cached-only',action='store_true',help='Use existing complete archives only; never download');a=p.parse_args()
 out=a.output;out.mkdir(parents=True,exist_ok=False);cache=a.project/'training_data/urfd';cache.mkdir(parents=True,exist_ok=True)
 model=a.project/'models/video/movenet_lightning_int8.tflite'
 sha=hashlib.sha256(model.read_bytes()).hexdigest();assert sha=='cd7cc22fa946e5d146a7b98d496853e1923e22828d3972d579973f27f91bb105'
 rows=[dict(id=f'{kind}-{i:02d}',label=int(kind=='fall'),split='test' if i%5==0 else 'validation' if i%5==1 else 'train') for kind,count in [('fall',30),('adl',40)] for i in range(1,count+1)]
 missing_archives=[]
 if a.cached_only:
  missing_archives=[r['id'] for r in rows if not (cache/(r['id']+'-cam0-rgb.zip')).is_file()]
  rows=[r for r in rows if (cache/(r['id']+'-cam0-rgb.zip')).is_file()]
 protocol=dict(dataset='URFD RGB camera0, CC-BY-NC-SA4.0 academic use',source='https://fenix.ur.edu.pl/~mkepski/ds/uf.html',
 model_sha256=sha,model_source='https://huggingface.co/nxp/movenet-imx/resolve/main/original_model/movenet_quant.tflite',
 target='Does this entire saved sequence contain a staged fall? Not online onset/alarm prediction',
 split='Recording id modulo5:0=test,1=validation,remaining=train; subject identities unverified',
 samples_per_sequence=32,confidence=.3,min_coverage=.5,regularization=1,seed=0,
 limitations=['Uniform sampling uses whole sequence, not a causal live detector','No subject-disjoint or cross-dataset generalization claim','No staged falls should be attempted by users','No depth or accelerometer features used'],cached_only=a.cached_only,missing_archives=missing_archives,sequences=rows)
 (out/'protocol.json').write_text(json.dumps(protocol,indent=2))
 def download(row):
  target=cache/(row['id']+'-cam0-rgb.zip');url='https://fenix.ur.edu.pl/~mkepski/ds/data/'+target.name
  if not target.exists():
   if a.cached_only:raise RuntimeError('Cached-only mode forbids downloading')
   if shutil.disk_usage(cache).free<20*1024**3:raise RuntimeError('Maintain20GiB free disk space')
   part=target.with_suffix('.part')
   with urllib.request.urlopen(url,timeout=40) as response,part.open('wb') as f:
    total=0
    while True:
     b=response.read(1024*1024)
     if not b:break
     total+=len(b)
     if total>300*1024**2:raise ValueError('Archive exceeds300MiB cap')
     f.write(b)
   with ZipFile(part):pass
   part.replace(target)
  row['archive_sha256']=hashlib.sha256(target.read_bytes()).hexdigest();return target
 print('Using',len(rows),'existing archives; no downloads' if a.cached_only else 'archives with two download workers',flush=True)
 with ThreadPoolExecutor(max_workers=2) as pool:paths=list(pool.map(download,rows))
 (out/'dataset_manifest.json').write_text(json.dumps(rows,indent=2))
 from ai_edge_litert.interpreter import Interpreter
 import cv2
 interpreter=Interpreter(model_path=str(model),num_threads=2);interpreter.allocate_tensors();inp=interpreter.get_input_details()[0];output=interpreter.get_output_details()[0]
 assert tuple(inp['shape'])==(1,192,192,3) and tuple(output['shape'])==(1,1,17,3)
 features=[];accepted=[];excluded=[];started=time.monotonic()
 for row,path in zip(rows,paths):
  poses=[]
  with ZipFile(path) as archive:
   names=sorted(n for n in archive.namelist() if n.lower().endswith('.png'))
   if len(names)<4:raise ValueError('Too few frames: '+row['id'])
   for idx in np.unique(np.linspace(0,len(names)-1,min(32,len(names))).astype(int)):
    image=cv2.imdecode(np.frombuffer(archive.read(names[idx]),np.uint8),cv2.IMREAD_COLOR)
    if image is None:raise ValueError('Decode failed')
    h,w=image.shape[:2];scale=192/max(h,w);nw,nh=round(w*scale),round(h*scale);left,top=(192-nw)//2,(192-nh)//2
    canvas=np.zeros((192,192,3),np.uint8);canvas[top:top+nh,left:left+nw]=cv2.resize(cv2.cvtColor(image,cv2.COLOR_BGR2RGB),(nw,nh))
    interpreter.set_tensor(inp['index'],canvas[None].astype(inp['dtype']));interpreter.invoke();k=interpreter.get_tensor(output['index']).reshape(17,3).copy()
    k[:,0]=(k[:,0]*192-top)/nh;k[:,1]=(k[:,1]*192-left)/nw;poses.append(k)
  np.savez(out/(row['id']+'_pose.npz'),keypoints=np.asarray(poses),source_frame_indices=np.unique(np.linspace(0,len(names)-1,min(32,len(names))).astype(int)))
  try:x,coverage=temporal_features(poses)
  except ValueError as e:excluded.append(dict(id=row['id'],split=row['split'],label=row['label'],reason=str(e)));continue
  features.append(x);accepted.append(dict(row,pose_coverage=coverage));print('Pose extracted',row['id'],round(coverage,2),flush=True)
 X=np.asarray(features);y=np.array([r['label'] for r in accepted]);train=np.array([r['split']=='train' for r in accepted],dtype=bool);val=np.array([r['split']=='validation' for r in accepted],dtype=bool);test=np.array([r['split']=='test' for r in accepted],dtype=bool)
 (out/'pose_coverage.json').write_text(json.dumps(dict(accepted=accepted,excluded=excluded),indent=2))
 for mask in [train]:
  if len(set(y[mask]))!=2:
   result=dict(state='held_missing_classes',reason='Need fall and ADL training labels after pose-quality exclusions',accepted=accepted,excluded=excluded,missing_archives=missing_archives)
   (out/'results.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2));return
 mean=X[train].mean(0);std=np.maximum(X[train].std(0),1e-4);A=np.column_stack(((X-mean)/std,np.ones(len(X))));T=A[train];labels=y[train]
 weights=np.where(labels==1,len(labels)/(2*sum(labels)),len(labels)/(2*sum(1-labels)))
 def objective(w):
  z=T@w;grad=T.T@(weights*(expit(z)-labels))/len(labels);grad[:-1]+=w[:-1]
  return np.mean(weights*(np.logaddexp(0,z)-labels*z))+.5*np.dot(w[:-1],w[:-1]),grad
 fit=minimize(objective,np.zeros(A.shape[1]),jac=True,method='L-BFGS-B',options={'maxiter':500});assert fit.success
 scores=expit(A@fit.x);validation_has_both=len(set(y[val]))==2
 threshold=max(np.arange(.1,1,.05),key=lambda t:(metrics(y[val],scores[val]>=t)['f1'],t)) if validation_has_both else .5
 np.savez(out/'fall_sequence_head.npz',weights=fit.x,mean=mean,std=std,threshold=threshold,movenet_sha256=np.asarray(sha))
 test_metrics=metrics(y[test],scores[test]>=threshold)
 test_has_both=len(set(y[test]))==2
 if not test_has_both:
  test_metrics['precision']=None;test_metrics['f1']=None
  if not np.any(y[test]==1):test_metrics['recall']=None
 missing_test_positive=sum(r['split']=='test' and r['label']==1 for r in excluded)
 result=dict(state='candidate_trained_not_deployed',train=metrics(y[train],scores[train]>=threshold),validation=metrics(y[val],scores[val]>=threshold) if validation_has_both else None,test=test_metrics,test_has_both_classes=test_has_both,threshold_selection='validation_F1' if validation_has_both else 'fixed0.5_missing_validation_class',split_counts={name:dict(falls=int(sum(y[mask]==1)),adl=int(sum(y[mask]==0))) for name,mask in [('train',train),('validation',val),('test',test)]},test_total_sequences=sum(r['split']=='test' for r in rows),test_abstentions=sum(r['split']=='test' for r in excluded),test_recall_counting_abstained_falls_as_missed=test_metrics['tp']/max(1,test_metrics['tp']+test_metrics['fn']+missing_test_positive),threshold=float(threshold),accepted=len(accepted),excluded=excluded,pose_and_fit_seconds=time.monotonic()-started,scope=protocol['target'],limitations=protocol['limitations']+(['Test split lacks one class: no precision/F1 or false-alarm accuracy claim'] if not test_has_both else []))
 (out/'results.json').write_text(json.dumps(result,indent=2));(out/'predictions.json').write_text(json.dumps([dict(r,score=float(s)) for r,s in zip(accepted,scores)],indent=2));print(json.dumps(result,indent=2),flush=True)

if __name__=='__main__':main()
