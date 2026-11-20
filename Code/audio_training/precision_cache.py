"""Prepare private block-level YAMNet evidence from real ROAR/ESC50 audio.
No fitting or evaluation decisions here. Never commit the output cache.
"""
import argparse,csv,hashlib,json,time
from pathlib import Path
from zipfile import ZipFile
import numpy as np
from scipy.io import wavfile
from scipy.signal import resample_poly
from math import gcd


def main():
 p=argparse.ArgumentParser();p.add_argument('--stage',type=Path,required=True);p.add_argument('--project',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
 out=a.output;out.mkdir(parents=True,exist_ok=False);start=time.monotonic()
 manifest=a.stage/'verification/yamnet_roar_split/manifest.json';rows=json.loads(manifest.read_text())['clips'];train_subjects=sorted({r['subject'] for r in rows if r['split']=='tuning'})
 model=a.project/'models/audio/yamnet.tflite';assert hashlib.sha256(model.read_bytes()).hexdigest()=='4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf'
 from ai_edge_litert.interpreter import Interpreter
 m=Interpreter(model_path=str(model),num_threads=2,experimental_preserve_all_tensors=True);m.allocate_tensors();inp=m.get_input_details()[0];op=[x for x in m.get_output_details() if np.prod(x['shape'])==521][0];emb=[x for x in m.get_tensor_details() if x['name']=='tower0/network/layer28/reduce_mean'][0]
 with ZipFile(model) as z:labels=[z.read(n).decode().splitlines() for n in z.namelist() if n.endswith('.txt')]
 labels=[v for v in labels if len(v)==521][0]
 (out/'protocol.json').write_text(json.dumps(dict(dataset=['EPFL ROAR v1 original full training recordings and frozen358 clip manifest','ESC50 original folds, no new download'],train_subjects=train_subjects,block_frames=15600,hop_frames=7680,annotation='positive overlap>=0.10s; negative no overlap; ambiguous partial-overlap blocks excluded',esc50='non-cough clips, folds1-3 training negatives;4 validation;5 comparison; coughing excluded from block-negative training',manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),labels=labels),indent=2))
 def infer(audio):
  vectors=[];scores=[]
  for i in range(0,len(audio)-15600+1,7680):
   if time.monotonic()-start>900:raise TimeoutError('Extraction budget900s reached')
   m.set_tensor(inp['index'],np.asarray(audio[i:i+15600],np.float32));m.invoke();vectors.append(m.get_tensor(emb['index']).reshape(-1).copy());scores.append(m.get_tensor(op['index']).reshape(-1).copy())
  return np.array(vectors,np.float32),np.array(scores,np.float32)
 # Exact previously defined clips; keep all blocks rather than averaging away brief coughs.
 all_e=[];all_s=[];clip_index=[]
 for i,r in enumerate(rows):
  source=a.stage/r['npz'];assert hashlib.sha256(source.read_bytes()).hexdigest()==r['npz_sha256']
  with np.load(source,allow_pickle=False) as f:
   k='audio_int24_in_int32' if 'audio_int24_in_int32' in f else 'audio_stereo_int24_in_int32';audio=f[k].astype(np.float32).mean(axis=1)/np.float32(2**23)
  E,S=infer(audio);all_e.extend(E);all_s.extend(S);clip_index.extend([i]*len(E))
  if i%100==0:print('ROAR clip cache',i,flush=True)
 np.savez_compressed(out/'roar_clips.npz',embeddings=all_e,scores=all_s,clip_index=clip_index)
 (out/'roar_rows.json').write_text(json.dumps(rows,indent=2))
 # Full recordings only from the five training participants. Never expand comparison training.
 seen=set();Eall=[];Sall=[];ys=[];groups=[]
 for r in rows:
  if r['subject'] not in train_subjects or r['source_member'] in seen:continue
  seen.add(r['source_member']);source=a.stage/'verification/yamnet_roar_split/members'/r['source_member'];assert hashlib.sha256(source.read_bytes()).hexdigest()==r['source_sha256']
  rate,raw=wavfile.read(source);assert rate==16000 and raw.dtype==np.int32
  audio=raw.astype(np.float32)/np.float32(2**31);E,S=infer(audio)
  events=[]
  if r.get('annotation_member'):
   ann=json.loads((a.stage/'verification/yamnet_roar_split/members'/r['annotation_member']).read_text());events=list(zip(ann['start_times'],ann['end_times']))
  for j in range(len(E)):
   begin=j*7680/16000;end=begin+.975
   overlap=sum(max(0,min(end,b)-max(begin,a)) for a,b in events)
   if 0<overlap<.10:continue
   Eall.append(E[j]);Sall.append(S[j]);ys.append(int(overlap>=.10));groups.append(r['subject'])
 print('Annotated ROAR train blocks',len(ys),'positive',sum(ys),flush=True)
 np.savez_compressed(out/'roar_train_blocks.npz',embeddings=Eall,scores=Sall,y=ys,groups=np.array(groups))
 # ESC50 negatives augment hard environmental confounders, retaining official source folds.
 esc=a.project/'training_data/health_sounds/ESC-50';esc_rows=list(csv.DictReader((esc/'meta/esc50.csv').open()))
 EE=[];SS=[];indices=[];kept=[]
 for r in esc_rows:
  if r['category']=='coughing':continue
  rate,raw=wavfile.read(esc/'audio'/r['filename']);audio=raw.astype(np.float32)/np.float32(2**(raw.dtype.itemsize*8-1))
  if audio.ndim>1:audio=audio.mean(1)
  g=gcd(rate,16000);audio=resample_poly(audio,16000//g,rate//g).astype(np.float32)
  E,S=infer(audio);idx=len(kept);kept.append(r);EE.extend(E);SS.extend(S);indices.extend([idx]*len(E))
  if len(kept)%250==0:print('ESC50 negative clips',len(kept),flush=True)
 np.savez_compressed(out/'esc_blocks.npz',embeddings=EE,scores=SS,clip_index=indices)
 (out/'esc_rows.json').write_text(json.dumps(kept,indent=2));(out/'READY.json').write_text(json.dumps(dict(elapsed_s=time.monotonic()-start,roar_clip_blocks=len(all_e),roar_training_blocks=len(ys),esc_clips=len(kept),esc_blocks=len(EE))))
 print('Extraction complete',time.monotonic()-start,flush=True)

if __name__=='__main__':main()
