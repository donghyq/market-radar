---
name: 闲时 Agent 可认领任务 (agent-ready)
about: 提交一个边界清晰、带自动验收标准的异步任务，供团队成员用快过期的闲置订阅额度认领完成
title: "[agent-ready] "
labels: agent-ready
assignees: ''
---

## 1. 任务目标（一两句话说清要改什么）
- 

## 2. 修改范围与禁区
- **允许修改的目录/文件**：
- **不要改动的部分**：
- **参考资料或上下文链接**：

## 3. 自动验收命令（Checks，必填）
> 只有跑通以下命令，Agent 才能提交 PR。
```bash
python3 -m unittest discover -s tests
python3 scripts/verify_ci.py --max-docs-kb 1500
```

## 4. 交付标准
- [ ] 上述验收命令全部通过
- [ ] 不引入未讨论的第三方重依赖，不提交个人缓存或密钥
- [ ] PR 描述中简述改动点与测试结果
