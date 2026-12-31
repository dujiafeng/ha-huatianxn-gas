# 华天新能燃气费统计 · Home Assistant 自定义集成

从华天新能微网厅（`http://wx.huatianxn.qjcode.com`，`state=3000000008`）拉取燃气账户数据，在 Home Assistant 中生成 **账户余额、预存余额、欠费金额、本期用气量、本期燃气费、最近抄表读数、历史缴费记录与近 12 月统计** 等实体。

架构与实现参考 [`dujiafeng/ha-mj-water`](https://github.com/dujiafeng/ha-mj-water)；两者同属 qjcode「微网厅」平台，后端加密握手与核心账单接口一致。

---

## 已验证的协议事实

开发期间对线上服务完成了以下实测：

| 项目 | 结论 |
| --- | --- |
| `POST /api/sec/serverKey` | 明文提交客户端 RSA-1024 公钥（base64 DER），返回 `obj.key`（`headerSecret`）与 `obj.data`（服务端 RSA-1024 公钥） |
| 请求体加密 | 16 位随机字母数字 AES 密钥 → AES-128-ECB/PKCS7 加密 JSON → `data`；AES 密钥用服务端公钥 RSA(PKCS#1 v1.5) 加密 → `key` |
| 响应体解密 | `{"key","data"}` 信封中 `key` 用客户端私钥解密得 AES 密钥，再 AES 解密 `data`；部分接口（如 `/api/app/getAppInfo`）直接返回明文 |
| 请求头 | `token`、`part: WECHAT`、`secret`、`busyToken`、`openId`、`domainId`、`fromDomainId` |
| 免登录接口 | `/api/app/getAppInfo`、`/api/app/busyToken` 在正常加密请求下返回 `success: true` |
| 客户端接口清单 | 从微网厅 H5 前端资源中确认：`/micro/bill/accountInfo`、`/micro/bill/arrearage`、`/micro/readMeter/mrInfo`、`/micro/bill/payMentRecord`、`/micro/bill/feeRecord`、`/gasfee/payRecord`、`/gascard/getCarData` 等 |

> **重要说明**：开发时未持有真实燃气账户的登录凭据，因此**认证后的账单字段映射**（如 `balance`、`qfje`、`byys`、`gasAmount`、`thisNum`、`paymentAmount`）借鉴自同平台已实测的岷江水务项目及 H5 前端接口清单，并在本集成中实现了大小写不敏感的多候选字段匹配、`debug` 调试实体和完整脱敏诊断下载。首次接入后如个别实体为 `unknown`，按下方「字段校准」两分钟即可完成适配。

---

## 安装

### 方式一：HACS（推荐）

1. HACS → 右上角 **⋮ → 自定义仓库 (Custom repositories)**
2. Repository 填写本仓库地址，Category 选择 `Integration`
3. 添加后搜索「华天新能燃气费统计」→ 下载 → **重启 Home Assistant**

### 方式二：手动

将 `custom_components/huatian_gas/` 整个目录复制到 HA 配置目录：

```text
<HA 配置目录>/custom_components/huatian_gas/
```

重启 Home Assistant。依赖 `cryptography>=41.0.0` 由 HA 自动安装（绝大多数 HA 环境已内置）。

> 将本目录推送到自己的 GitHub 仓库后，建议把 `manifest.json` 中的 `documentation` 与 `codeowners` 改为你的仓库地址与 GitHub 用户名。

---

## 配置

设置 → 设备与服务 → 添加集成 → 搜索「华天新能燃气费统计」，选择认证方式：

### 方式 A：账号密码登录（推荐）

填写微网厅登录手机号与密码。集成会：

1. 生成 RSA-1024 密钥对，调用 `/api/sec/serverKey` 完成加密握手；
2. 加密调用 `/api/login/doLoginByPwd`（失败时回退 `/api/login/dologin`）获取会话 `token`；
3. 拉取 `/api/app/busyToken`，并调用 `/api/gascard/getCarData` 列出已绑定户号供下拉选择。

### 方式 B：导入浏览器 Token（兜底）

当账号不便提供密码或触发风控时，可复用浏览器已登录会话：

1. 用浏览器打开 [华天新能微网厅](http://wx.huatianxn.qjcode.com/page/?state=3000000008#/home) 并登录；
2. 按 `F12` → **Application → Local Storage**，找到 `wt_token`（即会话 `token`）；也可在 **Network** 任意 `/api/` 请求的 Request Headers 中复制 `token`；
3. 在集成「导入浏览器 Token」表单中粘贴 `token` 并填写户号 `consNo`，保存。

> 集成会用自身生成的密钥对重新执行 `serverKey` 握手以取得配套的 `secret`，因此通常**无需**导入浏览器 `secret` 或私钥；若会话还校验 `busyToken`/`Cookie`，可在表单中一并填写。Token 属于会话级凭据、会过期，过期后重新抓取并更新配置即可。

**刷新间隔**默认 1440 分钟（24 小时），与燃气账单日更新频率匹配；可在配置或集成「选项」中修改（5 ~ 43200 分钟）。

---

## 生成的实体

设备名：`华天新能燃气 <户号>`，实体 ID 形如 `sensor.huatian_gas_<户号>_<key>`。

### 数值型

| key | 名称 | 单位 | 说明 |
| --- | --- | --- | --- |
| `balance` | 账户余额 | ¥ | 优先取 `arrearage.balance`，缺失时回退账户预存余额 |
| `pres_balance` | 预存余额 | ¥ | `accountInfo.presBalance` / 预存字段 |
| `owe` | 欠费金额 | ¥ | `arrearage.qfje` / `allFee` |
| `period_usage` | 本期用气量 | m³ | 抄表历史最近一期的 `gasAmount` |
| `period_fee` | 本期燃气费 | ¥ | 最近欠费账单的 `byys` / `bysf` |
| `previous_period_usage` | 上期用气量 | m³ | 抄表历史上一期用量 |
| `usage_mom_change` | 用气量环比变化 | m³ | 本期用量 − 上期用量 |
| `last_reading` | 最近抄表读数 | m³ | 累计表读数，支持长期统计 |
| `previous_reading` | 上期抄表读数 | m³ | — |
| `paid_amount` | 最近缴费金额 | ¥ | 缴费记录首条金额 |
| `previous_period_fee` | 上期燃气费 | ¥ | — |
| `bill_gas_fee` | 本期气费 | ¥ | `bysf` |
| `bill_penalty_fee` | 本期滞纳金 | ¥ | `bywyj` |
| `unpaid_periods` | 欠费账期数 | 个 | `oweFeeRecordList` 条数 |
| `unpaid_usage_total` | 欠费账期用气总量 | m³ | — |
| `unpaid_fee_total` | 欠费账期费用合计 | ¥ | — |
| `history_count` | 缴费记录数 | 条 | — |
| `usage_12m_total` / `average` / `max` / `min` | 近 12 月用气总量 / 月均 / 最高 / 最低 | m³ | 基于抄表历史 |
| `usage_12m_count` | 用气历史月数 | 个 | — |
| `paid_12m_total` / `average` | 近 12 月缴费总额 / 平均缴费 | ¥ | 基于缴费记录 |
| `paid_12m_count` | 缴费记录统计数 | 条 | — |

### 文本与辅助实体

| key | 名称 |
| --- | --- |
| `user_name` / `address` | 户名 / 用气地址 |
| `period_month` / `previous_period_month` | 当前账期 / 上期账期 |
| `last_read_date` / `latest_meter_id` | 最近抄表日期 / 燃气表编号 |
| `last_payment_date` / `last_payment_period` | 最近缴费日期 / 最近缴费账期 |
| `usage_history` | 用气历史，属性含 `monthly_usage` 月度明细 |
| `payment_history` | 缴费历史，属性含 `payments` 逐笔明细 |
| `debug` | 字段匹配调试，属性含 `matched_keys`、`endpoint_errors`、`raw_json` |

示例仪表盘见 [`examples/lovelace-gas-card.yaml`](examples/lovelace-gas-card.yaml)。

---

## 字段校准

若某实体长期为 `unknown`，说明该片区接口字段名与当前候选表不同：

1. 打开 `sensor.huatian_gas_<户号>_debug`，查看属性 `matched_keys` 与 `raw_json`；或到集成页面 **⋮ → 下载诊断信息**（已对手机号、token、密码等脱敏），查看完整 `raw`；
2. 在原始 JSON 中找到「余额 / 欠费 / 本期用量 / 本期费用 / 抄表读数 / 缴费金额」对应的字段名；
3. 将字段名加入 `custom_components/huatian_gas/coordinator.py` 中的 `FIELD_CANDIDATES`（大小写不敏感）；
4. 在 HA 中重载集成即可。

若某个数据接口返回 `400/500`，`debug` 实体的 `endpoint_errors` 与诊断信息会记录具体接口与错误信息，便于排查。

---

## 说明与限制

- 凭据只保存在 HA 的 config entry 中，不写入代码；诊断下载已脱敏。
- 该站点是微信 H5 微网厅，后端调整接口、加密方案或风控策略时，需要更新本集成。
- 登录方式依赖手机号密码或浏览器会话 token；微信 OAuth 一次性 `code`（URL 中的 `code` 参数）有效期极短且不可复用，**不能**作为长期凭据配置。
- 刷新间隔不宜设置过短，以免对水务/燃气后端造成不必要的请求压力。

## License

MIT
