# BD2 自动签到与兑换码

《棕色尘埃2 / Brown Dust 2》自动化工具，支持网页商店签到、登录凭据自动更新，以及兑换码获取与自动兑换。使用 Python 标准库，可在 Windows 电脑、Linux 服务器、VPS 或本地 Linux 环境运行，支持手动执行与定时运行。

- Web Shop 每日签到、每周签到、活动出席领奖。
- Google 登录对应的 Firebase 刷新授权，自动完成 Firebase → Neon → Web Shop 登录更新。
- 从 BD2Pulse 获取兑换码，自动兑换并保存按账号区分的处理记录。
- 提供 Linux systemd 和 Windows 任务计划程序配置；签到每天一次，兑换码每 **30 分钟**检查一次。

## 运行要求

需要 Windows 10/11 或 Linux，以及 Python 3.10+。可直接通过命令行运行：Linux 可使用 systemd 服务与定时器，Windows 可使用任务计划程序。无需 WSL、浏览器常驻或 pip 安装依赖。自动更新登录凭据前，需要你在浏览器中正常完成一次 Google 登录并导入刷新授权。

## 安装与配置

### Linux

推荐安装到 `/opt/bd2-redeemer`，systemd 部署文件使用此绝对路径。如安装到其他目录，需要同步修改 service 的 WorkingDirectory 和 ExecStart。

```sh
git clone https://github.com/Asora1/bd2-automation.git /opt/bd2-redeemer
cd /opt/bd2-redeemer
python3 redeem.py --save-nickname '你的游戏昵称'
```

### Windows

安装 [Python 3.10+](https://www.python.org/downloads/windows/) 和 [Git](https://git-scm.com/downloads/win)，然后在 PowerShell 中执行。也可通过 GitHub 的 Download ZIP 下载并解压项目，跳过 git clone。

```powershell
git clone https://github.com/Asora1/bd2-automation.git
cd bd2-automation
py -3 redeem.py --save-nickname '你的游戏昵称'
py -3 signin.py --save-refresh-token
py -3 signin.py --refresh-login
py -3 signin.py
```

若没有 `py` 启动器，可将 `py -3` 替换为 `python`。以下通用命令示例使用 `python3`，Windows 同样替换为 `py -3` 或 `python`。

Web Shop 与兑换码各自的凭据独立，请确认配置的是同一个目标账号。

### Web Shop 自动更新授权（推荐）

1. 在自己浏览器打开 [官方 Web Shop](https://webshop.browndust2.global/CT/)。F12 → Network（网络），勾选 Preserve log（保留日志），筛选 `signInWithIdp`。
2. 若商店已登录，退出 Web Shop，再点击 Google 登录；不必退出整个 Google 账号。
3. 正常登录成功后，找到 `identitytoolkit.googleapis.com/v1/accounts:signInWithIdp` 请求，在 Response（响应）中复制 **refreshToken** 字段的值，不带引号。请求在登录弹窗发生时，可能需要检查弹窗的 Network。
4. 在运行脚本的环境中执行下方导入命令并粘贴到隐藏提示。不要使用 `accessToken`、`oauthAccessToken` 替代。找不到该字段时不要导出整个 HAR 或上传带凭据的截图。

```sh
python3 signin.py --save-refresh-token
# 验证登录、保存新 Web Shop Token；不领取签到奖励
python3 signin.py --refresh-login
# 执行一次实际签到
python3 signin.py
```

刷新配置存放在 `.webshop-auth.json`，Web Shop Token 存放在 `.token`。Linux 新建凭据文件权限为 0600；Windows 使用所在用户目录的文件访问权限，请将项目放在仅自己可访问的目录，勿放在公共共享目录。刷新授权会绑定 Firebase 账号，Token 指纹防止重新导入后误用旧账号缓存。刷新时先保存轮换凭据，再调用后续接口，最多重新登录并重试一次。

刷新凭据并非永久有效：授权撤销、账号安全变更或服务端策略可能要求重新登录导入。官网接口与前端配置变化也可能需要更新代码。

Firebase 客户端项目配置从官网公开的 `/__/firebase/init.json` 接口读取，并校验项目标识；源代码不硬编码 Google API Key。该项目配置与用户的 refreshToken、Web Shop Token 是不同的，用户授权凭据仍只保存在本机。

### 手动 Web Shop Token（兼容方式）

登录商店后，在浏览器 Console 执行：

```js
JSON.parse(localStorage.getItem("session-storage")).state.session.accessToken
```

复制结果，在运行脚本的环境中隐藏输入保存：

```sh
python3 signin.py --save-token
```

也支持 `BD2_WEBSHOP_TOKEN` 环境变量，优先于 `.token`。使用自动刷新时建议不设置固定 Token 环境变量。只提供手动 Token 时无法自动续期。

## Linux：systemd 后台部署

以下命令需要 root 权限，普通用户请加 `sudo`。在配置好昵称和签到授权之后执行：

```sh
install -m 0644 deploy/bd2-redeemer.service /etc/systemd/system/bd2-redeemer.service
install -m 0644 deploy/bd2-webshop-signin.service /etc/systemd/system/bd2-webshop-signin.service
install -m 0644 deploy/bd2-webshop-signin.timer /etc/systemd/system/bd2-webshop-signin.timer
systemctl daemon-reload
systemctl enable --now bd2-redeemer.service bd2-webshop-signin.timer
```

签到任务使用明确的 `Asia/Shanghai` 时区，不受 VPS 本地时区影响；停机错过任务后会补跑一次。兑换服务使用 `--skip-signin`，不会每半小时重复签到。更改签到时间可编辑 timer 的 OnCalendar，再执行 daemon-reload 和 restart timer。

查看状态与日志：

```sh
systemctl list-timers bd2-webshop-signin.timer --no-pager
systemctl status bd2-redeemer.service --no-pager
journalctl -u bd2-webshop-signin.service -n 40 --no-pager
tail -n 40 logs/auto_redeem.log
```

## Windows：定时运行

在项目目录的 PowerShell 中执行，先完成昵称和刷新授权配置。脚本使用当前 Windows 用户，不需要在任务参数中存储账号密码。

```powershell
$python = py -3 -c "import sys; print(sys.executable)"
# 先预览；不会注册任务
powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\install-windows-tasks.ps1 -PythonPath $python -WhatIf
# 注册每日签到和每30分钟兑换任务
powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\install-windows-tasks.ps1 -PythonPath $python
```

没有 `py` 启动器时，首行改为 `$python = python -c "import sys; print(sys.executable)"`。`ExecutionPolicy Bypass` 只作用于本次脚本进程，不更改系统执行策略。

默认签到时间为 **Windows 本机时间 09:00**，若系统使用北京时间则正好是商店 08:00 重置后一小时。其他时区请用 `-SigninTime 'HH:mm'` 指定对应的本地时间；跨夏令时后需重新核对。Linux timer 固定使用 Asia/Shanghai。

任务为 `BD2-WebShop-Signin` 和 `BD2-CodeRedeem`，**当前用户已登录且电脑开机时运行**，锁屏不影响；关机或注销期间不会运行，恢复后由任务计划程序补跑可用任务。默认不唤醒休眠电脑。若需要注销后仍运行，可在任务计划程序中自行配置账号及相应运行权限。

```powershell
Get-ScheduledTask -TaskName 'BD2-*' | Get-ScheduledTaskInfo
# 手动运行一次已注册签到任务
Start-ScheduledTask -TaskName 'BD2-WebShop-Signin'
# 移除本项目的两个计划任务
powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\install-windows-tasks.ps1 -Remove
```

兑换日志位于 `logs\auto_redeem.log`；签到失败可检查任务计划程序的“上次运行结果”，或手动执行 `py -3 signin.py` 查看详情。脚本使用 UTF-8 输出，文件锁在 Linux 和 Windows 中分别采用系统原生机制。

## 手动命令

```sh
python3 signin.py --event-info         # 公开活动信息，无需授权
python3 signin.py --daily-only         # 仅每日签到
python3 signin.py --json               # 签到结果 JSON
python3 redeem.py --list               # 查看兑换码，不兑换
python3 redeem.py --code '你的兑换码'   # 手动兑换
python3 auto_redeem.py --skip-signin   # 单次增量兑换
```

成功或已领取时正常结束，需重试的失败返回非零退出码。过期、无效和已兑换码会记为确定结果；临时失败保留重试。不要同时用多个目录运行同一个账号：兑换历史锁只保护同目录实例。

## 维护与测试

```sh
python3 -m unittest discover -v
python3 -m py_compile auto_redeem.py redeem.py signin.py webshop_auth.py
```

测试使用临时凭据与受控接口响应，不会读取真实授权或提交真实签到、兑换。测试覆盖认证刷新、凭据轮换与账号核对、异常响应、兑换重试、账号切换历史、跨进程文件锁与中文输出。GitHub Actions 在 Linux 和原生 Windows 上运行 Python 3.10 / 3.13 测试，并在 Windows 预演定时任务脚本。

更新时保留 `.nickname`、`.token`、`.webshop-auth.json`、`redeem_history.json`；不要覆盖运行配置。替换源代码后重启兑换服务，签到 oneshot 会在下次运行时加载新代码。

## 凭据与发布文件

不要提交昵称、Token、刷新凭据、兑换历史、运行日志或备份。`.gitignore` 已排除这些文件。仓库只包含代码、维护测试、安装配置和使用说明。

## 来源与许可

签到和兑换接口参考 [XiaoYiWeio/brown-dust-2](https://github.com/XiaoYiWeio/brown-dust-2)，保留原 MIT 许可与版权。登录更新参考官网公开代码及 [Firebase REST 文档](https://firebase.google.com/docs/reference/rest/auth#section-refresh-token)。项目采用 MIT 许可，见 [LICENSE](LICENSE) 与 [NOTICE](NOTICE)。本项目非游戏官方服务。
