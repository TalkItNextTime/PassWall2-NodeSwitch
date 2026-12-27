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
b.sync_cron(True,6)
assert lines[:2]==old and sum('nodeswitch.py --apply' in x for x in lines)==1
assert b.cron_info()[:2]==(True,6)
b.sync_cron(True,2)
assert sum('nodeswitch.py --apply' in x for x in lines)==1 and b.cron_info()[:2]==(True,2)
b.sync_cron(False,2)
assert lines==old and b.cron_info()[:2]==(False,4)
b.sync_cron(True,4)
lines.append('0 */4 * * * /usr/bin/python3 /root/nodeswitch.py --apply 2>&1 | /usr/bin/logger -t NodeSwitch')
b.sync_cron(True,6)
assert sum('nodeswitch.py --apply' in x for x in lines)==1 and b.cron_info()[:2]==(True,6)
for hours in [0,25,1.5,True]:
    try:b.sync_cron(True,hours)
    except RuntimeError:pass
    else:raise AssertionError(hours)
print('PASS: enable, reschedule, disable, preserve unrelated cron, reject bad interval')
