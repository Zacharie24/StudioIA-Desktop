from modules import llm


def test_large_prompt_cpu_prefill_has_bounded_time(monkeypatch):
    calls=[]
    class Response:
        def __enter__(self): return self
        def __exit__(self,*args): return False
        def raise_for_status(self): pass
        def iter_lines(self,**kwargs):
            yield '{"response":"Texte","done":true}'
    monkeypatch.setattr(llm,"_lire_config",lambda:{})
    monkeypatch.setattr(llm.requests,"post",lambda *args,**kwargs:(calls.append(kwargs) or Response()))
    assert llm._appeler_ollama_generate("x"*12000,"mistral",0.7,1400,None,720)=="Texte"
    assert 180 < calls[0]["timeout"][1] <= 600
    assert calls[0]["json"]["options"]["num_predict"]==1400


def test_timeout_still_respects_callers_limit(monkeypatch):
    calls=[]
    class Response:
        def __enter__(self): return self
        def __exit__(self,*args): return False
        def raise_for_status(self): pass
        def iter_lines(self,**kwargs): yield '{"response":"OK","done":true}'
    monkeypatch.setattr(llm,"_lire_config",lambda:{})
    monkeypatch.setattr(llm.requests,"post",lambda *a,**kw:(calls.append(kw) or Response()))
    llm._appeler_ollama_generate("x"*12000,"mistral",0.7,1400,None,120)
    assert calls[0]["timeout"][1]==120
