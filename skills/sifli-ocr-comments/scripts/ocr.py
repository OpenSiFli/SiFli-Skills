"""Local CLI for the internal OCR console. Apply requires Git and either gh or Git Credential Manager."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import subprocess
import sys
import tempfile
from urllib import error, parse, request


TOKEN_FILE = Path.home() / '.config/sifli-ocr/agent.token'
COMMENT_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')


def api_base():
    origin = os.environ.get('SIFLI_OCR_URL', '').strip().rstrip('/')
    url = parse.urlsplit(origin)
    if (url.scheme not in ('http', 'https') or not url.hostname or url.username is not None
            or url.path or url.query or url.fragment or url.port == 0):
        raise SystemExit('请将 SIFLI_OCR_URL 设为巡码管理台地址，只含协议、主机和可选端口')
    return f'{url.scheme}://{url.netloc}/api/agent'


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class ApiError(Exception):
    def __init__(self, code, detail):
        super().__init__(f'HTTP {code} {detail}')
        self.code = code
        self.detail = detail


def api(path, body=None):
    base = api_base()
    if not TOKEN_FILE.exists():
        raise SystemExit('尚无个人 Token，请先运行 apply')
    token = TOKEN_FILE.read_text().strip()
    if not re.fullmatch('ocr_[a-f0-9]{64}', token):
        raise SystemExit('本地 OCR Token 文件格式错误')
    headers = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}
    payload = json.dumps(body).encode() if body is not None else None
    req = request.Request(base + path, data=payload, headers=headers)
    opener = request.build_opener(request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(req, timeout=640 if path.endswith('/comments/batch') else 60) as response:
            return json.load(response)
    except error.HTTPError as exc:
        try:
            detail = json.load(exc).get('detail')
        except ValueError:
            detail = exc.reason
        raise ApiError(exc.code, detail) from None


def github_via_gcm(endpoint):
    """Fetch a GitHub REST endpoint using credentials from Git Credential Manager."""
    env = os.environ.copy()
    env['GIT_TERMINAL_PROMPT'] = '0'
    env['GCM_INTERACTIVE'] = 'never'
    result = subprocess.run(
        ['git', 'credential', 'fill'],
        input='protocol=https\nhost=github.com\n\n',
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
        env=env,
    )
    creds = {}
    for line in result.stdout.splitlines():
        if '=' in line:
            key, value = line.split('=', 1)
            creds[key] = value
    password = creds.get('password')
    if not password:
        raise ValueError('GCM 未返回 github.com 凭据')
    req = request.Request(
        f'https://api.github.com/{endpoint.lstrip("/")}',
        headers={
            'Authorization': f'Bearer {password}',
            'Accept': 'application/vnd.github+json',
            'User-Agent': 'sifli-ocr-apply',
        },
    )
    opener = request.build_opener(NoRedirect())
    try:
        with opener.open(req, timeout=30) as response:
            return json.load(response)
    except error.URLError as exc:
        if not isinstance(exc.reason, ssl.SSLCertVerificationError):
            raise
        ca_res = subprocess.run(
            ['git', 'config', '--path', 'http.sslCAInfo'],
            capture_output=True,
            text=True,
            timeout=10,
        )
        cafile = ca_res.stdout.strip()
        if not cafile or not Path(cafile).is_file():
            raise
        ctx = ssl.create_default_context(cafile=cafile)
        opener = request.build_opener(NoRedirect(), request.HTTPSHandler(context=ctx))
        with opener.open(req, timeout=30) as response:
            return json.load(response)


def github(endpoint):
    try:
        result = subprocess.run(['gh', 'api', '--hostname', 'github.com', endpoint],
                                capture_output=True, text=True, timeout=30, check=True)
        return json.loads(result.stdout)
    except (FileNotFoundError, subprocess.CalledProcessError):
        return github_via_gcm(endpoint)


def profile():
    try:
        user = github('user')
    except (FileNotFoundError, subprocess.CalledProcessError, error.HTTPError, ValueError):
        raise SystemExit(
            '请安装并登录 GitHub CLI (gh auth login -h github.com)，或在 Git Credential Manager 中登录 github.com'
        ) from None
    result = subprocess.run(['git', 'config', 'user.email'], capture_output=True, text=True, timeout=10)
    email = result.stdout.strip() or None
    if not email:
        print('当前 Git 未配置 user.email，配置后可再次运行 apply 补录', file=sys.stderr)
    return dict(github_id=user['id'], login=user['login'], email=email)


def apply(replace_revoked):
    api_base()  # Check the console address before creating or replacing a token.
    identity = profile()
    if replace_revoked and api('/tokens/me')['status'] != 'revoked':
        raise SystemExit('现有 Token 仍有效')
    if replace_revoked or not TOKEN_FILE.exists():
        TOKEN_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', dir=TOKEN_FILE.parent, delete=False) as handle:
            handle.write('ocr_' + secrets.token_hex(32) + '\n')
        temp = Path(handle.name)
        try:
            if replace_revoked:
                temp.replace(TOKEN_FILE)
            else:
                os.link(temp, TOKEN_FILE)
        finally:
            temp.unlink(missing_ok=True)
    return api('/tokens/apply', identity)


def list_comments(change):
    path = f'/changes/{change}/comments'
    result = api(path)
    while result.get('next_after'):
        cursor = result['next_after']
        page = api(path + '?' + parse.urlencode({'after': cursor}))
        if page['revision'] != result['revision'] or (page['next_after'] and page['next_after'] <= cursor):
            raise SystemExit('查询期间版本或分页状态发生变化，请重新查询')
        result['comments'].extend(page['comments'])
        result['next_after'] = page['next_after']
    return result


def validate_batch(items):
    if not isinstance(items, list) or not 1 <= len(items) <= 20:
        raise ValueError('批量关闭清单须为包含 1 至 20 条评论的 JSON 数组')
    seen = set()
    for index, item in enumerate(items, 1):
        if not isinstance(item, dict) or set(item) - {'comment_id', 'action', 'message', 'latest_reply_id', 'reason'}:
            raise ValueError(f'第 {index} 条评论字段无效')
        key, latest = item.get('comment_id'), item.get('latest_reply_id')
        if not isinstance(key, str) or not COMMENT_ID.fullmatch(key):
            raise ValueError(f'第 {index} 条评论 ID 无效')
        if latest is not None and (not isinstance(latest, str) or not COMMENT_ID.fullmatch(latest)):
            raise ValueError(f'第 {index} 条评论的跟帖 ID 无效')
        if key in seen:
            raise ValueError(f'重复的评论 ID：{key}')
        seen.add(key)
        message = item.get('message')
        if (not isinstance(message, str) or not 1 <= len(message.strip()) <= 1000
                or '[sifli-ocr' in message or '\0' in message):
            raise ValueError(f'第 {index} 条评论的处理说明无效')
        if item.get('action') == 'dismiss':
            if item.get('reason') not in ('false_positive', 'wont_fix'):
                raise ValueError(f'第 {index} 条评论须填写有效的关闭理由')
        elif item.get('action') != 'resolve' or 'reason' in item:
            raise ValueError(f'第 {index} 条评论的处理方式无效')


def batch_comments(change, revision, items):
    if not 1 <= change <= 2147483647 or not re.fullmatch('[a-f0-9]{40}', revision):
        raise ValueError('Change 编号或 revision 无效')
    validate_batch(items)
    path = f'/changes/{change}/comments'
    try:
        return api(path + '/batch', dict(revision=revision, items=items))
    except ApiError as exc:
        # Only an absent route rules out a write. Never replay a timed-out batch.
        if exc.code != 404 or exc.detail != 'Not Found':
            raise

    results = []
    for item in items:
        body = dict(item, revision=revision)
        key, action = body.pop('comment_id'), body.pop('action')
        try:
            receipt = api(f'{path}/{key}/{action}', body)
        except ApiError as exc:
            receipt = dict(comment_id=key, status='failed', error=exc.detail)
        except (OSError, ValueError):
            receipt = dict(comment_id=key, status='failed', error='unconfirmed')
        results.append(receipt)
    return dict(change=change, revision=revision, mode='sequential', results=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('apply').add_argument('--replace-revoked', action='store_true')
    commands.add_parser('status')
    listing = commands.add_parser('list')
    listing.add_argument('change', type=int)
    listing.add_argument('--source', choices=['human', 'ocr'], help='只看人工评论或 OCR 评论')
    batch = commands.add_parser('batch', help='一次提交同一 Change 的 1 至 20 条人工或 OCR 评论')
    batch.add_argument('change', type=int)
    batch.add_argument('--revision', required=True, help='list 返回的最新 revision')
    batch.add_argument('--file', required=True, help='JSON 数组文件，每项含 comment_id、action、message，传 - 从标准输入读取')
    resolve = commands.add_parser('resolve', help='回复并解决人工评论或已修复的 OCR 意见')
    dismiss = commands.add_parser('dismiss', help='说明误报或本次不处理的原因并关闭人工或 OCR 评论')
    dismiss.add_argument('--reason', required=True, choices=['false_positive', 'wont_fix'],
                         help='false_positive 表示误报，wont_fix 表示本次不处理')
    for command in (resolve, dismiss):
        command.add_argument('change', type=int)
        command.add_argument('comment_id')
        command.add_argument('--revision', required=True, help='list 返回的最新 revision')
        command.add_argument('--latest-reply-id', help='人工评论有跟帖时，填写已核对的 latest_reply.id')
        command.add_argument('--message', required=True, help='公开回复到 Gerrit 的处理说明')
    args = parser.parse_args()
    if args.command == 'apply':
        return apply(args.replace_revoked)
    if args.command == 'status':
        return api('/tokens/me')
    if args.command == 'list':
        result = list_comments(args.change)
        if args.source:
            result['comments'] = [item for item in result['comments'] if item['source'] == args.source]
        return result
    if args.command == 'batch':
        try:
            raw = sys.stdin.read() if args.file == '-' else Path(args.file).read_text(encoding='utf-8')
            items = json.loads(raw)
        except (OSError, ValueError) as exc:
            parser.error(f'无法读取批量关闭清单：{exc}')
        return batch_comments(args.change, args.revision, items)
    if not COMMENT_ID.fullmatch(args.comment_id):
        parser.error('评论 ID 无效')
    body = dict(revision=args.revision, message=args.message)
    if args.latest_reply_id:
        body['latest_reply_id'] = args.latest_reply_id
    if args.command == 'dismiss':
        body['reason'] = args.reason
    return api(f'/changes/{args.change}/comments/{args.comment_id}/{args.command}', body)


if __name__ == '__main__':
    try:
        result = main()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if any(item['status'] == 'failed' for item in result.get('results', [])):
            sys.exit(1)
    except ApiError as exc:
        raise SystemExit(str(exc)) from None
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f'调用失败，请核对网络、登录和本地配置。{exc}') from None
