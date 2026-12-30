"""Explicit public-page evidence, independent excerpts and conservative AI answers."""
import re
from browser_workspace import browse,validate_url
from hive import HiveError

STOP=set('a an the from according to what which is are was were how who of for in on and or with only answer word words one single sentence sentences respond reply return output exactly please give does do this that'.split())

def excerpts(question,text):
    keywords=set(re.findall(r'[a-z0-9]+',question.lower()))-STOP
    if not keywords:return []
    parts=re.split(r'(?<=[.!?])\s+|\n+',text[:24000]);ranked=[]
    for index,part in enumerate(parts):
        p=' '.join(part.split())
        words=set(re.findall(r'[a-z0-9]+',p.lower())); common=keywords & words
        if common and 5<=len(p)<=500:ranked.append((len(common),-index,p))
    return [p for _,_,p in sorted(ranked,reverse=True)[:3]]


def reference_answer(task, *, fetch=browse, model=None):
    if '\nURL: ' not in task:raise HiveError('Reference requires explicitly selected URL')
    question,url=task.rsplit('\nURL: ',1);url=validate_url(url.strip())
    observed=fetch(url,engine='text'); selected=excerpts(question,observed.get('text',''))
    if not selected:return {'answer':f'No matching passage found in this source.\nSource: {url}', 'quality':'provisional'}
    # Model cannot browse additional URLs or alter the selected evidence. The
    # exact excerpt is shown even if the model guesses or times out.
    try:
        if model is None:
            from ark import answer
            from resource_scheduler import managed_model_session
            with managed_model_session(approved=True):
                model_answer=answer('Answer using the supplied source only. If insufficient, say unavailable. '+question,external_context={'source':url,'excerpts':selected})
        else:model_answer=model(question,selected)
    except Exception:model_answer='No model answer returned.'
    # For short answers, require the complete token/phrase in the top evidence.
    # This is a lexical support check, NOT semantic validation or truth proof.
    candidate=strip_answer(model_answer); supported=bool(candidate and re.search(r'(?<!\w)'+re.escape(candidate)+r'(?!\w)',selected[0],re.I))
    prefix=(f'Model answer (literal source match, not independent proof): {candidate}' if supported else 'Model answer not independently supported. Best matching source passage: '+selected[0])
    return {'answer':prefix+'\nSource: '+url+'\nEvidence:\n'+'\n'.join(selected),'quality':'provisional'}


def strip_answer(value):
    if not isinstance(value,str):return ''
    value=value.strip().strip('"\'`.* ')
    return value if 1<=len(value)<=100 and len(value.split())<=8 and '\n' not in value else ''
