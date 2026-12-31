# 生成一个镜头

用 Python 3.9+ 运行技能根目录下的 `scripts/h3.py`，H3 调用仅依赖标准库。保留同目录的 `project.py`。在线调用从调用者环境读取 `BEEBRIDGE_API_KEY`，使用有权调用 `MiniMax-H3` 的蜂桥 Key。若缺少 Key，请用户在运行环境中设置。API 域名为 `https://api.beeaicloud.com`。蜂桥本地算力分组名为 `minimax-local`。[蜂桥接入说明](https://beeaicloud.com/blog/posts/minimax-h3-local-video/)

将 `skill` 换成本 SKILL.md 所在目录的绝对路径。本例假设横幅分镜图已保存为 `$run/storyboards/tram-corner.png`。开场时电车还在画外，所以用这张图固定车型与场景。[5 秒电车提示词](tram-5s.txt)

```sh
skill="/path/to/generate-videos"
h3="$skill/scripts/h3.py"
run="$PWD/videos/tram"
python3 "$h3" generate "$run" \
  --reference-image "$run/storyboards/tram-corner.png" \
  --prompt "$(cat "$skill/references/tram-5s.txt")
图一用于电车外形和弯轨布局，入画时机按时间轴。" \
  --duration 5 --ratio 16:9 --resolution 768P --dry-run
```

已有完整成稿可把上面的 `--prompt` 及其值换成 `--prompt-file "$run/prompts/01.txt"`。预检通过且在用户授权范围内，去掉 `--dry-run`。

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

`prepare` 接受单段 UTF-8 TXT 或分镜 Markdown。每个生成段用 `## 01｜标题` 开头，下面只放一个 `text` 围栏代码块。标题与代码块之间可单独写一行 `接帧自 04`，导入时会保存为 `"continue_from": "04"`。分镜表、导演说明及后期备注单独展示，保留现有的 `shots.json` 字段和剪辑顺序。工作目录还保存 `jobs.sqlite3` 和 `clips/`，续做时使用原目录。

独立镜头已备好起始分镜图时，用 `prepare --use-storyboards` 导入。每个独立镜号对应一张同名图片，如 `storyboards/01.png`、`storyboards/02.jpg`。缺图、文件为空或同号有多张时会报告镜号。标了「接帧自」的镜头沿用上游末帧。混用定妆参考、用户指定帧或只补个别镜头时，可直接在 `shots.json` 给相应镜号填写 `reference_images` 或 `first_frame`。

提交多段前，逐个决定动作在哪里切。需要从上一段的画面原位接拍时，在下游条目填 `continue_from`，值为清单中排在前面的镜号。脚本从该镜头当前 `take` 的原片提取最后一帧，作为下游请求的 `first_frame`。用[定点抽帧](quality-check.md)核对上游末尾后，用实际画面写下一拍的动作。若要从稍早一帧起拍，可手选该帧并显式填写 `first_frame`。换机位拍同一动作或切到人物反应时，按新构图独立起拍，接住上一镜的视线、动作方向和道具状态。[提示词与示例](short-drama.md#镜头间的接法)

```sh
episode="$run"  # 当前项目目录，沿用原路径
# 01 和 02 的起始图已保存，03 的 Markdown 标题下写有「接帧自 02」。
python3 "$h3" prepare "$PWD/分镜.md" "$episode" --use-storyboards --duration 15 --ratio 9:16
python3 "$h3" submit "$episode" --shots 01-03 --dry-run
# 确认授权、核对已有任务后，只提交未提交的镜号。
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

用户要求拼接时，等所选镜头下载完毕，按[原片检查](quality-check.md)核对后再用 `join` 生成成片。

```sh
python3 "$h3" join "$episode" --shots 01-03 --check-audio --output "$episode/成片.mp4"
```

拼片需要 FFmpeg 和 ffprobe。输出采用首段尺寸、等比缩放、24 fps 和 H.264。有声镜头沿用原声，混剪时给静音镜头补静音，全程静音则仅输出视频轨。
