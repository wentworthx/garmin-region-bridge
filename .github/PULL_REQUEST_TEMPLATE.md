## 变更说明

<!-- 说明改了什么、为什么改，以及影响范围。 -->

## 变更类型

- [ ] Bug fix
- [ ] New feature
- [ ] Refactor
- [ ] Documentation
- [ ] Build / CI / tooling
- [ ] Security hardening

## 测试方式

<!-- 写明运行的命令、手动验证步骤，或说明为什么无法测试。 -->

- [ ] `python -m compileall bridge`（或对改动文件做编译检查）
- [ ] `bash -n` 检查改动的 shell 脚本
- [ ] `cd app && npx tsc --noEmit`（App 改动）
- [ ] 手动 dry-run / 演示模式验证

## 安全与数据检查

- [ ] 未提交 token、`api-token`、Cookie、密码或 MFA 信息
- [ ] 未包含真实活动 ID/名称、GPS、心率/HRV/睡眠数值、设备序列号
- [ ] 未提交数据库、FIT、日志、报告、导出或备份
- [ ] 文档和截图已脱敏，没有本机绝对路径
- [ ] 如涉及安全默认值（监听地址、CORS、权限），已说明变化

## 关联 issue

<!-- 例如：Closes #123 -->
