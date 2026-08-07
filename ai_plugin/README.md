# 闪电拼版 — Adobe Illustrator CEP 插件（MVP）

离线拼版插件：一次导入 → 自动排料 → 微调/锁定 → 生成红字引线标注 → 导出生产 PDF。

对齐文档：`docs/MVP冻结稿_闪电拼版AI插件.md`

## 环境

- Windows
- Adobe Illustrator 2020–2025（CEP / ILST 24+）
- 内测免授权

## 安装

1. 双击运行 `ai_plugin/install_windows.bat`
2. 脚本会：
   - 将本目录联接（或复制）到 `%APPDATA%\Adobe\CEP\extensions\com.zhibanhome.shandian.nest`
   - 写入注册表 `PlayerDebugMode=1`（CSXS 8–11）
3. **完全退出并重启 Illustrator**
4. 菜单：**窗口 → 扩展 → 闪电拼版**

卸载：删除上述 extensions 目录中的文件夹即可。

## 主路径

1. **新建拼版画板** — 选板材、填批次前缀（如 `广州-0807002`）、阴/阳、厚度  
2. **导入文件夹** — 一次进齐 PDF/AI/EPS；自动尝试从文件夹名解析批次与阴阳  
3. **自动排料** — MaxRects；可勾选允许旋转；列表中勾「锁」后重排不移动  
4. 在画板内按需拖拽微调  
5. **生成标注** — 位置序编号 + 红虚线引线（方案 A）  
6. **冲突检测** → **导出生产文件** — PDF + AI + CSV 清单；辅助层红外框不导出  

## 目录结构

```
shandian_nest/
  CSXS/manifest.xml
  index.html
  css/panel.css
  js/CSInterface.js   # CEP 桥
  js/rules.js         # 板材/间距
  js/maxrects.js      # MaxRects BSSF
  js/packer.js        # 多板/标注/冲突
  js/panel.js         # 面板逻辑
  jsx/host.jsx        # Illustrator 宿主脚本
```

## 开发调试

- 改代码后刷新面板：焦点在面板按 `Ctrl+R`（需 PlayerDebugMode）
- 浏览器无法完整跑 JSX；可用 Node 跑算法自检：

```bash
node ai_plugin/shandian_nest/test/packer_smoke.js
```

## 已知限制（MVP）

- 件尺寸来自置入后外接框，不做红框识别（V1.1）
- 材质混拼仅警告，不自动分板
- 引线为虚线；若宿主不支持 dash 则退化为实线
- 与线上 `layout_data` 可对拍规则，不强制坐标一致
