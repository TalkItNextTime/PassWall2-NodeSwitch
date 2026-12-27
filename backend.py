#!/usr/bin/python3 -IB
"""LuCI rpcd executable. Never return the configuration or raw monitor records."""
import sys
import json

if __name__ == '__main__' and sys.argv[1:] == ['list']:
    print('{"status":{},"action":{"op":"","data":""}}')
    sys.exit(0)

import contextlib
import fcntl
import io
import os
import re
import subprocess
import time
from pathlib import Path

sys.path.insert(0, '/usr/share/nodeswitch')
import nodeswitch as ns

RUN = Path('/var/lock')
JOB = RUN / 'nodeswitch-web-job.json'
CACHE = RUN / 'nodeswitch-web-cache.json'
LOCK = RUN / 'nodeswitch.lock'
WORK = {'refresh','probe','switch','check','apply','testding','testcfm','savecfm'}
FIELDS = 'name region reset_day traffic_limit traffic_calc_type net_rx_monthly net_tx_monthly report_timestamp last_updated timestamp'.split()
now = lambda: int(time.time())
CRON_MARK = ('nodeswitch.py --scheduled', 'nodeswitch.py --apply')


def cron_info():
    text = subprocess.run(['crontab','-l'],capture_output=True,text=True).stdout
    own = [x.strip() for x in text.splitlines() if any(mark in x for mark in CRON_MARK) and not x.lstrip().startswith('#')]
    enabled = bool(own)
    minutes = 240
    if own:
        m = re.match(r'^\s*\*\s+\*\s+\*\s+\*\s+\*\s+', own[-1])
        if m:
            c=ns.load(ns.CONFIG,{})
            minutes=c.get('cron_minutes',c.get('cron_hours',4)*60)
            if type(minutes) is not int or not 1 <= minutes <= 1440:
                minutes=240
        else:
            legacy=re.match(r'^\s*0\s+\*/([1-9]|1[0-9]|2[0-4])\s+',own[-1])
            if legacy:
                minutes=int(legacy.group(1))*60
    return enabled, minutes, own[-1] if own else ''


def sync_cron(enabled, minutes):
    ns.check(type(enabled) is bool and type(minutes) is int and 1 <= minutes <= 1440, '定时间隔必须是 1 到 1440 分钟')
    old = subprocess.run(['crontab','-l'],capture_output=True,text=True).stdout.splitlines()
    keep = [x for x in old if not any(mark in x for mark in CRON_MARK)]
    if enabled:
        keep.append(f'* * * * * /usr/bin/python3 /usr/share/nodeswitch/nodeswitch.py --scheduled 2>&1 | /usr/bin/logger -t NodeSwitch')
    subprocess.run(['crontab','-'],input='\n'.join(keep)+'\n',text=True,check=True)


def settings(optional=False):
    c = ns.load(ns.CONFIG,{})
    if not c and optional:
        return dict(url='',ua='NodeSwitch/2',tiers=[[],[],[]],map={},quota={},managed=[],paused=True)
    ns.check(c, '请先在监控设置中连接 CFM。')
    return c


def failure(exc):
    if isinstance(exc, RuntimeError):
        return str(exc)
    if isinstance(exc, BlockingIOError):
        return '正在执行其他任务，或 SSH 菜单尚未关闭。请稍后重试。'
    if isinstance(exc, subprocess.TimeoutExpired):
        return '执行超时，请核对 PassWall2 服务和当前出口。'
    return '操作失败，请检查网络和配置（%s）' % type(exc).__name__


def snapshot(c):
    pool = ns.servers(c)
    cache_pool(c,pool)
    return pool


def cache_pool(c,pool):
    ns.store(CACHE, {'site':c['url'],'ts':now(),'rows':{sid:{k:r.get(k) for k in FIELDS} for sid,r in pool.items()}})


def monitor(c,d,save):
    url=ns.site_url(d.get('url',''))
    ua=d.get('ua','').strip() or 'NodeSwitch/2'
    pwd=d.get('password','')
    ns.check(re.fullmatch(r'[ -~]{1,256}',ua),'UA 仅支持可打印 ASCII 字符')
    ns.check(re.fullmatch(r'[!-~]{0,128}',pwd),'App 口令不可包含空格或换行')
    same=bool(c['url']) and ns.site_url(c['url'])==url
    public=d.get('public') is True
    ns.check(not (public and pwd),'公开访问时请清空口令输入框')
    ns.check(same or pwd or public,'请填写新站点的 App 口令，或明确选择公开访问')
    new=dict(c,url=url,ua=ua)
    if not same or pwd or public:
        new.pop('password_file',None)
        new['password']=pwd
    pool=ns.servers(new)
    if save:
        if not c.get('key'):
            top,_,routes,_=ns.inventory()
            selected=d.get('keys',[])
            ns.check(isinstance(selected,list) and selected and all(k in routes for k in selected) and len(set(selected))==len(selected) and len({routes[k] for k in selected})==1,'请选择指向同一节点的 PassWall2 出口')
            old=routes[selected[0]]
            new.update(top=top,key=selected[0],linked=selected[1:],original=old,managed=[old],paused=True)
        missing=set(c['map'].values())-set(pool)
        ns.check(not missing or not same,'当前凭据无法读取已绑定的全部服务器，原配置已保留')
        if not same and c['url']:
            new['paused']=True
            print('站点已更换，自动切换暂停。请核对线路编排后恢复。')
        ns.store(ns.CONFIG,new)
        cache_pool(new,pool)
    print('可读取 %d 台服务器，%s' % (len(pool),'已保存' if save else '未更改设置'))
    return True


def compute(sid,row,c,holds,blocked,ts):
    q = c['quota'].get(sid, {'mode':'auto','limit':'auto'})
    item = dict(id=sid, name=str(row.get('name') or sid[:8]), region=row.get('region') or '',reset=row.get('reset_day') or '',active=sid in c['map'].values(),held=sid in holds,used=None,limit=None,pct=None,ok=False,reason='无监控数据')
    if not row:
        return item
    try:
        mode = row.get('traffic_calc_type') if q['mode']=='auto' else q['mode']
        raw = q['limit']
        if raw=='auto':
            raw = str(row.get('traffic_limit') or '').strip()
            if re.fullmatch(r'\d+(?:\.\d+)?', raw):
                raw += 'GB'
        limit = ns.limit_bytes(raw)
        if mode in ('total','ul','dl','max'):
            rx = ns.number(row.get('net_rx_monthly')) if mode!='ul' else 0
            tx = ns.number(row.get('net_tx_monthly')) if mode!='dl' else 0
            used = max(rx,tx) if mode=='max' else rx+tx
            item['used'] = round(used / 2**30, 3)
            if limit:
                item.update(limit=round(limit / 2**30,3),pct=round(100*used/limit,2))
        ok,stop,reason = ns.eligible(row,q,sid in blocked,ts)
        if sid in holds:
            hold = holds[sid]
            if hold.get('manual'):
                item['reason']='手动停用'
                return item
            if not ok or not ns.reset_seen(row,hold,ts):
                item['reason']='停用至 '+time.strftime('%m/%d',time.localtime(hold['after']))+' 流量重置'
                return item
            item['held']=False
        item.update(ok=ok,reason=('不限量' if q['limit']=='0' else '额度正常') if ok else ('流量停用' if stop and '已停用' in reason else reason))
    except (RuntimeError,ValueError,OverflowError) as exc:
        item['reason']=failure(exc)
    return item


def status():
    c = settings(True)
    first=not c.get('key')
    try:
        top,real,routes,names = ns.inventory()
    except subprocess.CalledProcessError:
        top,real,routes,names='',{},{},{}
    keys = list(routes) if first else [c['key']]+c.get('linked',[])
    current = routes.get(keys[0],'') if keys else ''
    warnings = []
    if first and not routes:
        warnings.append('请在 PassWall2 中先选择实体节点或设置分流出口。')
    elif not first and (current not in c['managed'] or any(routes.get(k)!=current for k in keys) or (c['key']!=ns.GLOBAL and top!=c['top'])):
        warnings.append('PassWall2 出口已更改，请核对联动规则。')
    enabled = any(section.get('protocol') for section in [])
    try:
        enabled = ns.uci('get','passwall2.@global[0].enabled')=='1'
    except subprocess.CalledProcessError:
        enabled = False
    if not top or not enabled:
        warnings.append('PassWall2 未启用')
    cache = ns.load(CACHE,{})
    if first or cache.get('site')!=c['url']:
        cache={}
    rows,ts = cache.get('rows',{}),cache.get('ts',0)
    if ts and now()-ts>300:
        warnings.append('流量快照已超过 5 分钟，请刷新。切换时会重新查询。')
    holds,blocked = ns.load(ns.HOLDS,{}),ns.load(ns.BLOCK,[])
    ids = list(dict.fromkeys([c['map'][node] for group in c['tiers'] for node in group]+list(rows)))
    servers = [compute(sid,rows.get(sid,{}),c,holds,blocked,ts) for sid in ids]
    cron_enabled, cron_minutes, cron_line = cron_info()
    cron = ('每 '+str(cron_minutes)+' 分钟' if cron_minutes < 60 or cron_minutes%60 else '每 '+str(cron_minutes//60)+' 小时') if cron_enabled else '已停止'
    job = ns.load(JOB,{'running':False,'action':'','output':'','ts':0,'ok':True})
    if job.get('running'):
        with open(LOCK,'a') as lock:
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                job.update(running=False,ok=False,output='上次任务意外中断')
    result = subprocess.run(['logread','-e','NodeSwitch'],capture_output=True,encoding='utf-8',errors='replace',timeout=3)
    logs = [line[-260:] for line in result.stdout.splitlines() if re.search(r'NodeSwitch(?:\[\d+\])?:',line)][-25:]
    monitor_info=dict(url=c['url'],ua=c['ua'],hasPassword=bool(c.get('password') or c.get('password_file')))
    return dict(first=first,monitor=monitor_info,current=current,routes={k:routes.get(k,'') for k in keys},names=names,nodes=real,tiers=c['tiers'],map=c['map'],servers=servers,paused=bool(c.get('paused')),cron=cron,cronEnabled=cron_enabled,cronMinutes=cron_minutes,ding=bool(c.get('hook')),updated=ts,warning=' '.join(warnings),job=job,logs=logs)


def configure(op,d,c):
    if op=='pause':
        ns.check(type(d.get('paused')) is bool,'暂停参数错误')
        ns.check(d['paused'] or c.get('map'),'请先保存线路编排')
        c['paused']=d['paused']
    elif op=='schedule':
        enabled = d.get('enabled') is True
        try:
            minutes = int(d.get('minutes'))
        except (TypeError, ValueError):
            raise RuntimeError('定时间隔必须是整数分钟')
        ns.check(not enabled or (not c.get('paused') and bool(c.get('map'))),'请先保存线路并恢复自动调度，再启用定时检查')
        sync_cron(enabled, minutes)
        c['cron_enabled'] = enabled
        c['cron_minutes'] = minutes
    elif op=='ding':
        if d.get('remove') is True:
            c['hook']=c['secret']=''
        else:
            hook = d.get('hook') or c.get('hook','')
            ns.check(re.fullmatch(r'https://oapi\.dingtalk\.com/robot/send\?access_token=[a-zA-Z0-9_-]{1,512}',hook),'Webhook 地址格式不正确')
            secret = d.get('secret') or (c.get('secret','') if hook==c.get('hook') else '')
            ns.check(isinstance(secret,str) and len(secret)<=512,'加签密钥格式错误')
            c.update(hook=hook,secret=secret)
    elif op=='hold':
        sid = d.get('sid')
        ns.check(sid in c['quota'] and type(d.get('held')) is bool,'仅可管理已绑定的服务器')
        holds = ns.load(ns.HOLDS,{})
        if d['held']:
            ns.check(sid not in holds,'该服务器已有停用规则')
            holds[sid]=dict(manual=True,after=4102444800,baseline=0)
        else:
            holds.pop(sid,None)
        ns.store(ns.HOLDS,holds)
        return
    elif op=='save':
        _,real,routes,_ = ns.inventory()
        groups,mapping = d.get('tiers'),d.get('map')
        ns.check(isinstance(groups,list) and len(groups)==3 and all(isinstance(g,list) for g in groups),'请配置三档优先级')
        ids=[x for group in groups for x in group]
        ns.check(ids and all(isinstance(x,str) and x in real for x in ids) and len(set(ids))==len(ids),'节点不存在、重复或没有候选节点')
        ns.check(isinstance(mapping,dict) and all(isinstance(mapping.get(x),str) for x in ids),'每条线路都必须绑定服务器')
        cache=ns.load(CACHE,{})
        ns.check(cache.get('site')==c['url'],'请先刷新当前站点')
        rows=cache.get('rows',{})
        quota={}
        for key in ids:
            sid=mapping[key]
            ns.check(sid in rows,'请刷新并选择当前站点的有效服务器')
            quota[sid]=c['quota'].get(sid,dict(mode='auto',limit='auto'))
            if sid not in c['quota']:
                ns.check(compute(sid,rows[sid],c,{},[],now())['limit'],'新增服务器需在 CFM 配置有效的额度和计费方式')
        managed=ids+[c['original']]
        current=routes.get(c['key'])
        if current in c['managed']:
            managed.append(current)
        c.update(tiers=groups,map={key:mapping[key] for key in ids},quota=quota,managed=sorted(set(managed)))
    else:
        raise RuntimeError('未知操作')
    ns.store(ns.CONFIG,c)


def work(op,node):
    if op in ('testcfm','savecfm'):
        return monitor(settings(True),json.load(sys.stdin),op=='savecfm')
    c=settings()
    if op=='testding':
        ns.ding(c,'LuCI 测试消息')
        return True
    if op=='probe':
        ns.check(node in ns.inventory()[1],'找不到测速节点')
        return ns.probe(node)
    pool=snapshot(c)
    if op=='refresh':
        print('已同步监控数据')
        return True
    if op=='switch':
        ns.check(node in c['map'],'请先绑定该节点')
        c=dict(c,tiers=[[node],[],[]])
    ns.check(op=='check' or not c.get('paused'),'请先恢复自动调度，再执行切换')
    # Reuse the exact snapshot validated for this isolated task.
    return not ns.run(c,op!='check',pool)


def worker(op,node):
    buf=io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            ok=work(op,node)
        except Exception as exc:
            ok=False
            print(failure(exc))
    out=buf.getvalue().strip()[-3000:]
    ns.store(JOB,dict(action=op,ok=ok,output=out,ts=now(),running=False))
    if op!='refresh':
        subprocess.run(['logger','-t','NodeSwitch'],input='LuCI '+op+' '+out,text=True)


def action(payload):
    op=payload.get('op')
    d=json.loads(payload.get('data') or '{}')
    ns.check(isinstance(d,dict),'参数无效')
    with open(LOCK,'a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        is_monitor=op in ('testcfm','savecfm')
        c=settings(is_monitor)
        if op in WORK:
            node=d.get('node','') if op in ('probe','switch') else ''
            if op in ('probe','switch'):
                ns.check(re.fullmatch('[a-zA-Z0-9_]+',node) and node in ns.inventory()[1],'节点无效')
            ns.store(JOB,dict(action=op,ts=now(),running=True,ok=False,output=''))
            proc=subprocess.Popen(['/usr/bin/python3','-IB',__file__,'worker',op,node],pass_fds=(lock.fileno(),),stdin=subprocess.PIPE if is_monitor else subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
            if is_monitor:
                with proc.stdin:
                    proc.stdin.write(json.dumps(d).encode())
        else:
            configure(op,d,c)
    return dict(ok=True)


if __name__=='__main__':
    os.umask(0o077)
    if sys.argv[1:2]==['worker'] and sys.argv[2] in WORK:
        worker(sys.argv[2],sys.argv[3]);sys.exit(0)
    try:
        method=sys.argv[1:]
        ns.check(method in (['call','status'],['call','action']),'无效方法')
        data=json.loads(sys.stdin.readline(65536) or '{}')
        result=status() if method[-1]=='status' else action(data)
    except Exception as exc:
        result=dict(ok=False,error=failure(exc))
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))
