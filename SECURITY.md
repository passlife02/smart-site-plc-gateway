# 安全策略

## 支持的版本

| 版本 | 安全更新 |
|---|---|
| 1.0.x | ✅ |
| < 1.0 | ❌ |

## 报告漏洞

**请不要通过公开 Issue 报告安全问题。**

请使用 GitHub 的 [私有漏洞报告](https://docs.github.com/zh/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability)
（仓库页面 → Security → Report a vulnerability），或直接联系维护者 @passlife02。

报告时请尽量包含：

- 受影响的版本 / 提交；
- 复现步骤或最小复现样例；
- 影响范围（例如：可导致任意文件写入、拒绝服务、凭据泄露）；
- 你希望的披露时间。

## 响应流程

| 阶段 | 目标时间 |
|---|---|
| 确认收到 | 3 个工作日内 |
| 初步评估与分级 | 7 个工作日内 |
| 修复或缓解方案 | 视严重程度，一般 30 天内 |
| 公开披露 | 修复发布后，与报告者协商 |

## 范围说明

- 本仓库只包含示例配置与代码，**不包含任何真实设备凭据、私钥或生产地址**。
- 示例中的地址使用 RFC 1918 私有段与 RFC 5737 文档专用段。
- 如果你在提交历史、截图或文档中发现疑似真实凭据，请立即按上述方式私下报告。

## 不在范围内

- 第三方依赖漏洞（本项目无第三方运行时依赖）；
- 社会工程学攻击；
- 需要物理接触设备的攻击场景。
