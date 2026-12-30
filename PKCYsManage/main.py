# -*- coding:utf-8 -*-
from flask import Flask, render_template, request, jsonify, send_from_directory, redirect, url_for, abort, Response, session, flash, send_file, g, has_request_context
from functools import wraps
import copy
import hashlib
from io import BytesIO
import json
import os
import secrets
import shutil
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import hmac
from werkzeug.utils import secure_filename
import datetime

app = Flask(__name__)
_session_secret = os.environ.get('PKC_SESSION_SECRET', '').strip()
if not _session_secret and os.environ.get('VERCEL'):
    raise RuntimeError('PKC_SESSION_SECRET 未配置，拒绝启动。')
app.secret_key = _session_secret or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=bool(os.environ.get('VERCEL')) or os.environ.get('PKC_COOKIE_SECURE', '').lower() in {'1', 'true', 'yes'},
    MAX_CONTENT_LENGTH=10 * 1024 * 1024,
)

# 设置文件路径
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.abspath(os.environ.get('PKC_DATA_DIR', BASE_DIR))
os.makedirs(DATA_DIR, exist_ok=True)
JSON_FILE = os.path.join(DATA_DIR, 'ys.json')
BLOB_PATH = os.environ.get('PKC_BLOB_PATH', 'pkc/ys.json')
SETTINGS_FILE = os.path.join(DATA_DIR, 'system_settings.json')
SETTINGS_BLOB_PATH = os.environ.get('PKC_SETTINGS_BLOB_PATH', 'pkc/settings.json')
for _data_name in ('ys.json', 'system_settings.json'):
    _legacy_path = os.path.join(BASE_DIR, _data_name)
    _target_path = os.path.join(DATA_DIR, _data_name)
    if os.path.abspath(_legacy_path) != os.path.abspath(_target_path) and os.path.exists(_legacy_path) and not os.path.exists(_target_path):
        try:
            shutil.copyfile(_legacy_path, _target_path)
        except OSError:
            app.logger.exception('Unable to migrate legacy data file %s', _data_name)
# BG_SOUND_DIR = 'bgSound'  # 背景音文件夹

def _blob_credentials():
    token = os.environ.get('BLOB_READ_WRITE_TOKEN', '').strip()
    # Read-write tokens include the store ID. Prefer that authoritative value
    # so persistence remains enabled when only the standard Blob token is
    # injected at runtime. The separate variable remains a fallback.
    token_parts = token.split('_')
    store_id = ''
    if len(token_parts) >= 5 and token_parts[:3] == ['vercel', 'blob', 'rw']:
        store_id = token_parts[3]
    if not store_id:
        store_id = os.environ.get('BLOB_STORE_ID', '').strip()
        if store_id.startswith('store_'):
            store_id = store_id.removeprefix('store_')
    return token, store_id

def _blob_storage_available():
    token, store_id = _blob_credentials()
    return bool(token and store_id)

# 读取 JSON 文件
def _blob_url(path=BLOB_PATH, use_cache=True):
    _, store_id = _blob_credentials()
    encoded_path = urllib.parse.quote(path, safe='/')
    cache_query = '' if use_cache else f'?nocache={datetime.datetime.now().timestamp()}'
    return f'https://{store_id}.private.blob.vercel-storage.com/{encoded_path}{cache_query}'

def _blob_request(path=BLOB_PATH, method='GET', body=None, content_type='application/json', use_cache=True, if_match=None):
    token, store_id = _blob_credentials()
    if not token or not store_id:
        raise RuntimeError('Vercel Blob 凭据不完整。')

    headers = {'Authorization': f'Bearer {token}'}
    if not use_cache:
        headers['Cache-Control'] = 'no-cache, no-store'
    url = _blob_url(path, use_cache=use_cache)
    if method != 'GET':
        encoded_path = urllib.parse.quote(path, safe='/')
        # Keep the trailing slash used by Vercel's Blob client request path.
        url = f'https://vercel.com/api/blob/?pathname={encoded_path}'
        headers.update({
            'x-api-version': '13',
            'x-vercel-blob-store-id': store_id,
            'x-vercel-blob-access': 'private',
            'x-allow-overwrite': '1',
            'x-add-random-suffix': '0',
            'x-content-type': content_type,
            'x-content-length': str(len(body or b'')),
        })
        if if_match:
            headers['x-if-match'] = if_match
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    return urllib.request.urlopen(request, timeout=12)

def read_json_file(file, blob_path=None, use_cache=True):
    if os.environ.get('VERCEL') and not _blob_storage_available():
        raise RuntimeError('Vercel Blob 凭据缺失，拒绝读取本地打包数据。')
    if _blob_storage_available():
        try:
            with _blob_request(path=blob_path or BLOB_PATH, use_cache=use_cache) as response:
                if has_request_context():
                    etags = getattr(g, 'blob_etags', {})
                    etags[blob_path or BLOB_PATH] = response.headers.get('etag')
                    g.blob_etags = etags
                return json.loads(response.read().decode('utf-8'))
        except urllib.error.HTTPError as error:
            if error.code != 404:
                app.logger.exception('Unable to read Blob data')
                raise
            if has_request_context():
                etags = getattr(g, 'blob_etags', {})
                etags[blob_path or BLOB_PATH] = None
                g.blob_etags = etags
            if os.environ.get('VERCEL'):
                return {}
        except (urllib.error.URLError, ValueError):
            app.logger.exception('Unable to read Blob data')
            raise
    if os.path.exists(file):
        with open(file, 'r', encoding='utf-8') as f:
            return json.load(f)
    legacy_file = os.path.join(BASE_DIR, os.path.basename(file))
    if os.path.abspath(legacy_file) != os.path.abspath(file) and os.path.exists(legacy_file):
        with open(legacy_file, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {}

# 加载用户数据
def load_users():
    with open(os.path.join(BASE_DIR, 'config.json'), 'r', encoding='utf-8') as f:
        data = json.load(f)
    return data['users']

def get_config():
    with open(os.path.join(BASE_DIR, 'config.json'), 'r', encoding='utf-8') as f:
        data = json.load(f)
    return data

if os.environ.get('VERCEL'):
    userConfig = {'标题': 'PKC音色管理系统', 'users': [], '接口密钥': '', '端口': '39900'}
    default_user = {'username': '', 'password': ''}
else:
    userConfig = get_config()
    default_user = userConfig['users'][0]
DEFAULT_SYSTEM_SETTINGS = {
    'PKC_TITLE': os.environ.get('PKC_TITLE', userConfig['标题']),
    'PKC_USER': os.environ.get('PKC_USER', default_user['username']),
    'PKC_PASSWORD': os.environ.get('PKC_PASSWORD', default_user['password']),
    'PKC_MY': os.environ.get('PKC_MY', userConfig['接口密钥']),
}
SYSTEM_SETTING_KEYS = tuple(DEFAULT_SYSTEM_SETTINGS.keys())

def _csrf_token():
    token = session.get('_csrf_token')
    if not token:
        token = secrets.token_urlsafe(32)
        session['_csrf_token'] = token
    return token

def _auth_session_fingerprint(settings):
    secret = app.secret_key
    if isinstance(secret, str):
        secret = secret.encode('utf-8')
    credentials = json.dumps(
        [settings['PKC_USER'], settings['PKC_PASSWORD']],
        ensure_ascii=False,
        separators=(',', ':'),
    ).encode('utf-8')
    return hmac.new(secret, b'pkc-auth-v1\0' + credentials, hashlib.sha256).hexdigest()

def _session_matches_settings(settings):
    username = session.get('username', '')
    fingerprint = session.get('_auth_fingerprint', '')
    if not username or not fingerprint or username != settings['PKC_USER']:
        return False
    return hmac.compare_digest(fingerprint, _auth_session_fingerprint(settings))

app.jinja_env.globals['csrf_token'] = _csrf_token
_audio_data_lock = threading.RLock()

@app.before_request
def _protect_mutating_requests():
    if request.method not in {'POST', 'PUT', 'PATCH', 'DELETE'}:
        return None
    expected = session.get('_csrf_token')
    provided = request.form.get('csrf_token') or request.headers.get('X-CSRF-Token')
    if not expected or not provided or not hmac.compare_digest(str(expected), str(provided)):
        if request.is_json or request.path.startswith('/api/'):
            return jsonify({'error': 'CSRF 校验失败，请刷新页面后重试。'}), 400
        flash('页面已过期，请刷新后重试。', 'danger')
        return redirect(url_for('dashboard' if 'username' in session else 'index'))
    return None

@app.before_request
def _lock_audio_data_writes():
    if request.method == 'POST' and request.endpoint == 'dashboard':
        _audio_data_lock.acquire()
        g.audio_data_lock_acquired = True

@app.teardown_request
def _unlock_audio_data_writes(_error=None):
    if getattr(g, 'audio_data_lock_acquired', False):
        _audio_data_lock.release()

@app.after_request
def _security_headers(response):
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'DENY')
    response.headers.setdefault('Referrer-Policy', 'same-origin')
    response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
    if request.path in {'/', '/login', '/dashboard', '/api-url', '/ysList'} or request.path.startswith('/backup/'):
        response.headers['Cache-Control'] = 'no-store, private'
    return response

def get_system_settings():
    if _blob_storage_available():
        try:
            with _blob_request(path=SETTINGS_BLOB_PATH, use_cache=False) as response:
                stored_settings = json.loads(response.read().decode('utf-8'))
                if has_request_context():
                    etags = getattr(g, 'blob_etags', {})
                    etags[SETTINGS_BLOB_PATH] = response.headers.get('etag')
                    g.blob_etags = etags
        except (urllib.error.HTTPError, urllib.error.URLError) as error:
            if isinstance(error, urllib.error.HTTPError) and error.code != 404:
                raise
            stored_settings = {}
            if has_request_context() and isinstance(error, urllib.error.HTTPError) and error.code == 404:
                etags = getattr(g, 'blob_etags', {})
                etags[SETTINGS_BLOB_PATH] = None
                g.blob_etags = etags
    elif os.path.exists(SETTINGS_FILE) or os.path.exists(os.path.join(BASE_DIR, 'system_settings.json')):
        local_settings_file = SETTINGS_FILE if os.path.exists(SETTINGS_FILE) else os.path.join(BASE_DIR, 'system_settings.json')
        with open(local_settings_file, 'r', encoding='utf-8') as settings_file:
            stored_settings = json.load(settings_file)
    else:
        stored_settings = {}

    if not isinstance(stored_settings, dict):
        raise ValueError('系统设置文件格式错误。')
    settings = {key: str(stored_settings.get(key, default)) for key, default in DEFAULT_SYSTEM_SETTINGS.items()}
    if os.environ.get('VERCEL') and (not settings['PKC_TITLE'].strip() or not settings['PKC_USER'].strip() or not settings['PKC_PASSWORD']):
        raise RuntimeError('Vercel 缺少系统名称或登录凭据，请配置环境变量或私有设置存储。')
    return settings

def save_system_settings(settings):
    if not isinstance(settings, dict) or any(key not in settings for key in SYSTEM_SETTING_KEYS):
        raise ValueError('系统设置不完整。')
    etags = getattr(g, 'blob_etags', {}) if has_request_context() else {}
    save_json_file(SETTINGS_FILE, settings, blob_path=SETTINGS_BLOB_PATH, require_blob=True, if_match=etags.get(SETTINGS_BLOB_PATH))

# 导出 JSON 文件
@app.route('/ysList')
def printYsList():
    api_key = get_system_settings()['PKC_MY']
    if len(api_key) > 0:
        if request.method == 'GET':
            my = request.args.get('my', '')
            if not hmac.compare_digest(my, api_key):
                return "密钥错误！"
        else:
            return "没权限访问"
    # 将数据转换为格式化的 JSON 字符串
    json_data = json.dumps(read_json_file(JSON_FILE, use_cache=False), ensure_ascii=False, indent=4)

    # 创建响应对象，设置内容类型为 JSON
    return Response(
        json_data,
        mimetype='application/json; charset=utf-8',
        headers={'Cache-Control': 'no-store, private'},
    )

@app.route('/api-url')
def api_url():
    if 'username' not in session:
        return jsonify({'error': '请先登录'}), 401
    settings = get_system_settings()
    if not _session_matches_settings(settings):
        session.clear()
        return jsonify({'error': '登录状态已失效，请重新登录。'}), 401
    api_key = settings['PKC_MY']
    endpoint = request.url_root.rstrip('/') + '/ysList'
    if api_key:
        endpoint += '?my=' + urllib.parse.quote(api_key, safe='')
    response = jsonify({'url': endpoint})
    response.headers['Cache-Control'] = 'no-store, private'
    return response
# 保存 JSON 文件
def save_json_file(file, data, blob_path=None, require_blob=False, if_match=None):
    payload = json.dumps(data, indent=4, ensure_ascii=False).encode('utf-8')
    if _blob_storage_available():
        try:
            with _blob_request(path=blob_path or BLOB_PATH, method='PUT', body=payload, if_match=if_match) as response:
                response.read()
            return
        except urllib.error.HTTPError as error:
            try:
                detail = error.read(4096).decode('utf-8', errors='replace')
            except Exception:
                detail = ''
            app.logger.error(
                'Vercel Blob write failed: status=%s detail=%s',
                error.code,
                detail,
            )
            if require_blob or os.environ.get('VERCEL'):
                raise
        except (urllib.error.URLError, ValueError, RuntimeError):
            if require_blob or os.environ.get('VERCEL'):
                raise
    elif os.environ.get('VERCEL'):
        raise RuntimeError('Vercel Blob 凭据缺失，无法持久保存数据。')
    directory = os.path.dirname(os.path.abspath(file))
    os.makedirs(directory, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile('wb', dir=directory, prefix='.pkc-', suffix='.tmp', delete=False) as f:
            temporary_path = f.name
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary_path, file)
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)

def _run_dashboard_action(action_fn, fallback='操作失败，请检查存储配置和连接状态。'):
    try:
        return action_fn()
    except urllib.error.HTTPError as error:
        if error.code in {409, 412}:
            app.logger.info('Dashboard update rejected after a concurrent data change')
            return '数据刚刚被其他请求修改，当前操作未覆盖，请刷新页面后重试。'
        app.logger.exception('Dashboard action failed')
        return fallback
    except Exception:
        app.logger.exception('Dashboard action failed')
        return fallback

def _commit_audio_colors(current, updated):
    # Persist first. Only mutate the request's page state after storage confirms success.
    etags = getattr(g, 'blob_etags', {}) if has_request_context() else {}
    save_json_file(JSON_FILE, updated, if_match=etags.get(BLOB_PATH))
    current.clear()
    current.update(updated)

def _copy_audio_colors(audio_colors):
    return copy.deepcopy(audio_colors)

# 添加分类
def add_category(audio_colors, name, token, sort, desc, url, alias, type):
    name = (name or '').strip()
    if not name:
        return '分类名称不能为空。'
    if name in audio_colors:
        return f"分类【{name}】 已存在。"
    updated = _copy_audio_colors(audio_colors)
    updated[name] = {
        'token': token or 'no',
        'sort': sort or '0',
        'desc': desc or '',
        'url': url or '',
        'alias': alias or '',
        'type': type or 'fish.audio',
        'list': []
    }
    _commit_audio_colors(audio_colors, updated)
    return f"分类【{name}】 已添加。"

# 修改分类
def edit_category(audio_colors, old_name, new_name, token, sort, desc, url, alias, type):
    old_name = (old_name or '').strip()
    new_name = (new_name or '').strip()
    if not old_name or not new_name:
        return '分类名称不能为空。'
    if old_name not in audio_colors:
        return f"分类【{old_name}】 不存在。"
    if new_name != old_name and new_name in audio_colors:
        return f"分类【{new_name}】 已存在，请换一个名称。"
    updated = _copy_audio_colors(audio_colors)
    updated[new_name] = {
        'token': token or 'no',
        'sort': sort or '0',
        'desc': desc or '',
        'url': url or '',
        'alias': alias or '',
        'type': type or 'fish.audio',
        'list': updated[old_name].get('list', [])
    }
    if new_name != old_name:
        del updated[old_name]
    _commit_audio_colors(audio_colors, updated)
    return f"分类【{old_name}】 已修改为【{new_name}】。"

# 删除分类
def delete_category(audio_colors, name):
    if name not in audio_colors:
        return f"分类【{name}】 不存在。"
    updated_audio_colors = _copy_audio_colors(audio_colors)
    del updated_audio_colors[name]
    try:
        _commit_audio_colors(audio_colors, updated_audio_colors)
    except urllib.error.HTTPError as error:
        if error.code in {409, 412}:
            app.logger.info('Category delete rejected after a concurrent data change')
            return '数据刚刚被其他请求修改，当前操作未覆盖，请刷新页面后重试。'
        app.logger.exception('Unable to delete category %s', name)
        return f"分类【{name}】 删除失败，请检查存储配置后重试。"
    except Exception:
        app.logger.exception('Unable to delete category %s', name)
        return f"分类【{name}】 删除失败，请检查存储配置后重试。"
    return f"分类【{name}】 已删除。"

# 管理分类中的 list
def add_to_list(audio_colors, category_name, name, desc, vid, img):
    category_name = (category_name or '').strip()
    name = (name or '').strip()
    desc = (desc or '').strip()
    vid = (vid or '').strip()
    if category_name not in audio_colors:
        return f"分类【{category_name}】 不存在。"
    if not name or not desc or not vid:
        return '音色名称、描述和音色 ID 不能为空。'
    updated = _copy_audio_colors(audio_colors)
    items = updated[category_name].setdefault('list', [])
    if any(item.get('name') == name for item in items):
        return f"音色【{name}】 已存在于分类【{category_name}】。"
    if vid_exists(updated, vid, category_name=category_name):
        return f"音色 ID【{vid}】 已存在。"
    items.append({
        'name': name,
        'desc': desc,
        'img': (img or '').strip(),
        'vid': vid
    })
    _commit_audio_colors(audio_colors, updated)
    return f"音色【{name}】 已添加到分类【{category_name}】。"

def edit_list_item(audio_colors, category_name, old_name, new_name, desc, vid, img, old_vid=None):
    category_name = (category_name or '').strip()
    old_name = (old_name or '').strip()
    old_vid = (old_vid or '').strip()
    new_name = (new_name or '').strip()
    desc = (desc or '').strip()
    vid = (vid or '').strip()
    if category_name not in audio_colors:
        return f"分类【{category_name}】不存在。"
    if not old_name or not new_name or not desc or not vid:
        return '音色名称、描述和音色 ID 不能为空。'
    updated = _copy_audio_colors(audio_colors)
    items = updated[category_name].setdefault('list', [])
    target_index = next((i for i, item in enumerate(items) if old_vid and item.get('vid') == old_vid), None)
    if target_index is None:
        target_index = next((i for i, item in enumerate(items) if item.get('name') == old_name), None)
    if target_index is not None:
        target = items[target_index]
        if new_name != target.get('name') and any(i != target_index and item.get('name') == new_name for i, item in enumerate(items)):
            return f"音色【{new_name}】 已存在于分类【{category_name}】。"
        if vid != target.get('vid') and any(i != target_index and item.get('vid') == vid for i, item in enumerate(items)):
            return f"音色 ID【{vid}】 已存在。"
        items[target_index] = {'name': new_name, 'desc': desc, 'img': (img or '').strip(), 'vid': vid}
        _commit_audio_colors(audio_colors, updated)
        return f"音色【{old_name}】 已修改为【{new_name}】。"
    return f"音色【{old_name}】 不存在于分类【{category_name}】。"

# 删除 list 中的音色
def delete_from_list(audio_colors, category_name, name, vid=None):
    category_name = (category_name or '').strip()
    name = (name or '').strip()
    vid = (vid or '').strip()
    if category_name not in audio_colors:
        return f"分类【{category_name}】 不存在。"
    updated = _copy_audio_colors(audio_colors)
    items = updated[category_name].setdefault('list', [])
    target_index = next((i for i, item in enumerate(items) if vid and item.get('vid') == vid), None)
    if target_index is None and not vid:
        target_index = next((i for i, item in enumerate(items) if item.get('name') == name), None)
    if target_index is None:
        return f"音色【{name}】 不存在于分类【{category_name}】。"
    deleted_name = items.pop(target_index).get('name') or name
    _commit_audio_colors(audio_colors, updated)
    return f"音色【{deleted_name}】已从分类【{category_name}】删除。"

# 检查音色 ID 是否已存在
def vid_exists(audio_colors, vid, category_name=None):
    categories = [audio_colors.get(category_name, {})] if category_name else audio_colors.values()
    for category_data in categories:
        for item in category_data.get('list', []):
            if item.get('vid') == vid:
                return True
    return False

def _validate_voice_library(value):
    if not isinstance(value, dict) or len(value) > 2000:
        return False
    for category_name, category in value.items():
        if not isinstance(category_name, str) or not category_name.strip() or len(category_name) > 200:
            return False
        if not isinstance(category, dict) or not isinstance(category.get('list', []), list):
            return False
        if any(not isinstance(category.get(key, ''), str) for key in ('token', 'sort', 'desc', 'url', 'alias', 'type')):
            return False
        if len(category.get('list', [])) > 100000:
            return False
        for item in category.get('list', []):
            if not isinstance(item, dict):
                return False
            if any(not isinstance(item.get(key, ''), str) for key in ('name', 'desc', 'img', 'vid')):
                return False
            if not item.get('name', '').strip() or not item.get('vid', '').strip():
                return False
    return True

def category_sort_key(category):
    try:
        sort_value = float(category.get('sort')) if isinstance(category, dict) else 0
    except (TypeError, ValueError, OverflowError):
        sort_value = 0
    # Sort numbers start at 1. Legacy/default zero values stay after explicitly
    # ranked categories, while stable sorting preserves ties and their old order.
    if not 0 < sort_value < float('inf'):
        return (1, 0)
    return (0, sort_value)

def backup_json_file(file):
    backup_time = datetime.datetime.now().strftime('%Y-%m-%d_%H-%M-%S-%f')
    backup_name = f"{os.path.basename(file)}_{backup_time}.json"
    backup_path = f"pkc/backups/{backup_name}"
    payload = read_json_file(file, use_cache=False)
    save_json_file(os.path.join(DATA_DIR, 'backup', backup_name), payload, blob_path=backup_path, require_blob=_blob_storage_available())
    return backup_name

# 导出 JSON 文件
@app.route('/export')
def export_json():
    if 'username' not in session:
        flash('请先登录！', 'warning')
        return redirect(url_for('index'))
    if not _session_matches_settings(get_system_settings()):
        session.clear()
        flash('登录状态已失效，请重新登录。', 'warning')
        return redirect(url_for('index'))
    payload = json.dumps(read_json_file(JSON_FILE), indent=4, ensure_ascii=False)
    return Response(payload, mimetype='application/json; charset=utf-8',
                    headers={
                        'Content-Disposition': 'attachment; filename=ys.json',
                        'Cache-Control': 'no-store, private',
                    })
@app.route('/backup/<filename>')
def download_backup(filename):
    if 'username' not in session:
        abort(401)
    if not _session_matches_settings(get_system_settings()):
        session.clear()
        abort(401)
    if not filename.startswith('ys.json_') or not filename.endswith('.json') or '/' in filename or '\\' in filename:
        abort(404)
    if _blob_storage_available():
        try:
            with _blob_request(path=f'pkc/backups/{filename}', use_cache=False) as response:
                payload = response.read()
        except urllib.error.HTTPError as error:
            if error.code == 404:
                abort(404)
            raise
        return send_file(BytesIO(payload), mimetype='application/json', as_attachment=True, download_name=filename)
    return send_from_directory(os.path.join(DATA_DIR, 'backup'), filename, as_attachment=True, mimetype='application/json')

@app.route('/logout', methods=['POST'])
def logout():
    session.clear()
    flash('已成功注销！', 'info')
    return redirect(url_for('index'))

@app.route('/')
def index():
    settings = get_system_settings()
    if 'username' in session:
        if _session_matches_settings(settings):
            return redirect(url_for('dashboard'))
        session.clear()
    return render_template('login.html', titleName=settings['PKC_TITLE'])

@app.route('/login', methods=['POST'])
def login():
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '')
    settings = get_system_settings()

    if hmac.compare_digest(username, settings['PKC_USER']) and hmac.compare_digest(password, settings['PKC_PASSWORD']):
        session.clear()
        session['username'] = username
        session['_auth_fingerprint'] = _auth_session_fingerprint(settings)
        _csrf_token()
        flash('登录成功！', 'success')
        return redirect(url_for('dashboard'))

    flash('用户名或密码错误！', 'danger')
    return render_template('login.html', titleName=settings['PKC_TITLE'])

# 处理表单提交
@app.route('/dashboard', methods=['POST', 'GET'])
def dashboard():
    if 'username' not in session:
        flash('请先登录！', 'warning')
        return redirect(url_for('index'))
    settings = get_system_settings()
    if not _session_matches_settings(settings):
        session.clear()
        flash('登录状态已失效，请重新登录。', 'warning')
        return redirect(url_for('index'))

    # Saving settings must not depend on the independent voice-library store.
    # Otherwise a Blob outage in ys.json can prevent credential recovery.
    if request.method == 'POST' and request.form.get('action') == 'save_settings':
        title = request.form.get('PKC_TITLE', '').strip()
        new_username = request.form.get('PKC_USER', '').strip()
        new_password = request.form.get('PKC_PASSWORD', '') or settings['PKC_PASSWORD']
        new_api_key = request.form.get('PKC_MY', '') or settings['PKC_MY']
        if request.form.get('clear_PKC_MY') == 'yes':
            new_api_key = ''
        if not title or not new_username or not new_password:
            flash('系统名称、用户名和密码不能为空。', 'danger')
        else:
            updated_settings = {
                'PKC_TITLE': title,
                'PKC_USER': new_username,
                'PKC_PASSWORD': new_password,
                'PKC_MY': new_api_key,
            }
            try:
                save_system_settings(updated_settings)
                session['username'] = new_username
                session['_auth_fingerprint'] = _auth_session_fingerprint(updated_settings)
                flash('系统设置已保存。', 'success')
            except urllib.error.HTTPError as error:
                if error.code in {409, 412}:
                    flash('数据刚刚被其他请求修改，系统设置未覆盖，请刷新页面后重试。', 'warning')
                else:
                    app.logger.exception('Unable to persist system settings')
                    flash('保存失败，请检查私有 Blob 配置和连接状态。', 'danger')
            except Exception:
                app.logger.exception('Unable to persist system settings')
                flash('保存失败，请检查私有 Blob 配置和连接状态。', 'danger')
        return redirect(url_for('dashboard', tab='settings'))

    if request.method == 'POST' and request.form.get('action') == 'export':
        return redirect(url_for('export_json'))

    try:
        audio_colors = read_json_file(JSON_FILE, use_cache=False)
    except Exception:
        # The settings page must remain reachable when the independent voice
        # library store is temporarily unavailable, so credentials can still
        # be managed without loading that unrelated data.
        if request.method == 'GET' and request.args.get('tab') == 'settings':
            app.logger.exception('Voice library unavailable while opening settings')
            audio_colors = {}
            flash('音色库暂时无法读取；系统设置仍可查看和保存。', 'warning')
        else:
            raise
    response = None
    valid_dashboard_tabs = {
        'overview', 'addCategory', 'editCategory', 'deleteCategory',
        'addToList', 'editListItem', 'deleteFromList', 'backup', 'import', 'settings',
    }
    requested_tab = request.args.get('tab', '')
    curtabName = requested_tab if requested_tab in valid_dashboard_tabs else None
    selected_category_name = request.args.get('category', '').strip()
    # if request.method == 'GET':
    #     # 获取 URL 参数 y 的值
    #     y = request.args.get('y', type=int)
    if request.method == 'POST':
        action = request.form.get('action')

        # 添加分类
        if action == 'add_category':
            name = request.form.get('name')
            token = request.form.get('token')
            sort = request.form.get('sort')
            desc = request.form.get('desc')
            url = request.form.get('url')
            alias = request.form.get('alias')
            type = request.form.get('type')
            curtabName='addCategory'
            response = _run_dashboard_action(lambda: add_category(audio_colors, name, token, sort, desc, url, alias, type))

        # 修改分类
        elif action == 'edit_category':
            old_name = request.form.get('old_name')
            new_name = request.form.get('new_name')
            token = request.form.get('token')
            sort = request.form.get('sort')
            desc = request.form.get('desc')
            url = request.form.get('url')
            alias = request.form.get('alias')
            type = request.form.get('type')
            response = _run_dashboard_action(lambda: edit_category(audio_colors, old_name, new_name, token, sort, desc, url, alias, type))
            curtabName='editCategory'

    # 删除分类
        elif action == 'delete_category':
            name = request.form.get('name')
            response = delete_category(audio_colors, name)
            curtabName='deleteCategory'

        # 添加到 list
        elif action == 'add_to_list':
            category_name = request.form.get('category_name')
            name = request.form.get('name')
            desc = request.form.get('desc')
            vid = request.form.get('vid')
            img = request.form.get('img')
            response = _run_dashboard_action(lambda: add_to_list(audio_colors, category_name, name, desc, vid, img))
            if response and '已添加到分类' in response:
                selected_category_name = category_name
                curtabName = 'overview'
            else:
                curtabName='addToList'

        # 修改 list 中的音色
        elif action == 'edit_list_item':
            category_name = request.form.get('category_name')
            old_name = request.form.get('old_name')
            old_vid = request.form.get('old_vid')
            new_name = request.form.get('new_name')
            desc = request.form.get('desc')
            vid = request.form.get('vid')
            img = request.form.get('img')
            response = _run_dashboard_action(lambda: edit_list_item(audio_colors, category_name, old_name, new_name, desc, vid, img, old_vid=old_vid))
            curtabName='editListItem'

    # 删除 list 中的音色
        elif action == 'delete_from_list':
            category_name = request.form.get('category_name')
            name = request.form.get('name')
            vid = request.form.get('vid')
            response = _run_dashboard_action(lambda: delete_from_list(audio_colors, category_name, name, vid=vid))
            curtabName='deleteFromList'
    # 备份
        elif action == 'backup':
            backup_name = _run_dashboard_action(lambda: backup_json_file(JSON_FILE), '备份失败，请检查存储配置和连接状态。')
            response = backup_name if str(backup_name).startswith('操作失败') or str(backup_name).startswith('备份失败') else f"备份成功，文件名：{backup_name}，下载地址：/backup/{backup_name}"
            curtabName='backup'
    # 导出
        elif action == 'export':
           # 重定向给 当前路由/export
           return redirect(url_for('export_json'))  # 重定向到 export_json 路由
        # 导入
        elif action == 'import':
            file = request.files.get('import_file')
            curtabName = 'import'
            if not file or not file.filename:
                response = '导入失败，请上传文件。'
            elif not file.filename.lower().endswith('.json'):
                response = '导入失败，请上传正确的 JSON 文件。'
            else:
                try:
                    imported = json.load(file.stream)
                    valid = _validate_voice_library(imported)
                    if not valid:
                        response = '导入失败，JSON 结构不符合 PKC 音色库格式。'
                    else:
                        backup_name = backup_json_file(JSON_FILE)
                        _commit_audio_colors(audio_colors, imported)
                        audio_colors = imported
                        response = f"导入成功，原文件已备份：/backup/{backup_name}"
                except (json.JSONDecodeError, UnicodeDecodeError):
                    response = '导入失败，文件不是有效的 JSON。'
                except Exception:
                    app.logger.exception('Unable to import voice data')
                    response = '导入失败，请检查存储配置和文件内容。'

        # Post/Redirect/Get: refreshing the result page must not submit the form again.
        if response is not None:
            message = str(response)
            if any(word in message for word in ('冲突', '请刷新', '请重试', '被其他请求修改')):
                feedback_type = 'warning'
            elif any(word in message for word in ('失败', '错误', '异常', '无效', '拒绝', '不能为空')):
                feedback_type = 'danger'
            elif any(word in message for word in ('成功', '已添加', '已修改', '已删除', '已导入', '已导出', '已保存')):
                feedback_type = 'success'
            else:
                feedback_type = 'info'
            flash(message, feedback_type)
        return redirect(url_for(
            'dashboard',
            tab=curtabName or 'overview',
            category=selected_category_name or None,
        ))


# 读取所有音色
    audio_colors = dict(sorted(audio_colors.items(), key=lambda entry: category_sort_key(entry[1])))
    settings = get_system_settings()
    # 获取第一个分类的名称和音色列表
    first_category_name = selected_category_name if selected_category_name in audio_colors else (list(audio_colors.keys())[0] if audio_colors else None)
    first_category_audio_colors = audio_colors.get(first_category_name, {}).get('list', [])
    return render_template('index.html',
                       audio_colors=audio_colors,
                       ysCount=len(audio_colors),
                       first_category_name=first_category_name,
                       first_category_audio_colors=first_category_audio_colors,
                       curtabName=curtabName,
                       titleName=settings['PKC_TITLE'],
                       PKC_MY=settings['PKC_MY'],
                       has_api_key=bool(settings['PKC_MY']),
                       system_settings=settings,
                       response=response)  # 将 response 传递到模板


if __name__ == '__main__':
    protValue = userConfig['端口']
    port = protValue if len(protValue) > 0 else "39900"
    app.run(host='0.0.0.0', port=port, debug=False)
