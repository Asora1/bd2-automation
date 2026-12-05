#!/usr/bin/env python3
"""BD2 Web Shop 每日、每周、活动出席签到（Python 标准库）。"""

import argparse
import getpass
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import urllib.error
import urllib.request
import webshop_auth
from portable_runtime import configure_console

TOKEN_FILE = Path(__file__).resolve().parent / '.token'
API_BASE = 'https://bd2-webshop-api.bd2.pmang.cloud'
USER_AGENT = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36'


class ApiError(Exception):
    def __init__(self, message, auth=False):
        super().__init__(message)
        self.auth = auth


def save_token(token):
    token = token.strip()
    if not token or any(c.isspace() for c in token):
        raise ValueError('Token 不能为空或包含空白字符')
    fd, name = tempfile.mkstemp(prefix='.token-', dir=TOKEN_FILE.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(token)
        os.replace(name, TOKEN_FILE)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def load_token():
    token = os.environ.get('BD2_WEBSHOP_TOKEN', '').strip()
    if token:
        return token
    try:
        return TOKEN_FILE.read_text(encoding='utf-8').strip() or None
    except FileNotFoundError:
        return None


def _request(method, path, token=None, body=None):
    headers = {'User-Agent': USER_AGENT, 'Accept': 'application/json',
               'Content-Type': 'application/json',
               'Origin': 'https://webshop.browndust2.global',
               'Referer': 'https://webshop.browndust2.global/CT/'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    payload = json.dumps(body).encode('utf-8') if body is not None else None
    request = urllib.request.Request(API_BASE + path, data=payload, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode('utf-8'))
    except urllib.error.HTTPError as error:
        status = error.code
        error.close()
        if status in (401, 403):
            raise ApiError('Token 无效、已过期或无权限，请重新登录并更新 Token', auth=True) from None
        raise ApiError(f'官方接口 HTTP {status}，下轮重试') from None
    except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
        raise ApiError('网络异常或接口返回非 JSON 数据，下轮重试') from None
    if not isinstance(result, dict):
        raise ApiError('官方接口响应格式异常，下轮重试')
    # 部分网关会以 HTTP 200 返回认证错误。不要将服务器原文写入日志。
    if str(result.get('code', '')).lower() in ('401', '403', 'unauthorized', 'forbidden') or \
            'unauthorized' in str(result.get('message', '')).lower():
        raise ApiError('Token 无效或已过期，请重新登录并更新 Token', auth=True)
    data = result.get('data')
    if not isinstance(data, dict):
        raise ApiError('官方接口 data 格式异常，下轮重试')
    return data


def _attend_result(data, task):
    if data.get('success') is True:
        return {'task': task, 'status': 'success', 'message': '领取成功'}
    if data.get('errorType') == 3 or 'already attendance' in str(data.get('errorMsg', '')).lower():
        return {'task': task, 'status': 'already', 'message': '已签到'}
    error_type = data.get('errorType')
    detail = f'（错误码 {error_type}）' if type(error_type) is int else ''
    return {'task': task, 'status': 'error', 'message': f'签到失败{detail}，下轮重试'}


def get_event_info():
    return _request('GET', '/api/event/event-info')


def _event_attend(token):
    info = get_event_info()
    if info.get('success') is False or 'scheduleInfo' not in info:
        raise ApiError('活动信息读取失败，下轮重试')
    schedule = info['scheduleInfo']
    if schedule is None or (isinstance(schedule, dict) and schedule.get('eventScheduleId') == 0):
        return {'task': 'event', 'status': 'skipped', 'message': '当前没有进行中的出席活动'}
    if not isinstance(schedule, dict) or type(schedule.get('eventScheduleId')) is not int or \
            schedule['eventScheduleId'] < 1:
        raise ApiError('活动日程格式异常，下轮重试')
    user = _request('POST', '/api/event/event-user-info', token)
    count = user.get('attendanceCount')
    last = user.get('isLastAttendance')
    if user.get('success') is False or type(count) is not int or count < 0 or type(last) is not bool:
        raise ApiError('活动出席状态读取失败，下轮重试')
    rewards = schedule.get('rewardInfoList')
    if not isinstance(rewards, list) or not rewards:
        raise ApiError('活动奖励列表异常，下轮重试')
    if count >= len(rewards):
        return {'task': 'event', 'status': 'already', 'message': f'活动全部完成（{count}/{len(rewards)} 天）'}
    if last:
        return {'task': 'event', 'status': 'already', 'message': f'今日活动已签到（{count}/{len(rewards)} 天）'}
    data = _request('POST', '/api/event/attend-reward', token,
                    {'eventScheduleId': schedule['eventScheduleId']})
    return _attend_result(data, 'event')


def _run_all(token, skip_event=False, daily_only=False):
    results = []
    tasks = [('daily', lambda: _attend_result(
        _request('POST', '/api/user/attend', token, {'type': 0}), 'daily'))]
    if not daily_only:
        tasks.append(('weekly', lambda: _attend_result(
            _request('POST', '/api/user/attend', token, {'type': 1}), 'weekly')))
        if not skip_event:
            tasks.append(('event', lambda: _event_attend(token)))
    for task, action in tasks:
        try:
            result = action()
        except ApiError as error:
            result = {'task': task, 'status': 'auth_error' if error.auth else 'error', 'message': str(error)}
        results.append(result)
        if result['status'] == 'auth_error':
            break
    return {'success': all(r['status'] in ('success', 'already', 'skipped') for r in results),
            'results': results}


def run_all(token=None, skip_event=False, daily_only=False):
    if webshop_auth.is_configured() and not webshop_auth.can_use_token(token):
        token = None
    if token:
        result = _run_all(token, skip_event=skip_event, daily_only=daily_only)
        if not any(r['status'] == 'auth_error' for r in result['results']):
            return result
    else:
        result = {'success': False, 'results': [{'task': 'login', 'status': 'auth_error',
                  'message': '缺少 Web Shop Token，请导入 Firebase 刷新凭据或手动 Token'}]}
    if not webshop_auth.is_configured():
        return result
    try:
        fresh_token = webshop_auth.refresh_login()
        save_token(fresh_token)
    except webshop_auth.AuthError as error:
        return {'success': False, 'results': [{'task': 'login', 'status': 'auth_error' if error.reauth else 'error',
                                              'message': str(error)}]}
    except OSError:
        return {'success': False, 'results': [{'task': 'login', 'status': 'error',
                  'message': '刷新凭据读写失败，请检查文件权限和磁盘空间'}]}
    # 最多更新一次；再次认证失败时保留失败状态，等待人工检查。
    return _run_all(fresh_token, skip_event=skip_event, daily_only=daily_only)


def format_output(result):
    labels = {'daily': '每日签到', 'weekly': '每周签到', 'event': '活动出席', 'login': '自动登录'}
    return '\n'.join(f"{labels.get(r['task'], r['task'])}: {r['message']}" for r in result['results'])


def main(argv=None):
    configure_console()
    parser = argparse.ArgumentParser(description=__doc__)
    config = parser.add_mutually_exclusive_group()
    config.add_argument('--save-token', action='store_true', help='隐藏输入并保存 Web Shop Token')
    config.add_argument('--save-refresh-token', action='store_true', help='隐藏输入并保存 Firebase refreshToken')
    config.add_argument('--refresh-login', action='store_true', help='验证自动登录并更新 Token，不领取奖励')
    parser.add_argument('--daily-only', action='store_true', help='仅每日签到')
    parser.add_argument('--skip-event', action='store_true', help='跳过活动签到')
    parser.add_argument('--event-info', action='store_true', help='查看公开活动信息，无需 Token')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    args = parser.parse_args(argv)
    try:
        if args.save_token or args.save_refresh_token:
            label = 'Firebase refreshToken' if args.save_refresh_token else 'Web Shop accessToken'
            token = getpass.getpass(f'{label}（隐藏输入）: ') if sys.stdin.isatty() else sys.stdin.read()
            if args.save_refresh_token:
                webshop_auth.save_refresh_token(token)
                print('刷新凭据已保存；请执行 --refresh-login 验证登录')
            else:
                save_token(token)
                print('Token 已保存')
            return 0
        if args.refresh_login:
            save_token(webshop_auth.refresh_login())
            print('自动登录成功，Web Shop Token 已更新（未执行签到）')
            return 0
        if args.event_info:
            print(json.dumps(get_event_info(), ensure_ascii=False, indent=2))
            return 0
        token = load_token()
        result = run_all(token, skip_event=args.skip_event, daily_only=args.daily_only)
        print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else format_output(result))
        return 0 if result['success'] else 1
    except webshop_auth.AuthError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (ApiError, ValueError, OSError, EOFError):
        print('配置或请求失败，请检查 Token、文件权限及网络连接', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
