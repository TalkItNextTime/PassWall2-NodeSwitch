# NodeSwitch LuCI 安装说明

适用于使用 `opkg` 的 OpenWrt。请先配置 PassWall2，并确认路由器有 `/usr/bin/python3`、TLS 根证书和所需 Python 标准库。包依赖 `luci-base`、`rpcd`。不同固件拆分 Python 的方式不同，安装包不会自动安装 Python。

## 打包与安装

如果已有 IPK，可跳过打包。在包含 `view.js`、`style.css`、`backend.py` 和 `nodeswitch.py` 的源码目录执行 `python3 build_ipk.py`，Windows 也可以使用 `python build_ipk.py`。

将生成的 IPK 上传到路由器 `/tmp/`，以 root 执行以下命令。

```sh
python3 -c 'import ssl, http.client, fcntl, subprocess, tempfile, getpass, json'
opkg install /tmp/luci-app-nodeswitch_1.3.0-r2_all.ipk
ubus -v list nodeswitch
```

应能看到 `status` 和 `action`。安装会清理 LuCI 菜单缓存并重载 rpcd。重新登录 LuCI，打开 **服务 → NodeSwitch**。如果菜单仍未出现，请检查登录账户是否拥有 `luci-app-nodeswitch` 权限，必要时执行 `/etc/init.d/rpcd restart` 后重新登录并强制刷新页面。

## 首次配置

1. 首次进入 **服务 → NodeSwitch → 监控设置**。填入 CFM 的 HTTPS 根地址和 App 访问口令。公开站点可勾选公开访问。需要自定义 User-Agent 时填写与监控后台一致的值。
2. 点击「测试连接」，在最近任务中确认服务器数量。选择 PassWall2 出口后点「验证并保存」。多选的出口必须指向相同节点。保存后保持暂停。
3. 在「线路编排」中添加节点并绑定服务器，保存后回到「运行概览」预演。确认无误再恢复自动切换。
4. 在「监控设置」填写 1–1440 分钟检查间隔，打开「启用定时自动检查」并保存。cron 每分钟做一次本地到期判断，只有到达设定间隔才访问 CFM 并测速。关闭开关会删除 NodeSwitch 自己的计划任务，不会停止 PassWall2。旧版曾手工配置 cron 的用户，首次启用时会自动替换重复的 NodeSwitch 任务；停止时只删除 NodeSwitch 任务，不会影响其他任务。

```cron
0 */4 * * * /usr/bin/python3 /usr/share/nodeswitch/nodeswitch.py --apply 2>&1 | /usr/bin/logger -t NodeSwitch
```

已有配置可继续使用。口令留空会沿用同一站点的凭据，换站时须重新输入或明确选择公开访问。新口令以明文保存在路由器权限为 600 的配置中，使用可信 HTTPS 管理连接并妥善保管备份。原口令文件不会被删除。使用公开访问时只能查询对外可见的服务器。若站点对错误口令仍返回公开数据，连接测试只能证明列表可读，请核对是否包含预期的隐藏服务器。

安装和卸载均不改 cron、主题、`/root` 脚本或 `/etc` 中的现有配置。卸载命令为 `opkg remove luci-app-nodeswitch`。若自行创建了调用包内脚本的定时任务，卸载前请另行处理这些任务。
