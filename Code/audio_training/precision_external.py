"""Frozen-gate ESC50 fold5 check; do not tune settings from these results."""
import json
from pathlib import Path
from math import gcd
import numpy as np
from scipy.io import wavfile
from scipy.signal import resample_poly
from ai_edge_litert.interpreter import Interpreter
from precision_train import metric
import csv,argparse


def main():
 parser=argparse.ArgumentParser();parser.add_argument('--experiment',type=Path);args=parser.parse_args()
 root=Path('/mnt/ssd/vitalmind');cache=Path((root/'runtime/audio_precision_output.txt').read_text().strip());fit=args.experiment or Path((root/'runtime/audio_precision_fit_output.txt').read_text().strip());choice=json.loads((fit/'selection.json').read_text())['choice'];assert choice['kind'] in ('gate','dominance')
 labels=json.loads((cache/'protocol.json').read_text())['labels'];c=labels.index('Cough');t=labels.index('Throat clearing')
 m=Interpreter(model_path=str(root/'models/audio/yamnet.tflite'),num_threads=2,experimental_preserve_all_tensors=True);m.allocate_tensors();inp=m.get_input_details()[0];out=[x for x in m.get_output_details() if np.prod(x['shape'])==521][0];emb=[x for x in m.get_tensor_details() if x['name']=='tower0/network/layer28/reduce_mean'][0]
 esc=root/'training_data/health_sounds/ESC-50';meta=list(csv.DictReader((esc/'meta/esc50.csv').open()));neg=json.loads((cache/'esc_rows.json').read_text())
 with np.load(cache/'esc_blocks.npz',allow_pickle=False) as d:S=d['scores'];E=d['embeddings'];idx=d['clip_index']
 with np.load(root/'models/audio/yamnet_cough_head.npz',allow_pickle=False) as f:W=f['weights'];mean=f['mean'];std=f['std'];old_threshold=float(f['threshold'])
 from scipy.special import expit
 def gate_score(scores):
  throat_ratio=choice.get('throat_ratio',choice['ratio']);keep=scores[:,c]>=throat_ratio*scores[:,t]
  if choice['kind']=='dominance':
   other=np.ones(521,bool);other[c]=False;keep&=scores[:,c]>=choice['ratio']*np.max(scores[:,other],axis=1)
  return float(np.max(np.where(keep,scores[:,c],0)))
 results=[]
 for i,row in enumerate(neg):
  if row['fold']!='5':continue
  scores=S[idx==i];vectors=E[idx==i];gate=gate_score(scores)
  old=float(expit(np.r_[(vectors.mean(0)-mean)/std,1]@W));results.append(dict(file=row['filename'],label=False,gate_score=gate,old_score=old,category=row['category']))
 for row in meta:
  if row['fold']!='5' or row['category']!='coughing':continue
  rate,raw=wavfile.read(esc/'audio'/row['filename']);audio=raw.astype(np.float32)/np.float32(2**(raw.dtype.itemsize*8-1));g=gcd(rate,16000);audio=resample_poly(audio,16000//g,rate//g).astype(np.float32)
  scores=[];vectors=[]
  for j in range(0,len(audio)-15600+1,7680):
   m.set_tensor(inp['index'],audio[j:j+15600]);m.invoke();scores.append(m.get_tensor(out['index']).reshape(-1).copy());vectors.append(m.get_tensor(emb['index']).reshape(-1).copy())
  scores=np.asarray(scores);vectors=np.asarray(vectors);gate=gate_score(scores);old=float(expit(np.r_[(vectors.mean(0)-mean)/std,1]@W));results.append(dict(file=row['filename'],label=True,gate_score=gate,old_score=old,category='coughing'))
 y=np.array([int(r['label']) for r in results]);report=dict(dataset='ESC50 original source-separated fold5:8 cough,392 negative clips',gate_settings=choice,gate=metric(y,np.array([r['gate_score']>=choice['threshold'] for r in results])),previous_linear=metric(y,np.array([r['old_score']>=old_threshold for r in results])),scope='Fixed candidate, no tuning on fold5; artificial low cough prevalence, not real microphone/continuous alarm performance')
 (fit/'external_fold5.json').write_text(json.dumps(report,indent=2));(fit/'external_fold5_predictions.json').write_text(json.dumps(results,indent=2));print(json.dumps(report,indent=2))

if __name__=='__main__':main()
