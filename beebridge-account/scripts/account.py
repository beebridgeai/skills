#!/usr/bin/env python3
"""BeeBridge personal account commands. Requires Python 3.9+ and BEEBRIDGE_PAT."""
import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import http.client
from ipaddress import ip_network
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlencode


BEIJING = timezone(timedelta(hours=8))
KEYS = '/api/token/'
CONFIG = ('name', 'expired_time', 'remain_quota', 'unlimited_quota', 'group',
          'model_limits_enabled', 'model_limits', 'allow_ips', 'cross_group_retry')


class AccountError(Exception):
    pass


def require(condition, message='蜂桥响应不完整，无法核实结果。'):
    if not condition:
        raise AccountError(message)


def request(path, scope=None, *, method='GET', params=None, body=None):
    headers = {'Accept': 'application/json', 'Cache-Control': 'no-store'}
    if scope:
        headers['Authorization'] = 'Bearer ' + os.environ['BEEBRIDGE_PAT']
    if body is not None:
        headers['Content-Type'] = 'application/json'
        body = json.dumps(body).encode()
    if params:
        path += '?' + urlencode(params)
    # A fixed HTTPS origin, no redirects or automatic retries of writes.
    conn = http.client.HTTPSConnection('api.beeaicloud.com', timeout=30)
    try:
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        if resp.status == 401:
            raise AccountError('HTTP 401，请检查 PAT 是否过期或已撤销。')
        if resp.status == 403:
            raise AccountError(f'HTTP 403，请核对 PAT 的 {scope} 权限和账号授权。')
        if resp.status == 429:
            raise AccountError('HTTP 429，蜂桥请求限流，请稍后再查。')
        require(resp.status == 200, f'蜂桥返回 HTTP {resp.status}。')
        result = json.loads(resp.read())
    except (OSError, http.client.HTTPException, ValueError):
        raise AccountError('蜂桥连接中断或响应无效。') from None
    finally:
        conn.close()
    require(isinstance(result, dict) and result.get('success') is True,
            '蜂桥未确认操作成功，请核对参数、目标和权限。')
    data = result.get('data')
    if data is None and (method == 'DELETE' or (method == 'POST' and path == KEYS)):
        return {}
    require(isinstance(data, dict))
    return data


def quota_rate():
    try:
        rate = Decimal(str(request('/api/status')['quota_per_unit']))
        if rate.is_finite() and rate > 0:
            return rate
    except (AccountError, KeyError, InvalidOperation):
        pass  # Raw quota is still useful if public conversion metadata is unavailable.
    return None


def select(row, fields):
    return {k: row[k] for k in fields.split() if k in row}


def profile(full):
    user = request('/api/user/self', 'profile:read')
    require(user.get('id') and type(user.get('quota')) is int)
    result = select(user, 'id username display_name quota used_quota request_count')
    if full:
        result.update(select(user, 'email group status has_password github_id discord_id oidc_id '
                                   'wechat_id telegram_id linux_do_id'))
        settings = user.get('setting') or {}
        if isinstance(settings, str):
            settings = json.loads(settings)
        if isinstance(settings, dict):
            result['setting'] = select(settings, 'language billing_preference record_ip_log notify_type '
                                                 'quota_warning_threshold quota_warning_enabled')
    return result


def timestamp(value, end=False):
    if value.isdecimal():
        return int(value)
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=BEIJING)
    if end and len(value) == 10:
        dt += timedelta(days=1, seconds=-1)
    return int(dt.timestamp())


def page(path, scope, number, size, **params):
    data = request(path, scope, params=dict(params, p=number, page_size=size))
    require(data.get('page') == number and data.get('page_size') == size
            and type(data.get('total')) is int and data['total'] >= 0)
    rows = data.get('items')
    if rows is None and data['total'] == 0:
        rows = []
    expected = min(size, max(0, data['total'] - (number - 1) * size))
    require(isinstance(rows, list) and len(rows) == expected and all(isinstance(r, dict) for r in rows),
            '分页数据不完整，请缩小范围后重新查询。')
    return dict(page=number, page_size=size, total=data['total'], items=rows)


def usage(args):
    now = datetime.now(BEIJING)
    start = timestamp(args.start) if args.start else int(now.replace(hour=0, minute=0, second=0).timestamp())
    end = timestamp(args.end, end=True) if args.end else int(now.timestamp())
    require(0 < start <= end, '请输入有效的起止时间，开始时间不能晚于结束时间。')
    params = dict(start_timestamp=start, end_timestamp=end, type=2)
    for key in ('model_name', 'token_name', 'group', 'request_id'):
        if getattr(args, key, None):
            params[key] = getattr(args, key)
    window = {'start': datetime.fromtimestamp(start, BEIJING).isoformat(),
              'end': datetime.fromtimestamp(end, BEIJING).isoformat()}
    if args.action == 'logs':
        params['type'] = {'consume': 2, 'error': 5, 'all': 0}[args.type]
        data = page('/api/log/self', 'usage:read', args.page, args.page_size, **params)
        data['items'] = [select(r, 'created_at type request_id model_name token_id token_name group '
                                   'prompt_tokens completion_tokens quota use_time is_stream') for r in data['items']]
        return {**window, **data}

    # The stat endpoint reports last-minute TPM, not the requested interval's tokens.
    stat = request('/api/log/self/stat', 'usage:read', params=params)
    prompt = completion = cost = 0
    seen = set()
    number = 1
    while True:
        data = page('/api/log/self', 'usage:read', number, 100, **params)
        if number == 1:
            total = data['total']
        require(data['total'] == total, '查询期间日志总数变化，请固定时间范围后重查。')
        for row in data['items']:
            require(row['type'] == 2)
            if row.get('request_id'):
                identity = (row['request_id'], row.get('model_name'), row.get('created_at'))
                require(identity not in seen, '日志分页有重复，请固定时间范围后重查。')
                seen.add(identity)
            prompt += row['prompt_tokens']
            completion += row['completion_tokens']
            cost += row['quota']
        if number * 100 >= total:
            break
        number += 1
    require(cost == stat['quota'], '消费统计与分页明细不一致，请稍后重新查询。')
    return dict(window, requests=total, prompt_tokens=prompt, completion_tokens=completion,
                total_tokens=prompt + completion, quota=cost)


def masked(row, detail=False):
    result = select(row, 'id name group status expired_time remain_quota used_quota unlimited_quota')
    key = row.get('key') or ''
    result['key'] = key[:4] + '**********' + key[-4:] if len(key) > 8 else '****'
    if detail:
        result.update(select(row, 'created_time accessed_time model_limits_enabled model_limits '
                                  'allow_ips auto_groups cross_group_retry allow_user_quota_query'))
    return result


def reveal(key_id, path):
    require(os.name == 'posix', '请在支持 0600 文件权限的环境中导出密钥。')
    require(not os.path.lexists(path), '目标已存在，请指定一个新文件。')
    data = request(f'{KEYS}{key_id}/key', 'api_key:reveal', method='POST')
    require(isinstance(data.get('key'), str), '未收到完整 Key，未保存。')
    secret = data['key'].removeprefix('sk-')
    require(re.fullmatch(r'[A-Za-z0-9]{1,256}', secret), '完整 Key 格式无效，未保存。')
    with open(path, 'x', encoding='ascii', opener=lambda p, flags: os.open(p, flags, 0o600)) as file:
        file.write('sk-' + secret + '\n')
    return {'id': key_id, 'saved_to': str(path)}


def key_config(args):
    changes = {}
    if args.name is not None:
        require(args.name.strip() and len(args.name.encode()) <= 50, '名称不能为空或超过 50 字节。')
        changes['name'] = args.name
    if args.group is not None:
        require(args.group.strip(), '分组不能为空。')
        changes['group'] = args.group
    if args.expires is not None:
        changes['expired_time'] = -1 if args.expires == 'never' else timestamp(args.expires)
        require(changes['expired_time'] == -1 or changes['expired_time'] > 0, '过期时间无效。')
    if args.models is not None:
        models = [m.strip() for m in args.models.split(',')] if args.models else []
        require(all(models), '模型名称不能为空。')
        changes.update(model_limits_enabled=bool(models), model_limits=','.join(models))
    if args.allow_ips is not None:
        ips = [ip.strip() for ip in args.allow_ips.split(',')] if args.allow_ips else []
        for ip in ips:
            ip_network(ip, strict=False)
        changes['allow_ips'] = '\n'.join(ips)
    if args.quota_usd is not None:
        rate = quota_rate()
        require(rate, '无法读取蜂桥额度换算比例，未提交更改。')
        amount = Decimal(args.quota_usd) * rate
        require(amount.is_finite() and amount == amount.to_integral_value(), '美元额度须能精确换成整数额度。')
        args.quota = int(amount)
    if args.unlimited or args.quota is not None:
        require(args.unlimited or args.quota >= 0, '额度不能为负。')
        changes.update(unlimited_quota=args.unlimited, remain_quota=args.quota or 0)
    if args.action == 'create':
        return {'group': 'auto', 'expired_time': -1, 'allow_user_quota_query': False, **changes}
    require(changes, '请指定要更改的字段。')
    # PUT replaces the entire configuration. Read it immediately before writing.
    current = request(f'{KEYS}{args.id}', 'api_key:read')
    require(current.get('id') == args.id and all(k in current for k in CONFIG), 'Key 详情不完整，未修改。')
    body = {k: current[k] for k in CONFIG}
    body.update(id=args.id, **changes)
    if 'allow_user_quota_query' in current:
        body['allow_user_quota_query'] = current['allow_user_quota_query']
    if current['group'] == body['group'] == 'auto':
        body['auto_groups'] = current['auto_groups']
    return body


def execute(args):
    if args.action in ('profile', 'balance'):
        return profile(args.action == 'profile')
    if args.action in ('usage', 'logs'):
        return usage(args)
    if args.action == 'keys':
        data = page(KEYS, 'api_key:read', args.page, args.page_size)
        data['items'] = [masked(row) for row in data['items']]
        return data
    if args.action == 'key':
        data = request(f'{KEYS}{args.id}', 'api_key:read')
        require(data.get('id') == args.id)
        return masked(data, detail=True)
    if args.action == 'reveal':
        return reveal(args.id, args.out)
    if args.action == 'delete':
        request(f'{KEYS}{args.id}', 'api_key:write', method='DELETE')
        return {'deleted': args.id}
    if args.action in ('enable', 'disable'):
        body = {'id': args.id, 'status': 1 if args.action == 'enable' else 2}
        data = request(KEYS, 'api_key:write', method='PUT', params={'status_only': 'true'}, body=body)
        require(data.get('status') == body['status'])
    elif args.action == 'create':
        request(KEYS, 'api_key:write', method='POST', body=key_config(args))
        return {'created': args.name, 'next': '通过 keys 核对新 Key 的 ID。'}
    else:
        data = request(KEYS, 'api_key:write', method='PUT', body=key_config(args))
    require(data.get('id') == args.id)
    return masked(data, detail=True)


def positive(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError('请输入正整数。')
    return number


def parse_args(argv):
    parser = argparse.ArgumentParser(description='用环境变量 BEEBRIDGE_PAT 管理蜂桥账号。')
    commands = parser.add_subparsers(dest='action', required=True)
    for action, help_text in [('balance', '余额和累计消费'), ('profile', '本人资料、绑定和偏好'),
                              ('usage', '区间消费与 Token 汇总'), ('logs', '请求日志'),
                              ('keys', '脱敏 Key 列表'), ('key', '脱敏详情'), ('reveal', '导出一个完整 Key'),
                              ('create', '创建 Key'), ('update', '修改 Key'), ('enable', '启用 Key'),
                              ('disable', '停用 Key'), ('delete', '删除 Key')]:
        cmd = commands.add_parser(action, help=help_text, allow_abbrev=False)
        if action in ('key', 'reveal', 'update', 'enable', 'disable', 'delete'):
            cmd.add_argument('id', type=positive, help='Key ID')
        if action in ('keys', 'logs'):
            cmd.add_argument('--page', type=positive, default=1)
            cmd.add_argument('--page-size', type=positive, default=20, help='1–100')
        if action in ('usage', 'logs'):
            cmd.add_argument('--start', help='日期、ISO 时间或 Unix 秒，默认北京时间今天零点')
            cmd.add_argument('--end', help='含结束秒，日期包含整天，默认现在')
            cmd.add_argument('--model', dest='model_name')
            cmd.add_argument('--key-name', dest='token_name')
            cmd.add_argument('--group')
        if action == 'logs':
            cmd.add_argument('--type', choices=['consume', 'error', 'all'], default='consume')
            cmd.add_argument('--request-id')
        if action == 'reveal':
            cmd.add_argument('--out', type=Path, required=True, help='新文件路径，权限 0600')
        if action in ('create', 'update'):
            cmd.add_argument('--name', required=action == 'create')
            cmd.add_argument('--group', help='创建时默认 auto')
            cmd.add_argument('--expires', help='日期零点、ISO 时间、Unix 秒或 never（创建时默认）')
            cmd.add_argument('--models', help='逗号分隔的模型名，空串取消限制')
            cmd.add_argument('--allow-ips', help='逗号分隔的 IP 或 CIDR，空串取消限制')
            quota = cmd.add_mutually_exclusive_group(required=action == 'create')
            quota.add_argument('--quota-usd', help='设置剩余额度（美元）')
            quota.add_argument('--quota', type=int, help='设置剩余额度（原始单位）')
            quota.add_argument('--unlimited', action='store_true', help='不限 Key 额度')
        if action in ('create', 'update', 'enable', 'disable', 'delete'):
            cmd.add_argument('--apply', action='store_true', required=True, help='明确执行此写操作')
    args = parser.parse_args(argv)
    if getattr(args, 'page_size', 0) > 100:
        parser.error('--page-size 最大为 100。')
    return args


def main(argv=None):
    args = parse_args(argv)
    pat = os.getenv('BEEBRIDGE_PAT', '')
    try:
        require(re.fullmatch(r'nap_[a-zA-Z0-9]{43}', pat), '请在运行环境中设置蜂桥 BEEBRIDGE_PAT（nap_ 开头）。')
        result = execute(args)
        rows = result.get('items', [result])
        if rows and args.action not in ('delete', 'create', 'reveal'):
            rate = quota_rate()
            if rate:
                for row in rows:
                    for key in ('quota', 'used_quota', 'remain_quota'):
                        if key in row and not (key == 'remain_quota' and row.get('unlimited_quota')):
                            row[key + '_usd'] = format(Decimal(row[key]) / rate, 'f')
        text = json.dumps(result, ensure_ascii=False, indent=2).replace(pat, '[hidden]')
        print(re.sub(r'sk-[a-zA-Z0-9]{20,}', '[hidden]', text))
        return 0
    except (AccountError, OSError, TypeError, ValueError, KeyError, ArithmeticError) as exc:
        message = str(exc) if isinstance(exc, AccountError) else '参数、文件路径或蜂桥响应无效，请检查。'
        if getattr(args, 'apply', False):
            message += ' 未确认写入成功时，先核对列表和详情，勿直接重试。'
        print(message, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
