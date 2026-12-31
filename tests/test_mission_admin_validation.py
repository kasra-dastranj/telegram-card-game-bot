"""Browser-generated mission definitions and actionable publication errors."""
import copy
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from systems import objectives
from tests.test_mission_board import scene, HEADERS


def browser_draft(client, endpoint):
    data=client.get(endpoint,headers=HEADERS).get_json()['catalog']
    key=uuid.uuid4().hex
    kind='achievement' if 'achievement' in endpoint else 'mission'
    stamp=lambda value:value.isoformat(timespec='milliseconds').replace('+00:00','Z')
    now=datetime.now(timezone.utc)
    definition={'id':key,'kind':kind,'title':'Browser draft','start':stamp(now-timedelta(hours=1)),
        'end':None if kind=='achievement' else stamp(now+timedelta(days=2)),
        'repeat':{'kind':'once'},'combine':'all',
        'goals':[{'event':'match','target':10,'count':'total','allow_friendly':False,'filters':{'result':['win']}}],
        'rewards':[{'kind':'xp','amount':0},{'kind':'coins','amount':0}]}
    data['missions'].append({'id':key,'description':'','status':'draft','version':0,'definition':definition})
    if kind=='achievement':data['badges'][key]={'title':'','emoji':'🏅','filename':None,'revision':0}
    return data,key


@pytest.mark.parametrize('endpoint',['/api/mission-admin','/api/achievement-admin'])
def test_browser_utc_dates_save_publish_and_reload_on_python39(scene,monkeypatch,endpoint):
    _,client=scene
    data,key=browser_draft(client,endpoint)
    class Python39DateTime(datetime):
        @classmethod
        def fromisoformat(cls,value):
            if value.endswith('Z'):raise ValueError('Python 3.9 rejects Z')
            return super().fromisoformat(value)
    monkeypatch.setattr(objectives,'datetime',Python39DateTime)
    response=client.put(endpoint,headers=HEADERS,json=data)
    assert response.status_code==200,response.get_json()
    revision=response.get_json()['catalog']['revision']
    published=client.post(endpoint,headers=HEADERS,json={'id':key,'revision':revision})
    assert published.status_code==200,published.get_json()
    missions=client.get(endpoint,headers=HEADERS).get_json()['catalog']['missions']
    item=next(mission for mission in missions if mission['id']==key)
    draft=next(mission for mission in data['missions'] if mission['id']==key)
    assert item['status']=='active' and item['version']==1
    assert item['definition']['start']==draft['definition']['start']
    assert item['definition']['rewards']==[{'kind':'xp','amount':0},{'kind':'coins','amount':0}]


@pytest.mark.parametrize('change,expected',[
    ({'start':'not-a-date'},'تاریخ شروع یا پایان'),
    ({'start':None},'زمان شروع'),
    ({'start':'2026-12-18T12:00:00'},'منطقهٔ زمانی'),
    ({'start':'2026-12-18T12:00:00Z','end':'2026-12-17T12:00:00Z'},'پایان باید بعد'),
    ({'title':''},'نام مأموریت یا اچیومنت'),
    ({'goals':[]},'حداقل یک هدف'),
    ({'goals':[{'event':'match','target':0,'count':'total','allow_friendly':False,'filters':{}}]},'تعداد هدف'),
    ({'goals':[{'event':'match','target':1,'count':'total','allow_friendly':False,'filters':{'mode':[]}}]},'شرط هدف نباید خالی'),
    ({'repeat':{'kind':'days','days':0}},'فاصلهٔ تکرار'),
    ({'rewards':[{'kind':'coins','amount':None}]},'مقدار هر جایزه'),
    ({'rewards':[{'kind':'cosmetic','amount':1,'item':'gold','duplicate_coins':-1}]},'سکهٔ جایگزین'),
    ({'rewards':[{'kind':'card','amount':1,'item':'','rarity':'normal'}]},'آیتم جایزه انتخاب نشده'),
    ({'rewards':[{'kind':'card','amount':1,'item':'rare','rarity':'rare'}]},'Rare فعلاً مجاز نیست'),
])
def test_admin_errors_identify_bad_input_without_saving_partial_catalog(scene,change,expected):
    _,client=scene
    data,_=browser_draft(client,'/api/mission-admin')
    data['missions'][0]['definition'].update(copy.deepcopy(change))
    response=client.put('/api/mission-admin',headers=HEADERS,json=data)
    assert response.status_code==400
    assert expected in response.get_json()['error']
    assert client.get('/api/mission-admin',headers=HEADERS).get_json()['catalog']['missions']==[]


def test_timestamp_offsets_keep_the_same_instant_and_naive_time_is_rejected():
    assert objectives.moment('2026-12-18T15:30:00+03:30')==objectives.moment('2026-12-18T12:00:00.000Z')
    with pytest.raises(ValueError,match='objective_timezone_required'):
        objectives.moment('2026-12-18T12:00:00')
