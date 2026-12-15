"""Classify opening signals on verified visual members without broker access."""

from .paper_evidence import (
    BRIDGE_MARKETS,
    SELECTION_RULE_VERSION,
    SIGNALS,
    day,
    effective_direction,
    identity,
    strength_meets_direction,
    strength_score,
    text,
)
from .paper_facts import EQUITIES, FactsMissing, crypto_query_code, observation_product
from .paper_hk_inverse import BROKER_CODES, PARENT, PRODUCTS, SUBPOOL

A_SHARE_MARKETS = {"CN", "SH", "SZ"}
CONNECTED_EQUITY_MARKETS = EQUITIES.keys() | A_SHARE_MARKETS


def _is_known_hk_inverse(market, *tokens):
    if market != "HK":
        return False
    return any(
        token in PRODUCTS or token in BROKER_CODES or f"HK.{token}" in BROKER_CODES
        or (token.isdigit() and f"HK.{token.zfill(5)}" in BROKER_CODES)
        for token in tokens if token
    )


def classify_candidate_channel(
    member, *, group, direction, subpool=None, subpool_identity=None,
    proxy_mode="direct",
) -> dict | None:
    """Return channel evidence for a member already verified on its group path."""
    candidate, _ = evaluate_candidate_channel(
        member, group=group, direction=direction, subpool=subpool,
        subpool_identity=subpool_identity, proxy_mode=proxy_mode,
    )
    return candidate


def evaluate_candidate_channel(
    member, *, group, direction, subpool=None, subpool_identity=None,
    proxy_mode="direct",
) -> tuple[dict | None, str]:
    """Return channel evidence or the reason a verified member is ineligible."""
    target = effective_direction(direction, proxy_mode=proxy_mode)
    market, kind = member.get("market"), member.get("instrument_type")
    instrument_id = identity(member.get("instrument_id"))
    data_date, signals = member.get("data_date"), member.get("signals")
    if member.get("removed") is not False or member.get("withdrawn") is True:
        return None, "member_removed"
    if not (
        text(group) and (subpool is None or text(subpool))
        and text(market) and text(kind) and instrument_id
    ):
        return None, "identity_unverified"
    if not day(data_date):
        return None, "data_date_unverified"
    if (
        target is None or not isinstance(signals, (list, tuple))
        or SIGNALS[target][2] not in signals
    ):
        return None, "signal_mismatch"
    score = strength_score(member.get("strength"))
    if score is None:
        return None, "member_strength_missing"
    if not strength_meets_direction(score, target):
        return None, "member_strength_ineligible"

    code = identity(member.get("code"))
    market = BRIDGE_MARKETS.get(market, market)
    product = observation_product(kind, market)
    known_inverse = _is_known_hk_inverse(market, code, instrument_id)
    inverse = PRODUCTS.get(code) if market == "HK" and instrument_id == code else None
    factor = member.get("inverse_factor")
    restricted_etf = product == "etf" and (
        member.get("leveraged") is not False or member.get("inverse_proxy") is True
        or known_inverse or proxy_mode != "direct"
    )
    channel = "read_only"
    if market == "CRYPTO" and product == "crypto":
        try:
            crypto_query_code(code or instrument_id, member.get("currency"))
        except FactsMissing:
            reason = "unsupported_crypto_quote_read_only"
        else:
            channel, reason = "binance_demo", "connected_crypto"
    elif (
        group == PARENT and subpool == SUBPOOL and proxy_mode == "inverse_long"
        and target == "long" and product == "etf" and inverse is not None
        and isinstance(subpool_identity, (list, tuple))
        and list(subpool_identity) == ["HK", "etf_group", SUBPOOL]
        and ("inverse_factor" not in member
             or (type(factor) is int and factor == inverse.factor))
    ):
        channel, reason = "futu_simulate", "approved_hk_inverse_etf_proxy"
    elif target == "short" and (
        (market in A_SHARE_MARKETS and product == "stock")
        or (market == "HK" and proxy_mode == "direct" and product in ("stock", "etf"))
    ):
        reason = "short_route_unsupported"
    elif market in A_SHARE_MARKETS and product == "etf":
        reason = "a_share_etf_route_unverified"
    elif (
        market in CONNECTED_EQUITY_MARKETS and proxy_mode == "direct"
        and not known_inverse
        and (product == "stock" or (product == "etf" and not restricted_etf))
    ):
        channel, reason = "futu_simulate", "connected_equity_or_1x_etf"
    elif product in ("future", "futures"):
        reason = "futures_read_only"
    elif product in ("option", "option_series"):
        reason = "option_read_only"
    elif restricted_etf:
        reason = "leveraged_or_unapproved_inverse_etf_read_only"
    else:
        reason = "unsupported_channel_read_only"

    connected = channel != "read_only"
    return {
        "instrument_id": instrument_id, "code": code, "market": market,
        "instrument_type": kind, "data_date": data_date, "group": group,
        "subpool": subpool, "direction": target, "proxy_mode": proxy_mode,
        "strength": str(score), "selection_rule_version": SELECTION_RULE_VERSION,
        "channel": channel,
        "execution_mode": "connected_paper" if connected else "read_only",
        "action": f"{'open' if connected else 'observe'}_{target}", "reason": reason,
    }, "selected"
