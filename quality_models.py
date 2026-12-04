"""The assistant only discovers and accepts installed, local Ollama models."""
from functools import partial

from ollama_runtime import RuntimeErrorLocal, call, discover
from quality_review import URL

MIN_CONTEXT=2048


def local_request(path,data=None,timeout=2):return call(URL,path,data,timeout)


def suitability(tag,show=None):
    show=show or {}; name=tag['name']; caps=show.get('capabilities',tag.get('capabilities',[])); details=tag.get('details',{})
    info=show.get('model_info',{}); cfg=details.get('context_length') or max((v for k,v in info.items() if k.endswith('.context_length') and type(v) is int),default=0)
    if 'cloud' in name.lower() or ':remote' in name.lower() or any(o.get(k) for o in (tag,show,details) for k in ('remote_model','remote_host')):
        return 'Extern ausgeführte Modelle sind nicht zulässig.',cfg
    if caps and 'completion' not in caps:return 'Kein Textgenerierungsmodell.',cfg
    if cfg and cfg<MIN_CONTEXT:return f'Kontext zu klein: mindestens {MIN_CONTEXT} Tokens erforderlich.',cfg
    if not tag.get('digest') or not tag.get('size'):return 'Keine lokal installierten Modellgewichte erkannt.',cfg
    return None,cfg


def model_choices(tags):
    result=[]
    for t in tags:
        if not isinstance(t,dict) or not isinstance(t.get('name'),str):continue
        reason,context=suitability(t)
        result.append(dict(name=t['name'],size=t.get('size'),capabilities=t.get('capabilities',[]),reason=reason,context=context))
    return result


def require_model(tags,name,digest=None):
    tag=next((t for t in tags if isinstance(t,dict) and t.get('name')==name),None)
    if not tag:raise RuntimeErrorLocal('model',f'„{name}“ ist nicht lokal installiert. Bitte ein installiertes Modell wählen oder das fehlende Modell installieren.')
    reason,_=suitability(tag)
    if reason:raise RuntimeErrorLocal('model',reason)
    if digest and digest!=tag['digest']:
        raise RuntimeErrorLocal('model','Die installierte Modellversion hat sich geändert und passt nicht zum Checkpoint. Bitte eine neue Prüfung starten.')
    return tag


def models():
    try:
        service=discover()
        if service['state']!='ready':return dict(reachable=False,models=[])
        return dict(reachable=True, models=model_choices(service['tags']))
    except (OSError,ValueError,KeyError):return dict(reachable=False,models=[])


def check_model(name,factory,expected=None,endpoint=URL):
    request=local_request if endpoint==URL else partial(call,endpoint)
    tag=require_model(request('/api/tags')['models'],name,expected)
    reason,ctx=suitability(tag,request('/api/show',{'model':name},timeout=20))
    if reason:raise ValueError(reason)
    if not ctx:raise ValueError('Kontextlänge des Modells konnte nicht verifiziert werden.')
    model=factory(name)
    if model.digest!=tag['digest'] or expected and expected!=model.digest:
        raise ValueError('Das lokale Modell hat sich geändert. Starte eine neue Prüfung.')
    try:
        model.infer_one(dict(party='Test-Supermarkt',memo='Synthetischer Funktionstest',cents=-1250,day='2026-01-20',account='Test',direction='aus'))
    except (ValueError,OSError,TypeError,KeyError) as exc:
        if isinstance(exc,RuntimeErrorLocal):raise
        raise RuntimeErrorLocal('model','Das Modell hat den lokalen Test für strukturierte JSON-Ausgabe nicht bestanden. Bitte ein anderes Modell wählen.') from exc
    return model
