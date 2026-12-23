---
name: generate-videos
description: 为蜂桥 AI（BeeBridge）的 MiniMax-H3 编写带时间轴的提示词和分镜。缺少画面素材时先生成分镜图，多段视频复用角色和场景参考。支持参考图、首尾帧、跨镜头接帧、指定镜号重做、续查下载和原声拼片。
---

# 用蜂桥 MiniMax-H3 生成视频

用户只要提示词或文字分镜时交付文本，只要分镜图时交付图片。用户要成片时，先准备画面素材，再运行随附脚本，交付下载成功的 MP4 路径。沿用已定稿的提示词、对白和镜号。多角色对白、镜头衔接和可导入的剧本格式见[短剧分镜写法](references/short-drama.md)。

## 先准备画面素材

查看用户提供的视频、照片、定妆图、分镜图，以及本片工作目录已有的素材。视频用 FFmpeg 等工具抽取能看清人物或场景的帧作为图片输入，多格分镜按镜号拆成单幅。已有素材按用户指定的用途复用，只补缺少的画面。

要成片而只有文字时，先调用图像生成工具（Codex 中优先使用内置生图）实际生成分镜图，再提交视频。单段通常一张就够。多段先按镜号准备这一批会用到的图。

1. 先画一张能看清主要人物和场地的画面，定下脸、发型、服装、关键道具和空间布局。第一镜的分镜图就可以作这份参考。人物或场地太多时，按需单独保存定妆图和场景图。
2. 生成同场下一镜时，把共用的参考图作为**图片输入**，按新镜号调整机位、站位和起始动作。角色换景时沿用角色参考，改用新场景的布置。每镜按成片的画幅和风格输出单幅画面，镜号放在文件名里。
3. 将成图保存到本片工作目录的 `storyboards/`，逐镜打开对照角色外观、场景和动作。出现偏差时用原参考图修正该镜，再提交这一批视频。重做视频时复用这些文件。

独立镜头需要从分镜构图起拍时，传该镜的 `first_frame`。人物稍后才入画，或只需固定外观和环境时，把对应的角色、场景图传入 `reference_images`，在提示词中逐张说明用途。同一动作跨片延续时，用 `continue_from` 接上一段的实际末帧。预检时逐镜核对素材角色或等待上游末帧的提示。计划用图的镜头若只有 `text`，补上图片再提交。

用户明确要求跳过分镜图、直接纯文字生成时按其要求执行。若当前环境无法生成或取得图片，且没有可用素材，说明缺少哪一镜的图，让用户选择补图或纯文字直出。

## 编写视频提示词

从创意、剧本或图片起草时，每个生成段写一份完整提示词。把方括号换成本段的具体画面和声音。生成时将成稿原样传给 `generate --prompt`，或放进分镜 Markdown 对应镜号的 `text` 代码块。

```text
制作一个 [时长] 秒的 [视频类型] 视频，画幅 [画幅]。

主体：[主要角色、物体或生物。写出能辨认它的特征，如服装、轮廓、材质和比例。有参考图时说明哪张图对应哪个主体。]
场景：[地点、时间、光从哪里来，以及现场的氛围。]

时间轴：
0:00-0:03 - [起始构图，主体的第一个动作，摄影机从哪里拍。]
0:03-0:07 - [动作如何继续，与谁或什么互动，摄影机怎样跟随。]
0:07-0:12 - [转折、揭示或表情变化，哪个景别能看清它。]
0:12-0:15 - [动作如何收住，最后一帧留住什么。]

摄影机：[选择适合动作的机位、景别和运镜，例如固定低机位，或从双人中景推到手部特写。]
声音：[有对白或旁白时写明说话人、原句和时段。按需写配乐节奏、环境声或某个动作落下时的音效。]
风格：[指定视觉风格与质感，例如写实街拍、90 年代情景喜剧、高级 3D 动画或电影感科幻。]
硬性约束：保持主体身份、服装、比例和风格一致，人物和物体不变形。动作自然，互动时接触与受力真实。除非特别指定，不添加文字、字幕或用户界面。切镜时不重复构图。
```

四段时间码是 15 秒的示例。按实际动作分拍，从本段 `0:00` 连续写到命令的 `--duration` 或清单中该镜的 `duration`。短片可以只拍一个动作的起落。固定机位或一镜到底时，用画内动作推进。

画幅和声音要与生成参数一致。给了首帧或尾帧时，画幅写「跟随输入图」，让开场或最后一帧接上指定画面。用户要静音时，声音栏写「全程静音」，并使用 `--silent` 或在清单设置 `"generate_audio": false`。

## 生成一个镜头

用 Python 3.9+ 运行本目录的 `scripts/h3.py`，仅依赖标准库。在线调用从调用者环境读取 `BEEBRIDGE_API_KEY`，使用有权调用 `MiniMax-H3` 的蜂桥 Key。若缺少 Key，请用户在运行环境中设置。API 域名为 `https://api.beeaicloud.com`。蜂桥本地算力分组名为 `minimax-local`。[蜂桥接入说明](https://beeaicloud.com/blog/posts/minimax-h3-local-video/)

将 `skill` 换成本 SKILL.md 所在目录的绝对路径。本例先生成一张能看清电车外形和街角弯轨的横幅分镜图，保存为 `$run/storyboards/tram-corner.png`。开场时电车还在画外，所以用这张图固定车型与场景。[5 秒电车提示词](references/tram-5s.txt)

```sh
skill="/path/to/generate-videos"
h3="$skill/scripts/h3.py"
run="$PWD/videos/tram"
python3 "$h3" generate "$run" \
  --reference-image "$run/storyboards/tram-corner.png" \
  --prompt "$(cat "$skill/references/tram-5s.txt")
图一用于电车外形和弯轨布局，入画时机按时间轴。" \
  --duration 5 --ratio 16:9 --resolution 768P
```

`generate` 提交一个镜头，保存任务号，轮询并下载到 `$run/clips/01-v1.mp4`。默认 5 秒、16:9、768P、有声。时长支持 4–15 整数秒。分辨率按蜂桥公布的计费档位提供 768P 和 2K。用 `--silent` 关闭原声，`--dry-run` 可离线查看实际参数和素材角色。

| 想要的画面 | 传给 `generate` 的参数 |
| --- | --- |
| 共享人物、产品或场景外观 | 每张图传一次 `--reference-image`，最多 9 张。提示词按顺序说明每张图的用途 |
| 从分镜图或指定画面开始或结束 | 传 `--first-frame`、`--last-frame` 中的一项或两项。实际画幅跟随输入图，发送 `adaptive` |
| 用户要求纯文字直出 | `--prompt '…'` 加具体画幅，可选 21:9、16:9、4:3、1:1、3:4、9:16 |

同一镜头在参考图与首尾帧中选一种模式。图片接受本地路径或 HTTPS 链接。命令行相对路径从当前目录解析。支持 JPG、PNG、WebP、HEIC、HEIF，单图上限 30 MB，宽高各 256–5760 像素，宽高比 0.4–2.5。较大的图片组合可直接使用用户提供的 HTTPS 图片链接。[H3 输入规格](https://platform.minimax.io/docs/api-reference/video-generation-v2-create)

## 续查原任务

原生接口 `POST /v2/video_generation` 返回 `task_id`，`GET /v2/query/video_generation/{task_id}` 返回 `task.status`。状态为 `succeeded` 后，脚本通过蜂桥的 `GET /v1/videos/{task_id}/content` 下载，经校验后才写入最终文件。有 ffprobe 时还会检查视频轨和时长。

```sh
python3 "$h3" collect "$run" --wait 60
```

`generate` 默认最多等待 30 分钟的轮询窗口。`collect` 默认查询一次。若提示可续查并返回 2，继续在原目录执行 `collect`。任务失败或取消时，报告镜号、任务 ID 和接口返回的原因。创建响应丢失时，本地记录会阻止相同镜头再次提交。到蜂桥控制台的任务记录核实对应任务号后，可运行以下命令关联原任务。

```sh
python3 "$h3" collect "$run" --shots 01 --task-id 'task_已核实的任务号' --wait 60
```

若已核实原请求没有创建任务，用户仍要生成时，可在清单里给该镜头一个新 `take`，再按下面的分镜流程提交。

## 按分镜生成和剪辑

`prepare` 接受单段 UTF-8 TXT 或分镜 Markdown。Markdown 每镜用 `## 01｜标题` 开头，提示词放在 `text` 围栏代码块。标题与代码块之间可单独写一行 `接帧自 04`，导入时会保存为 `"continue_from": "04"`。生成的 `shots.json` 按清单顺序剪辑。工作目录还保存 `jobs.sqlite3` 和 `clips/`，续做时使用原目录。

独立镜头已备好起始分镜图时，用 `prepare --use-storyboards` 导入。每个独立镜号对应一张同名图片，如 `storyboards/01.png`、`storyboards/02.jpg`。缺图、文件为空或同号有多张时会报告镜号。标了「接帧自」的镜头沿用上游末帧。混用定妆参考、用户指定帧或只补个别镜头时，可直接在 `shots.json` 给相应镜号填写 `reference_images` 或 `first_frame`。

提交多镜前，逐个决定动作在哪里切。需要接同一只手、同一张纸或同一运动时，在下游镜头条目填 `continue_from`，值为清单中排在前面的镜号。脚本从该镜头当前 `take` 的原片提取最后一帧，作为下游请求的 `first_frame`。查看上游末尾后，用实际画面写下一拍的动作。若要从稍早一帧起拍，可手选该帧并显式填写 `first_frame`。换景或反应镜头可独立提交，用定妆图绑定角色，用视线、动作方向或环境声接过切点。[提示词与示例](references/short-drama.md#镜头间的接法)

```sh
episode="$PWD/videos/episode-01"
# 01 和 02 的起始图已保存，03 的 Markdown 标题下写有「接帧自 02」。
python3 "$h3" prepare "$PWD/分镜.md" "$episode" --use-storyboards --duration 15 --ratio 9:16
python3 "$h3" submit "$episode" --shots 01-03 --dry-run
python3 "$h3" submit "$episode" --shots 01-02
python3 "$h3" collect "$episode" --shots 01-02 --wait 60
# 02 下载完成后，03 的预检应显示 first_frame 和 02 的版本。
python3 "$h3" submit "$episode" --shots 03 --dry-run
python3 "$h3" submit "$episode" --shots 03
python3 "$h3" collect "$episode" --shots 03 --wait 60
```

预检会列出每个依赖的镜号、版本和就绪状态。`continue_from` 与手填的 `first_frame`、定妆 `reference_images` 互斥，可搭配指定的 `last_frame`。混合提交时，脚本会提交所选的就绪镜头，报告等待中的镜头并返回 2。先 `collect` 已经提交的镜号，原片到齐再 `submit` 余下镜号。接帧取图需要 FFmpeg。

`prepare` 的分镜默认值为 15 秒、9:16、768P、有声。可在清单中逐镜编辑 `duration`、`ratio`、`resolution`、`generate_audio`，以及 `first_frame`、`last_frame` 或 `reference_images` 数组。清单中的相对素材路径以清单目录为准。用户指定镜号时，提交、下载和拼接都使用同一选择，支持 `01-03,08`。省略 `--shots` 会处理全清单。

同一镜号和 `take` 复用已有提交。用户要求重做时，在清单中只增加目标镜头的 `take`，对该镜头重新 `submit` 和 `collect`。例如第 2 镜的第二版保存为 `clips/02-v2.mp4`，第一版仍可选用。

用户要求拼接时，等所选镜头下载完毕，再用 `join` 生成成片。

```sh
python3 "$h3" join "$episode" --shots 01-03 --check-audio --output "$episode/成片.mp4"
```

拼片需要 FFmpeg 和 ffprobe。输出采用首段尺寸、等比缩放、24 fps 和 H.264。有声镜头沿用原声，混剪时给静音镜头补静音，全程静音则仅输出视频轨。

`--check-audio` 列出所选原片每个切点前后各 350 毫秒的 RMS 电平。按时间回听明显落差，区分戏剧性停顿与厅堂底声突然消失。后者可让同场的环境声或上一镜的拟音余响跨过切点，保留原对白的字头、字尾及口型。该选项只做测量。
