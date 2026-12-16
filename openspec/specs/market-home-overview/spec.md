# Market Home Overview Specification

## Purpose

首页使用独立的品种目录、行情与研究读取。旧日周策略摘要投影已退役，保留既有历史记录。

## Requirements

### Requirement: 首页不依赖旧的策略摘要

首页 SHALL 独立读取品种目录、运行状态、行情和研究数据。不得提供旧摘要构建、恢复服务或投影接口。

#### Scenario: 旧资产不存在

- **WHEN** 打开市场首页或切换板块
- **THEN** 页面无需旧资产就能请求目录和行情
- **AND** 不会触发策略回放、补算或服务启动
