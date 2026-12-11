// 화면 상태와 장부 데이터 조회 도우미.
// S.D: /api/data 로 받은 기본 장부, S.cache: 화면을 열 때 따로 받는 자료(사진·대화·이력)

import { month } from './util.js';

export const S = {
  D: {},
  me: null,
  page: 'home',
  roomId: null,
  tab: 'summary',
  period: month(),
  compareIds: [],
  cache: {},
};

export const list = (k) => S.D[k] || [];
export const by = (k, id) => list(k).find((x) => x.id === Number(id));
export const unit = (id) => by('units', id);
export const lease = (id) => by('leases', id);
export const tenant = (id) => by('tenants', id);
export const owner = (id) => by('users', id)?.display_name || '—';

export function unitName(id) {
  const r = unit(id);
  return r ? `${by('properties', r.property_id)?.name || ''} ${r.number}호` : '미연결';
}
export function leaseName(id) {
  const l = lease(id);
  return l ? `${unitName(l.unit_id)} · ${tenant(l.tenant_id)?.name || ''}` : '미연결';
}
export const active = (unitId) => list('leases').find((l) => l.unit_id === unitId && l.status === 'active');
export const amount = (l) => l?.agreed_total ?? (l?.rent != null && l?.fee != null ? l.rent + l.fee : null);
export const paid = (chargeId) =>
  list('allocations')
    .filter((a) => a.charge_id === chargeId)
    .reduce((s, a) => s + a.amount, 0);
export const allocated = (txId) =>
  list('allocations')
    .filter((a) => a.transaction_id === txId)
    .reduce((s, a) => s + a.amount, 0);
export const balance = (c) => c.amount - paid(c.id);

// 사용자 정의 선택지 (사진 분류·촬영 목적·대화 주제)
export const optionValues = (kind) =>
  list('options')
    .filter((o) => o.kind === kind && o.active)
    .map((o) => o.value);

// 따로 받는 자료의 캐시 (cache key → 값)
export const cached = (key) => S.cache[key];
export function clearCache() {
  S.cache = {};
}
