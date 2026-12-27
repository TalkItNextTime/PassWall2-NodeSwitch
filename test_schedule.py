import json
import sys
from unittest.mock import Mock, patch

if sys.platform == 'win32':
    sys.modules['fcntl'] = Mock()
import backend as b

lines = ['# unrelated', '0 5 * * * /usr/bin/backup']
def run(args, **kwargs):
    global lines
    if args == ['crontab', '-l']:
        return Mock(stdout='\n'.join(lines)+'\n',returncode=0)
    if args == ['crontab', '-']:
        lines = kwargs['input'].splitlines()
        return Mock(stdout='',returncode=0)
    raise AssertionError(args)
b.subprocess.run=run
old=list(lines)
import tempfile
b.ns.CONFIG=tempfile.gettempdir()+'\\nodeswitch-schedule-test.json'
orig_load=b.ns.load
loads={}
b.ns.load=lambda path,default: loads.get(str(path),default)
b.ns.store=lambda path,value: loads.update({str(path):value})
b.sync_cron(True,90)
assert lines[:2]==old and sum('nodeswitch.py --scheduled' in x for x in lines)==1
b.sync_cron(True,31)
loads[str(b.ns.CONFIG)]={'cron_minutes':31}
assert sum('nodeswitch.py --scheduled' in x for x in lines)==1 and b.cron_info()[:2]==(True,31)
b.sync_cron(False,31)
assert lines==old and b.cron_info()[:2]==(False,240)
b.sync_cron(True,4)
lines.append('* * * * * /usr/bin/python3 /root/nodeswitch.py --scheduled 2>&1 | /usr/bin/logger -t NodeSwitch')
b.sync_cron(True,6)
assert sum('nodeswitch.py --scheduled' in x for x in lines)==1 and b.cron_info()[:2]==(True,31)
for minutes in [0,1441,1.5,True]:
    try:b.sync_cron(True,minutes)
    except RuntimeError:pass
    else:raise AssertionError(minutes)
cfg={'cron_enabled':True,'cron_minutes':90,'paused':False}
ns=__import__('nodeswitch')
original_schedule=ns.SCHEDULE
original_config=ns.CONFIG
ns.CONFIG='/memory/config'
ns.SCHEDULE='/memory/schedule'
loads[str(b.ns.CONFIG)]=cfg
b.ns.SCHEDULE='/memory/schedule'
b.ns.execute=Mock(return_value=0)
ns.execute=b.ns.execute
epoch=3600000
with patch.object(b.time,'time',side_effect=lambda:epoch),patch('builtins.open',return_value=Mock(__enter__=lambda x:x,__exit__=Mock())):
    assert b.ns.scheduled()==0 and b.ns.execute.call_count==1
    assert loads[str(b.ns.SCHEDULE)]['last']==epoch
    loads[str(b.ns.SCHEDULE)]={'last':epoch-89*60}
    assert b.ns.scheduled()==0 and b.ns.execute.call_count==1
    loads[str(b.ns.SCHEDULE)]={'last':epoch-90*60}
    assert b.ns.scheduled()==0 and b.ns.execute.call_count==2
ns.SCHEDULE=original_schedule
ns.CONFIG=original_config
print('PASS: minute precision, interval gate, enable, stop, preserve other cron')
