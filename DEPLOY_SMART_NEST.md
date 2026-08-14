# 智能拼版在线版 — 部署说明（宝塔面板）

> 分支：`feature/smart-layout-online`（已推送 Gitee）
> 基线：gitee/master `5ef2102`
> 日期：2026-08-14

---

## 一、本次更新内容

1. **商家后台「智能拼版小工具」从占位页变为在线工具**
   （`/merchant/tools/layout/`）：上传带红框 PDF → 红框识别（进度条）→
   拼版清单（数量/厚度/材质/备注可改）→ 四板对比 + 推荐 → 画布微调 →
   导出生产 PDF + 师傅确认图（逐件像素校验，内容不丢失/不新增/尺寸不变）。
2. **板材规格更新为**：610×914 / 762×1016 / 600×1000 / 500×1000 mm。
3. **导出自动落库**：每个板页生成一条「拼版批次」（拼版批次列表可见），
   按文件名自动关联订单（`客户缩写-YYYYMMDD-NNN`）与工厂（文件名首段为
   广州/南通/佛山/上海）；关联不到的件记录来源文件名，不阻断导出。
4. **工厂工作台新增「拼版批次」页签**：工厂员工看确认图（可放大）+
   下载生产 PDF；仅能看自己权限内工厂的批次；未指派工厂的批次仅总管理员可见。

## 二、改动文件清单（评估影响面用）

| 类别 | 文件 |
|------|------|
| 新增 | `utils/red_frame_detect.py`、`utils/smart_nesting.py`、`utils/smart_nest_export.py`、`utils/smart_nest_batch.py`、`apps/merchant_platform/views_smart_nest.py` |
| 修改 | `apps/merchant_platform/urls.py`（新增 5 条 API 路由）、`templates/merchant/layout_tool.html`（占位页→在线工具）、`apps/merchant_platform/views.py`（工厂工作台 batches 页签 + 批次详情页兼容无订单件）、`templates/merchant/factory_workbench.html`（新页签）、`apps/orders/models.py`（PlateBatchItem 订单字段可空 + source_filename）、`requirements.txt`（+pikepdf） |
| 数据库 | migration `orders.0050_platebatchitem_source_filename_and_more`（PlateBatchItem 加字段、两个外键改可空；**不改历史数据**） |
| 自测脚本 | `selftest_smart_nest.py`、`selftest_factory_workbench.py`（可选运行） |

## 三、部署步骤（宝塔终端执行）

项目目录以 `/www/wwwroot/zhibanhome` 为例；虚拟环境路径以宝塔「Python 项目 →
设置 → 模块」里显示为准，下面用 `venv` 代指。

```bash
# 1. 进入项目目录
cd /www/wwwroot/zhibanhome

# 2. 拉取分支
git fetch gitee
git checkout feature/smart-layout-online
git pull gitee feature/smart-layout-online

# 3. 安装新依赖（仅新增 pikepdf 一个）
venv/bin/pip install -r requirements.txt

# 4. 执行数据库迁移（仅 orders.0050，秒级完成）
venv/bin/python manage.py migrate orders

# 5. 检查无报错
venv/bin/python manage.py check

# 6. 重启项目：宝塔面板 → Python项目 → zhibanhome → 重启
#    （或终端：先找到 gunicorn 进程再重启，以宝塔实际管理方式为准）
```

## 四、部署后验证

1. 商家后台 → 智能拼版小工具：页面应出现「① 导入 PDF」拖拽区（不再是"工具开发中"）。
2. 上传一个带红框的 PDF，确认识别进度条出现、清单有件。
3. 点「③ 开始拼版」→ 出现四种板材卡片与推荐；点「⑤ 导出」→
   日志区出现下载链接和「已生成拼版批次」。
4. 工厂工作台（任一工厂）→ 「拼版批次」页签，能看到刚导出的批次，
   确认图可点开放大，生产 PDF 可下载。

## 五、回滚步骤（重要）

### 5.1 快速回滚（推荐，保留新数据）

代码退回 master，但**不回退数据库**。0050 迁移只是"加字段 + 外键可空"，
旧代码在带新字段的库上完全能跑（旧代码不用这两处），新老代码共用数据库无冲突：

```bash
cd /www/wwwroot/zhibanhome
git checkout master          # 或上一版具体提交号
# 无需 pip 操作（pikepdf 多装了不影响旧代码）
# 宝塔面板 → Python项目 → zhibanhome → 重启
```

回滚后：智能拼版入口恢复"工具开发中"占位页；**已生成的拼版批次、
确认图、生产 PDF 全部保留**，拼版批次列表和工厂工作台不再显示新页签，
但数据都在数据库和 media 目录里，随时可切回分支恢复。

### 5.2 彻底回滚（连数据库一起回退，一般不需要）

⚠️ 会删除已生成批次的 `source_filename` 信息（订单/文件本体不受影响）：

```bash
cd /www/wwwroot/zhibanhome
venv/bin/python manage.py migrate orders 0049   # 回退 0050
git checkout master
# 宝塔面板 → Python项目 → zhibanhome → 重启
```

### 5.3 回滚后重新上线

```bash
cd /www/wwwroot/zhibanhome
git checkout feature/smart-layout-online
venv/bin/python manage.py migrate orders        # 若执行过 5.2 才需要
# 宝塔重启
```

## 六、运维注意事项

- **磁盘空间**：上传的源 PDF 与导出产物存于 `media/smart_nest/`
  （uploads / output / jobs 三个子目录）。建议每周清理 7 天前的
  uploads 与 jobs；output 里的文件在批次落库后已复制到
  `media/plate_layouts/`，也可一并定期清理。
- **大文件上传**：平台已配置 200MB 上限（与 Nginx
  `client_max_body_size` 一致），上传大 PDF 无需额外调整。
- **识别是 CPU 密集型**：识别在后台线程执行，不占请求；多人同时识别
  大文件时服务器 CPU 会升高，属正常现象。
- **自测（可选）**：部署后想跑一遍端到端验证，可用测试配置执行
  `venv/bin/python selftest_smart_nest.py`（自动使用 SQLite 内存库 +
  test_media 目录，**不会碰生产数据库**）。

## 七、已知说明

- 分支开发机上的 `apps.merchant_platform` 测试套件报错为
  Python 3.14 与 Django 4.2 的兼容问题（该 venv 仅用于自测）；
  平台目标运行环境为 Python 3.8–3.12，不受影响。
- 合并回 master 可在 Gitee 上直接发起 Pull Request：
  https://gitee.com/carol0313/zhibanhome/pull/new/carol0313:feature/smart-layout-online...carol0313:master
