"""4단계: 갱신 6개 상태·계약서 작성 여부·대화 연결, AI 갱신 의사 제안(미확정), 업무 연결, 호실 통합 업무 이력."""
from datetime import date, timedelta

from sqlalchemy import select

from app import db

from test_ai import fake, jobs, ok  # noqa: F401  (fixture 재사용)
from test_intake import img, setup, upload


def conv(api, unit, body, direction='in', **k):
    return api.post('/conversations', {'unit_id': unit, 'channel': 'kakao', 'direction': direction, 'body': body, **k})['id']


def test_renewal_states_contract_and_conversation(api):
    p, u301, u302, lease = setup(api)
    today = date.today()
    api.put(f'/items/leases/{lease}', {'start_date': str(today - timedelta(days=300)), 'end_date': str(today + timedelta(days=30))})
    c = conv(api, u301, '조건 조금 맞춰 주시면 계속 살게요', topic='계약 갱신')
    other = conv(api, u302, '저는 302호예요')
    # 조건 협의 중 + 근거 대화 연결(사용자가 고른 대화)
    r = api.post('/renewals', {'lease_id': lease, 'intent': 'negotiating', 'stage': 'negotiating', 'contact_date': str(today),
                               'proposed_rent': 430000, 'conversation_id': c, 'note': '월세 2만원 인하 요청'})['id']
    api.post('/renewals', {'lease_id': lease, 'intent': 'thinking', 'stage': 'open', 'conversation_id': other}, status=400)  # 다른 호실
    # 갱신 완료는 직접 기록할 수 없음(갱신 계약 확정으로만)
    api.post('/renewals', {'lease_id': lease, 'intent': 'renewed', 'stage': 'agreed'}, status=400)
    linked = api.get(f'/links?type=renewal&id={r}')
    assert [(x['type'], x['id'], x['removable']) for x in linked] == [('conversation', c, True)]
    # 조건 협의 중에서도 갱신 계약 확정 가능 → 갱신 완료 + 계약서 작성 여부
    new = api.post(f'/renewals/{r}/confirm', {'start_date': str(today + timedelta(days=31)), 'end_date': str(today + timedelta(days=760)),
                                              'deposit': 5000000, 'rent': 430000, 'fee': 50000, 'contract_written': True})['id']
    d = api.get('/data')
    rr = next(x for x in d['renewals'] if x['id'] == r)
    assert rr['intent'] == 'renewed' and rr['stage'] == 'closed' and rr['contract_written'] is True
    assert [e['intent'] for e in sorted(d['renewal_events'], key=lambda e: e['id']) if e['renewal_id'] == r] == ['negotiating', 'renewed']
    assert next(x for x in d['leases'] if x['id'] == new)['status'] == 'planned'


def test_ai_renewal_suggestion_is_only_a_suggestion(api, fake):
    p, u301, u302, lease = setup(api)
    c = conv(api, u301, '네 재계약 할게요. 보증금은 그대로 해주세요')
    api.post(f'/conversations/{c}/messages', {'direction': 'out', 'body': '네 알겠습니다'})
    fake.queue = [ok({'intent': 'renew', 'evidence': ['네 재계약 할게요.', '지어낸 문장'], 'proposed_deposit': '5,000,000원',
                      'proposed_rent': None, 'note': '재계약 의사 표시'})]
    s = api.post(f'/conversations/{c}/renewal-suggest')['suggestion']
    assert s['intent'] == 'renew' and s['evidence'] == ['네 재계약 할게요.'] and s['dropped_evidence'] == 1
    assert s['proposed_deposit'] == 5000000 and s['reused'] is False
    # 장부에는 아무것도 기록되지 않음
    assert api.get('/data')['renewals'] == []
    assert api.get(f'/conversations/{c}/renewal-suggest')['suggestion']['job_id'] == s['job_id']
    # 대화가 그대로면 다시 호출하지 않음
    assert api.post(f'/conversations/{c}/renewal-suggest')['suggestion']['reused'] is True and fake.queue == []
    # 형식 오류 → 실패 기록, 502
    api.post(f'/conversations/{c}/messages', {'direction': 'in', 'body': '아 그리고 날짜는 다음 주에 정해요'})
    fake.queue = [ok({'intent': 'renewed', 'evidence': [], 'note': ''})]
    r = api.c.post(f'/api/conversations/{c}/renewal-suggest')
    assert r.status_code == 502 and jobs()[-1]['status'] == 'failed' and jobs()[-1]['kind'] == 'renewal'


def test_links_and_timeline(api):
    p, u301, u302, lease = setup(api)
    today = date.today()
    api.put(f'/items/leases/{lease}', {'start_date': str(today - timedelta(days=100)), 'deposit': 5000000})
    c = conv(api, u301, '욕실 배수구가 막혔어요', topic='시설 수리')
    task = api.post('/items/tasks', {'unit_id': u301, 'title': '욕실 배수구 수리', 'kind': '수리', 'status': 'open',
                                     'due_date': str(today)})['id']
    task302 = api.post('/items/tasks', {'unit_id': u302, 'title': '302 점검', 'kind': '점검', 'status': 'open'})['id']
    # 호실 사진 등록(수집함) → 수리 업무에 연결
    b = api.post('/intake/batches', {'source': 'room', 'doc_type': 'room_photo', 'unit_id': u301})['id']
    fid = upload(api, b, img('blue'))['file_id']
    api.post(f'/intake/batches/{b}/register', {'options': {'purpose': '수리 전'}})
    for a in ({'a_type': 'conversation', 'a_id': c}, {'a_type': 'file', 'a_id': fid}):
        api.post('/links', {**a, 'b_type': 'task', 'b_id': task})
    api.post('/links', {'a_type': 'conversation', 'a_id': c, 'b_type': 'task', 'b_id': task})  # 반복해도 하나
    api.post('/links', {'a_type': 'task', 'a_id': task, 'b_type': 'conversation', 'b_id': c})  # 반대 방향도 하나
    api.post('/links', {'a_type': 'conversation', 'a_id': c, 'b_type': 'task', 'b_id': task302}, status=400)  # 다른 호실
    api.post('/links', {'a_type': 'reading', 'a_id': 1, 'b_type': 'task', 'b_id': task}, status=400)  # 직접 연결 대상 아님
    ls = api.get(f'/links?type=task&id={task}')
    assert sorted(x['type'] for x in ls) == ['conversation', 'file'] and all(x['removable'] for x in ls)
    api.c.delete(f"/api/links/{ls[0]['link_id']}")
    assert len(api.get(f'/links?type=task&id={task}')) == 1
    # 등록 때 생긴 근거 연결은 해제 불가
    with db.engine.connect() as s:
        ev = s.execute(select(db.links).where(db.links.c.role != 'manual')).mappings().first()
    if ev:
        assert api.c.delete(f"/api/links/{ev['id']}").status_code == 400
    # 통합 업무 이력: 계약·대화·업무·사진이 날짜순, 계약 미지정 기록도 기간으로 계약에 묶임
    tl = api.get(f'/units/{u301}/timeline')
    kinds = {x['kind'] for x in tl}
    assert {'lease', 'conversation', 'task', 'file'} <= kinds
    assert [x['date'] for x in tl] == sorted([x['date'] for x in tl], reverse=True)
    t = next(x for x in tl if x['kind'] == 'task')
    assert t['lease_id'] == lease and t['ref'] == ['task', task]
    assert not any(x['title'] == '302 점검' for x in tl)
    # 변경 이력에 연결 추가·해제 기록
    hist = api.get(f'/history?unit_id={u301}')
    assert any(h['summary'] == '업무 연결 해제' for h in hist)
