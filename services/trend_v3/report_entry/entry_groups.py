"""Reader-only adjudication and DOM projection; no canonical paper input writes."""
from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation
from html import unescape, escape
import re
from html_dom import Parser, slots, element
from trend_v3.paper_evidence import (
    class_member_strength_threshold,
    member_page_strength_eligible,
    observation_signal,
)
from trend_v3.paper_public import PAPER_REASONS

NAMES=dict(identity='精确标的身份',market='实际交易市场',instrument_type='实际交易品种',target_day='该市场适用数据日',
           data_date='标的实际行情日',membership='当前大类或关联榜成员关系',eligibility='该品种及方向的报告开仓资格',
           product_scope='独立于现货做空能力的品种范围证明（如 ETF 的 1 倍属性）',classification='区分同名标的所需的原生分类',previous='前一温度',current='当前温度',labels='当期完整标签',signal='自身开仓信号',class_page_strength='大类成分页内强度',
           parent_market_data_unverified=PAPER_REASONS['parent_market_data_unverified'],
           parent_class_strength_ineligible=PAPER_REASONS['parent_class_strength_ineligible'],
           parent_class_temperature_unverified=PAPER_REASONS['parent_class_temperature_unverified'],
           parent_class_temperature_ineligible=PAPER_REASONS['parent_class_temperature_ineligible'],
           market_calendar_unverified=PAPER_REASONS['market_calendar_unverified'])
def nonempty(value):return isinstance(value,str) and bool(value.strip()) and value not in ('UNKNOWN','unverified')
def day(value):
    try:return date.fromisoformat(value).isoformat() if isinstance(value,str) else None
    except ValueError:return None
def valid_id(value):return (isinstance(value,str) and bool(value.strip()) and value!='UNKNOWN') or (type(value) is int and value>=0)
def key(row):
    if valid_id(row.get('identity')) and nonempty(row.get('market')) and nonempty(row.get('instrument_type')):
        return (str(row['identity']),row['market'],row['instrument_type'],row.get('currency'))
    return None

def value(row,name):
    f=row.get('facts',{}).get(name,{})
    if not (key(row) and nonempty(row.get('version')) and f.get('state')=='verified'
            and nonempty(f.get('source')) and valid_id(f.get('identity'))
            and str(f['identity'])==str(row['identity']) and f.get('market')==row['market']
            and f.get('instrument_type')==row['instrument_type'] and f.get('version')==row['version']):
        return None
    if name in ('membership','eligibility'):
        if day(f.get('scope_date')) != day(row.get('report_date')) or not day(row.get('report_date')):
            return None
    elif not (day(row.get('target_day')) and day(row.get('actual_day'))==day(row['target_day'])
              and day(f.get('data_date'))==day(row['target_day'])):
        return None
    if name=='membership' and f.get('group')!=row['group']:return None
    v=f.get('value')
    if name in ('membership','eligibility') and type(v) is not bool:return None
    if name in ('previous','current') and v not in ('冻','寒','凉','平','温','热','沸'):return None
    if name=='labels' and not (isinstance(v,list) and all(nonempty(x) for x in v)):return None
    return v

CONTRACT_SHORT_POLICY='private-contract-short-observation/v1'

def contract_short_policy(row):
    route=row.get('observation_route',{})
    return (route.get('policy')==CONTRACT_SHORT_POLICY and route.get('state')=='authorized'
        and route.get('mode')=='contract_short' and row.get('direction')=='short'
        and valid_id(row.get('identity')) and str(route.get('identity'))==str(row['identity'])
        and route.get('market')==row.get('market') and route.get('instrument_type')==row.get('instrument_type')
        and nonempty(route.get('source')) and nonempty(row.get('version')) and route.get('version')==row['version']
        and bool(day(row.get('report_date'))) and day(route.get('scope_date'))==day(row['report_date']))

def adjudicate(row):
    missing=[];negative=[];conflicts=list(row.get('conflicts',[]))
    for field in ('identity','market','instrument_type'):
        if (not valid_id(row.get(field)) if field=='identity' else not nonempty(row.get(field))):missing.append(field)
    if not day(row.get('target_day')):missing.append('target_day')
    if not day(row.get('actual_day')):missing.append('data_date')
    elif day(row.get('target_day')) and day(row['actual_day'])!=day(row['target_day']):negative.append('data_date')
    values={f:value(row,f) for f in ('membership','eligibility','previous','current','labels')}
    contract_policy=contract_short_policy(row)
    try:
        class_strength=Decimal(str(value(row,'class_strength')))
        long_policy=(row.get('reader_long_route') is True and row.get('direction')=='long'
                     and class_strength.is_finite() and 80<=class_strength<=100)
    except InvalidOperation:long_policy=False
    if contract_policy and row.get('contract_product_scope_pending') is True:
        missing.append('product_scope')
    if row.get('requires_native_classification') is True and not nonempty(value(row,'subCategory')):
        missing.append('classification')
    for field in ('membership','eligibility'):
        if field=='eligibility' and long_policy and (values[field] is None or row.get('facts',{}).get(field,{}).get('eligibility_scope')=='spot_shortability'):continue
        if field=='eligibility' and contract_policy and (values[field] is None or row.get('facts',{}).get(field,{}).get('eligibility_scope')=='spot_shortability'):
            continue
        if values[field] is None:missing.append(field)
        elif values[field] is False:negative.append(field)
    event='凉转寒' if row['direction']=='short' else '温转热'
    p,c,labels=(values[f] for f in ('previous','current','labels'))
    for temp_field in ('previous','current'):
        raw_fact=row.get('facts',{}).get(temp_field)
        if isinstance(raw_fact,dict) and raw_fact.get('value') is not None and values[temp_field] is None:
            conflicts.append('同身份同适用日期的'+NAMES[temp_field]+'格式无效或未核实')
    signal=None
    if labels is not None:
        signal=observation_signal(row['direction'],p,c,labels)
        if not signal:negative.append('signal')
    else:
        missing.append('labels')
    member_threshold=class_member_strength_threshold(row.get('group'),row.get('direction'))
    if member_threshold is not None:
        if row.get('class_page_evidence_status')=='conflict':
            conflicts.append('大类成分页内强度证据存在冲突')
        elif not member_page_strength_eligible(row):
            page_score=_page_strength(row)
            proof=row.get('class_page_evidence')
            if isinstance(proof,dict) and proof.get('state')=='verified' and page_score is not None and page_score<member_threshold:
                negative.append('class_page_strength')
            else:
                missing.append('class_page_strength')
    parent_gap=row.get('parent_entry_gap')
    if parent_gap in ('parent_class_temperature_ineligible','parent_class_strength_ineligible'):
        negative.append(parent_gap)
    elif isinstance(parent_gap,str) and parent_gap:
        missing.append(parent_gap)
    state='conflict' if conflicts else 'rejected' if negative else 'unknown' if missing else 'qualified'
    result=dict(row,state=state,signal=signal,missing_fields=missing,negative_fields=negative,conflicts=conflicts,
                removed=values['membership'] is False,strength=row.get('global_strength'),
                report_contract_policy_applied=contract_policy,report_action='first_observation' if state=='qualified' else 'none')
    reasons=[]
    reasons.extend(conflicts)
    for n in negative:
        reasons.append(row.get('negative_reasons',{}).get(n,{
            'membership':'已核实不在当前成员列表，未列为成员',
            'eligibility':'该实际品种或方向不符合本期报告开仓范围',
            'signal':'已核实的温度或完整标签不满足该方向首次开仓条件',
            'data_date':'标的行情日与实际市场适用日不符',
            'class_page_strength':'已核实的大类成分页内强度低于本大类做多门槛'}.get(n,NAMES.get(n,PAPER_REASONS.get(n,n)))))
    specific=row.get('missing_reasons',{})
    reasons.extend(specific[n] for n in missing if n in specific)
    generic=[n for n in missing if n not in specific]
    if generic:reasons.append('待核：'+'、'.join(dict.fromkeys(NAMES.get(n,PAPER_REASONS.get(n,n)) for n in generic)))
    if signal is True and reasons:reasons.insert(0,'当期自身首次开仓信号已核实')
    if not reasons and contract_policy:
        reasons.append('合约做空观察：底层标的自身身份、当前成员、适用日期及首次开仓信号已核实；仅列首次观察仓 2%，具体合约与下单条件另核')
    if not reasons:reasons.append('自身信号、适用日期、成员关系和报告资格已核实；首次观察仓 2%')
    result['reason']='；'.join(dict.fromkeys(reasons))+'。'
    return result


def adjudicate_inventory(rows):
    """Resolve cross-block conflicts before the shared inventory is frozen."""
    results = []
    duplicates = {}
    for row in rows:
        result = adjudicate(row)
        if row.get("withdrawn"):
            result.update(state="withdrawn", removed=True, report_action="none")
        results.append(result)
        if instrument := key(row):
            duplicates.setdefault(
                (row["direction"], row["group"], instrument), []
            ).append(result)
    for entries in duplicates.values():
        if len({(item["state"], item["signal"]) for item in entries}) > 1:
            for item in entries:
                if item["state"] != "withdrawn":
                    item.update(
                        state="conflict",
                        report_action="none",
                        reason="同一精确标的在不同来源块的结论不一致，保留待核。",
                    )
    return results


def _page_strength(row):
    evidence=row.get('class_page_evidence')
    if not isinstance(evidence,dict):return None
    raw=evidence.get('class_page_strength')
    if isinstance(raw,bool):return None
    try:
        value=Decimal(str(raw))
    except (InvalidOperation,ValueError,TypeError):return None
    return value if value.is_finite() and 0<=value<=100 else None


def _page_position(row):
    evidence=row.get('class_page_evidence')
    if not isinstance(evidence,dict):return None
    value=evidence.get('class_page_position')
    if value is None:return None
    return value if type(value) is int and value>=1 else None


def sort_key(row):
    """Sort qualified cards by verified same-page strength only.

    Python's stable sort preserves the source layout order whenever a page
    score or a tied page position is unavailable.  Global/board strengths are
    deliberately not a fallback: an unknown page score stays after known
    page scores and keeps its source order.
    """
    strength=_page_strength(row)
    if strength is None:return (1,Decimal(0),1,0)
    position=_page_position(row)
    score=-strength if row.get('direction')=='long' else strength
    return (0,score,0 if position is not None else 1,position or 0)

def render(html,rows,*,frozen=False):
    root,layout=slots(html)
    rendered_cards={}
    for panel in root.all('section'):
        if panel.attrs.get('id') in ('short', 'long'):
            fixed_status = None
            if not panel.all('details','class-row'):
                fixed_status = next((node for node in panel.all('p','empty-direct')
                    if node.parent.has('classes')
                    and node.text() == '暂无已核实的大类席位。'), None)
            for node in list(panel.all('p','empty-direct')):
                if node is not fixed_status:node.remove()
    # Only the nested watch disclosure overrides the outer class-summary grid.
    style=element('style')
    style.add('''
.class-row details.entry-watch { padding-block-start: .55rem; margin-block-start: .45rem; }
.class-row details.entry-watch > summary {
  display: flex; grid-template-columns: none; align-items: center; gap: .5rem; min-block-size: 0;
  padding: 0 0 .26rem; border-radius: 0; border-block-end: 1px solid var(--rule);
  color: var(--muted); font-size: .835rem; font-weight: 700; background: transparent;
}
.class-row details.entry-watch > summary .chevron {
  flex: none; margin-inline-end: .23rem; margin-block-start: 0; transform: rotate(-45deg);
}
.class-row details.entry-watch[open] > summary .chevron {
  margin-inline-end: 0; margin-block-start: -.23rem; transform: rotate(45deg);
}
''')
    (root.all('head')[0] if root.all('head') else root).add(style)
    results=[dict(r) if frozen else adjudicate(r) for r in rows]
    lookup={}
    for r in results:lookup.setdefault((r['group'],r['code'],r['name']),[]).append(r)
    consumed=set()
    placed=set()
    for group in root.all('details','class-row'):
        group_name=group.all(cls='class-name')[0].text().strip()
        # Remove legacy narrative slots only inside the supported reader region.
        # Dates, metrics, classification, markers and other report modules survive.
        for cls in ('empty-direct', 'entry-coverage', 'reader-reason',
                    'reader-attribution', 'reader-metric-note'):
            for node in list(group.all(cls=cls)):node.remove()
        sections=group.all(cls='asset-group');cards=[]
        for sec in sections:
            source=sec.all('h3')[0].text() if sec.all('h3') else ''
            for card in sec.all('li','reader-card'):
                heading=card.all('h4','reader-name')[0]
                code=unescape(''.join(c for c in heading.children if isinstance(c,str))).strip()
                name=heading.all('span')[0].text().removeprefix('·').strip()
                identity=(group_name,code,name);consumed.add(identity)
                candidates=lookup.get(identity,[]) if frozen else lookup[identity]
                if frozen:
                    panel=group.parent
                    while panel and panel.attrs.get('id') not in ('short','long'):
                        panel=panel.parent
                    candidates=[r for r in candidates if panel and r['direction']==panel.attrs['id']]
                matching=[r for r in candidates if r['section']==source]
                choices=matching or candidates
                if frozen and (
                    len(choices)!=1 or choices[0]['projection_path'] in placed
                ):
                    card.remove()
                    continue
                r=choices[0]
                if frozen:
                    placed.add(r['projection_path'])
                cards.append((r,card,source))
        unique=[];seen={}
        for r,card,source in cards:
            k=key(r)
            if k and k in seen:
                first=seen[k]
                if not frozen and (first[0]['state'],first[0]['signal'])!=(r['state'],r['signal']):
                    first[0].update(state='conflict',reason='同一精确标的在不同来源块的结论不一致，保留待核。')
                continue
            item=(r,card,source);unique.append(item)
            if k:seen[k]=item
        positive=[];watch=[]
        for r,card,source in unique:
            if r['removed']:continue
            for n in list(card.all('span','reader-marker')):
                if '应建观察仓' in n.text() or '资格待核' in n.text():n.remove()
            displayed=value(r,'display_events')
            if r['state']=='qualified' and not displayed:
                raise ValueError('own-event discrepancy: qualified card has no display evidence '+r['code'])
            if displayed:
                cells=card.all('dd','reader-event')
                if len(cells)!=1:raise ValueError('own-event discrepancy: special signal cell missing '+r['code'])
                cells[0].children=[escape('，'.join(dict.fromkeys(displayed)))]
            article=card.all('article')[0]
            if r.get('asset_label'):
                article.add(element('p','reader-classification',r['asset_label']))
            (positive if r['state']=='qualified' else watch).append((r,card))
        for r,card in positive+watch:
            rendered_cards[(r['group'],key(r) or (r['code'],r['name']))]=card
        positive.sort(key=lambda item:sort_key(item[0]))
        target=sections[0].parent if sections else group
        for sec in sections:sec.remove()
        first=target.add(element('div','entry-positive'));first.add(element('h4','', '可开仓'))
        if positive:
            ul=first.add(element('ul','asset-list'))
            for r,c in positive:ul.add(c)
        else:first.add(element('p','empty-direct','暂无已核实可开仓标的'))
        rest=target.add(element('details','entry-watch'))
        heading=rest.add(element('summary'))
        caret=heading.add(element('span','chevron'));caret.attrs['aria-hidden']='true'
        heading.add(element('span','', '观察中'))
        ul=rest.add(element('ul','asset-list'))
        for r,c in watch:ul.add(c)
    if not frozen and consumed!=set(lookup):raise ValueError('layout and source inventory do not match')
    # Verify the produced DOM, including placement and deduplication.
    for r in results:
        if r['removed']:continue
        if frozen and r['projection_path'] not in placed:
            r['layout_gap']='frozen observation has no uniquely attributable reader card'
            continue
        displayed=value(r,'display_events')
        if not displayed:continue
        groups=[g for g in root.all('details','class-row') if g.all(cls='class-name')[0].text().strip()==r['group']]
        if len(groups)!=1:raise ValueError('own-event discrepancy: group missing')
        chosen=rendered_cards.get((r['group'],key(r) or (r['code'],r['name'])))
        cards=[chosen] if chosen is not None else []
        if len(cards)!=1 or cards[0].all('dd','reader-event')[0].text()!='，'.join(dict.fromkeys(displayed)):
            raise ValueError('own-event discrepancy: rendered event '+r['code'])
        parent=cards[0].parent
        while parent and not (parent.has('entry-positive') or parent.has('entry-watch')):parent=parent.parent
        if not parent or parent.has('entry-positive')!=(r['state']=='qualified'):
            raise ValueError('own-event discrepancy: shortlist placement '+r['code'])
    return root.html(),results
