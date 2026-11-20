from pathlib import Path
import subprocess,json,os
r=Path('/mnt/ssd/vitalmind')
env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',TMPDIR=str(r/'runtime/tmp'),XDG_CACHE_HOME=str(r/'runtime/cache'),CUDA_CACHE_PATH=str(r/'runtime/cuda'))
summary={}
for case in ['all_missing','context_and_trend','missing_spo2','audio_pending']:
    log=r/'evidence'/('model_'+case+'.log')
    with log.open('w') as f:
        rc=subprocess.run([str(r/'.venv/bin/python'),'-B','run_review.py','--input','ai_v1/examples/'+case+'.json','--max-attempts','1','--timeout','180','--output-dir','results/model_baseline/'+case],cwd=r,env=env,stdout=f,stderr=subprocess.STDOUT).returncode
    summary[case]={'exit_code':rc,'log':str(log.relative_to(r))}
    (r/'evidence/model_evaluation_summary.json').write_text(json.dumps(summary,indent=2))
    with (r/'JETSON_IMPLEMENTATION_STATUS.md').open('a') as f:
        f.write('- Actual model case '+case+': exit '+str(rc)+' (0=targeted checks pass, 1=failed response, 2=input/environment error). See '+str(log.relative_to(r))+'. Manual evidence review still required.\n')
print('MODEL_EVALUATION_COMPLETE',flush=True)
