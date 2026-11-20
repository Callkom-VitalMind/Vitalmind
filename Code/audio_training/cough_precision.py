"""Offline postprocessor for the precision-focused frozen-YAMNet candidate.
Input: complete-block521-class scores. Not cough counting or live alarm logic.
"""
import numpy as np

BASE_SHA256='4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf'


def score_blocks(scores,labels,model_sha256):
    if model_sha256!=BASE_SHA256:
        raise ValueError('Unverified YAMNet artifact; revalidate before using these settings')
    values=np.asarray(scores,dtype=np.float64)
    if values.ndim!=2 or values.shape[1]!=521 or len(labels)!=521:
        raise ValueError('Expected complete-block scores with521 labelled classes')
    if not np.isfinite(values).all() or np.any(values<0) or np.any(values>1):
        raise ValueError('Invalid class scores')
    if not len(values):return dict(status='not_run',cough_flag=None,reason='No complete audio block')
    cough=labels.index('Cough');throat=labels.index('Throat clearing')
    other=np.ones(521,bool);other[cough]=False
    qualified=(values[:,cough]>=2*values[:,throat])&(values[:,cough]>=.25*np.max(values[:,other],axis=1))
    score=float(np.max(np.where(qualified,values[:,cough],0)))
    return dict(status='scored',cough_flag=score>=.05,max_qualified_cough_score=score,
                scored_blocks=len(values),threshold=.05,score_is_calibrated_probability=False,
                cough_event_count=None,validation_scope='Offline candidate; actual-microphone acceptance pending')
