# PassWall2 NodeSwitch

在 OpenWrt 的 **服务 → NodeSwitch** 中，按 VPS 月流量和路由器实际连通性自动选择 PassWall2 出口。适合套餐用尽后仍能连接、但会被限速的线路。

**配套监控项目** · [@huilang-me](https://github.com/huilang-me) 的 [CF-Server-Monitor（CFM）](https://github.com/huilang-me/CF-Server-Monitor) 提供服务器列表、月流量与上报时间。请先部署 CFM，并在每台 VPS 安装探针。NodeSwitch 运行在路由器上，使用自己的 CFM 站点，无需提供 VPS 面板管理员密码。

[下载 LuCI 插件 1.2.0-r1](https://raw.githubusercontent.com/TalkItNextTime/PassWall2-NodeSwitch/main/luci-app-nodeswitch_1.3.0-r2_all.ipk) · [安装与升级](README-install.md) · [配套监控文档](https://github.com/huilang-me/CF-Server-Monitor#readme)

## 为什么要把线路绑定到服务器

假设日本 VPS 上同时运行 Reality 和 VLESS，香港 VPS 提供备用线路。日本 Reality 握手失败时，VLESS 仍可能可用。但如果日本 VPS 已经耗尽当月套餐，切换协议也无法解除限速。把两个节点绑定到同一台 CFM 服务器，NodeSwitch 就能分别处理这两种情况。

| 检查结果 | 调度行为 |
| --- | --- |
| 某条线路连续两次代理请求失败 | 继续尝试下一条候选线路 |
| 服务器月流量使用率达到 98% | 在执行模式下记录停用状态，跳过该服务器的全部绑定线路 |
| 此前因额度停用，使用率降到 90% 以下 | 恢复候选资格，同档仍优先保留当前健康出口 |
| 服务器超过 5 分钟没有新上报，或用量字段异常 | 跳过对应服务器 |
| 整个 CFM 请求失败，或没有可用候选 | 保留当前出口。定时执行时可通过钉钉告警 |

调度依次检查**首要、次要、备用**三档。同档内先检查当前出口，再按编排顺序尝试其他线路。一次只选择一个出口，不做并发流量分摊。停用只影响 NodeSwitch 的后续选择，所有线路不可用时不会强制断网。

## 安装与首次配置

已在 OpenWrt 24.10 系列固件上验证。需要 `opkg`、LuCI、`rpcd`、Python 3、CA 根证书和支持 `url_test_node` 的 [PassWall2](https://github.com/Openwrt-Passwall/openwrt-passwall2)。安装包不含 Python、PassWall2 或 CFM。

1. 在 CFM 中设置各台服务器的月流量额度、计费方式和重置日。私有站点或隐藏服务器需要在 **安全设置 → App 访问口令** 中生成口令。
2. 下载上面的 IPK，在 LuCI **系统 → 软件包 → 上传软件包** 安装。刷新或重新登录后进入 **服务 → NodeSwitch**。
3. 打开 **监控设置**，填写 CFM 的 HTTPS 根地址和 App 口令。公开站点可勾选公开访问。点击 **测试连接**，核对服务器数量，选择要接管的出口并 **验证并保存**。首次保存后保持暂停。
4. 在 **线路编排** 中将 PassWall2 节点绑定到对应的 CFM 服务器，选择优先级并保存。不同协议使用同一台 VPS 时，请绑定同一台服务器。
5. 在 **运行概览** 中先 **预演切换**。确认结果后恢复自动切换，并在 **监控设置** 中填写 1–1440 分钟的检查间隔，打开「启用定时自动检查」并保存。cron 每分钟只做本地时间门控，到期后才请求 CFM 和测速。关闭开关会移除 NodeSwitch 自己的计划任务，不会停止 PassWall2。需要立即切换时点 **立即自动选择**。

使用 Xray 分流时，可同时勾选指向同一节点的 `PROXY_DOMAIN` 和 `PROXY_IP`。插件保留全局分流入口，改写选中的出口。如果它们原来指向均衡组，接管后将直接指向选中的实体节点。切换会提交 PassWall2 配置并重启服务，可能短暂断流。请避免其他程序同时管理这些出口。

## 定时检查

安装包不会自动启动计划任务。进入 **监控设置**，选择 1–1440 分钟的检查间隔并打开「启用定时自动检查」后保存，即可自动创建或更新每分钟运行一次的本地门控任务。CFM 访问和线路测速只在设定间隔到期时执行。关闭开关会删除 NodeSwitch 自己的定时任务，不会停止 PassWall2。旧版任务会在首次启用时自动去重；其他计划任务会保留。

检查间隔决定故障发现速度。设置为 4 小时后，故障可能在接近 4 小时后才被发现。只有目标出口发生变化才会重启 PassWall2。

```sh
# 检查分流出口和测速支持
python3 /usr/share/nodeswitch/nodeswitch.py --inspect
# 使用真实监控数据和代理请求预演，不改出口
python3 /usr/share/nodeswitch/nodeswitch.py --check
# 查看调度日志
logread -e NodeSwitch
```

## 监控、告警与隐私

- 通过 `GET /api/servers` 查询 CFM，用 `X-App-Password` 鉴权。支持上下行合计、仅上行、仅下行和两者取大值。页面按 GiB 显示，建议核对运营商的计费单位和探针开始统计的日期。
- 如果接入 CFM 前已消耗大量流量，可以在运行概览中手动停用对应服务器，确认套餐恢复后再手动解除。
- 可在 **钉钉通知** 中配置机器人 Webhook 和加签密钥。定时执行发生异常或没有候选线路时尝试告警，同一告警一小时内抑制重复发送，恢复后通知。请确保代理故障时路由器仍能访问监控和通知服务。
- 请使用可信的 HTTPS 管理连接。配置和通知密钥保存在路由器本地，敏感文件需保持 `600` 权限。不要公开配置备份、App 口令、Webhook、节点凭据或未经脱敏的日志。

## 从源码构建

在源码目录使用 Python 3 和 Node.js 运行离线测试，再生成 IPK。Node.js 仅用于界面测试。

```sh
python3 test_nodeswitch.py
python3 test_monitor.py
node test_view.cjs
python3 build_ipk.py
```

## 致谢与许可

- [@huilang-me / CF-Server-Monitor](https://github.com/huilang-me/CF-Server-Monitor) 提供 VPS 监控和月流量数据。
- [OpenWrt PassWall2](https://github.com/Openwrt-Passwall/openwrt-passwall2) 提供代理节点、分流和线路测试能力。
- 界面设计参考 [@huladabang / luci-theme-maofan](https://github.com/huladabang/luci-theme-maofan)，无需安装指定主题。

本仓库中由 TalkItNextTime（Cosmic）原创并有权授权的代码采用 [MIT + NO CLAUDE License（MITNC-1.0）](LICENSE)。第三方代码、依赖和素材沿用各自的许可与版权声明。此前已发布版本的授权不变。
