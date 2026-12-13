# beebridge-account · 蜂桥 AI 账号助手

用一句话查蜂桥余额、核对某个模型的费用，或管理自己的 API Key。可以把 [SKILL.md](SKILL.md) 的路径发给 Codex，也可以直接用 Python 3.9+ 运行脚本，无需安装第三方库。

## 准备个人访问令牌

**只查余额和资料**，登录蜂桥的[管理访问令牌](https://beeaicloud.com/c-pat)页，按提示验证身份并复制令牌。当前这个入口生成的令牌只带 `profile:read`，有效期 30 天。

**要查用量或管理 Key**，使用已获相应权限的蜂桥 PAT。支持蜂桥原生 PAT 授权流程返回的 `access_token`，也可以按[管理 PAT 接入指南](https://docs.beeaicloud.com/zh/docs/api/management/personal-access-tokens)使用登录会话签发指定权限的令牌。脚本使用已有的 `nap_` 令牌，不发起 OAuth 登录，也不申请扩权。

| 要做的事 | PAT 需要的权限 |
| --- | --- |
| 查询资料、绑定、设置和余额 | `profile:read` |
| 查询请求日志、Token 用量和费用 | `usage:read` |
| 列出脱敏 Key、查看配置和额度 | `api_key:read` |
| 创建、启用、停用或删除 Key | `api_key:write` |
| 修改 Key 配置 | `api_key:read` 和 `api_key:write` |
| 获取指定 Key 的完整值 | `api_key:reveal` |

日常只读查询可用前三项。取回的模型 Key 可用于产生费用的调用，撤销 PAT 不会停用已取出的 Key。

在 macOS 或 Linux 的 Bash / Zsh 中运行第一行，粘贴 PAT 并按回车，然后运行第二行。输入时字符会隐藏。请勿把 PAT 写进仓库、命令行参数或聊天记录。

```sh
read -rs BEEBRIDGE_PAT
export BEEBRIDGE_PAT
```

## 在 Codex 中使用

按[集合首页](../README.md#在-codex-中使用)的说明安装。在刚才的终端里启动 `codex`，让新会话继承 `BEEBRIDGE_PAT`。可以这样提问。

> 用 $beebridge-account 看看蜂桥还剩多少钱，今天输入和输出各用了多少 Token，花了多少美元？

> 用 $beebridge-account 列出全部 Key，只显示 ID、名称、脱敏标识、状态和剩余额度。

> 用 $beebridge-account 创建一个叫 ci 的 Key，分组选 auto，额度 5 美元。只告诉我新 Key 的 ID 和脱敏标识。

> 用 $beebridge-account 停用 ID 为 42 的 Key，然后核对状态。

## 在终端中使用

进入本 `beebridge-account/` 目录，先查余额。命令会返回 JSON。`quota_usd` 是当前余额，`used_quota_usd` 是累计消费。美元金额按蜂桥公开的 `quota_per_unit` 换算，无法获取时保留原始额度。

```sh
account="$PWD/scripts/account.py"
python3 "$account" balance
python3 "$account" profile
python3 "$account" usage
python3 "$account" usage --start 2026-12-01 --end 2026-12-07 --key-name ci
python3 "$account" logs --type error --page-size 10
python3 "$account" keys --page 1 --page-size 20
python3 "$account" key 42
```

`usage` 自动汇总所有消费页，核对区间费用。`logs` 默认只列消费记录，`--type all` 可查全部类型。两者默认从北京时间今天零点查到现在，`--start`、`--end` 接受日期、带时区的时间或 Unix 秒，包含起止秒。可组合 `--model`、`--group`、`--key-name`。名称相同的 Key 会一起计入，日志里的 `token_id` 可区分它们。`logs` 和 `keys` 每页最多 100 条。

### 创建与变更

下面每行都是独立操作，带 `--apply` 会真实修改账号。请按需选一行，将 `42` 换成已核对的 Key ID。创建成功后用 `keys` 查看新 ID。

```sh
python3 "$account" create --name ci --group auto --quota-usd 5 --apply
python3 "$account" update 42 --name ci-nightly --quota-usd 3 --apply
python3 "$account" disable 42 --apply
python3 "$account" enable 42 --apply
```

- `--quota-usd 3` 把剩余额度设为 3 美元。也可指定 `--quota` 原始整数额度或 `--unlimited` 不限额。创建时必须三选一，默认分组 `auto`、长期有效，默认禁止用新 Key 查询账号余额。
- `--expires` 接受日期零点、带时区的时间、Unix 秒或 `never`。`--models` 与 `--allow-ips` 接受逗号分隔的列表，显式传空字符串会取消对应限制。
- `update` 先读最新配置，保留未更改的字段。活跃 Key 在读写之间可能继续扣费。仅停用时用 `disable`。永久删除的命令为 `python3 "$account" delete 42 --apply`，删除无法撤销。

### 保存完整 Key

`reveal` 只向新文件写入一行带 `sk-` 前缀的完整 Key，要求支持 Unix 文件权限，不覆盖现有文件。选择个人目录下未同步、未纳入版本控制的路径。脚本不会在终端打印密钥，也不会调用模型。

```sh
python3 "$account" reveal 42 --out "$HOME/.beebridge-ci.key"
```

遇到 401 时检查 PAT 是否过期或撤销。403 时按上表核对授权，反复生成同一种只读令牌无法增加权限。若写操作超时，先到 [API Key 管理](https://beeaicloud.com/c-keys)核对结果，避免重复创建。使用结束后可在当前终端执行 `unset BEEBRIDGE_PAT`。
