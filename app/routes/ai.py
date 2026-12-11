"""AI 설정·사용량·연결 테스트·작업 다시 시도."""
from fastapi import APIRouter, Depends
from sqlalchemy import select, update

from ..core import auth, conn, fail, one, record
from ..db import ai_jobs, now
from ..services import ai, gemini
from ..services.gemini import AIError

router = APIRouter()


@router.get('/api/ai/status')
def status(s=Depends(conn), u=Depends(auth)):
    st = ai.status(s)
    st['recent'] = [
        dict(r) for r in s.execute(
            select(ai_jobs.c.id, ai_jobs.c.kind, ai_jobs.c.status, ai_jobs.c.model, ai_jobs.c.error, ai_jobs.c.attempts,
                   ai_jobs.c.input_tokens, ai_jobs.c.output_tokens, ai_jobs.c.cost_usd_micro, ai_jobs.c.created_at)
            .order_by(ai_jobs.c.id.desc()).limit(20)
        ).mappings()
    ]
    return st


@router.post('/api/ai/test')
def test(s=Depends(conn), u=Depends(auth)):
    """짧은 텍스트 한 번으로 키·모델 이름을 확인한다(사용량에 포함)."""
    ai.ensure_available(s, fail)
    base = dict(kind='test', provider='gemini', model=gemini.settings()['model'], prompt_version='test', user_id=u['id'],
                started_at=now(), attempts=1)
    try:
        text, raw, usage = gemini.generate([{'text': '연결 확인입니다. "OK" 한 단어로만 답하세요.'}], timeout=30)
    except AIError as e:
        s.execute(ai_jobs.insert().values(**base, status='failed', error=str(e)[:2000], finished_at=now()))
        s.commit()
        fail(str(e), 502)
    s.execute(ai_jobs.insert().values(**base, status='done', result={'text': text[:200]}, input_tokens=usage['input_tokens'],
                                      output_tokens=usage['output_tokens'], cost_usd_micro=gemini.cost_micro(usage),
                                      finished_at=now()))
    return {'ok': True, 'model': base['model'], 'reply': text[:200]}


@router.post('/api/ai/jobs/{id}/retry')
def retry(id: int, s=Depends(conn), u=Depends(auth)):
    j = one(s, ai_jobs, id, True)
    if j['status'] != 'failed' or j['kind'] != 'conversation':
        fail('실패한 글자 추출 작업만 다시 시도할 수 있습니다.')
    ai.ensure_available(s, fail)
    s.execute(update(ai_jobs).where(ai_jobs.c.id == id).values(status='queued', error='', model=gemini.settings()['model'],
                                                                 updated_at=now()))
    if j['batch_id']:
        ai.refresh_batch(s, j['batch_id'])
    record(s, u, 'ai_jobs', id, 'retry', 'AI 글자 추출 다시 시도')
    s.commit()
    ai.WORKER.wake()
    return {'ok': True}
