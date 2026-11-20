"""Final bounded precision experiment: acoustic dominance + random-forest block head.
Settings selected only on original ROAR tuning subjects and ESC validation fold4.
All comparison sets now have prior exposure; results are descriptive.
"""
import argparse,json,time
from pathlib import Path
import numpy as np
import cv2
from precision_train import metric


def main():
 p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();a.output.mkdir(parents=True,exist_ok=False);out=a.output;start=time.monotonic()
 rows=json.loads((a.cache/'roar_rows.json').read_text());esc_rows=json.loads((a.cache/'esc_rows.json').read_text());labels=json.loads((a.cache/'protocol.json').read_text())['labels']
 with np.load(a.cache/'roar_clips.npz',allow_pickle=False) as f:CE=f['embeddings'];CS=f['scores'];ci=f['clip_index']
 with np.load(a.cache/'roar_train_blocks.npz',allow_pickle=False) as f:TE=f['embeddings'];TS=f['scores'];ty=f['y'].astype(np.int32);tg=f['groups']
 with np.load(a.cache/'esc_blocks.npz',allow_pickle=False) as f:EE=f['embeddings'];ES=f['scores'];ei=f['clip_index']
 train=np.array([r['split']=='tuning' for r in rows]);y=np.array([int(r['expected_cough']) for r in rows]);group=np.array([r['subject'] for r in rows]);subjects=sorted(set(group[train]));assert set(group[train]).isdisjoint(group[~train])
 ef=np.array([int(esc_rows[i]['fold']) for i in ei]);etr=ef<=3;ev=np.array([r['fold']=='4' for r in esc_rows]);et=np.array([r['fold']=='5' for r in esc_rows]);c=labels.index('Cough');t=labels.index('Throat clearing')
 thresholds=np.r_[.025,.05,.075,np.arange(.1,.951,.05)];trials=[];saved={}
 protocol=dict(candidates='Global class-dominance gates and fixed random-forest block classifier',training='Annotated full ROAR training participants plus ESC1-3 negatives; fold-specific participant exclusion',rf=dict(trees=150,max_depth=12,min_leaf=5,active_features=12,seed=20261120),selection='CV precision>=.8 recall>=.75 ESC4 FPR<=.15, then maximum macroF0.5; same fallback as earlier',limitations=['Comparison sets have been exposed; not independent acceptance','Votes are uncalibrated scores','No clinical or actual microphone acceptance'])
 (out/'protocol.json').write_text(json.dumps(protocol,indent=2))
 def aggregate(scores,index,count,mode):
  v=np.zeros(count)
  for i in range(count):
   s=scores[index==i]
   if len(s):v[i]=max(s) if mode=='max' else np.mean(np.sort(s)[-2:])
  return v
 def assess(name,sc,es,params):
  for threshold in thresholds:
   v=metric(y[train],sc[train]>=threshold);macro=np.mean([metric(y[train&(group==s)],sc[train&(group==s)]>=threshold)['f05'] for s in subjects]);trials.append(dict(name=name,threshold=float(threshold),macro_f05=float(macro),esc_validation_fpr=float(np.mean(es[ev]>=threshold)),**params,**v))
  saved[name]=(sc,es)
 other=np.ones(521,bool);other[c]=False
 for ratio in [.25,.5,1.,2.]:
  for throat_ratio in [1.,2.]:
   bs=np.where((CS[:,c]>=ratio*np.max(CS[:,other],axis=1))&(CS[:,c]>=throat_ratio*CS[:,t]),CS[:,c],0);be=np.where((ES[:,c]>=ratio*np.max(ES[:,other],axis=1))&(ES[:,c]>=throat_ratio*ES[:,t]),ES[:,c],0)
   assess(f'dominance_{ratio}_{throat_ratio}',aggregate(bs,ci,len(rows),'max'),aggregate(be,ei,len(esc_rows),'max'),dict(kind='dominance',ratio=ratio,throat_ratio=throat_ratio))
 projection=np.random.default_rng(20261120).normal(0,1/np.sqrt(128),(1024,128)).astype(np.float32);indices=np.array([labels.index(s) for s in ['Cough','Throat clearing','Sneeze','Breathing','Wheeze','Speech','Laughter','Snoring','Music','Sigh','Sniff']])
 def transform(E,S):return np.column_stack((E/np.maximum(np.linalg.norm(E,axis=1,keepdims=True),1e-6)@projection,np.log(np.maximum(S[:,indices],1e-5)))).astype(np.float32)
 TF,CF,EF=transform(TE,TS),transform(CE,CS),transform(EE,ES)
 def fit(tr,seed):
  X=np.concatenate((TF[tr],EF[etr]));Y=np.r_[ty[tr],np.zeros(sum(etr),np.int32)];source=np.r_[np.zeros(sum(tr),int),np.ones(sum(etr),int)];weights=np.zeros(len(Y),np.float32)
  for mask,total in [(Y==1,.5),((Y==0)&(source==0),.25),((Y==0)&(source==1),.25)]:weights[mask]=total/sum(mask)*len(Y)
  cv2.setNumThreads(2);cv2.setRNGSeed(seed);m=cv2.ml.RTrees_create();m.setMaxDepth(12);m.setMinSampleCount(5);m.setMaxCategories(2);m.setActiveVarCount(12);m.setTermCriteria((cv2.TERM_CRITERIA_MAX_ITER,150,0));d=cv2.ml.TrainData_create(X,cv2.ml.ROW_SAMPLE,Y,sampleWeights=weights);assert m.train(d);return m
 def predict(X,m):
  votes=m.getVotes(X,0);classes=votes[0];idx=np.flatnonzero(classes==1);assert len(idx)==1;counts=votes[1:].astype(np.float64);return counts[:,idx[0]]/np.maximum(counts.sum(axis=1),1)
 oof=np.zeros(len(CF));escores=[]
 for i,s in enumerate(subjects):
  if time.monotonic()-start>600:raise TimeoutError('600s budget reached')
  m=fit(tg!=s,20261120+i);va=(train&(group==s))[ci];oof[va]=predict(CF[va],m);escores.append(predict(EF,m));print('Forest fold',s,flush=True)
 for mode in ['max','top2mean']:assess('forest_'+mode,aggregate(oof,ci,len(rows),mode),aggregate(np.mean(escores,axis=0),ei,len(esc_rows),mode),dict(kind='forest',pooling=mode))
 viable=[r for r in trials if r['precision']>=.8 and r['recall']>=.75 and r['esc_validation_fpr']<=.15];target='precision_recall'
 if not viable:viable=[r for r in trials if r['recall']>=.75];target='recall_only'
 if not viable:viable=trials;target='not_met'
 choice=max(viable,key=lambda r:(r['macro_f05'],-r['fp'],r['threshold']));(out/'selection.json').write_text(json.dumps(dict(choice=choice,trials=trials),indent=2))
 if choice['kind']=='forest':
  m=fit(np.ones(len(TF),bool),20261120);m.save(str(out/'forest.xml'));np.savez(out/'forest_transform.npz',projection=projection,class_indices=indices);sc=aggregate(predict(CF,m),ci,len(rows),choice['pooling']);es=aggregate(predict(EF,m),ei,len(esc_rows),choice['pooling'])
 else:sc,es=saved[choice['name']];(out/'dominance_gate.json').write_text(json.dumps(choice,indent=2))
 result=dict(choice=choice,target_gate=target,comparison=metric(y[~train],sc[~train]>=choice['threshold']),esc_comparison_negative_clips=int(sum(et)),esc_comparison_false_flags=int(sum(es[et]>=choice['threshold'])),elapsed_s=time.monotonic()-start,limitations=protocol['limitations']);(out/'results.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2),flush=True)

if __name__=='__main__':main()
