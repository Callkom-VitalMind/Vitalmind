"""Precision-focused, bounded cough experiments. Selection never reads comparison labels.
Uses annotated short blocks, embedded acoustic competition and independent ESC folds.
"""
import argparse,json,time
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit


def metric(y,p):
 t=int(sum((y==1)&p));f=int(sum((y==0)&p));n=int(sum((y==1)&~p));z=int(sum((y==0)&~p));P=t/max(1,t+f);R=t/max(1,t+n)
 return dict(tp=t,fp=f,fn=n,tn=z,precision=P,recall=R,f1=2*t/max(1,2*t+f+n),f05=1.25*P*R/max(1e-12,.25*P+R))


def fit(X,y,source,l2):
 mean=X.mean(0);std=np.maximum(X.std(0),1e-4);A=np.column_stack(((X-mean)/std,np.ones(len(X))))
 # Balanced labels, with negative weight split equally over real ROAR and ESC.
 w=np.zeros(len(y))
 for mask,total in [(y==1,.5),((y==0)&(source==0),.25),((y==0)&(source==1),.25)]:
  if not mask.any():raise ValueError('Missing source/label in training fold')
  w[mask]=total/np.sum(mask)*len(y)
 def objective(beta):
  logits=A@beta;gradient=A.T@(w*(expit(logits)-y))/len(y);gradient[:-1]+=l2*beta[:-1]
  return np.mean(w*(np.logaddexp(0,logits)-y*logits))+.5*l2*sum(beta[:-1]**2),gradient
 result=minimize(objective,np.zeros(A.shape[1]),jac=True,method='L-BFGS-B',options={'maxiter':300})
 if not result.success:raise RuntimeError(str(result.message))
 return dict(weights=result.x,mean=mean,std=std)


def predict(X,m):return expit(np.column_stack(((X-m['mean'])/m['std'],np.ones(len(X))))@m['weights'])


def main():
 p=argparse.ArgumentParser();p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();a.output.mkdir(parents=True,exist_ok=False);out=a.output;started=time.monotonic()
 assert (a.cache/'READY.json').exists()
 proto=json.loads((a.cache/'protocol.json').read_text());rows=json.loads((a.cache/'roar_rows.json').read_text());esc_rows=json.loads((a.cache/'esc_rows.json').read_text());labels=proto['labels']
 train=np.array([r['split']=='tuning' for r in rows]);y=np.array([r['expected_cough'] for r in rows],int);groups=np.array([r['subject'] for r in rows]);subjects=sorted(set(groups[train]))
 assert set(groups[train]).isdisjoint(groups[~train])
 with np.load(a.cache/'roar_clips.npz',allow_pickle=False) as d:CE=d['embeddings'];CS=d['scores'];ci=d['clip_index']
 with np.load(a.cache/'roar_train_blocks.npz',allow_pickle=False) as d:TE=d['embeddings'];TS=d['scores'];ty=d['y'];tg=d['groups']
 with np.load(a.cache/'esc_blocks.npz',allow_pickle=False) as d:EE=d['embeddings'];ES=d['scores'];ei=d['clip_index']
 ef=np.array([int(esc_rows[i]['fold']) for i in ei]);esc_train=ef<=3;esc_val=np.array([int(r['fold'])==4 for r in esc_rows]);esc_test=np.array([int(r['fold'])==5 for r in esc_rows])
 thresholds=np.r_[.025,.05,.075,np.round(np.arange(.1,.951,.05),2)]
 protocol=dict(task='cough-containing5s clip; not event counting',candidates=['Semantic cough/throat-clearing competition gate','Supervised block logistic on fixed random projected YAMNet embeddings + selected acoustic scores'],lambda_grid=[.01,.1,1.],clip_pooling=['max','top2mean'],selection='Prefer CV precision>=.8 and recall>=.75 plus ESC validation FPR<=.15; otherwise recall>=.75; maximize participant macroF0.5 then fewer FP',thresholds=thresholds.tolist(),seed=20261120,roar_training_subjects=subjects,esc_training_folds=[1,2,3],esc_validation_fold=4,esc_comparison_fold=5,base_frozen=True,limitations=['Repeatedly exposed ROAR comparison set is not an independent acceptance set','ESC evaluation here covers negative clips only','No actual microphone or clinical validation','No parameter search on comparison clips'])
 (out/'protocol.json').write_text(json.dumps(protocol,indent=2))
 def aggregate(scores,index,count,mode='max'):
  values=np.zeros(count)
  for i in range(count):
   s=scores[index==i]
   if len(s):values[i]=np.max(s) if mode=='max' else np.mean(np.sort(s)[-2:])
  return values
 trials=[];saved={}
 def assess(name,sc,es,params):
  for threshold in thresholds:
   v=metric(y[train],sc[train]>=threshold);macro=np.mean([metric(y[train&(groups==s)],sc[train&(groups==s)]>=threshold)['f05'] for s in subjects]);fpr=float(np.mean(es[esc_val]>=threshold))
   trials.append(dict(name=name,threshold=float(threshold),macro_f05=float(macro),esc_validation_fpr=fpr,**params,**v))
  saved[name]=(sc,es,params)
 cough=labels.index('Cough');throat=labels.index('Throat clearing')
 for ratio in [.5,1.,2.,4.]:
  # Retain cough score only when it wins against throat-clearing evidence.
  sc=aggregate(np.where(CS[:,cough]>=ratio*CS[:,throat],CS[:,cough],0),ci,len(rows));es=aggregate(np.where(ES[:,cough]>=ratio*ES[:,throat],ES[:,cough],0),ei,len(esc_rows))
  assess('gate_'+str(ratio),sc,es,dict(kind='gate',ratio=ratio))
 # Fixed random projection is data-independent; all fitted scaling stays fold-specific.
 projection=np.random.default_rng(20261120).normal(0,1/np.sqrt(128),(1024,128)).astype(np.float32)
 names=['Cough','Throat clearing','Sneeze','Breathing','Wheeze','Speech','Laughter','Snoring','Music','Sigh','Sniff']
 indices=np.array([labels.index(s) for s in names])
 def transform(E,S):return np.column_stack((E/np.maximum(np.linalg.norm(E,axis=1,keepdims=True),1e-6)@projection,np.log(np.maximum(S[:,indices],1e-5))))
 TF=transform(TE,TS);CF=transform(CE,CS);EF=transform(EE,ES)
 for l2 in protocol['lambda_grid']:
  oof=np.zeros(len(CF));esc_fold_scores=[]
  for subject in subjects:
   if time.monotonic()-started>900:raise TimeoutError('900s training budget')
   tr=tg!=subject;validation_clip=train&(groups==subject);va=validation_clip[ci]
   X=np.concatenate((TF[tr],EF[esc_train]));Y=np.r_[ty[tr],np.zeros(np.sum(esc_train),int)];source=np.r_[np.zeros(np.sum(tr),int),np.ones(np.sum(esc_train),int)]
   model=fit(X,Y,source,l2);oof[va]=predict(CF[va],model);esc_fold_scores.append(predict(EF,model))
   print('Fitted',l2,'held participant',subject,flush=True)
  esc_scores=np.mean(esc_fold_scores,axis=0)
  for mode in protocol['clip_pooling']:
   sc=aggregate(oof,ci,len(rows),mode);es=aggregate(esc_scores,ei,len(esc_rows),mode)
   assess('block_'+str(l2)+'_'+mode,sc,es,dict(kind='block',l2=l2,pooling=mode))
 viable=[r for r in trials if r['precision']>=.8 and r['recall']>=.75 and r['esc_validation_fpr']<=.15]
 gate='precision_and_recall_targets'
 if not viable:viable=[r for r in trials if r['recall']>=.75];gate='recall_only_fallback'
 if not viable:viable=trials;gate='no_target_met'
 choice=max(viable,key=lambda r:(r['macro_f05'],-r['fp'],r['threshold']))
 (out/'selection.json').write_text(json.dumps(dict(choice=choice,target_gate=gate,trials=trials),indent=2))
 if choice['kind']=='gate':
  sc,es,_=saved[choice['name']]
  (out/'gate_model.json').write_text(json.dumps(choice,indent=2))
 else:
  X=np.concatenate((TF,EF[esc_train]));Y=np.r_[ty,np.zeros(np.sum(esc_train),int)];source=np.r_[np.zeros(len(ty),int),np.ones(np.sum(esc_train),int)]
  model=fit(X,Y,source,choice['l2']);sc=aggregate(predict(CF,model),ci,len(rows),choice['pooling']);es=aggregate(predict(EF,model),ei,len(esc_rows),choice['pooling'])
  np.savez(out/'precision_head.npz',**model,projection=projection,class_indices=indices,threshold=choice['threshold'],pooling=np.asarray(choice['pooling']))
 threshold=choice['threshold'];result=dict(state='candidate_evaluated_not_deployed',selection=choice,target_gate=gate,roar_comparison=metric(y[~train],sc[~train]>=threshold),esc_comparison_negative_clips=int(sum(esc_test)),esc_comparison_false_flags=int(sum(es[esc_test]>=threshold)),elapsed_s=time.monotonic()-started,limitations=protocol['limitations'])
 # Identify remaining acoustic confounders without changing model after comparison.
 result['comparison_by_sound']={s:metric(y[(~train)&np.array([r['sound']==s for r in rows])],sc[(~train)&np.array([r['sound']==s for r in rows])]>=threshold) for s in sorted({r['sound'] for r in rows})}
 (out/'results.json').write_text(json.dumps(result,indent=2));(out/'predictions.json').write_text(json.dumps([dict(r,precision_candidate_score=float(s)) for r,s in zip(rows,sc)],indent=2));print(json.dumps(result,indent=2),flush=True)

if __name__=='__main__':main()
