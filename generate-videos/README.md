# generate-videos · 蜂桥 AI 视频生成

用蜂桥 AI 的 MiniMax-H3 把一段文字或一张照片生成带声音的 MP4。可以在 Codex 里描述想拍的画面，也可以直接运行 Python 脚本。单镜头默认 5 秒、横屏 16:9、768P。

## 获取蜂桥 API Key

已有能调用 `MiniMax-H3` 的蜂桥 Key，可以直接配置环境变量。首次使用按下面三步创建。

1. 登录蜂桥，进入控制台的 **API Key 管理**。新用户可以先注册账号。[打开 API Key 管理](https://beeaicloud.com/c-keys) · [注册蜂桥账号](https://beeaicloud.com/a-register)
2. 点击 **创建 API Key**，名称可填 `generate-videos`。要使用蜂桥本地算力，在 **计费分组** 选择 `minimax-local`。如果勾选了 **限制允许模型**，把 `MiniMax-H3` 加入允许列表。各分组的可用模型和价格见[蜂桥模型广场](https://beeaicloud.com/pricing?q=MiniMax-H3)。
3. 点击 **创建密钥**，创建成功后点 **查看密钥**，按页面提示完成验证，再点 **复制当前密钥**。脚本需要复制出来的完整 Key。

在 macOS 或 Linux 的 Bash / Zsh 终端执行第一行，粘贴 Key 并按回车，再执行第二行。输入时字符会隐藏，密钥不会出现在命令历史里。

```sh
read -rs BEEBRIDGE_API_KEY
export BEEBRIDGE_API_KEY
```

`BEEBRIDGE_API_KEY` 对当前终端及其启动的程序生效。使用 Codex CLI 时，从这个终端启动 `codex`。直接运行脚本时，也使用这个终端。

## 在 Codex 里生成

把本目录的 [SKILL.md](SKILL.md) 路径交给 Codex 即可使用。要在多个项目里通过 `$generate-videos` 调用，可以按[集合首页的步骤安装](../README.md#在-codex-中使用)，再打开新会话。

> 用 $generate-videos 生成一段 5 秒横屏有声视频。雨刚停，镜头贴近路面的积水。一辆黄色电车从左边转进街角，车灯倒影掠过水面，响两声车铃。把 MP4 保存到当前项目。

只给创意或剧本时，Codex 会先生成分镜图再做视频。比如三段都在同一间客厅拍同一对人物，后两段会用第一张图里的脸、衣服和房间布局来画各自的镜头。分镜图保存在本片工作目录的 `storyboards/` 下。只想先看图，可以说「只生成分镜图」。[素材准备流程](references/storyboard.md#先准备画面素材)

如果想先看这段视频怎么拍，可以把最后一句换成「只给我提示词」。Codex 会按实际秒数写明每一拍的动作、机位和声音。[提示词模板](references/prompts.md)

有素材时，把照片、分镜图或视频附到对话里，并说明用途。例如「用这张照片作首帧，让车门缓缓关上」或「取视频里人物转身前的正脸作角色参考」。

## 多轮制作和恢复

每片固定一个目录。生成用原图，审阅用压缩预览和带镜号的拼图。优先给出本地素材路径，避免在对话里反复粘贴高清图。预览需要 Pillow 9.1+，视频抽帧另需 FFmpeg 和 ffprobe。已有预览、检查结论和任务状态都在项目内，移动项目时带上 `PROGRESS.md`、`jobs.sqlite3`、`shots.json` 以及素材和输出。

> 用 $generate-videos 继续项目「项目目录」。先读进度，保留确认范围，续查已有任务，回执不明先核实，只处理尚未完成的部分。

在新会话中把「项目目录」换成实际路径即可。旧版项目也可以从原目录恢复。未记录的用户决定需要核实。[记录与恢复](references/resume.md) · [审阅、去重和图片预算](references/quality-check.md)

## 先看短剧怎么拍

> 用 $generate-videos 设计一段 15 秒竖屏短剧。客厅里，苏晚问「你看着我说，好吗？」顾明哲没有回答，最后手指停在签名线上方。表演克制。只给文字分镜，先列分镜表，再单独给可导入的 Markdown。

这场戏可以用四个镜头拍完。先让观众看见两人之间的文件，再切到苏晚问话，接着拍顾明哲避开她的目光，最后才给手部特写。四个镜头放在同一段时间轴里，导入后清单里只有一个镜号。想拍一镜到底，也可以指定「全程固定机位，用两人的眼神和手部动作交代变化」。[完整分镜和提示词](references/short-drama.md)

## 拍出自然的真人动作

> 用 $generate-videos 写一段 6 秒的真人舞蹈提示词。竖屏，固定全景，双脚始终入画。穿长裙的舞者向右跨一步，转身后停住。只给提示词。

全景里看脚何时承重、身体怎样停稳、裙摆何时落下。换成窗边的人物近景，就看眼神落在哪里、窗光怎样照到脸上，以及说完话后呼吸怎样放松。[真人分镜和审片示例](references/photorealism.md)

## 让对白、口型和动作对上

把说话人、原话和触发声音的动作写在一起。比如给 Codex 这样的要求。

> 用 $generate-videos 拍一段 6 秒的双人短剧。前两秒拍苏晚的脸，她问「你还走吗？」说完合唇。接着两秒切到顾明哲，他低声答「我留下。」最后两秒他关门，锁舌扣进门框时响一声。听的人始终闭口。

如果已有成片，先对照 `clips/` 里的原片，找两处容易判断的事件，例如第一句收口和最后一次关门。若只有一句错位或说话人弄反，优先调整这一拍的分镜。[双人对白示例](references/short-drama.md#对白和动作怎么对齐)

## 在终端生成

需要 Python 3.9 或更高版本。进入本 README 所在的 `generate-videos/` 目录，把下面的 `reference` 指向已经生成或自备的电车参考图。用 `--dry-run` 可离线检查图片是否随提示词传入，无需 API Key。[5 秒电车提示词](references/tram-5s.txt)

```sh
h3="$PWD/scripts/h3.py"
run="$HOME/beebridge-videos/tram"
reference="$run/storyboards/tram-corner.png"
prompt="$(cat references/tram-5s.txt)
图一用于电车外形和弯轨布局，入画时机按时间轴。"
python3 "$h3" generate "$run" --reference-image "$reference" --prompt "$prompt" --dry-run
```

确认参数后，在同一终端运行下面的命令。脚本会提交任务、等待生成，然后把成片保存到 `$run/clips/01-v1.mp4`。实际生成按 Key 所选分组计费。

```sh
python3 "$h3" generate "$run" --reference-image "$reference" --prompt "$prompt"
```

要从照片起镜，把下面的图片路径换成自己的文件，并为新短片选一个工作目录。首尾帧模式的画幅跟随输入图。

```sh
python3 "$h3" generate "$HOME/beebridge-videos/tram-photo" \
  --first-frame "$HOME/Pictures/tram.jpg" --duration 4 \
  --prompt '制作一个 4 秒的电车离站短片，画幅跟随首帧。
主体：照片里的电车，沿用车身涂装、轮廓和比例。
场景：沿用首帧中的站台、轨道和光线。
时间轴：
0:00-0:02 - 从照片的构图起拍，车轮开始转动时响第一声铃。电车缓缓起步，车头驶过站台边线时响第二声。
0:02-0:04 - 机位留在站台，车身沿轨道驶远，末帧露出刚刚被车身遮住的轨面。
摄影机：固定机位，一镜到底。
声音：两声车铃清脆，车轮声渐远。
风格：延续照片的色调和质感。
硬性约束：车体不变形，车轮贴轨，不添加文字、字幕或界面。'
```

用 `--duration` 指定 4–15 整数秒，`--resolution` 可选 `768P` 或 `2K`，`--silent` 生成静音片。要直接纯文字生成，可只传提示词原文和目标画幅，如 `--ratio 9:16`。

## 续查与拼片

如果终端中断或任务仍在排队，用原工作目录继续查询。下面的命令最多轮询 60 秒，完成后下载同一任务的 MP4。

```sh
python3 "$h3" collect "$run" --wait 60
```

若原片中两处声音都晚 160 毫秒，可在 `shots.json` 对应镜头中加 `"audio_shift_ms": -160`，再用下面的命令预览第 01 镜。正值让声音延后，负值让声音提前。校时使用本地 FFmpeg 和 ffprobe，保留原片。整条声音都会移动，回听时留意首尾是否截字。[校时步骤](references/quality-check.md#核对声音口型和动作)

```sh
python3 "$h3" join "$run" --shots 01 --check-audio --output "$run/校时预览.mp4"
```

多段共用角色和场景时，把各段的起始图按镜号存为 `storyboards/01.png`、`storyboards/02.png` 等，用 `prepare --use-storyboards` 绑定到清单，再按镜号生成、下载或重做。需要拼接时，安装 FFmpeg 和 ffprobe 后用 `join` 按清单顺序输出整片。[可导入的分镜示例](references/short-drama.md) · [分镜生成和剪辑命令](references/video-generation.md#按分镜生成和剪辑)

同一动作跨镜时，可在下一镜的 `shots.json` 条目填 `"continue_from": "04"`。`submit --dry-run` 会标出正在等待的原片，04 下载完成后再运行即可用它的实际末帧起拍。`join --check-audio` 会列出音轨起点、手动调整量和各切点两侧的音量。口型和动作是否对上，仍需回看视频。
