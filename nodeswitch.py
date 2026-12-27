#!/usr/bin/env python3
"""NodeSwitch 2 | OpenWrt PassWall2. Interactive by default, --check or --apply for cron."""
import base64
import getpass
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, urlsplit

ROOT = Path('/etc/nodeswitch')
CONFIG = ROOT / 'config.json'
BLOCK = ROOT / 'blocked.json'
HOLDS = ROOT / 'reset-holds.json'
SCHEDULE = Path('/var/lock/nodeswitch-schedule.json')
ALERT = Path('/var/lock/nodeswitch-alert.json')
TEST = Path('/usr/share/passwall2/test.sh')
GLOBAL = 'passwall2.@global[0].node'
INIT = '/etc/init.d/passwall2'
TIERS = ('首要', '次要', '备用')
PASSWORD = Path('/etc/nodeswitch.password')


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def load(path, default):
    if not path.exists():
        return default
    check(os.name != 'posix' or not path.stat().st_mode & 0o077, f'请先 chmod 600 {path}')
    return json.loads(path.read_text('utf-8'))


def store(path, value):
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
    os.replace(f.name, path)


def request(url, headers, payload=None):
    u = urlsplit(url)
    check(u.scheme == 'https' and u.hostname and not u.username, '地址必须使用 HTTPS')
    con = http.client.HTTPSConnection(u.hostname, u.port, timeout=15, context=ssl.create_default_context())
    try:
        body = json.dumps(payload).encode() if payload else None
        con.request('POST' if payload else 'GET', u.path + ('?' + u.query if u.query else ''), body, headers)
        response = con.getresponse()
        check(response.status == 200, f'{u.hostname} HTTP {response.status}，检查口令、UA 或访问规则')
        data = json.loads(response.read(4194304))
        check(isinstance(data, dict), '接口未返回 JSON 对象')
        return data
    finally:
        con.close()


def site_url(value):
    url = value.strip().rstrip('/')
    check(re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?',url), '请填写 HTTPS 站点根地址，不含路径和参数')
    try:
        port = urlsplit(url).port
    except ValueError:
        raise RuntimeError('站点端口无效')
    check(port != 0, '站点端口无效')
    return url.lower()


def servers(c):
    url = site_url(c['url'])
    headers = {'User-Agent': c['ua'], 'Cache-Control': 'no-cache'}
    password = c.get('password', '')
    if c.get('password_file'):
        saved = load(CONFIG,{})
        check(saved.get('password_file') and site_url(saved['url']) == url and not PASSWORD.stat().st_mode & 0o077, '口令文件权限或站点不匹配')
        password = PASSWORD.read_text('ascii').strip()
        check(re.fullmatch(r'[!-~]+', password), '口令文件内容无效')
    if password:
        headers['X-App-Password'] = password
    data = request(url + '/api/servers', headers)
    rows = data.get('servers')
    check(not data.get('error') and isinstance(rows, list) and rows, 'CFM 没有可见服务器，请检查 App 口令和接口版本')
    result = {}
    for row in rows:
        sid = row.get('id')
        check(isinstance(sid, str) and sid and sid not in result, 'CFM 服务器 ID 缺失或重复')
        result[sid] = row
    return result


def ding(c, msg):
    url = c.get('hook')
    check(url and re.fullmatch(r'https://oapi\.dingtalk\.com/robot/send\?access_token=[A-Za-z0-9_-]+', url), '请设置钉钉机器人 Webhook')
    secret = c.get('secret')
    if secret:
        ts = str(int(time.time() * 1000))
        digest = hmac.new(secret.encode(), (ts + '\n' + secret).encode(), hashlib.sha256).digest()
        url += '&timestamp=' + ts + '&sign=' + quote(base64.b64encode(digest), safe='')
    data = request(url, {'Content-Type': 'application/json'}, {'msgtype': 'text', 'text': {'content': 'NodeSwitch ' + msg}})
    check(data.get('errcode') == 0, f"钉钉返回错误码 {data.get('errcode')}，请检查加签、关键词或白名单")
    print('钉钉已接受消息')


def notify(c, issue):
    if not c.get('hook'):
        return
    old = load(ALERT, {})
    now = int(time.time())
    if not issue and not old.get('issue'):
        return
    if issue == old.get('issue') and 0 <= now - old.get('ts', 0) < 3600:
        return
    ding(c, issue or '恢复：已有可用代理线路，检查正常')
    store(ALERT, {'issue': issue, 'ts': now})


def uci(*args):
    return subprocess.check_output(['uci', '-q', *args], encoding='utf-8', timeout=12).strip()


def inventory():
    sections = {}
    for line in uci('show', 'passwall2').splitlines():
        m = re.fullmatch(r'passwall2\.([A-Za-z0-9_]+)(?:\.([A-Za-z0-9_]+))?=(.*)', line)
        if m:
            sections.setdefault(m[1], {})[m[2]] = m[3].strip("'")
    nodes = {k: v for k, v in sections.items() if v.get(None) == 'nodes'}
    real = {k: v.get('remarks') or k for k, v in nodes.items() if v.get('address') and v.get('port') and not v.get('protocol', '').startswith('_')}
    top = uci('get', GLOBAL)
    active = nodes.get(top, {})
    routes = {}
    if active.get('protocol') == '_shunt':
        for key, value in active.items():
            if (key in ('default_node', 'main_node') or sections.get(key, {}).get(None) == 'shunt_rules') and value in nodes:
                routes[f'passwall2.{top}.{key}'] = value
    elif top in real:
        routes[GLOBAL] = top
    return top, real, routes, {k: v.get('remarks', k) for k, v in nodes.items()}


def diagnostic():
    top, real, routes, names = inventory()
    print('全局入口', top, names.get(top, '?'), ' 实体线路', len(real))
    for key, val in routes.items():
        print('可接管', key, '→', names[val], val)
    print('url_test_node 支持情况', TEST.exists() and 'url_test_node' in TEST.read_text(errors='ignore'))
    if not routes:
        print('未找到直接指向节点的出口。请检查分流规则和默认节点。')


def ask(label, default=''):
    return input(f'{label} [{default}] > ').strip() or str(default)


def hidden(label, default=''):
    v = getpass.getpass(label + ('（回车保留，- 清空）' if default else '（可留空）') + ' > ').strip()
    return '' if v == '-' else v or default


def pick(keys, label, default='', multi=False):
    while True:
        raw = ask(label, default).replace('，', ',').replace(' ', ',')
        nums = [v for v in raw.split(',') if v]
        if nums and (multi or len(nums) == 1) and all(v.isdecimal() and 1 <= int(v) <= len(keys) for v in nums):
            return [keys[int(v)-1] for v in nums]
        print('请输入列表内的序号')


def setup(old):
    top, real, routes, names = inventory()
    print('当前全局入口', names.get(top, top), top)
    check(routes and real, '没有可管理出口，运行 --inspect 核对分流模式')
    for i, (key, val) in enumerate(routes.items(), 1):
        print(i, key, '→', names[val], val)
    prev = old.get('key')
    pair = [f'passwall2.{top}.{rule}' for rule in ('PROXY_DOMAIN','PROXY_IP')]
    default = [prev] + old.get('linked', []) if prev in routes else []
    if not default and all(k in routes for k in pair) and routes[pair[0]] == routes[pair[1]]:
        default = pair
    selected = pick(list(routes), '接管出口，多项用逗号分隔，所选出口须指向相同节点', ','.join(str(list(routes).index(k)+1) for k in default if k in routes), True)
    check(len(set(selected)) == len(selected) and len({routes[k] for k in selected}) == 1, '出口重复或当前节点不同')
    key = selected[0]
    url = site_url(ask('CFM 站点', old.get('url', '')))
    c = dict(top=top, key=key, linked=selected[1:], url=url, original=routes[key])
    if prev == key and routes[key] in old.get('managed', []):
        c['original'] = old['original']
    if old.get('password_file') and url == site_url(old['url']) and PASSWORD.is_file():
        print('使用路由器已保存的 CFM 口令文件')
        c['password_file'] = True
    else:
        c['password'] = hidden('CFM App 口令', old.get('password', '') if url == old.get('url') else '')
    c['ua'] = ask('CFM User-Agent', old.get('ua', 'NodeSwitch/2'))
    pool = servers(c)
    keys = list(real)
    print('\n可用实体节点（排除分流、均衡组和无地址节点）')
    for i, node in enumerate(keys, 1):
        print(f'{i:2}  {node}  {real[node]}')
    print('按优先级选择，每档可填多个序号，逗号分隔。同档优先保留健康的当前线路。')
    used = []
    c['tiers'] = []
    for i, tier in enumerate(TIERS):
        prior = old.get('tiers', [[], [], []])[i]
        default = ','.join(str(keys.index(n)+1) for n in prior if n in keys)
        while True:
            group = pick(keys, tier, default, True)
            if len(set(used + group)) == len(used + group):
                break
            print('不能重复选择节点')
        used.extend(group)
        c['tiers'].append(group)
    c['managed'] = list(set(used + [routes[key], c['original']]))
    ids = list(pool)
    print('\nCFM 服务器，同一台机器的不同协议请绑定相同编号')
    for i, row in enumerate(pool.values(), 1):
        print(i, row.get('name'), row.get('region', ''), row.get('traffic_limit') or '未设额度', row.get('traffic_calc_type', ''))
    c['map'], c['quota'] = {}, {}
    for node in used:
        sid = old.get('map', {}).get(node)
        region = re.match(r'^(JP|HK|US)\b', real[node], re.I)
        matches = [k for k, v in pool.items() if region and str(v.get('region')).upper() == region[1].upper()]
        if sid not in pool and len(matches) == 1:
            sid = matches[0]
        sid = pick(ids, real[node] + ' 对应服务器', ids.index(sid)+1 if sid in pool else '')[0]
        c['map'][node] = sid
        if sid in c['quota']:
            continue
        row = pool[sid]
        print('绑定', row.get('name'), '面板额度', row.get('traffic_limit'), '方式', row.get('traffic_calc_type'))
        previous = old.get('quota', {}).get(sid, {})
        while True:
            limit = ask('额度 auto=面板，0=不限，或填字节数/1000GB/1TB（1024进制）', previous.get('limit','auto'))
            if limit == '0' or limit_bytes(row.get('traffic_limit') if limit == 'auto' else limit):
                break
            print('无法识别额度，请手动填写')
        mode = 'auto'
        if limit != '0':
            while True:
                mode = ask('计费 auto=面板，或 total/ul/dl/max', previous.get('mode','auto'))
                if (row.get('traffic_calc_type') if mode == 'auto' else mode) in ('total','ul','dl','max'):
                    break
                print('请手动指定计费方式')
        c['quota'][sid] = dict(limit=limit, mode=mode)
    c['hook'] = hidden('钉钉 Webhook', old.get('hook',''))
    if c['hook']:
        c['secret'] = hidden('钉钉加签 SEC 密钥', old.get('secret','') if old.get('hook') == c['hook'] else '')
    summary(c, real, pool)
    if ask('保存配置？不立即切换 (y/N)', 'n').lower() == 'y':
        store(CONFIG, c)
        print('配置已保存', CONFIG)


def summary(c, real, pool=None):
    if c.get('paused'):
        print('已暂停自动切换，重新保存向导可恢复')
    print('\n管理出口', c['key'], *c.get('linked', []), '初始值', c['original'], '钉钉', '已配置' if c.get('hook') else '未启用')
    for tier, group in zip(TIERS, c['tiers']):
        for n in group:
            sid = c['map'][n]
            print(tier, real.get(n, n + ' 已删除'), '→', (pool or {}).get(sid, {}).get('name') or sid[:8], c['quota'][sid])


def limit_bytes(raw):
    m = re.fullmatch(r'([0-9]+(?:\.[0-9]+)?)\s*(MB|GB|TB|B)?', str(raw).strip().upper())
    return int(float(m[1]) * {'B':1, 'MB':1024**2, 'GB':1024**3, 'TB':1024**4}[m[2] or 'B']) if m else 0


def number(value):
    check(re.fullmatch(r'[0-9]{1,20}', str(value)), '字段缺失或格式异常')
    return int(value)


def eligible(row, q, blocked, now):
    ts = number(row.get('report_timestamp') or row.get('last_updated') or row.get('timestamp'))
    if ts >= 10**10:
        ts //= 1000
    check(1500000000 < ts <= now + 60, '时间戳异常')
    if now - ts >= 300:
        return False, blocked, '上报超时'
    if q['limit'] == '0':
        return True, False, '不限量'
    raw = q['limit']
    if raw == 'auto':
        raw = str(row.get('traffic_limit', '')).strip()
        if re.fullmatch(r'\d+(?:\.\d+)?', raw):
            raw += 'GB'
    limit = limit_bytes(raw)
    mode = row.get('traffic_calc_type') if q['mode'] == 'auto' else q['mode']
    check(limit and mode in ('ul','dl','max','total'), '无有效额度或计费方式')
    rx = number(row.get('net_rx_monthly')) if mode != 'ul' else 0
    tx = number(row.get('net_tx_monthly')) if mode != 'dl' else 0
    pct = (max(rx,tx) if mode == 'max' else rx+tx) * 100 / limit
    blocked = pct >= 98 or (blocked and pct >= 90)
    return not blocked, blocked, f'{mode} {pct:.2f}%' + (' 已停用' if blocked else '')


def probe(node):
    check(re.fullmatch('[A-Za-z0-9_]+', node), '节点编号无效')
    for _ in range(2):
        result = subprocess.run(['/bin/sh', str(TEST), 'url_test_node', node], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=55)
        lines = result.stdout.decode(errors='replace').strip().splitlines()
        text = lines[-1].strip() if lines else ''
        if re.fullmatch(r'(200|204)(?::[0-9.]+)?', text) and result.returncode == 0:
            print(node, '代理测试通过', text)
            return True
        check(re.fullmatch(r'\d{1,3}(?::[0-9.]+)?', text), '测速输出不兼容，请核对 PassWall2 test.sh')
    print(node, '连续两次代理测试失败')
    return False


def reset_seen(row, hold, now):
    ts = number(row.get('report_timestamp') or row.get('last_updated') or row.get('timestamp'))
    if ts >= 10**10:
        ts //= 1000
    used = number(row.get('net_rx_monthly')) + number(row.get('net_tx_monthly'))
    return now >= hold['after'] and ts >= hold['after'] and -60 <= now-ts < 300 and used < hold['baseline'] // 2


def choose(c, current, real, pool, apply):
    prior = set(load(BLOCK, []))
    holds = load(HOLDS, {})
    released = []
    blocked, good = prior.copy(), set()
    for sid, q in c['quota'].items():
        row = pool.get(sid)
        if not row:
            print(sid[:8], 'CFM 未返回该服务器，跳过')
            continue
        try:
            ok, stop, reason = eligible(row, q, sid in blocked, int(time.time()))
            if sid in holds:
                if holds[sid].get('manual'):
                    print(row.get('name'), '已手动停用')
                    continue
                if not ok or not reset_seen(row, holds[sid], int(time.time())):
                    print(row.get('name'), '本周期已限速，等待重置日及月流量回落')
                    continue
                released.append(sid)
        except RuntimeError as exc:
            print(row.get('name'), exc, '跳过')
            continue
        print(row.get('name'), reason)
        (blocked.add if stop else blocked.discard)(sid)
        if ok:
            good.add(sid)
    if apply and blocked != prior:
        store(BLOCK, sorted(blocked))
    if apply and released:
        store(HOLDS, {k:v for k,v in holds.items() if k not in released})
    for group in c['tiers']:
        for node in sorted(group, key=lambda n: n != current):
            if node in real and c['map'][node] in good and probe(node):
                return node
    return None


def save(keys, node):
    staged = []
    try:
        for key in keys:
            uci('set', key + '=' + node)
            staged.append(key)
        uci('commit', 'passwall2')
    except Exception:
        for key in reversed(staged):
            uci('revert', key)
        raise


def switch(c, old, new):
    key = c['key']
    expected = old if key == GLOBAL else c['top']
    keys = [key] + c.get('linked', [])
    check(not uci('changes', 'passwall2') and uci('get', GLOBAL) == expected and all(uci('get', k) == old for k in keys), '配置有改动，本轮跳过')
    save(keys, new)
    try:
        subprocess.run([INIT, 'restart'], check=True, timeout=120)
        check(all(uci('get', k) == new for k in keys), '节点校验失败')
    except Exception:
        print('应用失败，尝试回滚，请核查服务状态')
        if all(uci('get', k) == new for k in keys) and not uci('changes', 'passwall2'):
            save(keys, old)
            subprocess.run([INIT, 'restart'], check=True, timeout=120)
        raise


def run(c, apply, pool=None):
    top, real, routes, names = inventory()
    current = routes.get(c['key'])
    check((top == c['top'] or c['key'] == GLOBAL) and current in c['managed'], '入口或出口已手动改变，暂停接管')
    check(uci('get', 'passwall2.@global[0].enabled') == '1', 'PassWall2 未启用')
    check(TEST.exists() and 'url_test_node' in TEST.read_text(errors='ignore'), '当前固件缺少 url_test_node')
    check(all(routes.get(k) == current for k in c.get('linked', [])), '联动出口已改变，暂停接管')
    print('当前', c['key'], *c.get('linked', []), names[current])
    target = choose(c, current, real, servers(c) if pool is None else pool, apply)
    if not target:
        issue = '无可用候选线路，请检查套餐额度、CFM 上报和代理测速。保留当前出口。'
        print(issue)
        return issue
    if target == current:
        print('保持', names[current])
    elif apply:
        switch(c, current, target)
        print('已切换至', names[target])
    else:
        print('预演，将切换至', names[target], target)
    return ''


def execute(c, apply):
    if apply and c.get('paused'):
        print('自动切换已暂停')
        return 0
    try:
        issue = run(c, apply)
    except Exception:
        if apply:
            notify(c, '检查或切换异常，请核对路由器日志、CFM 接口与 PassWall2 状态')
        raise
    if apply:
        notify(c, issue)
    return 1 if issue else 0


def scheduled():
    c=load(CONFIG,{})
    if not c or c.get('paused') or not c.get('cron_enabled'):
        return 0
    minutes=c.get('cron_minutes',c.get('cron_hours',4)*60)
    check(type(minutes) is int and 1 <= minutes <= 1440,'定时间隔无效')
    now=int(time.time())
    state=load(SCHEDULE,{})
    previous=state.get('last',0)
    if type(previous) not in (int,float) or now-previous < minutes*60:
        return 0
    store(SCHEDULE,{'last':now})
    return execute(c,True)


def main():
    args = sys.argv[1:]
    if args == ['--inspect']:
        diagnostic()
        return 0
    c = load(CONFIG, {})
    if args == ['--scheduled']:
        check(c,'尚未配置')
        return scheduled()
    if args:
        check(args in (['--check'], ['--apply']), '参数 --inspect / --check / --apply / --scheduled，或无参数进入菜单')
        check(c, '先无参数运行完成配置')
        return execute(c, args == ['--apply'])
    check(sys.stdin.isatty(), '交互配置需要 SSH 终端')
    while True:
        c = load(CONFIG, {})
        print('\nNodeSwitch 2  |  98% 停用 · 低于 90% 恢复')
        if c:
            summary(c, inventory()[1])
        print('1 配置向导   2 预演   3 执行一次   4 钉钉测试   5 检查环境   6 恢复原出口并暂停   0 退出')
        op = ask('选择', '2' if c else '1')
        if op == '0':
            break
        if op == '1':
            setup(c)
        elif op == '5':
            diagnostic()
        elif not c:
            print('请先配置')
        elif op == '4':
            ding(c, '测试消息，机器人配置正常')
        elif op == '6' and ask('恢复原出口并暂停？(y/N)', 'n').lower() == 'y':
            top, _, routes, names = inventory()
            current = routes.get(c['key'])
            check(current in c['managed'] and c['original'] in names and (c['key'] == GLOBAL or top == c['top']), '出口已变更，请手动检查')
            if current != c['original']:
                switch(c, current, c['original'])
            c['paused'] = True
            store(CONFIG, c)
            print('已暂停。重新进入配置向导保存后恢复')
        elif op == '2' or (op == '3' and ask('允许修改出口并重启 PassWall2？(y/N)', 'n').lower() == 'y'):
            execute(c, op == '3')
    return 0


if __name__ == '__main__':
    import fcntl
    os.umask(0o077)
    with open('/var/lock/nodeswitch.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit('已有实例运行，请先退出菜单')
        try:
            sys.exit(main())
        except (EOFError, KeyboardInterrupt):
            sys.exit('已取消')
        except RuntimeError as exc:
            sys.exit(str(exc))
        except subprocess.CalledProcessError as exc:
            sys.exit(f'命令失败 {exc.cmd}，请核对 UCI 和服务状态')
        except Exception as exc:
            sys.exit(f'执行异常 {type(exc).__name__}，请检查本地配置、网络、HTTPS 证书及接口格式')
