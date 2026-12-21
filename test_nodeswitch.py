import json
import time
from unittest.mock import Mock, patch
import nodeswitch as n

key = 'passwall2.DemoShunt.default_node'
state = {n.GLOBAL:'DemoShunt', key:'BestNode', 'passwall2.@global[0].enabled':'1'}
rows = {r:dict(id=r,region=r,name=r,report_timestamp=int(time.time())*1000,traffic_limit='100GB',traffic_calc_type='total',net_rx_monthly=0,net_tx_monthly=0) for r in ['JP','HK','US']}

def fake_uci(op, arg):
    if op=='show':
        text = ['passwall2.DemoShunt=nodes', "passwall2.DemoShunt.protocol='_shunt'", key+'='+state[key], 'passwall2.BestNode=nodes']
        for node in ['JP1','JP2','HK1','US1']:
            prefix = 'passwall2.'+node
            text.extend([prefix+'=nodes',prefix+'.address=example.test',prefix+'.port=443',prefix+'.remarks='+node[:2]+' Reality'])
        return '\n'.join(text)
    if op=='get': return state[arg]
    if op=='set':
        field, val = arg.split('=')
        assert field==key
        state[field]=val
    return ''

def test_switch():
    memory = {}
    n.store = lambda path, value: memory.update({path:json.dumps(value)})
    n.load = lambda path, default: json.loads(memory[path]) if path in memory else default
    n.TEST = Mock()
    n.TEST.read_text.return_value = 'url_test_node'
    n.uci = fake_uci
    n.servers = Mock(return_value=rows)
    n.hidden = Mock(return_value='mock')
    with patch('builtins.input', side_effect=['1','https://example.test','','1,2','3','4']+['']*10+['y']):
        n.setup({})
    c = n.load(n.CONFIG,{})
    assert c['map']==dict(JP1='JP',JP2='JP',HK1='HK',US1='US')
    with patch('builtins.input',side_effect=['']*16+['y']):
        n.setup(c)
    assert n.load(n.CONFIG,{})==c
    n.ding=Mock()
    n.subprocess.run=Mock()
    n.probe=Mock(side_effect=lambda k:k!='JP1')
    n.execute(c,False)
    assert state[key]=='BestNode'
    n.execute(c,True)
    assert state[key]=='JP2'
    rows['JP']['net_tx_monthly']=98*1024**3
    n.probe.reset_mock()
    n.execute(c,True)
    assert state[key]=='HK1' and n.probe.call_count==1
    rows['JP']['net_tx_monthly']=92*1024**3
    n.execute(c,True)
    assert state[key]=='HK1' and n.subprocess.run.call_count==2
    rows['HK']['report_timestamp']-=600000
    n.execute(c,True)
    assert state[key]=='US1'
    rows['US']['net_tx_monthly']=100*1024**3
    for _ in range(2): assert n.execute(c,True)==1
    assert n.ding.call_count==1
    rows['JP']['net_tx_monthly']=0
    n.execute(c,True)
    assert state[key]=='JP2' and n.ding.call_count==2
    n.servers.side_effect=TimeoutError()
    try: n.execute(c,True)
    except TimeoutError: pass
    else: raise AssertionError()
    assert state[key]=='JP2' and n.ding.call_count==3
    n.subprocess.run.side_effect=[RuntimeError('restart'),None]
    try: n.switch(c,'JP2','US1')
    except RuntimeError: pass
    else: raise AssertionError()
    assert state[key]=='JP2'
    print('PASS')

if __name__ == '__main__':
    test_switch()
