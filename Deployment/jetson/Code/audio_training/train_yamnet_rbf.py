"""Bounded nonlinear cough-head experiment; fixed YAMNet features, grouped CV.
Not a calibration or clinical validation procedure. Comparison subjects excluded
from fitting, preprocessing and parameter/threshold selection.
"""
import argparse,json,hashlib,time
from pathlib import Path
import numpy as np
from scipy.spatial.distance import cdist
from scipy.linalg import solve


def metrics(y,p):
 tp=int(sum((y==1)&p));fp=int(sum((y==0)&p));fn=int(sum((y==1)&~p));tn=int(sum((y==0)&~p))
 return dict(tp=tp,fp=fp,fn=fn,tn=tn,precision=tp/max(1,tp+fp),recall=tp/max(1,tp+fn),f1=2*tp/max(1,2*tp+fp+fn))


def fit(X,y,gamma_factor,penalty):
 mean=X.mean(0);std=np.maximum(X.std(0),1e-4);Z=(X-mean)/std
 gamma=gamma_factor/X.shape[1];K=np.exp(-gamma*cdist(Z,Z,'sqeuclidean'))
 weight=np.where(y==1,len(y)/(2*sum(y)),len(y)/(2*sum(1-y)))
 alpha=solve(K+np.diag(penalty/weight),y*2.-1.,assume_a='pos')
 return dict(mean=mean,std=std,centres=Z,alpha=alpha,gamma=gamma)


def predict(X,m):
 Z=(X-m['mean'])/m['std']
 return np.exp(-m['gamma']*cdist(Z,m['centres'],'sqeuclidean'))@m['alpha']


def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--previous',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();a.output.mkdir(parents=True,exist_ok=False)
 rows=json.loads((a.previous/'predictions.json').read_text());proto=json.loads((a.previous/'protocol.json').read_text())
 with np.load(a.previous/'frozen_features.npz',allow_pickle=False) as f:X=f['features'];y=f['labels'];train=f['training_mask'].astype(bool)
 groups=np.array([r['subject'] for r in rows]);subjects=sorted(set(groups[train]));assert len(subjects)==5 and set(groups[train]).isdisjoint(groups[~train]);assert np.array_equal(y,[int(r['expected_cough']) for r in rows])
 protocol=dict(base='Frozen YAMNet mean1024D features',head='class-balanced RBF kernel ridge, binary cough',grid=dict(gamma_factor=[.1,1.,10.],penalty=[.01,.1,1.],threshold=[-.6,-.4,-.2,0.,.2,.4,.6]),selection='LOSO participant macroF1 on five original tuning subjects only; fold-specific normalization; tie fewer FP',source_protocol=proto,features_sha256=hashlib.sha256((a.previous/'frozen_features.npz').read_bytes()).hexdigest(),limitations=['Old comparison set has been exposed before; not independent acceptance','Kernel scores uncalibrated, not cough probabilities','No actual-mic acceptance or clinical validation'])
 (a.output/'protocol.json').write_text(json.dumps(protocol,indent=2));started=time.monotonic();trials=[]
 for gamma in protocol['grid']['gamma_factor']:
  for penalty in protocol['grid']['penalty']:
   oof=np.full(len(y),np.nan)
   for subject in subjects:
    tr=train&(groups!=subject);va=train&(groups==subject);oof[va]=predict(X[va],fit(X[tr],y[tr],gamma,penalty))
   for threshold in protocol['grid']['threshold']:
    macro=np.mean([metrics(y[train&(groups==s)],oof[train&(groups==s)]>=threshold)['f1'] for s in subjects])
    trials.append(dict(gamma_factor=gamma,penalty=penalty,threshold=threshold,macro_f1=float(macro),**metrics(y[train],oof[train]>=threshold)))
 choice=max(trials,key=lambda r:(r['macro_f1'],-r['fp'],r['penalty'],r['threshold']))
 (a.output/'selection.json').write_text(json.dumps(dict(choice=choice,trials=trials),indent=2))
 model=fit(X[train],y[train],choice['gamma_factor'],choice['penalty']);scores=predict(X,model)
 np.savez(a.output/'yamnet_rbf_head.npz',**model,threshold=choice['threshold'],yamnet_sha256=np.asarray(proto['yamnet_sha256']))
 result=dict(state='offline_candidate_only',choice=choice,comparison_rbf=metrics(y[~train],scores[~train]>=choice['threshold']),comparison_previous=metrics(y[~train],np.array([r['candidate_score'] for r in rows])[~train]>=.5),elapsed_s=time.monotonic()-started,limitations=protocol['limitations'])
 (a.output/'results.json').write_text(json.dumps(result,indent=2));(a.output/'predictions.json').write_text(json.dumps([dict(r,rbf_score=float(s)) for r,s in zip(rows,scores)],indent=2));print(json.dumps(result,indent=2))

if __name__=='__main__':main()
