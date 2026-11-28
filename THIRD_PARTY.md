# 第三方来源

- 本仓库中的第一方代码、工程文档、合成夹具与图表使用 [Apache License 2.0](LICENSE)。
- 可选推理模型为 NVIDIA 对 Qwen3-8B 的 NVFP4 量化发布，检查点 revision 为 `ccd10a893cbca613259517c3efe08e151ddf2b8e`。使用者直接从发布方下载并遵守模型条款。[NVIDIA 固定版本](https://huggingface.co/nvidia/Qwen3-8B-NVFP4/tree/ccd10a893cbca613259517c3efe08e151ddf2b8e) · [Qwen 基础模型](https://huggingface.co/Qwen/Qwen3-8B)
- 可选 GPU 服务使用 vLLM 0.18.0 官方 Linux x86-64 镜像。权重与镜像留在使用者的本地模型目录和容器存储，各自适用发布方的许可。[vLLM 源码](https://github.com/vllm-project/vllm/tree/v0.18.0) · [ModelOpt 支持](https://docs.vllm.ai/en/v0.18.0/features/quantization/modelopt/)
- 数据图由 Matplotlib 绘制，仓库内提供复现程序。[Matplotlib](https://matplotlib.org/)
