"""Resolve paid subscription order remarks without publishing order or account data."""
import hashlib
import re
import unicodedata
from datetime import datetime, timezone, timedelta


def account_key(value):
    return hashlib.sha256(('MicroMetropolis/Afdian/v2|' + value).encode()).hexdigest()


def player_key(name):
    return hashlib.sha256(('MicroMetropolis/Sponsor/v2|' + name).encode('utf-16le')).hexdigest()


def order_key(number):
    return hashlib.sha256(('MicroMetropolis/Order/v1|' + number).encode()).hexdigest()


def plain_name(value):
    if not isinstance(value, str):
        return ''
    name = value.strip()
    if not name or len(name.encode('utf-16le')) > 128 or re.fullmatch(r'[0-9]{10,}', name):
        return ''
    if name.lower().startswith(('usr_', 'http:', 'https:', 'www.')):
        return ''
    if any(unicodedata.category(c)[0] not in 'LMNS' and c not in " _.-'·" for c in name):
        return ''
    return name


def reconcile(orders, state, plans, membership=None, now=None):
    """Replay authoritative order history. Manual decisions have precedence on every replay."""
    links = dict(state['links'])
    owners = {identity: payer for payer, (identity, _) in links.items()}
    folded = dict(state.get('reserved', {}))
    reviewed = set(state.get('reviewed', []))
    blocked = set(state.get('blocked', []))
    automatic = {}
    pending = []
    for order in sorted(orders, key=lambda row: row['out_trade_no']):
        number = order['out_trade_no']
        payer = account_key(order['user_id'])
        if str(order.get('status')) != '2' or order_key(number) in reviewed or payer in blocked:
            continue
        remark = order.get('remark') or ''
        name = plain_name(remark)
        current = links.get(payer)
        reason = ''
        if str(order.get('product_type')) != '0' or order.get('plan_id') not in plans:
            reason = '无法识别赞助方案'
        elif current and not remark.strip():
            pass  # A renewal can keep its original name without another remark.
        elif not name:
            reason = '留言为空或不能识别为单个显示名'
        elif current:
            if current[0] != player_key(name):
                reason = '留言与已有绑定不同'
        elif owners.get(player_key(name), payer) != payer or folded.get(player_key(name.casefold()), payer) != payer:
            reason = '显示名已绑定其他付款账号'
        else:
            identity = player_key(name)
            links[payer] = [identity, name]
            owners[identity] = payer
            folded[player_key(name.casefold())] = payer
            automatic[order['user_id']] = name
        if not reason and membership is not None and now is not None:
            # Current Afdian order numbers begin with the local purchase timestamp.
            # Expiry always comes directly from the sponsor API, never from this hint.
            try:
                paid=datetime.strptime(number[:14],'%Y%m%d%H%M%S').replace(tzinfo=timezone(timedelta(hours=8))).timestamp()
            except ValueError:
                paid=None
            ends=membership.get(order['user_id'],{})
            if (paid is None or 0 <= now-paid < 2*86400) and ends.get(order['plan_id'],0)<=now:
                reason='付款已成功，赞助者接口尚无对应有效期限'
        if reason:
            pending.append((number, order['user_id'], remark, reason))
    return links, automatic, pending
