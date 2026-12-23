# ComfyUI-H3cApp

将独立运行的 [H3cApp](https://github.com/JunzoKamahara/H3cApp) 接入 ComfyUI 的自定义节点。
H3cApp 负责模型加载、文本编码、推理和内存管理，本插件负责工作流中的参数传递、素材输入
和结果输出。

## 环境要求

- H3cApp 0.14.5（API v4），运行于 macOS 15 或更新版本的 Apple Silicon Mac。图像上传
  需要 H3cApp 0.14.5 或更新版本；旧版 0.14.4 可使用 path 模式。API 默认关闭。
- ComfyUI 0.42.0 或更高版本，并使用 V3 节点接口。
- Python 3.10 或更高版本。插件没有额外依赖需要安装。

节点只是 HTTP 客户端，不依赖本机 GPU 或模型文件，可以随 ComfyUI 运行在 Windows、
Linux 或 macOS 上，也可以连接另一台机器上的 H3cApp。Windows 上只需把连接地址指向
受支持 Mac 上运行的 H3cApp；仅限于 macOS 的是 H3cApp 后端本身。

## 安装

在 H3cApp 设置（⌥⌘,）中启用 **Use the API**，然后启动 H3cApp。它监听
`http://127.0.0.1:8420`，token 保存在
`~/Library/Application Support/H3cApp/api-token`。

```bash
cd <你的ComfyUI>/custom_nodes
git clone https://github.com/CoZooo/ComfyUI-H3cApp.git
```

重启 ComfyUI。更新时在插件目录执行 `git pull --ff-only`。
也可以在 ComfyUI Manager 中搜索 `ComfyUI-H3cApp` 安装。

模型、LoRA、文本编码器和放大器均在 H3cApp 中安装和授权，本仓库不会下载或修改模型
文件。模型由 H3cApp 保持加载并在任务间复用，插件本身不加载模型权重。

## 节点

全部节点位于 `H3cApp` 分类下。节点标题、说明、输入标签和提示跟随 ComfyUI 的语言
设置：英文为默认语言，另提供简体中文。所有节点的 `connection` 端口均可省略；省略时
使用下文所述的默认连接。

- **H3cApp Connection**：连接地址、token、token 文件、超时、断线宽限和图像传输方式。
- **H3cApp Server Info**：检查 API 兼容性，返回版本和状态。
- **H3cApp Catalog**：读取模型、LoRA、文本编码器、放大器、RefMod 和图像模型列表。
- **H3cApp Select Video Model**：在 H3cApp 空闲时切换视频模型。
- **H3cApp Text Encoder**：选择 H3cApp 中已安装的文本编码器。
- **H3cApp Project**：查看、新建、打开或关闭 H3cApp 项目。
- **H3cApp LoRA**：按顺序组合 LoRA。
- **H3cApp Image Reference / Video Reference / Audio Reference / RefMod Reference**：提供生成输入。
- **H3cApp Combine References**：按顺序合并最多四组参考素材。
- **H3cApp Continue Video Import**：将视频导入当前项目，用于后续续接生成。
- **H3cApp Video Generate**：文生视频、图生视频、参考素材、视频续接及 H3cApp 高级参数。
- **H3cApp Image Generate**：图像生成及带参考图的图像编辑。
- **H3cApp Video Upscale**：调用 H3cApp 的文件视频放大功能。
- **H3cApp RefMod Extract**：从视频或图像集提取 RefMod。
- **H3cApp Job Status / Cancel Job**：查询任务状态、按任务 ID 取消。

输入、输出、默认值和取值范围见[节点与参数参考](docs/NODES_zh-CN.md)或
[英文版](docs/NODES.md)。

## 示例

打开工作流前，将 `examples/assets/*` 复制到 ComfyUI 的 `input` 目录。

| 工作流 | 内容 |
|---|---|
| `01_text_to_video.json` | 文生视频并用 SaveVideo 保存 |
| `02_image_to_video.json` | 以图片作为首帧 |
| `03_advanced_parameters.json` | 自定义分辨率、时长和采样参数 |
| `04_lora_pika_flex.json` | 使用 Pika-H3-Flex LoRA |
| `05_image_and_video_references.json` | 图像和视频参考 |
| `06_video_and_upscale.json` | 生成后进行视频放大 |
| `07_mixed_comfyui_nodes.json` | 图像编辑及标准 ComfyUI 保存、预览节点 |
| `08_two_calls_and_continuation.json` | 同一工作流调用两次 H3cApp 并续接视频 |
| `09_bf16_quality_and_reuse.json` | 质量优先设置和标准文本编码器 |
| `10_refmod_extract_and_reference.json` | 提取 RefMod 并作为参考输入 |

`examples/api/` 是 ComfyUI 前端导出的 API Prompt 快照。动态选项（例如示例 04 的 LoRA
名称）必须与 H3cApp 中实际安装的组件一致。

## 连接配置

不连接 H3cApp Connection 节点时，从环境变量读取：

| 设置 | 默认值 |
|---|---|
| `H3CAPP_BASE_URL` | `http://127.0.0.1:8420` |
| `H3CAPP_TOKEN_FILE` | `~/Library/Application Support/H3cApp/api-token` |
| `H3CAPP_TOKEN` | 优先级在节点 token 之后、token 文件之前 |
| `H3CAPP_TEMP_DIR` | ComfyUI 临时目录 |
| `H3CAPP_IMAGE_TRANSFER` | `auto`（未连接 Connection 节点时生效） |

每次请求都会重新读取 token 文件。H3cApp 重启后生成的新 token 无需重启 ComfyUI
即可使用。建议使用 token 文件或环境变量，不要把 token 直接写进要分享的工作流。

在非 macOS 客户端上，填写远程 H3cApp 的地址及其 token（或复制来的 token 文件）。
需要先在 H3cApp 设置中允许其他设备访问。上表的默认 token 文件路径只适用于 H3cApp
与 ComfyUI 运行在同一台 Mac 上的情况。非回环连接使用 `image_transfer=auto` 时，
静态图像通过 H3cApp 0.14.5 的 API 上传；音频、视频和 RefMod 仍需要 Mac 能访问的
路径。H3cApp 的局域网 HTTP 不加密，只应在可信网络中使用，或改用 SSH 隧道。

动态下拉框由 ComfyUI 服务端的 `/h3capp/catalog/...` 路由提供，读取的是 ComfyUI
进程的环境变量，而不是工作流中某个 Connection 节点。连接非默认 H3cApp 实例时，
请设置环境变量并重启 ComfyUI；执行任务时仍使用节点实际连接的 Connection。

H3cApp 通常接收其主机上的文件路径，因此远程实例仍需要能访问输入的音频、视频、RefMod
及输出文件。对于静帧图像，H3cApp 0.14.5 提供了上传接口。Connection 节点的
`image_transfer` 设置三种方式：

- `auto`：本机回环地址发送路径；连接非回环地址且 H3cApp 报告上传可用时上传。
- `upload`：总是上传支持的静帧图像；接口不可用时明确报错。
- `path`：从不上传，发送 H3cApp 主机上的路径。

可上传的是图像参考、首帧/尾帧、`reference_paths` 中的图片条目，以及自定义 clips 中对应
的图片字段。音频、视频和 RefMod 仍按路径发送。H3cApp 会把上传图片规范化为 PNG。插件
会在本次执行结束、失败或取消后删除本次上传；删除未完成时 H3cApp 也会在 24 小时后
清理。

## 行为与限制

- Prompt 是普通 ComfyUI `STRING`，原样传给 H3cApp，文本编码也在 H3cApp 内完成。
- 插件使用 ComfyUI 的 `IMAGE`、`VIDEO`、`AUDIO`、`STRING` 和数值端口。H3cApp API
  没有 mask 输入，因此不提供 `MASK` 端口。
- H3cApp API v4 没有 Negative Prompt/CFG、通用视频到视频编辑、帧插值、视频格式
  转换或模型卸载接口。0.14.5 的上传接口只接受静帧图像；视频、音频和 RefMod 仍按
  路径传递，也没有通用张量传输。其他处理可以继续使用标准 ComfyUI 节点。
- 进度来自 H3cApp 为当前任务报告的实际进度。中断或超时会尽可能取消对应任务；
  `client_request_id` 用于找回丢失的提交响应，避免重复提交。
- 视频生成仅在当前没有打开项目时新建 H3cApp 项目。生成结果以标准 `VIDEO` 或
  `IMAGE` 输出，可交给 SaveVideo、PreviewVideo、SaveImage 等节点。
- 在 LoRA 节点中发送 `strength`、`sampler`、`audio_shift` 时，H3cApp 会把这些值
  保存到对应 LoRA 条目；默认只发送名称，不改变已保存设置。只影响单次任务的覆盖
  请使用 Video Generate 的顶层 `sampler`、`audio_shift`。
- H3cApp 一次只执行一个 GPU 任务。插件不另建队列，遇到 409 会直接报告。H3cApp
  没有卸载模型的 API，插件也不提供卸载节点。
- Video Upscale 不提供 `openH3`：H3cApp 的文件放大接口无法运行该引擎。可选引擎
  以 H3cApp 报告为可用者为准。
- 插件不转换、量化或覆盖模型文件。默认速度模式为 `quality`，默认文本编码器为
  `standard`，其他选项需要显式选择。

## 许可

MIT。H3cApp 和 ComfyUI 是独立项目，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
