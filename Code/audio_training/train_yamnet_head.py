"""Frozen-YAMNet binary transfer-learning experiment on an existing ROAR manifest.
No source recordings or YAMNet weights are changed. No clinical validation.
"""
import argparse
import hashlib
import json
from pathlib import Path
import time
from zipfile import ZipFile

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit


def metrics(y, predicted):
    tp=int(np.sum((y==1)&predicted));fp=int(np.sum((y==0)&predicted))
    fn=int(np.sum((y==1)&~predicted));tn=int(np.sum((y==0)&~predicted))
    return dict(tp=tp,fp=fp,fn=fn,tn=tn,precision=tp/max(1,tp+fp),
                recall=tp/max(1,tp+fn),f1=2*tp/max(1,2*tp+fp+fn))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--stage',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();out=args.output;out.mkdir(parents=True,exist_ok=False)
    manifest_path=args.stage/'verification/yamnet_roar_split/manifest.json'
    model=args.stage/'verification/yamnet_roar_eval/yamnet.tflite'
    digest=hashlib.sha256(model.read_bytes()).hexdigest()
    assert digest=='4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf'
    rows=json.loads(manifest_path.read_text())['clips']
    train_subjects={r['subject'] for r in rows if r['split']=='tuning'}
    test_subjects={r['subject'] for r in rows if r['split']!='tuning'}
    assert train_subjects.isdisjoint(test_subjects) and len(train_subjects)==5 and len(test_subjects)==10
    protocol=dict(dataset='EPFL ROAR v1, existing 358-crop manifest',
        manifest_sha256=hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        yamnet_sha256=digest,train_subjects=sorted(train_subjects),test_subjects=sorted(test_subjects),
        candidate='frozen YAMNet reduce_mean 1024D, mean pooled over complete blocks; balanced L2 logistic head',
        feature_tensor='tower0/network/layer28/reduce_mean',block=15600,hop=7680,
        regularization=1.0,threshold=.5,baseline_threshold=.05,
        limitations=['Test set previously evaluated by earlier work, not a new untouched acceptance set',
                     'Fixed candidate; no parameter or threshold search using test labels',
                     'No actual Jetson-microphone acceptance or event-counting claim'])
    (out/'protocol.json').write_text(json.dumps(protocol,indent=2))
    from ai_edge_litert.interpreter import Interpreter
    interpreter=Interpreter(model_path=str(model),num_threads=2,experimental_preserve_all_tensors=True)
    interpreter.allocate_tensors();inp=interpreter.get_input_details()[0]
    feature=[x for x in interpreter.get_tensor_details() if x['name']==protocol['feature_tensor']]
    assert len(feature)==1 and tuple(feature[0]['shape'])==(1,1,1,1024)
    outputs=[x for x in interpreter.get_output_details() if np.prod(x['shape'])==521]
    assert len(outputs)==1
    with ZipFile(model) as z:
        maps=[z.read(n).decode().splitlines() for n in z.namelist() if n.endswith('.txt')]
    maps=[v for v in maps if len(v)==521 and 'Cough' in v];assert len(maps)==1
    cough=maps[0].index('Cough');features=[];baseline=[];started=time.monotonic()
    for i,row in enumerate(rows):
        source=args.stage/row['npz']
        assert hashlib.sha256(source.read_bytes()).hexdigest()==row['npz_sha256']
        with np.load(source,allow_pickle=False) as f:
            key='audio_int24_in_int32' if 'audio_int24_in_int32' in f else 'audio_stereo_int24_in_int32'
            audio=(f[key].astype(np.float32).mean(axis=1)/np.float32(2**23)).astype(np.float32)
            assert int(f['audio_sample_rate_hz'])==16000
        vectors=[];scores=[]
        for start in range(0,len(audio)-15600+1,7680):
            interpreter.set_tensor(inp['index'],audio[start:start+15600]);interpreter.invoke()
            vectors.append(interpreter.get_tensor(feature[0]['index']).reshape(-1).copy())
            scores.append(float(interpreter.get_tensor(outputs[0]['index']).reshape(-1)[cough]))
        assert vectors and np.isfinite(vectors).all()
        features.append(np.mean(vectors,axis=0));baseline.append(max(scores))
        if i%40==0:print('features',i,'/',len(rows),flush=True)
    X=np.asarray(features);y=np.asarray([int(r['expected_cough']) for r in rows])
    train=np.asarray([r['split']=='tuning' for r in rows]);test=~train
    mean=X[train].mean(axis=0);std=X[train].std(axis=0);std=np.maximum(std,1e-4)
    A=np.column_stack(((X-mean)/std,np.ones(len(X))))
    T=A[train];labels=y[train]
    weights=np.where(labels==1,len(labels)/(2*np.sum(labels)),len(labels)/(2*np.sum(1-labels)))
    def objective(w):
        logits=T@w
        loss=np.mean(weights*(np.logaddexp(0,logits)-labels*logits))+.5*np.dot(w[:-1],w[:-1])
        gradient=T.T@(weights*(expit(logits)-labels))/len(labels)
        gradient[:-1]+=w[:-1]
        return loss,gradient
    fit=minimize(objective,np.zeros(A.shape[1]),jac=True,method='L-BFGS-B',options={'maxiter':500})
    assert fit.success,fit.message
    probabilities=expit(A@fit.x)
    np.savez(out/'yamnet_cough_head.npz',weights=fit.x,mean=mean,std=std,
             threshold=np.float64(.5),yamnet_sha256=np.asarray(digest))
    np.savez(out/'frozen_features.npz',features=X,labels=y,training_mask=train)
    result=dict(training=metrics(y[train],probabilities[train]>=.5),
        test_candidate=metrics(y[test],probabilities[test]>=.5),
        test_baseline=metrics(y[test],np.asarray(baseline)[test]>=.05),
        elapsed_s=time.monotonic()-started,optimizer_success=bool(fit.success),
        by_sound={s:metrics(y[test&np.array([r['sound']==s for r in rows])],
                      probabilities[test&np.array([r['sound']==s for r in rows])]>=.5)
                  for s in sorted({r['sound'] for r in rows})},
        deployment='candidate only; do not deploy without comparison and actual-mic acceptance')
    (out/'results.json').write_text(json.dumps(result,indent=2))
    (out/'predictions.json').write_text(json.dumps([dict(id=r['id'],subject=r['subject'],split=r['split'],
        expected_cough=bool(y[i]),candidate_score=float(probabilities[i]),baseline_score=baseline[i])
        for i,r in enumerate(rows)],indent=2))
    print(json.dumps(result,indent=2),flush=True)

if __name__=='__main__':main()
