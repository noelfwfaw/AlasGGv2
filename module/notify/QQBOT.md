# QQ 官方机器人通知

ALAS 内置 `qqbot` 通知 provider。它使用 QQ 开放平台的官方机器人和群聊接口，不登录个人 QQ 账号，也不需要单独运行 HTTP 桥接进程。

## 1. 准备官方机器人

1. 在 [QQ 开放平台](https://q.qq.com/) 创建并认证机器人。
2. 在机器人事件订阅中保持 WebSocket 方式，并启用群聊 `@机器人` 事件。
3. 将机器人加入目标群，群主在手机 QQ 中允许机器人主动发送群消息。

## 2. 获取 `group_openid`

官方群消息接口使用的是 `group_openid`，不是普通 QQ 群号。

先在 PowerShell 中设置 AppID，然后运行监听命令：

```powershell
cd C:\Users\Administrator\Documents\GitHub\AzurLaneAutoScript
$env:QQ_APPID = '你的 AppID'
python -m module.notify.qqbot --listen
```

命令会隐藏输入 AppSecret。看到 `Waiting for a group @ message` 后，在测试群发送一次 `@机器人 测试`，终端就会输出 `group_openid=...`。

## 3. 在 ALAS 中启用

打开 ALAS WebUI 的 `Error → OnePushConfig`，填入：

```yaml
provider: qqbot
appid: '你的 AppID'
secret: '你的 AppSecret'
group_openid: '上一步得到的 group_openid'
timeout: 20
```

字符串建议加单引号，避免 AppSecret 或 `group_openid` 被 YAML 当成数字。保存后才会生效；把 `provider` 改回 `null` 即关闭。

## 4. 测试发送

```powershell
$env:QQ_APPID = '你的 AppID'
$env:QQ_GROUP_OPENID = '上一步得到的 group_openid'
python -m module.notify.qqbot --test
```

命令同样会隐藏输入 AppSecret。群里收到测试消息后，后续 ALAS 报错就会推送到该群。

## 实现说明与限制

- 每次推送时，ALAS 会临时连接 QQ 官方 WebSocket，等待 `READY` 后调用官方群消息接口，发送完成即断开。
- 支持一般报错通知频率；它不是用于高频聊天机器人。
- 官方主动消息受 QQ 平台频率和权限限制，群主需开启“群主动消息”。
- `config/alas.json` 已被 Git 忽略，但其中包含 AppSecret。不要截图、提交或发给他人；密钥泄露后请立即在 QQ 开放平台重置。
