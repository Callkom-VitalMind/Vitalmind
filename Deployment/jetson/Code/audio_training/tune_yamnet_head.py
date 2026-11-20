"""Participant-grouped tuning of a frozen-YAMNet cough head, using cached features.
Only the original five tuning participants select regularization and threshold.
The previously exposed ten-participant comparison set is never used for selection.
"""
import argparse
import hashlib
import json
from pathlib import Path
import time
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit


def metrics(y, pred):
    tp=int(np.sum((y==1)&pred));fp=int(np.sum((y==0)&pred))
    fn=int(np.sum((y==1)&~pred));tn=int(np.sum((y==0)&~pred))
    return dict(tp=tp,fp=fp,fn=fn,tn=tn,precision=tp/max(1,tp+fp),
                recall=tp/max(1,tp+fn),f1=2*tp/max(1,2*tp+fp+fn))


def fit_head(X,y,regularization):
    if len(np.unique(y))!=2:raise ValueError('Every fit needs cough and non-cough')
    mean=X.mean(0);std=np.maximum(X.std(0),1e-4)
    A=np.column_stack(((X-mean)/std,np.ones(len(X))))
    weights=np.where(y==1,len(y)/(2*sum(y)),len(y)/(2*sum(1-y)))
    def objective(w):
        z=A@w
        grad=A.T@(weights*(expit(z)-y))/len(y)
        grad[:-1]+=regularization*w[:-1]
        return np.mean(weights*(np.logaddexp(0,z)-y*z))+.5*regularization*np.dot(w[:-1],w[:-1]),grad
    result=minimize(objective,np.zeros(A.shape[1]),jac=True,method='L-BFGS-B',options={'maxiter':1000})
    if not result.success:raise RuntimeError(str(result.message))
    return result.x,mean,std


def predict(X,fit):
    w,mean,std=fit
    return expit(np.column_stack(((X-mean)/std,np.ones(len(X))))@w)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--previous',required=True,type=Path)
    p.add_argument('--output',required=True,type=Path)
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=False);out=args.output
    previous=args.previous
    rows=json.loads((previous/'predictions.json').read_text())
    source_protocol=json.loads((previous/'protocol.json').read_text())
    with np.load(previous/'frozen_features.npz',allow_pickle=False) as data:
        X=data['features'];y=data['labels'];train=data['training_mask'].astype(bool)
    groups=np.array([r['subject'] for r in rows]);assert len(X)==len(rows)==len(y)
    assert np.array_equal(y,np.array([int(r['expected_cough']) for r in rows]))
    assert np.array_equal(train,np.array([r['split']=='tuning' for r in rows]))
    subjects=sorted(set(groups[train]));assert len(subjects)==5
    assert set(groups[train]).isdisjoint(groups[~train])
    lambdas=[.001,.01,.1,1.,10.,100.];thresholds=np.round(np.arange(.1,.901,.05),2)
    protocol=dict(task='binary cough clip classification',base='frozen YAMNet',
        original_protocol=source_protocol,features_sha256=hashlib.sha256((previous/'frozen_features.npz').read_bytes()).hexdigest(),
        selection='Leave-one-participant-out on five original tuning participants only; fold-specific normalization',
        lambdas=lambdas,thresholds=thresholds.tolist(),
        selection_metric='participant-macro F1; ties: fewer false positives, stronger regularization, higher threshold',
        limitations=['Comparison set previously exposed in prior experiments, not a new acceptance set',
                     'Selection cross-validation score is not an unbiased final accuracy estimate',
                     'No device-specific acceptance, cough event counting or clinical validation',
                     'No additional datasets or recordings downloaded'])
    (out/'protocol.json').write_text(json.dumps(protocol,indent=2))
    started=time.monotonic();trials=[];all_oof={}
    for regularization in lambdas:
        oof=np.full(len(X),np.nan)
        for held_subject in subjects:
            fit_mask=train&(groups!=held_subject);val_mask=train&(groups==held_subject)
            fit=fit_head(X[fit_mask],y[fit_mask],regularization)
            oof[val_mask]=predict(X[val_mask],fit)
        assert np.isfinite(oof[train]).all()
        all_oof[regularization]=oof
        for threshold in thresholds:
            per_subject=[metrics(y[train&(groups==s)],oof[train&(groups==s)]>=threshold)['f1'] for s in subjects]
            values=metrics(y[train],oof[train]>=threshold)
            trials.append(dict(regularization=regularization,threshold=float(threshold),participant_macro_f1=float(np.mean(per_subject)),**values))
        print('Completed grouped CV regularization',regularization,flush=True)
    chosen=max(trials,key=lambda r:(r['participant_macro_f1'],-r['fp'],r['regularization'],r['threshold']))
    (out/'selection.json').write_text(json.dumps(dict(chosen=chosen,trials=trials),indent=2))
    # Fit only after freezing selection. The comparison rows do not enter fitting.
    fit=fit_head(X[train],y[train],chosen['regularization']);scores=predict(X,fit)
    w,mean,std=fit
    np.savez(out/'yamnet_cough_head.npz',weights=w,mean=mean,std=std,
             threshold=chosen['threshold'],yamnet_sha256=np.asarray(source_protocol['yamnet_sha256']))
    baseline=np.array([r['baseline_score'] for r in rows])
    earlier=np.array([r['candidate_score'] for r in rows])
    result=dict(state='trained_candidate_not_live',selection=chosen,
        comparison_tuned=metrics(y[~train],scores[~train]>=chosen['threshold']),
        comparison_previous_head=metrics(y[~train],earlier[~train]>=.5),
        comparison_original_yamnet=metrics(y[~train],baseline[~train]>=.05),
        elapsed_s=time.monotonic()-started,
        limitations=protocol['limitations'])
    (out/'results.json').write_text(json.dumps(result,indent=2))
    (out/'predictions.json').write_text(json.dumps([dict(r,tuned_score=float(s)) for r,s in zip(rows,scores)],indent=2))
    print(json.dumps(result,indent=2),flush=True)

if __name__=='__main__':main()
