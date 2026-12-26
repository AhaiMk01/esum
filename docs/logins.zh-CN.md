# 登录、密钥和浏览器

[English](logins.md) · **简体中文**

简要说明在 [README](../README.zh-CN.md#登录与浏览器) 里：ESUM 提示 `LOGIN NEEDED`，登录由你自己完成，ESUM 和 agent 从不接触密码。细节在这一页。

## 哪些站点会启动 Chrome

FlyerTalk、Reddit、LINUX DO、NodeSeek、NGA、看雪、吾爱破解、一亩三分地、CardCenter、Aligned Incentives、Hyatt、Hilton、Marriott 和 Discourse 收藏要经过 Chrome，需要 patchright-cli 0.15.1 或更新版本
（`uv tool install -U patchright-cli`）。更旧的 daemon 会在启动 Chrome 前被 ESUM 拒绝。

```sh
uv tool run --from patchright-cli patchright install chrome   # 只在没有 Chrome 时需要
```

- **从不启动：** Doctor of Credit、美国信用卡指南、Miles Earn and Burn、Savewise、Wings of the Points、IHG、Hacker News、V2EX、Substack、ITA Matrix 和 AeroLOPA。
- **部分动作才启动：** Google Flights 的 `fares` 和 `search --all`；Offer.love 的 `my-offers`（从 My Offers 页读你自己的 offer）。
- **被真人验证拦下才启动：** USCardForum 和 Offer.love 被 Cloudflare 拦下时，FlightConnections 被 AWS WAF 拦下时。USCardForum 已保存的 key 做不了收藏时也会启动。

## ESUM 用哪个 Chrome

| 模式 | 浏览器 | 什么时候用 |
|---|---|---|
| `managed`（默认） | ESUM 自己的 Chrome 配置 | 在里面登录一次即可，和你日常浏览分开 |
| `native` | 你日常用的 Chrome，带着所有登录 | 先在 `chrome://inspect/#remote-debugging` 打开远程调试（Chrome 144+），Chrome 会请你允许连接 |
| `attach` | 你用 `--remote-debugging-port` 启动的 Chrome | 你自己掌控的专用配置；端口不是 9222 时传 `--cdp=<url>` |

> [!WARNING]
> `native` 模式下，ESUM 的标签页开在你真实的浏览器里，驱动这个会话的程序可以操作你登录过的任何网站。所以它需要你自己打开。
>
> ESUM 不碰你自己的标签页：下载、弹窗和网络请求都照常。最后一次调用后最多 30 分钟内 ESUM 仍保持连接，这期间后台标签页里的网页可能以为自己处于焦点状态。

## Discourse 论坛的密钥

Discourse 论坛（USCardForum、LINUX DO）可以保存一个密钥，这样不开浏览器也能以你的账号读取。在你自己的终端运行 `esum uscf login`：它会问权限（`read`，或者要用收藏时选 `read,write`），在浏览器里打开授权页，你授权后把页面上的 payload 粘贴回来即可。

- 密钥存在系统凭据库（Windows 凭据管理器、macOS 钥匙串、Linux Secret Service；没有时存在 `~/.esum/auth/`），不会打印出来。
- 要撤销，去论坛的偏好设置 → 应用（`/my/preferences/apps`）。ESUM 不会替你撤销密钥。
- `esum keys` 列出已存的密钥，但不显示密钥本身。
- `esum keys ui` 打开一个本地页面，经 Windows Hello、Touch ID 或指纹确认是你本人后，可以添加、替换或删除 ESUM 保存的那一份。

## 退出某个站点在 ESUM 浏览器里的登录

跟 agent 说一声。它会删掉这个站点在 ESUM 自己的 Chrome 配置里的 cookie，绝不碰你日常用的 Chrome。这需要 patchright-cli 0.13.0 或更新版本，它的 `cookie-clear` 支持 `--domain`（[AhaiMk01/patchright-cli#54](https://github.com/AhaiMk01/patchright-cli/issues/54)）。版本太旧时 agent 会请你升级。

## 为什么不直接复制 Chrome 的 cookie？

在 Windows 上，Chrome 的 App-Bound Encryption 把 cookie 绑定在你真实的配置上，所以 Chrome 会把复制出来的配置或 cookie 文件当成未登录。`native` 模式改为在你同意后，直接问正在运行的 Chrome。
