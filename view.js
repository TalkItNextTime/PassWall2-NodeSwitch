'use strict';
'require view';
'require rpc';

var statusRPC = rpc.declare({ object: 'nodeswitch', method: 'status', params: [] });
var actionRPC = rpc.declare({ object: 'nodeswitch', method: 'action', params: ['op', 'data'] });
var levels = ['首要', '次要', '备用'];
var jobs = { refresh: '更新流量', check: '切换预演', apply: '自动选择', probe: '线路测速', switch: '切换出口', testding: '通知测试' };
jobs.testcfm = '测试监控连接';
jobs.savecfm = '验证并保存监控设置';
jobs.schedule = '保存定时设置';

function el(tag, cls, text) {
	var x = document.createElement(tag);
	if (cls) x.className = cls;
	if (text != null) x.textContent = String(text);
	return x;
}
function append(parent) {
	for (var i = 1; i < arguments.length; i++) if (arguments[i]) parent.appendChild(arguments[i]);
	return parent;
}
function box(cls) {
	return append.apply(null, [el('div', cls)].concat(Array.prototype.slice.call(arguments, 1)));
}
function btn(label, click, cls, disabled) {
	var x = el('button', 'ns-btn ' + (cls || ''), label);
	x.type = 'button';
	x.disabled = !!disabled;
	x.addEventListener('click', click);
	return x;
}
function tag(label, cls) { return el('span', 'ns-tag ' + (cls || ''), label); }
function hint(text) { return el('div', 'ns-hint', text); }
function title(text) { return el('div', 'ns-title', text); }
function row() { return box.apply(null, ['ns-row'].concat(Array.prototype.slice.call(arguments))); }
function stamp(ts) { return Number(ts) > 0 ? new Date(Number(ts) * 1000).toLocaleString('zh-CN', { hour12: false }) : '暂无记录'; }
function num(n) { return n == null || !isFinite(n) ? '—' : Number(n).toLocaleString('zh-CN', { maximumFractionDigits: 2 }); }
function select(label, options, value, change) {
	var field = el('select', 'ns-input');
	field.setAttribute('aria-label', label);
	options.forEach(function(o) {
		var opt = el('option', '', o[1]);
		opt.value = o[0];
		field.appendChild(opt);
	});
	field.value = value;
	field.addEventListener('change', function() { change(field.value); });
	return field;
}
function password(label) {
	var field = el('input', 'ns-input');
	field.type = 'password';
	field.autocomplete = 'new-password';
	field.placeholder = label;
	field.setAttribute('aria-label', label);
	return field;
}
function mark() {
	var ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg');
	svg.setAttribute('viewBox', '0 0 32 32');
	svg.setAttribute('aria-hidden', 'true');
	['M5 10H25L20 5M27 22H7L12 27', 'M10 16H22'].forEach(function(d) {
		var path = document.createElementNS(ns, 'path');
		path.setAttribute('d', d);
		svg.appendChild(path);
	});
	return box('ns-mark', svg);
}

return view.extend({
	handleSaveApply: null, handleSave: null, handleReset: null,
	load: function() {
		if (!document.getElementById('nodeswitch-sheet')) {
			var sheet = el('link');
			sheet.id = 'nodeswitch-sheet';
			sheet.rel = 'stylesheet';
			sheet.href = L.resource('nodeswitch/style.css');
			document.head.appendChild(sheet);
		}
		return statusRPC().catch(function(e) { return { error: e.message || String(e) }; });
	},
	render: function(initial) {
		var root = el('div', 'ns-app'), header = box('ns-head'), nav = box('ns-nav');
		var panels = [box('ns-pane'), box('ns-pane'), box('ns-pane'), box('ns-pane'), box('ns-pane')];
		var notices = box('ns-notices'), result = box('ns-result'), tabs = [];
		var state = {}, job = {}, servers = [], lookup, busy = false, timer, version = 0, didRefresh = false;
		var draft, dirty = false, editorKey = '', pendingNode = '', pendingSid = '', pendingTier = '0';
		var hook = password('机器人 Webhook 地址'), secret = password('加签密钥（选填）');
		var feedback = el('div', 'ns-feedback'), dingState = box('ns-row'), dingButtons = row();
		feedback.setAttribute('role', 'status');
		result.setAttribute('aria-live', 'polite');
		append(root, header, nav, notices, feedback, result);
		function activate(index) {
			panels.forEach(function(p, i) {
				p.hidden = index !== i;
				tabs[i].setAttribute('aria-pressed', i === index ? 'true' : 'false');
			});
		}
		['运行概览', '线路编排', '钉钉通知', '运行日志', '监控设置'].forEach(function(label, i) {
			tabs[i] = btn(label, function() { activate(i); }, 'ns-tab');
			append(nav, tabs[i]);
			append(root, panels[i]);
		});
		activate(initial && initial.first ? 4 : 0);
		function message(text, fail) {
			feedback.textContent = text || '';
			feedback.className = 'ns-feedback' + (fail ? ' ns-error' : '');
		}
		function serverName(s) { return s.name || s.id; }
		function nodeName(id) { return state.names[id] || state.nodes[id] || id || '未选择'; }
		function locked() { return busy || job.running; }
		function command(label, op, data, cls, question, off) {
			var b = btn(label, function() {
				if (locked() || (question && !window.confirm(question))) return;
				send(op, typeof data === 'function' ? data() : data);
			}, cls, locked() || off);
			b.setAttribute('data-ns-action', off ? 'off' : 'on');
			return b;
		}
		function lockActions() {
			var list = root.querySelectorAll('[data-ns-action]');
			for (var i = 0; i < list.length; i++) list[i].disabled = locked() || list[i].getAttribute('data-ns-action') === 'off';
		}
		function schedule(delay) {
			window.clearTimeout(timer);
			timer = window.setTimeout(function() {
				if (document.documentElement.contains(root)) sync();
			}, delay);
		}
		function failed(e) {
			busy = false;
			message(e.message || String(e), true);
			lockActions();
			schedule(6000);
		}
		function sync() {
			var seq = ++version;
			return statusRPC().then(function(data) {
				if (seq !== version) return;
				busy = false;
				paint(data);
			}).catch(function(e) { if (seq === version) failed(e); });
		}
		function send(op, data) {
			if (locked()) return;
			window.clearTimeout(timer);
			version++;
			busy = true;
			lockActions();
			message('正在提交…');
			actionRPC(op, JSON.stringify(data || {})).then(function(res) {
				if (!res || !res.ok) throw new Error(res && res.error || '操作失败，请检查服务日志');
				if (op === 'save') { dirty = false; editorKey = ''; }
				if (op === 'schedule') scheduleDirty = false;
				if (op === 'ding') hook.value = secret.value = '';
				message(jobs[op] ? '' : '设置已更新');
				return sync();
			}).catch(failed);
		}

		function overview() {
			var pane = panels[0], current = state.current, enabled = servers.filter(function(s) { return s.active; });
			var routes = box('ns-routes'), cards = box('ns-cards'), lines = box('ns-card ns-lines');
			pane.textContent = '';
			Object.keys(state.routes || {}).forEach(function(key) {
				append(routes, box('ns-route', el('span', '', key.split('.').pop()), el('strong', '', nodeName(state.routes[key]))));
			});
			var hero = box('ns-hero', box('ns-grow', el('div', 'ns-caption', '当前出口  /  PASSWALL2'),
				el('div', 'ns-current', nodeName(current)), routes),
				box('ns-controls', command('预演切换', 'check', {}, 'ns-glass'),
					command('立即自动选择', 'apply', {}, 'ns-bright', '按已保存的优先级和流量状态选择线路。出口变更将重启 PassWall2，连接可能短暂中断。继续吗？', state.paused)));
			append(pane, hero, box('ns-between', box('ns-grow', title('服务器流量'), hint('CFM 更新于 ' + stamp(state.updated) + ' · 同机线路共享额度')),
				command('刷新流量', 'refresh', {}, 'ns-light')));
			enabled.forEach(function(s) {
				var muted = s.held || !s.ok, color = s.held ? 'ns-amber' : s.ok ? 'ns-green' : 'ns-red';
				var bar = el('div', 'ns-fill'), pct = s.pct != null && isFinite(s.pct);
				bar.style.width = (pct ? Math.max(0, Math.min(100, s.pct)) : 0) + '%';
				var reset = s.reset ? '每月 ' + s.reset + ' 日重置' : '重置日未知';
				var confirm = s.held ? '解除 ' + serverName(s) + ' 的手动停用？该服务器的所有绑定线路可能立即恢复候选资格，请先确认运营商已解除限速。' : '停用 ' + serverName(s) + ' 的全部绑定线路？不会立即切换当前出口。';
				append(cards, box('ns-card ns-meter ' + (muted ? 'ns-muted' : ''),
					box('ns-between', row(el('span', 'ns-region', s.region || '—'), el('strong', '', serverName(s))), tag(s.held ? '已停用' : s.ok ? '可用' : '不可用', color)),
					box('ns-between', el('span', 'ns-pct', pct ? num(s.pct) + '%' : '—'), hint(num(s.used) + ' / ' + num(s.limit) + ' GiB')),
					box('ns-track', bar), hint(s.reason || '暂无状态'),
					box('ns-between', hint(reset), command(s.held ? '解除停用' : '手动停用', 'hold', { sid: s.id, held: !s.held }, 'ns-link', confirm))));
			});
			append(pane, enabled.length ? cards : hint('暂无已绑定的服务器数据。可刷新流量或检查线路编排。'));
			append(lines, box('ns-between', title('候选线路'), btn('编辑优先级', function() { activate(1); }, 'ns-link')));
			state.tiers.forEach(function(group, i) {
				group.forEach(function(id) {
					var s = lookup[state.map[id]], live = id === current, missing = !state.nodes[id];
					append(lines, box('ns-line', tag(levels[i], 'ns-grade' + i),
						box('ns-grow', row(el('strong', '', nodeName(id)), live && tag('当前出口', 'ns-green')),
							hint((s ? serverName(s) : '归属待确认') + ' · ' + (missing ? '节点已移除' : !s ? '无流量数据' : s.held ? '已停用' : s.ok ? '可参与选择' : '暂不可用'))),
						row(command('测速', 'probe', { node: id }, 'ns-light', null, missing),
							command('切换', 'switch', { node: id }, '', '切换已保存的代理出口至 ' + nodeName(id) + '？PassWall2 将重启，连接可能短暂中断。', state.paused || live || missing || !s || s.held || !s.ok))));
				});
			});
			append(pane, lines);
		}

		function serverOptions(sid) {
			var opts = [['', '选择 CFM 服务器']];
			servers.forEach(function(s) { opts.push([s.id, (s.region || '—') + ' · ' + serverName(s)]); });
			if (sid && !lookup[sid]) opts.push([sid, '未找到 · ' + sid]);
			return opts;
		}
		function changed() { dirty = true; editor(); }
		function editor() {
			var pane = panels[1], chosen = [].concat.apply([], draft.tiers);
			var free = Object.keys(state.nodes).filter(function(id) { return chosen.indexOf(id) < 0; });
			var valid = chosen.length && chosen.every(function(id) { return state.nodes[id] && lookup[draft.map[id]]; });
			pane.textContent = '';
			append(pane, box('ns-between', title('优先级与服务器归属'), dirty && tag('有未保存的更改', 'ns-amber')),
				hint('按首要、次要、备用顺序检查，同档优先保留健康的当前出口。不同协议若共用一台 VPS，请绑定同一个服务器。'));
			draft.tiers.forEach(function(group, i) {
				var section = box('ns-card ns-lines', row(tag(levels[i], 'ns-grade' + i), hint(group.length + ' 条线路')));
				if (!group.length) append(section, hint('暂无线路'));
				group.forEach(function(id, ix) {
					var sid = draft.map[id] || '';
					function move(delta) { group.splice(ix, 1); group.splice(ix + delta, 0, id); changed(); }
					append(section, box('ns-editrow', box('ns-grow', el('strong', '', nodeName(id)), hint((state.nodes[id] ? '' : '节点已移除 · ') + id)),
						select('归属 · ' + nodeName(id), serverOptions(sid), sid, function(v) { draft.map[id] = v; changed(); }),
						select('优先级 · ' + nodeName(id), [['0','首要'],['1','次要'],['2','备用']], String(i), function(v) {
							group.splice(ix, 1); draft.tiers[Number(v)].push(id); changed();
						}), row(btn('上移', function() { move(-1); }, 'ns-mini', ix === 0), btn('下移', function() { move(1); }, 'ns-mini', ix === group.length - 1),
							btn('移除', function() { group.splice(ix, 1); delete draft.map[id]; changed(); }, 'ns-link ns-danger'))));
				});
				append(pane, section);
			});
			var add = btn('加入线路', function() {
				draft.tiers[Number(pendingTier)].push(pendingNode);
				draft.map[pendingNode] = pendingSid;
				pendingNode = pendingSid = '';
				changed();
			}, 'ns-light');
			function updateAdd() { add.disabled = free.indexOf(pendingNode) < 0 || !lookup[pendingSid]; }
			updateAdd();
			append(pane, box('ns-card ns-lines', title('新增线路'), box('ns-editrow',
				select('新增 PassWall2 节点', [['','选择 PassWall2 节点']].concat(free.map(function(id) { return [id, nodeName(id) + ' · ' + id]; })), pendingNode, function(v) { pendingNode = v; updateAdd(); }),
				select('新增线路的服务器', serverOptions(pendingSid), pendingSid, function(v) { pendingSid = v; updateAdd(); }),
				select('新增线路的优先级', [['0','首要'],['1','次要'],['2','备用']], pendingTier, function(v) { pendingTier = v; }), add)));
			if (!valid) append(pane, hint('请保留至少一条线路，并为每条线路选择有效的节点和服务器。'));
			append(pane, box('ns-between', hint('保存仅更新策略，预演和切换使用已保存的配置。'), row(
				btn('撤销修改', function() { dirty = false; editorKey = ''; pendingNode = pendingSid = ''; updateEditor(); }, 'ns-light', !dirty),
				command('保存编排', 'save', function() { return draft; }, 'ns-primary', null, !dirty || !valid))));
		}
		function updateEditor() {
			var key = JSON.stringify([state.tiers, state.map, state.nodes, servers.map(function(s) { return [s.id, s.name, s.region]; })]);
			if (key === editorKey) return;
			editorKey = key;
			if (!dirty) {
				draft = { tiers: state.tiers.map(function(g) { return g.slice(); }), map: Object.create(null) };
				draft.tiers.forEach(function(g) { g.forEach(function(id) { draft.map[id] = state.map[id] || ''; }); });
			}
			editor();
		}
		var site = el('input','ns-input'), ua = el('input','ns-input'), appPassword = password('输入 CFM App 访问口令');
		var publicSite = el('input'), cfmInfo = row(), cfmButtons = row(), outlets = box('ns-form'), choices = [], initialized = false, saving = false;
		var scheduleEnabled = el('input'), scheduleHours = el('input','ns-input'), scheduleInfo = row(), scheduleButtons = row(), scheduleDirty = false, scheduleInitialized = false;
		site.type = 'url'; site.placeholder = 'https://monitor.example.com'; site.autocomplete = 'off';
		ua.placeholder = 'NodeSwitch/2'; ua.autocomplete = 'off'; publicSite.type = 'checkbox';
		scheduleEnabled.type = 'checkbox'; scheduleHours.type = 'number'; scheduleHours.min = '1'; scheduleHours.max = '1440'; scheduleHours.step = '1'; scheduleHours.inputMode = 'numeric';
		[scheduleEnabled,scheduleHours].forEach(function(x) { x.addEventListener('change',function() { scheduleDirty=true; }); });
		publicSite.addEventListener('change', function() { appPassword.disabled = publicSite.checked; if (publicSite.checked) appPassword.value = ''; });
		function monitorData() {
			return {url:site.value.trim(),ua:ua.value.trim(),password:appPassword.value,public:!!publicSite.checked,
				keys:choices.filter(function(x) {return x.checked;}).map(function(x) {return x.value;})};
		}
		append(panels[4],box('ns-card ns-form',cfmInfo,
			append(el('label'),el('span','','CF-Server-Monitor 站点地址'),site),
			append(el('label'),el('span','','App 访问口令'),appPassword),
			hint('在 CFM 后台的安全设置中创建 App 访问口令。请通过可信 HTTPS 管理页面填写。更换站点时需要重新输入。'),
			row(publicSite,el('span','','使用公开访问，保存后不再携带口令')),
			append(el('label'),el('span','','User-Agent（可选）'),ua),
			hint('启用 Cloudflare 自定义 UA 规则时请填写匹配的值。更换站点后将暂停自动切换，需重新核对线路归属。'),outlets,cfmButtons,
			box('ns-divider'),scheduleInfo,
			append(el('label'),el('span','','检查间隔（分钟，1–1440）'),scheduleHours),
			row(scheduleEnabled,el('span','','启用定时自动检查')),hint('停止只移除 NodeSwitch 自己的计划任务，不会停止 PassWall2，也不会删除线路配置。'),scheduleButtons));
		function monitorPanel() {
			var m = state.monitor || {};
			if (!initialized && !state.error) {
				initialized = true; site.value = m.url || ''; ua.value = m.ua || 'NodeSwitch/2';
				if (state.first) {
					var keys = Object.keys(state.routes || {});
					append(outlets,title('选择 PassWall2 出口'),hint('可以联动多条指向同一节点的规则。首次保存会保持暂停，请到线路编排绑定服务器。'));
					keys.forEach(function(k) {
						var x=el('input'); x.type='checkbox'; x.value=k; x.checked=keys.length===1; choices.push(x);
						append(outlets,row(x,el('span','',k+' → '+nodeName(state.routes[k]))));
					});
				}
			}
			if (saving && job.action==='savecfm' && !job.running) {
				saving=false;
				if (job.ok) { appPassword.value=''; publicSite.checked=false; appPassword.disabled=false; site.value=m.url; ua.value=m.ua; }
			}
			outlets.hidden=!state.first;
			appPassword.placeholder=m.hasPassword?'已保存，同一站点留空保留原口令':'输入 CFM App 访问口令';
			cfmInfo.textContent=cfmButtons.textContent='';
			append(cfmInfo,title('监控设置'),tag(m.hasPassword?'已设置口令':m.url?'公开访问':'待接入',m.url?'ns-green':'ns-amber'));
			append(cfmButtons,command('测试连接','testcfm',monitorData,'ns-light'),command('验证并保存','savecfm',function(){ saving=true; return monitorData(); },'ns-primary'));
			if (!state.first) append(cfmButtons,btn('前往线路编排',function(){activate(1);},'ns-link'));
			if (!scheduleInitialized || !scheduleDirty) {
				scheduleEnabled.checked = !!state.cronEnabled;
				scheduleHours.value = state.cronMinutes || 240;
				scheduleInitialized = true;
			}
			scheduleInfo.textContent = '';
			append(scheduleInfo,title('定时运行'),tag(state.cronEnabled ? '运行中' : '已停止',state.cronEnabled ? 'ns-green' : 'ns-amber'),hint((state.cron || '已停止') + (state.cronEnabled ? ' · 每分钟轻量检查一次到期时间' : '')));
			scheduleButtons.textContent = '';
			append(scheduleButtons,command('保存定时设置','schedule',function(){return {enabled:!!scheduleEnabled.checked,minutes:Number(scheduleHours.value)};},'ns-primary'));
		}
		append(panels[2], box('ns-card ns-form', dingState, hint('所有候选线路不可用、检查异常或服务恢复时通知钉钉。使用关键词校验时请允许 NodeSwitch。'),
			append(el('label'), el('span', '', 'Webhook 地址'), hook), append(el('label'), el('span', '', '加签密钥'), secret),
			hint('留空保留已有值。保存后再发送测试消息。'), dingButtons));
		function paint(data) {
			state = data || {};
			job = state.job || {};
			state.nodes = state.nodes || {};
			state.names = state.names || {};
			state.map = state.map || {};
			state.tiers = levels.map(function(_, i) { return state.tiers && Array.isArray(state.tiers[i]) ? state.tiers[i] : []; });
			servers = Array.isArray(state.servers) ? state.servers : [];
			lookup = Object.create(null);
			servers.forEach(function(s) { lookup[s.id] = s; });
			header.textContent = notices.textContent = result.textContent = '';
			append(header, row(mark(), box('ns-grow', el('div', 'ns-brand', 'NodeSwitch'), hint('节点切换管理'))),
				row(tag(state.paused ? '自动切换已暂停' : state.cron || '未检测到定时任务', state.paused || !state.cron ? 'ns-amber' : 'ns-green'),
					command(state.paused ? '恢复自动切换' : '暂停自动切换', 'pause', { paused: !state.paused }, 'ns-light', state.paused ? '恢复定时自动切换？' : '暂停定时自动切换？将保留当前出口。', !!state.error || state.first)));
			monitorPanel();
			if (state.first) append(notices,box('ns-warning',row(el('span','','首次使用，请先连接 CF-Server-Monitor。'),btn('监控设置',function(){activate(4);},'ns-link'))));
			if (state.error) append(notices, el('div', 'ns-error', state.error));
			if (state.warning) append(notices, el('div', 'ns-warning', state.warning));
			if (job.running || job.ts || job.output) {
				var details = el('details', 'ns-job');
				var timing = job.action === 'probe' && !job.running && job.ok && /(?:200|204):([0-9]+(?:\.[0-9]+)?)/.exec(job.output || '');
				var elapsed = timing ? ' · ' + Math.round(Number(timing[1]) * 1000) + ' ms' : '';
				details.open = !!job.running || job.ok === false || job.action==='testcfm' || job.action==='savecfm' || !!(result._opened && result._opened === job.ts);
				var jobTs = job.ts;
				details.addEventListener('toggle', function() { result._opened = details.open ? jobTs : null; });
				append(details, el('summary', '', (jobs[job.action] || job.action || '最近任务') + ' · ' + (job.running ? '执行中…' : job.ok ? '已完成' : '未成功') + elapsed + ' · ' + stamp(job.ts)),
					el('pre', 'ns-log', job.output || '等待任务输出…'));
				append(result, details);
			}
			overview();
			updateEditor();
			dingState.textContent = dingButtons.textContent = panels[3].textContent = '';
			append(dingState, title('钉钉机器人'), tag(state.ding ? '已配置' : '未配置', state.ding ? 'ns-green' : ''));
			append(dingButtons, command('保存通知', 'ding', function() { return { hook: hook.value.trim(), secret: secret.value.trim() }; }, 'ns-primary'),
				command('发送测试', 'testding', {}, 'ns-light', null, !state.ding),
				command('清空配置', 'ding', { remove: true }, 'ns-link ns-danger', '删除已保存的钉钉 Webhook 和密钥？', !state.ding));
			append(panels[3], box('ns-between', title('最近运行日志'), btn('重新读取', function() { if (!busy) sync(); }, 'ns-light')),
				el('pre', 'ns-log', Array.isArray(state.logs) && state.logs.length ? state.logs.join('\n') : '尚无运行日志'));
			lockActions();
			if (!didRefresh && !state.error && !state.first && !job.running) {
				didRefresh = true;
				if (!servers.length || !state.updated || Date.now() / 1000 - state.updated > 300) { send('refresh', {}); return; }
			}
			schedule(job.running ? 1800 : 20000);
		}
		paint(initial);
		return root;
	}
});
