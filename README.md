# BeefTV 模型桥接器 · Windows

把自己的即梦个人空间、APIJD 中转站或两者接入 BeefTV。在图片、视频或音频节点选模型，调整参数后可在生成按钮旁查看预计费用。点击金额可以展开单价、计费数量和参考素材加价。

[下载 Windows 版 ZIP](https://github.com/1750468716qqcom-maker/beeftv-model-bridge/releases/latest/download/beeftv-model-bridge.zip) · [版本记录](https://github.com/1750468716qqcom-maker/beeftv-model-bridge/releases) · [反馈问题](https://github.com/1750468716qqcom-maker/beeftv-model-bridge/issues)

## 第一次使用

1. 在 Windows 电脑上安装并打开支持 MCP、接口插件和画布插件的 [BeefTV 桌面端](https://github.com/glanderness/BeefTV)。安装 [Python 3.13 64 位](https://www.python.org/downloads/windows/)，安装时启用 Python Launcher 或加入 PATH。
2. 在 BeefTV 侧栏打开 **BeefTV MCP**，为这台电脑新建一个读写连接。保留连接页提供的 `BEEFTV_CLIENT_ID` 和 `BEEFTV_CLIENT_TOKEN`。
3. 想用即梦时，先按[即梦画布 CLI 安装说明](https://jimeng.jianying.com/tutorials/canvas-cli)安装官方工具，登录自己的个人空间。只用中转站可直接进入下一步。
4. 将 ZIP **完整解压**到可写目录，双击 `start.cmd`。首次运行会联网安装依赖。依次填写连接 ID、连接令牌，选 `1` 即梦、`2` APIJD 或 `3` 两者。令牌和密钥输入时会隐藏，粘贴后按回车。
5. 使用 APIJD 时按提示分别填生图、视频和音频密钥。只填已开通的类型，其余回车跳过。看到“已同步至 BeefTV”后，在画布节点的模型菜单选对应分组。若已打开的画布仍显示旧菜单，等已有任务完成后重新打开 BeefTV。

生成期间请保持启动窗口运行。以后双击 `start.cmd` 即可同步并启动。输入 `Q` 停止本机服务。启用即梦后可输入 `P` 查看账户、逐次确认和本次预算。需要换密钥或渠道时，先退出服务，双击 `configure.cmd`。已有密钥回车沿用，输入 `-` 清除对应项。

## 分组和费用

| 渠道 | 画布分组 | 费用依据 |
| --- | --- | --- |
| 即梦会员 | 图片、视频 | 随模型、分辨率、时长、数量、首尾帧或多图参考切换积分估算 |
| APIJD 图片 | 商品图、通用生图、MJ 组图、图片超分 | 按张、组或请求计费，部分型号另收参考图费用 |
| APIJD 视频 | 视频按秒、视频按次、视频处理 | 根据分辨率、输出时长、参考视频或源片时长计算 |
| APIJD 音频 | 配音、音乐 | 根据授权型号按字符档、成品时长或次数计算 |

- 菜单按默认档参考价或起价排序。“商品图”按透明背景、参考图编辑和合成能力归类。各分组与数量取决于当前账号的授权和可识别的计价规则。
- 即梦画布预估采用随版本附带的历史单价。缺价和自定义尺寸显示“待询价”。正式请求先做参数预检，然后在个人空间创建草稿并上传选中的参考图，读取当前账号的积分报价。默认逐次确认，弹窗列出比例、分辨率、张数或时长、参考图数和积分上限。取消或超时会保留草稿。最终扣费和退回查即梦积分明细。
- APIJD 启动时拉取授权模型与站方费率。站内 `$` 与明确按 `¥` 标注的附加费分列。选择不同参数时，只有命中不同费率档或计费数量变化，金额才会改变。未知时长、缺少素材或站方说明与公式冲突时，请展开费用提示核对。最终金额以账户结算为准。[APIJD 价目表](https://ai.njdcn.com/pricing) · [服务说明](https://guide.njdcn.com/)
- 桥接器只管理自己创建的渠道和插件。BeefTV 的默认模型、审片服务和 Agent 由使用者自行选择。首次接入会检查已有同名渠道和插件，发现冲突时会提示核对安装位置。

## 常见问题

| 现象 | 处理方法 |
| --- | --- |
| 显示即梦 20102 | 即梦返回生成文本未通过内容审核。核对文本和所用素材，查看原画布及积分明细。已受理的任务请先核对状态，重复提交可能再次计费。 |
| 需要参考图，弹窗显示“无参考图” | 在画布把图片连到生成节点并指定参考图、首帧或尾帧，再检查弹窗中的数量。 |
| 图片参数冲突 | 旧版常用像素预设会映射为比例和分辨率。自定义长宽受模型像素限制，可先选该型号提供的比例和画质档。 |
| 视频缺少源片时长 | 优先使用带时长的素材。可安装 FFmpeg 并让 `ffprobe` 位于 PATH，或设置 `BTV_FFPROBE` 指向其可执行文件。 |
| 连接检查失败 | 保持桌面端打开，核对 MCP 读写权限。自定义安装时可设置 `BEEFTV_CLI` 指向安装目录的 `cli/beeftv.exe`，`BEEFTV_DATA_DIR` 指向当前工作区。运行 `start.cmd --check` 可单独检查连接。 |
| 端口占用 | 退出旧版启动窗口后再启动。即梦使用本机 17891，APIJD 使用本机 17892。 |

## 账号和数据

本机服务只监听 `127.0.0.1`。配置和任务记录保存在 `%LOCALAPPDATA%/BeefTVModelBridge`，连接令牌和中转站密钥通过当前 Windows 用户的 DPAPI 加密。即梦登录由官方 CLI 管理。每台电脑使用自己的授权。反馈问题时只提供版本、模型、参数与错误码，请隐去令牌、账号和私人素材。

APIJD 生图调用 `https://ima.njdcn.com/v1`，视频、音频和 MJ 任务查询使用 `https://ai.njdcn.com/v1`。生成时，选中的服务会接收提示词和参考素材。即梦请求由官方 CLI 处理。连接检查仅读取 BeefTV 当前工作区。启动同步会读取模型目录、能力及费率，并在本机安装对应插件和渠道。

## 更新

启动时检查 GitHub 发布版。出现新版提示后，退出本机服务，双击 `update.cmd`。下载完成会校验 GitHub 提供的 SHA-256，解压到相邻的新版本目录。打开新目录的 `start.cmd` 即可沿用当前用户设置。也可直接下载最新 ZIP 到新目录。设置 `BTV_SKIP_UPDATE_CHECK=1` 可关闭启动时的版本查询。

维护者在 Windows 使用 Python 3.13 安装 `requirements.txt`，安装 Node.js 后运行以下命令。离线测试使用模拟响应。目录检查仅读取 APIJD 公开资料。

```powershell
python -m unittest discover -s tests -v
python scripts/check_catalog.py
python scripts/package.py
```

GitHub Actions 每天检查已知中转站模型的公开参数和费率格式。提交与合并请求会运行测试。将新版本号写入 `VERSION` 并合并到 `main` 后，测试通过才会自动发布对应的版本和 ZIP。新增供应商接口或上游参数变化需要维护者适配并发布新版本。
