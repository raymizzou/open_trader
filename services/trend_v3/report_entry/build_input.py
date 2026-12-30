"""Dated offline adapter from certified daily evidence and optional visual records."""
import argparse
from collections import defaultdict, deque
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import trend_v3
from trend_v3.paper_evidence import ordinary_etf
from html_dom import Parser, slots
from entry_groups import (
    adjudicate_inventory, day, nonempty, valid_id, render, value, CONTRACT_SHORT_POLICY,
)

ASSETS={'美股':('US','stock'),'美国股票':('US','stock'),'港股':('HK','stock'),
        'A股':('CN','stock'),'美国ETF':('US','ETF'),'香港ETF':('HK','ETF'),
        'ETF基金':('CN','ETF'),'商品期货':('CN_FUTURES','future'),
        '股指期权':('CN_OPTIONS','option'),'加密币':('加密币','platform_asset')}

def read(path):return json.loads(Path(path).read_text())
def code_key(code, market=None):
    if not isinstance(code,str):return ''
    text=code.strip()
    if market in ('HK','香港ETF','港股'):
        match=re.fullmatch(r'(?:HK\.)?(\d+)(?:\.HK)?',text)
        if match:return str(int(match[1]))
    return text.removeprefix('US.') if market in ('US','美股','美国ETF') else text

def key_for_visual(row):
    return valid_id(row.get('identity')) and nonempty(row.get('market')) and nonempty(row.get('instrument_type'))


PAGE_RECORD_FIELDS={'class_page_strength','class_page_position','class_page_version','class_page_source'}
INVALID_PAGE_POSITION=object()


def _has_page_record_fields(record):
    return isinstance(record,dict) and bool(PAGE_RECORD_FIELDS & record.keys())


def _page_strength(value):
    if isinstance(value,bool):return None
    try:
        parsed=Decimal(str(value))
    except (InvalidOperation,TypeError,ValueError):return None
    return parsed if parsed.is_finite() else None


def _page_position(value):
    if value is None:return None
    return value if type(value) is int and value>=1 else INVALID_PAGE_POSITION


def _normalise_page_record(record,source_path):
    """Validate one private same-class-page observation without changing it."""
    if not _has_page_record_fields(record):return None
    required=('group','code','identity','market','instrument_type','direction',
              'report_date','data_date','class_page_strength','class_page_version','source')
    if any(name not in record for name in required):return None
    if (not nonempty(record.get('group')) or not nonempty(record.get('code'))
            or not valid_id(record.get('identity')) or not nonempty(record.get('market'))
            or not nonempty(record.get('instrument_type'))
            or record.get('direction') not in ('short','long')
            or record.get('state')!='verified'):
        return None
    report_date=day(record.get('report_date'));data_date=day(record.get('data_date'))
    if not report_date or not data_date:return None
    strength=_page_strength(record.get('class_page_strength'))
    if strength is None or not 0<=strength<=100:return None
    position=_page_position(record.get('class_page_position'))
    if position is INVALID_PAGE_POSITION:return None
    if not nonempty(record.get('class_page_version')) or not nonempty(record.get('source')):
        return None
    if 'class_page_source' in record and not nonempty(record.get('class_page_source')):
        return None
    return dict(record,_page_report_date=report_date,_page_data_date=data_date,
                _page_strength=strength,_page_position=position,
                _page_source_path=source_path)


def _page_record_base(record):
    return (record.get('group'),record.get('direction'),record.get('_page_report_date'),
            record.get('_page_data_date'))


def _canonical_page_market(value):
    from trend_v3.paper_evidence import BRIDGE_MARKETS
    return BRIDGE_MARKETS.get(value,value) if isinstance(value,str) else value


def _canonical_page_kind(value):
    return value.strip().lower() if isinstance(value,str) else value


def _page_row_key(row):
    return (row.get('group'),row.get('code'),str(row.get('identity')),
            _canonical_page_market(row.get('market')),
            _canonical_page_kind(row.get('instrument_type')),row.get('direction'),
            day(row.get('target_day')),day(row.get('report_date')))


def _page_record_key(record):
    return (record.get('group'),record.get('code'),str(record.get('identity')),
            _canonical_page_market(record.get('market')),
            _canonical_page_kind(record.get('instrument_type')),record.get('direction'),
            record.get('_page_data_date'),record.get('_page_report_date'))


def _page_record_partially_matches_row(record,row):
    """Match malformed evidence to its intended row for safe rejection."""
    if not isinstance(record,dict):return False
    if record.get('group')!=row.get('group'):return False
    identity_present='identity' in record
    code_present='code' in record
    if code_present and record.get('code')!=row.get('code'):return False
    if identity_present and str(record.get('identity'))!=str(row.get('identity')):return False
    if not code_present and not identity_present:return False
    if 'market' in record and _canonical_page_market(record.get('market'))!=_canonical_page_market(row.get('market')):return False
    if 'instrument_type' in record and _canonical_page_kind(record.get('instrument_type'))!=_canonical_page_kind(row.get('instrument_type')):return False
    if 'direction' in record and record.get('direction')!=row.get('direction'):return False
    if 'report_date' in record and day(record.get('report_date'))!=day(row.get('report_date')):return False
    if 'data_date' in record and day(record.get('data_date'))!=day(row.get('target_day')):return False
    return True


def uses_btc_snapshot(group, card):
    return group == "BTC" and card.get("class_source") == "daily_class_json"


def attach_class_page_evidence(rows,sources):
    """Attach only unambiguous same-page evidence to rows for stable sorting."""
    for row in rows:
        if uses_btc_snapshot(row.get('group'), row):
            continue
        row['class_page_evidence']=None
        row['class_page_evidence_status']='missing'
    raw=[]
    for visual,source_path in sources.visual+sources.page_visual:
        if visual.get('schema')!='private-visual-observations/v1':continue
        for index,record in enumerate(visual.get('records',[])):
            if _has_page_record_fields(record):
                raw.append((record,source_path+f'#records[{index}]'))
    normalised=[]
    malformed=[]
    for record,source_path in raw:
        item=_normalise_page_record(record,source_path)
        if item is None:malformed.append(record)
        else:normalised.append(item)
    by_base=defaultdict(list);by_row=defaultdict(list)
    for record in normalised:
        by_base[_page_record_base(record)].append(record)
        by_row[_page_record_key(record)].append(record)
    conflicts=set()
    conflict_reasons=defaultdict(list)
    for base,records in by_base.items():
        # One page edition may be covered by several screenshots/records.  The
        # version is the stable page identity; ``source`` remains per-record
        # provenance and is still required, but must not split one edition.
        page_ids={r.get('class_page_version') for r in records}
        if len(page_ids)>1:
            for record in records:
                conflicts.add(_page_record_key(record));conflict_reasons[_page_record_key(record)].append('cross-page or edition')
        positions=defaultdict(set)
        for record in records:
            if record.get('_page_position') is not None:
                positions[record['_page_position']].add(_page_record_key(record))
        for position,keys in positions.items():
            if len(keys)>1:
                for key in keys:
                    conflicts.add(key);conflict_reasons[key].append('colliding page position')
    for key,records in by_row.items():
        # Multiple frame sources may repeat the same score/position for one
        # page edition; only a factual disagreement is a conflict.
        fingerprints={(r.get('_page_strength'),r.get('_page_position'),r.get('class_page_version'))
                     for r in records}
        if len(fingerprints)>1:
            conflicts.add(key);conflict_reasons[key].append('conflicting page evidence')
    for row in rows:
        if uses_btc_snapshot(row.get('group'), row):
            continue
        row_key=_page_row_key(row)
        if any(_page_record_partially_matches_row(record,row) for record in malformed):
            conflicts.add(row_key);conflict_reasons[row_key].append('invalid page evidence')
        records=by_row.get(row_key,[])
        if row_key in conflicts:
            row['class_page_evidence_status']='conflict'
            row['class_page_evidence_error']='; '.join(dict.fromkeys(conflict_reasons[row_key]))
        elif records:
            record=records[0]
            row['class_page_evidence']={
                'class_page_strength':record['class_page_strength'],
                'class_page_position':record.get('class_page_position'),
                'class_page_version':record['class_page_version'],
                **({'class_page_source':record['class_page_source']} if 'class_page_source' in record else {}),
                'source':record['source'],
                'group':record['group'],'code':record['code'],
                'identity':record['identity'],'market':record['market'],
                'instrument_type':record['instrument_type'],'direction':record['direction'],
                'report_date':record['_page_report_date'],'data_date':record['_page_data_date'],
                'state':record['state'],'evidence_source':record['_page_source_path'],
            }
            row['class_page_evidence_status']='verified'

def record_rows(data, location='$'):
    if isinstance(data,list):
        for i,r in enumerate(data):
            if isinstance(r,dict) and valid_id(r.get('tmId')):
                yield r,f'{location}[{i}]'
    elif isinstance(data,dict) and isinstance(data.get('data'),list):
        yield from record_rows(data['data'],location+'.data')

class Sources:
    def __init__(self):self.hashes={};self.raw=[];self.graph=defaultdict(list);self.visual=[];self.page_visual=[];self.display_sources=set();self.mapping=[];self.removals=[];self.targets={};self.target_sources={};self.btc_snapshot=None
    def use(self,path):
        path=Path(path)
        name=str(path.resolve())
        if name not in self.hashes:
            self.hashes[name]=sha256(path.read_bytes()).hexdigest()
        return name
    def ingest(self,path,report_day,cache=False,*, retained=None):
        if Path(path).suffix=='.txt':
            text=Path(path).read_text()
            if report_day in text:
                source=self.use(path)
                match=re.search(r'Pro[｜|]([^ 至]+) 至',text)
                group=match[1] if match else None
                for line in text.splitlines():
                    if '移出' in line:
                        code=re.match(r'([A-Z0-9_.]+)[（：(]',line)
                        if code and group:self.removals.append(dict(group=group,code=code[1],source=source,text=line,observed_date=report_day))
            return
        try:data=read(path) if retained is None else retained
        except (ValueError,UnicodeError):return
        rows=list(record_rows(data))
        if rows:
            source=self.use(path)
            for row,location in rows:
                if nonempty(row.get('asset')):
                    self.raw.append((row,source+'#'+location))
            if isinstance(data,dict) and data.get('endpoint')=='getComponentTicker':
                parent=data.get('params',{}).get('tmId')
                observed=data.get('response',{}).get('received_at','')[:10]
                if valid_id(parent) and observed==report_day:
                    for row,location in rows:
                        self.graph[str(parent)].append((str(row['tmId']),row,source+'#'+location))
        if isinstance(data,dict) and data.get('schema_version')=='open_trader.trend_symbol_mapping.v1':
            self.mapping.append((data,self.use(path)))
        if isinstance(data,dict) and isinstance(data.get('asset_notes'),dict):
            if str(data.get('observed_at',''))[:10]==report_day:
                self.visual.append((data,self.use(path)))
        if isinstance(data,dict) and isinstance(data.get('records'),list) and data.get('schema')=='private-visual-observations/v1':
            self.visual.append((data,self.use(path)))
        if (Path(path).name=='market-asof.json' and isinstance(data,dict)
                and str(data.get('received',data.get('response',{})).get('received_at',''))[:10]==report_day):
            for row,_ in rows:
                pass
            if isinstance(data,dict):
                for row in data.get('data',[]):
                    if day(row.get('asOfDate')):
                        self.targets[row['asset']]=row['asOfDate'];self.target_sources[row['asset']]=self.use(path)


def certify(root, report_day, certified_html, revision, layout):
    selected = revision or read(root / "latest-revision.json")["revision"]
    rev = root / selected
    verification_path = rev / "report-verification.json"
    verification = read(verification_path)
    if (
        verification.get("report_date") != report_day
        or verification.get("revision") != selected
    ):
        raise ValueError("certified date/revision mismatch")
    if verification.get("status") != "reader_verified" or not all(
        verification.get("checks", {}).get(key) is True
        for key in ("template", "privacy", "allowlist", "evidence_consistency")
    ):
        raise ValueError("original reader verification is incomplete")

    paths = {
        "projection_sha256": rev / "reader-projection.json",
        "selection_sha256": rev / "selection-evidence.json",
    }
    if verification.get("fees_sha256"):
        paths["fees_sha256"] = rev / "fees.json"
    captured = {}
    for field, path in paths.items():
        data = path.read_bytes()
        if sha256(data).hexdigest() != verification.get(field):
            raise ValueError("certified digest mismatch: " + field)
        captured[field] = data
    projection = json.loads(captured["projection_sha256"])
    selection = json.loads(captured["selection_sha256"])
    if (
        projection.get("date") != report_day
        or selection.get("report_date", selection.get("date")) != report_day
    ):
        raise ValueError("certified projection/selection report date mismatch")

    frozen = (
        "daily_bridge" in selection
        or selection.get("schema") == "trend-v3-paper-evidence/v2"
    )
    certified = certified_html.read_bytes()
    layout_bytes = certified if layout == certified_html else layout.read_bytes()
    certified_digest = sha256(certified).hexdigest()
    paths["report_sha256"] = certified_html
    verified_layout = certified
    if frozen and root.name == report_day and root.parent.name == "_evidence":
        current = root.parent.parent / f"{report_day}.html"
        if current in (certified_html, layout):
            from trend_v3.paper_authority import latest_report

            verified_layout = certified if current == certified_html else layout_bytes
            _, _, current_info = latest_report(
                root.parents[2],
                report_day,
                verification["source"]["commit"],
                expected_reader=verified_layout,
            )
            if current_info != verification:
                raise ValueError("current reader does not match the certified revision")
            if sha256(verified_layout).hexdigest() != verification["report_sha256"]:
                paths["display_sha256"] = current
                if certified_html == current:
                    paths["report_sha256"] = rev / "reader-original.html"
    if certified_digest != verification.get("report_sha256") and not (
        frozen and paths.get("display_sha256") == certified_html
    ):
        raise ValueError("certified digest mismatch: report_sha256")

    layout_html = layout_bytes.decode("utf-8")
    if frozen and layout_bytes != verified_layout:
        layout_html = preserve_simulation(layout_html, verified_layout.decode("utf-8"))
    return selected, projection, selection, paths, verification_path, layout_html


def preserve_simulation(layout, verified):
    """Use the authenticated holdings when a separate file supplies layout."""

    def sections(root):
        return [
            node for node in root.all("section") if node.attrs.get("id") == "simulation"
        ]

    document = Parser(layout).root
    substitute = sections(document)
    original = sections(Parser(verified).root)
    if not substitute and not original:
        return layout
    if len(substitute) != 1 or len(original) != 1:
        raise ValueError("daily reader simulation section unavailable")
    (target,) = substitute
    (replacement,) = original
    parent = target.parent
    parent.children[parent.children.index(target)] = replacement
    replacement.parent = parent
    return document.html()


def build(report_day,evidence_root,html,certified_html,visual_paths=(),cache_root=None,revision=None):
    if not day(report_day):raise ValueError('invalid report date')
    root = Path(evidence_root).absolute()
    revision, projection, selection, protected, verification, layout_html = certify(
        root, report_day, Path(certified_html).absolute(), revision, Path(html).absolute(),
    )
    if 'daily_bridge' in selection or selection.get('schema') == 'trend-v3-paper-evidence/v2':
        return frozen_reader(
            layout_html,projection,selection,protected,verification,visual_paths,
        )
    _, layout = slots(layout_html)
    skill=Path(trend_v3.__file__).resolve().parents[2]/'.agents/skills/trend-v3-daily-report'
    sys.path.insert(0,str(skill))
    from collection import load_report
    draft_path=Path(protected['projection_sha256']).with_name('selection-draft.json')
    if draft_path.is_file():
        draft=read(draft_path)
        if draft.get('field_records'):
            for field in ('field_records','instruments','sources','source_sha256','board'):
                if draft.get(field)!=selection.get(field):
                    raise ValueError('own-event discrepancy: draft differs from certified selection '+field)
    projection=load_report(protected['projection_sha256'])
    sources=Sources()
    for filename in ('selection-draft.json','visual-observations.json'):
        sibling=Path(protected['projection_sha256']).with_name(filename)
        if sibling.is_file():sources.use(sibling)
    for p in list(protected.values())+[verification,Path(html)]:sources.use(p)
    # Only current day sources are scanned; historical cache contributes identity, never fresh facts.
    for file in sorted(root.glob('*.json')):sources.ingest(file,report_day)
    for path in visual_paths:
        path=Path(path)
        files=[path] if path.is_file() else sorted(list(path.rglob('*.json'))+list(path.rglob('*.txt')))
        for file in files:sources.ingest(file,report_day)
    mappings=[]
    if cache_root:
        cache_root=Path(cache_root)
        for f in sorted((cache_root/'symbol_mappings').rglob('*.json')):sources.ingest(f,report_day,cache=True)
        # Read cached provider rows, with no calls or source modifications.
        for f in sorted((cache_root/'responses').glob('*.json')):sources.ingest(f,report_day,cache=True)
    rows=assemble(report_day,revision,projection,selection,layout,protected,sources)
    return layout_html,rows,sources.hashes,dict(report_day=report_day,revision=revision,certified_paths={k:str(v) for k,v in protected.items()},removed_observations=sources.removals)


def btc_snapshot_row(report_day, revision, projection, slot, card, sources):
    """Convert one report card to inventory using its committed snapshot locator."""
    from trend_v3.paper_evidence import instant, parent_class_entry_gap

    if sources.btc_snapshot is None:
        raise ValueError("marked BTC card has no frozen class snapshot")
    snapshot, source = sources.btc_snapshot
    proof = projection["collection"]["evidence"].get(
        slot["projection_path"] + "/local_strength", {}
    )
    locator = re.fullmatch(
        r"class-snapshots\.json#(\$\.classes\.BTC\.(assets|observations)\[([0-9]+)\])",
        proof.get("source") or "",
    )
    if locator is None or snapshot["status"] != "complete":
        raise ValueError("marked BTC card has no verified snapshot item")
    location, bucket, index = locator.groups()
    items = snapshot[bucket]
    if int(index) >= len(items):
        raise ValueError("marked BTC card snapshot locator is out of range")
    item = items[int(index)]
    observed = instant(item.get("observed_at"))
    cutoff = instant(projection["cutoff"])
    identifier = str(item["instrument_id"])
    data_date = item["data_date"]
    if (
        identifier != str(card["instrument_id"])
        or (item.get("code") or item["instrument_id"]) != card["code"]
        or item["market"] != card["market"]
        or item["instrument_type"] != card["instrument_type"]
        or item["direction"] != slot["direction"]
        or data_date != card["data_date"]
        or observed is None
        or observed > cutoff
    ):
        raise ValueError("marked BTC card does not match its frozen snapshot item")

    market = _canonical_page_market(item["market"])
    kind = item["instrument_type"]
    item_source = f"{source}#{location}"
    row = dict(
        slot, class_source="daily_class_json", identity=identifier, market=market,
        instrument_type=kind, platform_asset=item["market"], asset_label=item["market"],
        target_day=data_date, actual_day=data_date, version=revision, report_date=report_day,
        currency=item.get("currency"), conflicts=[], observations=[], global_strength=None,
        class_page_evidence_status="verified",
        class_page_evidence={
            "state": "verified", "class_page_strength": item["strength"],
            "version": snapshot["source_version"], "source": f"{item_source}#strength",
        },
    )
    scope = dict(
        state="verified", identity=identifier, market=market, instrument_type=kind,
        version=revision, data_date=data_date, group="BTC", scope_date=report_day,
    )
    row["facts"] = {
        "membership": scope | {"value": True, "source": item_source},
        "labels": scope | {"value": item["signals"], "source": f"{item_source}#signals"},
        "eligibility": scope | {
            "value": bucket == "assets" and card.get("watch_eligible") is True,
            "source": f"{item_source}#channel",
        },
    }
    if "temperature" in item:
        row["facts"]["current"] = scope | {
            "value": item["temperature"], "source": f"{item_source}#temperature",
        }
    display = projection["collection"]["evidence"].get(
        slot["projection_path"] + "/signal_events", {}
    )
    if display.get("value"):
        row["facts"]["display_events"] = scope | {
            "value": display["value"], "source": f"{item_source}#signals",
        }
    if slot["direction"] == "short":
        row["observation_route"] = scope | {
            "policy": CONTRACT_SHORT_POLICY, "state": "authorized", "mode": "contract_short",
            "underlying_shortability_required": False, "source": item_source,
        }
    if parent_gap := parent_class_entry_gap(projection, row):
        row["parent_entry_gap"] = parent_gap
    return row


def assemble(report_day,revision,projection,selection,layout,protected,sources,*,frozen=False):
    if frozen:
        from trend_v3.paper_evidence import BRIDGE_MARKETS

    targets=projection.get('collection',{}).get('targets',{})
    target_sources={k:str(protected['projection_sha256'])+'#collection.targets.'+k for k in targets}
    targets={**targets,**sources.targets};target_sources.update(sources.target_sources)
    projected=[]
    for direction in ('short','long'):
        for gi,group in enumerate(projection.get(direction,[])):
            for section in ('direct','searchable','related'):
                for ai,asset in enumerate(group.get(section,[])):
                    projected.append((direction,group,asset,f'/{direction}/{gi}/{section}/{ai}'))
    rows=[]
    for slot in layout:
        if frozen:
            matches=[(a,p,g,d) for d,g,a,p in projected if slot['projection_path']==p]
        else:
            matches=[(a,p,g,d) for d,g,a,p in projected if slot['group']==g['name']
                     and slot['code']==a.get('code') and slot['name']==a.get('name')]
        p_asset,p_path,p_group,p_direction=matches[0] if len(matches)==1 else ({},None,{},None)
        if frozen and uses_btc_snapshot(slot["group"], p_asset):
            rows.append(btc_snapshot_row(report_day, revision, projection, slot, p_asset, sources))
            continue
        identifier=p_asset.get('instrument_id')
        owner_asset=p_asset.get('market')
        candidates=[(r,s) for r,s in sources.raw if
                    (slot['code'],slot['name']) in ((r.get('tickerSymbol'),r.get('tickerName')),
                                                    (r.get('tickerName'),r.get('tickerSymbol')))]
        if not frozen and not valid_id(identifier):
            identities={(str(r['tmId']),r['asset']) for r,s in candidates}
            if len(identities)==1:identifier,owner_asset=identities.pop()
        owner_records=[(r,s) for r,s in sources.raw if valid_id(identifier) and str(r['tmId'])==str(identifier)
                       and (not owner_asset or r['asset']==owner_asset)
                       and (not frozen or r.get('tickerSymbol')==slot['code'])]
        actual_market,kind=ASSETS.get(owner_asset,(None,p_asset.get('instrument_type')))
        if owner_asset in ('US','HK','CN'):actual_market=owner_asset
        if frozen:
            actual_market=BRIDGE_MARKETS.get(owner_asset,actual_market or owner_asset)
            if owner_asset=='加密币' and p_asset.get('instrument_type') in ('crypto','spot','crypto spot'):
                kind=p_asset['instrument_type']
        if p_asset.get('instrument_type') in ('stock','option','future','futures','ETF','etf','crypto') and not kind:
            kind=p_asset['instrument_type']
        # Exact map IDs may identify a market; ticker aliases never bridge differing IDs.
        map_matches=[(m,s) for m,s in sources.mapping if code_key(m.get('futu_symbol'),m.get('market'))==code_key(slot['code'],m.get('market'))
                     and (actual_market not in ('US','HK','CN') or m.get('market')==actual_market)]
        exact_maps=[(m,s) for m,s in map_matches if valid_id(identifier) and str(m.get('trend_animals_tm_id'))==str(identifier)
                    and m.get('asset')==owner_asset]
        if len({m['market'] for m,s in exact_maps})==1:actual_market=exact_maps[0][0]['market']
        target=targets.get(owner_asset) or targets.get(actual_market)
        if target is None:
            from trend_v3.market_calendars import cash_calendar_market
            for candidate_market in (owner_asset, actual_market):
                family = cash_calendar_market(candidate_market)
                if family:
                    family_vals = {
                        v for k, v in targets.items()
                        if isinstance(k, str) and k.strip() and cash_calendar_market(k) == family
                    }
                    if len(family_vals) == 1:
                        target = next(iter(family_vals))
                        if target is not None:
                            break
        # Native subtype is a field of this exact platform identity/asset/day, not a ticker alias.
        native_choices=[(r['subCategory'],source) for r,source in owner_records
            if day(target) and r.get('asOfDate')==target and nonempty(r.get('subCategory'))
            and r.get('state','verified')=='verified' and r.get('verified') is not False]
        native_values={v for v,source in native_choices}
        native_subcategory=next(iter(native_values)) if len(native_values)==1 else None
        if owner_asset=='加密币' and native_subcategory=='TradFi':kind='crypto_tradfi'
        # Retained target receipts from original report calendar remain the truth source.
        row=dict(slot,identity=str(identifier) if valid_id(identifier) else None,market=actual_market,
                 instrument_type=kind,platform_asset=owner_asset,target_day=target,actual_day=None,
                 version=revision,report_date=report_day,facts={},conflicts=[],identity_gaps=[],separate_instruments=[],
                 native_subcategory=native_subcategory,asset_label=(owner_asset+' · '+native_subcategory if owner_asset and native_subcategory else owner_asset),
                 observations=[],global_strength=None,currency=p_asset.get('currency'))
        if frozen and p_asset.get('lookup') in ('pending','miss'):
            row['conflicts'].append('投影内的精确标的核对尚未确认')
        def put(field,val,source,when,**extra):
            row['facts'][field]=dict(state='verified',value=val,source=source,identity=row['identity'],
                market=row['market'],instrument_type=row['instrument_type'],version=revision,
                data_date=when,group=slot['group'],scope_date=report_day,**extra)
        if native_subcategory is not None:
            put('subCategory',native_subcategory,native_choices[0][1]+'#subCategory',target)
        elif len(native_values)>1:
            row['conflicts'].append('同身份同资产范围同适用日的原生分类来源不一致')
        if owner_asset=='加密币':
            own_label=row['asset_label'] or '加密币'
            side_label='做空' if row['direction']=='short' else '做多'
            row['missing_reasons']={'eligibility':own_label+' 标的本身的'+side_label+'开仓资格待核（尚缺适用本标的及方向的交易资格证明）'}
            row['negative_reasons']={'eligibility':'已核实该 '+own_label+' 标的本身不符合本次'+side_label+'开仓资格'}
        # Validate each own receipt before letting its date outrank history.
        coll=projection.get('collection',{});evidence=coll.get('evidence',{})
        certified_fields={}
        for pf,field in [('trend','current'),('signal_events','labels')]:
            proof=evidence.get((p_path or '')+'/'+pf,{})
            applicable=(p_path and valid_id(proof.get('identity'))
                and str(proof['identity'])==row['identity'] and proof.get('market')==owner_asset
                and proof.get('instrument_type')==p_asset.get('instrument_type')
                and day(proof.get('data_date'))==day(target) and day(target)
                and p_asset.get('data_date')==target
                and nonempty(proof.get('source')) and nonempty(proof.get('version')))
            if applicable and proof.get('state')=='verified' and proof.get('value')==p_asset.get(pf):
                certified_fields[pf]=proof
            if frozen and applicable and proof.get('state')=='withdrawn':
                row['withdrawn']=True
        # Source rows are joined only by exact ID + platform asset + market-target day.
        current=[(r,s) for r,s in owner_records if day(r.get('asOfDate')) and r['asOfDate']==target]
        if frozen:
            row['native_sources']=[source for _,source in current]
            row['withdrawn']=row.get('withdrawn',False) or any(
                r.get('state') in ('withdrawn','removed') for r,_ in current
            )
            current=[(r,s) for r,s in current if r.get('state','verified')=='verified'
                     and r.get('verified') is not False]
        known_days={r.get('asOfDate') for r,s in owner_records if day(r.get('asOfDate'))}
        if current or all(pf in certified_fields for pf in ('trend','signal_events')):
            row['actual_day']=target
        elif known_days:row['actual_day']=max(known_days)
        elif day(p_asset.get('data_date')):row['actual_day']=p_asset['data_date']
        for rawfield,field in [('trendTemperaturePrev','previous'),('trendTemperatureCurr','current'),('tickerLabels','labels')]:
            choices=[(r[rawfield],s) for r,s in current if rawfield in r and r[rawfield] is not None]
            vals={json.dumps(v,ensure_ascii=False,sort_keys=True) for v,s in choices}
            if len(vals)>1:row['conflicts'].append('同身份同适用日期的'+{'previous':'前一温度','current':'当前温度','labels':'标签'}[field]+'来源不一致')
            elif choices:
                v,source=choices[0]
                if field=='labels' and isinstance(v,str):v=[x for x in re.split(r'[,，;；、\s]+',v) if x]
                put(field,v,source+'#'+rawfield,target)
        if frozen:
            for field,keys in (
                ('etfLeverage',('etfLeverage','leverage')),
                ('brokerContract',('brokerContract',)),
            ):
                choices=[(record[key],source,key) for record,source in current
                         for key in keys if record.get(key) is not None]
                if choices and len({json.dumps(v,sort_keys=True) for v,*_ in choices})==1:
                    quoted,source,key=choices[0]
                    put(field,quoted,source+'#'+key,target)
        # Use the same applicable receipts for fields and for date precedence.
        for pf,field in [('trend','current'),('signal_events','labels')]:
            if pf not in certified_fields:continue
            proof=certified_fields[pf]
            projected_value=p_asset.get('_recorded_own_labels',proof['value']) if pf=='signal_events' else proof['value']
            event_only=pf=='signal_events' and '_recorded_own_labels' not in p_asset
            prior=row['facts'].get(field)
            if prior is None:
                if frozen:
                    continue
                put(field,projected_value,proof['source'],target,event_only=event_only)
            else:
                compatible=prior['value']==projected_value
                if field=='labels':
                    # Only valid complete label lists participate in set comparison.
                    valid_labels=all(isinstance(v,list) and all(nonempty(label) for label in v)
                                     for v in (prior['value'],projected_value))
                    compatible=valid_labels and (set(projected_value)<=set(prior['value']) if event_only
                                                  else set(projected_value)==set(prior['value']))
                if not compatible:
                    row['conflicts'].append('同身份同适用日期的'+field+'原始与认证来源不一致')
            if pf=='signal_events':
                put('display_events',proof['value'],proof['source'],target)
        # Direction is taken from the layout's existing direction panel; never a group name list.
        row['direction']=slot['direction'] or p_direction
        if row['direction'] not in ('short','long'):raise ValueError('missing selected direction')
        # Current association graph proves related membership without implying direct membership.
        roots={str(r['tmId']) for r,s in sources.raw if r.get('tickerName')==slot['group'] or r.get('tickerSymbol')==slot['group']}
        queue=deque((rid,[]) for rid in roots);visited=set();path_found=None
        while queue:
            parent,path=queue.popleft()
            if parent in visited:continue
            visited.add(parent)
            for child,record,source in sources.graph.get(parent,[]):
                route=path+[source]
                if child==row['identity'] and record.get('asset')==owner_asset:path_found=(route,record);break
                if len(route)<3:queue.append((child,route))
            if path_found:break
        if path_found:
            route,member_record=path_found
            active=not (member_record.get('removed') is True or member_record.get('isRemoved') is True)
            put('membership',active,' -> '.join(route),target,membership_path=route)
        if p_asset.get('direct_verified') is True and p_path and p_asset.get('data_date')==target:
            coverage=evidence.get('/'+p_path.strip('/').split('/')[0]+'/'+p_path.strip('/').split('/')[1]+'/coverage',{})
            if coverage.get('state')=='verified' and coverage.get('value',{}).get('state')=='complete' and str(identifier) in {str(x) for x in coverage.get('value',{}).get('instrument_ids',[])}:
                put('membership',True,str(protected['projection_sha256'])+'#coverage',target)
        # Certified association/exposure facts are useful even when direct coverage is incomplete.
        selected=[a for a in selection.get('instruments',[]) if valid_id(a.get('id')) and str(a['id'])==row['identity']
                  and a.get('group')==slot['group'] and a.get('market')==owner_asset
                  and a.get('instrument_type')==kind and a.get('data_date')==target]
        if not frozen and selected and selected[0].get('exposure_source') and selected[0].get('economic_exposure'):
            put('membership',True,str(protected['selection_sha256'])+'#instruments.'+row['identity'],target)
        board=selection.get('board',{})
        class_rows=[g for g in board.get('groups',[]) if g.get('name')==slot['group']
                    and g.get('row_date')==target and str(g.get('strength'))==str(p_group.get('board_strength'))]
        if (row['direction']=='long' and board.get('state')=='verified'
                and board.get('version')==projection.get('board_version') and len(class_rows)==1):
            put('class_strength',class_rows[0]['strength'],str(protected['selection_sha256'])+'#board.groups',target)
            row['reader_long_route']=True
        # Report product/side policy, independent of broker/accounts or simulated borrow.
        eligibility=None;why=None;elig_source=None
        if (owner_asset in ('美股','美国股票','港股','A股')
            or frozen and actual_market in ('US','HK','CN') and kind=='stock'):
            eligibility=not (actual_market in ('CN','HK') and row['direction']=='short')
            why='本期 A 股和港股股票不列做空新仓' if not eligibility else None
            elig_source=owner_records[0][1] if owner_records else None
        elif str(kind).lower() in ('future','futures'):eligibility=False;why='本期已发布日报技能不将期货列入开仓名单';elig_source=owner_records[0][1] if owner_records else (str(protected['projection_sha256'])+'#'+p_path+'/instrument_type' if p_path else None)
        elif kind=='option':
            active=[(r,s) for r,s in current if type(r.get('tradableFlag')) is bool]
            if active:eligibility=active[0][0]['tradableFlag'];elig_source=active[0][1];why='期权合约已核实不可交易' if not eligibility else None
        elif frozen and str(kind).lower()=='etf' and actual_market in ('US','HK','CN'):
            leverage=row['facts'].get('etfLeverage')
            conflicts_with_ordinary_exposure = any(
                type(record[field]) is not int or record[field] != 1
                for record, _ in current
                for field in ('leverage', 'etfLeverage', 'inverse_factor')
                if record.get(field) is not None
            )
            native_etf = p_asset | {
                flag: any(record.get(flag) is True for record, _ in current)
                    or p_asset.get(flag) is True
                for flag in ('leveraged', 'inverse_proxy')
            }
            eligibility = (
                actual_market != 'CN'
                and (actual_market != 'HK' or row['direction'] != 'short')
                and ordinary_etf(native_etf, actual_market, row['group'])
                and not conflicts_with_ordinary_exposure
            )
            elig_source = leverage['source'] if leverage else (
                str(protected['projection_sha256'])+'#'+p_path+'/name' if p_path else None
            )
            why = '该 ETF 不符合普通开仓范围' if not eligibility else None
        elif kind=='ETF' and not frozen:
            leverage={r.get('leverage') for r,s in owner_records if type(r.get('leverage')) in (int,float)}
            if len(leverage)==1:eligibility=next(iter(leverage))==1;elig_source=owner_records[0][1];why='已核实并非 1 倍 ETF' if not eligibility else None
        if eligibility is not None and elig_source:
            put('eligibility',eligibility,elig_source,target,policy='released daily skill product/side scope')
            if why:row.setdefault('negative_reasons',{})['eligibility']=why
        # Different asset namespaces are separate instruments, never a required cross-ID bridge.
        for mapping,source in map_matches:
            other=mapping.get('trend_animals_tm_id')
            if valid_id(identifier) and valid_id(other) and str(other)!=row['identity']:
                other_scope=mapping.get('asset')!=owner_asset or mapping.get('market')!=actual_market
                destination=row['separate_instruments'] if other_scope else row['identity_gaps']
                destination.append(dict(platform_id=row['identity'],platform_asset=owner_asset,
                    mapped_id=str(other),mapped_asset=mapping.get('asset'),mapped_symbol=mapping.get('futu_symbol'),source=source,
                    reason=('不同原生资产范围的独立标的，不转移分类、信号或交易资格' if other_scope else '同资产范围对应不同平台 ID，未将两者合并'),
                    mapped_cached_rows=[dict(source=s,asOfDate=r.get('asOfDate'),asset=r.get('asset'),
                        tickerName=r.get('tickerName'),tickerSymbol=r.get('tickerSymbol'),
                        applicable=(day(r.get('asOfDate'))==day(target) and bool(day(target))))
                        for r,s in sources.raw if str(r['tmId'])==str(other)]))
        if row['identity_gaps'] and not exact_maps:
            row['conflicts'].append('当前榜单与同名证券对应不同平台记录，尚无精确对应证明，不能借用同名证券的交易资格')
        for rawfield in ('trendStrengthGlobalCurr',):
            choices={str(r[rawfield]) for r,s in current if r.get(rawfield) is not None}
            if len(choices)==1:row['global_strength']=choices.pop()
        strength_proof=evidence.get((p_path or '')+'/strength',{})
        if (not choices and p_path and strength_proof.get('state')=='verified'
            and valid_id(strength_proof.get('identity')) and str(strength_proof['identity'])==row['identity']
            and strength_proof.get('market')==owner_asset
            and strength_proof.get('instrument_type')==p_asset.get('instrument_type')
            and day(target) and day(strength_proof.get('data_date'))==day(target)
            and p_asset.get('data_date')==target and nonempty(strength_proof.get('source'))
            and nonempty(strength_proof.get('version')) and strength_proof.get('value')==p_asset.get('strength')):
            row['global_strength']=p_asset.get('strength')
        # Optional run-specific visual evidence is retained separately. Page-update time is not quote date.
        for visual,source in sources.visual:
            if 'asset_notes' in visual:
                note=visual['asset_notes'].get(slot['group'])
                if note:
                    texts=[]
                    def flatten(x):
                        if isinstance(x,list):
                            for y in x:flatten(y)
                        elif isinstance(x,str):texts.append(x)
                    flatten(note)
                    relevant=[t for t in texts if re.search(r'(?<![A-Za-z0-9_])'+re.escape(slot['code'])+r'(?![A-Za-z0-9_])',t) or (len(slot['name'])>2 and slot['name'] in t)]
                    if relevant:
                        visual_source=source+'#asset_notes.'+slot['group']
                        row['observations'].append(dict(source=visual_source,observed_at=visual.get('observed_at'),text=relevant,data_date=None))
                        # The original observed text supplies membership/product facts, not HTML rank/labels.
                        full=' '.join(texts)
                        product=None;market=None;exclusion=None
                        if '代码为认沽合约' in full and slot['code'] in set(re.findall(r'([A-Z]+\d{4}-[CP]-\d+)（',full)):
                            product='option';market='股指期权'
                        elif '认沽系列' in full and slot['section']=='大类直属' and slot['code'] in ' '.join(texts[:2]):
                            product='option_series';market='股指期权';exclusion='页面为期权系列，尚非具备独立身份和行情日的具体合约'
                        elif ('沪金合约' in full or '直属品种带' in full) and slot['section']=='大类直属':
                            product='future';market='CN_FUTURES';exclusion='本期已发布日报技能不将期货列入开仓名单'
                        elif '收益率序列' in full and slot['section']=='大类直属':
                            product='yield_series';market='US_REFERENCE';exclusion='页面记录为国债收益率序列，不是可直接开仓的债券或基金'
                        elif '成分页' in full and '汇率' in full and slot['section']=='大类直属':
                            product='reference_fx';market='FX_REFERENCE';exclusion='已核对参考汇率，尚无对应可交易合约，不能将该参考序列当作开仓标的'
                        elif '未上市' in full or ('未上市公司'==slot['group'] and '行业' in full):
                            product='unlisted_equity';market='PRIVATE_EQUITY';exclusion='已核对未上市公司或行业组，本期不是可交易的上市证券'
                        if product and not valid_id(identifier):
                            row.update(identity='visual:'+market+':'+slot['code'],market=market,instrument_type=product)
                        if product and key_for_visual(row):
                            target_asset={'option':'股指期权','option_series':'股指期权','future':'商品期货'}.get(product)
                            if not row.get('target_day') and target_asset in targets:
                                row['target_day']=targets[target_asset]
                                row['target_source']=target_sources.get(target_asset)
                            put('membership',True,visual_source,None,membership_kind='visually observed current path')
                            if exclusion:
                                put('eligibility',False,visual_source,None)
                                row.setdefault('negative_reasons',{})['eligibility']=exclusion

            for index,vr in enumerate(visual.get('records',[])):
                if frozen and (
                    vr.get('report_date') != report_day
                    or vr.get('direction') != row['direction']
                ):
                    continue
                visual_ref=source+f'#records[{index}]' if frozen and '#' not in source else source
                if vr.get('group')!=slot['group'] or vr.get('code')!=slot['code']:continue
                if (str(vr.get('identity'))!=row['identity'] or vr.get('market')!=actual_market or vr.get('instrument_type')!=kind):continue
                row['observations'].append(dict(source=visual_ref,record=vr))
                if vr.get('_original_frames'):
                    row.setdefault('native_sources',[]).extend(vr['_original_frames'])
                if vr.get('removed') is True and day(vr.get('data_date'))==day(target) and day(target):
                    put('membership',False,visual_ref,target)
                    if frozen:
                        row['withdrawn']=True
                if frozen and vr.get('state') in ('withdrawn','removed') and vr.get('data_date')==target:
                    row['withdrawn']=True
                if frozen and vr.get('state')=='verified' and vr.get('data_date')==target:
                    row['actual_day']=target
                for field in ('membership','previous','current','labels','eligibility'):
                    if vr.get('state')=='verified' and day(vr.get('data_date'))==day(target) and day(target) and field in vr:
                        if field=='eligibility' and owner_asset=='加密币' and vr.get('direction')!=row['direction']:
                            continue
                        if frozen and vr[field] is None:
                            continue
                        if field=='eligibility':
                            current_eligibility=row['facts'].get(field,{})
                            if current_eligibility.get('value') is False and current_eligibility.get('eligibility_scope','report_policy')!='spot_shortability':
                                continue  # A forced report exclusion is not erased by spot/positive observations.
                            put(field,vr[field],visual_ref,target,eligibility_scope=vr.get('eligibility_scope','report_policy'))
                            if vr[field] is False and nonempty(vr.get('eligibility_reason')):
                                row.setdefault('negative_reasons',{})['eligibility']=vr['eligibility_reason']
                        else:
                            prior=row['facts'].get(field,{})
                            if frozen and prior and field=='labels':
                                left,right=prior.get('value'),vr[field]
                                compatible=(isinstance(left,list) and isinstance(right,list)
                                            and all(nonempty(label) for label in (*left,*right))
                                            and (set(left)<=set(right) if prior.get('event_only') else set(left)==set(right)))
                            else:
                                compatible=not prior or prior.get('value')==vr[field] or (
                                    field=='labels' and prior.get('event_only') is True
                                    and set(prior.get('value',[]))<=set(vr[field])
                                )
                            if not compatible:row['conflicts'].append('同身份同适用日期的'+field+'来源不一致')
                            elif not frozen or vr[field] is not None:put(field,vr[field],visual_ref,target)
                if vr.get('_invalid_temperature') is True and day(vr.get('data_date'))==day(target) and day(target):
                    msg='同身份同适用日期的current格式无效'
                    if msg not in row['conflicts']:
                        row['conflicts'].append(msg)
                if vr.get('state')=='verified' and day(target) and vr.get('data_date')==target:
                    if type(vr.get('spot_shortable')) is bool:
                        put('spot_shortable',vr['spot_shortable'],visual_ref,target)
                    if vr.get('reader_route')=='contract_short' and vr.get('direction')==row['direction']=='short':
                        row['explicit_reader_route_source']=visual_ref
        for pf,field in [('trend','current'),('signal_events','labels')]:
            if pf not in certified_fields:
                continue
            proof=certified_fields[pf]
            projected_value=p_asset.get('_recorded_own_labels',proof['value']) if pf=='signal_events' else proof['value']
            event_only=pf=='signal_events' and '_recorded_own_labels' not in p_asset
            prior=row['facts'].get(field)
            if prior is not None:
                compatible=prior['value']==projected_value
                if field=='labels':
                    valid_labels=all(
                        isinstance(v,list) and all(nonempty(label) for label in v)
                        for v in (prior['value'],projected_value)
                    )
                    compatible=valid_labels and (
                        set(projected_value)<=set(prior['value']) if event_only
                        else set(projected_value)==set(prior['value'])
                    )
                if not compatible:
                    msg='同身份同适用日期的'+field+'原始与认证来源不一致'
                    if msg not in row['conflicts']:
                        row['conflicts'].append(msg)
        # Evaluate certified watch_eligible after merging visual labels while preserving explicit exclusions.
        current_elig=row['facts'].get('eligibility',{})
        has_report_elig=(
            'eligibility' in row['facts']
            and current_elig.get('eligibility_scope','report_policy')!='spot_shortability'
        )
        if (
            (owner_asset!='加密币' or p_direction==row['direction'])
            and eligibility is not False
            and current_elig.get('value') is not False
            and not has_report_elig
            and p_asset.get('watch_eligible') is True
            and p_asset.get('platform_match_verified') is True
            and p_asset.get('data_date')==target
            and 'labels' in row['facts']
            and valid_id(identifier)
            and actual_market
            and kind
        ):
            eligibility=True
            elig_source=str(protected['projection_sha256'])+'#'+p_path+'/watch_eligible'
            put('eligibility',True,elig_source,target,policy='released daily skill product/side scope')
        # Reader contract policy is authorization for observation, never a tradability receipt.
        explicit_route=row.get('explicit_reader_route_source')
        if p_path and p_asset.get('reader_route')=='contract_short' and p_direction==row['direction']=='short' and p_asset.get('data_date')==target:
            explicit_route=str(protected['projection_sha256'])+'#'+p_path+'/reader_route'
        if row['direction']=='short' and (owner_asset=='加密币' or explicit_route):
            row['observation_route']=dict(policy=CONTRACT_SHORT_POLICY,state='authorized',mode='contract_short',
                identity=row['identity'],market=row['market'],instrument_type=row['instrument_type'],
                scope_date=report_day,version=revision,source=explicit_route or 'approved-private-reader-policy:entry04',
                underlying_shortability_required=False)
            row['requires_native_classification']=bool(owner_asset=='加密币' and row['separate_instruments'] and native_subcategory is None)
            final_eligibility=row['facts'].get('eligibility',{})
            row['contract_product_scope_pending']=bool(kind=='ETF' and eligibility is None and not (
                final_eligibility.get('value') is True and final_eligibility.get('eligibility_scope','report_policy')!='spot_shortability'))
        for removed in sources.removals:
            if removed['group']==row['group'] and removed['code']==row['code']:
                put('membership',False,removed['source'],None,removed_observation=removed)
        if not value(row,'display_events'):
            from render_report import LEGACY_EVENT_NAMES, verified_event_names
            labels=value(row,'labels')
            names=list(dict.fromkeys(n for n in verified_event_names(labels or []) if n in LEGACY_EVENT_NAMES))
            if names:put('display_events',names,row['facts']['labels']['source'],target)
        from trend_v3.paper_evidence import parent_class_entry_gap
        parent_gap = parent_class_entry_gap(projection, row)
        if parent_gap:
            row['parent_entry_gap'] = parent_gap
        rows.append(row)
    attach_class_page_evidence(rows,sources)
    return rows


def private_version():
    """Bind the installed adapter, policy and reader code as one candidate."""
    digest = sha256()
    for name in ("generate.py", "build_input.py", "entry_groups.py", "html_dom.py"):
        digest.update(name.encode() + b"\0")
        digest.update(sha256(Path(__file__).with_name(name).read_bytes()).digest())
    return digest.hexdigest()


def revision_source(directory, identifier):
    if not isinstance(identifier, str):
        return None
    label = Path(identifier.split("#", 1)[0])
    if label.is_absolute() or ".." in label.parts:
        return None
    if label.parts[:1] == ("_evidence",):
        label = Path(*label.parts[1:])
    prefix = (directory.parent.name, directory.name)
    if label.parts[:2] == prefix:
        label = Path(*label.parts[2:])
    elif len(label.parts) != 1:
        return None
    if label.suffix != ".json" or label.name in (
        "reader-projection.json",
        "selection-draft.json",
        "selection-evidence.json",
        "report-verification.json",
        "fees.json",
    ):
        return None
    return directory / label


FRAME_FIELDS = (
    "detail_source",
    "class_page_source",
    "signal_row_source",
    "exact_search_source",
)


def visual_frame_path(day_root, reference):
    if not isinstance(reference, str):
        return None
    frame = Path(reference.split("#", 1)[0])
    if frame.parts[:1] != ("frames",) or len(frame.parts) < 2 or ".." in frame.parts:
        return None
    return day_root / frame


def retain_visual_frame(sources, day_root, reference):
    from trend_v3.paper_authority import private_bytes

    frame = visual_frame_path(day_root, reference)
    if frame is None:
        return None
    try:
        if str(frame) not in sources.hashes:
            raw = private_bytes(frame)
            if not raw:
                return None
            sources.hashes[str(frame)] = sha256(raw).hexdigest()
    except (OSError, ValueError):
        return None
    return str(frame)


def _visual_product_family(kind, canonical_market):
    if not nonempty(kind):
        return None
    lower = kind.strip().lower()
    if lower in ("future", "futures"):
        return "future"
    if lower == "etf":
        return "etf"
    if lower == "stock":
        return "stock"
    if lower == "option":
        return "option"
    if canonical_market in ("CRYPTO", "CC") and lower in (
        "crypto", "spot", "crypto spot", "platform_asset", "crypto_tradfi",
    ):
        return "crypto"
    return lower


def _board_row_direction_ok(board_row, direction):
    from trend_v3.paper_evidence import decimal, parent_temperature_direction_ok

    if not isinstance(board_row, dict):
        return True
    score = decimal(board_row.get("strength"))
    if score is None or not 0 <= score <= 100:
        return False
    if direction == "long" and score < 80:
        return False
    if direction == "short" and score > 20:
        return False
    if "temperature" in board_row:
        return parent_temperature_direction_ok(
            board_row.get("temperature"), direction, board_row,
        )
    return True


def _active_option_series(members):
    if not isinstance(members, list):
        return None
    identities = {}
    for row in members:
        if not isinstance(row, dict):
            continue
        if row.get("removed") is True or row.get("isRemoved") is True:
            continue
        kind = row.get("instrument_type")
        if kind != "option_series" and row.get("requires_series_drilldown") is not True:
            continue
        signals = row.get("signals")
        if not isinstance(signals, list) or not {"温转热", "凉转寒"}.intersection(signals):
            continue
        market = row.get("market")
        instrument_id = row.get("instrument_id")
        if not all(nonempty(v) for v in (market, kind)) or not (
            nonempty(instrument_id) or valid_id(instrument_id)
        ):
            return None
        name = row.get("name").strip() if nonempty(row.get("name")) else str(instrument_id).strip()
        if name in identities:
            return None
        identities[name] = [market, kind, str(instrument_id)]
    return identities


def _has_option_series_rows(members):
    return isinstance(members, list) and any(
        isinstance(row, dict)
        and row.get("removed") is not True
        and row.get("isRemoved") is not True
        and (
            row.get("instrument_type") == "option_series"
            or row.get("requires_series_drilldown") is True
        )
        for row in members
    )


def _active_class_manifest_binding(metadata, group_name, active_class, *, subpool_directory):
    from trend_v3.paper_evidence import instant

    first_at = instant(active_class.get("first_observed_at"))
    last_at = instant(active_class.get("observed_at"))
    raw_scans = metadata.get("member_observations")
    candidates = []
    if isinstance(raw_scans, list):
        for entry in raw_scans:
            if not isinstance(entry, dict):
                continue
            entry_at = instant(entry.get("observed_at"))
            if (
                entry.get("group") != group_name
                or entry.get("version") != active_class.get("version")
                or entry.get("row_date") != active_class.get("row_date")
                or bool(entry.get("subpool_directory")) is not subpool_directory
                or entry_at is None
                or (first_at is not None and entry_at < first_at)
                or (last_at is not None and entry_at > last_at)
            ):
                continue
            candidates.append(entry)
    dir_scan = None
    for entry in reversed(candidates):
        if (
            entry.get("complete") is True
            and entry.get("observed_at") == active_class.get("observed_at")
            and entry.get("page_timestamp") == active_class.get("page_timestamp")
        ):
            dir_scan = entry
            break
    if dir_scan is None:
        dir_scan = active_class if not isinstance(raw_scans, list) else None
    if dir_scan is None:
        return None, None, True
    if subpool_directory:
        return (
            dir_scan.get("manifest_observed_at", dir_scan.get("observed_at")),
            dir_scan.get("manifest_page_timestamp", dir_scan.get("page_timestamp")),
            False,
        )
    series = _active_option_series(dir_scan.get("members"))
    if series is None:
        return None, None, True
    dir_at = instant(dir_scan.get("observed_at"))
    conflict = any(
        entry.get("complete") is True
        and instant(entry.get("observed_at")) == dir_at
        and _active_option_series(entry.get("members")) != series
        for entry in candidates
    )
    manifest_at = dir_scan.get("observed_at")
    manifest_page = dir_scan.get("page_timestamp")
    anchor_raw = dir_scan.get("manifest_observed_at")
    anchor_at = instant(anchor_raw)
    if (
        "manifest_observed_at" in dir_scan
        and anchor_at is not None
        and dir_at is not None
        and anchor_at < dir_at
        and any(
            earlier.get("complete") is True
            and earlier.get("observed_at") == anchor_raw
            and earlier.get("page_timestamp") == dir_scan.get("manifest_page_timestamp")
            and _active_option_series(earlier.get("members")) == series
            for earlier in candidates
            if instant(earlier.get("observed_at")) == anchor_at
        )
        and not any(
            earlier.get("complete") is True
            and instant(earlier.get("observed_at")) == anchor_at
            and _active_option_series(earlier.get("members")) != series
            for earlier in candidates
        )
    ):
        manifest_at = anchor_raw
        manifest_page = dir_scan.get("manifest_page_timestamp")
    return manifest_at, manifest_page, conflict


def _resolved_member_matches(
    candidates, owner_str, canonical, family, code, data_date, signals,
):
    from trend_v3.paper_evidence import BRIDGE_MARKETS

    if not isinstance(candidates, list):
        return False
    for row in candidates:
        if not isinstance(row, dict):
            continue
        if row.get("removed") is True or row.get("isRemoved") is True:
            continue
        row_owner = row.get("instrument_id")
        if not valid_id(row_owner) or str(row_owner) != owner_str:
            continue
        row_market = BRIDGE_MARKETS.get(row.get("market"), row.get("market"))
        row_family = _visual_product_family(row.get("instrument_type"), canonical)
        row_code = row.get("code") if nonempty(row.get("code")) else str(row_owner)
        row_signals = row.get("signals")
        if (
            row_market == canonical
            and row_family == family
            and row_code == code
            and day(row.get("data_date")) == data_date
            and isinstance(row_signals, list)
            and list(row_signals) == list(signals)
        ):
            return True
    return False


def _strict_member_targets_for(row_date, member_targets):
    if not isinstance(member_targets, dict) or not member_targets:
        return False
    return set(member_targets) != {"BOARD"} or day(member_targets.get("BOARD")) != row_date


def _member_target_for_market(member_targets, market, default=None):
    from trend_v3.market_calendars import cash_calendar_market

    if not isinstance(member_targets, dict) or not member_targets or not nonempty(market):
        return default
    family = cash_calendar_market(market)
    matches = {
        day(target)
        for label, target in member_targets.items()
        if nonempty(label) and cash_calendar_market(label) == family
    }
    if not matches:
        return default
    if None in matches or len(matches) != 1:
        return None
    return matches.pop()


def _no_class_scope_key(bucket, scan):
    group_name = scan.get("group")
    ver = json.dumps(scan.get("version"), ensure_ascii=False, sort_keys=True)
    row_date = scan.get("row_date")
    if bucket == "member_observations":
        return (bucket, group_name, ver, row_date)
    sub_name = scan.get("subpool" if bucket == "subpool_observations" else "series")
    return (
        bucket,
        group_name,
        ver,
        row_date,
        sub_name,
        scan.get("manifest_observed_at"),
        scan.get("manifest_page_timestamp"),
    )


def _select_active_visual_scans(bucket, scans, metadata, active_classes, board_rows, cutoff):
    from trend_v3.paper_evidence import instant

    matched = []
    latest_complete_by_scope = {}
    no_class_by_scope = defaultdict(list)
    for scan_index, scan in enumerate(scans):
        if not isinstance(scan, dict) or scan.get("subpool_directory") is True:
            continue
        scan_at = instant(scan.get("observed_at"))
        group_name = scan.get("group")
        if scan_at is None or scan_at > cutoff or not nonempty(group_name):
            continue
        proxy_mode = (
            scan.get("proxy_mode")
            if "proxy_mode" in scan
            else (scan.get("subpool_spec") or {}).get("proxy_mode")
        )
        if proxy_mode not in (None, "direct"):
            continue
        board_row = board_rows.get(group_name)
        if isinstance(board_row, dict):
            direction_since = instant(board_row.get("direction_since"))
            if direction_since is not None and scan_at < direction_since:
                continue
        if active_classes is None:
            no_class_by_scope[_no_class_scope_key(bucket, scan)].append(
                (scan_at, scan_index, scan)
            )
            continue
        active_class = active_classes.get(group_name)
        if not isinstance(active_class, dict) or active_class.get("status") not in (
            "complete", "partial",
        ):
            continue
        if (
            scan.get("version") != active_class.get("version")
            or scan.get("row_date") != active_class.get("row_date")
        ):
            continue
        subpool_cov = active_class.get("subpool_coverage")
        if bucket == "member_observations":
            if subpool_cov is not None:
                continue
            first_at = instant(active_class.get("first_observed_at"))
            last_at = instant(active_class.get("observed_at"))
            if (first_at is not None and scan_at < first_at) or (
                last_at is not None and scan_at > last_at
            ):
                continue
            if active_class.get("complete") is True:
                if (
                    scan.get("complete") is not True
                    or scan.get("observed_at") != active_class.get("observed_at")
                    or scan.get("page_timestamp") != active_class.get("page_timestamp")
                ):
                    continue
                latest_complete_by_scope[(group_name, None)] = (scan_index, scan, scan_at)
            else:
                matched.append((scan_index, scan, scan_at))
        elif bucket == "subpool_observations":
            if not isinstance(subpool_cov, dict) or scan.get("complete") is not True:
                continue
            if proxy_mode != "direct":
                continue
            subpool = scan.get("subpool")
            if not nonempty(subpool) or subpool not in (
                subpool_cov.get("completed_subpools") or ()
            ):
                continue
            if any(
                scan.get(key) != subpool_cov.get(key)
                for key in ("directory_group", "breadcrumb")
            ):
                continue
            if isinstance(active_class.get("members"), list):
                l2_matches = [
                    row
                    for row in active_class["members"]
                    if isinstance(row, dict)
                    and row.get("removed") is not True
                    and row.get("isRemoved") is not True
                    and row.get("name") == subpool
                ]
                if len(l2_matches) != 1 or l2_matches[0].get("inverse_proxy") is True:
                    continue
                l2 = l2_matches[0]
                expected_identity = [
                    l2.get("market"), l2.get("instrument_type"), l2.get("instrument_id"),
                ]
                if scan.get("subpool_identity") != expected_identity:
                    continue
            manifest_at, manifest_page, conflict = _active_class_manifest_binding(
                metadata, group_name, active_class, subpool_directory=True,
            )
            if conflict:
                continue
            if manifest_at is not None:
                manifest_instant = instant(manifest_at)
                if (
                    scan.get("manifest_observed_at") != manifest_at
                    or manifest_instant is None
                    or scan_at < manifest_instant
                ):
                    continue
            if manifest_page is not None and scan.get("manifest_page_timestamp") != manifest_page:
                continue
            latest_complete_by_scope[(group_name, subpool)] = (scan_index, scan, scan_at)
        elif bucket == "series_observations":
            if subpool_cov is not None or scan.get("complete") is not True:
                continue
            series_name = scan.get("series")
            if series_name in (active_class.get("pending_series") or ()):
                continue
            active_members = active_class.get("members")
            series_id = scan.get("series_identity")
            is_option_mode = (
                _has_option_series_rows(active_members)
                or (
                    isinstance(series_id, list)
                    and len(series_id) == 3
                    and series_id[1] == "option_series"
                )
                or any(
                    isinstance(m, dict)
                    and str(m.get("instrument_type", "")).strip().lower() == "option"
                    for m in (scan.get("members") or ())
                )
            )
            if isinstance(active_members, list) and is_option_mode:
                active_series = _active_option_series(active_members)
                if (
                    active_series is None
                    or not nonempty(series_name)
                    or series_name not in active_series
                    or series_id != active_series[series_name]
                ):
                    continue
                manifest_at, manifest_page, conflict = _active_class_manifest_binding(
                    metadata, group_name, active_class, subpool_directory=False,
                )
                if conflict:
                    continue
                if (
                    manifest_page is not None
                    and scan.get("manifest_page_timestamp", scan.get("page_timestamp"))
                    != manifest_page
                ):
                    continue
                if manifest_at is not None:
                    manifest_instant = instant(manifest_at)
                    if (
                        scan.get("manifest_observed_at", manifest_at) != manifest_at
                        or manifest_instant is None
                        or scan_at < manifest_instant
                    ):
                        continue
            elif isinstance(active_members, list):
                if nonempty(series_name) and not any(
                    isinstance(row, dict)
                    and row.get("removed") is not True
                    and row.get("isRemoved") is not True
                    and row.get("instrument_type") == "futures_series"
                    and (row.get("name") or row.get("instrument_id")) == series_name
                    for row in active_members
                ):
                    continue
                active_page = active_class.get("page_timestamp")
                if (
                    active_page is not None
                    and scan.get("manifest_page_timestamp", scan.get("page_timestamp"))
                    != active_page
                ):
                    continue
                manifest_instant = instant(scan.get("manifest_observed_at"))
                if manifest_instant is not None and scan_at < manifest_instant:
                    continue
            latest_complete_by_scope[(group_name, series_name)] = (scan_index, scan, scan_at)
    if active_classes is None:
        for scope_key, items in no_class_by_scope.items():
            items.sort(key=lambda item: (item[0], item[1]))
            complete_items = [item for item in items if item[2].get("complete") is True]
            if complete_items:
                best_at, best_idx, best_scan = complete_items[-1]
                latest_complete_by_scope[scope_key] = (best_idx, best_scan, best_at)
            else:
                for item_at, item_idx, item_scan in items:
                    matched.append((item_idx, item_scan, item_at))
    matched.extend(latest_complete_by_scope.values())
    matched.sort(key=lambda item: item[0])
    return matched


def _later_scope_matches(bucket, later_scan, base_scan):
    if (
        later_scan.get("group") != base_scan.get("group")
        or later_scan.get("version") != base_scan.get("version")
        or later_scan.get("row_date") != base_scan.get("row_date")
    ):
        return False
    if bucket == "member_observations":
        return True
    key_name = "subpool" if bucket == "subpool_observations" else "series"
    return (
        later_scan.get(key_name) == base_scan.get(key_name)
        and later_scan.get("manifest_observed_at") == base_scan.get("manifest_observed_at")
        and later_scan.get("manifest_page_timestamp")
        == base_scan.get("manifest_page_timestamp")
    )


def _frames_available(day_root, scan, member):
    from trend_v3.paper_authority import private_bytes

    raw_refs = [
        member[key]
        for key in ("source", "detail_source")
        if member.get(key) is not None
    ]
    if raw_refs:
        if not all(isinstance(r, str) and r.startswith("frames/") for r in raw_refs):
            return False
        frame_refs = raw_refs
    elif isinstance(scan.get("source"), str) and scan["source"].startswith("frames/"):
        frame_refs = [scan["source"]]
    else:
        return False
    for ref in frame_refs:
        frame = visual_frame_path(day_root, ref)
        if frame is None:
            return False
        try:
            if not private_bytes(frame):
                return False
        except (OSError, ValueError):
            return False
    return True


def _resolve_retained_frames(sources, day_root, scan, member):
    raw_refs = [
        member[key]
        for key in ("source", "detail_source")
        if member.get(key) is not None
    ]
    if raw_refs:
        if not all(isinstance(r, str) and r.startswith("frames/") for r in raw_refs):
            return [], False
        frame_refs = raw_refs
    elif isinstance(scan.get("source"), str) and scan["source"].startswith("frames/"):
        frame_refs = [scan["source"]]
    else:
        return [], False
    retained_frames = [
        retain_visual_frame(sources, day_root, ref)
        for ref in frame_refs
    ]
    if not retained_frames or not all(retained_frames):
        return [], False
    return frame_refs, True


def ingest_hourly_visual_scans(
    sources, source, metadata, directory, selection, projection, cutoff,
):
    """Bridge verified hourly_visual direct/subpool/series member scans in frozen pure-visual mode."""
    from trend_v3.paper_evidence import BRIDGE_MARKETS, SIGNALS, bridge_projection, instant

    if not isinstance(metadata, dict):
        return
    report_day = selection["report_date"]
    cards = list(bridge_projection(projection))
    active_classes = metadata.get("classes") if isinstance(metadata.get("classes"), dict) else None
    board_rows = {
        r["name"]: r
        for r in ((metadata.get("board") or {}).get("rows") or [])
        if isinstance(r, dict) and nonempty(r.get("name"))
    }
    scope_entries = defaultdict(dict)
    scope_supplements = defaultdict(lambda: defaultdict(list))
    superseded_candidates = {}
    for bucket in ("member_observations", "subpool_observations", "series_observations"):
        scans = metadata.get(bucket)
        if not isinstance(scans, list):
            continue
        if active_classes is not None:
            for scan_index, scan in enumerate(scans):
                if not isinstance(scan, dict) or scan.get("subpool_directory") is True:
                    continue
                scan_at = instant(scan.get("observed_at"))
                group_name = scan.get("group")
                if scan_at is None or scan_at > cutoff or not nonempty(group_name):
                    continue
                active_class = active_classes.get(group_name)
                if (
                    not isinstance(active_class, dict)
                    or active_class.get("status") != "complete"
                    or active_class.get("complete") is not True
                    or scan.get("version") != active_class.get("version")
                    or scan.get("row_date") != active_class.get("row_date")
                ):
                    continue
                members = scan.get("members")
                if not isinstance(members, list):
                    continue
                for member_index, member in enumerate(members):
                    if not isinstance(member, dict):
                        continue
                    owner = member.get("instrument_id")
                    market = member.get("market")
                    kind = member.get("instrument_type")
                    if not valid_id(owner) or not all(nonempty(v) for v in (market, kind)):
                        continue
                    canonical = BRIDGE_MARKETS.get(market, market)
                    family = _visual_product_family(kind, canonical)
                    if family is None:
                        continue
                    superseded_candidates[(group_name, canonical, family, str(owner))] = (
                        bucket, scan_index, member_index, "members", scan, member,
                    )
        active_scans = _select_active_visual_scans(
            bucket, scans, metadata, active_classes, board_rows, cutoff,
        )
        if active_classes is None:
            active_no_class_complete = {
                _no_class_scope_key(bucket, scan): (scan_at, scan_index)
                for scan_index, scan, scan_at in active_scans
                if scan.get("complete") is True
            }
            for scan_index, scan in enumerate(scans):
                if not isinstance(scan, dict) or scan.get("subpool_directory") is True:
                    continue
                scan_at = instant(scan.get("observed_at"))
                group_name = scan.get("group")
                if scan_at is None or scan_at > cutoff or not nonempty(group_name):
                    continue
                nck = _no_class_scope_key(bucket, scan)
                if nck not in active_no_class_complete:
                    continue
                base_at, base_idx = active_no_class_complete[nck]
                is_earlier = (
                    scan_at < base_at if scan_at != base_at else scan_index < base_idx
                )
                if not is_earlier:
                    continue
                members = scan.get("members")
                if not isinstance(members, list):
                    continue
                for member_index, member in enumerate(members):
                    if not isinstance(member, dict):
                        continue
                    owner = member.get("instrument_id")
                    market = member.get("market")
                    kind = member.get("instrument_type")
                    if not valid_id(owner) or not all(nonempty(v) for v in (market, kind)):
                        continue
                    canonical = BRIDGE_MARKETS.get(market, market)
                    family = _visual_product_family(kind, canonical)
                    if family is None:
                        continue
                    superseded_candidates[(group_name, canonical, family, str(owner))] = (
                        bucket, scan_index, member_index, "members", scan, member,
                    )
        complete_bases = {}
        for scan_index, scan, scan_at in active_scans:
            group_name = scan.get("group")
            sub_scope = (
                _no_class_scope_key(bucket, scan)
                if active_classes is None
                else scan.get("subpool") if bucket == "subpool_observations"
                else scan.get("series") if bucket == "series_observations"
                else None
            )
            active_class = active_classes.get(group_name) if active_classes is not None else None
            scope_id = (bucket, group_name, sub_scope)
            if scan.get("complete") is True and (
                bucket != "member_observations"
                or not isinstance(active_class, dict)
                or active_class.get("complete") is True
            ):
                complete_bases[scope_id] = (scan_index, scan, scan_at)
            for field_name in ("members", "stale_members"):
                rows_list = scan.get(field_name)
                if not isinstance(rows_list, list):
                    continue
                for member_index, member in enumerate(rows_list):
                    if not isinstance(member, dict):
                        continue
                    is_removed = (
                        member.get("removed") is True or member.get("isRemoved") is True
                    )
                    if field_name == "members" and type(member.get("removed")) is not bool:
                        continue
                    owner = member.get("instrument_id")
                    market = member.get("market")
                    kind = member.get("instrument_type")
                    if not valid_id(owner) or not all(nonempty(v) for v in (market, kind)):
                        continue
                    member_at = member.get("observed_at")
                    if member_at is not None and (
                        instant(member_at) is None or instant(member_at) > cutoff
                    ):
                        continue
                    canonical = BRIDGE_MARKETS.get(market, market)
                    family = _visual_product_family(kind, canonical)
                    if family is None:
                        continue
                    owner_str = str(owner)
                    inst_subkey = (canonical, family, owner_str)
                    effective_at = instant(member_at) if member_at is not None else scan_at
                    code = member.get("code") if nonempty(member.get("code")) else owner_str
                    data_date = day(member.get("data_date"))
                    if field_name == "stale_members" and not is_removed:
                        scope_entries[scope_id][inst_subkey] = (
                            "present_unqualified",
                            effective_at, scan_index, member_index, field_name, scan, member,
                        )
                        continue
                    if is_removed:
                        if (
                            isinstance(active_class, dict)
                            and bucket == "member_observations"
                            and isinstance(active_class.get("members"), list)
                            and any(
                                isinstance(m, dict)
                                and m.get("removed") is not True
                                and m.get("isRemoved") is not True
                                and valid_id(m.get("instrument_id"))
                                and str(m.get("instrument_id")) == owner_str
                                and BRIDGE_MARKETS.get(m.get("market"), m.get("market"))
                                == canonical
                                and _visual_product_family(
                                    m.get("instrument_type"), canonical,
                                )
                                == family
                                for m in active_class["members"]
                            )
                        ):
                            continue
                        prior = scope_entries[scope_id].get(inst_subkey)
                        if prior is None or (effective_at, scan_index, member_index) >= (
                            prior[1], prior[2], prior[3],
                        ):
                            scope_entries[scope_id][inst_subkey] = (
                                "removed",
                                effective_at,
                                scan_index,
                                member_index,
                                field_name,
                                scan,
                                dict(member, removed=True),
                            )
                        continue
                    tag = "active"
                    if isinstance(active_class, dict):
                        if bucket == "member_observations" and "members" in active_class:
                            if not _resolved_member_matches(
                                active_class.get("members"),
                                owner_str, canonical, family, code, data_date,
                                member.get("signals"),
                            ):
                                continue
                        elif bucket == "subpool_observations":
                            subpool_cov = active_class.get("subpool_coverage") or {}
                            target_sig = (
                                scan.get("target_signal")
                                if "target_signal" in scan
                                else (scan.get("subpool_spec") or {}).get("target_signal")
                            )
                            raw_signals = member.get("signals")
                            claims_hit = member.get("hit") is True or (
                                nonempty(target_sig)
                                and isinstance(raw_signals, list)
                                and target_sig in raw_signals
                            )
                            if claims_hit and not _resolved_member_matches(
                                subpool_cov.get("direct_hits"),
                                owner_str, canonical, family, code, data_date,
                                raw_signals,
                            ):
                                tag = "present_unqualified"
                    prior = scope_entries[scope_id].get(inst_subkey)
                    if prior is None or (effective_at, scan_index, member_index) >= (
                        prior[1], prior[2], prior[3],
                    ):
                        if (
                            prior is not None
                            and prior[0] == tag == "active"
                            and isinstance(prior[6], dict)
                            and _frames_available(directory.parent, prior[5], prior[6])
                            and not _frames_available(directory.parent, scan, member)
                            and member.get("signals") == prior[6].get("signals")
                            and member.get("data_date") == prior[6].get("data_date")
                            and (
                                member.get("temperature") is None
                                or (
                                    member.get("temperature")
                                    in ("冻", "寒", "凉", "平", "温", "热", "沸")
                                    and prior[6].get("temperature")
                                    in (None, member.get("temperature"))
                                )
                            )
                            and member.get("leveraged") is not True
                            and member.get("inverse_proxy") is not True
                        ):
                            continue
                        carried_member = member
                        new_self_risk = (
                            member.get("leveraged") is True
                            or member.get("inverse_proxy") is True
                        )
                        if (
                            prior is not None
                            and isinstance(prior[6], dict)
                            and (
                                prior[6].get("leveraged") is True
                                or prior[6].get("inverse_proxy") is True
                            )
                        ):
                            carried_member = dict(member)
                            if prior[6].get("leveraged") is True:
                                carried_member["leveraged"] = True
                            if prior[6].get("inverse_proxy") is True:
                                carried_member["inverse_proxy"] = True
                            if not new_self_risk:
                                carried_member["_carried_risk_origin"] = (
                                    prior[6].get("_carried_risk_origin")
                                    or (prior[2], prior[4], prior[3], prior[5], prior[6])
                                )
                            else:
                                carried_member.pop("_carried_risk_origin", None)
                        scope_entries[scope_id][inst_subkey] = (
                            tag,
                            effective_at,
                            scan_index,
                            member_index,
                            field_name,
                            scan,
                            carried_member,
                        )

        for scope_id, (base_index, base_scan, base_at) in complete_bases.items():
            later_candidates = []
            for later_index, later_scan in enumerate(scans):
                if not isinstance(later_scan, dict) or later_scan.get("subpool_directory") is True:
                    continue
                later_at = instant(later_scan.get("observed_at"))
                if later_at is None or later_at > cutoff:
                    continue
                proxy_mode = (
                    later_scan.get("proxy_mode")
                    if "proxy_mode" in later_scan
                    else (later_scan.get("subpool_spec") or {}).get("proxy_mode")
                )
                if proxy_mode not in (None, "direct"):
                    continue
                if not _later_scope_matches(bucket, later_scan, base_scan):
                    continue
                is_later = (
                    later_at > base_at if later_at != base_at else later_index > base_index
                )
                if is_later:
                    later_candidates.append((later_at, later_index, later_scan))
            later_candidates.sort(key=lambda item: (item[0], item[1]))
            for later_at, later_index, later_scan in later_candidates:
                for field_name in ("members", "stale_members"):
                    rows_list = later_scan.get(field_name)
                    if not isinstance(rows_list, list):
                        continue
                    for member_index, member in enumerate(rows_list):
                        if not isinstance(member, dict):
                            continue
                        is_removed = (
                            member.get("removed") is True or member.get("isRemoved") is True
                        )
                        if field_name == "members" and type(member.get("removed")) is not bool:
                            continue
                        owner = member.get("instrument_id")
                        market = member.get("market")
                        kind = member.get("instrument_type")
                        if not valid_id(owner) or not all(nonempty(v) for v in (market, kind)):
                            continue
                        member_at = member.get("observed_at")
                        if member_at is not None and (
                            instant(member_at) is None or instant(member_at) > cutoff
                        ):
                            continue
                        canonical = BRIDGE_MARKETS.get(market, market)
                        family = _visual_product_family(kind, canonical)
                        if family is None:
                            continue
                        inst_subkey = (canonical, family, str(owner))
                        eff_at = instant(member_at) if member_at is not None else later_at
                        if is_removed:
                            scope_supplements[scope_id].pop(inst_subkey, None)
                            scope_entries[scope_id][inst_subkey] = (
                                "removed",
                                eff_at,
                                later_index,
                                member_index,
                                field_name,
                                later_scan,
                                dict(member, removed=True),
                            )
                        elif field_name == "stale_members":
                            scope_supplements[scope_id].pop(inst_subkey, None)
                            scope_entries[scope_id][inst_subkey] = (
                                "present_unqualified",
                                eff_at,
                                later_index,
                                member_index,
                                field_name,
                                later_scan,
                                member,
                            )
                        else:
                            prior = scope_entries[scope_id].get(inst_subkey)
                            prior_had_risk = (
                                prior is not None
                                and isinstance(prior[6], dict)
                                and (
                                    prior[6].get("leveraged") is True
                                    or prior[6].get("inverse_proxy") is True
                                )
                            )
                            has_new_risk = (
                                member.get("leveraged") is True
                                or member.get("inverse_proxy") is True
                            )
                            if prior_had_risk or has_new_risk:
                                scope_supplements[scope_id].pop(inst_subkey, None)
                                merged_later = dict(member)
                                if prior_had_risk:
                                    if prior[6].get("leveraged") is True:
                                        merged_later["leveraged"] = True
                                    if prior[6].get("inverse_proxy") is True:
                                        merged_later["inverse_proxy"] = True
                                    if not has_new_risk:
                                        merged_later["_carried_risk_origin"] = (
                                            prior[6].get("_carried_risk_origin")
                                            or (
                                                prior[2],
                                                prior[4],
                                                prior[3],
                                                prior[5],
                                                prior[6],
                                            )
                                        )
                                    else:
                                        merged_later.pop("_carried_risk_origin", None)
                                scope_entries[scope_id][inst_subkey] = (
                                    "risk_exclusion_override",
                                    eff_at,
                                    later_index,
                                    member_index,
                                    field_name,
                                    later_scan,
                                    merged_later,
                                )
                                continue
                            if prior is not None and prior[0] == "active":
                                prior_member = prior[6]
                                same_signal_date = (
                                    member.get("signals") == prior_member.get("signals")
                                    and member.get("data_date")
                                    == prior_member.get("data_date")
                                )
                                if same_signal_date:
                                    new_temp = member.get("temperature")
                                    known_temps = set()
                                    if prior_member.get("temperature") is not None and _frames_available(
                                        directory.parent, prior[5], prior_member,
                                    ):
                                        known_temps.add(prior_member.get("temperature"))
                                    for prev_supp in scope_supplements[scope_id].get(
                                        inst_subkey, (),
                                    ):
                                        prev_m = prev_supp[6]
                                        if (
                                            prev_m.get("temperature") is not None
                                            and _frames_available(
                                                directory.parent, prev_supp[5], prev_m,
                                            )
                                        ):
                                            known_temps.add(prev_m.get("temperature"))
                                    adds_temp = (
                                        new_temp is not None
                                        and new_temp != prior_member.get("temperature")
                                    )
                                    disputes_temp = bool(
                                        new_temp is not None
                                        and known_temps
                                        and new_temp not in known_temps
                                    )
                                    adds_etf_1x = (
                                        member.get("leveraged") is False
                                        and member.get("inverse_proxy") is not True
                                        and prior_member.get("leveraged") is not False
                                    )
                                    if adds_temp or disputes_temp or adds_etf_1x:
                                        supp_member = dict(
                                            member,
                                            _supp_adds_temp=bool(adds_temp),
                                            _supp_disputes_prior_temp=bool(disputes_temp),
                                            _supp_adds_etf_1x=bool(adds_etf_1x),
                                        )
                                        scope_supplements[scope_id][inst_subkey].append((
                                            "supplement",
                                            eff_at,
                                            later_index,
                                            member_index,
                                            field_name,
                                            later_scan,
                                            supp_member,
                                        ))
                                    continue
                            scope_supplements[scope_id].pop(inst_subkey, None)
                            scope_entries[scope_id][inst_subkey] = (
                                "nonhit_override",
                                eff_at,
                                later_index,
                                member_index,
                                field_name,
                                later_scan,
                                member,
                            )

    grouped_by_instrument = defaultdict(list)
    supplements_by_instrument = defaultdict(list)
    for (bucket, group_name, sub_scope), inst_map in scope_entries.items():
        for (canonical, family, owner_str), entry in inst_map.items():
            inst_key = (group_name, canonical, family, owner_str)
            grouped_by_instrument[inst_key].append((bucket, sub_scope, *entry))
            for supp in scope_supplements[(bucket, group_name, sub_scope)].get(
                (canonical, family, owner_str), (),
            ):
                supplements_by_instrument[inst_key].append((bucket, sub_scope, *supp))

    emitted_entries = []
    covered_instruments = set()
    for inst_key, entries in grouped_by_instrument.items():
        group_name, canonical, family, owner_str = inst_key
        present = [
            e for e in entries
            if e[2] in (
                "active",
                "nonhit_override",
                "risk_exclusion_override",
                "present_unqualified",
            )
        ]
        removals = [e for e in entries if e[2] == "removed"]
        if present:
            covered_instruments.add(inst_key)
            dedup = {}
            for item in present:
                bucket, sub_scope, tag, eff_at, scan_idx, mem_idx, field_name, scan, member = item
                if tag == "present_unqualified":
                    continue
                sig_key = (
                    tag,
                    day(member.get("data_date")),
                    member.get("date_verified_by"),
                    tuple(member.get("signals") or ()) if isinstance(member.get("signals"), list) else None,
                    member.get("temperature"),
                    member.get("leveraged"),
                    member.get("inverse_proxy"),
                )
                prev = dedup.get(sig_key)
                item_verifiable = _frames_available(directory.parent, scan, member)
                prev_verifiable = (
                    _frames_available(directory.parent, prev[7], prev[8])
                    if prev is not None
                    else False
                )
                if prev is None or (
                    item_verifiable, eff_at, scan_idx, mem_idx,
                ) >= (
                    prev_verifiable, prev[3], prev[4], prev[5],
                ):
                    dedup[sig_key] = item
            emitted_entries.extend(dedup.values())
            supp_dedup = {}
            for supp_item in supplements_by_instrument.get(inst_key, ()):
                s_bucket, s_sub, s_tag, s_at, s_idx, m_idx, f_name, s_scan, s_mem = supp_item
                s_key = (
                    day(s_mem.get("data_date")),
                    s_mem.get("temperature"),
                    s_mem.get("leveraged"),
                    s_mem.get("inverse_proxy"),
                    bool(s_mem.get("_supp_disputes_prior_temp")),
                )
                prev_s = supp_dedup.get(s_key)
                s_verifiable = _frames_available(directory.parent, s_scan, s_mem)
                prev_s_verifiable = (
                    _frames_available(directory.parent, prev_s[7], prev_s[8])
                    if prev_s is not None
                    else False
                )
                if prev_s is None or (
                    s_verifiable, s_at, s_idx, m_idx,
                ) >= (
                    prev_s_verifiable, prev_s[3], prev_s[4], prev_s[5],
                ):
                    supp_dedup[s_key] = supp_item
            emitted_entries.extend(supp_dedup.values())
        elif removals:
            covered_instruments.add(inst_key)
            active_class = active_classes.get(group_name) if active_classes is not None else None
            has_direct_removal = any(e[0] == "member_observations" for e in removals)
            has_pending_siblings = isinstance(active_class, dict) and bool(
                active_class.get("pending_subpools")
                or ((active_class.get("subpool_coverage") or {}).get("pending_subpools"))
                or active_class.get("pending_series")
            )
            if has_direct_removal or not has_pending_siblings:
                latest_rem = max(removals, key=lambda e: (e[3], e[4], e[5]))
                emitted_entries.append(latest_rem)

    for inst_key, (
        bucket, scan_index, member_index, field_name, scan, member,
    ) in superseded_candidates.items():
        if inst_key in covered_instruments:
            continue
        emitted_entries.append((
            bucket,
            "__superseded__",
            "removed",
            instant(scan.get("observed_at")),
            scan_index,
            member_index,
            field_name,
            scan,
            dict(member, removed=True),
        ))

    for (
        bucket, _, tag, _, scan_index, member_index, field_name, scan, member,
    ) in emitted_entries:
        group_name = scan.get("group")
        owner_str = str(member.get("instrument_id"))
        canonical = BRIDGE_MARKETS.get(member.get("market"), member.get("market"))
        family = _visual_product_family(member.get("instrument_type"), canonical)
        code = member.get("code") if nonempty(member.get("code")) else owner_str
        removed = tag == "removed"
        raw_date = member.get("data_date")
        data_date = day(raw_date)
        fallback_nonhit_date = None
        if not removed and data_date is None and member.get("date_verified_by") == "page_close_floor":
            scan_row_date = day(scan.get("row_date"))
            mt = scan.get("member_targets")
            default_nonhit_date = (
                None if _strict_member_targets_for(scan_row_date, mt) else scan_row_date
            )
            fallback_nonhit_date = _member_target_for_market(
                mt, member.get("market"), default_nonhit_date,
            )
        candidate_date = data_date or fallback_nonhit_date
        matches = [
            (direction, group, asset)
            for _, direction, group, _, asset in cards
            if group["name"] == group_name
            and str(asset.get("instrument_id")) == owner_str
            and asset.get("code") == code
            and BRIDGE_MARKETS.get(asset.get("market"), asset.get("market")) == canonical
            and _visual_product_family(asset.get("instrument_type"), canonical) == family
            and (removed or (candidate_date is not None and asset.get("data_date") == candidate_date))
        ]
        group_keys = {(d, g["name"]) for d, g, _ in matches}
        if len(group_keys) != 1:
            continue
        direction, matched_group = next(iter(group_keys))
        if not _board_row_direction_ok(board_rows.get(group_name), direction):
            continue
        target_signal = (
            scan.get("target_signal")
            if "target_signal" in scan
            else (scan.get("subpool_spec") or {}).get("target_signal")
        )
        if target_signal is not None and target_signal != SIGNALS[direction][2]:
            continue
        matched_asset = matches[0][2]
        selected_kind = matched_asset.get("instrument_type") or member.get("instrument_type")
        effective_date = candidate_date or day(matched_asset.get("data_date")) or day(scan.get("row_date"))
        if not effective_date:
            continue
        locator_ref = f"{source}#$.{bucket}[{scan_index}].{field_name}[{member_index}]"
        if removed:
            sources.visual.append(
                (
                    {
                        "records": [
                            {
                                "code": code,
                                "identity": owner_str,
                                "market": canonical,
                                "instrument_type": selected_kind,
                                "group": matched_group,
                                "direction": direction,
                                "report_date": report_day,
                                "data_date": effective_date,
                                "state": "removed",
                                "removed": True,
                                "membership": False,
                            }
                        ]
                    },
                    locator_ref,
                )
            )
            continue
        signals = member.get("signals")
        if (
            member.get("state", "verified") != "verified"
            or member.get("verified") is False
            or not isinstance(signals, list)
            or not all(nonempty(s) for s in signals)
        ):
            continue
        has_opening_label = SIGNALS[direction][2] in signals
        if tag == "nonhit_override" and has_opening_label:
            continue
        row_data_date = data_date if has_opening_label else candidate_date
        if not row_data_date:
            continue
        frame_refs, frames_ok = _resolve_retained_frames(
            sources, directory.parent, scan, member,
        )
        lower_kind = str(selected_kind).lower()
        ordinary = lower_kind == "etf" and ordinary_etf(
            member, canonical, matched_group, scan.get("subpool"),
        )
        has_risk_exclusion = (
            member.get("leveraged") is True or member.get("inverse_proxy") is True
            or (lower_kind == "etf" and not ordinary)
        )
        raw_temp = member.get("temperature") if "temperature" in member else None
        has_valid_temp = raw_temp in ("冻", "寒", "凉", "平", "温", "热", "沸")
        has_invalid_temp = raw_temp is not None and not has_valid_temp
        if tag == "supplement":
            if has_invalid_temp and member.get("_supp_adds_temp") is True:
                sources.visual.append(
                    (
                        {
                            "records": [
                                {
                                    "code": code,
                                    "identity": owner_str,
                                    "market": canonical,
                                    "instrument_type": selected_kind,
                                    "group": matched_group,
                                    "direction": direction,
                                    "report_date": report_day,
                                    "data_date": row_data_date,
                                    "state": "verified",
                                    "_invalid_temperature": True,
                                }
                            ]
                        },
                        locator_ref,
                    )
                )
            if not frames_ok:
                if has_valid_temp and member.get("_supp_disputes_prior_temp") is True:
                    sources.visual.append(
                        (
                            {
                                "records": [
                                    {
                                        "code": code,
                                        "identity": owner_str,
                                        "market": canonical,
                                        "instrument_type": selected_kind,
                                        "group": matched_group,
                                        "direction": direction,
                                        "report_date": report_day,
                                        "data_date": row_data_date,
                                        "state": "verified",
                                        "current": raw_temp,
                                    }
                                ]
                            },
                            locator_ref,
                        )
                    )
                continue
            supp_extra = {}
            if has_valid_temp and member.get("_supp_adds_temp") is True:
                supp_extra["current"] = raw_temp
            if (
                member.get("_supp_adds_etf_1x") is True
                and ordinary
            ):
                supp_extra["eligibility"] = True
            if not supp_extra:
                continue
            sources.visual.append(
                (
                    {
                        "records": [
                            {
                                "code": code,
                                "identity": owner_str,
                                "market": canonical,
                                "instrument_type": selected_kind,
                                "group": matched_group,
                                "direction": direction,
                                "report_date": report_day,
                                "data_date": row_data_date,
                                "state": "verified",
                                "_original_frames": [
                                    str(directory.parent / ref) for ref in frame_refs
                                ],
                                **supp_extra,
                            }
                        ]
                    },
                    locator_ref,
                )
            )
            continue
        risk_origin = member.get("_carried_risk_origin")
        risk_locator_ref = locator_ref
        risk_orig_frames = []
        if has_risk_exclusion and isinstance(risk_origin, tuple) and len(risk_origin) == 5:
            o_sidx, o_field, o_midx, o_scan, o_mem = risk_origin
            risk_locator_ref = f"{source}#$.{bucket}[{o_sidx}].{o_field}[{o_midx}]"
            o_refs, o_ok = _resolve_retained_frames(
                sources, directory.parent, o_scan, o_mem,
            )
            if o_ok:
                risk_orig_frames = [str(directory.parent / ref) for ref in o_refs]
        risk_reason = (
            "已核实并非 1 倍直向 ETF"
            if lower_kind == "etf"
            else "已核实含杠杆或反向代理排除项"
        )
        if not frames_ok:
            if has_invalid_temp:
                sources.visual.append(
                    (
                        {
                            "records": [
                                {
                                    "code": code,
                                    "identity": owner_str,
                                    "market": canonical,
                                    "instrument_type": selected_kind,
                                    "group": matched_group,
                                    "direction": direction,
                                    "report_date": report_day,
                                    "data_date": row_data_date,
                                    "state": "verified",
                                    "_invalid_temperature": True,
                                }
                            ]
                        },
                        locator_ref,
                    )
                )
            if has_risk_exclusion:
                sources.visual.append(
                    (
                        {
                            "records": [
                                {
                                    "code": code,
                                    "identity": owner_str,
                                    "market": canonical,
                                    "instrument_type": selected_kind,
                                    "group": matched_group,
                                    "direction": direction,
                                    "report_date": report_day,
                                    "data_date": row_data_date,
                                    "state": "verified",
                                    "eligibility": False,
                                    "eligibility_reason": risk_reason,
                                    **(
                                        {"_original_frames": risk_orig_frames}
                                        if risk_orig_frames
                                        else {}
                                    ),
                                }
                            ]
                        },
                        risk_locator_ref,
                    )
                )
            continue
        extra = {}
        if has_valid_temp:
            extra["current"] = raw_temp
        elif has_invalid_temp:
            extra["_invalid_temperature"] = True
        if has_risk_exclusion and risk_locator_ref == locator_ref:
            extra["eligibility"] = False
            extra["eligibility_reason"] = risk_reason
        elif not has_risk_exclusion:
            if canonical in ("US", "HK", "CN") and lower_kind == "stock":
                extra["eligibility"] = not (canonical in ("CN", "HK") and direction == "short")
            elif ordinary and canonical in ("US", "HK"):
                extra["eligibility"] = not (canonical == "HK" and direction == "short")
        sources.visual.append(
            (
                {
                    "records": [
                        {
                            "code": code,
                            "identity": owner_str,
                            "market": canonical,
                            "instrument_type": selected_kind,
                            "group": matched_group,
                            "direction": direction,
                            "report_date": report_day,
                            "data_date": row_data_date,
                            "state": "verified",
                            "membership": True,
                            "labels": list(signals),
                            "_original_frames": [
                                str(directory.parent / ref) for ref in frame_refs
                            ],
                            **extra,
                        }
                    ]
                },
                locator_ref,
            )
        )
        if has_risk_exclusion and risk_locator_ref != locator_ref:
            sources.visual.append(
                (
                    {
                        "records": [
                            {
                                "code": code,
                                "identity": owner_str,
                                "market": canonical,
                                "instrument_type": selected_kind,
                                "group": matched_group,
                                "direction": direction,
                                "report_date": report_day,
                                "data_date": row_data_date,
                                "state": "verified",
                                "eligibility": False,
                                "eligibility_reason": risk_reason,
                                **(
                                    {"_original_frames": risk_orig_frames}
                                    if risk_orig_frames
                                    else {}
                                ),
                            }
                        ]
                    },
                    risk_locator_ref,
                )
            )


def ingest_intersections(sources, directory, selection, projection):
    """Bind the normal visual index to the original retained frames."""
    from trend_v3.paper_authority import private_bytes, strict_json
    from trend_v3.paper_evidence import (
        BRIDGE_MARKETS,
        bridge_projection,
        instant,
    )

    index = directory / "signal-evidence-index.json"
    try:
        raw = private_bytes(index)
        document = strict_json(raw)
    except (OSError, ValueError):
        return
    if not isinstance(document, dict) or not isinstance(
        document.get("certified_intersections"), list
    ):
        return
    report_day = selection["report_date"]
    if any(
        document.get(key, value) != value
        for key, value in (
            ("report_date", report_day),
            ("revision", selection["revision"]),
            ("cutoff", selection["cutoff"]),
        )
    ):
        return
    cutoff = instant(selection["cutoff"])
    cards = list(bridge_projection(projection))
    for index_number, record in enumerate(document["certified_intersections"]):
        if not isinstance(record, dict):
            continue
        observed = instant(record.get("observed_at"))
        owner = record.get("instrument_id")
        market = record.get("market")
        kind = record.get("instrument_type")
        code = record.get("code")
        if (
            not valid_id(owner)
            or not all(nonempty(value) for value in (market, kind, code))
            or observed is None
            or observed > cutoff
            or not day(record.get("data_date"))
            or record.get("state", "verified") != "verified"
            or record.get("verified") is False
            or record.get("report_date", report_day) != report_day
            or record.get("revision", selection["revision"]) != selection["revision"]
        ):
            continue
        canonical = BRIDGE_MARKETS.get(market, market)
        matches = [
            (direction, group, asset)
            for _, direction, group, _, asset in cards
            if str(asset.get("instrument_id")) == str(owner)
            and asset.get("code") == code
            and BRIDGE_MARKETS.get(asset.get("market"), asset.get("market"))
            == canonical
            and str(asset.get("instrument_type")).lower() == kind.lower()
            and asset.get("currency") == record.get("currency")
            and asset.get("data_date") == record["data_date"]
            and record.get("group", group["name"]) == group["name"]
            and record.get("direction", direction) == direction
        ]
        group_keys = {(direction, group["name"]) for direction, group, _ in matches}
        if len(group_keys) != 1:
            continue
        direction, group_name = next(iter(group_keys))
        selected_kind = matches[0][2]["instrument_type"]
        frame_proofs = []
        for key in FRAME_FIELDS:
            reference = record.get(key)
            if not retain_visual_frame(sources, directory.parent, reference):
                break
            frame_proofs.append(str(directory.parent / reference))
        if len(frame_proofs) != len(FRAME_FIELDS):
            continue
        sources.hashes[str(index)] = sha256(raw).hexdigest()
        sources.visual.append(
            (
                {
                    "records": [
                        {
                            **record,
                            "code": code,
                            "identity": str(owner),
                            "market": canonical,
                            "instrument_type": selected_kind,
                            "group": group_name,
                            "direction": direction,
                            "report_date": report_day,
                            "state": "verified",
                            "membership": record.get("removed") is not True,
                            "_original_frames": frame_proofs,
                        }
                    ]
                },
                f"{index}#certified_intersections[{index_number}]",
            )
        )


def retained_sources(directory, selection, projection, visual_paths):
    """Resolve only names and digests declared in the current revision."""
    from trend_v3.paper_authority import private_bytes, strict_json
    from trend_v3.paper_evidence import instant

    references = defaultdict(set)
    for key, identifier in selection.get("sources", {}).items():
        path = revision_source(directory, identifier)
        digest = selection.get("source_sha256", {}).get(key)
        if path is not None and isinstance(digest, str):
            references[path].add(digest)
    for proof in selection.get("field_records", {}).values():
        path = revision_source(directory, proof.get("source"))
        digest = proof.get("sha256")
        if path is not None and isinstance(digest, str):
            references[path].add(digest)
    sources = Sources()
    cutoff = instant(selection["cutoff"])
    for path, expected in sorted(references.items()):
        try:
            raw = private_bytes(path)
            digest = sha256(raw).hexdigest()
            document = strict_json(raw)
        except (OSError, ValueError):
            continue
        if expected != {digest} or not isinstance(document, (dict, list)):
            continue
        metadata = document if isinstance(document, dict) else {}
        received = metadata.get("response") or metadata.get("received") or {}
        if any(
            value is not None and (instant(value) is None or instant(value) > cutoff)
            for value in (metadata.get("observed_at"), received.get("received_at"))
        ):
            continue
        if (
            metadata.get("report_date", selection["report_date"])
            != selection["report_date"]
        ):
            continue
        source = str(path)
        sources.hashes[source] = digest
        if path.name == "class-snapshots.json" and "BTC" in metadata.get("classes", {}):
            snapshot = metadata["classes"]["BTC"]
            if (
                instant(metadata.get("cutoff")) == cutoff
                and snapshot["class_id"] == "BTC"
                and instant(snapshot["observed_at"]) <= cutoff
            ):
                sources.btc_snapshot = (snapshot, source)
            continue
        sources.ingest(path, selection["report_date"], retained=document)
        for index, row in enumerate(metadata.get("stock_details", [])):
            # Keep the visual record in its native schema. In particular, it
            # provides no previous temperature when that field was never seen.
            if (
                not isinstance(row, dict)
                or not valid_id(row.get("identity"))
                or not all(
                    nonempty(row.get(key))
                    for key in ("code", "market", "instrument_type")
                )
                or not day(row.get("data_date"))
                or row.get("report_date", selection["report_date"])
                != selection["report_date"]
            ):
                continue
            stamp = row.get("observed_at")
            if stamp is not None and (
                instant(stamp) is None or instant(stamp) > cutoff
            ):
                continue
            reference = f"{source}#stock_details[{index}]"
            sources.visual.append(
                (
                    {
                        "records": [
                            {
                                **row,
                                "report_date": selection["report_date"],
                                **(
                                    {"current": row["temperature"]}
                                    if "temperature" in row
                                    else {}
                                ),
                            }
                        ]
                    },
                    reference,
                )
            )
        ingest_hourly_visual_scans(
            sources, source, metadata, directory, selection, projection, cutoff,
        )
    ingest_intersections(sources, directory, selection, projection)
    for candidate in visual_paths:
        scoped = candidate.absolute()
        if (
            not scoped.is_relative_to(directory)
            or any(part == ".." for part in scoped.parts)
            or scoped.suffix != ".json"
        ):
            raise ValueError(
                "component score evidence is outside the current report revision"
            )
        raw = private_bytes(scoped)
        document = strict_json(raw)
        if (
            not isinstance(document, dict)
            or document.get("schema") != "private-visual-observations/v1"
        ):
            raise ValueError("component score evidence has an unsupported schema")
        observed = document.get("observed_at")
        if observed is not None and (
            instant(observed) is None or instant(observed) > cutoff
        ):
            raise ValueError("component score evidence is after the report cutoff")
        sources.hashes[str(scoped)] = sha256(raw).hexdigest()
        bound_frames = set()
        records = []
        for record in document.get("records", []):
            if not isinstance(record, dict):
                continue
            stamps = (record.get("observed_at"), record.get("captured_at"))
            if any(
                stamp is not None
                and (instant(stamp) is None or instant(stamp) > cutoff)
                for stamp in stamps
            ):
                continue
            references = [
                record[key]
                for key in ("source", "class_page_source")
                if isinstance(record.get(key), str)
                and record[key].startswith("frames/")
            ]
            refs = [
                retain_visual_frame(sources, directory.parent, reference)
                for reference in references
            ]
            if not all(refs):
                continue
            records.append(record)
            bound_frames.update(refs)
        # These inputs may order the reader but may not supply trading facts.
        sources.page_visual.append(({**document, "records": records}, str(scoped)))
        sources.display_sources.update({str(scoped), *bound_frames})
    return sources


def portable_sources(row, sources, evidence_root):
    """Retain source locations without storing host paths in a frozen report."""
    references = list(row.pop("native_sources", []))
    references.extend(proof["source"] for proof in row["facts"].values())
    references.extend(entry["source"] for entry in row["observations"])
    locations = defaultdict(set)
    for reference in references:
        for part in reference.split(" -> "):
            source, _, location = part.partition("#")
            if source in sources.hashes:
                locations[source].add(location)
    row["sources"] = [
        {
            "path": Path(source).relative_to(evidence_root).as_posix(),
            "sha256": sources.hashes[source],
            "locations": sorted(locations[source]),
        }
        for source in sorted(locations)
    ]

    # All other nested audit strings use the same report-relative namespace.
    def relative(value):
        if isinstance(value, str):
            return value.replace(str(evidence_root) + "/", "")
        if isinstance(value, dict):
            return {key: relative(found) for key, found in value.items()}
        if isinstance(value, list):
            return [relative(found) for found in value]
        return value

    return relative(row)


def freeze_observations(directory, projection, selection, *, visual_paths=()):
    from trend_v3.paper_authority import private_bytes
    from trend_v3.paper_evidence import BRIDGE_SCOPE, BRIDGE_SCHEMA, bridge_projection

    sources = retained_sources(directory, selection, projection, visual_paths)
    protected = {
        "projection_sha256": directory / "reader-projection.json",
        "selection_sha256": directory / "selection-draft.json",
    }
    for path in protected.values():
        sources.hashes[str(path)] = sha256(private_bytes(path)).hexdigest()
    layout = [
        dict(
            projection_path=path,
            direction=direction,
            group=group["name"],
            section=section,
            code=asset.get("code"),
            name=asset.get("name"),
        )
        for path, direction, group, section, asset in bridge_projection(projection)
    ]
    rows = assemble(
        selection["report_date"],
        selection["revision"],
        projection,
        selection,
        layout,
        protected,
        sources,
        frozen=True,
    )
    return {
        "schema": BRIDGE_SCHEMA,
        **{key: selection[key] for key in BRIDGE_SCOPE},
        "private_version": private_version(),
        "display_sources": [
            {
                "path": Path(path).relative_to(directory.parents[1]).as_posix(),
                "sha256": sources.hashes[path],
            }
            for path in sorted(sources.display_sources)
        ],
        "observations": [
            portable_sources(row, sources, directory.parents[1])
            for row in adjudicate_inventory(rows)
        ],
    }


def frozen_reader(layout, projection, selection, protected, verification, visual_paths):
    from trend_v3.paper_authority import private_bytes
    from trend_v3.paper_facts import retained_bridge

    verification_info = read(verification)
    directory = verification.parent
    rows = retained_bridge(
        projection, selection, verification_info, directory.parents[1]
    )
    if (
        rows is None
        or selection["daily_bridge"]["private_version"] != private_version()
    ):
        raise ValueError("matching private reader release is unavailable")
    sources = Sources()
    for path in (*protected.values(), verification):
        sources.use(path)
    for row in rows:
        for receipt in row["sources"]:
            sources.hashes[str(directory.parents[1] / receipt["path"])] = receipt[
                "sha256"
            ]
    display_paths = set()
    for receipt in selection["daily_bridge"].get("display_sources", []):
        path = directory.parents[1] / receipt["path"]
        owned = path.is_relative_to(directory) or path.is_relative_to(
            directory.parent / "frames"
        )
        if not owned or sha256(private_bytes(path)).hexdigest() != receipt["sha256"]:
            raise ValueError("frozen component score evidence does not match")
        display_paths.add(path)
        sources.hashes[str(path)] = receipt["sha256"]
    if any(path.absolute() not in display_paths for path in visual_paths):
        raise ValueError("component scores were not frozen with this report revision")
    cert = dict(
        report_day=verification_info["report_date"],
        revision=verification_info["revision"],
        certified_paths={key: str(path) for key, path in protected.items()},
        frozen_observations=True,
    )
    return layout, rows, sources.hashes, cert


def prepare(argv):
    from functools import partial

    from trend_v3.paper_report import prepare_report_evidence

    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("date")
    parser.add_argument("revision")
    parser.add_argument("--release", required=True)
    parser.add_argument("--visual", action="append", type=Path, default=[])
    args = parser.parse_args(argv)
    print(
        json.dumps(
            prepare_report_evidence(
                args.root,
                args.date,
                args.revision,
                args.release,
                observation_builder=partial(
                    freeze_observations, visual_paths=args.visual
                ),
            )
        )
    )


def main():
    if sys.argv[1:2]==['prepare-report-evidence']:
        prepare(sys.argv[2:])
        return
    parser=argparse.ArgumentParser()
    parser.add_argument('--date',required=True)
    parser.add_argument('--evidence-root',type=Path,required=True)
    parser.add_argument('--html',type=Path,required=True,help='layout/slots only')
    parser.add_argument('--certified-html',type=Path,required=True)
    parser.add_argument('--revision')
    parser.add_argument('--visual',action='append',type=Path,default=[])
    parser.add_argument('--cache-root',type=Path)
    parser.add_argument('--audit-dir',type=Path,required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    args=parser.parse_args()
    audit=args.audit_dir.resolve();out=args.output_dir.resolve()
    if audit==out or audit in out.parents or out in audit.parents:
        raise ValueError('audit directory must be separate from reader destination')
    if 'Mobile Documents' in audit.parts or 'com~apple~CloudDocs' in audit.parts:
        raise ValueError('audit output must remain private outside iCloud')
    args.audit_dir.mkdir(parents=True,exist_ok=True);args.output_dir.mkdir(parents=True,exist_ok=True)
    html,rows,manifest,cert=build(args.date,args.evidence_root,args.html,args.certified_html,args.visual,args.cache_root,args.revision)
    rendered,results=render(html,rows,frozen=cert.get('frozen_observations',False))
    stamp=datetime.now().astimezone().strftime('%H%M%S')
    output=args.output_dir/(args.date+'-开仓分组重跑-'+stamp+'.html')
    with output.open('x') as file:file.write(rendered)
    for name,value in [('inventory.json',rows),('adjudications.json',results),('source-manifest.json',manifest),('certification.json',cert)]:
        (args.audit_dir/name).write_text(json.dumps(value,ensure_ascii=False,indent=2))
    (args.audit_dir/'result.json').write_text(json.dumps(dict(output=str(output),sha256=sha256(output.read_bytes()).hexdigest(),cards=len(results)),ensure_ascii=False,indent=2))
    print(output)

if __name__=='__main__':main()
