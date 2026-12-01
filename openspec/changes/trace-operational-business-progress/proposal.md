# 系统运行中心增量提案

## Why

现有运行总览和服务状态可以看到进程及部分异常。值守时需要从一条异常判断业务实际处理到哪一步，以及应进入哪里查原因。

## What Changes

先接入盘后归档与苏冰共享 Paper 两类已有业务水位；区分进程存活、预期推进时间、最后成功点和来源不可用。其余任务可沿同一展示方式逐项接入。

## Impact

组件版本线为 `system-operations-center/vX.Y.Z`。本提案在现行合同上增加验收场景。详见[设计与交接边界](design.md)、[增量要求](specs/system-operations-center/spec.md)和[八中心归属复核](../../center-designs.md)。
