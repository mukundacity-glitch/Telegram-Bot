import pytest
from types import SimpleNamespace
from vortex.thu_ball_box import FIELDS, RequiredInput, _rank

s=SimpleNamespace(name=lambda p:str(p['id']),team_code=lambda p:5,photo_code=lambda p:p['id'])
def entry(i,a,b,mins=270):
    return ({'id':i,'element_type':3},{'minutes':mins,**dict(zip(FIELDS,[a,0,0,b]))})

def test_real_box_touches_and_tie_percentiles():
    rows=_rank(s,[entry(1,5,15),entry(2,5,5),entry(3,2,10),entry(4,99,99,219)])
    assert [r['id'] for r in rows]==[1,2,3]
    assert (rows[0]['x'],rows[0]['y'],rows[0]['box'])==(75,100,5)
    assert rows[1]['x']==75 and rows[2]['y']==50

def test_incomplete_metrics_not_zero_filled():
    p,v=entry(1,3,5)
    with pytest.raises(RequiredInput):_rank(s,[(p,v|{'incomplete_metrics':True}),entry(2,2,3)])


def test_native_portrait_number_and_limit(tmp_path,monkeypatch):
    from PIL import Image
    from vortex import thu_ball_box as module
    asset=Image.new('RGBA',(26,38),'navy')
    monkeypatch.setattr(module,'_media',lambda *args:asset)
    monkeypatch.setattr(module,'_official_portrait',lambda *args:asset)
    rows=_rank(s,[entry(i,i,10-i) for i in range(1,9)])
    path=module.render({'facts':{'through':14,'rows':rows}},None,tmp_path/'proof.png',session=object())
    assert path.stat().st_size<=8_000_000
    with Image.open(path) as im:
        assert im.size==(4320,7680) and im.info['vortex_graphic_number']=='18/32'
        im.verify()
