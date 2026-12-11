// 호실 공과금·계량기와 검침 이력

import { list } from '../store.js';
import { btn, card, empty, row } from '../ui.js';
import { lab } from '../util.js';
import { addRoomTab } from './rooms.js';

function utilityTab(unitId) {
  const body =
    list('utilities')
      .filter((x) => x.unit_id === unitId)
      .map((u) => {
        const period = u.ended_on ? ` · ${u.started_on || '?'} ~ ${u.ended_on} (종료)` : '';
        const head = row(
          lab(u.kind),
          `고객번호 ${u.customer_no || '미등록'} · 계량기 ${u.meter_no || '미등록'} · ${u.provider}${u.payer_name ? ' · 명의 ' + u.payer_name : ''}${period}`,
          btn('수정', 'edit:utilities:' + u.id) +
            btn('검침 추가', 'reading:' + u.id) +
            (u.kind === 'electric' || u.kind === 'gas' ? btn('사진으로 검침', 'quickmeter:' + u.id, 'primary') : ''),
        );
        const readings =
          list('readings')
            .filter((r) => r.utility_id === u.id)
            .map((r) =>
              row(
                `${r.reading_date} · ${r.value}${r.unit_label ? ' ' + r.unit_label : ''}`,
                [r.kind !== 'regular' ? lab(r.kind) : '', r.note].filter(Boolean).join(' · '),
                btn('수정', 'edit:readings:' + r.id) + btn('사진 등록', 'photo:' + unitId + ':' + r.id),
              ),
            )
            .join('') || empty('검침 이력 없음');
        return `<div class="card">${head}${readings}</div>`;
      })
      .join('') || empty();
  return card('공과금 및 계량기', body, btn('공과금 등록', 'new:utilities:' + unitId));
}

addRoomTab({ key: 'utilities', label: '공과금', render: utilityTab });
