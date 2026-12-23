# 节点与参数

所有节点属于 `H3cApp` 分类。节点标题、说明、输入标签和提示跟随 ComfyUI 的语言设置；
英文为默认语言，另提供简体中文翻译。下列节点 ID 对应工作流 JSON 中的节点类型。可选
`connection` 输入接受 `H3CAPP_CONNECTION`；省略时使用 README 所述默认设置。

自定义端口：`H3CAPP_CONNECTION`（Connection）、`H3CAPP_TEXT_ENCODER`（Text Encoder）、
`H3CAPP_LORA`（LoRA 栈）、`H3CAPP_REFERENCE`（有序参考素材）。

## 连接与目录

- **`H3cAppConnection` Connection**：输入 `base_url`、`token`、`token_file`、`timeout`
  （30 秒）、`poll_interval`（0.5 秒）、`connection_grace`（20 秒）、`image_transfer`
  （`auto`）。输出 `connection`、`config_json`。建议使用 token 文件或 `H3CAPP_TOKEN`，
  不要把 token 写进分享的工作流。`image_transfer` 只控制静帧图像：`auto` 在回环地址
  使用路径、在非回环地址且 H3cApp 允许上传时上传；`upload` 总是上传，不可用时明确
  报错；`path` 从不上传。上传适用于参考图、首尾帧以及参考集或自定义 clips 中的图片
  字段，音频、视频和 RefMod 仍按路径发送。插件会删除本次执行的上传，H3cApp 也会在
  24 小时后清理残留上传。
- **`H3cAppServerInfo` Server Info**：输出 `compatible`、`api_version`、`app_version`、
  `build`、`message`、`capabilities_json`、`status_json`。要求 API v4 或更新版本。
- **`H3cAppCatalog` Catalog**：输出 `models_json`、`loras_json`、`text_encoders_json`、
  `upscalers_json`、`refmods_json`、`image_models_json`。
- **`H3cAppSelectVideoModel` Select Video Model**：输入动态 `model`。输出 `model_id`、
  `response_json`。H3cApp 忙碌时不能切换；API v4 没有图像模型选择接口。
- **`H3cAppTextEncoder` Text Encoder**：输入 `encoder`（`standard` 或已就绪的其他编码器）。
  输出 `text_encoder`、`id`。
- **`H3cAppProject` Project**：`action` 为 `status`、`ensure`、`new`、`open`、`close`；
  另有 `name`、`directory`、`path`。输出 `project_json`、`open`、`name`、`path`、`message`。
  `ensure` 仅在没有打开项目时新建；`open` 接收 H3cApp 主机上的项目路径。

## 组件与参考素材

- **`H3cAppLora` LoRA**：输入动态 `lora_name`、`previous`、`use_saved_strength`（true）、
  `strength`（1.0）、`sampler`（`saved`/`auto`/`euler`/`renoise`）、`audio_shift`（-1）。
  输出 `loras`、`api_json`。通过 `previous` 连接并保持顺序。启用 `use_saved_strength`
  时只发送名称；非默认的 `strength`、`sampler`、`audio_shift` 会被 H3cApp 保存到该 LoRA
  条目。只需影响本次任务时，使用 Video Generate 顶层的 `sampler`、`audio_shift`。
  同一栈中重复的 LoRA 名称会被插件拒绝。Pika-H3-Flex 通过已安装 LoRA 列表选择。
- **`H3cAppImageReference` Image Reference**：输入 `image`（`IMAGE` 或 batch），输出
  `references`、`count`。每张图写成 8-bit RGB PNG。
- **`H3cAppVideoReference` Video Reference**：输入 `video`、`sound`（false），输出
  `references`。`sound=true` 会同时使用视频自带音频。
- **`H3cAppAudioReference` Audio Reference**：输入 `audio`，输出 `references`。单个
  波形写成 16-bit PCM WAV，波形 batch 大于 1 会报错。
- **`H3cAppRefModReference` RefMod Reference**：输入动态 `refmod`、`strength`（1.0，
  `(0,1]`）、`member`（-1 表示不发送）。输出 `references`、`path`。
- **`H3cAppCombineReferences` Combine References**：输入 `references_a` 到
  `references_d`，按顺序合并。输出 `references`、`summary`。
- **`H3cAppContinueVideoImport` Continue Video Import**：输入 `video`、`size_profile`
  （`video`/`current`/生成尺寸名，默认 `video`）、`carry_frames`（22/39/56）、
  `crop_x`/`crop_y`（0.5）、`timeout_seconds`（0）。输出 `continue_from`（STRING）、
  `info_json`。等待导入完成；H3cApp 没有该操作的取消接口。
- **`H3cAppRefModExtract` RefMod Extract**：从 `video`（VIDEO）、单张 `images` 或 2–32
  张 `images` batch 中二选一。输入 `name`（空）、`resolution_cap`（0）、`latent_frames`
  （16，1–362）、`max_seconds`（15，1–15）、`timeout_seconds`（0）。输出 `references`、
  `path`、`info_json`。`resolution_cap=0` 时由 H3cApp 决定（视频/单图为 1024，图像栈为
  512）；否则常用范围 320–4096。等新 RefMod 出现在目录后才返回。

## 生成

### `H3cAppVideoGenerate` Video Generate

输出 `video`（第一个结果）、`videos`（VIDEO 列表）、`paths_json`、`job_json`。
`prompt` 接收普通 `STRING` 并原样发送。没有打开项目时会新建 H3cApp 项目。
结果可以交给 SaveVideo、PreviewVideo、Get Video Components 或其他节点。

| 输入 | 默认 | 说明 |
|---|---|---|
| `prompt` | 必填 | 原始提示词；API 没有 Negative Prompt/CFG |
| `size_profile` | `square` | H3cApp 实际名称：`landscape-small`、`landscape-small-x2`、`landscapeNative`、`landscapeUpscaled`、`landscape-large`、`landscape-large-x2`、`square-small`、`square-small-x2`、`square`、`square-medium-x2`、`square-large`、`square-large-x2`、`portrait-small`、`portrait-small-x2`、`portraitNative`、`portraitUpscaled`、`portrait-large`、`portrait-large-x2`、`custom`。`square` 是 square-medium（512） |
| `width`,`height` | 512 | 仅 `custom`。非 x2：256–1344，步长 32；x2：最终输出边长 512–2688，步长 64 |
| `custom_x2` | false | 仅与 `custom` 连用，发送 `custom-WxH-x2` |
| `seconds` | 5 | 单次 1–15；`chained` 时 16–90（或 15）；由 H3cApp 校验 |
| `count` | 1 | 1–20；批量和分段规则由 H3cApp 校验 |
| `seed` | 空 | 空则由 H3cApp 选择；否则为 0 到 18446744073709551615 的十进制字符串 |
| `steps` | 20 | 2–40。Pika-H3-Flex、HyperFlow Flash 需要 6；部分 pi-H3 LoRA 需要 2 或 4 |
| `reuse` | 2 | 1–3；fast 模式或 Pika 可能要求 1 |
| `compute_mode` | `auto` | `auto` 省略；也可为 `attentionCache`、`resident`、`ssdStreaming` |
| `speed_mode` | `quality` | `quality`/`fast`/`fastest` |
| `dit_layers` | 50 | 35–50；Pika-H3-Flex 要求 50 |
| `dit_layer_order` | `hyperflow` | `hyperflow`/`h3tiny` |
| `fast_attention`,`sol_attention`,`codecopsd` | false | H3cApp 可选开关 |
| `sol_tau` | `0.5` | `0.5`/`1.0` |
| `frame_latents` | false | H3cApp 可选开关 |
| `text_encoder` | 省略 | 可选 H3cApp Text Encoder；省略时使用 `standard` |
| `loras` | 省略 | 有序 H3cApp LoRA 栈 |
| `first_frame`,`last_frame` | 省略 | 各一张图像；与 `references` 互斥 |
| `references` | 省略 | 图像、视频、音频或 RefMod 参考集合 |
| `continue_from` | 空 | Continue Video Import 返回的项目文件名 |
| `forced_audio` | 省略 | 用于口型同步的 AUDIO；`forced_audio_offset` 默认 0 秒 |
| `chained` | false | 分段/连接生成 |
| `chain_clip_seconds` | 7 | 5 或 7 |
| `clip_prompts_json` | 空 | 字符串 JSON 数组，发送为 `clip_prompts` |
| `clip_references_json` | 空 | 布尔 JSON 数组，发送为 `clip_references` |
| `clips_json` | 空 | 对象 JSON 数组，发送为 `clips` |
| `sampler` | `default` | `default` 省略；`auto`/`euler`/`renoise` 仅覆盖本次任务 |
| `audio_shift` | -1 | -1 省略；0 为 auto；否则 0–100，仅覆盖本次任务 |
| `timeout_seconds` | 0 | 0 表示一直等待；正数到期取消当前任务 |

参数越界或 JSON 非法时直接报错，不自动截断。模型和 LoRA 相关限制由 H3cApp 校验并
返回说明。

### `H3cAppImageGenerate` Image Generate

输出 `images`（`IMAGE` batch）、`paths_json`、`job_json`。

| 输入 | 默认 | 说明 |
|---|---|---|
| `prompt` | 必填 | 原始提示词 |
| `image_size` | `square-standard` | `landscape`/`square`/`portrait` × `standard`/`large`/`xl`，或 `custom` |
| `width`,`height` | 1024 | 仅 `custom`；256–4096，步长 32；发送为 `canvas-WxH` |
| `text_encoder` | 省略 | 可选 H3cApp 编码器 |
| `seed` | 空 | 空或十进制字符串 |
| `count` | 1 | 1–20；多张结果尺寸必须一致才能组成 batch |
| `references` | 省略 | 仅图像参考集合 |
| `reference_short_edge` | 1024 | 512–2048 |
| `reference_latents` | true | H3cApp 参考 latent 选项 |
| `codecopsd` | false | H3cApp 可选开关 |
| `timeout_seconds` | 0 | 与视频生成相同的等待和取消规则 |

图像生成不调用仅用于视频的校验接口，直接提交任务并显示 H3cApp 的错误或失败信息。
H3cApp 会为该请求处理临时项目。

## 后处理与任务

### `H3cAppVideoUpscale` Video Upscale

输入 `video`、`upscaler`、`scale`（2.0；1–8，步长 0.01）、`output_path`（空）、
`timeout_seconds`（0）。输出 `video`、`path`、`info_json`。

`upscaler` 来自 H3cApp 的可用引擎列表，不包含 `openH3`。`output_path` 为空时在
ComfyUI 临时目录创建新文件；不覆盖已有文件。H3cApp 一次只能执行一个视频放大；
中断或超时会调用放大取消接口。

### `H3cAppJobStatus` Job Status

输入 `job_id`（空则读取 `/api/status`）。输出 `state`、`progress_fraction`、`message`、
`job_json`、`status_json`。

### `H3cAppCancelJob` Cancel Job

输入精确的 `job_id`。输出 `accepted`、`response_json`、`message`。

`video` 和 `images` 可直接连接 ComfyUI 的保存、预览与处理节点；`videos` 是输出列表；
Continue Video Import 的 `continue_from` 是 Video Generate 的 STRING 输入。
