---
name: generate-videos
description: 使用蜂桥 AI（BeeBridge）的 MiniMax-H3 从文字、参考图或首尾帧生成有声或静音 MP4。适用于蜂桥 H3 单镜头生成、短剧分镜编写、指定镜号重做、续查下载和拼片。
---

# 用蜂桥 MiniMax-H3 生成视频

用户要提示词或分镜时，交付可直接使用的文本。用户要成片时，运行随附脚本，跟进到 MP4 下载成功，交付可打开的文件路径。沿用已定稿的提示词、对白和镜号。多角色对白、镜头衔接和可导入的剧本格式见[短剧分镜写法](references/short-drama.md)。

## 生成一个镜头

用 Python 3.9+ 运行本目录的 `scripts/h3.py`，仅依赖标准库。在线调用从调用者环境读取 `BEEBRIDGE_API_KEY`，使用有权调用 `MiniMax-H3` 的蜂桥 Key。若缺少 Key，请用户在运行环境中设置。API 域名为 `https://api.beeaicloud.com`。蜂桥本地算力分组名为 `minimax-local`。[蜂桥接入说明](https://beeaicloud.com/blog/posts/minimax-h3-local-video/)

将 `h3` 换成本 SKILL.md 旁脚本的绝对路径，在用户项目中为这段视频选一个工作目录。

```sh
h3="/path/to/generate-videos/scripts/h3.py"
run="$PWD/videos/tram"
python3 "$h3" generate "$run" \
  --prompt '固定低机位拍雨后的街角。先响一声车铃，半拍后黄色电车从左侧转入，车灯倒映在积水里。' \
  --duration 5 --ratio 16:9 --resolution 768P
```

`generate` 提交一个镜头，保存任务号，轮询并下载到 `$run/clips/01-v1.mp4`。默认 5 秒、16:9、768P、有声。时长支持 4–15 整数秒。分辨率按蜂桥公布的计费档位提供 768P 和 2K。用 `--silent` 关闭原声，`--dry-run` 可离线查看实际参数和素材角色。

| 想要的画面 | 传给 `generate` 的参数 |
| --- | --- |
| 纯文字短片 | `--prompt '…'` 加具体画幅，可选 21:9、16:9、4:3、1:1、3:4、9:16 |
| 产品或人物参考图 | 每张图传一次 `--reference-image`，最多 9 张。提示词按顺序说明每张图的用途 |
| 从指定画面开始或结束 | 传 `--first-frame`、`--last-frame` 中的一项或两项。实际画幅跟随输入图，发送 `adaptive` |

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

`prepare` 接受单段 UTF-8 TXT 或分镜 Markdown。Markdown 每镜用 `## 01｜标题` 开头，下一段为一个 `text` 围栏代码块。生成的 `shots.json` 按清单顺序剪辑。工作目录还保存 `jobs.sqlite3` 和 `clips/`，续做时使用原目录。

```sh
episode="$PWD/videos/episode-01"
python3 "$h3" prepare "$PWD/分镜.md" "$episode" --duration 8 --ratio 9:16
python3 "$h3" submit "$episode" --shots 01-02 --dry-run
python3 "$h3" submit "$episode" --shots 01-02
python3 "$h3" collect "$episode" --shots 01-02 --wait 60
```

`prepare` 的分镜默认值为 15 秒、9:16、768P、有声。可在清单中逐镜编辑 `duration`、`ratio`、`resolution`、`generate_audio`，以及 `first_frame`、`last_frame` 或 `reference_images` 数组。清单中的相对素材路径以清单目录为准。用户指定镜号时，提交、下载和拼接都使用同一选择，支持 `01-03,08`。省略 `--shots` 会处理全清单。

同一镜号和 `take` 复用已有提交。用户要求重做时，在清单中只增加目标镜头的 `take`，对该镜头重新 `submit` 和 `collect`。例如第 2 镜的第二版保存为 `clips/02-v2.mp4`，第一版仍可选用。

用户要求拼接时，等所选镜头下载完毕，再用 `join` 生成成片。

```sh
python3 "$h3" join "$episode" --shots 01-02 --output "$episode/成片.mp4"
```

拼片需要 FFmpeg 和 ffprobe。输出采用首段尺寸、等比缩放、24 fps 和 H.264。有声镜头沿用原声，混剪时给静音镜头补静音，全程静音则仅输出视频轨。
