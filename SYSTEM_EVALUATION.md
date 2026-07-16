# 镁印制版下单系统 - 全面测评报告

| 项目 | 值 |
|------|-----|
| **分支** | master |
| **提交** | e38f741 |
| **测评日期** | 2026-06-28 |
| **生产地址** | www.zhibanhome.com |
| **服务器** | 47.100.212.79 |

> 测评范围：功能、架构、安全、性能、自动化测试、潜在 Bug  
> 文档编码：UTF-8（请用 VS Code / Cursor 打开；WPS 请选择 UTF-8 编码，否则中文会显示为问号）

---

## 目录

1. [执行摘要](#一执行摘要)
2. [系统概况](#二系统概况)
3. [模块完成度评分](#三模块完成度评分)
4. [潜在 Bug 清单](#四潜在-bug-清单)
5. [安全测评](#五安全测评)
6. [性能与稳定性](#六性能与稳定性)
7. [测试覆盖说明](#七测试覆盖说明)
8. [改进路线图](#九改进路线图)
9. [上线检查清单](#十上线检查清单)

---

## 一、执行摘要

### 综合评分：6.5 / 10

| 维度 | 评分 | 说明 |
|------|------|------|
| 业务完整度 | 8/10 | 下单到对账链路齐全 |
| 生产可用性 | 7/10 | 已上线，大文件与 OSS 已优化 |
| 代码质量 | 6/10 | 视图文件过大 |
| 安全性 | 6/10 | 核心漏洞已修，SMS/缓存仍有缺口 |
| 可维护性 | 5/10 | 测试覆盖偏窄 |
| 扩展性 | 5/10 | 线程池不够可靠 |

### 核心结论

1. **OSS 环境下拼版预览可能空白**
2. **信用额度存在并发超扣风险**
3. **短信验证码跨 Gunicorn worker 失效**（需 Redis）
4. **大文件异步上传任务进程重启后丢失**
5. **P0 级漏洞已在 ddf39dd 修复**

### Bug 统计概览

| 严重级别 | 数量 | 代表问题 |
|----------|------|----------|
| **Critical（严重）** | 5 | OSS 拼版空白、SMS 跨 worker、上传丢失 |
| **High（高）** | 8 | 信用并发、media 公开、RBAC 未全覆盖 |
| **Medium（中）** | 12 | 视图过大、无状态机、XSS 风险 |
| **Low（低）** | 6 | GET 登出、Session 过长、HSTS 未启用 |

---

## 一、系统概况

| 维度 | 现状 |
|------|------|
| **定位** | B2B 制版 SaaS：客户下单 → 商户审核/拼版 → 工厂生产 → 对账结算 |
| **技术栈** | Django 4.2、PostgreSQL（生产）、Bootstrap 模板、Gunicorn + Nginx、阿里云 OSS |
| **架构** | 经典 Django 单体，7 个 app，逻辑集中在两个超大 view 文件 |
| **多租户** | 共享库 + `Merchant` FK 隔离，靠视图层查询约束，无 DB 级 RLS |
| **生产状态** | 已上线，HTTPS、OSS、systemd 均已配置 |

### Django Apps

| App | 职责 |
|-----|------|
| `accounts` | 用户认证、商户、客户档案、角色 |
| `orders` | 订单、明细、拼版批次、对账单、投诉（仅模型，无视图） |
| `products` | 商品规格、非标规格申请 |
| `customer_platform` | 客户端视图（~1,665 行） |
| `merchant_platform` | 商户端视图（~3,634 行） |
| `admin_platform` | 平台管理端 |
| `common` | 模板上下文、标签 |

### 角色体系

- `platform_admin` — 平台管理员
- `merchant_admin` — 商户管理员
- `merchant_staff` — 商户员工
- `customer` — 终端客户（含子账号）

---

### 近期重要更新（e38f741 及之前）

- 异步上传：`OrderUploadTask` + 前端轮询
- 大文件上传：单文件上传、动态 DPI、Nginx 超时调整
- 红框 mm/pt 统一、预览效果图、3D OSS 修复
- OSS 签名 URL 外网端点
- **71 个自动化单元测试** + `run_tests.bat`

---

## 三、模块完成度评分（1-10 项）

| # | 模块 | 完成度 | 评分 | 主要风险 |
|---|------|--------|------|----------|
| 1 | 登录/注册/角色分流 | 90% | 8/10 | SMS 需 Redis |
| 2 | 客户下单 + PDF 预览 | 85% | 8/10 | 大文件、红框边界 |
| 3 | 商户订单审核 | 80% | 7/10 | RBAC 未全覆盖 |
| 4 | 跨订单拼版 | 70% | 6/10 | OSS 下预览可能空白 |
| 5 | 生产看板 / SLA | 75% | 7/10 | 基本可用 |
| 6 | 对账 / 信用额度 | 70% | 6/10 | 子账号、并发超扣 |
| 7 | 3D 预览 / 版类效果 | 80% | 7/10 | OSS 路径 |
| 8 | 数据分析 | 75% | 7/10 | 旧 product_name 标签 |
| 9 | 短信验证码 | 50% | 5/10 | 需阿里云配置 |
| 10 | 自动化测试 | 35% | 4/10 | 71 个底层测试，无 E2E |

---

## 四、潜在 Bug 清单

### Critical（严重）— 生产环境新增

| 编号 | 问题 | 位置 | 状态 |
|------|------|------|------|
| C-01 | OSS 环境下拼版效果图空白 | `utils/plate_batch.py` | 待修复 |
| C-02 | 自动拼版红框 OSS 路径失败 | `plate_pdf.py` | 待修复 |
| C-03 | 短信验证码跨 worker 失效 | `settings.py` | 需 Redis |
| C-04 | 上传任务进程重启后丢失 | `OrderUploadTask` | 建议 Celery |
| C-05 | 生产 PDF 嵌入 OSS 文件失败 | `plate_pdf.py` | 待修复 |

### P0 级问题（已修复 ddf39dd）

### P0-1：拼版功能核心路径不可用

**文件：** `apps/merchant_platform/views.py` ~3378–3517

**问题：** `create_plate_batch()` 使用了不存在的模型字段，且 import 错误。

```python
# 错误写法
PlateBatch.objects.create(
    algorithm=algorithm,        # ❌ 模型无此字段
    plate_spec=...,             # ❌ 应为 plate_spec_name
)
PlateBatchItem.objects.create(
    batch=batch,                # ❌ 应为 plate_batch
    # ❌ 缺少 x/y/width/height
)
# ❌ get_spacing_mm、generate_plate_production_pdf 从 plate_batch 导入（未导出）
```

**正确参考：** `utils/plate_batch.py` → `auto_generate_plate_batches()`

**影响：** 「待拼版 → 开始拼版 → 确认」主流程无法正常工作。

**修复建议：** 对齐 `auto_generate_plate_batches` 的字段、import、layout JSON、FileField 保存方式。

---

### P0-2：忘记密码无身份验证

**文件：** `apps/accounts/views.py:138–151`

**问题：** 只需手机号 + 新密码即可重置，无短信 OTP、无邮件 token。

**风险：** 账号可被接管。

**修复建议：** 复用 `verify_sms_code`，重置前必须验证短信验证码。

---

### P0-3：PDF 文件路径 IDOR（越权访问）

**文件：** `apps/customer_platform/views.py` ~1439, ~1536, ~1628

**问题：** `api_pdf_red_boxes`、`api_preview_effect`、`api_preview_3d` 接受任意 `file_path`，未校验是否属于当前用户。

**风险：** 任意已登录客户可读取他人订单 PDF。

**修复建议：** 校验 `file_path.startswith(f"order_files/{request.user.id}/")` 或通过 DB 查 `OrderItem` 归属。

---

### P0-4：商户 RBAC 未真正生效

**文件：** `apps/merchant_platform/views.py`（全局）

**问题：** `Role.has_permission()` 已定义，但视图层几乎不调用。员工角色 UI 存在，实际任意员工可访问审核、财务、下载等。

**修复建议：** 添加 `@staff_permission('order_audit')` 等装饰器，在关键视图强制执行。

---

### High（高）— P1 级

### 业务逻辑

| ID | 问题 | 说明 |
|----|------|------|
| P1-1 | 红框坐标三套格式 | PDF 点、mm、Canvas 像素混存于 `red_box_data`，计价/拼版/生产 PDF 各用不同字段 |
| P1-2 | layout_data 结构不一致 | `create_plate_batch` 存的 JSON 与详情页、生产 PDF 期望格式不匹配 |
| P1-3 | 双拼版体系并存 | 旧 `PlateLayout`（单订单）与新 `PlateBatch`（跨订单）并行 |
| P1-4 | 信用额度统计错误 | `fix_credit_used` 只统计 `status='paid'`，忽略生产中/已发货订单 |
| P1-5 | 旧 product_name 无定价 | `carving_flat_gold` 等仅显示中文，定价/版类规则返回 0 |

### 安全与运维

| ID | 问题 | 说明 |
|----|------|------|
| P1-6 | SMS LocMemCache | Gunicorn 多 worker 下验证码跨进程失效，限流无效 → 需 Redis |
| P1-7 | Nginx 公开 media | 本地/OSS 回退文件可能被直接访问 |
| P1-8 | Gunicorn root 运行 | 进程被攻破即整机沦陷 |
| P1-9 | 密钥暴露风险 | `.env` 含 OSS/DB/SECRET_KEY，若曾泄露需轮换 |

---

### Medium（中）— P2 级

### 代码质量

- `merchant_platform/views.py`：**3,634 行**，几乎所有商户 HTTP 逻辑
- `customer_platform/views.py`：**1,665 行**
- `orders/views.py`、`products/views.py`：空 scaffold（3 行）
- `Order.transition_status()` 无状态机校验
- `Order.pay_with_credit()` 定义但未使用，支付逻辑在 views 中重复

### PDF / 拼版细节

- `pdf_red_box.py`：黑色描边可能被误识别；厚度 ≥3mm 版边 10mm 与前端预估 5mm 不一致
- `pdf_preflight.py`：转曲/字体检测不完整，未接入下单/审核流程
- `calculate_plate_layout()` 静默丢弃放不下的矩形
- 模板中 `report_html|safe`、`layout_data|safe` 存在 XSS 风险

### 测试与依赖

- **零自动化测试**
- `python-dotenv` 在 `manage.py` 使用但未写入 `requirements.txt`

---

### Low（低）— P3 级

| ID | 问题 |
|----|------|
| P3-1 | `pay_with_credit()` 死代码 |
| P3-2 | 登录无速率限制 / CAPTCHA |
| P3-3 | GET 方式可触发登出（CSRF logout） |
| P3-4 | 文档/脚本硬编码 `admin123` 等测试密码 |
| P3-5 | Session 7 天，无浏览器关闭失效 |
| P3-6 | HSTS 未启用 |

---

### 优先级总表（审查原表）

### 优先级总表

| ID | 优先级 | 类别 | 问题 | 位置 |
|----|--------|------|------|------|
| P0-1 | **P0** | 功能 | `create_plate_batch` 使用错误模型字段，拼版不可用 | `merchant_platform/views.py` ~3449 |
| P0-2 | **P0** | 安全 | 忘记密码无 OTP，知道手机号即可改密 | `accounts/views.py:138` |
| P0-3 | **P0** | 安全 | PDF API 路径 IDOR，可读取他人订单文件 | `customer_platform/views.py` ~1439 |
| P0-4 | **P0** | 安全 | 商户 RBAC 权限未在视图中执行 | `merchant_platform/views.py` 全局 |
| P1-1 | **P1** | 功能 | 红框坐标三套格式混用（像素/mm/PDF点） | `pdf_red_box.py`, `plate_batch.py`, `plate_pdf.py` |
| P1-2 | **P1** | 功能 | `layout_data` JSON 结构与详情页/生产 PDF 不一致 | `views.py` + `plate_pdf.py` |
| P1-3 | **P1** | 功能 | 双拼版体系并存（PlateLayout vs PlateBatch） | 多处 |
| P1-4 | **P1** | 功能 | 信用额度修复命令只统计 `paid` 状态 | `fix_credit_used.py` |
| P1-5 | **P1** | 功能 | 旧 product_name 无定价/版类映射 | `product_labels.py` vs `pricing_tiers.py` |
| P1-6 | **P1** | 安全 | SMS OTP 使用 LocMemCache，多 worker 失效 | `settings.py`, `sms.py` |
| P1-7 | **P1** | 安全 | Nginx 公开 `/media/` 目录 | `deploy/nginx.conf` |
| P1-8 | **P1** | 运维 | Gunicorn 以 root 用户运行 | `deploy/magnesium.service` |
| P1-9 | **P1** | 安全 | `.env` 含真实密钥，需确认是否泄露并轮换 | `.env` |
| P2-1 | **P2** | 架构 | `merchant_platform/views.py` 3634 行，高耦合 | `views.py` |
| P2-2 | **P2** | 架构 | `customer_platform/views.py` 1665 行 | `views.py` |
| P2-3 | **P2** | 功能 | `Order.transition_status` 无状态机校验 | `orders/models.py:193` |
| P2-4 | **P2** | 功能 | 批量下单信用支付跳过商户审核 | `customer_platform/views.py` ~445 |
| P2-5 | **P2** | 安全 | 上传文件仅校验扩展名 | 多处 upload 视图 |
| P2-6 | **P2** | 安全 | 模板 `\|safe` 存在 XSS 风险 | `order_detail.html` 等 |
| P2-7 | **P2** | 功能 | PDF 预检未接入下单/审核流程 | `pdf_preflight.py` |
| P2-8 | **P2** | 依赖 | `python-dotenv` 未写入 requirements.txt | `requirements.txt` |
| P2-9 | **P2** | 测试 | 零自动化测试 | 全部 `tests.py` |
| P3-1 | **P3** | 功能 | `pay_with_credit()` 定义但未使用 | `orders/models.py:207` |
| P3-2 | **P3** | 安全 | 登录无速率限制/CAPTCHA | `accounts/views.py` |
| P3-3 | **P3** | 安全 | GET 方式可触发登出 | `accounts/views.py:55` |
| P3-4 | **P3** | 文档 | 文档/脚本硬编码测试密码 | README, deploy 脚本 |
| P3-5 | **P3** | 配置 | Session 7 天无浏览器关闭失效 | `settings.py:233` |
| P3-6 | **P3** | 配置 | HSTS 未启用 | `settings.py` |

---

## 五、安全测评

**评分：6 / 10**（审查时 5/10，ddf39dd 后提升）

| 等级 | 数量 | 代表项 |
|------|------|--------|
| **Critical** | 4 | 无验证改密、PDF IDOR、RBAC 未执行、密钥暴露风险 |
| **High** | 8 | 公开 media、SMS 缓存、Gunicorn root、硬编码凭据 |
| **Medium** | 12 | 登录无速率限制、上传仅扩展名校验、XSS、7 天 session |
| **Low** | 6 | GET 登出、debug 模板处理器等 |

### 已有防护

- CSRF 中间件
- 生产 SECRET_KEY / ALLOWED_HOSTS 校验
- 租户 scoped 文件下载（正确使用的端点）
- OSS 签名 URL
- PDF 页数/像素上限

---

---

## 六、性能与稳定性

**评分：6.5 / 10**

| 项 | 现状 | 建议 |
|----|------|------|
| 大 PDF 处理 | ThreadPoolExecutor | 迁移 Celery + Redis |
| Gunicorn worker | 多 worker 无共享缓存 | 4-5 worker + Redis |
| OSS 大文件 | 已优化单文件上传 | 监控失败率 |
| 拼版预览 | OSS 路径下可能空白 | 统一 OSS 临时文件 |

---

## 七、测试覆盖说明

### 自动化测试（71 个）

本地双击 **run_tests.bat** 即可运行，使用 SQLite 内存库，不影响生产数据。

```powershell
$env:DJANGO_SETTINGS_MODULE = "magnesium_order_platform.settings_test"
python manage.py test apps.orders.tests_delivery_fee apps.orders.tests_models apps.orders.tests_kuaidi100 apps.accounts.tests
```

| 测试文件 | 数量 | 覆盖范围 |
|----------|------|----------|
| `tests_delivery_fee.py` | 21 | 运费计算 |
| `tests_models.py` | 17 | 订单模型、信用 |
| `tests_kuaidi100.py` | 12 | 快递查询 |
| `accounts/tests.py` | 21 | 注册、登录、角色 |
| **合计** | **71** | 底层逻辑，无 UI/E2E |

### 需手工测试

下单、大文件上传、效果图/3D、信用、审核、拼版、看板、短信、权限

---

## 八、功能完成度（审查原表）

| 模块 | 完成度 | 备注 |
|------|--------|------|
| 登录/注册/角色分流 | ✅ 90% | 忘记密码有严重漏洞 |
| 客户下单 + PDF 预览 | ✅ 85% | 红框坐标、多框计价仍有边界问题 |
| 商户订单审核 | ✅ 80% | RBAC 未落地 |
| **跨订单拼版** | ❌ 40% | `create_plate_batch` 损坏 |
| 生产看板 / SLA | ✅ 75% | 基本可用 |
| 对账 / 信用额度 | ⚠️ 70% | 统计与修复命令有 bug |
| 3D 预览 / 版类效果 | ✅ 80% | 受 IDOR 影响面扩大 |
| 数据分析 | ✅ 75% | 旧 product_name 统计标签不准 |
| 自动化测试 | ❌ 0% | 无 |

---

---

## 九、改进路线图

### 第一阶段（1–3 天）— 止血 P0

| 顺序 | 任务 | 优先级 |
|------|------|--------|
| 1 | 修复 `create_plate_batch`，使拼版可用 | P0-1 |
| 2 | 忘记密码加 SMS OTP | P0-2 |
| 3 | PDF API 路径归属校验 | P0-3 |
| 4 | 部署 `product_labels` 中文名修复 | 已完成代码，待部署 |
| 5 | 确认并轮换泄露密钥 | P1-9 |

### 第二阶段（1–2 周）— 稳定 P1

| 顺序 | 任务 | 优先级 |
|------|------|--------|
| 6 | 引入 Redis 做 SMS/限流缓存 | P1-6 |
| 7 | RBAC 装饰器 + 关键视图强制执行 | P0-4 |
| 8 | 统一 red_box_data 格式 | P1-1 |
| 9 | Gunicorn 改为非 root 用户 | P1-8 |
| 10 | Nginx `/media/` 鉴权或仅 OSS 签名 | P1-7 |
| 11 | 修复信用额度统计 | P1-4 |

### 第三阶段（2–4 周）— 重构 P2

| 顺序 | 任务 | 优先级 |
|------|------|--------|
| 12 | 拆分 merchant_platform/views.py | P2-1 |
| 13 | 合并 PlateLayout → PlateBatch | P1-3 |
| 14 | Order 状态机校验 | P2-3 |
| 15 | 核心路径单元测试 | P2-9 |
| 16 | 旧 product_name 数据迁移 + 定价映射 | P1-5 |

---

### 生产环境额外项（e38f741 后）

1. 修复 OSS 拼版预览路径（C-01~C-05）
2. 上传任务迁移 Celery
3. 补充 E2E / 集成测试

---

## 十一、历史评分（审查时）

| 维度 | 评分 | 说明 |
|------|------|------|
| **业务完整度** | 7/10 | 下单→生产→对账链路齐全，拼版是明显短板 |
| **代码可维护性** | 4/10 | 巨型 view、双拼版体系、零测试 |
| **安全性** | 5/10 | 生产 settings 较好，auth/RBAC/IDOR 有硬伤 |
| **运维成熟度** | 7/10 | 部署文档、systemd、OSS 已就绪 |
| **生产可用性** | 6/10 | 下单/审核/看板可用；手动拼版不可用 |

### 结论

业务功能丰富、已具备生产部署能力，但在**拼版核心路径、安全关键项、代码结构**上存在明显技术债。建议按 P0 → P1 → P2 顺序推进，优先修复拼版与账号安全。

---

---

## 十、上线检查清单

```bash
git pull gitee master
python manage.py migrate
sudo systemctl restart magnesium
# 或
sudo bash deploy/update.sh
```

### 部署后手工验证

- [ ] 客户/商户登录正常
- [ ] 大 PDF 上传与异步轮询完成
- [ ] 拼版预览图有内容（非空白）
- [ ] 信用额度扣款正确
- [ ] 本地运行 `run_tests.bat`，71 个测试全部通过

---

## 附录：重新生成

若 WPS 打开中文显示为问号，请选 UTF-8 编码，或执行：

```bash
python scripts/build_system_evaluation.py
```

---

*本报告基于 Gitee master @ e38f741 静态审查与本地测试。详细问题见 [PROJECT_REVIEW.md](./PROJECT_REVIEW.md)；自动化测试见 [run_tests.bat](./run_tests.bat)。*