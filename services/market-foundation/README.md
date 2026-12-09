# Market Foundation 独立环境

从专用、干净且未绑定正式服务的 checkout 运行

```bash
bash services/market-foundation/build-candidate.sh "$(git rev-parse HEAD)"
```

需要本机 Python 3.13 和 uv。脚本核对提交及现役服务绑定，在该 checkout 创建
`services/market-foundation/.venv`，并用独立锁和制品哈希安装依赖。可通过
`UV_CACHE_DIR` 指定 uv 缓存。构建要求虚拟环境目录尚不存在，构建中断后使用新的干净 checkout 复跑。

盘后 Plus 入口依赖当前源码的 Quant Core。构建从同一提交生成非 editable wheel
并比对 `core-wheel.sha256`，避免使用同版本号但缺少模块的旧制品。更新 Quant Core
消费源码时，按既有固定构建时间重建 wheel 并更新 Market 的消费哈希。

成功时输出提交、依赖锁与 headless wheel 清单的摘要，以及可加载的服务入口。检查器禁用
dotenv 与网络连接，仅加载代码和初始化本地 EventEngine。现役进程的交接按
[部署合同](../../deploy/README.md)执行。完整的隔离回放与自然业务验收见
[实施清单](../../openspec/changes/isolate-market-foundation-runtime/tasks.md)。
