# 蜂桥 AI Skills

每个 skill 占一个子目录，可以单独安装。

| Skill | 用途 |
| --- | --- |
| [generate-videos](generate-videos/SKILL.md) | 用 MiniMax-H3 把文字、参考图或首尾帧生成 MP4，支持指定分镜、续查和拼片。[使用指南与 API Key 获取](generate-videos/README.md) |

## 在 Codex 中使用

可以直接把上面的 SKILL.md 路径交给 Codex。要在其他项目中用 `$generate-videos` 调用，可以从本集合根目录建立用户级软链接。

```sh
mkdir -p "$HOME/.agents/skills"
ln -s "$PWD/generate-videos" "$HOME/.agents/skills/generate-videos"
```

在运行 Codex 的环境中设置 `BEEBRIDGE_API_KEY`。然后打开新会话，试试下面的请求。

> 用 $generate-videos 把这张电车照片作为首帧，生成一段 5 秒有声视频。电车缓慢进站，最后响两声车铃。

没有 Key 时，仍可编写分镜或用 `--dry-run` 离线预览生成参数。
