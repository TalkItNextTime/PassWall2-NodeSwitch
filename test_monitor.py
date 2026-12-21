import json,sys,time
from unittest.mock import Mock
if sys.platform == 'win32':
    sys.modules['fcntl']=Mock()
import backend as b
n=b.ns
mem={}
n.load=lambda k,default: json.loads(mem[k]) if k in mem else default
n.store=lambda k,v:mem.update({k:json.dumps(v)})
n.inventory=lambda: ('node',{'node':'Demo'},{n.GLOBAL:'node'},{'node':'Demo'})
n.uci=lambda *args:'1'
b.subprocess.run=Mock(return_value=Mock(stdout=''))
row=dict(id='s',name='demo',traffic_limit='2TB',traffic_calc_type='total',net_rx_monthly=20,net_tx_monthly=0,report_timestamp=int(time.time()))
n.request=Mock(return_value={'servers':[row]})
params=dict(url='https://monitor.example.test/',password='example-secret-123',keys=[n.GLOBAL])
assert b.status()['first']
assert b.monitor(b.settings(True),params,False) and not mem
assert b.monitor(b.settings(True),params,True)
assert n.request.call_args.args[1]['X-App-Password']==params['password']
assert params['password'] not in json.dumps(b.status())
assert not b.status()['first'] and b.status()['paused']
b.configure('save',dict(tiers=[['node'],[],[]],map={'node':'s'}),b.settings())
assert b.status()['servers'][0]['active']
assert b.monitor(b.settings(),dict(params,password=''),False)
assert n.request.call_args.args[1]['X-App-Password']==params['password']
prev=mem.copy()
try: b.monitor(b.settings(),dict(url='https://other.example.test'),True)
except RuntimeError: pass
else: raise AssertionError('unexpected password reuse')
assert mem==prev
assert b.monitor(b.settings(),dict(url='https://other.example.test',public=True),False)
assert 'X-App-Password' not in n.request.call_args.args[1]
n.request.side_effect=RuntimeError('HTTP 403')
try: b.monitor(b.settings(),dict(params,password='wrong'),True)
except RuntimeError: pass
else: raise AssertionError('invalid save')
assert mem==prev
legacy=b.settings();legacy.pop('password');legacy['password_file']=True;n.store(n.CONFIG,legacy)
n.PASSWORD=Mock();n.PASSWORD.stat.return_value.st_mode=0o600;n.PASSWORD.read_text.return_value='legacy-secret';n.request.side_effect=None
assert b.monitor(b.settings(),dict(params,password=''),True)
assert n.request.call_args.args[1]['X-App-Password']=='legacy-secret'
assert b.settings()==legacy
print('PASS: initial setup, credential redaction, upgrade, cross-origin isolation, failure rollback')
