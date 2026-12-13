# 蜂桥 AI Skills

每个 skill 占一个子目录，可以单独安装。

| Skill | 用途 |
| --- | --- |
| [beebridge-account](beebridge-account/SKILL.md) | 用 PAT 查余额、资料、请求日志、Token 用量和费用，管理或安全导出 API Key。[使用指南与权限说明](beebridge-account/README.md) |
| [generate-videos](generate-videos/SKILL.md) | 用 MiniMax-H3 把文字、参考图或首尾帧生成 MP4，支持指定分镜、续查和拼片。[使用指南与 API Key 获取](generate-videos/README.md) |

## 在 Codex 中使用

可以直接把上面的 SKILL.md 路径交给 Codex。要在其他项目中调用，从本集合根目录为需要的 Skill 建立用户级软链接。安装视频生成时把 `skill` 改为 `generate-videos`。

```sh
skill=beebridge-account
mkdir -p "$HOME/.agents/skills"
ln -s "$PWD/$skill" "$HOME/.agents/skills/"
```

账号助手使用 `BEEBRIDGE_PAT`，视频生成使用 `BEEBRIDGE_API_KEY`。按各自指南设置需要的环境变量，然后打开新会话。

> 用 $beebridge-account 查一下蜂桥余额和今天的 Token 用量及费用。

> 用 $generate-videos 把这张电车照片作为首帧，生成一段 5 秒有声视频。电车缓慢进站，最后响两声车铃。

没有 Key 时，仍可编写分镜或用 `--dry-run` 离线预览生成参数。
