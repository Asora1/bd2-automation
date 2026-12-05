"""使用用户授权的 Firebase 刷新凭据完成 Neon / Web Shop 登录。"""

import hashlib
import http.client
import json
import os
from pathlib import Path
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from portable_runtime import file_lock

AUTH_FILE = Path(__file__).resolve().parent / '.webshop-auth.json'
# Read the official public client configuration at runtime; do not embed API keys.
FIREBASE_CONFIG_URL = 'https://signin.browndust2.global/__/firebase/init.json'
FIREBASE_PROJECT_ID = 'browndust2-839cf'
NEON_APP_ID = '5063'
WEBSHOP_API = 'https://bd2-webshop-api.bd2.pmang.cloud'


class AuthError(Exception):
    def __init__(self, message, reauth=False):
        super().__init__(message)
        self.reauth = reauth


def _secret(value):
    return isinstance(value, str) and bool(value) and not any(c.isspace() for c in value)


def _locked():
    return file_lock(str(AUTH_FILE) + '.lock')


def _write(state):
    fd, name = tempfile.mkstemp(prefix='.webshop-auth-', dir=AUTH_FILE.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(state, stream)
        os.replace(name, AUTH_FILE)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def save_refresh_token(token):
    token = token.strip()
    if not _secret(token):
        raise ValueError('刷新凭据不能为空或包含空白字符')
    with _locked():
        # 显式重新导入允许切换账号，下一次成功登录时重新固定 UID。
        _write({'refresh_token': token, 'user_id': ''})


def is_configured():
    return AUTH_FILE.is_file()


def can_use_token(token):
    """只使用由当前刷新配置取得的缓存，避免切换账号后误用旧 Token。"""
    if not _secret(token):
        return False
    try:
        state = json.loads(AUTH_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return isinstance(state, dict) and state.get('token_sha256') == hashlib.sha256(token.encode()).hexdigest()


def _request(url, body, stage, form=False, method='POST'):
    payload = None if body is None else (urllib.parse.urlencode(body) if form else json.dumps(body)).encode('utf-8')
    request = urllib.request.Request(url, data=payload, headers={
        'Content-Type': 'application/x-www-form-urlencoded' if form else 'application/json',
        'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0',
        'Origin': 'https://webshop.browndust2.global',
        'Referer': 'https://webshop.browndust2.global/CT/',
    }, method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode('utf-8'))
    except urllib.error.HTTPError as error:
        status = error.code
        invalid = False
        try:
            data = json.loads(error.read().decode('utf-8'))
            detail = data.get('error', {}) if isinstance(data, dict) else {}
            message = detail.get('message', '') if isinstance(detail, dict) else ''
            invalid = str(message).split(' ')[0] in {
                'TOKEN_EXPIRED', 'INVALID_REFRESH_TOKEN', 'USER_DISABLED', 'USER_NOT_FOUND',
            }
        except (ValueError, OSError, http.client.HTTPException):
            pass
        finally:
            error.close()
        if invalid:
            raise AuthError('Firebase 刷新授权失效，需要重新登录并导入刷新凭据', reauth=True) from None
        raise AuthError(f'{stage}失败（HTTP {status}），请检查网络及授权配置') from None
    except (ValueError, OSError, urllib.error.URLError, http.client.HTTPException):
        raise AuthError(f'{stage}网络异常或响应损坏，请稍后重试') from None
    if not isinstance(result, dict):
        raise AuthError(f'{stage}响应格式异常')
    return result


def refresh_login():
    """返回新的 Web Shop accessToken，绝不输出上游原始响应或凭据。"""
    with _locked():
        try:
            state = json.loads(AUTH_FILE.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raise AuthError('没有可用的刷新配置，请先运行 signin.py --save-refresh-token') from None
        if not isinstance(state, dict) or not _secret(state.get('refresh_token')) or \
                not isinstance(state.get('user_id', ''), str):
            raise AuthError('刷新配置格式异常，请重新导入')
        config = _request(FIREBASE_CONFIG_URL, None, '读取官网 Firebase 配置', method='GET')
        if config.get('projectId') != FIREBASE_PROJECT_ID or not _secret(config.get('apiKey')):
            raise AuthError('官网 Firebase 配置缺少有效 Key 或项目不匹配，停止登录')
        api_key = urllib.parse.quote(config['apiKey'], safe='')
        result = _request('https://securetoken.googleapis.com/v1/token?key=' + api_key,
                       {'grant_type': 'refresh_token', 'refresh_token': state['refresh_token']},
                       'Firebase 刷新', form=True)
        if not all(_secret(result.get(key)) for key in ('id_token', 'refresh_token', 'user_id')):
            raise AuthError('Firebase 刷新响应缺少有效凭据')
        uid = result['user_id']
        if state.get('user_id') and uid != state['user_id']:
            raise AuthError('刷新返回的账号与已保存账号不一致，停止登录')
        # 轮换必须先保存，后续 Neon 网络故障也不能丢失新的刷新凭据。
        state['refresh_token'] = result['refresh_token']
        _write(state)
        lookup = _request('https://identitytoolkit.googleapis.com/v1/accounts:lookup?key=' + api_key,
                       {'idToken': result['id_token']}, 'Firebase 账号核对')
        users = lookup.get('users')
        if not isinstance(users, list) or len(users) != 1 or not isinstance(users[0], dict) or \
                users[0].get('localId') != uid:
            raise AuthError('Firebase 账号信息不匹配，停止登录')
        providers = users[0].get('providerUserInfo')
        if not isinstance(providers, list):
            raise AuthError('账号缺少 Google 授权信息')
        google = next((p for p in providers if isinstance(p, dict) and
                       p.get('providerId') == 'google.com' and _secret(p.get('rawId'))), None)
        if not google:
            raise AuthError('账号缺少 Google 授权信息')
        state['user_id'] = uid
        _write(state)
        neon = _request('https://www.neonapi.com/api/accounts/v3/weblogin/account', {
            'provider': 'FIREBASE', 'provider_user_srl': uid,
            'provider_sns': 'GOOGLE', 'provider_sns_srl': google['rawId'],
            'app_id': NEON_APP_ID, 'provider_user_jwt': result['id_token'],
            'mob_svc_yn': 'N', 'privacy_yn': 'N', 'ad_yn': 'N', 'ad_night_yn': 'N',
            'release_ymd': '251118',
        }, 'Neon 登录')
        if neon.get('result_code') != '000' or not _secret(neon.get('value')):
            raise AuthError('Neon 登录未成功，需检查账号授权或官网登录流程')
        login = _request(WEBSHOP_API + '/api/login',
                      {'token': neon['value'], 'nationCode': ''}, 'Web Shop 登录')
        data = login.get('data')
        if login.get('code') == 'FAIL' or not isinstance(data, dict) or not _secret(data.get('accessToken')):
            raise AuthError('Web Shop 未返回有效 Token，需检查官网登录流程')
        state['token_sha256'] = hashlib.sha256(data['accessToken'].encode()).hexdigest()
        _write(state)
        return data['accessToken']
