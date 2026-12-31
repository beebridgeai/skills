---
name: generate-videos
description: 用蜂桥 AI（BeeBridge）MiniMax-H3 生成视频，写时间轴提示词，设计短剧和漫剧的分镜、表演与运镜。支持生成分镜图、角色与场景参考、首尾帧接续、拼图审阅、按项目目录断点续做、指定镜号重做、续查下载、原声拼片和音画同步排查。
---

# 用蜂桥 MiniMax-H3 制作视频

只做用户要求的阶段。只要文本就交付文本，只要分镜图就停在分镜图。保留定稿、原话、镜号、已确认事项和等待条件。用户说先看、先确认或暂不生成时，在约定处停下。已有授权按原范围使用，续做不扩大授权。

## 先找项目，再行动

脚本路径相对本技能根目录，`RUN` 代表本片唯一项目目录，命令中替换成实际路径。用 Python 3.9+，Windows 可用 `py -3`。

- 新的视频或批量素材项目先运行 `python3 scripts/project.py note RUN --request "用户原始需求" --next "下一步"`。长需求用 `--request-file`。剧本、人物、分镜、用户决定、外部剪辑和字幕每完成一步就用 [note 保存变化](references/resume.md)。外部生图前先记镜号和预期路径，返回后立刻保存高清原件并登记，别等整片结束。
- 旧项目、跨会话、压缩后或异常中断先看 `PROGRESS.md` 的恢复事项，按[恢复流程](references/resume.md)运行 `python3 scripts/project.py resume RUN`。只在确实换到新会话时加一次 `--new-session`。无需旧聊天记录。
- 已有任务 ID 先按原镜号和版本 `collect`。缺回执先核实蜂桥记录。禁止用新目录、改 `take` 或重复创建解决超时。待确认事项用 `--waiting` 保留，获明确答复后才更新。脚本自动保存本地任务变化和审阅记录。

## 每次审阅都控制图片体积

遵循[预览、拼图和预算](references/quality-check.md)。生成、角色参考、接帧和交付只用高清原件。审阅先复用文字结论，再 `qa.py scan` 生成预览。多图按六格拼图看，单图默认 512 px，疑点先裁剪，再看 768 px 细节。工具已展示的图用 `qa.py view RUN 文件 --seen` 补记，不再打开。审完用 `qa.py mark` 登记，不能把制作预览当成已检查。

每次调用 `view_image` 前执行 `python3 scripts/qa.py view RUN 预览路径`，仅在 `allow=true` 时打开返回的单张文件。默认每次 1 MB，累计 30 MB 加强压缩，50 MB 优先文字，预计触及 70 MB 保存进度并提示换会话。这里只估算已登记的图片，无法测量客户端请求体或触发压缩。不要输出 Base64、视频二进制、整份 API 响应、完整日志或反复回显提示词。

## 按当前阶段选读

拍真人短剧、口播、舞蹈或写真人像时，从定妆到审片按[真人写实](references/photorealism.md)选择当前景别能看清的细节。写实 3D 按目标风格选用。动漫、插画和风格化角色沿用原画质感。

1. **创作**。按[分镜和素材准备](references/storyboard.md)确定每段动作。短剧另看[剧本拆镜](references/short-drama.md)，按需查[人物表演](references/character-performance.md)、[镜头语言](references/shot-language.md)或[剪辑节奏](references/editing-rhythm.md)。用[提示词模板](references/prompts.md)写连续时间轴。一个生成段 4–15 整数秒，可包含多镜或多拍。
2. **制图**。优先复用现有高清角色、场景和分镜原图。要成片且只有文字时，先用生图工具实际生成缺图，Codex 优先用内置生图。除非用户要求纯文字直出，否则无图且无法制图时请用户选择补图或纯文字。核对人物、服化道、空间和动作后再提交。
3. **生成和交付**。按[H3 单镜、分镜、续查和拼片命令](references/video-generation.md)先 `--dry-run` 核对图像角色、时长、接帧和原声。按授权范围提交。下载后用[视频抽帧及音画核对](references/quality-check.md#视频抽帧)检查原片，按需拼片、处理字幕、复查，交付 MP4 路径及检查范围。
